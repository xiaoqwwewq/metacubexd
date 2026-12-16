# MetaCubeXD「节点统计 / 智能切换」设计与改造笔记

> 📄 正式需求文档见 [`requirements-v1.2.md`](requirements-v1.2.md)
> （含路由器实测环境基线、FR/NFR、验收标准、里程碑）。本文件保留探索过程与架构草案。

> 记录时间：2026-12-16　基线：metacubexd `main` @ `f1a41bd`（v1.280.2）
> 本地路径：`E:\节点统计切换\metacubexd`
> 分支 / 推送：待确认需求后再建 fork（`xiaoqwwewq/metacubexd`）+ 功能分支

---

## 0. 一句话目标

把现有「三因子打分 + 测速后切一次」的雏形，升级为 **可配置的节点/提供商切换策略引擎**：
按提供商维度、按日/月流量阈值、按时间段触发切换，判断依据可自由组合，并配套完整的
切换日志、评分统计与图表 UI。

---

## 1. 需求清单（来自用户描述，待细化）

- [ ] R1 维度扩展：不只看单节点，要能按 **代理提供商（proxy provider）** 聚合
      —— 某提供商「达标节点个数」达到阈值时，把组切到该提供商的节点。
- [ ] R2 流量阈值：单节点 / 提供商 的 **日流量、月流量** 达到阈值时触发切换。
- [ ] R3 时间段规则：不同时间段使用不同节点/提供商；或按时间段轮换节点。
- [ ] R4 自定义组合判断：最终打分依据可增删、可组合（AND/OR）、可设硬门槛。
- [ ] R5 切换日志：谁在什么时间、从哪个节点切到哪个节点、命中哪条规则、当时分数。
- [ ] R6 统计与图表：评分排名、分数趋势、流量趋势、规则命中率等可视化页面。
- [ ] R7 作用域可控：明确「对哪些组生效」，不能无差别处理所有组。
- [ ] R8 自动选组不能被“钉住”（可选行为）：对 url-test 组的处理要有明确策略。
- [ ] R9 **嵌套策略组评估**：`🚀 节点选择` / `🎬 MediaVideo` / `📲 电报消息` 这类“成员是子组”的组，
      要先按子组/子节点逐层展开评估（命中条件才算合格），再在合格子组里选；不能退化成只认 DIRECT。
- [ ] R10 **规则可叠在现有推荐之上**：保留“自动切换到推荐节点”的软打分，再叠一层可自定义的筛选
      （达标节点数、分数、流量、时间段等阈值），可同时作用于“节点级”和“组级”。
- [ ] R11 **数据来源融合**：内核自己测出来的延迟（UI 上能看到的）也应能作为参考，不能只认面板手动测的。
- [ ] R12 **持久化与常驻执行**：设置不绑死在“这台设备 + 这个浏览器 + 这个页面开着”，
      需要跨设备持久保存，并在面板关闭后仍能按规则执行（需服务端/桌面侧常驻）。

---

## 2. 现状事实（已核对代码，2026-12-16）

### 2.1 数据与打分

| 项       | 位置                                       | 事实                                                                                                                                      |
| -------- | ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------- |
| 性能历史 | `packages/ui/stores/nodeRecommendation.ts` | `Map<节点名, {history[≤20], lastTestTime, score}>`，整体序列化进 localStorage `nodePerformanceHistory`；`score` 字段永远 `null`（死字段） |
| 延迟分   | `utils/nodeScoring.ts`                     | **历史均值**做对数映射：≤50ms→100，≥5000ms→0；不是"当前延迟"                                                                              |
| 稳定分   | 同上                                       | 变异系数 `CV=σ/μ`：≤0.1→100，≥0.5→0；1 个样本→50；0 样本→0                                                                                |
| 成功率   | 同上                                       | 成功条数 / 历史总条数（失败也进分母，窗口 20 条）                                                                                         |
| 总分     | 同上                                       | `round(100·(wL·L+wS·S+wR·R)/Σw)`，权重相对值，Σw=0 → 0 分                                                                                 |
| 色阶     | 同上                                       | ≥80 绿、≥50 橙、其余红                                                                                                                    |
| 选优     | `findRecommendedNode`                      | 组内取最高分；跳过被排除的、无历史的；同分取组内顺序前者                                                                                  |
| 排序     | `utils/index.ts`                           | `QUALITY_ASC/DESC` 实际按 score 排                                                                                                        |

