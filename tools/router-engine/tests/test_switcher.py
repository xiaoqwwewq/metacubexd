"""Local tests for the M3 decision layer (no router required)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from smartswitch import rules as rules_mod  # noqa: E402
from smartswitch.store import Store  # noqa: E402
from smartswitch.switcher import Switcher  # noqa: E402


class FakeClient:
    def __init__(self):
        self.puts = []

    def put_proxy(self, group, name):
        self.puts.append((group, name))


def make_snapshot(a_score=92, b_score=84, now="✈ provA节点"):
    return {
        "nodes": [],
        "groups": [
            {
                "name": "🚀 节点选择",
                "type": "Selector",
                "now": now,
                "members": ["A自动", "B自动", "✈ provA节点", "DIRECT"],
                "memberCount": 4,
                "nestedCount": 3,
                "mode": "switchable",
                "status": "ok",
                "bestScore": a_score,
                "availableCount": 5,
                "qualifiedCount": 3,
                "trafficToday": 100,
                "connectionCount": 1,
            },
            {
                "name": "A自动",
                "type": "URLTest",
                "now": "n1",
                "members": ["n1", "n2"],
                "memberCount": 2,
                "mode": "switchable",
                "status": "ok",
                "bestScore": a_score,
                "availableCount": 5,
                "qualifiedCount": 3,
                "trafficToday": 1000,
                "connectionCount": 2,
            },
            {
                "name": "B自动",
                "type": "URLTest",
                "now": "n3",
                "members": ["n3"],
                "memberCount": 1,
                "mode": "switchable",
                "status": "ok",
                "bestScore": b_score,
                "availableCount": 4,
                "qualifiedCount": 2,
                "trafficToday": 2000,
                "connectionCount": 1,
            },
            {
                "name": "✈ provA节点",
                "type": "Selector",
                "now": "n1",
                "members": ["n1", "n2"],
                "memberCount": 2,
                "mode": "switchable",
                "status": "ok",
                "bestScore": 61,
                "availableCount": 3,
                "qualifiedCount": 1,
                "trafficToday": 5000,
                "connectionCount": 0,
            },
        ],
    }


def base_rule(**overrides):
    rule = {
        "id": "top-exit",
        "name": "总出口选自动组",
        "enabled": True,
        "priority": 10,
        "scope": {"groups": ["🚀 节点选择"], "types": ["Selector"], "mode": "switchable"},
        "pool": [
            {"member": "A自动", "weight": 100, "minScore": 70, "minAvailable": 2},
            {"member": "B自动", "weight": 90, "minScore": 70, "minAvailable": 2},
        ],
        "hardGates": [],
        "when": {"op": "AND", "children": []},
        "action": {"type": "bestOfGroup", "cascade": False},
        "cooldownSec": 0,
        "minDwellSec": 0,
        "hysteresis": 0,
        "manualFreezeHours": 0,
        "fallback": "config-order",
    }
    rule.update(overrides)
    return rule


class SwitcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="smartswitch-rules-")
        self.cfg = {"dry_run": True, "paused": False}
        self.store = Store(self.tmp)
        self.client = FakeClient()
        self.switcher = Switcher(self.cfg, self.store, self.client, os.path.join(self.tmp, "rules.json"))
        self.switcher.rules = [rules_mod.normalize_rule(base_rule())]

    def tearDown(self):
        self.store.close()

    def test_dry_run_logs_but_does_not_write(self):
        decisions = self.switcher.evaluate(make_snapshot())
        self.assertEqual(decisions[0]["result"], "would-switch")
        self.assertEqual(decisions[0]["to"], "A自动")
        self.switcher.apply(decisions)
        self.assertEqual(self.client.puts, [])
        logs = self.store.switch_logs()
        self.assertEqual(logs[0]["result"], "would-switch")
        self.assertTrue(logs[0]["dry_run"])
        self.assertEqual(logs[0]["candidates"][0]["member"], "A自动")

    def test_real_switch_and_cooldown(self):
        self.cfg["dry_run"] = False
        decisions = self.switcher.evaluate(make_snapshot())
        self.assertEqual(decisions[0]["result"], "switched")
        self.switcher.apply(decisions)
        self.assertEqual(self.client.puts, [("🚀 节点选择", "A自动")])

        self.switcher.rules = [rules_mod.normalize_rule(base_rule(cooldownSec=1800))]
        blocked = self.switcher.evaluate(make_snapshot(now="A自动"))
        self.assertEqual(blocked[0]["result"], "skipped")
        self.assertTrue(any("冷却" in (r.get("note") or "") for r in blocked[0]["reasons"]))

    def test_hysteresis(self):
        self.cfg["dry_run"] = False
        self.switcher.rules = [rules_mod.normalize_rule(base_rule(hysteresis=8))]
        # current B自动 scores 84, best A自动 scores 88 -> lead 4 < 8
        decisions = self.switcher.evaluate(make_snapshot(a_score=88, b_score=84, now="B自动"))
        self.assertEqual(decisions[0]["result"], "skipped")
        self.assertTrue(any("迟滞" in (r.get("note") or "") for r in decisions[0]["reasons"]))
        # lead 12 >= 8 -> switch
        decisions = self.switcher.evaluate(make_snapshot(a_score=96, b_score=84, now="B自动"))
        self.assertEqual(decisions[0]["to"], "A自动")

    def test_manual_freeze(self):
        self.switcher.rules = [rules_mod.normalize_rule(base_rule(manualFreezeHours=6))]
        self.store.set_meta("manual:🚀 节点选择", str(int(time.time())))
        decisions = self.switcher.evaluate(make_snapshot())
        self.assertEqual(decisions[0]["result"], "skipped")
        self.assertTrue(any("手动冻结" in (r.get("note") or "") for r in decisions[0]["reasons"]))

    def test_manual_selection_detected(self):
        snap = make_snapshot()
        self.switcher.observe(snap)
        snap2 = make_snapshot(now="A自动")
        self.switcher.observe(snap2)
        self.assertGreater(int(self.store.get_meta("manual:🚀 节点选择", "0")), 0)

    def test_fallback_uses_config_order(self):
        self.switcher.rules = [rules_mod.normalize_rule(base_rule(pool=[]))]
        decisions = self.switcher.evaluate(make_snapshot(now="✈ provA节点"))
        self.assertEqual(decisions[0]["to"], "A自动")
        self.assertEqual(decisions[0]["result"], "would-switch")

    def test_min_score_and_availability_gates(self):
        self.switcher.rules = [
            rules_mod.normalize_rule(
                base_rule(
                    pool=[
                        {"member": "A自动", "minScore": 95, "minAvailable": 2},
                        {"member": "B自动", "minScore": 70, "minAvailable": 9},
                    ],
                    fallback="none",
                )
            )
        ]
        decisions = self.switcher.evaluate(make_snapshot(now="✈ provA节点"))
        self.assertEqual(decisions[0]["result"], "no-candidate")
        notes = " ".join(" ".join(c.get("notes") or []) for c in decisions[0]["candidates"])
        self.assertIn("分数", notes)
        self.assertIn("可用", notes)

    def test_time_window_gate(self):
        self.switcher.rules = [
            rules_mod.normalize_rule(
                base_rule(pool=[{"member": "A自动", "timeWindows": ["00:00-00:01"]}], fallback="none")
            )
        ]
        decisions = self.switcher.evaluate(make_snapshot())
        self.assertEqual(decisions[0]["result"], "no-candidate")
        notes = " ".join(" ".join(c.get("notes") or []) for c in decisions[0]["candidates"])
        self.assertIn("时段", notes)

    def test_pause_stops_switching(self):
        self.cfg["dry_run"] = False
        decisions = self.switcher.evaluate(make_snapshot())
        self.switcher.apply(decisions, paused=True)
        self.assertEqual(self.client.puts, [])
        logs = self.store.switch_logs()
        self.assertEqual(logs[0]["result"], "paused")

    def test_manual_switch_always_allowed(self):
        decision = self.switcher.manual_switch("🚀 节点选择", "A自动", {"🚀 节点选择": {"now": "✈ provA节点"}})
        self.assertEqual(decision["result"], "switched")
        self.assertEqual(self.client.puts, [("🚀 节点选择", "A自动")])

    def test_validation_rejects_unknown_members(self):
        rule = rules_mod.normalize_rule(base_rule(pool=[{"member": "不存在的组"}]))
        groups = {g["name"]: g for g in make_snapshot()["groups"]}
        errors = rules_mod.validate_rules([rule], groups)
        self.assertTrue(any("不在组" in e and "config.yaml" in e for e in errors))
        bad_scope = rules_mod.normalize_rule(base_rule(scope={"groups": ["不存在"], "types": [], "mode": "switchable"}))
        errors = rules_mod.validate_rules([bad_scope], groups)
        self.assertTrue(any("不存在" in e for e in errors))

    def test_rule_persistence_and_backup(self):
        path = os.path.join(self.tmp, "rules.json")
        rules_mod.save_rules(path, [rules_mod.normalize_rule(base_rule())])
        rules_mod.save_rules(path, [rules_mod.normalize_rule(base_rule(name="第二次保存"))])
        loaded, created = rules_mod.load_rules(path)
        self.assertFalse(created)
        self.assertEqual(loaded[0]["name"], "第二次保存")
        self.assertTrue(any(name.startswith("rules.json.bak-") for name in os.listdir(self.tmp)))


class RulesUtilTest(unittest.TestCase):
    def test_windows_wrap_midnight(self):
        night = ["22:00-08:00"]
        self.assertTrue(rules_mod.in_windows(night, time.strptime("23:30", "%H:%M")))
        self.assertTrue(rules_mod.in_windows(night, time.strptime("03:00", "%H:%M")))
        self.assertFalse(rules_mod.in_windows(night, time.strptime("12:00", "%H:%M")))
        self.assertTrue(rules_mod.in_windows([], time.strptime("12:00", "%H:%M")))

    def test_condition_tree(self):
        metrics = {"score": 80, "available": 3}
        when = {"op": "AND", "children": [
            {"metric": "score", "op": ">=", "value": 70},
            {"op": "OR", "children": [
                {"metric": "available", "op": ">=", "value": 1},
                {"metric": "score", "op": ">=", "value": 100},
            ]},
        ]}
        ok, _trace = rules_mod.conditions_ok(when, metrics)
        self.assertTrue(ok)
        when["children"][0]["value"] = 90
        ok, _trace = rules_mod.conditions_ok(when, metrics)
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
