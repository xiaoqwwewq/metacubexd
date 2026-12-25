"""Passive traffic observation read APIs (/connections derived).

Methods moved verbatim out of engine.py; behaviour unchanged.
"""

import time

from .passive import aggregate_rows, parse_cf_node


class PassiveMixin:
    def _cf_account_names(self):
        """cloudflare.accounts 的账户名，供 CF 节点前缀解析用。"""
        try:
            return [
                a.get("name")
                for a in (self._cf_accounts() or [])
                if isinstance(a, dict) and a.get("name")
            ]
        except Exception:
            return []

    def _passive_provider_of(self, node):
        provider = (self.node_provider_map or {}).get(node)
        if provider:
            return provider
        cf = parse_cf_node(node, self._cf_account_names())
        if cf:
            return cf.get("account", "")
        for prefix, name in (
            ("69-", "69云"),
            ("bianyi-", "bianyi"),
            ("roxi-", "roxi"),
        ):
            if (node or "").startswith(prefix):
                return name
        return ""

    def passive_live(self):
        data = self.passive.snapshot()
        data["ok"] = True
        return data

    def passive_overview(self, hours=24):
        try:
            hours = max(1, min(168, int(hours or 24)))
        except (TypeError, ValueError):
            hours = 24
        now = int(time.time())
        cache = self.passive_cache
        if (
            isinstance(cache, dict)
            and cache.get("hours") == hours
            and now - int(cache.get("ts") or 0) < 15
        ):
            return cache.get("data")
        since = now - hours * 3600
        rows = self.db.passive_minutes(since)
        by_node = {}
        for row in rows:
            by_node.setdefault(row.get("node") or "", []).append(row)
        nodes = []
        for node, node_rows in by_node.items():
            if not node:
                continue
            agg = aggregate_rows(node_rows)
            cf = parse_cf_node(node, self._cf_account_names()) or {}
            provider = ""
            for r in node_rows:
                if r.get("provider"):
                    provider = r.get("provider")
                    break
            if not provider:
                provider = self._passive_provider_of(node)
            item = {
                "node": node,
                "provider": provider,
                "account": cf.get("account", ""),
                "domain": cf.get("domain", ""),
                "ip": cf.get("ip", ""),
            }
            item.update(agg)
            nodes.append(item)
        nodes.sort(
            key=lambda x: (
                x.get("mbps_p50") is None,
                -(x.get("mbps_p50") or 0),
                x.get("node") or "",
            )
        )

        def _dim(groups, key):
            out = []
            for name, group_rows in groups.items():
                agg = aggregate_rows(group_rows)
                agg[key] = name
                out.append(agg)
            out.sort(
                key=lambda x: (
                    x.get("mbps_p50") is None,
                    -(x.get("mbps_p50") or 0),
                    x.get(key) or "",
                )
            )
            return out

        by_domain = {}
        by_ip = {}
        by_account = {}
        matrix = {}
        for row in rows:
            cf = parse_cf_node(row.get("node") or "", self._cf_account_names())
            if not cf:
                continue
            by_domain.setdefault(cf.get("domain") or "", []).append(row)
            by_ip.setdefault(cf.get("ip") or "", []).append(row)
            by_account.setdefault(cf.get("account") or "", []).append(row)
            key = "%s|%s" % (cf.get("domain") or "", cf.get("ip") or "")
            matrix.setdefault(key, []).append(row)
        matrix_out = []
        for key, group_rows in matrix.items():
            domain, ip = key.split("|", 1)
            agg = aggregate_rows(group_rows)
            agg["domain"] = domain
            agg["ip"] = ip
            matrix_out.append(agg)
        matrix_out.sort(
            key=lambda x: (
                x.get("mbps_p50") is None,
                -(x.get("mbps_p50") or 0),
            )
        )
        result = {
            "ok": True,
            "generated_at": now,
            "hours": hours,
            "since": since,
            "stats": self.passive.stats(),
            "nodes": nodes,
            "by_domain": _dim(by_domain, "domain"),
            "by_ip": _dim(by_ip, "ip"),
            "by_account": _dim(by_account, "account"),
            "matrix": matrix_out[:80],
            "switches": self._passive_switches(hours=hours, limit=20),
        }
        self.passive_cache = {"hours": hours, "ts": now, "data": result}
        return result

    def _weighted_mbps(self, node, start, end):
        rows = self.db.passive_window([node], start, end)
        if not rows:
            return None, 0
        agg = aggregate_rows(rows)
        return agg.get("mbps_avg"), agg.get("active_secs") or 0

    def _passive_switches(self, hours=24, limit=20):
        since = int(time.time()) - int(hours) * 3600
        decisions = self.db.list_decisions(600)
        out = []
        for d in decisions:
            ts = int(d.get("ts") or 0)
            if ts < since:
                continue
            if d.get("mode") != "switch":
                continue
            src = d.get("from_node") or ""
            dst = d.get("to_node") or ""
            if not src or not dst or src == dst:
                continue
            before, before_secs = self._weighted_mbps(src, ts - 300, ts)
            after, after_secs = self._weighted_mbps(dst, ts, ts + 300)
            delta = None
            if before is not None and after is not None:
                delta = round(after - before, 2)
            out.append(
                {
                    "ts": ts,
                    "group": d.get("group_name") or "",
                    "from_node": src,
                    "to_node": dst,
                    "reason": d.get("reason") or "",
                    "from_mbps": before,
                    "to_mbps": after,
                    "from_active_secs": before_secs,
                    "to_active_secs": after_secs,
                    "delta_mbps": delta,
                }
            )
            if len(out) >= int(limit):
                break
        return out

    def passive_series(self, node, hours=6):
        if not node:
            return {"ok": False, "error": "缺少 node 参数", "series": []}
        try:
            hours = max(1, min(168, int(hours or 6)))
        except (TypeError, ValueError):
            hours = 6
        now = int(time.time())
        since = now - hours * 3600
        rows = self.db.passive_minutes(since, nodes=[node])
        series = []
        for r in rows:
            series.append(
                {
                    "ts": int(r.get("ts_minute") or 0),
                    "avg_mbps": r.get("avg_mbps") or 0,
                    "p50_mbps": r.get("p50_mbps") or 0,
                    "p90_mbps": r.get("p90_mbps") or 0,
                    "peak_mbps": r.get("peak_mbps") or 0,
                    "active_secs": r.get("active_secs") or 0,
                    "up": r.get("up") or 0,
                    "down": r.get("down") or 0,
                }
            )
        return {
            "ok": True,
            "node": node,
            "hours": hours,
            "stats": aggregate_rows(rows),
            "series": series,
        }
