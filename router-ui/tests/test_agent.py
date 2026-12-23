import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.config import Config, DEFAULT_CONFIG, deep_merge
from agent.db import DB
from agent.engine import (
    KERNEL_TOTAL_KEY,
    Engine,
    is_builtin,
    latency_score,
    normalize_sample_rows,
    stability_score,
)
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

    def test_provider_traffic_survives_node_rename(self):
        import datetime

        engine, _ = self.make_engine()
        today = datetime.date.today().isoformat()
        engine.db.add_traffic_daily(
            today,
            {"old-node": (100, 200), "new-node": (10, 20), "__KERNEL_TOTAL__": (999, 999)},
            {"old-node": "p1", "new-node": "p1"},
        )
        engine.cfg.data["traffic_quotas"] = {
            "provider:p1": {"daily_limit_gb": 5}
        }
        usage = engine.quota_usage("provider", "p1", "today")
        self.assertAlmostEqual(
            usage["used_gb"], round(330 / (1024.0 ** 3), 3), places=3
        )
        series = engine.db.traffic_series_by_provider(
            "p1", today, today
        )
        self.assertEqual(len(series), 1)
        up, down = engine.db.traffic_sum_by_provider("p1", today, today)
        self.assertEqual((up, down), (110, 220))
        self.assertEqual(
            engine.quota_usage("provider", "p2", "today")["used_gb"], 0.0
        )
        engine.db.close()

    def test_traffic_provider_backfill_matches_old_node_prefix(self):
        import datetime

        engine, _ = self.make_engine()
        day = datetime.date.today().isoformat()
        engine.db.add_traffic_daily(day, {"cf789-old-1": (100, 200)})
        engine.db.add_traffic_daily(
            day, {"cf789-old-2": (10, 20), "__KERNEL_TOTAL__": (999, 999)}
        )
        engine.providers = {
            "cf789": {
                "proxies": [
                    {"name": "cf789-new-1"},
                    {"name": "cf789-new-2"},
                ]
            }
        }
        engine.node_provider_map = engine._node_provider_map()
        changed = engine._backfill_traffic_providers()
        self.assertEqual(changed, 2)
        up, down = engine.db.traffic_sum_by_provider("cf789", day, day)
        self.assertEqual((up, down), (110, 220))
        self.assertNotIn(
            "__KERNEL_TOTAL__", engine._traffic_provider_aliases(
                engine.node_provider_map
            )
        )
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

    def test_prune_counts_wal_and_enforces_cap(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "a.db")
        db = DB(path)
        now = int(time.time())
        rows = [
            ("node-%d" % (i % 20), "fp", "p", "http://x/204", now - i, 100, 1, "kernel")
            for i in range(6000)
        ]
        db.insert_samples(rows)
        before = db.file_size_mb()
        self.assertGreater(before, 0.3)
        stats = db.prune(
            samples_days=30,
            decisions_days=30,
            max_mb=0.3,
            snapshots_days=30,
            cf_days=30,
            connection_days=30,
        )
        self.assertNotIn("error", stats)
        self.assertTrue(stats["vacuumed"])
        self.assertGreater(stats["size_cap_deleted"], 0)
        self.assertLess(stats["size_mb"], before)
        self.assertLessEqual(stats["size_mb"], 0.3)
        db.insert_samples(
            [("node-w", "fp", "p", "http://x/204", now + i, 100, 1, "kernel") for i in range(2000)]
        )
        db.prune(
            samples_days=30,
            decisions_days=30,
            max_mb=50,
            snapshots_days=30,
            cf_days=30,
            connection_days=30,
        )
        self.assertLess(os.path.getsize(path + "-wal"), 1024 * 1024)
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


