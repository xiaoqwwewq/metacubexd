import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.config import (
    CONFIG_VERSION,
    Config,
    DEFAULT_CONFIG,
    deep_merge,
    migrate,
)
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

    def test_subsystem_errors_recorded_and_cleared(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine._record_subsystem_error("node_stats", RuntimeError("boom"))
        engine._record_subsystem_error("node_stats", RuntimeError("boom2"))
        errs = engine.health_summary().get("subsystem_errors") or {}
        self.assertEqual(errs["node_stats"]["count"], 2)
        self.assertEqual(errs["node_stats"]["message"], "boom2")
        engine.subsystem_errors.pop("node_stats", None)
        self.assertNotIn(
            "node_stats", engine.health_summary()["subsystem_errors"]
        )
        engine.stop()
        engine.db.close()

    def test_config_migrate_drops_dead_keys(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "config.json")
        raw = {
            "config_version": 1,
            "mode": "switch",
            "sampling": {
                "active_concurrency": 4,
                "active_max_nodes": 10,
                "active": {"max_nodes": 20, "keep": True},
            },
            "passive_traffic": {"enabled": True, "store_days": 14},
            "custom_future_key": {"x": 1},
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(raw, f)

        cfg = Config(path)
        self.assertEqual(cfg.data["config_version"], CONFIG_VERSION)
        self.assertNotIn("active_concurrency", cfg.data["sampling"])
        self.assertNotIn("active_max_nodes", cfg.data["sampling"])
        self.assertNotIn("store_days", cfg.data["passive_traffic"])
        self.assertEqual(cfg.data["sampling"]["active"]["max_nodes"], 20)
        self.assertTrue(cfg.data["sampling"]["active"]["keep"])
        self.assertTrue(cfg.data["passive_traffic"]["enabled"])
        self.assertEqual(cfg.data["custom_future_key"], {"x": 1})

        # Migration is persisted so the file stops carrying misleading keys.
        with open(path, encoding="utf-8") as f:
            on_disk = json.load(f)
        self.assertEqual(on_disk["config_version"], CONFIG_VERSION)
        self.assertNotIn("store_days", on_disk["passive_traffic"])

        # Second pass is a no-op.
        self.assertFalse(migrate(json.loads(json.dumps(cfg.data))))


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

    def test_emergency_rule_ignores_rule_margin_keep_current(self):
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
        detail = engine.resolve_action_target_detail(
            "G", "best_leaf", emergency=True
        )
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
        detail = engine.resolve_action_target_detail(
            "G", "set:x", emergency=True
        )
        self.assertEqual(detail["target"], "b")
        self.assertFalse(detail.get("keep_current"))
        engine.db.close()

    def test_emergency_respect_freeze_switch(self):
        engine = self._hot_engine()
        state = engine.db.get_group_state("G")
        state["frozen_until"] = int(time.time()) + 7200
        engine.db.save_group_state(state)
        box = {}
        ok = engine.apply_switch(
            "G", "b", "rule:emergency", {}, emergency=True,
            ignore_freeze=True, status_out=box
        )
        self.assertTrue(ok)
        self.assertEqual(box["result"], "switched")

        engine2 = self._hot_engine()
        state = engine2.db.get_group_state("G")
        state["frozen_until"] = int(time.time()) + 7200
        engine2.db.save_group_state(state)
        engine2.cfg.data["anti_flap"]["emergency_respect_freeze"] = True
        rule = {
            "name": "紧急",
            "emergency": True,
            "actions": [
                {"type": "switch_group", "group": "G", "to": "node:b"}
            ],
        }
        results = engine2.execute_actions_v2(rule, {}, emergency=True)
        self.assertEqual(results[0]["status"], "frozen")
        self.assertFalse(results[0]["ok"])
        engine.db.close()
        engine2.db.close()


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


class MaintenanceTest(unittest.TestCase):
    """prune + long-term stats compaction must not block the scheduler tick."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None
        return engine

    def _stub_tick_body(self, engine):
        """Remove network/eval steps so tick() only exercises maintenance."""
        engine.refresh = lambda: None
        engine.refresh_connections = lambda: None
        engine.active_probe = lambda force=False: {}
        engine.hot_probe = lambda: {}
        engine.egress_rep_probe = lambda: {}
        engine.evaluate_all = lambda: None
        engine.evaluate_rules_v2 = lambda: None
        engine.evaluate_rules = lambda: None
        engine.record_group_metrics = lambda now: None
        engine.record_node_snapshots = lambda now: None
        engine._resource_state = lambda: (True, {})

    def test_tick_does_not_wait_for_prune(self):
        engine = self._engine()
        self._stub_tick_body(engine)
        calls = []

        def slow_prune(**kwargs):
            calls.append(kwargs)
            time.sleep(0.6)
            return {"size_mb": 1.0}

        engine.db.prune = slow_prune
        engine.node_stats.maintain = lambda now: None

        started = time.time()
        engine.tick()
        elapsed = time.time() - started
        self.assertLess(elapsed, 0.5, "tick must not block on prune")
        self.assertTrue(engine.maint_state.get("running") or calls)
        self.assertTrue(engine.wait_for_maintenance(5.0))
        self.assertEqual(len(calls), 1)
        self.assertTrue(engine.maint_state.get("ok"))
        self.assertGreaterEqual(engine.maint_state.get("last_ms") or 0, 500)

        series = engine.db.metrics_series("tick_ms", 0, 50)
        self.assertTrue(series, "tick_ms metric should be recorded")
        self.assertLess(series[-1][1], 500, "tick_ms must not include prune time")

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_maintenance_once_records_subsystem_error(self):
        engine = self._engine()

        def boom(**kwargs):
            raise RuntimeError("prune failed")

        engine.db.prune = boom
        engine.node_stats.maintain = lambda now: None
        engine.maintenance_once(int(time.time()))

        errs = engine.subsystem_errors or {}
        self.assertIn("db_prune", errs)
        self.assertEqual(errs["db_prune"]["count"], 1)
        self.assertIn("prune failed", errs["db_prune"]["message"])

        def _raise(now):
            raise RuntimeError("maintain failed")

        engine.node_stats.maintain = _raise
        engine.db.prune = lambda **kwargs: {"size_mb": 1.0}
        engine.maintenance_once(int(time.time()))
        self.assertIn("node_stats_maintain", engine.subsystem_errors)

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_maintenance_is_single_flight(self):
        engine = self._engine()

        def slow_prune(**kwargs):
            time.sleep(0.5)
            return {"size_mb": 1.0}

        engine.db.prune = slow_prune
        engine.node_stats.maintain = lambda now: None

        self.assertTrue(engine._spawn_maintenance(int(time.time())))
        self.assertFalse(engine._spawn_maintenance(int(time.time())))
        self.assertTrue(engine.wait_for_maintenance(5.0))
        self.assertTrue(engine._spawn_maintenance(int(time.time())))
        self.assertTrue(engine.wait_for_maintenance(5.0))

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_resource_status_exposes_maintenance(self):
        engine = self._engine()
        info = engine.resource_status()
        self.assertIn("maintenance", info)
        self.assertIn("running", info["maintenance"])
        self.assertIn("due", info["maintenance"])
        engine.passive.stop(flush=False)
        engine.db.close()


    def test_tick_records_phase_breakdown(self):
        engine = self._engine()
        self._stub_tick_body(engine)
        engine.cfg.data["mode"] = "switch"
        engine.db.prune = lambda **kwargs: {"size_mb": 1.0}
        engine.node_stats.maintain = lambda now: None

        engine.tick()
        engine.wait_for_maintenance(5.0)

        for name in (
            "refresh",
            "connections",
            "active_probe",
            "hot_probe",
            "egress_probe",
            "evaluate",
            "rules",
            "snapshots",
        ):
            self.assertIn(name, engine.tick_phases, name)
            self.assertGreaterEqual(engine.tick_phases[name], 0)
            series = engine.db.metrics_series("tick_phase:" + name, 0, 20)
            self.assertTrue(series, name)

        info = engine.resource_status()
        phases = info.get("tick_phases") or {}
        for name in ("refresh", "evaluate", "rules"):
            self.assertIn(name, phases)
            self.assertIn("avg_ms", phases[name])
            self.assertGreaterEqual(phases[name]["count"], 1)

        engine.passive.stop(flush=False)
        engine.db.close()
class MetricLazyScoreTest(unittest.TestCase):
    """Rule metrics that never look at a score must not score any node."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.proxies = {
            "g1": {"all": ["n1", "n2"], "now": "n1", "type": "Selector"},
            "n1": {"type": "Vmess"},
            "n2": {"type": "Vmess"},
        }
        calls = []
        real = engine.compute_node_score

        def spy(node, cfg=None, group=None):
            calls.append(node)
            return real(node, cfg=cfg, group=group)

        engine.compute_node_score = spy
        return engine, calls

    def test_traffic_and_cf_metrics_skip_scoring(self):
        engine, calls = self._engine()
        for metric in (
            "traffic_used_gb",
            "traffic_remaining_gb",
            "cf_data_fresh",
            "cf_used_pct",
            "connections",
            "node_count",
        ):
            engine.metric_value_v2(metric, {"type": "provider", "name": "cf456"})
        self.assertEqual(calls, [], "no node should be scored for these metrics")
        engine.passive.stop(flush=False)
        engine.db.close()

    def test_score_metrics_still_score_but_only_once(self):
        engine, calls = self._engine()
        engine.metric_value_v2(
            "group_qualified_count", {"type": "group", "name": "g1"}
        )
        self.assertTrue(calls, "score metric must score its scope nodes")
        first = len(calls)
        # node_score keeps a TTL cache, so a second read must not rescore.
        engine.metric_value_v2("best_score", {"type": "group", "name": "g1"})
        self.assertEqual(len(calls), first)
        engine.passive.stop(flush=False)
        engine.db.close()
class MetricLeafLazyTest(unittest.TestCase):
    """group_usable_count must not trigger a full leaf_scores pass."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.proxies = {
            "g1": {"all": ["n1", "n2"], "now": "n1", "type": "Selector"},
            "n1": {"type": "Vmess"},
            "n2": {"type": "Vmess"},
        }
        calls = []
        real = engine.leaf_scores

        def spy(name, depth=0):
            calls.append(name)
            return real(name, depth=depth)

        engine.leaf_scores = spy
        return engine, calls

    def test_usable_count_skips_leaf_scores(self):
        engine, calls = self._engine()
        value = engine.metric_value_v2(
            "group_usable_count", {"type": "group", "name": "g1"}
        )
        self.assertEqual(value, 0)
        self.assertEqual(calls, [], "group_usable_count must not call leaf_scores")
        engine.passive.stop(flush=False)
        engine.db.close()

    def test_healthy_count_still_uses_leaf_scores(self):
        engine, calls = self._engine()
        engine.metric_value_v2(
            "group_healthy_count", {"type": "group", "name": "g1"}
        )
        self.assertEqual(calls, ["g1"])
        engine.passive.stop(flush=False)
        engine.db.close()
class MetricMemoTest(unittest.TestCase):
    """A rule round must compute each (metric, scope) pair only once."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.proxies = {
            "g1": {"all": ["n1", "n2"], "now": "n1", "type": "Selector"},
            "n1": {"type": "Vmess"},
            "n2": {"type": "Vmess"},
        }
        calls = []
        real = engine._metric_value_v2_uncached

        def spy(metric, scope, period="today", window_minutes=None, compare_scope=None):
            calls.append((metric, (scope or {}).get("name")))
            return real(metric, scope, period, window_minutes, compare_scope)

        engine._metric_value_v2_uncached = spy
        return engine, calls

    def test_same_pair_computed_once_per_round(self):
        engine, calls = self._engine()
        scope = {"type": "group", "name": "g1"}
        engine._metric_memo = {}
        try:
            engine.metric_value_v2("group_qualified_count", scope)
            engine.metric_value_v2("group_qualified_count", scope)
            engine.metric_value_v2("group_usable_count", scope)
            engine.metric_value_v2("group_qualified_count", scope)
        finally:
            engine._metric_memo = None
        self.assertEqual(
            calls,
            [
                ("group_qualified_count", "g1"),
                ("group_usable_count", "g1"),
            ],
        )
        engine.passive.stop(flush=False)
        engine.db.close()

    def test_memo_is_dropped_outside_a_round(self):
        engine, calls = self._engine()
        scope = {"type": "group", "name": "g1"}
        engine.metric_value_v2("group_qualified_count", scope)
        engine.metric_value_v2("group_qualified_count", scope)
        self.assertEqual(len(calls), 2, "no memo outside a rule round")
        self.assertIsNone(engine._metric_memo)
        engine.passive.stop(flush=False)
        engine.db.close()

    def test_round_clears_memo_when_scores_change(self):
        engine, calls = self._engine()
        scope = {"type": "group", "name": "g1"}
        engine._metric_memo = {}
        try:
            engine.metric_value_v2("group_qualified_count", scope)
            engine._invalidate_score_caches()
            self.assertEqual(engine._metric_memo, {})
            engine.metric_value_v2("group_qualified_count", scope)
        finally:
            engine._metric_memo = None
        self.assertEqual(len(calls), 2)
        engine.passive.stop(flush=False)
        engine.db.close()
