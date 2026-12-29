# FILE-INVENTORY.md — 文件清单与职责

> 用途：读这一份就知道项目里每个文件是做什么的。
> 同步规则：门禁 `router-ui/tests/test_file_inventory.py`（CI `unit-tests.yml` → `router-ui-python` job，Python 3.9）强制本文与代码树一致——**范围目录内每个文件、以及 §0 列出的每个显式范围文件都必须在本文出现**（写目录前缀视为覆盖其下文件，但范围根目录与泛祖先本身不算逐文件登记），且**文中反引号内含 `/` 的路径必须真实存在**。新增文件 → 同一提交补条目；删除/改名 → 删条目。
> 路径约定：仓库路径相对 `metacubexd-src/` 仓库根；带 `./` 前缀的相对外层工作区根（E:\节点统计切换）。干净检出（CI，无外层 `router-env.md` 标记）时，外层工作区路径（`router-data/...`）跳过死链校验，本地开发工作区仍校验。

## 0. 覆盖范围与兜底条款

- **门禁强制范围**（每个文件必须出现在本文，含本文自身 `FILE-INVENTORY.md`）：
  - 目录：`router-ui/`、`scripts/`、`router-config/`、`packages/ui/components/scheduler/`、`packages/ui/composables/scheduler/`
  - 显式文件：`packages/ui/pages/scheduler.vue`、`packages/ui/pages/proxies.vue`、`packages/ui/composables/useSchedulerApi.ts`、`packages/ui/composables/useProxyNode.ts`、`packages/ui/composables/useEffectiveNodeData.ts`、`packages/ui/components/Sidebar.vue`、`packages/ui/components/MobileBottomNav.vue`、`packages/ui/components/Latency.vue`、`packages/ui/components/ProxyNodeCard.vue`、`packages/ui/components/ProxiesSortSelect.vue`、`packages/ui/stores/backendNodes.ts`、`packages/ui/utils/nodeScoring.ts`、`packages/ui/utils/index.ts`、`packages/ui/utils/__tests__/nodeScoring.spec.ts`、`packages/ui/i18n/locales/ar.json`、`packages/ui/i18n/locales/en.json`、`packages/ui/i18n/locales/fa.json`、`packages/ui/i18n/locales/fr.json`、`packages/ui/i18n/locales/ja.json`、`packages/ui/i18n/locales/ko.json`、`packages/ui/i18n/locales/ru.json`、`packages/ui/i18n/locales/zh.json`、`.github/workflows/unit-tests.yml`、`.gitignore`
- **门禁跳过的本地产物**：由仓库 `.gitignore` 忽略的本地联调文件（`router-ui/dev-config.json`、`router-ui/dev-recommend.json`、`router-ui/dev-data/`、`router-ui/*.log`、`router-ui/DEPLOYED`、`*.tar.gz`）不属于清单范围，门禁扫描时跳过。
- **新增自研文件**：同一提交在 `router-ui/tests/test_file_inventory.py` 的 `SCOPE_FILES`（或已有 `SCOPE_DIRS`）登记，并在本文加条目；否则门禁不认（显式 allowlist 机制）。
- **自研判定**：作者 `zc <zc@local>` 的提交（49 个，2026-12-16 起）为自研；其余作者（kunish / wdyzjx / 5ec1cff / dependabot / release-please 等）为上游。`apps/desktop/` 与 `packages/agent/` 经核对**无自研提交**，全为上游。
- **兜底条款**：凡未单独列出、又不在门禁强制范围内的文件 = 上游 metacubexd 文件（v1.281.1，github.com/metacubex/metacubexd）或构建产物（node_modules、.nuxt、.output、.data、dist、coverage 等，均在 `packages/ui/` 下），不逐一展开。

## 1. 外层工作区（E:\节点统计切换，外层 git 仓，跟踪 8 个文件）

