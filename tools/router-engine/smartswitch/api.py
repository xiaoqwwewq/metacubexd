"""HTTP API for the router engine (stdlib http.server).

Read endpoints expose metrics/logs/rules; control endpoints are limited to:
  PUT  rules                (validated against the live group structure)
  POST /api/switch          (manual switch, always logged)
  POST /api/dryrun          (toggle dry-run)
  POST /api/pause|resume    (emergency stop)
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional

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
        self.decisions: list = []
        self.last_decision_at = 0.0
        self.last_error = ""
        self.last_poll_at = 0.0
        self.last_traffic_at = 0.0
        self.version = "0.2.0"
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
                "decisions": list(self.decisions),
                "lastDecisionAt": self.last_decision_at,
            }


def make_handler(
    state: EngineState,
    cfg: Dict[str, Any],
    switcher: Any = None,
    persist_state: Optional[Callable[[], None]] = None,
) -> Callable[..., BaseHTTPRequestHandler]:
    token = str(cfg.get("token") or "")
    allow_origin = "*" if cfg.get("lan") else ""
    ui_dir = os.path.abspath(str(cfg.get("ui_dir") or os.path.join(cfg.get("data_dir", ""), "ui")))

    class Handler(BaseHTTPRequestHandler):
        server_version = "smartswitch/0.2"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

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

        def _json_body(self) -> Any:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            raw = self.rfile.read(length) if length else b""
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8", "replace"))

        # -- GET --------------------------------------------------------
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
                            "lastDecisionAt": snapshot["lastDecisionAt"],
                            "lastError": snapshot["lastError"],
                            "dryRun": bool(cfg.get("dry_run", True)),
                            "paused": bool(cfg.get("paused")),
                            "lan": bool(cfg.get("lan")),
                            "rules": len(getattr(switcher, "rules", []) or []),
                            "ui": os.path.isdir(ui_dir),
                            "mode": "control (M3)",
                        }
                    )
                    return
                if path == "/api/config":
                    self._send(public_config(cfg))
                    return
                if path == "/api/rules":
                    self._send({"rules": getattr(switcher, "rules", [])})
                    return
                if path == "/api/decisions":
                    self._send({"ts": snapshot["lastDecisionAt"], "decisions": snapshot["decisions"]})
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
                if path == "/api/logs":
                    dry = query.get("dryRun")
                    dry_flag = None if dry in (None, "", "all") else dry in ("1", "true", "yes")
                    now = int(time.time())
                    since = int(query.get("since") or 0)
                    if not since and query.get("granularity"):
                        span = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}.get(
                            query.get("granularity"), 0
                        )
                        since = now - span
                    logs = state.store.switch_logs(
                        limit=int(query.get("limit") or 100),
                        group=query.get("group") or "",
                        dry_run=dry_flag,
                        since=since,
                    )
                    counts = state.store.switch_counts(now - 86400)
                    self._send({"logs": logs, "todayCounts": counts})
                    return
                # static UI (the built panel is served on the engine port so
                # phase A needs no change to mihomo's external-ui)
                if not path.startswith("/api"):
                    self._serve_static(ui_dir, path)
                    return
                self._send({"error": "not found", "path": path}, 404)
            except Exception as exc:  # pragma: no cover
                self._send({"error": str(exc)}, 500)

        def _serve_static(self, root: str, path: str) -> None:  # pragma: no cover - file serving
            if not os.path.isdir(root):
                self._send({"error": "ui not installed"}, 404)
                return
            rel = (path.lstrip("/") or "index.html").replace("\\", "/")
            if ".." in rel.split("/"):
                self._send({"error": "bad path"}, 400)
                return
            target = os.path.normpath(os.path.join(root, rel))
            if not (target == root or target.startswith(root + os.sep)):
                self._send({"error": "bad path"}, 400)
                return
            if os.path.isdir(target):
                target = os.path.join(target, "index.html")
            if not os.path.isfile(target) and "." not in os.path.basename(rel):
                target = os.path.join(root, "index.html")
            if not os.path.isfile(target):
                self._send({"error": "not found"}, 404)
                return
            ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
            try:
                if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
                    ctype += "; charset=utf-8"
                with open(target, "rb") as fh:
                    data = fh.read()
            except OSError:
                self._send({"error": "read failed"}, 500)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        # -- POST / PUT -------------------------------------------------
        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            if not self._authorized(query):
                self._send({"error": "unauthorized"}, 401)
                return
            try:
                body = self._json_body()
            except ValueError:
                self._send({"error": "invalid json"}, 400)
                return
            try:
                if path == "/api/dryrun":
                    cfg["dry_run"] = bool(body.get("enabled", True))
                    if persist_state:
                        persist_state()
                    self._send({"dryRun": cfg["dry_run"]})
                    return
                if path == "/api/pause":
                    cfg["paused"] = True
                    if persist_state:
                        persist_state()
                    self._send({"paused": True})
                    return
                if path == "/api/resume":
                    cfg["paused"] = False
                    if persist_state:
                        persist_state()
                    self._send({"paused": False})
                    return
                if path == "/api/rules/validate":
                    from . import rules as rules_mod

                    groups = {g["name"]: g for g in state.read()["snapshot"].get("groups", [])}
                    normalized = [
                        rules_mod.normalize_rule(r, i) for i, r in enumerate(body.get("rules", body if isinstance(body, list) else []))
                    ]
                    errors = rules_mod.validate_rules(normalized, groups)
                    self._send({"ok": not errors, "errors": errors})
                    return
                if path == "/api/rules":
                    if switcher is None:
                        self._send({"error": "switcher unavailable"}, 503)
                        return
                    rules = body.get("rules") if isinstance(body, dict) else body
                    groups = {g["name"]: g for g in state.read()["snapshot"].get("groups", [])}
                    errors = switcher.save(rules if isinstance(rules, list) else [], groups)
                    if errors:
                        self._send({"ok": False, "errors": errors}, 400)
                    else:
                        self._send({"ok": True, "rules": switcher.rules})
                    return
                if path == "/api/switch":
                    if switcher is None:
                        self._send({"error": "switcher unavailable"}, 503)
                        return
                    group = str(body.get("group") or "")
                    node = str(body.get("node") or "")
                    snap = state.read()["snapshot"]
                    groups = {g["name"]: g for g in snap.get("groups", [])}
                    if group not in groups:
                        self._send({"error": "unknown group"}, 400)
                        return
                    if node not in (groups[group].get("members") or []):
                        self._send({"error": "node is not a member of that group"}, 400)
                        return
                    decision = switcher.manual_switch(group, node, groups)
                    self._send({"ok": True, "decision": decision})
                    return
                self._send({"error": "not found", "path": path}, 404)
            except Exception as exc:  # pragma: no cover
                self._send({"error": str(exc)}, 500)

        def do_PUT(self) -> None:  # noqa: N802
            self.do_POST()

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            if allow_origin:
                self.send_header("Access-Control-Allow-Origin", allow_origin)
                self.send_header("Access-Control-Allow-Headers", "X-Engine-Token, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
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
    def __init__(self, state: EngineState, cfg: Dict[str, Any], switcher: Any = None, persist_state: Optional[Callable[[], None]] = None):
        self.cfg = cfg
        self.state = state
        host = str(cfg.get("listen_host") or "127.0.0.1")
        # `lan: true` is the switch that makes the panel reachable from other
        # devices, so it must also widen the bind address: keeping 127.0.0.1
        # while answering CORS would still refuse every remote connection.
        if cfg.get("lan") and host in ("127.0.0.1", "localhost"):
            host = "0.0.0.0"
        port = int(cfg.get("listen_port") or 9095)
        self.httpd = ThreadingHTTPServer((host, port), make_handler(state, cfg, switcher, persist_state))
        self.httpd.daemon_threads = True
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="api", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
