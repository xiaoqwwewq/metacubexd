"""Egress-IP units: representative probing, same-IP preference, view.

Methods moved verbatim out of engine.py; behaviour unchanged.
"""

import ipaddress
import json
import os
import re
import threading
import time

from .engine_common import (
    is_builtin,
    sample_ok_delay,
)


class EgressMixin:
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
        """节点名末尾的 IP（支持 IPv4 与 IPv6，返回规范化字符串）。"""
        m = re.search(r"-([0-9A-Fa-f:.]+)$", str(node or ""))
        if not m:
            return None
        try:
            return str(ipaddress.ip_address(m.group(1)))
        except ValueError:
            return None

    def _ip_sort_key(self, ip):
        try:
            addr = ipaddress.ip_address(str(ip))
            return (addr.version, addr.packed)
        except ValueError:
            return (0, str(ip).encode("utf-8", "replace"))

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
            except Exception as exc:
                self._record_subsystem_error("_store_probe_result", exc)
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
        except Exception as exc:
            self._record_subsystem_error("_egress_probe_single", exc)
        ok = 1 if delay > 0 else 0
        provider = self._provider_of_node(node) or info.get("provider") or ""
        fp = (self.fp_map or {}).get(node, "")
        row = (node, fp, provider, url, now, delay, ok, "egress_probe")
        self.db.insert_samples([row])
        try:
            self.node_stats.record_samples([row])
        except Exception as exc:
            self._record_subsystem_error("_egress_probe_single", exc)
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

    def _spawn_egress_probe(self):
        """Start the representative probe off the scheduler thread."""
        if not self._egress_probe_lock.acquire(False):
            return False
        self.egress_probe_run["running"] = True
        thread = threading.Thread(
            target=self._egress_probe_worker,
            name="egress_probe",
            daemon=True,
        )
        self._egress_probe_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.egress_probe_run["running"] = False
            self._egress_probe_lock.release()
            self._record_subsystem_error("egress_probe_start", exc)
            return False
        return True

    def _egress_probe_worker(self):
        started = time.time()
        ok = True
        error = ""
        tested = 0
        try:
            result = self.egress_rep_probe() or {}
            tested = len(result.get("tested") or [])
        except Exception as exc:
            ok = False
            error = str(exc)
            self._record_subsystem_error("egress_probe", exc)
        finally:
            self.egress_probe_run.update(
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
                self._egress_probe_lock.release()
            except Exception:
                pass

    def wait_for_egress_probe(self, timeout=30.0):
        thread = self._egress_probe_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _proxyip_geo(self, provider):
        """读取 sub2 脚本写的 proxyip_geo_<provider>.json（按 mtime 缓存）。"""
        if not provider:
            return {}
        cache = getattr(self, "_proxyip_geo_cache", None)
        if cache is None:
            cache = {}
            self._proxyip_geo_cache = cache
        cfg = self._egress_cfg()
        base = str(cfg.get("proxyip_geo_dir") or "/www")
        path = os.path.join(base, "proxyip_geo_%s.json" % provider)
        try:
            st = os.stat(path)
        except OSError:
            cache.pop(provider, None)
            return {}
        key = (st.st_mtime, st.st_size)
        old = cache.get(provider)
        if old and old.get("key") == key:
            return old.get("data") or {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        cache[provider] = {"key": key, "data": data}
        return data

    def _site_check_sites(self, cfg=None):
        cfg = cfg if cfg is not None else self._egress_cfg()
        raw = cfg.get("site_check_sites") or []
        out = []
        if isinstance(raw, (list, tuple)):
            for item in raw:
                text = str(item or "").strip()
                if text.startswith("http://") or text.startswith("https://"):
                    if text not in out:
                        out.append(text)
        return out

    def _site_check_max_age(self, cfg):
        try:
            return max(60, int(cfg.get("site_check_max_age_sec") or 43200))
        except (TypeError, ValueError):
            return 43200

    def _site_pass_need(self, cfg, total):
        try:
            min_pass = int(cfg.get("site_check_min_pass") or 0)
        except (TypeError, ValueError):
            min_pass = 0
        if min_pass <= 0:
            return max(1, int(total))
        return max(1, min(int(total) or 1, min_pass))

    def _site_ok_from_rows(self, cfg, rows):
        """rows -> {group: {"ts":..., "ips": {ip: {"pass":...,"sites":{...}}}}}."""
        sites = self._site_check_sites(cfg)
        if not sites and rows:
            sites = sorted({str(r.get("site")) for r in rows if r.get("site")})
        try:
            pass_ratio = float(cfg.get("site_check_pass_ratio") or 0.5)
        except (TypeError, ValueError):
            pass_ratio = 0.5
        agg = {}
        latest_ts = 0
        for r in rows or []:
            grp = r.get("group_name")
            ip = r.get("ip")
            site = r.get("site")
            if not grp or not ip or not site:
                continue
            key = (grp, ip, site)
            item = agg.setdefault(key, {"n": 0, "ok": 0, "delay": 0})
            item["n"] += 1
            try:
                delay = int(r.get("delay") or 0)
            except (TypeError, ValueError):
                delay = 0
            if int(r.get("ok") or 0) > 0:
                item["ok"] += 1
                item["delay"] += delay
            latest_ts = max(latest_ts, int(r.get("ts") or 0))
        per_group = {}
        for (grp, ip, site), item in agg.items():
            g = per_group.setdefault(grp, {})
            info = g.setdefault(ip, {"sites": {}})
            rate = item["ok"] / item["n"] if item["n"] else 0.0
            info["sites"][site] = {
                "ok": rate >= pass_ratio,
                "ok_rate": round(rate, 3),
                "count": item["n"],
                "avg_delay": round(item["delay"] / item["ok"]) if item["ok"] else None,
            }
        out = {}
        need = self._site_pass_need(cfg, len(sites))
        for grp, ipmap in per_group.items():
            ips = {}
            for ip, info in ipmap.items():
                passed = sum(1 for s in info["sites"].values() if s.get("ok"))
                ips[ip] = {
                    "pass": passed >= need,
                    "passed": passed,
                    "total": len(sites),
                    "sites": info["sites"],
                }
            out[grp] = {"ts": latest_ts, "ips": ips}
        return out

    def _ensure_site_ok(self):
        if self.site_ok_loaded:
            return
        self.site_ok_loaded = True
        cfg = self._egress_cfg()
        try:
            since = int(time.time()) - self._site_check_max_age(cfg)
            rows = self.db.site_probes_since(since)
        except Exception as exc:
            self._record_subsystem_error("site_check_load", exc)
            return
        if not rows:
            return
        try:
            self.site_ok = self._site_ok_from_rows(cfg, rows)
        except Exception as exc:
            self._record_subsystem_error("site_check_load", exc)

    def _site_gate_enabled(self):
        cfg = self._egress_cfg()
        return (
            bool(cfg.get("site_check_enabled", True))
            and bool(cfg.get("site_gate_enabled", True))
            and bool(self._site_check_sites(cfg))
        )

    def _site_gate_fail(self, group, ip):
        """True 仅当明确知道该 IP 组的站点体检不合格且未过期（未知放行）。"""
        if not ip:
            return False
        if not self._site_gate_enabled():
            return False
        self._ensure_site_ok()
        cfg = self._egress_cfg()
        st = self.site_ok.get(group) or {}
        ts = int(st.get("ts") or 0)
        if not ts:
            return False
        if int(time.time()) - ts > self._site_check_max_age(cfg):
            return False
        info = (st.get("ips") or {}).get(ip)
        if not info:
            return False
        return info.get("pass") is False

    def _site_view(self, group, ip):
        self._ensure_site_ok()
        cfg = self._egress_cfg()
        st = self.site_ok.get(group) or {}
        ts = int(st.get("ts") or 0)
        if not ts:
            return None
        if int(time.time()) - ts > self._site_check_max_age(cfg):
            return None
        return (st.get("ips") or {}).get(ip)

    def _spawn_site_check(self, trigger="manual"):
        if not self._site_check_lock.acquire(False):
            return False
        self.site_check_state["running"] = True
        self.site_check_state["trigger"] = trigger
        thread = threading.Thread(
            target=self._site_check_worker,
            args=(trigger,),
            name="site_check",
            daemon=True,
        )
        self._site_check_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self.site_check_state["running"] = False
            self._site_check_lock.release()
            self._record_subsystem_error("site_check_start", exc)
            return False
        return True

    def wait_for_site_check(self, timeout=30.0):
        thread = self._site_check_thread
        if thread is None or not thread.is_alive():
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _maybe_spawn_site_check(self, now=None):
        cfg = self._egress_cfg()
        if not cfg.get("site_check_enabled", True):
            return False
        if not self._site_check_sites(cfg):
            return False
        try:
            interval = int(cfg.get("site_check_interval_sec") or 0)
        except (TypeError, ValueError):
            interval = 0
        if interval <= 0:
            return False
        now = int(now or time.time())
        last = int(self._site_check_last or 0)
        if not last:
            try:
                last = int(self.db.get_meta("site_check_last") or 0)
            except Exception:
                last = 0
        if last and now - last < interval:
            return False
        if self._spawn_site_check("auto"):
            self._site_check_last = now
            return True
        return False

    def _site_check_worker(self, trigger=""):
        started = time.time()
        ok = True
        error = ""
        tested = 0
        try:
            tested = self.site_check_once(trigger)
        except Exception as exc:
            ok = False
            error = str(exc)
            self._record_subsystem_error("site_check", exc)
        finally:
            self.site_check_state.update(
                {
                    "running": False,
                    "last_ts": int(time.time()),
                    "last_ms": int((time.time() - started) * 1000),
                    "ok": ok,
                    "error": error,
                    "tested": tested,
                    "trigger": trigger,
                }
            )
            try:
                self._site_check_lock.release()
            except Exception:
                pass

    def site_check_once(self, trigger=""):
        """对每个出口组的 __rep 代表做真实站点请求，写 site_probe 并更新缓存。"""
        cfg = self._egress_cfg()
        sites = self._site_check_sites(cfg)
        if not sites:
            return 0
        rounds = max(1, min(5, int(cfg.get("site_check_rounds") or 3)))
        timeout = max(1000, int(cfg.get("site_check_timeout_ms") or 8000))
        pause_pct = float(cfg.get("cf_pause_pct") or 80)
        now = int(time.time())
        rows = []
        for group, info in self._egress_groups().items():
            if group not in self.groups():
                continue
            if not self._egress_rep_group_complete(group):
                continue
            provider = str(info.get("provider") or "")
            if provider and pause_pct > 0:
                summary = self.cf_scope_summary("provider", provider)
                if (
                    summary
                    and summary.get("fresh")
                    and float(summary.get("used_pct") or 0) >= pause_pct
                ):
                    continue
            rep_group = info.get("rep_group")
            ips_by_node = {
                node: ip for ip, node in self._egress_ip_reps(group).items()
            }
            for round_no in range(rounds):
                for site in sites:
                    try:
                        res = self.client.group_delay(rep_group, site, timeout)
                    except Exception as exc:
                        self._record_subsystem_error("site_check", exc)
                        continue
                    if not isinstance(res, dict):
                        continue
                    ts = int(time.time())
                    seen_ok = set()
                    for node, delay in res.items():
                        ip = ips_by_node.get(node) or self._proxy_ip_of(node)
                        if not ip:
                            continue
                        seen_ok.add(node)
                        try:
                            value = int(delay or 0)
                        except (TypeError, ValueError):
                            value = 0
                        rows.append(
                            (
                                ts,
                                group,
                                ip,
                                str(site),
                                int(round_no),
                                1 if value > 0 else 0,
                                value,
                            )
                        )
                    # group_delay 只返回成功节点；未返回的代表记为失败(ok=0)
                    for node, ip in ips_by_node.items():
                        if node in seen_ok:
                            continue
                        rows.append(
                            (ts, group, ip, str(site), int(round_no), 0, 0)
                        )
        if rows:
            self.db.insert_site_probes(rows)
        self.site_ok_loaded = False
        self._ensure_site_ok()
        try:
            self.db.set_meta("site_check_last", str(now))
        except Exception:
            pass
        self._site_check_last = now
        # 体检结果可能改变备选：按新 gate 过滤已选 Top-K（不重跑全量）
        try:
            k = self._rep_topk_k(cfg)
            for grp, st in list((self.rep_topk or {}).items()):
                items = [
                    it
                    for it in (st.get("items") or [])
                    if not self._site_gate_fail(grp, it.get("ip"))
                ]
                seen = {it.get("ip") for it in items}
                for it in self._egress_topk_select(grp):
                    if it.get("ip") not in seen:
                        items.append(it)
                        seen.add(it.get("ip"))
                st["items"] = items[:k]
        except Exception as exc:
            self._record_subsystem_error("site_check", exc)
        return len(rows)

    def _rep_topk_k(self, cfg):
        try:
            k = int(cfg.get("rep_topk_count") or 5)
        except (TypeError, ValueError):
            k = 5
        return max(1, min(50, k))

    def _rep_topk_active(self, group):
        """Top-K 模式是否对该组生效（开关开、代表组完整、K 小于 IP 数）。"""
        cfg = self._egress_cfg()
        if not cfg.get("rep_topk_enabled", True):
            return False
        rep_group = (self._egress_groups().get(group) or {}).get("rep_group")
        if not rep_group or rep_group not in (self.proxies or {}):
            return False
        reps = self._egress_ip_reps(group)
        return 0 < self._rep_topk_k(cfg) < len(reps)

    def _egress_ip_reps(self, group):
        """ip -> 该 IP 组的代表节点。"""
        out = {}
        for node in self._egress_rep_nodes(group):
            ip = self._proxy_ip_of(node)
            if ip and ip not in out:
                out[ip] = node
        return out

    def _site_rank(self, group, ip):
        """站点体检优先级：0=合格，1=未知/未启用，2=已知不合格。"""
        if not ip or not self._site_gate_enabled():
            return 1
        info = self._site_view(group, ip)
        if info and info.get("pass") is True:
            return 0
        if info and info.get("pass") is False:
            return 2
        return 1

    def _egress_topk_select(self, group):
        """站点合格优先 + 有效分排序取 K 个备选；不足时用站点合格组按旧分补齐(待测)。"""
        cfg = self._egress_cfg()
        k = self._rep_topk_k(cfg)
        try:
            min_score = float(cfg.get("rep_topk_candidate_min_score") or 60)
        except (TypeError, ValueError):
            min_score = 60.0
        try:
            max_age = max(60, int(cfg.get("rep_topk_candidate_max_age_sec") or 840))
        except (TypeError, ValueError):
            max_age = 840
        now = int(time.time())
        cur = self._current_leaf_of_group(group)
        cur_ip = self._proxy_ip_of(cur) if cur else None
        rows = []
        fill_rows = []
        for ip, node in self._egress_ip_reps(group).items():
            if ip == cur_ip:
                continue
            rank = self._site_rank(group, ip)
            if rank == 2:
                continue
            info = self.node_score(node) or {}
            score = info.get("score")
            stale = bool(info.get("stale"))
            last_ts = int(info.get("last_ts") or 0)
            fresh = (
                score is not None
                and not stale
                and float(score) >= min_score
                and (not last_ts or now - last_ts <= max_age)
            )
            if fresh:
                rows.append((rank, -float(score), ip, node, round(float(score), 1)))
            elif rank == 0:
                old_score = float(score) if score is not None else -1.0
                fill_rows.append((-old_score, -last_ts, ip, node, old_score))
        rows.sort(key=lambda item: (item[0], item[1], item[2]))
        out = [
            {"ip": ip, "node": node, "score": score, "site_rank": rank}
            for rank, _neg, ip, node, score in rows[:k]
        ]
        if len(out) < k and cfg.get("rep_topk_fill_site_ok", True):
            fill_rows.sort(key=lambda item: (item[0], item[1], item[2]))
            seen = {it["ip"] for it in out}
            for _neg, _ts, ip, node, old_score in fill_rows:
                if len(out) >= k:
                    break
                if ip in seen:
                    continue
                out.append(
                    {
                        "ip": ip,
                        "node": node,
                        "score": round(old_score, 1) if old_score >= 0 else None,
                        "site_rank": 0,
                        "pending": True,
                    }
                )
                seen.add(ip)
        return out

    def _rep_full_allowed(self, group, now):
        """全量补齐的冷却 + 每小时上限。"""
        cfg = self._egress_cfg()
        try:
            cooldown = max(0, int(cfg.get("rep_topk_full_cooldown_sec") or 300))
        except (TypeError, ValueError):
            cooldown = 300
        last = self.rep_topk_full.get(group) or {}
        if last and now - int(last.get("ts") or 0) < cooldown:
            return False
        try:
            limit = max(1, int(cfg.get("rep_topk_full_max_per_hour") or 6))
        except (TypeError, ValueError):
            limit = 6
        hist = [
            t
            for t in (self.rep_topk_full_history.get(group) or [])
            if now - int(t) < 3600
        ]
        self.rep_topk_full_history[group] = hist
        return len(hist) < limit

    def _rep_topk_full_sweep(self, group, rep_group, url, timeout_ms, now, reason):
        """全量代表轮询一次，并记录触发原因/时间。"""
        try:
            result = self.client.group_delay(rep_group, url, timeout_ms)
        except Exception as exc:
            self.egress_note = "出口代表全量探测失败：%s %s" % (group, exc)
            return None, 0
        if result is None:
            return None, 0
        inserted, _rows = self._store_probe_result(
            rep_group, result, url, "egress_probe"
        )
        for node in (result or {}).keys():
            self.egress_probed.setdefault(group, {})[node] = now
        self.rep_topk_full[group] = {"ts": now, "reason": reason}
        hist = list(self.rep_topk_full_history.get(group) or [])
        hist.append(now)
        self.rep_topk_full_history[group] = hist[-20:]
        return result, inserted

    def _egress_rep_probe_topk(self, group, interval, timeout_ms, url, now):
        """只测最优 K 个备选 IP 组的代表；失效/过期时全量补齐。"""
        cfg = self._egress_cfg()
        rep_group = (self._egress_groups().get(group) or {}).get("rep_group")
        k = self._rep_topk_k(cfg)
        try:
            min_score = float(cfg.get("rep_topk_candidate_min_score") or 60)
        except (TypeError, ValueError):
            min_score = 60.0
        try:
            max_age = max(60, int(cfg.get("rep_topk_candidate_max_age_sec") or 840))
        except (TypeError, ValueError):
            max_age = 840
        try:
            full_interval = max(0, int(cfg.get("rep_topk_full_interval_sec") or 0))
        except (TypeError, ValueError):
            full_interval = 0
        reps = self._egress_ip_reps(group)
        cur = self._current_leaf_of_group(group)
        cur_ip = self._proxy_ip_of(cur) if cur else None
        state = self.rep_topk.get(group) or {}
        items = [it for it in (state.get("items") or []) if it.get("ip") in reps]
        last_full = int((self.rep_topk_full.get(group) or {}).get("ts") or 0)
        reason = ""
        if not state:
            reason = "init"
        elif state.get("cur_ip") != cur_ip:
            reason = "current_changed"
        elif len(items) < k:
            reason = "candidate_lost"
        else:
            for it in items:
                if it.get("pending"):
                    continue
                info = self.node_score(it.get("node")) or {}
                score = info.get("score")
                if info.get("stale") or score is None or float(score) < min_score:
                    reason = "candidate_invalid"
                    break
                last_ts = int(info.get("last_ts") or 0)
                if last_ts and now - last_ts > max_age:
                    reason = "candidate_stale"
                    break
        if not reason and full_interval and last_full and now - last_full >= full_interval:
            reason = "periodic"
        ran = False
        rep_count = 0
        new_samples = 0
        if reason and self._rep_full_allowed(group, now):
            result, inserted = self._rep_topk_full_sweep(
                group, rep_group, url, timeout_ms, now, reason
            )
            if result is not None:
                rep_count = len(result or {})
                new_samples = inserted
                ran = True
                self.last_egress_rep_probe[group] = now
            state = {}
            items = []
        if not state:
            items = self._egress_topk_select(group)
            state = {"cur_ip": cur_ip, "items": items, "ts": now, "reason": reason}
        else:
            if reason:
                # 全量被冷却挡住或未触发：按当前数据重筛（排除当前 IP / 失效候选）
                items = self._egress_topk_select(group)
            state["cur_ip"] = cur_ip
            state["items"] = items
        if not ran and now - int(self.last_egress_rep_probe.get(group, 0)) >= interval:
            probed = 0
            kept = []
            for it in items:
                delay = self._egress_probe_single(
                    group, it.get("node"), url, timeout_ms
                )
                if delay is None:
                    kept.append(it)
                    continue
                probed += 1
                if int(delay) > 0:
                    it.pop("pending", None)
                    kept.append(it)
            items = kept
            state["items"] = items
            rep_count = probed
            new_samples = probed
            self.last_egress_rep_probe[group] = now
            ran = True
        self.rep_topk[group] = state
        return rep_count, new_samples, ran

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
            if complete and self._rep_topk_active(group):
                mode = "topk"
                rep_count, new_samples, ran = self._egress_rep_probe_topk(
                    group, interval, timeout_ms, url, now
                )
            elif complete:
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
        """8 秒缓存：整组遍历 + CF 状态，实测约 0.8s、400KB。"""
        cached = self._egress_view_cache
        if cached and time.time() - cached[0] < 8:
            return cached[1]
        data = self._egress_overview_uncached()
        self._egress_view_cache = (time.time(), data)
        return data

    def _egress_overview_uncached(self):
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
            geo_map = self._proxyip_geo(provider)
            geo_ips = (
                geo_map.get("ips") if isinstance(geo_map.get("ips"), dict) else {}
            )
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
                site_info = self._site_view(group, ip)
                geo_info = geo_ips.get(ip)
                ip_groups.append(
                    {
                        "ip": ip,
                        "geo": geo_info,
                        "is_current": ip == current_ip,
                        "node_count": len(views),
                        "qualified_count": qualified,
                        "eligible_count": eligible,
                        "untested_count": untested,
                        "best_score": best.get("score") if best else None,
                        "best_node": best.get("name") if best else None,
                        "site_ok": (
                            site_info.get("pass") if site_info else None
                        ),
                        "site_pass_count": (
                            site_info.get("passed") if site_info else None
                        ),
                        "site_total": (
                            site_info.get("total") if site_info else None
                        ),
                        "site_results": (
                            site_info.get("sites") if site_info else None
                        ),
                        "nodes": views,
                    }
                )
            topk_ips = {
                it.get("ip")
                for it in ((self.rep_topk.get(group) or {}).get("items") or [])
            }

            def _ip_group_sort_key(g):
                if g.get("is_current"):
                    rank = 0
                elif g.get("site_ok") is True and g.get("ip") in topk_ips:
                    rank = 1
                elif g.get("site_ok") is True:
                    rank = 2
                elif g.get("site_ok") is None:
                    rank = 3
                else:
                    rank = 4
                return (
                    rank,
                    -(float(g["best_score"]) if g["best_score"] is not None else -1),
                    -int(g["qualified_count"]),
                    self._ip_sort_key(g["ip"]),
                )

            ip_groups.sort(key=_ip_group_sort_key)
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
                    "rep_topk_enabled": bool(cfg.get("rep_topk_enabled", True)),
                    "rep_topk_count": self._rep_topk_k(cfg),
                    "rep_topk_ips": [
                        it.get("ip")
                        for it in (
                            (self.rep_topk.get(group) or {}).get("items") or []
                        )
                    ],
                    "rep_topk_items": [
                        {
                            "ip": it.get("ip"),
                            "node": it.get("node"),
                            "score": it.get("score"),
                            "pending": bool(it.get("pending")),
                            "site_rank": it.get("site_rank"),
                        }
                        for it in (
                            (self.rep_topk.get(group) or {}).get("items") or []
                        )
                    ],
                    "rep_topk_pending": [
                        it.get("ip")
                        for it in (
                            (self.rep_topk.get(group) or {}).get("items") or []
                        )
                        if it.get("pending")
                    ],
                    "rep_full_last_ts": int(
                        (self.rep_topk_full.get(group) or {}).get("ts") or 0
                    ),
                    "rep_full_last_reason": (
                        (self.rep_topk_full.get(group) or {}).get("reason") or ""
                    ),
                    "current_ip_sibling_probe": bool(
                        cfg.get("current_ip_sibling_probe", True)
                    ),
                    "last_rep_probe_ts": int(self.last_egress_rep_probe.get(group, 0)),
                    "last_sibling_probe_ts": int(
                        self.last_egress_sibling_probe.get(group, 0)
                    ),
                    "site_check_ts": int(
                        (self.site_ok.get(group) or {}).get("ts") or 0
                    ),
                    "site_ok_count": sum(
                        1
                        for it in (
                            (self.site_ok.get(group) or {}).get("ips") or {}
                        ).values()
                        if it.get("pass")
                    ),
                    "geo_ts": int(geo_map.get("ts") or 0),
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
            "site_check": dict(getattr(self, "site_check_state", {}) or {}),
            "providers": providers,
        }

    def egress_switch(self, group, node=None, ip=None):
        self._rec_cache = None
        self._egress_view_cache = None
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
