import calendar
import csv
import datetime
import io
import json
import os
import re
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

from .cloudflare import fetch_account_usage, utc_day_window
from .config import Config, deep_merge
from .db import DB
from .mihomo import (
    Mihomo,
    MihomoError,
    build_fingerprint_map,
    collect_samples,
)
from .notify import Notifier
from .nodestats import NodeStats
from .passive import PassiveCollector, aggregate_rows, parse_cf_node
from .rules import compare, eval_condition, validate_rule

BUILTIN_POLICIES = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"}
KERNEL_TOTAL_KEY = "__KERNEL_TOTAL__"


def is_builtin(name):
    return (name or "").strip().upper() in BUILTIN_POLICIES


def latency_score(values):
    vals = [v for v in values if v and v > 0]
    if not vals:
        return 0
    avg = sum(vals) / len(vals)
    if avg <= 50:
        return 100
    if avg >= 5000:
        return 0
    import math

    min_log = math.log(50)
    max_log = math.log(5000)
    return round(100 * (1 - (math.log(avg) - min_log) / (max_log - min_log)))


def stability_score(values):
    vals = [v for v in values if v and v > 0]
    if not vals:
        return 0
    if len(vals) < 2:
        return 50
    mean = sum(vals) / len(vals)
    if mean <= 0:
        return 0
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    cv = (var ** 0.5) / mean
    if cv <= 0.1:
        return 100
    if cv >= 0.5:
        return 0
    return round(100 * (1 - (cv - 0.1) / 0.4))


def sample_ok_delay(row):
    """A sample is a success only with a positive delay below the timeout."""
    try:
        delay = int(row.get("delay") or 0)
    except (TypeError, ValueError):
        return 0
    if row.get("ok") and 0 < delay < 5000:
        return delay
    return 0


def normalize_sample_rows(rows):
    """Dedupe by timestamp (kernel wins) and treat timeout/0 as failures."""
    by_ts = {}
    for row in rows or []:
        try:
            ts = int(row["ts"])
        except (KeyError, TypeError, ValueError):
            continue
        source = row.get("source") or ""
        current = by_ts.get(ts)
        if current is not None:
            if current.get("source") == "kernel" or source != "kernel":
                continue
        delay = int(row.get("delay") or 0)
        by_ts[ts] = {
            "ts": ts,
            "delay": delay,
            "ok": 1 if sample_ok_delay(row) else 0,
            "source": source,
        }
    return [by_ts[k] for k in sorted(by_ts)]


def clamp(value, low=0.0, high=100.0):
    return max(low, min(high, value))


