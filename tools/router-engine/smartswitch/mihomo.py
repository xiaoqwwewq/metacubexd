"""Minimal read-only mihomo external-controller client (stdlib only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional


class MihomoError(RuntimeError):
    pass


class MihomoClient:
    def __init__(self, base: str, secret: str = "", timeout: float = 10.0):
        self.base = base.rstrip("/")
        self.secret = secret
        self.timeout = timeout

    def _get(self, path: str) -> Any:
        req = urllib.request.Request(self.base + path, method="GET")
        if self.secret:
            req.add_header("Authorization", "Bearer " + self.secret)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:  # pragma: no cover - net error path
            raise MihomoError("HTTP %s for %s" % (exc.code, path)) from exc
        except Exception as exc:  # pragma: no cover - net error path
            raise MihomoError("request failed for %s: %s" % (path, exc)) from exc
        try:
            return json.loads(body)
        except ValueError as exc:
            raise MihomoError("invalid JSON from %s" % path) from exc

    def version(self) -> Dict[str, Any]:
        return self._get("/version")

    def proxies(self) -> Dict[str, Any]:
        return self._get("/proxies")

    def providers(self) -> Dict[str, Any]:
        return self._get("/providers/proxies")

    def connections(self) -> Dict[str, Any]:
        return self._get("/connections")

    def put_proxy(self, group: str, name: str) -> None:
        """Select ``name`` inside ``group`` (mihomo PUT /proxies/{group}).

        This is the only mutating call the engine ever makes. It changes runtime
        state only; mihomo's config.yaml is never rewritten.
        """
        body = json.dumps({"name": name}).encode("utf-8")
        url = self.base + "/proxies/" + url_quote(group)
        req = urllib.request.Request(url, data=body, method="PUT")
        req.add_header("Content-Type", "application/json")
        if self.secret:
            req.add_header("Authorization", "Bearer " + self.secret)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                resp.read()
        except urllib.error.HTTPError as exc:  # pragma: no cover
            raise MihomoError("HTTP %s selecting %s in %s" % (exc.code, name, group)) from exc
        except Exception as exc:  # pragma: no cover
            raise MihomoError("select failed for %s in %s: %s" % (name, group, exc)) from exc


def url_quote(name: str) -> str:
    return urllib.parse.quote(name, safe="")


def build_url(base: str, path: str) -> str:
    return base.rstrip("/") + path


def get_json(url: str, timeout: float = 10.0, headers: Optional[Dict[str, str]] = None) -> Any:
    req = urllib.request.Request(url, method="GET")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))
