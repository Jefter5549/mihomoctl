#!/usr/bin/env python3
"""Regression tests for the native Mihomo config and policy-group model."""

import copy
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import mihomoctl


def runtime_groups():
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
            "all": ["node-1", "node-2"],
            "now": "node-1",
            "fixed": "",
            "hidden": True,
        },
        "Manual": {
            "name": "Manual",
            "type": "Selector",
            "all": ["node-1", "node-2", "REJECT"],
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
            "all": ["wl-1", "wl-2", "REJECT"],
            "now": "wl-1",
            "hidden": False,
        },
    }


class TestNativeConfigModel(unittest.TestCase):
    def test_build_config_preserves_every_subscription_semantic_field(self):
        base = {
            "mixed-port": 9988,
            "allow-lan": True,
            "mode": "global",
            "ipv6": True,
            "future-core-field": {"enabled": True},
            "tun": {
                "enable": False,
                "stack": "system",
                "strict-route": True,
                "dns-hijack": ["tcp://any:53"],
                "route-exclude-address": ["198.18.0.0/15"],
            },
            "dns": {
                "enable": False,
                "enhanced-mode": "fake-ip",
                "nameserver": ["quic://dns.example"],
                "fallback-filter": {"geoip": False},
            },
            "profile": {"store-selected": False, "store-fake-ip": False},
            "proxy-groups": [{"name": "VPN", "type": "select", "proxies": ["DIRECT"]}],
            "rules": ["MATCH,VPN"],
            "external-controller": "0.0.0.0:9999",
            "secret": "subscription-secret",
        }
        original = copy.deepcopy(base)

        with patch.object(mihomoctl, "CONTROLLER", "http://127.0.0.1:9090"):
            result = mihomoctl.build_config(base, "local-secret")

        expected = copy.deepcopy(base)
        expected["external-controller"] = "127.0.0.1:9090"
        expected["secret"] = "local-secret"
        self.assertEqual(result, expected)
        self.assertEqual(base, original)
        self.assertFalse(result["profile"]["store-selected"])

    def test_no_behavioral_state_api_remains(self):
        for name in ("STATE", "DEFAULT_STATE", "read_state", "write_state", "normalize_state"):
            self.assertFalse(hasattr(mihomoctl, name), name)

    @patch("mihomoctl.http_json")
    def test_reload_uses_native_configs_endpoint(self, http_json):
        mihomoctl.reload_runtime_config()
        http_json.assert_called_once_with(
            "PUT",
            "/configs?force=true",
            {"path": str(mihomoctl.CFG), "payload": ""},
        )


class TestNativeGroupModel(unittest.TestCase):
    def test_empty_policy_group_is_still_a_group(self):
        self.assertTrue(mihomoctl.is_group({"type": "Selector", "all": []}))
        self.assertTrue(mihomoctl.is_group({"type": "LoadBalance", "all": []}))

    def test_control_types_are_exact(self):
        self.assertTrue(mihomoctl.is_selector({"type": "Selector", "all": []}))
        self.assertFalse(mihomoctl.is_selector({"type": "URLTest", "all": ["n"]}))
        self.assertTrue(mihomoctl.is_pinnable_group({"type": "URL-Test", "all": ["n"]}))
        self.assertTrue(mihomoctl.is_pinnable_group({"type": "Fallback", "all": ["n"]}))
        self.assertFalse(mihomoctl.is_pinnable_group({"type": "LoadBalance", "all": ["n"]}))

    def test_hidden_only_affects_top_level_presentation(self):
        groups = runtime_groups()
        visible = [name for name, _ in mihomoctl.visible_groups(groups)]
        all_names = [name for name, _ in mihomoctl.visible_groups(groups, True)]
        self.assertEqual(visible, ["VPN", "Manual", "WL Manual"])
        self.assertIn("Auto", groups["VPN"]["all"])
        self.assertIn("PROXY", all_names)
        self.assertIn("Auto", all_names)

    def test_active_resolution_follows_selector_and_automatic_now(self):
        chain, terminal = mihomoctl.active_group_resolution("PROXY", runtime_groups())
        self.assertEqual(chain, ["PROXY", "VPN", "Auto", "node-1"])
        self.assertIsNone(terminal)

    def test_load_balance_has_no_single_active_route(self):
        groups = {"LB": {"type": "LoadBalance", "all": ["a", "b"]}}
        chain, terminal = mihomoctl.active_group_resolution("LB", groups)
        self.assertEqual(chain, ["LB"])
        self.assertEqual(terminal, "per-request")

    def test_cycles_and_inconsistent_edges_are_bounded(self):
        groups = {
            "A": {"type": "Selector", "all": ["B"], "now": "B"},
            "B": {"type": "Selector", "all": ["A"], "now": "A"},
        }
        self.assertEqual(
            mihomoctl.active_group_resolution("A", groups),
            (["A", "B"], "cycle:A"),
        )
        groups["B"] = {"type": "Selector", "all": ["leaf"], "now": "missing"}
        self.assertEqual(
            mihomoctl.active_group_resolution("B", groups),
            (["B", "missing"], "inconsistent-runtime-edge"),
        )

    def test_leaf_expansion_keeps_builtins_out_of_latency_tests(self):
        leaves = mihomoctl.get_group_leaf_proxies("VPN", runtime_groups())
        self.assertEqual(leaves, ["node-1", "node-2", "wl-1", "wl-2"])

    @patch("mihomoctl.http_json")
    @patch("mihomoctl.wait_api")
    def test_get_groups_uses_native_group_endpoint(self, _wait, http_json):
        http_json.return_value = {"proxies": list(runtime_groups().values())}
        groups = mihomoctl.get_groups()
        self.assertIn("VPN", groups)
        http_json.assert_called_once_with("GET", "/group")

    @patch("mihomoctl.http_json")
    def test_group_name_is_url_encoded(self, http_json):
        mihomoctl.put_group_member("VPN / ручной", "node")
        self.assertEqual(http_json.call_args.args[1], "/proxies/VPN%20%2F%20%D1%80%D1%83%D1%87%D0%BD%D0%BE%D0%B9")