| 路径                           | 职责                                                                                                                                                                                                                                                |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `./.gitignore`                 | 外层忽略规则：排除 metacubexd-src/、router-data/、router-ui/（联接）、patch_*_tmp.py，避免嵌套仓库与重复跟踪                                                                                                                                        |
| `./router-env.md`              | 路由器环境基线（2026-12-16 SSH 只读探测）：JDCloud BE6500 / QWRT / mihomo v1.19.33 配置、端口占用与产物约束——所有产物的环境契约                                                                                                                     |
| `./需求-v1.md`                 | 需求主文档 v3 + v4~v10 增补（共 68 节）；「已实现」标记为项目实际状态之真源；§63 门禁与清单、§64 审查修复、§65–67 scheduler.vue 三轮拆分、§68 ConfigCenter.vue 拆分                                                                                 |
| `./需求清单-审阅版.md`         | 早期逐条需求核对清单（来源标记【你】/【代码】/【我】/【未定】）；结论列多未填，实际状态以 需求-v1.md 为准                                                                                                                                           |
| `./优选域名分析报告.md`        | cf456/cf789 优选域名分析：各 191 节点、24h 约 16.6 万条时间线样本、评分公式与排名口径                                                                                                                                                               |
| `./优选域名-推荐.txt`          | 分析产物：推荐域名名单                                                                                                                                                                                                                              |
| `./优选域名-最差.txt`          | 分析产物：最差域名名单                                                                                                                                                                                                                              |
| `./优选域名-精简100.txt`       | 分析产物：精简前 100 名单                                                                                                                                                                                                                           |
| `./patch_proxy_backend_tmp.py` | 一次性补丁脚本（给 useProxyNode.ts 等接 effective 节点数据）；被 .gitignore 忽略，不入库                                                                                                                                                            |
| `./router-ui/`                 | 符号链接 → metacubexd-src/router-ui/（单一真源；实体见 §2）                                                                                                                                                                                         |
| `./router-data/`               | 数据区（gitignore）：router-node-data-* 节点统计快照、cf456_cf789_20261218* 导出、domain_metrics*.json、rules-_-preview.json、trace-_.png UI 调试截图、_patch__.py 一次性脚本、`router-data/script-check/`（sub2 订阅转换脚本与核对产物）、yt__.png |
| `./metacubexd-src/`            | 内层开发仓（本文所在仓库，见 §3 起）                                                                                                                                                                                                                |

## 2. router-ui — 路由器常驻调度 agent（核心交付物）

Python 3.9 纯 stdlib（零第三方依赖，PyYAML 随包 vendor）；部署于 /opt/router-ui，procd 自启，监听 51890。

### 2.1 入口与配置

| 文件                             | 职责                                                                                                                                     |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `router-ui/agent/__main__.py`    | 入口：读配置（缺失时先写默认配置）；`--once` 跑一轮 tick 并打印状态；常驻模式起 HTTP 服务（默认 0.0.0.0:51890），SIGTERM/SIGINT 优雅停机 |
| `router-ui/agent/__init__.py`    | 包标记                                                                                                                                   |
| `router-ui/agent/config.py`      | 默认配置、合并、版本迁移                                                                                                                 |
| `router-ui/agent/version.py`     | AGENT_VERSION                                                                                                                            |
| `router-ui/pyproject.toml`       | 项目元数据 + ruff 配置（target py39、line-length 100、排除 vendor）                                                                      |
| `router-ui/.python-version`      | 本地开发 Python 版本标记                                                                                                                 |
| `router-ui/etc/init.d/router-ui` | procd 自启脚本（装到路由器 /etc/init.d/）                                                                                                |
| `router-ui/static/index.html`    | 极简状态页（正式界面是 metacubexd 的 /scheduler）                                                                                        |

### 2.2 引擎与混入

Engine = CfMixin + EgressMixin + PassiveMixin + AdminMixin + RulesMixin + ScoringMixin（MRO 见 `router-ui/ARCHITECTURE.md` §1）。

