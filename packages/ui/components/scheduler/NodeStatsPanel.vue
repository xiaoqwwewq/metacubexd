<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import { computed, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import ChartBox from '~/components/scheduler/ChartBox.vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'NodeStatsPanel' })

const { api, agentBase } = useSchedulerApi()

const loading = ref(false)
const detailLoading = ref(false)
const error = ref('')
const overview = ref<any>(null)
const detail = ref<any>(null)
const selectedUid = ref('')

const provider = ref('')
const group = ref('')
const range = ref(86400)
const sort = ref('score')
const q = ref('')
const navQuery = ref('')
const navCollapsed = ref(false)
const navExpanded = ref<Record<string, boolean>>({})
let searchTimer: ReturnType<typeof setTimeout> | null = null

const filters = ref<any[]>([])
const activeFilters = ref<any[]>([])
const filterLogic = ref<'and' | 'or'>('and')
const timeMode = ref<'preset' | 'range' | 'point'>('preset')
const timeStart = ref('')
const timeEnd = ref('')
const timePoint = ref('')
const timeWindow = ref(10)

const exportOpen = ref(false)
const exportTimeMode = ref<'current' | 'range' | 'point'>('current')
const exportStart = ref('')
const exportEnd = ref('')
const exportPoint = ref('')
const exportWindow = ref(10)
const exportFields = ref<string[]>([
  'name',
  'info',
  'latency',
  'score',
  'color',
])
const exportFormat = ref<'csv' | 'json'>('csv')
const exporting = ref(false)

const ranges = [
  { label: '1 小时', value: 3600 },
  { label: '6 小时', value: 21600 },
  { label: '24 小时', value: 86400 },
  { label: '7 天', value: 604800 },
  { label: '30 天', value: 2592000 },
  { label: '全部', value: 0 },
]
const sorts = [
  { label: '当前评分（现有公式）', value: 'score' },
  { label: '周期平均分', value: 'avg_score' },
  { label: '成功率', value: 'success' },
  { label: '稳定性分', value: 'stability' },
  { label: '平均延迟（低优先）', value: 'delay' },
  { label: '绿色占比', value: 'green' },
]
const filterFields = [
  { value: 'score', label: '当前评分' },
  { value: 'avg_score', label: '平均分' },
  { value: 'avg_delay', label: '平均延迟(ms)' },
  { value: 'success_pct', label: '成功率(%)' },
  { value: 'stability_score', label: '稳定性分' },
  { value: 'latency_score', label: '延迟分' },
  { value: 'success_score', label: '成功率分' },
  { value: 'green_pct', label: '绿色占比(%)' },
  { value: 'yellow_pct', label: '黄色占比(%)' },
  { value: 'red_pct', label: '红色占比(%)' },
  { value: 'samples', label: '样本数' },
  { value: 'last_ts', label: '最近记录时间戳' },
  { value: 'name', label: '节点名称' },
  { value: 'provider', label: '提供商' },
]
const filterOps = [
  { value: 'gte', label: '≥' },
  { value: 'gt', label: '>' },
  { value: 'lte', label: '≤' },
  { value: 'lt', label: '<' },
  { value: 'eq', label: '=' },
  { value: 'neq', label: '≠' },
  { value: 'between', label: '区间' },
  { value: 'contains', label: '包含' },
]
const exportFieldOptions = [
  { value: 'name', label: '节点名称' },
  { value: 'info', label: '节点信息（提供商/策略组/指纹/参数/时间）' },
  { value: 'latency', label: '延迟统计（平均延迟/成功率/样本数）' },
  { value: 'score', label: '评分（当前/平均/子分/健康门槛）' },
  { value: 'color', label: '绿/黄/红占比' },
  { value: 'timeline', label: '时间线明细（延迟/评分序列）' },
  { value: 'all', label: '全部信息（含时间线）' },
]

const ranking = computed<any[]>(() => overview.value?.ranking || [])
const nav = computed<any[]>(() => {
  const keyword = navQuery.value.trim().toLowerCase()
  const list = overview.value?.nav || []
  if (!keyword) return list
  return list
    .map((p: any) => ({
      ...p,
      nodes: (p.nodes || []).filter((n: any) =>
        String(n.name || '')
          .toLowerCase()
          .includes(keyword),
      ),
    }))
    .filter((p: any) => p.nodes.length)
})
const info = computed(() => overview.value?.info || {})
const dbPath = computed(() => String(info.value?.path || ''))
const sharedDb = computed(() => dbPath.value.endsWith('agent.db'))
const selectedNavNode = computed(() => {
  for (const p of overview.value?.nav || []) {
    for (const n of p.nodes || []) {
      if (n.uid === selectedUid.value) return n
    }
  }
  return null
})

const COLOR = { G: '#22c55e', Y: '#f59e0b', R: '#ef4444' } as const

function colorHex(c: string) {
  return (COLOR as any)[c] || '#94a3b8'
}

function fmtTime(ts?: number) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString()
}

