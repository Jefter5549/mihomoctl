#!/usr/bin/env bash
set -euo pipefail

REPO="https://github.com/MrJefter/mihomoctl.git"
RAW_BASE="https://raw.githubusercontent.com/MrJefter/mihomoctl/master"
if [[ -n "${SUDO_USER:-}" ]]; then
    REAL_HOME="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)"
    if [[ -z "$REAL_HOME" || ! -d "$REAL_HOME" ]]; then
        REAL_HOME="$(eval echo "~$SUDO_USER")"
    fi
else
    REAL_HOME="$HOME"
fi
INSTALL_DIR="${MIHOMOCTL_DIR:-$REAL_HOME/.local/share/mihomoctl}"
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}[+]${NC} $*" >&2; }
warn()  { echo -e "${YELLOW}[!]${NC} $*" >&2; }
error() { echo -e "${RED}[-]${NC} $*" >&2; exit 1; }

if [[ $EUID -ne 0 ]]; then
    error "Run with sudo: sudo bash install.sh"
fi

PREFIX="${PREFIX:-/usr/local}"
BINDIR="${BINDIR:-$PREFIX/bin}"
SBINDIR="${SBINDIR:-$PREFIX/sbin}"
SYSCONFDIR="${SYSCONFDIR:-/etc}"
UNITDIR="${UNITDIR:-/etc/systemd/system}"

clone_repo() {
    local script_dir
    script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"
    if [[ -f "$script_dir/src/mihomoctl" && -f "$script_dir/src/mihomoctl.py" ]]; then
        info "Installing from local checkout: $script_dir"
        echo "$script_dir"
        return
    fi

    info "Cloning mihomoctl to $INSTALL_DIR..."
    local git_command=(git)
    if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != "root" ]]; then
        git_command=(sudo -u "$SUDO_USER" git)
        install -d -o "$SUDO_USER" -g "$(id -gn "$SUDO_USER")" "$(dirname "$INSTALL_DIR")"
    fi
    if [[ -d "$INSTALL_DIR/.git" ]]; then
        info "Repository already exists at $INSTALL_DIR, pulling..."
        "${git_command[@]}" -C "$INSTALL_DIR" pull --ff-only >&2 || error "Git pull failed"
    else
        mkdir -p "$(dirname "$INSTALL_DIR")"
        "${git_command[@]}" clone "$REPO" "$INSTALL_DIR" >&2
    fi
    echo "$INSTALL_DIR"
}

# --- detect package manager ---
detect_pkg_manager() {
    if command -v apt-get &>/dev/null; then
        echo "apt"
    elif command -v dnf &>/dev/null; then
        echo "dnf"
    elif command -v pacman &>/dev/null; then
        echo "pacman"
    else
        echo "unknown"
    fi
}

install_deps() {
    local pm
    pm="$(detect_pkg_manager)"
    info "Detected package manager: $pm"

    local missing_tools=()
    command -v git &>/dev/null || missing_tools+=(git)
    if ! command -v curl &>/dev/null && ! command -v wget &>/dev/null; then
        missing_tools+=(curl)
    fi
    if ((${#missing_tools[@]})); then
        warn "Installing required tools: ${missing_tools[*]}"
        case "$pm" in
            apt)    apt-get update -qq && apt-get install -y -qq "${missing_tools[@]}" ;;
            dnf)    dnf install -y -q "${missing_tools[@]}" ;;
            pacman) pacman -S --noconfirm "${missing_tools[@]}" ;;
            *)      error "Install these tools first: ${missing_tools[*]}" ;;
        esac
    fi

    if ! command -v python3 &>/dev/null; then
        warn "python3 not found, installing..."
        case "$pm" in
            apt)    apt-get update -qq && apt-get install -y -qq python3 ;;
            dnf)    dnf install -y -q python3 ;;
            pacman) pacman -S --noconfirm python ;;
            *)      error "Cannot install python3 automatically. Install it manually." ;;
        esac
    fi

    if ! python3 -c "import yaml" 2>/dev/null; then
        warn "PyYAML not found, installing..."
        case "$pm" in
            apt)    apt-get update -qq && apt-get install -y -qq python3-yaml ;;
            dnf)    dnf install -y -q python3-pyyaml ;;
            pacman) pacman -S --noconfirm python-yaml ;;
            *)      error "Cannot install python3-yaml automatically. Install it manually." ;;
        esac
    fi
}

