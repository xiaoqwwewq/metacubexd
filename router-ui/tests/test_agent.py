import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.config import Config, DEFAULT_CONFIG, deep_merge
from agent.db import DB
from agent.engine import Engine, is_builtin, latency_score, stability_score
from agent.mihomo import (
    collect_samples,
    parse_provider_file,
    parse_ts,
    provider_file_map,
)
from agent.rules import eval_condition, validate_rule


class ScoringTest(unittest.TestCase):
    def test_latency_score_thresholds(self):
        self.assertEqual(latency_score([50]), 100)
        self.assertEqual(latency_score([5000]), 0)
        self.assertEqual(latency_score([]), 0)
        self.assertTrue(40 <= latency_score([500]) <= 60)

    def test_stability_score(self):
        self.assertEqual(stability_score([100]), 50)
        self.assertEqual(stability_score([100, 100, 100]), 100)
        self.assertEqual(stability_score([100, 1000, 50, 2000]), 0)
        self.assertEqual(stability_score([]), 0)

    def test_builtin(self):
        for name in ("DIRECT", "REJECT", "PASS", "COMPATIBLE", "reject-drop"):
            self.assertTrue(is_builtin(name))
        self.assertFalse(is_builtin("HK-01"))


class ParsingTest(unittest.TestCase):
    def test_parse_nanosecond_timestamp(self):
        self.assertEqual(parse_ts("1970-01-01T00:00:01.123456789Z"), 1)
        self.assertEqual(parse_ts("2026-12-16T14:00:33.778975261+00:00"), 1797429633)
        self.assertEqual(parse_ts(""), 0)

    def test_collect_samples_dedupes(self):
        proxies = {
            "HK-01": {
                "history": [{"time": "1970-01-01T00:00:01Z", "delay": 100}],
                "testUrl": "http://x/204",
                "extra": {
                    "http://x/204": {
                        "history": [{"time": "1970-01-01T00:00:01Z", "delay": 100}]
                    }
                },
            },
            "🚀 节点选择": {"all": ["HK-01"], "now": "HK-01"},
        }
        rows = collect_samples(proxies, {}, "http://x/204")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "HK-01")
        self.assertEqual(rows[0][5], 100)

    def test_provider_file_parsing_and_fingerprint_map(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.yaml")
        provider_path = os.path.join(tmp, "p.yaml")
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(
                "proxy-providers:\n"
                '  "69云":\n'
                "    type: http\n"
                "    path: ./p.yaml\n"
                "    override:\n"
                '      additional-prefix: "69-"\n'
            )
        with open(provider_path, "w", encoding="utf-8") as f:
            f.write(
                "proxies:\n"
                "  - name: hk-1\n"
                "    type: ss\n"
                "    server: 1.2.3.4\n"
                "    port: 443\n"
            )
        mapping = provider_file_map(cfg_path)
        self.assertIn("69云", mapping)
        self.assertEqual(mapping["69云"]["prefix"], "69-")
        nodes = parse_provider_file(provider_path)
        self.assertEqual(nodes[0]["name"], "hk-1")
        self.assertEqual(nodes[0]["server"], "1.2.3.4")


class RulesTest(unittest.TestCase):
    def test_all_any_and_nested(self):
        metrics = {
            "group_qualified_count": 1,
            "group_avg_score": 70,
            "group_connections": 300,
            "time_window": "02:30",
        }
        cond = {
            "logic": "any",
            "conditions": [
                {"metric": "group_qualified_count", "op": "lt", "value": 2},
                {
                    "logic": "all",
                    "conditions": [
                        {"metric": "group_avg_score", "op": "gte", "value": 65},
                        {"metric": "group_connections", "op": "gt", "value": 200},
                    ],
                },
            ],
        }
        self.assertTrue(eval_condition(cond, metrics))
        self.assertTrue(
            eval_condition(
                {"metric": "time_window", "op": "in", "value": "00:00-07:00"},
                metrics,
            )
        )
        self.assertFalse(
            eval_condition(
                {"metric": "time_window", "op": "in", "value": "08:00-18:00"},
                metrics,
            )
        )

    def test_validate_depth(self):
        leaf = {"metric": "group_qualified_count", "op": "lt", "value": 2}
        three = {"logic": "all", "conditions": [
            {"logic": "any", "conditions": [
                {"logic": "all", "conditions": [leaf]}
            ]}
        ]}
        four = {"logic": "all", "conditions": [
            {"logic": "any", "conditions": [
                {"logic": "all", "conditions": [
                    {"logic": "any", "conditions": [leaf]}
                ]}
            ]}
        ]}
        base = {"name": "x", "action": {"type": "switch", "group": "g", "to": "best_leaf"}}
        self.assertEqual(validate_rule(dict(base, condition=three)), "")
        self.assertNotEqual(validate_rule(dict(base, condition=four)), "")


class SetsTrafficTest(unittest.TestCase):
    def make_engine(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "config.json")
        Config(path).save({"data_dir": tmp})
        engine = Engine(path)
        engine.proxies = {
            "🚀 节点选择": {"all": ["a", "b"], "now": "a", "type": "Selector"}
        }
        engine.providers = {
            "p1": {"proxies": [{"name": "a"}, {"name": "b"}]},
            "p2": {"proxies": [{"name": "c"}]},
        }
        engine.node_score = lambda node: {
            "score": {"a": 80, "b": 50, "c": 70}.get(node),
            "qualified": node in ("a", "c"),
            "stale": False,
        }
        return engine, tmp

    def test_set_filters_and_algebra(self):
        engine, _ = self.make_engine()
        engine.cfg.data["sets"] = [
            {"id": "all"},
            {"id": "ab", "include_keywords": ["a", "b"]},
            {"id": "p1", "include_providers": ["p1"]},
            {"id": "inter", "op": "intersect", "operands": ["all", "ab"]},
            {"id": "diff", "op": "diff", "operands": ["all", "ab"]},
            {"id": "only_a", "include_keywords": ["a"], "exclude_keywords": ["b"]},
            {
                "id": "manual",
                "manual_only": True,
                "manual_include": ["c"],
                "manual_exclude": ["a"],
            },
        ]
        self.assertEqual(engine.set_members(engine.get_set("all")), {"a", "b", "c"})
        self.assertEqual(engine.set_members(engine.get_set("p1")), {"a", "b"})
        self.assertEqual(engine.set_members(engine.get_set("inter")), {"a", "b"})
        self.assertEqual(engine.set_members(engine.get_set("diff")), {"c"})
        self.assertEqual(engine.set_members(engine.get_set("only_a")), {"a"})
        self.assertEqual(engine.set_members(engine.get_set("manual")), {"c"})
        engine.db.close()

    def test_traffic_buckets_and_quota(self):
        engine, _ = self.make_engine()
        engine.db.add_traffic_daily("2026-12-17", {"a": (100, 200)})
        engine.db.add_traffic_daily("2026-12-17", {"a": (10, 20), "b": (5, 5)})
        up, down = engine.db.traffic_sum(["a"], "2026-12-17", "2026-12-17")
        self.assertEqual((up, down), (110, 220))
        engine.cfg.data["traffic_quotas"] = {
            "global": {"monthly_limit_gb": 1000, "reset_day": 1}
        }
        usage = engine.quota_usage("kernel", "", "month")
        self.assertEqual(usage["limit_gb"], 1000)
        self.assertIsNotNone(usage["remaining_pct"])
        engine.db.close()

    def test_month_window_reset_day(self):
        engine, _ = self.make_engine()
        start, end = engine.month_window(5)
        self.assertTrue(start.endswith("-05"))
        self.assertEqual(end, __import__("datetime").date.today().isoformat())
        start25, _ = engine.month_window(25)
        self.assertTrue(start25.endswith("-25"))
        engine.db.close()

    def test_rule_validation_depth_refs_cycle(self):
        engine, _ = self.make_engine()

        def leaf():
            return {
                "type": "metric",
                "metric": "node_count",
                "scope": {"type": "group", "name": "🚀 节点选择"},
                "op": "gt",
                "value": 0,
            }

        condition = leaf()
        for _ in range(8):
            condition = {"type": "and", "items": [condition]}
        rule = {
            "id": "r1",
            "name": "deep",
            "condition": condition,
            "actions": [
                {"type": "switch_group", "group": "🚀 节点选择", "to": "best_leaf"}
            ],
        }
        errors, _ = engine.validate_rule_v2(rule)
        self.assertTrue(any("7 层" in e for e in errors))

        engine.cfg.data["rules"] = [
            {
                "id": "a",
                "name": "a",
                "condition": {"type": "ref", "rule_id": "b"},
                "actions": [{"type": "alert"}],
            },
            {
                "id": "b",
                "name": "b",
                "condition": {"type": "ref", "rule_id": "a"},
                "actions": [{"type": "alert"}],
            },
        ]
        errors, _ = engine.validate_rule_v2(engine.cfg.data["rules"][0])
        self.assertTrue(any("循环" in e for e in errors))
        engine.db.close()


class StorageTest(unittest.TestCase):
    def test_dedupe_and_rename(self):
        tmp = tempfile.mkdtemp()
        db = DB(os.path.join(tmp, "a.db"))
        row = ("node-a", "fp1", "p", "http://x/204", 100, 80, 1, "kernel")
        self.assertEqual(db.insert_samples([row]), 1)
        self.assertEqual(db.insert_samples([row]), 0)
        db.rename_node_samples("node-a", "node-b")
        self.assertEqual(db.latest_sample_ts("node-a", "http://x/204"), 0)
        self.assertEqual(db.latest_sample_ts("node-b", "http://x/204"), 100)
        db.close()

    def test_manual_freeze_only_selectors(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.now_map = {"sel": "A", "auto": "A"}
        engine.detect_manual(
            {
                "sel": {"type": "Selector", "all": ["A", "B"], "now": "B"},
                "auto": {"type": "URLTest", "all": ["A", "B"], "now": "B"},
            }
        )
        frozen = engine.db.get_group_state("sel")["frozen_until"]
        self.assertIsNotNone(frozen)
        self.assertIsNone(engine.db.get_group_state("auto")["frozen_until"])
        engine.stop()
        engine.db.close()

    def test_dry_run_default_window(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save({"data_dir": tmp})
        engine = Engine(cfg_path)
        self.assertTrue(engine.dry_run_active(1000))
        self.assertFalse(engine.dry_run_active(1000 + 25 * 3600))
        engine.stop()
        engine.db.close()

    def test_config_merge(self):
        merged = deep_merge(DEFAULT_CONFIG, {"mode": "recommend"})
        self.assertEqual(merged["mode"], "recommend")
        self.assertEqual(merged["freeze"]["hours"], 6)
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "config.json")
        cfg = Config(path)
        cfg.save({"mode": "switch"})
        cfg2 = Config(path)
        self.assertEqual(cfg2.data["mode"], "switch")
        self.assertEqual(cfg2.data["database"]["max_mb"], 150)


if __name__ == "__main__":
    unittest.main()
