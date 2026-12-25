"""Passive traffic observation from mihomo /connections.

Read-only collector. It samples the kernel connection table (default once per
second), turns cumulative byte counters into per-second rates, and stores
per-node per-minute aggregates in agent.db (table ``passive_minute``).

It never sends probe traffic and never changes mihomo configuration.
"""

import os
import re
import threading
import time

# 默认账户前缀；实际运行时由 cloudflare.accounts 的 name 动态生成。
ACCOUNT_PREFIXES = ("cf456", "cf789")
_CF_RE_CACHE = {}


def cf_account_re(accounts=None):
    """账户前缀正则，从 cloudflare.accounts 的 name 生成（无配置时用默认）。"""
    names = tuple(str(a).strip() for a in (accounts or []) if str(a).strip())
    if not names:
        names = ACCOUNT_PREFIXES
    rx = _CF_RE_CACHE.get(names)
    if rx is None:
        rx = re.compile(
            r"^(%s)-(.+?)-(\d+\.\d+\.\d+\.\d+)$"
            % "|".join(re.escape(n) for n in names)
        )
        _CF_RE_CACHE[names] = rx
    return rx


CF_NODE_RE = cf_account_re()
BUILTIN_NODES = {
    "DIRECT",
    "REJECT",
    "REJECT-DROP",
    "PASS",
    "COMPATIBLE",
    "GLOBAL",
}


def parse_cf_node(node, accounts=None):
    m = cf_account_re(accounts).match(node or "")
    if not m:
        return None
    return {"account": m.group(1), "domain": m.group(2), "ip": m.group(3)}


def percentile(values, p):
    if not values:
        return 0.0
    ordered = sorted(values)
    n = len(ordered)
    if n == 1:
        return round(float(ordered[0]), 2)
    k = (n - 1) * p
    low = int(k)
    high = min(low + 1, n - 1)
    value = ordered[low] + (ordered[high] - ordered[low]) * (k - low)
    return round(float(value), 2)


def aggregate_rows(rows):
    """Aggregate passive_minute rows; p50/p90 are weighted by active_secs."""
    total = {
        "up": 0,
        "down": 0,
        "active_secs": 0,
        "idle_secs": 0,
        "stall_secs": 0,
        "new_conns": 0,
        "sessions": 0,
        "observed_minutes": 0,
        "active_minutes": 0,
        "peak_mbps": 0.0,
        "first_ts": None,
        "last_ts": None,
    }
    weight = 0.0
    w_avg = w_p50 = w_p90 = w_p10 = 0.0
    for row in rows or []:
        active_secs = int(row.get("active_secs") or 0)
        total["up"] += int(row.get("up") or 0)
        total["down"] += int(row.get("down") or 0)
        total["active_secs"] += active_secs
        total["idle_secs"] += int(row.get("idle_secs") or 0)
        total["stall_secs"] += int(row.get("stall_secs") or 0)
        total["new_conns"] += int(row.get("new_conns") or 0)
        total["sessions"] += int(row.get("sessions") or 0)
        total["observed_minutes"] += 1
        if active_secs > 0:
            total["active_minutes"] += 1
            weight += active_secs
            w_avg += float(row.get("avg_mbps") or 0) * active_secs
            w_p50 += float(row.get("p50_mbps") or 0) * active_secs
            w_p90 += float(row.get("p90_mbps") or 0) * active_secs
            w_p10 += float(row.get("p10_mbps") or 0) * active_secs
        peak = float(row.get("peak_mbps") or 0)
        if peak > total["peak_mbps"]:
            total["peak_mbps"] = peak
        ts = int(row.get("ts_minute") or 0)
        if ts:
            if total["first_ts"] is None or ts < total["first_ts"]:
                total["first_ts"] = ts
            if total["last_ts"] is None or ts > total["last_ts"]:
                total["last_ts"] = ts
    total["mbps_avg"] = round(w_avg / weight, 2) if weight > 0 else None
    total["mbps_p50"] = round(w_p50 / weight, 2) if weight > 0 else None
    total["mbps_p90"] = round(w_p90 / weight, 2) if weight > 0 else None
    total["mbps_p10"] = round(w_p10 / weight, 2) if weight > 0 else None
    total["peak_mbps"] = round(total.get("peak_mbps") or 0.0, 2)
    total["bytes_gb"] = round(
        (total["up"] + total["down"]) / 1000000000.0, 3
    )
    return total