class EgressBackgroundTest(unittest.TestCase):
    """The egress representative probe must not block the scheduler tick."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None
        return engine

    def _stub_tick_body(self, engine):
        engine.refresh = lambda: None
        engine.refresh_connections = lambda: None
        engine.active_probe = lambda force=False: {}
        engine.hot_probe = lambda: {}
        engine.evaluate_all = lambda: None
        engine.evaluate_rules_v2 = lambda: None
        engine.evaluate_rules = lambda: None
        engine.record_group_metrics = lambda now: None
        engine.record_node_snapshots = lambda now: None
        engine._resource_state = lambda: (True, {})

    def test_tick_does_not_wait_for_egress_probe(self):
        engine = self._engine()
        self._stub_tick_body(engine)
        engine.cfg.data["mode"] = "switch"
        engine.db.prune = lambda **kw: {"size_mb": 1.0}
        engine.node_stats.maintain = lambda now: None
        calls = []

        def slow_probe():
            calls.append(1)
            time.sleep(0.6)
            return {"ok": True, "tested": [{"group": "G"}], "skipped": []}

        engine.egress_rep_probe = slow_probe

        started = time.time()
        engine.tick()
        elapsed = time.time() - started
        self.assertLess(elapsed, 0.5, "tick must not block on egress probing")
        self.assertTrue(engine.wait_for_egress_probe(5.0))
        self.assertEqual(len(calls), 1)
        state = engine.egress_probe_run
        self.assertFalse(state.get("running"))
        self.assertTrue(state.get("ok"))
        self.assertEqual(state.get("tested"), 1)
        self.assertGreaterEqual(state.get("last_ms") or 0, 500)

        info = engine.resource_status()
        self.assertIn("egress_probe", info)
        self.assertFalse(info["egress_probe"].get("running"))

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_egress_probe_is_single_flight(self):
        engine = self._engine()

        def slow_probe():
            time.sleep(0.5)
            return {"ok": True, "tested": [], "skipped": []}

        engine.egress_rep_probe = slow_probe
        self.assertTrue(engine._spawn_egress_probe())
        self.assertFalse(engine._spawn_egress_probe())
        self.assertTrue(engine.wait_for_egress_probe(5.0))
        self.assertTrue(engine._spawn_egress_probe())
        self.assertTrue(engine.wait_for_egress_probe(5.0))

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_egress_probe_error_is_recorded(self):
        engine = self._engine()

        def boom():
            raise RuntimeError("probe exploded")

        engine.egress_rep_probe = boom
        self.assertTrue(engine._spawn_egress_probe())
        self.assertTrue(engine.wait_for_egress_probe(5.0))
        state = engine.egress_probe_run
        self.assertFalse(state.get("ok"))
        self.assertIn("probe exploded", state.get("error") or "")
        self.assertIn("egress_probe", engine.subsystem_errors or {})

        engine.passive.stop(flush=False)
        engine.db.close()
class HotProbeBackgroundTest(unittest.TestCase):
    """hot_probe must not block the scheduler tick."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None
        return engine

    def _stub_tick_body(self, engine):
        engine.refresh = lambda: None
        engine.refresh_connections = lambda: None
        engine.active_probe = lambda force=False: {}
        engine.egress_rep_probe = lambda: {"ok": True, "tested": [], "skipped": []}
        engine.evaluate_all = lambda: None
        engine.evaluate_rules_v2 = lambda: None
        engine.evaluate_rules = lambda: None
        engine.record_group_metrics = lambda now: None
        engine.record_node_snapshots = lambda now: None
        engine._resource_state = lambda: (True, {})

    def test_tick_does_not_wait_for_hot_probe(self):
        engine = self._engine()
        self._stub_tick_body(engine)
        engine.cfg.data["mode"] = "switch"
        engine.db.prune = lambda **kw: {"size_mb": 1.0}
        engine.node_stats.maintain = lambda now: None
        calls = []

        def slow_hot():
            calls.append(1)
            time.sleep(0.6)
            return {"ok": True, "tested": 2, "failed": []}

        engine.hot_probe = slow_hot

        started = time.time()
        engine.tick()
        elapsed = time.time() - started
        self.assertLess(elapsed, 0.5, "tick must not block on hot_probe")
        self.assertTrue(engine.wait_for_hot_probe(5.0))
        self.assertEqual(len(calls), 1)
        state = engine.hot_probe_run
        self.assertFalse(state.get("running"))
        self.assertTrue(state.get("ok"))
        self.assertEqual(state.get("tested"), 2)
        self.assertGreaterEqual(state.get("last_ms") or 0, 500)

        info = engine.resource_status()
        self.assertIn("hot_probe", info)

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_hot_probe_is_single_flight_and_records_errors(self):
        engine = self._engine()

        def slow_hot():
            time.sleep(0.4)
            return {"ok": True, "tested": 0}

        engine.hot_probe = slow_hot
        self.assertTrue(engine._spawn_hot_probe())
        self.assertFalse(engine._spawn_hot_probe())
        self.assertTrue(engine.wait_for_hot_probe(5.0))

        def boom():
            raise RuntimeError("hot probe exploded")

        engine.hot_probe = boom
        self.assertTrue(engine._spawn_hot_probe())
        self.assertTrue(engine.wait_for_hot_probe(5.0))
        state = engine.hot_probe_run
        self.assertFalse(state.get("ok"))
        self.assertIn("hot probe exploded", state.get("error") or "")
        self.assertIn("hot_probe", engine.subsystem_errors or {})

        engine.passive.stop(flush=False)
        engine.db.close()
