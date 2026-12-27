# Router UI 规则与设置快照（脱敏可复用）

本目录保存当前智能调度路由器部署的**脱敏规则、脱敏设置和可替换占位符模板**，用于：

- 记录每条规则为什么存在、什么时候触发、依赖哪些设置；
- 在其它路由器/其它机场上复用同一套项目时，让 AI 或人按模板快速生成对应设置和规则；
- 跟踪规则与设置的历史变化。

> 快照日期：2026-12-27
> 适用代码：`feat/smart-scheduler-v2` 最新提交及之后（含 80% 暂停阈值、无样本显示修复、故障快速补测、Top-K 备选轮询、站点可达性体检与筛选、站点不合格紧急切换）
> 适用内核：mihomo v1.19.33（已在路由器验证；v1.19.33 的提供商单节点 healthcheck 返回 404，热探测使用 `GET /proxies/{策略组名}/delay` 测当前选中节点）

## 文件说明

| 文件                      | 用途                                                                                                   |
| ------------------------- | ------------------------------------------------------------------------------------------------------ |
| `settings.sanitized.json` | 当前实际设置的脱敏快照，可直接作为 `POST /api/settings` 的 patch 导入（需先配置好自己的 Token 等凭据） |
| `rules.sanitized.json`    | 当前实际 28 条规则的脱敏快照，可直接作为 `POST /api/rules` 的 payload：`{"rules":[...]}`               |
| `settings.template.json`  | 同上设置的占位符模板，把 `{{...}}` 替换成实际策略组/提供商/集合名称即可复用                            |
| `rules.template.json`     | 同上规则的占位符模板                                                                                   |
| `README.md`               | 本说明：需求原因、规则作用、设置项解释、复用步骤、AI 提示词、维护流程                                  |

## 脱敏范围

已从快照中移除：

- Cloudflare Account ID、只读 API Token
- mihomo secret
- Telegram Bot Token、chat_id
- 任何 password / api_key / authorization 字段
- 浏览器界面偏好 `ui_prefs`
- `providers_manual` 等个人信息

保留的内容：

- 策略组名称、提供商名称、集合名称（规则需要引用的对象名，可结合模板替换）
- 规则条件、动作、优先级、紧急标记、冷却/持续分钟
- 各项设置值（评分、采样、防抖、资源、数据库、额度、负载惩罚、CF 轮询等）
- Cloudflare 账户的 `name/providers/daily_limit/enabled`（不含 ID/Token）

## 当前命名映射（实际值 → 模板占位符）

| 实际对象                                                     | 占位符                                                                              | 角色                                                                           |
| ------------------------------------------------------------ | ----------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `🚀 节点选择`                                                | `{{PARENT_GROUP}}`                                                                  | 主出口选择策略组                                                               |
| `✈ cf456节点` / 提供商 `cf456`                               | `{{CF_A_GROUP}}` / `{{CF_A_PROVIDER}}`                                              | CF 账户 A，每日 10 万请求额度                                                  |
| `✈ cf789节点` / 提供商 `cf789`                               | `{{CF_B_GROUP}}` / `{{CF_B_PROVIDER}}`                                              | CF 账户 B，每日 10 万请求额度                                                  |
| `✈ 69云节点` / 提供商 `69云` / 集合 `69`                     | `{{BACKUP_69_GROUP}}` / `{{BACKUP_69_PROVIDER}}` / `{{BACKUP_69_SET}}`              | 备用机场，月额度 300GB，集合过滤美国/日本/新加坡/德国等、排除香港              |
| `✈ bianyi节点` / 提供商 `bianyi` / 集合 `bianyi1`、`bianyi2` | `{{BIANYI_GROUP}}` / `{{BIANYI_PROVIDER}}` / `{{BIANYI_SET_1}}`、`{{BIANYI_SET_2}}` | 便宜备用机场，按 `bianyi-b1` / `bianyi-b2` 关键词分两条流量线；规则阈值 1GB/线 |
| `✈ roxi节点` / 提供商 `roxi` / 集合 `roxi1`、`roxi2`         | `{{ROXI_GROUP}}` / `{{ROXI_PROVIDER}}` / `{{ROXI_SET_1}}`、`{{ROXI_SET_2}}`         | 便宜备用机场，按 `roxi1` / `roxi2` 分两条流量线；规则阈值 3GB/线               |
| `__rep_cf456` / `__probe_cf456`                              | `{{CF_A_REP_GROUP}}` / `{{CF_A_PROBE_GROUP}}`                                       | 隐藏代表组（每 IP 取 r2.dev 一个节点）/ 隐藏单测组（cf456 全量节点）           |
| `__rep_cf789` / `__probe_cf789`                              | `{{CF_B_REP_GROUP}}` / `{{CF_B_PROBE_GROUP}}`                                       | 隐藏代表组 / 隐藏单测组，供出口 IP 单元探测使用                                |

说明：`settings.sanitized.json` 的 `groups` 只保留了启用/自定义的策略组；其它未启用的策略组使用项目默认配置。

## 规则为什么存在（设计目标）

1. **双 Cloudflare 账户每日额度均衡**
   - 每个 CF 账户每天 100k 请求；任何账户达到 80% 切到另一个；两边都满才切备用机场。
   - 两账户用量差达到 5 个百分点、持续满足 5 分钟就切到用量少的一侧，避免一直偏用某一账户。
   - 两个账户都低于 80% 时按评分选组，但要求评分领先至少 2 分、且用量差 <5 个百分点，防止配额不均和频繁互切。

