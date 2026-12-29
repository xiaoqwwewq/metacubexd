# router-ui 架构与维护指南

> 面向维护者：这份文档记录模块边界、数据模型、调度流程，以及"新增一个功能要改哪里"。
> 每次大的结构调整后请同步更新本文件。
> 全部文件的清单与职责（agent、前端、脚本、配置快照、外层工作区）见仓库根
> `FILE-INVENTORY.md`，由 `tests/test_file_inventory.py` 门禁保持与代码树同步。

## 1. 目录与模块职责（`router-ui/agent/`）

| 模块                | 行数级 | 职责                                                                                    |
| ------------------- | ------ | --------------------------------------------------------------------------------------- |
| `engine.py`         | ~3.1k  | `Engine` 核心：初始化、生命周期、tick 管线、连接采样、刷新、切换执行                    |
| `engine_rules.py`   | ~1.5k  | `RulesMixin`：指标求值（`metric_value_v2`）、条件树、规则校验/预览、动作执行（v1 + v2） |
| `engine_scoring.py` | ~0.8k  | `ScoringMixin`：节点评分、颜色判定、分数历史                                            |
| `engine_egress.py`  | ~1.1k  | `EgressMixin`：出口 IP 单元、代表探测、同 IP 优先、`egress_*` 接口                      |
| `engine_cf.py`      | ~0.3k  | `CfMixin`：Cloudflare 账户用量 / 额度 / 陈旧判定                                        |
| `engine_passive.py` | ~0.25k | `PassiveMixin`：被动流量观测读接口                                                      |
| `engine_admin.py`   | ~0.85k | `AdminMixin`：健康总览、配置诊断、存储/资源、数据包导出                                 |
| `engine_common.py`  | ~0.1k  | 评分原语与常量（`latency_score`、`sample_ok_delay`、`is_builtin` 等）                   |
| `identity.py`       | ~0.05k | 统一节点身份：`node_fingerprint` / `node_uid` / `endpoint_fp`                           |
| `db.py`             | ~1.2k  | SQLite 访问层（`agent.db`，WAL），单库含调度表 + `ns_*` 长期统计表                      |
| `nodestats.py`      | ~1.7k  | 长期节点统计（`NodeStats`，表在 `agent.db` 的 `ns_*` 表）                               |
| `passive.py`        | ~0.5k  | 被动采集器（1 s 读 `/connections`，分钟聚合）                                           |
| `mihomo.py`         | ~0.3k  | mihomo API 客户端、配置解析、指纹/uid 映射                                              |
| `config.py`         | ~0.4k  | 默认配置、版本与迁移                                                                    |
| `configcenter.py`   | ~2.9k  | 配置中心：探针、版本、备份、校验、应用                                                  |
| `web.py`            | ~1.7k  | HTTP 层：访问控制、路由表 `GET_ROUTES`/`POST_ROUTES`、静态文件                          |
| `access.py`         | ~0.25k | 访问控制策略（仅本机/局域网、Host 白名单、密钥导出限制）                                |
| `rules.py`          | ~0.45k | 条件比较运算符（`compare` / `eval_condition`）                                          |
| `notify.py`         | 小     | Telegram 通知                                                                           |
| `version.py`        | 小     | `AGENT_VERSION`                                                                         |
| `vendor/`           | —      | 随包依赖（yaml），ruff 排除                                                             |

### Engine 的混入（MRO）

```
class Engine(CfMixin, EgressMixin, PassiveMixin, AdminMixin, RulesMixin, ScoringMixin)
```

- 方法体从 `engine.py` 按 AST 原样搬出，行为不变；对外导入（`from agent.engine import Engine`）不变。
- 新增引擎方法时：先判断归属混入（规则→`engine_rules.py`，评分→`engine_scoring.py`，出口→`engine_egress.py`，健康/诊断→`engine_admin.py`，CF→`engine_cf.py`，被动→`engine_passive.py`），只有核心调度流程（tick/refresh/切换/连接）才放回 `engine.py`。
- 混入之间不能反向 import `engine.py`（会造成循环）；共用原语放 `engine_common.py`。

## 1.1 巨型类硬约束（测试即门禁）

`tests/test_architecture.py` 在每次 `unittest discover` 时检查：

- 单个 `agent/*.py` 模块 **≤ 3400 行**（当前最大：`engine.py` 3,113、`configcenter.py` 2,942）；
- 单个类 **≤ 120 个方法**（当前最大：`Engine` 99、`DB` 59）。

超限即测试失败，并提示按本文件拆到 mixin / helper。改动若想让门禁通过，先拆再改，不允许调高阈值绕过。

## 1.2 前端巨型文件门禁（对应物）

前端尺寸门禁在 `packages/ui/__tests__/file-size-guard.spec.ts`（vitest；`pnpm --filter @metacubexd/ui test:unit`，CI unit-tests.yml 自动跑），纪律与本文件 1.1 相同：