class ColorScoringTest(unittest.TestCase):
    def _engine(self, scoring=None):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        scoring = dict(scoring or {})
        scoring.setdefault("health_gate", {"enabled": False})
        scoring.setdefault("score_mode", "recent")
        scoring.setdefault("recent_n", 6)
        scoring.setdefault("min_samples", 5)
        cfg.save({"data_dir": tmp, "scoring": scoring})
        return Engine(cfg_path)

    def _seq(self, engine, node, delays, spacing=90, end_age=30, source="kernel"):
        now = int(time.time())
        url = engine.cfg.data["sampling"]["test_url"]
        rows = []
        total = len(delays)
        for idx, delay in enumerate(delays):
            ts = now - end_age - spacing * (total - 1 - idx)
            ok = 1 if delay and 0 < delay < 5000 else 0
            rows.append((node, "", "p", url, ts, int(delay or 0), ok, source))
        engine.db.insert_samples(rows)

    def test_normalize_timeout_and_dedupe(self):
        x = normalize_sample_rows(
            [
                {"ts": 1, "delay": 5000, "ok": 1, "source": "kernel"},
                {"ts": 2, "delay": 200, "ok": 1, "source": "active"},
                {"ts": 2, "delay": 100, "ok": 1, "source": "kernel"},
            ]
        )
        self.assertEqual(len(x), 2)
        self.assertEqual(x[0]["ok"], 0)
        self.assertEqual(x[1]["delay"], 100)
        self.assertEqual(x[1]["source"], "kernel")

    def test_overlay_sequence_and_green_cap(self):
        engine = self._engine()
        self._seq(
            engine,
            "n1",
            [200, 220, 480, 240, 700, 250],
        )
        info = engine.compute_node_score("n1")
        self.assertEqual(info["score_plan"], "overlay")
        self.assertEqual(info["color_string"], "G G Y G R G")
        self.assertIsNotNone(info["base_score"])
        self.assertLess(info["color_adj"], 0)
        self.assertEqual(
            info["score"], max(0, min(100, round(info["base_score"] + info["color_adj"])))
        )
        engine.db.close()

        engine2 = self._engine()
        self._seq(engine2, "n2", [200, 210, 220, 230, 240, 250])
        info2 = engine2.compute_node_score("n2")
        self.assertEqual(info2["color"]["adj"], 6)
        self.assertEqual(info2["color"]["effective_green_streak"], 4)
        self.assertEqual(info2["color_string"], "G G G G G G")
        engine2.db.close()

    def test_latest_red_and_only_fallback(self):
        engine = self._engine()
        self._seq(engine, "r1", [200, 200, 200, 200, 200, 0])
        info = engine.compute_node_score("r1")
        self.assertEqual(info["latest_color"], "red")
        self.assertEqual(info["color"]["adj"], -16)
        self.assertFalse(info["only_fallback"])
        engine.db.close()

        engine2 = self._engine()
        self._seq(engine2, "r2", [200, 200, 200, 0, 0, 0])
        info2 = engine2.compute_node_score("r2")
        self.assertEqual(info2["color"]["red_streak"], 3)
        self.assertTrue(info2["only_fallback"])
        self.assertTrue(info2["color"]["only_fallback"])
        self.assertEqual(
            info2["color"]["adj"],
            -16 - 8 - 8,
        )
        engine2.db.close()

    def test_gap_and_red_recovery_delay(self):
        engine = self._engine(
            scoring={
                "color": {
                    "window_minutes": 120,
                    "gap_minutes": 15,
                }
            }
        )
        self._seq(engine, "g1", [200, 210, 220, 230, 240, 250], spacing=16 * 60)
        info = engine.compute_node_score("g1")
        self.assertEqual(info["color"]["gap_count"], 5)
        self.assertEqual(info["color"]["green_streak"], 1)
        self.assertEqual(info["color"]["effective_green_streak"], 1)
        self.assertEqual(info["color"]["adj"], -8.5)
        engine.db.close()

        engine2 = self._engine()
        self._seq(engine2, "g2", [200, 200, 0, 200])
        info2 = engine2.compute_node_score("g2")
        self.assertEqual(info2["color_string"], "G G R G")
        self.assertEqual(info2["color"]["green_streak"], 1)
        self.assertEqual(info2["color"]["effective_green_streak"], 0)
        engine2.db.close()

    def test_stale_and_plans_and_group_threshold(self):
        engine = self._engine(
            scoring={"color": {"window_minutes": 60}}
        )
        self._seq(engine, "s1", [200, 210, 220, 230, 240], end_age=700)
        info = engine.compute_node_score("s1")
        self.assertTrue(info["stale"])
        self.assertFalse(info["eligible"])
        engine.db.close()

        engine2 = self._engine(scoring={"score_plan": "classic"})
        self._seq(engine2, "p1", [200, 200, 200, 200, 200, 0])
        info2 = engine2.compute_node_score("p1")
        self.assertEqual(info2["score"], info2["base_score"])
        engine2.db.close()

        engine3 = self._engine(scoring={"score_plan": "independent"})
        self._seq(engine3, "p2", [200, 200, 200, 200, 200, 0])
        info3 = engine3.compute_node_score("p2")
        w = engine3.cfg.data["scoring"]["weights"]
        total_w = w["latency"] + w["stability"] + w["successRate"]
        expected = round(
            (
                info3["latency"] * w["latency"]
                + info3["color_quality"] * (w["stability"] + w["successRate"])
            )
            / total_w
        )
        self.assertEqual(info3["score"], expected)
        engine3.db.close()

        engine4 = self._engine()
        engine4.cfg.update(
            {
                "groups": {
                    "grp": {
                        "color_thresholds": {
                            "green_max_ms": 1000,
                            "yellow_max_ms": 2000,
                        }
                    }
                }
            }
        )
        self._seq(engine4, "p3", [700, 700, 700, 700, 700])
        global_info = engine4.compute_node_score("p3")
        group_info = engine4.compute_node_score("p3", group="grp")
        self.assertEqual(global_info["latest_color"], "red")
        self.assertEqual(group_info["latest_color"], "green")
        engine4.db.close()


