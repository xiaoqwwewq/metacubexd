import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.config import Config
from agent.configcenter import (
    MASK,
    ConfigCenter,
    diff_configs,
    dump_yaml,
    mask_config,
    safe_load_yaml,
    unmask_config,
)
from agent.engine import Engine

SAMPLE = """mode: rule
log-level: warning
ipv6: true
port: 7890
socks-port: 7891
allow-lan: true
find-process-mode: off
authentication:
  - "user:pass123"
external-controller: 0.0.0.0:9090
external-ui: /cus/mihomo/ui
unified-delay: true
dns:
  enable: true
  enhanced-mode: fake-ip
proxy-providers:
  cf456:
    type: http
    url: https://example.com/sub?token=secret123
    path: ./proxy_providers/cf456.yaml
    interval: 3600
proxies:
  - name: tolan
    type: direct
    interface-name: br-lan
proxy-groups:
  - name: G
    type: select
    use: [cf456]
    proxies: [DIRECT]
rules:
  - "AND,((NETWORK,udp),(DST-PORT,443)),REJECT"
  - MATCH,G
listeners:
  - name: http1
    type: http
    port: 30001
    listen: 0.0.0.0
"""


class DummyClient:
    def __init__(self):
        self.calls = []
        self.fail = False

    def _request(self, method, path, body=None, timeout=None):
        self.calls.append((method, path, body))
        if self.fail:
            raise RuntimeError("boom")
        if path.startswith("/version"):
            return {"version": "v1.19.33", "meta": True}
        return None


