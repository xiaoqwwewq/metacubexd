# router-ui：MetaCubeXD 智能调度（路由器常驻 agent + 前端页面）

## 目录

```
router-ui/
  agent/            # Python 3.9 stdlib，无第三方依赖
    __main__.py     # 入口：python -m agent --config config.json
    config.py       # 默认配置 + 合并
    db.py           # SQLite（100MB 上限，样本 7 天 / 日志 30 天）
    mihomo.py       # mihomo API 只读 + PUT 切组；provider 文件指纹
    engine.py       # 采样、评分、干跑、冻结、兜底、规则、指标
    rules.py        # 条件树（3 层）、指标与比较
    notify.py       # Telegram（默认走 127.0.0.1:7890）
    web.py          # HTTP API + 静态页
  static/index.html # 基础状态页（正式界面在 metacubexd 的 /scheduler）
  etc/init.d/router-ui  # procd 自启脚本
  tests/            # unittest
  # dev-config.json / dev-recommend.json：本地自建联调配置，不入库（见下）
```

## 本机联调（只读）

```bash
cd router-ui
python -m agent --config dev-config.json --once   # 跑一轮并打印状态（文件不存在时先写默认配置）
python -m agent --config dev-recommend.json       # 常驻，mode=recommend，只记录不切换
python -m unittest discover -s tests              # 单元测试 + 架构/清单门禁
```

`dev-config.json` / `dev-recommend.json` 是**本地自建的联调配置**（已在
`.gitignore` 忽略，也不在 `FILE-INVENTORY.md` 清单门禁范围内）：配置不存在时
agent 启动（含 `--once`）会把代码默认配置写到该路径；把其中的
`mihomo.base_url` 指向路由器 `http://10.10.10.1:9090`，`mode` 默认 `off`；
`recommend` 只记录推荐，不调用 PUT。测试含 `test_architecture.py`
（模块/类尺寸门禁）与 `test_file_inventory.py`（仓库根 `FILE-INVENTORY.md`
清单同步门禁）。

## 配置要点（config.json）

> 下表是**代码默认值**，不等于路由器上的实际生效值。
> 当前路由器实际值差异较大（权重 15/0/85、合格线 40、`database.max_mb` 600、
> `stale_minutes` 15、`freeze.hours` 2、`anti_flap` 300s/10 次、`fallback.allow_direct` false）。
> 以 `GET /api/settings` 或设置页回显为准；本表只用来看“代码默认值”。

| 键                        | 默认                      | 说明                                                            |
| ------------------------- | ------------------------- | --------------------------------------------------------------- |
| `mode`                    | `off`                     | `off` / `recommend` / `switch`                                  |
| `manage_all_groups`       | `false`                   | false 时只管理 `groups.<name>.enabled=true` 的组                |
| `scoring.weights`         | 50/30/20                  | 延迟 / 稳定 / 成功，内部按总和归一                              |
| `scoring.qualified_score` | 65                        | 合格线                                                          |
| `scoring.min_samples`     | 5                         | 最小样本数                                                      |
| `scoring.window_minutes`  | 60                        | 评分窗口                                                        |
| `sampling.poll_seconds`   | 60                        | 读内核间隔                                                      |
| `sampling.test_url`       | gstatic 204               | 评分只认这个 URL 的样本                                         |
| `dry_run.hours`           | 24                        | 首次进入 switch 时自动设置 `until`                              |
| `freeze.enabled/hours`    | true/6                    | 手动切换后按最后一次手切计时                                    |
| `anti_flap`               | 900s / 3 次 / 8 分 / 2 轮 | 防抖                                                            |
| `fallback.allow_direct`   | true                      | 全挂兜底时按配置顺序，可落到 DIRECT                             |
| `resource.max_loadavg`    | 4.0                       | 超过则暂停测速/切换                                             |
| `database.max_mb`         | 100                       | 超限删最旧                                                      |
| `groups.<name>`           | —                         | `enabled`、`candidates`、`min_score`、`min_qualified`、`margin` |
| `rules`                   | `[]`                      | 见下                                                            |
| `providers_manual`        | `{}`                      | 手工额度：`total_gb`、`used_gb`、`expire_at`                    |
| `telegram`                | 关闭                      | token、chat_id、proxy、events、max_per_hour                     |

### 规则结构（v2）

```json
{
  "id": "r1",
  "name": "集合合格太少",
  "enabled": true,
  "emergency": false,
  "group": "🚀 节点选择",
  "for_minutes": 0,
  "cooldown_sec": 300,
  "condition": {
    "type": "and",
    "items": [
      {
        "type": "metric",
        "metric": "group_qualified_count",
        "scope": { "type": "set", "name": "us_cheap" },
        "op": "lt",
        "value": 2
      },
      {
        "type": "metric",
        "metric": "traffic_remaining_pct",
        "scope": { "type": "provider", "name": "bianyi" },
        "period": "month",
        "op": "gt",
        "value": 10
      }
    ]
  },
  "actions": [
    { "type": "switch_group", "group": "🚀 节点选择", "to": "set:us_cheap" },
    { "type": "notify", "message": "集合合格节点不足" }
  ]
}
```

- 条件节点：`and/or/not`、`metric`、`ref`（引用子规则，最多 7 个/7 层）。
- 指标准入：连接数、平均/最低分、合格数、失败率、当前分、领先分、
  流量已用/剩余/百分比、时间段、节点数。