| 文件                                | 职责                                                                              |
| ----------------------------------- | --------------------------------------------------------------------------------- |
| `router-ui/agent/engine.py`         | Engine 核心：初始化、生命周期、tick 管线、连接采样、刷新、切换执行（约 3.1k 行）  |
| `router-ui/agent/engine_rules.py`   | RulesMixin：指标求值（metric_value_v2）、条件树、规则校验/预览、动作执行（v1+v2） |
| `router-ui/agent/engine_scoring.py` | ScoringMixin：节点评分、颜色判定、分数历史                                        |
| `router-ui/agent/engine_egress.py`  | EgressMixin：出口 IP 单元、代表探测、同 IP 优先、proxyip geo、Top-K 轮询          |
| `router-ui/agent/engine_cf.py`      | CfMixin：Cloudflare 账户用量/额度/陈旧判定                                        |
| `router-ui/agent/engine_passive.py` | PassiveMixin：被动流量观测读接口                                                  |
| `router-ui/agent/engine_admin.py`   | AdminMixin：健康总览、配置诊断、存储/资源、数据包导出                             |
| `router-ui/agent/engine_common.py`  | 评分原语与常量（latency_score、sample_ok_delay、is_builtin 等）                   |
| `router-ui/agent/identity.py`       | 统一节点身份：node_fingerprint / node_uid / endpoint_fp                           |

### 2.3 数据与采集

| 文件                            | 职责                                                                                       |
| ------------------------------- | ------------------------------------------------------------------------------------------ |
| `router-ui/agent/db.py`         | SQLite 访问层（WAL；调度表 + ns_* 长期表；容量 prune；uid_resolver 补 uid）                |
| `router-ui/agent/nodestats.py`  | 长期节点统计 NodeStats（ns_* 表；机场更新身份对账：未变保留/新增冷启动/删除剔除/改名继承） |
| `router-ui/agent/passive.py`    | 被动采集器（1s 读 /connections，分钟聚合）                                                 |
| `router-ui/agent/mihomo.py`     | mihomo API 客户端、配置解析、指纹/uid 映射、PUT 切组                                       |
| `router-ui/agent/cloudflare.py` | Cloudflare API 客户端（账户用量/额度）                                                     |

### 2.4 规则、HTTP、通知、配置中心

| 文件                              | 职责                                                       |
| --------------------------------- | ---------------------------------------------------------- |
| `router-ui/agent/rules.py`        | 条件比较运算符（compare / eval_condition）                 |
| `router-ui/agent/web.py`          | HTTP 层：访问控制、GET_ROUTES/POST_ROUTES 路由表、静态文件 |
| `router-ui/agent/access.py`       | 访问控制策略（仅本机/局域网、Host 白名单、密钥导出限制）   |
| `router-ui/agent/notify.py`       | Telegram 通知（默认走 127.0.0.1:7890 代理）                |
| `router-ui/agent/configcenter.py` | 配置中心：探针、版本、备份、校验、应用（约 2.9k 行）       |
| `router-ui/agent/vendor/`         | 随包 PyYAML（ruff 排除；路由器无 pip，只能 vendor）        |

### 2.5 测试（router-ui/tests/，`python -m unittest discover -s tests`；CI Python 3.9）

| 文件                                     | 职责                                           |
| ---------------------------------------- | ---------------------------------------------- |
| `router-ui/tests/test_agent.py`          | engine/调度主流程测试（约 2.7k 行）            |
| `router-ui/tests/test_web.py`            | HTTP 路由与访问控制                            |
| `router-ui/tests/test_configcenter.py`   | 配置中心                                       |
| `router-ui/tests/test_nodestats.py`      | 长期统计与身份迁移                             |
| `router-ui/tests/test_passive.py`        | 被动采集                                       |
| `router-ui/tests/test_access.py`         | 访问控制策略                                   |
| `router-ui/tests/test_identity.py`       | 指纹/uid 算法                                  |
| `router-ui/tests/test_architecture.py`   | 巨型文件门禁：单模块 ≤3400 行、单类 ≤120 方法  |
| `router-ui/tests/test_file_inventory.py` | 清单同步门禁：本文 ↔ 代码树（2026-12-29 新增） |

### 2.6 文档

| 文件                        | 职责                                                                  |
| --------------------------- | --------------------------------------------------------------------- |
| `router-ui/README.md`       | 用法、配置键表、规则结构、本机联调                                    |
| `router-ui/ARCHITECTURE.md` | 架构与维护指南：模块职责、数据模型、tick 管线、混入拆分归属、门禁说明 |

