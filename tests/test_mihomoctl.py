#!/usr/bin/env python3
"""Unit tests for the native Mihomo runtime graph and config lifecycle."""

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, call, patch

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import mihomoctl


def runtime_groups():
    """Sanitized form of the user's nested subscription runtime graph."""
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
            "all": ["wl-1", "wl-2"],
            "now": "wl-1",
            "fixed": "",
            "hidden": True,
        },
        "WL Manual": {
            "name": "WL Manual",
            "type": "Selector",
            "all": ["wl-1", "wl-2"],
            "now": "wl-1",
            "hidden": False,
        },
    }


class TestExitCodes(unittest.TestCase):
    def test_exit_codes_are_distinct(self):
        values = {
            mihomoctl.EXIT_OK,
            mihomoctl.EXIT_GENERAL,
            mihomoctl.EXIT_NOT_FOUND,
            mihomoctl.EXIT_API_DOWN,
            mihomoctl.EXIT_AUTH_FAILED,
            mihomoctl.EXIT_INVALID_INPUT,
            mihomoctl.EXIT_DEPENDENCY,
        }
        self.assertEqual(len(values), 7)

    def test_die_uses_requested_code(self):
        with self.assertRaises(SystemExit) as context:
            mihomoctl.die("broken", mihomoctl.EXIT_INVALID_INPUT)
        self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)

    @patch("mihomoctl.os.geteuid", return_value=1000)
    def test_need_root_rejects_unprivileged_user(self, _mock_euid):
        with self.assertRaises(SystemExit) as context:
            mihomoctl.need_root("testing")
        self.assertEqual(context.exception.code, mihomoctl.EXIT_DEPENDENCY)