class Engine:
    def __init__(self, config_path):
        self.config_path = config_path
        self.cfg = Config(config_path)
        self.data_dir = self.cfg.data["data_dir"]
        os.makedirs(self.data_dir, exist_ok=True)
        db_cfg = self.cfg.data.get("database") or {}
        db_path = (db_cfg.get("path") or "").strip()
        if not db_path:
            db_path = os.path.join(self.data_dir, "agent.db")
        db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self.db = DB(db_path)
        m = self.cfg.data["mihomo"]
        self.client = Mihomo(m.get("base_url"), m.get("secret", ""))
        self.notifier = Notifier(self.cfg, self.db)
        self._migrate_provider_manual_quota()
        self.lock = threading.RLock()
        self.proxies = {}
        self.providers = {}
        self.fp_map = {}
        self.now_map = {}
        self.agent_targets = {}
        self.score_cache = {}
        self.score_cache_ts = {}
        self.group_cache = {}
        self.qualified_cache = {}
        self.last_logged = {}
        self.last_tick = 0
        self.last_error = ""
        self.mihomo_ok = False
        self.version = ""
        self.resource_paused = False
        self.resource_info = {}
        self.connections_cache = {}
        self.conn_prev = {}
        self.conn_last_fetch = 0
        self.last_rule_hit = None
        self.last_group_metrics = 0
        self.last_prune = 0
        self.last_node_snapshots = 0
        self.last_active_probe = 0
        self.active_probe_note = ""
        self.last_hot_probe = 0
        self.hot_probe_note = ""
        self.hot_probe_stats = {}
        self.last_provider_sync = 0
        self.last_egress_rep_probe = {}
        self.last_egress_sibling_probe = {}
        self.egress_rep_cursor = {}
        self.last_egress_probe = 0
        self.egress_probe_stats = {}
        self.egress_probed = {}
        self.egress_note = ""
        self.need_probe = False
        self.rule_log_seen = {}
        self.kernel_traffic_prev = None
        self.kernel_traffic_state = None
        self.kernel_traffic_meta_loaded = False
        self.node_provider_map = {}
        self.new_connections_cache = {}
        self.conn_baseline_done = False
        self.conn_history = []
        self.conn_minute_ts = None
        self.conn_minute_acc = {}
        self.cf_stop = threading.Event()
        self.cf_thread = None
        self.diag_cache = None
        self.set_cache = {}
        self.group_summary_cache = None
        self.paused = False
        self.started_at = int(time.time())
        self.last_full_run = 0.0
        self._stop = threading.Event()
        self._thread = None
        self.node_stats = NodeStats(self)
        self.passive = PassiveCollector(
            self.db,
            self.client,
            self._passive_provider_of,
            lambda: self.cfg.data.get("passive_traffic") or {},
        )

    def _passive_provider_of(self, node):
        provider = (self.node_provider_map or {}).get(node)
        if provider:
            return provider
        cf = parse_cf_node(node)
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

    # ---- lifecycle -----------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.cf_stop.clear()
        self._thread = threading.Thread(target=self._loop, name="engine", daemon=True)
        self._thread.start()
        if self.passive:
            self.passive.start()
        if not self.cf_thread or not self.cf_thread.is_alive():
            self.cf_thread = threading.Thread(
                target=self._cf_loop, name="cloudflare", daemon=True
            )
            self.cf_thread.start()

    def stop(self):
        self._stop.set()
        self.cf_stop.set()
        try:
            if self.passive:
                self.passive.stop()
        except Exception:
            pass

    # ---- cloudflare account stats ---------------------------------------
    def _cf_cfg(self):
        return self.cfg.data.get("cloudflare") or {}

    def _cf_accounts(self):
        return [
            item
            for item in (self._cf_cfg().get("accounts") or [])
            if isinstance(item, dict)
        ]

    def _cf_account_key(self, account, index=0):
        return str(
            account.get("name")
            or account.get("id")
            or account.get("provider")
            or account.get("account_id")
            or ("cf%d" % index)
        )

    def _cf_loop(self):
        while not self._stop.is_set() and not self.cf_stop.is_set():
            try:
                self.refresh_cf_all()
            except Exception as exc:
                self.last_error = "cf: %s" % exc
            interval = max(30, int(self._cf_cfg().get("poll_seconds") or 300))
            self.cf_stop.wait(interval)

    def cf_refresh_account(self, key, account):
        cloud = self._cf_cfg()
        token = str(account.get("api_token") or "").strip()
        account_id = str(account.get("account_id") or "").strip()
        now = int(time.time())
        if not account_id or not token:
            self.db.cf_save_failure(
                key,
                account_id,
                "auth_failed",
                "缺少 Account ID 或 API Token",
                0,
                now,
            )
            return {"ok": False, "status": "auth_failed", "error": "缺少凭据"}
        try:
            retries = int(
                cloud.get("retry_times")
                if cloud.get("retry_times") is not None
                else 3
            )
        except (TypeError, ValueError):
            retries = 3
        result = fetch_account_usage(
            account_id,
            token,
            daily_limit=int(
                account.get("daily_limit")
                or cloud.get("daily_limit")
                or 100000
            ),
            timeout=float(cloud.get("timeout_sec") or 10),
            retries=retries,
            backoff=cloud.get("retry_backoff_sec") or [1, 2, 4],
        )
        if result.get("ok"):
            self.db.cf_save_success(key, result, now)
        else:
            self.db.cf_save_failure(
                key,
                account_id,
                result.get("status") or "error",
                result.get("error") or "",
                result.get("retry_count") or 0,
                now,
            )
        return result

    def refresh_cf_all(self):
        keys = []
        for index, account in enumerate(self._cf_accounts()):
            if account.get("enabled") is False:
                continue
            key = self._cf_account_key(account, index)
            try:
                self.cf_refresh_account(key, account)
            except Exception as exc:
                self.db.cf_save_failure(
                    key,
                    account.get("account_id", ""),
                    "error",
                    str(exc),
                    0,
                    int(time.time()),
                )
            keys.append(key)
        return keys

    def cf_test(self, account_id=None, api_token=None, account_key=None):
        cloud = self._cf_cfg()
        token = str(api_token or "").strip()
        acc_id = str(account_id or "").strip()
        limit = cloud.get("daily_limit") or 100000
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            if (account_key and key == account_key) or (
                account_id
                and str(account.get("account_id") or "") == str(account_id)
            ):
                acc_id = acc_id or str(account.get("account_id") or "")
                if not token:
                    token = str(account.get("api_token") or "")
                limit = account.get("daily_limit") or limit
                break
        try:
            retries = int(
                cloud.get("retry_times")
                if cloud.get("retry_times") is not None
                else 3
            )
        except (TypeError, ValueError):
            retries = 3
        return fetch_account_usage(
            acc_id,
            token,
            daily_limit=int(limit),
            timeout=float(cloud.get("timeout_sec") or 10),
            retries=retries,
            backoff=cloud.get("retry_backoff_sec") or [1, 2, 4],
        )

    def cf_status(self):
        cloud = self._cf_cfg()
        stats = self.db.cf_get_stats()
        now = int(time.time())
        stale_sec = max(1, int(cloud.get("stale_minutes") or 15)) * 60
        start_dt, end_dt, reset_dt = utc_day_window(now)
        out = []
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            st = stats.get(key) or {}
            enabled = account.get("enabled") is not False
            account_id = str(account.get("account_id") or "")
            token_configured = bool(account.get("api_token"))
            last_ok = int(st.get("last_success_at") or 0)
            age = (now - last_ok) if last_ok else None
            raw_status = str(st.get("status") or "")
            failures = int(st.get("consecutive_failures") or 0)
            if not enabled:
                status = "disabled"
            elif not account_id and not token_configured:
                status = "unconfigured"
            elif not account_id or not token_configured:
                status = "auth_failed"
            elif raw_status == "auth_failed":
                status = "auth_failed"
            elif not last_ok:
                status = "retry" if st.get("fetched_at") else "pending"
            elif age is not None and age > stale_sec:
                status = "stale"
            elif failures > 0:
                status = "retry"
            else:
                status = "ok"
            out.append(
                {
                    "name": key,
                    "account_id": account_id,
                    "providers": account.get("providers") or [],
                    "enabled": enabled,
                    "token_configured": token_configured,
                    "daily_limit": int(
                        account.get("daily_limit")
                        or cloud.get("daily_limit")
                        or 100000
                    ),
                    "requests": int(st.get("requests") or 0),
                    "errors": int(st.get("errors") or 0),
                    "subrequests": int(st.get("subrequests") or 0),
                    "used_pct": float(st.get("used_pct") or 0),
                    "remaining_pct": float(st.get("remaining_pct") or 100),
                    "status": status,
                    "stale": bool(
                        last_ok and age is not None and age > stale_sec
                    ),
                    "age_sec": age,
                    "last_error": st.get("last_error") or "",
                    "retry_count": int(st.get("retry_count") or 0),
                    "consecutive_failures": failures,
                    "fetched_at": int(st.get("fetched_at") or 0),
                    "last_success_at": last_ok,
                    "period_start": st.get("period_start")
                    or start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "period_end": st.get("period_end")
                    or end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "reset_at": int(reset_dt.timestamp()),
                }
            )
        return {
            "enabled": bool(cloud.get("enabled", True)),
            "poll_seconds": int(cloud.get("poll_seconds") or 300),
            "stale_minutes": int(cloud.get("stale_minutes") or 15),
            "daily_limit": int(cloud.get("daily_limit") or 100000),
            "retry_times": int(
                cloud.get("retry_times")
                if cloud.get("retry_times") is not None
                else 3
            ),
            "retry_backoff_sec": cloud.get("retry_backoff_sec") or [1, 2, 4],
            "updated_at": now,
            "accounts": out,
        }

    def _cf_provider_map(self):
        mapping = {}
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            for provider in account.get("providers") or []:
                mapping.setdefault(str(provider), []).append(key)
            if account.get("provider"):
                mapping.setdefault(str(account["provider"]), []).append(key)
            if account.get("name"):
                mapping.setdefault(str(account["name"]), []).append(key)
        return mapping

    def _cf_keys_for_nodes(self, nodes):
        provider_of = self.node_provider_map or self._node_provider_map()
        accounts = {
            self._cf_account_key(account, index): account
            for index, account in enumerate(self._cf_accounts())
        }
        keys = []
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            providers = set(str(p) for p in (account.get("providers") or []))
            if account.get("provider"):
                providers.add(str(account["provider"]))
            if account.get("name"):
                providers.add(str(account["name"]))
            if any(provider_of.get(node) in providers for node in nodes):
                keys.append((key, account))
        return keys

    def _cf_rate_5m(self, account_key, now):
        try:
            rows = self.db.cf_history(
                account_key, since=now - 900, limit=2000
            )
        except Exception:
            return 0
        if not rows:
            return 0
        latest = rows[-1]
        target = now - 300
        base = rows[0]
        for row in rows:
            if int(row["ts"]) <= target:
                base = row
        delta = int(latest.get("requests") or 0) - int(
            base.get("requests") or 0
        )
        return max(0, delta)

    def cf_scope_summary(self, scope_type, scope_name):
        nodes = self.scope_nodes(scope_type, scope_name)
        pairs = self._cf_keys_for_nodes(nodes)
        if not pairs and scope_type == "provider":
            pmap = self._cf_provider_map()
            keys = pmap.get(scope_name) or []
            account_map = {
                self._cf_account_key(account, index): account
                for index, account in enumerate(self._cf_accounts())
            }
            pairs = [
                (key, account_map.get(key) or {}) for key in keys
            ]
        if not pairs:
            return None
        cloud = self._cf_cfg()
        stale_sec = max(1, int(cloud.get("stale_minutes") or 15)) * 60
        stats = self.db.cf_get_stats()
        now = int(time.time())
        ages = []
        valid = []
        stale_any = False
        for key, account in pairs:
            if account.get("enabled") is False:
                continue
            st = stats.get(key)
            if not st or not st.get("last_success_at"):
                stale_any = True
                continue
            age = now - int(st.get("last_success_at"))
            ages.append(age)
            if age > stale_sec or st.get("status") == "auth_failed":
                stale_any = True
                continue
            valid.append((key, st))
        if not valid:
            return {
                "fresh": 0,
                "age_sec": max(ages) if ages else None,
                "requests": None,
                "errors": None,
                "subrequests": None,
                "used_pct": None,
                "remaining_pct": None,
                "rate_5m": None,
            }
        return {
            "fresh": 0 if stale_any else 1,
            "age_sec": max(ages) if ages else None,
            "requests": sum(int(st.get("requests") or 0) for _k, st in valid),
            "errors": sum(int(st.get("errors") or 0) for _k, st in valid),
            "subrequests": sum(
                int(st.get("subrequests") or 0) for _k, st in valid
            ),
            "used_pct": max(float(st.get("used_pct") or 0) for _k, st in valid),
            "remaining_pct": min(
                float(st.get("remaining_pct") or 0) for _k, st in valid
            ),
            "rate_5m": sum(self._cf_rate_5m(key, now) for key, _st in valid),
        }

    # ---- connection load metrics / penalty ------------------------------
    def _tracked_connection_providers(self):
        providers = set()
        for account in self._cf_accounts():
            for provider in account.get("providers") or []:
                providers.add(str(provider))
            if account.get("provider"):
                providers.add(str(account["provider"]))
        penalty = (
            (self.cfg.data.get("connections") or {}).get("load_penalty") or {}
        )
        for provider in penalty.get("providers") or []:
            providers.add(str(provider))
        return providers

    def _flush_connection_minute(self):
        if self.conn_minute_ts is None or not self.conn_minute_acc:
            return
        provider_of = self.node_provider_map or self._node_provider_map()
        rows = []
        for node, acc in self.conn_minute_acc.items():
            active_sum, count, new_sum = acc
            rows.append(
                (
                    int(self.conn_minute_ts),
                    node,
                    provider_of.get(node, ""),
                    round(active_sum / max(1, count), 2),
                    int(new_sum),
                )
            )
        try:
            self.db.upsert_connection_minute(rows)
        except Exception:
            pass
        self.conn_minute_acc = {}

    def _acc_connection_minute(self, ts, counts, new_counts):
        minute = int(ts) - (int(ts) % 60)
        if self.conn_minute_ts is None:
            self.conn_minute_ts = minute
        elif minute != self.conn_minute_ts:
            self._flush_connection_minute()
            self.conn_minute_ts = minute
        providers = self._tracked_connection_providers()
        if not providers:
            return
        provider_of = self.node_provider_map or self._node_provider_map()
        for node, provider in provider_of.items():
            if provider not in providers:
                continue
            acc = self.conn_minute_acc.setdefault(node, [0, 0, 0])
            acc[0] += int(counts.get(node, 0))
            acc[1] += 1
            acc[2] += int(new_counts.get(node, 0))

    def connection_scope_metrics(self, scope_type, scope_name, window_sec=300):
        nodes = self.scope_nodes(scope_type, scope_name)
        now = int(time.time())
        active = int(
            sum(int(self.connections_cache.get(node, 0)) for node in nodes)
        )
        samples = [
            item
            for item in self.conn_history
            if now - int(item.get("ts") or 0) <= window_sec
        ]
        new_total = 0
        actives = []
        for sample in samples:
            new_total += sum(
                int((sample.get("new") or {}).get(node, 0)) for node in nodes
            )
            actives.append(
                sum(
                    int((sample.get("active") or {}).get(node, 0))
                    for node in nodes
                )
            )
        avg = (
            round(sum(actives) / len(actives), 1)
            if actives
            else float(active)
        )
        return {
            "active": active,
            "avg_5m": avg,
            "new_5m": int(new_total),
            "samples": len(samples),
        }

    def connection_series(self, scope_type, scope_name, hours=1):
        nodes = self.scope_nodes(scope_type, scope_name)
        since = int(time.time() - max(1, int(hours)) * 3600)
        rows = self.db.connection_series(nodes, since)
        return {
            "current": self.connection_scope_metrics(scope_type, scope_name),
            "series": rows,
        }

    def _provider_of_node(self, node):
        provider = (self.node_provider_map or {}).get(node)
        if provider:
            return provider
        info = self.all_node_map().get(node) or {}
        return info.get("provider", "")

    def node_load_penalty(self, node):
        cfg = (
            (self.cfg.data.get("connections") or {}).get("load_penalty") or {}
        )
        active = int(self.connections_cache.get(node, 0))
        if not cfg.get("enabled", True):
            return 0.0, active
        allowed = [str(p) for p in (cfg.get("providers") or [])]
        if allowed and self._provider_of_node(node) not in allowed:
            return 0.0, active
        try:
            start = float(cfg.get("start_connections") or 100)
            max_penalty = float(cfg.get("max_penalty") or 0)
        except (TypeError, ValueError):
            return 0.0, active
        if max_penalty <= 0 or start <= 0 or active <= start:
            return 0.0, active
        penalty = min(max_penalty, (active - start) / start * max_penalty)
        return round(penalty, 2), active

    def effective_node_score(self, node, group=None):
        info = self.node_score(node, group=group)
        base = info.get("score")
        if base is None:
            return None, 0.0, 0
        penalty, active = self.node_load_penalty(node)
        return round(float(base) - penalty, 1), penalty, active

    def _loop(self):
        while not self._stop.is_set():
            sampling = self.cfg.data["sampling"]
            full_interval = max(10, int(sampling.get("poll_seconds") or 60))
            conn_interval = max(5, int(sampling.get("connections_poll_seconds") or 15))
            step = max(5, min(full_interval, conn_interval))
            now = time.time()
            try:
                if (
                    self.last_full_run == 0.0
                    or now - self.last_full_run >= full_interval - 1
                ):
                    self.last_full_run = now
                    self.tick()
                else:
                    self.refresh_connections()
            except Exception as exc:  # never let the scheduler die
                self.last_error = str(exc)
            self._stop.wait(step)

    # ---- resource guard -------------------------------------------------
    def _resource_state(self):
        info = {}
        ok = True
        try:
            load = os.getloadavg()[0]
            info["loadavg"] = round(load, 2)
            if load > float(self.cfg.data["resource"]["max_loadavg"]):
                ok = False
        except (AttributeError, OSError):
            pass
        try:
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        kb = int(line.split()[1])
                        mb = kb // 1024
                        info["mem_available_mb"] = mb
                        if mb < int(self.cfg.data["resource"]["min_mem_available_mb"]):
                            ok = False
                        break
        except OSError:
            pass
        return ok, info

    # ---- active probing -------------------------------------------------
    def group_enabled(self, name):
        if self.cfg.data.get("manage_all_groups"):
            return True
        return self.group_profile(name).get("enabled") is True

    def _in_window(self, window):
        text = (window or "").strip()
        if "-" not in text:
            return False
        start, end = text.split("-", 1)
        start = start.strip()[:5]
        end = end.strip()[:5]
        now_hm = time.strftime("%H:%M")
        if start <= end:
            return start <= now_hm <= end
        return now_hm >= start or now_hm <= end

    def probe_pool(self):
        pool = set()
        for name in self.groups():
            if name == "GLOBAL" or not self.group_enabled(name):
                continue
            for leaf in self._leaf_names(name):
                if leaf and not is_builtin(leaf):
                    pool.add(leaf)
        return sorted(pool)

    def _enabled_selector_groups(self):
        out = []
        for gname, group in self.groups().items():
            if gname == "GLOBAL" or not self.group_enabled(gname):
                continue
            if group.get("type") != "Selector":
                continue
            out.append(gname)
        return out

    def _current_leaf_of_group(self, group_name, depth=0):
        if depth > 6:
            return None
        group = self.proxies.get(group_name) or {}
        now = group.get("now")
        if not now or is_builtin(now):
            return None
        if now in self.groups():
            return self._current_leaf_of_group(now, depth + 1)
        return now

    def _direct_parent_group(self, leaf):
        groups = self.groups()
        for gname, group in groups.items():
            if gname == "GLOBAL" or not self.group_enabled(gname):
                continue
            if leaf in (group.get("all") or []):
                return gname
        return None

    def _collect_store_samples(self):
        providers = self.client.get_providers()
        rows = collect_samples(
            self.proxies, providers, self.cfg.data["sampling"]["test_url"]
        )
        filled = []
        for node, fp, provider, url, ts, delay, ok, source in rows:
            filled.append(
                (
                    node,
                    fp or self.fp_map.get(node, ""),
                    provider,
                    url,
                    ts,
                    delay,
                    ok,
                    source,
                )
            )
        inserted = self.db.insert_samples(filled)
        with self.lock:
            self.providers = providers
            self.node_provider_map = self._node_provider_map()
        try:
            self.node_stats.reconcile()
            self.node_stats.record_samples(filled)
        except Exception:
            pass
        return inserted

    def _invalidate_score_caches(self, nodes=None):
        with self.lock:
            if nodes is None:
                self.score_cache = {}
                self.score_cache_ts = {}
            else:
                targets = set(nodes)
                for key in list(self.score_cache.keys()):
                    node = key[1] if isinstance(key, tuple) and len(key) == 2 else key
                    if node in targets:
                        self.score_cache.pop(key, None)
                        self.score_cache_ts.pop(key, None)
            self.group_cache = {}
            self.qualified_cache = {}
            self.set_cache = {}
            self.group_summary_cache = None

    def _egress_cfg(self):
        return self.cfg.data.get("egress") or {}

    def _egress_groups(self):
        cfg = self._egress_cfg()
        if not cfg.get("enabled", True):
            return {}
        groups = cfg.get("groups") or {}
        return {k: v for k, v in groups.items() if isinstance(v, dict)}

    def _is_egress_group(self, name):
        return name in self._egress_groups()

    def _proxy_ip_of(self, node):
        m = re.search(r"-(?:\d{1,3}\.){3}\d{1,3}$", str(node or ""))
        if not m:
            return None
        ip = m.group(0)[1:]
        try:
            if all(0 <= int(p) <= 255 for p in ip.split(".")):
                return ip
        except Exception:
            pass
        return None

    def _egress_rep_nodes(self, group):
        info = self._egress_groups().get(group) or {}
        rep_group = info.get("rep_group")
        proxies = self.proxies or {}
        leaves = [n for n in self._leaf_names(group) if not is_builtin(n)]
        reps = {}
        if rep_group and rep_group in proxies:
            members = [
                n
                for n in ((proxies.get(rep_group) or {}).get("all") or [])
                if n in leaves
            ]
            for node in sorted(members):
                ip = self._proxy_ip_of(node)
                if ip and ip not in reps:
                    reps[ip] = node
        for node in sorted(leaves):
            ip = self._proxy_ip_of(node)
            if ip and ip not in reps:
                reps[ip] = node
        return list(reps.values())

    def _egress_rep_group_complete(self, group):
        info = self._egress_groups().get(group) or {}
        rep_group = info.get("rep_group")
        proxies = self.proxies or {}
        if not rep_group or rep_group not in proxies:
            return False
        leaves = [n for n in self._leaf_names(group) if not is_builtin(n)]
        ip_set = {self._proxy_ip_of(n) for n in leaves if self._proxy_ip_of(n)}
        if not ip_set:
            return False
        covered = set()
        for node in (proxies.get(rep_group) or {}).get("all") or []:
            if node in leaves:
                ip = self._proxy_ip_of(node)
                if ip:
                    covered.add(ip)
        return len(covered) >= len(ip_set)

    def _egress_sibling_nodes(self, group):
        current = self._current_leaf_of_group(group)
        ip = self._proxy_ip_of(current) if current else None
        if not ip:
            return []
        reps = {
            n
            for n in self._egress_rep_nodes(group)
            if self._proxy_ip_of(n) == ip
        }
        leaves = [
            n
            for n in self._leaf_names(group)
            if not is_builtin(n) and self._proxy_ip_of(n) == ip
        ]
        return sorted(
            n for n in leaves if n != current and n not in reps
        )

    def _egress_active_nodes(self, group):
        if not self._is_egress_group(group):
            return set(self._leaf_names(group))
        cfg = self._egress_cfg()
        now = int(time.time())
        leaves = set(n for n in self._leaf_names(group) if not is_builtin(n))
        active = set()
        for node in self._egress_rep_nodes(group):
            if node in leaves:
                active.add(node)
        current = self._current_leaf_of_group(group)
        if current and current in leaves:
            active.add(current)
        recent = self.egress_probed.get(group) or {}
        ttl = max(60, int(cfg.get("same_ip_recent_sec") or 900))
        for node, ts in list(recent.items()):
            if now - int(ts) <= ttl and node in leaves:
                active.add(node)
            elif now - int(ts) > ttl:
                recent.pop(node, None)
        return active

    def _store_probe_result(self, group, result, url, source="active_probe"):
        now = int(time.time())
        rows = []
        for node, delay in (result or {}).items():
            try:
                d = int(delay or 0)
            except (TypeError, ValueError):
                d = 0
            ok = 1 if d > 0 else 0
            provider = self._provider_of_node(node)
            fp = (self.fp_map or {}).get(node, "")
            rows.append((node, fp, provider, url, now, d, ok, source))
        inserted = 0
        if rows:
            inserted = self.db.insert_samples(rows)
            try:
                self.node_stats.record_samples(rows)
            except Exception:
                pass
            self._invalidate_score_caches([r[0] for r in rows])
        return inserted, rows

    def _egress_probe_single(self, group, node, url, timeout_ms):
        info = self._egress_groups().get(group) or {}
        probe_group = info.get("probe_group")
        if not probe_group or probe_group not in (self.proxies or {}):
            return None
        try:
            self.client.select(probe_group, node)
        except Exception:
            return None
        self.now_map[probe_group] = node
        self.agent_targets[probe_group] = node
        delay = int(self.client.delay(probe_group, url, timeout_ms) or 0)
        now = int(time.time())
        try:
            last_ts = self.db.latest_sample_ts(node, url)
            if last_ts and now <= int(last_ts):
                now = int(last_ts) + 1
        except Exception:
            pass
        ok = 1 if delay > 0 else 0
        provider = self._provider_of_node(node) or info.get("provider") or ""
        fp = (self.fp_map or {}).get(node, "")
        row = (node, fp, provider, url, now, delay, ok, "egress_probe")
        self.db.insert_samples([row])
        try:
            self.node_stats.record_samples([row])
        except Exception:
            pass
        self._invalidate_score_caches([node])
        self.egress_probed.setdefault(group, {})[node] = now
        return delay

    def _egress_rapid_qualify(self, group, candidates, url, timeout_ms):
        """当前出口故障时，把少量已成功的候选补测到可评分/可过健康门槛。"""
        if not candidates:
            return []
        scoring = self.cfg.data.get("scoring") or {}
        min_samples = max(1, int(scoring.get("min_samples") or 4))
        gate = scoring.get("health_gate") or {}
        gate_on = bool(gate.get("enabled", False))
        last_n = max(1, int(gate.get("last_n") or 4))
        max_candidates = 2
        max_extra = 4
        picked = 0
        extra = []
        ordered = sorted(
            candidates,
            key=lambda item: (int(item[1] or 10 ** 9), item[0]),
        )
        for node, first_delay in ordered:
            if picked >= max_candidates:
                break
            if not first_delay or int(first_delay) <= 0:
                continue
            picked += 1
            for _ in range(max_extra):
                try:
                    info = self.compute_node_score(node, group=group) or {}
                except Exception:
                    info = {}
                total = int(info.get("samples") or 0)
                recent_total = int(info.get("recent_total") or 0)
                needed = max(
                    min_samples - total,
                    (last_n - recent_total) if gate_on else 0,
                    0,
                )
                if needed <= 0:
                    break
                delay = self._egress_probe_single(group, node, url, timeout_ms)
                if delay is None:
                    break
                extra.append((node, delay))
                if delay <= 0:
                    break
        return extra

    def _egress_probe_failover(self, group, current_leaf, url):
        cfg = self._egress_cfg()
        timeout_ms = max(1000, int(cfg.get("same_ip_timeout_ms") or 2000))
        leaves = [n for n in self._leaf_names(group) if not is_builtin(n)]
        cur_ip = self._proxy_ip_of(current_leaf)
        same = sorted(
            n
            for n in leaves
            if n != current_leaf and cur_ip and self._proxy_ip_of(n) == cur_ip
        )
        probed = []
        ok_count = 0
        max_same = max(1, min(20, int(cfg.get("same_ip_max_probe") or 12)))
        for node in same[:max_same]:
            delay = self._egress_probe_single(group, node, url, timeout_ms)
            if delay is not None:
                probed.append((node, delay))
                if delay > 0:
                    ok_count += 1
        if ok_count == 0 and cur_ip:
            reps = [
                n
                for n in self._egress_rep_nodes(group)
                if self._proxy_ip_of(n) != cur_ip
            ]
            other_n = max(0, min(20, int(cfg.get("other_ip_candidates") or 3)))
            for node in sorted(reps)[:other_n]:
                delay = self._egress_probe_single(group, node, url, timeout_ms)
                if delay is not None:
                    probed.append((node, delay))
        candidates = [(n, d) for n, d in probed if d and int(d) > 0]
        if candidates:
            probed.extend(
                self._egress_rapid_qualify(group, candidates, url, timeout_ms)
            )
        return probed

    def egress_rep_probe(self):
        cfg = self._egress_cfg()
        if not cfg.get("enabled", True):
            return {"ok": False, "note": "出口 IP 单元模式未开启"}
        now = int(time.time())
        interval = max(60, int(cfg.get("rep_probe_interval_sec") or 420))
        timeout_ms = max(1000, int(cfg.get("rep_timeout_ms") or 3000))
        url = self.cfg.data["sampling"]["test_url"]
        pause_pct = float(cfg.get("cf_pause_pct") or 80)
        poll = max(
            10,
            int((self.cfg.data.get("sampling") or {}).get("poll_seconds") or 90),
        )
        tested = []
        skipped = []
        for group, info in self._egress_groups().items():
            if group not in self.groups():
                continue
            provider = str(info.get("provider") or "")
            if provider and pause_pct > 0:
                summary = self.cf_scope_summary("provider", provider)
                if (
                    summary
                    and summary.get("fresh")
                    and float(summary.get("used_pct") or 0) >= pause_pct
                ):
                    skipped.append(group)
                    continue
            rep_group = info.get("rep_group")
            complete = self._egress_rep_group_complete(group)
            ran = False
            mode = "group" if complete else "dynamic"
            rep_count = 0
            new_samples = 0
            sibling_count = 0
            if complete:
                if now - int(self.last_egress_rep_probe.get(group, 0)) >= interval:
                    try:
                        result = self.client.group_delay(
                            rep_group, url, timeout_ms
                        )
                    except Exception as exc:
                        self.egress_note = "出口代表探测失败：%s %s" % (
                            group,
                            exc,
                        )
                        result = None
                    if result is not None:
                        inserted, rows = self._store_probe_result(
                            rep_group, result, url, "egress_probe"
                        )
                        for node in (result or {}).keys():
                            self.egress_probed.setdefault(group, {})[node] = now
                        self.last_egress_rep_probe[group] = now
                        rep_count = len(result or {})
                        new_samples = inserted
                        ran = True
            else:
                reps = self._egress_rep_nodes(group)
                if reps:
                    slots = max(1, int(round(interval / float(poll))))
                    batch_n = max(1, (len(reps) + slots - 1) // slots)
                    cursor = int(self.egress_rep_cursor.get(group, 0))
                    batch = [
                        reps[(cursor + i) % len(reps)]
                        for i in range(min(batch_n, len(reps)))
                    ]
                    self.egress_rep_cursor[group] = (cursor + len(batch)) % len(
                        reps
                    )
                    for node in batch:
                        delay = self._egress_probe_single(
                            group, node, url, timeout_ms
                        )
                        if delay is not None:
                            rep_count += 1
                            new_samples += 1
                    self.last_egress_rep_probe[group] = now
                    ran = True
            if cfg.get("current_ip_sibling_probe", True):
                if now - int(self.last_egress_sibling_probe.get(group, 0)) >= interval:
                    siblings = self._egress_sibling_nodes(group)
                    for node in siblings:
                        delay = self._egress_probe_single(
                            group, node, url, timeout_ms
                        )
                        if delay is not None:
                            sibling_count += 1
                    self.last_egress_sibling_probe[group] = now
                    if sibling_count:
                        ran = True
            if ran:
                tested.append(
                    {
                        "group": group,
                        "rep_group": rep_group or "",
                        "mode": mode,
                        "nodes": rep_count,
                        "new_samples": new_samples,
                        "sibling_nodes": sibling_count,
                    }
                )
        if skipped:
            self.egress_note = (
                "CF 用量达到保护阈值，跳过代表/兄弟节点轮询："
                + "、".join(skipped)
            )
            self.last_egress_probe = now
            self.egress_probe_stats = {
                "ts": now,
                "tested": tested,
                "skipped": skipped,
            }
            return {
                "ok": True,
                "note": self.egress_note,
                "tested": tested,
                "skipped": skipped,
            }
        if tested:
            self.egress_note = "出口代表轮询：%s" % "；".join(
                "%s(%s%d%s)"
                % (
                    x["group"],
                    "动态" if x.get("mode") == "dynamic" else "",
                    x["nodes"],
                    (
                        "，兄弟+%d" % x["sibling_nodes"]
                        if x.get("sibling_nodes")
                        else ""
                    ),
                )
                for x in tested
            )
        self.last_egress_probe = now
        self.egress_probe_stats = {"ts": now, "tested": tested, "skipped": skipped}
        return {"ok": True, "note": self.egress_note, "tested": tested, "skipped": skipped}

    def _egress_node_view(self, group, node, current):
        info = {}
        try:
            info = self.node_score(node, group=group) or {}
        except Exception as exc:
            info = {"score": None, "error": str(exc)}
        base_score = info.get("score")
        eff_score = base_score
        penalty = 0.0
        active_conns = 0
        if base_score is not None:
            try:
                eff_score, penalty, active_conns = self.effective_node_score(
                    node, group=group
                )
            except Exception:
                eff_score, penalty, active_conns = base_score, 0.0, 0
        color_eval = info.get("color") or {}
        recent = []
        for item in color_eval.get("colors") or []:
            recent.append(
                {
                    "ts": int(item.get("ts") or 0),
                    "delay": int(item.get("delay") or 0),
                    "ok": bool(item.get("ok")),
                    "color": item.get("color") or "red",
                }
            )
        reasons = []
        last_ts = int(info.get("last_ts") or 0)
        has_samples = last_ts > 0
        if not has_samples:
            reasons = ["尚无测速样本（未测）；该 IP 分组还没有轮询记录"]
        else:
            for source in (
                info.get("ineligible_reasons") or [],
                info.get("gate_reasons") or [],
                [info.get("stale_reason")] if info.get("stale_reason") else [],
            ):
                for reason in source:
                    text = reason.get("text") if isinstance(reason, dict) else str(reason)
                    if text and text not in reasons:
                        reasons.append(text)
        ip = self._proxy_ip_of(node) or ""
        suffix = "-" + ip if ip else ""
        domain = node[: -len(suffix)] if suffix and node.endswith(suffix) else node
        return {
            "name": node,
            "domain": domain,
            "ip": ip,
            "provider": self._provider_of_node(node) or "",
            "is_current": node == current,
            "eligible": bool(info.get("eligible")),
            "qualified": bool(info.get("qualified")),
            "recent_pass": bool(info.get("recent_pass", False)),
            "stale": bool(info.get("stale", True)),
            "has_samples": has_samples,
            "last_ts": last_ts,
            "sample_count": int(info.get("samples") or 0),
            "age_sec": info.get("age_sec") if has_samples else None,
            "score": eff_score,
            "base_score": base_score,
            "load_penalty": round(float(penalty or 0), 1),
            "load_connections": int(active_conns or 0),
            "median_ms": info.get("median_ms"),
            "success_pct": info.get("success_pct"),
            "recent_ok": int(info.get("recent_ok") or 0),
            "recent_total": int(info.get("recent_total") or 0),
            "latest_color": info.get("latest_color"),
            "color_string": info.get("color_string") or "",
            "colors": recent,
            "reasons": reasons,
            "score_plan": info.get("score_plan") or "",
        }

    def _sort_egress_nodes(self, nodes):
        return sorted(
            nodes,
            key=lambda n: (
                0 if n.get("is_current") else 1,
                -float(n["score"]) if n.get("score") is not None else 1e9,
                0 if n.get("eligible") else 1,
                float(n["median_ms"]) if n.get("median_ms") is not None else 1e9,
                n.get("name") or "",
            ),
        )

    def _pick_egress_best_node(self, nodes, require_score=True):
        ranked = sorted(
            nodes,
            key=lambda n: (
                0 if n.get("eligible") else 1,
                -float(n["score"]) if n.get("score") is not None else 1e9,
                float(n["median_ms"]) if n.get("median_ms") is not None else 1e9,
                n.get("name") or "",
            ),
        )
        for item in ranked:
            if require_score and item.get("score") is None:
                continue
            return item
        return None

    def egress_meta(self):
        provider_of = self.node_provider_map or self._node_provider_map()
        groups = []
        internal = []
        for name, proxy in (self.proxies or {}).items():
            if not isinstance(proxy, dict) or not proxy.get("all"):
                continue
            if name.startswith("__"):
                internal.append(
                    {
                        "name": name,
                        "type": proxy.get("type") or "",
                        "node_count": len(proxy.get("all") or []),
                        "now": proxy.get("now") or "",
                    }
                )
                continue
            if name == "GLOBAL":
                continue
            group_names = self.groups()
            direct = list(proxy.get("all") or [])
            direct_groups = [n for n in direct if n in group_names]
            direct_leaves = [
                n for n in direct if n not in group_names and not is_builtin(n)
            ]
            ipv4 = [n for n in direct_leaves if self._proxy_ip_of(n)]
            providers = sorted(
                {
                    str(provider_of.get(n) or "")
                    for n in direct_leaves
                    if provider_of.get(n)
                }
            )
            groups.append(
                {
                    "name": name,
                    "type": proxy.get("type") or "",
                    "node_count": len(direct_leaves),
                    "child_group_count": len(direct_groups),
                    "ipv4_node_count": len(ipv4),
                    "ip_count": len({self._proxy_ip_of(n) for n in ipv4}),
                    "providers": providers,
                    "can_egress": (
                        len(direct_groups) == 0
                        and len(ipv4) > 0
                        and len(ipv4) == len(direct_leaves)
                    ),
                }
            )
        accounts = []
        for index, account in enumerate(self._cf_accounts()):
            accounts.append(
                {
                    "name": self._cf_account_key(account, index),
                    "providers": [
                        str(p) for p in (account.get("providers") or [])
                    ],
                    "enabled": account.get("enabled") is not False,
                }
            )
        provider_names = sorted(
            name
            for name, provider in (self.providers or {}).items()
            if provider.get("vehicleType") != "Compatible"
        )
        return {
            "ok": True,
            "groups": sorted(groups, key=lambda item: item["name"]),
            "internal_groups": sorted(
                internal, key=lambda item: item["name"]
            ),
            "providers": provider_names,
            "cf_accounts": accounts,
            "egress_groups": dict(self._egress_cfg().get("groups") or {}),
        }

    def egress_overview(self):
        cfg = self._egress_cfg()
        now = int(time.time())
        cf_data = None
        try:
            cf_data = self.cf_status()
        except Exception:
            cf_data = None
        accounts = (cf_data or {}).get("accounts") or []
        providers = []
        for group, info in self._egress_groups().items():
            group_def = self.groups().get(group)
            if not group_def:
                continue
            provider = str(info.get("provider") or "")
            current = self._current_leaf_of_group(group)
            current_ip = self._proxy_ip_of(current) if current else None
            leaves = []
            seen_leaves = set()
            for node in self._leaf_names(group):
                if is_builtin(node) or node in seen_leaves:
                    continue
                seen_leaves.add(node)
                leaves.append(node)
            by_ip = {}
            for node in leaves:
                ip = self._proxy_ip_of(node)
                if not ip:
                    continue
                by_ip.setdefault(ip, []).append(node)
            ip_groups = []
            total_qualified = 0
            total_eligible = 0
            total_untested = 0
            for ip, names in by_ip.items():
                views = [
                    self._egress_node_view(group, node, current) for node in names
                ]
                views = self._sort_egress_nodes(views)
                best = self._pick_egress_best_node(views, require_score=True)
                qualified = sum(1 for v in views if v.get("qualified"))
                eligible = sum(1 for v in views if v.get("eligible"))
                untested = sum(1 for v in views if not v.get("has_samples"))
                total_qualified += qualified
                total_eligible += eligible
                total_untested += untested
                ip_groups.append(
                    {
                        "ip": ip,
                        "is_current": ip == current_ip,
                        "node_count": len(views),
                        "qualified_count": qualified,
                        "eligible_count": eligible,
                        "untested_count": untested,
                        "best_score": best.get("score") if best else None,
                        "best_node": best.get("name") if best else None,
                        "nodes": views,
                    }
                )
            ip_groups.sort(
                key=lambda g: (
                    0 if g["is_current"] else 1,
                    -(float(g["best_score"]) if g["best_score"] is not None else -1),
                    -int(g["qualified_count"]),
                    tuple(int(p) for p in g["ip"].split(".")),
                )
            )
            cf_account = None
            for account in accounts:
                acc_providers = [str(p) for p in (account.get("providers") or [])]
                if provider and (
                    provider in acc_providers or provider == str(account.get("name"))
                ):
                    cf_account = account
                    break
            cf_summary = None
            if cf_account is None and provider:
                try:
                    cf_summary = self.cf_scope_summary("provider", provider)
                except Exception:
                    cf_summary = None
            pause_pct = float(cfg.get("cf_pause_pct") or 80)
            rep_paused = False
            if pause_pct > 0:
                used_pct = None
                data_fresh = False
                if cf_account:
                    used_pct = cf_account.get("used_pct")
                    data_fresh = (
                        cf_account.get("status") == "ok"
                        and not cf_account.get("stale")
                    )
                elif cf_summary:
                    used_pct = cf_summary.get("used_pct")
                    data_fresh = bool(cf_summary.get("fresh"))
                if (
                    used_pct is not None
                    and data_fresh
                    and float(used_pct) >= pause_pct
                ):
                    rep_paused = True
            providers.append(
                {
                    "group": group,
                    "provider": provider,
                    "rep_group": info.get("rep_group") or "",
                    "probe_group": info.get("probe_group") or "",
                    "current_node": current or "",
                    "current_ip": current_ip or "",
                    "node_count": len(leaves),
                    "ip_group_count": len(ip_groups),
                    "qualified_count": total_qualified,
                    "eligible_count": total_eligible,
                    "untested_count": total_untested,
                    "cf_pause_pct": pause_pct,
                    "rep_probe_paused": rep_paused,
                    "rep_probe_interval_sec": int(
                        cfg.get("rep_probe_interval_sec") or 420
                    ),
                    "rep_probe_mode": (
                        "group"
                        if self._egress_rep_group_complete(group)
                        else "dynamic"
                    ),
                    "current_ip_sibling_probe": bool(
                        cfg.get("current_ip_sibling_probe", True)
                    ),
                    "last_rep_probe_ts": int(self.last_egress_rep_probe.get(group, 0)),
                    "last_sibling_probe_ts": int(
                        self.last_egress_sibling_probe.get(group, 0)
                    ),
                    "cf": cf_account,
                    "cf_summary": cf_summary,
                    "groups": ip_groups,
                }
            )
        return {
            "ok": True,
            "ts": now,
            "enabled": bool(cfg.get("enabled", True)),
            "same_ip_min_score": float(cfg.get("same_ip_min_score") or 60),
            "cf_pause_pct": float(cfg.get("cf_pause_pct") or 80),
            "current_ip_sibling_probe": bool(
                cfg.get("current_ip_sibling_probe", True)
            ),
            "freeze_hours": int((self.cfg.data.get("freeze") or {}).get("hours") or 6),
            "providers": providers,
        }

    def egress_switch(self, group, node=None, ip=None):
        if group not in self._egress_groups():
            raise ValueError("不是出口 IP 单元策略组")
        group_def = self.groups().get(group)
        if not group_def or group_def.get("type") != "Selector":
            raise ValueError("策略组不是 Selector，无法手动切换")
        direct = list(group_def.get("all") or [])
        leaves = [
            n for n in self._leaf_names(group) if not is_builtin(n) and n in direct
        ]
        current = group_def.get("now")
        current_leaf = self._current_leaf_of_group(group) or current
        target = (node or "").strip()
        via = "node"
        if target:
            if target not in leaves:
                raise ValueError("目标节点不在该出口组中")
        elif ip:
            via = "ip"
            ip = str(ip).strip()
            same = [n for n in leaves if self._proxy_ip_of(n) == ip]
            if not same:
                raise ValueError("该 IP 分组不存在于当前出口组")
            views = [self._egress_node_view(group, n, current_leaf) for n in same]
            best = self._pick_egress_best_node(views)
            if not best:
                raise ValueError("该 IP 分组暂无可用节点")
            target = best["name"]
        else:
            raise ValueError("需要指定 node 或 ip")
        state = self.db.get_group_state(group)
        if target == current:
            return {
                "ok": True,
                "status": "same",
                "target": target,
                "group": group,
                "frozen_until": state.get("frozen_until"),
            }
        try:
            self.client.select(group, target)
        except Exception as exc:
            raise RuntimeError("切换失败：%s" % exc)
        now_ts = int(time.time())
        state["last_manual_switch_at"] = now_ts
        freeze = self.cfg.data.get("freeze") or {}
        profile = self.group_profile(group)
        freeze_enabled = bool(
            freeze.get("enabled", True) and profile.get("freeze_enabled", True)
        )
        if freeze_enabled:
            state["frozen_until"] = now_ts + int(freeze.get("hours") or 6) * 3600
        self.db.save_group_state(state)
        self.agent_targets[group] = target
        self.now_map[group] = target
        if group in self.proxies:
            self.proxies[group]["now"] = target
        self.group_cache = {}
        self.qualified_cache = {}
        self.set_cache = {}
        self.group_summary_cache = None
        detail = {
            "via": "egress_panel_" + via,
            "from_ip": self._proxy_ip_of(current_leaf) if current_leaf else None,
            "to_ip": self._proxy_ip_of(target),
            "freeze_enabled": freeze_enabled,
        }
        self.db.add_decision(
            "manual", group, current_leaf or "", target, "manual_egress_switch", detail
        )
        if freeze_enabled:
            self.notifier.send(
                "freeze",
                "手动切换：%s → %s，已冻结 %s 小时"
                % (group, target, freeze.get("hours") or 6),
            )
        else:
            self.notifier.send(
                "switch", "手动切换：%s → %s" % (group, target)
            )
        return {
            "ok": True,
            "status": "switched",
            "target": target,
            "group": group,
            "via": via,
            "freeze_enabled": freeze_enabled,
            "frozen_until": state.get("frozen_until"),
        }

    def hot_probe(self):
        cfg = (self.cfg.data.get("sampling") or {}).get("hot_probe") or {}
        if not cfg.get("enabled", True):
            self.hot_probe_note = "当前节点热探测未开启"
            return {"ok": False, "note": self.hot_probe_note, "tested": 0}
        now = int(time.time())
        interval = max(30, int(cfg.get("interval_sec") or 60))
        timeout_ms = max(1000, int(cfg.get("timeout_ms") or 3000))
        concurrency = max(1, min(8, int(cfg.get("concurrency") or 2)))
        candidate_count = max(0, min(10, int(cfg.get("candidate_count") or 3)))
        url = self.cfg.data["sampling"]["test_url"]
        tasks = {}
        for gname in self._enabled_selector_groups():
            leaf = self._current_leaf_of_group(gname)
            if not leaf:
                continue
            if leaf not in tasks:
                parent = self._direct_parent_group(leaf) or gname
                tasks[leaf] = parent
        due = []
        for leaf, gname in tasks.items():
            latest = self.db.latest_sample_ts(leaf, url)
            age = now - latest if latest else 10 ** 9
            if age < interval:
                continue
            due.append((leaf, gname, age))
        if not due:
            self.last_hot_probe = now
            self.hot_probe_note = "当前节点样本都很新"
            self.hot_probe_stats = {
                "ts": now,
                "tested": [],
                "failed": [],
                "verified_groups": [],
                "count": 0,
            }
            return {"ok": True, "note": self.hot_probe_note, "tested": 0}

        def worker(item):
            leaf, gname, age = item
            delay = self.client.delay(gname, url, timeout_ms)
            return leaf, gname, delay, age

        results = []
        try:
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                for res in pool.map(worker, due):
                    results.append(res)
        except Exception as exc:
            self.hot_probe_note = "热探测异常：%s" % exc
            return {"ok": False, "note": self.hot_probe_note, "tested": 0}
        rows = []
        tested = []
        failed = []
        for leaf, gname, delay, age in results:
            ok = 1 if delay and int(delay) > 0 else 0
            ts = int(time.time())
            provider = self._provider_of_node(leaf)
            fp = (self.fp_map or {}).get(leaf, "")
            rows.append(
                (
                    leaf,
                    fp,
                    provider,
                    url,
                    ts,
                    int(delay or 0),
                    ok,
                    "hot_probe",
                )
            )
            tested.append(
                {
                    "node": leaf,
                    "group": gname,
                    "delay": int(delay or 0),
                    "ok": ok,
                    "age_sec": age,
                }
            )
            if not ok:
                failed.append((leaf, gname))
        if rows:
            self.db.insert_samples(rows)
            try:
                self.node_stats.record_samples(rows)
            except Exception:
                pass
        verified_groups = []
        if failed and candidate_count > 0:
            for leaf, gname in failed:
                parent = self._direct_parent_group(leaf) or gname
                if parent in verified_groups:
                    continue
                if self._is_egress_group(parent):
                    self._egress_probe_failover(parent, leaf, url)
                    verified_groups.append(parent)
                    continue
                leaf_count = len(
                    [n for n in self._leaf_names(parent) if not is_builtin(n)]
                )
                large_limit = int(self._egress_cfg().get("large_group_threshold") or 150)
                if leaf_count > large_limit:
                    continue
                verified_groups.append(parent)
                try:
                    result = self.client.group_delay(parent, url, timeout_ms)
                    self._store_probe_result(parent, result, url, "active_probe")
                except Exception:
                    pass
        self._invalidate_score_caches([leaf for leaf, _g, _d, _a in results])
        self.last_hot_probe = now
        failed_nodes = [leaf for leaf, _g in failed]
        self.hot_probe_note = (
            "热探测 %d 个当前节点，失败 %d 个"
            % (len(tested), len(failed_nodes))
        )
        if verified_groups:
            self.hot_probe_note += "；已补测组 " + "、".join(verified_groups)
        self.hot_probe_stats = {
            "ts": now,
            "tested": tested,
            "failed": failed_nodes,
            "verified_groups": verified_groups,
            "count": len(tested),
        }
        if failed_nodes:
            self.db.add_decision(
                "probe",
                "-",
                "",
                "",
                "hot_probe_failed",
                {
                    "failed": failed_nodes,
                    "tested": tested,
                    "verified_groups": verified_groups,
                },
            )
        return {
            "ok": True,
            "note": self.hot_probe_note,
            "tested": len(tested),
            "failed": failed_nodes,
            "verified_groups": verified_groups,
        }

    def active_probe(self, force=False):
        cfg = (self.cfg.data.get("sampling") or {}).get("active") or {}
        if not force and not cfg.get("enabled"):
            return {"ok": False, "note": "主动补测未开启"}
        now = int(time.time())
        interval = max(10, int(cfg.get("min_interval_sec") or 60))
        if not force and now - self.last_active_probe < interval:
            return {"ok": False, "note": "距离上次补测不足最小间隔"}
        idle = self._in_window(cfg.get("idle_window"))
        max_nodes = int(
            (cfg.get("idle_max_nodes") if idle else cfg.get("max_nodes")) or 20
        )
        stale_sec = int(cfg.get("stale_minutes") or 10) * 60
        url = cfg.get("test_url") or self.cfg.data["sampling"]["test_url"]
        timeout_ms = int(cfg.get("timeout_ms") or 5000)
        groups = self.groups()
        large_limit = int(self._egress_cfg().get("large_group_threshold") or 150)
        candidates = []
        skipped_large = []
        for gname, group in groups.items():
            if gname == "GLOBAL" or not self.group_enabled(gname):
                continue
            direct = group.get("all") or []
            leaves = [
                n for n in direct if n not in groups and not is_builtin(n)
            ]
            if not leaves:
                continue
            if self._is_egress_group(gname) or len(leaves) > large_limit:
                skipped_large.append("%s(%d)" % (gname, len(leaves)))
                continue
            stale = []
            for node in leaves:
                latest = self.db.latest_sample_ts(node, url)
                age = now - latest if latest else 10 ** 9
                if not latest or age >= stale_sec:
                    stale.append(age)
            if stale:
                candidates.append(
                    (max(stale), gname, len(leaves), len(stale))
                )
        if not candidates:
            self.active_probe_note = "已启用组的节点数据都很新（阈值 %s 分钟）" % cfg.get(
                "stale_minutes"
            )
            if skipped_large:
                self.active_probe_note += "；大组跳过整组补测：" + "、".join(skipped_large[:4])
            return {"ok": True, "note": self.active_probe_note, "count": 0}
        candidates.sort(reverse=True)
        chosen = []
        total = 0
        for _age, gname, size, stale_count in candidates:
            if chosen and total >= max_nodes:
                break
            chosen.append((gname, size, stale_count))
            total += size
        tested = []
        errors = []
        collected = 0
        for gname, size, stale_count in chosen:
            try:
                result = self.client.group_delay(gname, url, timeout_ms)
                inserted, _rows = self._store_probe_result(
                    gname, result, url, "active_probe"
                )
                collected += inserted
                tested.append(
                    {
                        "group": gname,
                        "nodes": size,
                        "stale": stale_count,
                        "results": len(result or {}),
                    }
                )
            except Exception as exc:
                errors.append("%s: %s" % (gname, exc))
        self.last_active_probe = now
        self.active_probe_note = "组测速 %d 组 / %d 个节点（%s）" % (
            len(tested),
            total,
            "闲时" if idle else "常规",
        )
        if skipped_large:
            self.active_probe_note += "；大组跳过：" + "、".join(skipped_large[:3])
        if errors:
            self.active_probe_note += "；" + "；".join(errors[:2])
        self.db.add_decision(
            "probe",
            "-",
            "",
            "",
            "active_probe",
            {
                "groups": tested,
                "count": total,
                "new_samples": collected,
                "idle": idle,
                "manual": bool(force),
                "errors": errors,
            },
        )
        return {
            "ok": True,
            "note": self.active_probe_note,
            "count": len(tested),
            "nodes": total,
            "groups": tested,
            "errors": errors,
        }

    # ---- reminders ------------------------------------------------------
    def tick(self):
        now = int(time.time())
        started = time.time()
        ok_tick = True
        with self.lock:
            self.group_cache = {}
            self.qualified_cache = {}
            self.set_cache = {}
            self.group_summary_cache = None
            ok, info = self._resource_state()
            self.resource_paused = not ok
            self.resource_info = info
        try:
            self.refresh()
            self.refresh_connections()
            if not self.resource_paused and not self.paused:
                if self.need_probe:
                    self.need_probe = False
                    self.active_probe(force=True)
                else:
                    self.active_probe()
            if (
                self.cfg.data["mode"] != "off"
                and not self.resource_paused
                and not self.paused
            ):
                try:
                    self.hot_probe()
                except Exception as exc:
                    self.last_error = "hot_probe: %s" % exc
                try:
                    self.egress_rep_probe()
                except Exception as exc:
                    self.last_error = "egress_rep_probe: %s" % exc
                self.evaluate_all()
                if self.cfg.data.get("rule_engine", "v2") == "v2":
                    hit = self.evaluate_rules_v2()
                    legacy = self.evaluate_rules()
                    self.last_rule_hit = hit or legacy
                else:
                    self.last_rule_hit = self.evaluate_rules()
            self.record_group_metrics(now)
            self.record_node_snapshots(now)
            self.last_tick = now
            self.last_error = ""
        except Exception as exc:
            ok_tick = False
            self.last_error = str(exc)
            self.notifier.send("error", "调度器异常: %s" % exc)
        finally:
            self.db.add_metrics(
                [
                    (now, "tick_ms", int((time.time() - started) * 1000)),
                    (now, "tick_ok", 1 if ok_tick else 0),
                ]
            )
        if now - self.last_prune > 300:
            dbc = self.cfg.data["database"]
            self.db.prune(
                samples_days=dbc["samples_days"],
                decisions_days=dbc["decisions_days"],
                max_mb=dbc["max_mb"],
                snapshots_days=dbc.get("snapshots_days", 3),
                cf_days=dbc.get("cf_days", 30),
                connection_days=dbc.get("connection_days", 3),
                passive_days=dbc.get("passive_days", 14),
            )
            try:
                self.node_stats.maintain(now)
            except Exception:
                pass
            self.last_prune = now

    # ---- data refresh ---------------------------------------------------
    def refresh(self):
        now = int(time.time())
        proxies = self.client.get_proxies()
        sampling = self.cfg.data["sampling"]
        sync_interval = max(
            60, int(sampling.get("provider_sync_interval_sec") or 1800)
        )
        provider_due = (
            not self.providers
            or not self.node_provider_map
            or now - int(self.last_provider_sync or 0) >= sync_interval
        )
        providers = self.providers if not provider_due else self.client.get_providers()
        filled = []
        if provider_due:
            mcfg = self.cfg.data["mihomo"]
            self.fp_map = build_fingerprint_map(
                mcfg.get("config_path", ""), self.cfg.data["provider_dir"]
            )
            rows = collect_samples(
                proxies, providers, self.cfg.data["sampling"]["test_url"]
            )
            egress_providers = {
                str(info.get("provider"))
                for info in self._egress_groups().values()
                if info.get("provider")
            }
            for node, fp, provider, url, ts, delay, ok, source in rows:
                if provider in egress_providers:
                    continue
                filled.append(
                    (
                        node,
                        fp or self.fp_map.get(node, ""),
                        provider,
                        url,
                        ts,
                        delay,
                        ok,
                        source,
                    )
                )
            if filled:
                self.db.insert_samples(filled)
                self._invalidate_score_caches()
        with self.lock:
            if self.proxies:
                self.detect_manual(proxies)
            self.proxies = proxies
            if provider_due:
                self.providers = providers
                self.node_provider_map = self._node_provider_map()
                self.last_provider_sync = now
                self._backfill_traffic_providers()
            self.mihomo_ok = True
            try:
                self.version = str(self.client.version().get("version", ""))
            except Exception:
                pass
        if provider_due:
            self.update_providers(providers)
            try:
                self.node_stats.reconcile()
                if filled:
                    self.node_stats.record_samples(filled)
            except Exception:
                pass
        self.cleanup_pools()

    def detect_manual(self, proxies):
        now_ts = int(time.time())
        freeze = self.cfg.data["freeze"]
        for name, group in proxies.items():
            if not group.get("all"):
                continue
            if name.startswith("__"):
                self.now_map[name] = group.get("now")
                continue
            # url-test/fallback groups change `now` on their own; only a
            # selector's change can be a human action.
            if group.get("type") != "Selector":
                self.now_map[name] = group.get("now")
                continue
            current = group.get("now")
            previous = self.now_map.get(name)
            if previous and current and current != previous:
                if self.agent_targets.get(name) != current:
                    state = self.db.get_group_state(name)
                    state["last_manual_switch_at"] = now_ts
                    profile = self.group_profile(name)
                    if freeze.get("enabled", True) and profile.get(
                        "freeze_enabled", True
                    ):
                        state["frozen_until"] = now_ts + int(freeze["hours"]) * 3600
                    self.db.save_group_state(state)
                    self.db.add_decision(
                        "manual",
                        name,
                        previous,
                        current,
                        "manual_switch_detected",
                        {},
                    )
                    self.notifier.send(
                        "freeze", "手动切换：%s → %s，已冻结 %s 小时"
                        % (name, current, freeze.get("hours")),
                    )
            self.now_map[name] = current

    def update_providers(self, providers):
        for pname, provider in (providers or {}).items():
            if provider.get("vehicleType") == "Compatible":
                continue
            nodes = sorted(
                [n.get("name") for n in provider.get("proxies") or [] if n.get("name")]
            )
            snapshot = self.db.get_provider_snapshot(pname)
            if snapshot is None:
                self.db.save_provider_snapshot(
                    pname, provider.get("updatedAt", ""), nodes, {}
                )
                continue
            if snapshot["nodes"] == nodes and snapshot["updated_at"] == provider.get(
                "updatedAt", ""
            ):
                continue
            added = set(nodes) - set(snapshot["nodes"])
            removed = set(snapshot["nodes"]) - set(nodes)
            renamed = []
            for old in list(removed):
                old_fp = self.fp_map.get(old)
                if not old_fp:
                    continue
                for new in list(added):
                    if self.fp_map.get(new) == old_fp:
                        renamed.append([old, new])
                        self.db.rename_node_samples(old, new)
                        removed.discard(old)
                        added.discard(new)
                        break
            diff = {
                "added": sorted(added),
                "removed": sorted(removed),
                "renamed": renamed,
            }
            self.db.save_provider_snapshot(
                pname, provider.get("updatedAt", ""), nodes, diff
            )
            if added or removed or renamed:
                self.need_probe = True
                self.db.add_decision(
                    "provider_update", pname, "", "", "provider_update", diff
                )

    # ---- scoring --------------------------------------------------------
    def _color_thresholds(self, cfg, group=None):
        color = cfg.get("color") or {}
        try:
            green = float(color.get("green_max_ms", 350))
        except (TypeError, ValueError):
            green = 350.0
        try:
            yellow = float(color.get("yellow_max_ms", 600))
        except (TypeError, ValueError):
            yellow = 600.0
        if group:
            profile = self.group_profile(group)
            override = profile.get("color_thresholds") or {}
            try:
                if override.get("green_max_ms") not in (None, ""):
                    green = float(override["green_max_ms"])
                if override.get("yellow_max_ms") not in (None, ""):
                    yellow = float(override["yellow_max_ms"])
            except (TypeError, ValueError):
                pass
        if yellow < green:
            yellow = green
        return green, yellow

    def _color_eval(self, node, cfg, rows, now, thresholds=None, group=None):
        color = cfg.get("color") or {}
        green_max, yellow_max = thresholds or self._color_thresholds(cfg, group)
        window_min = max(1, int(color.get("window_minutes") or 30))
        observe_n = max(1, int(color.get("observe_n") or 6))
        stale_sec = int(self.cfg.data["sampling"].get("stale_minutes") or 10) * 60
        empty = {
            "available": False,
            "colors": [],
            "string": "",
            "latest_color": None,
            "green_streak": 0,
            "red_streak": 0,
            "gap_count": 0,
            "reward": 0,
            "latest_penalty": 0,
            "other_penalty": 0,
            "gap_penalty": 0,
            "red_penalty": 0,
            "adj_raw": 0,
            "adj": 0,
            "quality": None,
            "only_fallback": False,
            "stale": True,
            "age_sec": None,
            "green_max_ms": green_max,
            "yellow_max_ms": yellow_max,
            "threshold_group": group or "",
            "window_minutes": window_min,
            "observe_n": observe_n,
        }
        normalized = normalize_sample_rows(rows)
        cutoff = now - window_min * 60
        normalized = [r for r in normalized if int(r["ts"]) >= cutoff]
        if not normalized:
            return empty
        latest = normalized[-1]
        age = now - int(latest["ts"])
        recency_on = bool(color.get("recency_decay", True))
        try:
            decay_floor = float(color.get("recency_decay_floor", 0.5))
        except (TypeError, ValueError):
            decay_floor = 0.5
        decay_floor = clamp(decay_floor, 0.0, 1.0)
        window_sec = window_min * 60

        def age_weight(ts):
            if not recency_on:
                return 1.0
            sample_age = max(0, now - int(ts))
            if sample_age <= 600 or window_sec <= 600:
                return 1.0
            if sample_age >= window_sec:
                return decay_floor
            ratio = (sample_age - 600) / float(window_sec - 600)
            return round(1.0 - (1.0 - decay_floor) * ratio, 3)

        def classify(row):
            delay = sample_ok_delay(row)
            if not delay:
                return "red"
            if delay <= green_max:
                return "green"
            if delay <= yellow_max:
                return "yellow"
            return "red"

        recent = normalized[-observe_n:]
        seq = [
            {
                "ts": int(r["ts"]),
                "delay": int(r.get("delay") or 0),
                "ok": bool(r.get("ok")),
                "color": classify(r),
                "weight": age_weight(r["ts"]),
            }
            for r in recent
        ]
        colors = seq[-12:]
        gap_min = max(
            1.0,
            float(color.get("gap_minutes") or 15),
        )
        gap_sec = gap_min * 60
        if bool(color.get("gap_adaptive", True)):
            poll = float(
                (self.cfg.data.get("sampling") or {}).get("poll_seconds") or 60
            )
            gap_sec = max(gap_sec, poll * 2)
        gap_indices = set()
        for idx in range(1, len(seq)):
            if int(seq[idx]["ts"]) - int(seq[idx - 1]["ts"]) > gap_sec:
                gap_indices.add(idx)
        gap_count = len(gap_indices)

        def streak(color_name):
            count = 0
            idx = len(seq) - 1
            while idx >= 0 and seq[idx]["color"] == color_name:
                count += 1
                if idx > 0 and idx in gap_indices:
                    break
                idx -= 1
            return count

        green_streak = streak("green")
        red_streak = streak("red")
        green_per = float(color.get("green_reward") or 0)
        green_cap = float(color.get("green_reward_cap") or 0)
        max_streak = max(0, int(color.get("green_reward_max_streak") or 4))
        effective_streak = min(green_streak, max_streak)
        if green_streak > 0:
            prev_idx = len(seq) - 1 - green_streak
            if (
                prev_idx >= 0
                and seq[prev_idx]["color"] == "red"
                and (prev_idx + 1) not in gap_indices
            ):
                recovery_delay = max(
                    0, int(color.get("green_recovery_delay") or 0)
                )
                effective_streak = max(0, effective_streak - recovery_delay)
        reward = min(green_cap, effective_streak * green_per)

        latest_color = seq[-1]["color"]
        latest_penalty = 0.0
        if latest_color == "yellow":
            latest_penalty = float(color.get("latest_yellow_penalty") or 0)
        elif latest_color == "red":
            latest_penalty = float(color.get("latest_red_penalty") or 0)
        other_yellow = float(color.get("other_yellow_penalty") or 0)
        other_red = float(color.get("other_red_penalty") or 0)
        other_penalty = 0.0
        for item in seq[:-1]:
            if item["color"] == "yellow":
                other_penalty += other_yellow * item["weight"]
            elif item["color"] == "red":
                other_penalty += other_red * item["weight"]
        penalty_cap = float(color.get("penalty_cap") or 0)
        if penalty_cap > 0:
            other_penalty = min(other_penalty, penalty_cap)
        gap_penalty = min(
            gap_count * float(color.get("gap_penalty") or 0),
            float(color.get("gap_penalty_cap") or 0),
        )
        red_penalty = 0.0
        debounce = bool(color.get("red_debounce", True))
        if latest_color == "red":
            if (debounce and red_streak >= 2) or (
                (not debounce) and red_streak >= 1
            ):
                red_penalty = float(color.get("red_streak_penalty") or 0)
        fallback_streak = max(1, int(color.get("fallback_red_streak") or 3))
        only_fallback = red_streak >= fallback_streak
        try:
            intensity = float(color.get("intensity", 1.0))
        except (TypeError, ValueError):
            intensity = 1.0
        intensity = clamp(intensity, 0.0, 2.0)
        adj_raw = reward - latest_penalty - other_penalty - gap_penalty - red_penalty
        adj = round(adj_raw * intensity, 1)

        color_values = {"green": 100.0, "yellow": 55.0, "red": 0.0}
        weights_sum = sum(item["weight"] for item in seq)
        if weights_sum > 0:
            quality = sum(
                color_values[item["color"]] * item["weight"] for item in seq
            ) / weights_sum
        else:
            quality = 0.0
        quality = round(clamp(quality - gap_penalty * intensity, 0.0, 100.0), 1)

        letters = {"green": "G", "yellow": "Y", "red": "R"}
        return {
            "available": True,
            "colors": colors,
            "string": " ".join(letters[item["color"]] for item in colors),
            "latest_color": latest_color,
            "green_streak": green_streak,
            "effective_green_streak": effective_streak,
            "red_streak": red_streak,
            "gap_count": gap_count,
            "gap_seconds": int(gap_sec),
            "reward": round(reward, 1),
            "latest_penalty": round(latest_penalty, 1),
            "other_penalty": round(other_penalty, 1),
            "gap_penalty": round(gap_penalty, 1),
            "red_penalty": round(red_penalty, 1),
            "adj_raw": round(adj_raw, 1),
            "adj": adj,
            "quality": quality,
            "only_fallback": only_fallback,
            "stale": age > stale_sec,
            "age_sec": age,
            "latest_ts": int(latest["ts"]),
            "green_max_ms": green_max,
            "yellow_max_ms": yellow_max,
            "threshold_group": group or "",
            "window_minutes": window_min,
            "observe_n": observe_n,
            "intensity": intensity,
            "recency_decay": recency_on,
        }

    def _score_payload(
        self,
        node,
        cfg,
        score_rows,
        gate_rows,
        now,
        color_rows=None,
        thresholds=None,
        group=None,
    ):
        score_rows = normalize_sample_rows(score_rows)
        gate_rows = normalize_sample_rows(gate_rows)
        mode = cfg.get("score_mode", "window")
        recent_n = max(1, int(cfg.get("recent_n") or 4))
        gate = cfg.get("health_gate") or {}
        gate_enabled = bool(gate.get("enabled", False))
        last_n = max(1, int(gate.get("last_n") or 4))
        delays = [sample_ok_delay(r) for r in score_rows if sample_ok_delay(r)]
        total = len(score_rows)
        ok_count = len(delays)
        latest_score_ts = score_rows[-1]["ts"] if score_rows else 0
        latest_gate_ts = gate_rows[-1]["ts"] if gate_rows else 0
        last_ts = max(latest_score_ts, latest_gate_ts)
        age = now - last_ts if last_ts else 10 ** 9
        stale_sec = int(self.cfg.data["sampling"]["stale_minutes"]) * 60
        stale = age > stale_sec
        vals = sorted(delays)
        median_ms = vals[len(vals) // 2] if vals else None
        mean = (sum(vals) / len(vals)) if vals else 0
        cv = None
        if len(vals) >= 2 and mean > 0:
            var = sum((v - mean) ** 2 for v in vals) / len(vals)
            cv = round((var ** 0.5) / mean, 3)
        success_pct = round(100.0 * ok_count / total, 1) if total else None
        recent = gate_rows
        recent_total = len(recent)
        recent_ok = sum(1 for r in recent if sample_ok_delay(r))
        recent_success_pct = (
            round(100.0 * recent_ok / recent_total, 1) if recent_total else 0
        )
        max_fail = max(0, int(gate.get("max_fail") or 0))
        min_recent_pct = float(gate.get("min_success_pct") or 100)
        recent_pass = True
        gate_reasons = []
        if gate_enabled:
            if recent_total < last_n:
                gate_reasons.append(
                    {
                        "code": "insufficient_samples",
                        "text": "样本不足：评分窗口内只有 %d 条样本，健康门槛要求最近至少 %d 条"
                        % (recent_total, last_n),
                        "setting": "设置 → ② 健康门槛 → 检查最近 N 次（或 ⑤ 主动补测 / ④ 数据新鲜度）",
                    }
                )
            if recent_total - recent_ok > max_fail:
                gate_reasons.append(
                    {
                        "code": "too_many_failures",
                        "text": "最近 %d 条中失败 %d 条，超过允许失败 %d 条"
                        % (recent_total, recent_total - recent_ok, max_fail),
                        "setting": "设置 → ② 健康门槛 → 允许失败次数",
                    }
                )
            if recent_total > 0 and recent_success_pct < min_recent_pct:
                gate_reasons.append(
                    {
                        "code": "success_pct_low",
                        "text": "最近成功率 %.1f%% 低于下限 %.0f%%"
                        % (recent_success_pct, min_recent_pct),
                        "setting": "设置 → ② 健康门槛 → 最近成功率下限（%）",
                    }
                )
            recent_pass = (
                recent_total >= last_n
                and recent_total - recent_ok <= max_fail
                and recent_success_pct >= min_recent_pct
            )
        plan = cfg.get("score_plan") or "overlay"
        if plan not in ("classic", "overlay", "independent"):
            plan = "overlay"
        color_rows = color_rows if color_rows is not None else score_rows
        color_eval = self._color_eval(
            node, cfg, color_rows, now, thresholds=thresholds, group=group
        )
        if plan != "classic" and color_eval.get("stale"):
            stale = True
        result = {
            "node": node,
            "samples": total,
            "ok": ok_count,
            "last_ts": last_ts,
            "age_sec": age,
            "stale": stale,
            "score_mode": mode,
            "recent_n": recent_n,
            "score_plan": plan,
            "plan": plan,
            "base_score": None,
            "latency": None,
            "stability": None,
            "success": None,
            "median_ms": median_ms,
            "cv": cv,
            "success_pct": success_pct,
            "recent_total": recent_total,
            "recent_ok": recent_ok,
            "recent_success_pct": recent_success_pct,
            "recent_pass": recent_pass,
            "score": None,
            "qualified": False,
            "eligible": False,
            "color": color_eval,
            "color_string": color_eval.get("string", ""),
            "latest_color": color_eval.get("latest_color"),
            "color_adj": color_eval.get("adj", 0),
            "color_quality": color_eval.get("quality"),
            "only_fallback": False,
            "gate_reasons": gate_reasons,
            "stale_reason": None,
            "ineligible_reasons": [],
        }
        required = (
            min(int(cfg["min_samples"]), recent_n)
            if mode == "recent"
            else int(cfg["min_samples"])
        )
        if total >= required:
            l_score = latency_score(delays)
            s_score = stability_score(delays)
            r_score = round(100.0 * ok_count / total) if total else 0
            weights = cfg["weights"]
            total_w = (
                float(weights["latency"])
                + float(weights["stability"])
                + float(weights["successRate"])
            )
            if total_w > 0:
                base_score = round(
                    l_score * float(weights["latency"]) / total_w
                    + s_score * float(weights["stability"]) / total_w
                    + r_score * float(weights["successRate"]) / total_w
                )
            else:
                base_score = 0
            min_lat = float(gate.get("min_latency_score") or 0)
            min_stab = float(gate.get("min_stability_score") or 0)
            if gate_enabled and l_score < min_lat:
                gate_reasons.append(
                    {
                        "code": "latency_score_low",
                        "text": "延迟分 %s 低于下限 %s" % (l_score, min_lat),
                        "setting": "设置 → ② 健康门槛 → 延迟分下限",
                    }
                )
            if gate_enabled and s_score < min_stab:
                gate_reasons.append(
                    {
                        "code": "stability_score_low",
                        "text": "稳定性分 %s 低于下限 %s" % (s_score, min_stab),
                        "setting": "设置 → ② 健康门槛 → 稳定性分下限",
                    }
                )
            if gate_enabled and (l_score < min_lat or s_score < min_stab):
                recent_pass = False
                result["recent_pass"] = False
            final_score = base_score
            if plan == "overlay":
                final_score = round(
                    clamp(base_score + float(color_eval.get("adj") or 0)),
                    0,
                )
            elif plan == "independent":
                quality = color_eval.get("quality")
                if quality is not None and total_w > 0:
                    final_score = round(
                        clamp(
                            (
                                l_score * float(weights["latency"])
                                + float(quality)
                                * (
                                    float(weights["stability"])
                                    + float(weights["successRate"])
                                )
                            )
                            / total_w
                        ),
                        0,
                    )
            only_fallback = bool(
                plan != "classic" and color_eval.get("only_fallback")
            )
            result.update(
                {
                    "latency": l_score,
                    "stability": s_score,
                    "success": r_score,
                    "base_score": base_score,
                    "score": final_score,
                    "only_fallback": only_fallback,
                }
            )
            result["qualified"] = (
                final_score >= int(cfg["qualified_score"])
                and recent_pass
                and not only_fallback
            )
        result["recent_pass"] = recent_pass
        result["gate_reasons"] = gate_reasons
        stale_reason = None
        if stale:
            if not last_ts:
                stale_reason = {
                    "code": "no_samples",
                    "text": "尚无测速样本（未测），还没有可用于评分的记录",
                    "setting": "设置 → ④ 采样与数据新鲜度 / ⑤ 主动补测（或等待代表轮询）",
                }
            else:
                stale_reason = {
                    "code": "stale",
                    "text": "最新样本已 %.1f 分钟未更新，超过数据新鲜度 %d 分钟"
                    % (age / 60.0, int(stale_sec / 60)),
                    "setting": "设置 → ④ 采样与数据新鲜度 → 数据新鲜度（并检查 ⑤ 主动补测）",
                }
        result["stale_reason"] = stale_reason
        ineligible = []
        if result["score"] is None:
            ineligible.append(
                {
                    "code": "no_score",
                    "text": "窗口内样本 %d 条，不足最小样本要求 %d 条，无法评分"
                    % (total, required),
                    "setting": "设置 → ① 评分方案与权重 → 最小样本数 / 统计窗口",
                }
            )
        ineligible.extend(gate_reasons)
        if stale_reason:
            ineligible.append(stale_reason)
        result["ineligible_reasons"] = ineligible
        result["eligible"] = (
            result["score"] is not None and not stale and recent_pass
        )
        return result

    def _filter_rows_fp(self, rows, node):
        fp = (self.fp_map or {}).get(node) or ""
        if not fp:
            return rows
        return [
            row
            for row in rows
            if not row.get("fp") or row.get("fp") == fp
        ]

    def compute_node_score(self, node, cfg=None, group=None):
        cfg = cfg or self.cfg.data["scoring"]
        url = self.cfg.data["sampling"]["test_url"]
        now = int(time.time())
        mode = cfg.get("score_mode", "window")
        recent_n = max(1, int(cfg.get("recent_n") or 4))
        gate = cfg.get("health_gate") or {}
        last_n = max(1, int(gate.get("last_n") or 4))
        color = cfg.get("color") or {}
        color_window = max(1, int(color.get("window_minutes") or 30))
        stale_min = int(self.cfg.data["sampling"].get("stale_minutes") or 10)
        if mode == "recent":
            rows = self.db.latest_samples(node, url, max(recent_n, last_n))
            rows = self._filter_rows_fp(rows, node)
            score_rows = rows[-recent_n:]
            gate_rows = rows[-last_n:]
            color_since = now - color_window * 60
        else:
            since = now - int(cfg.get("window_minutes") or 45) * 60
            rows = self.db.samples_since(node, url, since)
            rows = self._filter_rows_fp(rows, node)
            score_rows = rows
            gate_rows = rows[-last_n:]
            color_since = now - color_window * 60
        color_since = min(color_since, now - stale_min * 60)
        color_rows = self.db.samples_since(node, url, color_since)
        color_rows = self._filter_rows_fp(color_rows, node)
        thresholds = self._color_thresholds(cfg, group)
        return self._score_payload(
            node,
            cfg,
            score_rows,
            gate_rows,
            now,
            color_rows=color_rows,
            thresholds=thresholds,
            group=group,
        )

    def node_score(self, node, group=None):
        key = (group, node) if group else node
        try:
            ttl = max(0, int(self.cfg.data["scoring"].get("cache_ttl_sec", 300)))
        except (TypeError, ValueError):
            ttl = 300
        now = time.time()
        if key in self.score_cache:
            cached_ts = self.score_cache_ts.get(key, 0)
            if ttl <= 0 or now - cached_ts <= ttl:
                return self.score_cache[key]
        result = self.compute_node_score(node, group=group)
        self.score_cache[key] = result
        self.score_cache_ts[key] = now
        return result

    def eligible(self, node):
        score = self.node_score(node)
        return bool(score.get("eligible"))

    # ---- group resolution ----------------------------------------------
    def groups(self):
        return {
            name: proxy
            for name, proxy in self.proxies.items()
            if proxy.get("all")
        }

    def group_profile(self, name):
        return (self.cfg.data.get("groups") or {}).get(name) or {}

    def candidates(self, name):
        group = self.proxies.get(name) or {}
        profile = self.group_profile(name)
        direct = list(group.get("all") or [])
        pool = profile.get("candidates")
        if isinstance(pool, list) and pool:
            return [n for n in pool if n in direct]
        fallback = profile.get("fallback_group")
        if fallback and fallback in direct:
            return [fallback]
        return direct

    def pool_configured(self, name):
        profile = self.group_profile(name)
        return bool(profile.get("candidates"))

    def pool_active(self, name):
        group = self.proxies.get(name) or {}
        profile = self.group_profile(name)
        direct = group.get("all") or []
        if profile.get("candidates"):
            return True
        fallback = profile.get("fallback_group")
        return bool(fallback and fallback in direct)

    def rule_controlled(self, name):
        profile = self.group_profile(name)
        return self.pool_configured(name) or bool(profile.get("rule_only"))

    def direct_groups_of(self, name):
        groups = self.groups()
        direct = (self.proxies.get(name) or {}).get("all") or []
        return [n for n in direct if n in groups]

    def cleanup_pools(self):
        changed = False
        groups = self.groups()
        for name in list((self.cfg.data.get("groups") or {}).keys()):
            profile = self.group_profile(name)
            if not profile:
                continue
            group = groups.get(name)
            if not group:
                continue
            direct = group.get("all") or []
            direct_groups = [n for n in direct if n in groups]
            pool = profile.get("candidates")
            if isinstance(pool, list) and pool:
                filtered = [n for n in pool if n in direct_groups]
                if filtered != pool:
                    self.cfg.data["groups"][name]["candidates"] = filtered
                    changed = True
            fallback = profile.get("fallback_group")
            if fallback and fallback not in direct_groups:
                self.cfg.data["groups"][name]["fallback_group"] = ""
                changed = True
        if changed:
            self.cfg.save()
            self.db.add_decision(
                "manual",
                "-",
                "",
                "",
                "pool_cleanup",
                {"note": "候选池中不存在或已不是直接子组的项已自动移除"},
            )
        return changed

    def _candidate_score(self, name, depth, group=None):
        groups = self.groups()
        if name in groups:
            child = self.resolve(name, depth + 1)
            if not child or child["score"] is None:
                return None
            return {
                "target": name,
                "kind": "group",
                "score": child["score"],
                "base_score": child.get("base_score"),
                "load_penalty": child.get("load_penalty", 0),
                "load_connections": child.get("load_connections", 0),
                "path": [name] + child["path"],
                "child": child,
                "only_fallback": bool(child.get("only_fallback")),
            }
        if is_builtin(name):
            return None
        node = self.node_score(name, group=group)
        if node["score"] is None or node["stale"] or not node["recent_pass"]:
            return None
        score, penalty, active = self.effective_node_score(name, group=group)
        if score is None:
            return None
        return {
            "target": name,
            "kind": "leaf",
            "score": score,
            "base_score": node["score"],
            "load_penalty": penalty,
            "load_connections": active,
            "path": [name],
            "child": None,
            "only_fallback": bool(node.get("only_fallback")),
        }

    def _egress_filter_members(self, group, members):
        if not self._is_egress_group(group):
            return list(members)
        active = self._egress_active_nodes(group)
        groups = self.groups()
        return [
            m
            for m in members
            if m in groups or is_builtin(m) or m in active
        ]

    def _egress_prefer_candidates(self, group, items, current_node, score_index=1):
        """同出口 IP 优先：列表元素为元组/列表，score_index 指定分数字段位置。"""
        if not self._is_egress_group(group) or not items:
            return items
        ip = self._proxy_ip_of(current_node)
        if not ip:
            return items
        threshold = float(self._egress_cfg().get("same_ip_min_score") or 60)
        same = []
        for item in items:
            node = item[0]
            try:
                score = float(item[score_index])
            except (TypeError, ValueError, IndexError):
                continue
            if self._proxy_ip_of(node) == ip and score >= threshold:
                same.append(item)
        return same if same else items

    def resolve(self, name, depth=0):
        if depth > 4:
            return None
        if name in self.group_cache:
            return self.group_cache[name]
        group = self.proxies.get(name)
        if not group or not group.get("all"):
            node = self.node_score(name)
            out = None
            if (
                node["score"] is not None
                and not node["stale"]
                and node["recent_pass"]
            ):
                score, penalty, active = self.effective_node_score(name)
                out = {
                    "name": name,
                    "target": name,
                    "kind": "leaf",
                    "score": score,
                    "base_score": node["score"],
                    "load_penalty": penalty,
                    "load_connections": active,
                    "path": [name],
                    "qualified_count": 1 if node["qualified"] else 0,
                    "only_fallback": bool(node.get("only_fallback")),
                }
            self.group_cache[name] = out
            return out

        candidates = []
        for member in self._egress_filter_members(name, self.candidates(name)):
            cand = self._candidate_score(member, depth, group=name)
            if not cand:
                continue
            candidates.append(cand)
        preferred = [
            cand for cand in candidates if not cand.get("only_fallback")
        ] or candidates
        best = None
        for cand in preferred:
            if best is None or cand["score"] > best["score"]:
                best = cand
        out = {
            "name": name,
            "target": best["target"] if best else None,
            "kind": best["kind"] if best else None,
            "score": best["score"] if best else None,
            "base_score": best.get("base_score") if best else None,
            "load_penalty": best.get("load_penalty", 0) if best else 0,
            "load_connections": best.get("load_connections", 0) if best else 0,
            "path": best["path"] if best else [],
            "qualified_count": len(self.qualified_leaves(name, depth)),
            "only_fallback": bool(best and best.get("only_fallback")),
        }
        self.group_cache[name] = out
        return out

    def qualified_leaves(self, name, depth=0):
        if name in self.qualified_cache:
            return self.qualified_cache[name]
        if depth > 4:
            return set()
        group = self.proxies.get(name)
        if not group or not group.get("all"):
            node = self.node_score(name)
            out = set()
            if node["score"] is not None and not node["stale"] and node["qualified"]:
                out.add(name)
            self.qualified_cache[name] = out
            return out
        groups = self.groups()
        leaves = set()
        for member in self._egress_filter_members(name, self.candidates(name)):
            if is_builtin(member):
                continue
            if member in groups:
                leaves |= self.qualified_leaves(member, depth + 1)
            else:
                node = self.node_score(member, group=name)
                if node["score"] is not None and not node["stale"] and node["qualified"]:
                    leaves.add(member)
        self.qualified_cache[name] = leaves
        return leaves

    def all_dead(self, name):
        groups = self.groups()
        for member in self._egress_filter_members(name, self.candidates(name)):
            if is_builtin(member):
                continue
            if member in groups:
                child = self.resolve(member, 1)
                if child and child["score"] is not None:
                    return False
            else:
                node = self.node_score(member, group=name)
                if (
                    node["ok"] > 0
                    and not node["stale"]
                    and node["recent_pass"]
                ):
                    return False
        return True

    def current_score(self, name):
        group = self.proxies.get(name) or {}
        current = group.get("now")
        if not current:
            return 0
        if current in self.groups():
            child = self.resolve(current, 1)
            return child["score"] if child and child["score"] is not None else 0
        node = self.node_score(current)
        if node["score"] is None:
            return 0
        score, _penalty, _active = self.effective_node_score(current)
        return score if score is not None else 0

    def fallback(self, name):
        group = self.proxies.get(name) or {}
        allow_direct = bool(self.cfg.data["fallback"]["allow_direct"])
        for member in group.get("all") or []:
            if is_builtin(member):
                if member.upper() == "DIRECT" and allow_direct:
                    return {
                        "target": member,
                        "kind": "builtin",
                        "score": 0,
                        "path": [member],
                        "qualified_count": 0,
                    }
                continue
            cand = self._candidate_score(member, 1)
            if cand:
                return cand
        return None

    # ---- switching ------------------------------------------------------
    def dry_run_active(self, now_ts):
        cfg = self.cfg.data["dry_run"]
        until = cfg.get("until")
        if not until:
            hours = int(cfg.get("hours") or 0)
            if hours <= 0:
                return False
            until = now_ts + hours * 3600
            cfg["until"] = until
            self.cfg.save()
        return now_ts < int(until)

    def evaluate_all(self):
        groups = self.groups()
        ordered = sorted(groups.keys(), key=lambda n: -self._group_depth(n, groups))
        for name in ordered:
            try:
                self.evaluate_group(name, groups)
            except Exception as exc:
                self.last_error = "evaluate %s: %s" % (name, exc)

    def _group_depth(self, name, groups, seen=None):
        seen = seen or set()
        if name in seen or name not in groups:
            return 0
        seen.add(name)
        depth = 0
        for member in groups[name].get("all") or []:
            if member in groups:
                depth = max(depth, 1 + self._group_depth(member, groups, seen))
        return depth

    def log_pool_unavailable(self, name, current):
        key = ("pool_unavailable", current)
        if self.last_logged.get(name) == key:
            return
        self.last_logged[name] = key
        self.db.add_decision(
            "recommend",
            name,
            current or "",
            "",
            "pool_unavailable",
            {"pool": self.candidates(name)},
        )

    def pool_correct(self, name, groups, force=False):
        cfg = self.cfg.data
        if cfg["mode"] == "off" or self.resource_paused or self.paused:
            return False
        group = groups.get(name)
        if not group or group.get("type") != "Selector":
            return False
        if not self.pool_active(name):
            return False
        if self.pool_configured(name) or self.rule_controlled(name):
            return False
        pool = self.candidates(name)
        current = group.get("now")
        if current in pool:
            return False
        best = self.resolve(name)
        if not best or best.get("score") is None or not best.get("target"):
            self.log_pool_unavailable(name, current)
            return False
        ok = self.apply_switch(
            name,
            best["target"],
            "pool_correct",
            {
                "from": current,
                "path": best.get("path"),
                "score": best.get("score"),
                "pool": pool,
            },
            ignore_freeze=force,
            ignore_anti_flap=force,
        )
        if ok:
            self.last_logged[name] = ("pool_correct", best["target"])
        return ok

    def evaluate_group(self, name, groups):
        cfg = self.cfg.data
        mode = cfg["mode"]
        if mode == "off":
            return
        group = groups.get(name)
        if name == "GLOBAL":
            return
        if not group or group.get("type") != "Selector":
            return
        profile = self.group_profile(name)
        if not cfg.get("manage_all_groups") and profile.get("enabled") is not True:
            return
        state = self.db.get_group_state(name)
        now_ts = int(time.time())
        current = group.get("now")
        if self.rule_controlled(name):
            return
        if self.pool_active(name) and current not in self.candidates(name):
            self.pool_correct(name, groups)
            return
        best = self.resolve(name)
        reason = "score"
        if not best or best["score"] is None:
            if self.pool_active(name):
                self.log_pool_unavailable(name, current)
                return
            current_member = current in (group.get("all") or [])
            if current_member and not self.all_dead(name):
                return
            best = self.fallback(name)
            reason = "fallback"
        if not best or not best.get("target"):
            return
        current = group.get("now")
        if best["target"] == current:
            if state.get("confirm_count"):
                state["confirm_count"] = 0
                self.db.save_group_state(state)
            return
        if reason != "fallback" and best.get("score") is not None and best["score"] < int(
            profile.get("min_score", cfg["scoring"]["qualified_score"])
        ):
            return
        if reason != "fallback" and best.get("qualified_count", 0) < int(
            profile.get("min_qualified", 0)
        ):
            return
        anti = cfg["anti_flap"]
        margin = float(profile.get("margin", anti["margin"]))
        if reason != "fallback" and best.get("score") is not None:
            delta = float(best["score"]) - float(self.current_score(name))
            if delta < margin:
                return
        frozen = state.get("frozen_until") and now_ts < int(state["frozen_until"])
        if frozen:
            return
        if state.get("last_switch_at") and now_ts - int(
            state["last_switch_at"]
        ) < int(anti["cooldown_sec"]):
            return
        switches = [t for t in state.get("switches", []) if now_ts - int(t) < 3600]
        if len(switches) >= int(anti["max_switches_per_hour"]):
            return
        if state.get("last_target") == best["target"]:
            state["confirm_count"] = int(state.get("confirm_count") or 0) + 1
        else:
            state["last_target"] = best["target"]
            state["confirm_count"] = 1
        self.db.save_group_state(state)
        if state["confirm_count"] < int(anti["confirm_rounds"]):
            return

        dry = self.dry_run_active(now_ts) if mode == "switch" else False
        log_mode = "recommend" if mode == "recommend" else ("dry_run" if dry else "switch")
        detail = {
            "scores": best.get("score"),
            "base_score": best.get("base_score"),
            "load_penalty": best.get("load_penalty", 0),
            "load_connections": best.get("load_connections", 0),
            "from": current,
            "path": best.get("path"),
            "qualified": best.get("qualified_count"),
        }
        if mode == "recommend" or dry:
            if self.last_logged.get(name) != (best["target"], log_mode):
                self.db.add_decision(
                    log_mode, name, current, best["target"], reason, detail
                )
                self.last_logged[name] = (best["target"], log_mode)
            return
        try:
            self.client.select(name, best["target"])
        except Exception as exc:
            self.last_error = "switch %s: %s" % (name, exc)
            self.notifier.send("error", "切换失败：%s → %s（%s）" % (name, best["target"], exc))
            return
        self.agent_targets[name] = best["target"]
        switches.append(now_ts)
        state["last_switch_at"] = now_ts
        state["switches"] = switches[-20:]
        state["confirm_count"] = 0
        self.db.save_group_state(state)
        self.now_map[name] = best["target"]
        self.db.add_decision("switch", name, current, best["target"], reason, detail)
        self.notifier.send(
            "switch",
            "已切换：%s\n%s → %s\n分数 %s"
            % (name, current, best["target"], best.get("score")),
        )

    # ---- node universe / custom sets -----------------------------------
    def all_node_map(self):
        out = {}
        groups = {
            name for name, proxy in (self.proxies or {}).items() if proxy.get("all")
        }
        for pname, provider in (self.providers or {}).items():
            if provider.get("vehicleType") == "Compatible":
                continue
            for node in provider.get("proxies") or []:
                name = node.get("name")
                if name and name not in groups:
                    out[name] = {"provider": pname}
        for name, proxy in (self.proxies or {}).items():
            if not proxy.get("all") and name not in out:
                out[name] = {"provider": ""}
        return out

    def get_set(self, set_id):
        for item in self.cfg.data.get("sets") or []:
            if item.get("id") == set_id or item.get("name") == set_id:
                return item
        return None

    def set_members(self, set_def, seen=None, depth=0):
        if not set_def:
            return set()
        seen = set(seen or set())
        sid = set_def.get("id") or set_def.get("name") or "?"
        if sid in seen:
            raise ValueError("集合循环引用: %s" % sid)
        if depth > 7:
            raise ValueError("集合嵌套超过 7 层")
        seen.add(sid)
        universe = set(self.all_node_map().keys())
        op = set_def.get("op")
        operands = set_def.get("operands") or []
        if op and operands:
            results = []
            for oid in operands:
                child = self.get_set(oid)
                if not child:
                    raise ValueError("集合不存在: %s" % oid)
                results.append(self.set_members(child, seen, depth + 1))
            if op == "intersect":
                members = set(results[0])
                for item in results[1:]:
                    members &= item
            elif op == "diff":
                members = set(results[0])
                for item in results[1:]:
                    members -= item
            else:
                members = set()
                for item in results:
                    members |= item
        else:
            members = set(universe)
        if set_def.get("manual_only") and not (op and operands):
            members = set()

        node_map = self.all_node_map()
        providers = set(set_def.get("include_providers") or [])
        if providers:
            members = {
                n
                for n in members
                if node_map.get(n, {}).get("provider") in providers
            }
        keywords = [k for k in (set_def.get("include_keywords") or []) if k]
        if keywords:
            members = {
                n
                for n in members
                if any(str(k).lower() in n.lower() for k in keywords)
            }
        regions = [k for k in (set_def.get("regions") or []) if k]
        if regions:
            members = {
                n
                for n in members
                if any(str(k).lower() in n.lower() for k in regions)
            }
        excludes = [k for k in (set_def.get("exclude_keywords") or []) if k]
        if excludes:
            members = {
                n
                for n in members
                if not any(str(k).lower() in n.lower() for k in excludes)
            }
        smin = set_def.get("score_min")
        smax = set_def.get("score_max")
        if smin is not None or smax is not None:
            filtered = set()
            for node in members:
                score = self.node_score(node)["score"]
                if score is None:
                    continue
                if smin is not None and float(score) < float(smin):
                    continue
                if smax is not None and float(score) > float(smax):
                    continue
                filtered.add(node)
            members = filtered
        manual_include = set(set_def.get("manual_include") or [])
        manual_exclude = set(set_def.get("manual_exclude") or [])
        members |= manual_include & universe
        members -= manual_exclude
        return members

    def set_metrics(self, set_def):
        sid = set_def.get("id") or set_def.get("name") or "?"
        if sid in self.set_cache:
            return self.set_cache[sid]
        members = sorted(self.set_members(set_def))
        scores = []
        latency_scores = []
        stability_scores = []
        success_scores = []
        qualified = 0
        fail = total = 0
        medians = []
        url = self.cfg.data["sampling"]["test_url"]
        since = int(time.time()) - int(
            self.cfg.data["scoring"]["window_minutes"]
        ) * 60
        for node in members:
            info = self.node_score(node)
            if info["score"] is not None:
                scores.append(info["score"])
            if info["latency"] is not None:
                latency_scores.append(info["latency"])
            if info["stability"] is not None:
                stability_scores.append(info["stability"])
            if info["success"] is not None:
                success_scores.append(info["success"])
            if info["qualified"]:
                qualified += 1
            rows = self.db.samples_since(node, url, since)
            total += len(rows)
            fail += sum(1 for row in rows if not row["ok"])
            delays = sorted(r["delay"] for r in rows if r["ok"] and r["delay"])
            if delays:
                medians.append(delays[len(delays) // 2])
        up, down = self.traffic_bytes(members, "today", 1)
        month_up, month_down = self.traffic_bytes(members, "month", 1)
        out = {
            "id": sid,
            "name": set_def.get("name") or sid,
            "count": len(members),
            "qualified": qualified,
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "best_score": max(scores) if scores else None,
            "min_score": min(scores) if scores else None,
            "fail_rate": round(100.0 * fail / total, 1) if total else None,
            "avg_latency_ms": round(sum(medians) / len(medians)) if medians else None,
            "best_latency_ms": min(medians) if medians else None,
            "connections": sum(self.connections_cache.get(n, 0) for n in members),
            "traffic_today_gb": round((up + down) / (1024.0 ** 3), 3),
            "traffic_month_gb": round((month_up + month_down) / (1024.0 ** 3), 3),
            "members": members,
        }
        self.set_cache[sid] = out
        return out

    def sets_summary(self):
        out = []
        for item in self.cfg.data.get("sets") or []:
            try:
                out.append(self.set_metrics(item))
            except Exception as exc:
                out.append(
                    {
                        "id": item.get("id") or item.get("name"),
                        "name": item.get("name"),
                        "error": str(exc),
                    }
                )
        return out

    def scope_nodes(self, scope_type, scope_name):
        scope_type = (scope_type or "kernel").lower()
        if scope_type == "group":
            return sorted(set(self._leaf_names(scope_name)))
        if scope_type == "provider":
            return [
                n.get("name")
                for n in (self.providers.get(scope_name, {}) or {}).get(
                    "proxies"
                )
                or []
                if n.get("name")
            ]
        if scope_type == "set":
            set_def = self.get_set(scope_name)
            return sorted(self.set_members(set_def)) if set_def else []
        if scope_type == "node":
            return [scope_name] if scope_name else []
        return list(self.all_node_map().keys())

    def _migrate_provider_manual_quota(self):
        """One-way copy old settings.providers_manual values into traffic_quotas."""
        try:
            manual_all = self.cfg.data.get("providers_manual") or {}
            if not isinstance(manual_all, dict) or not manual_all:
                return
            quotas = json.loads(
                json.dumps(self.cfg.data.get("traffic_quotas") or {})
            )
            changed = False
            for name, info in manual_all.items():
                if not isinstance(info, dict):
                    continue
                key = "provider:%s" % name
                quota = dict(quotas.get(key) or {})
                try:
                    total_gb = float(info.get("total_gb") or 0)
                except Exception:
                    total_gb = 0
                try:
                    used_gb = float(info.get("used_gb") or 0)
                except Exception:
                    used_gb = 0
                expire_at = info.get("expire_at") or ""
                if total_gb > 0 and not quota.get("monthly_limit_gb"):
                    quota["monthly_limit_gb"] = total_gb
                    changed = True
                if expire_at and not quota.get("expire_at"):
                    quota["expire_at"] = expire_at
                    changed = True
                if used_gb > 0 and not quota.get("manual_used_monthly_gb"):
                    reset_day = quota.get("reset_day") or 1
                    start_key, _end = self.month_window(reset_day)
                    quota["manual_used_monthly_gb"] = used_gb
                    quota["manual_monthly_key"] = start_key
                    changed = True
                if quota:
                    quotas[key] = quota
            if changed:
                self.cfg.update({"traffic_quotas": quotas})
        except Exception:
            pass

    # ---- traffic / quota ------------------------------------------------
    def month_window(self, reset_day=1):
        today = datetime.date.today()
        reset = max(1, int(reset_day or 1))

        def clamped(year, month):
            return min(reset, calendar.monthrange(year, month)[1])

        if today.day >= reset:
            start = datetime.date(
                today.year, today.month, clamped(today.year, today.month)
            )
        else:
            year, month = today.year, today.month - 1
            if month == 0:
                year, month = year - 1, 12
            start = datetime.date(year, month, clamped(year, month))
        return start.isoformat(), today.isoformat()

    def traffic_bytes(self, nodes, period="today", reset_day=1):
        today = datetime.date.today().isoformat()
        if period == "month":
            start, end = self.month_window(reset_day)
        else:
            start = end = today
        return self.db.traffic_sum(nodes, start, end)

    def quota_key(self, scope_type, scope_name):
        if (scope_type or "kernel") in ("kernel", "global", ""):
            return "global"
        return "%s:%s" % (scope_type, scope_name)

    def quota_usage(self, scope_type, scope_name, period="today"):
        key = self.quota_key(scope_type, scope_name)
        quota = (self.cfg.data.get("traffic_quotas") or {}).get(key) or {}
        nodes = self.scope_nodes(scope_type, scope_name)
        reset_day = quota.get("reset_day") or 1
        if period == "month":
            start, end = self.month_window(reset_day)
            start_key = start
            current_key = start
        else:
            start = end = datetime.date.today().isoformat()
            start_key = start
            current_key = start
        if (scope_type or "").lower() == "provider":
            # 用落库时记录的 provider 归属汇总，避免节点改名/换订阅后
            # 历史流量从 provider 行消失。
            node_up, node_down = self.db.traffic_sum_by_provider(
                scope_name, start, end
            )
        else:
            node_up, node_down = self.traffic_bytes(nodes, period, reset_day)
        kernel_up, kernel_down = self.db.traffic_sum(
            [KERNEL_TOTAL_KEY], start_key, end
        )
        has_kernel = self.db.traffic_has_rows(
            [KERNEL_TOTAL_KEY], start_key, end
        )
        source = "node_estimate"
        estimate = True
        up, down = node_up, node_down
        if key == "global" and has_kernel:
            up, down = kernel_up, kernel_down
            source = "kernel_counter"
            estimate = False
        auto_gb = round((up + down) / (1024.0 ** 3), 3)
        node_gb = round((node_up + node_down) / (1024.0 ** 3), 3)
        kernel_gb = round((kernel_up + kernel_down) / (1024.0 ** 3), 3)
        if period == "month":
            limit = quota.get("monthly_limit_gb")
            manual = quota.get("manual_used_monthly_gb")
            manual_key = quota.get("manual_monthly_key")
        else:
            limit = quota.get("daily_limit_gb")
            manual = quota.get("manual_used_daily_gb")
            manual_key = quota.get("manual_daily_key")
        used = (
            float(manual)
            if manual is not None and manual_key == current_key
            else auto_gb
        )
        remaining = None
        pct = None
        if limit:
            remaining = round(float(limit) - used, 3)
            pct = round(100.0 * remaining / float(limit), 1)
        return {
            "key": key,
            "period": period,
            "scope_type": scope_type,
            "scope_name": scope_name,
            "limit_gb": limit,
            "auto_used_gb": auto_gb,
            "auto_up_gb": round(up / (1024.0 ** 3), 3),
            "auto_down_gb": round(down / (1024.0 ** 3), 3),
            "node_estimate_gb": node_gb,
            "kernel_total_gb": kernel_gb,
            "unattributed_gb": (
                round(max(0.0, kernel_gb - node_gb), 3)
                if key == "global"
                else 0.0
            ),
            "source": source,
            "estimate": estimate,
            "used_gb": round(used, 3),
            "remaining_gb": remaining,
            "remaining_pct": pct,
            "manual": manual is not None and manual_key == current_key,
            "expire_days": self._days_until(quota.get("expire_at")),
        }

    # ---- rules ----------------------------------------------------------
    def _leaf_names(self, name, depth=0, seen=None):
        seen = seen or set()
        if depth > 5 or name in seen:
            return []
        seen.add(name)
        group = self.proxies.get(name)
        if not group or not group.get("all"):
            return [name]
        out = []
        for member in self.candidates(name):
            if is_builtin(member):
                continue
            out.extend(self._leaf_names(member, depth + 1, seen))
        return out

    def leaf_scores(self, name, depth=0):
        if depth > 5:
            return {}
        group = self.proxies.get(name)
        if not group or not group.get("all"):
            node = self.node_score(name)
            if (
                node["score"] is not None
                and not node["stale"]
                and node["recent_pass"]
            ):
                return {name: node}
            return {}
        out = {}
        groups = self.groups()
        for member in self._egress_filter_members(name, self.candidates(name)):
            if is_builtin(member):
                continue
            if member in groups:
                out.update(self.leaf_scores(member, depth + 1))
            else:
                node = self.node_score(member, group=name)
                if (
                    node["score"] is not None
                    and not node["stale"]
                    and node["recent_pass"]
                ):
                    out[member] = node
        return out

    def _node_provider_map(self):
        mapping = {}
        for pname, provider in (self.providers or {}).items():
            for node in provider.get("proxies") or []:
                name = node.get("name")
                if name:
                    mapping[name] = pname
        return mapping

    def _traffic_provider_aliases(self, provider_of):
        aliases = {}
        for pname in (self.providers or {}):
            tokens = {}
            for node, provider in provider_of.items():
                if provider != pname:
                    continue
                token = str(node).split("-", 1)[0]
                if token:
                    tokens[token] = tokens.get(token, 0) + 1
            if not tokens:
                continue
            top = max(tokens, key=tokens.get)
            if pname == top or pname.startswith(top) or top.startswith(pname):
                aliases[top] = pname
        return aliases

    def _backfill_traffic_providers(self):
        """把历史 traffic_daily 行补上 provider，免受节点改名/换订阅影响。"""
        try:
            provider_of = self.node_provider_map or self._node_provider_map()
            if not provider_of:
                return 0
            aliases = self._traffic_provider_aliases(provider_of)
            pending = self.db.traffic_unattributed_nodes()
            assignments = {}
            for node in pending:
                if not node or node.startswith("__") or is_builtin(node):
                    continue
                provider = provider_of.get(node)
                if not provider:
                    provider = aliases.get(str(node).split("-", 1)[0])
                if provider:
                    assignments[node] = provider
            if not assignments:
                return 0
            return self.db.backfill_traffic_provider(assignments)
        except Exception as exc:
            self.last_error = "traffic_provider_backfill: %s" % exc
            return 0

    def refresh_connections(self, force=False):
        now = time.time()
        conn_interval = max(
            5,
            int(
                (self.cfg.data.get("sampling") or {}).get(
                    "connections_poll_seconds"
                )
                or 15
            ),
        )
        if not force and now - self.conn_last_fetch < conn_interval:
            return
        self.conn_last_fetch = now
        try:
            data = self.client.get_connections() or {}
            provider_of = self.node_provider_map or self._node_provider_map()
            conns = data.get("connections") or []
            prev_ids = set(self.conn_prev.keys())
            cur_up_total = int(data.get("uploadTotal") or 0)
            cur_down_total = int(data.get("downloadTotal") or 0)
            today = time.strftime("%Y-%m-%d")
            if not self.kernel_traffic_meta_loaded:
                self.kernel_traffic_meta_loaded = True
                try:
                    raw_state = self.db.get_meta("kernel_traffic_counter")
                    self.kernel_traffic_state = (
                        json.loads(raw_state) if raw_state else None
                    )
                except Exception:
                    self.kernel_traffic_state = None
            prev_state = self.kernel_traffic_state
            kernel_delta = [0, 0]
            if (
                prev_state
                and prev_state.get("day") == today
                and cur_up_total >= int(prev_state.get("up") or 0)
                and cur_down_total >= int(prev_state.get("down") or 0)
            ):
                kernel_delta = [
                    cur_up_total - int(prev_state.get("up") or 0),
                    cur_down_total - int(prev_state.get("down") or 0),
                ]
            self.kernel_traffic_prev = (cur_up_total, cur_down_total)
            up = down = 0
            counts = {}
            new_counts = {}
            provider_delta = {}
            node_delta = {}
            prev_map = {}
            for conn in conns:
                cid = str(conn.get("id") or "")
                cur_up = int(conn.get("upload") or 0)
                cur_down = int(conn.get("download") or 0)
                prev = self.conn_prev.get(cid)
                if prev:
                    delta_up = max(0, cur_up - prev[0])
                    delta_down = max(0, cur_down - prev[1])
                else:
                    # Start counting from the next poll so bytes transferred
                    # before the agent started are not charged to today's quota.
                    delta_up = 0
                    delta_down = 0
                up += delta_up
                down += delta_down
                prev_map[cid] = (cur_up, cur_down)
                chain = (conn.get("chains") or [""])[0]
                if chain:
                    counts[chain] = counts.get(chain, 0) + 1
                    if self.conn_baseline_done and cid not in prev_ids:
                        new_counts[chain] = new_counts.get(chain, 0) + 1
                    item = node_delta.setdefault(chain, [0, 0])
                    item[0] += delta_up
                    item[1] += delta_down
                provider = provider_of.get(chain, "")
                if provider:
                    item = provider_delta.setdefault(provider, [0, 0])
                    item[0] += delta_up
                    item[1] += delta_down
            self.conn_prev = prev_map
            self.connections_cache = counts
            self.conn_baseline_done = True
            self.new_connections_cache = new_counts
            ts = int(time.time())
            self.conn_history.append(
                {
                    "ts": ts,
                    "active": dict(counts),
                    "new": dict(new_counts),
                }
            )
            cutoff = ts - 900
            self.conn_history = [
                item for item in self.conn_history if int(item["ts"]) >= cutoff
            ]
            self._acc_connection_minute(ts, counts, new_counts)
            rows = [
                (ts, "traffic_up", up),
                (ts, "traffic_down", down),
                (ts, "connections", len(conns)),
            ]
            for provider, (p_up, p_down) in provider_delta.items():
                rows.append((ts, "provider_up:" + provider, p_up))
                rows.append((ts, "provider_down:" + provider, p_down))
            self.db.add_metrics(rows)
            if prev_state is None:
                try:
                    names = list(self.all_node_map().keys())
                    seed_up, seed_down = self.db.traffic_sum(names, today, today)
                except Exception:
                    seed_up = seed_down = 0
                kernel_today = [
                    seed_up + kernel_delta[0],
                    seed_down + kernel_delta[1],
                ]
            else:
                kernel_today = [
                    kernel_delta[0],
                    kernel_delta[1],
                ]
            self.db.add_traffic_daily(today, node_delta, provider_of)
            if prev_state is None or prev_state.get("day") != today:
                self.db.set_traffic_kernel(today, kernel_today[0], kernel_today[1])
            else:
                self.db.add_traffic_daily(
                    today, {KERNEL_TOTAL_KEY: list(kernel_delta)}
                )
            self.kernel_traffic_state = {
                "day": today,
                "up": cur_up_total,
                "down": cur_down_total,
                "ts": ts,
            }
            try:
                self.db.set_meta(
                    "kernel_traffic_counter",
                    json.dumps(self.kernel_traffic_state),
                )
            except Exception:
                pass
        except Exception as exc:
            self.last_error = "connections: %s" % exc

    def record_group_metrics(self, now):
        if now - self.last_group_metrics < 300:
            return
        self.last_group_metrics = now
        rows = []
        selections = []
        for name, group in self.groups().items():
            if name == "GLOBAL":
                continue
            resolved = self.resolve(name)
            if resolved and resolved.get("score") is not None:
                rows.append((now, "group_score:" + name, float(resolved["score"])))
            rows.append(
                (
                    now,
                    "group_qualified:" + name,
                    float((resolved or {}).get("qualified_count") or 0),
                )
            )
            rows.append(
                (
                    now,
                    "group_connections:" + name,
                    float(self.group_connection_count(name)),
                )
            )
            current = group.get("now")
            if current:
                selections.append((name, current))
        for set_def in self.cfg.data.get("sets") or []:
            try:
                metrics = self.set_metrics(set_def)
            except Exception:
                continue
            sid = metrics.get("id")
            if not sid:
                continue
            if metrics.get("avg_score") is not None:
                rows.append((now, "set_score:" + sid, float(metrics["avg_score"])))
            rows.append((now, "set_qualified:" + sid, float(metrics.get("qualified") or 0)))
            rows.append((now, "set_connections:" + sid, float(metrics.get("connections") or 0)))
        self.db.add_metrics(rows)
        self.db.add_selections(now, selections)

    def record_node_snapshots(self, now):
        interval = max(
            60,
            int(self.cfg.data["sampling"].get("snapshot_interval_sec") or 300),
        )
        if now - self.last_node_snapshots < interval:
            return
        self.last_node_snapshots = now
        groups = self.groups()
        rows = []
        stats_rows = []
        egress_all = set()
        egress_keep = set()
        for gname in self._egress_groups().keys():
            if gname in groups:
                egress_all.update(
                    n for n in self._leaf_names(gname) if not is_builtin(n)
                )
                egress_keep.update(self._egress_active_nodes(gname))
        for node in self.all_node_map():
            if node in groups or is_builtin(node):
                continue
            if node in egress_all and node not in egress_keep:
                continue
            info = self.node_score(node)
            if info["score"] is None:
                continue
            color = info.get("color") or {}
            rows.append(
                (
                    now,
                    node,
                    info["score"],
                    info["latency"],
                    info["stability"],
                    info["success"],
                    info["samples"],
                    1 if info["recent_pass"] else 0,
                    info.get("base_score"),
                    info.get("color_adj"),
                    info.get("color_quality"),
                    1 if info.get("only_fallback") else 0,
                    info.get("score_plan") or "",
                )
            )
            stats_rows.append(
                {
                    "node": node,
                    "score": info["score"],
                    "latency": info["latency"],
                    "stability": info["stability"],
                    "success": info["success"],
                    "samples": info["samples"],
                    "recent_pass": info.get("recent_pass"),
                    "base_score": info.get("base_score"),
                    "color_string": info.get("color_string") or "",
                    "color_adj": info.get("color_adj"),
                    "color_quality": info.get("color_quality"),
                    "only_fallback": info.get("only_fallback"),
                    "score_plan": info.get("score_plan") or "",
                    "median_ms": info.get("median_ms"),
                    "cv": info.get("cv"),
                    "success_pct": info.get("success_pct"),
                }
            )
        if rows:
            self.db.insert_node_snapshots(rows)
        if stats_rows:
            try:
                self.node_stats.record_snapshots(now, stats_rows)
            except Exception:
                pass

    def group_connection_count(self, name):
        return sum(self.connections_cache.get(n, 0) for n in self._leaf_names(name))

    def _days_until(self, value):
        if not value:
            return None
        try:
            as_str = str(value)
            if as_str.isdigit():
                ts = float(as_str)
                if ts > 10 ** 12:
                    ts /= 1000
                return round((ts - time.time()) / 86400, 1)
            from datetime import datetime

            dt = datetime.strptime(as_str[:10], "%Y-%m-%d")
            return round((dt.timestamp() - time.time()) / 86400, 1)
        except Exception:
            return None

    def rule_metrics(self, rule):
        group_name = rule.get("group") or ""
        metrics = {"time_window": time.strftime("%H:%M")}
        leaves = self.leaf_scores(group_name) if group_name else {}
        scores = [v["score"] for v in leaves.values()]
        metrics["group_avg_score"] = (
            round(sum(scores) / len(scores), 1) if scores else None
        )
        metrics["group_min_score"] = min(scores) if scores else None
        metrics["group_qualified_count"] = (
            len(self.qualified_leaves(group_name)) if group_name else 0
        )
        metrics["group_connections"] = (
            self.group_connection_count(group_name) if group_name else 0
        )
        resolved = self.resolve(group_name) if group_name else None
        metrics["current_score"] = (
            self.current_score(group_name) if group_name else None
        )
        if (
            resolved
            and resolved.get("score") is not None
            and metrics["current_score"] is not None
        ):
            metrics["score_delta"] = round(
                float(resolved["score"]) - float(metrics["current_score"]), 1
            )
        else:
            metrics["score_delta"] = None
        total = fail = 0
        if group_name:
            url = self.cfg.data["sampling"]["test_url"]
            since = int(time.time()) - int(
                self.cfg.data["scoring"]["window_minutes"]
            ) * 60
            for node in set(self._leaf_names(group_name)):
                rows = self.db.samples_since(node, url, since)
                total += len(rows)
                fail += sum(1 for row in rows if not row["ok"])
        metrics["group_fail_rate"] = (
            round(100.0 * fail / total, 1) if total else None
        )
        provider_name = rule.get("provider") or ""
        if provider_name:
            info = (self.cfg.data.get("providers_manual") or {}).get(
                provider_name
            ) or {}
            total_gb = float(info.get("total_gb") or 0)
            used_gb = float(info.get("used_gb") or 0)
            metrics["provider_remaining_pct"] = (
                round(100.0 * (total_gb - used_gb) / total_gb, 1)
                if total_gb > 0
                else None
            )
            metrics["provider_expire_days"] = self._days_until(
                info.get("expire_at")
            )
        return metrics

    def evaluate_rules(self):
        # Legacy rules (no `actions` list). v2 rules are handled by
        # evaluate_rules_v2; both can coexist while the UI migrates.
        rules = [
            r
            for r in (self.cfg.data.get("rules") or [])
            if not r.get("actions")
        ]
        if not rules:
            return None
        if "group_connections" in json.dumps(rules):
            self.refresh_connections()
        for rule in rules:
            if not isinstance(rule, dict) or rule.get("enabled") is False:
                continue
            try:
                metrics = self.rule_metrics(rule)
                if not eval_condition(rule.get("condition"), metrics):
                    continue
            except Exception as exc:
                self.last_error = "rule: %s" % exc
                continue
            self.execute_rule_action(rule, metrics)
            return rule.get("name") or rule.get("id")
        return None

    def rules_test(self, rules=None):
        rules = rules if rules is not None else self.cfg.data.get("rules") or []
        if "group_connections" in json.dumps(rules):
            self.refresh_connections(force=True)
        out = []
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            metrics = self.rule_metrics(rule)
            out.append(
                {
                    "name": rule.get("name") or rule.get("id"),
                    "matched": eval_condition(rule.get("condition"), metrics),
                    "metrics": metrics,
                }
            )
        return out

    def execute_rule_action(self, rule, metrics):
        action = rule.get("action") or {}
        action_type = action.get("type") or "switch"
        name = rule.get("name") or rule.get("id") or "rule"
        target_group = action.get("group") or rule.get("group")
        if action_type == "alert":
            self.db.add_decision(
                "recommend", target_group or "-", "", "", "rule_alert:%s" % name, metrics
            )
            self.notifier.send("rule", "规则命中：%s" % name)
            return
        if self.cfg.data["mode"] == "off" or not target_group:
            return
        to = action.get("to") or "best_leaf"
        target = None
        if isinstance(to, str) and to.startswith("group:"):
            target = to.split(":", 1)[1]
        elif isinstance(to, str) and to.startswith("node:"):
            target = to.split(":", 1)[1]
        elif to == "best_child":
            resolved = self.resolve(target_group)
            target = resolved["target"] if resolved else None
        elif to == "best_leaf":
            leaves = self.leaf_scores(target_group)
            scored = []
            for node in leaves:
                score, _pen, _active = self.effective_node_score(node)
                if score is not None:
                    scored.append((score, node))
            target = max(scored)[1] if scored else None
        elif isinstance(to, dict):
            target = to.get("name")
        elif isinstance(to, str) and to not in ("best_child", "best_leaf"):
            target = to
        if not target:
            return
        self.apply_switch(
            target_group,
            target,
            "rule:%s" % name,
            {"rule": name, "metrics": metrics},
        )

    def unfreeze_group(self, group, reset_anti_flap=False, evaluate=False):
        state = self.db.get_group_state(group)
        state["frozen_until"] = None
        if reset_anti_flap:
            state["last_switch_at"] = None
            state["switches"] = []
            state["confirm_count"] = 0
            state["last_target"] = None
        self.db.save_group_state(state)
        self.db.add_decision(
            "manual",
            group,
            "",
            "",
            "manual_unfreeze",
            {"reset_anti_flap": reset_anti_flap, "evaluate": evaluate},
        )
        self.notifier.send("freeze", "已解除冻结：%s" % group)
        result = {"ok": True, "group": group, "frozen_until": None}
        groups = self.groups()
        if group in groups:
            if self.rule_controlled(group):
                self.evaluate_rules_v2()
                result["rules_evaluated"] = True
                if evaluate:
                    result["evaluated"] = True
                return result
            corrected = self.pool_correct(group, groups, force=True)
            result["pool_corrected"] = bool(corrected)
            if evaluate:
                self.evaluate_group(group, groups)
                result["evaluated"] = True
        return result

    def pool_update(self, group, op, member=None, fallback_group=None):
        if group not in self.groups():
            raise ValueError("unknown group")
        profile = dict(self.group_profile(group))
        pool = list(profile.get("candidates") or [])
        direct_groups = self.direct_groups_of(group)
        if op == "add":
            if member not in direct_groups:
                raise ValueError("不是该组的直接子组")
            if member not in pool:
                pool.append(member)
        elif op == "remove":
            pool = [n for n in pool if n != member]
        elif op == "set_fallback":
            if fallback_group and fallback_group not in direct_groups:
                raise ValueError("兜底策略组不是该组的直接子组")
            profile["fallback_group"] = fallback_group or ""
        elif op == "clear":
            pool = []
        else:
            raise ValueError("unknown op")
        profile["candidates"] = pool
        self.cfg.update({"groups": {group: profile}})
        return {
            "ok": True,
            "group": group,
            "candidates": pool,
            "fallback_group": profile.get("fallback_group") or "",
        }

    def switch_pool_best(self, group):
        group_def = self.groups().get(group)
        if not group_def or group_def.get("type") != "Selector":
            raise ValueError("unknown group")
        resolved = self.resolve(group)
        if not resolved or not resolved.get("target"):
            return {"ok": False, "error": "候选池内无可用节点"}
        target = resolved["target"]
        current = group_def.get("now")
        if target == current:
            return {"ok": True, "target": target, "unchanged": True}
        self.client.select(group, target)
        now = int(time.time())
        state = self.db.get_group_state(group)
        state["last_manual_switch_at"] = now
        freeze = self.cfg.data.get("freeze") or {}
        profile = self.group_profile(group)
        if freeze.get("enabled", True) and profile.get("freeze_enabled", True):
            state["frozen_until"] = now + int(freeze.get("hours", 6)) * 3600
        self.db.save_group_state(state)
        self.agent_targets[group] = target
        self.now_map[group] = target
        self.db.add_decision(
            "manual", group, current, target, "manual_pool_switch", {}
        )
        return {"ok": True, "target": target}

    def _target_score_value(self, name):
        try:
            if name in self.groups():
                resolved = self.resolve(name)
                return resolved.get("score") if resolved else None
            node = self.node_score(name)
            return node.get("score")
        except Exception:
            return None

    def apply_switch(
        self,
        group_name,
        target,
        reason,
        detail,
        ignore_freeze=False,
        ignore_anti_flap=False,
        emergency=False,
        status_out=None,
    ):
        def finish(ok, status):
            if status_out is not None:
                status_out["result"] = status
            return ok

        group = self.proxies.get(group_name) or {}
        if not group or group.get("type") != "Selector":
            return finish(False, "not_selector")
        current = group.get("now")
        if target == current:
            return finish(False, "same")
        if self.resource_paused or self.cfg.data["mode"] == "off":
            return finish(False, "paused")
        now_ts = int(time.time())
        state = self.db.get_group_state(group_name)
        if (
            not ignore_freeze
            and state.get("frozen_until")
            and now_ts < int(state["frozen_until"])
        ):
            return finish(False, "frozen")
        mode = self.cfg.data["mode"]
        dry = self.dry_run_active(now_ts) if mode == "switch" else False
        log_mode = "recommend" if mode == "recommend" else ("dry_run" if dry else "switch")
        detail = dict(detail or {})
        if not detail.get("from_score"):
            detail.setdefault("from_score", self._target_score_value(current))
        if not detail.get("to_score"):
            detail.setdefault("to_score", self._target_score_value(target))
        try:
            if target not in self.groups():
                node = self.node_score(target)
                detail.setdefault("to_color", node.get("color_string"))
                detail.setdefault("to_plan", node.get("score_plan"))
        except Exception:
            pass
        if self.cfg.data["mode"] == "recommend" or dry:
            self.db.add_decision(
                log_mode, group_name, current, target, reason, detail
            )
            return finish(False, log_mode)
        anti = self.cfg.data["anti_flap"]
        switches = [
            t for t in state.get("switches", []) if now_ts - int(t) < 3600
        ]
        emergency_switches = [
            t
            for t in state.get("emergency_switches", [])
            if now_ts - int(t) < 3600
        ]
        emergency_override = bool(emergency and anti.get("emergency_enabled", True))
        if not ignore_anti_flap:
            if emergency_override:
                e_cool = anti.get("emergency_cooldown_sec")
                e_cool = 60 if e_cool is None else int(e_cool)
                if state.get("last_emergency_at") and now_ts - int(
                    state["last_emergency_at"]
                ) < e_cool:
                    return finish(False, "emergency_cooldown")
                e_max = int(anti.get("emergency_max_switches_per_hour") or 15)
                if len(emergency_switches) >= e_max:
                    return finish(False, "emergency_rate_limit")
            else:
                if state.get("last_switch_at") and now_ts - int(
                    state["last_switch_at"]
                ) < int(anti["cooldown_sec"]):
                    return finish(False, "cooldown")
                if len(switches) >= int(anti["max_switches_per_hour"]):
                    return finish(False, "rate_limit")
        try:
            self.client.select(group_name, target)
        except Exception as exc:
            self.last_error = "rule switch %s: %s" % (group_name, exc)
            self.notifier.send(
                "error", "规则切换失败：%s → %s（%s）" % (group_name, target, exc)
            )
            return finish(False, "error")
        self.agent_targets[group_name] = target
        switches.append(now_ts)
        state["last_switch_at"] = now_ts
        state["switches"] = switches[-20:]
        if emergency_override:
            emergency_switches.append(now_ts)
            state["last_emergency_at"] = now_ts
            state["emergency_switches"] = emergency_switches[-20:]
        state["confirm_count"] = 0
        self.db.save_group_state(state)
        self.now_map[group_name] = target
        detail = dict(detail or {})
        if emergency_override:
            detail["emergency_override"] = True
        self.db.add_decision(
            "switch", group_name, current, target, reason, detail
        )
        title = "紧急切换" if emergency_override else "规则切换"
        self.notifier.send(
            "switch",
            "%s：%s\n%s → %s\n原因 %s"
            % (title, group_name, current, target, reason),
        )
        return finish(True, "switched")

    # ---- rules v2 -------------------------------------------------------
    def rule_by_id(self, rule_id):
        for rule in self.cfg.data.get("rules") or []:
            if rule.get("id") == rule_id or rule.get("name") == rule_id:
                return rule
        return None

    def _children(self, node):
        if not isinstance(node, dict):
            return []
        return node.get("items") or node.get("conditions") or []

    def _cond_depth(self, node, depth=1):
        if not isinstance(node, dict):
            return depth
        children = self._children(node)
        if not children:
            return depth
        return max(self._cond_depth(child, depth + 1) for child in children)

    def _collect_refs(self, node, out=None):
        out = out if out is not None else []
        if not isinstance(node, dict):
            return out
        if node.get("type") == "ref" and node.get("rule_id"):
            out.append(node["rule_id"])
        for child in self._children(node):
            self._collect_refs(child, out)
        return out

    def _ref_chain_depth(self, rule, stack=None, depth=1):
        stack = list(stack or [])
        rid = rule.get("id") or rule.get("name")
        if rid in stack:
            return 999
        stack.append(rid)
        result = depth
        for ref_id in self._collect_refs(rule.get("condition") or {}):
            child = self.rule_by_id(ref_id)
            if child:
                result = max(
                    result, self._ref_chain_depth(child, stack, depth + 1)
                )
        return result

    def _has_ref_cycle(self, rule, stack=None):
        stack = list(stack or [])
        rid = rule.get("id") or rule.get("name")
        if rid in stack:
            return True
        stack.append(rid)
        for ref_id in self._collect_refs(rule.get("condition") or {}):
            child = self.rule_by_id(ref_id)
            if child and self._has_ref_cycle(child, stack):
                return True
        return False

    def validate_rule_v2(self, rule):
        errors = []
        warnings = []
        if not isinstance(rule, dict):
            return ["规则必须是对象"], []
        name = rule.get("name") or rule.get("id") or "未命名"
        priority = rule.get("priority")
        if priority is not None:
            try:
                value = int(priority)
                if value < 1 or value > 9:
                    errors.append("%s: 优先级必须在 1–9 之间" % name)
            except (TypeError, ValueError):
                errors.append("%s: 优先级必须是 1–9 的整数" % name)
        condition = rule.get("condition")
        if not isinstance(condition, dict):
            errors.append("%s: 缺少条件" % name)
        elif self._cond_depth(condition) > 7:
            errors.append("%s: 条件嵌套超过 7 层" % name)
        refs = self._collect_refs(condition)
        if len(refs) > 7:
            errors.append("%s: 引用的子规则超过 7 个" % name)
        for ref_id in refs:
            if not self.rule_by_id(ref_id):
                errors.append("%s: 子规则不存在 %s" % (name, ref_id))
        if self._has_ref_cycle(rule):
            errors.append("%s: 子规则循环引用" % name)
        elif self._ref_chain_depth(rule) > 7:
            errors.append("%s: 子规则嵌套超过 7 层" % name)
        actions = rule.get("actions") or []
        if not actions:
            errors.append("%s: 没有动作" % name)
        global_rule = rule.get("rule_type") == "global"
        for action in actions:
            if action.get("type") == "switch_group":
                group = action.get("group")
                if not group:
                    errors.append("%s: 切换动作没有目标组" % name)
                    continue
                if self.proxies:
                    if group not in self.groups():
                        errors.append("%s: 目标组不存在 %s" % (name, group))
                    elif not self.group_enabled(group):
                        errors.append(
                            "%s: 目标组未启用（先在“设置 → 按组管理”勾选）: %s"
                            % (name, group)
                        )
                    else:
                        to = action.get("to") or ""
                        groups_now = self.groups()
                        direct = [
                            n
                            for n in (
                                (self.proxies.get(group) or {}).get("all")
                                or []
                            )
                            if not is_builtin(n)
                        ]
                        if isinstance(to, str):
                            if to == "best_leaf":
                                if not [
                                    n for n in direct if n not in groups_now
                                ]:
                                    errors.append(
                                        "%s: %s 没有可直接选择的叶子节点，请改用“最佳子组”或“沿路径切换”"
                                        % (name, group)
                                    )
                            elif to == "best_child":
                                if not [n for n in direct if n in groups_now]:
                                    errors.append(
                                        "%s: %s 没有可直接选择的子组，请改用“最佳叶子”或“沿路径切换”"
                                        % (name, group)
                                    )
                            elif to == "best_path":
                                detail = self.resolve_action_target_detail(
                                    group, to
                                )
                                if not detail.get("steps"):
                                    warnings.append(
                                        "%s: %s 当前没有可用路径：%s"
                                        % (
                                            name,
                                            group,
                                            detail.get("note") or "无可用成员",
                                        )
                                    )
                            elif to.startswith("group:"):
                                target = to.split(":", 1)[1]
                                if target not in direct or target not in groups_now:
                                    errors.append(
                                        "%s: %s 不是 %s 的直接子组"
                                        % (name, target, group)
                                    )
                                else:
                                    pool = (
                                        self.group_profile(group).get(
                                            "candidates"
                                        )
                                        or []
                                    )
                                    if pool and target not in pool:
                                        errors.append(
                                            "%s: %s 不在 %s 的候选池内"
                                            % (name, target, group)
                                        )
                            elif to.startswith("node:"):
                                target = to.split(":", 1)[1]
                                if target not in direct or target in groups_now:
                                    errors.append(
                                        "%s: %s 不是 %s 的直接叶子节点"
                                        % (name, target, group)
                                    )
                        if isinstance(to, str) and to.startswith("set:"):
                            set_def = self.get_set(to.split(":", 1)[1])
                            if set_def:
                                try:
                                    members = self.set_members(set_def)
                                except Exception as exc:
                                    errors.append("%s: %s" % (name, exc))
                                    members = set()
                                entries = self._action_pool_entries(group)
                                leaf_set = {leaf for leaf, _m, _s in entries}
                                if members and not (members & leaf_set):
                                    warnings.append(
                                        "%s: 集合里没有属于 %s 候选池可用子组的节点，执行时会过滤并跳过"
                                        % (name, group)
                                    )
        for node in self._walk_metric_nodes(condition):
            scope = node.get("scope") or {}
            if global_rule and not node.get("scope"):
                errors.append(
                    "%s: 全局规则的条件必须显式选择数据源（组/机场/集合）" % name
                )
            if scope.get("type") == "set":
                set_def = self.get_set(scope.get("name"))
                if not set_def:
                    errors.append("%s: 集合不存在 %s" % (name, scope.get("name")))
                else:
                    try:
                        if not self.set_members(set_def):
                            warnings.append(
                                "%s: 集合 %s 当前没有命中节点"
                                % (name, scope.get("name"))
                            )
                    except Exception as exc:
                        errors.append("%s: %s" % (name, exc))
            metric = node.get("metric") or ""
            if metric.startswith("traffic_"):
                key = self.quota_key(
                    (scope or {}).get("type") or "", (scope or {}).get("name") or ""
                )
                quota = (self.cfg.data.get("traffic_quotas") or {}).get(key) or {}
                period = node.get("period") or "today"
                limit = (
                    quota.get("daily_limit_gb")
                    if period == "today"
                    else quota.get("monthly_limit_gb")
                )
                if not limit:
                    warnings.append(
                        "%s: %s 未配置额度，该条件不会成立"
                        % (name, key)
                    )
            if metric in (
                "best_score_delta",
                "avg_score_delta",
                "cf_used_pct_delta",
                "cf_requests_delta",
            ) and not node.get("compare_scope"):
                warnings.append(
                    "%s: %s 需要选择对比数据源，否则条件不会成立" % (name, metric)
                )
            try:
                value = float(node.get("value"))
                if metric in ("group_avg_score", "avg_score", "current_score") and not (
                    -100 <= value <= 100
                ):
                    warnings.append("%s: 分数阈值超出 0-100" % name)
                if metric and "pct" in metric and not (-100 <= value <= 100):
                    warnings.append("%s: 百分比阈值超出 0-100" % name)
            except (TypeError, ValueError):
                pass
        return errors, warnings

    def _walk_metric_nodes(self, node):
        if not isinstance(node, dict):
            return
        if node.get("metric"):
            yield node
        for child in self._children(node):
            yield from self._walk_metric_nodes(child)

    def _metric_rows(self, node, window_minutes=None):
        cfg = self.cfg.data["scoring"]
        url = self.cfg.data["sampling"]["test_url"]
        if cfg.get("score_mode") == "recent":
            return self.db.latest_samples(
                node, url, max(1, int(cfg.get("recent_n") or 4))
            )
        minutes = int(window_minutes or cfg["window_minutes"])
        return self.db.samples_since(node, url, int(time.time()) - minutes * 60)

    def _current_leaf_path(self, group_name, depth=0):
        if depth > 6:
            return None
        group = self.proxies.get(group_name) or {}
        now = group.get("now")
        if not now or is_builtin(now):
            return None
        if now in self.groups():
            return self._current_leaf_path(now, depth + 1)
        return now

    def current_health_metric(self, scope_type, scope_name, metric):
        if scope_type != "group" or scope_name not in self.groups():
            return None
        group = self.proxies.get(scope_name) or {}
        current = group.get("now")
        if not current:
            return None
        if metric == "current_usable":
            if current in self.groups():
                resolved = self.resolve(current)
                return (
                    1
                    if resolved and resolved.get("score") is not None
                    else 0
                )
            return 1 if self.node_score(current).get("eligible") else 0
        leaf = self._current_leaf_path(scope_name)
        if not leaf:
            return None
        url = self.cfg.data["sampling"]["test_url"]
        if metric == "current_latest_ok":
            rows = self.db.latest_samples(leaf, url, 1)
            if not rows:
                return None
            return 1 if rows[-1].get("ok") else 0
        if metric == "current_latest_age_sec":
            ts = self.db.latest_sample_ts(leaf, url)
            if not ts:
                return None
            return max(0, int(time.time()) - int(ts))
        if metric == "current_fail_streak":
            rows = self.db.latest_samples(leaf, url, 20)
            streak = 0
            for row in reversed(rows):
                if row.get("ok"):
                    break
                streak += 1
            return streak
        return None

    def metric_value_v2(
        self,
        metric,
        scope,
        period="today",
        window_minutes=None,
        compare_scope=None,
    ):
        scope_type = (scope or {}).get("type") or "group"
        scope_name = (scope or {}).get("name") or ""
        if metric in (
            "current_usable",
            "current_fail_streak",
            "current_latest_ok",
            "current_latest_age_sec",
        ):
            return self.current_health_metric(scope_type, scope_name, metric)
        nodes = self.scope_nodes(scope_type, scope_name)
        score_nodes = nodes
        if scope_type == "group" and self._is_egress_group(scope_name):
            score_nodes = sorted(self._egress_active_nodes(scope_name))
        infos = [self.node_score(node) for node in score_nodes]
        eff_scores = []
        for node, info in zip(score_nodes, infos):
            if info.get("score") is None:
                eff_scores.append(None)
                continue
            pen, _active = self.node_load_penalty(node)
            eff_scores.append(round(float(info["score"]) - pen, 1))
        scores = [v for v in eff_scores if v is not None]
        eligible_scores = [
            eff_scores[idx]
            for idx, i in enumerate(infos)
            if eff_scores[idx] is not None and i.get("eligible")
        ]
        qualified = sum(1 for i in infos if i["qualified"])
        avg = round(sum(scores) / len(scores), 1) if scores else None
        if metric in (
            "connections",
            "group_connections",
            "provider_connections",
            "set_connections",
        ):
            return sum(self.connections_cache.get(n, 0) for n in nodes)
        if metric in ("connections_new_5m", "group_connections_new_5m"):
            return self.connection_scope_metrics(scope_type, scope_name).get(
                "new_5m", 0
            )
        if metric in ("connections_avg_5m", "group_connections_avg_5m"):
            return self.connection_scope_metrics(scope_type, scope_name).get(
                "avg_5m", 0
            )
        if metric in ("cf_used_pct_delta", "cf_requests_delta"):
            left = self.cf_scope_summary(scope_type, scope_name)
            other = compare_scope or {}
            other_type = (other.get("type") or scope_type) or "provider"
            other_name = other.get("name") or ""
            right = self.cf_scope_summary(other_type, other_name)
            if (
                not left
                or not right
                or not left.get("fresh")
                or not right.get("fresh")
            ):
                return None
            if metric == "cf_used_pct_delta":
                if left.get("used_pct") is None or right.get("used_pct") is None:
                    return None
                return round(float(left["used_pct"]) - float(right["used_pct"]), 1)
            if left.get("requests") is None or right.get("requests") is None:
                return None
            return int(left["requests"]) - int(right["requests"])
        if metric.startswith("cf_"):
            summary = self.cf_scope_summary(scope_type, scope_name)
            if not summary:
                return None
            if metric == "cf_data_fresh":
                return summary.get("fresh", 0)
            if metric == "cf_data_age_sec":
                return summary.get("age_sec")
            if not summary.get("fresh"):
                return None
            return {
                "cf_requests_today": summary.get("requests"),
                "cf_used_pct": summary.get("used_pct"),
                "cf_remaining_pct": summary.get("remaining_pct"),
                "cf_request_rate_5m": summary.get("rate_5m"),
                "cf_errors_today": summary.get("errors"),
            }.get(metric)
        if metric in ("group_avg_score", "avg_score"):
            return avg
        if metric == "best_score":
            return max(eligible_scores) if eligible_scores else None
        if metric in ("group_min_score", "min_score"):
            return min(scores) if scores else None
        if metric in ("group_qualified_count", "qualified_count"):
            return qualified
        if metric in ("best_score_delta", "avg_score_delta"):
            other = compare_scope or {}
            other_type = (other.get("type") or scope_type) or "group"
            other_name = other.get("name") or ""
            other_nodes = self.scope_nodes(other_type, other_name)
            if other_type == "group" and self._is_egress_group(other_name):
                other_nodes = sorted(self._egress_active_nodes(other_name))
            other_infos = [self.node_score(node) for node in other_nodes]
            other_scores = []
            other_eligible = []
            for node, info in zip(other_nodes, other_infos):
                if info.get("score") is None:
                    continue
                pen, _active = self.node_load_penalty(node)
                value = round(float(info["score"]) - pen, 1)
                other_scores.append(value)
                if info.get("eligible"):
                    other_eligible.append(value)
            if metric == "best_score_delta":
                left = max(eligible_scores) if eligible_scores else None
                right = max(other_eligible) if other_eligible else None
            else:
                left = avg
                right = (
                    round(sum(other_scores) / len(other_scores), 1)
                    if other_scores
                    else None
                )
            if left is None or right is None:
                return None
            return round(float(left) - float(right), 1)
        if metric in ("avg_latency_ms", "best_latency_ms"):
            medians = []
            for node in score_nodes:
                rows = self._metric_rows(node, window_minutes)
                delays = sorted(
                    r["delay"] for r in rows if r["ok"] and r["delay"]
                )
                if delays:
                    medians.append(delays[len(delays) // 2])
            if not medians:
                return None
            if metric == "best_latency_ms":
                return min(medians)
            return round(sum(medians) / len(medians))
        if metric in ("group_fail_rate", "fail_rate"):
            total = fail = 0
            for node in score_nodes:
                rows = self._metric_rows(node, window_minutes)
                total += len(rows)
                fail += sum(1 for row in rows if not row["ok"])
            return round(100.0 * fail / total, 1) if total else None
        if metric == "time_window":
            return time.strftime("%H:%M")
        if metric == "current_score":
            return self.current_score(scope_name) if scope_type == "group" else None
        if metric == "score_delta":
            if scope_type != "group":
                return None
            resolved = self.resolve(scope_name)
            current = self.current_score(scope_name)
            if resolved and resolved.get("score") is not None:
                return round(float(resolved["score"]) - float(current), 1)
            return None
        if metric in (
            "traffic_used_gb",
            "traffic_remaining_gb",
            "traffic_remaining_pct",
        ):
            usage = self.quota_usage(scope_type, scope_name, period)
            key = {
                "traffic_used_gb": "used_gb",
                "traffic_remaining_gb": "remaining_gb",
                "traffic_remaining_pct": "remaining_pct",
            }[metric]
            return usage.get(key)
        if metric in ("provider_remaining_pct", "provider_expire_days"):
            usage = self.quota_usage(scope_type, scope_name, period)
            return (
                usage.get("remaining_pct")
                if metric == "provider_remaining_pct"
                else usage.get("expire_days")
            )
        groups = self.groups()
        if scope_type == "group" and scope_name in groups:
            direct = [
                n for n in self.candidates(scope_name) if not is_builtin(n)
            ]
            direct_leaves = [n for n in direct if n not in groups]
            if self._is_egress_group(scope_name):
                active = self._egress_active_nodes(scope_name)
                direct_leaves = [n for n in direct_leaves if n in active]
            child_groups = [n for n in direct if n in groups]
            usable_leaves = [
                n
                for n in direct_leaves
                if self.node_score(n).get("eligible")
            ]
            usable_children = []
            for child in child_groups:
                resolved = self.resolve(child)
                if resolved and resolved.get("score") is not None:
                    usable_children.append(child)
            usable = len(usable_leaves) + len(usable_children)
            healthy = len(self.leaf_scores(scope_name))
            if metric == "group_usable_count":
                return usable
            if metric == "group_healthy_count":
                return healthy
            if metric == "group_direct_leaf_count":
                return len(direct_leaves)
            if metric == "group_child_count":
                return len(child_groups)
        if metric in ("group_usable_count", "set_usable_count"):
            return len([i for i in infos if i.get("eligible")])
        if metric in ("group_healthy_count", "set_healthy_count"):
            return len([i for i in infos if i.get("eligible")])
        if metric == "node_count":
            return len(nodes)
        return None

    def eval_condition_v2(
        self, node, rule, depth=0, stack=None, annotate=True
    ):
        stack = stack or []
        if depth > 8 or not isinstance(node, dict):
            return {"type": "invalid", "pass": False}
        node_type = node.get("type")
        if node_type in ("and", "or", "not") or self._children(node):
            children = []
            for child in self._children(node):
                children.append(
                    self.eval_condition_v2(child, rule, depth + 1, stack, annotate)
                )
            if node_type == "not" or node.get("logic") == "not":
                passed = not (children[0]["pass"] if children else False)
            elif node_type == "or" or node.get("logic") == "any":
                passed = any(child["pass"] for child in children)
            else:
                passed = all(child["pass"] for child in children)
            return {
                "type": node_type or "and",
                "pass": passed,
                "items": children,
            }
        if node_type == "ref":
            ref_id = node.get("rule_id")
            if not ref_id or ref_id in stack or len(stack) >= 7:
                return {"type": "ref", "rule_id": ref_id, "pass": False}
            ref_rule = self.rule_by_id(ref_id)
            if not ref_rule:
                return {"type": "ref", "rule_id": ref_id, "pass": False}
            result = self.eval_condition_v2(
                ref_rule.get("condition") or {},
                ref_rule,
                depth + 1,
                stack + [ref_id],
                annotate,
            )
            return {"type": "ref", "rule_id": ref_id, "pass": result["pass"], "child": result}
        # metric leaf (new or legacy)
        metric = node.get("metric")
        scope = node.get("scope") or {
            "type": "group",
            "name": rule.get("group") or "",
        }
        actual = self.metric_value_v2(
            metric,
            scope,
            node.get("period") or "today",
            node.get("window_minutes"),
            node.get("compare_scope"),
        )
        passed = compare(actual, node.get("op", "lt"), node.get("value"))
        out = {
            "type": "metric",
            "metric": metric,
            "scope": scope,
            "compare_scope": node.get("compare_scope"),
            "op": node.get("op", "lt"),
            "value": node.get("value"),
            "actual": actual,
            "pass": passed,
        }
        if scope.get("type") == "set":
            set_def = self.get_set(scope.get("name"))
            if set_def:
                try:
                    members = sorted(self.set_members(set_def))
                    out["matched_nodes"] = members[:50]
                    out["matched_count"] = len(members)
                except Exception:
                    out["matched_nodes"] = []
        return out

    def rule_targets(self, rule):
        targets = []
        for action in rule.get("actions") or []:
            if action.get("type") == "switch_group" and action.get("group"):
                if action["group"] not in targets:
                    targets.append(action["group"])
        return targets

    def check_rule_v2(self, rule, update_state=True):
        rule_id = rule.get("id") or rule.get("name") or "?"
        now = int(time.time())
        result = self.eval_condition_v2(
            rule.get("condition") or {}, rule, 0, [], True
        )
        state = self.db.get_rule_state(rule_id)
        for_minutes = int(rule.get("for_minutes") or 0)
        ready = bool(result["pass"])
        reason = "ok" if ready else "condition_false"
        if ready and for_minutes > 0:
            true_since = state.get("true_since") or now
            if update_state and not state.get("true_since"):
                state["true_since"] = true_since
                self.db.save_rule_state(state)
            if now - int(true_since) < for_minutes * 60:
                ready = False
                reason = "waiting_duration"
        if not ready and not result["pass"] and update_state and state.get("true_since"):
            state["true_since"] = None
            self.db.save_rule_state(state)
        cooldown = int(rule.get("cooldown_sec") or 0)
        if ready and cooldown and state.get("last_fire"):
            if now - int(state["last_fire"]) < cooldown:
                ready = False
                reason = "cooldown"
        return {
            "ready": ready,
            "reason": reason,
            "annotated": result,
            "state": state,
            "now": now,
        }

    def _action_pool_entries(self, group):
        groups = self.groups()
        entries = []
        for member in self._egress_filter_members(group, self.candidates(group)):
            if is_builtin(member):
                continue
            if member in groups:
                leaves = self.leaf_scores(member)
                for leaf, info in leaves.items():
                    score, _pen, _active = self.effective_node_score(leaf)
                    if score is not None:
                        entries.append((leaf, member, score))
            else:
                info = self.node_score(member)
                if info.get("eligible") and info["score"] is not None:
                    score, _pen, _active = self.effective_node_score(member)
                    entries.append((member, member, score or 0))
        return entries

    def _direct_members(self, group):
        proxy = self.proxies.get(group) or {}
        if not proxy.get("all"):
            return []
        return [n for n in self.candidates(group) if not is_builtin(n)]

    def resolve_action_target(self, group, to):
        return self.resolve_action_target_detail(group, to).get("target")

    def _rule_margin(self):
        anti = self.cfg.data.get("anti_flap") or {}
        try:
            return max(0.0, float(anti.get("rule_margin", 3)))
        except (TypeError, ValueError):
            return 3.0

    def _node_rank_key(self, node, score):
        info = self.node_score(node) or {}
        med = info.get("median_ms")
        med = float(med) if med is not None else 1e9
        ts = int(info.get("last_ts") or 0)
        return (-float(score), med, -ts, str(node))

    def resolve_action_target_detail(self, group, to):
        mode = to or "best_leaf"
        out = {"target": None, "mode": mode, "note": ""}
        if isinstance(to, dict):
            out["target"] = to.get("name")
            return out
        text = str(mode)
        if text.startswith("group:"):
            out["target"] = text.split(":", 1)[1]
            return out
        if text.startswith("node:"):
            out["target"] = text.split(":", 1)[1]
            return out
        if text.startswith("set:"):
            set_id = text.split(":", 1)[1]
            set_def = self.get_set(set_id)
            if not set_def:
                out["note"] = "集合不存在：%s" % set_id
                return out
            members = self.set_members(set_def)
            if not members:
                out["note"] = "集合 %s 当前没有命中节点" % set_id
                return out
            entries = self._action_pool_entries(group)
            if not entries:
                out["note"] = (
                    "%s 当前没有通过健康门槛的可选成员" % group
                )
                return out
            leaf_map = {leaf: (member, score) for leaf, member, score in entries}
            in_set = [n for n in members if n in leaf_map]
            if not in_set:
                out["note"] = (
                    "集合 %s 里没有属于 %s 候选池可用子组的节点，已跳过"
                    % (set_id, group)
                )
                return out
            ranked = sorted(
                in_set, key=lambda n: self._node_rank_key(n, leaf_map[n][1])
            )
            current = (self.proxies.get(group) or {}).get("now")
            egress_ip = self._proxy_ip_of(current)
            same_preferred = False
            if self._is_egress_group(group) and egress_ip:
                threshold = float(self._egress_cfg().get("same_ip_min_score") or 60)
                same = [
                    leaf
                    for leaf in ranked
                    if self._proxy_ip_of(leaf) == egress_ip
                    and float(leaf_map[leaf][1]) >= threshold
                ]
                if same:
                    ranked = same
                    same_preferred = True
                    out["egress_ip"] = egress_ip
                    out["same_egress_preferred"] = True
            best_leaf = ranked[0]
            margin = self._rule_margin()
            if (
                margin > 0
                and current in leaf_map
                and current in in_set
                and best_leaf != current
                and float(leaf_map[best_leaf][1])
                - float(leaf_map[current][1])
                < margin
            ):
                out["target"] = leaf_map[current][0]
                out["leaf"] = current
                out["score"] = leaf_map[current][1]
                out["keep_current"] = True
                out["note"] = (
                    "当前节点已在集合 %s 内且领先不足 %.1f 分，保持当前"
                    % (set_id, margin)
                )
                return out
            out["target"] = leaf_map[best_leaf][0]
            out["leaf"] = best_leaf
            out["score"] = leaf_map[best_leaf][1]
            if egress_ip:
                out["egress_ip"] = egress_ip
                out["same_egress_preferred"] = same_preferred
            return out
        groups = self.groups()
        if text == "best_child":
            children = [n for n in self._direct_members(group) if n in groups]
            if not children:
                out["note"] = (
                    "%s 没有可直接选择的子组（可能只有叶子节点），请用最佳叶子或沿路径切换"
                    % group
                )
                return out
            best = None
            best_score = -1
            for child in children:
                resolved = self.resolve(child)
                if (
                    resolved
                    and resolved.get("score") is not None
                    and resolved["score"] > best_score
                ):
                    best, best_score = child, resolved["score"]
            out["target"] = best
            if not best:
                out["note"] = "%s 的可选子组最近都没有通过健康门槛" % group
            return out
        if text == "best_leaf":
            direct_leaves = [
                n
                for n in self._egress_filter_members(group, self._direct_members(group))
                if n not in groups
            ]
            if not direct_leaves:
                out["note"] = (
                    "%s 没有可直接选择的叶子节点（只包含子组），请用“最佳子组”或“沿路径切换”"
                    % group
                )
                return out
            current = (self.proxies.get(group) or {}).get("now")
            eligible_items = []
            for node in direct_leaves:
                info = self.node_score(node)
                score, penalty, active = self.effective_node_score(node)
                if info.get("eligible") and score is not None:
                    eligible_items.append((node, score, penalty, active))
            eligible_items.sort(
                key=lambda item: self._node_rank_key(item[0], item[1])
            )
            egress_ip = self._proxy_ip_of(current)
            same_preferred = False
            if self._is_egress_group(group) and egress_ip and eligible_items:
                threshold = float(self._egress_cfg().get("same_ip_min_score") or 60)
                same_items = [
                    item
                    for item in eligible_items
                    if self._proxy_ip_of(item[0]) == egress_ip
                    and float(item[1]) >= threshold
                ]
                if same_items:
                    eligible_items = same_items
                    same_preferred = True
            best = None
            best_score = -1
            best_penalty = 0
            best_active = 0
            if eligible_items:
                best, best_score, best_penalty, best_active = eligible_items[0]
            margin = self._rule_margin()
            if margin > 0 and best and current in direct_leaves and current != best:
                cinfo = self.node_score(current)
                cscore, cpen, cact = self.effective_node_score(current)
                if (
                    cinfo.get("eligible")
                    and cscore is not None
                    and float(best_score) - float(cscore) < margin
                ):
                    best, best_score = current, cscore
                    best_penalty, best_active = cpen, cact
                    out["keep_current"] = True
                    out["note"] = "当前节点已可用且领先不足 %.1f 分，保持当前" % margin
            out["target"] = best
            out["load_penalty"] = best_penalty
            out["load_connections"] = best_active
            out["score"] = best_score
            if egress_ip:
                out["egress_ip"] = egress_ip
                out["same_egress_preferred"] = same_preferred
            if not best:
                out["note"] = (
                    "%s 的直接叶子节点最近都没有通过健康门槛或没有评分" % group
                )
            return out
        if text == "best_path":
            origin = group
            steps = []
            path = [origin]
            current = origin
            seen = set()
            for _ in range(6):
                if current in seen:
                    break
                seen.add(current)
                proxy = self.proxies.get(current) or {}
                if not proxy.get("all") or proxy.get("type") != "Selector":
                    break
                best = None
                best_score = -1
                for member in self._direct_members(current):
                    if member in groups:
                        resolved = self.resolve(member)
                        score = resolved.get("score") if resolved else None
                    else:
                        info = self.node_score(member)
                        score = None
                        if info.get("eligible"):
                            score, _pen, _active = self.effective_node_score(member)
                    if score is not None and score > best_score:
                        best, best_score = member, score
                if best is None:
                    break
                steps.append({"group": current, "target": best})
                path.append(best)
                if best in groups:
                    current = best
                    continue
                current = None
                break
            if not steps:
                out["note"] = (
                    "%s 没有可用路径（没有通过健康门槛的可选成员）" % origin
                )
                return out
            out["steps"] = steps
            out["path"] = path
            out["target"] = steps[-1]["target"]
            return out
        out["target"] = text
        return out

    def execute_actions_v2(
        self, rule, annotated, allowed_targets=None, emergency=False
    ):
        results = []
        name = rule.get("name") or rule.get("id") or "rule"
        for action in rule.get("actions") or []:
            action_type = action.get("type") or "switch_group"
            if action_type == "switch_group":
                group = action.get("group")
                if allowed_targets is not None and group not in allowed_targets:
                    results.append(
                        {
                            "type": "switch_group",
                            "group": group,
                            "ok": False,
                            "reason": "priority_limit",
                            "status": "priority_limit",
                            "target": None,
                        }
                    )
                    continue
                detail = self.resolve_action_target_detail(group, action.get("to"))
                target = detail.get("target")
                steps = detail.get("steps") or []
                ok = False
                if action.get("to") == "best_path":
                    overall_status = "no_target"
                    if steps:
                        ok = True
                        step_results = []
                        statuses = []
                        for step in steps:
                            step_group = step.get("group")
                            step_target = step.get("target")
                            current = (self.proxies.get(step_group) or {}).get("now")
                            if step_target == current:
                                step_ok = True
                                status = "same"
                            else:
                                status_box = {}
                                step_ok = self.apply_switch(
                                    step_group,
                                    step_target,
                                    "rule:%s" % name,
                                    {
                                        "rule": name,
                                        "priority": self.rule_priority(rule),
                                        "condition": annotated,
                                        "emergency": emergency,
                                        "path": detail.get("path"),
                                    },
                                    ignore_freeze=emergency,
                                    emergency=emergency,
                                    status_out=status_box,
                                )
                                status = status_box.get("result") or (
                                    "switched" if step_ok else "blocked"
                                )
                            statuses.append(status)
                            step_results.append(
                                {
                                    "group": step_group,
                                    "target": step_target,
                                    "ok": bool(step_ok),
                                    "status": status,
                                }
                            )
                            if not step_ok:
                                ok = False
                                break
                        if not ok:
                            overall_status = statuses[-1] if statuses else "blocked"
                        elif "switched" in statuses:
                            overall_status = "switched"
                        elif statuses and all(item == "same" for item in statuses):
                            overall_status = "same"
                        elif statuses:
                            overall_status = statuses[-1]
                        else:
                            overall_status = "no_target"
                        detail["step_results"] = step_results
                    results.append(
                        {
                            "type": "switch_group",
                            "group": group,
                            "target": target,
                            "steps": steps,
                            "path": detail.get("path"),
                            "step_results": detail.get("step_results") or [],
                            "ok": bool(ok),
                            "status": overall_status,
                            "note": detail.get("note") or "",
                        }
                    )
                else:
                    status = "no_target"
                    if target:
                        status_box = {}
                        switch_detail = {
                            "rule": name,
                            "priority": self.rule_priority(rule),
                            "condition": annotated,
                            "emergency": emergency,
                        }
                        for key in (
                            "score",
                            "base_score",
                            "load_penalty",
                            "load_connections",
                            "leaf",
                            "egress_ip",
                            "same_egress_preferred",
                        ):
                            if detail.get(key) is not None:
                                switch_detail[key] = detail.get(key)
                        ok = self.apply_switch(
                            group,
                            target,
                            "rule:%s" % name,
                            switch_detail,
                            ignore_freeze=emergency,
                            emergency=emergency,
                            status_out=status_box,
                        )
                        status = status_box.get("result") or (
                            "switched" if ok else "blocked"
                        )
                    results.append(
                        {
                            "type": "switch_group",
                            "group": group,
                            "target": target,
                            "ok": bool(ok),
                            "status": status,
                            "note": detail.get("note") or "",
                            "load_penalty": detail.get("load_penalty"),
                            "load_connections": detail.get("load_connections"),
                        }
                    )
            elif action_type == "notify":
                message = action.get("message") or "规则命中：%s" % name
                sent = self.notifier.send("rule", message)
                results.append(
                    {"type": "notify", "ok": sent, "status": "sent" if sent else "failed"}
                )
            elif action_type == "pause":
                self.paused = True
                results.append({"type": "pause", "ok": True, "status": "paused_action"})
            elif action_type == "resume":
                self.paused = False
                results.append({"type": "resume", "ok": True, "status": "resumed"})
            elif action_type == "alert":
                results.append({"type": "alert", "ok": True, "status": "alert"})
        state = self.db.get_rule_state(rule.get("id") or name)
        state["last_fire"] = int(time.time())
        state["true_since"] = None
        self.db.save_rule_state(state)
        return results

    def _rule_result_summary(self, results):
        status_labels = {
            "switched": "已切换",
            "dry_run": "干跑记录",
            "recommend": "仅推荐",
            "same": "已在目标节点/组",
            "frozen": "冻结中",
            "cooldown": "防抖冷却中",
            "rate_limit": "超过每小时切换上限",
            "emergency_cooldown": "紧急切换冷却中",
            "emergency_rate_limit": "超过紧急切换每小时上限",
            "paused": "调度暂停",
            "not_selector": "目标不是 Selector 组",
            "error": "切换失败",
            "no_target": "解析不到目标",
            "priority_limit": "受每轮目标组上限限制",
            "sent": "通知已发送",
            "failed": "通知发送失败",
            "paused_action": "暂停调度",
            "resumed": "恢复调度",
            "alert": "告警",
            "blocked": "未执行",
        }
        parts = []
        for item in results or []:
            kind = item.get("type")
            if kind == "switch_group":
                status = item.get("status") or ("switched" if item.get("ok") else "blocked")
                label = status_labels.get(status, status)
                group = item.get("group") or "-"
                target = item.get("target") or "无目标"
                parts.append("%s → %s（%s）" % (group, target, label))
            elif kind == "notify":
                parts.append("发送通知（%s）" % status_labels.get(item.get("status") or ("sent" if item.get("ok") else "failed"), "已处理"))
            elif kind == "pause":
                parts.append("暂停调度")
            elif kind == "resume":
                parts.append("恢复调度")
            elif kind == "alert":
                parts.append("告警")
            else:
                parts.append(str(kind or "动作"))
        return "；".join(parts) if parts else "无动作"

    def _log_rule_hit(self, rule, check, results, targets, global_rule, priority):
        name = rule.get("name") or rule.get("id") or "rule"
        switch_results = [
            item for item in (results or []) if item.get("type") == "switch_group"
        ]
        auto_logged = any(
            item.get("status") in ("switched", "dry_run", "recommend")
            for item in switch_results
        )
        if auto_logged:
            return False
        primary = switch_results[0] if switch_results else {}
        group_name = primary.get("group") or (targets[0] if targets else "-")
        current = (self.proxies.get(group_name) or {}).get("now") or ""
        target = primary.get("target") or ""
        outcome = primary.get("status")
        if not outcome:
            types = [item.get("type") for item in (results or [])]
            if "pause" in types:
                outcome = "paused_action"
            elif "alert" in types:
                outcome = "alert"
            elif "notify" in types:
                outcome = "sent"
            elif "resume" in types:
                outcome = "resumed"
            else:
                outcome = "no_action"
        dedupe_key = (
            rule.get("id") or name,
            group_name,
            outcome,
            target,
        )
        now = int(time.time())
        try:
            minutes = float(
                (self.cfg.data.get("ui") or {}).get("log_dedupe_minutes", 5)
            )
        except (TypeError, ValueError):
            minutes = 5.0
        minutes = max(0.0, minutes)
        last = self.rule_log_seen.get(dedupe_key)
        if minutes > 0 and last and now - last < minutes * 60:
            return False
        self.rule_log_seen[dedupe_key] = now
        summary = self._rule_result_summary(results)
        detail = {
            "rule": name,
            "priority": priority,
            "condition": check["annotated"],
            "results": results,
            "outcome": outcome,
            "executed": False,
            "summary": summary,
        }
        self.db.add_decision(
            "rule",
            group_name,
            current,
            target,
            ("rule_global:%s" if global_rule else "rule:%s") % name,
            detail,
        )
        return True

    def rule_priority(self, rule):
        try:
            value = int(rule.get("priority") or 5)
        except (TypeError, ValueError):
            value = 5
        return min(9, max(1, value))

    def evaluate_rules_v2(self):
        if self.paused:
            return None
        rules = [
            r
            for r in (self.cfg.data.get("rules") or [])
            if r.get("enabled", True) and r.get("actions")
        ]
        indexed = list(enumerate(rules))
        indexed.sort(
            key=lambda pair: (
                0 if pair[1].get("emergency") else 1,
                self.rule_priority(pair[1]),
                pair[0],
            )
        )
        rules = [item for _index, item in indexed]
        mode = self.cfg.data.get("rule_priority_mode", "per_target")
        max_targets = int(self.cfg.data.get("max_targets_per_round") or 2)
        handled = set()
        count = 0
        hit = None
        for rule in rules:
            check = self.check_rule_v2(rule)
            if not check["ready"]:
                continue
            targets = self.rule_targets(rule)
            name = rule.get("name") or rule.get("id") or "rule"
            priority = self.rule_priority(rule)
            global_rule = rule.get("rule_type") == "global"
            if mode == "global":
                results = self.execute_actions_v2(
                    rule, check["annotated"], None, bool(rule.get("emergency"))
                )
                self._log_rule_hit(
                    rule, check, results, targets, True, priority
                )
                return name
            allowed = [t for t in targets if t not in handled]
            if targets and not allowed:
                continue
            if targets and not rule.get("emergency"):
                capacity = max_targets - count
                if capacity <= 0:
                    continue
                allowed = allowed[:capacity]
            results = self.execute_actions_v2(
                rule,
                check["annotated"],
                allowed if targets else None,
                bool(rule.get("emergency")),
            )
            if targets:
                handled.update(allowed)
                count += len(allowed)
            hit = name
            self._log_rule_hit(
                rule, check, results, targets, global_rule, priority
            )
            if targets and count >= max_targets and not rule.get("emergency"):
                # keep evaluating alert/pause rules but stop switching
                continue
        return hit

    def preview_rule_v2(self, rule):
        errors, warnings = self.validate_rule_v2(rule)
        check = self.check_rule_v2(rule, update_state=False)
        actions = []
        action_ready = True
        for action in rule.get("actions") or []:
            item = {"type": action.get("type"), "group": action.get("group")}
            if action.get("type") == "switch_group":
                detail = self.resolve_action_target_detail(
                    action.get("group"), action.get("to")
                )
                item["target"] = detail.get("target")
                item["note"] = detail.get("note") or ""
                if detail.get("steps"):
                    item["steps"] = detail.get("steps")
                    item["path"] = detail.get("path") or []
                if not detail.get("target"):
                    action_ready = False
            actions.append(item)
        condition_ready = bool(check["ready"])
        ready = condition_ready and action_ready
        reason = check["reason"]
        if condition_ready and not action_ready:
            reason = "no_target"
        targets = self.rule_targets(rule)
        blocked_by = []
        if condition_ready:
            for other in self.cfg.data.get("rules") or []:
                if other is rule:
                    continue
                if (other.get("id") or other.get("name")) == (
                    rule.get("id") or rule.get("name")
                ):
                    continue
                if not other.get("enabled", True):
                    continue
                if not set(targets) & set(self.rule_targets(other)):
                    continue
                other_check = self.check_rule_v2(other, update_state=False)
                if other_check["ready"]:
                    blocked_by.append(other.get("name") or other.get("id"))
        return {
            "name": rule.get("name") or rule.get("id"),
            "ready": ready,
            "condition_ready": condition_ready,
            "action_ready": action_ready,
            "reason": reason,
            "condition": check["annotated"],
            "targets": targets,
            "actions": actions,
            "blocked_by": blocked_by,
            "last_fire": check["state"].get("last_fire"),
            "errors": errors,
            "warnings": warnings,
        }

    # ---- read models ----------------------------------------------------
    def group_summary(self):
        if self.group_summary_cache is not None:
            return self.group_summary_cache
        groups = self.groups()
        out = []
        for name, group in groups.items():
            if name == "GLOBAL" or name.startswith("__"):
                continue
            resolved = self.resolve(name)
            state = self.db.get_group_state(name)
            members = sorted(set(self._leaf_names(name)))
            score_members = members
            if self._is_egress_group(name):
                score_members = sorted(self._egress_active_nodes(name))
            scores = []
            for node in score_members:
                score = self.node_score(node)["score"]
                if score is not None:
                    scores.append(score)
            up, down = self.traffic_bytes(members, "today", 1)
            profile = self.group_profile(name)
            pool_active = self.pool_active(name)
            pool_members = self.candidates(name) if pool_active else []
            current = group.get("now")
            direct_groups = self.direct_groups_of(name)
            out.append(
                {
                    "name": name,
                    "type": group.get("type"),
                    "now": current,
                    "score": resolved["score"] if resolved else None,
                    "target": resolved["target"] if resolved else None,
                    "path": resolved["path"] if resolved else [],
                    "qualified_count": resolved["qualified_count"] if resolved else 0,
                    "node_count": len(members),
                    "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
                    "min_score": min(scores) if scores else None,
                    "connections": self.group_connection_count(name),
                    "traffic_today_gb": round((up + down) / (1024.0 ** 3), 3),
                    "members": members,
                    "direct_groups": direct_groups,
                    "candidates": profile.get("candidates") or [],
                    "fallback_group": profile.get("fallback_group") or "",
                    "pool_active": pool_active,
                    "pool_members": pool_members,
                    "rule_controlled": self.rule_controlled(name),
                    "current_in_pool": (
                        (not pool_active) or current in pool_members
                    ),
                    "pool_unavailable": bool(
                        pool_active
                        and (not resolved or resolved.get("score") is None)
                    ),
                    "frozen_until": state.get("frozen_until"),
                    "last_manual_switch_at": state.get("last_manual_switch_at"),
                    "last_switch_at": state.get("last_switch_at"),
                }
            )
        self.group_summary_cache = out
        return out

    def node_summary(self, recent=0):
        node_map = self.all_node_map()
        url = self.cfg.data["sampling"]["test_url"]
        recent = max(0, min(50, int(recent or 0)))
        out = []
        for name in sorted(node_map):
            if not name or is_builtin(name) or name in self.groups():
                continue
            info = dict(self.node_score(name))
            info["provider"] = node_map.get(name, {}).get("provider", "")
            info["test_url"] = url
            if recent:
                rows = self.db.latest_samples(name, url, recent)
                rows = self._filter_rows_fp(rows, name)
                info["recent"] = [
                    {
                        "ts": int(r["ts"]),
                        "delay": sample_ok_delay(r),
                        "ok": 1 if sample_ok_delay(r) else 0,
                        "source": r.get("source") or "",
                    }
                    for r in rows
                ]
            out.append(info)
        return out

    def node_score_series(self, node, hours=6, bucket_sec=600):
        url = self.cfg.data["sampling"]["test_url"]
        now = int(time.time())
        since = now - int(hours) * 3600
        rows = self.db.samples_range(node, url, since, now)
        buckets = {}
        for row in rows:
            key = (int(row["ts"]) // bucket_sec) * bucket_sec
            buckets.setdefault(key, []).append(row)
        out = {"latency": [], "stability": [], "success": []}
        for key in sorted(buckets):
            bucket = buckets[key]
            delays = [r["delay"] for r in bucket if r["ok"] and r["delay"]]
            total = len(bucket)
            ok_count = len(delays)
            out["latency"].append([key * 1000, latency_score(delays)])
            out["stability"].append([key * 1000, stability_score(delays)])
            out["success"].append(
                [key * 1000, round(100.0 * ok_count / total, 1) if total else 0]
            )
        return out

    def egress_ip_history(self, group, ip, hours=6):
        if group not in self._egress_groups():
            raise ValueError("不是出口 IP 单元策略组")
        hours = max(1, min(24, int(hours or 6)))
        ip = str(ip or "").strip()
        if not ip:
            raise ValueError("需要指定 ip")
        nodes = sorted(
            n
            for n in self._leaf_names(group)
            if not is_builtin(n) and self._proxy_ip_of(n) == ip
        )
        cfg = self.cfg.data["scoring"]
        url = self.cfg.data["sampling"]["test_url"]
        bucket = 60 if hours <= 1 else (300 if hours <= 6 else 900)
        now = int(time.time())
        since = now - hours * 3600
        out = []
        for node in nodes:
            history = {
                "total": [],
                "base_score": [],
                "latency": [],
                "stability": [],
                "success": [],
                "delay_ms": [],
            }
            snapshots = self.db.node_snapshot_history([node], since)
            for row in snapshots:
                ts_ms = int(row["ts"]) * 1000
                for src, dst in (
                    ("score", "total"),
                    ("base_score", "base_score"),
                    ("latency", "latency"),
                    ("stability", "stability"),
                    ("success", "success"),
                ):
                    value = row.get(src)
                    if value is not None:
                        history[dst].append([ts_ms, value])
            if not snapshots:
                fallback = self.node_score_series(node, hours, bucket)
                for key in ("latency", "stability", "success"):
                    history[key] = fallback.get(key) or []
            rows = self.db.samples_range(node, url, since, now)
            rows = self._filter_rows_fp(rows, node)
            delay_buckets = {}
            for row in rows:
                key = (int(row["ts"]) // bucket) * bucket
                delay = sample_ok_delay(row)
                if delay:
                    delay_buckets.setdefault(key, []).append(delay)
            for key in sorted(delay_buckets):
                vals = sorted(delay_buckets[key])
                history["delay_ms"].append(
                    [key * 1000, int(vals[len(vals) // 2])]
                )
            green_max, yellow_max = self._color_thresholds(cfg, group)
            ok_delays = [
                int(delay)
                for delay in (sample_ok_delay(row) for row in rows)
                if delay
            ]
            recent_samples = []
            for row in rows[-20:]:
                delay = int(sample_ok_delay(row) or 0)
                if delay and delay <= green_max:
                    color = "green"
                elif delay and delay <= yellow_max:
                    color = "yellow"
                else:
                    color = "red"
                recent_samples.append(
                    {
                        "ts": int(row["ts"]),
                        "delay": delay,
                        "ok": 1 if delay else 0,
                        "color": color,
                        "source": row.get("source") or "",
                    }
                )
            if len(ok_delays) >= 2:
                jitter = round(
                    sum(
                        abs(ok_delays[i] - ok_delays[i - 1])
                        for i in range(1, len(ok_delays))
                    )
                    / (len(ok_delays) - 1),
                    1,
                )
            else:
                jitter = 0
            color_counts = {"green": 0, "yellow": 0, "red": 0}
            for row in rows:
                delay = int(sample_ok_delay(row) or 0)
                if delay and delay <= green_max:
                    color_counts["green"] += 1
                elif delay and delay <= yellow_max:
                    color_counts["yellow"] += 1
                else:
                    color_counts["red"] += 1

            def _series_avg(points):
                vals = [float(v) for _, v in points]
                return round(sum(vals) / len(vals), 1) if vals else None

            total_rows = len(rows)
            stats = {
                "sample_count": total_rows,
                "success_count": len(ok_delays),
                "success_pct": (
                    round(100.0 * len(ok_delays) / total_rows, 1)
                    if total_rows
                    else 0
                ),
                "min_ms": min(ok_delays) if ok_delays else None,
                "avg_ms": (
                    round(sum(ok_delays) / len(ok_delays), 1)
                    if ok_delays
                    else None
                ),
                "max_ms": max(ok_delays) if ok_delays else None,
                "jitter_ms": jitter,
                "avg_score": _series_avg(history["total"]),
                "avg_stability": _series_avg(history["stability"]),
                "green_count": color_counts["green"],
                "yellow_count": color_counts["yellow"],
                "red_count": color_counts["red"],
                "green_pct": (
                    round(100.0 * color_counts["green"] / total_rows, 1)
                    if total_rows
                    else 0
                ),
                "yellow_pct": (
                    round(100.0 * color_counts["yellow"] / total_rows, 1)
                    if total_rows
                    else 0
                ),
                "red_pct": (
                    round(100.0 * color_counts["red"] / total_rows, 1)
                    if total_rows
                    else 0
                ),
            }
            out.append(
                {
                    "node": node,
                    "history": history,
                    "snapshots": [],
                    "recent_samples": recent_samples,
                    "stats": stats,
                }
            )
        return {
            "ok": True,
            "group": group,
            "ip": ip,
            "hours": hours,
            "bucket_sec": bucket,
            "ts": now,
            "nodes": out,
        }

    def score_history(self, node, cfg, hours=6, bucket_sec=300):
        url = self.cfg.data["sampling"]["test_url"]
        now = int(time.time())
        since = now - int(hours) * 3600
        window_min = int(cfg.get("window_minutes") or 45)
        color_window = int((cfg.get("color") or {}).get("window_minutes") or 30)
        fetch_from = since - max(window_min * 60, color_window * 60, 3600)
        rows = self.db.samples_range(node, url, fetch_from, now)
        rows = self._filter_rows_fp(rows, node)
        thresholds = self._color_thresholds(cfg)
        buckets = {}
        for row in rows:
            key = (int(row["ts"]) // bucket_sec) * bucket_sec
            buckets.setdefault(key, []).append(row)
        mode = cfg.get("score_mode", "window")
        recent_n = max(1, int(cfg.get("recent_n") or 4))
        gate_n = max(
            1, int((cfg.get("health_gate") or {}).get("last_n") or 4)
        )
        out = {
            "total": [],
            "base_score": [],
            "latency": [],
            "stability": [],
            "success": [],
            "color_adj": [],
            "color_quality": [],
            "recent_pass": [],
            "delay_ms": [],
        }
        for key in sorted(buckets):
            bucket = buckets[key]
            end = min(key + bucket_sec, now)
            if end < since:
                continue
            upto = [row for row in rows if int(row["ts"]) <= end]
            if not upto:
                continue
            if mode == "recent":
                score_rows = upto[-recent_n:]
                gate_rows = upto[-gate_n:]
            else:
                start = end - window_min * 60
                score_rows = [
                    row for row in upto if int(row["ts"]) >= start
                ]
                gate_rows = score_rows[-gate_n:]
            color_start = end - color_window * 60
            color_rows = [
                row for row in upto if int(row["ts"]) >= color_start
            ]
            payload = self._score_payload(
                node,
                cfg,
                score_rows,
                gate_rows,
                end,
                color_rows=color_rows,
                thresholds=thresholds,
            )
            bucket_delays = sorted(
                delay
                for delay in (sample_ok_delay(r) for r in bucket)
                if delay
            )
            if bucket_delays:
                out["delay_ms"].append(
                    [key * 1000, int(bucket_delays[len(bucket_delays) // 2])]
                )
            if payload["score"] is None:
                continue
            out["total"].append([key * 1000, payload["score"]])
            out["base_score"].append([key * 1000, payload.get("base_score")])
            out["latency"].append([key * 1000, payload["latency"]])
            out["stability"].append([key * 1000, payload["stability"]])
            out["success"].append([key * 1000, payload["success"]])
            out["color_adj"].append([key * 1000, payload.get("color_adj")])
            out["color_quality"].append(
                [key * 1000, payload.get("color_quality")]
            )
            out["recent_pass"].append(
                [key * 1000, 1 if payload["recent_pass"] else 0]
            )
        return out

    def resolve_with_config(self, name, cfg, depth=0, cache=None, seen=None):
        cache = cache if cache is not None else {}
        seen = set(seen or set())
        if name in cache:
            return cache[name]
        if depth > 4 or name in seen:
            return None
        seen.add(name)
        group = self.proxies.get(name)
        if not group or not group.get("all"):
            info = self.compute_node_score(name, cfg)
            out = None
            if info["score"] is not None and info["eligible"]:
                penalty, active = self.node_load_penalty(name)
                out = {
                    "name": name,
                    "target": name,
                    "score": round(float(info["score"]) - penalty, 1),
                    "base_score": info["score"],
                    "load_penalty": penalty,
                    "load_connections": active,
                    "path": [name],
                    "kind": "leaf",
                }
            cache[name] = out
            return out
        groups = self.groups()
        candidates = []
        for member in self.candidates(name):
            if is_builtin(member):
                continue
            if member in groups:
                child = self.resolve_with_config(
                    member, cfg, depth + 1, cache, seen
                )
                if not child or child["score"] is None:
                    continue
                cand = {
                    "target": member,
                    "score": child["score"],
                    "path": [member] + child["path"],
                    "kind": "group",
                    "only_fallback": bool(child.get("only_fallback")),
                }
            else:
                info = self.compute_node_score(member, cfg, group=name)
                if (
                    info["score"] is None
                    or not info["eligible"]
                    or info["stale"]
                ):
                    continue
                penalty, active = self.node_load_penalty(member)
                cand = {
                    "target": member,
                    "score": round(float(info["score"]) - penalty, 1),
                    "base_score": info["score"],
                    "load_penalty": penalty,
                    "load_connections": active,
                    "path": [member],
                    "kind": "leaf",
                    "only_fallback": bool(info.get("only_fallback")),
                }
            candidates.append(cand)
        preferred = [
            cand for cand in candidates if not cand.get("only_fallback")
        ] or candidates
        best = None
        for cand in preferred:
            if best is None or cand["score"] > best["score"]:
                best = cand
        out = {
            "name": name,
            "target": best["target"] if best else None,
            "score": best["score"] if best else None,
            "base_score": best.get("base_score") if best else None,
            "load_penalty": best.get("load_penalty", 0) if best else 0,
            "load_connections": best.get("load_connections", 0) if best else 0,
            "path": best["path"] if best else [],
            "kind": best["kind"] if best else None,
            "only_fallback": bool(best and best.get("only_fallback")),
        }
        cache[name] = out
        return out

    def research(self, group_names, nodes, hours=6, override=None):
        cfg = deep_merge(self.cfg.data["scoring"], override or {})
        url = self.cfg.data["sampling"]["test_url"]
        now = int(time.time())
        node_map = self.all_node_map()
        groups = self.groups()
        selected = set()
        roles = {}
        group_infos = []
        for gname in group_names or []:
            group = groups.get(gname)
            if not group:
                continue
            current = group.get("now")
            current_leaf = current
            if current in groups:
                cur_res = self.resolve_with_config(current, cfg)
                current_leaf = (
                    cur_res["path"][-1] if cur_res and cur_res["path"] else None
                )
            rec = self.resolve_with_config(gname, cfg)
            rec_leaf = rec["path"][-1] if rec and rec["path"] else None
            state = self.db.get_group_state(gname)
            group_infos.append(
                {
                    "group": gname,
                    "current": current,
                    "current_leaf": current_leaf,
                    "recommended": rec["target"] if rec else None,
                    "recommended_leaf": rec_leaf,
                    "path": [gname] + (rec["path"] if rec else []),
                    "score": rec["score"] if rec else None,
                    "frozen_until": state.get("frozen_until"),
                }
            )
            if current_leaf:
                roles.setdefault(current_leaf, []).append("当前 · %s" % gname)
                selected.add(current_leaf)
            if rec_leaf:
                roles.setdefault(rec_leaf, []).append("推荐 · %s" % gname)
                selected.add(rec_leaf)
        for node in nodes or []:
            if (
                not node
                or node in groups
                or is_builtin(node)
                or node not in node_map
            ):
                continue
            roles.setdefault(node, []).append("自定义")
            selected.add(node)
        bucket = 60 if hours <= 1 else (300 if hours <= 6 else 900)
        since = now - int(hours) * 3600
        out_nodes = []
        for node in sorted(selected):
            info = self.compute_node_score(node, cfg)
            penalty, active = self.node_load_penalty(node)
            info["load_penalty"] = penalty
            info["load_connections"] = active
            info["effective_score"] = (
                round(float(info["score"]) - penalty, 1)
                if info.get("score") is not None
                else None
            )
            info["provider"] = node_map.get(node, {}).get("provider", "")
            info["roles"] = roles.get(node, [])
            info["recent"] = self.db.latest_samples(node, url, 10)
            info["history"] = self.score_history(
                node, cfg, hours, bucket
            )
            snapshots = self.db.node_snapshot_history([node], since)
            info["snapshots"] = [
                {
                    "ts": row["ts"],
                    "score": row["score"],
                    "recent_pass": row["recent_pass"],
                }
                for row in snapshots
            ]
            out_nodes.append(info)
        return {
            "formula": cfg,
            "groups": group_infos,
            "nodes": out_nodes,
            "hours": hours,
            "bucket_sec": bucket,
        }

    def recommendations(self):
        url = self.cfg.data["sampling"]["test_url"]
        node_map = self.all_node_map()
        groups = self.groups()
        scoring = self.cfg.data["scoring"]
        out = []
        for name, group in groups.items():
            if name == "GLOBAL":
                continue
            resolved = self.resolve(name)
            path = []
            best_leaf = None
            if resolved:
                path = [name] + list(resolved.get("path") or [])
                leaf = path[-1] if path else None
                if leaf and leaf not in groups and leaf in node_map:
                    info = dict(self.node_score(leaf))
                    penalty, active = self.node_load_penalty(leaf)
                    info["load_penalty"] = penalty
                    info["load_connections"] = active
                    info["effective_score"] = (
                        round(float(info["score"]) - penalty, 1)
                        if info.get("score") is not None
                        else None
                    )
                    info["provider"] = node_map.get(leaf, {}).get("provider", "")
                    info["connections"] = self.connections_cache.get(leaf, 0)
                    info["recent"] = self.db.latest_samples(leaf, url, 10)
                    info["score_series"] = self.node_score_series(leaf)
                    best_leaf = info
            current = group.get("now")
            current_info = None
            if current:
                if current in groups:
                    cres = self.resolve(current)
                    current_info = {
                        "name": current,
                        "target": cres["target"] if cres else None,
                        "score": cres["score"] if cres else None,
                    }
                else:
                    ci = dict(self.node_score(current))
                    ci["provider"] = node_map.get(current, {}).get("provider", "")
                    current_info = ci
            state = self.db.get_group_state(name)
            leaf_set = {
                n for n in self._leaf_names(name) if n and not is_builtin(n)
            }
            healthy_count = sum(
                1 for n in leaf_set if self.node_score(n).get("recent_pass")
            )
            profile = self.group_profile(name)
            pool_active = self.pool_active(name)
            pool_members = self.candidates(name) if pool_active else []
            out.append(
                {
                    "group": name,
                    "type": group.get("type"),
                    "enabled": self.group_enabled(name),
                    "manageable": group.get("type") == "Selector",
                    "current": current,
                    "current_info": current_info,
                    "recommended": resolved.get("target") if resolved else None,
                    "path": path,
                    "score": resolved.get("score") if resolved else None,
                    "qualified_count": resolved.get("qualified_count") if resolved else 0,
                    "qualified_score": scoring.get("qualified_score"),
                    "weights": scoring.get("weights"),
                    "best_leaf": best_leaf,
                    "healthy_count": healthy_count,
                    "node_count": len(leaf_set),
                    "gate_enabled": bool(
                        (scoring.get("health_gate") or {}).get("enabled")
                    ),
                    "gate_last_n": (scoring.get("health_gate") or {}).get("last_n"),
                    "candidates": profile.get("candidates") or [],
                    "fallback_group": profile.get("fallback_group") or "",
                    "pool_active": pool_active,
                    "pool_members": pool_members,
                    "rule_controlled": self.rule_controlled(name),
                    "current_in_pool": (
                        (not pool_active) or current in pool_members
                    ),
                    "pool_unavailable": bool(
                        pool_active
                        and (not resolved or resolved.get("score") is None)
                    ),
                    "frozen_until": state.get("frozen_until"),
                    "last_switch_at": state.get("last_switch_at"),
                }
            )
        return out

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
            except OSError:
                pass
        return round(total / (1024.0 * 1024.0), 2)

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
        except (OSError, AttributeError):
            pass
        return {
            "ts": int(time.time()),
            "agent_version": "0.2.0",
            "config_version": cfg.get("config_version", 1),
            "started_at": self.started_at,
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
        except Exception:
            pass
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
        except Exception:
            pass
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
        except OSError:
            pass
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
        except (OSError, ValueError, IndexError, AttributeError):
            pass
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
        except (OSError, ValueError):
            pass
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
        return info

    # ---- passive traffic observation ------------------------------------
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
            cf = parse_cf_node(node) or {}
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
            cf = parse_cf_node(row.get("node") or "")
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
        return {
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

    def status(self):
        cfg = self.cfg.data
        now_ts = int(time.time())
        dry_until = cfg["dry_run"].get("until")
        return {
            "mode": cfg["mode"],
            "paused": self.paused,
            "rule_priority_mode": cfg.get("rule_priority_mode"),
            "max_targets_per_round": cfg.get("max_targets_per_round"),
            "sets": len(cfg.get("sets") or []),
            "mihomo_ok": self.mihomo_ok,
            "version": self.version,
            "last_tick": self.last_tick,
            "last_error": self.last_error,
            "resource_paused": self.resource_paused,
            "resource": self.resource_info,
            "dry_run": {
                "active": bool(dry_until and now_ts < int(dry_until)),
                "until": dry_until,
            },
            "freeze": cfg["freeze"],
            "sampling": cfg["sampling"],
            "scoring": cfg["scoring"],
            "last_rule_hit": self.last_rule_hit,
            "active_probe": {
                "enabled": bool(
                    (cfg["sampling"].get("active") or {}).get("enabled")
                ),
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
            "counts": {
                "groups": len(self.groups()),
                "providers": len(self.providers),
                "nodes": len(self.all_node_map()) if self.proxies else 0,
                "rules": len(cfg.get("rules") or []),
            },
            "passive_traffic": self.passive.stats(),
            "telegram": {
                "enabled": bool(cfg["telegram"].get("enabled")),
                "events": cfg["telegram"].get("events", {}),
            },
        }
