import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import access as access_mod
from .config import DEFAULT_CONFIG, deep_merge
from .configcenter import (
    ARRAY_TEMPLATES,
    FIELD_DOCS,
    MASK,
    SECTION_SPECS,
    ConfigCenter,
)
from .rules import METRICS, OPERATORS, validate_rule
from .version import AGENT_VERSION


GET_ROUTES = {
    "/api/cf/history": "_get_api_cf_history",
    "/api/cf/status": "_get_api_cf_status",
    "/api/config-center/diff": "_get_api_config_center_diff",
    "/api/config-center/export": "_get_api_config_center_export",
    "/api/config-center/file": "_get_api_config_center_file",
    "/api/config-center/overview": "_get_api_config_center_overview",
    "/api/config-center/profile": "_get_api_config_center_profile",
    "/api/config-center/schema": "_get_api_config_center_schema",
    "/api/config/export": "_get_api_config_export",
    "/api/connections/stats": "_get_api_connections_stats",
    "/api/db/stats": "_get_api_db_stats",
    "/api/decisions": "_get_api_decisions",
    "/api/diagnostic": "_get_api_diagnostic",
    "/api/diagnostics/config": "_get_api_diagnostics_config",
    "/api/egress/groups": "_get_api_egress_groups",
    "/api/egress/history": "_get_api_egress_history",
    "/api/egress/meta": "_get_api_egress_meta",
    "/api/export/pack": "_get_api_export_pack",
    "/api/groups": "_get_api_groups",
    "/api/health": "_get_api_health",
    "/api/health/overview": "_get_api_health_overview",
    "/api/metrics": "_get_api_metrics",
    "/api/node-stats/node": "_get_api_node_stats_node",
    "/api/node-stats/overview": "_get_api_node_stats_overview",
    "/api/nodes": "_get_api_nodes",
    "/api/notify-log": "_get_api_notify_log",
    "/api/overview": "_get_api_overview",
    "/api/passive/live": "_get_api_passive_live",
    "/api/passive/overview": "_get_api_passive_overview",
    "/api/passive/series": "_get_api_passive_series",
    "/api/providers": "_get_api_providers",
    "/api/recommendations": "_get_api_recommendations",
    "/api/resources": "_get_api_resources",
    "/api/rules": "_get_api_rules",
    "/api/samples": "_get_api_samples",
    "/api/selections": "_get_api_selections",
    "/api/sets": "_get_api_sets",
    "/api/settings": "_get_api_settings",
    "/api/status": "_get_api_status",
    "/api/storage": "_get_api_storage",
    "/api/traffic": "_get_api_traffic",
}

POST_ROUTES = {
    "/api/cf/refresh": "_post_api_cf_refresh",
    "/api/cf/test": "_post_api_cf_test",
    "/api/config-center/apply": "_post_api_config_center_apply",
    "/api/config-center/apply-restart": "_post_api_config_center_apply",
    "/api/config-center/cleanup": "_post_api_config_center_cleanup",
    "/api/config-center/create": "_post_api_config_center_create",
    "/api/config-center/delete": "_post_api_config_center_delete",
    "/api/config-center/import": "_post_api_config_center_import",
    "/api/config-center/restore": "_post_api_config_center_restore",
    "/api/config-center/save": "_post_api_config_center_save",
    "/api/config-center/validate": "_post_api_config_center_validate",
    "/api/config-center/workdraft": "_post_api_config_center_workdraft",
    "/api/config-center/workdraft/discard": "_post_api_config_center_workdraft_discard",
    "/api/config/import": "_post_api_config_import",
    "/api/db/backup": "_post_api_db_backup",
    "/api/db/prune": "_post_api_db_prune",
    "/api/egress/switch": "_post_api_egress_switch",
    "/api/egress/site-check": "_post_api_egress_site_check",
    "/api/manual-switch": "_post_api_manual_switch",
    "/api/node-stats/export": "_post_api_node_stats_export",
    "/api/node-stats/query": "_post_api_node_stats_query",
    "/api/pool": "_post_api_pool",
    "/api/pool/switch-best": "_post_api_pool_switch_best",
    "/api/probe": "_post_api_probe",
    "/api/research": "_post_api_research",
    "/api/restart": "_post_api_restart",
    "/api/resume": "_post_api_resume",
    "/api/rules": "_post_api_rules",
    "/api/rules/preview": "_post_api_rules_preview",
    "/api/rules/preview-all": "_post_api_rules_preview_all",
    "/api/rules/test": "_post_api_rules_test",
    "/api/sets": "_post_api_sets",
    "/api/sets/preview": "_post_api_sets_preview",
    "/api/settings": "_post_api_settings",
    "/api/telegram/test": "_post_api_telegram_test",
    "/api/tick": "_post_api_tick",
    "/api/unfreeze": "_post_api_unfreeze",
}