2. **CF 不可用时的兜底顺序**
   - 两个 CF 都没有合格节点 → bianyi（若 bianyi1/bianyi2 流量可用）
   - CF 不可用且 bianyi 不可用/流量满 → roxi（若 roxi1/roxi2 流量可用）
   - 前面的都不可用 → 69云
   - `fallback.allow_direct = false`：不落 DIRECT。

3. **便宜备用机场流量均摊**
   - bianyi 按 `bianyi-b1` / `bianyi-b2` 拆分，规则在当天流量 <1GB 时优先用 bianyi1，bianyi1 ≥1GB 后切 bianyi2；次日流量重置后可按规则切回。
   - roxi 同样按 roxi1 / roxi2，规则阈值 3GB。
   - 注意：规则里的 `traffic_used_gb` 阈值（1GB / 3GB）与 UI 额度设置里的每日额度（bianyi 1.5GB、roxi 5GB）是两套值，规则以自身条件数值为准。

4. **抑制同分乱切、减少无意义切换**
   - 组内“最佳节点”动作默认要求领先当前至少 `anti_flap.rule_margin`（3 分）；当前节点已在目标集合内且领先不足时保持当前。
   - 流量均摊跨集合切换时不受领先门槛限制（当前不在目标集合），不会破坏流量轮换。
   - 并列分按“总分 → 中位延迟 → 样本新鲜度 → 节点名”稳定排序。

5. **当前节点真正故障时快速切走**
   - 整组补测约 11 分钟一次，只有它会导致故障发现太慢；新增热探测只测启用组的当前节点，默认间隔 60 秒（受轮询 90 秒限制）、超时 3000ms、并发 2；当前节点失败时顺带补测该组候选。
   - 规则层新增当前节点健康指标，紧急规则判断当前不可用或连续失败 ≥2 次即可在组内切到最佳可用节点；整个当前子组不可用时父组切到另一个可用 CF 组。
   - 紧急切换绕过普通 300 秒冷却/冻结/每轮目标组数限制，但有独立紧急冷却 60 秒与每小时 15 次上限，避免候选也坏时反复切。

## 当前规则清单（28 条，完整条件见 `rules.sanitized.json`）

> 执行顺序：`emergency=true` 规则最先；同优先级按列表顺序。默认 `rule_priority_mode=per_target`（每个目标组取第一条命中），普通规则每轮最多改 6 个目标组，紧急规则不受该限制。

### 父组 `🚀 节点选择`：额度保护（规则 1–5，均普通规则）

| #   | 规则名               | 什么时候起作用                                                                         | 动作          | 为什么                    |
| --- | -------------------- | -------------------------------------------------------------------------------------- | ------------- | ------------------------- |
| 1   | `CF456额度80切789`   | cf456 今日已用 ≥80%，cf789 <80%，两边数据新鲜，cf789 有可用节点                        | 父组 → cf789  | 防止单账户打满 10 万/天   |
| 2   | `CF789额度80切456`   | cf789 ≥80%，cf456 <80%，两边新鲜，cf456 有可用节点                                     | 父组 → cf456  | 对称保护                  |
| 3   | `CF额度全满切bianyi` | 两个 CF 都 ≥80%，bianyi 有合格节点，且 bianyi1 或 bianyi2 当天 <1GB                    | 父组 → bianyi | CF 额度耗尽后的第一备用   |
| 4   | `CF额度全满切roxi`   | 两 CF 都 ≥80%，bianyi 不可用或两条线流量都满，roxi 有合格节点且 roxi1/roxi2 有 <3GB 的 | 父组 → roxi   | 第二备用                  |
| 5   | `CF额度全满切69云`   | 两 CF 都 ≥80%，bianyi 和 roxi 都不可用或流量都满，69云有合格节点                       | 父组 → 69云   | 最后备用，带月 300GB 额度 |

### 父组 `🚀 节点选择`：CF 双账户用量均衡（规则 6–7）

| #   | 规则名               | 触发条件（简）                                                              | 动作         | 备注                                                     |
| --- | -------------------- | --------------------------------------------------------------------------- | ------------ | -------------------------------------------------------- |
| 6   | `CF456用量领先切789` | cf456 已用比 cf789 多 ≥5 个百分点；两边 <80% 且数据新鲜；cf789 组有可用节点 | 父组 → cf789 | `for_minutes=5`、`cooldown_sec=300`；持续满足 5 分钟才切 |
| 7   | `CF789用量领先切456` | cf789 比 cf456 多 ≥5 个百分点……                                             | 父组 → cf456 | 同上                                                     |

### 父组 `🚀 节点选择`：按评分选择 CF（规则 8–9）

| #   | 规则名              | 触发条件（简）                                                                                    | 动作         | 为什么                    |
| --- | ------------------- | ------------------------------------------------------------------------------------------------- | ------------ | ------------------------- |
| 8   | `节点选择cf选择789` | cf789 最佳分 ≥35；比 cf456 最佳分高 ≥2；cf789 用量不比 cf456 多超过 5 个百分点；两边新鲜、都 <80% | 父组 → cf789 | 用量接近时选质量更好的 CF |
| 9   | `节点选择cf选择456` | 对称：cf456 领先 ≥2 且用量差 <5 个百分点                                                          | 父组 → cf456 | 对称                      |

### 父组 `🚀 节点选择`：CF 不可用兜底（规则 10–12）