class TestYamlAndNativeConfig(unittest.TestCase):
    def test_yaml_roundtrip_preserves_unicode(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            source = {"proxy-groups": [{"name": "VPN test", "type": "select"}]}
            mihomoctl.save_yaml(path, source)
            self.assertEqual(mihomoctl.load_yaml(path), source)

    def test_load_yaml_rejects_missing_and_non_mapping_documents(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.yaml"
            with self.assertRaises(SystemExit) as context:
                mihomoctl.load_yaml(missing)
            self.assertEqual(context.exception.code, mihomoctl.EXIT_NOT_FOUND)

            invalid = Path(directory) / "list.yaml"
            invalid.write_text("- item\n", encoding="utf-8")
            with self.assertRaises(SystemExit) as context:
                mihomoctl.load_yaml(invalid)
            self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)

    def test_build_config_only_injects_controller_settings(self):
        base = {
            "mixed-port": 17890,
            "allow-lan": True,
            "mode": "global",
            "ipv6": True,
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
            "proxy-groups": [
                {"name": "VPN", "type": "select", "proxies": ["Auto", "Manual"]}
            ],
            "rules": ["MATCH,VPN"],
        }
        original = copy.deepcopy(base)

        result = mihomoctl.build_config(base, "local-secret")

        self.assertEqual(base, original, "build_config must not mutate the subscription")
        self.assertEqual(result["external-controller"], "127.0.0.1:9090")
        self.assertEqual(result["secret"], "local-secret")
        for key, value in original.items():
            self.assertEqual(result[key], value, key)
        self.assertFalse(result["profile"]["store-selected"])

    def test_build_config_replaces_only_deployment_owned_controller_values(self):
        base = {
            "external-controller": "0.0.0.0:9999",
            "secret": "subscription-secret",
            "mode": "rule",
        }
        result = mihomoctl.build_config(base, "local-secret")
        self.assertEqual(result["external-controller"], "127.0.0.1:9090")
        self.assertEqual(result["secret"], "local-secret")
        self.assertEqual(result["mode"], "rule")


class TestCaptureModeConfig(unittest.TestCase):
    def test_capture_mode_file_supports_inherit_tun_and_proxy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture-mode"
            with patch.object(mihomoctl, "CAPTURE_MODE", path):
                self.assertIsNone(mihomoctl.read_capture_mode())
                path.write_text("tun\n", encoding="utf-8")
                self.assertEqual(mihomoctl.read_capture_mode(), "tun")
                path.write_text("proxy\n", encoding="utf-8")
                self.assertEqual(mihomoctl.read_capture_mode(), "proxy")

    def test_invalid_or_symlink_capture_mode_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "capture-mode"
            with patch.object(mihomoctl, "CAPTURE_MODE", path):
                path.write_text("global\n", encoding="utf-8")
                with self.assertRaises(SystemExit) as context:
                    mihomoctl.read_capture_mode()
                self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)

                path.unlink()
                target = root / "target"
                target.write_text("tun\n", encoding="utf-8")
                path.symlink_to(target)
                with self.assertRaises(SystemExit) as context:
                    mihomoctl.read_capture_mode()
                self.assertEqual(context.exception.code, mihomoctl.EXIT_GENERAL)

    def test_capture_override_changes_only_tun_enable(self):
        base = {
            "mode": "rule",
            "mixed-port": 17890,
            "ipv6": True,
            "tun": {
                "enable": False,
                "stack": "system",
                "strict-route": True,
                "dns-hijack": ["any:53"],
            },
            "dns": {"enhanced-mode": "fake-ip"},
            "proxy-groups": [{"name": "VPN", "type": "select"}],
        }
        original = copy.deepcopy(base)

        tun_config = mihomoctl.build_config(base, "secret", "tun")
        proxy_config = mihomoctl.build_config(base, "secret", "proxy")

        self.assertEqual(base, original)
        self.assertTrue(tun_config["tun"]["enable"])
        self.assertFalse(proxy_config["tun"]["enable"])
        for key in ("stack", "strict-route", "dns-hijack"):
            self.assertEqual(tun_config["tun"][key], base["tun"][key])
            self.assertEqual(proxy_config["tun"][key], base["tun"][key])
        for key in ("mode", "mixed-port", "ipv6", "dns", "proxy-groups"):
            self.assertEqual(tun_config[key], base[key])
            self.assertEqual(proxy_config[key], base[key])

    def test_capture_override_can_create_tun_object_but_rejects_scalar(self):
        result = mihomoctl.build_config({"mode": "rule"}, "secret", "tun")
        self.assertEqual(result["tun"], {"enable": True})

        with self.assertRaises(SystemExit) as context:
            mihomoctl.build_config({"tun": "invalid"}, "secret", "proxy")
        self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)

    def test_fake_ip_pool_is_subtracted_from_tun_route_exclusions(self):
        base = {
            "ipv6": True,
            "tun": {
                "enable": True,
                "auto-route": True,
                "stack": "system",
                "route-exclude-address": [
                    "10.0.0.0/8",
                    "198.18.0.0/15",
                    "2001:db8::/32",
                ],
                "inet4-route-exclude-address": ["198.18.0.0/16"],
                "inet6-route-exclude-address": ["fdfe:dcba:9876::/63"],
            },
            "dns": {
                "enable": True,
                "enhanced-mode": "fake-ip",
                "fake-ip-range": "198.18.0.1/16",
                "fake-ip-range6": "fdfe:dcba:9876::1/64",
            },
        }
        original = copy.deepcopy(base)

        result = mihomoctl.build_config(base, "secret")

        self.assertEqual(base, original)
        self.assertEqual(
            result["tun"]["route-exclude-address"],
            ["10.0.0.0/8", "198.19.0.0/16", "2001:db8::/32"],
        )
        self.assertEqual(result["tun"]["inet4-route-exclude-address"], [])
        self.assertEqual(
            result["tun"]["inet6-route-exclude-address"],
            ["fdfe:dcba:9876:1::/64"],
        )
        self.assertEqual(result["tun"]["stack"], "system")
        self.assertEqual(
            mihomoctl.normalize_fake_ip_routes(copy.deepcopy(result)),
            result,
        )

    def test_custom_route_set_is_extended_to_cover_fake_ip_pool(self):
        base = {
            "tun": {
                "enable": True,
                "auto-route": True,
                "route-address": ["10.0.0.0/8"],
                "route-exclude-address": ["198.18.0.0/15"],
            },
            "dns": {
                "enable": True,
                "enhanced-mode": "fake-ip",
                "fake-ip-range": "198.18.0.1/16",
            },
        }

        result = mihomoctl.build_config(base, "secret")

        self.assertEqual(
            result["tun"]["route-address"],
            ["10.0.0.0/8", "198.18.0.0/16"],
        )
        self.assertEqual(
            result["tun"]["route-exclude-address"],
            ["198.19.0.0/16"],
        )

    def test_fake_ip_route_normalization_is_inert_without_active_tun_capture(self):
        conflict = {
            "tun": {
                "enable": True,
                "auto-route": True,
                "route-exclude-address": ["198.18.0.0/15"],
            },
            "dns": {
                "enable": True,
                "enhanced-mode": "fake-ip",
                "fake-ip-range": "198.18.0.1/16",
            },
        }
        cases = (
            ("tun disabled", {"tun": {"enable": False}}),
            ("auto-route disabled", {"tun": {"auto-route": False}}),
            ("DNS disabled", {"dns": {"enable": False}}),
            ("redir-host", {"dns": {"enhanced-mode": "redir-host"}}),
        )
        for label, replacement in cases:
            with self.subTest(label=label):
                base = copy.deepcopy(conflict)
                for section, values in replacement.items():
                    base[section].update(values)
                result = mihomoctl.build_config(base, "secret")
                self.assertEqual(
                    result["tun"]["route-exclude-address"],
                    ["198.18.0.0/15"],
                )

        proxy_result = mihomoctl.build_config(conflict, "secret", "proxy")
        self.assertFalse(proxy_result["tun"]["enable"])
        self.assertEqual(
            proxy_result["tun"]["route-exclude-address"],
            ["198.18.0.0/15"],
        )

    def test_tun_enabled_validates_native_config_shape(self):
        self.assertFalse(mihomoctl.tun_enabled({}))
        self.assertFalse(mihomoctl.tun_enabled({"tun": None}))
        self.assertTrue(mihomoctl.tun_enabled({"tun": {"enable": True}}))
        with self.assertRaises(SystemExit):
            mihomoctl.tun_enabled({"tun": {"enable": "yes"}})
        with self.assertRaises(SystemExit):
            mihomoctl.tun_enabled({"tun": "yes"})

    @patch("mihomoctl.runtime_tun_enabled", return_value=True)
    @patch("mihomoctl.http_json")
    def test_live_capture_change_uses_native_patch_only(
        self, mock_http, _mock_runtime
    ):
        mihomoctl.patch_runtime_tun(True)
        mock_http.assert_called_once_with(
            "PATCH", "/configs", {"tun": {"enable": True}}
        )

    def test_inactive_mode_writes_validated_disk_override_without_runtime_patch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "etc"
            var = root / "var"
            etc.mkdir()
            var.mkdir()
            base = etc / "base.yaml"
            config = etc / "config.yaml"
            capture = etc / "capture-mode"
            mihomoctl.save_yaml(
                base,
                {
                    "mode": "rule",
                    "tun": {"enable": False, "stack": "system"},
                    "rules": ["MATCH,DIRECT"],
                },
            )

            with patch.multiple(
                mihomoctl,
                ETC=etc,
                VAR=var,
                BASE_CFG=base,
                CFG=config,
                CAPTURE_MODE=capture,
            ), patch.object(mihomoctl, "need_root"), patch.object(
                mihomoctl, "service_is_active", return_value=False
            ), patch.object(
                mihomoctl, "get_controller_secret", return_value="secret"
            ), patch.object(
                mihomoctl, "validate_config"
            ) as validate, patch.object(
                mihomoctl, "patch_runtime_tun"
            ) as patch_runtime:
                mihomoctl.cmd_mode(Namespace(value="tun"))

            generated = mihomoctl.load_yaml(config)
            self.assertTrue(generated["tun"]["enable"])
            self.assertEqual(generated["tun"]["stack"], "system")
            self.assertEqual(capture.read_text(encoding="utf-8"), "tun\n")
            self.assertEqual(capture.stat().st_mode & 0o777, 0o600)
            validate.assert_called_once()
            patch_runtime.assert_not_called()

    def test_inherit_removes_override_and_restores_subscription_tun_value(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "etc"
            var = root / "var"
            etc.mkdir()
            var.mkdir()
            base = etc / "base.yaml"
            config = etc / "config.yaml"
            capture = etc / "capture-mode"
            mihomoctl.save_yaml(base, {"tun": {"enable": False, "stack": "system"}})
            mihomoctl.save_yaml(config, {"tun": {"enable": True, "stack": "system"}})
            capture.write_text("tun\n", encoding="utf-8")

            with patch.multiple(
                mihomoctl,
                ETC=etc,
                VAR=var,
                BASE_CFG=base,
                CFG=config,
                CAPTURE_MODE=capture,
            ), patch.object(mihomoctl, "need_root"), patch.object(
                mihomoctl, "service_is_active", return_value=False
            ), patch.object(
                mihomoctl, "get_controller_secret", return_value="secret"
            ), patch.object(mihomoctl, "validate_config"), patch.object(
                mihomoctl, "patch_runtime_tun"
            ) as patch_runtime:
                mihomoctl.cmd_mode(Namespace(value="inherit"))

            self.assertFalse(capture.exists())
            self.assertFalse(mihomoctl.load_yaml(config)["tun"]["enable"])
            patch_runtime.assert_not_called()

    def test_active_patch_failure_rolls_back_files_and_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "etc"
            var = root / "var"
            etc.mkdir()
            var.mkdir()
            base = etc / "base.yaml"
            config = etc / "config.yaml"
            capture = etc / "capture-mode"
            mihomoctl.save_yaml(base, {"tun": {"enable": False, "stack": "system"}})
            previous_config = "tun:\n  enable: false\n  stack: system\n"
            config.write_text(previous_config, encoding="utf-8")
            capture.write_text("proxy\n", encoding="utf-8")

            with patch.multiple(
                mihomoctl,
                ETC=etc,
                VAR=var,
                BASE_CFG=base,
                CFG=config,
                CAPTURE_MODE=capture,
            ), patch.object(mihomoctl, "need_root"), patch.object(
                mihomoctl, "service_is_active", return_value=True
            ), patch.object(
                mihomoctl, "runtime_tun_enabled", return_value=False
            ), patch.object(
                mihomoctl, "get_controller_secret", return_value="secret"
            ), patch.object(mihomoctl, "validate_config"), patch.object(
                mihomoctl,
                "patch_runtime_tun",
                side_effect=[RuntimeError("PATCH failed"), None],
            ) as patch_runtime:
                with self.assertRaisesRegex(RuntimeError, "PATCH failed"):
                    mihomoctl.cmd_mode(Namespace(value="tun"))

            self.assertEqual(config.read_text(encoding="utf-8"), previous_config)
            self.assertEqual(capture.read_text(encoding="utf-8"), "proxy\n")
            self.assertEqual(
                patch_runtime.call_args_list,
                [call(True), call(False)],
            )


class TestRuntimeGroupParsing(unittest.TestCase):
    @patch("mihomoctl.http_json")
    @patch("mihomoctl.wait_api")
    def test_get_groups_consumes_native_group_array(self, mock_wait, mock_http):
        mock_http.return_value = {
            "proxies": [
                {"name": "VPN", "type": "Selector", "all": ["Auto"]},
                "invalid",
                {"type": "URLTest", "all": ["node"]},
                {"name": "", "type": "Fallback", "all": ["node"]},
            ]
        }
        groups = mihomoctl.get_groups()
        self.assertEqual(list(groups), ["VPN"])
        mock_wait.assert_called_once()

    @patch("mihomoctl.http_json", return_value={"proxies": {}})
    @patch("mihomoctl.wait_api")
    def test_get_groups_rejects_non_array_payload(self, _mock_wait, _mock_http):
        with self.assertRaises(SystemExit) as context:
            mihomoctl.get_groups()
        self.assertEqual(context.exception.code, mihomoctl.EXIT_API_DOWN)

    def test_group_members_prefers_runtime_all_and_keeps_builtin_outbounds(self):
        obj = {
            "all": ["Auto", "DIRECT", "REJECT"],
            "proxies": ["legacy"],
        }
        self.assertEqual(
            mihomoctl.group_members(obj),
            ["Auto", "DIRECT", "REJECT"],
        )

    def test_empty_group_is_still_a_group(self):
        self.assertTrue(mihomoctl.is_group({"type": "Selector", "all": []}))
        self.assertTrue(mihomoctl.is_selector({"type": "Selector", "all": []}))

    def test_exact_runtime_group_types_have_distinct_controls(self):
        selector = {"type": "Selector", "all": ["x"]}
        urltest = {"type": "URLTest", "all": ["x"]}
        fallback = {"type": "Fallback", "all": ["x"]}
        loadbalance = {"type": "LoadBalance", "all": ["x"]}

        self.assertTrue(mihomoctl.is_selector(selector))
        self.assertFalse(mihomoctl.is_pinnable_group(selector))
        self.assertTrue(mihomoctl.is_pinnable_group(urltest))
        self.assertTrue(mihomoctl.is_pinnable_group(fallback))
        self.assertFalse(mihomoctl.is_selector(urltest))
        self.assertFalse(mihomoctl.is_pinnable_group(loadbalance))

    def test_hidden_groups_are_only_a_presentation_filter(self):
        groups = runtime_groups()
        visible = [name for name, _ in mihomoctl.visible_groups(groups)]
        all_names = [
            name for name, _ in mihomoctl.visible_groups(groups, include_hidden=True)
        ]
        self.assertEqual(visible, ["VPN", "Manual", "WL Manual"])
        self.assertEqual(all_names, list(groups))

    def test_member_validation_is_immediate_not_recursive(self):
        groups = runtime_groups()
        self.assertIs(
            mihomoctl.validate_group_member("VPN", "Manual", groups),
            groups["VPN"],
        )
        with self.assertRaises(SystemExit) as context:
            mihomoctl.validate_group_member("VPN", "node-1", groups)
        self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)

    def test_leaf_expansion_handles_nested_groups_duplicates_and_cycles(self):
        groups = {
            "A": {"type": "Selector", "all": ["B", "leaf-1", "DIRECT"]},
            "B": {"type": "URLTest", "all": ["leaf-1", "leaf-2", "A"]},
        }
        self.assertEqual(
            mihomoctl.get_group_leaf_proxies("A", groups),
            ["leaf-1", "leaf-2"],
        )


