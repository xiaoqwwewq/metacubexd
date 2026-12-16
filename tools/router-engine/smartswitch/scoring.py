"""Node scoring — a Python port of packages/ui/utils/nodeScoring.ts.

Kept numerically identical to the dashboard so a "92" means the same thing in
both places. Built-in scheduling targets are excluded upstream before scoring.
"""

from __future__ import annotations

import math
from math import floor
from typing import Any, Dict, List, Optional, Sequence

BUILTIN_PROXY_NAMES = frozenset(
    ["DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL"]
)

# mihomo reports these for a timed-out / untested member.
FAILURE_DELAYS = frozenset([0, 5000, 5001])

DEFAULT_WEIGHTS = {"latency": 50, "stability": 30, "successRate": 20}


def _js_round(value: float) -> int:
    """Match JS Math.round (half up) instead of Python's banker's rounding."""
    return int(floor(value + 0.5))


def is_builtin(name: str) -> bool:
    return name in BUILTIN_PROXY_NAMES


def _valid(delays: Sequence[Optional[float]]) -> List[float]:
    return [d for d in delays if d is not None and d > 0 and d not in FAILURE_DELAYS]


def latency_score(delays: Sequence[Optional[float]]) -> int:
    valid = _valid(delays)
    if not valid:
        return 0
    avg = sum(valid) / len(valid)
    if avg <= 50:
        return 100
    if avg >= 5000:
        return 0
    lo, hi = math.log(50.0), math.log(5000.0)
    return _js_round(100 * (1 - (math.log(avg) - lo) / (hi - lo)))


def stability_score(delays: Sequence[Optional[float]]) -> int:
    valid = _valid(delays)
    if not valid:
        return 0
    if len(valid) < 2:
        return 50
    mean = sum(valid) / len(valid)
    variance = sum((d - mean) ** 2 for d in valid) / len(valid)
    cv = math.sqrt(variance) / mean
    if cv <= 0.1:
        return 100
    if cv >= 0.5:
        return 0
    return _js_round(100 * (1 - (cv - 0.1) / 0.4))


def success_rate_score(successes: int, total: int) -> int:
    if total <= 0:
        return 0
    return _js_round(successes * 100.0 / total)


def node_score(
    delays: Sequence[Optional[float]],
    weights: Optional[Dict[str, float]] = None,
) -> int:
    """Comprehensive 0-100 score from a list of delay samples (None = failed)."""
    if not delays:
        return 0
    w = dict(DEFAULT_WEIGHTS, **(weights or {}))
    total = w["latency"] + w["stability"] + w["successRate"]
    if total <= 0:
        return 0
    lat = latency_score(delays)
    stab = stability_score(delays)
    ok = sum(1 for d in delays if d is not None and d > 0 and d not in FAILURE_DELAYS)
    rate = success_rate_score(ok, len(delays))
    score = (
        lat * (w["latency"] / total)
        + stab * (w["stability"] / total)
        + rate * (w["successRate"] / total)
    )
    return _js_round(score)


def percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * fraction))))
    return float(ordered[index])


def summarize_samples(delays: Sequence[Optional[float]]) -> Dict[str, Any]:
    """Aggregates used by the metrics layer."""
    samples = len(delays)
    valid = _valid(delays)
    ok = len(valid)
    mean = sum(valid) / ok if ok else 0.0
    return {
        "samples": samples,
        "ok": ok,
        "successRate": success_rate_score(ok, samples) / 100.0,
        "delayAvg": round(mean, 1),
        "delayP95": round(percentile(valid, 0.95), 1),
        "stability": stability_score(delays) / 100.0,
        "score": node_score(delays),
        "confidence": "high" if ok >= 2 else ("low" if ok else "none"),
    }