| #   | 规则名                 | 触发条件（简）                                                         | 动作          |
| --- | ---------------------- | ---------------------------------------------------------------------- | ------------- |
| 10  | `cf不能使用切便宜机场` | 两个 CF 组都没有合格节点；bianyi 有合格节点且 bianyi1/2 有流量         | 父组 → bianyi |
| 11  | `cf便宜切换roxi`       | 两个 CF 不可用；bianyi 不可用/流量满；roxi 有合格节点且 roxi1/2 有流量 | 父组 → roxi   |
| 12  | `切换最后的69云`       | 两个 CF 不可用；bianyi、roxi 都不可用/流量满；69云有合格节点           | 父组 → 69云   |

### CF 组内部最佳节点（规则 13–14）

| #   | 规则名      | 触发条件（简）                                               | 动作                 | 备注                                                      |
| --- | ----------- | ------------------------------------------------------------ | -------------------- | --------------------------------------------------------- |
| 13  | `cf456最优` | cf456 最佳分 ≥35，且最佳分比当前分高 ≥3（`score_delta >=3`） | cf456 组 → best_leaf | `cooldown_sec=300`；另有最佳节点滞回（领先不足 3 分保持） |
| 14  | `cf789最优` | 同上，作用于 cf789                                           | cf789 组 → best_leaf | 同上                                                      |

### 备用机场流量均摊与最佳节点（规则 15–19）

| #   | 规则名              | 触发条件（简）                                           | 动作                    | 为什么                                            |
| --- | ------------------- | -------------------------------------------------------- | ----------------------- | ------------------------------------------------- |
| 15  | `bianyi1切换最优`   | 集合 bianyi1 有合格节点且当天流量 <1GB                   | bianyi 组 → set:bianyi1 | b1 线可用时优先用 b1，集合内取最佳且遵守 3 分滞回 |
| 16  | `bianyi2切换最优`   | bianyi2 有合格节点、bianyi2 当天 <1GB、bianyi1 当天 ≥1GB | bianyi 组 → set:bianyi2 | b1 用超后切 b2，实现流量均摊                      |
| 17  | `roxi1最佳流量限制` | 集合 roxi1 有合格节点且当天 <3GB                         | roxi 组 → set:roxi1     | roxi1 可用时优先，集合内最佳+滞回                 |
| 18  | `roxi2最佳流量限制` | roxi2 有合格节点、roxi2 当天 <3GB、roxi1 当天 ≥3GB       | roxi 组 → set:roxi2     | roxi1 用超后切 roxi2                              |
| 19  | `69美国日本`        | 69云组有合格节点                                         | 69云组 → set:69         | 限定为美国/日本/新加坡/德国等集合，排除香港       |

### 紧急故障切换（规则 20–26，全部 `emergency=true`）

| #   | 规则名                     | 触发条件（简）                                                                          | 动作                  |
| --- | -------------------------- | --------------------------------------------------------------------------------------- | --------------------- |
| 20  | `紧急:cf456当前节点故障`   | cf456 当前节点不可用（`current_usable < 1`）或连续失败 ≥2 次，且 cf456 组内还有可用节点 | cf456 组 → best_leaf  |
| 21  | `紧急:cf789当前节点故障`   | 同 20，作用于 cf789                                                                     | cf789 组 → best_leaf  |
| 22  | `紧急:bianyi当前节点故障`  | 同 20，作用于 bianyi                                                                    | bianyi 组 → best_leaf |
| 23  | `紧急:roxi当前节点故障`    | 同 20，作用于 roxi                                                                      | roxi 组 → best_leaf   |
| 24  | `紧急:69云当前节点故障`    | 同 20，作用于 69云                                                                      | 69云 组 → best_leaf   |
| 25  | `紧急:当前组不可用切cf789` | 父组当前子组没有任何可用叶子；cf789 有可用节点；cf456 没有可用节点                      | 父组 → cf789          |
| 26  | `紧急:当前组不可用切cf456` | 对称：当前子组全不可用，cf456 可用，cf789 不可用                                        | 父组 → cf456          |

> 紧急规则触发的典型时间线：节点坏掉 → 最多约 90 秒热探测发现第 1 次失败 → 再约 90 秒第 2 次失败（或健康门槛判定不合格）→ 紧急规则立即切走。普通规则仍受 300 秒冷却与每小时 10 次限制；紧急规则使用独立冷却 60 秒/每小时 15 次。

### 站点可达性紧急规则（规则 27–28，`emergency=true`）

| #   | 规则名                       | 触发条件（简）                                                                                                                     | 动作                 | 备注                                                                                               |
| --- | ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | -------------------- | -------------------------------------------------------------------------------------------------- |
| 27  | `紧急:cf456站点不合格切最佳` | cf456 当前节点所在 IP 组站点体检不合格（`current_site_ok < 1`），且组内存在至少 1 个站点合格可用候选（`group_site_ok_count >= 1`） | cf456 组 → best_leaf | `priority=1`、`for_minutes=0`、`cooldown_sec=0`；当前 IP 站点不合格时不适用“领先不足 3 分保持当前” |
| 28  | `紧急:cf789站点不合格切最佳` | 同上，作用于 cf789                                                                                                                 | cf789 组 → best_leaf | 同上                                                                                               |

## 站点可达性体检与 Top-K 备选（v37）