class TestActiveGroupResolution(unittest.TestCase):
    def test_nested_selector_and_urltest_resolve_via_runtime_now(self):
        chain, terminal = mihomoctl.active_group_resolution(
            "PROXY", runtime_groups()
        )
        self.assertEqual(chain, ["PROXY", "VPN", "Auto", "node-2"])
        self.assertIsNone(terminal)

    def test_hidden_groups_remain_in_active_path(self):
        rendered = mihomoctl.format_group_resolution(
            "PROXY", runtime_groups()["PROXY"], runtime_groups()
        )
        self.assertIn("PROXY -> VPN -> Auto -> node-2", rendered)
        self.assertIn("hidden", rendered)

    def test_pinned_and_effective_members_are_not_conflated(self):
        groups = runtime_groups()
        groups["Auto"]["fixed"] = "node-4"
        groups["Auto"]["now"] = "node-2"
        rendered = mihomoctl.format_group_resolution("Auto", groups["Auto"], groups)
        self.assertIn("pinned=node-4", rendered)
        self.assertIn("Auto -> node-2", rendered)

    def test_loadbalance_has_no_single_active_path(self):
        groups = {
            "Balanced": {
                "type": "LoadBalance",
                "all": ["node-1", "node-2"],
            }
        }
        self.assertEqual(
            mihomoctl.active_group_resolution("Balanced", groups),
            (["Balanced"], "per-request"),
        )

    def test_missing_and_inconsistent_now_edges_are_explicit(self):
        groups = {"Manual": {"type": "Selector", "all": ["node-1"]}}
        self.assertEqual(
            mihomoctl.active_group_resolution("Manual", groups),
            (["Manual"], "no-active-edge"),
        )
        groups["Manual"]["now"] = "removed-node"
        self.assertEqual(
            mihomoctl.active_group_resolution("Manual", groups),
            (["Manual", "removed-node"], "inconsistent-runtime-edge"),
        )

    def test_self_and_multi_group_cycles_are_bounded(self):
        self_cycle = {"A": {"type": "Selector", "all": ["A"], "now": "A"}}
        self.assertEqual(
            mihomoctl.active_group_resolution("A", self_cycle),
            (["A"], "cycle:A"),
        )

        cycle = {
            "A": {"type": "Selector", "all": ["B"], "now": "B"},
            "B": {"type": "Selector", "all": ["A"], "now": "A"},
        }
        self.assertEqual(
            mihomoctl.active_group_resolution("A", cycle),
            (["A", "B"], "cycle:A"),
        )


