"""SQLite persistence for the router engine.

Everything lives in ``<data_dir>/traffic.db``. The engine only ever writes this
file (plus its own log), never mihomo's config or the router's system config.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS node_metrics (
  ts INTEGER NOT NULL,
  name TEXT NOT NULL,
  provider TEXT NOT NULL,
  score INTEGER NOT NULL,
  delay_avg REAL NOT NULL,
  delay_p95 REAL NOT NULL,
  stability REAL NOT NULL,
  success_rate REAL NOT NULL,
  samples INTEGER NOT NULL,
  alive INTEGER NOT NULL,
  confidence TEXT NOT NULL,
  PRIMARY KEY (ts, name)
);
CREATE TABLE IF NOT EXISTS group_snapshot (
  ts INTEGER NOT NULL,
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  now TEXT,
  fixed TEXT,
  members INTEGER NOT NULL,
  nested INTEGER NOT NULL,
  best_leaf TEXT,
  best_score INTEGER,
  available INTEGER NOT NULL,
  qualified INTEGER NOT NULL,
  mode TEXT NOT NULL,
  PRIMARY KEY (ts, name)
);
CREATE TABLE IF NOT EXISTS traffic_hour (
  ts_hour INTEGER NOT NULL,
  kind TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  up INTEGER NOT NULL,
  down INTEGER NOT NULL,
  PRIMARY KEY (ts_hour, kind, provider, name)
);
CREATE TABLE IF NOT EXISTS provider_change_log (
  ts INTEGER NOT NULL,
  provider TEXT NOT NULL,
  added INTEGER NOT NULL,
  removed INTEGER NOT NULL,
  renamed INTEGER NOT NULL,
  note TEXT
);
CREATE TABLE IF NOT EXISTS switch_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  trigger TEXT NOT NULL,
  rule_id TEXT,
  rule_name TEXT,
  group_name TEXT NOT NULL,
  from_node TEXT,
  to_node TEXT,
  cascade INTEGER NOT NULL DEFAULT 0,
  dry_run INTEGER NOT NULL DEFAULT 0,
  result TEXT NOT NULL,
  reasons_json TEXT,
  candidates_json TEXT,
  traffic_json TEXT
);
CREATE TABLE IF NOT EXISTS engine_event (
  ts INTEGER NOT NULL,
  level TEXT NOT NULL,
  message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_node_metrics_name ON node_metrics (name, ts);
CREATE INDEX IF NOT EXISTS idx_traffic_hour_time ON traffic_hour (ts_hour);
CREATE INDEX IF NOT EXISTS idx_switch_log_group ON switch_log (group_name, ts);
"""