- **站点体检**：`site_check_once()` 对 `__rep_cf456/789` 的 50 个代表逐个站点做真实请求（`/group/{rep}/delay?url=...`），每个站点 `site_check_rounds=3` 轮；`group_delay` 只返回成功节点，**未返回的代表也记 `ok=0`**。结果写 `site_probe(ts, group_name, ip, site, round_no, ok, delay)` 表（保留 `database.site_days=7` 天）。
- **判定**：单站成功率 ≥ `site_check_pass_ratio`（0.5）算该站通过；合格站点数 ≥ `site_check_min_pass`（0=**全部站点都通过**）算该 IP 组合格；超过 `site_check_max_age_sec`（12h）视为未知。
- **手动/自动**：`POST /api/egress/site-check` 手动触发；`site_check_interval_sec=14400` 自动 4h 一次；CF 用量 ≥ `cf_pause_pct`(80%) 时跳过；后台单飞线程。
- **Top-K 备选**：`egress.rep_topk_enabled=true`，每 `rep_probe_interval_sec=420` 只测最优 `rep_topk_count=5` 个备选 IP 组的代表（逐个 `_egress_probe_single`），其余按需补测；首轮/当前 IP 变化/候选不足/失效/过期/周期（`rep_topk_full_interval_sec=21600`）→ 一次全量 50 代表后重选；全量受 `rep_topk_full_cooldown_sec=300` 与 `rep_topk_full_max_per_hour=6` 限制。
- **备选排序与补齐**：`_egress_topk_select` 站点合格（✓）IP 组优先，未知其次，✗ 不选，同档按有效分降序；候选不足 K 且 `rep_topk_fill_site_ok=true` 时，从站点 ✓ 组按旧分数高优先补齐（无旧分最后），标 `pending` 并进入下一轮代表轮询（pending 不触发全量），测出分数后转正式候选。
- **筛选接入**：`resolve_action_target_detail` 的 `best_leaf` / `set:` 与 `_egress_topk_select` 过滤已知站点不合格的 IP 组（未知放行，过滤后为空回退原逻辑）；`rule_margin`“领先不足 3 分保持当前”在当前 IP 站点不合格时不生效。
- **指标**：`current_site_ok`（当前节点所在 IP 组：1 合格/未知、0 已知不合格、非出口组或未启用为空）、`group_site_ok_count`（组内健康且非站点失败的活跃叶子数）。
- **UI**：CF 同 IP 分组页顶部“站点体检”按钮；每个 IP 组显示 `站点 ✓3/3` / `✗x/3` 徽标（悬停看各站成功率）；列表排序：当前 → 站点 ✓ → 未知 → 站点 ✗，同档按分数/合格数/IP；设置页有站点清单（默认 3 站）、轮数、通过率、所需站点数、间隔、超时、有效期、接入开关与补齐开关。

## 出口 IP 单元 / CF 同 IP 分组（新增）

CF 节点名称末尾带 `-IPv4`（例如 `cf456-r2.dev-166.1.160.221`），末尾 IP 即该节点的 proxy IP，也就是访问 CF 托管网站时对端看到的出口 IP。为减少出口乱跳，同时避免 300/500 节点整组测速压垮路由器：

- 在 mihomo 配置里为每个 CF 策略组增加隐藏组（`hidden: true`）：
  - `__rep_cf456` / `__rep_cf789`：`type: select`，`use: [cf456/cf789]`，`filter: "(?i)r2.dev-"`，每个 IP 取一个代表节点；用于低频代表轮询 `/group/{rep_group}/delay`。若代表组为空/不覆盖全部 IP（例如 r2.dev 域名变化），引擎会自动回退为“每个 IP 动态选 1 个节点、每 90 秒分批探测”，界面提示 `rep_probe_mode=dynamic`，不再依赖单一域名。
  - `__probe_cf456` / `__probe_cf789`：`type: select`，`use: [cf456/cf789]`，包含该提供商全部节点；引擎用 `select` + `/proxies/{probe_group}/delay` 单测某个节点。
  - 内部组以 `__` 开头，不出现在 `/api/groups`、规则组列表、普通策略组 UI；`detect_manual()` 会跳过它们，不会因为引擎自己切换探测组而误触发“手动切换冻结”。
- `egress.groups` 把出口策略组映射到 provider / rep_group / probe_group；`egress_overview()` 按 IP 汇总节点，并返回当前 IP、最佳节点、评分/颜色历史与 CF 账户用量。
- 探测策略：
  - 当前节点热探测失败时，先通过隐藏单测组逐个测同 IP 其他节点（最多 `same_ip_max_probe` 默认 12），同 IP 全失败才测其他 IP 代表节点（`other_ip_candidates` 默认 3）。
  - 代表轮询默认 420 秒（90 秒轮询节拍下实际约 450 秒=7.5 分钟）；45 分钟评分窗口可保留约 6 轮样本，避免 600 秒时因 90 秒量化变成 10.5–11.5 分钟、窗口内偶尔只剩 3 条样本。当对应 CF 账户已用 ≥ `cf_pause_pct`（当前 80%，与 CF 额度切换规则阈值一致）时暂停代表轮询，只保留当前节点热探测，防止额度吃紧时再增加 CF 请求。
  - 当前 IP 兄弟节点补测（`current_ip_sibling_probe=true`）：每轮代表轮询同时测当前出口 IP 下、除当前节点和代表节点外的节点（通常 4 个），额外约 32 次/小时/账户（约 768 次/天/账户，0.77% 额度）；让当前 IP 组 6 个节点都有延迟/评分，故障时同 IP 备用节点已预热。
  - 暂停期间页面明确显示“额度暂停 · 未测”和暂停原因；从未测过的节点显示“未测 / 尚无样本”，不再显示 9999 分钟或 277777 小时。
  - 暂停超过评分窗口后恢复轮询时，代表节点需要累计约 4 轮（约 22–30 分钟）样本才会重新出评分；期间会先显示单次延迟和“样本不足”。
  - 当前 IP 故障时，`_egress_probe_failover()` 除补测同 IP 节点和其他 IP 代表外，会挑选最多 2 个已成功的候选快速补测到 4 条样本，让它们当轮即可通过最小样本/健康门槛顶替，不再等约 6 分钟。
