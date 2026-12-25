import json
import sqlite3
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.config import DEFAULT_CONFIG, deep_merge
from agent.nodestats import NodeStats

PROVIDER_YAML = """proxies:
  - name: n1
    type: ss
    server: 1.1.1.1
    port: 443
    cipher: aes-128-gcm
    password: pass-a
  - name: n2
    type: ss
    server: 2.2.2.2
    port: 443
    cipher: aes-128-gcm
    password: pass-b
"""

CONFIG_YAML = """proxy-providers:
  cf:
    type: file
    path: ./cf.yaml
    override:
      additional-prefix: "cf-"
"""


class FakeCfg:
    def __init__(self, data):
        self.data = data


class FakeEngine:
    def __init__(self, tmp):
        self.data_dir = tmp
        self.proxies = {
            "G": {
                "all": ["cf-n1", "cf-n2"],
                "now": "cf-n1",
                "type": "Selector",
            },
            "H": {
                "all": ["unmanaged"],
                "now": "unmanaged",
                "type": "Selector",
            },
            "cf-n1": {"type": "Shadowsocks"},
            "cf-n2": {"type": "Shadowsocks"},
            "unmanaged": {"type": "Shadowsocks"},
        }
        self.providers = {
            "cf": {
                "vehicleType": "HTTP",
                "proxies": [
                    {"name": "cf-n1", "type": "Shadowsocks"},
                    {"name": "cf-n2", "type": "Shadowsocks"},
                ],
            }
        }
        data = deep_merge(
            DEFAULT_CONFIG,
            {
                "data_dir": tmp,
                "mihomo": {"config_path": os.path.join(tmp, "config.yaml")},
                "provider_dir": tmp,
                "scoring": {
                    "weights": {"latency": 50, "stability": 30, "successRate": 20},
                    "score_plan": "classic",
                    "color": {"green_max_ms": 500, "yellow_max_ms": 1000},
                },
                "node_stats": {"enabled": True},
            },
        )
        self.cfg = FakeCfg(data)

    def groups(self):
        return {k: v for k, v in self.proxies.items() if v.get("all")}

    def group_enabled(self, name):
        return name == "G"

    def _node_provider_map(self):
        return {"cf-n1": "cf", "cf-n2": "cf"}

    def _record_subsystem_error(self, name, exc):
        errors = getattr(self, "errors", None)
        if errors is None:
            errors = self.errors = {}
        errors[name] = str(exc)