- 动作：`switch_group`、`notify`、`pause`、`resume`、`alert`，按顺序执行。
- 优先级：`rule_priority_mode = per_target`（默认，每轮最多
  `max_targets_per_round` 个目标组）或 `global`（全局第一条）。

- 从上到下，先命中先执行；条件树最多 3 层逻辑嵌套。
- 指标：`group_avg_score`、`group_min_score`、`group_qualified_count`、
  `group_fail_rate`、`group_connections`、`current_score`、`score_delta`、
  `provider_remaining_pct`、`provider_expire_days`、`time_window`。
- 动作 `to`：`best_leaf`、`best_child`、`group:<名>`、`node:<名>`。

## HTTP API（默认 51890）

- `GET /api/health`、`GET /api/status`
- `GET /api/groups`、`GET /api/nodes`、`GET /api/providers`
- `GET /api/decisions`、`GET /api/samples`、`GET /api/metrics`、`GET /api/selections`
- `GET /api/sets`、`POST /api/sets`、`POST /api/sets/preview`（集合预览）
- `GET /api/overview`（组/集合总览）
- `GET /api/traffic?scope_type=&scope_name=&period=today|month`
- `GET /api/rules`、`POST /api/rules`、`POST /api/rules/test`
- `POST /api/rules/preview`（条件当前值、动作目标、体检）
- `GET/POST /api/settings`、`POST /api/manual-switch`、`POST /api/resume`
- `GET /api/notify-log`、`POST /api/telegram/test`
- `POST /api/tick`（立即评估一轮）
- `POST /api/probe`（强制主动补测一次）
- `GET /api/samples?nodes=a,b,c`（多节点延迟样本，供分组图表使用）
- `GET /api/recommendations`（每个策略组的最佳节点、分数拆解、最近 10 条测速）
- `GET /api/resources`（调度进程、CPU、内存、负载、磁盘、数据库、每轮耗时）
- `GET /api/storage`（数据库路径、大小、候选目录与可写性）
- `POST /api/restart`（重启调度程序，procd 自动拉起）
- `POST /api/rules/preview-all`（批量体检，供规则目录使用）

## 部署到路由器（M5 才执行，需再次确认）

以下步骤**尚未执行**，路由器目前零改动：

```bash
# 1) 上传目录（不含 dev-* 与 __pycache__）
mkdir -p /opt/router-ui
# 将 agent/ static/ etc/ 拷入 /opt/router-ui

# 2) 首次启动会生成默认配置
python3 -m agent --config /opt/router-ui/config.json --once

# 3) 编辑 /opt/router-ui/config.json：mode、manage_all_groups、groups、rules、telegram
# 4) 安装自启脚本
cp /opt/router-ui/etc/init.d/router-ui /etc/init.d/router-ui
chmod +x /etc/init.d/router-ui
/etc/init.d/router-ui enable
/etc/init.d/router-ui start

# 5) 前端：本机构建产物上传覆盖 /cus/mihomo/ui
#    （metacubexd 新增 /scheduler 页；构建在 Windows 完成）
```

注意：

- 服务只监听 `0.0.0.0:51890`，不加访问口令（按需求）；仅限可信内网，必要时用防火墙限制来源。
- 只调用 mihomo GET API 与 `PUT /proxies/{select 组}`；不改 `config.yaml`、不重启内核、不碰防火墙/mosdns。
- 切换前建议先以 `mode=recommend` + 干跑观察 24 小时。

## 颜色评分（v13/v15）与新增接口

- `scoring.score_plan`：`classic`（经典三项权重）/ `overlay`（默认，基础分 + 颜色修正）/ `independent`（延迟 + 颜色质量）。
- `scoring.color.*`：阈值（默认绿 ≤350ms、黄 ≤600ms、红 >600ms 或失败/超时）、窗口（默认 30 分钟）、观察次数 6、连续绿奖励（+1.5/次，上限 +6，4 次封顶）、最新黄 -8/最新红 -16、其他黄 -2/红 -4（累计封顶 -24）、断档（默认 15 分钟，可自适应）每处 -5（封顶 -10）、连续红 ≥2 额外 -8、≥3 仅兜底、颜色强度 0–2、年龄衰减、红后回绿迟滞。全部持久化在 `config.json`，原 UI 代理页阈值也读写这里。
- 评分前处理：同一时间样本去重（kernel 优先）；`delay >= 5000ms` 即使 `ok=1` 也按失败/红；按节点指纹 `fp` 过滤旧样本（指纹变化不继承历史）。
- 新增接口：
  - `GET /api/health/overview`（运行健康）
  - `GET /api/diagnostic`（脱敏诊断包）
  - `GET /api/config/export?include_secrets=0|1`、`POST /api/config/import`（导入前自动备份旧配置）
  - `GET /api/export/pack?groups=a,b&providers=x,y`（ZIP：metadata/nodes_summary/samples/snapshots/current/rules/settings_context）
  - `GET /api/db/stats`、`POST /api/db/backup`、`POST /api/db/prune`
- `GET /api/settings` 不再返回 Telegram token / mihomo secret 明文；保存时留空表示不修改；设置变更写入决策日志 `settings_update`。

## 日志与流量统计（v17）