打分**只认面板测速写入的数据**：内核自己的 url-test 调度、其他宿主上的测速都不会进 store。

### 2.2 数据来源（可复用的既有资产）

- 单节点测速 `stores/proxies.ts::proxyLatencyTest` → `recordTestResult`
- 组批量测速 `composables/useBatchLatencyTest.ts::testGroupNodes`（后端 `GET group/{name}/delay`）→ `recordBatchResults`
- 客户端分批测速 `batchTestNodes`（并发 10、批间 200ms）
- 提供商健康巡检 `healthCheckAllProviders`（并发 3，失败 toast）
- **节点级流量日志已存在**：`utils/db.ts` IndexedDB `data_usage_logs`，字段
  `{timestamp(分钟), sourceIP, host, outbound(=chains[0]，即实际出口节点名), process, inboundUser, upload, download}`，
  由 `stores/connections.ts` 按连接增量写库；保留期默认 `-1`（永不清理）。
- 提供商订阅用量：`ProxyProvider.subscriptionInfo = {Download, Upload, Total, Expire}`
- 图表栈：Highcharts 封装 `composables/useHighcharts.ts`、`RealtimeLineChart`、`TrafficTrendChart`

### 2.3 自动切换的实际作用域（关键）

`pages/proxies.vue::autoSwitchAfterTest`：

- 只在「测试全部组」结束后执行一次（单点/单组/provider 巡检都不触发）。
- 遍历对象 = `renderProxies` = **页面上渲染的全部非 hidden 组**（含 select 和 url-test）。
- 每个组**独立**计算、**独立**切换，不会把所有组切到同一个节点。
- 推荐结果若是"另一个策略组"则跳过（#2040）。
- 对 select 组与 url-test 组一视同仁：都调 `selectProxyInGroup` → `PUT /proxies/{组名}`。
  对 url-test/fallback/load-balance 而言等于写 `fixed`，**内核自动选择被钉住**，不会自愈。
- 切换会调 `closeConnectionsThroughGroup`，而 `configStore.autoCloseConns` **默认 true**
  → 默认会关闭经过该组的现有连接（下载/会话会被打断）。

### 2.4 已发现的问题（需要对应用户配置讨论）

- **P1 `DIRECT` 会抢占推荐**：`DIRECT` 是组内合法成员，组测速会给它记历史；它延迟低、
  成功率 100 → 分数常逼近 100，于是 `🎬 MediaVideo`、`📲 电报消息`、`🚀 节点选择`
  这类"成员只有子组 + DIRECT"的组，很可能被自动切到 DIRECT。
  当前 `findRecommendedNode` 没有排除 `DIRECT/REJECT/PASS/COMPATIBLE` 等内置策略。
- **P2 组名成员被跳过**：对 `🚀 节点选择` / `🎬 MediaVideo` / `📲 电报消息` 这类
  "成员只有子组 + DIRECT"的组，若最高分落在子组上 → 整组跳过（不动）；若 DIRECT 最高 → 切 DIRECT。
  即这些组的自动切换结果只可能是「不动」或「切 DIRECT」，没有别的出路。
- **P3 无差别遍历**：连 `♻️ 手动选择`、`✈ cf456节点` 这类"人工手动组"也会被自动改写，
  与"手动"语义冲突。
- **P4 自动组被钉住后无提示、无恢复**（需用户手动点"取消固定"）。
- **P5 `minTestInterval` 是空设置**：无调度器读取，没有周期测速/周期切换。
- **P6 关掉页面即停摆**：所有触发都在页面内，无后台/服务端调度。
- **P7 双历史源**：节点卡片分数用 store history，sparkline 用内核 `proxy.history`，可能不一致。

