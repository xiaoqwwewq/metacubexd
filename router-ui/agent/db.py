import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
  node TEXT NOT NULL,
  fp TEXT DEFAULT '',
  provider TEXT DEFAULT '',
  url TEXT NOT NULL,
  ts INTEGER NOT NULL,
  delay INTEGER,
  ok INTEGER NOT NULL,
  source TEXT NOT NULL,
  PRIMARY KEY (node, url, ts, source)
);
CREATE INDEX IF NOT EXISTS idx_samples_node_ts ON samples(node, ts);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);

CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  mode TEXT NOT NULL,
  group_name TEXT NOT NULL,
  from_node TEXT,
  to_node TEXT,
  reason TEXT,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_decisions_ts ON decisions(ts);

CREATE TABLE IF NOT EXISTS group_state (
  name TEXT PRIMARY KEY,
  last_manual_switch_at INTEGER,
  frozen_until INTEGER,
  last_switch_at INTEGER,
  last_target TEXT,
  confirm_count INTEGER DEFAULT 0,
  switches TEXT DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS notify_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  event TEXT,
  ok INTEGER,
  error TEXT,
  message TEXT
);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS provider_snapshot (
  provider TEXT PRIMARY KEY,
  updated_at TEXT,
  nodes TEXT,
  diff TEXT,
  ts INTEGER
);

CREATE TABLE IF NOT EXISTS metrics (
  ts INTEGER NOT NULL,
  key TEXT NOT NULL,
  value REAL,
  PRIMARY KEY (ts, key)
);
CREATE INDEX IF NOT EXISTS idx_metrics_key_ts ON metrics(key, ts);

CREATE TABLE IF NOT EXISTS selections (
  ts INTEGER NOT NULL,
  group_name TEXT NOT NULL,
  node TEXT,
  PRIMARY KEY (ts, group_name)
);
CREATE INDEX IF NOT EXISTS idx_selections_ts ON selections(ts);

CREATE TABLE IF NOT EXISTS traffic_daily (
  day TEXT NOT NULL,
  node TEXT NOT NULL,
  up INTEGER DEFAULT 0,
  down INTEGER DEFAULT 0,
  PRIMARY KEY (day, node)
);
CREATE INDEX IF NOT EXISTS idx_traffic_day ON traffic_daily(day);

CREATE TABLE IF NOT EXISTS rule_state (
  rule_id TEXT PRIMARY KEY,
  true_since INTEGER,
  last_fire INTEGER
);