## 3. packages/ui — 调度器前端

### 3.1 页面、脚本模块与 API

| 文件                                                      | 职责                                                                                                                                                                                                               |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `packages/ui/pages/scheduler.vue`                         | 调度器主页面：header/mode/tabs 壳、agent API（api/agentBase）、state 与 tab 接线、settings 壳；其余 tab 已拆为组件。**1365 行（2026-12-29 三轮拆分：6087 → 1365，已低于 1500 上限、移出基线冻结）；拆分历史见 §8** |
| `packages/ui/composables/useSchedulerApi.ts`              | 调度器页的 agent API 客户端                                                                                                                                                                                        |
| `packages/ui/composables/scheduler/types.ts`              | 调度器共享类型：Metric / Operator / RuleAction / Rule / GroupInfo / Decision / ProviderInfo / TestResult / Status                                                                                                  |
| `packages/ui/composables/scheduler/format.ts`             | 纯展示 helper：modeLabel / scoreClass / fmtTime / ruleOf / 日志文本 / formatDetail / logModeOptions / outcomeLabels / reasonLabels                                                                                 |
| `packages/ui/composables/scheduler/useSchedulerPrefs.ts`  | tab 与日志筛选偏好持久化 composable：SCHEDULER_TABS / activeTab / log 筛选 refs / saveUiPrefs / applyUiPrefs / setTab（含隐藏 'rules' tab 兼容）                                                                   |
| `packages/ui/composables/scheduler/useSchedulerEgress.ts` | 出口组映射 composable：egress meta 查询、组/提供商/内部组选项、自动填充、增删改、映射状态与样式                                                                                                                    |
| `packages/ui/composables/scheduler/useSchedulerCharts.ts` | 图表 composable：图表数据状态、loadCharts、12 个 Highcharts options 计算属性、latencyCharts/heatmapGroups；补上原先未声明的 providerUsage ref（修复 3 个既有 TS 错误）                                             |
| `packages/ui/composables/scheduler/settingsForms.ts`      | 设置表单默认值与保存 payload：ensureSettingsForms（默认值/迁移）+ buildSettingsPayload（POST /api/settings 的 payload 构造，保持原形状）。**442 行**                                                               |
| `packages/ui/composables/scheduler/configCenterSchema.ts` | 配置中心 schema：`Selection` 判别联合类型 + `SECTION_TREE` 配置目录树常量。**180 行**                                                                                                                              |
| `packages/ui/composables/scheduler/configCenterUtils.ts`  | 配置中心纯 helper：clone / fmtTime / kindLabel / defaultForDoc / parsePromptValue / errorLine / diffKindLabel / diffKindClass。**60 行**                                                                           |
| `packages/ui/composables/scheduler/useConfigCenter.ts`    | 配置中心逻辑 composable：原 ConfigCenter.vue 全部状态/计算属性/API 动作/lifecycle，返回模板绑定；api/agentBase 内部调用 useSchedulerApi()。**1452 行**                                                             |

### 3.2 面板组件