install_mihomo() {
    info "Downloading mihomo..."
    local arch
    arch="$(uname -m)"
    case "$arch" in
        x86_64)  arch="amd64" ;;
        aarch64) arch="arm64" ;;
        armv7l)  arch="armv7" ;;
        *)       error "Unsupported architecture: $arch (supported: x86_64, aarch64, armv7l)" ;;
    esac

    local tmpdir
    tmpdir="$(mktemp -d)"

    local metadata="$tmpdir/release.json"
    if command -v curl &>/dev/null; then
        curl -fsSL -o "$metadata" "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"
    else
        wget -q -O "$metadata" "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"
    fi

    local tag
    tag="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["tag_name"])' "$metadata")"
    if [[ -z "$tag" ]]; then
        rm -rf "$tmpdir"
        error "Failed to fetch latest mihomo version from GitHub"
    fi

    local asset_name="mihomo-linux-${arch}-compatible-${tag}.gz"
    if [[ "$arch" != "amd64" ]]; then
        asset_name="mihomo-linux-${arch}-${tag}.gz"
    fi
    local asset_info
    asset_info="$(python3 - "$metadata" "$asset_name" <<'PY'
import json
import sys

release = json.load(open(sys.argv[1]))
asset = next((item for item in release["assets"] if item["name"] == sys.argv[2]), None)
if asset is None:
    raise SystemExit(f"asset not found: {sys.argv[2]}")
print(asset["browser_download_url"])
print(asset.get("digest") or "")
PY
)"
    local url digest
    url="$(sed -n '1p' <<<"$asset_info")"
    digest="$(sed -n '2p' <<<"$asset_info")"
    info "Fetching: $url"

    if command -v wget &>/dev/null; then
        if ! wget -q -O "$tmpdir/mihomo.gz" "$url"; then
            rm -rf "$tmpdir"
            error "Download failed. Check your network or URL: $url"
        fi
    elif command -v curl &>/dev/null; then
        if ! curl -sL -o "$tmpdir/mihomo.gz" "$url"; then
            rm -rf "$tmpdir"
            error "Download failed. Check your network or URL: $url"
        fi
    else
        rm -rf "$tmpdir"
        error "Neither wget nor curl found. Install one of them."
    fi

    if [[ ! -s "$tmpdir/mihomo.gz" ]]; then
        rm -rf "$tmpdir"
        error "Downloaded file is empty"
    fi

    if [[ ! "$digest" =~ ^sha256:[0-9a-fA-F]{64}$ ]]; then
        rm -rf "$tmpdir"
        error "GitHub release does not provide a valid SHA-256 digest"
    fi
    local actual_digest
    actual_digest="$(sha256sum "$tmpdir/mihomo.gz" | awk '{print $1}')"
    if [[ "$actual_digest" != "${digest#sha256:}" ]]; then
        rm -rf "$tmpdir"
        error "SHA-256 verification failed for $asset_name"
    fi

    if ! gunzip "$tmpdir/mihomo.gz"; then
        rm -rf "$tmpdir"
        error "Failed to decompress mihomo binary. Download may be corrupted."
    fi
    chmod +x "$tmpdir/mihomo"
    "$tmpdir/mihomo" -v >/dev/null || {
        rm -rf "$tmpdir"
        error "Downloaded mihomo binary failed its smoke test"
    }
    if [[ -f "$SYSCONFDIR/mihomo/config.yaml" ]]; then
        "$tmpdir/mihomo" \
            -t \
            -d "$SYSCONFDIR/mihomo" \
            -f "$SYSCONFDIR/mihomo/config.yaml" || {
            rm -rf "$tmpdir"
            error "New mihomo is incompatible with the active config"
        }
    fi
    if [[ -x "$BINDIR/mihomo" ]]; then
        install -Dm755 "$BINDIR/mihomo" "$BINDIR/.mihomo.previous"
    fi
    install -Dm755 "$tmpdir/mihomo" "$BINDIR/.mihomo.new"
    mv "$BINDIR/.mihomo.new" "$BINDIR/mihomo"
    rm -rf "$tmpdir"

    if command -v restorecon &>/dev/null; then
        restorecon "$BINDIR/mihomo"
    fi

    info "mihomo installed to $BINDIR/mihomo"
}

