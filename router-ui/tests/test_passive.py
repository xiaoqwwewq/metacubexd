import unittest

from agent.passive import (
    PassiveCollector,
    aggregate_rows,
    parse_cf_node,
    percentile,
)


class FakeDB:
    def __init__(self):
        self.rows = []

    def upsert_passive_minute(self, rows):
        self.rows.extend(rows)
        return len(rows)


def _cfg():
    return {
        "enabled": True,
        "min_active_mbps": 0.5,
        "stall_mbps": 0.2,
        "exclude_hosts": ["www.gstatic.com"],
        "exclude_node_prefixes": ["__probe_", "__rep_"],
        "recent_seconds": 120,
    }


def _conn(cid, node, download, upload=0, host="rr1---sn-test.googlevideo.com", start="2026-12-24T12:00:00Z"):
    return {
        "id": cid,
        "upload": upload,
        "download": download,
        "chains": [node],
        "start": start,
        "metadata": {"host": host, "destinationIP": "1.2.3.4", "network": "tcp"},
    }


class PassiveTest(unittest.TestCase):
    def test_parse_cf_node(self):
        info = parse_cf_node("cf789-r2.dev-155.94.173.121")
        self.assertEqual(info["account"], "cf789")
        self.assertEqual(info["domain"], "r2.dev")
        self.assertEqual(info["ip"], "155.94.173.121")
        self.assertIsNone(parse_cf_node("r2.dev-155.94.173.121"))
        info2 = parse_cf_node("cf456-newsmarket.com.tw-166.1.160.221")
        self.assertEqual(info2["domain"], "newsmarket.com.tw")

    def test_parse_cf_node_follows_configured_accounts(self):
        info = parse_cf_node("cf999-edge.example-1.2.3.4", ["cf999"])
        self.assertEqual(info["account"], "cf999")
        self.assertEqual(info["domain"], "edge.example")
        self.assertIsNone(parse_cf_node("cf456-x.example-1.2.3.4", ["cf999"]))
        # 不传配置时沿用默认两个前缀
        self.assertEqual(parse_cf_node("cf456-x.example-1.2.3.4")["account"], "cf456")

    def test_percentile_and_aggregate(self):
        self.assertEqual(percentile([1, 2, 3, 4], 0.5), 2.5)
        rows = [
            {"ts_minute": 120, "active_secs": 10, "avg_mbps": 10, "p50_mbps": 10,
             "p90_mbps": 20, "p10_mbps": 5, "peak_mbps": 30, "up": 100, "down": 1000,
             "idle_secs": 2, "stall_secs": 1, "new_conns": 2, "sessions": 3},
            {"ts_minute": 180, "active_secs": 30, "avg_mbps": 20, "p50_mbps": 20,
             "p90_mbps": 40, "p10_mbps": 10, "peak_mbps": 50, "up": 200, "down": 2000,
             "idle_secs": 0, "stall_secs": 0, "new_conns": 1, "sessions": 1},
        ]
        agg = aggregate_rows(rows)
        self.assertEqual(agg["active_secs"], 40)
        self.assertEqual(agg["active_minutes"], 2)
        self.assertEqual(agg["peak_mbps"], 50)
        self.assertAlmostEqual(agg["mbps_avg"], 17.5)
        self.assertAlmostEqual(agg["mbps_p50"], 17.5)
        self.assertAlmostEqual(agg["mbps_p90"], 35.0)
        self.assertEqual(agg["down"], 3000)
        # no active seconds -> mbps fields are None, not 0
        idle = aggregate_rows([{"ts_minute": 240, "active_secs": 0, "stall_secs": 4}])
        self.assertIsNone(idle["mbps_p50"])
        self.assertEqual(idle["stall_secs"], 4)

    def test_collector_rates_flush_and_filters(self):
        db = FakeDB()
        collector = PassiveCollector(
            db, None, lambda node: "cf789", cfg_getter=_cfg
        )
        node = "cf789-r2.dev-155.94.173.121"
        snap1 = {
            "connections": [
                _conn("c1", node, 1000000),
                _conn("c2", "DIRECT", 1000000),
                _conn("c3", "__probe_cf789", 1000000),
                _conn("c4", node, 1000000, host="www.gstatic.com"),
            ]
        }
        # 2026-12-24 is not needed; wall times only define minute buckets.
        collector.ingest(snap1, 100.0, 1000.2)
        self.assertEqual(len(db.rows), 0)
        # 1.5MB over 1s = 12 Mbps for c1; c2/c3/c4 ignored
        snap2 = {"connections": [_conn("c1", node, 2500000)]}
        collector.ingest(snap2, 101.0, 1001.2)
        self.assertEqual(len(db.rows), 0)
        live = collector.snapshot()["live"]
        self.assertAlmostEqual(live["total_mbps"], 12.0, places=1)
        self.assertEqual(live["top_connections"][0]["node"], node)
        # next minute flushes the previous minute
        snap3 = {"connections": [_conn("c1", node, 3500000)]}
        collector.ingest(snap3, 102.0, 1020.0)
        self.assertEqual(len(db.rows), 1)
        row = db.rows[0]
        self.assertEqual(row[0], 960)
        self.assertEqual(row[1], node)
        self.assertEqual(row[2], "cf789")
        self.assertEqual(row[3], 0)
        self.assertEqual(row[4], 1500000)
        self.assertEqual(row[5], 1)  # active_secs
        self.assertEqual(row[6], 0)  # idle_secs
        self.assertEqual(row[7], 1)  # stall/low-rate secs for the first second
        self.assertEqual(row[9], 1)  # new_conns
        self.assertEqual(row[10], 1)  # sessions
        self.assertAlmostEqual(row[11], 12.0, places=1)
        self.assertAlmostEqual(row[12], 12.0, places=1)
        stats = collector.stats()
        self.assertEqual(stats["samples"], 3)
        self.assertEqual(stats["flushes"], 1)
        # stop flushes the partial current minute
        collector.stop()
        self.assertEqual(len(db.rows), 2)


if __name__ == "__main__":
    unittest.main()
