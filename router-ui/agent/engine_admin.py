"""Health, diagnostics, storage/resource info and data-pack export.

Methods moved verbatim out of engine.py; behaviour unchanged.
"""

import csv
import io
import json
import os
import time
import zipfile

from .version import AGENT_VERSION
from .engine_common import (
    is_builtin,
)


class AdminMixin:
    def _disk_info(self, path):
        try:
            st = os.statvfs(path)
            total = st.f_blocks * st.f_frsize
            free = st.f_bavail * st.f_frsize
            used = total - st.f_bfree * st.f_frsize
            return {
                "path": path,
                "total_gb": round(total / (1024.0 ** 3), 1),
                "used_gb": round(used / (1024.0 ** 3), 1),
                "free_gb": round(free / (1024.0 ** 3), 1),
            }
        except (OSError, AttributeError) as exc:
            return {"path": path, "error": str(exc)}

    def _db_size_mb(self):
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += os.path.getsize(self.db_path + suffix)
            except Exception as exc:
                self._record_subsystem_error("_db_size_mb", exc)
        return round(total / (1024.0 * 1024.0), 2)

    def _record_subsystem_error(self, name, exc):
        """Record a swallowed subsystem failure instead of dropping it."""
        item = self.subsystem_errors.get(name) or {"count": 0}
        item["count"] = int(item.get("count") or 0) + 1
        item["message"] = str(exc)[:300]
        item["ts"] = int(time.time())
        self.subsystem_errors[name] = item
        return item

    def health_summary(self):
        cfg = self.cfg.data
        last_prune = None
        try:
            raw = self.db.get_meta("last_prune")
            if raw:
                last_prune = json.loads(raw)
        except Exception:
            last_prune = None
        total, used, free = 0, 0, 0
        try:
            st = os.statvfs(os.path.dirname(self.db_path) or "/")
            total = round((st.f_blocks * st.f_frsize) / (1024.0 ** 3), 1)
            free = round((st.f_bavail * st.f_frsize) / (1024.0 ** 3), 1)
            used = round(total - free, 1)
        except Exception as exc:
            self._record_subsystem_error("health_summary", exc)
        return {
            "ts": int(time.time()),
            "agent_version": AGENT_VERSION,
            "config_version": cfg.get("config_version", 1),
            "started_at": self.started_at,
            "subsystem_errors": dict(self.subsystem_errors),
            "uptime_sec": int(time.time()) - self.started_at,
            "mode": cfg.get("mode"),
            "mihomo_ok": self.mihomo_ok,
            "mihomo_version": self.version,
            "last_tick": self.last_tick,
            "last_error": self.last_error,
            "paused": self.paused,
            "resource_paused": self.resource_paused,
            "active_probe": {
                "enabled": bool((cfg["sampling"].get("active") or {}).get("enabled")),
                "last_ts": self.last_active_probe,
                "note": self.active_probe_note,
            },
            "hot_probe": {
                "enabled": bool(
                    (cfg["sampling"].get("hot_probe") or {}).get("enabled", True)
                ),
                "last_ts": self.last_hot_probe,
                "note": self.hot_probe_note,
                "stats": self.hot_probe_stats,
            },
            "egress": {
                "enabled": bool(cfg.get("egress", {}).get("enabled", True)),
                "groups": sorted(self._egress_groups().keys()),
                "last_ts": self.last_egress_probe,
                "note": self.egress_note,
                "stats": self.egress_probe_stats,
            },
            "dry_run": {
                "active": bool(
                    (cfg.get("dry_run") or {}).get("until")
                    and int(time.time()) < int(cfg["dry_run"]["until"])
                ),
                "until": (cfg.get("dry_run") or {}).get("until"),
            },
            "db": {
                "path": self.db_path,
                "size_mb": round(self._db_size_mb(), 2),
                "max_mb": (cfg.get("database") or {}).get("max_mb"),
                "tables": self.db.table_stats(),
                "last_prune": last_prune,
                "disk_total_gb": total,
                "disk_used_gb": used,
                "disk_free_gb": free,
            },
            "scoring_plan": (cfg.get("scoring") or {}).get("score_plan", "overlay"),
            "counts": {
                "groups": len(self.groups()),
                "providers": len(self.providers or {}),
                "nodes": len(self.all_node_map()) if self.proxies else 0,
                "rules": len(cfg.get("rules") or []),
            },
        }

    def export_data_pack(self, group_names=None, provider_names=None):
        groups = self.groups()
        node_map = self.all_node_map()
        selected_groups = [g for g in (group_names or []) if g in groups]
        selected_providers = [
            p for p in (provider_names or []) if p in (self.providers or {})
        ]
        selected = set()
        for gname in selected_groups:
            for leaf in self._leaf_names(gname):
                if leaf and leaf in node_map:
                    selected.add(leaf)
        for pname in selected_providers:
            provider = (self.providers or {}).get(pname) or {}
            for node in provider.get("proxies") or []:
                name = node.get("name")
                if name and name in node_map:
                    selected.add(name)
        if not selected_groups and not selected_providers:
            selected = set(node_map.keys())
        nodes = sorted(n for n in selected if n and not is_builtin(n))
        now = int(time.time())

        def fmt(ts):
            try:
                return time.strftime("%Y-%m-%d %H:%M:%S %z", time.localtime(int(ts)))
            except Exception:
                return ""

        samples = self.db.samples_for_nodes(nodes)
        snapshots = self.db.snapshots_for_nodes(nodes)
        summaries = []
        url = self.cfg.data["sampling"]["test_url"]
        for name in nodes:
            info = self.compute_node_score(name)
            color = info.get("color") or {}
            summaries.append(
                {
                    "node": name,
                    "provider": node_map.get(name, {}).get("provider", ""),
                    "url": url,
                    "score": info.get("score"),
                    "base_score": info.get("base_score"),
                    "latency_score": info.get("latency"),
                    "stability_score": info.get("stability"),
                    "success_score": info.get("success"),
                    "plan": info.get("score_plan"),
                    "color_string": info.get("color_string", ""),
                    "latest_color": info.get("latest_color"),
                    "color_adj": info.get("color_adj"),
                    "color_quality": info.get("color_quality"),
                    "green_streak": color.get("green_streak"),
                    "red_streak": color.get("red_streak"),
                    "only_fallback": bool(info.get("only_fallback")),
                    "qualified": bool(info.get("qualified")),
                    "eligible": bool(info.get("eligible")),
                    "stale": bool(info.get("stale")),
                    "recent_pass": bool(info.get("recent_pass")),
                    "samples": info.get("samples"),
                    "ok": info.get("ok"),
                    "median_ms": info.get("median_ms"),
                    "cv": info.get("cv"),
                    "success_pct": info.get("success_pct"),
                    "last_ts": info.get("last_ts"),
                    "last_local": fmt(info.get("last_ts")) if info.get("last_ts") else "",
                }
            )
        groups_current = []
        for gname, group in groups.items():
            groups_current.append(
                {
                    "name": gname,
                    "type": group.get("type"),
                    "now": group.get("now"),
                    "all": group.get("all") or [],
                }
            )
        providers_current = []
        for pname, provider in (self.providers or {}).items():
            providers_current.append(
                {
                    "name": pname,
                    "vehicleType": provider.get("vehicleType"),
                    "updatedAt": provider.get("updatedAt"),
                    "node_count": len(provider.get("proxies") or []),
                    "proxies": [
                        {
                            "name": n.get("name"),
                            "type": n.get("type"),
                            "testUrl": n.get("testUrl"),
                        }
                        for n in (provider.get("proxies") or [])
                    ],
                }
            )
        cfg = self.cfg.data
        settings_context = {
            "mode": cfg.get("mode"),
            "manage_all_groups": cfg.get("manage_all_groups"),
            "scoring": cfg.get("scoring"),
            "sampling": cfg.get("sampling"),
            "anti_flap": cfg.get("anti_flap"),
            "freeze": cfg.get("freeze"),
            "dry_run": cfg.get("dry_run"),
            "groups": cfg.get("groups"),
            "sets": cfg.get("sets"),
            "traffic_quotas": cfg.get("traffic_quotas"),
            "providers_manual": cfg.get("providers_manual"),
        }
        ts_list = [int(r["ts"]) for r in samples] or [now]
        metadata = {
            "exported_at": now,
            "exported_local": fmt(now),
            "timezone": time.strftime("%z"),
            "agent_version": "0.2.0",
            "groups": selected_groups,
            "providers": selected_providers,
            "node_count": len(nodes),
            "sample_count": len(samples),
            "snapshot_count": len(snapshots),
            "time_range": {"from": min(ts_list), "to": max(ts_list)},
            "scoring_test_url": url,
        }

        def csv_bytes(header, rows):
            buf = io.StringIO()
            writer = csv.writer(buf, lineterminator="\n")
            writer.writerow(header)
            for row in rows:
                writer.writerow(row)
            return buf.getvalue().encode("utf-8-sig")

        summary_header = [
            "node", "provider", "url", "score", "base_score",
            "latency_score", "stability_score", "success_score", "plan",
            "color_string", "latest_color", "color_adj", "color_quality",
            "green_streak", "red_streak", "only_fallback", "qualified",
            "eligible", "stale", "recent_pass", "samples", "ok", "median_ms",
            "cv", "success_pct", "last_ts", "last_local",
        ]
        sample_header = [
            "node", "provider", "url", "ts", "time_local",
            "delay_ms", "ok", "source",
        ]
        snapshot_header = [
            "node", "ts", "time_local", "score", "latency_score",
            "stability_score", "success_score", "samples", "recent_pass",
            "base_score", "color_adj", "color_quality", "only_fallback",
            "score_plan",
        ]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "metadata.json",
                json.dumps(metadata, ensure_ascii=False, indent=2),
            )
            zf.writestr(
                "nodes_summary.csv",
                csv_bytes(
                    summary_header,
                    [[s.get(k) for k in summary_header] for s in summaries],
                ),
            )
            zf.writestr(
                "samples.csv",
                csv_bytes(
                    sample_header,
                    [
                        [
                            r.get("node"),
                            r.get("provider"),
                            r.get("url"),
                            r.get("ts"),
                            fmt(r.get("ts")),
                            r.get("delay"),
                            r.get("ok"),
                            r.get("source"),
                        ]
                        for r in samples
                    ],
                ),
            )
            zf.writestr(
                "snapshots.csv",
                csv_bytes(
                    snapshot_header,
                    [
                        [
                            r.get("node"),
                            r.get("ts"),
                            fmt(r.get("ts")),
                            r.get("score"),
                            r.get("latency"),
                            r.get("stability"),
                            r.get("success"),
                            r.get("samples"),
                            r.get("recent_pass"),
                            r.get("base_score"),
                            r.get("color_adj"),
                            r.get("color_quality"),
                            r.get("only_fallback"),
                            r.get("score_plan"),
                        ]
                        for r in snapshots
                    ],
                ),
            )
            zf.writestr(
                "nodes_current.json",
                json.dumps(summaries, ensure_ascii=False, indent=2),
            )
            zf.writestr(
                "groups_current.json",
                json.dumps(groups_current, ensure_ascii=False, indent=2),
            )
            zf.writestr(
                "providers_current.json",
                json.dumps(providers_current, ensure_ascii=False, indent=2),
            )
            zf.writestr(
                "rules.json",
                json.dumps(cfg.get("rules") or [], ensure_ascii=False, indent=2),
            )
            zf.writestr(
                "settings_context.json",
                json.dumps(settings_context, ensure_ascii=False, indent=2),
            )
        return buf.getvalue(), metadata

    def _sample_gap_info(self, nodes, hours=2):
        url = self.cfg.data["sampling"]["test_url"]
        now = int(time.time())
        since = now - int(hours) * 3600
        gaps = []
        sample_nodes = list(nodes or [])
        if len(sample_nodes) > 12:
            step = max(1, len(sample_nodes) // 12)
            sample_nodes = sample_nodes[::step][:12]
        for node in sample_nodes:
            rows = self.db.samples_since(node, url, since)
            rows = self._filter_rows_fp(rows, node)
            ts = [int(r["ts"]) for r in rows]
            for a, b in zip(ts, ts[1:]):
                if b > a:
                    gaps.append(b - a)
        if not gaps:
            return None
        gaps.sort()
        median = gaps[len(gaps) // 2]
        return {
            "median_sec": int(median),
            "max_sec": int(gaps[-1]),
            "median_min": round(median / 60.0, 1),
            "samples": len(gaps),
        }

    def config_diagnostics(self):
        now = int(time.time())
        if self.diag_cache and now - self.diag_cache[0] < 15:
            return self.diag_cache[1]
        cfg = self.cfg.data
        scoring = cfg.get("scoring") or {}
        gate = scoring.get("health_gate") or {}
        sampling = cfg.get("sampling") or {}
        active = sampling.get("active") or {}
        stale_minutes = int(sampling.get("stale_minutes") or 10)
        gate_enabled = bool(gate.get("enabled", True))
        last_n = max(1, int(gate.get("last_n") or 4))
        issues = []
        groups = self.groups()
        leaf_groups = []
        for name, group in groups.items():
            if name == "GLOBAL" or not self.group_enabled(name):
                continue
            if group.get("type") != "Selector":
                continue
            direct = [
                n for n in self.candidates(name) if not is_builtin(n)
            ]
            leaves = [n for n in direct if n not in groups]
            if not leaves:
                continue
            leaf_groups.append((name, leaves))
        gap_cache = {}
        gate_blocked_groups = set()
        for name, leaves in leaf_groups:
            infos = [self.node_score(n, group=name) for n in leaves]
            scored = [i for i in infos if i.get("score") is not None]
            if not scored:
                continue
            eligible_count = sum(1 for i in infos if i.get("eligible"))
            max_recent = max(int(i.get("recent_total") or 0) for i in infos)
            gap = self._sample_gap_info(leaves)
            gap_cache[name] = gap
            insufficient = [
                i
                for i in scored
                if any(
                    r.get("code") == "insufficient_samples"
                    for r in (i.get("gate_reasons") or [])
                )
            ]
            if gate_enabled and eligible_count == 0 and insufficient:
                gate_blocked_groups.add(name)
                target_n = max(1, min(last_n, max_recent)) if max_recent > 0 else None
                target_stale = stale_minutes
                if gap and gap["median_sec"] > stale_minutes * 60 * 0.8:
                    target_stale = max(
                        stale_minutes,
                        int(gap["median_sec"] * 1.3 / 60) + 1,
                    )
                patch = {}
                parts = []
                if target_n and target_n < last_n:
                    patch.setdefault("scoring", {}).setdefault(
                        "health_gate", {}
                    )["last_n"] = target_n
                    parts.append("健康门槛最近 N 次改为 %d" % target_n)
                if target_stale > stale_minutes:
                    patch.setdefault("sampling", {})["stale_minutes"] = target_stale
                    parts.append("数据新鲜度改为 %d 分钟" % target_stale)
                gap_text = (
                    "，实测测速间隔约 %.1f 分钟" % gap["median_min"]
                    if gap
                    else ""
                )
                fixes = []
                if patch:
                    fixes.append(
                        {
                            "label": "应用建议：" + "，".join(parts),
                            "patch": patch,
                        }
                    )
                issues.append(
                    {
                        "id": "gate_samples:" + name,
                        "severity": "error",
                        "title": "%s 被健康门槛卡死：全部节点不可用" % name,
                        "detail": "该组有 %d 个叶子节点，窗口内最多只有 %d 条样本，但健康门槛要求最近至少 %d 条；即使全部成功也会判“最近未达标”，因此规则 best_score / 领先分数为空，不会切换到该组%s。"
                        % (len(leaves), max_recent, last_n, gap_text),
                        "setting": "设置 → ② 健康门槛 → 检查最近 N 次；或 ⑤ 主动补测 → 补测过期阈值（提高测速频率）",
                        "suggestion": "降低健康门槛样本数，或提高该组测速频率/放宽数据新鲜度。",
                        "fixes": fixes,
                    }
                )
        # gap/freshness warning across groups
        gap_issues = []
        for name, gap in gap_cache.items():
            if not gap:
                continue
            if gap["median_sec"] > stale_minutes * 60 * 0.8:
                gap_issues.append((gap["median_min"], name, gap))
        if gap_issues:
            gap_issues.sort(reverse=True)
            worst = gap_issues[0]
            target_stale = max(
                stale_minutes, int(worst[2]["median_sec"] * 1.3 / 60) + 1
            )
            issues.append(
                {
                    "id": "stale_interval",
                    "severity": "warning",
                    "title": "测速间隔接近/超过数据新鲜度",
                    "detail": "实测 %s 的测速间隔中位数约 %.1f 分钟，而数据新鲜度是 %d 分钟；节点会在两次测速之间短暂被判过期，不评分不推荐。"
                    % (
                        "、".join(x[1] for x in gap_issues[:4]),
                        worst[0],
                        stale_minutes,
                    ),
                    "setting": "设置 → ④ 采样与数据新鲜度 → 数据新鲜度；或 ⑤ 主动补测 → 补测过期阈值",
                    "suggestion": "把数据新鲜度调到 %d 分钟左右，或缩短主动补测间隔/使用非 lazy 的 provider 健康检查。"
                    % target_stale,
                    "fixes": [
                        {
                            "label": "应用建议：数据新鲜度改为 %d 分钟" % target_stale,
                            "patch": {"sampling": {"stale_minutes": target_stale}},
                        }
                    ],
                }
            )
        # active stale vs scoring stale
        if active.get("enabled", True) and float(
            active.get("stale_minutes") or 10
        ) >= float(stale_minutes):
            target_active = max(
                2, min(int(stale_minutes) - 1, max(2, int(stale_minutes) // 2))
            )
            issues.append(
                {
                    "id": "active_stale_relation",
                    "severity": "warning",
                    "title": "主动补测触发时机晚于数据过期",
                    "detail": "主动补测过期阈值 %s 分钟 ≥ 数据新鲜度 %s 分钟：节点已经过期后才会触发补测，容易在两次补测之间反复过期。建议在过期前提前补测。"
                    % (active.get("stale_minutes"), stale_minutes),
                    "setting": "设置 → ⑤ 主动补测 → 补测过期阈值；设置 → ④ → 数据新鲜度",
                    "suggestion": "把补测过期阈值调到 %d 分钟（明显小于数据新鲜度）。"
                    % target_active,
                    "fixes": [
                        {
                            "label": "应用建议：补测过期阈值改为 %d 分钟" % target_active,
                            "patch": {
                                "sampling": {
                                    "active": {"stale_minutes": target_active}
                                }
                            },
                        }
                    ],
                }
            )
        # rules depending on empty groups
        eligible_cache = {}

        def group_eligible(name):
            if name not in eligible_cache:
                eligible_cache[name] = (
                    len(self.leaf_scores(name)) if name in groups else 0
                )
            return eligible_cache[name]

        blocked_rules = {}
        for rule in cfg.get("rules") or []:
            if not isinstance(rule, dict) or rule.get("enabled") is False:
                continue
            for node in self._walk_metric_nodes(rule.get("condition") or {}):
                if node.get("metric") not in ("best_score", "best_score_delta"):
                    continue
                scope = node.get("scope") or {}
                if scope.get("type") != "group":
                    continue
                gname = scope.get("name") or ""
                if gname in groups and group_eligible(gname) == 0:
                    blocked_rules.setdefault(gname, []).append(
                        rule.get("name") or rule.get("id") or "?"
                    )
        for gname, names in blocked_rules.items():
            issues.append(
                {
                    "id": "rule_blocked:" + gname,
                    "severity": "warning" if gname in gate_blocked_groups else "warning",
                    "title": "%s 没有可用节点，相关规则无法命中" % gname,
                    "detail": "以下规则依赖该组的最佳分/领先分，但该组当前没有任何通过健康门槛且未过期的节点：%s。"
                    % "、".join(names[:8]),
                    "setting": "规则画布 → 对应规则；设置 → ② 健康门槛 / ④ 数据新鲜度",
                    "suggestion": "先解决该组节点不可用原因（见上方问题），或增加兜底规则。",
                    "fixes": [],
                }
            )
        # frozen groups
        try:
            for st in self.db.all_group_states():
                frozen = st.get("frozen_until")
                if frozen and int(frozen) > now and st.get("name") in groups:
                    issues.append(
                        {
                            "id": "frozen:" + st["name"],
                            "severity": "warning",
                            "title": "%s 当前处于冻结中" % st["name"],
                            "detail": "冻结到 %s；冻结期间自动评分和规则不会切换该组。"
                            % time.strftime(
                                "%Y-%m-%d %H:%M:%S",
                                time.localtime(int(frozen)),
                            ),
                            "setting": "状态页 → 冻结组 → 解除冻结；设置 → ⑥ 冻结与干跑",
                            "suggestion": "如果不是你手动切换后希望锁定的组，可以在状态页解除冻结。",
                            "fixes": [],
                        }
                    )
        except Exception as exc:
            self._record_subsystem_error("config_diagnostics", exc)
        # health gate redundant restriction
        if gate_enabled and int(gate.get("max_fail") or 0) > 0 and float(
            gate.get("min_success_pct") or 100
        ) >= 100:
            issues.append(
                {
                    "id": "gate_pct_redundant",
                    "severity": "info",
                    "title": "允许失败次数被成功率 100% 覆盖",
                    "detail": "健康门槛要求最近成功率 ≥100%，因此即使允许失败次数大于 0，实际仍然不允许任何失败。",
                    "setting": "设置 → ② 健康门槛 → 最近成功率下限 / 允许失败次数",
                    "suggestion": "如果想允许偶尔失败，把成功率下限降到 80–90% 左右。",
                    "fixes": [],
                }
            )
        # CF rules without usable CF data
        rule_text = json.dumps(cfg.get("rules") or [], ensure_ascii=False)
        if "cf_" in rule_text:
            status = self.cf_status()
            bad = []
            if not status.get("enabled"):
                bad.append("CF 统计未启用")
            if not status.get("accounts"):
                bad.append("未配置 CF 账户")
            for acc in status.get("accounts") or []:
                if acc.get("status") != "ok":
                    bad.append("%s 状态=%s" % (acc.get("name"), acc.get("status")))
            if bad:
                issues.append(
                    {
                        "id": "cf_rules_data",
                        "severity": "warning",
                        "title": "规则用了 CF 指标，但 CF 数据不可用",
                        "detail": "；".join(bad)
                        + "。CF 规则在数据缺失/陈旧时不会触发。",
                        "setting": "资源页 → CF 账户与连接负载（测试、刷新、检查 Token）",
                        "suggestion": "在资源页测试 CF 只读连接并触发刷新，确认状态为正常。",
                        "fixes": [],
                    }
                )
        # db size warning
        try:
            dbc = cfg.get("database") or {}
            max_mb = float(dbc.get("max_mb") or 100)
            size_mb = self._db_size_mb()
            if max_mb > 0 and size_mb / max_mb >= 0.8:
                issues.append(
                    {
                        "id": "db_size",
                        "severity": "warning",
                        "title": "数据库接近大小上限",
                        "detail": "当前 %.1f MB，上限 %d MB，已用 %.0f%%。"
                        % (size_mb, max_mb, size_mb / max_mb * 100),
                        "setting": "设置 → ⑫ 数据库与存储；资源页 → 资源控制与优化设置",
                        "suggestion": "缩短样本/快照保留天数或适当调大数据库上限。",
                        "fixes": [],
                    }
                )
        except Exception as exc:
            self._record_subsystem_error("config_diagnostics", exc)
        summary = {
            "error": sum(1 for i in issues if i.get("severity") == "error"),
            "warning": sum(1 for i in issues if i.get("severity") == "warning"),
            "info": sum(1 for i in issues if i.get("severity") == "info"),
        }
        data = {
            "ts": now,
            "status": "error"
            if summary["error"]
            else ("warning" if summary["warning"] else "ok"),
            "summary": summary,
            "issues": issues,
        }
        self.diag_cache = (now, data)
        return data

    def storage_info(self):
        dbc = self.cfg.data.get("database") or {}
        candidates = []
        seen = set()
        for path in [
            os.path.dirname(self.db_path),
            self.data_dir,
            "/opt/router-ui/data",
            "/mnt/nas/router-ui",
            "/overlay/router-ui",
            "/tmp/router-ui",
        ]:
            if not path or path in seen:
                continue
            seen.add(path)
            exists = os.path.exists(path)
            probe = path
            while probe and not os.path.exists(probe):
                parent = os.path.dirname(probe)
                if parent == probe:
                    break
                probe = parent
            writable = bool(probe) and os.access(probe, os.W_OK)
            item = self._disk_info(probe or path)
            item.update({"exists": exists, "writable": writable})
            candidates.append(item)
        return {
            "db_path": self.db_path,
            "db_size_mb": self._db_size_mb(),
            "limits": {
                "max_mb": dbc.get("max_mb"),
                "samples_days": dbc.get("samples_days"),
                "decisions_days": dbc.get("decisions_days"),
            },
            "data_dir": self.data_dir,
            "writable": os.access(os.path.dirname(self.db_path), os.W_OK),
            "candidates": candidates,
        }

    def resource_status(self):
        info = {"ts": int(time.time())}
        try:
            with open("/proc/self/status", "r") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        info["rss_mb"] = round(int(line.split()[1]) / 1024.0, 1)
                    elif line.startswith("VmSize:"):
                        info["vmsize_mb"] = round(int(line.split()[1]) / 1024.0, 1)
                    elif line.startswith("Threads:"):
                        info["threads"] = int(line.split()[1])
        except Exception as exc:
            self._record_subsystem_error("resource_status", exc)
        try:
            clk = os.sysconf("SC_CLK_TCK")
            with open("/proc/self/stat", "r") as f:
                parts = f.read().split()
            cpu_seconds = (int(parts[13]) + int(parts[14])) / float(clk)
            start_ticks = int(parts[21])
            btime = 0
            with open("/proc/stat", "r") as f:
                for line in f:
                    if line.startswith("btime "):
                        btime = int(line.split()[1])
                        break
            proc_start = btime + start_ticks / float(clk)
            uptime = time.time() - proc_start
            info["cpu_seconds"] = round(cpu_seconds, 1)
            info["uptime_sec"] = int(uptime)
            info["cpu_pct_avg"] = (
                round(100.0 * cpu_seconds / uptime, 2) if uptime > 0 else None
            )
        except Exception as exc:
            self._record_subsystem_error("resource_status", exc)
        try:
            info["loadavg"] = [round(v, 2) for v in os.getloadavg()]
        except (AttributeError, OSError):
            info["loadavg"] = []
        try:
            with open("/proc/meminfo", "r") as f:
                mem = {}
                for line in f:
                    key, value = line.split(":", 1)
                    mem[key] = int(value.split()[0])
            info["mem_total_mb"] = mem.get("MemTotal", 0) // 1024
            info["mem_available_mb"] = mem.get("MemAvailable", 0) // 1024
        except Exception as exc:
            self._record_subsystem_error("resource_status", exc)
        info["disk"] = {
            "opt": self._disk_info("/opt"),
            "root": self._disk_info("/"),
            "data": self._disk_info(os.path.dirname(self.db_path)),
        }
        info["db"] = {
            "path": self.db_path,
            "size_mb": self._db_size_mb(),
            "max_mb": (self.cfg.data.get("database") or {}).get("max_mb"),
        }
        try:
            since = int(time.time()) - 7200
            series = self.db.metrics_series("tick_ms", since, 5000)
            values = [row[1] for row in series if row[1] is not None]
            info["tick"] = {
                "last_ms": values[-1] if values else None,
                "avg_ms": round(sum(values) / len(values), 1) if values else None,
                "max_ms": max(values) if values else None,
                "count": len(values),
            }
        except Exception:
            info["tick"] = {}
        info["paused"] = self.paused
        info["resource_paused"] = self.resource_paused
        # 维护（prune + 长期统计压缩）已移到后台线程运行，这里暴露它自己的状态，
        # 避免把几十秒的清理时间算进 tick_ms。
        maint = dict(getattr(self, "maint_state", {}) or {})
        try:
            maint["due"] = bool(self.maintenance_due())
        except Exception:
            maint["due"] = False
        info["maintenance"] = maint
        # 各阶段耗时（最近 2 小时），用于定位 tick 变慢的具体环节。
        phases = {}
        try:
            since = int(time.time()) - 7200
            for name in (
                "refresh",
                "connections",
                "active_probe",
                "hot_probe",
                "egress_probe",
                "evaluate",
                "rules",
                "snapshots",
            ):
                series = self.db.metrics_series(
                    "tick_phase:" + name, since, 5000
                )
                values = [row[1] for row in series if row[1] is not None]
                if not values:
                    continue
                phases[name] = {
                    "last_ms": values[-1],
                    "avg_ms": round(sum(values) / len(values), 1),
                    "max_ms": max(values),
                    "count": len(values),
                }
        except Exception:
            phases = {}
        info["tick_phases"] = phases
        info["egress_probe"] = dict(getattr(self, "egress_probe_run", {}) or {})
        info["hot_probe"] = dict(getattr(self, "hot_probe_run", {}) or {})
        info["active_probe"] = dict(
            getattr(self, "active_probe_run", {}) or {}
        )
        info["snapshots"] = dict(getattr(self, "snapshots_run", {}) or {})
        info["provider_sync"] = dict(
            getattr(self, "provider_sync_run", {}) or {}
        )
        info["group_metrics"] = dict(
            getattr(self, "group_metrics_run", {}) or {}
        )
        return info