class TestNativeGroupCommands(unittest.TestCase):
    @patch("mihomoctl.get_runtime_group", return_value={"now": "Manual"})
    @patch("mihomoctl.put_group_member")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_selector_changes_one_immediate_edge(self, _groups, put, _runtime):
        args = SimpleNamespace(group="VPN", member="Manual")
        mihomoctl.cmd_group_select(args)
        put.assert_called_once_with("VPN", "Manual")

    @patch("mihomoctl.put_group_member")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_selector_cannot_be_used_to_pin_auto_group(self, _groups, put):
        args = SimpleNamespace(group="Auto", member="node-2")
        with self.assertRaises(SystemExit) as context:
            mihomoctl.cmd_group_select(args)
        self.assertEqual(context.exception.code, mihomoctl.EXIT_INVALID_INPUT)
        put.assert_not_called()

    @patch("mihomoctl.get_runtime_group", return_value={"fixed": "node-2", "now": "node-1"})
    @patch("mihomoctl.put_group_member")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_auto_group_pin_is_verified_by_fixed_not_now(self, _groups, put, _runtime):
        args = SimpleNamespace(group="Auto", member="node-2")
        mihomoctl.cmd_group_pin(args)
        put.assert_called_once_with("Auto", "node-2")

    @patch("mihomoctl.get_runtime_group", return_value={"fixed": ""})
    @patch("mihomoctl.delete_group_pin")
    @patch("mihomoctl.get_groups", side_effect=runtime_groups)
    def test_unpin_returns_automatic_group_to_auto(self, _groups, delete, _runtime):
        args = SimpleNamespace(group="Auto")
        mihomoctl.cmd_group_unpin(args)
        delete.assert_called_once_with("Auto")


class TestRouteGraph(unittest.TestCase):
    def test_rule_roots_preserve_order_dedupe_and_skip_disabled(self):
        rules = [
            {"proxy": "PROXY"},
            {"proxy": "DIRECT"},
            {"proxy": "PROXY"},
            {"proxy": "REJECT", "extra": {"disabled": True}},
        ]
        roots = mihomoctl.discover_route_roots(runtime_groups(), {"mode": "rule"}, rules)
        self.assertEqual(roots, ["PROXY", "DIRECT"])

    def test_global_and_direct_roots_are_exact(self):
        self.assertEqual(
            mihomoctl.discover_route_roots({}, {"mode": "global"}),
            ["GLOBAL"],
        )
        self.assertEqual(
            mihomoctl.discover_route_roots({}, {"mode": "direct"}),
            ["DIRECT"],
        )

    def test_structural_roots_ignore_synthetic_global_edges(self):
        groups = runtime_groups()
        groups["GLOBAL"] = {
            "type": "Selector",
            "all": list(groups),
            "now": "PROXY",
        }
        self.assertIn("PROXY", mihomoctl.structural_route_roots(groups))

    @patch("mihomoctl.fzf_select_value", side_effect=["Manual", "node-2"])
    def test_nested_route_is_planned_without_mutating_runtime(self, _picker):
        edges = mihomoctl.plan_route_selection("PROXY", runtime_groups())
        self.assertEqual(edges, [("VPN", "Manual"), ("Manual", "node-2")])

    @patch("mihomoctl.fzf_select_value", return_value="Auto")
    def test_auto_branch_stops_without_pinning_urltest(self, _picker):
        groups = runtime_groups()
        groups["VPN"]["now"] = "Manual"
        edges = mihomoctl.plan_route_selection("PROXY", groups)
        self.assertEqual(edges, [("VPN", "Auto")])

    @patch("mihomoctl.get_runtime_group")
    @patch("mihomoctl.put_group_member")
    def test_route_edges_apply_deepest_first(self, put, get_runtime):
        groups = runtime_groups()
        get_runtime.side_effect = lambda name: {
            "now": "node-2" if name == "Manual" else "Manual"
        }
        edges = [("VPN", "Manual"), ("Manual", "node-2")]
        mihomoctl.apply_route_selection(edges, groups)
        self.assertEqual(
            put.call_args_list,
            [call("Manual", "node-2"), call("VPN", "Manual")],
        )

    @patch("mihomoctl.put_group_member")
    def test_route_plan_is_fully_validated_before_first_put(self, put):
        with self.assertRaises(SystemExit):
            mihomoctl.apply_route_selection([("Auto", "node-1")], runtime_groups())
        put.assert_not_called()


if __name__ == "__main__":
    unittest.main()