- 规则命中日志与实际切换日志合并：切组成功/干跑/仅推荐只保留执行记录（带规则名、优先级、前后节点、分数/颜色摘要）；被冻结、防抖冷却、每小时上限、已在目标节点等拦截时记录 `rule` 行并带 `outcome` 与 `summary`。
- `ui.log_dedupe_minutes`（默认 5 分钟）：同规则、同组、同结果、同目标在窗口内不重复写入规则命中日志。
- 全局流量使用内核 `/connections` 的 `uploadTotal/downloadTotal` 总计数器差值校准（`__KERNEL_TOTAL__` 行，跨 agent 重启持久化基准，内核重启/跨天重置基准）；第一次启用会用当日已有的节点估算值做种子。
- 机场 / 策略组 / 自定义集合 / 节点流量仍按连接增量估算（上传 + 下载合计），接口返回 `source`、`estimate`、`auto_up_gb`、`auto_down_gb`、`node_estimate_gb`、`kernel_total_gb`、`unattributed_gb`。
- 前端筛选偏好（推荐页“只看已启用组/只看可切换”、日志筛选/搜索、当前页签）保存在路由器后端 `ui_prefs`；换浏览器/清缓存仍保留。研究页试算不保存。

## CF 账户统计与连接负载（v23）

- 新增 `cloudflare` 配置：账户列表（name/account_id/api_token/providers/daily_limit/enabled）、轮询 300 秒、失败重试 3 次（1/2/4 秒退避）、陈旧阈值 15 分钟、每日额度 100000（UTC 00:00 / 北京时间 08:00 重置）。
- 新增 `connections.load_penalty`：默认启用、仅 cf456/cf789、起始 100 连接、最大扣 10 分；只影响推荐/排序与规则指标，不改基础评分和历史。
- 新增 `connection_minute`、`cf_account_stats`、`cf_history` 表；`/api/cf/status`、`/api/cf/history`、`/api/cf/test`、`/api/cf/refresh`、`/api/connections/stats`。
- 规则指标新增：`provider_connections`、`set_connections`、`connections_new_5m`、`connections_avg_5m`、`cf_requests_today`、`cf_used_pct`、`cf_remaining_pct`、`cf_request_rate_5m`、`cf_errors_today`、`cf_data_age_sec`、`cf_data_fresh`；CF 陈旧时额度类指标返回空，不触发规则。
- 设置接口对 CF Token 脱敏；配置导出默认不含 CF Token；留空保存保留原 Token。
- 资源页新增“CF 账户与连接负载”卡片区（账户配置/测试/状态/进度条/请求曲线/连接曲线/负载惩罚配置）；推荐、研究、日志显示负载扣分。

## 被动流量观测（v24，只读采集）

- 只读轮询 mihomo `/connections`（默认 1 秒一次；loadavg 超过阈值时退到 5 秒），按连接累计字节做增量，计算每秒速率，按分钟汇总写入 `agent.db` 的 `passive_minute` 表。
- 采集线程由 `passive_traffic.enabled` 控制，默认开启；不主动测速、不修改 mihomo 配置、不参与调度决策。
- 已排除探测器流量：`__probe_*`/`__rep_*` 节点与 `www.gstatic.com` 等探测 host；内置策略（DIRECT/REJECT 等）不计入。
- 记录字段：节点、提供商、上行/下行字节、活跃秒、空闲秒、低速秒、最大连接数、新连接数、会话数、峰值/平均/p50/p90/p10 Mbps。
- 配置：`passive_traffic.{enabled,interval_sec,busy_loadavg,busy_interval_sec,min_active_mbps,stall_mbps,max_connections,recent_seconds,exclude_hosts,exclude_node_prefixes}`；保留天数 `database.passive_days`（默认 14）。
- 接口：
  - `GET /api/passive/live`：当前实时总速率、节点实时速率、Top 活跃连接、最近约 3 分钟序列。
  - `GET /api/passive/overview?hours=24`：节点排行；CF 按优选域名/proxy IP/组合汇总；最近切换前后 5 分钟对照。
  - `GET /api/passive/series?node=<节点>&hours=6`：单节点分钟级序列。
- 前端：「智能调度」新增「流量观测」页签（`PassiveTrafficPanel.vue`），展示实时速率、活跃连接、节点排行、CF 域名/IP/组合汇总与切换对照；每 2 秒刷新实时，15 秒刷新汇总。
- 说明：`p50/p90` 是分钟级均值的活跃秒加权近似；样本少时标注“样本少”，不据此改变调度。

## 访问控制（v25，仅局域网）

- 51890 仍然是 `0.0.0.0`，但 HTTP 层加了来源 ACL（`agent/access.py`）：
  - 允许：回环（127.0.0.0/8、::1）+ 局域网（10/8、172.16/12、192.168/16、169.254/16、100.64/10、fc00::/7、fe80::/10）；
  - 允许路由器自身网卡网段（`allow_local_subnets`）：手机用路由器全局 IPv6 地址访问时也能通过；
  - 公网来源直接 `403`；`allow_networks` / `deny_networks` 可精确放行或封禁（deny 优先）。
- Host 校验（`host_check`，默认开）：只接受 IP 字面量、单段主机名、`.lan/.local/.home.arpa/.internal/.localdomain` 后缀，以及 `allowed_hosts` 里显式列出的域名；公网域名 Host 一律 403（防 DNS 重绑定）。
- CORS：默认只回显通过 Host 校验的 Origin；`cors_any_origin` 默认关。
- 含密钥导出（`/api/config/export?include_secrets=1`、`/api/config-center/export&secrets=1`）默认只允许回环来源；内网需要显式打开 `allow_secret_export_private`。
- 设置接口不允许通过 API 打开 `allow_public`（需手工编辑 config.json）。
- `/api/health` 返回当前来源判定：`access.{source,loopback,lan,secret_export,secret_export_reason,allow_public,host_check}`，页面顶部徽章和「设置 → ⑮ 访问控制」都读它。
- 配置项在 `router.access`：`enabled`、`allow_loopback`、`allow_private`、`allow_local_subnets`、`allow_networks`、`deny_networks`、`allow_public`、`host_check`、`allowed_hosts`、`cors_any_origin`、`secret_export_local_only`、`allow_secret_export_private`。保存后即时生效，不需要重启。