class TestNativeGroupMutations(unittest.TestCase):
    @patch("mihomoctl.http_json")
    def test_group_paths_are_percent_encoded_once(self, mock_http):
        mihomoctl.put_group_member("VPN / main", "Manual")
        mihomoctl.delete_group_pin("Auto / test")
        self.assertEqual(
            mock_http.call_args_list,
            [
                call("PUT", "/proxies/VPN%20%2F%20main", {"name": "Manual"}),
                call("DELETE", "/proxies/Auto%20%2F%20test"),
            ],
        )

    @patch("mihomoctl.get_runtime_group", return_value={"now": "Manual"})
    @patch("mihomoctl.put_group_member")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_select_changes_one_selector_edge(
        self, _mock_groups, mock_put, _mock_current
    ):
        mihomoctl.cmd_group_select(Namespace(group="VPN", member="Manual"))
        mock_put.assert_called_once_with("VPN", "Manual")

    @patch("mihomoctl.put_group_member")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_select_rejects_automatic_group_without_http(
        self, _mock_groups, mock_put
    ):
        with self.assertRaises(SystemExit) as context:
            mihomoctl.cmd_group_select(Namespace(group="Auto", member="node-1"))
        self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)
        mock_put.assert_not_called()

    @patch(
        "mihomoctl.get_runtime_group",
        return_value={"fixed": "node-4", "now": "node-2"},
    )
    @patch("mihomoctl.put_group_member")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_pin_confirms_fixed_not_effective_now(
        self, _mock_groups, mock_put, _mock_current
    ):
        mihomoctl.cmd_group_pin(Namespace(group="Auto", member="node-4"))
        mock_put.assert_called_once_with("Auto", "node-4")

    @patch("mihomoctl.get_runtime_group", return_value={"fixed": ""})
    @patch("mihomoctl.delete_group_pin")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_unpin_uses_native_delete(
        self, _mock_groups, mock_delete, _mock_current
    ):
        mihomoctl.cmd_group_unpin(Namespace(group="WL Auto"))
        mock_delete.assert_called_once_with("WL Auto")

    @patch("mihomoctl.delete_group_pin")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_unpin_rejects_selector_without_http(self, _mock_groups, mock_delete):
        with self.assertRaises(SystemExit) as context:
            mihomoctl.cmd_group_unpin(Namespace(group="VPN"))
        self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)
        mock_delete.assert_not_called()

    @patch("mihomoctl.get_runtime_group", return_value={"now": "Auto"})
    @patch("mihomoctl.put_group_member")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_select_keeps_builtin_reject_as_valid_member(
        self, _mock_groups, mock_put, _mock_current
    ):
        with self.assertRaises(SystemExit):
            # Confirmation deliberately fails, but PUT must still receive REJECT.
            mihomoctl.cmd_group_select(Namespace(group="VPN", member="REJECT"))
        mock_put.assert_called_once_with("VPN", "REJECT")


