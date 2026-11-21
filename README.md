# mihomoctl

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

Small Linux installer and native runtime CLI for Mihomo.

[Русская версия](README.ru.md)

## What is this?

mihomoctl installs and manages [Mihomo](https://wiki.metacubex.one/) (Clash-meta) on Linux with systemd. It installs the core, service, and update timer, then exposes Mihomo's native policy-group graph without replacing it with a separate routing model.

Works with any Mihomo-compatible subscription (Remnawave, RoscomVPN, or your own provider).

```bash
curl -fsSL https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh | sudo bash
```

## Quick Start

**Install or update (everything in one command):**

```bash
curl -fsSL "https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh?v=$(date +%s)" | sudo bash
```

The installer auto-detects your package manager, installs Python + PyYAML, downloads the latest mihomo binary, copies all files, and asks whether to download the RoscomVPN routing template.

**Set your subscription and start:**

```bash
sudo mihomoctl sub set <your-subscription-url>
sudo mihomoctl sub update
sudo mihomoctl enable
```

**Remove everything:**

```bash
curl -fsSL "https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh?v=$(date +%s)" | sudo bash -s -- --remove
```

## Table of Contents

- [Features](#features)
- [Requirements](#requirements)
- [Install](#install)
- [Routing Template](#routing-template)
- [Commands](#commands)
- [Configuration](#configuration)
- [Systemd Units](#systemd-units)
- [File Layout](#file-layout-after-install)
- [Updating](#updating)
- [Development](#development)
- [Uninstall](#uninstall)
- [Troubleshooting](#troubleshooting)
- [See Also](#see-also)
- [License](#license)

## Features

- **One-command install** — auto-detects apt/dnf/pacman, installs everything
- **Subscription management** — set URL, auto-update via timer, update cycle configurable
- **Native group control** — inspect Selectors and automatic groups exactly as Mihomo exposes them
- **Graph-aware route picker** — configure nested Selectors from the deepest edge outward
- **Proxy latency tests** — test active or all leaf proxies below one or more groups
- **Host capture override** — switch only `tun.enable` between TUN, proxy-port, or subscription-inherited behavior
- **Fake-IP route safety** — keep active fake-IP pools inside TUN routes when a subscription exclusion overlaps them
- **Service control** — enable/disable/restart mihomo from CLI
- **Core-owned selections** — Mihomo remains the source of truth for every group edge
- **Subscription-owned config** — DNS, ports, rules, groups, and native routing mode are not rewritten
- **Safe updates** — downloaded configs are validated before atomic replacement
- **Verified core download** — release SHA-256 is checked before installing Mihomo

## Requirements

- Linux with systemd
- Python 3
- PyYAML (`python3-yaml`)
- fzf (optional, for interactive pickers)

## Install

### Full install (recommended)

```bash
git clone https://github.com/MrJefter/mihomoctl.git
cd mihomoctl
sudo make install
sudo ./install.sh
```

The installer will:
1. Detect your package manager and install `python3` + `python3-yaml`
2. Download the latest mihomo binary
3. Copy mihomoctl, systemd units, and helper scripts
4. Ask whether to download the RoscomVPN routing template

### Manual install

If you prefer to handle dependencies yourself:

```bash
sudo make install    # copies files only
sudo mihomoctl sub set
sudo mihomoctl sub update
sudo mihomoctl enable
```

## Routing Template

During installation you'll be asked:

```
Download RoscomVPN routing template? [Y/n]
```

This downloads a ready-made config from [hydraponique/roscomvpn-routing](https://github.com/hydraponique/roscomvpn-routing) with:

- Pre-configured proxy groups (VPN, YouTube, Discord, Games, etc.)
- 40+ rule-sets for Russian/Belarusian routing
- Rule-providers for ad blocking, Windows spyware, torrents
- Direct access for RU/BY services

If you decline, you'll need to set your own subscription URL:

```bash
sudo mihomoctl sub set <your-url>
sudo mihomoctl sub update
```

## Commands

### Routes, groups, and proxies

```bash
mihomoctl route status                 # resolve the active path for routing roots
mihomoctl route pick [root]            # graph-aware interactive Selector picker
mihomoctl group list [--all]           # list policy groups; --all includes hidden
mihomoctl group show <group>            # show immediate members and current edge
mihomoctl group select <group> <member> # set one Selector edge exactly
mihomoctl group pin <group> <member>    # pin URLTest/Fallback to one member
mihomoctl group unpin <group>           # return URLTest/Fallback to automatic mode
mihomoctl proxy test <target> [...]     # test active leaf proxy for each target
mihomoctl proxy test --all <group>      # test every leaf proxy below a group
mihomoctl proxy list                    # list imported custom proxies
sudo mihomoctl proxy import <uri>       # import VLESS link (e.g. REALITY/TLS)
sudo mihomoctl proxy remove <name>      # remove imported custom proxy
```

`route pick` is the convenient command for nested subscriptions. For example,
choosing `VPN → Manual → node` configures `Manual → node` first and then
`VPN → Manual`. Direct `group select` changes exactly one immediate Selector
edge. Automatic groups are controlled separately with `pin`/`unpin`.

### Host traffic capture

```bash
sudo mihomoctl mode            # show it even while the core is inactive
sudo mihomoctl mode tun        # override only tun.enable=true
sudo mihomoctl mode proxy      # override only tun.enable=false; use configured proxy ports
sudo mihomoctl mode inherit    # remove the override and inherit tun.enable from the subscription
```

This command is a host capture-mode alias, not Mihomo's native routing
`mode`. It never changes `mode: rule|global|direct`, DNS, ports, policy groups,
or rules. If the core is active, the new `tun.enable` value is applied with a
live controller `PATCH`; if it is inactive, mihomoctl validates and writes the
config without starting the service.

### Subscription Management

```bash
sudo mihomoctl sub list             # list configured subscriptions (* marks active)
sudo mihomoctl sub add <name> [url] # add subscription (optional --use to activate)
sudo mihomoctl sub use <name>       # switch active subscription and update
sudo mihomoctl sub remove <name>    # remove a subscription
sudo mihomoctl sub set [url]        # set active subscription URL (prompts if no arg)
sudo mihomoctl sub update [name]    # download, validate, atomically install, reload
sudo mihomoctl sub cycle            # change update interval (1h–24h or custom)
```

### Overlay Rules

```bash
mihomoctl rules list                       # list persistent overlay rules
sudo mihomoctl rules add <rule...>         # prepend overlay rules (e.g. 'DOMAIN-SUFFIX,example.com,DIRECT')
sudo mihomoctl rules clear                 # clear all overlay rules
```

### Service Control

```bash
sudo mihomoctl enable      # systemctl enable --now mihomo.service
sudo mihomoctl disable     # systemctl disable --now mihomo.service
sudo mihomoctl restart     # regenerate config and restart mihomo.service
mihomoctl status           # show service, subscription, routing, network
mihomoctl logs             # tail -f journalctl -u mihomo.service
```

## Configuration

### How it works

mihomoctl uses a two-file pipeline:

```
base.yaml + optional capture-mode override → (generate_config) → config.yaml
```

- **`base.yaml`** — your subscription template or RoscomVPN config. Downloaded via `sub update` or install prompt. **Do not edit directly.**
- **`config.yaml`** — validated runtime config. It preserves subscription semantics except for the local controller address and secret, `tun.enable` when explicitly overridden, and the exact CIDR subtraction needed when an active fake-IP pool overlaps a TUN route exclusion. Also **do not edit directly.**

The flow:
1. `sub update` stages the downloaded subscription and generated config
2. Mihomo validates the staged `config.yaml`
3. Only a valid pair atomically replaces `base.yaml` and `config.yaml`
4. A running Mihomo reloads the valid config through its controller API; otherwise it reads it on the next start

The optional capture-mode override changes only `tun.enable`. `inherit`
removes it, restoring the subscription value. This is deliberately separate
from Mihomo's native `mode: rule|global|direct` and does not own DNS, ports,
rules, or groups.

When TUN auto-routing and fake-IP DNS are both active, mihomoctl also checks
their native cross-field invariant: a fake-IP pool cannot be excluded from the
TUN route set. Only the overlapping part is subtracted in generated
`config.yaml`; the downloaded `base.yaml` and every non-overlapping part of the
subscription exclusion remain unchanged.

Group choices are not stored in a mihomoctl state file and are never written
back into subscription YAML. The running core owns them through its native
runtime API; persistence across restarts follows the subscription's native
`profile.store-selected` setting. Consequently, `status`, `route`, and `group`
commands require Mihomo to be running.

### Using your own subscription

If you have a Mihomo/Clash subscription (from any provider):

```bash
sudo mihomoctl sub set https://your-subscription-url
sudo mihomoctl sub update
sudo mihomoctl enable
```

### Using without RoscomVPN

Skip the RoscomVPN template during install, then set your subscription. The tool works with any Mihomo-compatible subscription.

## Systemd Units

| Unit | Purpose |
|---|---|
| `mihomo.service` | Mihomo daemon |
| `mihomo-update.service` | One-shot subscription update (triggered by timer) |
| `mihomo-update.timer` | Periodic update (every 6 hours) |

Enable after install:

```bash
sudo mihomoctl enable
sudo systemctl enable --now mihomo-update.timer  # optional, auto-updates subscription
```

## File Layout After Install

```
/usr/local/bin/mihomoctl              # main CLI
/usr/local/bin/mihomoctl.py           # importable CLI implementation
/usr/local/bin/mihomo                 # mihomo binary (downloaded by install.sh)
/usr/local/bin/.mihomo.previous       # rollback copy of the previous core
/usr/local/sbin/mihomo-update-config  # wrapper for sub update
/etc/mihomo/base.yaml                 # subscription template (do not edit)
/etc/mihomo/config.yaml               # generated config (do not edit)
/etc/mihomo/capture-mode              # optional tun/proxy host-capture override
/etc/systemd/system/mihomo.service
/etc/systemd/system/mihomo-update.service
/etc/systemd/system/mihomo-update.timer
/var/lib/mihomoctl/controller.secret  # local API credential (not displayed)
/var/lib/mihomoctl/state.json.legacy  # optional archive created during v1 migration
```

## Updating

```bash
curl -fsSL "https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh?v=$(date +%s)" | sudo bash
```

Or manually:

```bash
cd ~/.local/share/mihomoctl
git pull
sudo make install
sudo mihomoctl restart
```

This pulls the latest code and reinstalls files. Your subscription config is preserved; selection persistence remains governed by Mihomo's `profile.store-selected` setting.

## Development

Run all offline unit and integration tests:

```bash
make check
```

Live network probes are opt-in: `MIHOMOCTL_LIVE_TESTS=1 make test`.

## Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh | sudo bash -s -- --remove
```

Or manually:

```bash
sudo make uninstall
sudo rm -rf /etc/mihomo /var/lib/mihomoctl ~/.local/share/mihomoctl
```

## Troubleshooting

### mihomo won't start

Check if the binary exists and config is valid:

```bash
/usr/local/bin/mihomo -t -d /etc/mihomo    # test config
sudo mihomoctl logs                          # check logs
```

### API not responding

Mihomo must be running for most commands to work. Check:

```bash
sudo mihomoctl status
systemctl status mihomo.service
```

If the API shows "down", restart mihomo:

```bash
sudo mihomoctl restart
```

### fzf not found

Install fzf for interactive pickers:

```bash
# Debian/Ubuntu
sudo apt install fzf

# Fedora
sudo dnf install fzf

# Arch
sudo pacman -S fzf
```

Without fzf, commands fall back to numbered lists.

### Permission denied

Most commands require root. Use `sudo`:

```bash
sudo mihomoctl enable
sudo mihomoctl sub update
```

## See Also

[vika2603/mihomoctl](https://github.com/vika2603/mihomoctl) — Go-based CLI for advanced runtime management: live connection monitoring, DNS debugging, proxy-provider health checks, rule inspection, and JSON scripting. Use both: this project to set up, vika2603's to debug.

## License

[GPL-3.0](LICENSE)