---

## 3. 用户配置画像（`proxy-groups` 摘要，用于设计"作用域"）

- 结构：`🚀 节点选择`（总出口 select）→ 5 个 url-test 自动组 + `♻️ 手动选择` + 5 个单订阅 select 组 + DIRECT
- 自动组（url-test，5 个）：`🔄 所有自动`、`auto-openai-jc`、`auto-openai-cf`、
  `🔄 机场高级节点自动`、`🔄 机场省流节点自动`（全部用 `use: [providers]` + `filter/exclude-filter` + `interval` + `tolerance`）
- 手动组（select，23 个）：`🚀 回家内网开关`、`🚀 IP路由`、`♻️ 手动选择`、`🚀 节点选择`、
  `✈ cf456节点`、`✈ cf789节点`、`✈ 69云节点`、`✈ roxi节点`、`✈ bianyi节点`、
  `自定义规则`、`🎬 MediaVideo`、`🎥 YouTube`、`🤖 OpenAI`、`📲 电报消息`、`🍎 苹果服务`、
  `🧩 Microsoft`、`🌌 Google`、`🐦 Twitter`、`👤 Facebook`、`🛍️ Amazon`、`✈ CF专用`、
  `🐟 漏网之鱼`、`🎮 Game`
- 业务组（MediaVideo / 电报 / 苹果 / Google…）成员几乎都是「`🚀 节点选择` + DIRECT」，
  自己不含叶子节点 → 适合"跟随上游总出口"，**不应参与节点级自动切换**。
- 提供商 5 个：`cf456`、`cf789`、`69云`、`bianyi`、`roxi`

派生需求：作用域必须能区分「总出口组 / 自动组 / 单订阅组 / 业务跟随组」，
并且默认只对指定组生效，而不是全量。

---

## 4. 设计方案 v0.1

### 4.1 分层

1. **指标层** `stores/nodeMetrics.ts`（新）
   - 输入：`performanceData`（延迟/稳定/成功率）、IndexedDB 流量、`proxyProviders`、组结构与 `now/fixed`
   - 输出统一快照：`NodeMetrics{ latencyAvg, stability, successRate, trafficToday, trafficMonth,
lastTestAt, provider, inGroups[], isBuiltin }`；`ProviderMetrics{ availableNodes, qualifiedNodes,
avgScore, trafficToday/Month, subscription{used,total,expire}, nodeCount }`
   - 流量聚合：按 `outbound` 分组 → 映射到 provider（`proxyProviders[].proxies`）→ 日/月窗口求和；
     加缓存（5 分钟或按分钟边界失效），避免每次重扫 IndexedDB。

2. **规则层** `utils/smartSwitch/rules.ts`（新）
   - `Rule { id, name, enabled, scope, when: ConditionGroup, hardGates: Condition[], weights: FactorWeights,
action: Action, cooldownSec, minDwellSec, notify }`
   - `Condition { metric, op, value, window?: 'instant'|'1h'|'1d'|'1m' }`，支持 AND/OR 嵌套
   - 因子注册表：`latency | stability | successRate | trafficToday | trafficMonth | providerScore |
providerQualified | subscriptionRemaining`，每个因子 `score(metrics) -> 0..100` + 权重
   - 硬门槛（一票否决）：排除内置策略（DIRECT/REJECT/PASS/COMPATIBLE）、成功率门槛、
     流量超限、订阅余量不足、被用户手动钉住（可选）
   - 动作：`switchToBestOfGroup` / `switchToBestOfProvider(provider)` / `rotate(list, byInterval)` /
     `keep` / `parameterizeBySchedule`

3. **执行层** `composables/useSmartSwitch.ts`（新）
   - 触发器：`manualTestDone`（现有测速结束）、`tick(60s)`、`daily@00:00`、`trafficDelta>阈值`
   - 评估 → 决策（含冷却/最小驻留时间/防抖/连续 N 次才切）→ 执行 → 写日志
   - 执行选项：`closeExistingConnections`（复用 `autoCloseConns`）、`pinMode: pin | keepAuto`
     （keepAuto 时对 url-test 组不写 fixed，改为切换 `♻️ 手动选择` 之外的可用入口/放弃切换）

