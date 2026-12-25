import unittest

from agent import access
from agent.config import DEFAULT_CONFIG

CFG = dict(access.DEFAULT_ACCESS)
LOCAL6 = [access.ipaddress.ip_network("2408:8266:b321:1950::/64", strict=False)]


class ParseIpTest(unittest.TestCase):
    def test_parse_forms(self):
        self.assertEqual(str(access.parse_ip("10.10.10.5")), "10.10.10.5")
        self.assertEqual(str(access.parse_ip("::ffff:10.10.10.5")), "10.10.10.5")
        self.assertEqual(str(access.parse_ip("[::1]")), "::1")
        self.assertEqual(str(access.parse_ip("fe80::1%br-lan")), "fe80::1")
        self.assertEqual(str(access.parse_ip("  192.168.1.2 ")), "192.168.1.2")
        self.assertIsNone(access.parse_ip("not-an-ip"))
        self.assertIsNone(access.parse_ip(""))
        self.assertIsNone(access.parse_ip(None))

    def test_valid_network(self):
        self.assertTrue(access.valid_network("10.0.0.0/8"))
        self.assertTrue(access.valid_network("10.0.0.1"))
        self.assertTrue(access.valid_network("2408:8266::/32"))
        self.assertFalse(access.valid_network("bad"))
        self.assertFalse(access.valid_network(None))


class ClientAllowedTest(unittest.TestCase):
    def allow(self, ip, cfg=CFG, local_nets=None):
        return access.client_allowed(access.parse_ip(ip), cfg, local_nets=local_nets)[0]

    def test_loopback_and_lan_allowed(self):
        for ip in (
            "127.0.0.1",
            "::1",
            "10.10.10.5",
            "192.168.1.50",
            "172.20.1.1",
            "169.254.1.1",
            "100.64.1.1",
            "fc00::1",
            "fe80::1",
        ):
            self.assertTrue(self.allow(ip), ip)

    def test_public_denied(self):
        for ip in ("8.8.8.8", "1.1.1.1", "119.5.158.165", "2001:4860::8888"):
            ok, reason = access.client_allowed(access.parse_ip(ip), CFG)
            self.assertFalse(ok, ip)
            self.assertIn("局域网", reason)

    def test_unknown_source_denied(self):
        self.assertFalse(access.client_allowed(None, CFG)[0])

    def test_deny_network_wins(self):
        cfg = dict(CFG, deny_networks=["10.10.10.0/24"])
        self.assertFalse(self.allow("10.10.10.5", cfg))
        self.assertTrue(self.allow("10.10.11.5", cfg))

    def test_allow_network_extends(self):
        cfg = dict(CFG, allow_networks=["203.0.113.0/24"])
        self.assertTrue(self.allow("203.0.113.9", cfg))
        self.assertFalse(self.allow("203.0.114.9", cfg))

    def test_public_switch(self):
        cfg = dict(CFG, allow_public=True)
        self.assertTrue(self.allow("8.8.8.8", cfg))

    def test_disable_switches(self):
        self.assertTrue(self.allow("8.8.8.8", dict(CFG, enabled=False)))
        self.assertFalse(self.allow("10.10.10.5", dict(CFG, allow_private=False)))
        self.assertFalse(self.allow("127.0.0.1", dict(CFG, allow_loopback=False)))

    def test_local_subnet_matches_global_ipv6(self):
        # LAN client reaching the router through its global IPv6 address.
        ip = "2408:8266:b321:1950:1204:c1ff:fe02:99aa"
        self.assertTrue(self.allow(ip, CFG, local_nets=LOCAL6))
        self.assertFalse(self.allow(ip, CFG, local_nets=None))
        off = dict(CFG, allow_local_subnets=False)
        self.assertFalse(self.allow(ip, off, local_nets=LOCAL6))


class HostAllowedTest(unittest.TestCase):
    def test_ip_literals_and_lan_names(self):
        for host in (
            "10.10.10.1:51890",
            "[2408:8266::1]:51890",
            "127.0.0.1:51890",
            "localhost:51890",
            "localhost",
            "qwrt",
            "router.lan",
            "box.local",
            "nas.home.arpa",
            "",
        ):
            self.assertTrue(access.host_allowed(host, CFG), host)

    def test_public_domains_denied(self):
        for host in (
            "evil.example.com",
            "attacker.test",
            "r2.dev",
            "foo.bar.example.com:51890",
        ):
            self.assertFalse(access.host_allowed(host, CFG), host)

    def test_allowed_hosts_extension(self):
        cfg = dict(CFG, allowed_hosts=["router.example.com"])
        self.assertTrue(access.host_allowed("router.example.com:51890", cfg))
        self.assertFalse(access.host_allowed("other.example.com", cfg))

    def test_host_check_can_be_disabled(self):
        cfg = dict(CFG, host_check=False)
        self.assertTrue(access.host_allowed("evil.example.com", cfg))


class OriginAllowedTest(unittest.TestCase):
    def test_lan_origin_allowed(self):
        self.assertTrue(
            access.origin_allowed("http://10.10.10.1:9090", CFG)
        )
        self.assertTrue(access.origin_allowed("http://qwrt:9090", CFG))

    def test_public_origin_denied(self):
        self.assertFalse(access.origin_allowed("https://evil.example.com", CFG))
        self.assertFalse(access.origin_allowed("", CFG))
        self.assertFalse(access.origin_allowed("null", CFG))


class SecretExportTest(unittest.TestCase):
    def test_loopback_only_by_default(self):
        self.assertTrue(
            access.secret_export_allowed(access.parse_ip("127.0.0.1"), CFG)[0]
        )
        ok, reason = access.secret_export_allowed(access.parse_ip("10.10.10.5"), CFG)
        self.assertFalse(ok)
        self.assertIn("本机", reason)

    def test_explicit_private_allow(self):
        cfg = dict(CFG, allow_secret_export_private=True)
        self.assertTrue(
            access.secret_export_allowed(access.parse_ip("10.10.10.5"), cfg)[0]
        )

    def test_switch_off(self):
        cfg = dict(CFG, secret_export_local_only=False)
        self.assertTrue(access.secret_export_allowed(access.parse_ip("8.8.8.8"), cfg)[0])


class DefaultConfigTest(unittest.TestCase):
    def test_router_access_defaults(self):
        router = DEFAULT_CONFIG.get("router") or {}
        cfg = router.get("access") or {}
        self.assertTrue(cfg.get("enabled"))
        self.assertTrue(cfg.get("allow_private"))
        self.assertFalse(cfg.get("allow_public"))
        self.assertTrue(cfg.get("host_check"))
        self.assertTrue(cfg.get("secret_export_local_only"))


if __name__ == "__main__":
    unittest.main()
