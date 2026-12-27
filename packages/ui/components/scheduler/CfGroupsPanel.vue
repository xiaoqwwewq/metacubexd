<script setup lang="ts">
import {
  IconBolt,
  IconChevronDown,
  IconChevronRight,
  IconCloud,
  IconRefresh,
  IconStar,
} from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'CfGroupsPanel' })

interface RecentColor {
  ts: number
  delay: number
  ok: boolean
  color: string
}
interface EgressNode {
  name: string
  domain: string
  ip: string
  provider: string
  is_current: boolean
  eligible: boolean
  qualified: boolean
  recent_pass: boolean
  stale: boolean
  has_samples?: boolean
  last_ts?: number
  sample_count?: number
  age_sec?: number | null
  score?: number | null
  base_score?: number | null
  load_penalty?: number
  load_connections?: number
  median_ms?: number | null
  success_pct?: number | null
  recent_ok?: number
  recent_total?: number
  latest_color?: string | null
  color_string?: string
  colors?: RecentColor[]
  reasons?: string[]
}
interface IpGroup {
  ip: string
  geo?: any
  is_current: boolean
  node_count: number
  qualified_count: number
  eligible_count: number
  untested_count?: number
  best_score?: number | null
  best_node?: string | null
  site_ok?: boolean | null
  site_pass_count?: number | null
  site_total?: number | null
  site_results?: Record<string, any> | null
  nodes: EgressNode[]
}
interface CfAccount {
  name?: string
  requests?: number
  errors?: number
  daily_limit?: number
  used_pct?: number
  remaining_pct?: number
  status?: string
  stale?: boolean
  age_sec?: number | null
  reset_at?: number
}
interface ProviderBlock {
  group: string
  provider: string
  rep_group?: string
  probe_group?: string
  current_node: string
  current_ip: string
  node_count: number
  ip_group_count: number
  qualified_count: number
  eligible_count: number
  untested_count?: number
  cf_pause_pct?: number
  rep_probe_paused?: boolean
  rep_probe_interval_sec?: number
  rep_probe_mode?: string
  rep_topk_enabled?: boolean
  rep_topk_count?: number
  rep_topk_ips?: string[]
  rep_topk_items?: any[]
  rep_topk_pending?: string[]
  rep_full_last_ts?: number
  rep_full_last_reason?: string
  current_ip_sibling_probe?: boolean
  last_rep_probe_ts?: number
  last_sibling_probe_ts?: number
  cf?: CfAccount | null
  cf_summary?: any
  groups: IpGroup[]
}
interface Overview {
  ok: boolean
  ts: number
  enabled: boolean
  same_ip_min_score: number
  freeze_hours: number
  site_check?: any
  providers: ProviderBlock[]
}

const { api } = useSchedulerApi()
const data = ref<Overview | null>(null)
const loading = ref(false)
const siteBusy = ref(false)
const switching = ref('')
const error = ref('')
const collapsed = ref<Record<string, boolean>>({})
const lastCurrent = ref<Record<string, string>>({})
let timer: ReturnType<typeof setInterval> | null = null
let refreshing = false

const providers = computed(() => data.value?.providers || [])
const historyByKey = ref<
  Record<string, { ts: number; nodes: Record<string, any> }>
>({})
const historyLoading = ref<Record<string, boolean>>({})
const historyErrors = ref<Record<string, string>>({})
const CHART_W = 320
const CHART_H = 92
const CHART_PAD_L = 8
const CHART_PAD_R = 8
const CHART_PAD_T = 6
const CHART_PAD_B = 8
const BIG_W = 500
const BIG_H = 220
const BIG_PAD_X = 8
const BIG_PAD_T = 10
const BIG_PAD_B = 10

function groupKey(provider: ProviderBlock, group: IpGroup) {
  return `${provider.group}|${group.ip}`
}

function chartKey(provider: ProviderBlock, group: IpGroup, node: EgressNode) {
  return `${provider.group}|${group.ip}|${node.name}`
}

function isExpanded(provider: ProviderBlock, group: IpGroup) {
  const key = groupKey(provider, group)
  if (key in collapsed.value) return !collapsed.value[key]
  return group.is_current
}

function toggleGroup(provider: ProviderBlock, group: IpGroup) {
  const key = groupKey(provider, group)
  const expanded = isExpanded(provider, group)
  collapsed.value = { ...collapsed.value, [key]: expanded }
  if (!expanded) loadHistory(provider, group)
}

async function loadHistory(provider: ProviderBlock, group: IpGroup) {
  const key = groupKey(provider, group)
  if (historyLoading.value[key]) return
  const cached = historyByKey.value[key]
  if (cached && Date.now() / 1000 - cached.ts < 60) return
  historyLoading.value = { ...historyLoading.value, [key]: true }
  try {
    const res = await api(
      `/api/egress/history?group=${encodeURIComponent(provider.group)}&ip=${encodeURIComponent(group.ip)}&hours=6`,
    )
    const nodes: Record<string, any> = {}
    for (const item of res?.nodes || []) nodes[item.node] = item
    historyByKey.value = {
      ...historyByKey.value,
      [key]: { ts: Date.now() / 1000, nodes },
    }
    const errors = { ...historyErrors.value }
    delete errors[key]
    historyErrors.value = errors
  } catch (e: any) {
    historyErrors.value = {
      ...historyErrors.value,
      [key]: String(e?.message || e),
    }
  } finally {
    const loadingMap = { ...historyLoading.value }
    delete loadingMap[key]
    historyLoading.value = loadingMap
  }
}

function nodeHistory(
  provider: ProviderBlock,
  group: IpGroup,
  node: EgressNode,
) {
  return historyByKey.value[groupKey(provider, group)]?.nodes?.[node.name]
}

function finiteTimestampPoints(series: any) {
  if (!Array.isArray(series)) return []
  return series.filter(
    (point: any) =>
      Array.isArray(point) &&
      Number.isFinite(Number(point[0])) &&
      point[1] != null &&
      Number.isFinite(Number(point[1])),
  )
}

function buildNodeChart(hist: any) {
  if (!hist) return null
  const h = hist.history || {}
  const scoreKeys = ['total', 'latency', 'stability', 'success']
  const snapshotSeries = (hist.snapshots || [])
    .filter((item: any) => Number.isFinite(Number(item.ts)))
    .map((item: any) => [Number(item.ts) * 1000, Number(item.score)])
  const timestamps: number[] = []
  for (const key of [...scoreKeys, 'delay_ms']) {
    for (const point of finiteTimestampPoints(h[key])) {
      timestamps.push(Number(point[0]))
    }
  }
  for (const point of finiteTimestampPoints(snapshotSeries)) {
    timestamps.push(Number(point[0]))
  }
  const delayValues = finiteTimestampPoints(h.delay_ms)
    .map((point: any) => Number(point[1]))
    .filter((value: number) => value > 0)
    .sort((a: number, b: number) => a - b)
  const hasData =
    scoreKeys.some((key) => finiteTimestampPoints(h[key]).length > 0) ||
    delayValues.length > 0
  if (!timestamps.length) {
    return { hasData: false, maxDelay: 100 }
  }
  const minTs = Math.min(...timestamps)
  let maxTs = Math.max(...timestamps)
  if (maxTs <= minTs) maxTs = minTs + 1
  const p90 = delayValues.length
    ? delayValues[Math.floor((delayValues.length - 1) * 0.9)]
    : 0
  const maxDelay = Math.max(100, Math.ceil(p90 / 100) * 100)
  const plotW = CHART_W - CHART_PAD_L - CHART_PAD_R
  const plotH = CHART_H - CHART_PAD_T - CHART_PAD_B

  function pointsOf(series: any, maxVal: number) {
    return finiteTimestampPoints(series).map((point: any) => {
      const ts = Number(point[0])
      const value = Math.max(0, Math.min(maxVal, Number(point[1])))
      return {
        x: CHART_PAD_L + ((ts - minTs) / (maxTs - minTs)) * plotW,
        y: CHART_PAD_T + (1 - value / maxVal) * plotH,
        value,
        ts,
      }
    })
  }

  function pathOf(series: any, maxVal: number) {
    const pts = pointsOf(series, maxVal)
    return pts
      .map(
        (pt: any, index: number) =>
          `${index === 0 ? 'M' : 'L'}${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`,
      )
      .join(' ')
  }

  const seriesArrays = {
    total: finiteTimestampPoints(h.total).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    latency: finiteTimestampPoints(h.latency).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    stability: finiteTimestampPoints(h.stability).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    success: finiteTimestampPoints(h.success).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    delay_ms: finiteTimestampPoints(h.delay_ms).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
  }
  function nearestValue(series: number[][], ts: number) {
    let best: number | null = null
    let bestDiff = Number.POSITIVE_INFINITY
    for (const point of series) {
      const diff = Math.abs(point[0] - ts)
      if (diff < bestDiff) {
        bestDiff = diff
        best = point[1]
      }
    }
    return bestDiff <= 600000 ? best : null
  }
  const timeline = Array.from(new Set(timestamps))
    .sort((a, b) => a - b)
    .map((ts) => ({
      ts,
      total: nearestValue(seriesArrays.total, ts),
      latency: nearestValue(seriesArrays.latency, ts),
      stability: nearestValue(seriesArrays.stability, ts),
      success: nearestValue(seriesArrays.success, ts),
      delay_ms: nearestValue(seriesArrays.delay_ms, ts),
    }))
  const totalDots = pointsOf(h.total, 100)
  const delayDots = pointsOf(h.delay_ms, maxDelay)
  return {
    hasData: true,
    minTs,
    maxTs,
    maxDelay,
    timeline,
    pathTotal: pathOf(h.total, 100),
    pathLatency: pathOf(h.latency, 100),
    pathStability: pathOf(h.stability, 100),
    pathSuccess: pathOf(h.success, 100),
    pathSnapshot: pathOf(snapshotSeries, 100),
    pathDelay: pathOf(h.delay_ms, maxDelay),
    totalDots,
    delayDots,
    hasSnapshot: finiteTimestampPoints(snapshotSeries).length > 0,
  }
}

