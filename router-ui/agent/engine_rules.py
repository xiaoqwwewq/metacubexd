"""Rule metrics, condition evaluation and rule actions (v1 + v2).

Moved verbatim out of engine.py; behaviour unchanged.
"""

import json
import time

from .rules import compare, eval_condition
from .engine_common import (
    is_builtin,
)


class RulesMixin:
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
            except Exception as exc:
                self._record_subsystem_error("validate_rule_v2", exc)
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
        if metric == "current_site_ok":
            if not self._is_egress_group(scope_name):
                return None
            leaf = self._current_leaf_path(scope_name)
            if not leaf or not self._site_gate_enabled():
                return None
            ip = self._proxy_ip_of(leaf)
            if not ip:
                return None
            return 0 if self._site_gate_fail(scope_name, ip) else 1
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
        """Memoized entry point; the work lives in _metric_value_v2_uncached.

        A rule round evaluates ~122 metrics but only ~41 distinct
        (metric, scope) pairs, so the repeats are pure recomputation. The memo
        only exists while a rule round is running (self._metric_memo).
        """
        memo = self._metric_memo
        if memo is None:
            return self._metric_value_v2_uncached(
                metric, scope, period, window_minutes, compare_scope
            )
        scope = scope or {}
        key = (
            metric,
            scope.get("type") or "group",
            scope.get("name") or "",
            period,
            window_minutes,
            json.dumps(compare_scope, sort_keys=True) if compare_scope else "",
        )
        if key in memo:
            return memo[key]
        value = self._metric_value_v2_uncached(
            metric, scope, period, window_minutes, compare_scope
        )
        memo[key] = value
        return value

    def _metric_value_v2_uncached(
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
            "current_site_ok",
        ):
            return self.current_health_metric(scope_type, scope_name, metric)
        nodes = self.scope_nodes(scope_type, scope_name)
        score_nodes = nodes
        if scope_type == "group" and self._is_egress_group(scope_name):
            score_nodes = sorted(self._egress_active_nodes(scope_name))
        # Scoring is the expensive part here (each node reads its window
        # samples). traffic / cf / connections / node_count metrics never look
        # at a score, so compute it at most once and only when needed.
        scored_cache = []

        def scored():
            """Return (infos, eligible_scores, scores, qualified, avg)."""
            if scored_cache:
                return scored_cache[0]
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
            value = (infos, eligible_scores, scores, qualified, avg)
            scored_cache.append(value)
            return value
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
            return scored()[4]
        if metric == "best_score":
            eligible = scored()[1]
            return max(eligible) if eligible else None
        if metric in ("group_min_score", "min_score"):
            all_scores = scored()[2]
            return min(all_scores) if all_scores else None
        if metric in ("group_qualified_count", "qualified_count"):
            return scored()[3]
        if metric in ("best_score_delta", "avg_score_delta"):
            _infos, eligible_scores, _scores, _qualified, avg = scored()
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
            # 这里的每个计数都很便宜，唯独 leaf_scores() 不是：它按
            # (group, node) 缓存键把 scope 内所有叶子重新评分一次，764 成员的
            # 大组就是一次全量重算。只有 group_healthy_count 需要它，之前却
            # 无条件算完再走 group_usable_count 的 return，纯属浪费。
            if metric == "group_healthy_count":
                return len(self.leaf_scores(scope_name))
            direct = [
                n for n in self.candidates(scope_name) if not is_builtin(n)
            ]
            direct_leaves = [n for n in direct if n not in groups]
            if self._is_egress_group(scope_name):
                active = self._egress_active_nodes(scope_name)
                direct_leaves = [n for n in direct_leaves if n in active]
            if metric == "group_direct_leaf_count":
                return len(direct_leaves)
            child_groups = [n for n in direct if n in groups]
            if metric == "group_child_count":
                return len(child_groups)
            if metric == "group_usable_count":
                usable_leaves = [
                    n
                    for n in direct_leaves
                    if self.node_score(n).get("eligible")
                ]
                usable_children = 0
                for child in child_groups:
                    resolved = self.resolve(child)
                    if resolved and resolved.get("score") is not None:
                        usable_children += 1
                return len(usable_leaves) + usable_children
            if metric == "group_site_ok_count":
                if not self._is_egress_group(scope_name):
                    return None
                if not self._site_gate_enabled():
                    return None
                count = 0
                for node in direct_leaves:
                    if not self.node_score(node).get("eligible"):
                        continue
                    if self._site_gate_fail(scope_name, self._proxy_ip_of(node)):
                        continue
                    count += 1
                return count
        if metric in ("group_usable_count", "set_usable_count"):
            return len([i for i in scored()[0] if i.get("eligible")])
        if metric in ("group_healthy_count", "set_healthy_count"):
            return len([i for i in scored()[0] if i.get("eligible")])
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

    def _emergency_respect_freeze(self):
        anti = self.cfg.data.get("anti_flap") or {}
        return bool(anti.get("emergency_respect_freeze", False))

    def resolve_action_target_detail(self, group, to, emergency=False):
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
            if self._is_egress_group(group):
                gated = [
                    leaf
                    for leaf in ranked
                    if not self._site_gate_fail(group, self._proxy_ip_of(leaf))
                ]
                if gated:
                    ranked = gated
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
                if same and self._site_gate_fail(group, egress_ip):
                    same = []
                if same:
                    ranked = same
                    same_preferred = True
                    out["egress_ip"] = egress_ip
                    out["same_egress_preferred"] = True
            best_leaf = ranked[0]
            margin = 0.0 if emergency else self._rule_margin()
            if (
                margin > 0
                and current in leaf_map
                and current in in_set
                and best_leaf != current
                and not self._site_gate_fail(group, egress_ip)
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
            if self._is_egress_group(group):
                gated_items = [
                    it
                    for it in eligible_items
                    if not self._site_gate_fail(group, self._proxy_ip_of(it[0]))
                ]
                if gated_items:
                    eligible_items = gated_items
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
                if same_items and self._site_gate_fail(group, egress_ip):
                    same_items = []
                if same_items:
                    eligible_items = same_items
                    same_preferred = True
            best = None
            best_score = -1
            best_penalty = 0
            best_active = 0
            if eligible_items:
                best, best_score, best_penalty, best_active = eligible_items[0]
            margin = 0.0 if emergency else self._rule_margin()
            if margin > 0 and best and current in direct_leaves and current != best:
                cinfo = self.node_score(current)
                cscore, cpen, cact = self.effective_node_score(current)
                if (
                    cinfo.get("eligible")
                    and cscore is not None
                    and float(best_score) - float(cscore) < margin
                    and not self._site_gate_fail(group, egress_ip)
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
                detail = self.resolve_action_target_detail(
                    group, action.get("to"), emergency=emergency
                )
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
                                    ignore_freeze=emergency
                                    and not self._emergency_respect_freeze(),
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
                            ignore_freeze=emergency
                            and not self._emergency_respect_freeze(),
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
        # 本轮内相同 (metric, scope) 只算一次，轮末立即丢弃。
        self._metric_memo = {}
        try:
            return self._evaluate_rules_v2_round()
        finally:
            self._metric_memo = None

    def _evaluate_rules_v2_round(self):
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
