#!/usr/bin/env python3
"""Cross-file contract tests for units, completions, and installer output."""

import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


class TestPackagingContracts(unittest.TestCase):
    def test_systemd_units_only_reference_existing_cli_commands(self):
        service = (ROOT / "systemd/mihomo.service").read_text()
        update_service = (ROOT / "systemd/mihomo-update.service").read_text()

        self.assertNotIn("mihomoctl apply", service)
        self.assertIn("network-online.target", update_service)
        self.assertIn("mihomo-update-config", update_service)

    def test_completions_match_native_runtime_commands(self):
        completion_files = [
            (ROOT / path).read_text()
            for path in (
                "lib/mihomoctl-completion.bash",
                "lib/mihomoctl-completion.zsh",
                "lib/mihomoctl-completion.fish",
            )
        ]

        for completion in completion_files:
            for command in ("group", "route", "proxy", "mode"):
                self.assertIn(command, completion)
            for subcommand in (
                "list",
                "show",
                "select",
                "pin",
                "unpin",
                "pick",
                "test",
                "import",
                "use",
                "remove",
            ):
                self.assertIn(subcommand, completion)
            for value in ("tun", "proxy", "inherit"):
                self.assertIn(value, completion)
            self.assertNotIn("node:Manage", completion)
            self.assertNotIn(' -a "node"', completion)
            self.assertNotIn("dns:Configure", completion)
            self.assertNotIn(' -a "dns"', completion)

    def test_readmes_only_document_current_cli_surface(self):
        documentation = "\n".join(
            (ROOT / path).read_text()
            for path in ("README.md", "README.ru.md")
        )

        self.assertIn("mihomoctl route pick", documentation)
        self.assertIn("mihomoctl group select", documentation)
        self.assertIn("mihomoctl proxy test", documentation)
        self.assertIn("mihomoctl proxy import", documentation)
        self.assertIn("mihomoctl sub list", documentation)
        for value in ("tun", "proxy", "inherit"):
            self.assertIn(f"mihomoctl mode {value}", documentation)
        self.assertNotIn("mihomoctl node ", documentation)
        self.assertNotIn("mihomoctl dns ", documentation)

    def test_installer_uses_working_raw_url(self):
        installer = (ROOT / "install.sh").read_text()
        makefile = (ROOT / "Makefile").read_text()
        self.assertIn("raw.githubusercontent.com/MrJefter/mihomoctl/master", installer)
        self.assertNotIn("$REPO/raw/master", installer)
        self.assertIn(".mihomo.previous", installer)
        self.assertIn("incompatible with the active config", installer)
        self.assertIn("state.json.legacy", installer)
        self.assertIn("state.json.legacy", makefile)

    def test_destdir_install_contains_importable_module(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(
                ["make", "install", f"DESTDIR={directory}"],
                cwd=ROOT,
                check=True,
                stdout=subprocess.DEVNULL,
            )
            prefix = Path(directory) / "usr/local"
            self.assertTrue((prefix / "bin/mihomoctl").exists())
            self.assertTrue((prefix / "bin/mihomoctl.py").exists())
            self.assertTrue((prefix / "sbin/mihomo-update-config").exists())


if __name__ == "__main__":
    unittest.main()