function shortTime(ts?: number) {
  if (!ts) return '--'
  const d = new Date(ts * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function fmtNum(v: any, digits = 0) {
  if (v === null || v === undefined || v === '') return '--'
  const n = Number(v)
  if (!Number.isFinite(n)) return '--'
  return digits ? n.toFixed(digits) : String(Math.round(n))
}

function fmtPct(v: any) {
  if (v === null || v === undefined) return '--'
  return `${Number(v).toFixed(1)}%`
}

function nodeInfoRows() {
  const infoObj = detail.value?.node?.node_info || {}
  const keys = [
    'type',
    'server',
    'port',
    'network',
    'tls',
    'sni',
    'servername',
    'udp',
    'flow',
    'cipher',
  ]
  return keys
    .filter((k) => infoObj[k] !== undefined && infoObj[k] !== '')
    .map((k) => ({ key: k, value: String(infoObj[k]) }))
}

function toEpochLocal(value: string) {
  if (!value) return null
  const ms = new Date(value).getTime()
  return Number.isFinite(ms) ? Math.floor(ms / 1000) : null
}

function buildTimePayload() {
  if (timeMode.value === 'range') {
    const start = toEpochLocal(timeStart.value)
    const end = toEpochLocal(timeEnd.value)
    if (start !== null && end !== null) {
      return { range: 0, start_ts: start, end_ts: end }
    }
  }
  if (timeMode.value === 'point') {
    const point = toEpochLocal(timePoint.value)
    if (point !== null) {
      return {
        range: 0,
        point_ts: point,
        point_window_sec: Number(timeWindow.value) || 10,
      }
    }
  }
  return { range: range.value }
}

function activeDetailWindow() {
  const payload: any = buildTimePayload()
  if (payload.start_ts != null && payload.end_ts != null) {
    return { start_ts: payload.start_ts, end_ts: payload.end_ts }
  }
  if (payload.point_ts != null) {
    const win = (Number(payload.point_window_sec) || 10) * 60
    return {
      start_ts: payload.point_ts - win,
      end_ts: payload.point_ts + win,
    }
  }
  return null
}

async function loadOverview() {
  loading.value = true
  try {
    const payload = {
      provider: provider.value,
      group: group.value,
      sort: sort.value,
      q: q.value.trim(),
      limit: 500,
      filters: activeFilters.value,
      logic: filterLogic.value,
      ...buildTimePayload(),
    }
    const res = await api('/api/node-stats/query', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
    overview.value = res
    error.value = ''
    if (selectedUid.value) {
      const exists = (res.nav || []).some((p: any) =>
        (p.nodes || []).some((n: any) => n.uid === selectedUid.value),
      )
      if (!exists) {
        selectedUid.value = ''
        detail.value = null
      }
    }
  } catch (e: any) {
    error.value = String(e?.message || e)
  } finally {
    loading.value = false
  }
}

async function loadDetail(uid = selectedUid.value) {
  if (!uid) {
    detail.value = null
    return
  }
  detailLoading.value = true
  try {
    const params = new URLSearchParams({
      uid,
      range: String(range.value),
    })
    const win = activeDetailWindow()
    if (win) {
      params.set('range', '0')
      params.set('start_ts', String(win.start_ts))
      params.set('end_ts', String(win.end_ts))
    }
    const res = await api(`/api/node-stats/node?${params.toString()}`)
    if (res.error) {
      toast.error(res.error)
      detail.value = null
      selectedUid.value = ''
      return
    }
    detail.value = res
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    detailLoading.value = false
  }
}

function selectNode(uid: string) {
  selectedUid.value = uid
  window.scrollTo({ top: 0, behavior: 'smooth' })
  loadDetail(uid)
}

function backToRanking() {
  selectedUid.value = ''
  detail.value = null
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function relayout() {
  loadOverview()
  if (selectedUid.value) loadDetail()
}

function onSearchInput() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    loadOverview()
  }, 350)
}

function addFilter() {
  filters.value.push({ field: 'score', op: 'gte', value: '', value2: '' })
}

function removeFilter(index: number) {
  filters.value.splice(index, 1)
}

function validFilters() {
  return filters.value.filter(
    (f) =>
      f.field &&
      String(f.value ?? '').trim() !== '' &&
      (f.op !== 'between' || String(f.value2 ?? '').trim() !== ''),
  )
}

function applyFilters() {
  activeFilters.value = validFilters().map((f) => ({ ...f }))
  relayout()
}

function clearFilters() {
  filters.value = []
  activeFilters.value = []
  timeMode.value = 'preset'
  timeStart.value = ''
  timeEnd.value = ''
  timePoint.value = ''
  relayout()
}

function openExport() {
  exportTimeMode.value =
    timeMode.value === 'preset' ? 'current' : timeMode.value
  exportStart.value = timeStart.value
  exportEnd.value = timeEnd.value
  exportPoint.value = timePoint.value
  exportWindow.value = timeWindow.value
  exportOpen.value = true
}

function toggleExportField(value: string) {
  if (value === 'all') {
    exportFields.value = exportFields.value.includes('all') ? [] : ['all']
    return
  }
  let list = exportFields.value.filter((x) => x !== 'all')
  if (list.includes(value)) list = list.filter((x) => x !== value)
  else list = [...list, value]
  exportFields.value = list
}

function setExportAll() {
  exportFields.value = exportFieldOptions.map((x) => x.value)
}

function clearExportFields() {
  exportFields.value = []
}

async function exportNow() {
  if (!exportFields.value.length) {
    toast.error('请至少选择一项导出内容')
    return
  }
  const payload: any = {
    provider: provider.value,
    group: group.value,
    sort: sort.value,
    q: q.value.trim(),
    filters: activeFilters.value,
    logic: filterLogic.value,
    fields: exportFields.value,
    format: exportFormat.value,
    ...buildTimePayload(),
  }
  if (exportTimeMode.value === 'range') {
    const start = toEpochLocal(exportStart.value)
    const end = toEpochLocal(exportEnd.value)
    if (start === null || end === null) {
      toast.error('请填写完整的自定义时间范围')
      return
    }
    payload.range = 0
    payload.start_ts = start
    payload.end_ts = end
    delete payload.point_ts
    delete payload.point_window_sec
  } else if (exportTimeMode.value === 'point') {
    const point = toEpochLocal(exportPoint.value)
    if (point === null) {
      toast.error('请选择时间点')
      return
    }
    payload.range = 0
    payload.point_ts = point
    payload.point_window_sec = Number(exportWindow.value) || 10
    delete payload.start_ts
    delete payload.end_ts
  }
  exporting.value = true
  try {
    const res = await fetch(`${agentBase.value}/api/node-stats/export`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    if (!res.ok) {
      let message = `HTTP ${res.status}`
      try {
        const data = await res.json()
        message = data?.error || message
      } catch {
        // ignore
      }
      throw new Error(message)
    }
    const blob = await res.blob()
    const cd = res.headers.get('Content-Disposition') || ''
    const match = /filename="?([^";]+)"?/i.exec(cd)
    const filename = match ? match[1] : `node-stats.${exportFormat.value}`
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    toast.success(`已导出 ${filename}`)
    exportOpen.value = false
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    exporting.value = false
  }
}

function toggleProvider(name: string) {
  navExpanded.value = { ...navExpanded.value, [name]: !isProviderOpen(name) }
}

function isProviderOpen(name: string) {
  if (navQuery.value.trim()) return true
  return navExpanded.value[name] === true
}

function scrollToSection(id: string) {
  if (typeof document === 'undefined') return
  document
    .getElementById(id)
    ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function providerLabel(name: string) {
  return name || '手动/其它'
}

function nodeLabel(name: string) {
  return name || '未命名节点'
}

// ---- chart helpers ----
function buildRibbonData(d: any) {
  if (!d) return { buckets: [], start: 0, end: 0 }
  const isRaw = d.series?.mode === 'raw'
  const source: any[] = isRaw
    ? (d.series?.samples || []).map((x: any) => ({
        ts: Number(x.ts) * 1000,
        g: x.color === 'G' ? 1 : 0,
        y: x.color === 'Y' ? 1 : 0,
        r: x.color === 'R' ? 1 : 0,
      }))
    : (d.series?.hourly || []).map((h: any) => ({
        ts: Number(h.hour) * 1000,
        g: Number(h.green || 0),
        y: Number(h.yellow || 0),
        r: Number(h.red || 0),
      }))
  if (!source.length) return { buckets: [], start: 0, end: 0 }
  source.sort((a, b) => a.ts - b.ts)
  const start = source[0].ts
  const end = source[source.length - 1].ts + (isRaw ? 60000 : 3600000)
  const span = Math.max(60000, end - start)
  const count = Math.min(72, Math.max(12, Math.min(source.length, 60)))
  const size = span / count
  const buckets = Array.from({ length: count }, (_, i) => ({
    start: start + i * size,
    end: start + (i + 1) * size,
    g: 0,
    y: 0,
    r: 0,
    total: 0,
    gPct: 0,
    yPct: 0,
    rPct: 0,
  }))
  for (const row of source) {
    let idx = Math.floor((row.ts - start) / size)
    if (idx < 0) idx = 0
    if (idx >= count) idx = count - 1
    const b = buckets[idx]
    b.g += row.g
    b.y += row.y
    b.r += row.r
    b.total += row.g + row.y + row.r
  }
  for (const b of buckets) {
    if (b.total > 0) {
      b.gPct = Math.round((b.g / b.total) * 1000) / 10
      b.yPct = Math.round((b.y / b.total) * 1000) / 10
      b.rPct = Math.round((b.r / b.total) * 1000) / 10
    }
  }
  return { buckets, start, end }
}

const ribbonData = computed(() => buildRibbonData(detail.value))

function ribbonTitle(b: any) {
  return `${fmtTime(Math.floor(b.start / 1000))} ~ ${fmtTime(
    Math.floor(b.end / 1000),
  )}\n绿 ${b.gPct.toFixed(1)}% · 黄 ${b.yPct.toFixed(1)}% · 红 ${b.rPct.toFixed(
    1,
  )}%\n样本 ${b.total}`
}

const latencyOptions = computed<any>(() => {
  const d = detail.value
  if (!d) return {}
  const series: any[] = []
  if (d.series?.mode === 'raw') {
    const samples = d.series.samples || []
    const okPoints = samples
      .filter((s: any) => s.ok && s.delay > 0)
      .map((s: any) => ({
        x: s.ts * 1000,
        y: s.delay,
        color: colorHex(s.color),
      }))
    const failPoints = samples
      .filter((s: any) => !s.ok || !(s.delay > 0))
      .map((s: any) => ({ x: s.ts * 1000, y: 0 }))
    series.push({
      type: 'line',
      name: '延迟 (ms)',
      data: okPoints,
      color: '#36c5f0',
      lineWidth: 1.5,
      connectNulls: true,
      marker: { radius: 2.5, enabled: true },
      tooltip: { valueSuffix: ' ms' },
    })
    if (failPoints.length) {
      series.push({
        type: 'scatter',
        name: '失败/超时',
        data: failPoints,
        color: COLOR.R,
        marker: { radius: 4, symbol: 'triangle' },
      })
    }
  } else {
    const rows = d.series?.hourly || []
    series.push({
      type: 'line',
      name: '小时平均延迟 (ms)',
      data: rows
        .filter((r: any) => r.avg_delay !== null && r.avg_delay !== undefined)
        .map((r: any) => ({
          x: Number(r.hour) * 1000,
          y: Number(r.avg_delay),
        })),
      color: '#36c5f0',
      lineWidth: 1.5,
      marker: { radius: 2 },
      tooltip: { valueSuffix: ' ms' },
    })
  }
  return {
    chart: { backgroundColor: 'transparent', zooming: { mouseWheel: false } },
    title: { text: null },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: 'ms' }, min: 0 },
    legend: { enabled: true },
    tooltip: { shared: true },
    credits: { enabled: false },
    series,
  }
})