class NodeStatsTest(unittest.TestCase):
    def _setup(self):
        tmp = tempfile.mkdtemp()
        self.provider_path = os.path.join(tmp, "cf.yaml")
        self.config_path = os.path.join(tmp, "config.yaml")
        with open(self.provider_path, "w", encoding="utf-8") as f:
            f.write(PROVIDER_YAML)
        with open(self.config_path, "w", encoding="utf-8") as f:
            f.write(CONFIG_YAML)
        engine = FakeEngine(tmp)
        stats = NodeStats(engine)
        return tmp, engine, stats

    def test_only_enabled_group_nodes_and_cleanup_on_remove(self):
        tmp, engine, stats = self._setup()
        universe = stats.reconcile()
        names = sorted(x["name"] for x in universe.values())
        self.assertEqual(names, ["cf-n1", "cf-n2"])
        now = int(time.time())
        rows = [
            ("cf-n1", "", "cf", "u", now + 1, 200, 1, "kernel"),
            ("cf-n2", "", "cf", "u", now + 1, 700, 1, "kernel"),
            ("unmanaged", "", "cf", "u", now + 1, 100, 1, "kernel"),
        ]
        self.assertEqual(stats.record_samples(rows), 2)
        # remove cf-n2 from provider & group
        with open(self.provider_path, "w", encoding="utf-8") as f:
            f.write(
                """proxies:
  - name: n1
    type: ss
    server: 1.1.1.1
    port: 443
    cipher: aes-128-gcm
    password: pass-a
"""
            )
        engine.proxies["G"]["all"] = ["cf-n1"]
        engine.providers["cf"]["proxies"] = [
            {"name": "cf-n1", "type": "Shadowsocks"}
        ]
        universe2 = stats.reconcile()
        self.assertEqual([x["name"] for x in universe2.values()], ["cf-n1"])
        count = stats._conn.execute("SELECT COUNT(*) AS n FROM ns_samples").fetchone()["n"]
        self.assertEqual(count, 1)
        ident = stats._conn.execute("SELECT COUNT(*) AS n FROM ns_identities").fetchone()["n"]
        self.assertEqual(ident, 1)
        stats._conn.close()

    def test_rename_keeps_history_but_config_change_resets(self):
        tmp, engine, stats = self._setup()
        u1 = stats.reconcile()
        uid_n1 = next(uid for uid, v in u1.items() if v["name"] == "cf-n1")
        now = int(time.time())
        stats.record_samples(
            [("cf-n1", "", "cf", "u", now + 1, 200, 1, "kernel")]
        )
        # rename n1 -> renamed with same connection params
        with open(self.provider_path, "w", encoding="utf-8") as f:
            f.write(PROVIDER_YAML.replace("  - name: n1", "  - name: renamed"))
        engine.proxies["G"]["all"] = ["cf-renamed", "cf-n2"]
        engine.providers["cf"]["proxies"][0]["name"] = "cf-renamed"
        u2 = stats.reconcile()
        renamed = next(v for v in u2.values() if v["name"] == "cf-renamed")
        self.assertEqual(renamed["uid"], uid_n1)
        count = stats._conn.execute(
            "SELECT COUNT(*) AS n FROM ns_samples WHERE uid=?", (uid_n1,)
        ).fetchone()["n"]
        self.assertEqual(count, 1)
        # change connection params -> new uid and old history deleted
        with open(self.provider_path, "w", encoding="utf-8") as f:
            f.write(
                PROVIDER_YAML.replace("  - name: n1", "  - name: renamed").replace(
                    "server: 1.1.1.1", "server: 9.9.9.9"
                )
            )
        u3 = stats.reconcile()
        changed = next(v for v in u3.values() if v["name"] == "cf-renamed")
        self.assertNotEqual(changed["uid"], uid_n1)
        old_count = stats._conn.execute(
            "SELECT COUNT(*) AS n FROM ns_samples WHERE uid=?", (uid_n1,)
        ).fetchone()["n"]
        self.assertEqual(old_count, 0)
        stats._conn.close()

    def test_overview_ranking_and_detail_and_hourly(self):
        tmp, engine, stats = self._setup()
        universe = stats.reconcile()
        uid1 = next(uid for uid, v in universe.items() if v["name"] == "cf-n1")
        now = int(time.time())
        stats.record_samples(
            [
                ("cf-n1", "", "cf", "u", now + 1, 200, 1, "kernel"),
                ("cf-n1", "", "cf", "u", now + 2, 300, 1, "kernel"),
                ("cf-n2", "", "cf", "u", now + 1, 900, 1, "kernel"),
                ("cf-n2", "", "cf", "u", now + 2, 0, 0, "kernel"),
            ]
        )
        stats.record_snapshots(
            now + 2,
            [
                {"node": "cf-n1", "score": 95, "latency": 90, "stability": 80, "success": 100, "samples": 2, "recent_pass": True, "base_score": 90, "color_string": "G G", "score_plan": "classic"},
                {"node": "cf-n2", "score": 40, "latency": 30, "stability": 20, "success": 50, "samples": 2, "recent_pass": False, "base_score": 35, "color_string": "Y R", "score_plan": "classic"},
            ],
        )
        ov = stats.overview(range_sec=86400)
        self.assertTrue(ov["enabled"])
        self.assertEqual(len(ov["ranking"]), 2)
        self.assertEqual(ov["ranking"][0]["name"], "cf-n1")
        self.assertEqual(ov["ranking"][0]["score"], 95)
        self.assertEqual(ov["ranking"][0]["green_pct"], 100.0)
        self.assertEqual(ov["ranking"][1]["name"], "cf-n2")
        self.assertEqual(ov["ranking"][1]["success_pct"], 50.0)
        self.assertEqual(len(ov["nav"]), 1)
        self.assertEqual(ov["nav"][0]["provider"], "cf")
        detail = stats.node_detail(uid1, range_sec=86400)
        self.assertEqual(detail["series"]["mode"], "raw")
        self.assertEqual(len(detail["series"]["samples"]), 2)
        self.assertEqual(len(detail["series"]["snapshots"]), 1)
        self.assertEqual(detail["summary"]["avg_delay"], 250.0)
        self.assertEqual(detail["node"]["name"], "cf-n1")
        # force hourly rollup + detail in hourly mode
        stats.maintain(now=now + 5, force=True)
        hourly = stats._conn.execute(
            "SELECT * FROM ns_hourly WHERE uid=?", (uid1,)
        ).fetchone()
        self.assertIsNotNone(hourly)
        self.assertEqual(hourly["count"], 2)
        detail_long = stats.node_detail(uid1, range_sec=0)
        self.assertEqual(detail_long["series"]["mode"], "hourly")
        self.assertGreaterEqual(len(detail_long["series"]["hourly"]), 1)
        stats._conn.close()


    def test_filters_time_window_and_export(self):
        tmp, engine, stats = self._setup()
        stats.reconcile()
        now = int(time.time())
        stats.record_samples(
            [
                ("cf-n1", "", "cf", "u", now + 1, 200, 1, "kernel"),
                ("cf-n1", "", "cf", "u", now + 2, 300, 1, "kernel"),
                ("cf-n2", "", "cf", "u", now + 1, 900, 1, "kernel"),
                ("cf-n2", "", "cf", "u", now + 2, 0, 0, "kernel"),
            ]
        )
        stats.record_snapshots(
            now + 2,
            [
                {"node": "cf-n1", "score": 95, "latency": 90, "stability": 80, "success": 100, "samples": 2, "recent_pass": True, "base_score": 90, "color_string": "G G", "score_plan": "classic"},
                {"node": "cf-n2", "score": 40, "latency": 30, "stability": 20, "success": 50, "samples": 2, "recent_pass": False, "base_score": 35, "color_string": "Y R", "score_plan": "classic"},
            ],
        )
        ov = stats.overview(
            range_sec=86400,
            filters=[{"field": "avg_delay", "op": "lt", "value": 500}],
        )
        self.assertEqual([r["name"] for r in ov["ranking"]], ["cf-n1"])
        ov2 = stats.overview(
            range_sec=86400,
            filters=[
                {"field": "score", "op": "gte", "value": 90},
                {"field": "success_pct", "op": "lt", "value": 60},
            ],
            logic="or",
        )
        self.assertEqual(len(ov2["ranking"]), 2)
        # custom time range around samples
        ov3 = stats.overview(start_ts=now, end_ts=now + 10)
        self.assertEqual(len(ov3["ranking"]), 2)
        self.assertEqual(ov3["window"]["time_mode"], "range")
        # point window
        ov4 = stats.overview(point_ts=now + 2, point_window_sec=5)
        self.assertEqual(ov4["window"]["time_mode"], "point")
        self.assertEqual(len(ov4["ranking"]), 2)
        # CSV export
        fname, ctype, data = stats.export(
            {
                "range": 86400,
                "filters": [{"field": "score", "op": "gte", "value": 50}],
                "fields": ["name", "info", "latency", "score", "color"],
                "format": "csv",
            }
        )
        self.assertTrue(fname.endswith(".csv"))
        text = data.decode("utf-8-sig")
        self.assertIn("节点名称", text)
        self.assertIn("当前评分", text)
        self.assertIn("cf-n1", text)
        self.assertNotIn("cf-n2", text)
        # JSON export with timeline
        fname, ctype, data = stats.export(
            {
                "range": 86400,
                "fields": ["name", "score", "timeline"],
                "format": "json",
            }
        )
        self.assertTrue(fname.endswith(".json"))
        payload = json.loads(data.decode("utf-8"))
        self.assertEqual(payload["count"], 2)
        self.assertIn("timeline", payload["nodes"][0])
        stats._conn.close()