class LogAndTrafficTest(unittest.TestCase):
    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save({"data_dir": tmp})
        return Engine(cfg_path)

    def test_rule_log_merge_and_dedupe(self):
        engine = self._engine()
        rule = {"id": "r1", "name": "测试规则"}
        check = {"annotated": {}}
        switched = [
            {
                "type": "switch_group",
                "group": "G",
                "target": "A",
                "ok": True,
                "status": "switched",
            }
        ]
        self.assertFalse(
            engine._log_rule_hit(rule, check, switched, ["G"], False, 1)
        )
        self.assertEqual(len(engine.db.list_decisions(50)), 0)
        frozen = [
            {
                "type": "switch_group",
                "group": "G",
                "target": "A",
                "ok": False,
                "status": "frozen",
            }
        ]
        self.assertTrue(
            engine._log_rule_hit(rule, check, frozen, ["G"], False, 1)
        )
        self.assertFalse(
            engine._log_rule_hit(rule, check, frozen, ["G"], False, 1)
        )
        rows = engine.db.list_decisions(50)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["mode"], "rule")
        detail = rows[0]["detail"]
        if isinstance(detail, str):
            detail = json.loads(detail)
        self.assertEqual(detail["outcome"], "frozen")
        engine.db.close()

    def test_traffic_kernel_calibration_and_node_estimate(self):
        import datetime

        engine = self._engine()
        today = datetime.date.today().isoformat()
        mb = 1024 * 1024
        engine.db.add_traffic_daily(
            today,
            {
                "nodeA": [100 * mb, 200 * mb],
                KERNEL_TOTAL_KEY: [400 * mb, 600 * mb],
            },
        )
        engine.cfg.update({"traffic_quotas": {"global": {"daily_limit_gb": 10}}})
        usage = engine.quota_usage("kernel", "", "today")
        self.assertEqual(usage["source"], "kernel_counter")
        self.assertFalse(usage["estimate"])
        self.assertAlmostEqual(
            usage["used_gb"], round(1000 * mb / (1024.0 ** 3), 3), places=3
        )
        self.assertAlmostEqual(
            usage["auto_up_gb"], round(400 * mb / (1024.0 ** 3), 3), places=3
        )
        node_usage = engine.quota_usage("node", "nodeA", "today")
        self.assertEqual(node_usage["source"], "node_estimate")
        self.assertTrue(node_usage["estimate"])
        self.assertAlmostEqual(
            node_usage["used_gb"], round(300 * mb / (1024.0 ** 3), 3), places=3
        )
        engine.db.close()


class CloudflareAndLoadTest(unittest.TestCase):
    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save({"data_dir": tmp})
        return Engine(cfg_path)

    def test_load_penalty_and_cf_scope_summary(self):
        engine = self._engine()
        engine.cfg.update(
            {
                "connections": {
                    "load_penalty": {
                        "enabled": True,
                        "providers": ["cf456"],
                        "start_connections": 100,
                        "max_penalty": 10,
                    }
                },
                "cloudflare": {
                    "stale_minutes": 15,
                    "daily_limit": 100000,
                    "accounts": [
                        {
                            "name": "cf456",
                            "account_id": "acc1",
                            "api_token": "tok",
                            "providers": ["cf456"],
                            "enabled": True,
                        }
                    ],
                },
            }
        )
        engine.node_provider_map = {"n1": "cf456", "n2": "other"}
        engine.connections_cache = {"n1": 200, "n2": 500}
        self.assertEqual(engine.node_load_penalty("n1"), (10.0, 200))
        self.assertEqual(engine.node_load_penalty("n2"), (0.0, 500))
        engine.providers = {"cf456": {"proxies": [{"name": "n1"}]}}
        now = int(time.time())
        data = {
            "account_id": "acc1",
            "requests": 80000,
            "errors": 5,
            "subrequests": 10,
            "daily_limit": 100000,
            "used_pct": 80.0,
            "remaining_pct": 20.0,
            "period_start": "x",
            "period_end": "y",
        }
        engine.db.cf_save_success("cf456", data, now)
        summary = engine.cf_scope_summary("provider", "cf456")
        self.assertEqual(summary["fresh"], 1)
        self.assertEqual(summary["requests"], 80000)
        self.assertEqual(summary["used_pct"], 80.0)
        engine.db.cf_save_success("cf456", data, now - 1000)
        stale = engine.cf_scope_summary("provider", "cf456")
        self.assertEqual(stale["fresh"], 0)
        engine.connections_cache = {"n1": 120}
        engine.conn_history = [
            {"ts": now - 10, "active": {"n1": 100}, "new": {"n1": 3}},
            {"ts": now - 20, "active": {"n1": 80}, "new": {"n1": 2}},
        ]
        metrics = engine.connection_scope_metrics("provider", "cf456")
        self.assertEqual(metrics["active"], 120)
        self.assertEqual(metrics["avg_5m"], 90.0)
        self.assertEqual(metrics["new_5m"], 5)
        engine.db.close()