class ActiveProbeBackgroundTest(unittest.TestCase):
    """active_probe must not block the tick; the sync API stays available."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None
        return engine

    def _stub_tick_body(self, engine):
        engine.refresh = lambda: None
        engine.refresh_connections = lambda: None
        engine.hot_probe = lambda: {}
        engine.egress_rep_probe = lambda: {"ok": True, "tested": [], "skipped": []}
        engine.evaluate_all = lambda: None
        engine.evaluate_rules_v2 = lambda: None
        engine.evaluate_rules = lambda: None
        engine.record_group_metrics = lambda now: None
        engine.record_node_snapshots = lambda now: None
        engine._resource_state = lambda: (True, {})

    def test_tick_does_not_wait_for_active_probe(self):
        engine = self._engine()
        self._stub_tick_body(engine)
        engine.cfg.data["mode"] = "switch"
        engine.db.prune = lambda **kw: {"size_mb": 1.0}
        engine.node_stats.maintain = lambda now: None
        calls = []

        def slow_probe(force=False):
            calls.append(force)
            time.sleep(0.6)
            return {"ok": True, "count": 3}

        engine.active_probe = slow_probe

        started = time.time()
        engine.tick()
        elapsed = time.time() - started
        self.assertLess(elapsed, 0.5, "tick must not block on active probing")
        self.assertTrue(engine.wait_for_active_probe(5.0))
        self.assertEqual(len(calls), 1)
        state = engine.active_probe_run
        self.assertFalse(state.get("running"))
        self.assertTrue(state.get("ok"))
        self.assertEqual(state.get("tested"), 3)
        self.assertGreaterEqual(state.get("last_ms") or 0, 500)

        info = engine.resource_status()
        self.assertIn("active_probe", info)

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_active_probe_single_flight_and_error(self):
        engine = self._engine()

        def slow_probe(force=False):
            time.sleep(0.4)
            return {"ok": True, "count": 0}

        engine.active_probe = slow_probe
        self.assertTrue(engine._spawn_active_probe())
        self.assertFalse(engine._spawn_active_probe())
        self.assertTrue(engine.wait_for_active_probe(5.0))

        def boom(force=False):
            raise RuntimeError("active probe exploded")

        engine.active_probe = boom
        self.assertTrue(engine._spawn_active_probe())
        self.assertTrue(engine.wait_for_active_probe(5.0))
        self.assertFalse(engine.active_probe_run.get("ok"))
        self.assertIn("active_probe", engine.subsystem_errors or {})

        engine.passive.stop(flush=False)
        engine.db.close()


class SnapshotsBackgroundTest(unittest.TestCase):
    """record_node_snapshots walks every node and must run off the tick."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None
        return engine

    def test_tick_does_not_wait_for_snapshots(self):
        engine = self._engine()
        engine.refresh = lambda: None
        engine.refresh_connections = lambda: None
        engine.active_probe = lambda force=False: {}
        engine.hot_probe = lambda: {}
        engine.egress_rep_probe = lambda: {"ok": True, "tested": [], "skipped": []}
        engine.evaluate_all = lambda: None
        engine.evaluate_rules_v2 = lambda: None
        engine.evaluate_rules = lambda: None
        engine.record_group_metrics = lambda now: None
        engine._resource_state = lambda: (True, {})
        engine.cfg.data["mode"] = "switch"
        engine.db.prune = lambda **kw: {"size_mb": 1.0}
        engine.node_stats.maintain = lambda now: None
        calls = []

        def slow_snaps(now):
            calls.append(now)
            time.sleep(0.6)

        engine.record_node_snapshots = slow_snaps

        started = time.time()
        engine.tick()
        elapsed = time.time() - started
        self.assertLess(elapsed, 0.5, "tick must not block on node snapshots")
        self.assertTrue(engine.wait_for_snapshots(5.0))
        self.assertEqual(len(calls), 1)
        self.assertFalse(engine.snapshots_run.get("running"))
        self.assertTrue(engine.snapshots_run.get("ok"))
        self.assertGreaterEqual(engine.snapshots_run.get("last_ms") or 0, 500)

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_snapshots_single_flight_and_error(self):
        engine = self._engine()

        def slow_snaps(now):
            time.sleep(0.4)

        engine.record_node_snapshots = slow_snaps
        self.assertTrue(engine._spawn_snapshots(int(time.time())))
        self.assertFalse(engine._spawn_snapshots(int(time.time())))
        self.assertTrue(engine.wait_for_snapshots(5.0))

        def boom(now):
            raise RuntimeError("snapshots exploded")

        engine.record_node_snapshots = boom
        self.assertTrue(engine._spawn_snapshots(int(time.time())))
        self.assertTrue(engine.wait_for_snapshots(5.0))
        self.assertFalse(engine.snapshots_run.get("ok"))
        self.assertIn("snapshots", engine.subsystem_errors or {})

        engine.passive.stop(flush=False)
        engine.db.close()


