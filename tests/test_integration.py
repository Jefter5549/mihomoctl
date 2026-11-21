#!/usr/bin/env python3
"""Sandboxed integration tests for the native Mihomo control model."""

import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import mihomoctl as mc


ROOT = Path(__file__).resolve().parent.parent


def subscription_config():
    """A secret-free YAML fixture matching the user's real group topology."""
    return {
        "mixed-port": 17890,
        "allow-lan": True,
        "mode": "rule",
        "ipv6": True,
        "log-level": "warning",
        "profile": {"store-selected": False, "store-fake-ip": False},
        "tun": {
            "enable": False,
            "stack": "system",
            "strict-route": True,
            "dns-hijack": ["tcp://any:53"],
        },
        "dns": {
            "enable": True,
            "enhanced-mode": "redir-host",
            "nameserver": ["https://resolver.example/dns-query"],
        },
        "proxies": [
            {
                "name": "node-1",
                "type": "ss",
                "server": "one.invalid",
                "port": 443,
                "cipher": "aes-256-gcm",
                "password": "fixture-only",
            },
            {
                "name": "node-2",
                "type": "trojan",
                "server": "two.invalid",
                "port": 443,
                "password": "fixture-only",
            },
            {
                "name": "node-3",
                "type": "ss",
                "server": "three.invalid",
                "port": 443,
                "cipher": "aes-256-gcm",
                "password": "fixture-only",
            },
            {
                "name": "node-4",
                "type": "trojan",
                "server": "four.invalid",
                "port": 443,
                "password": "fixture-only",
            },
        ],
        "proxy-groups": [
            {"name": "PROXY", "type": "select", "hidden": True, "proxies": ["VPN"]},
            {
                "name": "VPN",
                "type": "select",
                "proxies": ["Auto", "Manual", "WL Auto", "WL Manual", "REJECT"],
            },
            {
                "name": "Auto",
                "type": "url-test",
                "hidden": True,
                "proxies": ["node-1", "node-2", "node-3", "node-4"],
                "url": "https://www.gstatic.com/generate_204",
                "interval": 300,
            },
            {
                "name": "Manual",
                "type": "select",
                "proxies": ["node-1", "node-2", "node-3", "node-4"],
            },
            {
                "name": "WL Auto",
                "type": "fallback",
                "hidden": True,
                "proxies": ["node-1", "node-2"],
                "url": "https://www.gstatic.com/generate_204",
                "interval": 300,
            },
            {
                "name": "WL Manual",
                "type": "select",
                "proxies": ["node-1", "node-2"],
            },
        ],
        "rules": ["MATCH,PROXY"],
    }


def runtime_graph():
    return {
        "PROXY": {
            "name": "PROXY",
            "type": "Selector",
            "all": ["VPN"],
            "now": "VPN",
            "hidden": True,
        },
        "VPN": {
            "name": "VPN",
            "type": "Selector",
            "all": ["Auto", "Manual", "WL Auto", "WL Manual", "REJECT"],
            "now": "Auto",
            "hidden": False,
        },
        "Auto": {
            "name": "Auto",
            "type": "URLTest",
            "all": ["node-1", "node-2", "node-3", "node-4"],
            "now": "node-2",
            "fixed": "",
            "hidden": True,
        },
        "Manual": {
            "name": "Manual",
            "type": "Selector",
            "all": ["node-1", "node-2", "node-3", "node-4"],
            "now": "node-1",
            "hidden": False,
        },
        "WL Auto": {
            "name": "WL Auto",
            "type": "Fallback",
            "all": ["node-1", "node-2"],
            "now": "node-1",
            "fixed": "",
            "hidden": True,
        },
        "WL Manual": {
            "name": "WL Manual",
            "type": "Selector",
            "all": ["node-1", "node-2"],
            "now": "node-1",
            "hidden": False,
        },
    }


