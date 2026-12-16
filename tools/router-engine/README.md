# Router-side smart-switch engine (M2 + M3)

Runs on the router (openwrt-style procd, Python 3.9+, **stdlib only**) next to
mihomo. It reads mihomo's external controller (loopback), computes node / group /
provider metrics from the kernel's own latency history, accounts traffic from
`/connections`, stores everything in SQLite and serves an HTTP API on
`127.0.0.1:9095`.

**M2** is the read-only data layer (metrics, traffic, diagnostics).
**M3** adds the decision layer: rules + candidate pools, dry-run / real switching
(`PUT /proxies/{group}` only), switch log, cooldown / dwell / hysteresis, manual
freeze, pause/resume and rule editing via the API. **Dry-run is the default** —
nothing is written to mihomo until you explicitly turn it off.

## What it touches

| Path                            | Action                                                                                        |
| ------------------------------- | --------------------------------------------------------------------------------------------- |
| `/opt/metacubexd-switch/`       | new directory: code, `config.json`, `traffic.db`, `engine.log`                                |
| `/etc/init.d/metacubexd-switch` | **new** procd service file, created by `install.sh`, **not enabled**                          |
| everything else                 | never touched — `config.yaml`, `/etc/config/*`, firewall, mosdns, cron, existing init scripts |

Uninstall = stop service + delete those two paths (`uninstall.sh`).

## Install (on the router)

```sh
# from this repository, copy tools/router-engine to the router, then:
sh install.sh            # additive only; service not started, autostart not enabled

/etc/init.d/metacubexd-switch start
sleep 3
curl -s http://127.0.0.1:9095/api/health
curl -s http://127.0.0.1:9095/api/diagnostics
curl -s 'http://127.0.0.1:9095/api/metrics/groups?scope=switchable'
```

Enable autostart only after you have looked at dry-run data:

```sh
/etc/init.d/metacubexd-switch enable
```

Remove:

```sh
sh uninstall.sh
```

## Configuration (`config.json`)

Defaults are in `config.example.json` / `smartswitch/config.py`. Notable keys:

| key                           | default                 | meaning                                                                                                                                                                     |
| ----------------------------- | ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `controller`                  | `http://127.0.0.1:9090` | mihomo external controller                                                                                                                                                  |
| `secret`                      | `""`                    | controller secret if you set one (never returned by the API)                                                                                                                |
| `poll_seconds`                | `30`                    | `/providers/proxies` + `/proxies` cadence                                                                                                                                   |
| `connections_seconds`         | `2`                     | `/connections` cadence (auto-slows to 5 s above 100 connections)                                                                                                            |
| `window_minutes`              | `30`                    | only kernel latency samples newer than this count                                                                                                                           |
| `weights`                     | 50/30/20                | latency / stability / success-rate weights (same as UI)                                                                                                                     |
| `min_samples`                 | `2`                     | successful samples needed before a node is rankable                                                                                                                         |
| `qualified_score`             | `70`                    | node score needed for "qualified"                                                                                                                                           |
| `snapshot_seconds`            | `900`                   | how often node/group snapshots are written to SQLite                                                                                                                        |
| `traffic_flush_seconds`       | `3600`                  | minute buckets stay in memory, hourly rows are flushed                                                                                                                      |
| `listen_host` / `listen_port` | `127.0.0.1` / `9095`    | API bind                                                                                                                                                                    |
| `lan` / `token`               | `false` / `""`          | `lan: true` binds `0.0.0.0` and sends CORS headers so the panel can read the engine from another device; `token` then guards it via `X-Engine-Token` (strongly recommended) |

## API (GET only in M2; POST returns 405)

