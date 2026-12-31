import calendar
import datetime
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .config import Config, deep_merge
from .db import DB
from .mihomo import (
    Mihomo,
    build_fingerprint_map,
    build_uid_map,
    collect_samples,
)
from .notify import Notifier
from .nodestats import NodeStats
from .passive import PassiveCollector
from .engine_common import (
    BUILTIN_POLICIES,
    KERNEL_TOTAL_KEY,
    clamp,
    is_builtin,
    latency_score,
    normalize_sample_rows,
    sample_ok_delay,
    stability_score,
)
from .engine_admin import AdminMixin
from .engine_cf import CfMixin
from .engine_egress import EgressMixin
from .engine_passive import PassiveMixin
from .engine_rules import RulesMixin
from .engine_scoring import ScoringMixin

__all__ = [
    "BUILTIN_POLICIES",
    "KERNEL_TOTAL_KEY",
    "Engine",
    "clamp",
    "is_builtin",
    "latency_score",
    "normalize_sample_rows",
    "sample_ok_delay",
    "stability_score",
]


class Engine(
    CfMixin,
    EgressMixin,
    PassiveMixin,
    AdminMixin,
    RulesMixin,
    ScoringMixin,
):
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
        # 统一身份：uid 由 agent.identity 计算，样本写入时自动补齐。
        self.uid_map = {}
        self.db.uid_resolver = self._uid_of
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
        # 规则轮内的指标记忆：一轮里 122 次求值只有 41 个不同 (metric, scope)，
        # 其余都是重复计算。只在 evaluate_rules_v2 执行期间存在。
        self._metric_memo = None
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
        # 本轮各阶段耗时（毫秒）：tick 慢的时候要能直接看出是谁慢。
        self.tick_phases = {}
        # 维护（prune + 长期统计压缩）以前在 tick 里同步跑，300MB 库上会把
        # 单轮拖到几十秒；现在只在后台线程执行，tick 只负责触发。
        self._maint_lock = threading.Lock()
        self._maint_thread = None
        self.maint_state = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
        }
        # 出口代表探测是纯网络动作（mihomo group_delay 一次 50 个代表 + 同 IP
        # 兄弟节点逐个测），最坏能到 20 秒；间隔 420 秒，不该占着 tick。
        self._egress_probe_lock = threading.Lock()
        # 当前节点热探测同样是网络动作（每 60 秒探一次各选择组当前节点，
        # 失败还要补测整组），稳态占 tick 2.5-6.5 秒。
        self._hot_probe_lock = threading.Lock()
        self._hot_probe_thread = None
        self.hot_probe_run = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
            "tested": 0,
        }
        # 主动补测（逐个候选 delay）与节点快照（遍历全部节点各算一次分）
        # 同样会占住 tick，间隔分别由配置控制，改走后台单飞线程。
        self._active_probe_lock = threading.Lock()
        self._active_probe_thread = None
        self.active_probe_run = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
            "tested": 0,
        }
        self._snapshots_lock = threading.Lock()
        self._snapshots_thread = None
        self.snapshots_run = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
        }
        # provider 全量同步（解析配置 + 生成 771 个节点的样本 + 统计核对）在
        # 启动首轮要 26 秒，也挪到后台。
        # 分组指标/选择记录（每 300 s 一次，遍历所有组 resolve + set_metrics）
        # 也挪到后台，tick 内只剩一次“是否到期”的判断。
        self._group_metrics_lock = threading.Lock()
        self._group_metrics_thread = None
        self.group_metrics_run = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
            "rows": 0,
        }
        self._provider_sync_lock = threading.Lock()
        self._provider_sync_thread = None
        self.provider_sync_run = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
            "nodes": 0,
        }
        self._egress_probe_thread = None
        self.egress_probe_run = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
            "tested": 0,
        }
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
        # Top-K 备选轮询状态：group -> {"cur_ip","items":[{"ip","node","score"}],"ts"}
        self.rep_topk = {}
        self.rep_topk_full = {}
        self.rep_topk_full_history = {}
        # 站点可达性体检（proxyip fallback）状态与结果
        self.site_ok = {}
        self.site_ok_loaded = False
        self.site_check_state = {
            "running": False,
            "last_ts": 0,
            "last_ms": 0,
            "ok": None,
            "error": "",
            "tested": 0,
            "trigger": "",
        }
        self._site_check_lock = threading.Lock()
        self._site_check_thread = None
        self._site_check_last = 0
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
        self.passive_cache = None
        # 慢接口的短 TTL 缓存：重查询不要一直占着 engine.lock 把页面堵住。
        self._rec_cache = None
        self._egress_view_cache = None
        # 子系统错误：以前是 `except Exception: pass`，出错后页面只是空白。
        # key -> {count, message, ts}，在 /api/health/overview 里暴露。
        self.subsystem_errors = {}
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
        try:
            self._roll_recover()
        except Exception as exc:
            self._record_subsystem_error("db_roll_recover", exc)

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
            self.wait_for_maintenance(10.0)
        except Exception:
            pass
        try:
            self.wait_for_egress_probe(10.0)
        except Exception:
            pass
        try:
            self.wait_for_hot_probe(10.0)
        except Exception:
            pass
        try:
            self.wait_for_active_probe(10.0)
        except Exception:
            pass
        try:
            self.wait_for_snapshots(10.0)
        except Exception:
            pass
        try:
            self.wait_for_provider_sync(10.0)
        except Exception:
            pass
        try:
            self.wait_for_group_metrics(10.0)
        except Exception:
            pass
        try:
            if self.passive:
                self.passive.stop()
        except Exception:
            pass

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
        except Exception as exc:
            self._record_subsystem_error("_flush_connection_minute", exc)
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

    def _resource_state(self):
        info = {}
        ok = True
        try:
            load = os.getloadavg()[0]
            info["loadavg"] = round(load, 2)
            if load > float(self.cfg.data["resource"]["max_loadavg"]):
                ok = False
        except Exception as exc:
            self._record_subsystem_error("_resource_state", exc)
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
        except Exception as exc:
            self._record_subsystem_error("_resource_state", exc)
        return ok, info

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
            self.subsystem_errors.pop("node_stats", None)
        except Exception as exc:
            self._record_subsystem_error("node_stats", exc)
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
            # 评分变了，同一轮里记住的指标值也就作废了。
            if self._metric_memo is not None:
                self._metric_memo.clear()

    def _spawn_hot_probe(self):
        """Start the current-node hot probe off the scheduler thread."""
        if not self._hot_probe_lock.acquire(False):
            return False
        self.hot_probe_run["running"] = True
        thread = threading.Thread(
            target=self._hot_probe_worker,
            name="hot_probe",
            daemon=True,
        )
        self._hot_probe_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.hot_probe_run["running"] = False
            self._hot_probe_lock.release()
            self._record_subsystem_error("hot_probe_start", exc)
            return False
        return True

    def _hot_probe_worker(self):
        started = time.time()
        ok = True
        error = ""
        tested = 0
        try:
            result = self.hot_probe() or {}
            tested = int(result.get("tested") or 0)
        except Exception as exc:
            ok = False
            error = str(exc)
            self.last_error = "hot_probe: %s" % exc
            self._record_subsystem_error("hot_probe", exc)
        finally:
            self.hot_probe_run.update(
                {
                    "running": False,
                    "last_ts": int(time.time()),
                    "last_ms": int((time.time() - started) * 1000),
                    "ok": ok,
                    "error": error,
                    "tested": tested,
                }
            )
            try:
                self._hot_probe_lock.release()
            except Exception:
                pass

    def wait_for_hot_probe(self, timeout=30.0):
        thread = self._hot_probe_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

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
            except Exception as exc:
                self._record_subsystem_error("hot_probe", exc)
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
                except Exception as exc:
                    self._record_subsystem_error("hot_probe", exc)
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

    def _spawn_active_probe(self, force=False):
        if not self._active_probe_lock.acquire(False):
            return False
        self.active_probe_run["running"] = True
        thread = threading.Thread(
            target=self._active_probe_worker,
            args=(bool(force),),
            name="active_probe",
            daemon=True,
        )
        self._active_probe_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.active_probe_run["running"] = False
            self._active_probe_lock.release()
            self._record_subsystem_error("active_probe_start", exc)
            return False
        return True

    def _active_probe_worker(self, force):
        started = time.time()
        ok = True
        error = ""
        tested = 0
        try:
            result = self.active_probe(force=force) or {}
            tested = int(result.get("count") or 0)
        except Exception as exc:
            ok = False
            error = str(exc)
            self.last_error = "active_probe: %s" % exc
            self._record_subsystem_error("active_probe", exc)
        finally:
            self.active_probe_run.update(
                {
                    "running": False,
                    "last_ts": int(time.time()),
                    "last_ms": int((time.time() - started) * 1000),
                    "ok": ok,
                    "error": error,
                    "tested": tested,
                }
            )
            try:
                self._active_probe_lock.release()
            except Exception:
                pass

    def wait_for_active_probe(self, timeout=30.0):
        thread = self._active_probe_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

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

    def tick(self):
        now = int(time.time())
        started = time.time()
        ok_tick = True
        self.tick_phases = {}
        phase_clock = [started]

        def mark(name):
            current = time.time()
            self.tick_phases[name] = int((current - phase_clock[0]) * 1000)
            phase_clock[0] = current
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
            mark("refresh")
            self.refresh_connections()
            mark("connections")
            if not self.resource_paused and not self.paused:
                force = False
                if self.need_probe:
                    self.need_probe = False
                    force = True
                self._spawn_active_probe(force)
            mark("active_probe")
            if (
                self.cfg.data["mode"] != "off"
                and not self.resource_paused
                and not self.paused
            ):
                self._spawn_hot_probe()
                mark("hot_probe")
                self._spawn_egress_probe()
                self._maybe_spawn_site_check(now)
                mark("egress_probe")
                self.evaluate_all()
                mark("evaluate")
                if self.cfg.data.get("rule_engine", "v2") == "v2":
                    hit = self.evaluate_rules_v2()
                    legacy = self.evaluate_rules()
                    self.last_rule_hit = hit or legacy
                else:
                    self.last_rule_hit = self.evaluate_rules()
                mark("rules")
            self._maybe_spawn_group_metrics(now)
            self._spawn_snapshots(now)
            mark("snapshots")
            self.last_tick = now
            self.last_error = ""
        except Exception as exc:
            ok_tick = False
            self.last_error = str(exc)
            self.notifier.send("error", "调度器异常: %s" % exc)
        finally:
            rows = [
                (now, "tick_ms", int((time.time() - started) * 1000)),
                (now, "tick_ok", 1 if ok_tick else 0),
            ]
            for name, ms in (self.tick_phases or {}).items():
                rows.append((now, "tick_phase:" + name, int(ms)))
            self.db.add_metrics(rows)
        if now - self.last_prune > 300:
            self._spawn_maintenance(now)

    def maintenance_due(self, now=None):
        now = int(now or time.time())
        return now - int(self.last_prune or 0) > 300

    def _spawn_maintenance(self, now):
        """Start prune + node_stats compaction off the scheduler thread."""
        if not self._maint_lock.acquire(False):
            return False
        self.last_prune = now
        self.maint_state["running"] = True
        thread = threading.Thread(
            target=self._maintenance_worker,
            args=(now,),
            name="maintenance",
            daemon=True,
        )
        self._maint_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.maint_state["running"] = False
            self._maint_lock.release()
            self._record_subsystem_error("maintenance_start", exc)
            return False
        return True

    def _maintenance_worker(self, now):
        started = time.time()
        ok = True
        error = ""
        try:
            self.maintenance_once(now)
        except Exception as exc:
            ok = False
            error = str(exc)
        finally:
            self.maint_state.update(
                {
                    "running": False,
                    "last_ts": int(time.time()),
                    "last_ms": int((time.time() - started) * 1000),
                    "ok": ok,
                    "error": error,
                }
            )
            try:
                self._maint_lock.release()
            except Exception:
                pass

    def maintenance_once(self, now=None):
        """Run retention pruning and long-term stats compaction once."""
        now = int(now or time.time())
        dbc = self.cfg.data["database"]
        try:
            self._rolling_step(now)
            self.subsystem_errors.pop("db_roll", None)
        except Exception as exc:
            self._record_subsystem_error("db_roll", exc)
        try:
            self.db.prune(
                samples_days=dbc["samples_days"],
                decisions_days=dbc["decisions_days"],
                max_mb=dbc["max_mb"],
                snapshots_days=dbc.get("snapshots_days", 3),
                cf_days=dbc.get("cf_days", 30),
                connection_days=dbc.get("connection_days", 3),
                passive_days=dbc.get("passive_days", 14),
                site_days=dbc.get("site_days", 7),
            )
            self.subsystem_errors.pop("db_prune", None)
        except Exception as exc:
            self._record_subsystem_error("db_prune", exc)
        try:
            self.node_stats.maintain(now)
            self.subsystem_errors.pop("node_stats_maintain", None)
        except Exception as exc:
            self._record_subsystem_error("node_stats_maintain", exc)
        return dict(self.maint_state)

    def wait_for_maintenance(self, timeout=30.0):
        thread = self._maint_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

    # ---- rolling database (双库滚动) -----------------------------------
    def _roll_cfg(self):
        d = self.cfg.data.get("database") or {}

        def _f(key, default):
            try:
                return float(d.get(key, default))
            except (TypeError, ValueError):
                return float(default)

        return {
            "enabled": bool(d.get("roll_enabled", True)),
            "start_pct": min(95.0, max(5.0, _f("roll_start_pct", 60))),
            "switch_pct": min(99.0, max(10.0, _f("roll_switch_pct", 88))),
            "warm_hours": max(0.5, _f("roll_warm_hours", 2)),
            "cleanup_sec": max(0.0, _f("roll_cleanup_sec", 600)),
        }

    def _roll_record(self, action, detail=None):
        rec = {"ts": int(time.time()), "action": action}
        rec.update(detail or {})
        try:
            self.db.add_decision("db_roll", "-", "", "", "db_roll_%s" % action, rec)
        except Exception:
            pass
        try:
            raw = self.db.get_meta("db_roll_history")
            hist = json.loads(raw) if raw else []
            if not isinstance(hist, list):
                hist = []
            hist.append(rec)
            self.db.set_meta(
                "db_roll_history", json.dumps(hist[-50:], ensure_ascii=False)
            )
        except Exception:
            pass

    def roll_status(self):
        """滚动库当前状态（给 /api/status 和 /api/db/stats 展示）。"""
        try:
            st = self.db.roll_load_state()
        except Exception:
            st = {"state": "idle"}
        st = dict(st) if isinstance(st, dict) else {"state": "idle"}
        size = 0
        cap = 0
        try:
            size = self.db.total_size_bytes()
            cap = float(
                (self.cfg.data.get("database") or {}).get("max_mb") or 0
            ) * 1048576.0
        except Exception:
            pass
        st["size_mb"] = round(size / 1048576.0, 2) if size else 0
        st["cap_mb"] = round(cap / 1048576.0, 2) if cap else 0
        st["pct"] = round(size * 100.0 / cap, 1) if cap else 0
        try:
            conn = self.db.conn
            st["mirror"] = conn.mirror_stats() if hasattr(conn, "mirror_stats") else {}
        except Exception:
            st["mirror"] = {}
        return st

    def _roll_recover(self):
        """启动时：清理未完成的 next；按 sidecar 恢复改名中断或待删旧库。"""
        st = self.db.roll_load_state()
        state = st.get("state") or "idle"
        nxt = self.db.path + ".next"
        if state == "mirroring":
            for suf in ("", "-wal", "-shm"):
                try:
                    os.remove(nxt + suf)
                except OSError:
                    pass
            self.db.roll_save_state({"state": "idle"})
        elif state == "switching":
            active = self.db.path
            prev = st.get("prev") or ""
            if not os.path.exists(active):
                if os.path.exists(nxt):
                    try:
                        os.replace(nxt, active)
                    except OSError:
                        pass
                elif prev and os.path.exists(prev):
                    try:
                        os.replace(prev, active)
                    except OSError:
                        pass
            for suf in ("-wal", "-shm"):
                try:
                    os.remove(nxt + suf)
                except OSError:
                    pass
            if prev and os.path.exists(prev):
                self.db.roll_save_state(
                    {
                        "state": "switched",
                        "prev": prev,
                        "switched_at": int(time.time()),
                    }
                )
            else:
                self.db.roll_save_state({"state": "idle"})
        elif state == "switched":
            prev = st.get("prev") or ""
            if not prev or not os.path.exists(prev):
                self.db.roll_save_state({"state": "idle"})
        else:
            if os.path.exists(nxt):
                for suf in ("", "-wal", "-shm"):
                    try:
                        os.remove(nxt + suf)
                    except OSError:
                        pass

    def _rolling_step(self, now):
        cfg = self._roll_cfg()
        st = self.db.roll_load_state()
        state = st.get("state") or "idle"
        cap_mb = float((self.cfg.data.get("database") or {}).get("max_mb") or 100)
        cap = max(20.0, cap_mb) * 1048576.0
        size = self.db.total_size_bytes()
        if not cfg["enabled"]:
            if state == "mirroring":
                self._roll_abort("disabled")
            return "disabled"
        if state == "idle":
            if size >= cap * cfg["start_pct"] / 100.0:
                self._roll_begin(now, cfg, cap, size)
        elif state == "mirroring":
            conn = self.db.conn
            mstats = conn.mirror_stats() if hasattr(conn, "mirror_stats") else {}
            if not conn.has_mirror() or int(mstats.get("errors") or 0) > 0:
                self._roll_abort(
                    "mirror_error:%s" % (mstats.get("last_error") or "no_mirror")
                )
                return "idle"
            if size >= cap * cfg["switch_pct"] / 100.0:
                self._roll_switch(now, cfg, st, size)
        elif state == "switching":
            self._roll_recover()
            return self.db.roll_load_state().get("state", "idle")
        elif state == "switched":
            prev = st.get("prev") or ""
            switched_at = int(st.get("switched_at") or 0)
            if not prev or not os.path.exists(prev):
                self.db.roll_save_state({"state": "idle"})
                return "idle"
            healthy = (
                not self.last_error
                and self.maint_state.get("ok") is not False
                and not self.subsystem_errors.get("db_prune")
            )
            if healthy and now - switched_at >= cfg["cleanup_sec"]:
                self._roll_cleanup(prev, now, st)
        return self.db.roll_load_state().get("state", "idle")

    def _roll_begin(self, now, cfg, cap, size):
        warm_since = int(now - cfg["warm_hours"] * 3600)
        t0 = time.time()
        nxt = self.db.path + ".next"
        try:
            self.db.roll_begin(warm_since)
            self.node_stats.roll_prepare(nxt, warm_since)
            self.node_stats.roll_attach_mirror(nxt)
        except Exception as exc:
            self._roll_abort("begin_error:%s" % str(exc)[:160])
            raise
        warm_ms = int((time.time() - t0) * 1000)
        st = {
            "state": "mirroring",
            "started_at": int(now),
            "warm_ms": warm_ms,
            "warm_since": warm_since,
            "size_mb": round(size / 1048576.0, 2),
            "cap_mb": round(cap / 1048576.0, 2),
        }
        self.db.roll_save_state(st)
        self._roll_record("begin", st)

    def _roll_abort(self, reason):
        try:
            self.node_stats.roll_detach_mirror()
        except Exception:
            pass
        try:
            self.db.roll_abort()
        except Exception:
            pass
        try:
            self.db.roll_save_state({"state": "idle"})
        except Exception:
            pass
        self._roll_record("abort", {"reason": reason})

    def _roll_switch(self, now, cfg, st, size):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        prev = self.db.path + ".prev-" + stamp
        self.db.roll_save_state(
            {
                "state": "switching",
                "prev": prev,
                "started_at": st.get("started_at"),
                "warm_ms": st.get("warm_ms"),
                "switched_at": 0,
            }
        )
        t0 = time.time()
        with self.db.lock:
            self.node_stats.roll_suspend()
            try:
                prev_real = self.db.roll_switch(stamp)
            except Exception:
                try:
                    self.node_stats.roll_reopen()
                except Exception:
                    pass
                raise
            self.node_stats.roll_reopen()
        switched_at = int(time.time())
        info = {
            "state": "switched",
            "prev": prev_real,
            "prev_mb": round(size / 1048576.0, 2),
            "switched_at": switched_at,
            "warm_ms": st.get("warm_ms"),
            "switch_ms": int((time.time() - t0) * 1000),
            "mirror_age_sec": switched_at - int(st.get("started_at") or switched_at),
        }
        self.db.roll_save_state(info)
        self._roll_record(
            "switch", {k: v for k, v in info.items() if k != "state"}
        )

    def _roll_cleanup(self, prev, now, st):
        removed = []
        for suf in ("", "-wal", "-shm"):
            p = prev + suf
            if os.path.exists(p):
                try:
                    os.remove(p)
                    removed.append(os.path.basename(p))
                except OSError as exc:
                    self._record_subsystem_error("db_roll_cleanup", exc)
                    return
        self.db.roll_save_state({"state": "idle"})
        self._roll_record(
            "cleanup",
            {
                "prev": os.path.basename(prev),
                "removed": removed,
                "age_sec": int(now - int(st.get("switched_at") or now)),
            },
        )

    def _provider_sync_due(self, now):
        sampling = self.cfg.data["sampling"]
        sync_interval = max(
            60, int(sampling.get("provider_sync_interval_sec") or 1800)
        )
        return (
            not self.providers
            or not self.node_provider_map
            or now - int(self.last_provider_sync or 0) >= sync_interval
        )

    def refresh(self):
        """Cheap refresh only (proxies + manual detect); provider resync is
        spawned on a background thread because it costs ~26s at startup."""
        now = int(time.time())
        proxies = self.client.get_proxies()
        with self.lock:
            if self.proxies:
                self.detect_manual(proxies)
            self.proxies = proxies
            self.mihomo_ok = True
            try:
                self.version = str(self.client.version().get("version", ""))
            except Exception as exc:
                self._record_subsystem_error("refresh", exc)
        if self._provider_sync_due(now):
            self._spawn_provider_sync(proxies, now)
        self.cleanup_pools()

    def _spawn_provider_sync(self, proxies, now):
        if not self._provider_sync_lock.acquire(False):
            return False
        self.provider_sync_run["running"] = True
        thread = threading.Thread(
            target=self._provider_sync_worker,
            args=(proxies, now),
            name="provider_sync",
            daemon=True,
        )
        self._provider_sync_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.provider_sync_run["running"] = False
            self._provider_sync_lock.release()
            self._record_subsystem_error("provider_sync_start", exc)
            return False
        return True

    def _provider_sync_worker(self, proxies, now):
        started = time.time()
        ok = True
        error = ""
        nodes = 0
        try:
            nodes = self._provider_sync_once(proxies, now)
        except Exception as exc:
            ok = False
            error = str(exc)
            self._record_subsystem_error("provider_sync", exc)
        finally:
            self.provider_sync_run.update(
                {
                    "running": False,
                    "last_ts": int(time.time()),
                    "last_ms": int((time.time() - started) * 1000),
                    "ok": ok,
                    "error": error,
                    "nodes": nodes,
                }
            )
            try:
                self._provider_sync_lock.release()
            except Exception:
                pass

    def _uid_of(self, node):
        """Canonical identity for a proxy node name ('' when unknown)."""
        return (self.uid_map or {}).get(node, "")

    def wait_for_provider_sync(self, timeout=30.0):
        thread = self._provider_sync_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _provider_sync_once(self, proxies, now):
        providers = self.client.get_providers()
        mcfg = self.cfg.data["mihomo"]
        fp_map = build_fingerprint_map(
            mcfg.get("config_path", ""), self.cfg.data["provider_dir"]
        )
        uid_map = build_uid_map(
            mcfg.get("config_path", ""), self.cfg.data["provider_dir"]
        )
        self.uid_map = uid_map
        rows = collect_samples(
            proxies, providers, self.cfg.data["sampling"]["test_url"]
        )
        egress_providers = {
            str(info.get("provider"))
            for info in self._egress_groups().values()
            if info.get("provider")
        }
        filled = []
        for node, fp, provider, url, ts, delay, ok, source in rows:
            if provider in egress_providers:
                continue
            filled.append(
                (
                    node,
                    fp or fp_map.get(node, ""),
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
            self.fp_map = fp_map
            self.uid_map = uid_map
            self.providers = providers
            self.node_provider_map = self._node_provider_map()
            self.last_provider_sync = now
            self._backfill_traffic_providers()
        self.update_providers(providers)
        try:
            self.node_stats.reconcile()
            if filled:
                self.node_stats.record_samples(filled)
            self.subsystem_errors.pop("node_stats", None)
        except Exception as exc:
            self._record_subsystem_error("node_stats", exc)
        return len(rows)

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
        except Exception as exc:
            self._record_subsystem_error("_migrate_provider_manual_quota", exc)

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
            except Exception as exc:
                self._record_subsystem_error("refresh_connections", exc)
        except Exception as exc:
            self.last_error = "connections: %s" % exc

    def _group_metrics_due(self, now):
        return now - int(self.last_group_metrics or 0) >= 300

    def _maybe_spawn_group_metrics(self, now):
        if not self._group_metrics_due(now):
            return False
        return self._spawn_group_metrics(now)

    def _spawn_group_metrics(self, now):
        if not self._group_metrics_lock.acquire(False):
            return False
        self.group_metrics_run["running"] = True
        thread = threading.Thread(
            target=self._group_metrics_worker,
            args=(now,),
            name="group_metrics",
            daemon=True,
        )
        self._group_metrics_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.group_metrics_run["running"] = False
            self._group_metrics_lock.release()
            self._record_subsystem_error("group_metrics_start", exc)
            return False
        return True

    def _group_metrics_worker(self, now):
        started = time.time()
        ok = True
        error = ""
        try:
            self.record_group_metrics(now)
        except Exception as exc:
            ok = False
            error = str(exc)
            self._record_subsystem_error("group_metrics", exc)
        finally:
            self.group_metrics_run.update(
                {
                    "running": False,
                    "last_ts": int(time.time()),
                    "last_ms": int((time.time() - started) * 1000),
                    "ok": ok,
                    "error": error,
                }
            )
            try:
                self._group_metrics_lock.release()
            except Exception:
                pass

    def wait_for_group_metrics(self, timeout=30.0):
        thread = self._group_metrics_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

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

    def _spawn_snapshots(self, now):
        if not self._snapshots_lock.acquire(False):
            return False
        self.snapshots_run["running"] = True
        thread = threading.Thread(
            target=self._snapshots_worker,
            args=(now,),
            name="node_snapshots",
            daemon=True,
        )
        self._snapshots_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.snapshots_run["running"] = False
            self._snapshots_lock.release()
            self._record_subsystem_error("snapshots_start", exc)
            return False
        return True

    def _snapshots_worker(self, now):
        started = time.time()
        ok = True
        error = ""
        try:
            self.record_node_snapshots(now)
        except Exception as exc:
            ok = False
            error = str(exc)
            self._record_subsystem_error("snapshots", exc)
        finally:
            self.snapshots_run.update(
                {
                    "running": False,
                    "last_ts": int(time.time()),
                    "last_ms": int((time.time() - started) * 1000),
                    "ok": ok,
                    "error": error,
                }
            )
            try:
                self._snapshots_lock.release()
            except Exception:
                pass

    def wait_for_snapshots(self, timeout=30.0):
        thread = self._snapshots_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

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
            except Exception as exc:
                self._record_subsystem_error("record_node_snapshots", exc)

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
        self._rec_cache = None
        self._egress_view_cache = None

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
        except Exception as exc:
            self._record_subsystem_error("apply_switch", exc)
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
        """8 秒缓存：每次全量 resolve + 读库，实测约 1.3s。"""
        cached = self._rec_cache
        if cached and time.time() - cached[0] < 8:
            return cached[1]
        data = self._recommendations_uncached()
        self._rec_cache = (time.time(), data)
        return data

    def _recommendations_uncached(self):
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
            "db_roll": self.roll_status(),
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
