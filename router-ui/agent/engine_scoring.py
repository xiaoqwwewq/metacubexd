"""Node scoring, colour evaluation and score history.

Moved verbatim out of engine.py; behaviour unchanged.
"""

import time

from .engine_common import (
    clamp,
    is_builtin,
    latency_score,
    normalize_sample_rows,
    sample_ok_delay,
    stability_score,
)


class ScoringMixin:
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
            except Exception as exc:
                self._record_subsystem_error("_color_thresholds", exc)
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

    def _target_score_value(self, name):
        try:
            if name in self.groups():
                resolved = self.resolve(name)
                return resolved.get("score") if resolved else None
            node = self.node_score(name)
            return node.get("score")
        except Exception:
            return None

    def effective_node_score(self, node, group=None):
        info = self.node_score(node, group=group)
        base = info.get("score")
        if base is None:
            return None, 0.0, 0
        penalty, active = self.node_load_penalty(node)
        return round(float(base) - penalty, 1), penalty, active
