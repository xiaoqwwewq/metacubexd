"""Cloudflare account usage (requests/day, quota, staleness).

Methods moved verbatim out of engine.py; behaviour unchanged.
"""

import time

from .cloudflare import fetch_account_usage, utc_day_window


class CfMixin:
    def _cf_cfg(self):
        return self.cfg.data.get("cloudflare") or {}

    def _cf_accounts(self):
        return [
            item
            for item in (self._cf_cfg().get("accounts") or [])
            if isinstance(item, dict)
        ]

    def _cf_account_key(self, account, index=0):
        return str(
            account.get("name")
            or account.get("id")
            or account.get("provider")
            or account.get("account_id")
            or ("cf%d" % index)
        )

    def _cf_loop(self):
        while not self._stop.is_set() and not self.cf_stop.is_set():
            try:
                self.refresh_cf_all()
            except Exception as exc:
                self.last_error = "cf: %s" % exc
            interval = max(30, int(self._cf_cfg().get("poll_seconds") or 300))
            self.cf_stop.wait(interval)

    def cf_refresh_account(self, key, account):
        cloud = self._cf_cfg()
        token = str(account.get("api_token") or "").strip()
        account_id = str(account.get("account_id") or "").strip()
        now = int(time.time())
        if not account_id or not token:
            self.db.cf_save_failure(
                key,
                account_id,
                "auth_failed",
                "缺少 Account ID 或 API Token",
                0,
                now,
            )
            return {"ok": False, "status": "auth_failed", "error": "缺少凭据"}
        try:
            retries = int(
                cloud.get("retry_times")
                if cloud.get("retry_times") is not None
                else 3
            )
        except (TypeError, ValueError):
            retries = 3
        result = fetch_account_usage(
            account_id,
            token,
            daily_limit=int(
                account.get("daily_limit")
                or cloud.get("daily_limit")
                or 100000
            ),
            timeout=float(cloud.get("timeout_sec") or 10),
            retries=retries,
            backoff=cloud.get("retry_backoff_sec") or [1, 2, 4],
        )
        if result.get("ok"):
            self.db.cf_save_success(key, result, now)
        else:
            self.db.cf_save_failure(
                key,
                account_id,
                result.get("status") or "error",
                result.get("error") or "",
                result.get("retry_count") or 0,
                now,
            )
        return result

    def refresh_cf_all(self):
        keys = []
        for index, account in enumerate(self._cf_accounts()):
            if account.get("enabled") is False:
                continue
            key = self._cf_account_key(account, index)
            try:
                self.cf_refresh_account(key, account)
            except Exception as exc:
                self.db.cf_save_failure(
                    key,
                    account.get("account_id", ""),
                    "error",
                    str(exc),
                    0,
                    int(time.time()),
                )
            keys.append(key)
        return keys

    def cf_test(self, account_id=None, api_token=None, account_key=None):
        cloud = self._cf_cfg()
        token = str(api_token or "").strip()
        acc_id = str(account_id or "").strip()
        limit = cloud.get("daily_limit") or 100000
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            if (account_key and key == account_key) or (
                account_id
                and str(account.get("account_id") or "") == str(account_id)
            ):
                acc_id = acc_id or str(account.get("account_id") or "")
                if not token:
                    token = str(account.get("api_token") or "")
                limit = account.get("daily_limit") or limit
                break
        try:
            retries = int(
                cloud.get("retry_times")
                if cloud.get("retry_times") is not None
                else 3
            )
        except (TypeError, ValueError):
            retries = 3
        return fetch_account_usage(
            acc_id,
            token,
            daily_limit=int(limit),
            timeout=float(cloud.get("timeout_sec") or 10),
            retries=retries,
            backoff=cloud.get("retry_backoff_sec") or [1, 2, 4],
        )

    def cf_status(self):
        cloud = self._cf_cfg()
        stats = self.db.cf_get_stats()
        now = int(time.time())
        stale_sec = max(1, int(cloud.get("stale_minutes") or 15)) * 60
        start_dt, end_dt, reset_dt = utc_day_window(now)
        out = []
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            st = stats.get(key) or {}
            enabled = account.get("enabled") is not False
            account_id = str(account.get("account_id") or "")
            token_configured = bool(account.get("api_token"))
            last_ok = int(st.get("last_success_at") or 0)
            age = (now - last_ok) if last_ok else None
            raw_status = str(st.get("status") or "")
            failures = int(st.get("consecutive_failures") or 0)
            if not enabled:
                status = "disabled"
            elif not account_id and not token_configured:
                status = "unconfigured"
            elif not account_id or not token_configured:
                status = "auth_failed"
            elif raw_status == "auth_failed":
                status = "auth_failed"
            elif not last_ok:
                status = "retry" if st.get("fetched_at") else "pending"
            elif age is not None and age > stale_sec:
                status = "stale"
            elif failures > 0:
                status = "retry"
            else:
                status = "ok"
            out.append(
                {
                    "name": key,
                    "account_id": account_id,
                    "providers": account.get("providers") or [],
                    "enabled": enabled,
                    "token_configured": token_configured,
                    "daily_limit": int(
                        account.get("daily_limit")
                        or cloud.get("daily_limit")
                        or 100000
                    ),
                    "requests": int(st.get("requests") or 0),
                    "errors": int(st.get("errors") or 0),
                    "subrequests": int(st.get("subrequests") or 0),
                    "used_pct": float(st.get("used_pct") or 0),
                    "remaining_pct": float(st.get("remaining_pct") or 100),
                    "status": status,
                    "stale": bool(
                        last_ok and age is not None and age > stale_sec
                    ),
                    "age_sec": age,
                    "last_error": st.get("last_error") or "",
                    "retry_count": int(st.get("retry_count") or 0),
                    "consecutive_failures": failures,
                    "fetched_at": int(st.get("fetched_at") or 0),
                    "last_success_at": last_ok,
                    "period_start": st.get("period_start")
                    or start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "period_end": st.get("period_end")
                    or end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "reset_at": int(reset_dt.timestamp()),
                }
            )
        return {
            "enabled": bool(cloud.get("enabled", True)),
            "poll_seconds": int(cloud.get("poll_seconds") or 300),
            "stale_minutes": int(cloud.get("stale_minutes") or 15),
            "daily_limit": int(cloud.get("daily_limit") or 100000),
            "retry_times": int(
                cloud.get("retry_times")
                if cloud.get("retry_times") is not None
                else 3
            ),
            "retry_backoff_sec": cloud.get("retry_backoff_sec") or [1, 2, 4],
            "updated_at": now,
            "accounts": out,
        }

    def _cf_provider_map(self):
        mapping = {}
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            for provider in account.get("providers") or []:
                mapping.setdefault(str(provider), []).append(key)
            if account.get("provider"):
                mapping.setdefault(str(account["provider"]), []).append(key)
            if account.get("name"):
                mapping.setdefault(str(account["name"]), []).append(key)
        return mapping

    def _cf_keys_for_nodes(self, nodes):
        provider_of = self.node_provider_map or self._node_provider_map()
        keys = []
        for index, account in enumerate(self._cf_accounts()):
            key = self._cf_account_key(account, index)
            providers = set(str(p) for p in (account.get("providers") or []))
            if account.get("provider"):
                providers.add(str(account["provider"]))
            if account.get("name"):
                providers.add(str(account["name"]))
            if any(provider_of.get(node) in providers for node in nodes):
                keys.append((key, account))
        return keys

    def _cf_rate_5m(self, account_key, now):
        try:
            rows = self.db.cf_history(
                account_key, since=now - 900, limit=2000
            )
        except Exception:
            return 0
        if not rows:
            return 0
        latest = rows[-1]
        target = now - 300
        base = rows[0]
        for row in rows:
            if int(row["ts"]) <= target:
                base = row
        delta = int(latest.get("requests") or 0) - int(
            base.get("requests") or 0
        )
        return max(0, delta)

    def cf_scope_summary(self, scope_type, scope_name):
        nodes = self.scope_nodes(scope_type, scope_name)
        pairs = self._cf_keys_for_nodes(nodes)
        if not pairs and scope_type == "provider":
            pmap = self._cf_provider_map()
            keys = pmap.get(scope_name) or []
            account_map = {
                self._cf_account_key(account, index): account
                for index, account in enumerate(self._cf_accounts())
            }
            pairs = [
                (key, account_map.get(key) or {}) for key in keys
            ]
        if not pairs:
            return None
        cloud = self._cf_cfg()
        stale_sec = max(1, int(cloud.get("stale_minutes") or 15)) * 60
        stats = self.db.cf_get_stats()
        now = int(time.time())
        ages = []
        valid = []
        stale_any = False
        for key, account in pairs:
            if account.get("enabled") is False:
                continue
            st = stats.get(key)
            if not st or not st.get("last_success_at"):
                stale_any = True
                continue
            age = now - int(st.get("last_success_at"))
            ages.append(age)
            if age > stale_sec or st.get("status") == "auth_failed":
                stale_any = True
                continue
            valid.append((key, st))
        if not valid:
            return {
                "fresh": 0,
                "age_sec": max(ages) if ages else None,
                "requests": None,
                "errors": None,
                "subrequests": None,
                "used_pct": None,
                "remaining_pct": None,
                "rate_5m": None,
            }
        return {
            "fresh": 0 if stale_any else 1,
            "age_sec": max(ages) if ages else None,
            "requests": sum(int(st.get("requests") or 0) for _k, st in valid),
            "errors": sum(int(st.get("errors") or 0) for _k, st in valid),
            "subrequests": sum(
                int(st.get("subrequests") or 0) for _k, st in valid
            ),
            "used_pct": max(float(st.get("used_pct") or 0) for _k, st in valid),
            "remaining_pct": min(
                float(st.get("remaining_pct") or 0) for _k, st in valid
            ),
            "rate_5m": sum(self._cf_rate_5m(key, now) for key, _st in valid),
        }
