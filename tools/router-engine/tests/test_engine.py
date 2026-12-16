"""Local tests for the router engine (no router required).

Run:  python3 tools/router-engine/tests/test_engine.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from smartswitch import scoring  # noqa: E402
from smartswitch.config import DEFAULTS  # noqa: E402
from smartswitch.diagnostics import diagnose  # noqa: E402
from smartswitch.metrics import Collector, parse_iso  # noqa: E402
from smartswitch.store import Store  # noqa: E402
from smartswitch.traffic import TrafficTracker  # noqa: E402


def history(last_delay, count=1):
    now = time.time()
    return [
        {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - i * 60))
            + ".000000000Z",
            "delay": last_delay,
        }
        for i in range(count)
    ]


def node(name, delays, alive=True):
    return {"name": name, "type": "Trojan", "alive": alive, "history": history(0, 0) + [
        {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - i * 30))
            + ".000000000Z",
            "delay": d if d is not None else 0,
        }
        for i, d in enumerate(delays)
    ]}


PROVIDERS = {
    "provA": {
        "name": "provA",
        "vehicleType": "HTTP",
        "updatedAt": "2026-12-16T08:00:00Z",
        "proxies": [
            node("n1", [80, 90, 85]),
            node("n2", [100, 600, 120]),
            node("n3", [None, None, 45]),
        ],
    },
    "provB": {
        "name": "provB",
        "vehicleType": "HTTP",
        "updatedAt": "2026-12-16T08:00:00Z",
        "proxies": [node("b1", [40])],
    },
    "🚀 节点选择": {  # Compatible pseudo-provider: must be ignored
        "name": "🚀 节点选择",
        "vehicleType": "Compatible",
        "proxies": [{"name": "n1", "type": "Selector", "alive": True, "history": []}],
    },
}

PROXIES = {
    "GLOBAL": {
        "name": "GLOBAL",
        "type": "Selector",
        "now": "DIRECT",
        "all": ["🚀 节点选择", "A自动", "✈ provA节点", "🎬 MediaVideo", "单成员组", "DIRECT"],
    },
    "🚀 节点选择": {
        "name": "🚀 节点选择",
        "type": "Selector",
        "now": "✈ provA节点",
        "all": ["A自动", "✈ provA节点", "DIRECT"],
    },
    "A自动": {"name": "A自动", "type": "URLTest", "now": "n1", "all": ["n1", "n2"]},
    "✈ provA节点": {
        "name": "✈ provA节点",
        "type": "Selector",
        "now": "n3",
        "all": ["n1", "n2", "n3"],
    },
    "🎬 MediaVideo": {
        "name": "🎬 MediaVideo",
        "type": "Selector",
        "now": "🚀 节点选择",
        "all": ["🚀 节点选择", "DIRECT"],
    },
    "单成员组": {"name": "单成员组", "type": "Selector", "now": "n1", "all": ["n1"]},
    "DIRECT": {"name": "DIRECT", "type": "Direct", "history": [], "alive": True},
}

CONNECTIONS = {
    "downloadTotal": 1000,
    "uploadTotal": 50,
    "connections": [
        {
            "id": "c1",
            "upload": 50,
            "download": 1000,
            "chains": ["n1", "A自动", "🚀 节点选择", "🎬 MediaVideo"],
        }
    ],
}


class ScoringParityTest(unittest.TestCase):
    """The Python port must produce the same numbers as the TypeScript one."""

    def test_known_scores(self):
        self.assertEqual(scoring.summarize_samples([80, 90, 85])["score"], 94)
        self.assertEqual(scoring.summarize_samples([100, 600, 120])["score"], 52)
        self.assertEqual(scoring.summarize_samples([None, None, 45])["score"], 72)
        self.assertEqual(scoring.summarize_samples([None, None])["score"], 0)

    def test_builtin_and_failure_delays(self):
        self.assertTrue(scoring.is_builtin("DIRECT"))
        self.assertFalse(scoring.is_builtin("n1"))
        # 5000/5001 are mihomo's timeout markers, not real latencies.
        summary = scoring.summarize_samples([5000, 5001])
        self.assertEqual(summary["ok"], 0)
        self.assertEqual(summary["score"], 0)

    def test_parse_iso_nanoseconds(self):
        self.assertAlmostEqual(parse_iso("2026-12-16T08:52:44.657625925Z"), 1797411164.6576259, places=3)


class EngineMetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="smartswitch-test-")
        self.cfg = dict(DEFAULTS, data_dir=self.tmp, listen_port=0, window_minutes=600)
        self.store = Store(self.tmp)
        self.collector = Collector(self.cfg, self.store)
        self.traffic = TrafficTracker(self.cfg, self.store)

    def tearDown(self):
        self.store.close()

    def _snapshot(self):
        nodes, node_map, providers = self.collector.build_nodes(PROVIDERS)
        groups_map = Collector.split_groups(PROXIES)
        today_nodes = self.traffic.node_totals()
        for n in nodes:
            entry = today_nodes.get(n["name"])
            n["trafficTodayUp"] = entry[0] if entry else 0
            n["trafficTodayDown"] = entry[1] if entry else 0
        groups = self.collector.build_groups(
            groups_map, node_map, group_traffic=self.traffic.group_totals(),
            group_conns=self.traffic.group_conns,
        )
        return {"nodes": nodes, "groups": groups, "providers": providers, "changes": []}, node_map

    def test_nodes_ignore_pseudo_providers_and_rank_correctly(self):
        snap, node_map = self._snapshot()
        names = {n["name"] for n in snap["nodes"]}
        self.assertEqual(names, {"n1", "n2", "n3", "b1"})
        self.assertEqual(node_map["n1"]["score"], 94)
        self.assertEqual(node_map["n1"]["delayAvg"], 85.0)
        self.assertEqual([p["name"] for p in snap["providers"]], ["provA", "provB"])
        self.assertEqual(snap["providers"][0]["nodes"], 3)

    def test_group_metrics_and_follow_mode(self):
        snap, _ = self._snapshot()
        groups = {g["name"]: g for g in snap["groups"]}
        top = groups["✈ provA节点"]
        self.assertEqual(top["bestLeaf"], "n1")
        self.assertEqual(top["bestScore"], 94)
        self.assertEqual(top["qualifiedCount"], 2)
        self.assertEqual(top["availableCount"], 3)
        self.assertEqual(top["mode"], "switchable")

        media = groups["🎬 MediaVideo"]
        self.assertEqual(media["mode"], "follow")
        self.assertEqual(media["bestScore"], 0)
        self.assertEqual(media["status"], "builtin-only")

        selector = groups["🚀 节点选择"]
        self.assertEqual(selector["nestedCount"], 2)
        self.assertEqual(selector["leafCount"], 3)
        self.assertEqual(groups["单成员组"]["status"], "empty")

    def test_diagnostics(self):
        snap, _ = self._snapshot()
        issues = diagnose(snap, [], controller_ok=True)
        codes = {i["code"] for i in issues}
        self.assertIn("group-single-member", codes)
        self.assertIn("group-builtin-only", codes)

    def test_group_traffic_accepts_pair_or_dict(self):
        snap, _ = self._snapshot()
        groups_map = Collector.split_groups(PROXIES)
        pair = self.collector.build_groups(
            groups_map, {n["name"]: n for n in snap["nodes"]}, group_traffic={"A自动": [10, 20]},
        )
        self.assertEqual(next(g for g in pair if g["name"] == "A自动")["trafficToday"], 30)
        as_dict = self.collector.build_groups(
            groups_map,
            {n["name"]: n for n in snap["nodes"]},
            group_traffic={"A自动": {"up": 5, "down": 7}},
        )
        self.assertEqual(next(g for g in as_dict if g["name"] == "A自动")["trafficToday"], 12)

    def test_traffic_attribution_and_flush(self):
        info = self.traffic.update(CONNECTIONS)
        self.assertEqual(info["connections"], 1)
        self.assertEqual(self.traffic.node_totals()["n1"], [50, 1000])
        self.assertEqual(self.traffic.group_totals()["A自动"], [50, 1000])
        self.assertEqual(self.traffic.group_conns["🎬 MediaVideo"], 1)

        # second sample: cumulative counters grow, only the delta is counted
        grown = json.loads(json.dumps(CONNECTIONS))
        grown["connections"][0]["download"] = 3000
        grown["connections"][0]["upload"] = 150
        grown["downloadTotal"] = 4000
        grown["uploadTotal"] = 200
        self.traffic.update(grown)
        self.assertEqual(self.traffic.node_totals()["n1"], [150, 3000])

        # force a flush into SQLite and read it back
        self.cfg["traffic_flush_seconds"] = 0
        self.traffic.maybe_flush(int(time.time()) + 7200)
        totals = {r["name"]: r for r in self.store.traffic_totals(0, "node")}
        self.assertEqual(totals["n1"]["down"], 3000)

    def test_provider_change_detection(self):
        self.collector.detect_provider_changes([], [])
        _, node_map, providers = self.collector.build_nodes(PROVIDERS)
        self.collector.detect_provider_changes(providers, list(node_map.values()))
        changed = dict(PROVIDERS)
        changed["provA"] = dict(PROVIDERS["provA"], proxies=[node("n1", [80]), node("n2b", [90])])
        _, node_map2, providers2 = self.collector.build_nodes(changed)
        changes = self.collector.detect_provider_changes(providers2, list(node_map2.values()))
        self.assertEqual(changes[0]["provider"], "provA")
        self.assertEqual(changes[0]["added"], 1)

    def test_api_read_only(self):
        from smartswitch.api import EngineServer, EngineState

        state = EngineState(self.cfg)
        state.store = self.store
        snap, _ = self._snapshot()
        state.update(**snap)
        server = EngineServer(state, self.cfg)
        server.start()
        port = server.httpd.server_address[1]
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=5) as resp:
                health = json.loads(resp.read())
            self.assertTrue(health["ok"])
            self.assertTrue(health["dryRun"])
            with urllib.request.urlopen(
                "http://127.0.0.1:%d/api/metrics/groups" % port, timeout=5
            ) as resp:
                groups = json.loads(resp.read())["groups"]
            self.assertTrue(any(g["name"] == "🚀 节点选择" for g in groups))
            req = urllib.request.Request(
                "http://127.0.0.1:%d/api/metrics/groups" % port, data=b"{}", method="POST"
            )
            # POST only exists on the control endpoints; metric paths reject it.
            try:
                urllib.request.urlopen(req, timeout=5)
                self.fail("POST must be rejected")
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 404)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
