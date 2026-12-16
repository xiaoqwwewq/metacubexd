"""Metric collection: kernel latency history -> node / group / provider metrics.

Data sources (all read-only):
  * ``/providers/proxies`` — per-node ``history[]`` + ``alive``, per-provider info
  * ``/proxies``           — group structure (``all`` / ``now`` / ``fixed`` / ``type``)
  * ``/connections``       — traffic and per-group connection counts (traffic.py)
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import scoring

BUILTIN = scoring.BUILTIN_PROXY_NAMES


def parse_iso(ts: str) -> float:
    """Parse mihomo's RFC3339 timestamps (nanosecond precision, trailing Z)."""
    if not ts:
        return 0.0
    raw = ts.strip()
    if raw.endswith("Z"):
        raw = raw[:-1]
    if "." in raw:
        base, frac = raw.split(".", 1)
        frac = (frac + "000000")[:6]
    else:
        base, frac = raw, "000000"
    try:
        dt = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return 0.0
    return dt.timestamp() + int(frac) / 1_000_000.0


def _in_window(history: Iterable[Dict[str, Any]], window_minutes: int) -> List[Optional[float]]:
    cutoff = time.time() - window_minutes * 60
    kept: List[Tuple[float, Optional[float]]] = []
    for entry in history or []:
        ts = parse_iso(str(entry.get("time", ""))) or 0.0
        if ts and ts < cutoff:
            continue
        delay = entry.get("delay")
        kept.append((ts, float(delay) if isinstance(delay, (int, float)) else None))
    kept.sort(key=lambda item: item[0])
    return [delay for _, delay in kept]