- 同 IP 优先选择：`best_leaf` / `set:` 在当前出口组当前 IP 下存在 ≥ `same_ip_min_score`（当前 60）的合格候选时，优先选同 IP 最高分，否则回退全局最高分；日志记录 `egress_ip` / `same_egress_preferred`。
- 新 UI 页签“智能调度 → CF 同 IP 分组”：每个 CF 提供商显示当前节点/IP、CF 每日额度进度条、IP 分组列表；当前 IP 分组默认展开，其余折叠；节点行显示状态、延迟、评分、颜色点与最近延迟历史小条；支持“切换到此节点 / 切到此 IP 最佳”（手动切换仍按 `freeze.hours` 冻结对应策略组，`__probe_*` 不受冻结影响）。

| 设置                                    | 当前值                                                                                | 作用与影响                                                                                              |
| --------------------------------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `egress.enabled`                        | `true`                                                                                | 开启出口 IP 单元模型与同 IP 优先；关闭后恢复普通评分筛选                                                |
| `egress.groups`                         | `✈ cf456节点` / `✈ cf789节点` 映射到 provider + rep/probe 组                          | 决定哪些策略组启用同 IP 优先与代表轮询                                                                  |
| `egress.rep_probe_interval_sec`         | `420`                                                                                 | 代表节点轮询间隔；按 90 秒节拍实际约 7.5 分钟，45 分钟窗口保留约 6 轮样本                               |
| `egress.current_ip_sibling_probe`       | `true`                                                                                | 当前 IP 组内其他节点（除当前节点和代表节点）随代表轮询补测；额外约 0.77% 日额度，故障时同 IP 备用已预热 |
| `egress.rep_timeout_ms`                 | `3000`                                                                                | 代表组轮询超时                                                                                          |
| `egress.same_ip_min_score`              | `60`                                                                                  | 当前 IP 下候选达到该评分才优先于其他 IP；越高越保守                                                     |
| `egress.same_ip_timeout_ms`             | `2000`                                                                                | 热探测失败后单测同 IP 节点的超时                                                                        |
| `egress.other_ip_candidates`            | `3`                                                                                   | 同 IP 全部失败后，额外测几个其他 IP 的代表节点                                                          |
| `egress.cf_pause_pct`                   | `80`                                                                                  | 对应 CF 账户已用达到该百分比后暂停代表轮询；建议 80，与额度切换规则阈值对齐；`0` 表示不暂停             |
| `egress.same_ip_recent_sec`             | `900`                                                                                 | 最近探测过的同 IP 节点在多少秒内仍参与候选/评分                                                         |
| `egress.large_group_threshold`          | `80`                                                                                  | 叶子数超过该值的组不再整组补测，改用出口单元探测                                                        |
| `egress.proxyip_geo_dir`                | `/www`                                                                                | sub2 脚本写出的 proxyip 地区文件目录（`proxyip_geo_<provider>.json`）                                   |
| `egress.rep_topk_enabled`               | `true`                                                                                | Top-K 备选轮询开关；关闭回到每次全量 `group_delay(__rep_*)`                                             |
| `egress.rep_topk_count`                 | `5`                                                                                   | 每轮只测最优 K 个备选 IP 组的代表（1–20）                                                               |
| `egress.rep_topk_candidate_min_score`   | `60`                                                                                  | 备选合规最低分（独立于 `same_ip_min_score`）                                                            |
| `egress.rep_topk_candidate_max_age_sec` | `840`                                                                                 | 备选代表样本有效期（秒）                                                                                |
| `egress.rep_topk_full_interval_sec`     | `21600`                                                                               | 周期全量刷新（6 小时，0=关闭）                                                                          |
| `egress.rep_topk_full_cooldown_sec`     | `300`                                                                                 | 失效触发全量的最小间隔（秒）                                                                            |
| `egress.rep_topk_full_max_per_hour`     | `6`                                                                                   | 每小时全量上限                                                                                          |
| `egress.rep_topk_fill_site_ok`          | `true`                                                                                | 备选不足 K 时从站点合格 IP 组补齐（旧分数高优先，pending 进入代表轮询）                                 |
| `egress.site_check_enabled`             | `true`                                                                                | 站点可达性体检开关                                                                                      |
| `egress.site_check_sites`               | `https://locmod.com/`、`https://www.xgdn.com/148.html`、`https://www.cloudflare.com/` | 站点清单（每行一个 URL，空=停用）                                                                       |
| `egress.site_check_rounds`              | `3`                                                                                   | 每站点测试轮数                                                                                          |
| `egress.site_check_pass_ratio`          | `0.5`                                                                                 | 单站通过率阈值                                                                                          |
| `egress.site_check_min_pass`            | `0`                                                                                   | 合格 IP 组所需通过站点数（0=全部站点都要通过）                                                          |
| `egress.site_check_interval_sec`        | `14400`                                                                               | 自动体检间隔（4 小时，0=只手动）                                                                        |
| `egress.site_check_timeout_ms`          | `8000`                                                                                | 单次站点请求超时                                                                                        |
| `egress.site_check_max_age_sec`         | `43200`                                                                               | 体检结果有效期（12 小时，过期视为未知）                                                                 |
| `egress.site_gate_enabled`              | `true`                                                                                | 体检结果接入 Top-K / 同 IP 优先 / 规则候选筛选                                                          |