4. **展示层**
   - 新页面 `pages/smart-switch.vue`：策略列表/编辑器、当前判定解释（为什么切/为什么不切）、
     实时指标卡、切换时间线、分数与流量图表（复用 Highcharts 封装）
   - 侧栏入口 + 移动端底部导航项 + i18n 8 语言
   - 日志持久化：IndexedDB 新表 `switch_logs`（`id, ts, scope, group, from, to, ruleId, reason,
scoresTop5, trafficSnapshot, trigger`），支持导出 JSON/CSV

### 4.2 数据模型草案

```ts
interface SwitchLog {
  id?: number
  ts: number
  trigger: 'manual-test' | 'tick' | 'daily' | 'traffic'
  group: string
  from: string
  to: string
  ruleId: string
  ruleName: string
  reasons: {
    metric: string
    op: string
    value: number
    threshold: number
    hit: boolean
  }[]
  scores: { name: string; score: number }[] // 切前 top5
  traffic?: { todayBytes: number; monthBytes: number }
  userInitiated?: boolean
}
```

### 4.3 与现有代码的衔接

- `utils/nodeScoring.ts`：保留现有导出（兼容测试与现有 UI），新增可插拔评分入口；
  先修 **P1**（内置策略排除）与 **P3**（作用域白名单）——这两个是纯 bug 修复，可独立提交。
- `pages/proxies.vue::autoSwitchAfterTest`：改为"把测速完成事件交给策略引擎"，
  旧行为退化为"默认策略"。
- `components/config/RecommendationSettingsSection.vue`：保留为简化模式入口，
  高级项迁到新页面。

---

## 5. 需要用户确认的问题

1. **触发源**：切换只在面板打开时生效可以接受吗？还是要在 `apps/server`/`packages/agent`
   侧做 7×24 调度（需要另写服务端模块，工作量大一档）。
2. **对自动组的态度**：允许钉住 url-test（现状）？还是只切 select 组、把 url-test 留给内核？
   还是钉住并加"X 小时后自动解钉"？
3. **切换时是否关闭现有连接**：默认 `autoCloseConns=true`，按流量阈值频繁切换时是否要改成
   "只影响新连接"？
4. **流量口径**：日/月按自然日/自然月，还是滚动 24h/30d？面板离线期的数据缺口如何处理？
5. **优先级**：先做「作用域 + 质量修复 + 切换日志」，还是先做「提供商/流量指标 + 阈值规则」？

---

## 6. 里程碑（草案）

- [ ] M1 修复：内置策略（DIRECT 等）不参与推荐；作用域白名单（只对指定组/组类型生效）；
      切换前显示将切换内容；支持"取消固定"提示
- [ ] M2 指标层：节点/提供商流量（日/月）+ 提供商聚合评分 + 缓存
- [ ] M3 规则层：条件组合、硬门槛、权重、冷却/驻留
- [ ] M4 执行层：调度器 + 事件日志
- [ ] M5 展示层：新页面 + 图表 + 导出
- [ ] M6 校验：`pnpm typecheck` / `pnpm lint` / `test:unit`；i18n 8 语言；e2e 关键路径

---

## 7. 术语

- **策略组**：`proxy-groups` 中每一项（`select` / `url-test` / `fallback` / `load-balance` / `relay`），
  面板「代理」页一张卡片就是一个组。
- **代理提供商**：`proxy-providers`（订阅源），面板里是「代理提供商」标签页，本身不可切换，只提供成员节点。
- **hidden 组**：内核 `/proxies` 返回里 `hidden: true` 的组（配置里写 `hidden: true`，或内置 GLOBAL），
  面板既不渲染也不参与自动切换。
