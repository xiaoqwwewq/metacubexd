"""Decision layer: evaluate candidate pools and (optionally) switch groups.

Safety rails implemented here (see docs/smart-switch/requirements-v1.2.md):
  * only groups listed in a rule's ``scope.groups`` are ever written
  * built-ins (DIRECT/REJECT/…), GLOBAL and follow groups are never candidates
  * per-member gates: minScore / minAvailable / daily+monthly traffic caps / time windows
  * rule-level gates and AND/OR conditions
  * hysteresis, cooldown and minimum dwell before a switch
  * manual freeze: a selection the user made by hand is not overridden
  * dry-run: decisions are logged as ``would-switch`` and nothing is written
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from . import rules as rules_mod
from .store import Store

BUILTIN = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL"}


class Switcher:
    def __init__(self, cfg: Dict[str, Any], store: Store, client: Any, rules_path: str):
        self.cfg = cfg
        self.store = store
        self.client = client
        self.rules_path = rules_path
        self.rules: List[Dict[str, Any]] = []
        self._last_now: Dict[str, str] = {}
        self._self_switches: Dict[str, Tuple[str, float]] = {}
        self.last_decisions: List[Dict[str, Any]] = []
        self.last_eval_at = 0.0
        self.last_error = ""
        self.reload()

    # -- rules ------------------------------------------------------------
    def reload(self) -> None:
        self.rules, _created = rules_mod.load_rules(self.rules_path)

    def save(self, rules: List[Dict[str, Any]], groups: Dict[str, Any]) -> List[str]:
        normalized = [rules_mod.normalize_rule(r, i) for i, r in enumerate(rules)]
        errors = rules_mod.validate_rules(normalized, groups)
        if errors:
            return errors
        rules_mod.save_rules(self.rules_path, normalized)
        self.rules = normalized
        return []

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _candidate_metrics(
        member: str,
        group: Optional[Dict[str, Any]],
        node: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        if group is not None:
            if group.get("mode") == "follow" or group.get("status") in ("empty", "builtin-only"):
                return None
            return {
                "member": member,
                "isGroup": True,
                "score": float(group.get("bestScore") or 0),
                "available": int(group.get("availableCount") or 0),
                "qualified": int(group.get("qualifiedCount") or 0),
                "trafficToday": int(group.get("trafficToday") or 0),
                "connectionCount": int(group.get("connectionCount") or 0),
                "samples": 0,
                "alive": int(group.get("availableCount") or 0) > 0,
            }
        if node is not None:
            return {
                "member": member,
                "isGroup": False,
                "score": float(node.get("score") or 0),
                "available": 1 if node.get("alive") else 0,
                "qualified": 1 if node.get("alive") and (node.get("score") or 0) > 0 else 0,
                "trafficToday": int(node.get("trafficToday") or 0),
                "connectionCount": 0,
                "samples": int(node.get("samples") or 0),
                "alive": bool(node.get("alive")),
            }
        return None

    def _member_passes(
        self,
        item: Dict[str, Any],
        metrics: Dict[str, Any],
        rule: Dict[str, Any],
    ) -> Tuple[bool, List[str]]:
        notes: List[str] = []
        if metrics["score"] <= 0:
            notes.append("无分数")
        if metrics["score"] < item.get("minScore", 0):
            notes.append("分数 %s < %s" % (metrics["score"], item.get("minScore")))
        if metrics["available"] < item.get("minAvailable", 1):
            notes.append("可用 %s < %s" % (metrics["available"], item.get("minAvailable")))
        cap_day = int(item.get("maxTrafficDay") or 0)
        if cap_day and metrics["trafficToday"] > cap_day:
            notes.append("日流量超限")
        if not rules_mod.in_windows(item.get("timeWindows") or []):
            notes.append("不在生效时段")
        for gate in rule.get("hardGates") or []:
            if not rules_mod.condition_ok(gate, metrics):
                notes.append("硬门槛未满足：%s %s %s" % (gate["metric"], gate["op"], gate["value"]))
        return (not notes, notes)

    def _group_metrics_for_conditions(self, group: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "score": group.get("bestScore", 0),
            "available": group.get("availableCount", 0),
            "qualified": group.get("qualifiedCount", 0),
            "qualifiedCount": group.get("qualifiedCount", 0),
            "bestScore": group.get("bestScore", 0),
            "availableCount": group.get("availableCount", 0),
            "trafficToday": group.get("trafficToday", 0),
            "connectionCount": group.get("connectionCount", 0),
            "memberCount": group.get("memberCount", 0),
        }

    def _manual_freeze_active(self, group: str, hours: float) -> bool:
        if hours <= 0:
            return False
        stamp = int(self.store.get_meta("manual:%s" % group, "0") or 0)
        return stamp > 0 and time.time() - stamp < hours * 3600

    # -- observation ------------------------------------------------------
    def observe(self, snapshot: Dict[str, Any]) -> None:
        """Detect manual selections (a change we did not make ourselves)."""
        now = time.time()
        for group in snapshot.get("groups", []):
            name = group["name"]
            current = group.get("now") or ""
            previous = self._last_now.get(name)
            if previous is not None and current != previous:
                mine = self._self_switches.get(name)
                is_mine = mine is not None and mine[0] == current and now - mine[1] < 120
                if not is_mine:
                    self.store.set_meta("manual:%s" % name, str(int(now)))
                    self.store.log_event("info", "检测到手动选择：%s → %s" % (name, current))
            self._last_now[name] = current

    # -- evaluation -------------------------------------------------------
    def evaluate(self, snapshot: Dict[str, Any], trigger: str = "tick") -> List[Dict[str, Any]]:
        groups = {g["name"]: g for g in snapshot.get("groups", [])}
        nodes = {n["name"]: n for n in snapshot.get("nodes", [])}
        decisions: List[Dict[str, Any]] = []
        now = time.time()
        for rule in sorted(self.rules, key=lambda r: r.get("priority", 100)):
            if not rule.get("enabled", True):
                continue
            for group_name in rule["scope"]["groups"]:
                group = groups.get(group_name)
                if group is None:
                    continue
                if rule["scope"].get("types") and group["type"] not in rule["scope"]["types"]:
                    continue
                decisions.append(self._decide(rule, group, groups, nodes, trigger, now))
        self.last_decisions = decisions
        self.last_eval_at = now
        return decisions

    def _decide(
        self,
        rule: Dict[str, Any],
        group: Dict[str, Any],
        groups: Dict[str, Dict[str, Any]],
        nodes: Dict[str, Dict[str, Any]],
        trigger: str,
        now: float,
    ) -> Dict[str, Any]:
        name = group["name"]
        current = group.get("now") or ""
        decision: Dict[str, Any] = {
            "ts": int(now),
            "trigger": trigger,
            "ruleId": rule["id"],
            "ruleName": rule["name"],
            "group": name,
            "from": current,
            "to": "",
            "result": "skipped",
            "reasons": [],
            "candidates": [],
            "dryRun": bool(self.cfg.get("dry_run", True)),
        }

        # rule-level conditions describe the controlled group itself
        gate_ok, trace = rules_mod.conditions_ok(rule.get("when"), self._group_metrics_for_conditions(group))
        decision["reasons"].extend(trace)
        if not gate_ok:
            decision["reasons"].append({"note": "规则条件未满足"})
            return decision

        if self._manual_freeze_active(name, float(rule.get("manualFreezeHours") or 0)):
            decision["reasons"].append({"note": "手动冻结中（manualFreezeHours=%s）" % rule.get("manualFreezeHours")})
            return decision

        cooldown = int(rule.get("cooldownSec") or 0)
        last = self.store.last_switch_ts(name)
        if cooldown and last and now - last < cooldown:
            decision["reasons"].append({"note": "冷却中（剩余 %ds）" % (cooldown - (now - last))})
            return decision
        dwell = int(rule.get("minDwellSec") or 0)
        if dwell and last and now - last < dwell:
            decision["reasons"].append({"note": "最短驻留中（剩余 %ds）" % (dwell - (now - last))})
            return decision

        members = group.get("members") or []
        candidates: List[Dict[str, Any]] = []
        for item in rule.get("pool") or []:
            member = item["member"]
            if member not in members:
                decision["reasons"].append({"member": member, "note": "不在该组成员内（需先在配置中加入）"})
                continue
            metrics = self._candidate_metrics(member, groups.get(member), nodes.get(member))
            if metrics is None:
                decision["reasons"].append({"member": member, "note": "不可用（内置/跟随/空组）"})
                continue
            ok, notes = self._member_passes(item, metrics, rule)
            candidates.append(
                {
                    "member": member,
                    "score": round(metrics["score"], 1),
                    "available": metrics["available"],
                    "qualified": metrics["qualified"],
                    "trafficToday": metrics["trafficToday"],
                    "ok": ok,
                    "notes": notes,
                    "weight": item.get("weight", 100),
                }
            )

        candidates.sort(
            key=lambda c: (
                not c["ok"],
                -c["score"],
                -float(c["weight"] or 0),
                c["trafficToday"],
                c["member"],
            )
        )
        decision["candidates"] = candidates[:5]

        passing = [c for c in candidates if c["ok"]]
        target = passing[0]["member"] if passing else ""
        if not target and rule.get("fallback") == "config-order":
            target = self._fallback_target(members, groups, nodes, rule)

        if not target:
            decision["result"] = "no-candidate"
            decision["reasons"].append({"note": "没有满足条件的候选，且兜底顺序也无可用项"})
            return decision
        if target == current:
            decision["reasons"].append({"note": "已是最优，保持不动"})
            return decision

        best = next((c for c in candidates if c["member"] == target), None)
        current_score = 0.0
        current_metrics = self._candidate_metrics(current, groups.get(current), nodes.get(current))
        if current_metrics is not None:
            current_score = current_metrics["score"]
        hysteresis = float(rule.get("hysteresis") or 0)
        if best is not None and current_score and best["score"] - current_score < hysteresis:
            decision["reasons"].append(
                {"note": "领先不足（%.1f < 迟滞 %.1f），保持不动" % (best["score"] - current_score, hysteresis)}
            )
            return decision

        decision["to"] = target
        decision["cascade"] = bool((rule.get("action") or {}).get("cascade"))
        decision["result"] = "would-switch" if self.cfg.get("dry_run", True) else "switched"
        return decision

    def _fallback_target(
        self,
        members: List[str],
        groups: Dict[str, Dict[str, Any]],
        nodes: Dict[str, Dict[str, Any]],
        rule: Dict[str, Any],
    ) -> str:
        for member in members:
            if member in BUILTIN:
                continue
            metrics = self._candidate_metrics(member, groups.get(member), nodes.get(member))
            if metrics is None or metrics["available"] < 1 or metrics["score"] <= 0:
                continue
            if metrics["score"] < 50:
                continue
            return member
        return ""

    # -- execution --------------------------------------------------------
    def apply(self, decisions: List[Dict[str, Any]], paused: bool = False) -> List[Dict[str, Any]]:
        applied: List[Dict[str, Any]] = []
        for decision in decisions:
            result = decision["result"]
            if result not in ("switched", "would-switch"):
                self._log(decision)
                continue
            if paused:
                decision["result"] = "paused"
                self._log(decision)
                continue
            if result == "would-switch":
                self._log(decision)
                applied.append(decision)
                continue
            try:
                self.client.put_proxy(decision["group"], decision["to"])
                self._self_switches[decision["group"]] = (decision["to"], time.time())
                self.store.log_event(
                    "info",
                    "已切换 %s：%s → %s（规则 %s）"
                    % (decision["group"], decision["from"], decision["to"], decision["ruleId"]),
                )
                if decision.get("cascade"):
                    cascade_target = self._cascade_target(decision)
                    if cascade_target:
                        self.client.put_proxy(decision["to"], cascade_target)
                        self._self_switches[decision["to"]] = (cascade_target, time.time())
            except Exception as exc:  # pragma: no cover - controller error path
                decision["result"] = "error"
                self.last_error = str(exc)
                self.store.log_event("error", "切换失败 %s → %s：%s" % (decision["group"], decision["to"], exc))
            self._log(decision)
            applied.append(decision)
        return applied

    def _cascade_target(self, decision: Dict[str, Any]) -> str:
        for candidate in self.last_decisions:
            if candidate.get("group") == decision.get("to") and candidate.get("to"):
                return candidate["to"]
        return ""

    def manual_switch(self, group: str, node: str, groups: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        self.client.put_proxy(group, node)
        self._self_switches[group] = (node, time.time())
        decision = {
            "ts": int(time.time()),
            "trigger": "manual",
            "ruleId": "",
            "ruleName": "手动切换",
            "group": group,
            "from": (groups.get(group) or {}).get("now", ""),
            "to": node,
            "result": "switched",
            "dryRun": False,
            "reasons": [{"note": "面板手动切换"}],
            "candidates": [],
        }
        self._log(decision)
        return decision

    def _log(self, decision: Dict[str, Any]) -> None:
        try:
            self.store.log_switch(
                trigger=decision.get("trigger", "tick"),
                group=decision.get("group", ""),
                from_node=decision.get("from", ""),
                to_node=decision.get("to", ""),
                result=decision.get("result", ""),
                rule_id=decision.get("ruleId", ""),
                rule_name=decision.get("ruleName", ""),
                cascade=bool(decision.get("cascade")),
                dry_run=bool(decision.get("dryRun")),
                reasons=decision.get("reasons", []),
                candidates=decision.get("candidates", []),
            )
        except Exception:  # pragma: no cover - logging must never break a tick
            pass