## 设置项说明（当前值见 `settings.sanitized.json`）

### 运行与规则引擎

| 设置                    | 当前值       | 作用与影响                                                |
| ----------------------- | ------------ | --------------------------------------------------------- |
| `mode`                  | `switch`     | 自动切换开启；`recommend` 只推荐不切；`off` 关闭          |
| `manage_all_groups`     | `false`      | 只管理“按组管理”里启用的组                                |
| `rule_engine`           | `v2`         | 使用新版规则（条件树 + 动作）                             |
| `rule_priority_mode`    | `per_target` | 每个目标组各自按序取第一条命中；`global` 为一轮只执行一条 |
| `max_targets_per_round` | `6`          | 普通规则一轮最多修改 6 个目标组；紧急规则不受限           |

### 评分与颜色（`scoring`）

| 设置                                 | 当前值                                   | 说明                                                                     |
| ------------------------------------ | ---------------------------------------- | ------------------------------------------------------------------------ |
| 权重 `latency/stability/successRate` | `15 / 0 / 85`                            | 归一后 15% 延迟、0% 稳定性、85% 成功率；成功率权重高，一次失败会明显降分 |
| 合格分 `qualified_score`             | `40`                                     | 用于规则门槛/显示，低分不一定不能用                                      |
| 最小样本 `min_samples`               | `4`                                      | 样本不足无法评分，不参与推荐                                             |
| 评分窗口 `window_minutes`            | `45`                                     | 统计最近 45 分钟样本                                                     |
| `recent_n`                           | `4`                                      | 最近 N 次用于健康门槛/展示                                               |
| `score_plan`                         | `overlay`                                | 基础分 + 颜色修正；另有 `classic`、`independent`                         |
| `cache_ttl_sec`                      | `300`                                    | 节点评分缓存 TTL；降低 CPU/DB 读取，探测新样本会精准失效对应节点缓存     |
| 颜色阈值                             | 绿 ≤500ms，黄 ≤1000ms，红 >1000ms 或失败 | 面板和算法使用同一套阈值                                                 |
| 颜色强度 `intensity`                 | `0.25`                                   | 颜色修正按比例缩放                                                       |
| 最新黄/红扣分                        | `8 / 12`（随强度缩放后约 2/3 分）        | 最新一次黄/红时扣分                                                      |
| 连续绿奖励                           | `1/次`，上限 `6`，连续 4 次封顶          | 鼓励一直绿色节点                                                         |
| 断档惩罚                             | 间隔 15 分钟，自适应，每处 4，封顶 12    | 样本断层扣分                                                             |
| 健康门槛                             | 最近 4 次，最多失败 2 次，成功率 ≥60%    | 两者取严：最近 4 次失败 2 次时成功率 50% <60%，节点会不合格              |

### 采样与热探测（`sampling`）

| 设置                                  | 当前值    | 说明                                                          |
| ------------------------------------- | --------- | ------------------------------------------------------------- |
| `poll_seconds`                        | `90`      | 完整调度轮询间隔                                              |
| `provider_sync_interval_sec`          | `1800`    | 全量拉取 provider 节点/指纹并生成历史样本的间隔；越大越省资源 |
| `connections_poll_seconds`            | `15`      | 连接/流量采样间隔                                             |
| `stale_minutes`                       | `15`      | 节点样本超过 15 分钟算过期，不评分不推荐                      |
| `active.enabled`                      | `true`    | 整组补测开启                                                  |
| `active.stale_minutes`                | `10`      | 组内节点超过 10 分钟无样本才整组补测（每组约 10–11 分钟一次） |
| `active.max_nodes` / `idle_max_nodes` | `20 / 40` | 每轮补测节点上限；闲时 02:00–06:00 放宽                       |
| `active.timeout_ms`                   | `5000`    | 整组补测超时                                                  |
| `hot_probe.enabled`                   | `true`    | **当前节点热探测**开启                                        |
| `hot_probe.interval_sec`              | `60`      | 当前节点样本超过 60 秒就重测（实际受 90 秒轮询节拍限制）      |
| `hot_probe.timeout_ms`                | `3000`    | 单节点超时 3 秒                                               |
| `hot_probe.concurrency`               | `2`       | 单节点测速并发 2                                              |
| `hot_probe.candidate_count`           | `3`       | 当前节点失败时补测该组候选（0=关闭）                          |
| `snapshot_interval_sec`               | `300`     | 评分快照写入间隔                                              |

> 注意：`sampling.hot_stale_minutes=3` 是旧保留字段，当前热探测使用 `hot_probe.interval_sec`，不要再依赖 `hot_stale_minutes`。

### 防抖与紧急切换（`anti_flap`）