class FakeController:
    """Small in-memory implementation of the controller endpoints the CLI uses."""

    def __init__(self, groups=None, mode="rule", rules=None):
        self.groups = copy.deepcopy(groups or runtime_graph())
        self.mode = mode
        self.rules = copy.deepcopy(rules or [{"proxy": "PROXY"}])
        self.mutations = []

    @staticmethod
    def _name(path, prefix):
        return urllib.parse.unquote(path[len(prefix):])

    def __call__(self, method, path, body=None, timeout=8):
        if method == "GET" and path == "/version":
            return {"version": "v1.19.28"}
        if method == "GET" and path == "/group":
            return {"proxies": copy.deepcopy(list(self.groups.values()))}
        if method == "GET" and path.startswith("/group/"):
            name = self._name(path, "/group/")
            return copy.deepcopy(self.groups[name])
        if method == "GET" and path == "/configs":
            return {"mode": self.mode, "mixed-port": 17890, "tun": {"enable": False}}
        if method == "GET" and path == "/rules":
            return {"rules": copy.deepcopy(self.rules)}
        if method == "PUT" and path.startswith("/proxies/"):
            name = self._name(path, "/proxies/")
            member = body["name"]
            group = self.groups[name]
            if member not in mc.group_members(group):
                raise urllib.error.HTTPError(path, 400, "member missing", {}, None)
            group_type = mc.group_type(group)
            if group_type in mc.SELECTOR_GROUP_TYPES:
                group["now"] = member
            elif group_type in mc.PINNABLE_GROUP_TYPES:
                group["fixed"] = member
            else:
                raise urllib.error.HTTPError(path, 400, "not selectable", {}, None)
            self.mutations.append(("PUT", name, member))
            return None
        if method == "DELETE" and path.startswith("/proxies/"):
            name = self._name(path, "/proxies/")
            self.groups[name]["fixed"] = ""
            self.mutations.append(("DELETE", name, None))
            return None
        raise AssertionError(f"unexpected controller call: {method} {path} {body}")


class SandboxMixin:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mihomoctl-integration-")
        self.root = Path(self.temp.name)
        self.etc = self.root / "etc"
        self.var = self.root / "var"
        self.etc.mkdir()
        self.var.mkdir()
        self.base = self.etc / "base.yaml"
        self.config = self.etc / "config.yaml"
        self.capture_mode = self.etc / "capture-mode"
        self.sub_url = self.etc / "sub.url"
        self.original_paths = {
            "ETC": mc.ETC,
            "VAR": mc.VAR,
            "BASE_CFG": mc.BASE_CFG,
            "CFG": mc.CFG,
            "CAPTURE_MODE": mc.CAPTURE_MODE,
            "SUB_URL": mc.SUB_URL,
        }
        mc.ETC = self.etc
        mc.VAR = self.var
        mc.BASE_CFG = self.base
        mc.CFG = self.config
        mc.CAPTURE_MODE = self.capture_mode
        mc.SUB_URL = self.sub_url
        mc.save_yaml(self.base, subscription_config())

    def tearDown(self):
        for name, value in self.original_paths.items():
            setattr(mc, name, value)
        self.temp.cleanup()