## 工程化与运维脚本（v26）

- `pyproject.toml` + `.python-version`：声明 `requires-python >= 3.9`，ruff `target-version = "py39"`；
  本地用 Python 3.14 开发时也会直接拦下 `match` / `X | None` / `removeprefix` 等 3.10+ 语法。
- CI：`.github/workflows/unit-tests.yml` 新增 `router-ui-python` job，在 Python 3.9 上跑 `ruff check .`
  与 `python -m unittest discover -s tests`；`push` 触发分支追加 `feat/**`（此前只有 `main`，特性分支从未过 CI）。
- 脚本（`metacubexd-src/scripts/`）：
  - `deploy-router-ui.py`：备份 → 上传 agent 与 UI → 切换目录 → 重启 procd → 写 `/opt/router-ui/DEPLOYED`
    （含 commit、时间戳、文件哈希）→ 校验 `/api/health`；支持 `--rollback <stamp>`。
  - `sync-router-ui.py`：两份 router-ui 副本（根目录工作副本与仓库内被跟踪副本）的一致性校验/同步，
    默认 `--check` 不一致即退出 1。
- 版本号唯一来源 `agent/version.py` 的 `AGENT_VERSION`：`/api/health/overview`、数据包元数据、
  HTTP `Server` 头都读它，不再有多处硬编码。
- 死键清理：移除 `sampling.active_concurrency`、`sampling.active_max_nodes`、`passive_traffic.store_days`
  （真正生效的是 `sampling.active.*` 与 `database.passive_days`）。
- `/api/passive/overview` 增加 15 秒缓存并移出 `engine.lock`，避免重查询拖住调度线程。

## 子系统错误可见化（v27）

- `engine.subsystem_errors`：`node_stats`、`node_stats_maintain`、`db_prune` 三处原本是
  `except Exception: pass`，现在失败会记录 `{count,message,ts}`，并在
  `/api/health/overview` 的 `subsystem_errors` 字段暴露；成功一次即清除。
- 目的：机场改名、长期统计库写入失败、prune 失败这类问题不再静默。
- 仍保留的 `except`：只读探测与非关键 fallback（如 `os.statvfs` 不可用），
  这些失败不影响调度正确性。
- 未做（后续可接）：`engine.py` 拆分（7153 行 / 161 方法）、
  `web.py` 的 75 个 `if path ==` 改路由表。

## 引擎拆分与模块边界（v28）

- `engine.py` 从 7,178 行拆出 4 个 mixin（当时降到约 4,823 行 / 119 个方法）。之后又新增后台任务与 tick 分段计时，现为 **5,372 行 / 146 个方法**——拆分把职责分开了，但 Engine 本身仍是最大的类。原 168 个方法里有 49 个按职责**原样**搬进 4 个 mixin，方法体逐字未改：
  - `engine_cf.py`（`CfMixin`，12 个方法）：CF 账户用量、额度百分比、陈旧判定、`cf_scope_summary`；
  - `engine_egress.py`（`EgressMixin`，26 个）：出口 IP 单元、代表探测、同 IP 优先、`egress_overview` / `egress_switch` / `egress_ip_history`；
  - `engine_passive.py`（`PassiveMixin`，7 个）：被动观测的 3 个读接口与聚合；
  - `engine_admin.py`（`AdminMixin`，12 个）：健康总览、配置诊断、存储/资源、数据包导出；
  - `engine_common.py`：评分原语与常量（`latency_score`、`stability_score`、`normalize_sample_rows`、`sample_ok_delay`、`is_builtin`、`BUILTIN_POLICIES`、`KERNEL_TOTAL_KEY`），供各 mixin 共用，避免 mixin 反向 import `engine` 造成循环依赖。
- `class Engine(CfMixin, EgressMixin, PassiveMixin, AdminMixin)`；对外签名、`__all__`、`from agent.engine import ...` 的用法全部不变，`web.py` 与测试无需改动。
- 部署脚本 `scripts/deploy-router-ui.py` 的 `AGENT_FILES` 已包含 5 个新模块，否则会出现“上传了 engine.py 但缺 mixin”的启动失败。

## 接口级测试（v29）

- 新增 `tests/test_web.py`：真实启动 `ThreadingHTTPServer`（仅绑 127.0.0.1、随机端口）+ 桩 `Engine`，覆盖 13 条 HTTP 行为：
  - 访问控制：回环放行、禁用回环后 403、公网 Host 403（防 DNS 重绑定）、未知路径 404、静态首页 200；
  - 密钥导出：脱敏导出三处密钥均为空、回环允许 `include_secrets=1`、非回环拒绝并返回中文原因；
  - CORS：只回显内网 Origin，公网 Origin 不回显；OPTIONS 返回 204；
  - 设置校验：非法网段 400、通过 API 开启 `allow_public` 400。
- 后端测试总数 84 → **97**，全部通过；ruff（target py39）0 错误；两份 router-ui 副本一致。
- 意义：`web.py` 现有 75 个端点此前零自动化覆盖，本次先兜住“安全边界 + 设置校验 + 静态服务”三条主线，为后续把 75 个 `if path ==` 改成路由表提供回归网。