| 设置                              | 当前值 | 作用与影响                                                                                         |
| --------------------------------- | ------ | -------------------------------------------------------------------------------------------------- |
| `cooldown_sec`                    | `300`  | 普通切换后同组 300 秒冷却，防抖动                                                                  |
| `max_switches_per_hour`           | `10`   | 普通规则同组每小时最多 10 次                                                                       |
| `margin`                          | `8`    | 仅自动评分切换：推荐领先 8 分才切；不影响规则                                                      |
| `confirm_rounds`                  | `2`    | 仅自动评分切换：连续 2 轮一致才切；不影响规则                                                      |
| `rule_margin`                     | `3`    | **规则动作**选 best_leaf/set 时：当前已在目标内且领先不足 3 分保持当前；当前不在目标或不合格不受限 |
| `emergency_enabled`               | `true` | 紧急规则使用独立冷却，可绕过普通冷却/冻结/每轮目标组限制                                           |
| `emergency_cooldown_sec`          | `60`   | 紧急切换后同组 60 秒内不再紧急切                                                                   |
| `emergency_max_switches_per_hour` | `15`   | 紧急切换每小时每目标组上限                                                                         |

### 冻结、干跑、兜底、资源、存储

| 设置                                            | 当前值                                                                                                     | 说明                                                                |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| `freeze.enabled` / `hours`                      | `true / 2`                                                                                                 | 面板手动切组后冻结 2 小时不再自动切                                 |
| `dry_run.hours`                                 | `0`                                                                                                        | 不处于干跑期                                                        |
| `fallback.allow_direct`                         | `false`                                                                                                    | 所有代理不可用也不落 DIRECT                                         |
| `resource.max_loadavg` / `min_mem_available_mb` | `4.0 / 150`                                                                                                | 负载或可用内存触线时暂停补测与切换                                  |
| `database.max_mb`                               | `300`                                                                                                      | 主库上限；清理会统计 WAL 并按总大小删最旧+VACUUM；当前约 260MB 附近 |
| `database` 保留天数                             | samples 4 / decisions 10 / snapshots 10 / cf 10 / connection 10                                            | 控制主库体积                                                        |
| `node_stats`                                    | enabled, max 800MB, raw 10d, snapshot 30d, hourly 90d                                                      | 节点长期统计独立库                                                  |
| `connections.load_penalty`                      | enabled，providers `cf456/cf789`，起始连接 100，最多扣 10 分                                               | 连接数过高时对 CF 节点降权                                          |
| `cloudflare`                                    | enabled，轮询 300 秒，陈旧阈值 15 分钟，日额度 100000，超时 10 秒，重试 3 次（1/2/4 秒），账户 cf456/cf789 | 读取 CF 用量/请求数，驱动额度与均衡规则；账户 Token 不入库到本仓库  |
| `telegram`                                      | disabled                                                                                                   | 通知未开启；Token/chat_id 已脱敏清除                                |
| `ui.log_dedupe_minutes`                         | 5                                                                                                          | 日志同规则同组相同结果 5 分钟去重                                   |
| `builtin_exclude`                               | `DIRECT/REJECT/REJECT-DROP/PASS/COMPATIBLE`                                                                | 规则/集合节点排除内置策略                                           |

### 启用组与金额/流量设置

当前启用且 `rule_only=true` 的组：

- `🚀 节点选择`：候选池 `✈ cf456节点 / ✈ cf789节点 / ✈ 69云节点 / ✈ bianyi节点 / ✈ roxi节点`，空池兜底 `fallback_group` 已清空（原 `🔄 所有自动` URLTest 组已删除）
- `✈ cf456节点`、`✈ cf789节点`、`✈ bianyi节点`、`✈ roxi节点`、`✈ 69云节点`

集合：

- `bianyi1`: 提供商 bianyi + 关键词 `bianyi-b1`，`score_min=40`
- `bianyi2`: 提供商 bianyi + 关键词 `bianyi-b2`，`score_min=40`
- `bianyi1-m` / `bianyi2-m`: 美国子集合，备用
- `roxi1`: 提供商 roxi + 关键词 `roxi1`
- `roxi2`: 提供商 roxi + 关键词 `roxi2`
- `69`: 提供商 69云 + 关键词美国/日本/新加坡/德国等，排除香港，`score_min=35`

流量额度（UI 配置）：

- `provider:69云` 月额度 300GB
- `set:bianyi1`、`set:bianyi2` 每日 1.5GB、每月 50GB
- `set:roxi1`、`set:roxi2` 每日 5GB、每月 100GB

再次提醒：规则中 bianyi 用 1GB、roxi 用 3GB 作为切换阈值，与上面每日额度（1.5GB/5GB）不同，二者独立生效。

## 在其它环境复用（给 AI 的步骤）

1. 先确认目标环境有同样的 mihomo + router-ui 项目，且启用了 `feat/smart-scheduler-v2` 对应功能（热探测、紧急切换、当前节点指标、滞回）。
2. 建立策略组/提供商/集合并确认名称；按本 README 的“命名映射”替换模板占位符：
   - 可以直接用 `rules.template.json` / `settings.template.json` 做文本替换；
   - 或直接把实际名称和目标额度发给 AI，让它参考本 README 和 `*.sanitized.json` 生成。