- 全局上限 1500 行（上游最大文件 1265 行，留裕量）；新增文件不得超过。
- 已超限的 4 个文件冻结在 `packages/ui/__tests__/file-size-baseline.json`（CfGroupsPanel.vue 2461 等）：基线只降不升——基线值必须等于当前实测行数，增长即失败；缩行必须同步下调基线（否则失败）；悬空条目（文件消失或已缩到 ≤1500）同样失败。scheduler.vue 已于 2026-12-29 完成三轮拆分（6087 → 1365，低于 1500，已移出冻结基线；脚本层 `packages/ui/composables/scheduler/` + 设置卡片 + 各 tab 组件）；ConfigCenter.vue 同轮拆入 useConfigCenter.ts / configCenterSchema.ts / configCenterUtils.ts（2938 → 1481，移出冻结基线）。
- 拆分方向建议与门禁命令见 `FILE-INVENTORY.md` §8。

## 2. 数据模型（单库）

数据目录：`/opt/router-ui/data/`（落在 `/opt` 分区，**不要放 overlay**，overlay 仅 1.9G）。

一个 SQLite 文件 `agent.db`（WAL、`journal_mode=WAL`、`synchronous=NORMAL`、`timeout=30`）承载两类表：

**调度表（`db.py`）**：`samples`（含 `uid` 列）、`decisions`、`group_state`、`notify_log`、`meta`、`provider_snapshot`、`metrics`、`selections`、`traffic_daily`、`rule_state`、`node_score_snapshots`、`connection_minute`、`cf_account_stats`、`cf_history`、`passive_minute`。

**长期统计表（`nodestats.py`，全部 `ns_` 前缀）**：`ns_identities`、`ns_samples`、`ns_snapshots`、`ns_scoring_versions`、`ns_hourly`、`ns_meta`。

- `node_stats` 默认使用 `agent.db`（`shared()` 为真）；把 `node_stats.path` 填成具体路径可回到独立文件模式。
- 旧版 `node_stats.db` 会在首次打开时 `ATTACH` 迁移到 `ns_*` 表，成功后改名为 `node_stats.db.migrated-<ts>`；`ns_identities` 非空则跳过。
- 共享库时 `node_stats._prune` 只按保留期删除，不做 size-cap / VACUUM（size-cap 由 `db.prune` 管）。
- 备份：`agent.db.bak-*` 保留在数据目录；部署脚本只留最新 10 个 agent tar、10 个 config bak、3 个 ui 备份。

### 统一身份

- `identity.node_fingerprint(provider, node)`：全字段 sha1（20 位，去掉 `name`）。
- `identity.uid_from_fingerprint(provider, fp)` → `uid = sha1(provider|fp)[:24]`。
- `identity.endpoint_fp(provider, node)`：16 位旧指纹 `provider|type|server|port`，`samples.fp` 语义不变。
- `samples.uid` 由 `DB.uid_resolver`（`engine.uid_map`）在写入时补齐；旧行可为空。
- `node_stats` 的 `ns_identities.config_fp` 与 `uid` 使用同一算法（`identity.py`），不要再各自实现。

## 3. 调度 tick 与后台任务

`tick()` 每 `sampling.poll_seconds`（线上 90 s）执行一次，主线程只做：刷新 proxies、连接采样、触发后台任务、评分与规则评估、指标快照触发。

重动作都在**单飞后台线程**（同一个 `*_lock`，防重入），状态通过 `/api/resources` 暴露：

| 字段            | 方法                   | 约间隔 | 说明                               |
| --------------- | ---------------------- | ------ | ---------------------------------- |
| `maintenance`   | `_spawn_maintenance`   | 300 s  | `db.prune` + `node_stats.maintain` |
| `egress_probe`  | `_spawn_egress_probe`  | 420 s  | 出口代表探测                       |
| `hot_probe`     | `_spawn_hot_probe`     | 60 s   | 当前节点热探测                     |
| `active_probe`  | `_spawn_active_probe`  | 配置   | 主动补测                           |
| `snapshots`     | `_spawn_snapshots`     | 300 s  | 节点评分快照                       |
| `provider_sync` | `_spawn_provider_sync` | 1800 s | provider 全量同步（最重，可 30 s） |
| `group_metrics` | `_spawn_group_metrics` | 300 s  | 分组指标 + 选择记录                |

- 每个任务都写 `running / last_ts / last_ms / ok / error`，出错进 `subsystem_errors`。
- `tick_phases` 记录每轮各阶段耗时（`tick_phase:*` 存入 `metrics` 表）。
- **新增耗时工作不要直接塞进 `tick()`**：照着上面的模式加 `_spawn_*` + 锁 + 状态字段，并给 `/api/resources` 暴露。

## 4. HTTP 层

