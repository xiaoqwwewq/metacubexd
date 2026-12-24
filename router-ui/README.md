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
  dev-config.json   # 本机只读联调配置示例
```

## 本机联调（只读）

```bash
cd router-ui
python -m agent --config dev-config.json --once   # 跑一轮并打印状态
python -m agent --config dev-recommend.json       # 常驻，mode=recommend，只记录不切换
python -m unittest discover -s tests              # 单元测试
```

`dev-config.json` 的 `mihomo.base_url` 指向路由器 `http://10.10.10.1:9090`，
`mode` 默认 `off`；`recommend` 只记录推荐，不调用 PUT。

## 配置要点（config.json）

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