## tick 瘦身与探测后台化（v30）

实测背景（路由器 QWRT 21.02，4 核 aarch64）：`/api/resources` 的 `tick` 曾为 **p50 12.8 s / max 62.2 s**，`rules` 阶段 4.2 s，`egress_probe` 6 s（尖峰 20 s），`hot_probe` 4.5 s。逐项定位并修掉：

| 改动                                                                  | 作用                                                                 | 效果（实测）                                              |
| --------------------------------------------------------------------- | -------------------------------------------------------------------- | --------------------------------------------------------- |
| `prune` + `node_stats.maintain` 移到单飞后台线程                      | 300MB 库清理不再占 tick                                              | `maintenance.last_ms` 0.9–3.4 s，不进 `tick_ms`           |
| `tick` 增加 `tick_phases` 分段计时（存 `metrics` 表，`tick_phase:*`） | 能直接看出是谁慢                                                     | `/api/resources` 返回 `tick_phases`（last/avg/max/count） |
| `metric_value_v2` 惰性评分                                            | `traffic_used_gb`/`cf_*`/`connections`/`node_count` 不再触发全量评分 | `rules` 4.2 s → 3.4 s                                     |
| `group_usable_count` 不再无条件跑 `leaf_scores`                       | 764 成员的组少跑一次全量重算                                         | `rules` → 3.0 s                                           |
| 规则轮内指标记忆（`_metric_memo`）                                    | 一轮 122 次求值只有 41 个不同 `(metric, scope)`                      | `rules` p50 1.4–1.7 s                                     |
| `egress_rep_probe` 移到后台线程（间隔 420 s，最坏 20 s）              | 代表探测不占 tick                                                    | `egress_probe` 相位 6 s → **2–6 ms**                      |
| `hot_probe` 移到后台线程（每 60 s 一次）                              | 当前节点热探测不占 tick                                              | `hot_probe` 相位 4.5 s → **2–3 ms**                       |

保证行为不变的约束（都有单测）：

- `hot_probe()` / `egress_rep_probe()` 的公开同步接口**不变**，只在 `tick()` 里改成 `_spawn_*` 单飞线程；
- 后台状态分别暴露为 `/api/resources` 的 `maintenance` / `egress_probe` / `hot_probe`（含 `running/last_ms/ok/error/tested`）；
- 后台线程出错写入 `subsystem_errors`；`stop()` 会 join（10 s 上限），避免退出时残留线程写库。

结果：稳态 `tick` **p50 1.7 s**（此前 12.8 s），`tick_ok=1`，`last_error` 空。剩余偶发尖峰来自周期任务：`snapshots`（每 300 s，约 4.3 s）、`active_probe`（约 2.1 s）、`refresh` 全量 provider 同步（启动首轮 26 s）。

## 剩余三处探测后台化（v31）

同一套单飞后台线程模式，把 tick 里最后三个重动作移出主线程：

| 动作                                 | 后台耗时（实测）                    | tick 内相位              | 后台状态字段    |
| ------------------------------------ | ----------------------------------- | ------------------------ | --------------- |
| `active_probe` 主动补测              | 1.2 s                               | 1–2 ms                   | `active_probe`  |
| `record_node_snapshots` 节点评分快照 | 0.3 s（尖峰 4.4 s 已消失）          | 0–2 ms                   | `snapshots`     |
| provider 全量同步（`refresh` 内）    | **27.3 s**（启动首轮，9868 行样本） | 50–76 ms（只取 proxies） | `provider_sync` |

- `refresh()` 现在只做 `get_proxies` + 手动切换检测 + 版本号；provider 同步（`get_providers`、`build_fingerprint_map`、`collect_samples`、样本入库、`node_provider_map`、`update_providers`、`node_stats.reconcile`）在 `_provider_sync_once` 里，由 `_spawn_provider_sync` 单飞触发。
- 公开同步 API（`active_probe()` / `record_node_snapshots()` / `refresh()`）签名不变，`/api/*` 里手动触发仍同步。
- `/api/resources` 新增 `active_probe`、`snapshots`、`provider_sync` 状态（`running/last_ms/ok/error/tested|nodes`），出错同样进 `subsystem_errors`。
- 实测（部署 stamp `20261225-210943`）：稳态 `tick` **p50 1.8 s**（1.83 / 1.73 / 1.90 s，`tick_ok=1`），首轮 31.5 s 里 `rules` 冷缓存 26.8 s 属一次性开销。
- 仍未移出 tick：`record_group_metrics`（每 300 s 一次，约 1.5 s，`snapshots` 相位里剩下的那部分）。

## 路由表化与最后收尾（v32）