install_files() {
    local repo_dir="$1"

    info "Installing mihomoctl..."
    install -Dm755 "$repo_dir/src/mihomoctl" "$BINDIR/mihomoctl"
    install -Dm644 "$repo_dir/src/mihomoctl.py" "$BINDIR/mihomoctl.py"

    info "Installing mihomo-update-config..."
    install -Dm755 "$repo_dir/lib/mihomo-update-config" "$SBINDIR/mihomo-update-config"
    sed -i "s#/usr/local/bin/mihomoctl#$BINDIR/mihomoctl#" "$SBINDIR/mihomo-update-config"

    info "Installing systemd units..."
    for f in mihomo.service mihomo-update.service mihomo-update.timer; do
        install -Dm644 "$repo_dir/systemd/$f" "$UNITDIR/$f"
    done
    sed -i \
        -e "s#/usr/local/bin#$BINDIR#g" \
        -e "s#/usr/local/sbin#$SBINDIR#g" \
        "$UNITDIR/mihomo.service" "$UNITDIR/mihomo-update.service"

    info "Installing shell completions..."
    install -Dm644 "$repo_dir/lib/mihomoctl-completion.bash" /etc/bash_completion.d/mihomoctl
    install -Dm644 "$repo_dir/lib/mihomoctl-completion.zsh" /usr/share/zsh/site-functions/_mihomoctl
    install -Dm644 "$repo_dir/lib/mihomoctl-completion.fish" /usr/share/fish/vendor_completions.d/mihomoctl.fish

    install -d -m700 "$SYSCONFDIR/mihomo"
    install -d -m775 /var/lib/mihomoctl
    if [[ -n "${SUDO_USER:-}" ]]; then
        local state_group
        state_group="$(id -gn "$SUDO_USER")"
        chown "$SUDO_USER:$state_group" /var/lib/mihomoctl
    fi

    # v2 no longer owns routing/DNS state. Mihomo persists group edges in its
    # native cache; the only host override is /etc/mihomo/capture-mode, which
    # maps strictly to tun.enable and is intentionally not migrated from v1.
    if [[ -f /var/lib/mihomoctl/state.json ]]; then
        if [[ ! -e /var/lib/mihomoctl/state.json.legacy ]]; then
            mv /var/lib/mihomoctl/state.json /var/lib/mihomoctl/state.json.legacy
            info "Archived legacy state: /var/lib/mihomoctl/state.json.legacy"
        else
            rm -f /var/lib/mihomoctl/state.json
            info "Removed obsolete mihomoctl state.json"
        fi
    fi
}

enable_services() {
    info "Reloading systemd..."
    systemctl daemon-reload
}

show_install_complete() {
    echo ""
    info "Installation complete!"
    echo ""
    echo "Next steps:"
    echo ""
    echo "  1. Enable and start mihomo:"
    echo "     sudo mihomoctl enable"
    echo ""
    echo "  2. (Optional) Enable auto-update timer:"
    echo "     sudo systemctl enable --now mihomo-update.timer"
    echo ""
    echo "  3. Manage:"
    echo "     mihomoctl route status     # show active group resolutions"
    echo "     mihomoctl route pick       # select a nested route"
    echo "     mihomoctl group list       # inspect native policy groups"
    echo ""
    echo "  Update:  curl -fsSL $RAW_BASE/install.sh | sudo bash"
    echo "  Remove:  curl -fsSL $RAW_BASE/install.sh | sudo bash -s -- --remove"
    echo ""
}

download_template() {
    local base="$1"
    local urls=(
        "https://cdn.jsdelivr.net/gh/hydraponique/roscomvpn-routing@main/MIHOMO/template_remnawave.yaml"
        "https://raw.githubusercontent.com/hydraponique/roscomvpn-routing/main/MIHOMO/template_remnawave.yaml"
        "https://fastly.jsdelivr.net/gh/hydraponique/roscomvpn-routing@main/MIHOMO/template_remnawave.yaml"
    )
    local staged
    staged="$(mktemp "${base}.XXXXXX")"
    local downloaded=0
    for url in "${urls[@]}"; do
        info "Trying to download template from $url..."
        if command -v curl &>/dev/null; then
            if curl -fsSL --max-time 15 -o "$staged" "$url" 2>/dev/null && [[ -s "$staged" ]]; then
                downloaded=1
                break
            fi
        elif command -v wget &>/dev/null; then
            if wget -q -T 15 -O "$staged" "$url" 2>/dev/null && [[ -s "$staged" ]]; then
                downloaded=1
                break
            fi
        fi
    done
    if [[ $downloaded -eq 0 ]]; then
        warn "Could not download template automatically. Download manually to $base"
        rm -f "$staged"
        return 1
    fi
    if ! python3 - "$staged" <<'PY'
import sys
import yaml

data = yaml.safe_load(open(sys.argv[1]))
if not isinstance(data, dict) or not any(
    key in data for key in ("proxies", "proxy-providers", "proxy-groups", "rules")
):
    raise SystemExit("downloaded template is not a Mihomo config")
PY
    then
        rm -f "$staged"
        return 1
    fi
    if ! "$BINDIR/mihomo" -t -d "$SYSCONFDIR/mihomo" -f "$staged"; then
        rm -f "$staged"
        return 1
    fi
    chmod 600 "$staged"
    mv "$staged" "$base"
    info "Saved: $base"
}