const scoreOptions = computed<any>(() => {
  const d = detail.value
  if (!d) return {}
  const series: any[] = []
  if (d.series?.mode === 'raw') {
    const rows = d.series.snapshots || []
    series.push({
      type: 'line',
      name: '评分（当时公式）',
      data: rows
        .filter((r: any) => r.score !== null && r.score !== undefined)
        .map((r: any) => ({ x: r.ts * 1000, y: Number(r.score) })),
      color: '#9b8afb',
      lineWidth: 2,
      marker: { radius: 2 },
    })
    series.push({
      type: 'line',
      name: '延迟分',
      data: rows
        .filter(
          (r: any) => r.latency_score !== null && r.latency_score !== undefined,
        )
        .map((r: any) => ({ x: r.ts * 1000, y: Number(r.latency_score) })),
      color: '#38bdf8',
      lineWidth: 1,
      marker: { enabled: false },
    })
    series.push({
      type: 'line',
      name: '稳定性分',
      data: rows
        .filter(
          (r: any) =>
            r.stability_score !== null && r.stability_score !== undefined,
        )
        .map((r: any) => ({ x: r.ts * 1000, y: Number(r.stability_score) })),
      color: '#22c55e',
      lineWidth: 1,
      marker: { enabled: false },
    })
    series.push({
      type: 'line',
      name: '成功率分',
      data: rows
        .filter(
          (r: any) => r.success_score !== null && r.success_score !== undefined,
        )
        .map((r: any) => ({ x: r.ts * 1000, y: Number(r.success_score) })),
      color: '#f59e0b',
      lineWidth: 1,
      marker: { enabled: false },
    })
    series.push({
      type: 'line',
      name: '基础分',
      data: rows
        .filter((r: any) => r.base_score !== null && r.base_score !== undefined)
        .map((r: any) => ({ x: r.ts * 1000, y: Number(r.base_score) })),
      color: '#94a3b8',
      lineWidth: 1,
      dashStyle: 'ShortDash',
      marker: { enabled: false },
    })
  } else {
    const rows = d.series?.hourly || []
    series.push({
      type: 'line',
      name: '小时平均分（当时公式）',
      data: rows
        .filter((r: any) => r.avg_score !== null && r.avg_score !== undefined)
        .map((r: any) => ({
          x: Number(r.hour) * 1000,
          y: Number(r.avg_score),
        })),
      color: '#9b8afb',
      lineWidth: 2,
      marker: { radius: 2 },
    })
    series.push({
      type: 'line',
      name: '延迟分(均)',
      data: rows
        .filter(
          (r: any) =>
            r.avg_latency_score !== null && r.avg_latency_score !== undefined,
        )
        .map((r: any) => ({
          x: Number(r.hour) * 1000,
          y: Number(r.avg_latency_score),
        })),
      color: '#38bdf8',
      lineWidth: 1,
      marker: { enabled: false },
    })
    series.push({
      type: 'line',
      name: '稳定性分(均)',
      data: rows
        .filter(
          (r: any) =>
            r.avg_stability_score !== null &&
            r.avg_stability_score !== undefined,
        )
        .map((r: any) => ({
          x: Number(r.hour) * 1000,
          y: Number(r.avg_stability_score),
        })),
      color: '#22c55e',
      lineWidth: 1,
      marker: { enabled: false },
    })
    series.push({
      type: 'line',
      name: '成功率分(均)',
      data: rows
        .filter(
          (r: any) =>
            r.avg_success_score !== null && r.avg_success_score !== undefined,
        )
        .map((r: any) => ({
          x: Number(r.hour) * 1000,
          y: Number(r.avg_success_score),
        })),
      color: '#f59e0b',
      lineWidth: 1,
      marker: { enabled: false },
    })
    series.push({
      type: 'line',
      name: '小时最低分',
      data: rows
        .filter((r: any) => r.min_score !== null && r.min_score !== undefined)
        .map((r: any) => ({
          x: Number(r.hour) * 1000,
          y: Number(r.min_score),
        })),
      color: '#94a3b8',
      lineWidth: 1,
      dashStyle: 'ShortDash',
      marker: { enabled: false },
    })
  }
  return {
    chart: { backgroundColor: 'transparent' },
    title: { text: null },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '分' }, min: 0, max: 100 },
    legend: { enabled: true },
    tooltip: { shared: true },
    credits: { enabled: false },
    series,
  }
})

const hasChartData = computed(() => {
  const d = detail.value
  if (!d) return false
  if (d.series?.mode === 'raw') {
    return (
      (d.series.samples?.length || 0) > 0 ||
      (d.series.snapshots?.length || 0) > 0
    )
  }
  return (d.series?.hourly?.length || 0) > 0
})

const latestScoringMeta = computed(() => {
  const d = detail.value
  if (!d) return null
  const hash = d.latest?.scoring_hash
  if (!hash) return null
  const v = d.scoring_versions?.[hash]
  return v?.meta || null
})