const chartDataMap = computed(() => {
  const out: Record<string, any> = {}
  for (const provider of providers.value) {
    for (const group of provider.groups || []) {
      for (const node of group.nodes || []) {
        const hist = nodeHistory(provider, group, node)
        if (hist) out[chartKey(provider, group, node)] = buildNodeChart(hist)
      }
    }
  }
  return out
})

function nodeChart(provider: ProviderBlock, group: IpGroup, node: EgressNode) {
  return chartDataMap.value[chartKey(provider, group, node)] || null
}

const summaryMap = computed(() => {
  const out: Record<string, any> = {}
  for (const provider of providers.value) {
    for (const group of provider.groups || []) {
      for (const node of group.nodes || []) {
        const hist = nodeHistory(provider, group, node)
        if (hist?.stats) out[chartKey(provider, group, node)] = hist.stats
      }
    }
  }
  return out
})

function nodeSummary(
  provider: ProviderBlock,
  group: IpGroup,
  node: EgressNode,
) {
  return summaryMap.value[chartKey(provider, group, node)] || null
}

function buildBigChart(hist: any) {
  if (!hist) return { hasData: false, maxDelay: 100, ticks: [], timeline: [] }
  const h = hist.history || {}
  const scoreKeys = ['total', 'latency', 'stability', 'success']
  const seriesArrays = {
    total: finiteTimestampPoints(h.total).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    latency: finiteTimestampPoints(h.latency).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    stability: finiteTimestampPoints(h.stability).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    success: finiteTimestampPoints(h.success).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
    delay_ms: finiteTimestampPoints(h.delay_ms).map((p: any) => [
      Number(p[0]),
      Number(p[1]),
    ]),
  }
  const timestamps: number[] = []
  for (const key of [...scoreKeys, 'delay_ms']) {
    for (const point of seriesArrays[key as keyof typeof seriesArrays]) {
      timestamps.push(point[0])
    }
  }
  if (!timestamps.length) {
    return { hasData: false, maxDelay: 100, ticks: [], timeline: [] }
  }
  const minTs = Math.min(...timestamps)
  let maxTs = Math.max(...timestamps)
  if (maxTs <= minTs) maxTs = minTs + 1
  const delayValues = seriesArrays.delay_ms
    .map((point: number[]) => point[1])
    .filter((value: number) => value > 0)
    .sort((a: number, b: number) => a - b)
  const p90 = delayValues.length
    ? delayValues[Math.floor((delayValues.length - 1) * 0.9)]
    : 0
  const maxDelay = Math.max(100, Math.ceil(p90 / 100) * 100)
  const plotW = BIG_W - BIG_PAD_X * 2
  const plotH = BIG_H - BIG_PAD_T - BIG_PAD_B

  function pointsOf(series: number[][], maxVal: number) {
    return series.map((point: number[]) => {
      const ts = point[0]
      const value = Math.max(0, Math.min(maxVal, point[1]))
      return {
        x: BIG_PAD_X + ((ts - minTs) / (maxTs - minTs)) * plotW,
        y: BIG_PAD_T + (1 - value / maxVal) * plotH,
        value,
        ts,
      }
    })
  }

  function pathOf(series: number[][], maxVal: number) {
    return pointsOf(series, maxVal)
      .map(
        (pt: any, index: number) =>
          `${index === 0 ? 'M' : 'L'}${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`,
      )
      .join(' ')
  }

  function nearestValue(series: number[][], ts: number) {
    let best: number | null = null
    let bestDiff = Number.POSITIVE_INFINITY
    for (const point of series) {
      const diff = Math.abs(point[0] - ts)
      if (diff < bestDiff) {
        bestDiff = diff
        best = point[1]
      }
    }
    return bestDiff <= 600000 ? best : null
  }

  const timeline = Array.from(new Set(timestamps))
    .sort((a, b) => a - b)
    .map((ts) => ({
      ts,
      total: nearestValue(seriesArrays.total, ts),
      latency: nearestValue(seriesArrays.latency, ts),
      stability: nearestValue(seriesArrays.stability, ts),
      success: nearestValue(seriesArrays.success, ts),
      delay_ms: nearestValue(seriesArrays.delay_ms, ts),
    }))

  const tickCount = 5
  const ticks = Array.from({ length: tickCount }, (_, index) => {
    const ts = minTs + ((maxTs - minTs) * index) / (tickCount - 1)
    return {
      ts,
      x: BIG_PAD_X + (plotW * index) / (tickCount - 1),
    }
  })

  return {
    hasData: true,
    minTs,
    maxTs,
    maxDelay,
    timeline,
    ticks,
    pathTotal: pathOf(seriesArrays.total, 100),
    pathLatency: pathOf(seriesArrays.latency, 100),
    pathStability: pathOf(seriesArrays.stability, 100),
    pathSuccess: pathOf(seriesArrays.success, 100),
    pathDelay: pathOf(seriesArrays.delay_ms, maxDelay),
    totalDots: pointsOf(seriesArrays.total, 100),
    delayDots: pointsOf(seriesArrays.delay_ms, maxDelay),
  }
}

const detailTarget = ref<{
  provider: ProviderBlock
  group: IpGroup
  node: EgressNode
} | null>(null)
const detailEntry = ref<any>(null)
const detailChartX = ref<number | null>(null)
const detailClient = ref({ x: 0, y: 0 })
const popoverRef = ref<HTMLElement | null>(null)

const tipTarget = ref<{
  provider: ProviderBlock
  group: IpGroup
  node: EgressNode
} | null>(null)
const tipEntry = ref<any>(null)
const tipChartX = ref<number | null>(null)
const tipClient = ref({ x: 0, y: 0 })
let tipCloseTimer: ReturnType<typeof setTimeout> | null = null

const detailHistory = computed(() =>
  detailTarget.value
    ? nodeHistory(
        detailTarget.value.provider,
        detailTarget.value.group,
        detailTarget.value.node,
      )
    : null,
)
const detailStats = computed(() => detailHistory.value?.stats || null)
const detailBigChart = computed(() =>
  detailHistory.value ? buildBigChart(detailHistory.value) : null,
)
const detailBigX = computed(() => {
  const chart = detailBigChart.value
  const entry = detailEntry.value
  if (!chart?.hasData || !entry) return null
  const plotW = BIG_W - BIG_PAD_X * 2
  return (
    BIG_PAD_X +
    ((entry.ts - chart.minTs) / Math.max(1, chart.maxTs - chart.minTs)) * plotW
  )
})
const detailBigDots = computed(() => {
  const chart = detailBigChart.value
  const entry = detailEntry.value
  if (!chart?.hasData || !entry || detailBigX.value == null) return []
  const plotH = BIG_H - BIG_PAD_T - BIG_PAD_B
  const yFor = (value: number, maxVal: number) =>
    BIG_PAD_T + (1 - Math.max(0, Math.min(maxVal, value)) / maxVal) * plotH
  const dots: { key: string; x: number; y: number; color: string }[] = []
  if (entry.total != null) {
    dots.push({
      key: 'total',
      x: detailBigX.value,
      y: yFor(Number(entry.total), 100),
      color: '#facc15',
    })
  }
  if (entry.delay_ms != null) {
    dots.push({
      key: 'delay',
      x: detailBigX.value,
      y: yFor(Number(entry.delay_ms), chart.maxDelay),
      color: '#38bdf8',
    })
  }
  return dots
})
const detailStyle = computed(() => ({
  left: `${detailClient.value.x}px`,
  top: `${detailClient.value.y}px`,
}))
function pointRows(entry: any) {
  if (!entry) return []
  return [
    {
      key: 'total',
      label: '总分',
      color: '#facc15',
      value: entry.total == null ? '--' : fmtScore(entry.total),
    },
    {
      key: 'latency',
      label: '延迟分',
      color: '#a78bfa',
      value: entry.latency == null ? '--' : fmtScore(entry.latency),
    },
    {
      key: 'stability',
      label: '稳定性分',
      color: '#34d399',
      value: entry.stability == null ? '--' : fmtScore(entry.stability),
    },
    {
      key: 'success',
      label: '成功率',
      color: '#fb923c',
      value: entry.success == null ? '--' : fmtScore(entry.success),
    },
    {
      key: 'delay_ms',
      label: '延迟 ms',
      color: '#38bdf8',
      value: entry.delay_ms == null ? '--' : fmtMs(entry.delay_ms),
    },
  ]
}
watch(detailHistory, (hist) => {
  if (!hist || !detailTarget.value || detailEntry.value) return
  const big = buildBigChart(hist)
  const timeline = big?.timeline || []
  if (timeline.length) detailEntry.value = timeline[timeline.length - 1]
})

const detailPointRows = computed(() => pointRows(detailEntry.value))
const tipPointRows = computed(() => pointRows(tipEntry.value))
const tipStyle = computed(() => ({
  left: `${tipClient.value.x}px`,
  top: `${tipClient.value.y}px`,
}))

function cardChartX(provider: ProviderBlock, group: IpGroup, node: EgressNode) {
  const key = chartKey(provider, group, node)
  if (
    tipTarget.value &&
    chartKey(
      tipTarget.value.provider,
      tipTarget.value.group,
      tipTarget.value.node,
    ) === key &&
    tipChartX.value != null
  )
    return tipChartX.value
  if (
    detailTarget.value &&
    chartKey(
      detailTarget.value.provider,
      detailTarget.value.group,
      detailTarget.value.node,
    ) === key &&
    detailChartX.value != null
  )
    return detailChartX.value
  return null
}