class CfDeltaMetricTest(unittest.TestCase):
    def test_cf_used_pct_and_requests_delta(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        table = {
            "cf456": {"fresh": 1, "used_pct": 24.4, "requests": 24400},
            "cf789": {"fresh": 1, "used_pct": 14.3, "requests": 14300},
        }
        engine.cf_scope_summary = lambda t, n: table.get(n)
        pct = engine.metric_value_v2(
            "cf_used_pct_delta",
            {"type": "provider", "name": "cf456"},
            compare_scope={"type": "provider", "name": "cf789"},
        )
        self.assertEqual(pct, 10.1)
        req = engine.metric_value_v2(
            "cf_requests_delta",
            {"type": "provider", "name": "cf456"},
            compare_scope={"type": "provider", "name": "cf789"},
        )
        self.assertEqual(req, 10100)
        table["cf789"] = {"fresh": 0, "used_pct": None, "requests": None}
        self.assertIsNone(
            engine.metric_value_v2(
                "cf_used_pct_delta",
                {"type": "provider", "name": "cf456"},
                compare_scope={"type": "provider", "name": "cf789"},
            )
        )
        engine.db.close()


class HotProbeAndEmergencyTest(unittest.TestCase):
    def _hot_engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save(
            {
                "data_dir": tmp,
                "manage_all_groups": True,
                "mode": "switch",
                "dry_run": {"hours": 0, "until": 1},
                "sampling": {
                    "hot_probe": {
                        "enabled": True,
                        "interval_sec": 30,
                        "timeout_ms": 3000,
                        "concurrency": 2,
                        "candidate_count": 3,
                    }
                },
                "anti_flap": {
                    "cooldown_sec": 300,
                    "max_switches_per_hour": 10,
                    "rule_margin": 3,
                    "emergency_enabled": True,
                    "emergency_cooldown_sec": 60,
                    "emergency_max_switches_per_hour": 15,
                },
            }
        )
        engine = Engine(cfg_path)
        engine.proxies = {
            "G": {"name": "G", "type": "Selector", "all": ["a", "b"], "now": "a"},
            "a": {"name": "a", "type": "Vless"},
            "b": {"name": "b", "type": "Vless"},
        }
        engine.node_provider_map = {}
        engine.fp_map = {}

        class FakeClient:
            def __init__(self, owner):
                self.owner = owner
                self.calls = []
                self.group_calls = []
                self.select_calls = []
                self.delay_value = 120

            def delay(self, name, url, timeout_ms=5000):
                self.calls.append((name, timeout_ms))
                return self.delay_value

            def group_delay(self, group, url, timeout_ms=5000):
                self.group_calls.append((group, timeout_ms))
                return {"a": 0}

            def get_providers(self):
                return {}

            def select(self, group, target):
                self.select_calls.append((group, target))
                self.owner.proxies[group]["now"] = target

        engine.client = FakeClient(engine)
        return engine

    def test_hot_probe_samples_current_and_verifies_on_failure(self):
        engine = self._hot_engine()
        url = engine.cfg.data["sampling"]["test_url"]
        res = engine.hot_probe()
        self.assertEqual(res["tested"], 1)
        self.assertEqual(res["failed"], [])
        latest = engine.db.latest_samples("a", url, 1)[-1]
        self.assertEqual(latest["source"], "hot_probe")
        self.assertEqual(latest["delay"], 120)
        self.assertEqual(latest["ok"], 1)
        self.assertEqual(engine.client.calls[0], ("G", 3000))
        self.assertEqual(engine.client.group_calls, [])

        engine.db.conn.execute("DELETE FROM samples")
        engine.db.conn.commit()
        engine.client.delay_value = 0
        res = engine.hot_probe()
        self.assertEqual(res["failed"], ["a"])
        latest = engine.db.latest_samples("a", url, 1)[-1]
        self.assertEqual(latest["ok"], 0)
        self.assertEqual(engine.client.group_calls[0][0], "G")
        decided = [x for x in engine.db.list_decisions(20) if x["reason"] == "hot_probe_failed"]
        self.assertTrue(decided)
        engine.db.close()

    def test_current_health_metrics(self):
        engine = self._hot_engine()
        now = int(time.time())
        url = engine.cfg.data["sampling"]["test_url"]
        engine.db.insert_samples(
            [
                ("a", "", "", url, now - 90, 100, 1, "kernel"),
                ("a", "", "", url, now - 60, 100, 1, "kernel"),
                ("a", "", "", url, now - 30, 0, 0, "hot_probe"),
                ("a", "", "", url, now - 10, 0, 0, "hot_probe"),
            ]
        )
        g = {"type": "group", "name": "G"}
        self.assertEqual(engine.metric_value_v2("current_fail_streak", g), 2)
        self.assertEqual(engine.metric_value_v2("current_latest_ok", g), 0)
        age = engine.metric_value_v2("current_latest_age_sec", g)
        self.assertGreaterEqual(age, 10)
        engine.node_score = lambda node, group=None: {"eligible": True}
        self.assertEqual(engine.metric_value_v2("current_usable", g), 1)
        engine.node_score = lambda node, group=None: {"eligible": False}
        self.assertEqual(engine.metric_value_v2("current_usable", g), 0)
        engine.proxies["P"] = {
            "name": "P",
            "type": "Selector",
            "all": ["G"],
            "now": "G",
        }
        engine.node_score = lambda node, group=None: {"eligible": True}
        engine.resolve = lambda name, depth=0: {"score": 90}
        self.assertEqual(
            engine.metric_value_v2("current_usable", {"type": "group", "name": "P"}),
            1,
        )
        engine.resolve = lambda name, depth=0: None
        self.assertEqual(
            engine.metric_value_v2("current_usable", {"type": "group", "name": "P"}),
            0,
        )
        engine.db.close()

    def test_emergency_bypasses_normal_cooldown_with_own_cooldown(self):
        engine = self._hot_engine()
        now = int(time.time())
        state = engine.db.get_group_state("G")
        state["last_switch_at"] = now - 10
        state["switches"] = [now - 10]
        engine.db.save_group_state(state)
        box = {}
        ok = engine.apply_switch(
            "G", "b", "rule:normal", {}, status_out=box
        )
        self.assertFalse(ok)
        self.assertEqual(box["result"], "cooldown")
        box = {}
        ok = engine.apply_switch(
            "G", "b", "rule:emergency", {}, emergency=True, status_out=box
        )
        self.assertTrue(ok)
        self.assertEqual(box["result"], "switched")
        state = engine.db.get_group_state("G")
        self.assertEqual(state["last_emergency_at"], state["last_switch_at"])
        box = {}
        ok = engine.apply_switch(
            "G", "a", "rule:emergency2", {}, emergency=True, status_out=box
        )
        self.assertFalse(ok)
        self.assertEqual(box["result"], "emergency_cooldown")
        engine.db.close()

    def test_best_leaf_and_set_hysteresis_keep_current(self):
        engine = self._hot_engine()
        engine.node_score = lambda node, group=None: {
            "eligible": True,
            "median_ms": 100,
            "last_ts": 1,
        }
        scores = {"a": 96.0, "b": 97.0}
        engine.effective_node_score = (
            lambda node, group=None: (scores[node], 0.0, 0)
        )
        detail = engine.resolve_action_target_detail("G", "best_leaf")
        self.assertEqual(detail["target"], "a")
        self.assertTrue(detail.get("keep_current"))
        scores["b"] = 100.0
        detail = engine.resolve_action_target_detail("G", "best_leaf")
        self.assertEqual(detail["target"], "b")
        self.assertFalse(detail.get("keep_current"))

        engine.get_set = lambda sid: {"id": sid}
        engine.set_members = lambda set_def: {"a", "b"}
        engine._action_pool_entries = lambda group: [
            ("a", "a", 96.0),
            ("b", "b", 97.0),
        ]
        detail = engine.resolve_action_target_detail("G", "set:x")
        self.assertEqual(detail["target"], "a")
        self.assertTrue(detail.get("keep_current"))
        engine.cfg.data["anti_flap"]["rule_margin"] = 0
        detail = engine.resolve_action_target_detail("G", "set:x")
        self.assertEqual(detail["target"], "b")
        engine.db.close()


class EgressAffinityTest(unittest.TestCase):
    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save(
            {
                "data_dir": tmp,
                "manage_all_groups": True,
                "mode": "switch",
                "dry_run": {"hours": 0, "until": 1},
                "egress": {
                    "enabled": True,
                    "groups": {
                        "G": {
                            "provider": "prov",
                            "rep_group": "R",
                            "probe_group": "P",
                        }
                    },
                    "same_ip_min_score": 60,
                    "rep_probe_interval_sec": 60,
                    "same_ip_timeout_ms": 2000,
                    "other_ip_candidates": 2,
                },
                "anti_flap": {"rule_margin": 3},
            }
        )
        engine = Engine(cfg_path)
        engine.proxies = {
            "G": {
                "name": "G",
                "type": "Selector",
                "all": ["A-1.1.1.1", "B-1.1.1.1", "C-2.2.2.2"],
                "now": "A-1.1.1.1",
            },
            "R": {
                "name": "R",
                "type": "Selector",
                "all": ["A-1.1.1.1", "C-2.2.2.2"],
                "now": "A-1.1.1.1",
            },
            "P": {
                "name": "P",
                "type": "Selector",
                "all": ["A-1.1.1.1", "B-1.1.1.1", "C-2.2.2.2"],
                "now": "A-1.1.1.1",
            },
            "A-1.1.1.1": {"name": "A-1.1.1.1", "type": "Vless"},
            "B-1.1.1.1": {"name": "B-1.1.1.1", "type": "Vless"},
            "C-2.2.2.2": {"name": "C-2.2.2.2", "type": "Vless"},
        }
        engine.node_provider_map = {"A-1.1.1.1": "prov", "B-1.1.1.1": "prov"}
        engine.fp_map = {}

        class FakeClient:
            def __init__(self):
                self.selects = []
                self.delays = []
                self.group_delays = []

            def select(self, group, target):
                self.selects.append((group, target))

            def delay(self, group, url, timeout_ms=5000):
                self.delays.append((group, timeout_ms))
                return 120

            def group_delay(self, group, url, timeout_ms=5000):
                self.group_delays.append((group, timeout_ms))
                return {"A-1.1.1.1": 100, "C-2.2.2.2": 0}

        engine.client = FakeClient()
        return engine

    def test_same_egress_preferred_then_fallback(self):
        engine = self._engine()
        scores = {"A-1.1.1.1": 70.0, "B-1.1.1.1": 80.0, "C-2.2.2.2": 99.0}
        engine.node_score = lambda node, group=None: {
            "eligible": True,
            "median_ms": 100,
            "last_ts": 1,
            "score": scores[node],
            "qualified": True,
        }
        engine.effective_node_score = (
            lambda node, group=None: (scores[node], 0.0, 0)
        )
        engine.egress_probed["G"] = {"B-1.1.1.1": int(time.time())}
        detail = engine.resolve_action_target_detail("G", "best_leaf")
        self.assertEqual(detail["target"], "B-1.1.1.1")
        self.assertTrue(detail.get("same_egress_preferred"))
        self.assertEqual(detail.get("egress_ip"), "1.1.1.1")

        scores["A-1.1.1.1"] = 40.0
        scores["B-1.1.1.1"] = 50.0
        detail = engine.resolve_action_target_detail("G", "best_leaf")
        self.assertEqual(detail["target"], "C-2.2.2.2")
        self.assertFalse(detail.get("same_egress_preferred"))
        engine.db.close()

    def test_egress_single_probe_and_rep_probe(self):
        engine = self._engine()
        url = engine.cfg.data["sampling"]["test_url"]
        delay = engine._egress_probe_single("G", "B-1.1.1.1", url, 2000)
        self.assertEqual(delay, 120)
        self.assertEqual(engine.client.selects[-1], ("P", "B-1.1.1.1"))
        self.assertEqual(engine.client.delays[-1], ("P", 2000))
        latest = engine.db.latest_samples("B-1.1.1.1", url, 1)[-1]
        self.assertEqual(latest["source"], "egress_probe")
        self.assertIn("B-1.1.1.1", engine.egress_probed.get("G", {}))

        res = engine.egress_rep_probe()
        self.assertTrue(res["tested"])
        self.assertEqual(engine.client.group_delays[-1][0], "R")
        latest_a = engine.db.latest_samples("A-1.1.1.1", url, 1)[-1]
        self.assertEqual(latest_a["source"], "egress_probe")
        self.assertEqual(engine.now_map["P"], "B-1.1.1.1")
        self.assertEqual(engine.agent_targets["P"], "B-1.1.1.1")
        engine.db.close()

    def test_internal_probe_group_not_frozen_by_manual_detection(self):
        engine = self._engine()
        engine.now_map["P"] = "A-1.1.1.1"
        engine.agent_targets["P"] = "B-1.1.1.1"
        engine.detect_manual(engine.proxies)
        state = engine.db.get_group_state("P")
        self.assertIsNone(state.get("frozen_until"))
        self.assertIsNone(state.get("last_manual_switch_at"))
        engine.db.close()

    def test_egress_meta_lists_egress_candidates(self):
        engine = self._engine()
        meta = engine.egress_meta()
        g = next(item for item in meta["groups"] if item["name"] == "G")
        self.assertTrue(g["can_egress"])
        self.assertEqual(g["ipv4_node_count"], 3)
        self.assertEqual(g["ip_count"], 2)
        self.assertIn("prov", g["providers"])
        engine.db.close()

    def test_egress_ip_history_returns_nodes_and_delay_series(self):
        engine = self._engine()
        url = engine.cfg.data["sampling"]["test_url"]
        now = int(time.time())
        engine.db.insert_samples(
            [("A-1.1.1.1", "", "prov", url, now - 60, 123, 1, "test")]
        )
        data = engine.egress_ip_history("G", "1.1.1.1", 6)
        names = [item["node"] for item in data["nodes"]]
        self.assertEqual(names, ["A-1.1.1.1", "B-1.1.1.1"])
        self.assertIn("delay_ms", data["nodes"][0]["history"])
        self.assertEqual(
            data["nodes"][0]["history"]["delay_ms"][-1][1], 123
        )
        self.assertEqual(len(data["nodes"][0]["recent_samples"]), 1)
        self.assertEqual(data["nodes"][0]["recent_samples"][0]["delay"], 123)
        self.assertEqual(data["nodes"][0]["stats"]["sample_count"], 1)
        self.assertEqual(data["nodes"][0]["stats"]["success_pct"], 100.0)
        self.assertEqual(data["nodes"][0]["stats"]["green_count"], 1)
        self.assertEqual(data["nodes"][0]["stats"]["green_pct"], 100.0)
        self.assertIn("avg_score", data["nodes"][0]["stats"])
        self.assertIn("avg_stability", data["nodes"][0]["stats"])
        with self.assertRaises(ValueError):
            engine.egress_ip_history("NOPE", "1.1.1.1", 6)
        engine.db.close()

    def test_egress_overview_groups_and_sorting(self):
        engine = self._engine()
        scores = {"A-1.1.1.1": 70.0, "B-1.1.1.1": 85.0, "C-2.2.2.2": 99.0}
        engine.node_score = lambda node, group=None: {
            "eligible": node != "C-2.2.2.2",
            "qualified": node != "C-2.2.2.2",
            "recent_pass": node != "C-2.2.2.2",
            "stale": node == "C-2.2.2.2",
            "last_ts": 1,
            "samples": 4,
            "score": scores[node],
            "median_ms": 100,
            "success_pct": 100.0,
            "recent_ok": 4,
            "recent_total": 4,
            "latest_color": "green",
            "color_string": "G G G G",
            "color": {
                "colors": [
                    {"ts": 1, "delay": 100, "ok": True, "color": "green"}
                ]
            },
            "ineligible_reasons": [],
            "gate_reasons": [],
            "stale_reason": None,
        }
        engine.effective_node_score = lambda node, group=None: (
            scores[node],
            0.0,
            0,
        )
        data = engine.egress_overview()
        self.assertEqual(len(data["providers"]), 1)
        provider = data["providers"][0]
        self.assertEqual(provider["group"], "G")
        self.assertEqual(provider["current_ip"], "1.1.1.1")
        self.assertEqual(provider["ip_group_count"], 2)
        self.assertTrue(provider["groups"][0]["is_current"])
        self.assertEqual(provider["groups"][0]["ip"], "1.1.1.1")
        self.assertEqual(provider["groups"][0]["best_node"], "B-1.1.1.1")
        self.assertEqual(provider["groups"][0]["node_count"], 2)
        self.assertEqual(provider["groups"][0]["untested_count"], 0)
        names = [n["name"] for n in provider["groups"][0]["nodes"]]
        self.assertEqual(names[0], "A-1.1.1.1")
        self.assertIn("B-1.1.1.1", names)
        self.assertEqual(provider["groups"][0]["nodes"][0]["colors"][0]["color"], "green")
        self.assertTrue(provider["groups"][0]["nodes"][0]["has_samples"])
        self.assertEqual(provider["cf_pause_pct"], 80.0)
        self.assertFalse(provider["rep_probe_paused"])
        engine.db.close()

    def test_egress_no_sample_fields_and_stale_reason(self):
        engine = self._engine()
        info = engine.compute_node_score("A-1.1.1.1", group="G")
        self.assertEqual(info["stale_reason"]["code"], "no_samples")
        self.assertNotIn("9999", info["stale_reason"]["text"])
        view = engine._egress_node_view("G", "A-1.1.1.1", "A-1.1.1.1")
        self.assertFalse(view["has_samples"])
        self.assertIsNone(view["age_sec"])
        self.assertEqual(view["reasons"], ["尚无测速样本（未测）；该 IP 分组还没有轮询记录"])
        engine.db.close()

    def test_egress_rep_nodes_fills_missing_ips_and_dynamic_probe(self):
        engine = self._engine()
        engine.proxies["R"]["all"] = ["A-1.1.1.1"]
        self.assertFalse(engine._egress_rep_group_complete("G"))
        reps = engine._egress_rep_nodes("G")
        self.assertIn("A-1.1.1.1", reps)
        self.assertIn("C-2.2.2.2", reps)
        url = engine.cfg.data["sampling"]["test_url"]
        res = engine.egress_rep_probe()
        self.assertTrue(res["tested"])
        self.assertEqual(res["tested"][0]["mode"], "dynamic")
        # 当前 IP 1.1.1.1 的兄弟节点 B 应随代表轮询一起被补测
        self.assertEqual(res["tested"][0]["sibling_nodes"], 1)
        self.assertTrue(engine.db.latest_samples("B-1.1.1.1", url, 5))
        self.assertTrue(engine.db.latest_samples("A-1.1.1.1", url, 5))
        engine.egress_rep_probe()
        self.assertTrue(engine.db.latest_samples("C-2.2.2.2", url, 5))
        engine.db.close()

    def test_egress_single_probe_unique_ts_fast_repeat(self):
        engine = self._engine()
        engine.cfg.data["scoring"]["min_samples"] = 4
        url = engine.cfg.data["sampling"]["test_url"]
        for _ in range(4):
            engine._egress_probe_single("G", "A-1.1.1.1", url, 2000)
        rows = engine.db.latest_samples("A-1.1.1.1", url, 10)
        self.assertEqual(len(rows), 4)
        info = engine.compute_node_score("A-1.1.1.1", group="G")
        self.assertEqual(info["samples"], 4)
        engine.db.close()

    def test_egress_rapid_qualify_fills_samples(self):
        engine = self._engine()
        engine.cfg.data["scoring"]["min_samples"] = 4
        url = engine.cfg.data["sampling"]["test_url"]
        now = int(time.time())
        engine.db.insert_samples(
            [("A-1.1.1.1", "", "prov", url, now - 5, 100, 1, "egress_probe")]
        )
        engine._invalidate_score_caches(["A-1.1.1.1"])
        calls = []

        def fake_probe(group, node, probe_url, timeout_ms):
            calls.append(node)
            ts = now - 4 + len(calls)
            engine.db.insert_samples(
                [(node, "", "prov", probe_url, ts, 100, 1, "egress_probe")]
            )
            engine._invalidate_score_caches([node])
            return 100

        engine._egress_probe_single = fake_probe
        extra = engine._egress_rapid_qualify(
            "G", [("A-1.1.1.1", 100)], url, 2000
        )
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(extra), 3)
        info = engine.compute_node_score("A-1.1.1.1", group="G")
        self.assertEqual(info["samples"], 4)
        self.assertEqual(info["recent_total"], 4)
        engine.db.close()

    def test_egress_switch_by_ip_picks_best_and_freezes(self):
        engine = self._engine()
        scores = {"A-1.1.1.1": 70.0, "B-1.1.1.1": 85.0, "C-2.2.2.2": 99.0}
        engine.node_score = lambda node, group=None: {
            "eligible": node == "B-1.1.1.1",
            "qualified": node == "B-1.1.1.1",
            "score": scores[node],
            "median_ms": 100,
            "color": {},
        }
        engine.effective_node_score = lambda node, group=None: (
            scores[node],
            0.0,
            0,
        )
        res = engine.egress_switch("G", ip="1.1.1.1")
        self.assertEqual(res["status"], "switched")
        self.assertEqual(res["target"], "B-1.1.1.1")
        self.assertEqual(engine.client.selects[-1], ("G", "B-1.1.1.1"))
        state = engine.db.get_group_state("G")
        self.assertGreater(state["frozen_until"], int(time.time()))
        self.assertEqual(engine.now_map["G"], "B-1.1.1.1")
        same = engine.egress_switch("G", node="B-1.1.1.1")
        self.assertEqual(same["status"], "same")
        with self.assertRaises(ValueError):
            engine.egress_switch("G", ip="9.9.9.9")
        engine.db.close()