CREATE TABLE IF NOT EXISTS node_score_snapshots (
  ts INTEGER NOT NULL,
  node TEXT NOT NULL,
  score REAL,
  latency REAL,
  stability REAL,
  success REAL,
  samples INTEGER,
  recent_pass INTEGER,
  PRIMARY KEY (ts, node)
);
CREATE INDEX IF NOT EXISTS idx_node_snapshots_node_ts ON node_score_snapshots(node, ts);
CREATE INDEX IF NOT EXISTS idx_node_snapshots_ts ON node_score_snapshots(ts);
"""


class DB:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def close(self):
        with self.lock:
            self.conn.close()

    # ---- samples -------------------------------------------------------
    def insert_samples(self, rows):
        """rows: [(node, fp, provider, url, ts, delay, ok, source), ...]"""
        if not rows:
            return 0
        with self.lock:
            cur = self.conn.executemany(
                "INSERT OR IGNORE INTO samples"
                " (node, fp, provider, url, ts, delay, ok, source)"
                " VALUES (?,?,?,?,?,?,?,?)",
                rows,
            )
            self.conn.commit()
            return cur.rowcount

    def samples_since(self, node, url, since):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, delay, ok, source FROM samples"
                " WHERE node=? AND url=? AND ts>=? ORDER BY ts ASC",
                (node, url, since),
            )
            return [dict(r) for r in cur.fetchall()]

    def latest_samples(self, node, url, limit=10):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, delay, ok, source FROM samples"
                " WHERE node=? AND url=? ORDER BY ts DESC LIMIT ?",
                (node, url, int(limit)),
            )
            return list(reversed([dict(r) for r in cur.fetchall()]))

    def samples_range(self, node, url, start, end):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, delay, ok, source FROM samples"
                " WHERE node=? AND url=? AND ts>=? AND ts<=? ORDER BY ts ASC",
                (node, url, int(start), int(end)),
            )
            return [dict(r) for r in cur.fetchall()]

    def insert_node_snapshots(self, rows):
        """rows: [(ts, node, score, latency, stability, success, samples, recent_pass)]"""
        if not rows:
            return 0
        with self.lock:
            cur = self.conn.executemany(
                "INSERT OR REPLACE INTO node_score_snapshots"
                " (ts, node, score, latency, stability, success, samples, recent_pass)"
                " VALUES (?,?,?,?,?,?,?,?)",
                rows,
            )
            self.conn.commit()
            return cur.rowcount

    def node_snapshot_history(self, nodes, since=0, limit=20000):
        nodes = [n for n in (nodes or []) if n]
        if not nodes:
            return []
        marks = ",".join("?" for _ in nodes)
        q = (
            "SELECT ts, node, score, latency, stability, success, samples, recent_pass"
            " FROM node_score_snapshots WHERE ts>=? AND node IN (%s)"
            " ORDER BY ts ASC LIMIT ?" % marks
        )
        args = [int(since)] + nodes + [int(limit)]
        with self.lock:
            cur = self.conn.execute(q, args)
            return [dict(r) for r in cur.fetchall()]

    def latest_sample_ts(self, node, url):
        with self.lock:
            cur = self.conn.execute(
                "SELECT MAX(ts) AS ts FROM samples WHERE node=? AND url=?",
                (node, url),
            )
            row = cur.fetchone()
            return row["ts"] if row and row["ts"] else 0

    def sample_near(self, node, url, ts, window=30):
        with self.lock:
            cur = self.conn.execute(
                "SELECT 1 FROM samples WHERE node=? AND url=? AND ts BETWEEN ? AND ?"
                " LIMIT 1",
                (node, url, int(ts) - int(window), int(ts) + int(window)),
            )
            return cur.fetchone() is not None

    def samples_series(self, node=None, since=0, limit=5000):
        q = "SELECT node, provider, url, ts, delay, ok, source FROM samples WHERE ts>=?"
        args = [since]
        if node:
            q += " AND node=?"
            args.append(node)
        q += " ORDER BY ts ASC LIMIT ?"
        args.append(limit)
        with self.lock:
            cur = self.conn.execute(q, args)
            return [dict(r) for r in cur.fetchall()]

    def samples_series_multi(self, nodes, since=0, limit=5000):
        nodes = [n for n in (nodes or []) if n]
        if not nodes:
            return []
        marks = ",".join("?" for _ in nodes)
        q = (
            "SELECT node, provider, url, ts, delay, ok, source FROM samples"
            " WHERE ts>=? AND node IN (%s) ORDER BY ts ASC LIMIT ?" % marks
        )
        args = [since] + nodes + [limit]
        with self.lock:
            cur = self.conn.execute(q, args)
            return [dict(r) for r in cur.fetchall()]

    def distinct_nodes(self):
        with self.lock:
            cur = self.conn.execute(
                "SELECT node, MAX(provider) AS provider, MAX(fp) AS fp FROM samples GROUP BY node"
            )
            return [dict(r) for r in cur.fetchall()]

    # ---- decisions -----------------------------------------------------
    def add_decision(self, mode, group_name, from_node, to_node, reason, detail=None):
        with self.lock:
            self.conn.execute(
                "INSERT INTO decisions (ts, mode, group_name, from_node, to_node, reason, detail)"
                " VALUES (?,?,?,?,?,?,?)",
                (
                    int(time.time()),
                    mode,
                    group_name,
                    from_node,
                    to_node,
                    reason,
                    json.dumps(detail or {}, ensure_ascii=False),
                ),
            )
            self.conn.commit()

    def list_decisions(self, limit=200, group_name=None):
        q = "SELECT * FROM decisions"
        args = []
        if group_name:
            q += " WHERE group_name=?"
            args.append(group_name)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self.lock:
            cur = self.conn.execute(q, args)
            out = []
            for r in cur.fetchall():
                d = dict(r)
                try:
                    d["detail"] = json.loads(d.get("detail") or "{}")
                except Exception:
                    d["detail"] = {}
                out.append(d)
            return out

    # ---- group state ---------------------------------------------------
    def get_group_state(self, name):
        with self.lock:
            cur = self.conn.execute("SELECT * FROM group_state WHERE name=?", (name,))
            row = cur.fetchone()
            if not row:
                return {
                    "name": name,
                    "last_manual_switch_at": None,
                    "frozen_until": None,
                    "last_switch_at": None,
                    "last_target": None,
                    "confirm_count": 0,
                    "switches": [],
                }
            d = dict(row)
            try:
                d["switches"] = json.loads(d.get("switches") or "[]")
            except Exception:
                d["switches"] = []
            return d

    def save_group_state(self, state):
        with self.lock:
            self.conn.execute(
                "INSERT INTO group_state (name, last_manual_switch_at, frozen_until,"
                " last_switch_at, last_target, confirm_count, switches)"
                " VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET last_manual_switch_at=excluded.last_manual_switch_at,"
                " frozen_until=excluded.frozen_until, last_switch_at=excluded.last_switch_at,"
                " last_target=excluded.last_target, confirm_count=excluded.confirm_count,"
                " switches=excluded.switches",
                (
                    state["name"],
                    state.get("last_manual_switch_at"),
                    state.get("frozen_until"),
                    state.get("last_switch_at"),
                    state.get("last_target"),
                    state.get("confirm_count", 0),
                    json.dumps(state.get("switches", [])),
                ),
            )
            self.conn.commit()

    def all_group_states(self):
        with self.lock:
            cur = self.conn.execute("SELECT * FROM group_state")
            out = []
            for r in cur.fetchall():
                d = dict(r)
                try:
                    d["switches"] = json.loads(d.get("switches") or "[]")
                except Exception:
                    d["switches"] = []
                out.append(d)
            return out

    # ---- notify log ----------------------------------------------------
    def add_notify_log(self, event, ok, error="", message=""):
        with self.lock:
            self.conn.execute(
                "INSERT INTO notify_log (ts, event, ok, error, message) VALUES (?,?,?,?,?)",
                (int(time.time()), event, 1 if ok else 0, error, message),
            )
            self.conn.commit()

    def list_notify_log(self, limit=200):
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM notify_log ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    # ---- meta ----------------------------------------------------------
    def get_meta(self, key, default=None):
        with self.lock:
            cur = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,))
            row = cur.fetchone()
            return row["value"] if row else default

    def set_meta(self, key, value):
        with self.lock:
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.conn.commit()

    # ---- provider snapshot --------------------------------------------
    def get_provider_snapshot(self, provider):
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM provider_snapshot WHERE provider=?", (provider,)
            )
            r = cur.fetchone()
            if not r:
                return None
            d = dict(r)
            try:
                d["nodes"] = json.loads(d.get("nodes") or "[]")
                d["diff"] = json.loads(d.get("diff") or "{}")
            except Exception:
                d["nodes"] = []
                d["diff"] = {}
            return d

    def save_provider_snapshot(self, provider, updated_at, nodes, diff):
        with self.lock:
            self.conn.execute(
                "INSERT INTO provider_snapshot (provider, updated_at, nodes, diff, ts)"
                " VALUES (?,?,?,?,?)"
                " ON CONFLICT(provider) DO UPDATE SET updated_at=excluded.updated_at,"
                " nodes=excluded.nodes, diff=excluded.diff, ts=excluded.ts",
                (
                    provider,
                    updated_at,
                    json.dumps(nodes, ensure_ascii=False),
                    json.dumps(diff, ensure_ascii=False),
                    int(time.time()),
                ),
            )
            self.conn.commit()

    def rename_node_samples(self, old_name, new_name):
        with self.lock:
            self.conn.execute(
                "UPDATE OR IGNORE samples SET node=? WHERE node=?",
                (new_name, old_name),
            )
            self.conn.execute("DELETE FROM samples WHERE node=?", (old_name,))
            self.conn.commit()

    # ---- metrics / selections -----------------------------------------
    def add_metrics(self, rows):
        if not rows:
            return
        with self.lock:
            self.conn.executemany(
                "INSERT OR REPLACE INTO metrics (ts, key, value) VALUES (?,?,?)",
                rows,
            )
            self.conn.commit()

    def metrics_series(self, key, since=0, limit=5000):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, value FROM metrics WHERE key=? AND ts>=?"
                " ORDER BY ts ASC LIMIT ?",
                (key, since, limit),
            )
            return [[r["ts"], r["value"]] for r in cur.fetchall()]

    def add_selections(self, ts, items):
        if not items:
            return
        with self.lock:
            self.conn.executemany(
                "INSERT OR REPLACE INTO selections (ts, group_name, node)"
                " VALUES (?,?,?)",
                [(ts, g, n) for (g, n) in items],
            )
            self.conn.commit()

    def selections_since(self, since=0, group_name=None, limit=5000):
        q = "SELECT ts, group_name, node FROM selections WHERE ts>=?"
        args = [since]
        if group_name:
            q += " AND group_name=?"
            args.append(group_name)
        q += " ORDER BY ts ASC LIMIT ?"
        args.append(limit)
        with self.lock:
            cur = self.conn.execute(q, args)
            return [dict(r) for r in cur.fetchall()]

    # ---- traffic -------------------------------------------------------
    def add_traffic_daily(self, day, node_deltas):
        if not node_deltas:
            return
        rows = [
            (day, node, int(up), int(down))
            for node, (up, down) in node_deltas.items()
            if node
        ]
        if not rows:
            return
        with self.lock:
            self.conn.executemany(
                "INSERT INTO traffic_daily (day, node, up, down) VALUES (?,?,?,?)"
                " ON CONFLICT(day, node) DO UPDATE SET"
                " up = up + excluded.up, down = down + excluded.down",
                rows,
            )
            self.conn.commit()

    def traffic_sum(self, nodes, start_day, end_day):
        nodes = [n for n in nodes if n]
        if not nodes:
            return 0, 0
        placeholders = ",".join("?" for _ in nodes)
        q = (
            "SELECT COALESCE(SUM(up),0) AS up, COALESCE(SUM(down),0) AS down"
            " FROM traffic_daily WHERE day>=? AND day<=? AND node IN (%s)"
            % placeholders
        )
        with self.lock:
            cur = self.conn.execute(q, [start_day, end_day] + nodes)
            row = cur.fetchone()
            return int(row["up"] or 0), int(row["down"] or 0)

    def traffic_series(self, nodes, start_day, end_day):
        nodes = [n for n in nodes if n]
        if not nodes:
            return []
        placeholders = ",".join("?" for _ in nodes)
        q = (
            "SELECT day, SUM(up) AS up, SUM(down) AS down FROM traffic_daily"
            " WHERE day>=? AND day<=? AND node IN (%s) GROUP BY day ORDER BY day"
            % placeholders
        )
        with self.lock:
            cur = self.conn.execute(q, [start_day, end_day] + nodes)
            return [dict(r) for r in cur.fetchall()]

    # ---- rule state ----------------------------------------------------
    def get_rule_state(self, rule_id):
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM rule_state WHERE rule_id=?", (rule_id,)
            )
            row = cur.fetchone()
            if not row:
                return {"rule_id": rule_id, "true_since": None, "last_fire": None}
            return dict(row)

    def save_rule_state(self, state):
        with self.lock:
            self.conn.execute(
                "INSERT INTO rule_state (rule_id, true_since, last_fire)"
                " VALUES (?,?,?) ON CONFLICT(rule_id) DO UPDATE SET"
                " true_since=excluded.true_since, last_fire=excluded.last_fire",
                (
                    state["rule_id"],
                    state.get("true_since"),
                    state.get("last_fire"),
                ),
            )
            self.conn.commit()

    # ---- retention -----------------------------------------------------
    def prune(self, samples_days=7, decisions_days=30, max_mb=100, snapshots_days=3):
        now = int(time.time())
        with self.lock:
            self.conn.execute(
                "DELETE FROM samples WHERE ts < ?", (now - samples_days * 86400,)
            )
            self.conn.execute(
                "DELETE FROM decisions WHERE ts < ?", (now - decisions_days * 86400,)
            )
            self.conn.execute(
                "DELETE FROM node_score_snapshots WHERE ts < ?",
                (now - snapshots_days * 86400,),
            )
            self.conn.execute(
                "DELETE FROM notify_log WHERE ts < ?", (now - decisions_days * 86400,)
            )
            self.conn.execute(
                "DELETE FROM metrics WHERE ts < ?", (now - samples_days * 86400,)
            )
            self.conn.execute(
                "DELETE FROM selections WHERE ts < ?", (now - samples_days * 86400,)
            )
            cutoff_day = time.strftime(
                "%Y-%m-%d", time.localtime(now - max(400, samples_days) * 86400)
            )
            self.conn.execute(
                "DELETE FROM traffic_daily WHERE day < ?", (cutoff_day,)
            )
            self.conn.commit()
        try:
            size = os.path.getsize(self.path)
            if size > max_mb * 1024 * 1024:
                with self.lock:
                    # delete oldest half of samples, then oldest decisions
                    self.conn.execute(
                        "DELETE FROM samples WHERE rowid IN"
                        " (SELECT rowid FROM samples ORDER BY ts ASC LIMIT"
                        "  (SELECT COUNT(*)/2 FROM samples))"
                    )
                    self.conn.commit()
                    self.conn.execute("VACUUM")
        except Exception:
            pass