download_roscomvpn() {
    local base="$SYSCONFDIR/mihomo/base.yaml"

    if [[ ! -t 0 ]]; then
        info "Running non-interactively, skipping RoscomVPN template."
        return
    fi

    if [[ -f "$base" ]]; then
        echo ""
        warn "$base already exists."
        read -rp "Overwrite with RoscomVPN template? [y/N] " answer
        case "${answer,,}" in
            y|yes)
                info "Downloading RoscomVPN template..."
                download_template "$base"
                ;;
            *)
                info "Keeping existing $base"
                ;;
        esac
    else
        echo ""
        read -rp "Download RoscomVPN routing template? [Y/n] " answer
        case "${answer,,}" in
            n|no) info "Skipped. Run 'sudo mihomoctl sub set' to configure manually." ;;
            *)    download_template "$base" ;;
        esac
    fi

}

do_install() {
    local repo_dir
    local service_was_active=false
    if systemctl is-active --quiet mihomo.service 2>/dev/null; then
        service_was_active=true
    fi
    install_deps
    repo_dir="$(clone_repo)"
    install_mihomo
    install_files "$repo_dir"
    download_roscomvpn
    enable_services
    if [[ "$service_was_active" == true ]]; then
        if ! "$BINDIR/mihomoctl" restart; then
            if [[ -x "$BINDIR/.mihomo.previous" ]]; then
                install -Dm755 "$BINDIR/.mihomo.previous" "$BINDIR/mihomo"
                systemctl restart mihomo.service || true
                error "Mihomo restart failed; previous binary was restored"
            fi
            error "Mihomo restart failed and no previous binary was available"
        fi
    fi
    show_install_complete
}

do_remove() {
    info "Removing mihomoctl..."

    if systemctl is-active --quiet mihomo-update.timer 2>/dev/null; then
        systemctl stop mihomo-update.timer
    fi
    if systemctl is-enabled --quiet mihomo-update.timer 2>/dev/null; then
        systemctl disable mihomo-update.timer
    fi
    if systemctl is-active --quiet mihomo.service 2>/dev/null; then
        systemctl stop mihomo.service
    fi
    if systemctl is-enabled --quiet mihomo.service 2>/dev/null; then
        systemctl disable mihomo.service
    fi

    rm -f "$BINDIR/mihomoctl"
    rm -f "$BINDIR/mihomoctl.py"
    rm -f "$SBINDIR/mihomo-update-config"
    rm -f "$UNITDIR/mihomo.service"
    rm -f "$UNITDIR/mihomo-update.service"
    rm -f "$UNITDIR/mihomo-update.timer"
    rm -f /etc/bash_completion.d/mihomoctl
    rm -f /usr/share/zsh/site-functions/_mihomoctl
    rm -f /usr/share/fish/vendor_completions.d/mihomoctl.fish

    systemctl daemon-reload 2>/dev/null || true

    echo ""
    info "mihomoctl removed."
    echo ""
    echo "Remaining (manual removal if needed):"
    echo "  $BINDIR/mihomo"
    echo "  $SYSCONFDIR/mihomo/"
    echo "  /var/lib/mihomoctl/"
    echo "  $INSTALL_DIR/"
    echo ""
    echo "To remove everything:"
    echo "  sudo rm -rf $SYSCONFDIR/mihomo /var/lib/mihomoctl $INSTALL_DIR $BINDIR/mihomo"
    echo ""
}

# --- main ---
ACTION="${1:-install}"
case "$ACTION" in
    --remove|-r)  do_remove ;;
    --help|-h)
        echo "Usage: install.sh [OPTION]"
        echo ""
        echo "Options:"
        echo "  (no args)   Install or update mihomoctl"
        echo "  --remove    Remove mihomoctl"
        echo "  --help      Show this help"
        echo ""
        echo "Install / update:"
        echo "  curl -fsSL \"$RAW_BASE/install.sh?v=\$(date +%s)\" | sudo bash"
        echo ""
        echo "Remove:"
        echo "  curl -fsSL \"$RAW_BASE/install.sh?v=\$(date +%s)\" | sudo bash -s -- --remove"
        echo ""
        ;;
    install)      do_install ;;
    *)            error "Unknown option: $ACTION. Use --help for usage." ;;
esac
