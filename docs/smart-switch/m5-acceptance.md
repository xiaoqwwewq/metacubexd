# M5 部署与验收记录（2026-12-16）

环境：路由器 QWRT（10.10.10.1）、mihomo v1.19.33、Python 3.9.18。
代码：分支 `feat/smart-switch-engine`，提交 `12072fd`（引擎修复 + 静态面板托管）及以上。

## 1. 部署内容

| 项                 | 路径 / 值                                                                                                                                        |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| 引擎目录（新增）   | `/opt/metacubexd-switch/`（engine.py、smartswitch/、config.json、rules.json、traffic.db、engine.log、ui/）                                       |
| procd 服务（新增） | `/etc/init.d/metacubexd-switch`；已 `enable`（`/etc/rc.d/S99metacubexd-switch`）                                                                 |
| 配置               | controller `http://127.0.0.1:9090`；`lan: true` → 监听 `0.0.0.0:9095`；`dry_run: true`；`listen_port: 9095`；`ui_dir: /opt/metacubexd-switch/ui` |
| 阶段 A 面板        | 引擎自带静态托管：`http://10.10.10.1:9095/`（绝对路径构建，独立于 external-ui）                                                                  |
| 阶段 B 面板        | 相对路径构建（`NUXT_APP_BASE_URL=./`）已覆盖到 `/cus/mihomo/ui`，`http://10.10.10.1:9090/ui/` 可见「智能切换」                                   |
| 备份               | `/opt/metacubexd-switch/backups/cus-mihomo-ui-20261216.tar.gz`（2.5 MB，原 external-ui 整目录）                                                  |
| 回滚脚本           | `/opt/metacubexd-switch/rollback-ui.sh`（只还原 `/cus/mihomo/ui`）                                                                               |

未改动：`config.yaml`、`/etc/config/*`、既有 init 脚本、crontab、防火墙、mosdns、`/cus/bin/mihomo`。

## 2. 真实数据验证

| 检查     | 结果                                                                                                                                |
| -------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| 指标规模 | 262 节点 / 29 策略组 / 5 提供商，与实测基线一致                                                                                     |
| 诊断     | 20 条：`🔄 机场省流节点自动` 单成员；cf456 / cf789 / bianyi 可用率 <50%；若干 follow 组（info）                                     |
| 干跑决策 | `🚀 节点选择`：`✈ cf789节点 → 🔄 机场高级节点自动`（87 分），`result=would-switch`，不下发                                          |
| 流量记账 | 活跃节点 `cf789-…-12` 今日累计约 6.6 MB；`unattributed` 有少量记录                                                                  |
| 页面     | 浏览器打开 `#/smart-switch`：引擎在线、干跑中、KPI（当前在用 ✈ cf789节点 / 最佳候选 机场高级 87）、组排行、最近判定、诊断均正常渲染 |
| 引擎资源 | 进程 RSS ≈ 25 MB（VmSize ≈ 30 MB），采样 CPU 0%，/opt 余量 27.3 GB，traffic.db 约 0.2 MB（含 WAL）                                  |

## 3. 部署过程中发现并修复的问题

1. **metrics 线程崩溃**：`build_groups` 把 `group_traffic` 里的 `[up, down]` 列表当 dict 用（`AttributeError: 'list' object has no attribute 'get'`），导致启动第一轮后指标不再刷新。
   已修：`_normalize_traffic` 同时接受 list / tuple / dict；`engine.py` 两个循环都加 try/except，异常记日志后继续下一轮；单测新增 `test_group_traffic_accepts_pair_or_dict`（引擎 10 项、决策 14 项全部通过）。
   修复后验证：`lastPollAt` 持续前进、节点流量非 0、`/api/decisions` 每次 tick 更新。
2. **本地 dev server 无法启动**（`rolldown-vite` 的 `unhandledErrors`）；生产 `generate` / `build` 正常，部署与验证均以构建产物为准。
3. **0.0.0.0 与 CORS**：`lan: true` 现在会真正绑定 `0.0.0.0`（此前只加 CORS 头仍绑 127.0.0.1）。

## 4. 当前状态与待办

- 引擎在干跑模式运行（`dry_run: true`），已开启开机自启。
- 需观察 24 h 的 `would-switch` 日志后，在页面点「结束干跑」才会真正执行切换（`PUT /proxies/{组}`）。
- 安全提示：当前 `9095` 在 LAN 上无 token（与 9090 现状一致）；建议在 `config.json` 设置 `token`，并在面板「设置」里填入同一个 token。
- 回滚：
  - 还原 external-ui：`sh /opt/metacubexd-switch/rollback-ui.sh`
  - 停用引擎：`/etc/init.d/metacubexd-switch stop; /etc/init.d/metacubexd-switch disable`
  - 彻底移除：`sh /opt/metacubexd-switch/uninstall.sh`
