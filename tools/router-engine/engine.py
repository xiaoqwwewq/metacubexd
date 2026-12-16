#!/usr/bin/env python3
"""Router-side smart-switch engine — M2: read-only metrics collection.

Runs on the router (Python 3.9+, stdlib only), polls the mihomo controller,
computes node/group/provider metrics and traffic, persists to SQLite and serves
a read-only HTTP API on 127.0.0.1:9095.

It never writes mihomo's config, never calls a mutating controller endpoint, and
never touches files outside its own data directory.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
import urllib.request
from typing import Any, Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from smartswitch import scoring  # noqa: E402
from smartswitch.api import EngineServer, EngineState  # noqa: E402
from smartswitch.config import DEFAULTS, load_config, public_config  # noqa: E402
from smartswitch.diagnostics import diagnose  # noqa: E402
from smartswitch.metrics import Collector  # noqa: E402
from smartswitch.mihomo import MihomoClient, MihomoError  # noqa: E402
from smartswitch.store import Store  # noqa: E402
from smartswitch.switcher import Switcher  # noqa: E402
from smartswitch.traffic import TrafficTracker  # noqa: E402

log = logging.getLogger("smartswitch")


def _setup_logging(data_dir: str) -> None:
    os.makedirs(data_dir, exist_ok=True)
    handler = logging.FileHandler(os.path.join(data_dir, "engine.log"), encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root.addHandler(stream)
    # urllib errors can be chatty; keep them at WARNING.
    logging.getLogger("urllib3").setLevel(logging.WARNING)


class Engine:
    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.store = Store(cfg["data_dir"])
        self.client = MihomoClient(str(cfg["controller"]), str(cfg.get("secret") or ""))
        self.state = EngineState(cfg)
        self.state.store = self.store
        self.collector = Collector(cfg, self.store)
        self.traffic = TrafficTracker(cfg, self.store)
        self.rules_path = os.path.join(cfg["data_dir"], "rules.json")
        self.switcher = Switcher(cfg, self.store, self.client, self.rules_path)
        self.stop_event = threading.Event()
        self.last_snapshot_write = 0.0
        self.last_cleanup = 0.0
        self.last_decision = 0.0
        self.server: Optional[EngineServer] = None
        self._load_control_state()

    # -- control state (dry-run / pause survive restarts) -------------------
    def _control_state_path(self) -> str:
        return os.path.join(self.cfg["data_dir"], "state.json")

    def _load_control_state(self) -> None:
        path = self._control_state_path()
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    state = json.load(fh)
                for key in ("dry_run", "paused"):
                    if key in state:
                        self.cfg[key] = bool(state[key])
            except (ValueError, OSError):
                log.warning("could not read %s, keeping defaults", path)

    def _persist_control_state(self) -> None:
        path = self._control_state_path()
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(
                    {"dry_run": bool(self.cfg.get("dry_run", True)), "paused": bool(self.cfg.get("paused"))},
                    fh,
                )
        except OSError:
            log.warning("could not write %s", path)

    # -- one metrics poll -------------------------------------------------
    def poll_metrics(self) -> bool:
        now = time.time()
        try:
            providers_payload = self.client.providers()
            proxies_payload = self.client.proxies()
        except Exception as exc:
            self.state.last_error = str(exc)
            self.state.last_poll_at = now
            log.warning("metrics poll failed: %s", exc)
            self._publish_error(str(exc))
            return False

        nodes, node_map, providers = self.collector.build_nodes(providers_payload)
        groups_map = Collector.split_groups(proxies_payload)
        changes = self.collector.detect_provider_changes(providers, nodes)

        node_provider = {n["name"]: n["provider"] for n in nodes}
        self.traffic.set_provider_map(node_provider)
        today_nodes = self.traffic.node_totals()
        today_groups = self.traffic.group_totals()
        for node in nodes:
            entry = today_nodes.get(node["name"])
            node["trafficTodayUp"] = int(entry[0]) if entry else 0
            node["trafficTodayDown"] = int(entry[1]) if entry else 0
            node["trafficToday"] = node["trafficTodayUp"] + node["trafficTodayDown"]
        for provider in providers:
            up = down = 0
            for node in nodes:
                if node["provider"] == provider["name"]:
                    up += node["trafficTodayUp"]
                    down += node["trafficTodayDown"]
            provider["trafficToday"] = up + down
            provider["trafficTodayUp"] = up
            provider["trafficTodayDown"] = down

        groups = self.collector.build_groups(
            groups_map,
            node_map,
            group_traffic=today_groups,
            group_conns=self.traffic.group_conns,
        )
        snapshot = {
            "nodes": nodes,
            "groups": groups,
            "providers": providers,
            "changes": changes,
            "scoreConfig": {
                "weights": self.cfg.get("weights"),
                "qualifiedScore": self.cfg.get("qualified_score"),
                "minSamples": self.cfg.get("min_samples"),
                "windowMinutes": self.cfg.get("window_minutes"),
            },
        }
        self.state.last_error = ""
        self.state.last_poll_at = now
        issues = diagnose(snapshot, changes, controller_ok=True)
        self.state.update(diagnostics=issues, **snapshot)
        self.switcher.observe(snapshot)
        now_ts = time.time()
        if now_ts - self.last_decision >= float(self.cfg.get("decision_seconds", 60)):
            decisions = self.switcher.evaluate(snapshot, trigger="tick")
            self.switcher.apply(decisions, paused=bool(self.cfg.get("paused")))
            self.last_decision = now_ts
            with self.state.lock:
                self.state.decisions = decisions
            self.state.last_decision_at = now_ts

        if now - self.last_snapshot_write >= float(self.cfg.get("snapshot_seconds", 900)):
            try:
                self.store.write_node_snapshot(int(now), nodes)
                self.store.write_group_snapshot(int(now), groups)
                self.last_snapshot_write = now
            except Exception as exc:  # pragma: no cover
                log.warning("snapshot write failed: %s", exc)
        return True

    def _publish_error(self, message: str) -> None:
        issues = diagnose(self.state.snapshot, [], controller_ok=False, last_error=message)
        self.state.update(diagnostics=issues)

    # -- traffic loop -----------------------------------------------------
    def poll_traffic(self) -> None:
        try:
            payload = self.client.connections()
        except Exception as exc:
            log.debug("connections poll failed: %s", exc)
            return
        info = self.traffic.update(payload)
        with self.state.lock:
            self.traffic.last_connections = info
        self.state.last_traffic_at = time.time()
        today_nodes = self.traffic.node_totals()
        today_groups = self.traffic.group_totals()
        minute_nodes: Dict[str, Any] = {}
        minute_groups: Dict[str, Any] = {}
        max_minutes = int(self.cfg.get("traffic_minute_memory_minutes", 180))
        for node in today_nodes:
            minute_nodes[node] = self.traffic.minute_series(node=node, limit=max_minutes)
        for group in today_groups:
            minute_groups[group] = self.traffic.minute_series(group=group, limit=max_minutes)
        with self.state.lock:
            self.state.traffic = {
                "todayByNode": {k: {"up": v[0], "down": v[1]} for k, v in today_nodes.items()},
                "todayByGroup": {k: {"up": v[0], "down": v[1]} for k, v in today_groups.items()},
                "todayTotals": list(self.traffic.today_totals),
                "monthTotals": list(self.traffic.month_totals),
                "unattributed": list(self.traffic.unattributed),
                "minute": {"node": minute_nodes, "group": minute_groups},
            }

    # -- loops ------------------------------------------------------------
    def _metrics_loop(self) -> None:
        interval = float(self.cfg.get("poll_seconds", 30))
        while not self.stop_event.is_set():
            started = time.time()
            # A single bad payload must never kill the collector thread: log it
            # and keep polling on the next tick.
            try:
                self.poll_metrics()
            except Exception as exc:  # pragma: no cover - defensive
                log.exception("metrics loop error: %s", exc)
                self.state.last_error = str(exc)
            now = time.time()
            if now - self.last_cleanup >= 86400:
                try:
                    removed = self.store.cleanup(
                        int(self.cfg.get("retention_days_hours", 90)) * 24,
                        int(self.cfg.get("retention_days_metrics", 30)),
                    )
                    log.info("retention cleanup: %s", removed)
                    self.last_cleanup = now
                except Exception as exc:  # pragma: no cover
                    log.warning("cleanup failed: %s", exc)
            self.stop_event.wait(max(0.5, interval - (time.time() - started)))

    def _traffic_loop(self) -> None:
        while not self.stop_event.is_set():
            started = time.time()
            try:
                self.poll_traffic()
            except Exception as exc:  # pragma: no cover - defensive
                log.exception("traffic loop error: %s", exc)
            with self.state.lock:
                conns = int((getattr(self.traffic, "last_connections", {}) or {}).get("connections", 0))
            base = float(self.cfg.get("connections_seconds", 2))
            busy = float(self.cfg.get("connections_seconds_busy", 5))
            threshold = int(self.cfg.get("connections_busy_threshold", 100))
            interval = busy if conns > threshold else base
            self.stop_event.wait(max(0.2, interval - (time.time() - started)))

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        self.poll_metrics()
        self.poll_traffic()
        threading.Thread(target=self._metrics_loop, name="metrics", daemon=True).start()
        threading.Thread(target=self._traffic_loop, name="traffic", daemon=True).start()
        self.server = EngineServer(self.state, self.cfg, self.switcher, self._persist_control_state)
        self.server.start()
        log.info(
            "engine started: api http://%s:%s, controller %s, dry_run=%s",
            self.cfg.get("listen_host"), self.cfg.get("listen_port"),
            self.cfg.get("controller"), self.cfg.get("dry_run"),
        )

    def stop(self) -> None:
        self.stop_event.set()
        self.traffic.maybe_flush(int(time.time()))
        if self.server:
            self.server.stop()
        self.store.close()

    def run_once(self) -> None:
        self.poll_metrics()
        self.poll_traffic()
        print(
            json.dumps(
                {
                    "nodes": len(self.state.snapshot["nodes"]),
                    "groups": len(self.state.snapshot["groups"]),
                    "providers": len(self.state.snapshot["providers"]),
                    "issues": len(self.state.snapshot["diagnostics"]),
                    "lastError": self.state.last_error,
                },
                ensure_ascii=False,
            )
        )


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="metacubexd smart-switch router engine (M2 read-only)")
    parser.add_argument("--config", default="", help="path to config.json")
    parser.add_argument("--once", action="store_true", help="poll once and exit")
    parser.add_argument("--check", action="store_true", help="print effective config and exit")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    _setup_logging(cfg["data_dir"])

    if args.check:
        print(json.dumps(public_config(cfg), ensure_ascii=False, indent=2))
        return 0

    engine = Engine(cfg)
    if args.once:
        engine.run_once()
        engine.store.close()
        return 0

    def _handle_signal(signum: int, _frame: Any) -> None:
        log.info("signal %s received, stopping", signum)
        engine.stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    engine.start()
    try:
        while not engine.stop_event.is_set():
            time.sleep(0.5)
    finally:
        engine.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