| 文件                                                               | 职责                                                                                                                                                         |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `packages/ui/components/scheduler/OverviewPanel.vue`               | 总览面板：健康与调度状态摘要                                                                                                                                 |
| `packages/ui/components/scheduler/RecommendPanel.vue`              | 推荐面板：当前推荐与历史                                                                                                                                     |
| `packages/ui/components/scheduler/RuleBuilder.vue`                 | 规则可视化编辑器（条件树编辑）。**1550 行，基线冻结**                                                                                                        |
| `packages/ui/components/scheduler/RuleGraph.vue`                   | 规则受约束连线图视图（R22）                                                                                                                                  |
| `packages/ui/components/scheduler/ConditionNode.vue`               | 条件树节点编辑器（RuleBuilder 子组件）                                                                                                                       |
| `packages/ui/components/scheduler/ConfigCenter.vue`                | 配置中心前端：探针/版本/备份/校验/应用。**1481 行（已低于 1500，移出基线冻结；逻辑拆入 useConfigCenter.ts + configCenterSchema.ts + configCenterUtils.ts）** |
| `packages/ui/components/scheduler/ConfigDiagnostics.vue`           | 配置诊断展示                                                                                                                                                 |
| `packages/ui/components/scheduler/ConfigValueEditor.vue`           | 配置值编辑器（标量/列表/结构）                                                                                                                               |
| `packages/ui/components/scheduler/NodeStatsPanel.vue`              | 长期节点统计面板（ns_* 表、分数历史）。**1991 行，基线冻结**                                                                                                 |
| `packages/ui/components/scheduler/CfGroupsPanel.vue`               | Cloudflare 同 IP 组面板：geo（国家/城市/ASN/机构）、出口代表、Top-K。**2461 行，基线冻结**                                                                   |
| `packages/ui/components/scheduler/LatencyHeatmap.vue`              | 延迟热力图                                                                                                                                                   |
| `packages/ui/components/scheduler/PassiveTrafficPanel.vue`         | 被动流量观测面板                                                                                                                                             |
| `packages/ui/components/scheduler/ResearchPanel.vue`               | 研究面板：出口/候选研究图表                                                                                                                                  |
| `packages/ui/components/scheduler/ResourcesPanel.vue`              | 资源面板：负载/磁盘/内存与保护阈值。**1869 行，基线冻结**                                                                                                    |
| `packages/ui/components/scheduler/SetsPanel.vue`                   | 自定义集合面板（R23）                                                                                                                                        |
| `packages/ui/components/scheduler/TrafficPanel.vue`                | 流量额度面板（provider 额度 / traffic_daily）                                                                                                                |
| `packages/ui/components/scheduler/ChartBox.vue`                    | 通用图表容器（各面板共用）                                                                                                                                   |
| `packages/ui/components/scheduler/SettingsScoringCards.vue`        | 设置卡片 1–4：评分方案与权重、健康门槛、颜色评分、采样；`defineModel('settings')` + normalizedWeights prop。**737 行**                                       |
| `packages/ui/components/scheduler/SettingsProbeCard.vue`           | 设置卡片 5：主动探测 / 站点体检 / 出口组映射（egress props）。**710 行**                                                                                     |
| `packages/ui/components/scheduler/SettingsBehaviorCards.vue`       | 设置卡片 6–8：冻结与干跑、防抖与规则执行、UI/日志。**318 行**                                                                                                |
| `packages/ui/components/scheduler/SettingsGroupsTelegramCards.vue` | 设置卡片 9–10：组启用/候选池、Telegram 通知。**312 行**                                                                                                      |
| `packages/ui/components/scheduler/SettingsDatabaseCard.vue`        | 设置卡片 12：数据库与存储。**199 行**                                                                                                                        |
| `packages/ui/components/scheduler/SettingsStatsAccessCards.vue`    | 设置卡片 14–15：节点长期统计 DB、访问控制。**307 行**                                                                                                        |
| `packages/ui/components/scheduler/SettingsBackupCard.vue`          | 设置卡片 13：配置备份/导入、数据库备份/清理、节点数据包导出；内含 configFileInput ref 与 pickConfigFile。**153 行**                                          |
| `packages/ui/components/scheduler/StatusTab.vue`                   | 状态页签：状态卡片、冻结策略组、各组当前节点/推荐表（全部 props）。**220 行**                                                                                |
| `packages/ui/components/scheduler/ChartsTab.vue`                   | 图表页签：12 类图表 + 延迟曲线/热力图（defineModel chartRangeHours + options props，ChartBox/LatencyHeatmap）。**143 行**                                    |
| `packages/ui/components/scheduler/RulesTab.vue`                    | 规则页签：规则列表编辑、试算结果、条件树（defineModel rules + ConditionNode + icons）。**177 行**                                                            |
| `packages/ui/components/scheduler/LogsTab.vue`                     | 日志页签：筛选控件、决策表、通知记录（4 个 log 筛选 defineModel）。**225 行**                                                                                |

### 3.3 其他自研/改动的上游文件（按作者 zc@local 判定）

