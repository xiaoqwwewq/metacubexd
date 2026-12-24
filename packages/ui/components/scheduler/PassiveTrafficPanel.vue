<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'PassiveTrafficPanel' })

const { api } = useSchedulerApi()
const overview = ref<any>(null)
const live = ref<any>(null)
const hours = ref(24)
const providerFilter = ref('')
const loading = ref(false)
const liveLoading = ref(false)
const error = ref('')
let liveTimer: ReturnType<typeof setInterval> | null = null
let histTimer: ReturnType<typeof setInterval> | null = null

const liveData = computed(() => live.value?.live || {})
const recent = computed<any[]>(() => live.value?.recent || [])
const liveNodes = computed<any[]>(() => liveData.value?.nodes || [])
const topConnections = computed<any[]>(
  () => liveData.value?.top_connections || [],
)
const stats = computed(() => live.value || overview.value?.stats || {})
const nodes = computed<any[]>(() => overview.value?.nodes || [])
const byDomain = computed<any[]>(() => overview.value?.by_domain || [])
const byIp = computed<any[]>(() => overview.value?.by_ip || [])
const matrix = computed<any[]>(() => overview.value?.matrix || [])
const switches = computed<any[]>(() => overview.value?.switches || [])

const providers = computed(() => {
  const set = new Set<string>()
  for (const n of nodes.value) {
    if (n.provider) set.add(n.provider)
  }
  return Array.from(set).sort()
})

const filteredNodes = computed(() => {
  if (!providerFilter.value) return nodes.value
  return nodes.value.filter((n) => n.provider === providerFilter.value)
})

const sparkline = computed(() => {
  const values = recent.value.map((x) => Number(x.total_mbps) || 0)
  const width = 260
  const height = 56
  if (!values.length) {
    return { points: '', width, height, max: 0, last: 0 }
  }
  const max = Math.max(1, ...values)
  const step = values.length > 1 ? width / (values.length - 1) : width
  const points = values
    .map((v, i) => {
      const x = (i * step).toFixed(1)
      const y = (height - (v / max) * (height - 4) - 2).toFixed(1)
      return `${x},${y}`
    })
    .join(' ')
  return {
    points,
    width,
    height,
    max,
    last: values[values.length - 1],
  }
})

function fmtMbps(v: any, digits = 1) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '未观测'
  return Number(v).toFixed(digits)
}

function fmtInt(v: any) {
  const n = Number(v)
  if (!Number.isFinite(n)) return '0'
  return n.toLocaleString('zh-CN')
}