class TestNativeConfigLifecycle(SandboxMixin, unittest.TestCase):
    @patch("mihomoctl.validate_config")
    @patch("mihomoctl.need_root")
    def test_generation_preserves_complete_subscription_semantics(
        self, _mock_root, mock_validate
    ):
        mc.generate_config()
        generated = mc.load_yaml(self.config)
        base = subscription_config()

        for key, value in base.items():
            self.assertEqual(generated[key], value, key)
        self.assertEqual(generated["external-controller"], "127.0.0.1:9090")
        self.assertTrue(generated["secret"])
        self.assertFalse(generated["profile"]["store-selected"])
        mock_validate.assert_called_once()

    @patch("mihomoctl.validate_config")
    @patch("mihomoctl.need_root")
    def test_explicit_capture_override_changes_only_tun_enable(
        self, _mock_root, _mock_validate
    ):
        self.capture_mode.write_text("tun\n", encoding="utf-8")

        mc.generate_config()
        generated = mc.load_yaml(self.config)
        base = subscription_config()

        self.assertTrue(generated["tun"]["enable"])
        for key, value in base["tun"].items():
            if key != "enable":
                self.assertEqual(generated["tun"][key], value, key)
        for key, value in base.items():
            if key != "tun":
                self.assertEqual(generated[key], value, key)
        self.assertEqual(self.capture_mode.read_text(encoding="utf-8"), "tun\n")

    @patch("mihomoctl.validate_config")
    @patch("mihomoctl.need_root")
    def test_generation_repairs_fake_ip_route_blackhole_without_changing_base(
        self, _mock_root, _mock_validate
    ):
        base = subscription_config()
        base["tun"].update({
            "enable": True,
            "auto-route": True,
            "route-exclude-address": [
                "10.0.0.0/8",
                "198.18.0.0/15",
                "192.168.0.0/16",
            ],
        })
        base["dns"].update({
            "enable": True,
            "enhanced-mode": "fake-ip",
            "fake-ip-range": "198.18.0.1/16",
        })
        mc.save_yaml(self.base, base)
        raw_base = self.base.read_text(encoding="utf-8")

        mc.generate_config()
        generated = mc.load_yaml(self.config)

        self.assertEqual(self.base.read_text(encoding="utf-8"), raw_base)
        self.assertEqual(
            generated["tun"]["route-exclude-address"],
            ["10.0.0.0/8", "198.19.0.0/16", "192.168.0.0/16"],
        )
        self.assertEqual(generated["dns"]["fake-ip-range"], "198.18.0.1/16")

    @patch("mihomoctl.validate_config")
    @patch("mihomoctl.need_root")
    def test_legacy_state_file_has_no_effect_on_generated_config(
        self, _mock_root, _mock_validate
    ):
        legacy = {
            "mode": "tun",
            "group": "VPN",
            "node": "Auto",
            "dns": {"nameservers": ["203.0.113.53"]},
        }
        (self.var / "state.json").write_text(
            json.dumps(legacy), encoding="utf-8"
        )

        mc.generate_config()
        generated = mc.load_yaml(self.config)

        self.assertFalse(generated["tun"]["enable"])
        self.assertEqual(generated["tun"]["stack"], "system")
        self.assertEqual(
            generated["dns"]["nameserver"],
            ["https://resolver.example/dns-query"],
        )
        self.assertNotIn("default-selected", json.dumps(generated))

    @patch("mihomoctl.validate_config")
    def test_subscription_install_keeps_raw_base_and_native_group_graph(
        self, _mock_validate
    ):
        data = subscription_config()
        content = mc.dump_yaml(data)

        mc.install_subscription(content, data, controller_secret="local-secret")

        self.assertEqual(self.base.read_text(encoding="utf-8"), content)
        generated = mc.load_yaml(self.config)
        self.assertEqual(generated["proxy-groups"], data["proxy-groups"])
        self.assertEqual(generated["rules"], data["rules"])
        self.assertEqual(generated["profile"]["store-selected"], False)
        self.assertEqual(generated["secret"], "local-secret")