3. 先导入/保存设置（`settings.template.json` 替换后的 patch），检查校验通过；
4. 再导入规则（`rules.template.json` 替换后 payload），调用 `/api/rules/preview-all` 必须 0 错误；
5. 根据目标机场额度调整：
   - CF 额度规则阈值（默认 80%，每日额度 100000）
   - 均衡差值（默认 5 个百分点，持续 5 分钟）
   - 备用流量阈值（bianyi 1GB、roxi 3GB）
   - `traffic_quotas` 与 `sets` 关键词
6. 先 `recommend` 或干跑观察，再切 `switch`；保留普通防抖 300 秒/10 次与紧急 60 秒/15 次。

### 给 AI 的提示词模板

```text
请参考本仓库 router-config/README.md、rules.template.json、settings.template.json，
为我的 mihomo + router-ui 环境生成可直接导入的设置 patch 和规则 JSON。

我的对象映射：
- 父组：{{PARENT_GROUP}}
- CF 账户A组/提供商：{{CF_A_GROUP}} / {{CF_A_PROVIDER}}，日额度 {{CF_A_DAILY_LIMIT}}
- CF 账户B组/提供商：{{CF_B_GROUP}} / {{CF_B_PROVIDER}}，日额度 {{CF_B_DAILY_LIMIT}}
- 备用机场：{{BACKUP_69_GROUP}} / {{BACKUP_69_PROVIDER}} / {{BACKUP_69_SET}}，月额度 {{BACKUP_69_MONTH_GB}}GB
- bianyi：{{BIANYI_GROUP}} / {{BIANYI_PROVIDER}} / sets {{BIANYI_SET_1}},{{BIANYI_SET_2}}，规则阈值 {{BIANYI_RULE_GB}}GB
- roxi：{{ROXI_GROUP}} / {{ROXI_PROVIDER}} / sets {{ROXI_SET_1}},{{ROXI_SET_2}}，规则阈值 {{ROXI_RULE_GB}}GB

必须保留的设计不变量：
1. CF 80% 切另一账户，且目标组必须 group_usable_count>=1；
2. 两边 CF 用量差>=5 个百分点且持续 5 分钟才均衡切组，冷却 300 秒；
3. 两边都<80% 时按评分选 CF，要求领先>=2 分且用量差<5 个百分点；
4. 备用流量均摊规则按集合轮换，不能给跨集合规则强加 score_delta；
5. 最佳节点动作使用 rule_margin=3 滞回，当前不在目标集合时不限制；
6. 热探测 hot_probe(interval 60s, timeout 3000ms, concurrency 2)；
7. 每组有 emergency 规则：current_usable<1 或 current_fail_streak>=2，且组有可用节点 -> best_leaf；
8. 父组紧急兜底：当前子组完全不可用时，一侧 CF 可用另一侧不可用 -> 切可用侧；
9. 普通冷却 300s/10次每小时，紧急冷却 60s/15次每小时；
10. fallback.allow_direct=false；
11. 出口 IP 单元 egress.groups 映射 CF 组到 provider/rep_group/probe_group，隐藏组以 __ 开头且不被手动冻结检测；
12. CF 代表轮询在已用达到 egress.cf_pause_pct(80%) 时暂停，避免额度紧张时增加请求；
13. 同 IP 优先 same_ip_min_score=60，当前 IP 有达标候选时优先同 IP。

输出：
- settings.patch.json（不要包含任何 Token/Secret/Account ID）
- rules.json（结构 {"rules":[...]}）
- 每条规则一句话解释 + 需要人工确认的对象名/额度清单
```

## 更新维护流程

以后只要规则或设置发生变化，就按以下流程同步本目录：

1. 从路由器读取最新配置：
   - `GET /api/rules` → 更新 `rules.sanitized.json`
   - `GET /api/settings` → 更新 `settings.sanitized.json`
2. 脱敏检查：
   - 删除/清空 `api_token`、`account_id`、`secret`、`chat_id`、`token`、`password`、`api_key`、`authorization`
   - 必须删除 `ui_prefs`、`providers_manual`
   - `cloudflare.accounts` 只保留 `name/providers/daily_limit/enabled`
3. 更新占位符模板 `rules.template.json` 与 `settings.template.json`：
   - 按“命名映射”把实际组/提供商/集合名替换成 `{{...}}`
4. 更新本 README：
   - 规则清单与原因（新增/删除/阈值变化）
   - 设置项当前值与影响
   - 底部版本记录追加一行
5. 本地验证：JSON 语法合法；仓库内搜索没有 Token/账号 ID/密码；`rules.template.json` 可直接替换。
6. 提交并推送到 `mine/feat/smart-scheduler-v2`，提交信息注明“同步配置快照”。

## 版本记录

| 日期       | 变化                                                                                                                                                                       |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 2026-12-21 | 初始脱敏快照：19 条基础规则（CF 额度/均衡/评分选择、备用流量均摊、组内最佳）+ 7 条紧急规则（当前节点故障 5 条、父组 CF 故障兜底 2 条），共 26 条；热探测/紧急防抖/滞回设置 |

| 2026-12-27 | 同步规则 26→28：新增站点不合格紧急切换规则 ×2（`紧急:cf456站点不合格切最佳` / `紧急:cf789站点不合格切最佳`），新增指标 `current_site_ok` / `group_site_ok_count`；设置新增 Top-K 备选（K=5、6h 全量、300s 冷却、每小时 6 次、`rep_topk_fill_site_ok` 站点合格补齐）与站点体检（3 站 / 3 轮 / 4h / 12h 有效 / 门禁），数据库 `site_days=7`；快照同步 2026-12-27 线上值 |