class Collector:
    """Turns raw controller payloads into the snapshot served by the API."""

    def __init__(self, cfg: Dict[str, Any], store: Any):
        self.cfg = cfg
        self.store = store
        self._prev_provider_nodes: Dict[str, Set[str]] = {}
        self.last_error: str = ""
        self.last_poll_at: float = 0.0

    # -- nodes -----------------------------------------------------------
    @staticmethod
    def _unwrap(payload: Dict[str, Any], key: str) -> Dict[str, Any]:
        """Accept both the controller envelope ({"providers": {...}}) and the map."""
        if isinstance(payload, dict) and isinstance(payload.get(key), dict):
            return payload[key]
        return payload or {}

    def build_nodes(self, providers_payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
        providers_payload = self._unwrap(providers_payload, "providers")
        nodes: List[Dict[str, Any]] = []
        node_map: Dict[str, Dict[str, Any]] = {}
        providers: List[Dict[str, Any]] = []
        window = int(self.cfg.get("window_minutes", 30))

        for provider_name, provider in (providers_payload or {}).items():
            if provider.get("vehicleType") == "Compatible":
                continue
            members = provider.get("proxies") or []
            available = 0
            scores: List[int] = []
            for member in members:
                name = member.get("name") or ""
                if not name or name == "COMPATIBLE":
                    continue
                delays = _in_window(member.get("history") or [], window)
                summary = scoring.summarize_samples(delays)
                alive = bool(member.get("alive"))
                if alive:
                    available += 1
                if summary["ok"] >= int(self.cfg.get("min_samples", 2)):
                    scores.append(summary["score"])
                node = {
                    "name": name,
                    "provider": provider.get("name") or provider_name,
                    "type": member.get("type") or "",
                    "alive": alive,
                    "source": "kernel",
                    "sampledAt": int(time.time()),
                    **summary,
                }
                nodes.append(node)
                node_map[name] = node
            providers.append(
                {
                    "name": provider.get("name") or provider_name,
                    "nodes": len([m for m in members if m.get("name") not in ("", "COMPATIBLE")]),
                    "available": available,
                    "qualified": sum(
                        1
                        for n in nodes
                        if n["provider"] == (provider.get("name") or provider_name)
                        and n["alive"]
                        and n["score"] >= int(self.cfg.get("qualified_score", 70))
                        and n["samples"] >= int(self.cfg.get("min_samples", 2))
                    ),
                    "bestScore": max(scores) if scores else 0,
                    "avgScore": int(round(sum(scores) / len(scores))) if scores else 0,
                    "updatedAt": provider.get("updatedAt") or "",
                    "vehicleType": provider.get("vehicleType") or "",
                }
            )
        providers.sort(key=lambda p: p["name"])
        return nodes, node_map, providers

    # -- groups ----------------------------------------------------------
    @staticmethod
    def split_groups(proxies_payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        groups: Dict[str, Dict[str, Any]] = {}
        proxies_payload = Collector._unwrap(proxies_payload, "proxies")
        for name, proxy in (proxies_payload or {}).items():
            members = proxy.get("all")
            if isinstance(members, list) and members:
                groups[name] = {
                    "name": name,
                    "type": proxy.get("type") or "",
                    "now": proxy.get("now") or "",
                    "fixed": proxy.get("fixed") or "",
                    "members": list(dict.fromkeys(members)),
                    "hidden": bool(proxy.get("hidden")),
                    "testUrl": proxy.get("testUrl") or "",
                }
        return groups

    @staticmethod
    def resolve_leaves(
        name: str,
        groups: Dict[str, Dict[str, Any]],
        seen: Optional[Set[str]] = None,
        depth: int = 0,
    ) -> List[str]:
        """Expand a group into leaf member names, guarding against cycles."""
        seen = set() if seen is None else seen
        if name in seen or depth > 8:
            return []
        seen.add(name)
        leaves: List[str] = []
        for member in groups.get(name, {}).get("members", []):
            if member in groups:
                for leaf in Collector.resolve_leaves(member, groups, seen, depth + 1):
                    if leaf not in leaves:
                        leaves.append(leaf)
            elif member not in leaves:
                leaves.append(member)
        return leaves

    def build_groups(
        self,
        groups: Dict[str, Dict[str, Any]],
        node_map: Dict[str, Dict[str, Any]],
        group_traffic: Optional[Dict[str, Dict[str, int]]] = None,
        group_conns: Optional[Dict[str, int]] = None,
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        min_samples = int(self.cfg.get("min_samples", 2))
        threshold = int(self.cfg.get("qualified_score", 70))
        for name, group in groups.items():
            leaves = self.resolve_leaves(name, groups)
            real = [leaf for leaf in leaves if leaf not in BUILTIN]
            nested = [m for m in group["members"] if m in groups]
            # A group whose DIRECT members are only sub-groups / builtins is a
            # "follow" group (e.g. business routing groups that just forward to
            # the upstream selector). It has no node of its own to switch to.
            direct_real = [
                m for m in group["members"] if m not in groups and m not in BUILTIN
            ]
            follow = not direct_real
            rankable = (
                []
                if follow
                else [
                    node_map[leaf]
                    for leaf in real
                    if leaf in node_map
                    and node_map[leaf]["samples"] >= min_samples
                    and node_map[leaf]["score"] > 0
                ]
            )
            rankable.sort(key=lambda n: n["score"], reverse=True)
            best = rankable[0] if rankable else None
            available = 0 if follow else sum(1 for leaf in real if node_map.get(leaf, {}).get("alive"))
            qualified = (
                0
                if follow
                else sum(
                    1
                    for leaf in real
                    if node_map.get(leaf, {}).get("alive")
                    and node_map.get(leaf, {}).get("score", 0) >= threshold
                    and node_map.get(leaf, {}).get("samples", 0) >= min_samples
                )
            )
            if len(group["members"]) < 2:
                status = "empty"
            elif follow:
                status = "builtin-only"
            else:
                status = "ok"
            traffic = self._normalize_traffic((group_traffic or {}).get(name), real, node_map)
            out.append(
                {
                    "name": name,
                    "type": group["type"],
                    "now": group["now"],
                    "fixed": group["fixed"],
                    "hidden": group["hidden"],
                    "memberCount": len(group["members"]),
                    "members": group["members"],
                    "nestedCount": len(nested),
                    "leafCount": len(real),
                    "bestLeaf": best["name"] if best else "",
                    "bestScore": best["score"] if best else 0,
                    "avgScore": int(round(sum(n["score"] for n in rankable) / len(rankable))) if rankable else 0,
                    "availableCount": available,
                    "qualifiedCount": qualified,
                    "connectionCount": int((group_conns or {}).get(name, 0)),
                    "trafficToday": int(traffic.get("up", 0) + traffic.get("down", 0)),
                    "timedOut": False,
                    # follow = the group only forwards to other groups / builtins,
                    # so it has no node of its own to switch to.
                    "mode": "follow" if follow else "switchable",
                    "role": "excluded" if name == "GLOBAL" else ("follow" if follow else "candidate"),
                    "status": status,
                }
            )
        out.sort(key=lambda g: (-g["bestScore"], g["name"]))
        return out

    @staticmethod
    def _normalize_traffic(
        value: Any,
        leaves: List[str],
        node_map: Dict[str, Dict[str, Any]],
    ) -> Dict[str, int]:
        """Traffic may arrive as {up, down}, a (up, down) pair or nothing."""
        if isinstance(value, dict):
            return {"up": int(value.get("up", 0) or 0), "down": int(value.get("down", 0) or 0)}
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            return {"up": int(value[0] or 0), "down": int(value[1] or 0)}
        return Collector._sum_leaf_traffic(leaves, node_map)

    @staticmethod
    def _sum_leaf_traffic(leaves: List[str], node_map: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
        up = down = 0
        for leaf in leaves:
            node = node_map.get(leaf) or {}
            up += int(node.get("trafficTodayUp") or 0)
            down += int(node.get("trafficTodayDown") or 0)
        return {"up": up, "down": down}

    # -- change detection ------------------------------------------------
    def detect_provider_changes(self, providers: List[Dict[str, Any]], nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        current: Dict[str, Set[str]] = {}
        for node in nodes:
            current.setdefault(node["provider"], set()).add(node["name"])
        changes: List[Dict[str, Any]] = []
        for provider, names in current.items():
            previous = self._prev_provider_nodes.get(provider)
            if previous is None:
                self._prev_provider_nodes[provider] = names
                continue
            added = names - previous
            removed = previous - names
            if not added and not removed:
                continue
            change = {
                "provider": provider,
                "added": len(added),
                "removed": len(removed),
                "renamed": 0,
                "previous": len(previous),
                "current": len(names),
                "ratio": round(max(len(added), len(removed)) / max(1, len(previous)), 3),
            }
            changes.append(change)
            try:
                self.store.log_provider_change(provider, len(added), len(removed), 0, "node set changed")
            except Exception:  # pragma: no cover - store failure must not break polling
                pass
            self._prev_provider_nodes[provider] = names
        return changes