class ProviderSyncBackgroundTest(unittest.TestCase):
    """Provider resync must be spawned by refresh(), not run inside tick."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None

        class FakeClient:
            def __init__(self):
                self.provider_calls = 0
                self.proxies = {
                    "g": {"all": ["n1"], "now": "n1", "type": "Selector"},
                    "n1": {"type": "Vmess"},
                }

            def get_proxies(self):
                return self.proxies

            def get_providers(self):
                self.provider_calls += 1
                time.sleep(0.5)
                return {}

            def version(self):
                return {"version": "v1.19.33"}

        engine.client = FakeClient()
        return engine

    def test_refresh_spawns_provider_sync(self):
        engine = self._engine()
        engine.node_stats.reconcile = lambda: None
        engine.node_stats.record_samples = lambda rows: None

        started = time.time()
        engine.refresh()
        elapsed = time.time() - started
        self.assertLess(elapsed, 0.35, "refresh must not block on provider sync")
        self.assertTrue(engine.provider_sync_run.get("running"))
        self.assertTrue(engine.wait_for_provider_sync(5.0))
        self.assertTrue(engine.provider_sync_run.get("ok"))
        self.assertGreaterEqual(engine.provider_sync_run.get("last_ms") or 0, 400)
        self.assertGreater(engine.last_provider_sync, 0)

        # not due again right away
        engine.client.provider_calls = 0
        engine.providers = {"p": {"proxies": [{"name": "n1"}]}}
        engine.node_provider_map = {"n1": "p"}
        engine.refresh()
        self.assertEqual(engine.client.provider_calls, 0)

        info = engine.resource_status()
        self.assertIn("provider_sync", info)

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_provider_sync_error_recorded(self):
        engine = self._engine()
        engine.node_stats.reconcile = lambda: None

        def boom():
            raise RuntimeError("providers exploded")

        engine.client.get_providers = boom
        self.assertTrue(engine._spawn_provider_sync(engine.client.proxies, int(time.time())))
        self.assertTrue(engine.wait_for_provider_sync(5.0))
        self.assertFalse(engine.provider_sync_run.get("ok"))
        self.assertIn("provider_sync", engine.subsystem_errors or {})

        engine.passive.stop(flush=False)
        engine.db.close()
class GroupMetricsBackgroundTest(unittest.TestCase):
    """record_group_metrics walks every group and must not block the tick."""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save({"data_dir": tmp})
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None
        return engine

    def _stub_tick(self, engine):
        engine.refresh = lambda: None
        engine.refresh_connections = lambda: None
        engine.active_probe = lambda force=False: {}
        engine.hot_probe = lambda: {}
        engine.egress_rep_probe = lambda: {"ok": True, "tested": [], "skipped": []}
        engine.evaluate_all = lambda: None
        engine.evaluate_rules_v2 = lambda: None
        engine.evaluate_rules = lambda: None
        engine.record_node_snapshots = lambda now: None
        engine._resource_state = lambda: (True, {})

    def test_tick_does_not_wait_for_group_metrics(self):
        engine = self._engine()
        self._stub_tick(engine)
        engine.cfg.data["mode"] = "switch"
        engine.db.prune = lambda **kw: {"size_mb": 1.0}
        engine.node_stats.maintain = lambda now: None
        engine.last_group_metrics = 0  # force due
        calls = []

        def slow_metrics(now):
            calls.append(now)
            time.sleep(0.6)

        engine.record_group_metrics = slow_metrics

        started = time.time()
        engine.tick()
        elapsed = time.time() - started
        self.assertLess(elapsed, 0.5, "tick must not block on group metrics")
        self.assertTrue(engine.wait_for_group_metrics(5.0))
        self.assertEqual(len(calls), 1)
        self.assertFalse(engine.group_metrics_run.get("running"))
        self.assertTrue(engine.group_metrics_run.get("ok"))
        self.assertGreaterEqual(engine.group_metrics_run.get("last_ms") or 0, 500)

        info = engine.resource_status()
        self.assertIn("group_metrics", info)

        engine.passive.stop(flush=False)
        engine.db.close()

    def test_group_metrics_not_spawned_before_300s(self):
        engine = self._engine()
        engine.last_group_metrics = int(time.time())
        self.assertFalse(engine._maybe_spawn_group_metrics(int(time.time())))
        self.assertIsNone(engine._group_metrics_thread)

    def test_group_metrics_single_flight_and_error(self):
        engine = self._engine()

        def slow_metrics(now):
            time.sleep(0.4)

        engine.record_group_metrics = slow_metrics
        now = int(time.time())
        self.assertTrue(engine._spawn_group_metrics(now))
        self.assertFalse(engine._spawn_group_metrics(now))
        self.assertTrue(engine.wait_for_group_metrics(5.0))

        def boom(now):
            raise RuntimeError("group metrics exploded")

        engine.record_group_metrics = boom
        self.assertTrue(engine._spawn_group_metrics(now))
        self.assertTrue(engine.wait_for_group_metrics(5.0))
        self.assertFalse(engine.group_metrics_run.get("ok"))
        self.assertIn("group_metrics", engine.subsystem_errors or {})

        engine.passive.stop(flush=False)
        engine.db.close()

class EgressTopKTest(unittest.TestCase):
    """Top-K 备选轮询：只测 K 个代表，失效/周期触发全量补齐。"""

    def _engine(self, k=1, enabled=True):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save(
            {
                "data_dir": tmp,
                "manage_all_groups": True,
                "mode": "switch",
                "egress": {
                    "enabled": True,
                    "groups": {
                        "G": {
                            "provider": "prov",
                            "rep_group": "R",
                            "probe_group": "P",
                        }
                    },
                    "rep_probe_interval_sec": 60,
                    "current_ip_sibling_probe": False,
                    "rep_topk_enabled": enabled,
                    "rep_topk_count": k,
                    "rep_topk_candidate_min_score": 60,
                    "rep_topk_candidate_max_age_sec": 840,
                    "rep_topk_full_interval_sec": 21600,
                    "rep_topk_full_cooldown_sec": 300,
                    "rep_topk_full_max_per_hour": 6,
                },
            }
        )
        engine = Engine(cfg_path)
        engine.proxies = {
            "G": {
                "name": "G",
                "type": "Selector",
                "all": ["A-1.1.1.1", "C-2.2.2.2", "D-3.3.3.3"],
                "now": "A-1.1.1.1",
            },
            "R": {
                "name": "R",
                "type": "Selector",
                "all": ["A-1.1.1.1", "C-2.2.2.2", "D-3.3.3.3"],
                "now": "A-1.1.1.1",
            },
            "P": {
                "name": "P",
                "type": "Selector",
                "all": ["A-1.1.1.1", "C-2.2.2.2", "D-3.3.3.3"],
                "now": "A-1.1.1.1",
            },
            "A-1.1.1.1": {"name": "A-1.1.1.1", "type": "Vless"},
            "C-2.2.2.2": {"name": "C-2.2.2.2", "type": "Vless"},
            "D-3.3.3.3": {"name": "D-3.3.3.3", "type": "Vless"},
        }
        engine.fp_map = {}
        engine.node_provider_map = {}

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
                return {"A-1.1.1.1": 100, "C-2.2.2.2": 90, "D-3.3.3.3": 80}

        engine.client = FakeClient()
        scores = {"A-1.1.1.1": 90.0, "C-2.2.2.2": 85.0, "D-3.3.3.3": 70.0}
        engine._test_scores = scores

        def fake_score(node, group=None):
            return {
                "score": scores.get(node),
                "stale": node in getattr(engine, "_test_stale", set()),
                "last_ts": int(time.time()),
                "eligible": True,
                "qualified": True,
            }

        engine.node_score = fake_score
        return engine

    def test_first_round_full_then_only_topk(self):
        engine = self._engine(k=1)
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), 1, "首轮应全量建候选")
        self.assertEqual(engine.client.delays, [])
        state = engine.rep_topk.get("G") or {}
        items = state.get("items") or []
        self.assertEqual([it["ip"] for it in items], ["2.2.2.2"])

        engine.last_egress_rep_probe["G"] = 0
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), 1, "次轮不应再全量")
        self.assertEqual(len(engine.client.delays), 1, "只测 K=1 个代表")
        self.assertEqual(engine.client.selects[-1][0], "P")
        self.assertEqual(engine.client.selects[-1][1], "C-2.2.2.2")
        engine.db.close()

    def test_invalid_candidate_triggers_full_sweep(self):
        engine = self._engine(k=1)
        engine.egress_rep_probe()
        engine.last_egress_rep_probe["G"] = 0
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), 1)

        engine._test_scores["C-2.2.2.2"] = 10.0
        engine.rep_topk_full["G"] = {"ts": 0, "reason": "init"}
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), 2, "候选失效应触发全量")
        self.assertEqual(
            (engine.rep_topk_full["G"] or {}).get("reason"), "candidate_invalid"
        )
        items = (engine.rep_topk.get("G") or {}).get("items") or []
        self.assertEqual([it["ip"] for it in items], ["3.3.3.3"])
        engine.db.close()

    def test_disabled_falls_back_to_full_each_interval(self):
        engine = self._engine(k=1, enabled=False)
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), 1)
        self.assertEqual(engine.rep_topk, {})
        engine.last_egress_rep_probe["G"] = 0
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), 2)
        self.assertEqual(engine.client.delays, [])
        engine.db.close()
    def test_site_ok_groups_rank_before_unknown(self):
        engine = self._engine(k=1)
        engine.site_ok = {
            "G": {
                "ts": int(time.time()),
                "ips": {
                    "2.2.2.2": {
                        "pass": True,
                        "passed": 3,
                        "total": 3,
                        "sites": {},
                    },
                },
            }
        }
        engine.site_ok_loaded = True
        engine._test_scores["D-3.3.3.3"] = 95.0
        items = engine._egress_topk_select("G")
        self.assertEqual([it["ip"] for it in items], ["2.2.2.2"])
        engine.db.close()

    def test_fill_site_ok_stale_group_and_probe_pending(self):
        engine = self._engine(k=1)
        engine.site_ok = {
            "G": {
                "ts": int(time.time()),
                "ips": {
                    "1.1.1.1": {
                        "pass": True,
                        "passed": 3,
                        "total": 3,
                        "sites": {},
                    },
                    "2.2.2.2": {
                        "pass": True,
                        "passed": 3,
                        "total": 3,
                        "sites": {},
                    },
                    "3.3.3.3": {
                        "pass": False,
                        "passed": 0,
                        "total": 3,
                        "sites": {},
                    },
                },
            }
        }
        engine.site_ok_loaded = True
        engine._test_stale = {"C-2.2.2.2"}
        engine.egress_rep_probe()
        state = engine.rep_topk.get("G") or {}
        items = state.get("items") or []
        self.assertEqual([it["ip"] for it in items], ["2.2.2.2"])
        self.assertTrue(items[0].get("pending"))
        self.assertEqual(len(engine.client.group_delays), 1)
        engine.last_egress_rep_probe["G"] = 0
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), 1, "pending 不应触发全量")
        self.assertEqual(len(engine.client.delays), 1)
        self.assertEqual(engine.client.selects[-1], ("P", "C-2.2.2.2"))
        items = (engine.rep_topk.get("G") or {}).get("items") or []
        self.assertFalse((items[0] or {}).get("pending"))

    def test_fill_switch_off_no_pending(self):
        engine = self._engine(k=1)
        engine.cfg.data["egress"]["rep_topk_fill_site_ok"] = False
        engine.site_ok = {
            "G": {
                "ts": int(time.time()),
                "ips": {
                    "2.2.2.2": {
                        "pass": True,
                        "passed": 3,
                        "total": 3,
                        "sites": {},
                    },
                },
            }
        }
        engine.site_ok_loaded = True
        engine._test_stale = {"C-2.2.2.2"}
        items = engine._egress_topk_select("G")
        self.assertEqual([it["ip"] for it in items], ["3.3.3.3"])
        self.assertEqual([it for it in items if it.get("pending")], [])
        engine.db.close()


    def test_current_ip_moves_into_topk_is_dropped_when_cooldown_blocks(self):
        engine = self._engine(k=1)
        engine.egress_rep_probe()
        self.assertEqual(
            [it["ip"] for it in engine.rep_topk["G"]["items"]], ["2.2.2.2"]
        )
        # 当前节点切到原备选 C：C 变成当前 IP，必须立刻从备选里剔除
        engine.proxies["G"]["now"] = "C-2.2.2.2"
        engine.rep_topk_full["G"] = {"ts": int(time.time()), "reason": "init"}
        before = len(engine.client.group_delays)
        engine.egress_rep_probe()
        self.assertEqual(len(engine.client.group_delays), before, "冷却内不应全量")
        ips = [it["ip"] for it in engine.rep_topk["G"]["items"]]
        self.assertNotIn("2.2.2.2", ips)
        self.assertIn("1.1.1.1", ips)
        engine.db.close()

class EgressSiteCheckTest(unittest.TestCase):
    """站点可达性体检：写入统计，并按 site_gate 过滤同 IP / Top-K 候选。"""

    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save(
            {
                "data_dir": tmp,
                "manage_all_groups": True,
                "mode": "switch",
                "egress": {
                    "enabled": True,
                    "groups": {
                        "G": {
                            "provider": "prov",
                            "rep_group": "R",
                            "probe_group": "P",
                        }
                    },
                    "site_check_enabled": True,
                    "site_check_sites": [
                        "https://a.example/",
                        "https://b.example/",
                    ],
                    "site_check_rounds": 2,
                    "site_check_pass_ratio": 0.5,
                    "site_check_min_pass": 0,
                    "site_check_timeout_ms": 8000,
                    "site_check_max_age_sec": 43200,
                    "site_gate_enabled": True,
                },
            }
        )
        engine = Engine(cfg_path)
        engine.proxies = {
            "G": {
                "name": "G",
                "type": "Selector",
                "all": ["A-1.1.1.1", "C-2.2.2.2", "D-3.3.3.3"],
                "now": "A-1.1.1.1",
            },
            "R": {
                "name": "R",
                "type": "Selector",
                "all": ["A-1.1.1.1", "C-2.2.2.2", "D-3.3.3.3"],
                "now": "A-1.1.1.1",
            },
            "P": {
                "name": "P",
                "type": "Selector",
                "all": ["A-1.1.1.1", "C-2.2.2.2", "D-3.3.3.3"],
                "now": "A-1.1.1.1",
            },
            "A-1.1.1.1": {"name": "A-1.1.1.1", "type": "Vless"},
            "C-2.2.2.2": {"name": "C-2.2.2.2", "type": "Vless"},
            "D-3.3.3.3": {"name": "D-3.3.3.3", "type": "Vless"},
        }
        engine.fp_map = {}
        engine.node_provider_map = {}

        class FakeClient:
            def __init__(self):
                self.calls = []

            def group_delay(self, group, url, timeout_ms=5000):
                self.calls.append((group, url))
                if "a.example" in url:
                    return {"A-1.1.1.1": 100, "C-2.2.2.2": 90, "D-3.3.3.3": 80}
                return {"A-1.1.1.1": 110, "D-3.3.3.3": 80}

        engine.client = FakeClient()
        scores = {"A-1.1.1.1": 90.0, "C-2.2.2.2": 85.0, "D-3.3.3.3": 70.0}

        def fake_score(node, group=None):
            return {
                "score": scores.get(node),
                "stale": False,
                "last_ts": int(time.time()),
                "eligible": True,
                "qualified": True,
            }

        engine.node_score = fake_score
        return engine

    def test_proxy_ip_of_ipv4_ipv6_and_port_names(self):
        engine = self._engine()
        self.assertEqual(
            engine._proxy_ip_of("cf456-r2.dev-104.168.56.73"), "104.168.56.73"
        )
        self.assertEqual(
            engine._proxy_ip_of("cf456-proxyip.us.cmliussss.net-2606:4700::1"),
            "2606:4700::1",
        )
        self.assertEqual(
            engine._proxy_ip_of("cf456-visa.com-p8443-104.168.56.73"),
            "104.168.56.73",
        )
        self.assertIsNone(engine._proxy_ip_of("cf456-not-an-ip"))
        self.assertLess(
            engine._ip_sort_key("1.2.3.4"), engine._ip_sort_key("10.0.0.1")
        )
        self.assertEqual(engine._ip_sort_key("2606:4700::1")[0], 6)
        engine.db.close()


    def test_proxyip_geo_file_loaded(self):
        engine = self._engine()
        tmp = tempfile.mkdtemp()
        engine.cfg.data["egress"]["proxyip_geo_dir"] = tmp
        path = os.path.join(tmp, "proxyip_geo_prov.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "ts": 123,
                    "ips": {
                        "1.1.1.1": {"country": "US", "city": "Miami"},
                    },
                },
                f,
            )
        data = engine._proxyip_geo("prov")
        self.assertEqual(data["ts"], 123)
        self.assertEqual(data["ips"]["1.1.1.1"]["city"], "Miami")
        self.assertEqual(engine._proxyip_geo("nope"), {})
        engine.db.close()


    def test_site_check_stats_and_gate(self):
        engine = self._engine()
        n = engine.site_check_once()
        self.assertEqual(n, 12, "2 轮 x 2 站点 x 3 个代表（失败也记 ok=0）")
        # A 两个站都过 -> pass；C 只过 a 站 -> fail
        self.assertFalse(engine._site_gate_fail("G", "1.1.1.1"))
        self.assertTrue(engine._site_gate_fail("G", "2.2.2.2"))
        info = engine._site_view("G", "2.2.2.2")
        self.assertFalse(info["pass"])
        self.assertEqual(info["passed"], 1)
        self.assertEqual(info["total"], 2)

        items = engine._egress_topk_select("G")
        self.assertEqual([it["ip"] for it in items], ["3.3.3.3"])
        engine.cfg.data["egress"]["site_gate_enabled"] = False
        items2 = engine._egress_topk_select("G")
        self.assertIn("2.2.2.2", [it["ip"] for it in items2])
        engine.db.close()

    def test_site_metrics_for_rules(self):
        engine = self._engine()
        engine.site_check_once()
        self.assertEqual(
            engine.current_health_metric("group", "G", "current_site_ok"), 1
        )
        engine.proxies["G"]["now"] = "C-2.2.2.2"
        self.assertEqual(
            engine.current_health_metric("group", "G", "current_site_ok"), 0
        )
        count = engine.metric_value_v2(
            "group_site_ok_count", {"type": "group", "name": "G"}
        )
        self.assertEqual(count, 2)
        engine.db.close()


    def test_best_leaf_switches_off_site_fail_current_even_with_small_delta(self):
        engine = self._engine()
        engine.site_check_once()
        engine.proxies["G"]["now"] = "C-2.2.2.2"
        scores = {"A-1.1.1.1": 90.0, "C-2.2.2.2": 96.0, "D-3.3.3.3": 97.0}
        engine.node_score = lambda node, group=None: {
            "eligible": True,
            "qualified": True,
            "score": scores[node],
            "median_ms": 100,
            "last_ts": int(time.time()),
            "stale": False,
        }
        engine.effective_node_score = (
            lambda node, group=None: (scores[node], 0.0, 0)
        )
        detail = engine.resolve_action_target_detail("G", "best_leaf")
        self.assertEqual(detail["target"], "D-3.3.3.3")
        engine.db.close()


    def test_best_leaf_skips_site_fail_ip(self):
        engine = self._engine()
        engine.site_check_once()
        scores = {"A-1.1.1.1": 40.0, "C-2.2.2.2": 99.0, "D-3.3.3.3": 50.0}
        engine.node_score = lambda node, group=None: {
            "eligible": True,
            "qualified": True,
            "score": scores[node],
            "median_ms": 100,
            "last_ts": int(time.time()),
            "stale": False,
        }
        engine.effective_node_score = (
            lambda node, group=None: (scores[node], 0.0, 0)
        )
        detail = engine.resolve_action_target_detail("G", "best_leaf")
        self.assertEqual(detail["target"], "D-3.3.3.3")
        engine.db.close()


    def test_site_rows_persisted_and_reload(self):
        engine = self._engine()
        engine.site_check_once()
        rows = engine.db.site_probes_since(0)
        self.assertEqual(len(rows), 12)
        engine.site_ok = {}
        engine.site_ok_loaded = False
        self.assertFalse(engine._site_gate_fail("G", "1.1.1.1"))
        self.assertTrue(engine._site_gate_fail("G", "2.2.2.2"))
        engine.db.close()

class RollingDBTest(unittest.TestCase):
    def _engine(self):
        tmp = tempfile.mkdtemp()
        cfg_path = os.path.join(tmp, "config.json")
        Config(cfg_path).save(
            {
                "data_dir": tmp,
                "database": {
                    "max_mb": 100,
                    "roll_enabled": True,
                    "roll_start_pct": 60,
                    "roll_switch_pct": 88,
                    "roll_warm_hours": 2,
                    "roll_cleanup_sec": 0,
                },
            }
        )
        engine = Engine(cfg_path)
        engine.notifier.send = lambda *a, **k: None
        return engine

    def test_roll_begin_copies_state_and_warm_window_then_mirrors(self):
        engine = self._engine()
        db = engine.db
        now = int(time.time())
        url = engine.cfg.data["sampling"]["test_url"]
        old_ts = now - 6 * 3600
        db.insert_samples(
            [
                ("node-old", "fp", "prov", url, old_ts, 100, 1, "kernel"),
                ("node-new", "fp", "prov", url, now - 60, 100, 1, "kernel"),
            ]
        )
        db.set_meta("probe_marker", "kept")
        st = db.get_group_state("G")
        st["frozen_until"] = now + 3600
        db.save_group_state(st)

        engine._roll_begin(
            now, engine._roll_cfg(), 100 * 1048576.0, db.total_size_bytes()
        )
        nxt = db.path + ".next"
        self.assertTrue(os.path.exists(nxt))
        self.assertEqual(db.roll_load_state().get("state"), "mirroring")
        self.assertTrue(db.conn.has_mirror())

        # mirrored writes: samples (DB conn) and ns_meta (nodestats conn)
        db.insert_samples([("node-m", "fp", "prov", url, now + 5, 90, 1, "kernel")])
        engine.node_stats._conn.execute(
            "INSERT INTO ns_meta(key,value) VALUES(?,?)", ("rolltest", "1")
        )
        engine.node_stats._conn.commit()

        c = sqlite3.connect(nxt)
        names = [r[0] for r in c.execute("SELECT DISTINCT node FROM samples").fetchall()]
        self.assertIn("node-new", names)
        self.assertIn("node-m", names)
        self.assertNotIn("node-old", names)  # 比预热窗口更早的样本不复制
        self.assertEqual(
            c.execute("SELECT value FROM meta WHERE key='probe_marker'").fetchone()[0],
            "kept",
        )
        self.assertEqual(
            c.execute("SELECT frozen_until FROM group_state WHERE name='G'").fetchone()[0],
            now + 3600,
        )
        self.assertEqual(
            c.execute("SELECT value FROM ns_meta WHERE key='rolltest'").fetchone()[0],
            "1",
        )
        c.close()

        # active DB still has old history
        self.assertIsNotNone(db.latest_sample_ts("node-old", url))

        # switch
        cfg = engine._roll_cfg()
        state = db.roll_load_state()
        engine._roll_switch(now + 10, cfg, state, db.total_size_bytes())
        st2 = db.roll_load_state()
        self.assertEqual(st2.get("state"), "switched")
        prev = st2.get("prev")
        self.assertTrue(prev and os.path.exists(prev))
        self.assertFalse(db.conn.mirror_stats().get("active"))
        # new active has mirrored data, not the old-only row
        self.assertIsNotNone(db.latest_sample_ts("node-new", url))
        self.assertEqual(db.latest_sample_ts("node-old", url), 0)
        # writes after switch hit the new active
        db.insert_samples([("node-after", "fp", "prov", url, now + 11, 80, 1, "kernel")])
        self.assertIsNotNone(db.latest_sample_ts("node-after", url))
        engine.node_stats._conn.execute(
            "INSERT INTO ns_meta(key,value) VALUES(?,?)", ("after", "1")
        )
        engine.node_stats._conn.commit()
        dec = db.list_decisions(50)
        self.assertTrue(
            any("db_roll_switch" in str(d.get("reason")) for d in dec), dec[:3]
        )

        # cleanup after healthy check (roll_cleanup_sec=0)
        engine._rolling_step(now + 20)
        self.assertEqual(db.roll_load_state().get("state"), "idle")
        self.assertFalse(os.path.exists(prev))
        dec = db.list_decisions(50)
        self.assertTrue(
            any("db_roll_cleanup" in str(d.get("reason")) for d in dec)
        )
        engine.stop()
        db.close()

    def test_roll_abort_restores_idle_and_leaves_active_untouched(self):
        engine = self._engine()
        db = engine.db
        now = int(time.time())
        url = engine.cfg.data["sampling"]["test_url"]
        db.insert_samples([("n1", "fp", "prov", url, now, 100, 1, "kernel")])
        engine._roll_begin(
            now, engine._roll_cfg(), 100 * 1048576.0, db.total_size_bytes()
        )
        self.assertTrue(os.path.exists(db.path + ".next"))
        # prune during mirroring must not run the size-cap VACUUM loop
        stats = db.prune(
            samples_days=30,
            decisions_days=30,
            max_mb=0.01,
            snapshots_days=30,
            cf_days=30,
            connection_days=30,
        )
        self.assertNotIn("error", stats)
        engine._roll_abort("test")
        self.assertEqual(db.roll_load_state().get("state"), "idle")
        self.assertFalse(db.conn.has_mirror())
        self.assertFalse(os.path.exists(db.path + ".next"))
        db.insert_samples([("n2", "fp", "prov", url, now + 1, 100, 1, "kernel")])
        self.assertIsNotNone(db.latest_sample_ts("n2", url))
        engine.stop()
        db.close()

    def test_roll_recover_cleans_stale_next_on_idle(self):
        engine = self._engine()
        db = engine.db
        with open(db.path + ".next", "w") as f:
            f.write("stale")
        db.roll_save_state({"state": "mirroring"})
        engine._roll_recover()
        self.assertFalse(os.path.exists(db.path + ".next"))
        self.assertEqual(db.roll_load_state().get("state"), "idle")
        engine.stop()
        db.close()


if __name__ == "__main__":
    unittest.main()
