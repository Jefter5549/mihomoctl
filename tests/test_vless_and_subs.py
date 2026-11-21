#!/usr/bin/env python3
"""Unit tests for VLESS link parsing, custom proxies, and multi-subscription support."""

import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import mihomoctl


class TestVlessParsing(unittest.TestCase):
    def test_parse_vless_reality(self):
        uri = (
            "vless://11111111-2222-3333-4444-555555555555@example.com:443?"
            "encryption=none&flow=xtls-rprx-vision&security=reality&sni=example.com&"
            "fp=chrome&pbk=1111111111111111111111111111111111111111111&"
            "sid=0123456789abcdef&type=tcp#Test-Reality"
        )
        proxy = mihomoctl.parse_vless_uri(uri)
        self.assertEqual(proxy["name"], "Test-Reality")
        self.assertEqual(proxy["type"], "vless")
        self.assertEqual(proxy["server"], "example.com")
        self.assertEqual(proxy["port"], 443)
        self.assertEqual(proxy["uuid"], "11111111-2222-3333-4444-555555555555")
        self.assertEqual(proxy["network"], "tcp")
        self.assertTrue(proxy["tls"])
        self.assertEqual(proxy["flow"], "xtls-rprx-vision")
        self.assertEqual(proxy["servername"], "example.com")
        self.assertEqual(proxy["client-fingerprint"], "chrome")
        self.assertEqual(
            proxy["reality-opts"],
            {
                "public-key": "1111111111111111111111111111111111111111111",
                "short-id": "0123456789abcdef",
            },
        )

    def test_parse_vless_tls_and_ws(self):
        uri = (
            "vless://user-uuid-123@cdn.example.org:8443?"
            "security=tls&type=ws&path=/vless-ws&host=origin.example.org&"
            "sni=cdn.example.org&fp=firefox#WS-Proxy"
        )
        proxy = mihomoctl.parse_vless_uri(uri)
        self.assertEqual(proxy["name"], "WS-Proxy")
        self.assertEqual(proxy["type"], "vless")
        self.assertEqual(proxy["server"], "cdn.example.org")
        self.assertEqual(proxy["port"], 8443)
        self.assertEqual(proxy["network"], "ws")
        self.assertTrue(proxy["tls"])
        self.assertEqual(proxy["servername"], "cdn.example.org")
        self.assertEqual(
            proxy["ws-opts"],
            {"path": "/vless-ws", "headers": {"Host": "origin.example.org"}},
        )

    def test_parse_vless_grpc(self):
        uri = (
            "vless://grpc-uuid@grpc.example.com:443?"
            "security=tls&type=grpc&serviceName=test-service#GRPC-Node"
        )
        proxy = mihomoctl.parse_vless_uri(uri)
        self.assertEqual(proxy["name"], "GRPC-Node")
        self.assertEqual(proxy["network"], "grpc")
        self.assertEqual(proxy["grpc-opts"], {"grpc-service-name": "test-service"})

    def test_parse_vless_invalid_raises(self):
        with self.assertRaises(SystemExit):
            mihomoctl.parse_vless_uri("vmess://invalid")
        with self.assertRaises(SystemExit):
            mihomoctl.parse_vless_uri("vless://@host:443#name")
        with self.assertRaises(SystemExit):
            mihomoctl.parse_vless_uri("vless://uuid@#name")