- **fixed / 钉住**：`PUT /proxies/{自动组}` 会把自动组固定到某节点，`DELETE /proxies/{组}` 解除。
- **内置策略**：`DIRECT`、`REJECT`、`REJECT-DROP`、`PASS`、`COMPATIBLE`，不是真实节点。

---

## 8. 追加设计（第二轮讨论：嵌套组 / 数据来源 / 常驻执行）

### 8.1 分数从哪来，为什么"看见延迟却没分数"

- 节点卡片上的分数徽标只在 `performanceData` 有历史时渲染（`ProxyNodeCard.vue`：`nodeScore === null` 就不显示）。
- 写进 `performanceData` 的只有面板发起的测速：单节点测速、组测速（组标题上的测速按钮）、
  提供商测速、`healthCheckAllProviders`、以及「测试全部组」。
- 内核自己按 `url-test` 的 `interval` 测出来的延迟会进 `proxy.history` → 只影响 UI 上的延迟胶囊与
  sparkline，**不会**产生分数。
- 存储位置是 localStorage，按 origin 隔离：换浏览器、换访问地址（127.0.0.1 / 局域网 IP / 域名）、
  无痕窗口都等于"从来没有测过"，分数与推荐全空。

→ 结论：**是的，当前必须在本面板手动（或点测速按钮）测过，才会显示分数、才会进入推荐与自动切换。**
→ 改造方向（R11）：指标层同时接受两种来源，并标注置信度：
`sources: { panelTest?: Metric, kernelHistory?: Metric }`；内核历史可折算成"低权重/参考"分数，
让"UI 上看得见 20ms"的节点也有资格参与候选，但排序时优先面板实测数据。

### 8.2 嵌套策略组：`🚀 节点选择` 这类组怎么评估（R9）

问题本质：`🚀 节点选择` 的成员是 5 个 url-test 组 + `♻️ 手动选择` + 5 个单订阅组 + DIRECT，
**没有叶子节点**。现状实现只在其直接成员里找分数，能得分的只有 DIRECT → 只会"不动"或"切直连"。

设计：把"评估"从"组内成员平铺打分"升级为**候选树（candidate tree）递归评估**。

```
目标组 🚀 节点选择
├─ 🔄 所有自动 (url-test)     → 展开为 cf456/69云/bianyi/roxi 的节点集合
├─ auto-openai-jc (url-test)  → 展开为 69云/bianyi/roxi 过滤后节点
├─ ♻️ 手动选择 (select)        → 展开为五家全部节点
├─ ✈ cf456节点 (select)        → 展开为 cf456 节点
└─ DIRECT (内置)              → 默认排除（除非规则显式允许）
```

评估顺序（自下而上）：

1. **叶子层**：每个叶子节点算基础分（现有三因子）+ 流量（日/月）+ 提供商归属 + 数据来源置信度。
2. **子组层**：每个子组算出**组级指标**：
   - `bestLeaf`（合格节点里分数最高者）、`bestScore`
   - `qualifiedCount`（满足阈值条件的节点数，如"分数 ≥80 且 日流量 < 20GB"）
   - `availableCount`（延迟有效/未被排除）
   - `trafficToday / trafficMonth`（成员流量汇总）
   - `currentNow`（该组当前所在节点）、`type`
3. **父组层**：把"子组"当成候选，用父组自己的规则比较
   （例：`qualifiedCount ≥ 2` 且 `bestScore` 最高 且 当前时段允许 → 选该子组）。
4. **动作落地**：
   - 选中子组 → `PUT /proxies/🚀 节点选择 {name: 子组}`；
   - 同时（可选）把该子组内部也切到 `bestLeaf`；
   - 若父组成员本身就是叶子（如 `🤖 OpenAI` 里的 `✈ 69云节点`），直接切该成员。

配套语义：

- **跟随型组**（`🎬 MediaVideo`、`📲 电报消息`、`🍎 苹果服务`、`🚀 IP路由` 等成员只有
  `🚀 节点选择` + DIRECT 的组）：默认标记为 `follow`，**不参与自动切换**，只跟随上游；
  需要时可用规则改成"允许切换直连"。