1. **`record_group_metrics` 后台化**：`tick` 每 90 秒只判断 `now - last_group_metrics >= 300`，到期才 `_spawn_group_metrics(now)`；单飞锁 `_group_metrics_lock`，状态在 `/api/resources.group_metrics`（`running/last_ms/ok/error`）。
2. **前端展示**：`ResourcesPanel.vue` 新增两块——“调度分段耗时（最近 2 小时）”表（读 `/api/resources` 的 `tick_phases`，阶段中文名 + 最近/平均/最大/样本数）和“后台任务状态”卡片（maintenance / egress_probe / hot_probe / active_probe / snapshots / provider_sync / group_metrics，显示运行中/正常/失败/未运行、最近耗时、约间隔、最近运行时间与错误）。UI 构建后随部署一并更新到 `/cus/mihomo/ui`。
3. **`web.py` 路由表化**：`do_GET` 的 40 个 `if path ==` 分支和 `do_POST` 的 34 个分支（外加 POST `apply/apply-restart` 双路径）用 AST 逐个抽成方法（`_get_<路径>` / `_post_<路径>`，共 76 个），模块级 `GET_ROUTES`（41 条）/ `POST_ROUTES`（36 条）映射 path → 方法名，`do_GET`/`do_POST` 只做 `getattr(self, handler)(path, query|body)` 派发；`/`、`/index.html` 仍走静态 `_static("index.html")`。
   - 覆盖校验：新旧 path 集合逐一比对，唯一差集是差集（`/`、`/index.html` 由派发里的静态分支处理），其余完全一致。
   - 回归：部署前后对路由器 44 条 GET 路由（41 API + `/`、`/index.html`、未知路径）逐一比较 HTTP 状态码，**0 差异**；POST 未知路径 404、`POST /api/settings {}` 200。
4. **`except Exception: pass` 收敛**：71 → **26**。engine/engine_egress/engine_admin/nodestats/configcenter 共 45 处改为 `self._record_subsystem_error(<函数名>, exc)`（nodestats/configcenter 用 `self.engine._record_subsystem_error`），错误进 `/api/health/overview.subsystem_errors`。保留的 26 处：`stop()` 关机保护（8）、锁 `release()` 保护（7）、模块级函数无 `self`（2，configcenter 的 `detect_mihomo_process` 回退成 pass）、db.py 6、cloudflare/config/passive/egress 各 1。

部署 stamp `20261225-212519`（含 UI）→ `20261225-213450`（路由表化 + 异常收敛）；123 条测试通过、ruff 0、副本一致、`subsystem_errors {}`。

## 单库 + 统一身份（v33）

把「双库双写」和「两套节点身份」合并成一套：

- **统一身份**：新增 `agent/identity.py`。
  - `node_fingerprint(provider, node)`：对节点全字段做 sha1（20 位，去掉 `name`）——原 `nodestats._node_fingerprint` 的实现，`nodestats` 改为直接调用它；
  - `uid_from_fingerprint(provider, fp)` → `uid` = sha1(provider|fp)[:24]，与 `node_stats` 既有 `uid` 完全一致；
  - `endpoint_fp(provider, node)`：旧的 16 位 sha1(provider|type|server|port)，`mihomo.fingerprint` 改为委托它，`samples.fp` 语义不变。
  - `agent.db.samples` 新增 `uid` 列（`ALTER TABLE` 迁移 + `idx_samples_uid_ts`）；`DB.insert_samples` 接受 8 或 9 元组，8 元组用 `engine.uid_map`（`DB.uid_resolver`）自动补 `uid`，旧调用点和测试无需改。`samples_since` / `latest_samples` 多返回 `uid`。
- **单库**：`node_stats` 默认使用 `agent.db`（不再单独开 `node_stats.db`），表全部改名为 `ns_` 前缀（`ns_identities / ns_samples / ns_snapshots / ns_hourly / ns_scoring_versions / ns_meta`）。显式配置 `node_stats.path` 时仍保留独立文件。
- **迁移**：`_ensure_db` 检测到旧的 `data_dir/node_stats.db` 且 `ns_identities` 为空时，`ATTACH` 后逐表 `INSERT OR IGNORE ... SELECT`，成功后把旧文件改名为 `node_stats.db.migrated-<ts>`；第二次启动不再重复导入。
- **容量控制**：合并后 `agent.db` 从 346MB 变为约 470MB。`db.prune` 的 size-cap 逻辑只清 agent.db 自己的表；`node_stats._prune` 在共享库模式下只做保留期删除、**不做 size-cap 与 VACUUM**（避免锁住共享库）。实测 `database.max_mb` 由 600 改为 800（`/opt` 分区 27GB 可用），WAL 合并后会自行 checkpoint 回 8MB 左右。

实测（路由器，2026-12-25）：

- 迁移：`ns_identities` 763、`ns_samples` 445338、`ns_snapshots` 191498、`ns_hourly` 22061、`ns_scoring_versions` 1；旧 `node_stats.db` 已改为 `node_stats.db.migrated-20261225-220005`。
- 空跑耗时：建表 0.03 s + 拷贝 10.1 s，合并文件 454MB；`/opt` 仍有 27GB。
- 新写入样本自动带 uid：最近 25 分钟 3671 条里 2741 条有 uid（其余是同步前历史与 `__probe_*` 内部节点）。
- `/api/node-stats/overview` 返回 200，`info.path` 指向 `/opt/router-ui/data/agent.db`；`subsystem_errors {}`。
- 部署过程中发现一个真实 bug 并修复：SCHEMA 里的新索引 `idx_samples_uid_ts ON samples(uid, ts)` 在旧库（还没有 uid 列）上执行会报 `no such column: uid`，导致 agent 起不来；已将其只放在 `_migrate()` 里（先 ALTER 再建索引），新库仍由 `_migrate()` 建索引。

测试：132 条通过（新增 `tests/test_identity.py` 5 条 + `tests/test_nodestats.py::SharedDbTest` 4 条）；ruff 0 错误；副本一致。

## UI 空白页排查与修复（v34）

现象：升级 UI 后打开 `http://10.10.10.1:9090/ui/` 是白屏。