- `web.py` 用 `GET_ROUTES` / `POST_ROUTES` 路由表（path → 方法名），`do_GET` / `do_POST` 里 `getattr(self, handler)(path, query|body)` 派发；`/`、`/index.html` 走静态 `_static`。
- 所有请求先过 `_guard()`：来源地址 + Host 头白名单（防 DNS 重绑定）；`/api/config/export` 等密钥导出另受 `access.secret_export_allowed` 限制（默认仅回环）。
- 新增端点：在 `do_GET`/`do_POST` 对应的原有位置附近加方法 `_get_<路径>` / `_post_<路径>`，把 path 填进对应的 `*_ROUTES`；在 `tests/test_web.py` 加一条 HTTP 级测试。

## 5. 前端（`metacubexd-src/packages/ui/`）

- 主页面：`pages/scheduler.vue`（15 个 tab：状态/推荐/研究/节点统计/资源/CF 同 IP 分组/流量观测/总览/图表/规则画布/集合/流量额度/设置/日志/配置）。
- 组件：`components/scheduler/*.vue`（`ResourcesPanel`、`NodeStatsPanel`、`ConfigCenter` 等）。
- **UI 构建必须用相对 base**（面板挂在 `/ui/` 下）：

```bash
cd packages/ui
NUXT_APP_BASE_URL=./ node node_modules/nuxt/bin/nuxt.mjs generate
```

产物 `index.html` 必须含 `./_nuxt/`；绝对 `/_nuxt/` 会 404 白屏。部署脚本 `check_ui_base()` 会拦截。

## 6. 新增功能清单（改动步骤）

1. **数据**：`db.py` 的 `SCHEMA` 加表/列；**同时**在 `_migrate()` 里为旧库补 `ALTER TABLE`/索引，顺序必须是「先加列、后建索引」（旧库没有该列时，`CREATE INDEX ... IF NOT EXISTS` 会直接报 `no such column`）。
2. **引擎**：按归属写进对应 mixin；新模块记得在 `engine.py` 的 `Engine(...)` 基类列表里加上。
3. **配置**：`config.py` 的 `DEFAULT_CONFIG` 加默认值；若删旧键，在 `DEAD_KEYS` 里登记并更新 `CONFIG_VERSION`。
4. **HTTP**：`web.py` 加方法 + 路由表项；关键路径加访问控制测试。
5. **前端**：`components/scheduler/` 新组件 + `scheduler.vue` tab；构建用上面的相对 base 命令。
6. **测试/门禁**：`python -m unittest discover -s tests`（本地 3.14 可以跑，但 CI 以 3.9 为准）、`python -m ruff check .`、`python scripts/sync-router-ui.py --check`。
7. **部署**：`python scripts/deploy-router-ui.py --host 10.10.10.1 [--with-ui]`（门禁→备份→上传→重启→健康检查→清理旧备份）。
8. **文档**：更新本文件 + `router-ui/README.md` + `需求-v1.md`。

## 7. 容易踩的坑（都有真实事故）

- **旧库迁移顺序**：SCHEMA 里不要放"新列上的索引"给旧库用；一律进 `_migrate()`，先 `ALTER` 再 `CREATE INDEX`。（2026-12-25 `no such column: uid` 导致 crash loop）
- **UI base**：默认 `/` 构建 → 面板白屏；必须 `NUXT_APP_BASE_URL=./`。
- **运行环境**：路由器 Python 3.9.18，本地 3.14.5；不要用 3.10+ 语法（`match`、`X | None`）。ruff 已设 `target-version="py39"`，CI 有 `router-ui-python` 3.9 job。
- **存储位置**：数据放 `/opt`（27G 可用），不要写到 `/overlay`（1.9G，只剩约 780MB）、不要把大库放 `/tmp`（内存盘）。
- **重查询不要持 `engine.lock` 做长计算**：`/api/node-stats/overview`、`/api/recommendations`、`/api/egress/groups` 已加 8–15 s TTL 缓存（写入/切换时清）。
- **两份副本**：已合并为单一真源——工作区 `router-ui` 是指向 `metacubexd-src/router-ui` 的目录联接（Windows junction），改任何一边都是同一批文件；`sync-router-ui.py --check` 检测同源后直接报 OK。若在别的机器拉取仓库，需自行建联接或直接用仓库内路径。

## 8. 测试与覆盖率（2026-12-25）

- `router-ui/tests/`：`test_agent.py`、`test_configcenter.py`、`test_nodestats.py`、`test_passive.py`、`test_access.py`、`test_web.py`、`test_identity.py`，合计 **137** 条（见 `unittest` 输出为准）。
- `test_web.py` 起真实 `ThreadingHTTPServer`（127.0.0.1 + 随机端口 + 桩 Engine），覆盖 guard/Host/CORS/密钥导出/设置校验。
- `test_identity.py` 覆盖身份算法、uid 填充、旧库 `samples` 表迁移；`test_nodestats.py::SharedDbTest` 覆盖合库迁移与共享路径。