const weightPct = computed(() => {
  const w = latestScoringMeta.value?.weights || {}
  const l = Number(w.latency ?? 0)
  const st = Number(w.stability ?? 0)
  const r = Number(w.successRate ?? 0)
  const total = l + st + r
  if (!total) return { latency: 0, stability: 0, successRate: 0 }
  return {
    latency: Math.round((l / total) * 100),
    stability: Math.round((st / total) * 100),
    successRate: Math.round((r / total) * 100),
  }
})

function contribution(
  score: any,
  key: 'latency' | 'stability' | 'successRate',
) {
  if (score === null || score === undefined) return '--'
  return ((Number(score) * weightPct.value[key]) / 100).toFixed(1)
}

function planLabel(plan?: string) {
  if (plan === 'classic') return '经典'
  if (plan === 'overlay') return '叠加'
  if (plan === 'independent') return '独立'
  return plan || '--'
}

const scoreBreakdown = computed<any[]>(() => {
  const d = detail.value
  if (!d?.latest) return []
  const l = d.latest
  const items: any[] = []
  items.push({
    text: `延迟分 ${fmtNum(l.latency_score, 0)} × 权重 ${weightPct.value.latency}% = 贡献 ${contribution(l.latency_score, 'latency')}（中位延迟 ${l.median_ms ?? '--'} ms）`,
  })
  items.push({
    text: `稳定性分 ${fmtNum(l.stability_score, 0)} × 权重 ${weightPct.value.stability}% = 贡献 ${contribution(l.stability_score, 'stability')}（CV ${l.cv ?? '--'}）`,
  })
  items.push({
    text: `成功率分 ${fmtNum(l.success_score, 0)} × 权重 ${weightPct.value.successRate}% = 贡献 ${contribution(l.success_score, 'successRate')}（成功率 ${l.success_pct ?? '--'}%）`,
  })
  if (l.base_score !== null && l.base_score !== undefined) {
    items.push({
      text: `基础分 ${fmtNum(l.base_score, 1)}${l.color_adj !== null && l.color_adj !== undefined ? `，颜色修正 ${Number(l.color_adj) > 0 ? '+' : ''}${l.color_adj}，最终分 ${fmtNum(l.score, 1)}` : `，最终分 ${fmtNum(l.score, 1)}`}`,
    })
  }
  if (l.recent_pass === false) {
    items.push({
      text: '最近样本未通过健康门槛：当前评分不代表可用，可能不参与推荐/切换。',
    })
  }
  return items
})

const recentTen = computed<any[]>(() => {
  const arr = detail.value?.recent || []
  return [...arr].slice(-10).reverse()
})

onMounted(() => {
  loadOverview()
  navExpanded.value = {}
})

watch([provider, group, range, sort], () => {
  relayout()
})
watch(range, () => {
  if (selectedUid.value) loadDetail()
})
</script>