| 文件                                                                                                                                                                                                                                                                                           | 职责                                                                                               |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `packages/ui/components/Sidebar.vue`                                                                                                                                                                                                                                                           | 左侧导航：新增 /scheduler 入口                                                                     |
| `packages/ui/components/MobileBottomNav.vue`                                                                                                                                                                                                                                                   | 移动端底部导航：含 scheduler 入口                                                                  |
| `packages/ui/components/Latency.vue`                                                                                                                                                                                                                                                           | 延迟显示组件：接评分配色/后端节点数据                                                              |
| `packages/ui/components/ProxyNodeCard.vue`                                                                                                                                                                                                                                                     | 代理节点卡片：延迟趋势迷你图、backendNodes 数据源                                                  |
| `packages/ui/components/ProxiesSortSelect.vue`                                                                                                                                                                                                                                                 | proxies 排序选择器：新增评分排序                                                                   |
| `packages/ui/pages/proxies.vue`                                                                                                                                                                                                                                                                | proxies 页：长期评分排序、后端节点数据同步、候选池入口                                             |
| `packages/ui/composables/useProxyNode.ts`                                                                                                                                                                                                                                                      | 代理节点数据 composable：合并 agent 后端 effective 数据                                            |
| `packages/ui/composables/useEffectiveNodeData.ts`                                                                                                                                                                                                                                              | 有效节点数据：合并 config/proxies/backendNodes 三源                                                |
| `packages/ui/stores/backendNodes.ts`                                                                                                                                                                                                                                                           | agent 后端节点数据 store（51890 agent API）                                                        |
| `packages/ui/utils/nodeScoring.ts`                                                                                                                                                                                                                                                             | 评分工具：继承上游公式，与 agent 评分口径对接                                                      |
| `packages/ui/utils/index.ts`                                                                                                                                                                                                                                                                   | 通用工具：新增 scheduler 相关 helper                                                               |
| `packages/ui/utils/__tests__/nodeScoring.spec.ts`                                                                                                                                                                                                                                              | 评分工具单测                                                                                       |
| `packages/ui/i18n/locales/ar.json`、`packages/ui/i18n/locales/en.json`、`packages/ui/i18n/locales/fa.json`、`packages/ui/i18n/locales/fr.json`、`packages/ui/i18n/locales/ja.json`、`packages/ui/i18n/locales/ko.json`、`packages/ui/i18n/locales/ru.json`、`packages/ui/i18n/locales/zh.json` | 8 个语言文件：scheduler 与节点统计文案键                                                           |
| `.github/workflows/unit-tests.yml`                                                                                                                                                                                                                                                             | CI：各包单测 + desktop helper + **router-ui-python job（Python 3.9 ruff+unittest，本项目新增）**   |
| `.gitignore`                                                                                                                                                                                                                                                                                   | 仓库根：新增 router-ui 忽略项（dev-data/、dev-_.log、dev-_.json、DEPLOYED、Python 缓存、*.tar.gz） |

## 4. apps/desktop 与 packages/agent

无自研提交（按作者判定），全为上游：desktop 主进程（TUN 控制器系列、kernel-facade、desktop-settings、preload 桥及其测试）、`packages/agent/`（kernel 路由、类型、http 测试）。兜底条款覆盖，不逐一展开。

## 5. scripts/