原因：mihomo 的 `external-ui: /cus/mihomo/ui` 把整个面板挂在 **`/ui/` 子路径**下。
第一次 `nuxt generate` 是在默认 base `/` 下构建的，`index.html` 引用了绝对路径
`/_nuxt/...`；`curl /ui/` 返回 200（index 正常），但资源请求 `/_nuxt/*.js` 全 404：

```
/ui/                  200
/_nuxt/Dn-ZhaO9.js    404   <- 绝对路径，挂错层级
/ui/_nuxt/Dn-ZhaO9.js 200   <- 相对路径才对
```

修复：用 `NUXT_APP_BASE_URL=./` 重新构建（`packages/ui` 下 `nuxt.mjs generate`），
`index.html` 改为 `./_nuxt/...`，重新部署后原地址正常加载；新加的「调度分段耗时/后台任务状态」面板也在 bundle 里。

防复发：`scripts/deploy-router-ui.py` 新增 `check_ui_base()` —— 构建产物 `index.html`
里出现 `/_nuxt/` 而没出现 `./_nuxt/` 时直接拒绝部署并提示用 `NUXT_APP_BASE_URL=./` 重建。

## 二次拆分与工程收尾（v35）

- `engine.py` 二次拆分：`RulesMixin`（`engine_rules.py`，1,521 行，指标求值/条件树/规则校验与动作 v1+v2）、`ScoringMixin`（`engine_scoring.py`，791 行，评分/颜色/历史），`engine.py` 3,098 行 / 98 方法；MRO：`CfMixin, EgressMixin, PassiveMixin, AdminMixin, RulesMixin, ScoringMixin`。方法体逐字搬移，132→135 条测试全部通过。
- 新增 `ARCHITECTURE.md`：模块职责表、Engine 混入规则、单库数据模型（调度表 + `ns_*`）、统一身份、tick 与后台任务、HTTP 路由表、前端 tab、**新增功能 8 步清单**、踩坑记录、测试与覆盖率。
- 慢接口加 TTL 缓存（`/api/recommendations` 8s、`/api/egress/groups` 8s、`/api/node-stats/overview` 15s），缓存于切换/写入时清空。
- CF 节点前缀不再写死：`passive.cf_account_re(accounts)` 从 `cloudflare.accounts` 生成，默认仅作 fallback。
- 部署脚本新增 `prune_backups()`：只保留最新 10 个 agent tar、10 个 config bak、3 个 ui 备份。
- 旧库迁移回归测试（`test_identity.py::DbMigrationTest`）：旧 `samples` 无 `uid` 列时打开库可成功迁移并建索引。
- 新增 `tests/test_architecture.py` 硬约束：单模块 ≤3400 行、单类 ≤120 方法（超限即测试失败），防止巨型类回归；测试总数 135 → 137。
- 文档修正：`需求-v1.md` 旧“独立数据库”段落标注已过时；**两份副本合并为单一真源**：工作区 `router-ui` 现是指向 `metacubexd-src/router-ui` 的目录联接（junction），`sync-router-ui.py` 检测同源后直接报 OK。
- 仓库：metacubexd-src 已提交 `6f70178`（37 文件）；根仓库首次提交 `e64dce6`（文档 + 根忽略规则，忽略 junction）。未推送远程。

## 出口代表轮询 Top-K（v36）

背景：出口代表轮询（每 420 s 对 `__rep_cf456`/`__rep_cf789` 整组 `group_delay`，50 个代表全测）两个组合计约 **20,571 次/天**，占 CF 相关延迟测试的 84%。

改动（`egress.*` 新增配置，默认开启，关闭即回退现在的全量行为）：

| 键                               | 默认  | 说明                                         |
| -------------------------------- | ----- | -------------------------------------------- |
| `rep_topk_enabled`               | true  | 开关；关掉回退全量                           |
| `rep_topk_count`                 | 5     | 只轮询最优 K 个备选 IP 组（1–20）            |
| `rep_topk_candidate_min_score`   | 60    | 备选合规最低分（独立于 `same_ip_min_score`） |
| `rep_topk_candidate_max_age_sec` | 840   | 备选样本有效期（秒）                         |
| `rep_topk_full_interval_sec`     | 21600 | 周期全量刷新（6 h，0=关）                    |
| `rep_topk_full_cooldown_sec`     | 300   | 两次全量最小间隔                             |
| `rep_topk_full_max_per_hour`     | 6     | 每小时全量上限                               |

行为：

- 每轮按代表节点有效分排序，排除当前 IP 组、低于分数线、stale/过期的，取前 K 个 IP 组，逐个 `_egress_probe_single`（走 `__probe_*` 组），不再调用 `group_delay(__rep_*)`；
- 首轮/当前 IP 变化/候选丢失（<K）/候选失效（失败或分数低）/样本过期/周期到期 → 触发一次全量 `group_delay(__rep_*)` 并重新补满 K；
- 全量受 cooldown 与每小时上限约束；全量后仍不足 K 则保留可用数量，下轮再试；
- `egress_overview` 每个 provider 新增 `rep_topk_enabled`、`rep_topk_count`、`rep_topk_ips`、`rep_full_last_ts`、`rep_full_last_reason`；CF 同 IP 分组页显示“Top-K 备选 K 个（当前选了 n 个）”、备选 IP 列表和上次全量时间；
- 设置页“同出口 IP 分组”新增开关 + K + 分数线 + 周期/冷却/上限/有效期字段。
- 测试：新增 `EgressTopKTest` 3 条（首轮全量后只测 K、失效触发全量、关闭回退全量）；总数 137 → 140。

