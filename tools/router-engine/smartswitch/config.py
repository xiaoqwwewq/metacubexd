"""Shared defaults and config loading for the router-side engine.

The engine only ever reads its own directory (``/opt/metacubexd-switch`` by
default). It never writes into the mihomo config directory and never edits
mihomo's ``config.yaml``.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    # mihomo external controller (loopback only by design).
    "controller": "http://127.0.0.1:9090",
    "secret": "",
    # Poll cadence (seconds).
    "poll_seconds": 30,
    "decision_seconds": 60,
    "connections_seconds": 2,
    "connections_seconds_busy": 5,
    "connections_busy_threshold": 100,
    # Metric window: kernel latency samples newer than this many minutes count.
    "window_minutes": 30,
    # Scoring weights (relative; normalised by the sum).
    "weights": {"latency": 50, "stability": 30, "successRate": 20},
    # How often node/group snapshots are written to SQLite (seconds).
    "snapshot_seconds": 900,
    # A node needs this many successful samples in the window to be rankable.
    "min_samples": 2,
    # Qualified = score >= this and alive.
    "qualified_score": 70,
    # Traffic accounting.
    "traffic_flush_seconds": 3600,
    "traffic_minute_memory_minutes": 180,
    "retention_days_hours": 90,
    "retention_days_metrics": 30,
    # HTTP API.
    "listen_host": "127.0.0.1",
    "listen_port": 9095,
    "lan": False,
    "token": "",
    # Reserved for the rule engine (M3); read-only in M2.
    "dry_run": True,
    "paused": False,
    # Where the SQLite database and log live.
    "data_dir": "",
    # Built panel served on the API port (phase A). Empty = <data_dir>/ui.
    "ui_dir": "",
}

CONFIG_NAME = "config.json"


def default_data_dir() -> str:
    return os.environ.get("SMARTSWITCH_DATA_DIR") or os.path.dirname(
        os.path.abspath(__file__)
    )


def load_config(path: str = "") -> Dict[str, Any]:
    """Load ``config.json`` next to the engine, merged over the defaults."""
    cfg = dict(DEFAULTS)
    if not path:
        path = os.environ.get("SMARTSWITCH_CONFIG") or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), CONFIG_NAME
        )
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            cfg.update(data)
    cfg["weights"] = dict(DEFAULTS["weights"], **(cfg.get("weights") or {}))
    if not cfg.get("data_dir"):
        cfg["data_dir"] = os.path.dirname(os.path.abspath(path))
    cfg["data_dir"] = os.path.abspath(cfg["data_dir"])
    return cfg


def public_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Config as exposed by the API — secrets stripped."""
    out = dict(cfg)
    out.pop("secret", None)
    out["token"] = "<set>" if cfg.get("token") else ""
    return out