class PassiveCollector:
    def __init__(self, db, client, provider_of, cfg_getter):
        self.db = db
        self.client = client
        self.provider_of = provider_of
        self.cfg_getter = cfg_getter
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.RLock()
        self.prev = {}
        self.acc = {}
        self.current_minute = None
        self.live = {}
        self.recent = []
        self.last_sample_ts = 0
        self.last_error = ""
        self.last_duration_ms = 0
        self.samples = 0
        self.flushes = 0

    # ---- lifecycle -----------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="passive-traffic", daemon=True
        )
        self._thread.start()

    def stop(self, flush=True):
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=3.0)
        if flush:
            try:
                self.flush_all()
            except Exception as exc:
                self.last_error = "flush: %s" % exc

    def _cfg(self):
        try:
            cfg = self.cfg_getter() or {}
        except Exception:
            cfg = {}
        if not isinstance(cfg, dict):
            cfg = {}
        return cfg

    def _interval(self, cfg, loadavg=None):
        try:
            interval = float(cfg.get("interval_sec") or 1.0)
        except (TypeError, ValueError):
            interval = 1.0
        interval = max(0.5, min(10.0, interval))
        try:
            busy_load = float(cfg.get("busy_loadavg") or 6.0)
        except (TypeError, ValueError):
            busy_load = 6.0
        if loadavg is not None and loadavg > busy_load:
            try:
                busy_interval = float(cfg.get("busy_interval_sec") or 5.0)
            except (TypeError, ValueError):
                busy_interval = 5.0
            interval = max(interval, min(30.0, busy_interval))
        return interval

    def _run(self):
        while not self._stop.is_set():
            cfg = self._cfg()
            if not cfg.get("enabled", True):
                self._stop.wait(5.0)
                continue
            loadavg = None
            try:
                loadavg = os.getloadavg()[0]
            except (AttributeError, OSError):
                pass
            interval = self._interval(cfg, loadavg)
            started = time.monotonic()
            try:
                data = self.client.get_connections() or {}
                self.ingest(data, started, time.time())
                self.last_error = ""
            except Exception as exc:
                self.last_error = str(exc)
            self.last_duration_ms = int((time.monotonic() - started) * 1000)
            elapsed = time.monotonic() - started
            self._stop.wait(max(0.2, interval - elapsed))

    # ---- sampling ------------------------------------------------------
    def ingest(self, data, mono_now, wall_now):
        cfg = self._cfg()
        try:
            min_active = float(cfg.get("min_active_mbps") or 0.5)
        except (TypeError, ValueError):
            min_active = 0.5
        try:
            stall = float(cfg.get("stall_mbps") or 0.2)
        except (TypeError, ValueError):
            stall = 0.2
        if stall > min_active:
            stall = min_active
        try:
            max_conns = int(cfg.get("max_connections") or 4000)
        except (TypeError, ValueError):
            max_conns = 4000
        exclude_hosts = {
            str(h).strip().lower()
            for h in (cfg.get("exclude_hosts") or [])
            if str(h).strip()
        }
        exclude_prefixes = tuple(
            str(p)
            for p in (
                cfg.get("exclude_node_prefixes")
                or ["__probe_", "__rep_"]
            )
            if str(p)
        )
        conns = (data or {}).get("connections") or []
        minute_ts = int(wall_now // 60 * 60)

        node_rate = {}
        node_down = {}
        node_up = {}
        node_down_mbps = {}
        node_up_mbps = {}
        node_conns = {}
        node_new = {}
        node_sessions = {}
        conn_rows = []
        seen = set()

        with self._lock:
            if self.current_minute is None:
                self.current_minute = minute_ts
            elif minute_ts > self.current_minute:
                self._flush_before_locked(minute_ts)
                self.current_minute = minute_ts

            for conn in conns[:max_conns]:
                cid = str(conn.get("id") or "")
                if not cid:
                    continue
                chains = conn.get("chains") or []
                node = str(chains[0]) if chains else ""
                meta = conn.get("metadata") or {}
                host = str(
                    meta.get("host") or meta.get("destinationIP") or ""
                )
                if (
                    not node
                    or node in BUILTIN_NODES
                    or (exclude_prefixes and node.startswith(exclude_prefixes))
                    or (host and host.lower() in exclude_hosts)
                ):
                    self.prev.pop(cid, None)
                    continue
                seen.add(cid)
                up = int(conn.get("upload") or 0)
                down = int(conn.get("download") or 0)
                prev = self.prev.get(cid)
                mbps = 0.0
                down_mbps = 0.0
                up_mbps = 0.0
                if prev is not None and prev.get("node") != node:
                    node_new[node] = node_new.get(node, 0) + 1
                    prev = None
                elif prev is None:
                    node_new[node] = node_new.get(node, 0) + 1
                if prev is not None:
                    dt = max(0.2, mono_now - float(prev.get("t") or mono_now))
                    delta_up = max(0, up - int(prev.get("up") or up))
                    delta_down = max(0, down - int(prev.get("down") or down))
                    down_mbps = delta_down * 8.0 / dt / 1000000.0
                    up_mbps = delta_up * 8.0 / dt / 1000000.0
                    mbps = down_mbps + up_mbps
                    node_rate[node] = node_rate.get(node, 0.0) + mbps
                    node_down[node] = node_down.get(node, 0.0) + delta_down
                    node_up[node] = node_up.get(node, 0.0) + delta_up
                    node_down_mbps[node] = node_down_mbps.get(node, 0.0) + down_mbps
                    node_up_mbps[node] = node_up_mbps.get(node, 0.0) + up_mbps
                    if mbps > 0.01:
                        conn_rows.append(
                            (
                                mbps,
                                host,
                                node,
                                down,
                                up,
                                str(conn.get("start") or ""),
                            )
                        )
                node_conns[node] = node_conns.get(node, 0) + 1
                node_sessions.setdefault(node, set()).add(cid)
                self.prev[cid] = {
                    "up": up,
                    "down": down,
                    "node": node,
                    "t": mono_now,
                }

            for cid in list(self.prev.keys()):
                if cid not in seen:
                    self.prev.pop(cid, None)

            total_mbps = 0.0
            live_nodes = []
            for node in node_conns:
                rate = node_rate.get(node, 0.0)
                total_mbps += rate
                active = rate >= min_active
                alive = int(node_conns.get(node, 0))
                key = (minute_ts, node)
                item = self.acc.get(key)
                if item is None:
                    item = {
                        "up": 0,
                        "down": 0,
                        "active_secs": 0,
                        "idle_secs": 0,
                        "stall_secs": 0,
                        "conns": 0,
                        "new_conns": 0,
                        "sessions": set(),
                        "rates": [],
                    }
                    self.acc[key] = item
                item["up"] += int(round(node_up.get(node, 0.0)))
                item["down"] += int(round(node_down.get(node, 0.0)))
                item["conns"] = max(item["conns"], alive)
                item["new_conns"] += int(node_new.get(node, 0))
                item["sessions"].update(node_sessions.get(node, set()))
                if active:
                    item["active_secs"] += 1
                    item["rates"].append(round(rate, 3))
                elif rate < stall:
                    item["stall_secs"] += 1
                else:
                    item["idle_secs"] += 1
                live_nodes.append(
                    {
                        "node": node,
                        "mbps": round(rate, 2),
                        "down_mbps": round(node_down_mbps.get(node, 0.0), 2),
                        "up_mbps": round(node_up_mbps.get(node, 0.0), 2),
                        "conns": alive,
                        "active": bool(active),
                    }
                )

            live_nodes.sort(key=lambda x: x["mbps"], reverse=True)
            conn_rows.sort(key=lambda x: x[0], reverse=True)
            top_connections = [
                {
                    "mbps": round(row[0], 2),
                    "host": row[1],
                    "node": row[2],
                    "download": row[3],
                    "upload": row[4],
                    "started": row[5],
                }
                for row in conn_rows[:10]
            ]
            self.live = {
                "ts": int(wall_now),
                "total_mbps": round(total_mbps, 2),
                "connections": len(conns),
                "nodes": live_nodes,
                "top_connections": top_connections,
            }
            self.recent.append(
                {
                    "ts": int(wall_now),
                    "total_mbps": round(total_mbps, 2),
                    "count": len(conns),
                }
            )
            try:
                keep = int(cfg.get("recent_seconds") or 180)
            except (TypeError, ValueError):
                keep = 180
            keep = max(30, min(600, keep))
            if len(self.recent) > keep:
                self.recent = self.recent[-keep:]
            self.samples += 1
            self.last_sample_ts = int(wall_now)

    # ---- persistence ---------------------------------------------------
    def _row_from_acc(self, key, item):
        minute_ts, node = key
        rates = item.get("rates") or []
        avg_mbps = round(sum(rates) / len(rates), 2) if rates else 0.0
        peak_mbps = round(max(rates), 2) if rates else 0.0
        p50 = percentile(rates, 0.5)
        p90 = percentile(rates, 0.9)
        p10 = percentile(rates, 0.1)
        provider = ""
        try:
            provider = str(self.provider_of(node) or "")
        except Exception:
            provider = ""
        return (
            int(minute_ts),
            node,
            provider,
            int(item.get("up") or 0),
            int(item.get("down") or 0),
            int(item.get("active_secs") or 0),
            int(item.get("idle_secs") or 0),
            int(item.get("stall_secs") or 0),
            int(item.get("conns") or 0),
            int(item.get("new_conns") or 0),
            len(item.get("sessions") or ()),
            peak_mbps,
            avg_mbps,
            p50,
            p90,
            p10,
        )

    def _flush_before_locked(self, minute_ts):
        keys = [k for k in self.acc.keys() if k[0] < minute_ts]
        if not keys:
            return 0
        rows = []
        for key in keys:
            item = self.acc.pop(key)
            rows.append(self._row_from_acc(key, item))
        if rows:
            self.db.upsert_passive_minute(rows)
            self.flushes += len(rows)
        return len(rows)

    def flush_all(self):
        with self._lock:
            keys = list(self.acc.keys())
            rows = []
            for key in keys:
                item = self.acc.pop(key)
                rows.append(self._row_from_acc(key, item))
            self.current_minute = None
            if rows:
                self.db.upsert_passive_minute(rows)
                self.flushes += len(rows)
            return len(rows)

    # ---- read helpers --------------------------------------------------
    def stats(self):
        cfg = self._cfg()
        with self._lock:
            return {
                "enabled": bool(cfg.get("enabled", True)),
                "running": bool(self._thread and self._thread.is_alive()),
                "interval_sec": self._interval(cfg),
                "samples": self.samples,
                "last_sample_ts": self.last_sample_ts,
                "last_error": self.last_error,
                "last_duration_ms": self.last_duration_ms,
                "flushes": self.flushes,
                "buffered_minutes": len({k[0] for k in self.acc}),
            }

    def snapshot(self):
        out = self.stats()
        with self._lock:
            out["live"] = dict(self.live or {})
            out["recent"] = list(self.recent)
        return out