<template>
  <div class="flex min-w-0 flex-col gap-3 text-xs">
    <!-- Header and filters -->
    <div
      class="flex flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-3"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-sm font-medium">节点统计</span>
        <span class="text-base-content/50">
          长期节点档案：只记录“按组管理”启用策略组涉及的当前节点；节点连接参数变化会重新统计，消失会自动删除。
        </span>
        <span
          v-if="info.size_mb !== undefined"
          class="badge badge-ghost badge-xs"
        >
          库 {{ info.size_mb }} / {{ info.max_mb }} MB
        </span>
        <span
          class="badge badge-xs"
          :class="sharedDb ? 'badge-success' : 'badge-warning'"
          :title="dbPath"
        >
          {{ sharedDb ? '与调度库共用 agent.db' : '独立库' }}
        </span>
        <span v-if="dbPath" class="text-base-content/40">{{ dbPath }}</span>
        <button
          v-if="navCollapsed"
          class="btn btn-ghost btn-xs"
          @click="navCollapsed = false"
        >
          展开节点目录
        </button>
        <button class="btn ml-auto btn-primary btn-xs" @click="openExport">
          导出节点统计
        </button>
        <button
          class="btn btn-ghost btn-xs"
          :disabled="loading"
          @click="relayout"
        >
          <IconRefresh
            class="h-3.5 w-3.5"
            :class="{ 'animate-spin': loading }"
          />
          刷新
        </button>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <label class="flex items-center gap-1">
          代理提供商
          <select
            v-model="provider"
            class="select-bordered select max-w-[12rem] select-xs"
          >
            <option value="">全部提供商</option>
            <option
              v-for="p in overview?.providers || []"
              :key="p.name"
              :value="p.name === '手动/其它' ? '' : p.name"
            >
              {{ p.name }}（{{ p.node_count }}）
            </option>
          </select>
        </label>
        <label class="flex items-center gap-1">
          策略组
          <select
            v-model="group"
            class="select-bordered select max-w-[12rem] select-xs"
          >
            <option value="">全部已启用策略组</option>
            <option
              v-for="g in overview?.groups || []"
              :key="g.name"
              :value="g.name"
            >
              {{ g.name }}（{{ g.node_count }}）
            </option>
          </select>
        </label>
        <label class="flex items-center gap-1">
          时间范围
          <select
            v-model.number="range"
            class="select-bordered select select-xs"
          >
            <option v-for="r in ranges" :key="r.value" :value="r.value">
              {{ r.label }}
            </option>
          </select>
        </label>
        <label class="flex items-center gap-1">
          排序
          <select v-model="sort" class="select-bordered select select-xs">
            <option v-for="s in sorts" :key="s.value" :value="s.value">
              {{ s.label }}
            </option>
          </select>
        </label>
        <input
          v-model="q"
          class="input-bordered input w-44 input-xs"
          placeholder="搜索节点名"
          @input="onSearchInput"
        />
        <span class="text-[11px] text-base-content/45">
          {{
            overview?.mode === 'hourly'
              ? '当前使用小时聚合数据'
              : '当前使用原始样本'
          }}
          · 共 {{ overview?.total || 0 }} 个节点
          <template v-if="activeFilters.length">
            · 已应用 {{ activeFilters.length }} 条筛选
          </template>
          <template v-if="timeMode !== 'preset'">
            · 时间：
            {{
              timeMode === 'range'
                ? `${timeStart || '--'} ~ ${timeEnd || '--'}`
                : `${timePoint || '--'} 前后 ${timeWindow} 分钟`
            }}
          </template>
        </span>
      </div>
      <details
        class="rounded-xl border border-base-content/10 bg-base-100/30 p-2"
      >
        <summary class="cursor-pointer text-[11px] text-base-content/60">
          高级筛选（多条件）与时间条件
          <span
            v-if="activeFilters.length"
            class="ml-1 badge badge-xs badge-warning"
          >
            {{ activeFilters.length }} 条
          </span>
        </summary>
        <div class="mt-2 flex flex-col gap-2">
          <div class="flex flex-wrap items-center gap-2 text-[11px]">
            <span>条件关系：</span>
            <label class="flex items-center gap-1">
              <input
                v-model="filterLogic"
                type="radio"
                value="and"
                class="radio radio-xs"
              />
              全部满足(AND)
            </label>
            <label class="flex items-center gap-1">
              <input
                v-model="filterLogic"
                type="radio"
                value="or"
                class="radio radio-xs"
              />
              任一满足(OR)
            </label>
            <button class="btn btn-outline btn-xs" @click="addFilter">
              ＋ 添加筛选条件
            </button>
          </div>
          <div v-if="filters.length" class="flex flex-col gap-1.5">
            <div
              v-for="(f, fi) in filters"
              :key="fi"
              class="flex flex-wrap items-center gap-1.5 rounded-lg border border-base-content/10 bg-base-100/40 p-1.5"
            >
              <span class="badge badge-ghost badge-xs">#{{ fi + 1 }}</span>
              <select
                v-model="f.field"
                class="select-bordered select select-xs"
              >
                <option
                  v-for="opt in filterFields"
                  :key="opt.value"
                  :value="opt.value"
                >
                  {{ opt.label }}
                </option>
              </select>
              <select v-model="f.op" class="select-bordered select select-xs">
                <option
                  v-for="opt in filterOps"
                  :key="opt.value"
                  :value="opt.value"
                >
                  {{ opt.label }}
                </option>
              </select>
              <input
                v-model="f.value"
                class="input-bordered input w-24 input-xs"
                placeholder="值"
              />
              <template v-if="f.op === 'between'">
                <span>~</span>
                <input
                  v-model="f.value2"
                  class="input-bordered input w-24 input-xs"
                  placeholder="上限"
                />
              </template>
              <button
                class="btn btn-ghost text-error btn-xs"
                @click="removeFilter(fi)"
              >
                删除
              </button>
            </div>
          </div>
          <div v-else class="text-[11px] text-base-content/45">
            还没有筛选条件。可以按当前评分、平均分、平均延迟、成功率、稳定性分、绿/黄/红占比、样本数等多条件筛选。
          </div>
          <div class="flex flex-wrap items-center gap-2 text-[11px]">
            <span>时间条件：</span>
            <select v-model="timeMode" class="select-bordered select select-xs">
              <option value="preset">跟随上方时间范围</option>
              <option value="range">自定义时间范围</option>
              <option value="point">指定时间点前后窗口</option>
            </select>
            <template v-if="timeMode === 'range'">
              <input
                v-model="timeStart"
                type="datetime-local"
                class="input-bordered input input-xs"
              />
              <span>~</span>
              <input
                v-model="timeEnd"
                type="datetime-local"
                class="input-bordered input input-xs"
              />
            </template>
            <template v-if="timeMode === 'point'">
              <input
                v-model="timePoint"
                type="datetime-local"
                class="input-bordered input input-xs"
              />
              <span>前后</span>
              <input
                v-model.number="timeWindow"
                type="number"
                min="1"
                max="720"
                class="input-bordered input w-16 input-xs"
              />
              <span>分钟</span>
            </template>
            <button class="btn btn-primary btn-xs" @click="applyFilters">
              应用筛选
            </button>
            <button class="btn btn-ghost btn-xs" @click="clearFilters">
              清空条件
            </button>
            <span class="text-[10px] text-base-content/40">
              例：当前评分 ≥ 80 且 成功率 ≥
              90；时间点窗口会按该时间点前后统计评分/延迟/绿黄红。
            </span>
          </div>
        </div>
      </details>
    </div>

    <div v-if="error" class="alert text-xs alert-error">
      <span>{{ error }}</span>
    </div>

    <div
      class="grid min-w-0 grid-cols-1 items-start gap-3"
      :class="navCollapsed ? '' : 'lg:grid-cols-[15rem_minmax(0,1fr)]'"
    >
      <!-- Left node navigation -->
      <aside
        v-if="!navCollapsed"
        class="flex min-w-0 flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-2 lg:sticky lg:top-2 lg:max-h-[calc(100vh-5rem)] lg:overflow-y-auto"
      >
        <div class="flex flex-wrap items-center gap-1 px-1">
          <span class="text-xs font-medium">节点目录</span>
          <span class="badge badge-ghost badge-xs">
            {{
              (nav || []).reduce(
                (n: number, p: any) => n + (p.nodes?.length || 0),
                0,
              )
            }}
          </span>
          <button
            class="btn ml-auto btn-ghost btn-xs"
            title="收起节点目录"
            @click="navCollapsed = true"
          >
            收起
          </button>
        </div>
        <input
          v-model="navQuery"
          class="input-bordered input w-full input-xs"
          placeholder="搜索节点名"
        />
        <button
          class="flex w-full items-center gap-1 rounded-lg px-2 py-1.5 text-left"
          :class="
            !selectedUid
              ? 'bg-primary/15 font-medium text-primary'
              : 'hover:bg-base-100/60'
          "
          @click="backToRanking"
        >
          <span>🏆 长期统计排行</span>
          <span class="ml-auto badge badge-ghost badge-xs">{{
            overview?.total || 0
          }}</span>
        </button>
        <div
          v-if="!(nav || []).length"
          class="rounded-lg border border-dashed border-base-content/20 p-3 text-center text-[11px] text-base-content/45"
        >
          当前筛选下没有已记录节点
        </div>
        <div v-for="p in nav" :key="`navp-${p.provider}`" class="min-w-0">
          <button
            class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
            @click="toggleProvider(p.provider)"
          >
            <span class="w-3 text-[10px] text-base-content/45">
              {{ isProviderOpen(p.provider) ? '▾' : '▸' }}
            </span>
            <span class="truncate font-medium">{{
              providerLabel(p.provider)
            }}</span>
            <span class="ml-auto badge badge-ghost badge-xs">
              {{ p.nodes?.length || 0 }}
            </span>
          </button>
          <div
            v-if="isProviderOpen(p.provider)"
            class="ml-2 flex flex-col gap-0.5 border-l border-base-content/10 pl-1.5"
          >
            <button
              v-for="n in p.nodes"
              :key="`navn-${n.uid}`"
              class="rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
              :class="
                selectedUid === n.uid
                  ? 'bg-primary/15 font-medium text-primary'
                  : 'text-base-content/75'
              "
              :title="n.name"
              @click="selectNode(n.uid)"
            >
              <div class="flex items-center gap-1">
                <span class="truncate">{{ nodeLabel(n.name) }}</span>
                <span
                  v-if="n.current"
                  class="ml-auto badge shrink-0 badge-xs badge-success"
                >
                  当前
                </span>
              </div>
              <div class="text-[10px] text-base-content/40">
                评分 {{ fmtNum(n.score, 1) }}
              </div>
            </button>
          </div>
        </div>
      </aside>

      <!-- Right content -->
      <main class="flex min-w-0 flex-col gap-3">
        <!-- Ranking view -->
        <template v-if="!selectedUid">
          <section
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">长期统计排行</span>
              <span class="text-[11px] text-base-content/50">
                默认按现有评分公式的当前评分排序（没有当前分时排后）；仅展示当前已启用策略组涉及的节点。
              </span>
            </div>
            <div
              v-if="!ranking.length"
              class="rounded-xl border border-dashed border-base-content/20 p-6 text-center text-base-content/50"
            >
              暂无节点统计样本。需要先在“设置 →
              按组管理”启用策略组，并等待采样/主动补测产生数据。
            </div>
            <div
              v-else
              class="overflow-x-auto rounded-xl border border-base-content/10 bg-base-100/30"
            >
              <table class="table min-w-[1100px] table-xs">
                <thead>
                  <tr>
                    <th>排名</th>
                    <th>节点名称</th>
                    <th>提供商</th>
                    <th>当前</th>
                    <th>当前评分</th>
                    <th>平均分</th>
                    <th>平均延迟</th>
                    <th>成功率</th>
                    <th>稳定性分</th>
                    <th>绿 / 黄 / 红</th>
                    <th>样本</th>
                    <th>最近记录</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="row in ranking"
                    :key="row.uid"
                    class="cursor-pointer hover:bg-base-100/60"
                    @click="selectNode(row.uid)"
                  >
                    <td>
                      <span
                        class="badge badge-sm"
                        :class="row.rank <= 3 ? 'badge-success' : 'badge-ghost'"
                      >
                        #{{ row.rank }}
                      </span>
                    </td>
                    <td class="max-w-[16rem]">
                      <div class="truncate font-medium" :title="row.name">
                        {{ row.name }}
                      </div>
                      <div
                        v-if="row.groups?.length"
                        class="truncate text-[10px] text-base-content/40"
                        :title="row.groups.join('、')"
                      >
                        {{ row.groups.slice(0, 2).join('、')
                        }}{{ row.groups.length > 2 ? '…' : '' }}
                      </div>
                    </td>
                    <td class="whitespace-nowrap">
                      {{ providerLabel(row.provider) }}
                    </td>
                    <td class="min-w-[4.5rem] whitespace-nowrap">
                      <span
                        v-if="row.current"
                        class="badge badge-xs whitespace-nowrap badge-success"
                      >
                        当前
                      </span>
                      <span v-else class="text-base-content/30">—</span>
                    </td>
                    <td>
                      <b>{{ fmtNum(row.score, 1) }}</b>
                    </td>
                    <td>{{ fmtNum(row.avg_score, 1) }}</td>
                    <td>
                      {{
                        row.avg_delay !== null && row.avg_delay !== undefined
                          ? `${fmtNum(row.avg_delay, 0)} ms`
                          : '--'
                      }}
                    </td>
                    <td>{{ fmtPct(row.success_pct) }}</td>
                    <td>{{ fmtNum(row.stability_score, 1) }}</td>
                    <td class="whitespace-nowrap">
                      <span class="text-success">{{
                        fmtPct(row.green_pct)
                      }}</span>
                      /
                      <span class="text-warning">{{
                        fmtPct(row.yellow_pct)
                      }}</span>
                      /
                      <span class="text-error">{{ fmtPct(row.red_pct) }}</span>
                    </td>
                    <td>{{ row.samples ?? 0 }}</td>
                    <td class="whitespace-nowrap text-base-content/50">
                      {{ shortTime(row.last_ts) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>

        <!-- Node detail -->
        <template v-else>
          <div
            v-if="detailLoading && !detail"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-6 text-center text-base-content/50"
          >
            正在加载节点档案…
          </div>
          <template v-else-if="detail">
            <!-- Header -->
            <div
              class="flex flex-wrap items-center gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-3"
            >
              <button class="btn btn-ghost btn-sm" @click="backToRanking">
                ← 返回排行
              </button>
              <span class="text-sm font-medium">{{
                nodeLabel(detail.node?.name)
              }}</span>
              <span class="badge badge-ghost badge-xs">
                {{ providerLabel(detail.node?.provider) }}
              </span>
              <span
                v-if="selectedNavNode?.current"
                class="badge badge-xs badge-success"
              >
                当前使用
              </span>
              <span class="text-[11px] text-base-content/50">
                首次记录 {{ fmtTime(detail.node?.first_seen) }} · 最近
                {{ fmtTime(detail.node?.last_seen) }}
              </span>
              <div class="ml-auto flex flex-wrap gap-1">
                <button
                  class="btn btn-ghost btn-xs"
                  @click="scrollToSection('ns-overview')"
                >
                  概览
                </button>
                <button
                  class="btn btn-ghost btn-xs"
                  @click="scrollToSection('ns-latency')"
                >
                  延迟
                </button>
                <button
                  class="btn btn-ghost btn-xs"
                  @click="scrollToSection('ns-score')"
                >
                  评分
                </button>
                <button
                  class="btn btn-ghost btn-xs"
                  @click="scrollToSection('ns-color')"
                >
                  绿黄红
                </button>
                <button
                  class="btn btn-ghost btn-xs"
                  @click="scrollToSection('ns-recent')"
                >
                  明细
                </button>
              </div>
            </div>

            <!-- KPI cards -->
            <section
              id="ns-overview"
              class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
            >
              <div class="mb-2 flex flex-wrap items-center gap-2">
                <span class="text-sm font-medium">概览</span>
                <span class="text-[11px] text-base-content/50">
                  档案记录当时设置算出的分数，之后改评分设置不会改写历史。
                </span>
              </div>
              <div class="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">当前评分</div>
                  <div class="text-lg font-semibold">
                    {{ fmtNum(detail.latest?.score, 1) }}
                  </div>
                  <div class="text-[10px] text-base-content/40">
                    {{ detail.latest?.color || '--' }} · 方案
                    {{ detail.latest?.score_plan || '--' }}
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">周期平均分</div>
                  <div class="text-lg font-semibold">
                    {{ fmtNum(detail.summary?.avg_score, 1) }}
                  </div>
                  <div class="text-[10px] text-base-content/40">
                    按记录时的评分
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">平均延迟</div>
                  <div class="text-lg font-semibold">
                    {{
                      detail.summary?.avg_delay != null
                        ? `${fmtNum(detail.summary.avg_delay, 0)} ms`
                        : '--'
                    }}
                  </div>
                  <div class="text-[10px] text-base-content/40">
                    成功样本平均
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">成功率</div>
                  <div class="text-lg font-semibold">
                    {{ fmtPct(detail.summary?.success_pct) }}
                  </div>
                  <div class="text-[10px] text-base-content/40">
                    {{ detail.summary?.ok_count ?? 0 }} /
                    {{ detail.summary?.count ?? 0 }}
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">平均稳定性分</div>
                  <div class="text-lg font-semibold">
                    {{ fmtNum(detail.summary?.avg_stability, 1) }}
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">绿 / 黄 / 红</div>
                  <div class="text-sm font-semibold">
                    <span class="text-success">{{
                      fmtPct(detail.summary?.green_pct)
                    }}</span>
                    /
                    <span class="text-warning">{{
                      fmtPct(detail.summary?.yellow_pct)
                    }}</span>
                    /
                    <span class="text-error">{{
                      fmtPct(detail.summary?.red_pct)
                    }}</span>
                  </div>
                  <div class="text-[10px] text-base-content/40">
                    {{ detail.summary?.green ?? 0 }} /
                    {{ detail.summary?.yellow ?? 0 }} /
                    {{ detail.summary?.red ?? 0 }}
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">样本数</div>
                  <div class="text-lg font-semibold">
                    {{ detail.summary?.count ?? 0 }}
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="text-base-content/45">配置指纹</div>
                  <div
                    class="truncate font-mono text-[11px]"
                    :title="detail.node?.config_fp"
                  >
                    {{ detail.node?.config_fp }}
                  </div>
                </div>
              </div>
              <div class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-3">
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="flex justify-between">
                    <span>延迟分</span>
                    <b>{{ fmtNum(detail.latest?.latency_score, 0) }}</b>
                  </div>
                  <div class="text-[10px] text-base-content/50">
                    中位 {{ detail.latest?.median_ms ?? '--' }} ms · 权重
                    {{ weightPct.latency }}% · 贡献
                    {{ contribution(detail.latest?.latency_score, 'latency') }}
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="flex justify-between">
                    <span>稳定性分</span>
                    <b>{{ fmtNum(detail.latest?.stability_score, 0) }}</b>
                  </div>
                  <div class="text-[10px] text-base-content/50">
                    CV {{ detail.latest?.cv ?? '--' }} · 权重
                    {{ weightPct.stability }}% · 贡献
                    {{
                      contribution(detail.latest?.stability_score, 'stability')
                    }}
                  </div>
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="flex justify-between">
                    <span>成功率分</span>
                    <b>{{ fmtNum(detail.latest?.success_score, 0) }}</b>
                  </div>
                  <div class="text-[10px] text-base-content/50">
                    {{ detail.latest?.success_pct ?? '--' }}% · 权重
                    {{ weightPct.successRate }}% · 贡献
                    {{
                      contribution(detail.latest?.success_score, 'successRate')
                    }}
                  </div>
                </div>
              </div>
              <div
                class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-base-content/60"
              >
                <span>样本 {{ detail.latest?.samples ?? 0 }}</span>
                <span
                  class="badge badge-xs"
                  :class="
                    detail.latest?.recent_pass ? 'badge-success' : 'badge-error'
                  "
                >
                  {{
                    detail.latest?.recent_pass ? '健康门槛通过' : '最近未达标'
                  }}
                </span>
                <span class="badge badge-ghost badge-xs">
                  方案 {{ planLabel(detail.latest?.score_plan) }}
                </span>
                <span
                  v-if="detail.latest?.color"
                  class="badge badge-ghost badge-xs"
                >
                  颜色 {{ detail.latest.color }}
                </span>
                <span
                  v-if="
                    detail.latest?.color_adj !== null &&
                    detail.latest?.color_adj !== undefined
                  "
                  class="badge badge-xs"
                  :class="
                    detail.latest.color_adj > 0
                      ? 'badge-success'
                      : detail.latest.color_adj < 0
                        ? 'badge-warning'
                        : 'badge-ghost'
                  "
                >
                  修正 {{ detail.latest.color_adj > 0 ? '+' : ''
                  }}{{ detail.latest.color_adj }}
                </span>
                <span
                  v-if="
                    detail.latest?.color_quality !== null &&
                    detail.latest?.color_quality !== undefined
                  "
                  class="badge badge-ghost badge-xs"
                >
                  颜色质量 {{ detail.latest.color_quality }}
                </span>
                <span
                  v-if="detail.latest?.only_fallback"
                  class="badge badge-xs badge-error"
                >
                  仅兜底
                </span>
              </div>
              <div
                v-if="scoreBreakdown.length"
                class="mt-2 rounded-xl bg-base-100/40 p-2 text-[11px]"
              >
                <div class="mb-1 font-medium">为什么是这个分数</div>
                <div
                  v-for="(item, i) in scoreBreakdown"
                  :key="i"
                  class="text-base-content/70"
                >
                  · {{ item.text }}
                </div>
              </div>
              <div
                class="mt-2 flex flex-wrap gap-2 text-[11px] text-base-content/55"
              >
                <span
                  v-for="kv in nodeInfoRows()"
                  :key="kv.key"
                  class="rounded-lg bg-base-100/40 px-2 py-1"
                >
                  {{ kv.key }}: <b>{{ kv.value }}</b>
                </span>
              </div>
              <div
                v-if="detail.node?.active_groups?.length"
                class="mt-2 text-[11px] text-base-content/50"
              >
                所属已启用策略组：{{ detail.node.active_groups.join('、') }}
              </div>
            </section>

            <!-- Charts single column vertical -->
            <section
              id="ns-latency"
              class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
            >
              <div class="mb-2 flex flex-wrap items-center gap-2">
                <span class="text-sm font-medium">延迟折线图</span>
                <span class="text-[11px] text-base-content/50">
                  带时间轴；点的颜色按记录当时绿/黄/红；红色三角为失败/超时。
                </span>
              </div>
              <div v-if="hasChartData" class="rounded-xl bg-base-100/30 p-2">
                <ChartBox :options="latencyOptions" :height="280" />
              </div>
              <div
                v-else
                class="rounded-xl border border-dashed border-base-content/20 p-6 text-center text-base-content/45"
              >
                当前时间范围没有延迟样本
              </div>
            </section>

            <section
              id="ns-score"
              class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
            >
              <div class="mb-2 flex flex-wrap items-center gap-2">
                <span class="text-sm font-medium">评分折线图</span>
                <span class="text-[11px] text-base-content/50">
                  记录当时评分公式算出的分数；
                  <template v-if="latestScoringMeta">
                    记录时设置：方案
                    {{ latestScoringMeta.score_plan || '--' }}，权重 延迟
                    {{ latestScoringMeta.weights?.latency ?? '--' }} / 稳定
                    {{ latestScoringMeta.weights?.stability ?? '--' }} / 成功率
                    {{ latestScoringMeta.weights?.successRate ?? '--' }}。
                  </template>
                </span>
              </div>
              <div v-if="hasChartData" class="rounded-xl bg-base-100/30 p-2">
                <ChartBox :options="scoreOptions" :height="260" />
              </div>
              <div
                v-else
                class="rounded-xl border border-dashed border-base-content/20 p-6 text-center text-base-content/45"
              >
                当前时间范围没有评分快照
              </div>
            </section>

            <section
              id="ns-color"
              class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
            >
              <div class="mb-2 flex flex-wrap items-center gap-2">
                <span class="text-sm font-medium">绿黄红走势图</span>
                <span class="text-[11px] text-base-content/50">
                  按时间分桶的绿/黄/红占比堆叠（100%）。
                </span>
              </div>
              <div
                v-if="ribbonData.buckets.length"
                class="rounded-xl bg-base-100/30 p-3"
              >
                <div
                  class="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-base-content/50"
                >
                  <div class="flex flex-wrap items-center gap-3">
                    <span class="flex items-center gap-1">
                      <span class="h-2.5 w-2.5 rounded-full bg-[#22c55e]" />绿色
                    </span>
                    <span class="flex items-center gap-1">
                      <span class="h-2.5 w-2.5 rounded-full bg-[#f59e0b]" />黄色
                    </span>
                    <span class="flex items-center gap-1">
                      <span class="h-2.5 w-2.5 rounded-full bg-[#ef4444]" />红色
                    </span>
                    <span class="flex items-center gap-1">
                      <span
                        class="h-2.5 w-2.5 rounded-sm bg-base-content/15"
                      />无数据
                    </span>
                  </div>
                  <span>
                    {{ detail.summary?.green ?? 0 }} 绿 ·
                    {{ detail.summary?.yellow ?? 0 }} 黄 ·
                    {{ detail.summary?.red ?? 0 }} 红
                  </span>
                </div>
                <div
                  class="flex h-10 w-full gap-px overflow-hidden rounded-lg bg-base-content/10"
                >
                  <div
                    v-for="(b, bi) in ribbonData.buckets"
                    :key="bi"
                    class="flex h-full min-w-0 flex-1 overflow-hidden"
                    :class="b.total ? '' : 'bg-base-content/10'"
                    :title="ribbonTitle(b)"
                  >
                    <template v-if="b.total">
                      <div
                        v-if="b.g"
                        class="h-full transition-opacity hover:opacity-80"
                        :style="{ flexGrow: b.g, background: '#22c55e' }"
                      />
                      <div
                        v-if="b.y"
                        class="h-full transition-opacity hover:opacity-80"
                        :style="{ flexGrow: b.y, background: '#f59e0b' }"
                      />
                      <div
                        v-if="b.r"
                        class="h-full transition-opacity hover:opacity-80"
                        :style="{ flexGrow: b.r, background: '#ef4444' }"
                      />
                    </template>
                  </div>
                </div>
                <div
                  class="mt-1 flex justify-between text-[10px] text-base-content/40"
                >
                  <span>{{
                    fmtTime(Math.floor(ribbonData.start / 1000))
                  }}</span>
                  <span>{{ fmtTime(Math.floor(ribbonData.end / 1000)) }}</span>
                </div>
                <div class="mt-1 text-[10px] text-base-content/40">
                  每段宽度按时间等分，段内颜色按该时间段绿/黄/红样本比例显示；鼠标悬停查看该时间段详情。
                </div>
              </div>
              <div
                v-else
                class="rounded-xl border border-dashed border-base-content/20 p-6 text-center text-base-content/45"
              >
                当前时间范围没有颜色样本
              </div>
            </section>

            <section
              id="ns-recent"
              class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
            >
              <div class="mb-2 flex flex-wrap items-center gap-2">
                <span class="text-sm font-medium">最近测速明细</span>
                <span class="text-[11px] text-base-content/50"
                  >最近 60 条原始样本（不受时间范围影响）</span
                >
              </div>
              <div
                v-if="recentTen.length"
                class="mb-2 grid grid-cols-2 gap-1 sm:grid-cols-5"
              >
                <div
                  v-for="(sample, si) in recentTen"
                  :key="si"
                  class="flex items-center justify-between rounded-lg border border-base-content/10 px-2 py-1 text-[11px]"
                  :class="sample.ok ? 'bg-base-100/50' : 'bg-error/10'"
                >
                  <span class="text-base-content/60">{{
                    shortTime(sample.ts)
                  }}</span>
                  <span
                    :style="sample.ok ? { color: colorHex(sample.color) } : {}"
                  >
                    {{ sample.ok ? `${sample.delay} ms` : '失败' }}
                  </span>
                </div>
              </div>
              <div
                v-if="detail.recent?.length"
                class="max-h-80 overflow-auto rounded-xl border border-base-content/10 bg-base-100/30"
              >
                <table class="table table-xs">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>延迟</th>
                      <th>结果</th>
                      <th>颜色</th>
                      <th>来源</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(r, i) in [...detail.recent].reverse()" :key="i">
                      <td class="whitespace-nowrap">{{ fmtTime(r.ts) }}</td>
                      <td>{{ r.delay ?? 0 }} ms</td>
                      <td>
                        <span
                          class="badge badge-xs"
                          :class="r.ok ? 'badge-success' : 'badge-error'"
                        >
                          {{ r.ok ? '成功' : '失败' }}
                        </span>
                      </td>
                      <td>
                        <span
                          class="inline-block h-2.5 w-2.5 rounded-full"
                          :style="{ background: colorHex(r.color) }"
                        />
                        {{
                          r.color === 'G' ? '绿' : r.color === 'Y' ? '黄' : '红'
                        }}
                      </td>
                      <td class="text-base-content/50">
                        {{ r.source || '--' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-else class="text-base-content/45">暂无测速明细</div>
            </section>
          </template>
        </template>
      </main>
    </div>

    <!-- Export modal -->
    <div
      v-if="exportOpen"
      class="fixed inset-0 z-[70] flex items-center justify-center bg-black/50 p-3"
      @click.self="exportOpen = false"
    >
      <div
        class="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-base-content/15 bg-base-200 p-4 text-xs shadow-2xl"
      >
        <div class="mb-3 flex flex-wrap items-center gap-2">
          <span class="text-sm font-medium">导出节点统计</span>
          <span class="text-[11px] text-base-content/50">
            使用当前快捷筛选（{{ activeFilters.length }} 条，{{
              filterLogic === 'and' ? 'AND' : 'OR'
            }}）
          </span>
          <button
            class="btn ml-auto btn-ghost btn-xs"
            @click="exportOpen = false"
          >
            关闭
          </button>
        </div>

        <div
          class="mb-3 rounded-xl border border-base-content/10 bg-base-100/30 p-2"
        >
          <div class="mb-2 font-medium">时间条件</div>
          <div class="flex flex-wrap items-center gap-2 text-[11px]">
            <select
              v-model="exportTimeMode"
              class="select-bordered select select-xs"
            >
              <option value="current">使用页面当前时间条件</option>
              <option value="range">自定义时间范围</option>
              <option value="point">指定时间点前后窗口</option>
            </select>
            <template v-if="exportTimeMode === 'range'">
              <input
                v-model="exportStart"
                type="datetime-local"
                class="input-bordered input input-xs"
              />
              <span>~</span>
              <input
                v-model="exportEnd"
                type="datetime-local"
                class="input-bordered input input-xs"
              />
            </template>
            <template v-if="exportTimeMode === 'point'">
              <input
                v-model="exportPoint"
                type="datetime-local"
                class="input-bordered input input-xs"
              />
              <span>前后</span>
              <input
                v-model.number="exportWindow"
                type="number"
                min="1"
                max="720"
                class="input-bordered input w-16 input-xs"
              />
              <span>分钟</span>
            </template>
          </div>
        </div>

        <div
          class="mb-3 rounded-xl border border-base-content/10 bg-base-100/30 p-2"
        >
          <div class="mb-2 flex flex-wrap items-center gap-2">
            <span class="font-medium">导出内容</span>
            <button class="btn btn-ghost btn-xs" @click="setExportAll">
              全选
            </button>
            <button class="btn btn-ghost btn-xs" @click="clearExportFields">
              清空
            </button>
          </div>
          <div class="grid grid-cols-1 gap-1 sm:grid-cols-2">
            <label
              v-for="opt in exportFieldOptions"
              :key="opt.value"
              class="flex cursor-pointer items-center gap-2 rounded-lg border border-base-content/10 px-2 py-1"
            >
              <input
                type="checkbox"
                class="checkbox checkbox-xs"
                :checked="exportFields.includes(opt.value)"
                @change="toggleExportField(opt.value)"
              />
              <span>{{ opt.label }}</span>
            </label>
          </div>
          <div class="mt-1 text-[10px] text-base-content/40">
            勾选“全部信息”会导出所有字段 + 时间线；时间线在 JSON
            中为结构数组，在 CSV 中为时间线 JSON 列。
          </div>
        </div>

        <div
          class="mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-base-content/10 bg-base-100/30 p-2"
        >
          <span class="font-medium">导出格式</span>
          <label class="flex items-center gap-1">
            <input
              v-model="exportFormat"
              type="radio"
              value="csv"
              class="radio radio-xs"
            />
            CSV（一行一个节点，适合 Excel）
          </label>
          <label class="flex items-center gap-1">
            <input
              v-model="exportFormat"
              type="radio"
              value="json"
              class="radio radio-xs"
            />
            JSON（可包含完整时间线）
          </label>
        </div>

        <div class="flex flex-wrap items-center justify-end gap-2">
          <button class="btn btn-ghost btn-sm" @click="exportOpen = false">
            取消
          </button>
          <button
            class="btn btn-primary btn-sm"
            :disabled="exporting"
            @click="exportNow"
          >
            {{ exporting ? '导出中…' : '确认导出' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
