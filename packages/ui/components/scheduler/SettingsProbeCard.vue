<script setup lang="ts">
defineProps<{
  providers: any[]
  saving: boolean
  status: any
  siteSitesText: string
  fmtTime: (...args: any[]) => any
  onSiteSitesInput: (...args: any[]) => any
  probeNow: (...args: any[]) => any
  saveEgressGroups: (...args: any[]) => any
  egressGroupEntries: any
  egressGroupOptions: (...args: any[]) => any
  egressProviderOptions: (...args: any[]) => any
  egressInternalOptions: (...args: any[]) => any
  egressMappingStatus: (...args: any[]) => any
  egressStatusClass: (...args: any[]) => any
  addEgressGroup: (...args: any[]) => any
  removeEgressGroup: (...args: any[]) => any
  onEgressGroupSelect: (...args: any[]) => any
  onEgressProviderChange: (...args: any[]) => any
  loadEgressMeta: (...args: any[]) => any
}>()

const settings = defineModel<any>('settings', { required: true })
</script>

<template>
  <!-- 5. active probe -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑤ 主动补测（内核没数据时）</span>
      <label class="flex cursor-pointer items-center gap-1">
        <input
          v-model="settings.sampling.active.enabled"
          type="checkbox"
          class="toggle toggle-xs"
        />
        启用
      </label>
      <button class="btn btn-ghost btn-xs" :disabled="saving" @click="probeNow">
        立即补测一次
      </button>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        只对“按组管理”里启用的组工作：节点数据过期/缺失时主动调用 mihomo
        组测速补齐样本。关闭后过期节点会一直不参与推荐；补测会增加路由器和节点请求量。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label class="flex flex-col gap-1">
          补测过期阈值（分钟）
          <input
            v-model.number="settings.sampling.active.stale_minutes"
            type="number"
            min="2"
            max="120"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            专门用于判断要不要主动补测；超过此时间无样本才补测
          </span>
        </label>
        <label class="flex flex-col gap-1">
          常规每轮节点上限（个）
          <input
            v-model.number="settings.sampling.active.max_nodes"
            type="number"
            min="5"
            max="300"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            5–300；越大补得快但一轮耗时和 CPU 升高；建议 20
          </span>
        </label>
        <label class="flex flex-col gap-1">
          单次超时（毫秒）
          <input
            v-model.number="settings.sampling.active.timeout_ms"
            type="number"
            min="1000"
            max="15000"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1000–15000；过小误判失败，过大拖慢补测轮次；建议 5000
          </span>
        </label>
        <label class="flex flex-col gap-1">
          最小间隔（秒）
          <input
            v-model.number="settings.sampling.active.min_interval_sec"
            type="number"
            min="30"
            max="1800"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            30–1800；两次补测至少间隔多久；过小会频繁测速
          </span>
        </label>
        <label class="flex flex-col gap-1">
          闲时时段
          <input
            v-model="settings.sampling.active.idle_window"
            placeholder="02:00-06:00"
            class="input-bordered input w-28 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            此时间段内用下面较大的闲时上限；支持跨午夜如 23:00-06:00
          </span>
        </label>
        <label class="flex flex-col gap-1">
          闲时每轮节点上限（个）
          <input
            v-model.number="settings.sampling.active.idle_max_nodes"
            type="number"
            min="5"
            max="400"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            5–400；建议 40；过大夜间也占带宽/CPU
          </span>
        </label>
        <label class="flex flex-col gap-1 sm:col-span-2">
          主动补测测速地址（留空用默认）
          <input
            v-model="settings.sampling.active.test_url"
            placeholder="留空使用主评分测速地址"
            class="input-bordered input w-full input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            只影响主动补测请求的 URL，不改变评分数据的来源 URL
          </span>
        </label>
      </div>
      <div class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label class="flex flex-col gap-1 opacity-60">
          并发（保留项）
          <input
            v-model.number="settings.sampling.active.concurrency"
            type="number"
            min="1"
            max="32"
            class="input-bordered input w-24 input-xs"
            disabled
          />
          <span class="text-[11px] text-base-content/40">
            当前版本组测速并发由内核处理，此项仅保留配置、暂不影响实际并发
          </span>
        </label>
        <label class="flex flex-col gap-1 opacity-60">
          闲时并发（保留项）
          <input
            v-model.number="settings.sampling.active.idle_concurrency"
            type="number"
            min="1"
            max="32"
            class="input-bordered input w-24 input-xs"
            disabled
          />
          <span class="text-[11px] text-base-content/40">
            同上，当前版本暂不生效
          </span>
        </label>
      </div>
      <div class="mt-2 text-[11px] text-base-content/40">
        最近一次补测：{{ fmtTime(status?.active_probe?.last_ts) }} ·
        {{ status?.active_probe?.note || '--' }}
      </div>
      <div
        class="mt-3 rounded-xl border border-base-content/10 bg-base-100/40 p-3"
      >
        <div class="mb-1 flex flex-wrap items-center gap-2">
          <span class="font-medium text-base-content/80"
            >当前节点热探测（单节点快速体检）</span
          >
          <label class="flex cursor-pointer items-center gap-1">
            <input
              v-model="settings.sampling.hot_probe.enabled"
              type="checkbox"
              class="toggle toggle-xs"
            />
            启用
          </label>
        </div>
        <p class="mb-2 text-[11px] text-base-content/50">
          每个调度轮询只测“按组管理”里启用策略组的当前节点（通过 mihomo
          单测接口，超时 3 秒、并发
          2）；当前节点失败时再补测该组候选节点，让故障切换在 1–2
          分钟内发现，而不是等整组 11 分钟补测。
        </p>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label class="flex flex-col gap-1">
            热探测间隔（秒）
            <input
              v-model.number="settings.sampling.hot_probe.interval_sec"
              type="number"
              min="30"
              max="600"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              30–600；当前节点样本超过此时间就重测；受完整轮询间隔影响，建议
              60–90
            </span>
          </label>
          <label class="flex flex-col gap-1">
            单节点超时（毫秒）
            <input
              v-model.number="settings.sampling.hot_probe.timeout_ms"
              type="number"
              min="1000"
              max="15000"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              1000–15000；过小会误判超时，过大拖慢一轮；建议 3000
            </span>
          </label>
          <label class="flex flex-col gap-1">
            热探测并发
            <input
              v-model.number="settings.sampling.hot_probe.concurrency"
              type="number"
              min="1"
              max="8"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              1–8；同时测几个当前节点；建议 2，越大越吃路由器 CPU
            </span>
          </label>
          <label class="flex flex-col gap-1">
            失败后验证候选数
            <input
              v-model.number="settings.sampling.hot_probe.candidate_count"
              type="number"
              min="0"
              max="10"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              0–10；当前节点失败时是否触发一次该组候选补测；建议 3（0=关闭）
            </span>
          </label>
        </div>
        <div class="mt-2 text-[11px] text-base-content/40">
          最近一次热探测：{{ fmtTime(status?.hot_probe?.last_ts) }} ·
          {{ status?.hot_probe?.note || '--' }}
        </div>
      </div>
      <div
        class="mt-3 rounded-xl border border-base-content/10 bg-base-100/40 p-3"
      >
        <div class="mb-1 flex flex-wrap items-center gap-2">
          <span class="font-medium text-base-content/80"
            >出口 IP 单元 / 同出口 IP 优先</span
          >
          <label class="flex cursor-pointer items-center gap-1">
            <input
              v-model="settings.egress.enabled"
              type="checkbox"
              class="toggle toggle-xs"
            />
            启用
          </label>
        </div>
        <p class="mb-2 text-[11px] text-base-content/50">
          用于“节点名以 -IPv4 结尾”的大组（如 cf456/cf789）：同出口 IP
          的节点共享同一个 proxy IP。当前节点不合格时优先在同 IP
          候选里切最佳；同 IP 无达标节点才换出口 IP。大组不做整组 500
          节点周期补测，改为当前节点热探测 + 每个 IP 代表节点低频轮询。
        </p>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label class="flex flex-col gap-1">
            同出口 IP 最低分（分）
            <input
              v-model.number="settings.egress.same_ip_min_score"
              type="number"
              min="0"
              max="100"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              同 IP 候选达到此分才优先保持 IP；否则回退全局最佳（建议 60）
            </span>
          </label>
          <label class="flex flex-col gap-1">
            代表节点轮询间隔（秒）
            <input
              v-model.number="settings.egress.rep_probe_interval_sec"
              type="number"
              min="60"
              max="86400"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              每个出口 IP 选 1 个代表节点测速；建议 420 秒（按 90
              秒轮询节拍实际约 7.5 分钟，45 分钟窗口可保留约 6 轮，避免只剩 3
              条样本）
            </span>
          </label>
          <label class="flex flex-col gap-1">
            <span class="flex items-center gap-2">
              <input
                v-model="settings.egress.current_ip_sibling_probe"
                type="checkbox"
                class="toggle toggle-xs"
              />
              当前 IP 组内其他节点随轮询补测
            </span>
            <span class="text-[11px] text-base-content/40">
              只补测当前出口 IP 下、除当前节点和代表节点之外的节点（通常 4
              个）；约增加 0.8% 日请求，故障时同 IP 备用节点已预热
            </span>
          </label>
          <div
            class="rounded-xl border border-base-content/10 p-2 sm:col-span-2"
          >
            <label class="flex items-center gap-2 text-xs">
              <input
                v-model="settings.egress.rep_topk_enabled"
                type="checkbox"
                class="toggle toggle-xs"
              />
              只轮询最优 K 个备选 IP 组（其余按需补测）
            </label>
            <div class="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
              <label class="flex flex-col gap-1">
                备选 IP 组数量 K
                <input
                  v-model.number="settings.egress.rep_topk_count"
                  type="number"
                  min="1"
                  max="20"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                候选合规最低分
                <input
                  v-model.number="settings.egress.rep_topk_candidate_min_score"
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                周期全量刷新（秒）
                <input
                  v-model.number="settings.egress.rep_topk_full_interval_sec"
                  type="number"
                  min="0"
                  max="86400"
                  class="input-bordered input w-24 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                全量补齐冷却（秒）
                <input
                  v-model.number="settings.egress.rep_topk_full_cooldown_sec"
                  type="number"
                  min="0"
                  max="3600"
                  class="input-bordered input w-24 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                每小时全量上限
                <input
                  v-model.number="settings.egress.rep_topk_full_max_per_hour"
                  type="number"
                  min="1"
                  max="60"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                候选样本有效期（秒）
                <input
                  v-model.number="
                    settings.egress.rep_topk_candidate_max_age_sec
                  "
                  type="number"
                  min="60"
                  max="7200"
                  class="input-bordered input w-24 input-xs"
                />
              </label>
            </div>
            <p class="mt-1 text-[11px] text-base-content/40">
              开启后每个间隔只测最优 K 个备选 IP 组的代表；候选失败、过期或当前
              IP 变化时触发一次全量代表轮询并重新补满 K 个。关闭则每次全量。
            </p>
            <label class="mt-2 flex items-center gap-2 text-xs">
              <input
                v-model="settings.egress.rep_topk_fill_site_ok"
                type="checkbox"
                class="toggle toggle-xs"
              />
              候选不足 K 时用站点合格 IP 组补齐（旧分数高优先，进入代表轮询）
            </label>
          </div>
          <div
            class="rounded-xl border border-base-content/10 p-2 sm:col-span-2"
          >
            <label class="flex items-center gap-2 text-xs">
              <input
                v-model="settings.egress.site_check_enabled"
                type="checkbox"
                class="toggle toggle-xs"
              />
              站点可达性体检（验证 proxyip fallback）
            </label>
            <div class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
              <label class="flex flex-col gap-1 sm:col-span-2">
                站点清单（每行一个 URL；空=不启用）
                <textarea
                  :value="siteSitesText"
                  rows="4"
                  class="input-bordered textarea w-full textarea-xs"
                  @input="onSiteSitesInput"
                />
              </label>
              <label class="flex flex-col gap-1">
                体检轮数
                <input
                  v-model.number="settings.egress.site_check_rounds"
                  type="number"
                  min="1"
                  max="5"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                单站通过率
                <input
                  v-model.number="settings.egress.site_check_pass_ratio"
                  type="number"
                  min="0"
                  max="1"
                  step="0.05"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                合格所需站点数（0=全部）
                <input
                  v-model.number="settings.egress.site_check_min_pass"
                  type="number"
                  min="0"
                  max="20"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                体检间隔（秒）
                <input
                  v-model.number="settings.egress.site_check_interval_sec"
                  type="number"
                  min="0"
                  max="86400"
                  class="input-bordered input w-24 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                单次超时（毫秒）
                <input
                  v-model.number="settings.egress.site_check_timeout_ms"
                  type="number"
                  min="1000"
                  max="30000"
                  class="input-bordered input w-24 input-xs"
                />
              </label>
              <label class="flex flex-col gap-1">
                结果有效期（秒）
                <input
                  v-model.number="settings.egress.site_check_max_age_sec"
                  type="number"
                  min="3600"
                  max="172800"
                  class="input-bordered input w-24 input-xs"
                />
              </label>
            </div>
            <label class="mt-2 flex items-center gap-2 text-xs">
              <input
                v-model="settings.egress.site_gate_enabled"
                type="checkbox"
                class="toggle toggle-xs"
              />
              站点体检结果接入同 IP 优先 / Top-K 备选筛选
            </label>
            <p class="mt-1 text-[11px] text-base-content/40">
              对每组 50 个代表节点逐个站点做真实请求；站点合格才进入同 IP 优先和
              Top-K 备选。空清单或关闭开关即停用。
            </p>
          </div>
          <label class="flex flex-col gap-1">
            CF 用量暂停代表轮询（%）
            <input
              v-model.number="settings.egress.cf_pause_pct"
              type="number"
              min="0"
              max="100"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              今日 CF 已用达到此比例时暂停代表轮询，保留当前节点热探测；建议
              80，与额度切换规则阈值对齐；0=不暂停
            </span>
          </label>
          <label class="flex flex-col gap-1">
            同 IP 候选探测超时（毫秒）
            <input
              v-model.number="settings.egress.same_ip_timeout_ms"
              type="number"
              min="1000"
              max="15000"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              当前节点失败时逐个测同 IP 其他节点，建议 2000
            </span>
          </label>
          <label class="flex flex-col gap-1">
            跨 IP 候选数（个）
            <input
              v-model.number="settings.egress.other_ip_candidates"
              type="number"
              min="0"
              max="20"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              同 IP 全失败时才探测几个其他 IP 代表，避免全组扫描；建议 3
            </span>
          </label>
          <label class="flex flex-col gap-1">
            提供商同步间隔（秒）
            <input
              v-model.number="settings.sampling.provider_sync_interval_sec"
              type="number"
              min="60"
              max="86400"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              不再每轮拉取完整 provider 历史；建议 1800
            </span>
          </label>
        </div>
        <div
          class="mt-3 rounded-xl border border-base-content/10 bg-base-100/40 p-3"
        >
          <div class="mb-1 flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-medium text-base-content/80">出口组映射</span>
              <span class="badge badge-ghost badge-xs">
                {{ egressGroupEntries.length }} 个
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <button class="btn btn-ghost btn-xs" @click="loadEgressMeta">
                刷新候选
              </button>
              <button class="btn btn-outline btn-xs" @click="addEgressGroup">
                ＋ 添加出口组
              </button>
              <button
                class="btn btn-primary btn-xs"
                :disabled="saving"
                @click="saveEgressGroups"
              >
                保存映射
              </button>
            </div>
          </div>
          <p class="mb-2 text-[11px] leading-relaxed text-base-content/50">
            只有这里登记的组才启用“同 IP 分组、代表轮询、兄弟补测、同 IP
            优先”。资源页 CF 账户里的 providers 负责读取用量和 80%
            暂停；两边匹配时功能才完整。策略组/provider/隐藏组可从右侧下拉自动填充。
          </p>
          <div class="space-y-2">
            <div
              v-for="[groupName, mapping] in egressGroupEntries"
              :key="groupName"
              class="rounded-xl border border-base-content/10 bg-base-200/60 p-2"
            >
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4">
                <label class="flex flex-col gap-1">
                  策略组
                  <select
                    class="select-bordered select w-full select-xs"
                    :value="groupName"
                    @change="onEgressGroupSelect(String(groupName), $event)"
                  >
                    <option
                      v-for="name in egressGroupOptions(String(groupName))"
                      :key="name"
                      :value="name"
                    >
                      {{ name }}
                    </option>
                  </select>
                </label>
                <label class="flex flex-col gap-1">
                  CF Provider
                  <select
                    v-model="mapping.provider"
                    class="select-bordered select w-full select-xs"
                    @change="onEgressProviderChange(String(groupName))"
                  >
                    <option value="">请选择</option>
                    <option
                      v-for="provider in egressProviderOptions(
                        mapping.provider || '',
                      )"
                      :key="provider"
                      :value="provider"
                    >
                      {{ provider }}
                    </option>
                  </select>
                </label>
                <label class="flex flex-col gap-1">
                  代表组 rep_group（可空）
                  <select
                    v-model="mapping.rep_group"
                    class="select-bordered select w-full select-xs"
                  >
                    <option value="">空 / 自动动态代表</option>
                    <option
                      v-for="name in egressInternalOptions(
                        mapping.rep_group || '',
                      )"
                      :key="name"
                      :value="name"
                    >
                      {{ name }}
                    </option>
                  </select>
                </label>
                <label class="flex flex-col gap-1">
                  单测组 probe_group
                  <select
                    v-model="mapping.probe_group"
                    class="select-bordered select w-full select-xs"
                  >
                    <option value="">未配置</option>
                    <option
                      v-for="name in egressInternalOptions(
                        mapping.probe_group || '',
                      )"
                      :key="name"
                      :value="name"
                    >
                      {{ name }}
                    </option>
                  </select>
                </label>
              </div>
              <div class="mt-2 flex flex-wrap items-center gap-1.5">
                <span
                  v-for="(status, index) in egressMappingStatus(
                    String(groupName),
                    mapping,
                  )"
                  :key="index"
                  class="rounded-full px-2 py-0.5 text-[10px] leading-relaxed"
                  :class="egressStatusClass(status.tone)"
                >
                  {{ status.text }}
                </span>
                <button
                  class="btn ml-auto btn-ghost text-error btn-xs"
                  @click="removeEgressGroup(String(groupName))"
                >
                  移除
                </button>
              </div>
            </div>
            <div
              v-if="egressGroupEntries.length === 0"
              class="rounded-xl border border-dashed border-base-content/15 p-3 text-center text-[11px] text-base-content/45"
            >
              还没有出口组映射，点击“添加出口组”自动选择带 -IPv4 的候选策略组。
            </div>
          </div>
        </div>
        <div class="mt-2 text-[11px] text-base-content/40">
          最近一次代表轮询：{{ fmtTime(status?.egress?.last_ts) }} ·
          {{ status?.egress?.note || '--' }}
        </div>
      </div>
    </details>
  </section>
</template>
