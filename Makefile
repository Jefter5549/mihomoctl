PREFIX      ?= /usr/local
BINDIR      ?= $(PREFIX)/bin
SBINDIR     ?= $(PREFIX)/sbin
SYSCONFDIR  ?= /etc
UNITDIR     ?= /etc/systemd/system
DESTDIR     ?=
PYTHON      ?= python3

INSTALL_DIR  = $(DESTDIR)$(BINDIR)
SBIN_DIR     = $(DESTDIR)$(SBINDIR)
CONF_DIR     = $(DESTDIR)$(SYSCONFDIR)/mihomo
UNIT_DIR     = $(DESTDIR)$(UNITDIR)
STATE_DIR    = $(DESTDIR)/var/lib/mihomoctl
BASH_COMPLETION_DIR = $(DESTDIR)/etc/bash_completion.d
ZSH_COMPLETION_DIR  = $(DESTDIR)/usr/share/zsh/site-functions
FISH_COMPLETION_DIR = $(DESTDIR)/usr/share/fish/vendor_completions.d

.PHONY: help install uninstall test check

help:
	@echo "mihomoctl - Mihomo subscription manager"
	@echo ""
	@echo "Targets:"
	@echo "  install     - Install or update all files (run with sudo)"
	@echo "  uninstall   - Remove all installed files (run with sudo)"
	@echo "  test        - Run the offline test suite"
	@echo "  check       - Run syntax and unit checks"
	@echo ""
	@echo "Variables:"
	@echo "  PREFIX      = $(PREFIX)"
	@echo "  BINDIR      = $(BINDIR)"
	@echo "  SBINDIR     = $(SBINDIR)"
	@echo "  SYSCONFDIR  = $(SYSCONFDIR)"
	@echo "  UNITDIR     = $(UNITDIR)"
	@echo "  DESTDIR     = $(DESTDIR)"
	@echo ""
	@echo "Usage:"
	@echo "  sudo make install"
	@echo "  sudo make uninstall"

install:
	@echo "Installing mihomoctl..."
	@install -Dm755 src/mihomoctl           $(INSTALL_DIR)/mihomoctl
	@install -Dm644 src/mihomoctl.py        $(INSTALL_DIR)/mihomoctl.py
	@echo "Installing mihomo-update-config..."
	@install -Dm755 lib/mihomo-update-config $(SBIN_DIR)/mihomo-update-config
	@sed -i 's#/usr/local/bin/mihomoctl#$(BINDIR)/mihomoctl#' $(SBIN_DIR)/mihomo-update-config
	@echo "Installing systemd units..."
	@install -Dm644 systemd/mihomo.service          $(UNIT_DIR)/mihomo.service
	@install -Dm644 systemd/mihomo-update.service   $(UNIT_DIR)/mihomo-update.service
	@install -Dm644 systemd/mihomo-update.timer     $(UNIT_DIR)/mihomo-update.timer
	@sed -i 's#/usr/local/bin#$(BINDIR)#g; s#/usr/local/sbin#$(SBINDIR)#g' \
		$(UNIT_DIR)/mihomo.service $(UNIT_DIR)/mihomo-update.service
	@echo "Installing shell completions..."
	@mkdir -p $(BASH_COMPLETION_DIR)
	@install -Dm644 lib/mihomoctl-completion.bash $(BASH_COMPLETION_DIR)/mihomoctl
	@mkdir -p $(ZSH_COMPLETION_DIR)
	@install -Dm644 lib/mihomoctl-completion.zsh $(ZSH_COMPLETION_DIR)/_mihomoctl
	@mkdir -p $(FISH_COMPLETION_DIR)
	@install -Dm644 lib/mihomoctl-completion.fish $(FISH_COMPLETION_DIR)/mihomoctl.fish
	@install -d -m700 $(CONF_DIR)
	@install -d -m775 $(STATE_DIR)
	@if [ -n "$(SUDO_USER)" ]; then \
		chown "$(SUDO_USER):$$(id -gn "$(SUDO_USER)")" $(STATE_DIR); \
	fi
	@if [ -f "$(STATE_DIR)/state.json" ]; then \
		if [ ! -e "$(STATE_DIR)/state.json.legacy" ]; then \
			mv "$(STATE_DIR)/state.json" "$(STATE_DIR)/state.json.legacy"; \
		else \
			rm -f "$(STATE_DIR)/state.json"; \
		fi; \
	fi
	@if [ -z "$(DESTDIR)" ]; then systemctl daemon-reload 2>/dev/null || true; fi
	@echo ""
	@echo "Done. Run 'sudo ./install.sh' for full setup (deps + mihomo binary)."

uninstall:
	@if [ -z "$(DESTDIR)" ]; then \
		systemctl disable --now mihomo.service mihomo-update.timer 2>/dev/null || true; \
	fi
	@echo "Removing mihomoctl..."
	@rm -f $(INSTALL_DIR)/mihomoctl
	@rm -f $(INSTALL_DIR)/mihomoctl.py
	@echo "Removing mihomo-update-config..."
	@rm -f $(SBIN_DIR)/mihomo-update-config
	@echo "Removing systemd units..."
	@rm -f $(UNIT_DIR)/mihomo.service
	@rm -f $(UNIT_DIR)/mihomo-update.service
	@rm -f $(UNIT_DIR)/mihomo-update.timer
	@echo "Removing shell completions..."
	@rm -f $(BASH_COMPLETION_DIR)/mihomoctl
	@rm -f $(ZSH_COMPLETION_DIR)/_mihomoctl
	@rm -f $(FISH_COMPLETION_DIR)/mihomoctl.fish
	@if [ -z "$(DESTDIR)" ]; then systemctl daemon-reload 2>/dev/null || true; fi
	@echo ""
	@echo "Remaining (manual removal if needed):"
	@echo "  $(CONF_DIR)/config.yaml"
	@echo "  /var/lib/mihomoctl/"
	@echo "  $(INSTALL_DIR)/mihomo  (mihomo binary, if installed by this project)"
	@echo ""
	@echo "To remove config and state:"
	@echo "  sudo rm -rf $(CONF_DIR) /var/lib/mihomoctl"

test:
	$(PYTHON) -m unittest discover -s tests -v

check:
	$(PYTHON) -m py_compile src/mihomoctl.py src/mihomoctl
	bash -n install.sh lib/mihomo-update-config lib/mihomoctl-completion.bash
	$(MAKE) test