class Store:
    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "traffic.db")
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # -- generic helpers -------------------------------------------------
    def _exec(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        with self._lock:
            self._conn.execute(sql, params)
            self._conn.commit()

    def _query(self, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(sql, params)
            cols = [d[0] for d in cur.description] if cur.description else []
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    # -- writes ----------------------------------------------------------
    def set_meta(self, key: str, value: str) -> None:
        self._exec(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def get_meta(self, key: str, default: str = "") -> str:
        rows = self._query("SELECT value FROM meta WHERE key=?", (key,))
        return rows[0]["value"] if rows else default

    def write_node_snapshot(self, ts: int, nodes: Iterable[Dict[str, Any]]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO node_metrics"
                "(ts, name, provider, score, delay_avg, delay_p95, stability,"
                " success_rate, samples, alive, confidence) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        ts,
                        n["name"],
                        n.get("provider", ""),
                        int(n.get("score") or 0),
                        float(n.get("delayAvg") or 0),
                        float(n.get("delayP95") or 0),
                        float(n.get("stability") or 0),
                        float(n.get("successRate") or 0),
                        int(n.get("samples") or 0),
                        1 if n.get("alive") else 0,
                        str(n.get("confidence") or "none"),
                    )
                    for n in nodes
                ],
            )
            self._conn.commit()

    def write_group_snapshot(self, ts: int, groups: Iterable[Dict[str, Any]]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO group_snapshot"
                "(ts, name, type, now, fixed, members, nested, best_leaf, best_score,"
                " available, qualified, mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        ts,
                        g["name"],
                        g.get("type", ""),
                        g.get("now") or "",
                        g.get("fixed") or "",
                        int(g.get("memberCount") or 0),
                        int(g.get("nestedCount") or 0),
                        g.get("bestLeaf") or "",
                        int(g.get("bestScore") or 0),
                        int(g.get("availableCount") or 0),
                        int(g.get("qualifiedCount") or 0),
                        g.get("mode", "switchable"),
                    )
                    for g in groups
                ],
            )
            self._conn.commit()

    def add_traffic(
        self, ts_hour: int, rows: Iterable[Tuple[str, str, str, int, int]]
    ) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT INTO traffic_hour(ts_hour, kind, provider, name, up, down) "
                "VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(ts_hour, kind, provider, name) DO UPDATE SET "
                "up = up + excluded.up, down = down + excluded.down",
                [(ts_hour, kind, provider, name, up, down) for kind, provider, name, up, down in rows],
            )
            self._conn.commit()

    def log_switch(
        self,
        trigger: str,
        group: str,
        from_node: str,
        to_node: str,
        result: str,
        rule_id: str = "",
        rule_name: str = "",
        cascade: bool = False,
        dry_run: bool = False,
        reasons: Any = None,
        candidates: Any = None,
        traffic: Any = None,
    ) -> None:
        self._exec(
            "INSERT INTO switch_log(ts, trigger, rule_id, rule_name, group_name, from_node,"
            " to_node, cascade, dry_run, result, reasons_json, candidates_json, traffic_json)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                int(time.time()),
                trigger,
                rule_id,
                rule_name,
                group,
                from_node,
                to_node,
                1 if cascade else 0,
                1 if dry_run else 0,
                result,
                json.dumps(reasons or [], ensure_ascii=False),
                json.dumps(candidates or [], ensure_ascii=False),
                json.dumps(traffic or {}, ensure_ascii=False),
            ),
        )

    def switch_logs(
        self,
        limit: int = 100,
        group: str = "",
        dry_run: Optional[bool] = None,
        since: int = 0,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM switch_log WHERE ts >= ?"
        params: List[Any] = [since]
        if group:
            sql += " AND group_name = ?"
            params.append(group)
        if dry_run is not None:
            sql += " AND dry_run = ?"
            params.append(1 if dry_run else 0)
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        rows = self._query(sql, tuple(params))
        for row in rows:
            for key in ("reasons_json", "candidates_json", "traffic_json"):
                try:
                    row[key.replace("_json", "")] = json.loads(row.pop(key) or "[]")
                except ValueError:
                    row[key.replace("_json", "")] = []
        return rows

    def last_switch_ts(self, group: str, include_dry_run: bool = False) -> int:
        sql = "SELECT MAX(ts) AS ts FROM switch_log WHERE group_name = ? AND result IN ('switched'"
        if include_dry_run:
            sql += ",'would-switch'"
        sql += ")"
        rows = self._query(sql, (group,))
        return int(rows[0]["ts"] or 0) if rows else 0

    def switch_counts(self, since: int = 0) -> Dict[str, int]:
        rows = self._query(
            "SELECT result, COUNT(*) AS n FROM switch_log WHERE ts >= ? GROUP BY result", (since,)
        )
        return {row["result"]: row["n"] for row in rows}

    def log_provider_change(
        self, provider: str, added: int, removed: int, renamed: int, note: str = ""
    ) -> None:
        self._exec(
            "INSERT INTO provider_change_log(ts, provider, added, removed, renamed, note)"
            " VALUES(?,?,?,?,?,?)",
            (int(time.time()), provider, added, removed, renamed, note),
        )

    def log_event(self, level: str, message: str) -> None:
        self._exec(
            "INSERT INTO engine_event(ts, level, message) VALUES(?,?,?)",
            (int(time.time()), level, message[:1000]),
        )

    # -- reads -----------------------------------------------------------
    def traffic_since(self, since_ts: int, kind: str = "node") -> List[Dict[str, Any]]:
        return self._query(
            "SELECT ts_hour, provider, name, up, down FROM traffic_hour "
            "WHERE ts_hour >= ? AND kind = ? ORDER BY ts_hour",
            (since_ts, kind),
        )

    def traffic_totals(self, since_ts: int, kind: str = "node") -> List[Dict[str, Any]]:
        return self._query(
            "SELECT provider, name, SUM(up) AS up, SUM(down) AS down "
            "FROM traffic_hour WHERE ts_hour >= ? AND kind = ? "
            "GROUP BY provider, name ORDER BY SUM(up) + SUM(down) DESC",
            (since_ts, kind),
        )

    def node_history(self, name: str, limit: int = 288) -> List[Dict[str, Any]]:
        return self._query(
            "SELECT ts, score, delay_avg, delay_p95, stability, success_rate, samples, alive "
            "FROM node_metrics WHERE name = ? ORDER BY ts DESC LIMIT ?",
            (name, limit),
        )

    def group_history(self, name: str, limit: int = 288) -> List[Dict[str, Any]]:
        return self._query(
            "SELECT ts, now, best_leaf, best_score, available, qualified "
            "FROM group_snapshot WHERE name = ? ORDER BY ts DESC LIMIT ?",
            (name, limit),
        )

    def group_series(self, limit: int = 288) -> List[Dict[str, Any]]:
        return self._query(
            "SELECT ts, name, now, best_leaf, best_score, available, qualified "
            "FROM group_snapshot ORDER BY ts DESC, name LIMIT ?",
            (limit,),
        )

    def provider_changes(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self._query(
            "SELECT ts, provider, added, removed, renamed, note FROM provider_change_log "
            "ORDER BY ts DESC LIMIT ?",
            (limit,),
        )

    def events(self, limit: int = 100) -> List[Dict[str, Any]]:
        return self._query(
            "SELECT ts, level, message FROM engine_event ORDER BY ts DESC LIMIT ?",
            (limit,),
        )

    def cleanup(self, hours_keep: int, metrics_days: int) -> Dict[str, int]:
        now = int(time.time())
        removed: Dict[str, int] = {}
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM traffic_hour WHERE ts_hour < ?",
                (now - hours_keep * 3600,),
            )
            removed["traffic_hour"] = cur.rowcount
            cur = self._conn.execute(
                "DELETE FROM node_metrics WHERE ts < ?",
                (now - metrics_days * 86400,),
            )
            removed["node_metrics"] = cur.rowcount
            cur = self._conn.execute(
                "DELETE FROM group_snapshot WHERE ts < ?",
                (now - metrics_days * 86400,),
            )
            removed["group_snapshot"] = cur.rowcount
            cur = self._conn.execute(
                "DELETE FROM engine_event WHERE ts < ?",
                (now - metrics_days * 86400,),
            )
            removed["engine_event"] = cur.rowcount
            self._conn.commit()
        return removed

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def hour_bucket(ts: Optional[int] = None) -> int:
    ts = int(ts if ts is not None else time.time())
    return ts - (ts % 3600)
