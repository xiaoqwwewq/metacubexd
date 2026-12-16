"""Read-only HTTP API for the router engine (stdlib http.server).

M2 exposes metrics/diagnostics/traffic only. Rule editing and switching land in
M3; POST requests are rejected with 405 so nothing can mutate state yet.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional, Tuple

from .config import public_config


class EngineState:
    """Snapshot shared between the polling threads and the HTTP handler."""

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.started_at = time.time()
        self.snapshot: Dict[str, Any] = {
            "ts": 0,
            "nodes": [],
            "groups": [],
            "providers": [],
            "changes": [],
            "diagnostics": [],
        }
        self.traffic: Dict[str, Any] = {}
        self.last_error = ""
        self.last_poll_at = 0.0
        self.last_traffic_at = 0.0
        self.version = "0.1.0"
        self.store: Any = None

    def update(self, **kwargs: Any) -> None:
        with self.lock:
            self.snapshot.update(kwargs)
            self.snapshot["ts"] = int(time.time())

    def read(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "snapshot": dict(self.snapshot),
                "lastError": self.last_error,
                "lastPollAt": self.last_poll_at,
                "lastTrafficAt": self.last_traffic_at,
            }


def make_handler(state: EngineState, cfg: Dict[str, Any]) -> Callable[..., BaseHTTPRequestHandler]:
    token = str(cfg.get("token") or "")
    allow_origin = "*" if cfg.get("lan") else ""

    class Handler(BaseHTTPRequestHandler):
        server_version = "smartswitch/0.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # keep journald quiet
            return

        # -- helpers ---------------------------------------------------
        def _send(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if allow_origin:
                self.send_header("Access-Control-Allow-Origin", allow_origin)
                self.send_header("Access-Control-Allow-Headers", "X-Engine-Token, Content-Type")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):  # pragma: no cover
                pass

        def _authorized(self, query: Dict[str, str]) -> bool:
            if not token:
                return True
            header = self.headers.get("X-Engine-Token") or query.get("token") or ""
            return header == token

        # -- routes ----------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            if not self._authorized(query):
                self._send({"error": "unauthorized"}, 401)
                return
            snapshot = state.read()
            snap = snapshot["snapshot"]
            try:
                if path == "/api/health":
                    self._send(
                        {
                            "ok": not snapshot["lastError"],
                            "version": state.version,
                            "uptime": int(time.time() - state.started_at),
                            "lastPollAt": snapshot["lastPollAt"],
                            "lastTrafficAt": snapshot["lastTrafficAt"],
                            "lastError": snapshot["lastError"],
                            "dryRun": bool(cfg.get("dry_run", True)),
                            "paused": bool(cfg.get("paused")),
                            "lan": bool(cfg.get("lan")),
                            "mode": "read-only (M2)",
                        }
                    )
                    return
                if path == "/api/config":
                    self._send(public_config(cfg))
                    return
                if path == "/api/metrics/nodes":
                    nodes = snap.get("nodes", [])
                    provider = query.get("provider")
                    if provider:
                        nodes = [n for n in nodes if n.get("provider") == provider]
                    self._send({"ts": snap.get("ts", 0), "nodes": nodes})
                    return
                if path.startswith("/api/metrics/nodes/"):
                    name = urllib.parse.unquote(path[len("/api/metrics/nodes/") :])
                    history = state.store.node_history(name)
                    self._send({"name": name, "history": list(reversed(history))})
                    return
                if path == "/api/metrics/groups":
                    groups = snap.get("groups", [])
                    if query.get("scope") == "switchable":
                        groups = [g for g in groups if g.get("mode") == "switchable"]
                    self._send({"ts": snap.get("ts", 0), "groups": groups})
                    return
                if path.startswith("/api/metrics/groups/"):
                    name = urllib.parse.unquote(path[len("/api/metrics/groups/") :])
                    history = state.store.group_history(name)
                    self._send({"name": name, "history": list(reversed(history))})
                    return
                if path == "/api/metrics/providers":
                    self._send({"ts": snap.get("ts", 0), "providers": snap.get("providers", [])})
                    return
                if path == "/api/traffic":
                    self._send(_traffic(state, query))
                    return
                if path == "/api/diagnostics":
                    self._send({"ts": snap.get("ts", 0), "issues": snap.get("diagnostics", [])})
                    return
                if path == "/api/events":
                    limit = int(query.get("limit") or 100)
                    self._send(
                        {
                            "changes": state.store.provider_changes(limit),
                            "events": state.store.events(limit),
                        }
                    )
                    return
                self._send({"error": "not found", "path": path}, 404)
            except Exception as exc:  # pragma: no cover - defensive
                self._send({"error": str(exc)}, 500)

        def do_POST(self) -> None:  # noqa: N802
            self._send(
                {
                    "error": "read-only",
                    "detail": "M2 engine only collects metrics; rule editing and switching arrive with M3",
                },
                405,
            )

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            if allow_origin:
                self.send_header("Access-Control-Allow-Origin", allow_origin)
                self.send_header("Access-Control-Allow-Headers", "X-Engine-Token, Content-Type")
            self.end_headers()

    return Handler


def _traffic(state: EngineState, query: Dict[str, str]) -> Dict[str, Any]:
    kind = query.get("kind") or "node"
    granularity = query.get("granularity") or "hour"
    name = query.get("name") or ""
    limit = int(query.get("limit") or 288)
    if granularity == "minute":
        series = state.traffic.get("minute", {}).get(kind, {})
        return {"kind": kind, "granularity": "minute", "name": name, "series": series.get(name, [])}
    now = int(time.time())
    span = {"day": 86400, "week": 7 * 86400, "month": 30 * 86400}.get(granularity, 0)
    since = now - span if span else now - 90 * 86400
    rows = state.store.traffic_since(since, kind)
    if name:
        rows = [r for r in rows if r["name"] == name]
    totals = state.store.traffic_totals(since, kind)
    return {
        "kind": kind,
        "granularity": granularity,
        "since": since,
        "rows": rows[-limit:],
        "totals": totals,
        "live": {
            "todayByNode": state.traffic.get("todayByNode", {}),
            "todayByGroup": state.traffic.get("todayByGroup", {}),
            "todayTotals": state.traffic.get("todayTotals", [0, 0]),
            "monthTotals": state.traffic.get("monthTotals", [0, 0]),
            "unattributed": state.traffic.get("unattributed", [0, 0]),
        },
    }


class EngineServer:
    def __init__(self, state: EngineState, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.state = state
        host = str(cfg.get("listen_host") or "127.0.0.1")
        port = int(cfg.get("listen_port") or 9095)
        self.httpd = ThreadingHTTPServer((host, port), make_handler(state, cfg))
        self.httpd.daemon_threads = True
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="api", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