LEGACY_SCHEMA = """
CREATE TABLE identities (
  uid TEXT PRIMARY KEY,
  provider TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  config_fp TEXT NOT NULL,
  node_info TEXT NOT NULL DEFAULT '{}',
  first_seen INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE samples (
  uid TEXT NOT NULL,
  ts INTEGER NOT NULL,
  delay INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT '',
  color TEXT NOT NULL DEFAULT 'R',
  PRIMARY KEY (uid, ts, source, delay)
);
"""


class SharedDbTest(unittest.TestCase):
    """node stats now live in the scheduler database (ns_* tables)."""

    def _setup(self):
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, "cf.yaml"), "w", encoding="utf-8") as f:
            f.write(PROVIDER_YAML)
        with open(os.path.join(tmp, "config.yaml"), "w", encoding="utf-8") as f:
            f.write(CONFIG_YAML)
        return tmp, FakeEngine(tmp)

    def _count(self, path, sql):
        conn = sqlite3.connect(path)
        try:
            return conn.execute(sql).fetchone()[0]
        finally:
            conn.close()

    def test_node_stats_defaults_to_agent_db(self):
        tmp, engine = self._setup()
        stats = NodeStats(engine)
        self.assertTrue(stats.shared())
        self.assertEqual(
            stats.db_path(), os.path.abspath(os.path.join(tmp, "agent.db"))
        )
        stats.reconcile()
        self.assertEqual(
            self._count(stats.db_path(), "SELECT COUNT(*) FROM ns_identities"), 2
        )
        stats._conn.close()

    def test_explicit_path_keeps_standalone_file(self):
        tmp, engine = self._setup()
        other = os.path.join(tmp, "custom_stats.db")
        engine.cfg.data["node_stats"]["path"] = other
        stats = NodeStats(engine)
        self.assertFalse(stats.shared())
        self.assertEqual(stats.db_path(), os.path.abspath(other))
        stats._conn.close()

    def test_legacy_node_stats_db_is_migrated_once(self):
        tmp, engine = self._setup()
        legacy = os.path.join(tmp, "node_stats.db")
        conn = sqlite3.connect(legacy)
        conn.executescript(LEGACY_SCHEMA)
        conn.execute(
            "INSERT INTO identities(uid,provider,name,config_fp,node_info,"
            "first_seen,last_seen,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            ("uid-1", "cf", "cf-n1", "fp-1", "{}", 1, 1, 1),
        )
        conn.execute(
            "INSERT INTO samples(uid,ts,delay,ok,source,color)"
            " VALUES(?,?,?,?,?,?)",
            ("uid-1", 100, 120, 1, "kernel", "G"),
        )
        conn.commit()
        conn.close()

        stats = NodeStats(engine)
        shared = stats.db_path()
        self.assertEqual(
            self._count(shared, "SELECT COUNT(*) FROM ns_identities"), 1
        )
        self.assertEqual(
            self._count(shared, "SELECT COUNT(*) FROM ns_samples"), 1
        )
        self.assertFalse(os.path.exists(legacy))
        self.assertTrue(
            any(f.startswith("node_stats.db.migrated-") for f in os.listdir(tmp))
        )
        stats._conn.close()

        # second open must not duplicate rows
        stats2 = NodeStats(engine)
        self.assertEqual(
            self._count(shared, "SELECT COUNT(*) FROM ns_samples"), 1
        )
        stats2._conn.close()

    def test_prune_does_not_vacuum_shared_db(self):
        tmp, engine = self._setup()
        stats = NodeStats(engine)
        result = stats._prune(int(time.time()))
        self.assertTrue(result.get("shared_db"))
        stats._conn.close()


class OverviewCacheTest(unittest.TestCase):
    """overview() caches by args for 15s and is cleared by new writes."""

    def test_overview_cache_hit_and_invalidation(self):
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, "cf.yaml"), "w", encoding="utf-8") as f:
            f.write(PROVIDER_YAML)
        with open(os.path.join(tmp, "config.yaml"), "w", encoding="utf-8") as f:
            f.write(CONFIG_YAML)
        stats = NodeStats(FakeEngine(tmp))
        stats.reconcile()
        now = int(time.time())
        stats.record_samples([("cf-n1", "", "cf", "u", now, 200, 1, "kernel")])
        ov1 = stats.overview(range_sec=86400)
        ov2 = stats.overview(range_sec=86400)
        self.assertIs(ov1, ov2, "same args must hit the cache")
        stats.record_samples([("cf-n1", "", "cf", "u", now + 1, 300, 1, "kernel")])
        ov3 = stats.overview(range_sec=86400)
        self.assertIsNot(ov1, ov3, "new samples must clear the cache")
        stats._conn.close()

if __name__ == "__main__":
    unittest.main()