def make_handler(engine, static_dir):
    center = ConfigCenter(engine)
    class Handler(BaseHTTPRequestHandler):
        server_version = "router-ui/%s" % AGENT_VERSION

        def log_message(self, fmt, *args):
            return

        def _cors(self):
            cfg = self._access_cfg()
            origin = ""
            try:
                origin = self.headers.get("Origin") or ""
            except Exception:
                origin = ""
            if cfg.get("cors_any_origin"):
                self.send_header("Access-Control-Allow-Origin", "*")
            elif origin and access_mod.origin_allowed(origin, cfg):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")

        def _access_cfg(self):
            router = (engine.cfg.data or {}).get("router") or {}
            cfg = router.get("access")
            return cfg if isinstance(cfg, dict) else {}

        def _client_ip(self):
            try:
                return access_mod.parse_ip(self.client_address[0])
            except Exception:
                return None

        def _guard(self):
            """Application-level ACL: LAN + loopback only, plus Host allow-list."""
            cfg = self._access_cfg()
            ip = self._client_ip()
            try:
                local_nets = access_mod.local_networks()
            except Exception:
                local_nets = []
            allowed, reason = access_mod.client_allowed(ip, cfg, local_nets=local_nets)
            if not allowed:
                print("router-ui: deny %s %s (%s)" % (ip, self.command, reason))
                self._json({"error": reason, "source": str(ip or "")}, 403)
                return False
            host = ""
            try:
                host = self.headers.get("Host") or ""
            except Exception:
                host = ""
            if not access_mod.host_allowed(host, cfg):
                print("router-ui: deny host %r (%s)" % (self.path, host))
                self._json(
                    {
                        "error": "拒绝访问：Host 头不是 IP 或内网名称（防 DNS 重绑定）",
                        "host": host,
                    },
                    403,
                )
                return False
            return True

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _bytes(self, data, content_type, filename=None):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if filename:
                self.send_header(
                    "Content-Disposition",
                    'attachment; filename="%s"' % filename,
                )
            self._cors()
            self.end_headers()
            self.wfile.write(data)

        def _sanitize(self, data):
            out = json.loads(json.dumps(data, ensure_ascii=False))
            secrets = {}
            tel = out.get("telegram")
            if isinstance(tel, dict):
                secrets["telegram_token"] = bool(tel.get("token"))
                if secrets["telegram_token"]:
                    tel["token"] = ""
            mih = out.get("mihomo")
            if isinstance(mih, dict):
                secrets["mihomo_secret"] = bool(mih.get("secret"))
                if secrets["mihomo_secret"]:
                    mih["secret"] = ""
            cloud = out.get("cloudflare")
            if isinstance(cloud, dict) and isinstance(
                cloud.get("accounts"), list
            ):
                cf_tokens = {}
                for idx, acc in enumerate(cloud["accounts"]):
                    if not isinstance(acc, dict):
                        continue
                    key = str(
                        acc.get("name")
                        or acc.get("account_id")
                        or ("cf%d" % idx)
                    )
                    has_token = bool(acc.get("api_token"))
                    cf_tokens[key] = has_token
                    if has_token:
                        acc["api_token"] = ""
                secrets["cloudflare_accounts"] = cf_tokens
            out["_secrets_configured"] = secrets
            return out

        def _validate_settings_patch(self, patch):
            scoring = patch.get("scoring")
            if isinstance(scoring, dict):
                plan = scoring.get("score_plan")
                if plan is not None and plan not in (
                    "classic",
                    "overlay",
                    "independent",
                ):
                    return "invalid score_plan"
                color = scoring.get("color")
                if isinstance(color, dict):
                    for key, label in (
                        ("green_max_ms", "绿阈值"),
                        ("yellow_max_ms", "黄阈值"),
                        ("window_minutes", "颜色窗口"),
                        ("observe_n", "观察次数"),
                        ("gap_minutes", "断档间隔"),
                        ("intensity", "颜色强度"),
                    ):
                        if key in color:
                            try:
                                val = float(color[key])
                            except (TypeError, ValueError):
                                return "%s 必须是数字" % label
                            if val < 0:
                                return "%s 不能为负数" % label
                    try:
                        green = float(color.get("green_max_ms", 350))
                        yellow = float(color.get("yellow_max_ms", 600))
                    except (TypeError, ValueError):
                        return "颜色阈值必须是数字"
                    if yellow < green:
                        return "黄阈值不能小于绿阈值"
            checks = [
                ("resource", "max_loadavg", "资源保护负载上限", 1.0, 16.0),
                ("resource", "min_mem_available_mb", "资源保护可用内存下限", 64, 1024),
                ("sampling", "poll_seconds", "调度轮询间隔（秒）", 20, 600),
                ("sampling", "connections_poll_seconds", "连接/流量采样间隔（秒）", 10, 300),
                ("sampling", "snapshot_interval_sec", "评分快照间隔（秒）", 60, 3600),
                ("sampling", "stale_minutes", "数据新鲜度（分钟）", 2, 120),
                ("database", "max_mb", "数据库上限（MB）", 20, 2000),
                ("database", "samples_days", "样本保留（天）", 1, 30),
                ("database", "snapshots_days", "快照保留（天）", 1, 14),
                ("database", "decisions_days", "决策日志保留（天）", 1, 180),
                ("database", "cf_days", "CF 统计历史保留（天）", 1, 365),
                ("database", "connection_days", "连接统计保留（天）", 1, 60),
                ("database", "passive_days", "被动流量统计保留（天）", 1, 90),
                ("database", "site_days", "站点体检保留（天）", 1, 30),
                ("database", "roll_start_pct", "滚动库建新库阈值（%）", 10, 80),
                ("database", "roll_switch_pct", "滚动库切换阈值（%）", 40, 98),
                ("database", "roll_warm_hours", "滚动库预热小时数", 0.5, 24),
                ("database", "roll_cleanup_sec", "切换后清理旧库等待（秒）", 0, 86400),
            ]
            dbp = patch.get("database")
            if isinstance(dbp, dict) and (
                "roll_start_pct" in dbp or "roll_switch_pct" in dbp
            ):
                _dbcur = engine.cfg.data.get("database") or {}
                try:
                    _sp = float(dbp.get("roll_start_pct", _dbcur.get("roll_start_pct", 60)))
                    _wp = float(dbp.get("roll_switch_pct", _dbcur.get("roll_switch_pct", 88)))
                except (TypeError, ValueError):
                    return "滚动库阈值必须是数字"
                if _wp <= _sp:
                    return "滚动库切换阈值必须大于建新库阈值"
            router = patch.get("router")
            if isinstance(router, dict) and isinstance(router.get("access"), dict):
                acc = router["access"]
                for key, label in (
                    ("allow_networks", "允许网段"),
                    ("deny_networks", "拒绝网段"),
                ):
                    values = acc.get(key)
                    if values is None:
                        continue
                    if not isinstance(values, list):
                        return "访问控制 %s 必须是数组" % label
                    for item in values:
                        if not access_mod.valid_network(item):
                            return "访问控制 %s 含非法网段：%s" % (label, item)
                hosts = acc.get("allowed_hosts")
                if hosts is not None:
                    if not isinstance(hosts, list):
                        return "访问控制 允许的 Host 必须是数组"
                    for item in hosts:
                        text = str(item or "").strip()
                        if not text:
                            continue
                        if "/" in text or " " in text:
                            return "访问控制 允许的 Host 只能填域名：%s" % text
                if acc.get("allow_public"):
                    return (
                        "出于安全，设置接口不允许开启“允许公网访问”；"
                        "如确需，请手工编辑 config.json 的 router.access.allow_public"
                    )
            for section, key, label, low, high in checks:
                block = patch.get(section)
                if not isinstance(block, dict) or key not in block:
                    continue
                try:
                    val = float(block[key])
                except (TypeError, ValueError):
                    return "%s必须是数字" % label
                if val < low or val > high:
                    return "%s必须在 %s–%s 之间" % (label, low, high)
            active = (patch.get("sampling") or {}).get("active")
            if isinstance(active, dict):
                active_checks = [
                    ("min_interval_sec", "主动补测最小间隔（秒）", 30, 1800),
                    ("stale_minutes", "主动补测过期阈值（分钟）", 2, 120),
                    ("max_nodes", "常规补测节点上限", 5, 300),
                    ("idle_max_nodes", "闲时补测节点上限", 5, 400),
                    ("timeout_ms", "补测超时（毫秒）", 1000, 15000),
                    ("concurrency", "补测并发", 1, 32),
                ]
                for key, label, low, high in active_checks:
                    if key not in active:
                        continue
                    try:
                        val = float(active[key])
                    except (TypeError, ValueError):
                        return "%s必须是数字" % label
                    if val < low or val > high:
                        return "%s必须在 %s–%s 之间" % (label, low, high)
            hot = (patch.get("sampling") or {}).get("hot_probe")
            if isinstance(hot, dict):
                hot_checks = [
                    ("interval_sec", "当前节点热探测间隔（秒）", 30, 600),
                    ("timeout_ms", "单节点热探测超时（毫秒）", 1000, 15000),
                    ("concurrency", "单节点热探测并发", 1, 8),
                    ("candidate_count", "故障验证候选节点数", 0, 10),
                ]
                for key, label, low, high in hot_checks:
                    if key not in hot:
                        continue
                    try:
                        val = float(hot[key])
                    except (TypeError, ValueError):
                        return "%s必须是数字" % label
                    if val < low or val > high:
                        return "%s必须在 %s–%s 之间" % (label, low, high)
            provider_sync = (patch.get("sampling") or {}).get(
                "provider_sync_interval_sec"
            )
            if provider_sync is not None:
                try:
                    val = float(provider_sync)
                except (TypeError, ValueError):
                    return "提供商同步间隔（秒）必须是数字"
                if val < 60 or val > 86400:
                    return "提供商同步间隔（秒）必须在 60–86400 之间"
            egress = patch.get("egress")
            if isinstance(egress, dict):
                for key, label, low, high in (
                    ("rep_probe_interval_sec", "出口代表节点轮询间隔（秒）", 60, 86400),
                    ("rep_topk_count", "Top-K 备选 IP 组数量", 1, 20),
                    ("rep_topk_candidate_min_score", "备选合规最低分", 0, 100),
                    ("rep_topk_candidate_max_age_sec", "备选样本有效期（秒）", 60, 7200),
                    ("rep_topk_full_interval_sec", "周期全量刷新间隔（秒）", 0, 86400),
                    ("rep_topk_full_cooldown_sec", "全量补齐冷却（秒）", 0, 3600),
                    ("rep_topk_full_max_per_hour", "每小时全量上限", 1, 60),
                    ("rep_timeout_ms", "出口代表节点超时（毫秒）", 1000, 15000),
                    ("site_check_rounds", "站点体检轮数", 1, 5),
                    ("site_check_pass_ratio", "单站通过率", 0, 1),
                    ("site_check_min_pass", "合格所需站点数（0=全部）", 0, 20),
                    ("site_check_interval_sec", "站点体检间隔（秒）", 0, 86400),
                    ("site_check_timeout_ms", "站点体检超时（毫秒）", 1000, 30000),
                    ("site_check_max_age_sec", "站点体检结果有效期（秒）", 3600, 172800),
                    ("same_ip_min_score", "同出口 IP 最低分", 0, 100),
                    ("same_ip_timeout_ms", "同 IP 候选探测超时（毫秒）", 1000, 15000),
                    ("other_ip_candidates", "跨 IP 候选数", 0, 20),
                    ("cf_pause_pct", "CF 用量暂停代表轮询阈值（%）", 0, 100),
                    ("same_ip_recent_sec", "同 IP 候选活跃保留（秒）", 60, 7200),
                    ("large_group_threshold", "大组节点数阈值", 20, 2000),
                ):
                    if key not in egress:
                        continue
                    try:
                        val = float(egress[key])
                    except (TypeError, ValueError):
                        return "%s必须是数字" % label
                    if val < low or val > high:
                        return "%s必须在 %s–%s 之间" % (label, low, high)
                if "rep_topk_enabled" in egress and not isinstance(
                    egress.get("rep_topk_enabled"), bool
                ):
                    return "Top-K 备选轮询开关必须是布尔值"
                for bkey, blabel in (
                    ("site_check_enabled", "站点体检开关"),
                    ("rep_topk_fill_site_ok", "Top-K 不足时用站点合格组补齐开关"),
                    ("site_gate_enabled", "站点体检接入选择开关"),
                ):
                    if bkey in egress and not isinstance(egress.get(bkey), bool):
                        return "%s必须是布尔值" % blabel
                if "site_check_sites" in egress:
                    sites = egress.get("site_check_sites")
                    if not isinstance(sites, list):
                        return "站点清单必须是列表"
                    if len(sites) > 20:
                        return "站点清单最多 20 个"
                    for item in sites:
                        if not isinstance(item, str) or not (
                            item.startswith("http://")
                            or item.startswith("https://")
                        ):
                            return "站点清单里的每一项必须是 http(s) URL"
                if "groups" in egress and not isinstance(egress.get("groups"), dict):
                    return "出口 IP 分组配置必须是对象"
            anti = patch.get("anti_flap")
            if isinstance(anti, dict):
                anti_checks = [
                    ("cooldown_sec", "切换冷却（秒）", 0, 86400),
                    ("max_switches_per_hour", "每小时最多切换（次）", 1, 100),
                    ("margin", "自动切换领先分数", 0, 100),
                    ("confirm_rounds", "连续确认轮数", 1, 10),
                    ("rule_margin", "规则组内领先门槛（分）", 0, 100),
                    ("emergency_cooldown_sec", "紧急切换冷却（秒）", 0, 3600),
                    (
                        "emergency_max_switches_per_hour",
                        "紧急切换每小时上限（次）",
                        1,
                        100,
                    ),
                ]
                for key, label, low, high in anti_checks:
                    if key not in anti:
                        continue
                    try:
                        val = float(anti[key])
                    except (TypeError, ValueError):
                        return "%s必须是数字" % label
                    if val < low or val > high:
                        return "%s必须在 %s–%s 之间" % (label, low, high)
                if "emergency_respect_freeze" in anti and not isinstance(
                    anti["emergency_respect_freeze"], bool
                ):
                    return "紧急切换是否尊重手动冻结必须是布尔值"
            cloud = patch.get("cloudflare")
            if isinstance(cloud, dict):
                cf_checks = [
                    ("poll_seconds", "CF 统计轮询间隔（秒）", 60, 3600),
                    ("stale_minutes", "CF 数据陈旧阈值（分钟）", 5, 120),
                    ("daily_limit", "CF 每日额度", 1, 10000000),
                    ("timeout_sec", "CF 请求超时（秒）", 3, 60),
                    ("retry_times", "CF 重试次数", 0, 10),
                ]
                for key, label, low, high in cf_checks:
                    if key not in cloud:
                        continue
                    try:
                        val = float(cloud[key])
                    except (TypeError, ValueError):
                        return "%s必须是数字" % label
                    if val < low or val > high:
                        return "%s必须在 %s–%s 之间" % (label, low, high)
                accounts = cloud.get("accounts")
                if accounts is not None:
                    if not isinstance(accounts, list):
                        return "CF 账户必须是列表"
                    for idx, acc in enumerate(accounts):
                        if not isinstance(acc, dict):
                            return "CF 账户第 %d 项必须是对象" % (idx + 1)
                        if not str(acc.get("name") or "").strip():
                            return "CF 账户第 %d 项缺少名称" % (idx + 1)
                        if not str(acc.get("account_id") or "").strip():
                            return "CF 账户 %s 缺少 Account ID" % acc.get("name")
                        if "daily_limit" in acc:
                            try:
                                limit = float(acc.get("daily_limit") or 0)
                            except (TypeError, ValueError):
                                return "CF 账户 %s 每日额度必须是数字" % acc.get("name")
                            if limit < 1:
                                return "CF 账户 %s 每日额度必须大于 0" % acc.get("name")
            penalty = (patch.get("connections") or {}).get("load_penalty")
            if isinstance(penalty, dict):
                for key, label, low, high in (
                    ("start_connections", "负载惩罚起始连接数", 1, 100000),
                    ("max_penalty", "负载最大扣分", 0, 100),
                ):
                    if key not in penalty:
                        continue
                    try:
                        val = float(penalty[key])
                    except (TypeError, ValueError):
                        return "%s必须是数字" % label
                    if val < low or val > high:
                        return "%s必须在 %s–%s 之间" % (label, low, high)

            def _num(block, key, default=None):
                if not isinstance(block, dict) or key not in block:
                    return default
                try:
                    return float(block[key])
                except (TypeError, ValueError):
                    return "bad"

            merged = deep_merge(engine.cfg.data, patch)
            mscoring = merged.get("scoring") or {}
            mplan = mscoring.get("score_plan")
            if mplan not in ("classic", "overlay", "independent"):
                return "评分方案必须是 classic/overlay/independent"
            weights = mscoring.get("weights") or {}
            wsum = 0.0
            for key, label in (
                ("latency", "延迟权重"),
                ("stability", "稳定性权重"),
                ("successRate", "成功率权重"),
            ):
                val = _num(weights, key)
                if val == "bad":
                    return "%s必须是数字" % label
                val = float(val if val is not None else 0)
                if val < 0:
                    return "%s不能为负数" % label
                wsum += val
            if wsum <= 0:
                return "延迟/稳定性/成功率权重不能全部为 0"
            for key, label, low, high in (
                ("qualified_score", "合格分数", 0, 100),
                ("min_samples", "最小样本数", 1, 100),
                ("window_minutes", "统计窗口（分钟）", 1, 1440),
                ("recent_n", "最近 N 次评分", 1, 100),
                ("cache_ttl_sec", "评分缓存 TTL（秒）", 0, 3600),
            ):
                val = _num(mscoring, key)
                if val == "bad":
                    return "%s必须是数字" % label
                if val is not None and (val < low or val > high):
                    return "%s必须在 %s–%s 之间" % (label, low, high)
            mgate = mscoring.get("health_gate") or {}
            for key, label, low, high in (
                ("last_n", "健康门槛检查最近 N 次", 1, 50),
                ("max_fail", "健康门槛允许失败次数", 0, 50),
                ("min_success_pct", "健康门槛成功率下限", 0, 100),
                ("min_latency_score", "健康门槛延迟分下限", 0, 100),
                ("min_stability_score", "健康门槛稳定性分下限", 0, 100),
            ):
                val = _num(mgate, key)
                if val == "bad":
                    return "%s必须是数字" % label
                if val is not None and (val < low or val > high):
                    return "%s必须在 %s–%s 之间" % (label, low, high)
            mcolor = mscoring.get("color") or {}
            for key, label, low, high in (
                ("green_max_ms", "颜色绿阈值", 0, 60000),
                ("yellow_max_ms", "颜色黄阈值", 0, 60000),
                ("window_minutes", "颜色评分窗口", 1, 720),
                ("observe_n", "颜色观察次数", 1, 50),
                ("gap_minutes", "颜色断档间隔", 1, 240),
            ):
                val = _num(mcolor, key)
                if val == "bad":
                    return "%s必须是数字" % label
                if val is not None and (val < low or val > high):
                    return "%s必须在 %s–%s 之间" % (label, low, high)
            msampling = merged.get("sampling") or {}
            stale = _num(msampling, "stale_minutes", 10)
            mactive = msampling.get("active") or {}
            if mactive.get("enabled", True):
                active_stale = _num(mactive, "stale_minutes", 10)
                if active_stale != "bad" and stale != "bad":
                    if float(active_stale) >= float(stale):
                        return (
                            "主动补测过期阈值（%s 分钟）必须小于数据新鲜度（%s 分钟），"
                            "否则节点过期后才触发补测，会反复卡死。请同时调大“数据新鲜度”或调小“补测过期阈值”"
                            % (active_stale, stale)
                        )
            rmode = merged.get("rule_priority_mode", "per_target")
            if rmode not in ("per_target", "global"):
                return "规则优先级模式必须是 per_target 或 global"
            mtargets = _num(merged, "max_targets_per_round", 2)
            if mtargets == "bad":
                return "每轮最多修改目标组数必须是数字"
            if mtargets < 1 or mtargets > 10:
                return "每轮最多修改目标组数必须在 1–10 之间"
            mstats = merged.get("node_stats") or {}
            if mstats.get("path") is not None and not isinstance(mstats.get("path"), str):
                return "节点长期统计数据库路径必须是字符串"
            for key, label, low, high in (
                ("max_mb", "节点长期统计数据库上限（MB）", 20, 5000),
                ("raw_days", "节点长期统计原始样本保留（天）", 1, 90),
                ("snapshot_days", "节点长期统计快照保留（天）", 1, 365),
                ("hourly_days", "节点长期统计小时聚合保留（天）", 7, 3650),
            ):
                val = _num(mstats, key)
                if val == "bad":
                    return "%s必须是数字" % label
                if val is not None and (val < low or val > high):
                    return "%s必须在 %s–%s 之间" % (label, low, high)
            return None

        def do_OPTIONS(self):
            if not self._guard():
                return
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self):
            if not self._guard():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            try:
                handler = GET_ROUTES.get(path)
                if handler is not None:
                    return getattr(self, handler)(path, query)
                if path in ("/", "/index.html"):
                    return self._static("index.html")
                return self._json({"error": "not found"}, 404)
            except Exception as exc:
                return self._json({"error": str(exc)}, 500)

        def _providers(self):
            out = []
            manual = engine.cfg.data.get("providers_manual") or {}
            for name, provider in engine.providers.items():
                if provider.get("vehicleType") == "Compatible":
                    continue
                snapshot = engine.db.get_provider_snapshot(name) or {}
                info = manual.get(name) or {}
                out.append(
                    {
                        "name": name,
                        "vehicleType": provider.get("vehicleType"),
                        "updated_at": provider.get("updatedAt", ""),
                        "nodes": len(provider.get("proxies") or []),
                        "diff": snapshot.get("diff", {}),
                        "manual": info,
                    }
                )
            return out

        def _static(self, name):
            path = os.path.join(static_dir, name)
            if not os.path.exists(path):
                return self._json({"error": "not found"}, 404)
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self._guard():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_json()
            try:
                handler = POST_ROUTES.get(path)
                if handler is not None:
                    return getattr(self, handler)(path, body)
                return self._json({"error": "not found"}, 404)
            except Exception as exc:
                return self._json({"error": str(exc)}, 500)
        def _get_api_cf_history(self, path, query):
            account = (query.get("account") or [""])[0]
            hours = int((query.get("hours") or ["26"])[0] or 26)
            since = int(time.time()) - max(1, min(24 * 90, hours)) * 3600
            with engine.lock:
                rows = engine.db.cf_history(
                    account, since=since, limit=20000
                )
            return self._json(
                {"account": account, "since": since, "history": rows}
            )

        def _get_api_cf_status(self, path, query):
            with engine.lock:
                return self._json(engine.cf_status())

        def _get_api_config_center_diff(self, path, query):
            pid = (query.get("id") or [""])[0]
            if not pid:
                return self._json({"error": "id required"}, 400)
            ver = (query.get("version") or [None])[0]
            against = (query.get("against") or ["active"])[0]
            av = (query.get("against_version") or [None])[0]
            return self._json(
                center.diff_profile(
                    pid,
                    int(ver) if ver else None,
                    against=against,
                    against_version=int(av) if av else None,
                )
            )

        def _get_api_config_center_export(self, path, query):
            pid = (query.get("id") or [""])[0]
            if not pid:
                return self._json({"error": "id required"}, 400)
            ver = (query.get("version") or [None])[0]
            secrets = (query.get("secrets") or ["0"])[0] in ("1", "true", "yes")
            if secrets:
                ok, why = access_mod.secret_export_allowed(
                    self._client_ip(), self._access_cfg()
                )
                if not ok:
                    return self._json({"error": why}, 403)
            text = center.export_yaml(
                pid, int(ver) if ver else None, include_secrets=secrets
            )
            name = "mihomo-%s%s.yaml" % (
                pid,
                "-v%s" % ver if ver else "",
            )
            return self._bytes(text.encode("utf-8"), "text/yaml; charset=utf-8", name)

        def _get_api_config_center_file(self, path, query):
            p = (query.get("path") or [""])[0]
            if not p:
                return self._json({"error": "path required"}, 400)
            res = center.read_file(p)
            kv = (center.kernel_info() or {}).get("version") or ""
            res["audit"] = center.audit_data(res["data"], kv)
            return self._json(res)

        def _get_api_config_center_overview(self, path, query):
            with engine.lock:
                disc = center.discover()
                profiles = center.list_profiles()
            disc["profiles"] = profiles
            disc["schema"] = {
                "fields": FIELD_DOCS,
                "sections": SECTION_SPECS,
                "array_templates": ARRAY_TEMPLATES,
                "mask": MASK,
            }
            return self._json(disc)

        def _get_api_config_center_profile(self, path, query):
            pid = (query.get("id") or [""])[0]
            if not pid:
                return self._json({"error": "id required"}, 400)
            ver = (query.get("version") or [None])[0]
            res = center.get_version(pid, int(ver) if ver else None)
            kv = (center.kernel_info() or {}).get("version") or ""
            res["audit"] = center.audit_data(res["data"], kv)
            return self._json(res)

        def _get_api_config_center_schema(self, path, query):
            return self._json(
                {
                    "fields": FIELD_DOCS,
                    "sections": SECTION_SPECS,
                    "array_templates": ARRAY_TEMPLATES,
                    "mask": MASK,
                }
            )

        def _get_api_config_export(self, path, query):
            include = (query.get("include_secrets") or ["0"])[0] == "1"
            if include:
                ok, why = access_mod.secret_export_allowed(
                    self._client_ip(), self._access_cfg()
                )
                if not ok:
                    return self._json({"error": why}, 403)
            with engine.lock:
                data = json.loads(
                    json.dumps(engine.cfg.data, ensure_ascii=False)
                )
                if not include:
                    data.pop("_secrets_configured", None)
                    tel = data.get("telegram")
                    if isinstance(tel, dict):
                        tel["token"] = ""
                    mih = data.get("mihomo")
                    if isinstance(mih, dict):
                        mih["secret"] = ""
                    cloud_out = data.get("cloudflare")
                    if isinstance(cloud_out, dict):
                        for acc in cloud_out.get("accounts") or []:
                            if isinstance(acc, dict):
                                acc["api_token"] = "" ""
                wrapper = {
                    "exported_at": int(time.time()),
                    "app": "router-ui",
                    "config_version": data.get("config_version", 1),
                    "include_secrets": include,
                    "config": data,
                }
            raw = json.dumps(
                wrapper, ensure_ascii=False, indent=2
            ).encode("utf-8")
            return self._bytes(
                raw,
                "application/json; charset=utf-8",
                "router-ui-config.json",
            )

        def _get_api_connections_stats(self, path, query):
            scope_type = (query.get("scope_type") or ["provider"])[0]
            scope_name = (query.get("scope_name") or [""])[0]
            hours = int((query.get("hours") or ["1"])[0] or 1)
            with engine.lock:
                data = engine.connection_series(
                    scope_type, scope_name, hours
                )
            return self._json(data)

        def _get_api_db_stats(self, path, query):
            with engine.lock:
                last_prune = None
                try:
                    raw_prune = engine.db.get_meta("last_prune")
                    if raw_prune:
                        last_prune = json.loads(raw_prune)
                except Exception:
                    last_prune = None
                return self._json(
                    {
                        "tables": engine.db.table_stats(),
                        "size_mb": round(engine._db_size_mb(), 2),
                        "limits": engine.cfg.data.get("database"),
                        "last_prune": last_prune,
                        "roll": engine.roll_status(),
                        "roll_history": engine.db.roll_history(),
                    }
                )

        def _get_api_decisions(self, path, query):
            limit = int((query.get("limit") or ["200"])[0])
            group_name = (query.get("group") or [None])[0]
            return self._json(engine.db.list_decisions(limit, group_name))

        def _get_api_diagnostic(self, path, query):
            with engine.lock:
                payload = {
                    "health": engine.health_summary(),
                    "resources": engine.resource_status(),
                    "storage": engine.storage_info(),
                    "config": self._sanitize(engine.cfg.data),
                    "decisions": engine.db.list_decisions(100),
                    "notify_log": engine.db.list_notify_log(50),
                    "groups": engine.group_summary(),
                }
            return self._json(payload)

        def _get_api_diagnostics_config(self, path, query):
            with engine.lock:
                return self._json(engine.config_diagnostics())

        def _get_api_egress_groups(self, path, query):
            with engine.lock:
                return self._json(engine.egress_overview())

        def _get_api_egress_history(self, path, query):
            group_name = (query.get("group") or [""])[0]
            ip = (query.get("ip") or [""])[0]
            hours = (query.get("hours") or ["6"])[0]
            try:
                with engine.lock:
                    return self._json(
                        engine.egress_ip_history(
                            group_name, ip, hours
                        )
                    )
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)

        def _get_api_egress_meta(self, path, query):
            with engine.lock:
                return self._json(engine.egress_meta())

        def _get_api_export_pack(self, path, query):
            groups_raw = (query.get("groups") or [""])[0]
            providers_raw = (query.get("providers") or [""])[0]
            groups = [g for g in groups_raw.split(",") if g]
            providers = [p for p in providers_raw.split(",") if p]
            with engine.lock:
                data, meta = engine.export_data_pack(groups, providers)
            filename = "router-node-data-%s.zip" % time.strftime(
                "%Y%m%d-%H%M%S"
            )
            return self._bytes(data, "application/zip", filename)

        def _get_api_groups(self, path, query):
            with engine.lock:
                return self._json(engine.group_summary())

        def _get_api_health(self, path, query):
            cfg = self._access_cfg()
            ip = self._client_ip()
            secret_ok, secret_why = access_mod.secret_export_allowed(ip, cfg)
            return self._json(
                {
                    "ok": True,
                    "ts": int(time.time()),
                    "access": {
                        "source": str(ip or ""),
                        "loopback": access_mod.is_local_ip(ip),
                        "lan": access_mod.is_lan_ip(ip),
                        "secret_export": bool(secret_ok),
                        "secret_export_reason": "" if secret_ok else secret_why,
                        "allow_public": bool(cfg.get("allow_public")),
                        "host_check": cfg.get("host_check", True) is not False,
                    },
                }
            )

        def _get_api_health_overview(self, path, query):
            with engine.lock:
                return self._json(engine.health_summary())

        def _get_api_metrics(self, path, query):
            keys = list(query.get("key") or [])
            for item in query.get("keys") or []:
                keys.extend([k for k in item.split(",") if k])
            since = int((query.get("since") or ["0"])[0])
            limit = int((query.get("limit") or ["5000"])[0])
            series = {
                key: engine.db.metrics_series(key, since, limit)
                for key in keys
            }
            return self._json({"series": series})

        def _get_api_node_stats_node(self, path, query):
            uid = (query.get("uid") or [""])[0]
            if not uid:
                return self._json({"error": "uid required"}, 400)
            rng = int((query.get("range") or ["86400"])[0] or 0)
            start_ts = (query.get("start_ts") or [None])[0]
            end_ts = (query.get("end_ts") or [None])[0]
            with engine.lock:
                return self._json(
                    engine.node_stats.node_detail(
                        uid,
                        range_sec=rng,
                        start_ts=start_ts,
                        end_ts=end_ts,
                    )
                )

        def _get_api_node_stats_overview(self, path, query):
            provider = (query.get("provider") or [""])[0]
            group = (query.get("group") or [""])[0]
            rng = int((query.get("range") or ["86400"])[0] or 0)
            sort = (query.get("sort") or ["score"])[0]
            q = (query.get("q") or [""])[0]
            limit = int((query.get("limit") or ["500"])[0] or 500)
            with engine.lock:
                return self._json(
                    engine.node_stats.overview(
                        provider=provider,
                        group=group,
                        range_sec=rng,
                        sort=sort,
                        q=q,
                        limit=limit,
                    )
                )

        def _get_api_nodes(self, path, query):
            recent = int((query.get("recent") or ["0"])[0] or 0)
            with engine.lock:
                return self._json(engine.node_summary(recent=recent))

        def _get_api_notify_log(self, path, query):
            limit = int((query.get("limit") or ["200"])[0])
            return self._json(engine.db.list_notify_log(limit))

        def _get_api_overview(self, path, query):
            with engine.lock:
                return self._json(
                    {
                        "groups": engine.group_summary(),
                        "sets": engine.sets_summary(),
                        "counts": {
                            "groups": len(engine.groups()),
                            "nodes": len(engine.all_node_map()),
                            "sets": len(engine.cfg.data.get("sets") or []),
                        },
                    }
                )

        def _get_api_passive_live(self, path, query):
            return self._json(engine.passive_live())

        def _get_api_passive_overview(self, path, query):
            hours = int((query.get("hours") or ["24"])[0] or 24)
            # 只读数据库聚合，不持 engine.lock，避免拖住调度线程
            return self._json(engine.passive_overview(hours=hours))

        def _get_api_passive_series(self, path, query):
            node = (query.get("node") or [""])[0]
            hours = int((query.get("hours") or ["6"])[0] or 6)
            return self._json(engine.passive_series(node, hours=hours))

        def _get_api_providers(self, path, query):
            return self._json(self._providers())

        def _get_api_recommendations(self, path, query):
            with engine.lock:
                return self._json(engine.recommendations())

        def _get_api_resources(self, path, query):
            with engine.lock:
                return self._json(engine.resource_status())

        def _get_api_rules(self, path, query):
            with engine.lock:
                return self._json(
                    {
                        "rules": engine.cfg.data.get("rules") or [],
                        "metrics": METRICS,
                        "operators": OPERATORS,
                        "groups": sorted(
                            name
                            for name in engine.groups().keys()
                            if not name.startswith("__")
                        ),
                        "group_enabled": {
                            name: engine.group_enabled(name)
                            for name in sorted(engine.groups().keys())
                        },
                        "providers": sorted(
                            [
                                name
                                for name, provider in engine.providers.items()
                                if provider.get("vehicleType") != "Compatible"
                            ]
                        ),
                        "sets": [
                            {
                                "id": item.get("id"),
                                "name": item.get("name") or item.get("id"),
                            }
                            for item in engine.cfg.data.get("sets") or []
                        ],
                        "priority_mode": engine.cfg.data.get(
                            "rule_priority_mode", "per_target"
                        ),
                        "max_targets_per_round": engine.cfg.data.get(
                            "max_targets_per_round", 2
                        ),
                        "preview_refresh_sec": (engine.cfg.data.get("ui") or {}).get(
                            "rule_preview_refresh_sec", 15
                        ),
                    }
                )

        def _get_api_samples(self, path, query):
            node = (query.get("node") or [None])[0]
            nodes_raw = (query.get("nodes") or [None])[0]
            since = int((query.get("since") or ["0"])[0])
            limit = int((query.get("limit") or ["5000"])[0])
            if nodes_raw:
                nodes = [n for n in nodes_raw.split(",") if n]
                return self._json(
                    engine.db.samples_series_multi(
                        nodes=nodes, since=since, limit=limit
                    )
                )
            return self._json(
                engine.db.samples_series(node=node, since=since, limit=limit)
            )

        def _get_api_selections(self, path, query):
            since = int((query.get("since") or ["0"])[0])
            group_name = (query.get("group") or [None])[0]
            limit = int((query.get("limit") or ["5000"])[0])
            return self._json(
                engine.db.selections_since(since, group_name, limit)
            )

        def _get_api_sets(self, path, query):
            with engine.lock:
                return self._json(
                    {
                        "sets": engine.cfg.data.get("sets") or [],
                        "summary": engine.sets_summary(),
                    }
                )

        def _get_api_settings(self, path, query):
            return self._json(self._sanitize(engine.cfg.data))

        def _get_api_status(self, path, query):
            with engine.lock:
                return self._json(engine.status())

        def _get_api_storage(self, path, query):
            with engine.lock:
                return self._json(engine.storage_info())

        def _get_api_traffic(self, path, query):
            scope_type = (query.get("scope_type") or ["kernel"])[0]
            scope_name = (query.get("scope_name") or [""])[0]
            period = (query.get("period") or ["today"])[0]
            with engine.lock:
                usage = engine.quota_usage(scope_type, scope_name, period)
                nodes = engine.scope_nodes(scope_type, scope_name)
                if period == "month":
                    quota = (engine.cfg.data.get("traffic_quotas") or {}).get(
                        engine.quota_key(scope_type, scope_name), {}
                    )
                    start, end = engine.month_window(
                        quota.get("reset_day", 1)
                    )
                else:
                    import datetime as _dt

                    start = end = _dt.date.today().isoformat()
                if scope_type == "provider":
                    series = engine.db.traffic_series_by_provider(
                        scope_name, start, end
                    )
                else:
                    series = engine.db.traffic_series(nodes, start, end)
                return self._json({"usage": usage, "series": series})

        def _post_api_cf_refresh(self, path, body):
            engine.refresh_cf_all()
            with engine.lock:
                return self._json(engine.cf_status())

        def _post_api_cf_test(self, path, body):
            result = engine.cf_test(
                body.get("account_id"),
                body.get("api_token"),
                body.get("account_key") or body.get("name"),
            )
            return self._json(result)

        def _post_api_config_center_apply(self, path, body):
            pid = body.get("profile_id")
            ver = body.get("version")
            if not pid:
                return self._json({"error": "profile_id 必填"}, 400)
            res = center.apply(
                pid,
                int(ver) if ver is not None else None,
                target_path=body.get("target_path"),
                force=bool(body.get("force")),
                restart=path.endswith("apply-restart"),
                note=body.get("note") or "",
            )
            return self._json(res)

        def _post_api_config_center_cleanup(self, path, body):
            return self._json(center.cleanup_unedited())

        def _post_api_config_center_create(self, path, body):
            prof = center.create_profile(
                body.get("name") or "新配置方案",
                data=body.get("data") if isinstance(body.get("data"), dict) else None,
            )
            return self._json({"ok": True, "profile": prof})

        def _post_api_config_center_delete(self, path, body):
            pid = body.get("profile_id")
            if not pid:
                return self._json({"error": "profile_id 必填"}, 400)
            return self._json(center.delete_profile(pid))

        def _post_api_config_center_import(self, path, body):
            src = body.get("path")
            if not src:
                return self._json({"error": "path required"}, 400)
            prof = center.import_file(src, name=body.get("name"))
            return self._json({"ok": True, "profile": prof})

        def _post_api_config_center_restore(self, path, body):
            pid = body.get("profile_id")
            ver = body.get("version")
            if not pid or ver is None:
                return self._json({"error": "profile_id 和 version 必填"}, 400)
            res = center.restore_version(
                pid, int(ver), note=body.get("note") or ""
            )
            return self._json({"ok": True, **res})

        def _post_api_config_center_save(self, path, body):
            pid = body.get("profile_id")
            data = body.get("data")
            if not pid or not isinstance(data, dict):
                return self._json({"error": "profile_id 和 data 必填"}, 400)
            res = center.save_version(pid, data, note=body.get("note") or "")
            return self._json({"ok": True, **res})

        def _post_api_config_center_validate(self, path, body):
            pid = body.get("profile_id")
            ver = body.get("version")
            data = body.get("data")
            target = body.get("target_path")
            run_kernel = bool(body.get("run_kernel", True))
            if isinstance(data, dict):
                base_raw = None
                if pid:
                    try:
                        _m, _v, base_raw = center._load_version_raw(
                            pid, int(ver) if ver is not None else None
                        )
                    except Exception:
                        base_raw = None
                res = center.validate_data(
                    data,
                    base_data=base_raw,
                    target_path=target,
                    run_kernel=run_kernel,
                    profile_id=pid,
                    version=ver,
                )
                return self._json(res)
            if pid:
                _m, vmeta, raw = center._load_version_raw(
                    pid, int(ver) if ver is not None else None
                )
                res = center.validate_data(
                    raw,
                    base_data=None,
                    target_path=target,
                    run_kernel=run_kernel,
                    profile_id=pid,
                    version=vmeta.get("version"),
                )
                return self._json(res)
            return self._json({"error": "需要 profile_id 或 data"}, 400)

        def _post_api_config_center_workdraft(self, path, body):
            pid = body.get("profile_id")
            if not pid or not isinstance(body.get("data"), dict):
                return self._json({"error": "profile_id 和 data 必填"}, 400)
            res = center.save_workdraft(pid, body.get("version"), body["data"])
            return self._json(res)

        def _post_api_config_center_workdraft_discard(self, path, body):
            pid = body.get("profile_id")
            if not pid:
                return self._json({"error": "profile_id 必填"}, 400)
            return self._json(center.discard_workdraft(pid))

        def _post_api_config_import(self, path, body):
            incoming = body.get("config") if isinstance(body.get("config"), dict) else body
            if not isinstance(incoming, dict):
                return self._json({"error": "config 必须是对象"}, 400)
            incoming = json.loads(
                json.dumps(incoming, ensure_ascii=False)
            )
            incoming.pop("_secrets_configured", None)
            invalid = self._validate_settings_patch(incoming)
            if invalid:
                return self._json({"error": invalid}, 400)
            if isinstance(incoming.get("telegram"), dict):
                if not incoming["telegram"].get("token"):
                    incoming["telegram"].pop("token", None)
            if isinstance(incoming.get("mihomo"), dict):
                if not incoming["mihomo"].get("secret"):
                    incoming["mihomo"].pop("secret", None)
            backup_path = None
            if os.path.exists(engine.cfg.path):
                backup_path = "%s.bak-%s" % (
                    engine.cfg.path,
                    time.strftime("%Y%m%d-%H%M%S"),
                )
                try:
                    with open(engine.cfg.path, "rb") as src, open(
                        backup_path, "wb"
                    ) as dst:
                        dst.write(src.read())
                except Exception:
                    backup_path = None
            merged = deep_merge(DEFAULT_CONFIG, incoming)
            engine.cfg.save(merged)
            engine.diag_cache = None
            engine.score_cache = {}
            engine.db.add_decision(
                "manual",
                "-",
                "",
                "",
                "config_import",
                {"backup": backup_path},
            )
            return self._json(
                {
                    "ok": True,
                    "backup": backup_path,
                    "config": self._sanitize(engine.cfg.data),
                }
            )

        def _post_api_db_backup(self, path, body):
            with engine.lock:
                info = engine.db.backup()
            engine.db.add_decision(
                "manual", "-", "", "", "db_backup", info
            )
            return self._json({"ok": True, **info})

        def _post_api_db_prune(self, path, body):
            dbc = engine.cfg.data.get("database") or {}
            stats = engine.db.prune(
                samples_days=dbc.get("samples_days", 7),
                decisions_days=dbc.get("decisions_days", 30),
                max_mb=dbc.get("max_mb", 100),
                snapshots_days=dbc.get("snapshots_days", 3),
                cf_days=dbc.get("cf_days", 30),
                connection_days=dbc.get("connection_days", 3),
                passive_days=dbc.get("passive_days", 14),
            )
            if body.get("vacuum"):
                try:
                    stats["vacuum"] = engine.db.vacuum()
                    stats["vacuumed"] = True
                    stats["size_mb"] = stats["vacuum"]["size_mb"]
                except Exception as exc:
                    stats["vacuum_error"] = str(exc)
            engine.db.add_decision(
                "manual", "-", "", "", "db_prune", stats
            )
            return self._json({"ok": True, "stats": stats})

        def _post_api_egress_site_check(self, path, body):
            if not engine._site_check_sites():
                return self._json({"error": "未配置站点清单"}, 400)
            started = engine._spawn_site_check("manual")
            return self._json({"ok": True, "started": bool(started)})

        def _post_api_egress_switch(self, path, body):
            group_name = str(body.get("group") or "").strip()
            if not group_name:
                return self._json({"error": "group required"}, 400)
            try:
                with engine.lock:
                    result = engine.egress_switch(
                        group_name,
                        node=body.get("node"),
                        ip=body.get("ip"),
                    )
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            except RuntimeError as exc:
                return self._json({"error": str(exc)}, 502)
            return self._json(result)

        def _post_api_manual_switch(self, path, body):
            name = body.get("group")
            if not name or name not in engine.groups():
                return self._json({"error": "unknown group"}, 400)
            now = int(time.time())
            state = engine.db.get_group_state(name)
            state["last_manual_switch_at"] = now
            freeze = engine.cfg.data.get("freeze") or {}
            profile = engine.group_profile(name)
            if freeze.get("enabled", True) and profile.get(
                "freeze_enabled", True
            ):
                state["frozen_until"] = now + int(freeze.get("hours", 6)) * 3600
            engine.db.save_group_state(state)
            engine.db.add_decision(
                "manual",
                name,
                engine.proxies.get(name, {}).get("now", ""),
                body.get("node", ""),
                "manual_switch_api",
                {},
            )
            engine.notifier.send(
                "freeze",
                "手动切换：%s，已冻结 %s 小时"
                % (name, freeze.get("hours", 6)),
            )
            return self._json({"ok": True, "frozen_until": state["frozen_until"]})

        def _post_api_node_stats_export(self, path, body):
            res = engine.node_stats.export(body)
            if not res or not res[0]:
                return self._json(
                    {"error": "节点长期统计未开启或没有可导出数据"}, 400
                )
            filename, ctype, data = res
            return self._bytes(data, ctype, filename)

        def _post_api_node_stats_query(self, path, body):
            with engine.lock:
                return self._json(
                    engine.node_stats.overview(
                        provider=body.get("provider") or "",
                        group=body.get("group") or "",
                        range_sec=int(body.get("range") or 0),
                        sort=body.get("sort") or "score",
                        q=body.get("q") or "",
                        limit=int(body.get("limit") or 500),
                        filters=body.get("filters") or [],
                        logic=body.get("logic") or "and",
                        start_ts=body.get("start_ts"),
                        end_ts=body.get("end_ts"),
                        point_ts=body.get("point_ts"),
                        point_window_sec=body.get("point_window_sec") or 10,
                    )
                )

        def _post_api_pool(self, path, body):
            try:
                with engine.lock:
                    result = engine.pool_update(
                        body.get("group") or "",
                        body.get("op") or "",
                        body.get("member"),
                        body.get("fallback_group"),
                    )
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            return self._json(result)

        def _post_api_pool_switch_best(self, path, body):
            name = body.get("group")
            if not name:
                return self._json({"error": "group required"}, 400)
            try:
                with engine.lock:
                    result = engine.switch_pool_best(name)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            return self._json(result, 200 if result.get("ok") else 400)

        def _post_api_probe(self, path, body):
            return self._json(engine.active_probe(force=True))

        def _post_api_research(self, path, body):
            groups = body.get("groups") or []
            nodes = body.get("nodes") or []
            if not isinstance(groups, list) or not isinstance(
                nodes, list
            ):
                return self._json(
                    {"error": "groups/nodes must be lists"}, 400
                )
            hours = int(body.get("hours") or 6)
            if hours < 1 or hours > 72:
                return self._json({"error": "invalid hours"}, 400)
            override = body.get("override")
            if override is not None and not isinstance(override, dict):
                return self._json(
                    {"error": "override must be object"}, 400
                )
            with engine.lock:
                return self._json(
                    engine.research(
                        groups, nodes, hours, override
                    )
                )

        def _post_api_restart(self, path, body):
            def _restart():
                time.sleep(0.8)
                os._exit(0)

            threading.Thread(target=_restart, daemon=True).start()
            return self._json(
                {
                    "ok": True,
                    "message": "调度程序将在约 1 秒后重启，procd 会自动拉起（约 5 秒）",
                }
            )

        def _post_api_resume(self, path, body):
            engine.paused = False
            return self._json(
                {"ok": True, "paused": engine.paused}
            )

        def _post_api_rules(self, path, body):
            rules = body.get("rules")
            if not isinstance(rules, list):
                return self._json({"error": "rules must be a list"}, 400)
            errors = []
            for rule in rules:
                if rule.get("actions"):
                    errs, _warns = engine.validate_rule_v2(rule)
                    errors.extend(errs)
                else:
                    err = validate_rule(rule)
                    if err:
                        errors.append(err)
            if errors and not body.get("force"):
                return self._json({"error": "; ".join(errors)}, 400)
            if "mode" in body and body["mode"] not in ("off", "recommend", "switch"):
                return self._json({"error": "invalid mode"}, 400)
            engine.cfg.update({"rules": rules})
            engine.diag_cache = None
            return self._json({"ok": True, "rules": rules})

        def _post_api_rules_preview(self, path, body):
            rule = body.get("rule")
            if not isinstance(rule, dict):
                return self._json({"error": "rule required"}, 400)
            with engine.lock:
                return self._json(engine.preview_rule_v2(rule))

        def _post_api_rules_preview_all(self, path, body):
            rules = body.get("rules")
            if not isinstance(rules, list):
                return self._json({"error": "rules must be a list"}, 400)
            results = []
            with engine.lock:
                for rule in rules:
                    if not isinstance(rule, dict):
                        continue
                    try:
                        results.append(engine.preview_rule_v2(rule))
                    except Exception as exc:
                        results.append(
                            {
                                "name": rule.get("name") or rule.get("id"),
                                "ready": False,
                                "reason": "error",
                                "errors": [str(exc)],
                                "warnings": [],
                                "actions": [],
                                "targets": [],
                                "blocked_by": [],
                            }
                        )
            return self._json({"results": results})

        def _post_api_rules_test(self, path, body):
            rules = body.get("rules")
            if rules is None:
                rules = engine.cfg.data.get("rules") or []
            with engine.lock:
                results = engine.rules_test(rules)
            return self._json({"results": results})

        def _post_api_sets(self, path, body):
            sets = body.get("sets")
            if not isinstance(sets, list):
                return self._json({"error": "sets must be a list"}, 400)
            ids = [s.get("id") for s in sets if isinstance(s, dict)]
            if len(ids) != len(set(ids)):
                return self._json({"error": "集合 id 重复"}, 400)
            errors = []
            known = set(ids)
            for item in sets:
                for operand in item.get("operands") or []:
                    if operand not in known:
                        errors.append(
                            "集合 %s 引用了不存在的集合 %s"
                            % (item.get("id"), operand)
                        )
            if engine.proxies:
                for item in sets:
                    try:
                        engine.set_members(item)
                    except Exception as exc:
                        errors.append(str(exc))
            if errors and not body.get("force"):
                return self._json({"error": "; ".join(errors)}, 400)
            engine.cfg.update({"sets": sets})
            engine.diag_cache = None
            return self._json({"ok": True, "sets": sets})

        def _post_api_sets_preview(self, path, body):
            definition = body.get("definition")
            if not isinstance(definition, dict):
                return self._json({"error": "definition required"}, 400)
            definition = dict(definition)
            definition["id"] = "__preview__"
            with engine.lock:
                engine.set_cache.pop("__preview__", None)
                metrics = engine.set_metrics(definition)
                engine.set_cache.pop("__preview__", None)
            return self._json(metrics)

        def _post_api_settings(self, path, body):
            patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
            if not isinstance(patch, dict):
                return self._json({"error": "invalid patch"}, 400)
            patch = json.loads(json.dumps(patch, ensure_ascii=False))
            if "mode" in patch and patch["mode"] not in ("off", "recommend", "switch"):
                return self._json({"error": "invalid mode"}, 400)
            invalid = self._validate_settings_patch(patch)
            if invalid:
                return self._json({"error": invalid}, 400)
            if isinstance(patch.get("telegram"), dict):
                if not patch["telegram"].get("token"):
                    patch["telegram"].pop("token", None)
            if isinstance(patch.get("mihomo"), dict):
                if not patch["mihomo"].get("secret"):
                    patch["mihomo"].pop("secret", None)
            cf_patch = patch.get("cloudflare")
            if isinstance(cf_patch, dict) and isinstance(
                cf_patch.get("accounts"), list
            ):
                old_accounts = (
                    (engine.cfg.data.get("cloudflare") or {}).get(
                        "accounts"
                    )
                    or []
                )
                old_tokens = {}
                for item in old_accounts:
                    if not isinstance(item, dict):
                        continue
                    if item.get("name"):
                        old_tokens["name:" + str(item["name"])] = str(
                            item.get("api_token") or ""
                        )
                    if item.get("account_id"):
                        old_tokens[
                            "id:" + str(item["account_id"])
                        ] = str(item.get("api_token") or "")
                for acc in cf_patch["accounts"]:
                    if not isinstance(acc, dict):
                        continue
                    acc.pop("api_token_configured", None)
                    token = str(acc.get("api_token") or "").strip()
                    if not token:
                        token = old_tokens.get(
                            "name:" + str(acc.get("name") or ""), ""
                        ) or old_tokens.get(
                            "id:" + str(acc.get("account_id") or ""), ""
                        )
                    if token:
                        acc["api_token"] = token
            backup_info = None
            db_patch = patch.get("database")
            if isinstance(db_patch, dict) and db_patch.get("path"):
                target = str(db_patch["path"]).strip()
                parent = os.path.dirname(os.path.abspath(target))
                try:
                    os.makedirs(parent, exist_ok=True)
                except Exception as exc:
                    return self._json(
                        {"error": "数据库目录不可用: %s" % exc}, 400
                    )
                if not os.access(parent, os.W_OK):
                    return self._json(
                        {"error": "数据库目录不可写: %s" % parent}, 400
                    )
            if patch.get("reset_dry_run"):
                patch = dict(patch)
                patch.pop("reset_dry_run", None)
                patch.setdefault("dry_run", {})["until"] = None
            old_cfg = json.loads(
                json.dumps(engine.cfg.data, ensure_ascii=False)
            )
            db_patch = patch.get("database")
            if (
                isinstance(db_patch, dict)
                and db_patch.get("path")
                and os.path.abspath(str(db_patch["path"]).strip())
                != engine.db_path
            ):
                try:
                    backup_info = engine.db.backup()
                except Exception as exc:
                    return self._json(
                        {"error": "切换前备份旧数据库失败: %s" % exc},
                        500,
                    )
            engine.cfg.update(patch)
            engine.diag_cache = None
            engine.score_cache = {}
            if patch.get("mode") == "switch":
                dry = engine.cfg.data.get("dry_run") or {}
                if not dry.get("until") and int(dry.get("hours") or 0) > 0:
                    engine.cfg.update(
                        {
                            "dry_run": {
                                "until": int(time.time())
                                + int(dry["hours"]) * 3600
                            }
                        }
                    )
            changed = []
            for key in sorted(
                set(old_cfg.keys()) | set(engine.cfg.data.keys())
            ):
                if old_cfg.get(key) != engine.cfg.data.get(key):
                    changed.append(key)
            detail = {"changed": changed}
            if backup_info:
                detail["db_backup"] = backup_info.get("path")
            engine.db.add_decision(
                "manual", "-", "", "", "settings_update", detail
            )
            resp = self._sanitize(engine.cfg.data)
            if backup_info:
                resp["_db_backup"] = backup_info
            return self._json(resp)

        def _post_api_telegram_test(self, path, body):
            ok, err = engine.notifier.test()
            return self._json({"ok": ok, "error": err}, 200 if ok else 400)

        def _post_api_tick(self, path, body):
            engine.tick()
            return self._json({"ok": True, "last_tick": engine.last_tick})

        def _post_api_unfreeze(self, path, body):
            name = body.get("group")
            if not name or name not in engine.groups():
                return self._json({"error": "unknown group"}, 400)
            with engine.lock:
                result = engine.unfreeze_group(
                    name,
                    reset_anti_flap=bool(body.get("reset_anti_flap")),
                    evaluate=bool(body.get("evaluate")),
                )
            return self._json(result)


    return Handler


def make_server(engine, static_dir, listen="0.0.0.0", port=51890):
    handler = make_handler(engine, static_dir)
    httpd = ThreadingHTTPServer((listen, int(port)), handler)
    httpd.daemon_threads = True
    return httpd