- **内置策略**：`DIRECT/REJECT/PASS/COMPATIBLE` 默认硬排除；要允许直连必须显式写规则
  （例如"延迟 <30ms 且 流量最小 → DIRECT"）。
- **环检测**：展开时维护路径集合，遇到循环（A→B→A）直接跳过并记录告警。

### 8.3 规则可叠在现有推荐之上（R10）

两层结构，保留现有软打分不动：

1. **第一层（保留）**：现有 `calculateNodeScore` 三因子软打分，作为基础排序。
2. **第二层（新增，可开关"再次筛选"）**：在软打分结果上过滤/重排：
   - 硬门槛：`successRate ≥ 60%`、`日流量 < 阈值`、`月流量 < 阈值`、`提供商剩余流量 > 阈值`、
     `可用节点数 ≥ N`、`时间段 ∈ [起, 止]`
   - 聚合门槛（组级）：`qualifiedCount ≥ N`、`子组 bestScore ≥ S`
   - 重排策略：`score` / `score+流量惩罚` / `轮换` / `固定提供商`
3. 规则可组合：`AND / OR` 嵌套；同一组可挂多条规则，按 `priority` 取第一条命中。

### 8.4 常驻与跨设备（R12）

现状：设置存 `localStorage`（本机本浏览器本 origin），执行逻辑全在页面里，关页面即停。
用户的诉求是"设置能保持、规则能在面板关闭后继续生效" → 需要**常驻执行宿主**。

三种可行落点（按适配程度排序）：

| 方案                     | 承载                                                                                           | 关页面后是否生效                  | 跨设备                                                  | 改动范围             |
| ------------------------ | ---------------------------------------------------------------------------------------------- | --------------------------------- | ------------------------------------------------------- | -------------------- |
| A. 服务端/一体机（推荐） | `apps/server`（Nitro）+ `packages/agent` 内新增规则引擎与调度器，规则与日志落盘（JSON/SQLite） | ✅ 服务端在跑就生效               | ✅ 规则与日志从服务端读，任何设备打开面板都能看到同一份 | 大：新包/新接口/迁移 |
| B. 桌面端                | `apps/desktop`（Electron 主进程）常驻托盘执行                                                  | ✅ 只要应用在跑（含最小化到托盘） | ❌ 仅本机                                               | 中                   |
| C. 纯静态面板            | 浏览器页面                                                                                     | ❌ 必须开着标签页                 | ❌ localStorage 按 origin                               | 最小                 |

设计上按 **C→B→A 渐进能力**（对应 `PRODUCT.md` 的 Progressive capability）：
规则引擎写成与宿主无关的纯模块（`packages/rules`），

- 静态面板：在页面内跑（现状能力上限）；
- 有 agent/server：同一份规则交给服务端执行，UI 只做配置与展示；
- 桌面端：交给 Electron 主进程。
  同时把规则/日志的持久化抽象成 `RuleStore` 接口：localStorage（静态）/ HTTP（服务端）/ 本地文件（桌面）。

### 8.5 新增术语

- **候选树**：把目标组的成员递归展开得到的树（子组 → 成员 → 叶节点）。
- **组级指标**：子组聚合出来的 `bestScore / qualifiedCount / trafficToday/month` 等，供父组比较。
- **跟随型组**：成员只有上游组 + DIRECT 的业务分流组，默认不参与切换。
- **数据来源置信度**：面板实测（高）> 内核历史（中）> 无数据（0，不参与候选）。

### 8.6 追加待确认

6. 嵌套展开的默认深度：只展开一层（父组 → 子组的最佳叶子）还是允许任意深度？
7. 父组切换时是否连带修改子组内部选择（"父选子组 + 子切最佳"）？还是只动父组指针？
8. `follow` 跟随型组是否允许被规则覆盖（例如允许切到 DIRECT）？
9. 常驻执行优先做哪个宿主：桌面端（Electron，较快见效）还是服务端（跨设备，较完整）？