注意：只测 Top-K 后，其它 IP 组代表的样本超过 `stale_minutes` 会变 stale，`group_usable_count` / `group_qualified_count` 对 cf456/cf789 的计数会从约 55 降到约 K+当前（现有规则阈值 ≥1/<1 仍成立）；`best_score`/`score_delta` 取最大值基本不变。

## 站点可达性体检与同 IP 筛选（v37）

背景：CF 节点的 `proxyip` 对部分 Cloudflare 托管站点会失败（`locmod.com`、`www.xgdn.com` 等出现 `ERR_CONNECTION_CLOSED`），而 gstatic 延迟分很高也照无不误。实测 50 个代表里约一半能过、一半不能，属 IP 组（proxyip）级别差异。

- 新配置（`egress.*`，默认开，可自定义）：`site_check_enabled`、`site_check_sites`（默认 3 个：locmod / xgdn / cloudflare；空=停用）、`site_check_rounds`（3）、`site_check_pass_ratio`（0.5）、`site_check_min_pass`（0=全部站点都要通过）、`site_check_interval_sec`（14400=4h，0=只手动）、`site_check_timeout_ms`（8000）、`site_check_max_age_sec`（43200）、`site_gate_enabled`。
- 体检：后台单飞线程，对每个出口组的 `__rep_*` 50 个代表分别用 `group_delay(url=站点)` 测 `rounds` 轮；`group_delay` 只返回成功节点，未返回的代表也记 `ok=0`（关键，否则失败会被当未知放行）。结果写 `site_probe(ts, group, ip, site, round_no, ok, delay)`（保留 `database.site_days=7` 天），并重建 `site_ok` 缓存。
- 筛选：`_egress_topk_select` 与 `resolve_action_target_detail`（`best_leaf` / `set:`）对出口组过滤“已知站点不合格且未过期”的 IP 组（未知放行、全失败时回退不拦逻辑）；局部参数 `same_ip_min_score` 不变。
- 接口/UI：`POST /api/egress/site-check` 手动触发（已有运行时返回 started=false）；`/api/egress/groups` 增加 `site_check` 状态、每个 provider 的 `site_check_ts/site_ok_count`、每个 IP 组 `site_ok / site_pass_count / site_total / site_results`；设置页新增体检配置区，CF 同 IP 分组页新增「站点体检」按钮与每个 IP 组的 `站点 ✓x/3` 徽标（悬停看各站成功率）。
- 线上首轮实测：cf456 50 个 IP 组 27 过 / 23 败，cf789 26 过 / 24 败；两组当前 IP 都是 `0/3`（正是打不开两个站的原因）；Top-K 备选自动切到了合格 IP。耗时约 119 s / 900 行。
- 测试：`EgressSiteCheckTest` 3 条（体检写入/门禁过滤/重载与 best_leaf 跳过失败 IP）；总数 144；ruff 0。

### 备选（Top-K）排序与不足补齐（v37 补充）

- `_egress_topk_select` 排序改为：站点体检 ✓（`site_ok=true`）的 IP 组优先，未知其次，已知 ✗ 不选；同档按有效分降序。
- 新增 `egress.rep_topk_fill_site_ok`（默认 true）：当候选不足 K 个时，从站点 ✓ 的 IP 组里按“旧分数高优先（无旧分最后）”补足；补入项标 `pending`，下一轮代表轮询会测它们（pending 不会误触发全量补齐），测出分数后转为正式候选。
- CF 同 IP 分组页排序：当前 → 站点 ✓ → 未知 → 站点 ✗，同档按分数/合格数/IP。
- 测试 149 条。

## proxyip 地区显示 + CheckProxyIP 预筛 + IPv6/非443（v38）

- 新配置 `egress.proxyip_geo_dir="/www"`；agent 按 mtime 缓存读取 `/www/proxyip_geo_<provider>.json`，`egress_overview` 每个 IP 组返回 `geo`（country/region/city/asn/org/loc/timezone…）、每个 provider 返回 `geo_ts`；CF 同 IP 分组页在每个 IP 旁显示 `国家 · 城市 · ASN · 机构`。
- sub2 脚本流程改为 **Worker `/resolve` 优先**（`https://check.proxyip.dns123.de5.net/resolve?proxyip=域名` → 50 个 `ip:443`）；失败/空/少于 `PROXYIP_RESOLVE_MIN_IPS=5` 时回退本地 mosdns 解析并取并集；随后 Worker `/check` 逐目标预筛（batch=1、并发 32、2 轮、`MIN_OK=1`、timeout 120s、probe 10s、`require_ipv4=1`、retry=0），只保留通过目标再展开节点；Worker 不可用/全失败 fail-open 回退候选列表。
- 支持 IPv4 / IPv4:port / `[IPv6]` / `[IPv6]:port`：节点 path `/proxyip=<target>`，节点名 443 `{server}-{ip}`、非 443 `{server}-p{port}-{ip}`（结尾仍是 IP，agent 可解析）；geo 文件按规范化 IP 存。
- agent `_proxy_ip_of` 改用 `ipaddress`（IPv4+IPv6），IP 组排序改用 `_ip_sort_key` 安全键；`egress.large_group_threshold=80`。
- 线上实测（2026-12-27）：cf456 27/50 通过 → 162 节点；cf789 28/50 通过 → 168 节点；provider PUT 刷新成功；tests 151。