class TestMultiSubscriptions(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.etc = Path(self.temp_dir.name)
        self.var = self.etc / "var"
        self.var.mkdir()
        self.patchers = [
            patch.object(mihomoctl, "ETC", self.etc),
            patch.object(mihomoctl, "VAR", self.var),
            patch.object(mihomoctl, "SUB_URL", self.etc / "sub.url"),
            patch.object(mihomoctl, "BASE_CFG", self.etc / "base.yaml"),
            patch.object(mihomoctl, "CFG", self.etc / "config.yaml"),
            patch.object(mihomoctl, "need_root", lambda action: None),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in self.patchers:
            p.stop()
        self.temp_dir.cleanup()

    def test_load_subscriptions_fallback_to_sub_url(self):
        (self.etc / "sub.url").write_text("https://example.com/sub\n")
        subs = mihomoctl.load_subscriptions()
        self.assertEqual(subs["active"], "default")
        self.assertIn("default", subs["subscriptions"])
        self.assertEqual(subs["subscriptions"]["default"]["url"], "https://example.com/sub")

    def test_save_subscriptions_syncs_sub_url(self):
        data = {
            "active": "primary",
            "subscriptions": {
                "primary": {"url": "https://primary.example.com/sub"},
                "backup": {"url": "https://backup.example.com/sub"},
            },
        }
        mihomoctl.save_subscriptions(data)
        self.assertEqual(
            (self.etc / "sub.url").read_text().strip(),
            "https://primary.example.com/sub",
        )
        loaded = mihomoctl.load_subscriptions()
        self.assertEqual(loaded["active"], "primary")
        self.assertEqual(len(loaded["subscriptions"]), 2)

    @patch("mihomoctl.validate_sub_url", return_value=(True, "HTTP 200"))
    def test_cmd_sub_add_and_list(self, _mock_val):
        mihomoctl.cmd_sub_add(
            Namespace(name="first", url="https://first.example/sub", use=False)
        )
        subs = mihomoctl.load_subscriptions()
        self.assertEqual(subs["active"], "first")
        self.assertIn("first", subs["subscriptions"])

        out = io.StringIO()
        with patch("sys.stdout", out):
            mihomoctl.cmd_sub_list(Namespace())
        self.assertIn("first", out.getvalue())

    @patch("mihomoctl.cmd_sub_update")
    def test_cmd_sub_use(self, mock_update):
        mihomoctl.save_subscriptions({
            "active": "sub1",
            "subscriptions": {
                "sub1": {"url": "https://sub1.example/sub"},
                "sub2": {"url": "https://sub2.example/sub"},
            },
        })
        mihomoctl.cmd_sub_use(Namespace(name="sub2"))
        subs = mihomoctl.load_subscriptions()
        self.assertEqual(subs["active"], "sub2")
        self.assertEqual(
            (self.etc / "sub.url").read_text().strip(),
            "https://sub2.example/sub",
        )
        mock_update.assert_called_once()

    def test_cmd_sub_remove(self):
        mihomoctl.save_subscriptions({
            "active": "sub1",
            "subscriptions": {
                "sub1": {"url": "https://sub1.example/sub"},
                "sub2": {"url": "https://sub2.example/sub"},
            },
        })
        mihomoctl.cmd_sub_remove(Namespace(name="sub1"))
        subs = mihomoctl.load_subscriptions()
        self.assertEqual(subs["active"], "sub2")
        self.assertNotIn("sub1", subs["subscriptions"])


class TestCustomProxies(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.etc = Path(self.temp_dir.name)
        self.var = self.etc / "var"
        self.var.mkdir()
        self.patchers = [
            patch.object(mihomoctl, "ETC", self.etc),
            patch.object(mihomoctl, "VAR", self.var),
            patch.object(mihomoctl, "BASE_CFG", self.etc / "base.yaml"),
            patch.object(mihomoctl, "CFG", self.etc / "config.yaml"),
            patch.object(mihomoctl, "need_root", lambda action: None),
            patch.object(mihomoctl, "validate_config", lambda p: None),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in self.patchers:
            p.stop()
        self.temp_dir.cleanup()

    def test_custom_proxies_injection_in_build_config(self):
        base_cfg = {
            "proxies": [
                {"name": "Node-1", "type": "ss", "server": "1.1.1.1", "port": 8388}
            ],
            "proxy-groups": [
                {"name": "VPN", "type": "select", "proxies": ["Node-1"]},
                {"name": "Auto", "type": "url-test", "proxies": ["Node-1"]},
            ],
        }
        custom_proxies = [
            {
                "name": "Home-Reality",
                "type": "vless",
                "server": "home.example",
                "port": 443,
                "uuid": "test-uuid",
            }
        ]
        mihomoctl.save_custom_proxies(custom_proxies)

        cfg = mihomoctl.build_config(base_cfg, "secret")
        proxy_names = [p["name"] for p in cfg["proxies"]]
        self.assertIn("Home-Reality", proxy_names)
        self.assertIn("Node-1", proxy_names)

        vpn_group = next(g for g in cfg["proxy-groups"] if g["name"] == "VPN")
        self.assertIn("Home-Reality", vpn_group["proxies"])

        auto_group = next(g for g in cfg["proxy-groups"] if g["name"] == "Auto")
        self.assertNotIn("Home-Reality", auto_group["proxies"])

    def test_cmd_proxy_import_and_remove(self):
        uri = (
            "vless://11111111-2222-3333-4444-555555555555@example.com:443?"
            "security=reality&pbk=1111111111111111111111111111111111111111111&"
            "sid=0123456789abcdef#Router-Reality"
        )
        mihomoctl.cmd_proxy_import(Namespace(uri=uri, name=None))
        proxies = mihomoctl.load_custom_proxies()
        self.assertEqual(len(proxies), 1)
        self.assertEqual(proxies[0]["name"], "Router-Reality")

        mihomoctl.cmd_proxy_remove(Namespace(name="Router-Reality"))
        proxies_after = mihomoctl.load_custom_proxies()
        self.assertEqual(len(proxies_after), 0)


if __name__ == "__main__":
    unittest.main()
