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