| 文件                          | 职责                                                                                                                                                                                                             |
| ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/deploy-router-ui.py` | SSH 部署五步：一致性门禁 → 备份（/opt/router-ui/backup）→ 上传（agent/*.py，可选 UI 构建）→ 原子换入 + DEPLOYED 标记 → procd 重启 + /api/health 轮询验证；保留 10 份 agent tar / 10 份 config bak / 3 份 ui 备份 |
| `scripts/sync-router-ui.py`   | 两份 router-ui 副本的一致性检查（--check 默认）/同步（--sync）；单一真源联接后两路径指向同一目录，脚本保留用于回滚场景                                                                                           |

## 6. router-config/（2026-12-27 快照，脱敏可复用）

| 文件                                    | 职责                                                                    |
| --------------------------------------- | ----------------------------------------------------------------------- |
| `router-config/README.md`               | 快照说明：每条规则来历、设置项解释、复用步骤、AI 提示词、维护流程       |
| `router-config/settings.sanitized.json` | 实际设置脱敏快照（可作 POST /api/settings 的 patch 导入；token 已移除） |
| `router-config/rules.sanitized.json`    | 线上 28 条规则脱敏快照（可作 POST /api/rules payload 导入）             |
| `router-config/settings.template.json`  | 设置占位符模板（替换 {{...}} 为实际组/提供商/集合名）                   |
| `router-config/rules.template.json`     | 规则占位符模板                                                          |

## 7. 仓库根与上游文档（不展开）

以下均为上游文件（除 §3.3 标注的两项）：package.json（monorepo 脚本，packageManager pnpm@10.34.1）、pnpm-workspace.yaml、pnpm-lock.yaml、README.md、CHANGELOG.md（release-please 生成）、CONTEXT.md（术语表）、CONTRIBUTING.md、LICENSE、eslint.config.mjs、.prettierrc、.prettierignore、.commitlintrc.yml、.lintstagedrc.yml、.node-version、.npmrc、.release-please-manifest.json、release-please-config.json、tsconfig.base.json、.dockerignore、.vscode/settings.json、.husky/commit-msg、.husky/pre-commit、.github/copilot-instructions.md、.github/dependabot.yml、.github/FUNDING.yml、.github/PULL_REQUEST_TEMPLATE.md、.github/SECURITY.md、.github/workflows/e2e.yml、.github/workflows/release.yml、.github/workflows/stale.yml、Casks/metacubexd.rb（Homebrew cask）、docs/config.yaml、docs/docker-compose.yml、docs/mobile/、docs/pc/（截图资产）。本文自身：FILE-INVENTORY.md。

## 8. 尺寸门禁与基线（硬约束）

**agent 侧**（既有）：`router-ui/tests/test_architecture.py` — 单模块 ≤3400 行、单类 ≤120 方法；当前最大 engine.py 3134 行、configcenter.py 2942 行；超限先拆再改，不允许调高阈值。

**前端侧**（2026-12-29 新增，对应物）：`packages/ui/__tests__/file-size-guard.spec.ts`（vitest；`pnpm --filter @metacubexd/ui test:unit` 与 CI unit-tests.yml 自动跑）：

- 全局上限 **1500 行**（上游最大文件 1265 行，留裕量）；新增文件不得超过。
- 已超限的 4 个文件冻结在 `packages/ui/__tests__/file-size-baseline.json`：**基线只降不升**——基线值必须等于当前实测行数：增长即失败，先拆再改；缩行必须同步下调基线（否则失败）；悬空条目（文件消失或已缩到 ≤1500）同样失败。
- **已完成**：`packages/ui/pages/scheduler.vue` 于 2026-12-29 完成三轮拆分，6087 → 1365（-4719，已低于 1500 上限，移出冻结基线）；`packages/ui/components/scheduler/ConfigCenter.vue` 同轮拆出 useConfigCenter.ts / configCenterSchema.ts / configCenterUtils.ts，2938 → 1481（-1457，移出冻结基线）；详见 需求-v1.md §65–§68。

| 文件                                                  | 冻结行数 | 拆分方向建议（动手时确认）            |
| ----------------------------------------------------- | -------- | ------------------------------------- |
| `packages/ui/components/scheduler/CfGroupsPanel.vue`  | 2461     | 拆组卡片与编辑器子组件                |
| `packages/ui/components/scheduler/NodeStatsPanel.vue` | 1991     | 拆图表/表格子组件                     |
| `packages/ui/components/scheduler/ResourcesPanel.vue` | 1869     | 拆资源卡片子组件                      |
| `packages/ui/components/scheduler/RuleBuilder.vue`    | 1550     | 延续 ConditionNode 模式拆条件子编辑器 |

**门禁命令**：

```
# 前端尺寸门禁（含全部 UI 单测）
pnpm --filter @metacubexd/ui test:unit
# agent + 清单门禁（在 router-ui/ 内）
python -m unittest discover -s tests
ruff check .
```

CI：`.github/workflows/unit-tests.yml` — unit-test job 跑 ui test:coverage（含尺寸门禁）；router-ui-python job 在 Python 3.9 跑 ruff + unittest（含架构与清单门禁）。
