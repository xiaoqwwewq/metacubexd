import csv
import hashlib
import io as _io
import json
import os
import sqlite3
import threading
import time

from .db import TeeConnection
from .identity import node_fingerprint, uid_from_fingerprint
from .mihomo import provider_file_map
from .vendor import yaml

BUILTIN_POLICIES = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"}


def is_builtin(name):
    return (name or "").strip().upper() in BUILTIN_POLICIES


SENSITIVE_NODE_KEYS = {
    "password",
    "uuid",
    "auth",
    "auth-str",
    "auth_str",
    "obfs-password",
    "private-key",
    "pre-shared-key",
    "psk",
    "short-id",
    "token",
    "secret",
}


SCHEMA = """
CREATE TABLE IF NOT EXISTS ns_identities (
  uid TEXT PRIMARY KEY,
  provider TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  config_fp TEXT NOT NULL,
  node_info TEXT NOT NULL DEFAULT '{}',
  first_seen INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ns_identities_provider ON ns_identities(provider);

CREATE TABLE IF NOT EXISTS ns_samples (
  uid TEXT NOT NULL,
  ts INTEGER NOT NULL,
  delay INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT '',
  color TEXT NOT NULL DEFAULT 'R',
  PRIMARY KEY (uid, ts, source, delay)
);
CREATE INDEX IF NOT EXISTS idx_ns_samples_uid_ts ON ns_samples(uid, ts);
CREATE INDEX IF NOT EXISTS idx_ns_samples_ts ON ns_samples(ts);

CREATE TABLE IF NOT EXISTS ns_scoring_versions (
  hash TEXT PRIMARY KEY,
  created_at INTEGER NOT NULL,
  meta TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ns_snapshots (
  uid TEXT NOT NULL,
  ts INTEGER NOT NULL,
  score REAL,
  base_score REAL,
  latency_score REAL,
  stability_score REAL,
  success_score REAL,
  samples INTEGER,
  recent_pass INTEGER,
  color TEXT DEFAULT '',
  color_adj REAL,
  color_quality REAL,
  only_fallback INTEGER DEFAULT 0,
  score_plan TEXT DEFAULT '',
  median_ms REAL,
  cv REAL,
  success_pct REAL,
  scoring_hash TEXT DEFAULT '',
  PRIMARY KEY (uid, ts)
);
CREATE INDEX IF NOT EXISTS idx_ns_snapshots_uid_ts ON ns_snapshots(uid, ts);
CREATE INDEX IF NOT EXISTS idx_ns_snapshots_ts ON ns_snapshots(ts);

CREATE TABLE IF NOT EXISTS ns_hourly (
  uid TEXT NOT NULL,
  hour INTEGER NOT NULL,
  count INTEGER DEFAULT 0,
  ok_count INTEGER DEFAULT 0,
  green INTEGER DEFAULT 0,
  yellow INTEGER DEFAULT 0,
  red INTEGER DEFAULT 0,
  avg_delay REAL,
  min_delay REAL,
  max_delay REAL,
  avg_score REAL,
  min_score REAL,
  max_score REAL,
  avg_latency_score REAL,
  avg_stability_score REAL,
  avg_success_score REAL,
  PRIMARY KEY (uid, hour)
);
CREATE INDEX IF NOT EXISTS idx_ns_hourly_hour ON ns_hourly(hour);

CREATE TABLE IF NOT EXISTS ns_meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
"""


def _sanitize_node(node):
    if not isinstance(node, dict):
        return {}
    out = {}
    for key, value in node.items():
        low = str(key).lower()
        if low in SENSITIVE_NODE_KEYS or "password" in low or "private" in low:
            continue
        if low in ("name", "type", "server", "port", "network", "tls", "sni", "servername", "udp", "flow", "cipher", "alpn", "skip-cert-verify", "client-fingerprint"):
            out[key] = value
        elif low in ("ws-opts", "grpc-opts", "h2-opts", "http-opts", "reality-opts"):
            if isinstance(value, dict):
                sub = {}
                for sk, sv in value.items():
                    sl = str(sk).lower()
                    if sl in ("path", "host", "headers", "mode", "service-name", "authority"):
                        if sl == "headers" and isinstance(sv, dict):
                            sub[sk] = {
                                hk: hv
                                for hk, hv in sv.items()
                                if "auth" not in str(hk).lower()
                            }
                        else:
                            sub[sk] = sv
                out[key] = sub
    return out


def _node_fingerprint(provider, node):
    """Kept as the module-level name; real work lives in agent.identity."""
    return node_fingerprint(provider, node)


def _fmt_ts(ts):
    if not ts:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ts)))
    except Exception:
        return str(ts)


