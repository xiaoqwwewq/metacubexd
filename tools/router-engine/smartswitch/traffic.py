"""Traffic accounting from ``/connections`` deltas.

mihomo exposes no per-node traffic counter, so the engine samples the
connection list and accumulates per-connection deltas:

  chains[0]   -> the outbound node that actually carries the traffic
  chains[1:]  -> every proxy group the connection traverses

Rows are aggregated per minute in memory (charts) and flushed to SQLite once an
hour (``traffic_hour``), which keeps eMMC writes low.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple


class TrafficTracker:
    def __init__(self, cfg: Dict[str, Any], store: Any):
        self.cfg = cfg
        self.store = store
        self._last: Dict[str, Tuple[int, int]] = {}
        self._providers: Dict[str, str] = {}
        self._minute_ts = 0
        self._minute_nodes: Dict[str, List[int]] = {}
        self._minute_groups: Dict[str, List[int]] = {}
        self._minutes: "OrderedDict[int, Dict[str, Any]]" = OrderedDict()
        self._day_stamp = ""
        self._month_stamp = ""
        self.today_nodes: Dict[str, List[int]] = {}
        self.today_groups: Dict[str, List[int]] = {}
        self.month_totals = [0, 0]
        self.today_totals = [0, 0]
        self.group_conns: Dict[str, int] = {}
        self.unattributed = [0, 0]
        self._pending: Dict[int, Dict[Tuple[str, str, str], List[int]]] = {}
        self._last_flush = time.time()
        self._last_global: Optional[Tuple[int, int]] = None

    def set_provider_map(self, mapping: Dict[str, str]) -> None:
        self._providers = dict(mapping)

    def _rollover(self, ts: int) -> None:
        minute = ts - ts % 60
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        month = day[:7]
        if not self._day_stamp:
            self._day_stamp, self._month_stamp = day, month
        if day != self._day_stamp:
            self._day_stamp = day
            self.today_nodes, self.today_groups = {}, {}
            self.today_totals = [0, 0]
        if month != self._month_stamp:
            self._month_stamp = month
            self.month_totals = [0, 0]
        if self._minute_ts and minute != self._minute_ts:
            self._minutes[self._minute_ts] = {
                "ts": self._minute_ts,
                "nodes": {k: list(v) for k, v in self._minute_nodes.items()},
                "groups": {k: list(v) for k, v in self._minute_groups.items()},
            }
            keep = int(self.cfg.get("traffic_minute_memory_minutes", 180))
            while len(self._minutes) > keep:
                self._minutes.popitem(last=False)
            self._minute_nodes, self._minute_groups = {}, {}
            self._minute_ts = 0
        if not self._minute_ts:
            self._minute_ts = minute

    def _add(self, buckets: Dict[str, List[int]], key: str, up: int, down: int) -> None:
        entry = buckets.get(key)
        if entry is None:
            buckets[key] = [up, down]
        else:
            entry[0] += up
            entry[1] += down

    def _pending_row(self, ts: int, kind: str, provider: str, name: str, up: int, down: int) -> None:
        hour = ts - ts % 3600
        bucket = self._pending.setdefault(hour, {})
        key = (kind, provider, name)
        entry = bucket.get(key)
        if entry is None:
            bucket[key] = [up, down]
        else:
            entry[0] += up
            entry[1] += down

    def update(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        ts = int(time.time())
        self._rollover(ts)
        connections = payload.get("connections") or []
        seen: set = set()
        attributed = [0, 0]
        self.group_conns = {}
        for conn in connections:
            cid = str(conn.get("id") or "")
            if not cid:
                continue
            seen.add(cid)
            up = int(conn.get("upload") or 0)
            down = int(conn.get("download") or 0)
            prev = self._last.get(cid)
            if prev is None:
                dup, ddown = up, down
            else:
                dup, ddown = max(0, up - prev[0]), max(0, down - prev[1])
            self._last[cid] = (up, down)
            chains = conn.get("chains") or []
            for group in chains[1:]:
                self.group_conns[group] = self.group_conns.get(group, 0) + 1
            if dup == 0 and ddown == 0:
                continue
            attributed[0] += dup
            attributed[1] += ddown
            if chains:
                node = chains[0] or "DIRECT"
                provider = self._providers.get(node, "")
                self._add(self._minute_nodes, node, dup, ddown)
                self._add(self.today_nodes, node, dup, ddown)
                self.today_totals[0] += dup
                self.today_totals[1] += ddown
                self.month_totals[0] += dup
                self.month_totals[1] += ddown
                self._pending_row(ts, "node", provider, node, dup, ddown)
                for group in chains[1:]:
                    self._add(self._minute_groups, group, dup, ddown)
                    self._add(self.today_groups, group, dup, ddown)
                    self._pending_row(ts, "group", "", group, dup, ddown)
        for cid in [c for c in self._last if c not in seen]:
            del self._last[cid]

        # Global counters catch connections that opened and closed between polls;
        # report the gap instead of silently losing it.
        global_down = int(payload.get("downloadTotal") or 0)
        global_up = int(payload.get("uploadTotal") or 0)
        if self._last_global is not None:
            gap_up = max(0, global_up - self._last_global[0]) - attributed[0]
            gap_down = max(0, global_down - self._last_global[1]) - attributed[1]
            if gap_up or gap_down:
                self.unattributed[0] += max(0, gap_up)
                self.unattributed[1] += max(0, gap_down)
        self._last_global = (global_up, global_down)

        self.maybe_flush(ts)
        return {
            "connections": len(connections),
            "attributedUp": attributed[0],
            "attributedDown": attributed[1],
        }


    def maybe_flush(self, ts: Optional[int] = None) -> None:
        ts = int(ts if ts is not None else time.time())
        interval = int(self.cfg.get("traffic_flush_seconds", 3600))
        current_hour = ts - ts % 3600
        due = ts - self._last_flush >= interval
        completed = [h for h in self._pending if h < current_hour]
        if not due and not completed:
            return
        rows: List[Tuple[str, str, str, int, int]] = []
        for hour in sorted(self._pending):
            if hour == current_hour and not due:
                continue
            for (kind, provider, name), (up, down) in self._pending[hour].items():
                rows.append((kind, provider, name, up, down))
            self._flush_rows(hour, self._pending[hour])
            del self._pending[hour]
        self._last_flush = ts

    def _flush_rows(self, hour: int, bucket: Dict[Tuple[str, str, str], List[int]]) -> None:
        rows = [
            (kind, provider, name, values[0], values[1])
            for (kind, provider, name), values in bucket.items()
        ]
        try:
            if rows:
                self.store.add_traffic(hour, rows)
        except Exception:  # pragma: no cover - disk failure must not stop sampling
            pass

    # -- read helpers ----------------------------------------------------
    def node_totals(self) -> Dict[str, List[int]]:
        return self.today_nodes

    def group_totals(self) -> Dict[str, List[int]]:
        return self.today_groups

    def minute_series(self, node: Optional[str] = None, group: Optional[str] = None, limit: int = 180) -> List[Dict[str, Any]]:
        series: List[Dict[str, Any]] = []
        minutes = list(self._minutes.values())
        if self._minute_ts:
            minutes.append(
                {"ts": self._minute_ts, "nodes": self._minute_nodes, "groups": self._minute_groups}
            )
        for entry in minutes[-limit:]:
            bucket = entry["nodes"] if node else entry["groups"]
            key = node or group or ""
            values = bucket.get(key)
            series.append(
                {
                    "ts": entry["ts"],
                    "up": values[0] if values else 0,
                    "down": values[1] if values else 0,
                }
            )
        return series
