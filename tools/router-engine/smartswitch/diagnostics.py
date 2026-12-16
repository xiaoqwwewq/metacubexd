"""Configuration diagnostics — report only, never edit the user's config."""

from __future__ import annotations

from typing import Any, Dict, List

BUILTIN = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL"}


def diagnose(
    snapshot: Dict[str, Any],
    changes: List[Dict[str, Any]],
    controller_ok: bool,
    last_error: str = "",
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []

    def add(level: str, code: str, subject: str, symptom: str, impact: str, suggestion: str) -> None:
        issues.append(
            {
                "level": level,
                "code": code,
                "subject": subject,
                "symptom": symptom,
                "impact": impact,
                "suggestion": suggestion,
            }
        )

    if not controller_ok:
        add(
            "error",
            "controller-unreachable",
            "mihomo controller",
            last_error or "无法连接 external-controller",
            "引擎无法采集指标，也不会执行任何切换",
            "确认 mihomo 正在运行、端口 9090 未被占用、secret 配置正确",
        )

    for group in snapshot.get("groups", []):
        name = group["name"]
        if group["memberCount"] < 2:
            add(
                "warning",
                "group-single-member",
                name,
                "成员只有 %d 个" % group["memberCount"],
                "该组不会被选为候选（引擎要求至少 2 个成员）",
                "检查 `filter` / `exclude-filter` 正则是否匹配到了节点",
            )
        elif group.get("status") == "builtin-only":
            add(
                "info",
                "group-builtin-only",
                name,
                "成员全是内置策略或其他组（无自己的叶子节点）",
                "默认按 `follow` 处理，不参与自动切换",
                "如需让它参与，请把真实节点加入该组，并在面板把角色改为 candidate/controlled",
            )
        if group["type"] in ("URLTest", "Fallback", "LoadBalance") and group.get("fixed"):
            add(
                "warning",
                "group-pinned",
                name,
                "自动组被钉住（fixed=%s）" % group["fixed"],
                "内核不再自动择优，直到解除固定",
                "面板上点该组的「取消固定」，或等引擎按规则处理",
            )

    for provider in snapshot.get("providers", []):
        total = provider["nodes"] or 0
        if total and provider["available"] / total < 0.5:
            add(
                "warning",
                "provider-low-availability",
                provider["name"],
                "可用节点 %d/%d（低于 50%%）" % (provider["available"], total),
                "该提供商的组级分数会被拉低，可能被规则排除",
                "检查订阅是否过期、健康检查是否全部失败",
            )

    for change in changes:
        if change.get("ratio", 0) > 0.3:
            add(
                "warning",
                "provider-node-set-changed",
                change["provider"],
                "节点集合变化 %d 个（新增 %d / 移除 %d）"
                % (change["ratio"] * 100, change["added"], change["removed"]),
                "节点级历史与流量会出现断档，提供商级聚合不受影响",
                "若为订阅刷新导致，无需处理；频繁发生请检查订阅脚本",
            )

    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda item: (order.get(item["level"], 9), item["subject"]))
    return issues