class ProviderManualMigrationTest(unittest.TestCase):
    def test_provider_manual_migrated_to_traffic_quotas(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        cfg.save(
            {
                "data_dir": tmp,
                "providers_manual": {
                    "cf456": {
                        "total_gb": 100,
                        "used_gb": 20,
                        "expire_at": "2027-01-01",
                    }
                },
            }
        )
        engine = Engine(cfg_path)
        q = (engine.cfg.data.get("traffic_quotas") or {}).get("provider:cf456") or {}
        self.assertEqual(q.get("monthly_limit_gb"), 100)
        self.assertEqual(q.get("manual_used_monthly_gb"), 20)
        self.assertEqual(q.get("expire_at"), "2027-01-01")
        self.assertTrue(q.get("manual_monthly_key"))
        engine.db.close()


class DiagnosticsTest(unittest.TestCase):
    def _engine(self, cfg_patch=None):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        cfg = Config(cfg_path)
        base = {
            "data_dir": tmp,
            "manage_all_groups": True,
            "scoring": {
                "score_mode": "window",
                "window_minutes": 45,
                "min_samples": 3,
                "health_gate": {
                    "enabled": True,
                    "last_n": 6,
                    "max_fail": 2,
                    "min_success_pct": 60,
                },
            },
            "sampling": {
                "stale_minutes": 10,
                "active": {"enabled": True, "stale_minutes": 10},
            },
        }
        cfg.save(deep_merge(base, cfg_patch or {}))
        engine = Engine(cfg_path)
        engine.proxies = {
            "test": {"all": ["n1"], "now": "n1", "type": "Selector"},
            "n1": {"type": "Vmess"},
        }
        return engine

    def _seq(self, engine, node, delays, spacing=650, end_age=30):
        now = int(time.time())
        url = engine.cfg.data["sampling"]["test_url"]
        rows = []
        total = len(delays)
        for idx, delay in enumerate(delays):
            ts = now - end_age - spacing * (total - 1 - idx)
            rows.append((node, "", "p", url, ts, int(delay), 1, "kernel"))
        engine.db.insert_samples(rows)

    def test_gate_reasons_explain_insufficient_samples(self):
        engine = self._engine()
        self._seq(engine, "n1", [180, 190, 200, 210], spacing=650)
        info = engine.compute_node_score("n1")
        self.assertFalse(info["recent_pass"])
        self.assertFalse(info["eligible"])
        codes = [r["code"] for r in info["gate_reasons"]]
        self.assertIn("insufficient_samples", codes)
        self.assertIn("健康门槛", info["gate_reasons"][0]["setting"])
        self.assertTrue(
            any(r["code"] == "insufficient_samples" for r in info["ineligible_reasons"])
        )
        engine.db.close()

    def test_config_diagnostics_detects_gate_deadlock(self):
        engine = self._engine()
        self._seq(engine, "n1", [180, 190, 200, 210], spacing=650)
        data = engine.config_diagnostics()
        self.assertEqual(data["status"], "error")
        gate_issue = next(
            i for i in data["issues"] if i["id"] == "gate_samples:test"
        )
        patch = gate_issue["fixes"][0]["patch"]
        self.assertEqual(patch["scoring"]["health_gate"]["last_n"], 4)
        self.assertEqual(patch["sampling"]["stale_minutes"], 15)
        self.assertEqual(
            engine._sample_gap_info(["n1"])["median_sec"], 650
        )
        engine.db.close()


if __name__ == "__main__":
    unittest.main()