class ConfigCenterTest(unittest.TestCase):
    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_dir = os.path.join(tmp, "mihomo")
        os.makedirs(cfg_dir)
        active = os.path.join(cfg_dir, "config.yaml")
        with open(active, "w", encoding="utf-8") as f:
            f.write(SAMPLE)
        with open(os.path.join(cfg_dir, "mihomo_official.yaml"), "w", encoding="utf-8") as f:
            f.write(SAMPLE)
        with open(os.path.join(cfg_dir, "mihomo_smart.yaml"), "w", encoding="utf-8") as f:
            f.write(SAMPLE.replace("log-level: warning", "log-level: info"))
        with open(os.path.join(cfg_dir, "backup-config.yaml"), "w", encoding="utf-8") as f:
            f.write(SAMPLE)
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save(
            {
                "data_dir": tmp,
                "mihomo": {"config_path": active, "base_url": "http://127.0.0.1:1"},
                "groups": {"G": {"enabled": True}},
            }
        )
        engine = Engine(cfg_path)
        engine.client = DummyClient()
        return engine, ConfigCenter(engine), tmp, cfg_dir, active

    def test_roundtrip_yaml(self):
        data = safe_load_yaml(SAMPLE)
        self.assertEqual(data["mode"], "rule")
        out = dump_yaml(data)
        data2 = safe_load_yaml(out)
        self.assertEqual(data2["proxy-providers"]["cf456"]["interval"], 3600)
        self.assertEqual(data2["listeners"][0]["port"], 30001)
        self.assertEqual(data2["find-process-mode"], "off")
        self.assertNotIn("find-process-mode: false", out)

    def test_mask_and_unmask(self):
        data = safe_load_yaml(SAMPLE)
        masked = mask_config(data)
        self.assertEqual(
            masked["proxy-providers"]["cf456"]["url"], MASK
        )
        self.assertIn("token=secret123", data["proxy-providers"]["cf456"]["url"])
        self.assertEqual(masked["authentication"], [MASK])
        merged = unmask_config(masked, data)
        self.assertEqual(
            merged["proxy-providers"]["cf456"]["url"],
            data["proxy-providers"]["cf456"]["url"],
        )
        self.assertEqual(merged["authentication"], ["user:pass123"])

    def test_discover_multiple_config_files(self):
        engine, center, tmp, cfg_dir, active = self._engine()
        disc = center.discover()
        files = {f["name"]: f for f in disc["files"]}
        self.assertTrue(files["config.yaml"]["is_active"])
        self.assertEqual(files["config.yaml"]["kind"], "active")
        self.assertEqual(files["mihomo_official.yaml"]["kind"], "profile")
        self.assertTrue(files["mihomo_official.yaml"]["same_as_active"])
        self.assertEqual(files["backup-config.yaml"]["kind"], "backup")
        self.assertEqual(disc["kernel"]["version"], "v1.19.33")
        self.assertEqual(files["config.yaml"]["summary"]["providers"], 1)
        self.assertEqual(files["config.yaml"]["summary"]["listeners"], 1)
        engine.db.close()

    def test_import_save_versions_and_diff(self):
        engine, center, tmp, cfg_dir, active = self._engine()
        prof = center.import_file(active)
        pid = prof["id"]
        got = center.get_version(pid)
        self.assertIn("token=secret123", json.dumps(center._load_version_raw(pid)[2]))
        self.assertEqual(got["data"]["proxy-providers"]["cf456"]["url"], MASK)
        # save with masked secret unchanged + new group
        data = got["data"]
        data["proxy-groups"].append({"name": "NEW", "type": "select", "proxies": ["G"]})
        saved = center.save_version(pid, data, note="add group")
        self.assertEqual(saved["version"]["version"], 2)
        raw = center._load_version_raw(pid, 2)[2]
        self.assertEqual(
            raw["proxy-providers"]["cf456"]["url"],
            "https://example.com/sub?token=secret123",
        )
        self.assertEqual(raw["proxy-groups"][-1]["name"], "NEW")
        diff = center.diff_profile(pid, 2, against="version", against_version=1)
        self.assertTrue(any("NEW" in c["path"] for c in diff["changes"]))
        restored = center.restore_version(pid, 1)
        self.assertEqual(restored["version"]["version"], 3)
        engine.db.close()

    def test_validate_valid_config_no_false_rule_warning(self):
        engine, center, tmp, cfg_dir, active = self._engine()
        prof = center.import_file(active)
        pid = prof["id"]
        res = center.validate_data(
            center._load_version_raw(pid, 1)[2], run_kernel=False
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])
        engine.db.close()

    def test_validate_refs_removed_field_and_restart_block(self):
        engine, center, tmp, cfg_dir, active = self._engine()
        prof = center.import_file(active)
        pid = prof["id"]
        before = open(active, encoding="utf-8").read()
        raw = center._load_version_raw(pid, 1)[2]
        raw["global-client-fingerprint"] = "chrome"
        bad = center.validate_data(raw, run_kernel=False)
        self.assertFalse(bad["ok"])
        self.assertTrue(any("已移除" in e for e in bad["errors"]))
        raw.pop("global-client-fingerprint")
        raw["rules"] = ["RULE-SET,missing,DIRECT"]
        bad2 = center.validate_data(raw, run_kernel=False)
        self.assertTrue(any("规则集" in e for e in bad2["errors"]))
        raw["rules"] = ["MATCH,G"]
        raw["port"] = 7899
        changed = center.save_version(pid, raw, note="change port")
        res = center.apply(pid, changed["version"]["version"], target_path=active)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "restart_required")
        self.assertTrue(any(x["key"] == "port" for x in res["restart_required"]))
        self.assertEqual(open(active, encoding="utf-8").read(), before)
        self.assertFalse(any(c[0] == "PUT" for c in engine.client.calls))
        engine.db.close()

    def test_apply_to_non_active_file_no_reload(self):
        engine, center, tmp, cfg_dir, active = self._engine()
        prof = center.import_file(active)
        pid = prof["id"]
        raw = center._load_version_raw(pid, 1)[2]
        raw["mode"] = "global"
        changed = center.save_version(pid, raw, note="mode global")
        smart = os.path.join(cfg_dir, "mihomo_smart.yaml")
        res = center.apply(
            pid, changed["version"]["version"], target_path=smart
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["status"], "saved_file")
        self.assertFalse(res["is_active"])
        self.assertEqual(safe_load_yaml(open(smart, encoding="utf-8").read())["mode"], "global")
        self.assertFalse(any(c[0] == "PUT" for c in engine.client.calls))
        engine.db.close()


    def test_workdraft_delete_and_cleanup(self):
        engine, center, tmp, cfg_dir, active = self._engine()
        p1 = center.import_file(active)
        p2 = center.import_file(active)
        pid1, pid2 = p1["id"], p2["id"]
        # unedited profiles are cleanup candidates
        self.assertTrue(p1["unedited"])
        res = center.save_workdraft(pid1, 1, {"mode": "global"})
        self.assertTrue(res["ok"])
        got = center.get_version(pid1, 1)
        self.assertEqual(got["workdraft"]["data"]["mode"], "global")
        self.assertFalse(got["profile"]["unedited"])
        # cleanup removes only p2
        clean = center.cleanup_unedited()
        self.assertEqual(clean["count"], 1)
        self.assertEqual(len(center.list_profiles()), 1)
        # saving version clears workdraft and marks edited
        raw = center._load_version_raw(pid1, 1)[2]
        raw["mode"] = "global"
        center.save_version(pid1, raw, note="edited")
        self.assertIsNone(center.get_workdraft(pid1, 1))
        self.assertFalse(center.list_profiles()[0]["unedited"])
        center.delete_profile(pid1)
        self.assertEqual(center.list_profiles(), [])
        engine.db.close()

    def test_diff_scalar_list_and_masked_secret(self):
        old = {"rules": ["A,DIRECT", "B,DIRECT"], "password": "x"}
        new = {"rules": ["A,DIRECT", "C,DIRECT"], "password": "y"}
        changes = diff_configs(old, new)
        kinds = {(c["path"], c["kind"]) for c in changes}
        self.assertIn(("rules.#1", "removed"), kinds)
        self.assertIn(("rules.#1", "added"), kinds)
        pw = [c for c in changes if c["path"] == "password"][0]
        self.assertTrue(pw["sensitive"])
        self.assertNotIn("x", str(pw))
        self.assertNotIn("y", str(pw))


if __name__ == "__main__":
    unittest.main()