function fmtBytes(v: any) {
  const n = Number(v) || 0
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)} GB`
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)} MB`
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)} KB`
  return `${n} B`
}

function fmtTime(ts: any) {
  if (!ts) return '--'
  return new Date(Number(ts) * 1000).toLocaleString()
}

function fmtShortTime(ts: any) {
  if (!ts) return '--'
  const d = new Date(Number(ts) * 1000)
  return d.toLocaleTimeString('zh-CN', { hour12: false })
}

function activeMinutes(v: any) {
  return Math.round((Number(v) || 0) / 60)
}

function confidence(item: any) {
  const secs = Number(item?.active_secs) || 0
  if (secs < 30) return { label: '样本少', cls: 'badge-ghost' }
  if (secs < 180) return { label: '初步', cls: 'badge-warning' }
  return { label: '较充足', cls: 'badge-success' }
}

async function loadLive() {
  if (liveLoading.value) return
  liveLoading.value = true
  try {
    live.value = await api('/api/passive/live')
  } catch {
    // keep last live data; overview error is enough to surface the problem
  } finally {
    liveLoading.value = false
  }
}

async function loadOverview() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    overview.value = await api(`/api/passive/overview?hours=${hours.value}`)
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

function refreshAll() {
  loadLive()
  loadOverview()
}

watch(hours, () => loadOverview())

onMounted(() => {
  loadLive()
  loadOverview()
  liveTimer = setInterval(() => {
    if (!document.hidden) loadLive()
  }, 2000)
  histTimer = setInterval(() => {
    if (!document.hidden) loadOverview()
  }, 15000)
})

onBeforeUnmount(() => {
  if (liveTimer) clearInterval(liveTimer)
  if (histTimer) clearInterval(histTimer)
})
</script>

<template>
  <div class="flex min-h-0 flex-col gap-3">
    <div
      class="rounded-xl border border-base-content/10 bg-base-200 p-3 text-xs text-base-content/60"
    >
      被动流量观测：每秒只读 mihomo
      <code>/connections</code
      >，按连接累计字节增量，统计当前正在使用节点的真实吞吐（Mbps）、活跃秒数、低速秒数与字节数。不主动测速、不修改
      mihomo
      配置、不影响调度决策。数据按分钟写入本地数据库，仅作展示和后续分析。
    </div>

    <div class="flex flex-wrap items-center gap-2 text-xs">
      <label class="flex items-center gap-1">
        时间范围
        <select v-model.number="hours" class="select-bordered select select-xs">
          <option :value="1">1 小时</option>
          <option :value="6">6 小时</option>
          <option :value="24">24 小时</option>
          <option :value="72">3 天</option>
          <option :value="168">7 天</option>
        </select>
      </label>
      <label class="flex items-center gap-1">
        提供商
        <select
          v-model="providerFilter"
          class="select-bordered select select-xs"
        >
          <option value="">全部</option>
          <option v-for="p in providers" :key="p" :value="p">
            {{ p }}
          </option>
        </select>
      </label>
      <button
        class="btn btn-ghost btn-xs"
        :disabled="loading"
        @click="refreshAll"
      >
        <IconRefresh class="h-4 w-4" />
        刷新
      </button>
      <span class="ml-auto text-base-content/50">
        采集 {{ stats.running ? '运行中' : '未运行' }} · 间隔
        {{ stats.interval_sec ?? '--' }}s · 上次采样
        {{ fmtShortTime(stats.last_sample_ts) }} · 采样
        {{ fmtInt(stats.samples) }} 次
        <template v-if="stats.last_error">
          · <span class="text-error">错误：{{ stats.last_error }}</span>
        </template>
      </span>
    </div>

    <div
      v-if="error"
      class="flex items-center gap-2 rounded-xl border border-error/40 bg-error/5 p-3 text-xs text-error"
    >
      读取被动流量数据失败：{{ error }}
    </div>

    <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="text-xs text-base-content/50">当前总速率</div>
        <div class="mt-1 text-2xl font-semibold tabular-nums">
          {{ fmtMbps(liveData.total_mbps, 2) }}
          <span class="text-sm font-normal text-base-content/60">Mbps</span>
        </div>
        <div class="text-xs text-base-content/50">
          ≈
          {{
            fmtInt(Math.round((Number(liveData.total_mbps) || 0) * 1000))
          }}
          kbps
        </div>
      </div>
      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="text-xs text-base-content/50">活跃连接</div>
        <div class="mt-1 text-2xl font-semibold tabular-nums">
          {{ fmtInt(liveData.connections) }}
        </div>
        <div class="text-xs text-base-content/50">
          有速率节点 {{ liveNodes.length }} 个
        </div>
      </div>
      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="text-xs text-base-content/50">采样状态</div>
        <div class="mt-1 text-lg font-semibold">
          {{ stats.running ? '采集中' : '未运行' }}
        </div>
        <div class="text-xs text-base-content/50">
          耗时 {{ stats.last_duration_ms ?? '--' }} ms · 缓冲
          {{ stats.buffered_minutes ?? 0 }} 分钟
        </div>
      </div>
      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="text-xs text-base-content/50">最近窗口峰值</div>
        <div class="mt-1 text-2xl font-semibold tabular-nums">
          {{ fmtMbps(sparkline.max, 2) }}
          <span class="text-sm font-normal text-base-content/60">Mbps</span>
        </div>
        <div class="text-xs text-base-content/50">
          最近 {{ recent.length }} 秒采样
        </div>
      </div>
    </div>

    <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
      <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div class="text-sm font-medium">实时总速率（最近几分钟）</div>
        <div class="text-xs text-base-content/50">
          最高 {{ fmtMbps(sparkline.max, 2) }} Mbps · 当前
          {{ fmtMbps(sparkline.last, 2) }} Mbps
        </div>
      </div>
      <svg
        :viewBox="`0 0 ${sparkline.width} ${sparkline.height}`"
        class="h-20 w-full"
        preserveAspectRatio="none"
      >
        <polyline
          v-if="sparkline.points"
          :points="sparkline.points"
          fill="none"
          stroke="currentColor"
          stroke-width="1.8"
          class="text-primary"
        />
      </svg>
    </div>

    <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 text-sm font-medium">实时节点速率</div>
        <div v-if="!liveNodes.length" class="text-xs text-base-content/50">
          当前没有活跃连接（或采集尚未完成首次采样）。
        </div>
        <div v-else class="flex flex-col gap-1">
          <div
            v-for="n in liveNodes"
            :key="n.node"
            class="flex items-center justify-between gap-2 rounded-lg px-2 py-1 text-xs"
            :class="n.active ? 'bg-success/10' : 'bg-base-300/40'"
          >
            <span class="min-w-0 flex-1 truncate" :title="n.node">
              {{ n.node }}
            </span>
            <span class="tabular-nums"> {{ fmtMbps(n.mbps, 2) }} Mbps </span>
            <span class="text-base-content/50">
              ↓{{ fmtMbps(n.down_mbps, 1) }} ↑{{ fmtMbps(n.up_mbps, 1) }}
            </span>
            <span class="badge badge-xs"> {{ n.conns }} 连接 </span>
          </div>
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 text-sm font-medium">
          当前活跃连接（前一秒速率 Top 10）
        </div>
        <div v-if="!topConnections.length" class="text-xs text-base-content/50">
          暂无速率样本。
        </div>
        <div v-else class="overflow-x-auto">
          <table class="table table-xs">
            <thead>
              <tr>
                <th>Host</th>
                <th>节点</th>
                <th class="text-right">Mbps</th>
                <th class="text-right">累计下载</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(c, idx) in topConnections" :key="`${c.node}-${idx}`">
                <td class="max-w-48 truncate" :title="c.host">{{ c.host }}</td>
                <td class="max-w-56 truncate" :title="c.node">{{ c.node }}</td>
                <td class="text-right tabular-nums">
                  {{ fmtMbps(c.mbps, 2) }}
                </td>
                <td class="text-right tabular-nums">
                  {{ fmtBytes(c.download) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
      <div class="mb-1 text-sm font-medium">
        节点吞吐排行（{{ hours }} 小时被动观测）
      </div>
      <div class="mb-2 text-xs text-base-content/50">
        p50 / p90
        为活跃秒速率的加权近似；样本少表示该节点被使用的活跃秒不足，结论需继续积累。字节与速率来自实际连接，不含探测器流量。
      </div>
      <div class="overflow-x-auto">
        <table class="table table-xs">
          <thead>
            <tr>
              <th>节点</th>
              <th>提供商</th>
              <th class="text-right">活跃分钟</th>
              <th class="text-right">活跃秒</th>
              <th class="text-right">p50 Mbps</th>
              <th class="text-right">p90 Mbps</th>
              <th class="text-right">峰值 Mbps</th>
              <th class="text-right">平均 Mbps</th>
              <th class="text-right">新连接</th>
              <th class="text-right">下行流量</th>
              <th>置信度</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="n in filteredNodes" :key="n.node">
              <td class="max-w-64 truncate" :title="n.node">{{ n.node }}</td>
              <td>{{ n.provider || '--' }}</td>
              <td class="text-right tabular-nums">
                {{ activeMinutes(n.active_secs) }}
              </td>
              <td class="text-right tabular-nums">
                {{ fmtInt(n.active_secs) }}
              </td>
              <td class="text-right tabular-nums">{{ fmtMbps(n.mbps_p50) }}</td>
              <td class="text-right tabular-nums">{{ fmtMbps(n.mbps_p90) }}</td>
              <td class="text-right tabular-nums">
                {{ fmtMbps(n.peak_mbps) }}
              </td>
              <td class="text-right tabular-nums">{{ fmtMbps(n.mbps_avg) }}</td>
              <td class="text-right tabular-nums">{{ fmtInt(n.new_conns) }}</td>
              <td class="text-right tabular-nums">{{ fmtBytes(n.down) }}</td>
              <td>
                <span class="badge badge-xs" :class="confidence(n).cls">
                  {{ confidence(n).label }}
                </span>
              </td>
            </tr>
            <tr v-if="!filteredNodes.length">
              <td colspan="11" class="text-center text-base-content/50">
                暂无被动流量数据。开始有真实流量后约 1–2 分钟出现。
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="grid grid-cols-1 gap-3 xl:grid-cols-3">
      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 text-sm font-medium">CF 优选域名（被动汇总）</div>
        <div class="overflow-x-auto">
          <table class="table table-xs">
            <thead>
              <tr>
                <th>域名</th>
                <th class="text-right">p50</th>
                <th class="text-right">p90</th>
                <th class="text-right">活跃秒</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="d in byDomain" :key="d.domain">
                <td>{{ d.domain }}</td>
                <td class="text-right">{{ fmtMbps(d.mbps_p50) }}</td>
                <td class="text-right">{{ fmtMbps(d.mbps_p90) }}</td>
                <td class="text-right">{{ fmtInt(d.active_secs) }}</td>
              </tr>
              <tr v-if="!byDomain.length">
                <td colspan="4" class="text-center text-base-content/50">
                  暂无 CF 被动数据
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 text-sm font-medium">
          CF proxy IP（被动汇总，前 20）
        </div>
        <div class="overflow-x-auto">
          <table class="table table-xs">
            <thead>
              <tr>
                <th>proxy IP</th>
                <th class="text-right">p50</th>
                <th class="text-right">p90</th>
                <th class="text-right">活跃秒</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="ip in byIp.slice(0, 20)" :key="ip.ip">
                <td>{{ ip.ip }}</td>
                <td class="text-right">{{ fmtMbps(ip.mbps_p50) }}</td>
                <td class="text-right">{{ fmtMbps(ip.mbps_p90) }}</td>
                <td class="text-right">{{ fmtInt(ip.active_secs) }}</td>
              </tr>
              <tr v-if="!byIp.length">
                <td colspan="4" class="text-center text-base-content/50">
                  暂无 CF 被动数据
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 text-sm font-medium">域名 × IP 组合（前 20）</div>
        <div class="overflow-x-auto">
          <table class="table table-xs">
            <thead>
              <tr>
                <th>域名</th>
                <th>proxy IP</th>
                <th class="text-right">p50</th>
                <th class="text-right">活跃秒</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in matrix.slice(0, 20)" :key="`${m.domain}-${m.ip}`">
                <td class="max-w-40 truncate" :title="m.domain">
                  {{ m.domain }}
                </td>
                <td class="max-w-40 truncate" :title="m.ip">{{ m.ip }}</td>
                <td class="text-right">{{ fmtMbps(m.mbps_p50) }}</td>
                <td class="text-right">{{ fmtInt(m.active_secs) }}</td>
              </tr>
              <tr v-if="!matrix.length">
                <td colspan="4" class="text-center text-base-content/50">
                  暂无 CF 被动数据
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
      <div class="mb-1 text-sm font-medium">
        切换前后被动速率对照（最近 20 次切换）
      </div>
      <div class="mb-2 text-xs text-base-content/50">
        切换前取原节点前 5 分钟活跃平均 Mbps，切换后取新节点后 5 分钟活跃平均
        Mbps。没有活跃流量时显示“--”，不参与判断。
      </div>
      <div class="overflow-x-auto">
        <table class="table table-xs">
          <thead>
            <tr>
              <th>时间</th>
              <th>组</th>
              <th>原节点 → 新节点</th>
              <th class="text-right">切换前 Mbps</th>
              <th class="text-right">切换后 Mbps</th>
              <th class="text-right">变化</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in switches" :key="s.ts">
              <td class="whitespace-nowrap">{{ fmtTime(s.ts) }}</td>
              <td class="max-w-40 truncate" :title="s.group">{{ s.group }}</td>
              <td
                class="max-w-72 truncate"
                :title="`${s.from_node} → ${s.to_node}`"
              >
                {{ s.from_node }} → {{ s.to_node }}
              </td>
              <td class="text-right">{{ fmtMbps(s.from_mbps) }}</td>
              <td class="text-right">{{ fmtMbps(s.to_mbps) }}</td>
              <td
                class="text-right tabular-nums"
                :class="
                  s.delta_mbps === null
                    ? ''
                    : s.delta_mbps >= 0
                      ? 'text-success'
                      : 'text-error'
                "
              >
                {{
                  s.delta_mbps === null
                    ? '--'
                    : `${s.delta_mbps >= 0 ? '+' : ''}${fmtMbps(s.delta_mbps)}`
                }}
              </td>
            </tr>
            <tr v-if="!switches.length">
              <td colspan="6" class="text-center text-base-content/50">
                该时间范围内没有切换记录
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
