"""Rule model, validation and persistence (M3).

A rule binds one controlled group to a candidate pool and decides when to move
the group's selection. It is deliberately declarative so the dashboard can edit
the same JSON the engine evaluates.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

RULES_FILE = "rules.json"
BACKUP_KEEP = 10

OPS = (">=", "<=", ">", "<", "==", "!=")


def default_rules() -> List[Dict[str, Any]]:
    """The first-run policy: only the top-level selector is controlled.

    Candidates are the url-test groups; manual groups are reachable only through
    the config-order fallback. Everything runs in dry-run until confirmed.
    """
    return [
        {
            "id": "top-exit",
            "name": "总出口选自动组",
            "enabled": True,
            "priority": 10,
            "scope": {"groups": ["🚀 节点选择"], "types": ["Selector"], "mode": "switchable"},
            "pool": [
                {"member": "🔄 所有自动", "weight": 100, "minScore": 70, "minAvailable": 3},
                {"member": "🔄 机场高级节点自动", "weight": 90, "minScore": 70, "minAvailable": 2},
                {"member": "auto-openai-jc", "weight": 80, "minScore": 65, "minAvailable": 2},
                {"member": "auto-openai-cf", "weight": 80, "minScore": 65, "minAvailable": 2},
            ],
            "hardGates": [],
            "when": {"op": "AND", "children": []},
            "action": {"type": "bestOfGroup", "cascade": False},
            "cooldownSec": 1800,
            "minDwellSec": 3600,
            "hysteresis": 8,
            "manualFreezeHours": 6,
            "fallback": "config-order",
            "notify": False,
        }
    ]


def normalize_rule(raw: Dict[str, Any], index: int = 0) -> Dict[str, Any]:
    rule = {
        "id": str(raw.get("id") or "rule-%d" % (index + 1)),
        "name": str(raw.get("name") or rule_id_to_name(raw.get("id"))),
        "enabled": bool(raw.get("enabled", True)),
        "priority": int(raw.get("priority", 100)),
        "scope": {
            "groups": [str(g) for g in (raw.get("scope") or {}).get("groups", [])],
            "types": [str(t) for t in (raw.get("scope") or {}).get("types", [])],
            "mode": str((raw.get("scope") or {}).get("mode") or "switchable"),
        },
        "pool": [],
        "hardGates": [normalize_condition(c) for c in raw.get("hardGates") or []],
        "when": normalize_when(raw.get("when")),
        "action": {
            "type": str((raw.get("action") or {}).get("type") or "bestOfGroup"),
            "cascade": bool((raw.get("action") or {}).get("cascade", False)),
        },
        "cooldownSec": int(raw.get("cooldownSec", 1800)),
        "minDwellSec": int(raw.get("minDwellSec", 3600)),
        "hysteresis": float(raw.get("hysteresis", 0)),
        "manualFreezeHours": float(raw.get("manualFreezeHours", 6)),
        "fallback": str(raw.get("fallback") or "config-order"),
        "notify": bool(raw.get("notify", False)),
    }
    for item in raw.get("pool") or []:
        rule["pool"].append(
            {
                "member": str(item.get("member") or ""),
                "weight": float(item.get("weight", 100)),
                "minScore": float(item.get("minScore", 0)),
                "minAvailable": int(item.get("minAvailable", 1)),
                "maxTrafficDay": int(item.get("maxTrafficDay", 0)),
                "maxTrafficMonth": int(item.get("maxTrafficMonth", 0)),
                "timeWindows": [str(w) for w in item.get("timeWindows") or []],
            }
        )
    return rule


def rule_id_to_name(rule_id: Any) -> str:
    return "规则 %s" % (rule_id or "?")


def normalize_condition(raw: Dict[str, Any]) -> Dict[str, Any]:
    op = str(raw.get("op") or ">=")
    if op not in OPS:
        op = ">="
    return {
        "metric": str(raw.get("metric") or "score"),
        "op": op,
        "value": float(raw.get("value", 0)),
    }


def normalize_when(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {"op": "AND", "children": []}
    op = str(raw.get("op") or "AND").upper()
    children = raw.get("children")
    if not isinstance(children, list):
        if raw.get("metric"):
            return {"op": "AND", "children": [normalize_condition(raw)]}
        return {"op": op if op in ("AND", "OR") else "AND", "children": []}
    return {
        "op": op if op in ("AND", "OR") else "AND",
        "children": [normalize_when(child) if child.get("children") else normalize_condition(child) for child in children],
    }


def condition_ok(cond: Dict[str, Any], metrics: Dict[str, Any]) -> bool:
    value = metrics.get(cond["metric"])
    if value is None:
        return False
    try:
        left, right = float(value), float(cond["value"])
    except (TypeError, ValueError):
        return False
    return {
        ">=": left >= right,
        "<=": left <= right,
        ">": left > right,
        "<": left < right,
        "==": left == right,
        "!=": left != right,
    }[cond["op"]]


def conditions_ok(node: Dict[str, Any], metrics: Dict[str, Any]) -> Tuple[bool, List[Dict[str, Any]]]:
    """Evaluate an AND/OR tree; returns (ok, per-condition trace)."""
    trace: List[Dict[str, Any]] = []

    def walk(item: Dict[str, Any]) -> bool:
        if item.get("children") is not None:
            results = [walk(child) for child in item.get("children") or []]
            ok = all(results) if item.get("op") == "AND" else any(results)
            trace.append({"op": item.get("op"), "ok": ok})
            return ok
        ok = condition_ok(item, metrics)
        trace.append(
            {
                "metric": item.get("metric"),
                "op": item.get("op"),
                "value": item.get("value"),
                "actual": metrics.get(item.get("metric")),
                "ok": ok,
            }
        )
        return ok

    return walk(node or {"children": []}), trace


def in_windows(windows: List[str], now: Optional[time.struct_time] = None) -> bool:
    """``["22:00-08:00"]`` wraps midnight; empty list means always allowed."""
    if not windows:
        return True
    now = now or time.localtime()
    minutes = now.tm_hour * 60 + now.tm_min
    for window in windows:
        try:
            start_s, end_s = window.split("-", 1)
            sh, sm = [int(x) for x in start_s.split(":")]
            eh, em = [int(x) for x in end_s.split(":")]
        except ValueError:
            continue
        start, end = sh * 60 + sm, eh * 60 + em
        if start <= end:
            if start <= minutes <= end:
                return True
        elif minutes >= start or minutes <= end:
            return True
    return False


def validate_rules(rules: List[Dict[str, Any]], groups: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    seen_ids = set()
    for rule in rules:
        rid = rule.get("id")
        if rid in seen_ids:
            errors.append("重复的规则 id：%s" % rid)
        seen_ids.add(rid)
        if not (rule.get("scope") or {}).get("groups"):
            errors.append("规则 %s 没有指定受控组" % rid)
            continue
        for group_name in rule["scope"]["groups"]:
            if group_name not in groups:
                errors.append("规则 %s 引用了不存在的组：%s" % (rid, group_name))
                continue
            members = set(groups[group_name].get("members") or [])
            for item in rule.get("pool") or []:
                member = item.get("member")
                if not member:
                    errors.append("规则 %s 的候选池有空成员" % rid)
                elif member not in members:
                    errors.append(
                        "规则 %s 的候选 %s 不在组 %s 的成员里（需先在 config.yaml 的 proxies: 加入该成员）"
                        % (rid, member, group_name)
                    )
        if (rule.get("action") or {}).get("type") not in ("bestOfGroup", "keep"):
            errors.append("规则 %s 的 action.type 不支持：%s" % (rid, (rule.get("action") or {}).get("type")))
    return errors


def load_rules(path: str) -> Tuple[List[Dict[str, Any]], bool]:
    """Return (rules, created). ``created`` is True when defaults were written."""
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            rules = data.get("rules") if isinstance(data, dict) else data
            if isinstance(rules, list):
                return [normalize_rule(r, i) for i, r in enumerate(rules)], False
        except (ValueError, OSError):
            pass
    rules = [normalize_rule(r, i) for i, r in enumerate(default_rules())]
    save_rules(path, rules)
    return rules, True


def save_rules(path: str, rules: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if os.path.isfile(path):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, "%s.bak-%s" % (path, stamp))
        backups = sorted(
            [p for p in os.listdir(os.path.dirname(path)) if p.startswith(os.path.basename(path) + ".bak-")]
        )
        for old in backups[:-BACKUP_KEEP]:
            try:
                os.remove(os.path.join(os.path.dirname(path), old))
            except OSError:
                pass
    payload = {"version": 1, "updatedAt": int(time.time()), "rules": rules}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def copy_rules(rules: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return copy.deepcopy(rules)