class TestRouteRoots(unittest.TestCase):
    def test_rule_roots_preserve_order_deduplicate_and_ignore_disabled(self):
        groups = runtime_groups()
        rules = [
            {"proxy": "PROXY"},
            {"proxy": "DIRECT"},
            {"proxy": "PROXY"},
            {"proxy": "Disabled", "extra": {"disabled": True}},
        ]
        self.assertEqual(
            mihomoctl.discover_route_roots(groups, {"mode": "rule"}, rules),
            ["PROXY", "DIRECT"],
        )

    def test_global_and_direct_modes_have_native_roots(self):
        groups = runtime_groups()
        self.assertEqual(
            mihomoctl.discover_route_roots(groups, {"mode": "global"}, []),
            ["GLOBAL"],
        )
        self.assertEqual(
            mihomoctl.discover_route_roots(groups, {"mode": "direct"}, []),
            ["DIRECT"],
        )

    def test_structural_roots_ignore_synthetic_global_edges(self):
        groups = runtime_groups()
        groups["GLOBAL"] = {
            "type": "Selector",
            "all": list(groups),
            "now": "PROXY",
        }
        self.assertEqual(mihomoctl.structural_route_roots(groups), ["PROXY"])

    def test_multiple_structural_roots_are_not_collapsed(self):
        groups = {
            "A": {"type": "Selector", "all": ["leaf-a"], "now": "leaf-a"},
            "B": {"type": "Selector", "all": ["leaf-b"], "now": "leaf-b"},
        }
        self.assertEqual(mihomoctl.structural_route_roots(groups), ["A", "B"])

    @patch("mihomoctl.http_json")
    def test_rules_failure_falls_back_to_structural_roots(self, mock_http):
        mock_http.side_effect = [
            {"mode": "rule"},
            urllib.error.URLError(ConnectionError("rules unavailable")),
        ]
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            roots = mihomoctl.get_route_roots(runtime_groups())
        self.assertEqual(roots, ["PROXY"])
        self.assertIn("structural roots", stderr.getvalue())


class TestRoutePlanningAndApplication(unittest.TestCase):
    @patch("mihomoctl.fzf_select_value", side_effect=["Manual", "node-4"])
    def test_route_plan_follows_nested_selectors_without_entering_auto_groups(
        self, _mock_select
    ):
        edges = mihomoctl.plan_route_selection("PROXY", runtime_groups())
        self.assertEqual(edges, [("VPN", "Manual"), ("Manual", "node-4")])

    @patch("mihomoctl.fzf_select_value", return_value="Auto")
    def test_choosing_auto_never_pins_its_leaf(self, _mock_select):
        groups = runtime_groups()
        groups["VPN"]["now"] = "Manual"
        edges = mihomoctl.plan_route_selection("PROXY", groups)
        self.assertEqual(edges, [("VPN", "Auto")])

    @patch("mihomoctl.get_runtime_group")
    @patch("mihomoctl.put_group_member")
    def test_route_edges_apply_deepest_first(self, mock_put, mock_current):
        mock_current.side_effect = [
            {"now": "node-4"},
            {"now": "Manual"},
        ]
        edges = [("VPN", "Manual"), ("Manual", "node-4")]
        mihomoctl.apply_route_selection(edges, runtime_groups())
        self.assertEqual(
            mock_put.call_args_list,
            [call("Manual", "node-4"), call("VPN", "Manual")],
        )

    @patch("mihomoctl.put_group_member")
    def test_partial_route_failure_reports_applied_edges(self, mock_put):
        mock_put.side_effect = [None, ConnectionError("second PUT failed")]
        stderr = io.StringIO()
        edges = [("VPN", "Manual"), ("Manual", "node-4")]
        with redirect_stderr(stderr), self.assertRaises(ConnectionError):
            mihomoctl.apply_route_selection(edges, runtime_groups())
        self.assertIn("Manual->node-4", stderr.getvalue())

    @patch("mihomoctl.fzf_select_value", return_value=None)
    def test_cancelled_plan_has_no_runtime_mutation(self, _mock_select):
        groups = runtime_groups()
        with patch("mihomoctl.put_group_member") as mock_put:
            with self.assertRaises(SystemExit) as context:
                mihomoctl.plan_route_selection("VPN", groups)
        self.assertEqual(context.exception.code, mihomoctl.EXIT_OK)
        mock_put.assert_not_called()