class NodeStats:
    def __init__(self, engine):
        self.engine = engine
        self.lock = threading.RLock()
        self._provider_cache = {}
        self._provider_cache_key = None
        self._universe = {}
        self._node_to_uid = {}
        self._last_maintain = 0
        self._overview_cache = None
        self._conn = None
        self._db_path_used = None
        self._ensure_db()

    # ---------------- config / db ----------------
    def cfg(self):
        return self.engine.cfg.data.get("node_stats") or {}

    @staticmethod
    def _ns_table(name):
        if name.startswith("ns_"):
            return name
        return "ns_" + name

    def agent_db_path(self):
        path = getattr(self.engine, "db_path", "") or ""
        if not path:
            path = os.path.join(self.engine.data_dir, "agent.db")
        return os.path.abspath(path)

    def shared(self):
        """True when node stats live inside the scheduler database."""
        return self.db_path() == self.agent_db_path()

    def enabled(self):
        return bool(self.cfg().get("enabled", True))

    def db_path(self):
        path = (self.cfg().get("path") or "").strip()
        if not path:
            # One database: node stats live in the scheduler DB (ns_* tables).
            path = self.agent_db_path()
        return os.path.abspath(path)

    def _ensure_db(self):
        path = self.db_path()
        if self._conn is not None and self._db_path_used == path:
            return
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats__ensure_db", exc)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        conn.commit()
        self._migrate_legacy(conn, path)
        self._conn = TeeConnection(conn)
        self._db_path_used = path

    def _migrate_legacy(self, conn, path):
        """One-time import of the old node_stats.db into the shared database."""
        legacy = os.path.join(self.engine.data_dir, "node_stats.db")
        legacy = os.path.abspath(legacy)
        if legacy == path or not os.path.exists(legacy):
            return 0
        try:
            have = conn.execute(
                "SELECT COUNT(*) AS n FROM ns_identities"
            ).fetchone()["n"]
        except Exception as exc:
            self.engine._record_subsystem_error("nodestats_migrate", exc)
            return 0
        if int(have or 0) > 0:
            return 0
        pairs = (
            ("identities", "ns_identities"),
            ("samples", "ns_samples"),
            ("snapshots", "ns_snapshots"),
            ("hourly", "ns_hourly"),
            ("scoring_versions", "ns_scoring_versions"),
            ("meta", "ns_meta"),
        )
        total = 0
        try:
            conn.execute("ATTACH DATABASE ? AS legacy", (legacy,))
            for old, new in pairs:
                try:
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO %s SELECT * FROM legacy.%s"
                        % (new, old)
                    )
                    total += cur.rowcount or 0
                except Exception as exc:
                    self.engine._record_subsystem_error("nodestats_migrate", exc)
            conn.commit()
            conn.execute("DETACH DATABASE legacy")
        except Exception as exc:
            self.engine._record_subsystem_error("nodestats_migrate", exc)
        if total:
            try:
                os.rename(
                    legacy,
                    legacy + ".migrated-" + time.strftime("%Y%m%d-%H%M%S"),
                )
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats_migrate", exc)
        return total

    def info(self):
        self._ensure_db()
        path = self.db_path()
        size_mb = 0.0
        try:
            size_mb = round(os.path.getsize(path) / 1048576.0, 2)
        except Exception as exc:
            self.engine._record_subsystem_error("nodestats_info", exc)
        cfg = self.cfg()
        counts = {"identities": 0, "samples": 0, "snapshots": 0, "hourly": 0}
        try:
            for table in counts:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM %s" % self._ns_table(table)
                ).fetchone()
                counts[table] = int(row["n"] or 0)
        except Exception as exc:
            self.engine._record_subsystem_error("nodestats_info", exc)
        return {
            "enabled": self.enabled(),
            "path": path,
            "size_mb": size_mb,
            "max_mb": int(cfg.get("max_mb") or 200),
            "raw_days": int(cfg.get("raw_days") or 7),
            "snapshot_days": int(cfg.get("snapshot_days") or 30),
            "hourly_days": int(cfg.get("hourly_days") or 365),
            "counts": counts,
        }

    # ---------------- node config / universe ----------------
    def _load_provider_nodes(self):
        cfg = self.engine.cfg.data
        config_path = (cfg.get("mihomo") or {}).get("config_path") or "/cus/mihomo/config.yaml"
        provider_dir = cfg.get("provider_dir") or "/cus/mihomo/proxy_providers"
        files = provider_file_map(config_path)
        key_parts = [config_path]

        def _file_sig(path):
            try:
                with open(path, "rb") as fh:
                    return hashlib.md5(fh.read()).hexdigest()
            except Exception:
                return ""

        key_parts.append(_file_sig(config_path))
        for pname in sorted(files):
            path = files[pname].get("path") or os.path.join(
                provider_dir, pname + ".yaml"
            )
            key_parts.append((pname, path, _file_sig(path)))
        key = tuple(key_parts)
        if key == self._provider_cache_key:
            return self._provider_cache
        mapping = {}
        # manual proxies from config.yaml
        try:
            with open(config_path, "r", encoding="utf-8", errors="replace") as f:
                conf = yaml.safe_load(f) or {}
            if isinstance(conf, dict):
                for node in conf.get("proxies") or []:
                    if isinstance(node, dict) and node.get("name"):
                        mapping[str(node["name"])] = {
                            "provider": "",
                            "node": node,
                        }
        except Exception as exc:
            self.engine._record_subsystem_error("nodestats__load_provider_nodes", exc)
        # provider files
        for pname, meta in files.items():
            path = meta.get("path") or os.path.join(provider_dir, pname + ".yaml")
            prefix = meta.get("prefix") or ""
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    raw = yaml.safe_load(f) or {}
            except Exception:
                continue
            if isinstance(raw, dict):
                nodes = raw.get("proxies") or []
            elif isinstance(raw, list):
                nodes = raw
            else:
                nodes = []
            for node in nodes:
                if not isinstance(node, dict) or not node.get("name"):
                    continue
                api_name = prefix + str(node.get("name"))
                mapping[api_name] = {"provider": pname, "node": node}
                mapping.setdefault(str(node.get("name")), {"provider": pname, "node": node})
        # fallback current providers (API only, no full credentials)
        for pname, provider in (self.engine.providers or {}).items():
            if provider.get("vehicleType") == "Compatible":
                continue
            for item in provider.get("proxies") or []:
                name = item.get("name")
                if name and name not in mapping:
                    mapping[name] = {
                        "provider": pname,
                        "node": {"name": name, "type": item.get("type", "")},
                    }
        self._provider_cache = mapping
        self._provider_cache_key = key
        return mapping

    def _enabled_groups(self):
        out = []
        try:
            for name, group in self.engine.groups().items():
                if name == "GLOBAL":
                    continue
                if self.engine.group_enabled(name):
                    out.append(name)
        except Exception:
            return []
        return out

    def _collect_group_leaves(self, gname, proxies, groups, seen, depth=0):
        if depth > 6 or gname in seen:
            return []
        seen = seen | {gname}
        group = proxies.get(gname) or {}
        if not group.get("all"):
            return [] if gname in groups else [gname]
        out = []
        for member in group.get("all") or []:
            if not member or is_builtin(member):
                continue
            if member in groups:
                out.extend(
                    self._collect_group_leaves(
                        member, proxies, groups, seen, depth + 1
                    )
                )
            else:
                out.append(member)
        return out

    def current_universe(self):
        proxies = self.engine.proxies or {}
        groups = self.engine.groups()
        if not proxies or not groups:
            return {}
        provider_map = {}
        try:
            provider_map = self.engine._node_provider_map()
        except Exception:
            provider_map = {}
        file_map = self._load_provider_nodes()
        enabled_groups = self._enabled_groups()
        node_groups = {}
        for gname in enabled_groups:
            for leaf in self._collect_group_leaves(gname, proxies, groups, set()):
                if not leaf or is_builtin(leaf) or leaf in groups:
                    continue
                node_groups.setdefault(leaf, [])
                if gname not in node_groups[leaf]:
                    node_groups[leaf].append(gname)
        universe = {}
        for name, glist in node_groups.items():
            info = file_map.get(name) or {}
            node = info.get("node") or {}
            provider = info.get("provider") or provider_map.get(name, "")
            if not node:
                proxy = proxies.get(name) or {}
                node = {"name": name, "type": proxy.get("type", "")}
            fp = _node_fingerprint(provider, node)
            uid = uid_from_fingerprint(provider, fp)
            universe[uid] = {
                "uid": uid,
                "provider": provider,
                "name": name,
                "config_fp": fp,
                "node_info": _sanitize_node(node),
                "groups": sorted(glist),
            }
        return universe

    def _current_nodes(self, enabled_only=True):
        proxies = self.engine.proxies or {}
        out = set()
        try:
            for gname, group in (proxies or {}).items():
                if not group.get("all"):
                    continue
                if gname != "GLOBAL" and enabled_only and not self.engine.group_enabled(gname):
                    continue
                now = group.get("now")
                if now and not is_builtin(now):
                    out.add(now)
        except Exception as exc:
            self.engine._record_subsystem_error("nodestats__current_nodes", exc)
        return out

    def reconcile(self):
        self._invalidate_overview()
        if not self.enabled():
            return {}
        self._ensure_db()
        with self.lock:
            universe = self.current_universe()
            if not self.engine.proxies:
                return universe
            now = int(time.time())
            current_uids = set(universe.keys())
            try:
                existing = {
                    row["uid"]: dict(row)
                    for row in self._conn.execute("SELECT * FROM ns_identities")
                }
            except Exception:
                existing = {}
            for uid, item in universe.items():
                info_json = json.dumps(item["node_info"], ensure_ascii=False)
                if uid in existing:
                    old = existing[uid]
                    changed = (
                        old.get("name") != item["name"]
                        or old.get("node_info") != info_json
                    )
                    self._conn.execute(
                        "UPDATE ns_identities SET provider=?, name=?, node_info=?, last_seen=?, updated_at=CASE WHEN ? THEN ? ELSE updated_at END WHERE uid=?",
                        (
                            item["provider"],
                            item["name"],
                            info_json,
                            now,
                            now if changed else 0,
                            now,
                            uid,
                        ),
                    )
                else:
                    self._conn.execute(
                        "INSERT INTO ns_identities(uid,provider,name,config_fp,node_info,first_seen,last_seen,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        (
                            uid,
                            item["provider"],
                            item["name"],
                            item["config_fp"],
                            info_json,
                            now,
                            now,
                            now,
                        ),
                    )
            stale = [uid for uid in existing if uid not in current_uids]
            for uid in stale:
                self._delete_uid(uid)
            self._conn.commit()
            self._universe = universe
            self._node_to_uid = {
                item["name"]: uid for uid, item in universe.items()
            }
            return universe

    def _delete_uid(self, uid):
        for table in ("samples", "snapshots", "hourly", "identities"):
            try:
                self._conn.execute(
                    "DELETE FROM %s WHERE uid=?" % self._ns_table(table),
                    (uid,),
                )
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats__delete_uid", exc)

    # ---------------- recording ----------------
    def _color_for(self, delay, ok):
        try:
            color_cfg = (self.engine.cfg.data.get("scoring") or {}).get("color") or {}
            green = float(color_cfg.get("green_max_ms") or 500)
            yellow = float(color_cfg.get("yellow_max_ms") or 1000)
        except Exception:
            green, yellow = 500.0, 1000.0
        try:
            delay_val = int(delay or 0)
        except Exception:
            delay_val = 0
        if not ok or delay_val <= 0:
            return "R"
        if delay_val <= green:
            return "G"
        if delay_val <= yellow:
            return "Y"
        return "R"

    # ---- rolling database helpers (双库滚动) ---------------------------
    @staticmethod
    def _copy_ns_table(conn, table, where="", params=()):
        try:
            cols = [
                r[1]
                for r in conn.execute(
                    'PRAGMA main.table_info("%s")' % table
                ).fetchall()
            ]
        except Exception:
            return 0
        if not cols:
            return 0
        collist = ",".join('"%s"' % c for c in cols)
        try:
            cur = conn.execute(
                'INSERT OR IGNORE INTO main."%s" (%s) SELECT %s FROM old."%s" %s'
                % (table, collist, collist, table, where),
                params,
            )
            return cur.rowcount or 0
        except Exception:
            return 0

    def roll_prepare(self, next_path, warm_since):
        """在 next 库里建 ns_* 表并拷入身份/汇总 + 最近窗口样本与快照。"""
        with self.lock:
            conn = sqlite3.connect(next_path, check_same_thread=False, timeout=30)
            try:
                conn.row_factory = sqlite3.Row
                conn.executescript(SCHEMA)
                conn.commit()
                src = self.db_path()
                if os.path.abspath(src) == os.path.abspath(next_path):
                    return
                conn.execute("ATTACH DATABASE ? AS old", (src,))
                for table in (
                    "ns_identities",
                    "ns_scoring_versions",
                    "ns_meta",
                    "ns_hourly",
                ):
                    self._copy_ns_table(conn, table)
                for table in ("ns_samples", "ns_snapshots"):
                    self._copy_ns_table(
                        conn, table, 'WHERE "ts" >= ?', (int(warm_since),)
                    )
                conn.commit()
                conn.execute("DETACH DATABASE old")
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def roll_attach_mirror(self, next_path):
        with self.lock:
            if not isinstance(self._conn, TeeConnection):
                return False
            if self._conn.has_mirror():
                return False
            m = sqlite3.connect(next_path, check_same_thread=False, timeout=30)
            m.row_factory = sqlite3.Row
            m.execute("PRAGMA journal_mode=WAL")
            m.execute("PRAGMA synchronous=NORMAL")
            self._conn.set_mirror(m)
            return True

    def roll_detach_mirror(self):
        with self.lock:
            conn = self._conn
            if isinstance(conn, TeeConnection):
                m = conn.clear_mirror()
                if m is not None:
                    try:
                        m.close()
                    except Exception:
                        pass

    def roll_suspend(self):
        """切库前：提交并关闭镜像与主连接（由调用方持锁保证没有并发写）。"""
        with self.lock:
            conn = self._conn
            if conn is None:
                return
            try:
                conn.commit()
            except Exception:
                pass
            m = None
            if isinstance(conn, TeeConnection):
                m = conn.clear_mirror()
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
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            self._conn = None
            self._db_path_used = None

    def roll_reopen(self):
        with self.lock:
            self._conn = None
            self._db_path_used = None
            self._ensure_db()

    def record_samples(self, filled):
        self._invalidate_overview()
        if not self.enabled():
            return 0
        self._ensure_db()
        with self.lock:
            if not self._node_to_uid:
                self.reconcile()
            if not self._node_to_uid:
                return 0
            existing = {}
            try:
                for row in self._conn.execute(
                    "SELECT uid, first_seen FROM ns_identities"
                ):
                    existing[row["uid"]] = int(row["first_seen"] or 0)
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats_record_samples", exc)
            inserted = 0
            for row in filled or []:
                try:
                    node, _fp, _provider, _url, ts, delay, ok, source = row
                except Exception:
                    continue
                uid = self._node_to_uid.get(node)
                if not uid:
                    continue
                try:
                    ts = int(ts)
                    delay = int(delay or 0)
                    ok = 1 if ok else 0
                except Exception:
                    continue
                first_seen = existing.get(uid, 0)
                if first_seen and ts < first_seen - 5:
                    continue
                color = self._color_for(delay, ok)
                try:
                    cur = self._conn.execute(
                        "INSERT OR IGNORE INTO ns_samples(uid,ts,delay,ok,source,color) VALUES(?,?,?,?,?,?)",
                        (uid, ts, delay, ok, str(source or ""), color),
                    )
                    inserted += cur.rowcount
                except Exception:
                    continue
            if inserted:
                self._conn.commit()
            return inserted

    def scoring_context(self):
        scoring = self.engine.cfg.data.get("scoring") or {}
        ctx = {
            "weights": scoring.get("weights"),
            "score_plan": scoring.get("score_plan"),
            "qualified_score": scoring.get("qualified_score"),
            "min_samples": scoring.get("min_samples"),
            "window_minutes": scoring.get("window_minutes"),
            "score_mode": scoring.get("score_mode"),
            "recent_n": scoring.get("recent_n"),
            "health_gate": scoring.get("health_gate"),
            "color": scoring.get("color"),
        }
        raw = json.dumps(ctx, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16], ctx

    def record_snapshots(self, now, rows):
        self._invalidate_overview()
        if not self.enabled() or not rows:
            return 0
        self._ensure_db()
        with self.lock:
            if not self._node_to_uid:
                self.reconcile()
            if not self._node_to_uid:
                return 0
            version_hash, ctx = self.scoring_context()
            try:
                self._conn.execute(
                    "INSERT OR IGNORE INTO ns_scoring_versions(hash,created_at,meta) VALUES(?,?,?)",
                    (version_hash, int(now), json.dumps(ctx, ensure_ascii=False)),
                )
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats_record_snapshots", exc)
            inserted = 0
            for row in rows or []:
                node = row.get("node")
                uid = self._node_to_uid.get(node)
                if not uid:
                    continue
                try:
                    cur = self._conn.execute(
                        """INSERT OR REPLACE INTO ns_snapshots(
                          uid,ts,score,base_score,latency_score,stability_score,success_score,
                          samples,recent_pass,color,color_adj,color_quality,only_fallback,
                          score_plan,median_ms,cv,success_pct,scoring_hash
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            uid,
                            int(now),
                            row.get("score"),
                            row.get("base_score"),
                            row.get("latency"),
                            row.get("stability"),
                            row.get("success"),
                            row.get("samples"),
                            1 if row.get("recent_pass") else 0,
                            row.get("color_string") or "",
                            row.get("color_adj"),
                            row.get("color_quality"),
                            1 if row.get("only_fallback") else 0,
                            row.get("score_plan") or "",
                            row.get("median_ms"),
                            row.get("cv"),
                            row.get("success_pct"),
                            version_hash,
                        ),
                    )
                    inserted += cur.rowcount
                except Exception:
                    continue
            if inserted:
                self._conn.commit()
            return inserted

    # ---------------- maintenance / cleanup ----------------
    def maintain(self, now=None, force=False):
        self._invalidate_overview()
        now = int(now or time.time())
        if not force and now - self._last_maintain < 300:
            return {}
        if not self.enabled():
            return {}
        self._ensure_db()
        self._last_maintain = now
        with self.lock:
            try:
                self._rollup_hourly(now)
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats_maintain", exc)
            try:
                return self._prune(now)
            except Exception:
                return {}

    def _rollup_hourly(self, now):
        since = now - 3 * 3600
        rows = {}
        for r in self._conn.execute(
            """SELECT uid, (ts/3600)*3600 AS hour, COUNT(*) AS count,
                      SUM(ok) AS ok_count,
                      SUM(CASE WHEN color='G' THEN 1 ELSE 0 END) AS green,
                      SUM(CASE WHEN color='Y' THEN 1 ELSE 0 END) AS yellow,
                      SUM(CASE WHEN color='R' THEN 1 ELSE 0 END) AS red,
                      AVG(CASE WHEN ok=1 AND delay>0 THEN delay END) AS avg_delay,
                      MIN(CASE WHEN ok=1 AND delay>0 THEN delay END) AS min_delay,
                      MAX(CASE WHEN ok=1 AND delay>0 THEN delay END) AS max_delay
               FROM ns_samples WHERE ts>=? GROUP BY uid, hour""",
            (since,),
        ):
            key = (r["uid"], int(r["hour"]))
            rows[key] = {
                "count": int(r["count"] or 0),
                "ok_count": int(r["ok_count"] or 0),
                "green": int(r["green"] or 0),
                "yellow": int(r["yellow"] or 0),
                "red": int(r["red"] or 0),
                "avg_delay": r["avg_delay"],
                "min_delay": r["min_delay"],
                "max_delay": r["max_delay"],
                "avg_score": None,
                "min_score": None,
                "max_score": None,
                "avg_latency_score": None,
                "avg_stability_score": None,
                "avg_success_score": None,
            }
        for r in self._conn.execute(
            """SELECT uid, (ts/3600)*3600 AS hour, AVG(score) AS avg_score,
                      MIN(score) AS min_score, MAX(score) AS max_score,
                      AVG(latency_score) AS avg_latency_score,
                      AVG(stability_score) AS avg_stability_score,
                      AVG(success_score) AS avg_success_score
               FROM ns_snapshots WHERE ts>=? GROUP BY uid, hour""",
            (since,),
        ):
            key = (r["uid"], int(r["hour"]))
            item = rows.setdefault(
                key,
                {
                    "count": 0,
                    "ok_count": 0,
                    "green": 0,
                    "yellow": 0,
                    "red": 0,
                    "avg_delay": None,
                    "min_delay": None,
                    "max_delay": None,
                },
            )
            item.update(
                {
                    "avg_score": r["avg_score"],
                    "min_score": r["min_score"],
                    "max_score": r["max_score"],
                    "avg_latency_score": r["avg_latency_score"],
                    "avg_stability_score": r["avg_stability_score"],
                    "avg_success_score": r["avg_success_score"],
                }
            )
        for (uid, hour), item in rows.items():
            self._conn.execute(
                """INSERT OR REPLACE INTO ns_hourly(
                  uid,hour,count,ok_count,green,yellow,red,avg_delay,min_delay,max_delay,
                  avg_score,min_score,max_score,avg_latency_score,avg_stability_score,avg_success_score
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    uid,
                    hour,
                    item.get("count") or 0,
                    item.get("ok_count") or 0,
                    item.get("green") or 0,
                    item.get("yellow") or 0,
                    item.get("red") or 0,
                    item.get("avg_delay"),
                    item.get("min_delay"),
                    item.get("max_delay"),
                    item.get("avg_score"),
                    item.get("min_score"),
                    item.get("max_score"),
                    item.get("avg_latency_score"),
                    item.get("avg_stability_score"),
                    item.get("avg_success_score"),
                ),
            )
        self._conn.commit()

    def _prune(self, now):
        self._invalidate_overview()
        cfg = self.cfg()
        # Shared database: the scheduler owns its size cap, we only apply
        # retention. VACUUM-ing the shared file here would block the agent.
        shared = self.shared()
        raw_days = max(1, int(cfg.get("raw_days") or 7))
        snap_days = max(1, int(cfg.get("snapshot_days") or 30))
        hourly_days = max(1, int(cfg.get("hourly_days") or 365))
        max_mb = max(10, int(cfg.get("max_mb") or 200))
        deleted = {"samples": 0, "snapshots": 0, "hourly": 0}
        cur = self._conn.execute(
            "DELETE FROM ns_samples WHERE ts < ?", (now - raw_days * 86400,)
        )
        deleted["samples"] += cur.rowcount or 0
        cur = self._conn.execute(
            "DELETE FROM ns_snapshots WHERE ts < ?", (now - snap_days * 86400,)
        )
        deleted["snapshots"] += cur.rowcount or 0
        cur = self._conn.execute(
            "DELETE FROM ns_hourly WHERE hour < ?", (now - hourly_days * 86400,)
        )
        deleted["hourly"] += cur.rowcount or 0
        self._conn.commit()
        path = self.db_path()
        max_bytes = max_mb * 1024 * 1024
        attempts = 12 if shared else 0
        while attempts < 12:
            attempts += 1
            try:
                size = os.path.getsize(path)
            except Exception:
                size = 0
            if size <= max_bytes:
                break
            trimmed = 0
            for table, col in (
                ("samples", "ts"),
                ("snapshots", "ts"),
                ("hourly", "hour"),
            ):
                try:
                    ns = self._ns_table(table)
                    total = self._conn.execute(
                        "SELECT COUNT(*) AS n FROM %s" % ns
                    ).fetchone()["n"]
                    if total < 20:
                        continue
                    limit = max(10, int(total * 0.25))
                    cur = self._conn.execute(
                        "DELETE FROM %s WHERE rowid IN (SELECT rowid FROM %s ORDER BY %s ASC LIMIT ?)"
                        % (ns, ns, col),
                        (limit,),
                    )
                    trimmed += cur.rowcount or 0
                    deleted[table] += cur.rowcount or 0
                except Exception:
                    continue
            self._conn.commit()
            if trimmed == 0:
                break
            try:
                self._conn.execute("VACUUM")
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats__prune", exc)
        deleted["size_mb"] = round(
            (os.path.getsize(path) if os.path.exists(path) else 0) / 1048576.0,
            2,
        )
        deleted["shared_db"] = shared
        return deleted

    # ---------------- queries ----------------
    def _raw_stats(self, since, until=None):
        out = {}
        sql = """SELECT uid, COUNT(*) AS n, SUM(ok) AS ok_count,
                      AVG(CASE WHEN ok=1 AND delay>0 THEN delay END) AS avg_delay,
                      AVG(CASE WHEN ok=1 AND delay>0 THEN delay*delay END) AS avg_delay2,
                      SUM(CASE WHEN color='G' THEN 1 ELSE 0 END) AS green,
                      SUM(CASE WHEN color='Y' THEN 1 ELSE 0 END) AS yellow,
                      SUM(CASE WHEN color='R' THEN 1 ELSE 0 END) AS red,
                      MAX(ts) AS last_ts
               FROM ns_samples WHERE ts>=?"""
        args = [since]
        if until is not None:
            sql += " AND ts<=?"
            args.append(int(until))
        sql += " GROUP BY uid"
        rows = self._conn.execute(sql, tuple(args))
        for r in rows:
            out[r["uid"]] = dict(r)
        return out

    def _hourly_stats(self, since_hour, until_hour=None):
        out = {}
        sql = """SELECT uid,
                      SUM(count) AS n, SUM(ok_count) AS ok_count,
                      SUM(avg_delay * ok_count) AS delay_sum,
                      SUM(green) AS green, SUM(yellow) AS yellow, SUM(red) AS red,
                      MAX(hour+3600) AS last_ts
               FROM ns_hourly WHERE hour>=?"""
        args = [since_hour]
        if until_hour is not None:
            sql += " AND hour<=?"
            args.append(int(until_hour))
        sql += " GROUP BY uid"
        rows = self._conn.execute(sql, tuple(args))
        for r in rows:
            d = dict(r)
            ok = d.get("ok_count") or 0
            d["avg_delay"] = (
                (d.get("delay_sum") or 0) / ok if ok else None
            )
            d["avg_delay2"] = None
            out[r["uid"]] = d
        return out

    def _snapshot_stats(self, since, until=None):
        out = {}
        sql = """SELECT uid, AVG(score) AS avg_score,
                      AVG(latency_score) AS avg_latency_score,
                      AVG(stability_score) AS avg_stability_score,
                      AVG(success_score) AS avg_success_score,
                      COUNT(*) AS snap_count
               FROM ns_snapshots WHERE ts>=?"""
        args = [since]
        if until is not None:
            sql += " AND ts<=?"
            args.append(int(until))
        sql += " GROUP BY uid"
        rows = self._conn.execute(sql, tuple(args))
        for r in rows:
            out[r["uid"]] = dict(r)
        return out

    def _latest_snapshots(self, asof=None):
        out = {}
        if asof is None:
            rows = self._conn.execute(
                """SELECT s.* FROM ns_snapshots s
                   JOIN (SELECT uid, MAX(ts) AS mts FROM ns_snapshots GROUP BY uid) t
                   ON s.uid=t.uid AND s.ts=t.mts"""
            )
        else:
            rows = self._conn.execute(
                """SELECT s.* FROM ns_snapshots s
                   JOIN (SELECT uid, MAX(ts) AS mts FROM ns_snapshots WHERE ts<=? GROUP BY uid) t
                   ON s.uid=t.uid AND s.ts=t.mts""",
                (int(asof),),
            )
        for r in rows:
            out[r["uid"]] = dict(r)
        return out

    def _identity_map(self):
        return {
            row["uid"]: dict(row)
            for row in self._conn.execute("SELECT * FROM ns_identities")
        }

    FILTER_FIELDS = {
        "score",
        "avg_score",
        "avg_delay",
        "success_pct",
        "stability_score",
        "latency_score",
        "success_score",
        "green_pct",
        "yellow_pct",
        "red_pct",
        "samples",
        "last_ts",
        "first_seen",
        "name",
        "provider",
    }

    def _match_filters(self, row, filters, logic="and"):
        results = []
        for cond in filters or []:
            if not isinstance(cond, dict):
                continue
            field = str(cond.get("field") or "").strip()
            if field not in self.FILTER_FIELDS:
                continue
            op = str(cond.get("op") or "gte").strip()
            raw = cond.get("value")
            value2 = cond.get("value2")
            if field in ("name", "provider"):
                text = str(row.get(field) or "").lower()
                target = str(raw if raw is not None else "").lower()
                if op in ("eq", "="):
                    ok = text == target
                elif op in ("neq", "!="):
                    ok = text != target
                else:
                    ok = target in text
                results.append(ok)
                continue
            current = row.get(field)
            if current is None:
                results.append(False)
                continue
            if raw is None or str(raw).strip() == "":
                continue
            try:
                cur = float(current)
                a = float(raw)
            except Exception:
                results.append(False)
                continue
            if op == "between":
                if value2 is None or str(value2).strip() == "":
                    continue
                try:
                    b = float(value2)
                except Exception:
                    results.append(False)
                    continue
                low, high = (a, b) if a <= b else (b, a)
                ok = low <= cur <= high
            elif op in ("gte", ">="):
                ok = cur >= a
            elif op in ("gt", ">"):
                ok = cur > a
            elif op in ("lte", "<="):
                ok = cur <= a
            elif op in ("lt", "<"):
                ok = cur < a
            elif op in ("eq", "="):
                ok = cur == a
            elif op in ("neq", "!="):
                ok = cur != a
            else:
                ok = cur >= a
            results.append(ok)
        if not results:
            return True
        return any(results) if str(logic or "and").lower() == "or" else all(results)

    def overview(
        self,
        provider="",
        group="",
        range_sec=86400,
        sort="score",
        q="",
        limit=500,
        filters=None,
        logic="and",
        start_ts=None,
        end_ts=None,
        point_ts=None,
        point_window_sec=10,
    ):
        """15 秒缓存，按入参做 key；写入时由 _invalidate_overview 清空。"""
        key = (
            provider,
            group,
            range_sec,
            sort,
            q,
            limit,
            logic,
            start_ts,
            end_ts,
            point_ts,
            point_window_sec,
            json.dumps(filters, sort_keys=True) if filters else "",
        )
        cached = self._overview_cache
        if cached and cached[0] == key and time.time() - cached[1] < 15:
            return cached[2]
        data = self._overview_uncached(
            provider=provider,
            group=group,
            range_sec=range_sec,
            sort=sort,
            q=q,
            limit=limit,
            filters=filters,
            logic=logic,
            start_ts=start_ts,
            end_ts=end_ts,
            point_ts=point_ts,
            point_window_sec=point_window_sec,
        )
        self._overview_cache = (key, time.time(), data)
        return data

    def _invalidate_overview(self):
        self._overview_cache = None

    def _overview_uncached(
        self,
        provider="",
        group="",
        range_sec=86400,
        sort="score",
        q="",
        limit=500,
        filters=None,
        logic="and",
        start_ts=None,
        end_ts=None,
        point_ts=None,
        point_window_sec=10,
    ):
        if not self.enabled():
            return {
                "enabled": False,
                "info": self.info(),
                "ranking": [],
                "nav": [],
                "providers": [],
                "groups": [],
            }
        self._ensure_db()
        with self.lock:
            universe = self.reconcile()
            universe = universe or self._universe
            identities = self._identity_map()
            now = int(time.time())
            range_sec = int(range_sec or 0)
            raw_days = int(self.cfg().get("raw_days") or 7)
            snap_days = int(self.cfg().get("snapshot_days") or 30)
            time_mode = "preset"
            query_until = None
            if point_ts is not None and str(point_ts) != "":
                point_val = int(point_ts)
                win_sec = max(1, int(point_window_sec or 10)) * 60
                win_start = point_val - win_sec
                win_end = point_val + win_sec
                time_mode = "point"
                query_until = win_end
            elif start_ts is not None and end_ts is not None and str(start_ts) != "" and str(end_ts) != "":
                win_start = int(start_ts)
                win_end = int(end_ts)
                if win_end < win_start:
                    win_start, win_end = win_end, win_start
                time_mode = "range"
                query_until = win_end
            else:
                win_end = now
                win_start = 0 if range_sec <= 0 else now - range_sec
            use_hourly = (
                win_start == 0
                or (win_end - win_start) > raw_days * 86400
            )
            latest = self._latest_snapshots(query_until)
            if use_hourly:
                since_ts = (max(0, win_start) // 3600) * 3600
                until_hour = (
                    (query_until // 3600) * 3600
                    if query_until is not None
                    else None
                )
                stats = self._hourly_stats(since_ts, until_hour)
                snap_since = (
                    max(win_start, win_end - snap_days * 86400)
                    if time_mode == "preset"
                    else win_start
                )
                snap_stats = self._snapshot_stats(snap_since, query_until)
            else:
                stats = self._raw_stats(win_start, query_until)
                snap_stats = self._snapshot_stats(win_start, query_until)
            current_nodes = self._current_nodes()
            # enabled groups list
            enabled_groups = self._enabled_groups()
            group_items = []
            try:
                for gname in enabled_groups:
                    leaves = self._collect_group_leaves(
                        gname, self.engine.proxies or {}, self.engine.groups(), set()
                    )
                    group_items.append({"name": gname, "node_count": len(set(leaves))})
            except Exception as exc:
                self.engine._record_subsystem_error("nodestats_overview", exc)
            provider_counts = {}
            for uid, item in universe.items():
                if provider and item["provider"] != provider:
                    continue
                if group and group not in (item.get("groups") or []):
                    continue
                provider_counts[item["provider"] or "手动/其它"] = (
                    provider_counts.get(item["provider"] or "手动/其它", 0) + 1
                )
            ql = (q or "").strip().lower()
            rows = []
            for uid, item in universe.items():
                if provider and item["provider"] != provider:
                    continue
                if group and group not in (item.get("groups") or []):
                    continue
                if ql and ql not in item["name"].lower():
                    continue
                ident = identities.get(uid) or {}
                st = stats.get(uid) or {}
                ss = snap_stats.get(uid) or {}
                last = latest.get(uid) or {}
                n = int(st.get("n") or 0)
                ok_count = int(st.get("ok_count") or 0)
                green = int(st.get("green") or 0)
                yellow = int(st.get("yellow") or 0)
                red = int(st.get("red") or 0)
                success_pct = round(100.0 * ok_count / n, 1) if n else None
                green_pct = round(100.0 * green / n, 1) if n else None
                yellow_pct = round(100.0 * yellow / n, 1) if n else None
                red_pct = round(100.0 * red / n, 1) if n else None
                avg_delay = st.get("avg_delay")
                if avg_delay is not None:
                    avg_delay = round(float(avg_delay), 1)
                score = last.get("score")
                avg_score = ss.get("avg_score")
                if avg_score is None and last:
                    avg_score = score
                rows.append(
                    {
                        "uid": uid,
                        "name": ident.get("name") or item["name"],
                        "provider": ident.get("provider", item["provider"]),
                        "groups": item.get("groups") or [],
                        "current": item["name"] in current_nodes,
                        "score": score,
                        "avg_score": round(float(avg_score), 1)
                        if avg_score is not None
                        else None,
                        "avg_delay": avg_delay,
                        "success_pct": success_pct,
                        "green_pct": green_pct,
                        "yellow_pct": yellow_pct,
                        "red_pct": red_pct,
                        "latency_score": last.get("latency_score")
                        if last
                        else ss.get("avg_latency_score"),
                        "stability_score": last.get("stability_score")
                        if last
                        else ss.get("avg_stability_score"),
                        "success_score": last.get("success_score")
                        if last
                        else ss.get("avg_success_score"),
                        "samples": n,
                        "first_seen": ident.get("first_seen"),
                        "last_ts": st.get("last_ts") or last.get("ts") or ident.get("last_seen"),
                        "recent_pass": bool(last.get("recent_pass")) if last else None,
                        "color": last.get("color") or "",
                        "color_adj": last.get("color_adj"),
                        "color_quality": last.get("color_quality"),
                        "only_fallback": bool(last.get("only_fallback"))
                        if last
                        else None,
                        "score_plan": last.get("score_plan") or "",
                        "scoring_hash": last.get("scoring_hash") or "",
                        "median_ms": last.get("median_ms"),
                        "cv": last.get("cv"),
                        "success_pct_last": last.get("success_pct"),
                        "config_fp": ident.get("config_fp") or item.get("config_fp") or "",
                        "node_info": json.loads(ident.get("node_info") or "{}"),
                    }
                )
            if filters:
                rows = [
                    row
                    for row in rows
                    if self._match_filters(row, filters, logic)
                ]
            if sort == "delay":
                rows.sort(
                    key=lambda r: (
                        r["avg_delay"] is None,
                        r["avg_delay"] if r["avg_delay"] is not None else 9e9,
                    )
                )
            elif sort == "success":
                rows.sort(
                    key=lambda r: (
                        r["success_pct"] is None,
                        -(r["success_pct"] or 0),
                    )
                )
            elif sort == "avg_score":
                rows.sort(
                    key=lambda r: (
                        r["avg_score"] is None,
                        -(r["avg_score"] or 0),
                    )
                )
            elif sort == "stability":
                rows.sort(
                    key=lambda r: (
                        r["stability_score"] is None,
                        -(float(r["stability_score"] or 0)),
                    )
                )
            elif sort == "green":
                rows.sort(
                    key=lambda r: (
                        r["green_pct"] is None,
                        -(r["green_pct"] or 0),
                    )
                )
            else:
                rows.sort(
                    key=lambda r: (
                        r["score"] is None,
                        -(float(r["score"] or 0)),
                        r["avg_score"] is None,
                        -(float(r["avg_score"] or 0)),
                        -(r["success_pct"] or 0),
                    )
                )
            for idx, row in enumerate(rows):
                row["rank"] = idx + 1
            # nav from filtered/query rows (so filters also narrow the left directory)
            nav_rows = [
                {
                    "uid": row["uid"],
                    "name": row["name"],
                    "provider": row["provider"],
                    "groups": row.get("groups") or [],
                    "score": row["score"],
                    "current": row.get("current"),
                }
                for row in rows
            ]
            nav_by_provider = {}
            for item in nav_rows:
                p = item["provider"] or "手动/其它"
                nav_by_provider.setdefault(p, []).append(item)
            nav = []
            for p in sorted(nav_by_provider):
                nodes = nav_by_provider[p]
                nodes.sort(key=lambda x: (x["score"] is None, -(float(x["score"] or 0)), x["name"]))
                nav.append({"provider": p, "nodes": nodes})
            return {
                "enabled": True,
                "ts": now,
                "range_sec": range_sec,
                "mode": "hourly" if use_hourly else "raw",
                "window": {
                    "start_ts": win_start,
                    "end_ts": win_end,
                    "time_mode": time_mode,
                    "asof": query_until if query_until is not None else now,
                },
                "info": self.info(),
                "providers": [
                    {"name": k, "node_count": v}
                    for k, v in sorted(provider_counts.items())
                ],
                "groups": group_items,
                "nav": nav,
                "ranking": rows[: max(1, int(limit or 500))],
                "total": len(rows),
            }

    def _export_series(self, uid, start, end, use_hourly):
        if use_hourly:
            since_hour = (max(0, int(start)) // 3600) * 3600
            until_hour = (int(end) // 3600) * 3600
            rows = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT * FROM ns_hourly WHERE uid=? AND hour>=? AND hour<=? ORDER BY hour ASC",
                    (uid, since_hour, until_hour),
                )
            ]
            return {"mode": "hourly", "hourly": rows}
        samples = [
            dict(r)
            for r in self._conn.execute(
                "SELECT ts,delay,ok,source,color FROM ns_samples WHERE uid=? AND ts>=? AND ts<=? ORDER BY ts ASC",
                (uid, int(start), int(end)),
            )
        ]
        snapshots = [
            dict(r)
            for r in self._conn.execute(
                "SELECT ts,score,base_score,latency_score,stability_score,success_score,samples,recent_pass,color,color_adj,color_quality,only_fallback,score_plan,median_ms,cv,success_pct,scoring_hash FROM ns_snapshots WHERE uid=? AND ts>=? AND ts<=? ORDER BY ts ASC",
                (uid, int(start), int(end)),
            )
        ]
        return {"mode": "raw", "samples": samples, "snapshots": snapshots}

    def export(self, payload):
        if not self.enabled():
            return None, None, None
        payload = payload or {}
        fields = payload.get("fields") or ["name", "score"]
        if isinstance(fields, str):
            fields = [x.strip() for x in fields.split(",") if x.strip()]
        if "all" in fields:
            fields = ["name", "info", "latency", "score", "color", "timeline"]
        filters = payload.get("filters") or []
        logic = payload.get("logic") or "and"
        fmt = str(payload.get("format") or "csv").lower()
        view = self.overview(
            provider=payload.get("provider") or "",
            group=payload.get("group") or "",
            range_sec=int(payload.get("range") or 0),
            sort=payload.get("sort") or "score",
            q=payload.get("q") or "",
            limit=100000,
            filters=filters,
            logic=logic,
            start_ts=payload.get("start_ts"),
            end_ts=payload.get("end_ts"),
            point_ts=payload.get("point_ts"),
            point_window_sec=payload.get("point_window_sec") or 10,
        )
        rows = view.get("ranking") or []
        window = view.get("window") or {}
        start = int(window.get("start_ts") or 0)
        end = int(window.get("end_ts") or int(time.time()))
        use_hourly = view.get("mode") == "hourly"
        need_timeline = "timeline" in fields
        timelines = {}
        if need_timeline:
            for row in rows:
                timelines[row["uid"]] = self._export_series(
                    row["uid"], start, end, use_hourly
                )

        def build_node(row):
            uid = row["uid"]
            item = {"uid": uid}
            if "name" in fields:
                item["name"] = row.get("name")
            if "info" in fields:
                info = row.get("node_info") or {}
                item["provider"] = row.get("provider")
                item["groups"] = row.get("groups") or []
                item["config_fp"] = row.get("config_fp")
                item["first_seen"] = row.get("first_seen")
                item["last_ts"] = row.get("last_ts")
                item["node_info"] = info
            if "latency" in fields:
                item["samples"] = row.get("samples")
                item["avg_delay"] = row.get("avg_delay")
                item["success_pct"] = row.get("success_pct")
            if "score" in fields:
                item["score"] = row.get("score")
                item["avg_score"] = row.get("avg_score")
                item["latency_score"] = row.get("latency_score")
                item["stability_score"] = row.get("stability_score")
                item["success_score"] = row.get("success_score")
                item["score_plan"] = row.get("score_plan")
                item["recent_pass"] = row.get("recent_pass")
                item["color"] = row.get("color")
                item["scoring_hash"] = row.get("scoring_hash")
            if "color" in fields:
                item["green_pct"] = row.get("green_pct")
                item["yellow_pct"] = row.get("yellow_pct")
                item["red_pct"] = row.get("red_pct")
            if need_timeline:
                item["timeline"] = timelines.get(uid)
            return item

        if fmt == "json":
            out = {
                "exported_at": int(time.time()),
                "window": window,
                "filters": filters,
                "logic": logic,
                "count": len(rows),
                "nodes": [build_node(r) for r in rows],
            }
            body = json.dumps(out, ensure_ascii=False, indent=2).encode("utf-8")
            filename = "node-stats-%s.json" % time.strftime("%Y%m%d-%H%M%S")
            return filename, "application/json; charset=utf-8", body

        columns = []
        if "name" in fields:
            columns.append(("节点名称", lambda r: r.get("name")))
        if "info" in fields:
            def info_val(r):
                info = r.get("node_info") or {}
                return " ".join(
                    "%s=%s" % (k, info.get(k))
                    for k in ("type", "server", "port", "network", "tls", "sni")
                    if info.get(k) not in (None, "")
                )
            columns.extend(
                [
                    ("提供商", lambda r: r.get("provider")),
                    ("所属启用策略组", lambda r: "、".join(r.get("groups") or [])),
                    ("配置指纹", lambda r: r.get("config_fp")),
                    ("节点参数", info_val),
                    ("首次记录", lambda r: _fmt_ts(r.get("first_seen"))),
                    ("最近记录", lambda r: _fmt_ts(r.get("last_ts"))),
                ]
            )
        if "latency" in fields:
            columns.extend(
                [
                    ("样本数", lambda r: r.get("samples")),
                    ("平均延迟(ms)", lambda r: r.get("avg_delay")),
                    ("成功率(%)", lambda r: r.get("success_pct")),
                ]
            )
        if "score" in fields:
            columns.extend(
                [
                    ("当前评分", lambda r: r.get("score")),
                    ("平均分", lambda r: r.get("avg_score")),
                    ("延迟分", lambda r: r.get("latency_score")),
                    ("稳定性分", lambda r: r.get("stability_score")),
                    ("成功率分", lambda r: r.get("success_score")),
                    ("评分方案", lambda r: r.get("score_plan")),
                    ("健康门槛", lambda r: "通过" if r.get("recent_pass") else "未达标"
                     if r.get("recent_pass") is False else ""),
                    ("最近颜色", lambda r: r.get("color")),
                ]
            )
        if "color" in fields:
            columns.extend(
                [
                    ("绿色占比(%)", lambda r: r.get("green_pct")),
                    ("黄色占比(%)", lambda r: r.get("yellow_pct")),
                    ("红色占比(%)", lambda r: r.get("red_pct")),
                ]
            )
        if need_timeline:
            columns.append(
                (
                    "时间线明细(JSON)",
                    lambda r: json.dumps(
                        timelines.get(r["uid"]) or {}, ensure_ascii=False
                    ),
                )
            )
        if not columns:
            columns.append(("节点名称", lambda r: r.get("name")))
        buf = _io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([c[0] for c in columns])
        for row in rows:
            writer.writerow([c[1](row) for c in columns])
        body = ("\ufeff" + buf.getvalue()).encode("utf-8")
        filename = "node-stats-%s.csv" % time.strftime("%Y%m%d-%H%M%S")
        return filename, "text/csv; charset=utf-8", body

    def node_detail(self, uid, range_sec=86400, start_ts=None, end_ts=None):
        if not self.enabled():
            return {"error": "节点长期统计未开启"}
        self._ensure_db()
        with self.lock:
            universe = self._universe
            if not universe:
                universe = self.reconcile()
            ident = self._conn.execute(
                "SELECT * FROM ns_identities WHERE uid=?", (uid,)
            ).fetchone()
            if not ident:
                return {"error": "节点档案不存在或已被清理"}
            ident = dict(ident)
            item = universe.get(uid) or {}
            now = int(time.time())
            range_sec = int(range_sec or 0)
            raw_days = int(self.cfg().get("raw_days") or 7)
            if (
                start_ts is not None
                and end_ts is not None
                and str(start_ts) != ""
                and str(end_ts) != ""
            ):
                q_start = max(0, int(start_ts))
                q_end = int(end_ts)
                if q_end < q_start:
                    q_start, q_end = q_end, q_start
            else:
                q_start = now - range_sec if range_sec > 0 else 0
                q_end = now + 300
            use_hourly = q_start == 0 or (q_end - q_start) > raw_days * 86400
            latest = self._conn.execute(
                "SELECT * FROM ns_snapshots WHERE uid=? AND ts<=? ORDER BY ts DESC LIMIT 1",
                (uid, q_end),
            ).fetchone()
            latest = dict(latest) if latest else {}
            if use_hourly:
                since = ((max(0, q_start)) // 3600) * 3600
                until_hour = (q_end // 3600) * 3600
                hourly_rows = [
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT * FROM ns_hourly WHERE uid=? AND hour>=? AND hour<=? ORDER BY hour ASC",
                        (uid, since, until_hour),
                    )
                ]
                samples = []
                snapshots = []
                series = {
                    "mode": "hourly",
                    "hourly": hourly_rows,
                }
                # summary from hourly
                count = sum(int(r.get("count") or 0) for r in hourly_rows)
                ok_count = sum(int(r.get("ok_count") or 0) for r in hourly_rows)
                green = sum(int(r.get("green") or 0) for r in hourly_rows)
                yellow = sum(int(r.get("yellow") or 0) for r in hourly_rows)
                red = sum(int(r.get("red") or 0) for r in hourly_rows)
                delay_sum = sum(
                    (r.get("avg_delay") or 0) * (r.get("ok_count") or 0)
                    for r in hourly_rows
                    if r.get("avg_delay") is not None
                )
                avg_delay = delay_sum / ok_count if ok_count else None
                scores = [
                    r["avg_score"]
                    for r in hourly_rows
                    if r.get("avg_score") is not None
                ]
                avg_score = sum(scores) / len(scores) if scores else None
                stability = [
                    r["avg_stability_score"]
                    for r in hourly_rows
                    if r.get("avg_stability_score") is not None
                ]
                avg_stability = (
                    sum(stability) / len(stability) if stability else None
                )
            else:
                samples = [
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT ts,delay,ok,source,color FROM ns_samples WHERE uid=? AND ts>=? AND ts<=? ORDER BY ts ASC",
                        (uid, q_start, q_end),
                    )
                ]
                snapshots = [
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT ts,score,base_score,latency_score,stability_score,success_score,samples,recent_pass,color,color_adj,color_quality,only_fallback,score_plan,median_ms,cv,success_pct,scoring_hash FROM ns_snapshots WHERE uid=? AND ts>=? AND ts<=? ORDER BY ts ASC",
                        (uid, q_start, q_end),
                    )
                ]
                count = len(samples)
                ok_count = sum(1 for r in samples if r.get("ok"))
                green = sum(1 for r in samples if r.get("color") == "G")
                yellow = sum(1 for r in samples if r.get("color") == "Y")
                red = sum(1 for r in samples if r.get("color") == "R")
                delays = [
                    float(r["delay"])
                    for r in samples
                    if r.get("ok") and (r.get("delay") or 0) > 0
                ]
                avg_delay = sum(delays) / len(delays) if delays else None
                score_vals = [
                    float(r["score"])
                    for r in snapshots
                    if r.get("score") is not None
                ]
                avg_score = (
                    sum(score_vals) / len(score_vals) if score_vals else None
                )
                stab_vals = [
                    float(r["stability_score"])
                    for r in snapshots
                    if r.get("stability_score") is not None
                ]
                avg_stability = (
                    sum(stab_vals) / len(stab_vals) if stab_vals else None
                )
                series = {"mode": "raw", "samples": samples, "snapshots": snapshots}
            recent = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT ts,delay,ok,source,color FROM ns_samples WHERE uid=? ORDER BY ts DESC LIMIT 60",
                    (uid,),
                )
            ]
            recent.reverse()
            versions = {}
            for row in self._conn.execute(
                "SELECT hash,created_at,meta FROM ns_scoring_versions ORDER BY created_at DESC LIMIT 50"
            ):
                try:
                    versions[row["hash"]] = {
                        "created_at": row["created_at"],
                        "meta": json.loads(row["meta"] or "{}"),
                    }
                except Exception:
                    versions[row["hash"]] = {
                        "created_at": row["created_at"],
                        "meta": {},
                    }
            summary = {
                "count": count,
                "ok_count": ok_count,
                "success_pct": round(100.0 * ok_count / count, 1)
                if count
                else None,
                "green": green,
                "yellow": yellow,
                "red": red,
                "green_pct": round(100.0 * green / count, 1) if count else None,
                "yellow_pct": round(100.0 * yellow / count, 1)
                if count
                else None,
                "red_pct": round(100.0 * red / count, 1) if count else None,
                "avg_delay": round(avg_delay, 1) if avg_delay is not None else None,
                "avg_score": round(avg_score, 1)
                if avg_score is not None
                else None,
                "avg_stability": round(avg_stability, 1)
                if avg_stability is not None
                else None,
            }
            groups = []
            node_name = ident.get("name")
            for gname, group in (self.engine.groups() or {}).items():
                if gname == "GLOBAL" or not self.engine.group_enabled(gname):
                    continue
                try:
                    leaves = self._collect_group_leaves(
                        gname, self.engine.proxies or {}, self.engine.groups(), set()
                    )
                    if node_name in leaves:
                        groups.append(gname)
                except Exception as exc:
                    self.engine._record_subsystem_error("nodestats_node_detail", exc)
            node_info = {}
            try:
                node_info = json.loads(ident.get("node_info") or "{}")
            except Exception:
                node_info = {}
            return {
                "enabled": True,
                "ts": now,
                "uid": uid,
                "node": {
                    "uid": uid,
                    "name": node_name,
                    "provider": ident.get("provider"),
                    "provider_name": ident.get("provider") or "手动/其它",
                    "config_fp": ident.get("config_fp"),
                    "node_info": node_info,
                    "first_seen": ident.get("first_seen"),
                    "last_seen": ident.get("last_seen"),
                    "updated_at": ident.get("updated_at"),
                    "groups": sorted(set((item.get("groups") or []) + groups)),
                    "active_groups": groups,
                },
                "latest": {
                    "ts": latest.get("ts"),
                    "score": latest.get("score"),
                    "base_score": latest.get("base_score"),
                    "latency_score": latest.get("latency_score"),
                    "stability_score": latest.get("stability_score"),
                    "success_score": latest.get("success_score"),
                    "samples": latest.get("samples"),
                    "recent_pass": bool(latest.get("recent_pass"))
                    if latest
                    else None,
                    "color": latest.get("color"),
                    "color_adj": latest.get("color_adj"),
                    "color_quality": latest.get("color_quality"),
                    "only_fallback": bool(latest.get("only_fallback"))
                    if latest
                    else None,
                    "score_plan": latest.get("score_plan"),
                    "median_ms": latest.get("median_ms"),
                    "cv": latest.get("cv"),
                    "success_pct": latest.get("success_pct"),
                    "scoring_hash": latest.get("scoring_hash"),
                }
                if latest
                else None,
                "summary": summary,
                "series": series,
                "recent": recent,
                "scoring_versions": versions,
                "range_sec": range_sec,
                "window": {
                    "start_ts": q_start,
                    "end_ts": q_end,
                },
                "info": self.info(),
            }
