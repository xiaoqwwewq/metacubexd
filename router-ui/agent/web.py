import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .rules import METRICS, OPERATORS, validate_rule


def make_handler(engine, static_dir):
    class Handler(BaseHTTPRequestHandler):
        server_version = "router-ui/0.1"

        def log_message(self, fmt, *args):
            return

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            try:
                if path == "/api/health":
                    return self._json({"ok": True, "ts": int(time.time())})
                if path == "/api/status":
                    with engine.lock:
                        return self._json(engine.status())
                if path == "/api/groups":
                    with engine.lock:
                        return self._json(engine.group_summary())
                if path == "/api/nodes":
                    with engine.lock:
                        return self._json(engine.node_summary())
                if path == "/api/decisions":
                    limit = int((query.get("limit") or ["200"])[0])
                    group_name = (query.get("group") or [None])[0]
                    return self._json(engine.db.list_decisions(limit, group_name))
                if path == "/api/samples":
                    node = (query.get("node") or [None])[0]
                    nodes_raw = (query.get("nodes") or [None])[0]
                    since = int((query.get("since") or ["0"])[0])
                    limit = int((query.get("limit") or ["5000"])[0])
                    if nodes_raw:
                        nodes = [n for n in nodes_raw.split(",") if n]
                        return self._json(
                            engine.db.samples_series_multi(
                                nodes=nodes, since=since, limit=limit
                            )
                        )
                    return self._json(
                        engine.db.samples_series(node=node, since=since, limit=limit)
                    )
                if path == "/api/settings":
                    return self._json(engine.cfg.data)
                if path == "/api/sets":
                    with engine.lock:
                        return self._json(
                            {
                                "sets": engine.cfg.data.get("sets") or [],
                                "summary": engine.sets_summary(),
                            }
                        )
                if path == "/api/overview":
                    with engine.lock:
                        return self._json(
                            {
                                "groups": engine.group_summary(),
                                "sets": engine.sets_summary(),
                                "counts": {
                                    "groups": len(engine.groups()),
                                    "nodes": len(engine.all_node_map()),
                                    "sets": len(engine.cfg.data.get("sets") or []),
                                },
                            }
                        )
                if path == "/api/recommendations":
                    with engine.lock:
                        return self._json(engine.recommendations())
                if path == "/api/resources":
                    with engine.lock:
                        return self._json(engine.resource_status())
                if path == "/api/storage":
                    with engine.lock:
                        return self._json(engine.storage_info())
                if path == "/api/traffic":
                    scope_type = (query.get("scope_type") or ["kernel"])[0]
                    scope_name = (query.get("scope_name") or [""])[0]
                    period = (query.get("period") or ["today"])[0]
                    with engine.lock:
                        usage = engine.quota_usage(scope_type, scope_name, period)
                        nodes = engine.scope_nodes(scope_type, scope_name)
                        if period == "month":
                            quota = (engine.cfg.data.get("traffic_quotas") or {}).get(
                                engine.quota_key(scope_type, scope_name), {}
                            )
                            start, end = engine.month_window(
                                quota.get("reset_day", 1)
                            )
                        else:
                            import datetime as _dt

                            start = end = _dt.date.today().isoformat()
                        return self._json(
                            {
                                "usage": usage,
                                "series": engine.db.traffic_series(nodes, start, end),
                            }
                        )
                if path == "/api/metrics":
                    keys = list(query.get("key") or [])
                    for item in query.get("keys") or []:
                        keys.extend([k for k in item.split(",") if k])
                    since = int((query.get("since") or ["0"])[0])
                    limit = int((query.get("limit") or ["5000"])[0])
                    series = {
                        key: engine.db.metrics_series(key, since, limit)
                        for key in keys
                    }
                    return self._json({"series": series})
                if path == "/api/selections":
                    since = int((query.get("since") or ["0"])[0])
                    group_name = (query.get("group") or [None])[0]
                    limit = int((query.get("limit") or ["5000"])[0])
                    return self._json(
                        engine.db.selections_since(since, group_name, limit)
                    )
                if path == "/api/rules":
                    with engine.lock:
                        return self._json(
                            {
                                "rules": engine.cfg.data.get("rules") or [],
                                "metrics": METRICS,
                                "operators": OPERATORS,
                                "groups": sorted(engine.groups().keys()),
                                "group_enabled": {
                                    name: engine.group_enabled(name)
                                    for name in sorted(engine.groups().keys())
                                },
                                "providers": sorted(
                                    [
                                        name
                                        for name, provider in engine.providers.items()
                                        if provider.get("vehicleType") != "Compatible"
                                    ]
                                ),
                                "sets": [
                                    {
                                        "id": item.get("id"),
                                        "name": item.get("name") or item.get("id"),
                                    }
                                    for item in engine.cfg.data.get("sets") or []
                                ],
                                "priority_mode": engine.cfg.data.get(
                                    "rule_priority_mode", "per_target"
                                ),
                                "max_targets_per_round": engine.cfg.data.get(
                                    "max_targets_per_round", 2
                                ),
                                "preview_refresh_sec": (engine.cfg.data.get("ui") or {}).get(
                                    "rule_preview_refresh_sec", 15
                                ),
                            }
                        )
                if path == "/api/notify-log":
                    limit = int((query.get("limit") or ["200"])[0])
                    return self._json(engine.db.list_notify_log(limit))
                if path == "/api/providers":
                    return self._json(self._providers())
                if path in ("/", "/index.html"):
                    return self._static("index.html")
                return self._json({"error": "not found"}, 404)
            except Exception as exc:
                return self._json({"error": str(exc)}, 500)

        def _providers(self):
            out = []
            manual = engine.cfg.data.get("providers_manual") or {}
            for name, provider in engine.providers.items():
                if provider.get("vehicleType") == "Compatible":
                    continue
                snapshot = engine.db.get_provider_snapshot(name) or {}
                info = manual.get(name) or {}
                out.append(
                    {
                        "name": name,
                        "vehicleType": provider.get("vehicleType"),
                        "updated_at": provider.get("updatedAt", ""),
                        "nodes": len(provider.get("proxies") or []),
                        "diff": snapshot.get("diff", {}),
                        "manual": info,
                    }
                )
            return out

        def _static(self, name):
            path = os.path.join(static_dir, name)
            if not os.path.exists(path):
                return self._json({"error": "not found"}, 404)
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_json()
            try:
                if path == "/api/settings":
                    patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
                    if "mode" in patch and patch["mode"] not in ("off", "recommend", "switch"):
                        return self._json({"error": "invalid mode"}, 400)
                    db_patch = patch.get("database")
                    if isinstance(db_patch, dict) and db_patch.get("path"):
                        target = str(db_patch["path"]).strip()
                        parent = os.path.dirname(os.path.abspath(target))
                        try:
                            os.makedirs(parent, exist_ok=True)
                        except Exception as exc:
                            return self._json(
                                {"error": "数据库目录不可用: %s" % exc}, 400
                            )
                        if not os.access(parent, os.W_OK):
                            return self._json(
                                {"error": "数据库目录不可写: %s" % parent}, 400
                            )
                    if patch.get("reset_dry_run"):
                        patch = dict(patch)
                        patch.pop("reset_dry_run", None)
                        patch.setdefault("dry_run", {})["until"] = None
                    engine.cfg.update(patch)
                    if patch.get("mode") == "switch":
                        dry = engine.cfg.data.get("dry_run") or {}
                        if not dry.get("until") and int(dry.get("hours") or 0) > 0:
                            engine.cfg.update(
                                {
                                    "dry_run": {
                                        "until": int(time.time())
                                        + int(dry["hours"]) * 3600
                                    }
                                }
                            )
                    return self._json(engine.cfg.data)
                if path == "/api/manual-switch":
                    name = body.get("group")
                    if not name or name not in engine.groups():
                        return self._json({"error": "unknown group"}, 400)
                    now = int(time.time())
                    state = engine.db.get_group_state(name)
                    state["last_manual_switch_at"] = now
                    freeze = engine.cfg.data.get("freeze") or {}
                    profile = engine.group_profile(name)
                    if freeze.get("enabled", True) and profile.get(
                        "freeze_enabled", True
                    ):
                        state["frozen_until"] = now + int(freeze.get("hours", 6)) * 3600
                    engine.db.save_group_state(state)
                    engine.db.add_decision(
                        "manual",
                        name,
                        engine.proxies.get(name, {}).get("now", ""),
                        body.get("node", ""),
                        "manual_switch_api",
                        {},
                    )
                    engine.notifier.send(
                        "freeze",
                        "手动切换：%s，已冻结 %s 小时"
                        % (name, freeze.get("hours", 6)),
                    )
                    return self._json({"ok": True, "frozen_until": state["frozen_until"]})
                if path == "/api/rules":
                    rules = body.get("rules")
                    if not isinstance(rules, list):
                        return self._json({"error": "rules must be a list"}, 400)
                    errors = []
                    for rule in rules:
                        if rule.get("actions"):
                            errs, _warns = engine.validate_rule_v2(rule)
                            errors.extend(errs)
                        else:
                            err = validate_rule(rule)
                            if err:
                                errors.append(err)
                    if errors and not body.get("force"):
                        return self._json({"error": "; ".join(errors)}, 400)
                    if "mode" in body and body["mode"] not in ("off", "recommend", "switch"):
                        return self._json({"error": "invalid mode"}, 400)
                    engine.cfg.update({"rules": rules})
                    return self._json({"ok": True, "rules": rules})
                if path == "/api/rules/preview":
                    rule = body.get("rule")
                    if not isinstance(rule, dict):
                        return self._json({"error": "rule required"}, 400)
                    with engine.lock:
                        return self._json(engine.preview_rule_v2(rule))
                if path == "/api/rules/preview-all":
                    rules = body.get("rules")
                    if not isinstance(rules, list):
                        return self._json({"error": "rules must be a list"}, 400)
                    results = []
                    with engine.lock:
                        for rule in rules:
                            if not isinstance(rule, dict):
                                continue
                            try:
                                results.append(engine.preview_rule_v2(rule))
                            except Exception as exc:
                                results.append(
                                    {
                                        "name": rule.get("name") or rule.get("id"),
                                        "ready": False,
                                        "reason": "error",
                                        "errors": [str(exc)],
                                        "warnings": [],
                                        "actions": [],
                                        "targets": [],
                                        "blocked_by": [],
                                    }
                                )
                    return self._json({"results": results})
                if path == "/api/sets":
                    sets = body.get("sets")
                    if not isinstance(sets, list):
                        return self._json({"error": "sets must be a list"}, 400)
                    ids = [s.get("id") for s in sets if isinstance(s, dict)]
                    if len(ids) != len(set(ids)):
                        return self._json({"error": "集合 id 重复"}, 400)
                    errors = []
                    known = set(ids)
                    for item in sets:
                        for operand in item.get("operands") or []:
                            if operand not in known:
                                errors.append(
                                    "集合 %s 引用了不存在的集合 %s"
                                    % (item.get("id"), operand)
                                )
                    if engine.proxies:
                        for item in sets:
                            try:
                                engine.set_members(item)
                            except Exception as exc:
                                errors.append(str(exc))
                    if errors and not body.get("force"):
                        return self._json({"error": "; ".join(errors)}, 400)
                    engine.cfg.update({"sets": sets})
                    return self._json({"ok": True, "sets": sets})
                if path == "/api/sets/preview":
                    definition = body.get("definition")
                    if not isinstance(definition, dict):
                        return self._json({"error": "definition required"}, 400)
                    definition = dict(definition)
                    definition["id"] = "__preview__"
                    with engine.lock:
                        engine.set_cache.pop("__preview__", None)
                        metrics = engine.set_metrics(definition)
                        engine.set_cache.pop("__preview__", None)
                    return self._json(metrics)
                if path == "/api/resume":
                    engine.paused = False
                    return self._json(
                        {"ok": True, "paused": engine.paused}
                    )
                if path == "/api/unfreeze":
                    name = body.get("group")
                    if not name or name not in engine.groups():
                        return self._json({"error": "unknown group"}, 400)
                    with engine.lock:
                        result = engine.unfreeze_group(
                            name,
                            reset_anti_flap=bool(body.get("reset_anti_flap")),
                            evaluate=bool(body.get("evaluate")),
                        )
                    return self._json(result)
                if path == "/api/pool":
                    try:
                        with engine.lock:
                            result = engine.pool_update(
                                body.get("group") or "",
                                body.get("op") or "",
                                body.get("member"),
                                body.get("fallback_group"),
                            )
                    except ValueError as exc:
                        return self._json({"error": str(exc)}, 400)
                    return self._json(result)
                if path == "/api/pool/switch-best":
                    name = body.get("group")
                    if not name:
                        return self._json({"error": "group required"}, 400)
                    try:
                        with engine.lock:
                            result = engine.switch_pool_best(name)
                    except ValueError as exc:
                        return self._json({"error": str(exc)}, 400)
                    return self._json(result, 200 if result.get("ok") else 400)
                if path == "/api/research":
                    groups = body.get("groups") or []
                    nodes = body.get("nodes") or []
                    if not isinstance(groups, list) or not isinstance(
                        nodes, list
                    ):
                        return self._json(
                            {"error": "groups/nodes must be lists"}, 400
                        )
                    hours = int(body.get("hours") or 6)
                    if hours < 1 or hours > 72:
                        return self._json({"error": "invalid hours"}, 400)
                    override = body.get("override")
                    if override is not None and not isinstance(override, dict):
                        return self._json(
                            {"error": "override must be object"}, 400
                        )
                    with engine.lock:
                        return self._json(
                            engine.research(
                                groups, nodes, hours, override
                            )
                        )
                if path == "/api/probe":
                    return self._json(engine.active_probe(force=True))
                if path == "/api/rules/test":
                    rules = body.get("rules")
                    if rules is None:
                        rules = engine.cfg.data.get("rules") or []
                    with engine.lock:
                        results = engine.rules_test(rules)
                    return self._json({"results": results})
                if path == "/api/telegram/test":
                    ok, err = engine.notifier.test()
                    return self._json({"ok": ok, "error": err}, 200 if ok else 400)
                if path == "/api/tick":
                    engine.tick()
                    return self._json({"ok": True, "last_tick": engine.last_tick})
                if path == "/api/restart":
                    def _restart():
                        time.sleep(0.8)
                        os._exit(0)

                    threading.Thread(target=_restart, daemon=True).start()
                    return self._json(
                        {
                            "ok": True,
                            "message": "调度程序将在约 1 秒后重启，procd 会自动拉起（约 5 秒）",
                        }
                    )
                return self._json({"error": "not found"}, 404)
            except Exception as exc:
                return self._json({"error": str(exc)}, 500)

    return Handler


def make_server(engine, static_dir, listen="0.0.0.0", port=51890):
    handler = make_handler(engine, static_dir)
    httpd = ThreadingHTTPServer((listen, int(port)), handler)
    httpd.daemon_threads = True
    return httpd