class TestProxyTesting(unittest.TestCase):
    def test_effective_proxy_uses_active_edges(self):
        self.assertEqual(
            mihomoctl.effective_leaf_proxy("PROXY", runtime_groups()),
            "node-2",
        )

    def test_per_request_group_has_no_single_effective_proxy(self):
        groups = {"LB": {"type": "LoadBalance", "all": ["a", "b"]}}
        with self.assertRaises(SystemExit) as context:
            mihomoctl.effective_leaf_proxy("LB", groups)
        self.assertEqual(context.exception.code, mihomoctl.EXIT_NOT_FOUND)

    @patch("mihomoctl.http_json", return_value={"delay": 17})
    def test_latency_endpoint_encodes_unicode_and_slashes(self, mock_http):
        self.assertEqual(mihomoctl.test_proxy_latency("node / test"), 17)
        path = mock_http.call_args.args[1]
        self.assertTrue(path.startswith("/proxies/node%20%2F%20test/delay?"))


class TestFzfSelection(unittest.TestCase):
    @patch("mihomoctl.shutil.which", return_value="/usr/bin/fzf")
    @patch("mihomoctl.subprocess.run")
    def test_fzf_returns_exact_value(self, mock_run, _mock_which):
        mock_run.return_value = MagicMock(stdout="  Manual  (Selector)\n")
        selected = mihomoctl.fzf_select_value(
            [("  Manual  (Selector)", "Manual")],
            "group> ",
        )
        self.assertEqual(selected, "Manual")

    @patch("mihomoctl.shutil.which", return_value=None)
    @patch("builtins.input", return_value="2")
    def test_numbered_fallback(self, _mock_input, _mock_which):
        self.assertEqual(mihomoctl.fzf_select(["a", "b"], "test> "), "b")