function cancelTipClose() {
  if (tipCloseTimer) {
    clearTimeout(tipCloseTimer)
    tipCloseTimer = null
  }
}
function closeTip() {
  cancelTipClose()
  tipTarget.value = null
  tipEntry.value = null
  tipChartX.value = null
}
function scheduleTipClose() {
  cancelTipClose()
  tipCloseTimer = setTimeout(closeTip, 260)
}

function positionTip(clientX: number, clientY: number) {
  if (typeof window === 'undefined') return
  if (window.innerWidth < 768) {
    tipClient.value = { x: 0, y: 0 }
    return
  }
  const width = 268
  const height = 200
  let left = clientX + 14
  if (left + width > window.innerWidth - 8) left = clientX - width - 14
  left = Math.max(8, Math.min(left, window.innerWidth - width - 8))
  let top = clientY - 30
  if (top + height > window.innerHeight - 8)
    top = window.innerHeight - height - 8
  top = Math.max(8, top)
  tipClient.value = { x: left, y: top }
}

function entryNearTimestamp(timeline: any[], ts: number) {
  if (!timeline?.length) return null
  let entry = timeline[0]
  let bestDiff = Number.POSITIVE_INFINITY
  for (const item of timeline) {
    const diff = Math.abs(item.ts - ts)
    if (diff < bestDiff) {
      bestDiff = diff
      entry = item
    }
  }
  return entry
}

function updateChartTip(
  provider: ProviderBlock,
  group: IpGroup,
  node: EgressNode,
  event: MouseEvent | PointerEvent,
) {
  const chart = nodeChart(provider, group, node)
  if (!chart?.hasData || !chart.timeline?.length) return
  const target = event.currentTarget as HTMLElement | null
  if (!target) return
  const rect = target.getBoundingClientRect()
  if (!rect.width) return
  const xView = ((event.clientX - rect.left) / rect.width) * CHART_W
  const plotW = CHART_W - CHART_PAD_L - CHART_PAD_R
  const ratio = Math.max(
    0,
    Math.min(1, (xView - CHART_PAD_L) / Math.max(1, plotW)),
  )
  const ts = chart.minTs + ratio * (chart.maxTs - chart.minTs)
  const entry = entryNearTimestamp(chart.timeline, ts)
  if (!entry) return
  cancelTipClose()
  tipTarget.value = { provider, group, node }
  tipEntry.value = entry
  tipChartX.value =
    CHART_PAD_L +
    ((entry.ts - chart.minTs) / Math.max(1, chart.maxTs - chart.minTs)) * plotW
  positionTip(event.clientX, event.clientY)
}

function onChartPointerMove(
  provider: ProviderBlock,
  group: IpGroup,
  node: EgressNode,
  event: PointerEvent,
) {
  if (event.pointerType === 'touch') return
  updateChartTip(provider, group, node, event)
}

function onChartClick(
  provider: ProviderBlock,
  group: IpGroup,
  node: EgressNode,
  event: MouseEvent,
) {
  updateChartTip(provider, group, node, event)
  if (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(hover: none)').matches
  ) {
    cancelTipClose()
    tipCloseTimer = setTimeout(closeTip, 4000)
  }
}

function openDetail(
  provider: ProviderBlock,
  group: IpGroup,
  node: EgressNode,
  event?: MouseEvent,
) {
  cancelTipClose()
  closeTip()
  detailTarget.value = { provider, group, node }
  const hist = nodeHistory(provider, group, node)
  const big = hist ? buildBigChart(hist) : null
  const timeline = big?.timeline || []
  detailEntry.value = timeline.length ? timeline[timeline.length - 1] : null
  const small = nodeChart(provider, group, node)
  if (small?.hasData && detailEntry.value) {
    const plotW = CHART_W - CHART_PAD_L - CHART_PAD_R
    detailChartX.value =
      CHART_PAD_L +
      ((detailEntry.value.ts - small.minTs) /
        Math.max(1, small.maxTs - small.minTs)) *
        plotW
  } else {
    detailChartX.value = null
  }
  if (event) positionDetail(event.clientX, event.clientY)
  else detailClient.value = { x: 0, y: 0 }
}

function closeDetail() {
  detailTarget.value = null
  detailEntry.value = null
  detailChartX.value = null
}

function positionDetail(clientX: number, clientY: number) {
  if (typeof window === 'undefined' || window.innerWidth < 768) {
    detailClient.value = { x: 0, y: 0 }
    return
  }
  const width = Math.min(620, window.innerWidth - 16)
  const height = Math.min(640, window.innerHeight - 16)
  let left = clientX + 18
  if (left + width > window.innerWidth - 8) left = clientX - width - 18
  left = Math.max(8, Math.min(left, window.innerWidth - width - 8))
  let top = clientY - 90
  if (top + height > window.innerHeight - 8)
    top = window.innerHeight - height - 8
  top = Math.max(8, top)
  detailClient.value = { x: left, y: top }
}

function updateBigHover(event: MouseEvent | PointerEvent) {
  if (!detailTarget.value) return
  const chart = detailBigChart.value
  if (!chart?.hasData || !chart.timeline?.length) return
  const target = event.currentTarget as HTMLElement | null
  if (!target) return
  const rect = target.getBoundingClientRect()
  if (!rect.width) return
  const xView = ((event.clientX - rect.left) / rect.width) * BIG_W
  const plotW = BIG_W - BIG_PAD_X * 2
  const ratio = Math.max(
    0,
    Math.min(1, (xView - BIG_PAD_X) / Math.max(1, plotW)),
  )
  const ts = chart.minTs + ratio * (chart.maxTs - chart.minTs)
  const entry = entryNearTimestamp(chart.timeline, ts)
  if (!entry) return
  detailEntry.value = entry
  const { provider, group, node } = detailTarget.value
  const small = nodeChart(provider, group, node)
  if (small?.hasData) {
    const smallPlotW = CHART_W - CHART_PAD_L - CHART_PAD_R
    detailChartX.value =
      CHART_PAD_L +
      ((entry.ts - small.minTs) / Math.max(1, small.maxTs - small.minTs)) *
        smallPlotW
  }
}

function onBigPointerMove(event: PointerEvent) {
  if (event.pointerType === 'touch') return
  updateBigHover(event)
}

function onBigClick(event: MouseEvent) {
  updateBigHover(event)
}

function onGlobalKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') closeDetail()
}

function onGlobalScroll(event: Event) {
  const target = event.target
  if (
    popoverRef.value &&
    target instanceof Node &&
    popoverRef.value.contains(target)
  ) {
    return
  }
  closeTip()
  closeDetail()
}

function fmtPointTime(ts: number) {
  if (!ts) return '--'
  const date = new Date(ts)
  const week = '日一二三四五六'[date.getDay()]
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  return `${date.getMonth() + 1}月${date.getDate()}日 周${week} ${hh}:${mm}`
}

