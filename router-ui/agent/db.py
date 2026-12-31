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
  uid TEXT NOT NULL DEFAULT '',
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
  last_emergency_at INTEGER,
  last_target TEXT,
  confirm_count INTEGER DEFAULT 0,
  switches TEXT DEFAULT '[]',
  emergency_switches TEXT DEFAULT '[]'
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
  provider TEXT DEFAULT '',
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
  base_score REAL,
  color_adj REAL,
  color_quality REAL,
  only_fallback INTEGER DEFAULT 0,
  score_plan TEXT DEFAULT '',
  PRIMARY KEY (ts, node)
);
CREATE INDEX IF NOT EXISTS idx_node_snapshots_node_ts ON node_score_snapshots(node, ts);
CREATE INDEX IF NOT EXISTS idx_node_snapshots_ts ON node_score_snapshots(ts);

CREATE TABLE IF NOT EXISTS connection_minute (
  ts_minute INTEGER NOT NULL,
  node TEXT NOT NULL,
  provider TEXT DEFAULT '',
  active REAL DEFAULT 0,
  new_conns INTEGER DEFAULT 0,
  PRIMARY KEY (ts_minute, node)
);
CREATE INDEX IF NOT EXISTS idx_connection_minute_ts ON connection_minute(ts_minute);

