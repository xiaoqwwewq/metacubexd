import datetime
import json
import random
import time
import urllib.error
import urllib.request

GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"

QUERY = """query($accountTag:String!,$start:Time!,$end:Time!){
  viewer {
    accounts(filter:{accountTag:$accountTag}) {
      workersInvocationsAdaptive(
        filter:{datetime_geq:$start, datetime_leq:$end}, limit: 1
      ) {
        sum { requests errors subrequests }
      }
    }
  }
}"""


def utc_day_window(now_ts=None):
    now = datetime.datetime.fromtimestamp(
        now_ts or time.time(), tz=datetime.timezone.utc
    )
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = now
    reset = start + datetime.timedelta(days=1)
    return start, end, reset


def _fmt(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_account_usage(
    account_id,
    token,
    daily_limit=100000,
    timeout=10,
    retries=3,
    backoff=(1, 2, 4),
):
    """Read-only Cloudflare account request total for the current UTC day."""
    result = {
        "ok": False,
        "status": "network_error",
        "error": "",
        "requests": 0,
        "errors": 0,
        "subrequests": 0,
        "daily_limit": int(daily_limit or 100000),
        "used_pct": 0.0,
        "remaining_pct": 100.0,
    }
    if not account_id or not token:
        result["status"] = "auth_failed"
        result["error"] = "缺少 Account ID 或 API Token"
        return result
    start_dt, end_dt, reset_dt = utc_day_window()
    start_s = _fmt(start_dt)
    end_s = _fmt(end_dt)
    result["period_start"] = start_s
    result["period_end"] = end_s
    result["reset_at"] = int(reset_dt.timestamp())
    result["account_id"] = account_id
    payload = json.dumps(
        {
            "query": QUERY,
            "variables": {
                "accountTag": account_id,
                "start": start_s,
                "end": end_s,
            },
        }
    ).encode("utf-8")
    attempts = max(0, int(retries))
    last_status = "network_error"
    last_error = ""
    used_attempts = 0
    for attempt in range(attempts + 1):
        used_attempts = attempt
        result["retry_count"] = attempt
        try:
            req = urllib.request.Request(
                GRAPHQL_URL,
                data=payload,
                method="POST",
                headers={
                    "Authorization": "Bearer " + token,
                    "Content-Type": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw)
            if data.get("errors"):
                messages = "; ".join(
                    str(item.get("message") or item)
                    for item in data.get("errors") or []
                )
                lowered = messages.lower()
                if "not authorized" in lowered or "authentication" in lowered:
                    result["status"] = "auth_failed"
                    result["error"] = messages[:400]
                    return result
                last_status = "graphql_error"
                last_error = messages[:400]
            else:
                viewer = (data.get("data") or {}).get("viewer") or {}
                accounts = viewer.get("accounts") or []
                if not accounts:
                    result["status"] = "invalid_account"
                    result["error"] = "找不到该 Account，或 Token 无权访问"
                    return result
                rows = accounts[0].get("workersInvocationsAdaptive") or []
                sums = {"requests": 0, "errors": 0, "subrequests": 0}
                for row in rows:
                    total = row.get("sum") or {}
                    sums["requests"] += int(total.get("requests") or 0)
                    sums["errors"] += int(total.get("errors") or 0)
                    sums["subrequests"] += int(total.get("subrequests") or 0)
                limit = max(1, int(daily_limit or 100000))
                requests = sums["requests"]
                used = round(100.0 * requests / limit, 2)
                result.update(
                    {
                        "ok": True,
                        "status": "ok",
                        "error": "",
                        "requests": requests,
                        "errors": sums["errors"],
                        "subrequests": sums["subrequests"],
                        "used_pct": used,
                        "remaining_pct": round(max(0.0, 100.0 - used), 2),
                        "retry_count": attempt,
                    }
                )
                return result
        except urllib.error.HTTPError as exc:
            used_attempts = attempt
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            if exc.code in (401, 403):
                result["status"] = "auth_failed"
                result["error"] = "HTTP %s: %s" % (exc.code, body or exc.reason)
                result["retry_count"] = attempt
                return result
            if exc.code == 429:
                last_status = "rate_limited"
                last_error = "HTTP 429: CF API 请求过于频繁"
            else:
                last_status = "http_error"
                last_error = "HTTP %s: %s" % (exc.code, body or exc.reason)
        except Exception as exc:
            used_attempts = attempt
            last_status = "network_error"
            last_error = "%s: %s" % (type(exc).__name__, exc)
        if attempt < attempts:
            delay = backoff[min(attempt, len(backoff) - 1)] if backoff else 1
            try:
                delay = float(delay) + random.uniform(0, 0.2)
            except (TypeError, ValueError):
                delay = 1.0
            time.sleep(max(0.1, delay))
    result["status"] = last_status
    result["error"] = last_error[:400]
    result["retry_count"] = used_attempts
    return result
