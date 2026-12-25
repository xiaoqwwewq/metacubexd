"""Scoring primitives shared by engine.py and its mixin modules.

Moved verbatim out of engine.py so every mixin can use them without
importing engine.py (which would be circular).
"""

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