CREATE TABLE IF NOT EXISTS cf_account_stats (
  account TEXT PRIMARY KEY,
  account_id TEXT DEFAULT '',
  requests INTEGER DEFAULT 0,
  errors INTEGER DEFAULT 0,
  subrequests INTEGER DEFAULT 0,
  daily_limit INTEGER DEFAULT 100000,
  used_pct REAL DEFAULT 0,
  remaining_pct REAL DEFAULT 100,
  period_start TEXT DEFAULT '',
  period_end TEXT DEFAULT '',
  fetched_at INTEGER DEFAULT 0,
  last_success_at INTEGER DEFAULT 0,
  consecutive_failures INTEGER DEFAULT 0,
  status TEXT DEFAULT 'unknown',
  last_error TEXT DEFAULT '',
  retry_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cf_history (
  ts INTEGER NOT NULL,
  account TEXT NOT NULL,
  requests INTEGER DEFAULT 0,
  errors INTEGER DEFAULT 0,
  subrequests INTEGER DEFAULT 0,
  used_pct REAL DEFAULT 0,
  PRIMARY KEY (ts, account)
);
CREATE INDEX IF NOT EXISTS idx_cf_history_account_ts ON cf_history(account, ts);

CREATE TABLE IF NOT EXISTS passive_minute (
  ts_minute INTEGER NOT NULL,
  node TEXT NOT NULL,
  provider TEXT DEFAULT '',
  up INTEGER DEFAULT 0,
  down INTEGER DEFAULT 0,
  active_secs INTEGER DEFAULT 0,
  idle_secs INTEGER DEFAULT 0,
  stall_secs INTEGER DEFAULT 0,
  conns INTEGER DEFAULT 0,
  new_conns INTEGER DEFAULT 0,
  sessions INTEGER DEFAULT 0,
  peak_mbps REAL DEFAULT 0,
  avg_mbps REAL DEFAULT 0,
  p50_mbps REAL DEFAULT 0,
  p90_mbps REAL DEFAULT 0,
  p10_mbps REAL DEFAULT 0,
  PRIMARY KEY (ts_minute, node)
);
CREATE INDEX IF NOT EXISTS idx_passive_minute_ts ON passive_minute(ts_minute);
CREATE INDEX IF NOT EXISTS idx_passive_minute_node_ts ON passive_minute(node, ts_minute);

CREATE TABLE IF NOT EXISTS site_probe (
  ts INTEGER NOT NULL,
  group_name TEXT NOT NULL,
  ip TEXT NOT NULL,
  site TEXT NOT NULL,
  round_no INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0,
  delay INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (ts, group_name, ip, site, round_no)
);
CREATE INDEX IF NOT EXISTS idx_site_probe_group_ts ON site_probe(group_name, ts);
CREATE INDEX IF NOT EXISTS idx_site_probe_ip_ts ON site_probe(ip, ts);
"""



# ---------------------------------------------------------------------------
# Rolling database (双库滚动): 把新写入镜像到下一份库文件，到阈值时直接换文件
# ---------------------------------------------------------------------------

class TeeConnection:
    """sqlite3 连接代理：读/写走主连接；若挂了 mirror，写语句同步写到 mirror。

    这样不必改所有 INSERT 调用点，也能让 agent.db.next 与在用库保持同步。
    """

    WRITE_HEADS = frozenset(
        ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER",
         "VACUUM", "ANALYZE", "REINDEX")
    )

    def __init__(self, primary):
        object.__setattr__(self, "_p", primary)
        object.__setattr__(self, "_m", None)
        object.__setattr__(self, "_mlock", threading.RLock())
        object.__setattr__(self, "_mirror_errors", 0)
        object.__setattr__(self, "_mirror_writes", 0)
        object.__setattr__(self, "_mirror_last_error", "")

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_p"), name)

    def __setattr__(self, name, value):
        setattr(object.__getattribute__(self, "_p"), name, value)

    @staticmethod
    def _is_write(sql):
        if not isinstance(sql, str):
            return False
        s = sql.lstrip()
        if not s:
            return False
        head = s.split(None, 1)[0].upper()
        return head in TeeConnection.WRITE_HEADS

    def set_mirror(self, conn):
        object.__setattr__(self, "_m", conn)
        object.__setattr__(self, "_mirror_errors", 0)
        object.__setattr__(self, "_mirror_writes", 0)
        object.__setattr__(self, "_mirror_last_error", "")

    def clear_mirror(self):
        m = object.__getattribute__(self, "_m")
        object.__setattr__(self, "_m", None)
        return m

    def has_mirror(self):
        return object.__getattribute__(self, "_m") is not None

    def mirror_stats(self):
        return {
            "active": self.has_mirror(),
            "writes": object.__getattribute__(self, "_mirror_writes"),
            "errors": object.__getattribute__(self, "_mirror_errors"),
            "last_error": object.__getattribute__(self, "_mirror_last_error"),
        }

    def _note_mirror_error(self, exc):
        object.__setattr__(
            self, "_mirror_errors",
            int(object.__getattribute__(self, "_mirror_errors")) + 1,
        )
        object.__setattr__(
            self, "_mirror_last_error",
            "%s: %s" % (type(exc).__name__, str(exc)[:200]),
        )

    def _mirror_call(self, method, *args):
        m = object.__getattribute__(self, "_m")
        if m is None:
            return
        with object.__getattribute__(self, "_mlock"):
            try:
                getattr(m, method)(*args)
                object.__setattr__(
                    self, "_mirror_writes",
                    int(object.__getattribute__(self, "_mirror_writes")) + 1,
                )
            except Exception as exc:  # 镜像失败只标注，不能影响主库
                self._note_mirror_error(exc)

    def execute(self, sql, parameters=()):
        p = object.__getattribute__(self, "_p")
        cur = p.execute(sql, parameters)
        if object.__getattribute__(self, "_m") is not None and self._is_write(sql):
            self._mirror_call("execute", sql, parameters)
        return cur

    def executemany(self, sql, seq_of_parameters):
        p = object.__getattribute__(self, "_p")
        if object.__getattribute__(self, "_m") is not None and self._is_write(sql):
            if not isinstance(seq_of_parameters, (list, tuple)):
                seq_of_parameters = list(seq_of_parameters)
            cur = p.executemany(sql, seq_of_parameters)
            self._mirror_call("executemany", sql, seq_of_parameters)
            return cur
        return p.executemany(sql, seq_of_parameters)

    def executescript(self, sql):
        p = object.__getattribute__(self, "_p")
        cur = p.executescript(sql)
        if object.__getattribute__(self, "_m") is not None:
            self._mirror_call("executescript", sql)
        return cur

    def commit(self):
        p = object.__getattribute__(self, "_p")
        p.commit()
        m = object.__getattribute__(self, "_m")
        if m is not None:
            with object.__getattribute__(self, "_mlock"):
                try:
                    m.commit()
                except Exception as exc:
                    self._note_mirror_error(exc)

    def rollback(self):
        p = object.__getattribute__(self, "_p")
        p.rollback()
        m = object.__getattribute__(self, "_m")
        if m is not None:
            with object.__getattribute__(self, "_mlock"):
                try:
                    m.rollback()
                except Exception as exc:
                    self._note_mirror_error(exc)

    def close(self):
        object.__getattribute__(self, "_p").close()


ROLL_STATE_TABLES = (
    "group_state", "rule_state", "meta", "sqlite_sequence", "traffic_daily",
    "provider_snapshot", "cf_account_stats", "cf_history", "notify_log",
    "traces",
)

ROLL_WARM_TABLES = (
    ("samples", "ts"),
    ("node_score_snapshots", "ts"),
    ("metrics", "ts"),
    ("selections", "ts"),
    ("decisions", "ts"),
    ("connection_minute", "ts_minute"),
    ("passive_minute", "ts_minute"),
    ("site_probe", "ts"),
)


def _recover_roll_files(path):
    """If the process died in the middle of the rename during a rolling switch,
    make sure a usable active file exists before sqlite3.connect creates a blank one."""
    side = path + ".roll.json"
    try:
        with open(side, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        return
    if not isinstance(st, dict) or st.get("state") != "switching":
        return
    if os.path.exists(path):
        return
    nxt = path + ".next"
    prev = st.get("prev") or ""
    if os.path.exists(nxt):
        try:
            os.replace(nxt, path)
        except OSError:
            pass
    elif prev and os.path.exists(prev):
        try:
            os.replace(prev, path)
        except OSError:
            pass


class DB:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        _recover_roll_files(path)
        self.lock = threading.RLock()
        raw = sqlite3.connect(path, check_same_thread=False, timeout=30)
        raw.row_factory = sqlite3.Row
        self.conn = TeeConnection(raw)
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            self._migrate()
            self.conn.commit()

    def _migrate(self):
        try:
            cols = {
                row[1]
                for row in self.conn.execute(
                    "PRAGMA table_info(node_score_snapshots)"
                ).fetchall()
            }
        except Exception:
            return
        additions = {
            "base_score": "REAL",
            "color_adj": "REAL",
            "color_quality": "REAL",
            "only_fallback": "INTEGER DEFAULT 0",
            "score_plan": "TEXT DEFAULT ''",
        }
        for name, ddl in additions.items():
            if name not in cols:
                try:
                    self.conn.execute(
                        "ALTER TABLE node_score_snapshots ADD COLUMN %s %s"
                        % (name, ddl)
                    )
                except Exception:
                    pass
        try:
            gcols = {
                row[1]
                for row in self.conn.execute(
                    "PRAGMA table_info(group_state)"
                ).fetchall()
            }
            if "last_emergency_at" not in gcols:
                self.conn.execute(
                    "ALTER TABLE group_state ADD COLUMN last_emergency_at INTEGER"
                )
            if "emergency_switches" not in gcols:
                self.conn.execute(
                    "ALTER TABLE group_state ADD COLUMN emergency_switches TEXT DEFAULT '[]'"
                )
        except Exception:
            pass
        try:
            tcols = {
                row[1]
                for row in self.conn.execute(
                    "PRAGMA table_info(traffic_daily)"
                ).fetchall()
            }
            if "provider" not in tcols:
                self.conn.execute(
                    "ALTER TABLE traffic_daily ADD COLUMN provider TEXT DEFAULT ''"
                )
        except Exception:
            pass
        try:
            scols = {
                row[1]
                for row in self.conn.execute(
                    "PRAGMA table_info(samples)"
                ).fetchall()
            }
            if "uid" not in scols:
                self.conn.execute(
                    "ALTER TABLE samples ADD COLUMN uid TEXT NOT NULL DEFAULT ''"
                )
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_samples_uid_ts"
                " ON samples(uid, ts)"
            )
        except Exception:
            pass

    def close(self):
        with self.lock:
            mirror = None
            if isinstance(self.conn, TeeConnection):
                mirror = self.conn.clear_mirror()
            try:
                self.conn.close()
            finally:
                if mirror is not None:
                    try:
                        mirror.close()
                    except Exception:
                        pass

    # ---- samples -------------------------------------------------------
    def insert_samples(self, rows):
        """rows: [(node, fp, provider, url, ts, delay, ok, source[, uid]), ...].

        Rows without a uid get one from self.uid_resolver (engine.uid_map), so
        callers keep the historical 8-tuple shape.
        """
        if not rows:
            return 0
        normalised = []
        resolver = getattr(self, "uid_resolver", None)
        for row in rows:
            if len(row) >= 9:
                normalised.append(tuple(row[:9]))
                continue
            uid = ""
            if resolver is not None:
                try:
                    uid = resolver(row[0]) or ""
                except Exception:
                    uid = ""
            normalised.append(tuple(row) + (uid,))
        with self.lock:
            cur = self.conn.executemany(
                "INSERT OR IGNORE INTO samples"
                " (node, fp, provider, url, ts, delay, ok, source, uid)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                normalised,
            )
            self.conn.commit()
            return cur.rowcount

    def insert_site_probes(self, rows):
        """rows: [(ts, group, ip, site, ok, delay), ...]"""
        if not rows:
            return 0
        with self.lock:
            cur = self.conn.executemany(
                "INSERT OR REPLACE INTO site_probe"
                " (ts, group_name, ip, site, round_no, ok, delay)"
                " VALUES (?,?,?,?,?,?,?)",
                rows,
            )
            self.conn.commit()
            return cur.rowcount

    def site_probes_since(self, since):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, group_name, ip, site, ok, delay FROM site_probe"
                " WHERE ts >= ? ORDER BY ts ASC",
                (int(since),),
            )
            return [dict(r) for r in cur.fetchall()]

    def samples_since(self, node, url, since):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, delay, ok, source, fp, uid FROM samples"
                " WHERE node=? AND url=? AND ts>=? ORDER BY ts ASC",
                (node, url, since),
            )
            return [dict(r) for r in cur.fetchall()]

    def latest_samples(self, node, url, limit=10):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, delay, ok, source, fp, uid FROM samples"
                " WHERE node=? AND url=? ORDER BY ts DESC LIMIT ?",
                (node, url, int(limit)),
            )
            return list(reversed([dict(r) for r in cur.fetchall()]))

    def samples_range(self, node, url, start, end):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, delay, ok, source, fp FROM samples"
                " WHERE node=? AND url=? AND ts>=? AND ts<=? ORDER BY ts ASC",
                (node, url, int(start), int(end)),
            )
            return [dict(r) for r in cur.fetchall()]

    def insert_node_snapshots(self, rows):
        """rows: [(ts, node, score, latency, stability, success, samples, recent_pass,
        base_score, color_adj, color_quality, only_fallback, score_plan)]"""
        if not rows:
            return 0
        fixed = []
        for row in rows:
            row = list(row)
            while len(row) < 13:
                row.append(None)
            row[11] = 1 if row[11] else 0
            row[12] = row[12] or ""
            fixed.append(tuple(row[:13]))
        with self.lock:
            cur = self.conn.executemany(
                "INSERT OR REPLACE INTO node_score_snapshots"
                " (ts, node, score, latency, stability, success, samples, recent_pass,"
                " base_score, color_adj, color_quality, only_fallback, score_plan)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                fixed,
            )
            self.conn.commit()
            return cur.rowcount

    def node_snapshot_history(self, nodes, since=0, limit=20000):
        nodes = [n for n in (nodes or []) if n]
        if not nodes:
            return []
        marks = ",".join("?" for _ in nodes)
        q = (
            "SELECT ts, node, score, latency, stability, success, samples, recent_pass,"
            " base_score, color_adj, color_quality, only_fallback, score_plan"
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
                    "last_emergency_at": None,
                    "last_target": None,
                    "confirm_count": 0,
                    "switches": [],
                    "emergency_switches": [],
                }
            d = dict(row)
            try:
                d["switches"] = json.loads(d.get("switches") or "[]")
            except Exception:
                d["switches"] = []
            try:
                d["emergency_switches"] = json.loads(
                    d.get("emergency_switches") or "[]"
                )
            except Exception:
                d["emergency_switches"] = []
            return d

    def save_group_state(self, state):
        with self.lock:
            self.conn.execute(
                "INSERT INTO group_state (name, last_manual_switch_at, frozen_until,"
                " last_switch_at, last_emergency_at, last_target, confirm_count,"
                " switches, emergency_switches)"
                " VALUES (?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET last_manual_switch_at=excluded.last_manual_switch_at,"
                " frozen_until=excluded.frozen_until, last_switch_at=excluded.last_switch_at,"
                " last_emergency_at=excluded.last_emergency_at,"
                " last_target=excluded.last_target, confirm_count=excluded.confirm_count,"
                " switches=excluded.switches, emergency_switches=excluded.emergency_switches",
                (
                    state["name"],
                    state.get("last_manual_switch_at"),
                    state.get("frozen_until"),
                    state.get("last_switch_at"),
                    state.get("last_emergency_at"),
                    state.get("last_target"),
                    state.get("confirm_count", 0),
                    json.dumps(state.get("switches", [])),
                    json.dumps(state.get("emergency_switches", [])),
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
                try:
                    d["emergency_switches"] = json.loads(
                        d.get("emergency_switches") or "[]"
                    )
                except Exception:
                    d["emergency_switches"] = []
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
    def add_traffic_daily(self, day, node_deltas, provider_of=None):
        if not node_deltas:
            return
        provider_of = provider_of or {}
        rows = [
            (
                day,
                node,
                int(up),
                int(down),
                str(provider_of.get(node) or ""),
            )
            for node, (up, down) in node_deltas.items()
            if node
        ]
        if not rows:
            return
        with self.lock:
            self.conn.executemany(
                "INSERT INTO traffic_daily (day, node, up, down, provider)"
                " VALUES (?,?,?,?,?)"
                " ON CONFLICT(day, node) DO UPDATE SET"
                " up = up + excluded.up, down = down + excluded.down,"
                " provider = CASE WHEN excluded.provider != ''"
                " THEN excluded.provider ELSE provider END",
                rows,
            )
            self.conn.commit()

    def traffic_unattributed_nodes(self):
        with self.lock:
            cur = self.conn.execute(
                "SELECT DISTINCT node FROM traffic_daily"
                " WHERE COALESCE(provider, '') = ''"
            )
            return [row[0] for row in cur.fetchall() if row[0]]

    def backfill_traffic_provider(self, assignments):
        if not assignments:
            return 0
        rows = [
            (str(provider), str(node))
            for node, provider in assignments.items()
            if node and provider
        ]
        if not rows:
            return 0
        with self.lock:
            cur = self.conn.executemany(
                "UPDATE traffic_daily SET provider = ?"
                " WHERE node = ? AND COALESCE(provider, '') = ''",
                rows,
            )
            self.conn.commit()
            return cur.rowcount or 0

    def traffic_sum_by_provider(self, provider, start_day, end_day):
        with self.lock:
            cur = self.conn.execute(
                "SELECT COALESCE(SUM(up),0) AS up, COALESCE(SUM(down),0) AS down"
                " FROM traffic_daily WHERE day>=? AND day<=? AND provider=?",
                (start_day, end_day, str(provider or "")),
            )
            row = cur.fetchone()
            return int(row["up"] or 0), int(row["down"] or 0)

    def traffic_series_by_provider(self, provider, start_day, end_day):
        with self.lock:
            cur = self.conn.execute(
                "SELECT day, SUM(up) AS up, SUM(down) AS down"
                " FROM traffic_daily WHERE day>=? AND day<=? AND provider=?"
                " GROUP BY day ORDER BY day",
                (start_day, end_day, str(provider or "")),
            )
            return [dict(r) for r in cur.fetchall()]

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

    def set_traffic_kernel(self, day, up, down):
        with self.lock:
            self.conn.execute(
                "INSERT INTO traffic_daily (day, node, up, down) VALUES (?,?,?,?)"
                " ON CONFLICT(day, node) DO UPDATE SET"
                " up = excluded.up, down = excluded.down",
                (day, "__KERNEL_TOTAL__", int(up), int(down)),
            )
            self.conn.commit()

    def traffic_has_rows(self, nodes, start_day, end_day):
        nodes = [n for n in nodes if n]
        if not nodes:
            return False
        placeholders = ",".join("?" for _ in nodes)
        q = (
            "SELECT 1 FROM traffic_daily WHERE day>=? AND day<=? AND node IN (%s)"
            " LIMIT 1" % placeholders
        )
        with self.lock:
            cur = self.conn.execute(q, [start_day, end_day] + nodes)
            return cur.fetchone() is not None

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

    # ---- connection history / cloudflare stats -------------------------
    def upsert_connection_minute(self, rows):
        if not rows:
            return 0
        with self.lock:
            cur = self.conn.executemany(
                "INSERT INTO connection_minute"
                " (ts_minute, node, provider, active, new_conns)"
                " VALUES (?,?,?,?,?)"
                " ON CONFLICT(ts_minute, node) DO UPDATE SET"
                " provider=excluded.provider, active=excluded.active,"
                " new_conns=excluded.new_conns",
                rows,
            )
            self.conn.commit()
            return cur.rowcount

    def connection_series(self, nodes, since):
        nodes = [n for n in (nodes or []) if n]
        if not nodes:
            return []
        marks = ",".join("?" for _ in nodes)
        q = (
            "SELECT ts_minute, SUM(active) AS active, SUM(new_conns) AS new_conns"
            " FROM connection_minute WHERE ts_minute>=? AND node IN (%s)"
            " GROUP BY ts_minute ORDER BY ts_minute ASC" % marks
        )
        with self.lock:
            cur = self.conn.execute(q, [int(since)] + nodes)
            return [dict(r) for r in cur.fetchall()]

    # ---- passive traffic observation ------------------------------------
    def upsert_passive_minute(self, rows):
        if not rows:
            return 0
        with self.lock:
            cur = self.conn.executemany(
                "INSERT INTO passive_minute"
                " (ts_minute, node, provider, up, down, active_secs, idle_secs,"
                "  stall_secs, conns, new_conns, sessions, peak_mbps, avg_mbps,"
                "  p50_mbps, p90_mbps, p10_mbps)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(ts_minute, node) DO UPDATE SET"
                " provider=excluded.provider, up=excluded.up, down=excluded.down,"
                " active_secs=excluded.active_secs, idle_secs=excluded.idle_secs,"
                " stall_secs=excluded.stall_secs, conns=excluded.conns,"
                " new_conns=excluded.new_conns, sessions=excluded.sessions,"
                " peak_mbps=excluded.peak_mbps, avg_mbps=excluded.avg_mbps,"
                " p50_mbps=excluded.p50_mbps, p90_mbps=excluded.p90_mbps,"
                " p10_mbps=excluded.p10_mbps",
                rows,
            )
            self.conn.commit()
            return cur.rowcount

    def passive_minutes(self, since, until=None, nodes=None, limit=300000):
        since = int(since or 0)
        q = "SELECT * FROM passive_minute WHERE ts_minute>=?"
        params = [since]
        if until is not None:
            q += " AND ts_minute<?"
            params.append(int(until))
        if nodes:
            nodes = [n for n in nodes if n]
            if not nodes:
                return []
            q += " AND node IN (%s)" % ",".join("?" for _ in nodes)
            params.extend(nodes)
        q += " ORDER BY ts_minute ASC, node ASC LIMIT ?"
        params.append(int(limit))
        with self.lock:
            cur = self.conn.execute(q, params)
            return [dict(r) for r in cur.fetchall()]

    def passive_window(self, nodes, start, end):
        nodes = [n for n in (nodes or []) if n]
        if not nodes:
            return []
        q = (
            "SELECT * FROM passive_minute WHERE ts_minute>=? AND ts_minute<?"
            " AND node IN (%s) ORDER BY ts_minute ASC"
            % ",".join("?" for _ in nodes)
        )
        with self.lock:
            cur = self.conn.execute(q, [int(start), int(end)] + nodes)
            return [dict(r) for r in cur.fetchall()]

    def cf_get_stats(self):
        with self.lock:
            cur = self.conn.execute("SELECT * FROM cf_account_stats")
            return {r["account"]: dict(r) for r in cur.fetchall()}

    def cf_save_success(self, account, data, now):
        with self.lock:
            self.conn.execute(
                "INSERT INTO cf_account_stats"
                " (account, account_id, requests, errors, subrequests, daily_limit,"
                "  used_pct, remaining_pct, period_start, period_end, fetched_at,"
                "  last_success_at, consecutive_failures, status, last_error, retry_count)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(account) DO UPDATE SET"
                " account_id=excluded.account_id, requests=excluded.requests,"
                " errors=excluded.errors, subrequests=excluded.subrequests,"
                " daily_limit=excluded.daily_limit, used_pct=excluded.used_pct,"
                " remaining_pct=excluded.remaining_pct,"
                " period_start=excluded.period_start, period_end=excluded.period_end,"
                " fetched_at=excluded.fetched_at, last_success_at=excluded.last_success_at,"
                " consecutive_failures=0, status='ok', last_error='', retry_count=0",
                (
                    account,
                    str(data.get("account_id") or ""),
                    int(data.get("requests") or 0),
                    int(data.get("errors") or 0),
                    int(data.get("subrequests") or 0),
                    int(data.get("daily_limit") or 100000),
                    float(data.get("used_pct") or 0),
                    float(data.get("remaining_pct") or 0),
                    str(data.get("period_start") or ""),
                    str(data.get("period_end") or ""),
                    int(now),
                    int(now),
                    0,
                    "ok",
                    "",
                    0,
                ),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO cf_history"
                " (ts, account, requests, errors, subrequests, used_pct)"
                " VALUES (?,?,?,?,?,?)",
                (
                    int(now),
                    account,
                    int(data.get("requests") or 0),
                    int(data.get("errors") or 0),
                    int(data.get("subrequests") or 0),
                    float(data.get("used_pct") or 0),
                ),
            )
            self.conn.commit()

    def cf_save_failure(self, account, account_id, status, error, retry_count, now):
        with self.lock:
            self.conn.execute(
                "INSERT INTO cf_account_stats"
                " (account, account_id, fetched_at, consecutive_failures, status,"
                "  last_error, retry_count)"
                " VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(account) DO UPDATE SET"
                " account_id=CASE WHEN excluded.account_id<>'' THEN excluded.account_id ELSE account_id END,"
                " fetched_at=excluded.fetched_at,"
                " consecutive_failures=cf_account_stats.consecutive_failures+1,"
                " status=excluded.status, last_error=excluded.last_error,"
                " retry_count=excluded.retry_count",
                (
                    account,
                    str(account_id or ""),
                    int(now),
                    1,
                    str(status or "error"),
                    str(error or "")[:500],
                    int(retry_count or 0),
                ),
            )
            self.conn.commit()

    def cf_history(self, account, since=0, limit=5000):
        with self.lock:
            cur = self.conn.execute(
                "SELECT ts, requests, errors, subrequests, used_pct"
                " FROM cf_history WHERE account=? AND ts>=?"
                " ORDER BY ts ASC LIMIT ?",
                (account, int(since), int(limit)),
            )
            return [dict(r) for r in cur.fetchall()]

    # ---- retention -----------------------------------------------------
    def prune(self, samples_days=7, decisions_days=30, max_mb=100, snapshots_days=3, cf_days=30, connection_days=3, passive_days=14, site_days=7):
        now = int(time.time())
        deleted = {}
        with self.lock:
            cur = self.conn.execute(
                "DELETE FROM samples WHERE ts < ?", (now - samples_days * 86400,)
            )
            deleted["samples"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM decisions WHERE ts < ?", (now - decisions_days * 86400,)
            )
            deleted["decisions"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM node_score_snapshots WHERE ts < ?",
                (now - snapshots_days * 86400,),
            )
            deleted["snapshots"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM notify_log WHERE ts < ?", (now - decisions_days * 86400,)
            )
            deleted["notify_log"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM metrics WHERE ts < ?", (now - samples_days * 86400,)
            )
            deleted["metrics"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM selections WHERE ts < ?", (now - samples_days * 86400,)
            )
            deleted["selections"] = cur.rowcount or 0
            cutoff_day = time.strftime(
                "%Y-%m-%d", time.localtime(now - max(400, samples_days) * 86400)
            )
            cur = self.conn.execute(
                "DELETE FROM traffic_daily WHERE day < ?", (cutoff_day,)
            )
            deleted["traffic_daily"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM cf_history WHERE ts < ?",
                (now - int(cf_days) * 86400,),
            )
            deleted["cf_history"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM connection_minute WHERE ts_minute < ?",
                (now - int(connection_days) * 86400,),
            )
            deleted["connection_minute"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM passive_minute WHERE ts_minute < ?",
                (now - int(passive_days) * 86400,),
            )
            deleted["passive_minute"] = cur.rowcount or 0
            cur = self.conn.execute(
                "DELETE FROM site_probe WHERE ts < ?",
                (now - int(site_days) * 86400,),
            )
            deleted["site_probe"] = cur.rowcount or 0
            self.conn.commit()
        self.checkpoint("TRUNCATE")
        vacuumed = False
        size_cap_deleted = 0
        prune_errors = []
        try:
            cap = int(float(max_mb) * 1024 * 1024)
            trim_order = (
                ("samples", "ts"),
                ("node_score_snapshots", "ts"),
                ("metrics", "ts"),
                ("selections", "ts"),
                ("decisions", "ts"),
                ("cf_history", "ts"),
                ("connection_minute", "ts_minute"),
                ("passive_minute", "ts_minute"),
                ("notify_log", "ts"),
            )
            while (
                cap > 0
                and self.total_size_bytes() > cap
                and not self.conn_has_mirror()
            ):
                deleted_any = 0
                with self.lock:
                    for table, col in trim_order:
                        if self.total_size_bytes() <= cap:
                            break
                        cur = self.conn.execute(
                            "DELETE FROM %s WHERE rowid IN"
                            " (SELECT rowid FROM %s ORDER BY %s ASC LIMIT"
                            "  MAX(1, (SELECT COUNT(*)/2 FROM %s)))"
                            % (table, table, col, table)
                        )
                        n = cur.rowcount or 0
                        if not n:
                            continue
                        deleted_any += n
                        self.conn.commit()
                        self.conn.execute("VACUUM")
                        vacuumed = True
                        self.checkpoint("TRUNCATE")
                size_cap_deleted += deleted_any
                if not deleted_any:
                    break
        except Exception as exc:
            prune_errors.append(str(exc))
        stats = {
            "ts": now,
            "deleted": deleted,
            "size_cap_deleted": size_cap_deleted,
            "vacuumed": vacuumed,
            "size_mb": round(self.file_size_mb(), 2),
            "max_mb": max_mb,
            "samples_days": samples_days,
            "decisions_days": decisions_days,
            "snapshots_days": snapshots_days,
        }
        if prune_errors:
            stats["error"] = "; ".join(prune_errors)
        try:
            self.set_meta("last_prune", json.dumps(stats, ensure_ascii=False))
        except Exception:
            pass
        return stats

    def total_size_bytes(self):
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return total

    def checkpoint(self, mode="TRUNCATE"):
        with self.lock:
            try:
                self.conn.execute("PRAGMA wal_checkpoint(%s)" % mode).fetchall()
                return True
            except Exception:
                return False

    def file_size_mb(self):
        return self.total_size_bytes() / (1024.0 * 1024.0)

    def table_stats(self):
        out = {}
        try:
            with self.lock:
                for table in (
                    "samples",
                    "decisions",
                    "node_score_snapshots",
                    "notify_log",
                    "metrics",
                    "selections",
                    "traffic_daily",
                    "provider_snapshot",
                    "passive_minute",
                ):
                    try:
                        row = self.conn.execute(
                            "SELECT COUNT(*) AS c FROM %s" % table
                        ).fetchone()
                        out[table] = row["c"] if row else 0
                    except Exception:
                        out[table] = None
        except Exception:
            pass
        return out

    def vacuum(self):
        with self.lock:
            if self.conn_has_mirror():
                raise RuntimeError("滚动库双写进行中，暂时不能 VACUUM")
            self.checkpoint("TRUNCATE")
            self.conn.execute("VACUUM")
            self.checkpoint("TRUNCATE")
        return {"size_mb": round(self.file_size_mb(), 2)}

    def backup(self, dest_dir=None):
        """Make a consistent sqlite backup copy; returns path and size."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target_dir = dest_dir or os.path.dirname(os.path.abspath(self.path))
        base = os.path.basename(self.path)
        target = os.path.join(target_dir, "%s.bak-%s" % (base, stamp))
        with self.lock:
            dest = sqlite3.connect(target)
            try:
                self.conn.backup(dest)
            finally:
                dest.close()
        return {
            "path": target,
            "size_mb": round(os.path.getsize(target) / (1024.0 * 1024.0), 2),
        }

    # ---- rolling database (双库滚动) ------------------------------------
    def conn_has_mirror(self):
        conn = self.conn
        if isinstance(conn, TeeConnection):
            return conn.has_mirror()
        return False

    def roll_sidecar_path(self):
        return self.path + ".roll.json"

    def roll_load_state(self):
        try:
            with open(self.roll_sidecar_path(), encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {"state": "idle"}

    def roll_history(self):
        """Recent rolling-database events, newest first."""
        try:
            raw = self.get_meta("db_roll_history")
            hist = json.loads(raw) if raw else []
            if not isinstance(hist, list):
                hist = []
            out = [dict(x) for x in hist if isinstance(x, dict)]
            out.reverse()
            return out[:50]
        except Exception:
            return []

    def roll_save_state(self, state):
        path = self.roll_sidecar_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state or {"state": "idle"}, f, ensure_ascii=False)
        os.replace(tmp, path)

    @staticmethod
    def _copy_table(dst, table, where="", params=()):
        try:
            cols = [
                r[1]
                for r in dst.execute(
                    'PRAGMA main.table_info("%s")' % table
                ).fetchall()
            ]
        except Exception:
            return 0
        if not cols:
            return 0
        collist = ",".join('"%s"' % c for c in cols)
        try:
            cur = dst.execute(
                'INSERT INTO main."%s" (%s) SELECT %s FROM old."%s" %s'
                % (table, collist, collist, table, where),
                params,
            )
            return cur.rowcount or 0
        except Exception:
            return 0

    def roll_begin(self, warm_since):
        """建 <path>.next 并拷入运行状态 + 最近窗口数据，随后把写操作镜像进去。"""
        with self.lock:
            if self.conn_has_mirror():
                return False
            nxt = self.path + ".next"
            for suf in ("", "-wal", "-shm"):
                try:
                    os.remove(nxt + suf)
                except OSError:
                    pass
            tmp = DB(nxt)
            tmp.close()
            dst = sqlite3.connect(nxt, check_same_thread=False, timeout=30)
            try:
                dst.row_factory = sqlite3.Row
                dst.execute("PRAGMA journal_mode=WAL")
                dst.execute("PRAGMA synchronous=NORMAL")
                dst.execute("ATTACH DATABASE ? AS old", (self.path,))
                for t in ROLL_STATE_TABLES:
                    self._copy_table(dst, t)
                for t, col in ROLL_WARM_TABLES:
                    self._copy_table(
                        dst, t, 'WHERE "%s" >= ?' % col, (int(warm_since),)
                    )
                dst.commit()
                dst.execute("DETACH DATABASE old")
                self.conn.set_mirror(dst)
            except Exception:
                try:
                    dst.close()
                except Exception:
                    pass
                for suf in ("", "-wal", "-shm"):
                    try:
                        os.remove(nxt + suf)
                    except OSError:
                        pass
                raise
        return True

    def roll_abort(self):
        """放弃镜像并删除 next 文件（主库不受影响）。"""
        with self.lock:
            m = None
            if isinstance(self.conn, TeeConnection):
                m = self.conn.clear_mirror()
            if m is not None:
                try:
                    m.rollback()
                except Exception:
                    pass
                try:
                    m.close()
                except Exception:
                    pass
            nxt = self.path + ".next"
            for suf in ("", "-wal", "-shm"):
                try:
                    os.remove(nxt + suf)
                except OSError:
                    pass

    def roll_switch(self, stamp):
        """把 <path>.next 提升为在用库，返回旧库改成的路径。"""
        with self.lock:
            nxt = self.path + ".next"
            m = None
            if isinstance(self.conn, TeeConnection):
                m = self.conn.clear_mirror()
            try:
                self.conn.commit()
            except Exception:
                pass
            if m is not None:
                try:
                    m.commit()
                except Exception:
                    pass
                try:
                    m.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except Exception:
                    pass
                try:
                    m.close()
                except Exception:
                    pass
            try:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            try:
                self.conn.close()
            except Exception:
                pass
            prev = self.path + ".prev-" + stamp
            os.replace(self.path, prev)
            for suf in ("-wal", "-shm"):
                try:
                    os.remove(self.path + suf)
                except OSError:
                    pass
            os.replace(nxt, self.path)
            for suf in ("-wal", "-shm"):
                try:
                    os.remove(nxt + suf)
                except OSError:
                    pass
            raw = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
            raw.row_factory = sqlite3.Row
            raw.execute("PRAGMA journal_mode=WAL")
            raw.execute("PRAGMA synchronous=NORMAL")
            self.conn = TeeConnection(raw)
            return prev

    def samples_for_nodes(self, nodes):
        nodes = [n for n in (nodes or []) if n]
        if not nodes:
            return []
        out = []
        chunk = 200
        for i in range(0, len(nodes), chunk):
            part = nodes[i : i + chunk]
            marks = ",".join("?" for _ in part)
            with self.lock:
                cur = self.conn.execute(
                    "SELECT node, provider, fp, url, ts, delay, ok, source"
                    " FROM samples WHERE node IN (%s) ORDER BY ts ASC" % marks,
                    part,
                )
                out.extend(dict(r) for r in cur.fetchall())
        return out

    def snapshots_for_nodes(self, nodes, since=0, limit=500000):
        nodes = [n for n in (nodes or []) if n]
        if not nodes:
            return []
        marks = ",".join("?" for _ in nodes)
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM node_score_snapshots WHERE node IN (%s) AND ts>=?"
                " ORDER BY ts ASC LIMIT ?" % marks,
                nodes + [int(since), int(limit)],
            )
            return [dict(r) for r in cur.fetchall()]
