import copy
import json
import os

from .access import DEFAULT_ACCESS

# 配置结构版本：改动 DEFAULT_CONFIG 的键语义时 +1，并在 migrate() 里补迁移。
CONFIG_VERSION = 2

# 曾经存在、但代码从未读取的键；留在旧 config.json 里只会误导使用者。
DEAD_KEYS = (
    ("sampling", "active_concurrency"),
    ("sampling", "active_max_nodes"),
    ("passive_traffic", "store_days"),
)

DEFAULT_CONFIG = {
    "config_version": CONFIG_VERSION,
    "mode": "off",  # off | recommend | switch
    "manage_all_groups": False,  # true: manage every selector; false: only groups.{name}.enabled
    "mihomo": {
        "base_url": "http://127.0.0.1:9090",
        "secret": "",
        "config_path": "/cus/mihomo/config.yaml",
    },
    "router": {
        "listen": "0.0.0.0",
        "port": 51890,
        # 访问控制：只允许本机 + 局域网，公网来源直接 403（见 agent/access.py）
        "access": dict(DEFAULT_ACCESS),
    },
    "data_dir": "/opt/router-ui/data",
    "provider_dir": "/cus/mihomo/proxy_providers",
    "scoring": {
        "weights": {"latency": 50, "stability": 30, "successRate": 20},
        "qualified_score": 65,
        "min_samples": 5,
        "window_minutes": 45,
        "score_mode": "window",  # window | recent
        "recent_n": 4,
        "cache_ttl_sec": 300,
        # classic: 延迟+稳定性+成功率; overlay: 基础分+颜色修正; independent: 延迟+颜色质量
        "score_plan": "overlay",
        "color": {
            "green_max_ms": 350,
            "yellow_max_ms": 600,
            "window_minutes": 30,
            "observe_n": 6,
            "green_reward": 1.5,
            "green_reward_cap": 6,
            "green_reward_max_streak": 4,
            "latest_yellow_penalty": 8,
            "latest_red_penalty": 16,
            "other_yellow_penalty": 2,
            "other_red_penalty": 4,
            "penalty_cap": 24,
            "gap_minutes": 15,
            "gap_adaptive": True,
            "gap_penalty": 5,
            "gap_penalty_cap": 10,
            "red_streak_penalty": 8,
            "fallback_red_streak": 3,
            "red_debounce": True,
            "intensity": 1.0,
            "recency_decay": True,
            "recency_decay_floor": 0.5,
            "green_recovery_delay": 1,
        },
        "health_gate": {
            "enabled": True,
            "last_n": 4,
            "max_fail": 0,
            "min_success_pct": 100,
            "min_latency_score": 0,
            "min_stability_score": 0,
        },
    },
    "sampling": {
        "test_url": "http://www.gstatic.com/generate_204",
        "poll_seconds": 60,
        "connections_poll_seconds": 15,
        "min_test_interval_sec": 60,
        "stale_minutes": 10,
        "hot_stale_minutes": 3,
        "snapshot_interval_sec": 300,
        "active": {
            "enabled": False,
            "stale_minutes": 10,
            "max_nodes": 20,
            "concurrency": 4,
            "idle_window": "02:00-06:00",
            "idle_max_nodes": 40,
            "idle_concurrency": 6,
            "timeout_ms": 5000,
            "min_interval_sec": 60,
            "test_url": "",
        },
        "hot_probe": {
            "enabled": True,
            "interval_sec": 60,
            "timeout_ms": 3000,
            "concurrency": 2,
            "candidate_count": 3,
        },
        "provider_sync_interval_sec": 1800,
    },
    "egress": {
        "enabled": True,
        "groups": {},
        "rep_probe_interval_sec": 420,
        "current_ip_sibling_probe": True,
        "rep_timeout_ms": 3000,
        "same_ip_min_score": 60,
        "same_ip_timeout_ms": 2000,
        "other_ip_candidates": 3,
        "cf_pause_pct": 80,
        "same_ip_recent_sec": 900,
        "large_group_threshold": 150,
        # Top-K 备选轮询：只测最优的 K 个备选 IP 组，失效时全量补齐
        "rep_topk_enabled": True,
        "rep_topk_count": 5,
        "rep_topk_candidate_min_score": 60,
        "rep_topk_candidate_max_age_sec": 840,
        "rep_topk_full_interval_sec": 21600,
        "rep_topk_full_cooldown_sec": 300,
        "rep_topk_full_max_per_hour": 6,
        "rep_topk_fill_site_ok": True,
        # 站点可达性体检：验证 proxyip fallback 是否可用（真实站点请求）
        "site_check_enabled": True,
        "site_check_sites": [
            "https://locmod.com/",
            "https://www.xgdn.com/148.html",
            "https://www.cloudflare.com/",
        ],
        "site_check_rounds": 3,
        "site_check_pass_ratio": 0.5,
        "site_check_min_pass": 0,
        "site_check_interval_sec": 14400,
        "site_check_timeout_ms": 8000,
        "site_check_max_age_sec": 43200,
        "site_gate_enabled": True,
        "proxyip_geo_dir": "/www",
    },
    "dry_run": {"hours": 24, "until": None},
    "freeze": {"enabled": True, "hours": 6},
    "anti_flap": {
        "cooldown_sec": 900,
        "max_switches_per_hour": 3,
        "margin": 8,
        "confirm_rounds": 2,
        "rule_margin": 3,
        "emergency_enabled": True,
        "emergency_cooldown_sec": 60,
        "emergency_max_switches_per_hour": 15,
        "emergency_respect_freeze": False,
    },
    "fallback": {"allow_direct": True},
    "resource": {"max_loadavg": 4.0, "min_mem_available_mb": 150},
    "database": {
        "path": "",
        "max_mb": 150,
        "samples_days": 7,
        "decisions_days": 30,
        "snapshots_days": 3,
        "cf_days": 30,
        "connection_days": 3,
        "passive_days": 14,
        "site_days": 7,
        "roll_enabled": True,
        "roll_start_pct": 60,
        "roll_switch_pct": 88,
        "roll_warm_hours": 2,
        "roll_cleanup_sec": 600,
    },
    "node_stats": {
        "enabled": True,
        "path": "",
        "max_mb": 200,
        "raw_days": 7,
        "snapshot_days": 30,
        "hourly_days": 365,
    },
    "cloudflare": {
        "enabled": True,
        "poll_seconds": 300,
        "stale_minutes": 15,
        "daily_limit": 100000,
        "timeout_sec": 10,
        "retry_times": 3,
        "retry_backoff_sec": [1, 2, 4],
        "accounts": [],
    },
    "passive_traffic": {
        "enabled": True,
        "interval_sec": 1.0,
        "busy_loadavg": 6.0,
        "busy_interval_sec": 5.0,
        "min_active_mbps": 0.5,
        "stall_mbps": 0.2,
        "max_connections": 4000,
        "recent_seconds": 180,
        "exclude_hosts": [
            "www.gstatic.com",
            "connectivitycheck.gstatic.com",
            "cp.cloudflare.com",
        ],
        "exclude_node_prefixes": ["__probe_", "__rep_"],
    },
    "connections": {
        "load_penalty": {
            "enabled": True,
            "providers": ["cf456", "cf789"],
            "start_connections": 100,
            "max_penalty": 10,
        },
    },
    "groups": {},
    "rules": [],
    "rule_engine": "v2",  # v2: graph-style rules with actions; v1: legacy
    "rule_priority_mode": "per_target",  # per_target | global
    "max_targets_per_round": 2,
    "ui": {"rule_preview_refresh_sec": 15, "log_dedupe_minutes": 5},
    "ui_prefs": {
        "active_tab": "status",
        "recommend": {"only_enabled": False, "only_selector": False},
        "logs": {"scope": "all", "mode": "all", "search": "", "groups": []},
    },
    "sets": [],
    "traffic_quotas": {},
    "telegram": {
        "enabled": False,
        "token": "",
        "chat_id": "",
        "proxy": "http://127.0.0.1:7890",
        "max_per_hour": 10,
        "events": {
            "switch": True,
            "fallback": True,
            "freeze": True,
            "error": True,
            "rule": False,
            "failure": False,
            "provider_update": False,
        },
    },
    "providers_manual": {},
    "builtin_exclude": ["DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"],
}


def deep_merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def migrate(data):
    """Bring a merged config dict up to CONFIG_VERSION, in place.

    Only removes keys that the code never read (DEAD_KEYS) and bumps
    ``config_version``. Everything else is left untouched so unknown or
    future keys survive a downgrade/upgrade cycle.

    Returns True when something changed and the caller should persist it.
    """
    if not isinstance(data, dict):
        return False
    changed = False
    for section, key in DEAD_KEYS:
        block = data.get(section)
        if isinstance(block, dict) and key in block:
            block.pop(key, None)
            changed = True
    if data.get("config_version") != CONFIG_VERSION:
        data["config_version"] = CONFIG_VERSION
        changed = True
    return changed


class Config:
    def __init__(self, path):
        self.path = path
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.load()

    def load(self):
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                user = json.load(f)
            self.data = deep_merge(DEFAULT_CONFIG, user)
            if migrate(self.data):
                try:
                    self.save()
                except OSError:
                    pass
        return self.data

    def save(self, data=None):
        if data is not None:
            self.data = deep_merge(DEFAULT_CONFIG, data)
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def update(self, patch):
        self.data = deep_merge(self.data, patch)
        self.save()
        return self.data