function fmtTickTime(ts: number) {
  if (!ts) return '--'
  const date = new Date(ts)
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

async function runSiteCheck() {
  if (siteBusy.value) return
  siteBusy.value = true
  try {
    const res = await api('/api/egress/site-check', { method: 'POST' })
    if (res?.started) toast.success('站点体检已开始，稍后刷新查看结果')
    else toast.info('已有体检在运行')
    setTimeout(load, 5000, true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    siteBusy.value = false
  }
}

function siteTitle(group: IpGroup) {
  const results = group.site_results || {}
  const parts: string[] = []
  for (const [site, value] of Object.entries(results)) {
    const item = value as any
    const ok = item?.ok ? '✓' : '✗'
    const rate = Math.round(Number(item?.ok_rate ?? 0) * 100)
    parts.push(`${site} ${ok}${rate}%`)
  }
  return parts.join(' | ')
}

async function load(silent = false) {
  if (refreshing) return
  refreshing = true
  if (!silent) loading.value = true
  try {
    const res: Overview = await api('/api/egress/groups')
    data.value = res
    error.value = ''
    for (const provider of res.providers || []) {
      const prev = lastCurrent.value[provider.group]
      if (prev !== provider.current_ip) {
        lastCurrent.value[provider.group] = provider.current_ip
        const key = `${provider.group}|${provider.current_ip}`
        if (key in collapsed.value) {
          const next = { ...collapsed.value }
          delete next[key]
          collapsed.value = next
        }
      }
    }
    for (const provider of res.providers || []) {
      for (const group of provider.groups || []) {
        if (isExpanded(provider, group)) loadHistory(provider, group)
      }
    }
  } catch (e: any) {
    error.value = String(e?.message || e)
    if (!silent) toast.error(error.value)
  } finally {
    loading.value = false
    refreshing = false
  }
}

async function switchNode(provider: ProviderBlock, node: EgressNode) {
  if (switching.value) return
  const freezeNote =
    data.value?.freeze_hours && data.value.freeze_hours > 0
      ? `\n手动切换后该策略组会按设置冻结 ${data.value.freeze_hours} 小时。`
      : ''
  if (
    !confirm(
      `确认把「${provider.group}」切换到节点：\n${node.name}\n出口 IP：${node.ip}${freezeNote}`,
    )
  )
    return
  switching.value = node.name
  try {
    const res = await api('/api/egress/switch', {
      method: 'POST',
      body: JSON.stringify({ group: provider.group, node: node.name }),
    })
    if (res?.status === 'same') toast.info('当前已经是这个节点')
    else toast.success(`已切换到 ${node.domain}（${node.ip}）`)
    await load(true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    switching.value = ''
  }
}

async function switchIp(provider: ProviderBlock, group: IpGroup) {
  if (switching.value) return
  const freezeNote =
    data.value?.freeze_hours && data.value.freeze_hours > 0
      ? `\n手动切换后该策略组会按设置冻结 ${data.value.freeze_hours} 小时。`
      : ''
  if (
    !confirm(
      `确认把「${provider.group}」切换到出口 IP ${group.ip} 的最佳节点？\n最佳节点：${
        group.best_node || '--'
      }（评分 ${fmtScore(group.best_score)}）${freezeNote}`,
    )
  )
    return
  switching.value = provider.group + group.ip
  try {
    const res = await api('/api/egress/switch', {
      method: 'POST',
      body: JSON.stringify({ group: provider.group, ip: group.ip }),
    })
    if (res?.status === 'same') toast.info('当前已经是该 IP 的最佳节点')
    else toast.success(`已切换到 ${group.ip} 的最佳节点`)
    await load(true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    switching.value = ''
  }
}

function fmtScore(value?: number | null) {
  return value == null ? '--' : Math.round(Number(value)).toString()
}

function fmtMs(value?: number | null) {
  if (value == null) return '--'
  return `${Math.round(Number(value))} ms`
}

function fmtPct(value?: number | null) {
  return value == null ? '--' : `${Number(value).toFixed(1)}%`
}

function fmtAge(sec?: number | null) {
  if (sec == null) return '--'
  if (sec < 60) return `${Math.max(0, Math.round(sec))} 秒前`
  if (sec < 3600) return `${Math.round(sec / 60)} 分钟前`
  return `${(sec / 3600).toFixed(1)} 小时前`
}

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

function scoreColor(value?: number | null) {
  if (value == null) return 'text-base-content/40'
  if (value >= 80) return 'text-success'
  if (value >= 65) return 'text-warning'
  return 'text-error'
}

function colorBg(color?: string | null) {
  if (color === 'green') return 'bg-success'
  if (color === 'yellow') return 'bg-warning'
  if (color === 'red') return 'bg-error'
  return 'bg-base-content/20'
}

const COUNTRY_ZH: Record<string, string> = {
  US: '美国',
  JP: '日本',
  SG: '新加坡',
  HK: '中国香港',
  TW: '中国台湾',
  MO: '中国澳门',
  CN: '中国',
  GB: '英国',
  UK: '英国',
  DE: '德国',
  FR: '法国',
  CA: '加拿大',
  AU: '澳大利亚',
  NZ: '新西兰',
  KR: '韩国',
  NL: '荷兰',
  RU: '俄罗斯',
  IN: '印度',
  BR: '巴西',
  IT: '意大利',
  ES: '西班牙',
  SE: '瑞典',
  CH: '瑞士',
  FI: '芬兰',
  NO: '挪威',
  DK: '丹麦',
  PL: '波兰',
  TR: '土耳其',
  AE: '阿联酋',
  SA: '沙特',
  MY: '马来西亚',
  TH: '泰国',
  VN: '越南',
  PH: '菲律宾',
  ID: '印度尼西亚',
  MX: '墨西哥',
  AR: '阿根廷',
  ZA: '南非',
  IE: '爱尔兰',
  AT: '奥地利',
  BE: '比利时',
  CZ: '捷克',
  PT: '葡萄牙',
  RO: '罗马尼亚',
  UA: '乌克兰',
  IL: '以色列',
  EG: '埃及',
  NG: '尼日利亚',
}
const CITY_ZH: Record<string, string> = {
  Miami: '迈阿密',
  Chicago: '芝加哥',
  Buffalo: '布法罗',
  'Los Angeles': '洛杉矶',
  'San Jose': '圣何塞',
  Phoenix: '菲尼克斯',
  Atlanta: '亚特兰大',
  Secaucus: '锡考克斯',
  Piscataway: '皮斯卡特维',
  'Council Bluffs': '康瑟尔布拉夫斯',
  'Santa Clara': '圣克拉拉',
  'New York': '纽约',
  Dallas: '达拉斯',
  Washington: '华盛顿',
  Seattle: '西雅图',
  'San Francisco': '旧金山',
  Houston: '休斯敦',
  Boston: '波士顿',
  Denver: '丹佛',
  Portland: '波特兰',
  'Las Vegas': '拉斯维加斯',
  Tokyo: '东京',
  Osaka: '大阪',
  Singapore: '新加坡',
  London: '伦敦',
  Frankfurt: '法兰克福',
  Amsterdam: '阿姆斯特丹',
  Paris: '巴黎',
  Sydney: '悉尼',
  Toronto: '多伦多',
  Vancouver: '温哥华',
  'Hong Kong': '香港',
}

function geoText(geo: any) {
  if (!geo || typeof geo !== 'object') return ''
  const parts: string[] = []
  const cc = String(geo.country || '').toUpperCase()
  if (cc) {
    const zh = COUNTRY_ZH[cc]
    parts.push(zh ? `${zh}(${cc})` : cc)
  }
  const city = geo.city || geo.region
  if (city) {
    const name = String(city)
    const zh = CITY_ZH[name]
    parts.push(zh ? `${zh}(${name})` : name)
  }
  if (geo.asn) parts.push(`AS${geo.asn}`)
  if (geo.org) parts.push(String(geo.org))
  return parts.join(' · ')
}

function onDemandGroup(provider: ProviderBlock, ip: string) {
  if (!provider?.rep_topk_enabled) return false
  if (provider.current_ip === ip) return false
  return !(provider.rep_topk_ips || []).includes(ip)
}

function nodeStatus(node: EgressNode) {
  if (node.is_current)
    return { text: '当前', cls: 'bg-primary/15 text-primary' }
  const noSamples =
    node.has_samples === false ||
    (node.age_sec == null &&
      !node.recent_total &&
      !(node.colors || []).length &&
      node.median_ms == null)
  if (noSamples)
    return { text: '未测', cls: 'bg-base-content/10 text-base-content/50' }
  if (node.eligible && node.qualified)
    return { text: '合格', cls: 'bg-success/15 text-success' }
  if (node.stale)
    return { text: '过期', cls: 'bg-base-content/10 text-base-content/50' }
  if (node.score == null)
    return {
      text: '样本不足',
      cls: 'bg-base-content/10 text-base-content/50',
    }
  if (!node.recent_pass)
    return { text: '未达标', cls: 'bg-warning/15 text-warning' }
  if (!node.qualified)
    return { text: '分数不足', cls: 'bg-warning/15 text-warning' }
  return { text: '可用', cls: 'bg-info/15 text-info' }
}

function delayTextClass(node: EgressNode) {
  if (node.latest_color === 'green') return 'text-success'
  if (node.latest_color === 'yellow') return 'text-warning'
  if (node.latest_color === 'red') return 'text-error'
  return 'text-base-content/50'
}

function cfTone(account?: CfAccount | null) {
  const pct = Number(account?.used_pct || 0)
  if (account?.status === 'auth_failed' || account?.stale) return 'error'
  if (pct >= 80) return 'error'
  if (pct >= 60) return 'warning'
  return 'success'
}

function cfStatusText(account?: CfAccount | null) {
  if (!account) return '未关联 CF 账户'
  const map: Record<string, string> = {
    ok: '正常',
    stale: '数据陈旧',
    retry: '重试中',
    pending: '等待首次拉取',
    unconfigured: '未配置',
    auth_failed: '认证失败',
    disabled: '已禁用',
  }
  return map[account.status || ''] || account.status || '未知'
}

function nodeReasons(node: EgressNode) {
  return (node.reasons || []).join('；')
}

onMounted(() => {
  load()
  timer = setInterval(load, 15000, true)
  window.addEventListener('keydown', onGlobalKeydown)
  window.addEventListener('scroll', onGlobalScroll, true)
  window.addEventListener('resize', closeDetail)
})
onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  if (tipCloseTimer) clearTimeout(tipCloseTimer)
  window.removeEventListener('keydown', onGlobalKeydown)
  window.removeEventListener('scroll', onGlobalScroll, true)
  window.removeEventListener('resize', closeDetail)
})
</script>

<template>
  <div class="space-y-4">
    <div
      class="flex flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-3"
    >
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-2 text-sm font-semibold">
          <IconCloud class="h-4 w-4 shrink-0 text-primary" />
          <span>CF 同出口 IP 分组</span>
          <span
            v-if="data"
            class="rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap"
            :class="
              data.enabled
                ? 'bg-success/15 text-success'
                : 'bg-base-content/10 text-base-content/50'
            "
          >
            {{ data.enabled ? '同 IP 优先已开启' : '同 IP 优先未开启' }}
          </span>
        </div>
        <div class="mt-1 text-xs leading-relaxed text-base-content/60">
          按 proxy IP 汇总节点；当前 IP
          默认展开，其余折叠。手动切换会按设置冻结对应策略组
          <span v-if="data?.freeze_hours"
            >（当前 {{ data.freeze_hours }} 小时）</span
          >。
        </div>
      </div>
      <div class="flex items-center gap-2 self-start sm:self-auto">
        <span v-if="data" class="text-[11px] text-base-content/50">
          更新 {{ fmtTime(data.ts) }}
        </span>
        <button
          class="btn gap-1 btn-ghost btn-sm"
          :disabled="siteBusy"
          @click="runSiteCheck"
        >
          站点体检
        </button>
        <button
          class="btn gap-1 btn-ghost btn-sm"
          :disabled="loading"
          @click="load()"
        >
          <IconRefresh class="h-4 w-4" :class="{ 'animate-spin': loading }" />
          刷新
        </button>
      </div>
    </div>

    <div
      v-if="error"
      class="rounded-xl border border-error/40 bg-error/5 px-4 py-3 text-sm text-error"
    >
      {{ error }}
    </div>

    <div v-if="loading && !data" class="grid gap-3 sm:grid-cols-2">
      <div
        v-for="i in 2"
        :key="i"
        class="h-48 animate-pulse rounded-2xl border border-base-content/10 bg-base-200"
      />
    </div>

    <div
      v-else-if="data && !providers.length"
      class="rounded-2xl border border-dashed border-base-content/15 bg-base-200 px-4 py-10 text-center text-sm text-base-content/50"
    >
      还没有配置出口 IP 单元策略组，请到「设置 → 出口 IP 单元」里配置。
    </div>

    <section
      v-for="provider in providers"
      :key="provider.group"
      class="space-y-3 rounded-2xl border border-base-content/10 bg-base-200 p-3 sm:p-4"
    >
      <div
        class="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between"
      >
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-base font-semibold">{{ provider.provider }}</span>
            <span
              class="rounded-lg bg-base-100/70 px-2 py-0.5 text-xs text-base-content/70"
            >
              {{ provider.group }}
            </span>
            <span
              class="rounded-full bg-primary/15 px-2 py-0.5 text-[11px] font-medium whitespace-nowrap text-primary"
            >
              当前 IP · {{ provider.current_ip || '--' }}
            </span>
          </div>
          <div class="mt-2 text-xs leading-relaxed text-base-content/65">
            当前节点：
            <span class="font-medium text-base-content/90">
              {{ provider.current_node || '--' }}
            </span>
          </div>
          <div
            class="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-base-content/55"
          >
            <span>节点 {{ provider.node_count }}</span>
            <span>IP 分组 {{ provider.ip_group_count }}</span>
            <span>合格 {{ provider.qualified_count }}</span>
            <span>可用 {{ provider.eligible_count }}</span>
            <span v-if="provider.untested_count"
              >未测 {{ provider.untested_count }}</span
            >
            <span>
              代表轮询每
              {{ Math.round((provider.rep_probe_interval_sec || 420) / 60) }}
              分钟
            </span>
            <span v-if="provider.current_ip_sibling_probe">
              当前 IP 兄弟节点随轮询补测
            </span>
            <span v-if="data">
              同 IP 优先最低分 {{ data.same_ip_min_score }}
            </span>
            <span v-if="provider.site_check_ts">
              站点体检 {{ fmtTime(provider.site_check_ts) }} · 合格 IP 组
              {{ provider.site_ok_count ?? 0 }}
            </span>
            <span v-if="provider.rep_topk_enabled">
              Top-K 备选 {{ provider.rep_topk_count ?? 5 }} 个（当前选了
              {{ (provider.rep_topk_ips || []).length }} 个<template
                v-if="(provider.rep_topk_pending || []).length"
              >
                ，补齐待测
                {{ (provider.rep_topk_pending || []).length }} </template
              >）
            </span>
          </div>
          <div
            v-if="
              provider.rep_topk_enabled && (provider.rep_topk_ips || []).length
            "
            class="mt-1 text-[11px] break-all text-base-content/50"
          >
            备选 IP：{{ provider.rep_topk_ips?.join('、') }}
            <span
              v-if="(provider.rep_topk_pending || []).length"
              class="text-warning"
            >
              · 补齐待测：{{ provider.rep_topk_pending?.join('、') }}
            </span>
            <span v-if="provider.rep_full_last_ts">
              · 上次全量 {{ fmtTime(provider.rep_full_last_ts) }}
              <template v-if="provider.rep_full_last_reason">
                （{{ provider.rep_full_last_reason }}）
              </template>
            </span>
          </div>
          <div
            v-if="provider.rep_probe_mode === 'dynamic'"
            class="mt-2 rounded-lg border border-info/40 bg-info/10 px-2.5 py-1.5 text-[11px] leading-relaxed text-info"
          >
            r2.dev 代表组为空或不完整，已自动改为按每个 IP 动态选 1
            个代表节点分批探测。
          </div>
          <div
            v-if="provider.rep_probe_paused"
            class="mt-2 rounded-lg border border-warning/40 bg-warning/10 px-2.5 py-1.5 text-[11px] leading-relaxed text-warning"
          >
            代表轮询已暂停：CF 已用
            {{ Number(provider.cf?.used_pct ?? 0).toFixed(1) }}% ≥ 暂停阈值
            {{ provider.cf_pause_pct ?? 80 }}%；其他 IP
            分组暂时没有新样本，当前节点热探测仍会继续。
          </div>
        </div>

        <div
          class="w-full rounded-xl border border-base-content/10 bg-base-100/55 p-3 lg:w-[360px]"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2 text-xs font-medium">
              <span
                class="h-2 w-2 rounded-full"
                :class="{
                  'bg-success': cfTone(provider.cf) === 'success',
                  'bg-warning': cfTone(provider.cf) === 'warning',
                  'bg-error': cfTone(provider.cf) === 'error',
                }"
              />
              CF 每日请求额度
              <span class="text-base-content/50">
                {{ provider.cf?.name || '' }}
              </span>
            </div>
            <span
              class="text-[11px]"
              :class="{
                'text-success': cfTone(provider.cf) === 'success',
                'text-warning': cfTone(provider.cf) === 'warning',
                'text-error': cfTone(provider.cf) === 'error',
              }"
            >
              {{ cfStatusText(provider.cf) }}
            </span>
          </div>

          <template v-if="provider.cf">
            <div class="mt-2 flex items-end justify-between gap-2">
              <div class="font-mono text-lg leading-none font-semibold">
                {{ Number(provider.cf.used_pct || 0).toFixed(1) }}%
              </div>
              <div class="text-[11px] text-base-content/55">
                {{ provider.cf.requests ?? 0 }} /
                {{ provider.cf.daily_limit ?? 100000 }} 次 · 剩余
                {{ Number(provider.cf.remaining_pct ?? 0).toFixed(1) }}%
              </div>
            </div>
            <div
              class="mt-2 h-2 w-full overflow-hidden rounded-full bg-base-300"
            >
              <div
                class="h-2 rounded-full transition-all"
                :class="{
                  'bg-success': cfTone(provider.cf) === 'success',
                  'bg-warning': cfTone(provider.cf) === 'warning',
                  'bg-error': cfTone(provider.cf) === 'error',
                }"
                :style="{
                  width: `${Math.min(100, Math.max(0, Number(provider.cf.used_pct || 0)))}%`,
                }"
              />
            </div>
            <div
              class="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-base-content/50"
            >
              <span>错误 {{ provider.cf.errors ?? 0 }}</span>
              <span>数据年龄 {{ fmtAge(provider.cf.age_sec) }}</span>
              <span v-if="provider.cf.reset_at">
                额度重置 {{ fmtTime(provider.cf.reset_at) }}
              </span>
            </div>
          </template>
          <div v-else class="mt-2 text-[11px] text-base-content/50">
            资源页的 CF 账户里没有绑定这个提供商，或尚未配置账户。
          </div>
        </div>
      </div>

      <div class="space-y-2">
        <div
          v-for="group in provider.groups"
          :key="group.ip"
          class="overflow-hidden rounded-xl border bg-base-100/45"
          :class="
            group.is_current
              ? 'border-primary/40 shadow-sm'
              : 'border-base-content/10'
          "
        >
          <div
            role="button"
            tabindex="0"
            class="flex w-full cursor-pointer flex-col gap-2 px-3 py-2.5 text-left transition-colors hover:bg-base-100/70 sm:flex-row sm:items-center sm:justify-between"
            @click="toggleGroup(provider, group)"
            @keydown.enter.prevent="toggleGroup(provider, group)"
            @keydown.space.prevent="toggleGroup(provider, group)"
          >
            <div
              class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1"
            >
              <component
                :is="
                  isExpanded(provider, group)
                    ? IconChevronDown
                    : IconChevronRight
                "
                class="h-4 w-4 shrink-0 text-base-content/50"
              />
              <span class="font-mono text-sm font-semibold">{{
                group.ip
              }}</span>
              <span
                v-if="group.geo && geoText(group.geo)"
                class="max-w-[18rem] truncate text-[11px] text-base-content/50"
                :title="geoText(group.geo)"
              >
                {{ geoText(group.geo) }}
              </span>
              <span
                v-if="group.is_current"
                class="rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-medium whitespace-nowrap text-primary"
              >
                当前出口
              </span>
              <span
                v-if="group.site_ok === true"
                class="rounded-full bg-success/15 px-2 py-0.5 text-[10px] font-medium whitespace-nowrap text-success"
                :title="siteTitle(group)"
              >
                站点 ✓{{ group.site_pass_count ?? '?' }}/{{
                  group.site_total ?? '?'
                }}
              </span>
              <span
                v-else-if="group.site_ok === false"
                class="rounded-full bg-error/15 px-2 py-0.5 text-[10px] font-medium whitespace-nowrap text-error"
                :title="siteTitle(group)"
              >
                站点 ✗{{ group.site_pass_count ?? '?' }}/{{
                  group.site_total ?? '?'
                }}
              </span>
              <span
                v-if="onDemandGroup(provider, group.ip)"
                class="rounded-full bg-base-content/10 px-2 py-0.5 text-[10px] font-medium whitespace-nowrap text-base-content/55"
                title="Top-K 模式只常规轮询最优 K 个备选 IP 组；这一组按需补测（失效或周期全量时才测）"
              >
                按需补测
              </span>
              <span
                v-if="(provider.rep_topk_pending || []).includes(group.ip)"
                class="rounded-full bg-warning/15 px-2 py-0.5 text-[10px] font-medium whitespace-nowrap text-warning"
                title="候选不足 K，按站点合格 + 旧分数高优先补入 Top-K 待测；下一轮代表轮询会测它"
              >
                补齐待测
              </span>
              <span class="text-[11px] whitespace-nowrap text-base-content/55">
                {{ group.node_count }} 节点 · 合格 {{ group.qualified_count }} ·
                可用 {{ group.eligible_count }}
                <template v-if="group.untested_count">
                  · 未测 {{ group.untested_count }}
                </template>
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-2 pl-6 sm:pl-0">
              <span class="text-[11px] text-base-content/55">最高分</span>
              <span
                class="font-mono text-sm font-semibold"
                :class="scoreColor(group.best_score)"
              >
                {{ fmtScore(group.best_score) }}
              </span>
              <span
                class="max-w-[180px] truncate text-[11px] text-base-content/45"
                :title="group.best_node || ''"
              >
                {{ group.best_node || '' }}
              </span>
              <button
                class="btn gap-1 whitespace-nowrap btn-primary btn-xs"
                :disabled="!group.best_node || !!switching"
                @click.stop="switchIp(provider, group)"
              >
                <IconBolt class="h-3.5 w-3.5" />
                {{
                  switching === provider.group + group.ip
                    ? '切换中…'
                    : group.best_node
                      ? '切到此 IP 最佳'
                      : provider.rep_probe_paused
                        ? '额度暂停 · 未测'
                        : '暂无可用评分'
                }}
              </button>
            </div>
          </div>

          <div
            v-if="isExpanded(provider, group)"
            class="border-t border-base-content/10 p-2 sm:p-3"
          >
            <div class="flex flex-col gap-2">
              <div
                v-for="node in group.nodes"
                :key="node.name"
                class="rounded-2xl border p-3 sm:p-4"
                :class="
                  node.is_current
                    ? 'border-primary/50 bg-base-200'
                    : 'border-base-content/10 bg-base-200/80'
                "
              >
                <div class="flex flex-wrap items-start justify-between gap-2">
                  <div class="min-w-0">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <h3
                        class="m-0 truncate text-sm font-semibold"
                        :title="node.name"
                      >
                        {{ node.domain }}
                      </h3>
                      <span
                        v-if="node.is_current"
                        class="inline-flex items-center gap-1 rounded-full bg-primary px-2 py-0.5 text-[10px] font-semibold whitespace-nowrap text-primary-content shadow-sm"
                      >
                        <IconStar class="h-3 w-3" />
                        当前使用
                      </span>
                      <span
                        v-else
                        class="badge badge-xs"
                        :class="nodeStatus(node).cls"
                      >
                        {{ nodeStatus(node).text }}
                      </span>
                      <span class="badge badge-ghost badge-xs">
                        {{ node.provider || provider.provider }}
                      </span>
                      <span
                        v-if="node.load_penalty && node.load_penalty > 0"
                        class="badge badge-xs badge-warning"
                        :title="`连接数 ${node.load_connections ?? 0}，负载扣分 ${node.load_penalty}`"
                      >
                        负载 -{{ node.load_penalty }}
                      </span>
                    </div>
                    <div
                      class="mt-0.5 truncate font-mono text-[10px] text-base-content/50"
                      :title="node.name"
                    >
                      {{ node.name }}
                    </div>
                  </div>
                  <div class="flex shrink-0 items-center gap-1.5">
                    <button
                      class="btn btn-ghost whitespace-nowrap btn-xs"
                      @click.stop="openDetail(provider, group, node, $event)"
                    >
                      详细
                    </button>
                    <button
                      class="btn whitespace-nowrap btn-xs"
                      :class="node.is_current ? 'btn-ghost' : 'btn-primary'"
                      :disabled="node.is_current || !!switching"
                      @click.stop="switchNode(provider, node)"
                    >
                      {{
                        node.is_current
                          ? '当前'
                          : switching === node.name
                            ? '切换中…'
                            : '切换'
                      }}
                    </button>
                  </div>
                </div>

                <div class="mt-3 grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
                  <div class="rounded-xl bg-base-100/50 p-2">
                    <div class="flex items-center justify-between gap-2">
                      <span class="text-base-content/70">当前评分</span>
                      <span
                        class="inline-block h-1.5 w-1.5 rounded-full"
                        :class="colorBg(node.latest_color)"
                      />
                    </div>
                    <div class="mt-0.5 flex items-baseline gap-1">
                      <b
                        class="font-mono text-base"
                        :class="scoreColor(node.score)"
                      >
                        {{ fmtScore(node.score) }}
                      </b>
                      <span class="text-[10px] text-base-content/50">
                        {{
                          node.eligible
                            ? '合格'
                            : node.score == null
                              ? '无评分'
                              : '未达标'
                        }}
                      </span>
                    </div>
                  </div>
                  <div class="rounded-xl bg-base-100/50 p-2">
                    <div class="text-base-content/70">平均分（6h）</div>
                    <b class="font-mono text-base">
                      {{
                        fmtScore(nodeSummary(provider, group, node)?.avg_score)
                      }}
                    </b>
                  </div>
                  <div class="rounded-xl bg-base-100/50 p-2">
                    <div class="text-base-content/70">平均延迟（6h）</div>
                    <b
                      class="font-mono text-base"
                      :class="delayTextClass(node)"
                    >
                      {{ fmtMs(nodeSummary(provider, group, node)?.avg_ms) }}
                    </b>
                  </div>
                  <div class="rounded-xl bg-base-100/50 p-2">
                    <div class="text-base-content/70">成功率（6h）</div>
                    <b class="font-mono text-base">
                      {{
                        fmtPct(nodeSummary(provider, group, node)?.success_pct)
                      }}
                    </b>
                  </div>
                  <div class="rounded-xl bg-base-100/50 p-2">
                    <div class="text-base-content/70">平均稳定性分（6h）</div>
                    <b class="font-mono text-base">
                      {{
                        fmtScore(
                          nodeSummary(provider, group, node)?.avg_stability,
                        )
                      }}
                    </b>
                  </div>
                  <div class="rounded-xl bg-base-100/50 p-2">
                    <div class="text-base-content/70">样本数（6h）</div>
                    <b class="font-mono text-base">
                      {{
                        nodeSummary(provider, group, node)?.sample_count ?? '--'
                      }}
                    </b>
                  </div>
                </div>

                <div
                  class="mt-2 flex items-center gap-2 text-[10px] text-base-content/60"
                >
                  <span class="shrink-0">绿 / 黄 / 红</span>
                  <div
                    class="flex h-1.5 flex-1 overflow-hidden rounded-full bg-base-300/60"
                  >
                    <span
                      class="bg-success"
                      :style="{
                        width: `${
                          nodeSummary(provider, group, node)?.green_pct || 0
                        }%`,
                      }"
                    />
                    <span
                      class="bg-warning"
                      :style="{
                        width: `${
                          nodeSummary(provider, group, node)?.yellow_pct || 0
                        }%`,
                      }"
                    />
                    <span
                      class="bg-error"
                      :style="{
                        width: `${
                          nodeSummary(provider, group, node)?.red_pct || 0
                        }%`,
                      }"
                    />
                  </div>
                  <span class="shrink-0 font-mono">
                    {{ fmtPct(nodeSummary(provider, group, node)?.green_pct) }}
                    /
                    {{ fmtPct(nodeSummary(provider, group, node)?.yellow_pct) }}
                    /
                    {{ fmtPct(nodeSummary(provider, group, node)?.red_pct) }}
                  </span>
                </div>

                <div
                  v-if="!node.eligible && nodeReasons(node)"
                  class="mt-2 line-clamp-2 text-[10px] leading-snug text-warning"
                  :title="nodeReasons(node)"
                >
                  {{ nodeReasons(node) }}
                </div>

                <div
                  class="mt-3 rounded-xl border border-base-content/10 bg-base-100/40 p-2"
                >
                  <div
                    class="mb-0.5 flex items-center justify-between gap-2 text-[10px] text-base-content/60"
                  >
                    <span>近 6 小时评分 / 延迟 ms</span>
                    <span
                      v-if="historyLoading[groupKey(provider, group)]"
                      class="loading loading-xs loading-spinner"
                    />
                  </div>
                  <template v-if="nodeChart(provider, group, node)?.hasData">
                    <div
                      class="relative cursor-crosshair"
                      @pointermove="
                        onChartPointerMove(provider, group, node, $event)
                      "
                      @pointerleave="scheduleTipClose"
                      @click.stop="onChartClick(provider, group, node, $event)"
                    >
                      <svg
                        :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
                        class="h-[86px] w-full"
                        preserveAspectRatio="none"
                        role="img"
                        :aria-label="`${node.domain} 近 6 小时评分与延迟趋势`"
                      >
                        <line
                          :x1="CHART_PAD_L"
                          :x2="CHART_W - CHART_PAD_R"
                          :y1="CHART_PAD_T"
                          :y2="CHART_PAD_T"
                          stroke="currentColor"
                          stroke-opacity="0.12"
                          stroke-width="1"
                          stroke-dasharray="2 3"
                          vector-effect="non-scaling-stroke"
                        />
                        <line
                          :x1="CHART_PAD_L"
                          :x2="CHART_W - CHART_PAD_R"
                          :y1="
                            CHART_PAD_T +
                            (CHART_H - CHART_PAD_T - CHART_PAD_B) / 2
                          "
                          :y2="
                            CHART_PAD_T +
                            (CHART_H - CHART_PAD_T - CHART_PAD_B) / 2
                          "
                          stroke="currentColor"
                          stroke-opacity="0.08"
                          stroke-width="1"
                          vector-effect="non-scaling-stroke"
                        />
                        <line
                          :x1="CHART_PAD_L"
                          :x2="CHART_W - CHART_PAD_R"
                          :y1="CHART_H - CHART_PAD_B"
                          :y2="CHART_H - CHART_PAD_B"
                          stroke="currentColor"
                          stroke-opacity="0.12"
                          stroke-width="1"
                          vector-effect="non-scaling-stroke"
                        />
                        <line
                          v-if="cardChartX(provider, group, node) != null"
                          :x1="cardChartX(provider, group, node)"
                          :x2="cardChartX(provider, group, node)"
                          :y1="CHART_PAD_T"
                          :y2="CHART_H - CHART_PAD_B"
                          stroke="currentColor"
                          stroke-opacity="0.4"
                          stroke-width="1"
                          stroke-dasharray="2 2"
                          vector-effect="non-scaling-stroke"
                        />
                        <path
                          v-if="
                            nodeChart(provider, group, node)?.hasSnapshot &&
                            nodeChart(provider, group, node)?.pathSnapshot
                          "
                          :d="nodeChart(provider, group, node)?.pathSnapshot"
                          fill="none"
                          stroke="#facc15"
                          stroke-width="1"
                          stroke-dasharray="3 3"
                          opacity="0.45"
                          vector-effect="non-scaling-stroke"
                        />
                        <path
                          v-if="nodeChart(provider, group, node)?.pathLatency"
                          :d="nodeChart(provider, group, node)?.pathLatency"
                          fill="none"
                          stroke="#a78bfa"
                          stroke-width="1"
                          stroke-dasharray="2 3"
                          opacity="0.85"
                          vector-effect="non-scaling-stroke"
                        />
                        <path
                          v-if="nodeChart(provider, group, node)?.pathStability"
                          :d="nodeChart(provider, group, node)?.pathStability"
                          fill="none"
                          stroke="#34d399"
                          stroke-width="1"
                          stroke-dasharray="2 3"
                          opacity="0.85"
                          vector-effect="non-scaling-stroke"
                        />
                        <path
                          v-if="nodeChart(provider, group, node)?.pathSuccess"
                          :d="nodeChart(provider, group, node)?.pathSuccess"
                          fill="none"
                          stroke="#fb923c"
                          stroke-width="1"
                          stroke-dasharray="2 3"
                          opacity="0.85"
                          vector-effect="non-scaling-stroke"
                        />
                        <path
                          v-if="nodeChart(provider, group, node)?.pathDelay"
                          :d="nodeChart(provider, group, node)?.pathDelay"
                          fill="none"
                          stroke="#38bdf8"
                          stroke-width="1.5"
                          opacity="0.95"
                          vector-effect="non-scaling-stroke"
                        />
                        <path
                          v-if="nodeChart(provider, group, node)?.pathTotal"
                          :d="nodeChart(provider, group, node)?.pathTotal"
                          fill="none"
                          stroke="#facc15"
                          stroke-width="1.8"
                          vector-effect="non-scaling-stroke"
                        />
                        <circle
                          v-for="(pt, idx) in (
                            nodeChart(provider, group, node)?.totalDots || []
                          ).slice(-24)"
                          :key="`t${idx}`"
                          :cx="pt.x"
                          :cy="pt.y"
                          r="1.5"
                          fill="#facc15"
                        />
                        <circle
                          v-for="(pt, idx) in (
                            nodeChart(provider, group, node)?.delayDots || []
                          ).slice(-24)"
                          :key="`d${idx}`"
                          :cx="pt.x"
                          :cy="pt.y"
                          r="1.2"
                          fill="#38bdf8"
                        />
                      </svg>
                      <span
                        class="pointer-events-none absolute top-0.5 left-1 text-[8px] opacity-40"
                      >
                        100
                      </span>
                      <span
                        class="pointer-events-none absolute bottom-0.5 left-1 text-[8px] opacity-40"
                      >
                        0
                      </span>
                      <span
                        class="pointer-events-none absolute top-0.5 right-1 font-mono text-[8px] text-sky-300 opacity-80"
                      >
                        {{ nodeChart(provider, group, node)?.maxDelay }}ms
                      </span>
                    </div>
                    <div
                      class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[8px] opacity-65"
                    >
                      <span class="inline-flex items-center gap-1">
                        <i
                          class="inline-block h-1.5 w-1.5 rounded-full bg-[#facc15]"
                        />
                        总分
                      </span>
                      <span class="inline-flex items-center gap-1">
                        <i
                          class="inline-block h-1.5 w-1.5 rounded-full bg-[#a78bfa]"
                        />
                        延迟分
                      </span>
                      <span class="inline-flex items-center gap-1">
                        <i
                          class="inline-block h-1.5 w-1.5 rounded-full bg-[#34d399]"
                        />
                        稳定分
                      </span>
                      <span class="inline-flex items-center gap-1">
                        <i
                          class="inline-block h-1.5 w-1.5 rounded-full bg-[#fb923c]"
                        />
                        成功率
                      </span>
                      <span class="inline-flex items-center gap-1">
                        <i
                          class="inline-block h-1.5 w-1.5 rounded-full bg-[#38bdf8]"
                        />
                        延迟ms
                      </span>
                    </div>
                  </template>
                  <div
                    v-else-if="historyErrors[groupKey(provider, group)]"
                    class="flex h-[86px] items-center justify-center px-2 text-center text-[10px] opacity-55"
                  >
                    历史加载失败：{{ historyErrors[groupKey(provider, group)] }}
                  </div>
                  <div
                    v-else-if="!historyByKey[groupKey(provider, group)]"
                    class="flex h-[86px] items-center justify-center text-[10px] opacity-45"
                  >
                    历史加载中…
                  </div>
                  <div
                    v-else
                    class="flex h-[86px] flex-col items-center justify-center gap-1 text-center text-[10px] opacity-45"
                  >
                    <span>近 6 小时暂无历史评分</span>
                    <span
                      v-if="node.color_string"
                      class="font-mono text-[9px] opacity-70"
                    >
                      当前颜色 {{ node.color_string }}
                    </span>
                  </div>
                </div>

                <div
                  class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-base-content/50"
                >
                  <span>
                    最近成功 {{ node.recent_ok ?? 0 }}/{{
                      node.recent_total ?? 0
                    }}
                  </span>
                  <span
                    v-if="node.has_samples !== false && node.age_sec != null"
                  >
                    样本 {{ fmtAge(node.age_sec) }}
                  </span>
                  <span v-else>尚无样本（未测）</span>
                  <span class="font-mono" :title="node.name">{{
                    node.ip
                  }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>

  <Teleport to="body">
    <div
      v-if="detailTarget"
      class="fixed inset-0 z-[60] bg-black/30 md:bg-black/15"
      @click="closeDetail"
    />
    <div
      v-if="detailTarget"
      ref="popoverRef"
      class="chart-popover fixed z-[70] w-[620px] max-w-[calc(100vw-16px)] rounded-2xl border border-primary/30 bg-base-100/95 p-3 text-xs text-base-content shadow-2xl backdrop-blur"
      :style="detailStyle"
    >
      <div class="flex items-start justify-between gap-2">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="truncate text-sm font-semibold">{{
              detailTarget.node.domain
            }}</span>
            <span
              v-if="detailTarget.node.is_current"
              class="inline-flex items-center gap-1 rounded-full bg-primary px-2 py-0.5 text-[10px] font-semibold whitespace-nowrap text-primary-content"
            >
              <IconStar class="h-3 w-3" />
              当前使用
            </span>
            <span
              v-else
              class="rounded-full px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap"
              :class="nodeStatus(detailTarget.node).cls"
            >
              {{ nodeStatus(detailTarget.node).text }}
            </span>
          </div>
          <div
            class="mt-0.5 truncate font-mono text-[10px] opacity-55"
            :title="detailTarget.node.name"
          >
            {{ detailTarget.node.name }}
          </div>
          <div class="mt-1 text-[10px] opacity-55">
            {{ detailTarget.provider.provider }} · 出口 IP
            {{ detailTarget.group.ip }}
          </div>
        </div>
        <button
          class="btn btn-ghost whitespace-nowrap btn-xs"
          @click="closeDetail"
        >
          关闭
        </button>
      </div>

      <div class="mt-2 grid grid-cols-3 gap-1.5 text-center text-[10px]">
        <div class="rounded-lg bg-base-200/70 p-1.5">
          <div class="opacity-50">当前评分</div>
          <div
            class="font-mono text-sm font-semibold"
            :class="scoreColor(detailTarget.node.score)"
          >
            {{ fmtScore(detailTarget.node.score) }}
          </div>
        </div>
        <div class="rounded-lg bg-base-200/70 p-1.5">
          <div class="opacity-50">当前延迟</div>
          <div
            class="font-mono text-sm font-semibold"
            :class="delayTextClass(detailTarget.node)"
          >
            {{ fmtMs(detailTarget.node.median_ms) }}
          </div>
        </div>
        <div class="rounded-lg bg-base-200/70 p-1.5">
          <div class="opacity-50">最近成功</div>
          <div class="font-mono text-sm font-semibold">
            {{ detailTarget.node.recent_ok ?? 0 }}/{{
              detailTarget.node.recent_total ?? 0
            }}
          </div>
        </div>
      </div>

      <div
        v-if="detailStats"
        class="mt-2 grid grid-cols-3 gap-x-2 gap-y-1 rounded-xl bg-base-200/50 p-2 text-[10px]"
      >
        <div class="flex justify-between gap-1">
          <span class="opacity-50">最低</span>
          <span class="font-mono">{{ fmtMs(detailStats.min_ms) }}</span>
        </div>
        <div class="flex justify-between gap-1">
          <span class="opacity-50">平均</span>
          <span class="font-mono">{{ fmtMs(detailStats.avg_ms) }}</span>
        </div>
        <div class="flex justify-between gap-1">
          <span class="opacity-50">最高</span>
          <span class="font-mono">{{ fmtMs(detailStats.max_ms) }}</span>
        </div>
        <div class="flex justify-between gap-1">
          <span class="opacity-50">抖动</span>
          <span class="font-mono">{{ detailStats.jitter_ms ?? 0 }} ms</span>
        </div>
        <div class="flex justify-between gap-1">
          <span class="opacity-50">成功率</span>
          <span class="font-mono">{{ detailStats.success_pct ?? 0 }}%</span>
        </div>
        <div class="flex justify-between gap-1">
          <span class="opacity-50">样本</span>
          <span class="font-mono">{{ detailStats.sample_count ?? 0 }}</span>
        </div>
      </div>

      <div
        v-if="detailEntry"
        class="mt-2 rounded-xl border border-primary/25 bg-base-200/60 p-2"
      >
        <div
          class="mb-1 flex items-center justify-between gap-2 text-[10px] opacity-65"
        >
          <span class="font-medium">{{ fmtPointTime(detailEntry.ts) }}</span>
          <span>该时间点</span>
        </div>
        <div
          class="grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] sm:grid-cols-1"
        >
          <div
            v-for="row in detailPointRows"
            :key="row.key"
            class="flex items-center justify-between gap-2"
          >
            <span class="flex items-center gap-1.5">
              <i
                class="inline-block h-1.5 w-1.5 rounded-full"
                :style="{ backgroundColor: row.color }"
              />
              {{ row.label }}
            </span>
            <span class="font-mono font-semibold">{{ row.value }}</span>
          </div>
        </div>
      </div>

      <div
        class="mt-2 rounded-xl border border-base-content/10 bg-base-200/50 p-2"
      >
        <div
          class="mb-1 flex flex-wrap items-center justify-between gap-2 text-[10px] opacity-65"
        >
          <span class="font-medium">近 6 小时详细组合图</span>
          <span v-if="detailEntry" class="font-mono">
            {{ fmtPointTime(detailEntry.ts) }}
          </span>
        </div>
        <template v-if="detailBigChart?.hasData">
          <div class="flex items-stretch gap-1">
            <div
              class="flex w-7 shrink-0 flex-col justify-between py-1 text-right text-[9px] opacity-45"
            >
              <span>100</span>
              <span>75</span>
              <span>50</span>
              <span>25</span>
              <span>0</span>
            </div>
            <div class="min-w-0 flex-1">
              <svg
                :viewBox="`0 0 ${BIG_W} ${BIG_H}`"
                class="h-[210px] w-full cursor-crosshair sm:h-[250px]"
                preserveAspectRatio="none"
                role="img"
                :aria-label="`${detailTarget.node.domain} 近 6 小时详细组合图`"
                @pointermove="onBigPointerMove"
                @click.stop="onBigClick"
              >
                <line
                  v-for="level in [100, 75, 50, 25, 0]"
                  :key="`h${level}`"
                  :x1="BIG_PAD_X"
                  :x2="BIG_W - BIG_PAD_X"
                  :y1="
                    BIG_PAD_T +
                    (1 - level / 100) * (BIG_H - BIG_PAD_T - BIG_PAD_B)
                  "
                  :y2="
                    BIG_PAD_T +
                    (1 - level / 100) * (BIG_H - BIG_PAD_T - BIG_PAD_B)
                  "
                  stroke="currentColor"
                  :stroke-opacity="level === 0 || level === 100 ? 0.22 : 0.12"
                  stroke-width="1"
                  :stroke-dasharray="
                    level === 0 || level === 100 ? undefined : '3 3'
                  "
                  vector-effect="non-scaling-stroke"
                />
                <line
                  v-for="tick in detailBigChart.ticks"
                  :key="`v${tick.ts}`"
                  :x1="tick.x"
                  :x2="tick.x"
                  :y1="BIG_PAD_T"
                  :y2="BIG_H - BIG_PAD_B"
                  stroke="currentColor"
                  stroke-opacity="0.1"
                  stroke-width="1"
                  stroke-dasharray="2 3"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  v-if="detailBigChart.pathLatency"
                  :d="detailBigChart.pathLatency"
                  fill="none"
                  stroke="#a78bfa"
                  stroke-width="1.2"
                  stroke-dasharray="2 3"
                  opacity="0.9"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  v-if="detailBigChart.pathStability"
                  :d="detailBigChart.pathStability"
                  fill="none"
                  stroke="#34d399"
                  stroke-width="1.2"
                  stroke-dasharray="2 3"
                  opacity="0.9"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  v-if="detailBigChart.pathSuccess"
                  :d="detailBigChart.pathSuccess"
                  fill="none"
                  stroke="#fb923c"
                  stroke-width="1.2"
                  stroke-dasharray="2 3"
                  opacity="0.9"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  v-if="detailBigChart.pathDelay"
                  :d="detailBigChart.pathDelay"
                  fill="none"
                  stroke="#38bdf8"
                  stroke-width="1.8"
                  opacity="0.95"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  v-if="detailBigChart.pathTotal"
                  :d="detailBigChart.pathTotal"
                  fill="none"
                  stroke="#facc15"
                  stroke-width="2"
                  vector-effect="non-scaling-stroke"
                />
                <circle
                  v-for="(pt, idx) in (detailBigChart.totalDots || []).slice(
                    -80,
                  )"
                  :key="`bt${idx}`"
                  :cx="pt.x"
                  :cy="pt.y"
                  r="2.1"
                  fill="#facc15"
                />
                <circle
                  v-for="(pt, idx) in (detailBigChart.delayDots || []).slice(
                    -80,
                  )"
                  :key="`bd${idx}`"
                  :cx="pt.x"
                  :cy="pt.y"
                  r="1.7"
                  fill="#38bdf8"
                />
                <line
                  v-if="detailBigX != null"
                  :x1="detailBigX"
                  :x2="detailBigX"
                  :y1="BIG_PAD_T"
                  :y2="BIG_H - BIG_PAD_B"
                  stroke="currentColor"
                  stroke-opacity="0.5"
                  stroke-width="1.2"
                  stroke-dasharray="3 2"
                  vector-effect="non-scaling-stroke"
                />
                <circle
                  v-for="dot in detailBigDots"
                  :key="`dot-${dot.key}`"
                  :cx="dot.x"
                  :cy="dot.y"
                  r="4"
                  :fill="dot.color"
                  stroke="white"
                  stroke-width="1.2"
                />
              </svg>
              <div
                class="mt-1 flex justify-between gap-1 text-[9px] opacity-45"
              >
                <span v-for="tick in detailBigChart.ticks" :key="tick.ts">
                  {{ fmtTickTime(tick.ts) }}
                </span>
              </div>
            </div>
            <div
              class="flex w-11 shrink-0 flex-col justify-between py-1 text-left font-mono text-[9px] text-sky-300/75"
            >
              <span>{{ detailBigChart.maxDelay }}ms</span>
              <span>{{ Math.round(detailBigChart.maxDelay / 2) }}ms</span>
              <span>0ms</span>
            </div>
          </div>
          <div
            class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[9px] opacity-65"
          >
            <span class="inline-flex items-center gap-1">
              <i class="inline-block h-1.5 w-1.5 rounded-full bg-[#facc15]" />
              总分
            </span>
            <span class="inline-flex items-center gap-1">
              <i class="inline-block h-1.5 w-1.5 rounded-full bg-[#a78bfa]" />
              延迟分
            </span>
            <span class="inline-flex items-center gap-1">
              <i class="inline-block h-1.5 w-1.5 rounded-full bg-[#34d399]" />
              稳定性分
            </span>
            <span class="inline-flex items-center gap-1">
              <i class="inline-block h-1.5 w-1.5 rounded-full bg-[#fb923c]" />
              成功率
            </span>
            <span class="inline-flex items-center gap-1">
              <i class="inline-block h-1.5 w-1.5 rounded-full bg-[#38bdf8]" />
              延迟ms
            </span>
          </div>
        </template>
        <div
          v-else
          class="flex h-[210px] items-center justify-center text-[10px] opacity-45"
        >
          暂无足够历史数据绘制详细组合图
        </div>
      </div>
    </div>

    <div
      v-if="tipTarget"
      class="chart-tip fixed z-[80] w-[268px] max-w-[calc(100vw-16px)] rounded-xl border p-2.5 text-[11px] shadow-2xl"
      :style="tipStyle"
    >
      <div
        class="flex items-center justify-between gap-2 text-[10px] text-white/70"
      >
        <span class="font-medium">{{ fmtPointTime(tipEntry?.ts) }}</span>
        <span class="truncate">{{ tipTarget.node.domain }}</span>
      </div>
      <div class="mt-1.5 flex flex-col gap-0.5">
        <div
          v-for="row in tipPointRows"
          :key="row.key"
          class="flex items-center justify-between gap-2"
        >
          <span class="flex items-center gap-1.5 text-white/80">
            <i
              class="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
              :style="{ backgroundColor: row.color }"
            />
            {{ row.label }}
          </span>
          <span class="font-mono font-semibold text-white">{{
            row.value
          }}</span>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.chart-popover {
  max-height: min(86vh, 660px);
  overflow-y: auto;
  overscroll-behavior: contain;
}
.chart-tip {
  background: rgb(15 23 42 / 0.78);
  border-color: rgb(255 255 255 / 0.18);
  color: #f8fafc;
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  pointer-events: none;
}
@media (max-width: 767px) {
  .chart-popover {
    left: 0 !important;
    right: 0;
    top: auto !important;
    bottom: 0;
    width: 100%;
    max-width: none !important;
    max-height: 84vh;
    border-radius: 1rem 1rem 0 0;
    padding-bottom: calc(0.75rem + env(safe-area-inset-bottom));
  }
  .chart-tip {
    left: 8px !important;
    right: 8px;
    top: auto !important;
    bottom: 12px;
    width: auto;
    max-width: none !important;
  }
}
</style>