class TestNativeRuntimeWorkflow(unittest.TestCase):
    def test_route_pick_manual_updates_each_selector_edge_deepest_first(self):
        controller = FakeController()
        output = io.StringIO()
        with patch.object(mc, "http_json", side_effect=controller), patch.object(
            mc, "fzf_select_value", side_effect=["Manual", "node-4"]
        ), redirect_stdout(output):
            mc.cmd_route_pick(Namespace(root="PROXY"))

        self.assertEqual(
            controller.mutations,
            [("PUT", "Manual", "node-4"), ("PUT", "VPN", "Manual")],
        )
        self.assertEqual(controller.groups["VPN"]["now"], "Manual")
        self.assertEqual(controller.groups["Manual"]["now"], "node-4")
        self.assertIn("PROXY -> VPN -> Manual -> node-4", output.getvalue())

    def test_route_pick_auto_switches_parent_without_pinning_auto(self):
        groups = runtime_graph()
        groups["VPN"]["now"] = "Manual"
        controller = FakeController(groups=groups)
        output = io.StringIO()
        with patch.object(mc, "http_json", side_effect=controller), patch.object(
            mc, "fzf_select_value", return_value="Auto"
        ), redirect_stdout(output):
            mc.cmd_route_pick(Namespace(root="PROXY"))

        self.assertEqual(controller.mutations, [("PUT", "VPN", "Auto")])
        self.assertEqual(controller.groups["Auto"]["fixed"], "")
        self.assertIn("PROXY -> VPN -> Auto -> node-2", output.getvalue())

    def test_group_pin_and_unpin_use_core_owned_fixed_state(self):
        controller = FakeController()
        with patch.object(mc, "http_json", side_effect=controller):
            mc.cmd_group_pin(Namespace(group="Auto", member="node-4"))
            self.assertEqual(controller.groups["Auto"]["fixed"], "node-4")
            mc.cmd_group_unpin(Namespace(group="Auto"))

        self.assertEqual(controller.groups["Auto"]["fixed"], "")
        self.assertEqual(
            controller.mutations,
            [("PUT", "Auto", "node-4"), ("DELETE", "Auto", None)],
        )

    def test_visible_list_hides_service_groups_but_all_reveals_them(self):
        controller = FakeController()
        visible = io.StringIO()
        all_groups = io.StringIO()
        with patch.object(mc, "http_json", side_effect=controller):
            with redirect_stdout(visible):
                mc.cmd_group_list(Namespace(all=False))
            with redirect_stdout(all_groups):
                mc.cmd_group_list(Namespace(all=True))

        self.assertIn("VPN", visible.getvalue())
        self.assertIn("Manual", visible.getvalue())
        visible_lines = [line.strip() for line in visible.getvalue().splitlines()]
        self.assertFalse(any(line.startswith("PROXY ->") for line in visible_lines))
        self.assertFalse(any(line.startswith("Auto ->") for line in visible_lines))
        self.assertIn("PROXY -> VPN", all_groups.getvalue())
        self.assertIn("Auto -> node-2", all_groups.getvalue())

    def test_route_status_uses_runtime_rules_and_never_legacy_state(self):
        controller = FakeController(
            rules=[
                {"proxy": "PROXY"},
                {"proxy": "PROXY"},
                {"proxy": "ignored", "extra": {"disabled": True}},
            ]
        )
        output = io.StringIO()
        with patch.object(mc, "http_json", side_effect=controller), redirect_stdout(
            output
        ):
            mc.cmd_route_status(Namespace(roots=[]))

        rendered = output.getvalue()
        self.assertEqual(rendered.count("PROXY -> VPN -> Auto -> node-2"), 1)
        self.assertNotIn("group:", rendered)
        self.assertNotIn("node:", rendered)


class TestCLIEntry(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "src/mihomoctl"), *args],
            capture_output=True,
            text=True,
            timeout=5,
        )

    def test_top_level_help_exposes_native_commands(self):
        result = self.run_cli("--help")
        self.assertEqual(result.returncode, 0)
        for command in ("group", "route", "proxy", "mode"):
            self.assertIn(command, result.stdout)
        self.assertNotIn("node", result.stdout)
        self.assertNotIn("dns", result.stdout)

    def test_native_subcommand_help_is_available(self):
        for command in ("group", "route", "proxy", "mode"):
            with self.subTest(command=command):
                result = self.run_cli(command, "--help")
                self.assertEqual(result.returncode, 0)

    def test_removed_node_command_is_rejected(self):
        result = self.run_cli("node", "pick")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid choice", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