class TestSafeWritesAndRollback(unittest.TestCase):
    def test_invalid_generated_config_keeps_last_known_good(self):
        with tempfile.TemporaryDirectory() as directory:
            etc = Path(directory)
            config = etc / "config.yaml"
            config.write_text("last-known-good\n", encoding="utf-8")
            with patch.multiple(mihomoctl, ETC=etc, CFG=config), patch.object(
                mihomoctl,
                "validate_config",
                side_effect=subprocess.CalledProcessError(1, "mihomo -t"),
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    mihomoctl.install_generated_config({"mode": "rule"})
            self.assertEqual(config.read_text(encoding="utf-8"), "last-known-good\n")

    def test_invalid_subscription_keeps_base_and_config(self):
        with tempfile.TemporaryDirectory() as directory:
            etc = Path(directory)
            base = etc / "base.yaml"
            config = etc / "config.yaml"
            base.write_text("old-base\n", encoding="utf-8")
            config.write_text("old-config\n", encoding="utf-8")
            with patch.multiple(
                mihomoctl,
                ETC=etc,
                BASE_CFG=base,
                CFG=config,
                CAPTURE_MODE=etc / "capture-mode",
            ), patch.object(
                mihomoctl,
                "validate_config",
                side_effect=subprocess.CalledProcessError(1, "mihomo -t"),
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    mihomoctl.install_subscription(
                        "proxies: []\n",
                        {"proxies": []},
                        controller_secret="test-secret",
                    )
            self.assertEqual(base.read_text(encoding="utf-8"), "old-base\n")
            self.assertEqual(config.read_text(encoding="utf-8"), "old-config\n")

    def test_second_replace_failure_rolls_back_base(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "etc"
            var = root / "var"
            etc.mkdir()
            var.mkdir()
            base = etc / "base.yaml"
            config = etc / "config.yaml"
            base.write_text("old-base\n", encoding="utf-8")
            config.write_text("old-config\n", encoding="utf-8")
            real_replace = os.replace
            replace_count = 0

            def fail_second_replace(source, target):
                nonlocal replace_count
                replace_count += 1
                if replace_count == 2:
                    raise OSError("simulated config replace failure")
                return real_replace(source, target)

            with patch.multiple(
                mihomoctl,
                ETC=etc,
                VAR=var,
                BASE_CFG=base,
                CFG=config,
                CAPTURE_MODE=etc / "capture-mode",
            ), patch.object(mihomoctl, "validate_config"), patch.object(
                mihomoctl.os, "replace", side_effect=fail_second_replace
            ):
                with self.assertRaisesRegex(OSError, "simulated"):
                    mihomoctl.install_subscription(
                        "proxies: []\n",
                        {"proxies": []},
                        controller_secret="test-secret",
                    )

            self.assertEqual(base.read_text(encoding="utf-8"), "old-base\n")
            self.assertEqual(config.read_text(encoding="utf-8"), "old-config\n")

    def test_failed_runtime_reload_restores_subscription_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "etc"
            var = root / "var"
            etc.mkdir()
            var.mkdir()
            sub_url = etc / "sub.url"
            base = etc / "base.yaml"
            config = etc / "config.yaml"
            secret = var / "controller.secret"
            sub_url.write_text("https://example.com/sub\n", encoding="utf-8")
            base.write_text("old-base\n", encoding="utf-8")
            config.write_text("old-config\n", encoding="utf-8")
            secret.write_text("old-secret\n", encoding="utf-8")

            response = MagicMock()
            response.read.return_value = b"proxies: []\n"
            response.__enter__ = MagicMock(return_value=response)
            response.__exit__ = MagicMock(return_value=False)

            def commit_new_files(_content, _data):
                base.write_text("new-base\n", encoding="utf-8")
                config.write_text("new-config\n", encoding="utf-8")
                secret.write_text("new-secret\n", encoding="utf-8")

            with patch.multiple(
                mihomoctl,
                ETC=etc,
                VAR=var,
                SUB_URL=sub_url,
                BASE_CFG=base,
                CFG=config,
                CAPTURE_MODE=etc / "capture-mode",
            ), patch.object(mihomoctl, "need_root"), patch.object(
                mihomoctl.urllib.request, "urlopen", return_value=response
            ), patch.object(
                mihomoctl, "service_is_active", return_value=True
            ), patch.object(
                mihomoctl, "install_subscription", side_effect=commit_new_files
            ), patch.object(
                mihomoctl,
                "reload_runtime_config",
                side_effect=[RuntimeError("reload failed"), None],
            ) as reload_config:
                with self.assertRaisesRegex(RuntimeError, "reload failed"):
                    mihomoctl.cmd_sub_update(None)

            self.assertEqual(base.read_text(encoding="utf-8"), "old-base\n")
            self.assertEqual(config.read_text(encoding="utf-8"), "old-config\n")
            self.assertEqual(secret.read_text(encoding="utf-8"), "old-secret\n")
            self.assertEqual(reload_config.call_count, 2)

    def test_subscription_update_does_not_start_or_reload_inactive_core(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "etc"
            var = root / "var"
            etc.mkdir()
            var.mkdir()
            sub_url = etc / "sub.url"
            sub_url.write_text("https://example.com/sub\n", encoding="utf-8")

            response = MagicMock()
            response.read.return_value = b"proxies: []\n"
            response.__enter__ = MagicMock(return_value=response)
            response.__exit__ = MagicMock(return_value=False)

            with patch.multiple(
                mihomoctl,
                ETC=etc,
                VAR=var,
                SUB_URL=sub_url,
                BASE_CFG=etc / "base.yaml",
                CFG=etc / "config.yaml",
                CAPTURE_MODE=etc / "capture-mode",
            ), patch.object(mihomoctl, "need_root"), patch.object(
                mihomoctl.urllib.request, "urlopen", return_value=response
            ), patch.object(
                mihomoctl, "service_is_active", return_value=False
            ), patch.object(
                mihomoctl, "install_subscription"
            ) as install_subscription, patch.object(
                mihomoctl, "reload_runtime_config"
            ) as reload_config:
                mihomoctl.cmd_sub_update(None)

            install_subscription.assert_called_once()
            reload_config.assert_not_called()

    def test_timer_failure_restores_previous_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            var = root / "var"
            var.mkdir()
            timer = root / "mihomo-update.timer"
            original = "[Timer]\nOnUnitActiveSec=6h\n"
            timer.write_text(original, encoding="utf-8")

            with patch.multiple(mihomoctl, VAR=var, TIMER_UNIT=timer), patch.object(
                mihomoctl, "need_root"
            ), patch.object(
                mihomoctl, "fzf_select_value", return_value="2h"
            ), patch.object(
                mihomoctl.subprocess,
                "run",
                side_effect=[
                    MagicMock(returncode=0),
                    MagicMock(returncode=0),
                    subprocess.CalledProcessError(1, "timer restart"),
                    MagicMock(returncode=0),
                    MagicMock(returncode=0),
                ],
            ):
                with self.assertRaises(SystemExit) as context:
                    mihomoctl.cmd_sub_cycle(None)

            self.assertEqual(context.exception.code, mihomoctl.EXIT_GENERAL)
            self.assertEqual(timer.read_text(encoding="utf-8"), original)


class TestSubscriptionURLValidation(unittest.TestCase):
    @patch("mihomoctl.urllib.request.urlopen")
    def test_valid_url_returns_status(self, mock_urlopen):
        response = MagicMock(status=200)
        response.__enter__ = MagicMock(return_value=response)
        response.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = response
        self.assertEqual(
            mihomoctl.validate_sub_url("https://example.com/sub"),
            (True, "HTTP 200"),
        )

    @patch("mihomoctl.urllib.request.urlopen")
    def test_404_is_rejected(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "https://example.com", 404, "Not Found", {}, None
        )
        ok, message = mihomoctl.validate_sub_url("https://example.com/sub")
        self.assertFalse(ok)
        self.assertEqual(message, "HTTP 404")

    @patch("mihomoctl.urllib.request.urlopen")
    def test_head_not_allowed_falls_back_to_ranged_get(self, mock_urlopen):
        response = MagicMock(status=200)
        response.__enter__ = MagicMock(return_value=response)
        response.__exit__ = MagicMock(return_value=False)
        mock_urlopen.side_effect = [
            urllib.error.HTTPError(
                "https://example.com", 405, "Method Not Allowed", {}, None
            ),
            response,
        ]
        self.assertEqual(
            mihomoctl.validate_sub_url("https://example.com/sub"),
            (True, "HTTP 200"),
        )
        fallback_request = mock_urlopen.call_args_list[1].args[0]
        self.assertEqual(fallback_request.method, "GET")
        self.assertEqual(fallback_request.headers["Range"], "bytes=0-0")

    @patch("mihomoctl.urllib.request.urlopen", side_effect=ConnectionError("offline"))
    def test_network_error_is_returned_without_throwing(self, _mock_urlopen):
        ok, message = mihomoctl.validate_sub_url("https://example.com/sub")
        self.assertFalse(ok)
        self.assertIn("offline", message)


class TestControllerSecurity(unittest.TestCase):
    def test_secret_is_persistent_and_private(self):
        with tempfile.TemporaryDirectory() as directory:
            var = Path(directory)
            with patch.object(mihomoctl, "VAR", var):
                first = mihomoctl.get_controller_secret(create=True)
                second = mihomoctl.get_controller_secret(create=True)

            secret_path = var / "controller.secret"
            self.assertEqual(first, second)
            self.assertGreaterEqual(len(first), 32)
            self.assertEqual(secret_path.stat().st_mode & 0o777, 0o640)

    def test_secret_reader_does_not_follow_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target"
            target.write_text("must-not-be-used", encoding="utf-8")
            (root / "controller.secret").symlink_to(target)
            with patch.object(mihomoctl, "VAR", root):
                self.assertEqual(mihomoctl.get_controller_secret(create=False), "")

    @patch("mihomoctl.urllib.request.urlopen")
    @patch("mihomoctl.get_controller_secret", return_value="api-secret")
    def test_http_json_sends_bearer_token(self, _mock_secret, mock_urlopen):
        response = MagicMock()
        response.read.return_value = b'{"version": "test"}'
        response.__enter__ = MagicMock(return_value=response)
        response.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = response

        mihomoctl.http_json("GET", "/version")

        request = mock_urlopen.call_args.args[0]
        self.assertEqual(
            request.unredirected_hdrs["Authorization"],
            "Bearer api-secret",
        )

    @patch("mihomoctl.urllib.request.urlopen")
    @patch("mihomoctl.get_controller_secret")
    def test_remote_controller_is_rejected_without_reading_local_token(
        self, mock_secret, mock_urlopen
    ):
        with patch.object(mihomoctl, "CONTROLLER", "https://remote.example"):
            with self.assertRaises(SystemExit) as context:
                mihomoctl.http_json("GET", "/version")

        self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)
        mock_secret.assert_not_called()
        mock_urlopen.assert_not_called()

    def test_subscription_url_redaction_never_exposes_path_or_query(self):
        redacted = mihomoctl.redact_url(
            "https://sub.example.com/secret-token?key=also-secret"
        )
        self.assertEqual(redacted, "https://sub.example.com/…")
        self.assertNotIn("secret", redacted)


class TestRulesRemove(unittest.TestCase):
    def test_remove_deletes_only_named_overlay_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "mihomo"
            etc.mkdir()
            overlay = etc / "extra-rules.yaml"
            overlay.write_text(
                "rules:\n"
                "- DOMAIN,example.com,DIRECT\n"
                "- GEOSITE,openai,DIRECT\n"
                "- IP-CIDR,203.0.113.0/24,DIRECT,no-resolve\n",
                encoding="utf-8",
            )

            with patch.object(mihomoctl, "ETC", etc), \
                    patch.object(mihomoctl, "VAR", root / "var"), \
                    patch.object(mihomoctl, "need_root"), \
                    patch.object(mihomoctl, "_apply_extra_rules_change") as refresh:
                mihomoctl.cmd_rules_remove(
                    Namespace(rules=["GEOSITE,openai,DIRECT"])
                )

            self.assertEqual(
                mihomoctl.load_yaml(overlay)["rules"],
                [
                    "DOMAIN,example.com,DIRECT",
                    "IP-CIDR,203.0.113.0/24,DIRECT,no-resolve",
                ],
            )
            refresh.assert_called_once_with()

    def test_remove_unknown_rule_does_not_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            etc = root / "mihomo"
            etc.mkdir()
            overlay = etc / "extra-rules.yaml"
            original = "rules:\n- DOMAIN,example.com,DIRECT\n"
            overlay.write_text(original, encoding="utf-8")

            with patch.object(mihomoctl, "ETC", etc), \
                    patch.object(mihomoctl, "VAR", root / "var"), \
                    patch.object(mihomoctl, "need_root"), \
                    patch.object(mihomoctl, "_apply_extra_rules_change") as refresh:
                mihomoctl.cmd_rules_remove(
                    Namespace(rules=["GEOSITE,openai,DIRECT"])
                )

            self.assertEqual(overlay.read_text(encoding="utf-8"), original)
            refresh.assert_not_called()


class TestWaitApiAndCliErrors(unittest.TestCase):
    @patch("mihomoctl.http_json", return_value={"version": "v1.19.28"})
    def test_wait_api_returns_version(self, _mock_http):
        self.assertEqual(
            mihomoctl.wait_api(timeout=1),
            {"version": "v1.19.28"},
        )

    @patch("mihomoctl.time.sleep")
    @patch("mihomoctl.time.time", side_effect=[0, 0, 2])
    @patch("mihomoctl.http_json", side_effect=ConnectionError("refused"))
    def test_wait_api_times_out_with_api_code(
        self, _mock_http, _mock_time, _mock_sleep
    ):
        with self.assertRaises(SystemExit) as context:
            mihomoctl.wait_api(timeout=1)
        self.assertEqual(context.exception.code, mihomoctl.EXIT_API_DOWN)

    @patch("mihomoctl.http_json")
    def test_wait_api_auth_failure_is_immediate(self, mock_http):
        mock_http.side_effect = urllib.error.HTTPError(
            "http://127.0.0.1:9090/version", 401, "Unauthorized", {}, None
        )
        with self.assertRaises(SystemExit) as context:
            mihomoctl.wait_api(timeout=10)
        self.assertEqual(context.exception.code, mihomoctl.EXIT_AUTH_FAILED)
        self.assertEqual(mock_http.call_count, 1)

    def test_cli_maps_group_http_auth_failure(self):
        error = urllib.error.HTTPError(
            "http://127.0.0.1:9090/proxies/VPN",
            401,
            "Unauthorized",
            {},
            None,
        )
        with patch.object(
            sys, "argv", ["mihomoctl", "group", "select", "VPN", "Manual"]
        ), patch.object(mihomoctl, "cmd_group_select", side_effect=error):
            with self.assertRaises(SystemExit) as context:
                mihomoctl.main()
        self.assertEqual(context.exception.code, mihomoctl.EXIT_AUTH_FAILED)

    def test_cli_maps_group_network_failure(self):
        error = urllib.error.URLError(ConnectionError("refused"))
        with patch.object(
            sys, "argv", ["mihomoctl", "group", "select", "VPN", "Manual"]
        ), patch.object(mihomoctl, "cmd_group_select", side_effect=error):
            with self.assertRaises(SystemExit) as context:
                mihomoctl.main()
        self.assertEqual(context.exception.code, mihomoctl.EXIT_API_DOWN)


if __name__ == "__main__":
    unittest.main()