| endpoint                                                       | returns                                                                                                                                                          |
| -------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/api/health`                                                  | ok, version, uptime, last poll times, last error, dryRun, paused                                                                                                 |
| `/api/config`                                                  | effective config with secrets stripped                                                                                                                           |
| `/api/metrics/nodes`                                           | per-node metrics: score, delayAvg/P95, stability, successRate, samples, alive, confidence, trafficToday, provider, source                                        |
| `/api/metrics/nodes/{name}`                                    | hourly score/delay history                                                                                                                                       |
| `/api/metrics/groups`                                          | per-group: now/fixed, memberCount, nestedCount, bestLeaf, bestScore, avgScore, availableCount, qualifiedCount, connectionCount, trafficToday, mode, role, status |
| `/api/metrics/groups/{name}`                                   | hourly group history                                                                                                                                             |
| `/api/metrics/providers`                                       | per-provider: nodes, available, qualified, bestScore, avgScore, trafficToday, updatedAt                                                                          |
| `/api/traffic?kind=node\|group&granularity=minute\|day\|month` | series + totals + live today/month                                                                                                                               |
| `/api/diagnostics`                                             | config diagnostics (report-only: single-member groups, filter misses, pinned auto groups, low-availability providers, node-set churn)                            |
| `/api/events`                                                  | provider change log + engine events                                                                                                                              |

## Semantics worth knowing

- **Node score** = existing metacubexd three-factor score (latency log scale, CV stability, success rate), computed here from the **kernel's** `history[]` in the window — no manual UI test required.
- **Built-ins** (`DIRECT`, `REJECT`, `REJECT-DROP`, `PASS`, `COMPATIBLE`, `GLOBAL`) are never scored/ranked.
- **Follow groups** (direct members are only sub-groups / builtins, e.g. `🎬 MediaVideo`, `📲 电报消息`) get `mode=follow`; their `bestScore`/`available`/`qualified` stay 0.
- **Group score** (`bestScore`) = best leaf node's node score; the leaf name is always returned as `bestLeaf`.
- **Traffic**: `chains[0]` is the outbound node, `chains[1:]` every traversed group. Deltas are accumulated per minute in memory (last 180 min for charts) and flushed as hourly rows to SQLite; a gap between summed connection deltas and the controller's global `downloadTotal/uploadTotal` is kept as `unattributed` instead of being silently dropped.
- **Provider refresh**: nodes are keyed by `provider + name` (L1). Added/removed sets are diffed every poll and logged; unchanged nodes keep their history because metrics are computed per node from `history[]` and traffic buckets are keyed the same way. (L2 fingerprint inheritance for renamed nodes is a planned P1.)

## Rules (M3)

`rules.json` (in the data dir) holds a list of rules. Defaults are created on
first start: one rule `top-exit` controlling only `🚀 节点选择`, with the pool
`🔄 所有自动`, `🔄 机场高级节点自动`, `auto-openai-jc`, `auto-openai-cf` (dry-run
on, pool gates minScore 70/65, minAvailable 3/2, cooldown 1800 s, dwell 3600 s,
hysteresis 8, manual freeze 6 h, fallback `config-order`).

```jsonc
{
  "id": "top-exit",
  "name": "总出口选自动组",
  "enabled": true,
  "priority": 10,
  "scope": {
    "groups": ["🚀 节点选择"],
    "types": ["Selector"],
    "mode": "switchable",
  },
  "pool": [
    {
      "member": "🔄 所有自动",
      "weight": 100,
      "minScore": 70,
      "minAvailable": 3,
      "maxTrafficDay": 0,
      "maxTrafficMonth": 0,
      "timeWindows": ["22:00-08:00"],
    },
  ],
  "hardGates": [{ "metric": "trafficToday", "op": "<=", "value": 26843545600 }],
  "when": {
    "op": "AND",
    "children": [{ "metric": "qualifiedCount", "op": ">=", "value": 2 }],
  },
  "action": { "type": "bestOfGroup", "cascade": false },
  "cooldownSec": 1800,
  "minDwellSec": 3600,
  "hysteresis": 8,
  "manualFreezeHours": 6,
  "fallback": "config-order",
}
```

Safe-rails implemented in `smartswitch/switcher.py`:

- only groups listed in `scope.groups` are ever written; built-ins
  (`DIRECT/REJECT/REJECT-DROP/PASS/COMPATIBLE`), `GLOBAL`, `follow` groups and
  empty / builtin-only groups can never be selected;
- candidate pool members must already exist in the controlled group's `members`
  (the API rejects the save with a "需先在 config.yaml …" error otherwise);
- per-member gates: `minScore`, `minAvailable`, daily/monthly traffic caps, time windows
  (with midnight wrap); rule-level `hardGates` evaluated on the same metrics;
- `when` AND/OR tree evaluated on the controlled group's own metrics
  (`bestScore`, `availableCount`, `qualifiedCount`, `trafficToday`, `connectionCount`);
- ordering: pass gates → score desc → weight desc → traffic asc → name;
- hysteresis (must beat current by ≥ N), cooldown and min dwell (persisted via `switch_log`),
  manual freeze (set when a selection change is observed that the engine did not make);
- `fallback: "config-order"`: if no pool candidate passes, walk the controlled group's
  `members` in config order (skipping builtins/follow/empty, requiring available ≥ 1 and
  score ≥ 50); `"none"` disables the fallback;
- `dry_run: true` (default) logs `would-switch` and never calls `PUT`;
- `paused` stops all execution (emergency stop) while collection continues;
- every decision — including `skipped` / `no-candidate` — is written to `switch_log`
  with reasons (metric / op / value / actual / ok), candidate top-5 and flags.

`POST /api/switch` performs a manual switch using the same client (no dry-run gate),
logged with `trigger=manual`; the engine treats it as its own switch, so it does not
start a manual-freeze.

## Layout

```
tools/router-engine/
├── engine.py                  entry: loops + lifecycle
├── smartswitch/
│   ├── config.py              defaults + config loading
│   ├── mihomo.py              read-only controller client
│   ├── scoring.py             TS-parity node scoring
│   ├── metrics.py             node / group / provider aggregation, recursion, change detection
│   ├── traffic.py             /connections delta accounting
│   ├── store.py               SQLite schema + queries
│   ├── diagnostics.py         report-only config diagnostics
│   ├── rules.py               rule model, validation, persistence + backups
│   ├── switcher.py            evaluation, safety rails, execution, switch log
│   └── api.py                 HTTP API + EngineState
├── tests/test_engine.py       local unittest suite (metrics/traffic/API)
├── tests/test_switcher.py     local unittest suite (rules/decision/switch)
├── install.sh / uninstall.sh  additive install / clean removal
├── metacubexd-switch.init     procd service (not enabled by installer)
└── config.example.json
```

## Tests

```sh
python3 tools/router-engine/tests/test_engine.py
```

`tests/test_engine.py` covers scoring parity with `packages/ui/utils/nodeScoring.ts`,
group recursion and follow detection, diagnostics, traffic attribution + SQLite
flush, provider change detection, and the read-only API.

`tests/test_switcher.py` covers dry-run (no PUT), real switch + cooldown, hysteresis,
min score / availability gates, time windows, manual freeze + manual-selection
detection, fallback in config order, pause, manual switch, rule validation and
persistence with backups.

## Roadmap

- **M2 (this)** — data layer: collection, traffic accounting, SQLite, read-only API, diagnostics.
- **M3 (done, this branch)** — rule/candidate-pool engine, dry-run decisions, switch log, `PUT /proxies/{group}` with cooldown/dwell/hysteresis, manual freeze.
- **M4** — dashboard page + charts (C1–C12).
- **M5** — deploy: 9095 first, dry-run 24 h, then cover `/cus/mihomo/ui`.
