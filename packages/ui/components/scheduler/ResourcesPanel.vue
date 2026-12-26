<script setup lang="ts">
import type Highcharts from 'highcharts'
import { IconRefresh } from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import ChartBox from '~/components/scheduler/ChartBox.vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'ResourcesPanel' })

const { api } = useSchedulerApi()
interface ControlDef {
  path: string
  label: string
  unit: string
  kind?: 'number' | 'toggle'
  min?: number
  max?: number
  goodMin?: number
  goodMax?: number
  step?: number
  recValue: number | boolean
  recText: string
  desc: string
  impact: string
  bad: string
}

const res = ref<any>(null)
const health = ref<any>(null)
const settings = ref<any>(null)
const providers = ref<any[]>([])
const cfStatus = ref<any>(null)
const cfHistory = ref<Record<string, any[]>>({})
const connStats = ref<Record<string, any>>({})
const cfTestResults = ref<Record<number, any>>({})
const cfBusy = ref<Record<string, boolean>>({})
const cfSaving = ref(false)
const loading = ref(false)
const saving = ref(false)
let timer: ReturnType<typeof setInterval> | null = null
let lastCfChartsAt = 0

const controls: ControlDef[] = [
  {
    path: 'resource.max_loadavg',
    label: '资源保护：1 分钟负载上限',
    unit: '',
    min: 1,
    max: 16,
    goodMin: 1.5,
    goodMax: 3,
    step: 0.1,
    recValue: 2.5,
    recText: '2.5–3.0',
    desc: '路由器 1 分钟 loadavg 超过此值时，暂停主动补测、自动切换和规则执行（资源保护）。',
    impact:
      '调低更保守，能保护路由器但可能频繁暂停调度；调高更积极，但高负载时仍会继续测速/切换。',
    bad: '建议 2.5–3.0；<1.0 会一直触发暂停（输入框下限就是 1），4 核机器上 >4.0 等于几乎不保护。',
  },
  {
    path: 'resource.min_mem_available_mb',
    label: '资源保护：可用内存下限',
    unit: 'MB',
    min: 64,
    max: 1024,
    goodMin: 150,
    goodMax: 400,
    step: 10,
    recValue: 250,
    recText: '200–300',
    desc: '路由器可用内存低于此值时暂停主动补测和自动切换。',
    impact:
      '调高更早暂停、更安全但容易误暂停；调低保护更晚，内存紧张时可能影响内核/系统。',
    bad: '禁止 <64 MB；接近或高于当前可用内存会导致一直暂停。',
  },
  {
    path: 'sampling.poll_seconds',
    label: '调度轮询间隔',
    unit: '秒',
    min: 20,
    max: 600,
    goodMin: 30,
    goodMax: 120,
    recValue: 60,
    recText: '60（压力大时 90–120）',
    desc: '完整调度轮询：刷新内核节点、评分、规则评估、组指标和快照。',
    impact:
      '调小更新更快，但 CPU、内核 API 请求和数据库写入增加；调大更省资源，但切换和状态刷新变慢。',
    bad: '禁止 <20 秒（CPU 和请求会明显升高）；>600 秒切换滞后明显。',
  },
  {
    path: 'sampling.connections_poll_seconds',
    label: '连接 / 流量采样间隔',
    unit: '秒',
    min: 10,
    max: 300,
    goodMin: 15,
    goodMax: 60,
    recValue: 15,
    recText: '15–30',
    desc: '连接列表和流量增量采样间隔，独立于完整 tick 生效。',
    impact:
      '调小流量统计更准（短连接漏记更少），但 /connections 请求更频繁；调大更省资源但流量估算误差变大。',
    bad: '禁止 <10 秒（频繁请求内核）；>300 秒短连接大量漏记，流量额度/规则判断失准。',
  },
  {
    path: 'sampling.snapshot_interval_sec',
    label: '评分快照间隔',
    unit: '秒',
    min: 60,
    max: 3600,
    goodMin: 300,
    goodMax: 900,
    recValue: 300,
    recText: '300',
    desc: '节点评分快照（历史曲线）写入间隔。',
    impact:
      '调小历史曲线更密，但数据库增长和写入更快；调大省磁盘/IO，但历史曲线分辨率下降。',
    bad: '禁止 <60 秒（数据库写入频繁）；过大历史曲线会变稀。',
  },
  {
    path: 'sampling.stale_minutes',
    label: '数据新鲜度',
    unit: '分钟',
    min: 2,
    max: 120,
    goodMin: 5,
    goodMax: 30,
    recValue: 10,
    recText: '10',
    desc: '节点样本超过此时间视为过期：不评分、不推荐，等待补测。',
    impact:
      '调小要求数据更新鲜，节点更容易被标过期；调大容忍旧数据，但可能推荐已经变慢的节点。',
    bad: '禁止 <2 分钟（频繁过期/反复补测）；过大可能用旧数据切换。',
  },
  {
    path: 'sampling.active.enabled',
    label: '主动补测开关',
    unit: '',
    kind: 'toggle',
    recValue: true,
    recText: '开启',
    desc: '内核缺数据或样本过期时，调度器主动触发组测速。',
    impact:
      '关闭后没有主动补测，过期节点会一直不参与推荐；开启会增加测速请求。',
    bad: '需要自动选新节点时不要关闭；关闭不会立刻断网，但数据缺失时无法恢复推荐。',
  },
  {
    path: 'sampling.active.min_interval_sec',
    label: '主动补测最小间隔',
    unit: '秒',
    min: 30,
    max: 1800,
    goodMin: 60,
    goodMax: 300,
    recValue: 60,
    recText: '60–120',
    desc: '两次主动补测之间的最小间隔。',
    impact: '调小补测更及时但更耗资源；调大更省资源但过期节点恢复更慢。',
    bad: '禁止 <30 秒（频繁测速刷路由器和节点）。',
  },
  {
    path: 'sampling.active.max_nodes',
    label: '常规补测节点上限',
    unit: '个',
    min: 5,
    max: 300,
    goodMin: 10,
    goodMax: 60,
    recValue: 20,
    recText: '20',
    desc: '常规时段每轮主动补测最多选取的节点数（按组估算）。',
    impact:
      '调大恢复数据更快，但单轮测速节点多、耗时与 CPU 升高；调小更温和但恢复慢。',
    bad: '禁止 <5；过大可能让单轮补测占用路由器带宽和 CPU。',
  },
  {
    path: 'sampling.active.idle_max_nodes',
    label: '闲时补测节点上限',
    unit: '个',
    min: 5,
    max: 400,
    goodMin: 20,
    goodMax: 80,
    recValue: 40,
    recText: '40',
    desc: '闲时时段（默认 02:00–06:00）每轮补测节点上限。',
    impact: '调大闲时修复数据更快；过大可能影响夜间其他服务或带宽。',
    bad: '禁止 <5；不建议超过 100。',
  },
  {
    path: 'sampling.active.timeout_ms',
    label: '补测超时',
    unit: '毫秒',
    min: 1000,
    max: 15000,
    goodMin: 3000,
    goodMax: 8000,
    recValue: 5000,
    recText: '5000',
    desc: '主动补测单个延迟探测的超时时间。',
    impact:
      '调大慢节点更容易测出成功，但单轮更慢；调小更快，但高延迟节点容易被误判失败。',
    bad: '禁止 <1000ms（误判失败）；>15000ms 会显著拖慢补测轮次。',
  },
  {
    path: 'database.max_mb',
    label: '数据库大小上限',
    unit: 'MB',
    min: 20,
    max: 2000,
    goodMin: 100,
    goodMax: 500,
    recValue: 300,
    recText: '300',
    desc: '数据库超过此大小会删除最旧一半样本并执行 VACUUM。',
    impact:
      '调大保留更久/更少清理，但占用磁盘；调小省磁盘但更快丢历史，清理更频繁。',
    bad: '禁止 <20 MB（频繁清理、丢历史）；不要超过数据分区剩余空间。',
  },
  {
    path: 'database.samples_days',
    label: '样本保留天数',
    unit: '天',
    min: 1,
    max: 30,
    goodMin: 3,
    goodMax: 14,
    recValue: 7,
    recText: '7',
    desc: '原始测速样本保留天数。',
    impact: '调大图表/研究能看更久但库更大；调小更省空间但历史变短。',
    bad: '禁止 <1 天；过长会增加数据库体积。',
  },
  {
    path: 'database.snapshots_days',
    label: '评分快照保留天数',
    unit: '天',
    min: 1,
    max: 14,
    goodMin: 2,
    goodMax: 7,
    recValue: 3,
    recText: '3',
    desc: '节点评分快照（约 5 分钟一次）保留天数。',
    impact: '调大历史评分曲线更长但快照表增长快；调小省空间。',
    bad: '禁止 <1 天；过长会占用大量数据库空间。',
  },
  {
    path: 'database.decisions_days',
    label: '决策日志保留天数',
    unit: '天',
    min: 1,
    max: 180,
    goodMin: 7,
    goodMax: 60,
    recValue: 30,
    recText: '30',
    desc: '切换 / 规则 / 设置等决策日志保留天数。',
    impact: '调大排障记录更久但库变大；调小更省空间但更早丢日志。',
    bad: '禁止 <1 天；日志过短不利于排查问题。',
  },
]

function ensureSettings() {
  if (!settings.value) return
  if (!settings.value.resource) {
    settings.value.resource = { max_loadavg: 4, min_mem_available_mb: 150 }
  }
  if (!settings.value.sampling) settings.value.sampling = {}
  if (!settings.value.sampling.active) settings.value.sampling.active = {}
  if (!settings.value.database) settings.value.database = {}
  if (!settings.value.cloudflare) settings.value.cloudflare = {}
  const cf = settings.value.cloudflare
  if (cf.poll_seconds === undefined) cf.poll_seconds = 300
  if (cf.stale_minutes === undefined) cf.stale_minutes = 15
  if (cf.daily_limit === undefined) cf.daily_limit = 100000
  if (cf.timeout_sec === undefined) cf.timeout_sec = 10
  if (cf.retry_times === undefined) cf.retry_times = 3
  if (cf.enabled === undefined) cf.enabled = true
  if (!Array.isArray(cf.accounts)) cf.accounts = []
  for (const acc of cf.accounts) {
    if (!Array.isArray(acc.providers)) acc.providers = []
    if (acc.daily_limit === undefined) acc.daily_limit = cf.daily_limit
    if (acc.enabled === undefined) acc.enabled = true
  }
  if (!settings.value.connections) settings.value.connections = {}
  if (!settings.value.connections.load_penalty) {
    settings.value.connections.load_penalty = {
      enabled: true,
      providers: ['cf456', 'cf789'],
      start_connections: 100,
      max_penalty: 10,
    }
  }
  const lp = settings.value.connections.load_penalty
  if (!Array.isArray(lp.providers)) lp.providers = []
  if (lp.start_connections === undefined) lp.start_connections = 100
  if (lp.max_penalty === undefined) lp.max_penalty = 10
  if (lp.enabled === undefined) lp.enabled = true
}

async function loadSettings() {
  try {
    settings.value = await api('/api/settings')
    ensureSettings()
    loadCfCharts(true).catch(() => {})
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

function cfStatusFor(acc: any) {
  const list = cfStatus.value?.accounts || []
  return list.find(
    (item: any) =>
      item.name === acc.name ||
      (acc.account_id && item.account_id === acc.account_id),
  )
}

function cfStatusMeta(status?: string) {
  const meta: Record<string, { label: string; card: string; badge: string }> = {
    ok: {
      label: '正常',
      card: 'border-success/40 bg-success/5',
      badge: 'badge-success',
    },
    retry: {
      label: '重试中',
      card: 'border-warning/40 bg-warning/5',
      badge: 'badge-warning',
    },
    pending: {
      label: '等待同步',
      card: 'border-base-content/20 bg-base-100/30',
      badge: 'badge-ghost',
    },
    stale: {
      label: '数据陈旧',
      card: 'border-warning/50 bg-warning/10',
      badge: 'badge-warning',
    },
    auth_failed: {
      label: '认证失败',
      card: 'border-error/50 bg-error/5',
      badge: 'badge-error',
    },
    disabled: {
      label: '已停用',
      card: 'border-base-content/15 bg-base-100/20',
      badge: 'badge-ghost',
    },
    unconfigured: {
      label: '未配置',
      card: 'border-base-content/20 bg-base-100/30',
      badge: 'badge-ghost',
    },
  }
  return meta[status || ''] || meta.pending
}

function tokenConfigured(acc: any) {
  const map = settings.value?._secrets_configured?.cloudflare_accounts || {}
  return !!map[acc.name] || !!acc.api_token
}

function addCfAccount() {
  if (!settings.value) return
  const accounts = settings.value.cloudflare.accounts
  const idx = accounts.length + 1
  accounts.push({
    name: `cf${idx}`,
    account_id: '',
    api_token: '',
    providers: [],
    daily_limit: Number(settings.value.cloudflare.daily_limit || 100000),
    enabled: true,
  })
}

function removeCfAccount(index: number) {
  const acc = settings.value?.cloudflare?.accounts?.[index]
  if (!acc) return
  if (!confirm(`删除 CF 账户配置「${acc.name || index + 1}」？保存后生效。`)) {
    return
  }
  settings.value.cloudflare.accounts.splice(index, 1)
}

function toggleList(list: string[], value: string) {
  const idx = list.indexOf(value)
  if (idx >= 0) list.splice(idx, 1)
  else list.push(value)
}

async function testCfAccount(acc: any, index: number) {
  if (!acc.account_id && !acc.name) {
    toast.error('请先填写账号名称或 Account ID')
    return
  }
  cfBusy.value[index] = true
  try {
    const result = await api('/api/cf/test', {
      method: 'POST',
      body: JSON.stringify({
        account_id: acc.account_id,
        api_token: acc.api_token || '',
        account_key: acc.name,
      }),
    })
    cfTestResults.value[index] = result
    if (result?.ok) {
      toast.success(
        `测试成功：今日 ${result.requests} 请求，已用 ${result.used_pct}%`,
      )
    } else {
      toast.error(result?.error || result?.status || '测试失败')
    }
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    cfBusy.value[index] = false
  }
}

async function refreshCf() {
  cfSaving.value = true
  try {
    cfStatus.value = await api('/api/cf/refresh', {
      method: 'POST',
      body: '{}',
    })
    await loadCfCharts(true)
    toast.success('CF 统计已刷新')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    cfSaving.value = false
  }
}

async function saveCfSettings() {
  if (!settings.value) return
  cfSaving.value = true
  try {
    const cf = settings.value.cloudflare
    const lp = settings.value.connections.load_penalty
    const accounts = (cf.accounts || []).map((acc: any) => {
      const item: any = {
        name: acc.name,
        account_id: acc.account_id,
        providers: acc.providers || [],
        daily_limit: Number(acc.daily_limit || cf.daily_limit || 100000),
        enabled: acc.enabled !== false,
      }
      if (acc.api_token) item.api_token = acc.api_token
      return item
    })
    const patch = {
      cloudflare: {
        enabled: !!cf.enabled,
        poll_seconds: Number(cf.poll_seconds || 300),
        stale_minutes: Number(cf.stale_minutes || 15),
        daily_limit: Number(cf.daily_limit || 100000),
        timeout_sec: Number(cf.timeout_sec || 10),
        retry_times: Number(cf.retry_times ?? 3),
        retry_backoff_sec: cf.retry_backoff_sec || [1, 2, 4],
        accounts,
      },
      connections: {
        load_penalty: {
          enabled: !!lp.enabled,
          providers: lp.providers || [],
          start_connections: Number(lp.start_connections || 100),
          max_penalty: Number(lp.max_penalty || 10),
        },
      },
    }
    settings.value = await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify(patch),
    })
    ensureSettings()
    cfTestResults.value = {}
    window.dispatchEvent(new CustomEvent('router-ui-settings-updated'))
    toast.success('CF 与负载设置已保存')
    await refreshCf()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    cfSaving.value = false
  }
}

const cfRequestOptions = computed<Highcharts.Options>(() => {
  const accounts = settings.value?.cloudflare?.accounts || []
  const series = accounts
    .filter((acc: any) => acc?.name)
    .map((acc: any) => ({
      type: 'spline',
      name: acc.name,
      data: (cfHistory.value[acc.name] || []).map((row: any) => [
        Number(row.ts) * 1000,
        Number(row.requests || 0),
      ]),
    })) as Highcharts.SeriesOptionsType[]
  return {
    chart: { type: 'spline', backgroundColor: 'transparent', height: 220 },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '今日请求数' }, min: 0 },
    tooltip: { shared: true },
    legend: { enabled: true },
    series,
  }
})

const cfRequestDeltaOptions = computed<Highcharts.Options>(() => {
  const accounts = settings.value?.cloudflare?.accounts || []
  const series = accounts
    .filter((acc: any) => acc?.name)
    .map((acc: any) => {
      const rows = [...(cfHistory.value[acc.name] || [])].sort(
        (a: any, b: any) => Number(a.ts) - Number(b.ts),
      )
      let prev: number | null = null
      const buckets: Record<number, number> = {}
      for (const row of rows) {
        const ts = Number(row.ts || 0)
        const requests = Number(row.requests || 0)
        let delta = 0
        if (prev !== null) {
          delta = requests >= prev ? requests - prev : requests
        }
        prev = requests
        if (delta > 0 && ts > 0) {
          const key = Math.floor(ts / 600) * 600
          buckets[key] = (buckets[key] || 0) + delta
        }
      }
      return {
        type: 'column',
        name: `${acc.name} 请求数`,
        data: Object.keys(buckets)
          .map((k) => Number(k))
          .sort((a, b) => a - b)
          .map((k) => [k * 1000, buckets[k]]),
      }
    }) as Highcharts.SeriesOptionsType[]
  return {
    chart: { type: 'column', backgroundColor: 'transparent', height: 250 },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '每 10 分钟请求数' }, min: 0 },
    tooltip: { shared: true, valueSuffix: ' 次' },
    legend: { enabled: true },
    plotOptions: { column: { pointPadding: 0.02, borderWidth: 0 } },
    series,
  }
})

const cfConnectionOptions = computed<Highcharts.Options>(() => {
  const provs = Object.keys(connStats.value || {})
  const series: Highcharts.SeriesOptionsType[] = []
  for (const prov of provs) {
    const stats = connStats.value[prov]
    const rows = stats?.series || []
    series.push({
      type: 'spline',
      name: `${prov} 活跃连接`,
      yAxis: 0,
      data: rows.map((row: any) => [
        Number(row.ts_minute) * 1000,
        Number(row.active || 0),
      ]),
    } as Highcharts.SeriesOptionsType)
    series.push({
      type: 'column',
      name: `${prov} 新增连接`,
      yAxis: 1,
      opacity: 0.35,
      data: rows.map((row: any) => [
        Number(row.ts_minute) * 1000,
        Number(row.new_conns || 0),
      ]),
    } as Highcharts.SeriesOptionsType)
  }
  return {
    chart: { type: 'spline', backgroundColor: 'transparent', height: 240 },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: [
      { title: { text: '活跃连接' }, min: 0 },
      { title: { text: '新增连接' }, min: 0, opposite: true },
    ],
    tooltip: { shared: true },
    legend: { enabled: true },
    series,
  }
})

function getPath(path: string) {
  return path
    .split('.')
    .reduce(
      (obj: any, key) => (obj == null ? undefined : obj[key]),
      settings.value,
    )
}

function setPath(path: string, value: any) {
  if (!settings.value) return
  const parts = path.split('.')
  let obj = settings.value
  for (let i = 0; i < parts.length - 1; i++) {
    if (obj[parts[i]] == null || typeof obj[parts[i]] !== 'object') {
      obj[parts[i]] = {}
    }
    obj = obj[parts[i]]
  }
  obj[parts[parts.length - 1]] = value
}

function controlValue(c: ControlDef) {
  const value = getPath(c.path)
  return c.kind === 'toggle' ? !!value : value
}

function setControlValue(c: ControlDef, event: Event) {
  const target = event.target as HTMLInputElement
  if (c.kind === 'toggle') {
    setPath(c.path, !!target.checked)
    return
  }
  if (target.value === '') return
  const num = Number(target.value)
  if (!Number.isFinite(num)) return
  setPath(c.path, num)
}

function useRecommended(c: ControlDef) {
  setPath(c.path, c.recValue)
}

type StateKey = 'ok' | 'warn' | 'danger'

function controlState(c: ControlDef): StateKey {
  const value = getPath(c.path)
  if (c.kind === 'toggle') return value ? 'ok' : 'warn'
  const num = Number(value)
  if (!Number.isFinite(num) || num < (c.min ?? 0) || num > (c.max ?? 1e9)) {
    return 'danger'
  }
  if (c.path === 'resource.min_mem_available_mb' && res.value) {
    const avail = Number(res.value.mem_available_mb || 0)
    if (avail > 0 && num >= avail) return 'danger'
    if (avail > 0 && num > avail * 0.6) return 'warn'
  }
  if (num < (c.goodMin ?? c.min ?? 0) || num > (c.goodMax ?? c.max ?? 1e9)) {
    return 'warn'
  }
  return 'ok'
}

const stateMeta: Record<
  StateKey,
  { label: string; card: string; badge: string; dot: string }
> = {
  ok: {
    label: '正常',
    card: 'border-success/30 bg-success/5',
    badge: 'badge-success',
    dot: 'bg-success',
  },
  warn: {
    label: '需注意',
    card: 'border-warning/40 bg-warning/5',
    badge: 'badge-warning',
    dot: 'bg-warning',
  },
  danger: {
    label: '禁止',
    card: 'border-error/50 bg-error/5',
    badge: 'badge-error',
    dot: 'bg-error',
  },
}

const dangerCount = computed(
  () => controls.filter((c) => controlState(c) === 'danger').length,
)

const warnCount = computed(
  () => controls.filter((c) => controlState(c) === 'warn').length,
)

const diagTips = computed(() => {
  const tips: { level: StateKey; text: string }[] = []
  if (!res.value) return tips
  const tickAvg = Number(res.value.tick?.avg_ms || 0)
  if (tickAvg > 4000) {
    tips.push({
      level: 'warn',
      text: `每轮调度平均 ${Math.round(tickAvg)} ms 偏高，可把轮询间隔调到 90–120 秒、连接采样调到 30 秒，或把快照间隔调到 600 秒。`,
    })
  }
  const cpu = Number(res.value.cpu_pct_avg || 0)
  if (cpu > 10) {
    tips.push({
      level: 'warn',
      text: `调度进程平均 CPU ${cpu}% 偏高，建议先增大轮询/连接采样间隔，并避免过小补测间隔。`,
    })
  }
  if (dbPct(res.value) > 70) {
    tips.push({
      level: 'warn',
      text: `数据库已用 ${dbPct(res.value)}%，可适当缩短样本保留天数或调大数据库上限（确保磁盘足够）。`,
    })
  }
  const load = Number((res.value.loadavg || [])[0] || 0)
  const maxLoad = Number(getPath('resource.max_loadavg') || 0)
  if (load > 0 && maxLoad > 0 && load > maxLoad * 0.7) {
    tips.push({
      level: 'warn',
      text: `当前负载 ${load} 已接近资源保护上限 ${maxLoad}，继续升高会暂停测速/切换。`,
    })
  }
  return tips
})

const phaseLabels: Record<string, string> = {
  refresh: '刷新内核节点',
  connections: '连接采样',
  active_probe: '主动补测',
  hot_probe: '当前节点热探测',
  egress_probe: '出口代表探测',
  evaluate: '评分汇总',
  rules: '规则评估',
  snapshots: '快照/分组指标',
}

const phaseRows = computed(() => {
  const phases = res.value?.tick_phases || {}
  return Object.keys(phaseLabels)
    .filter((key) => phases[key])
    .map((key) => ({
      key,
      label: phaseLabels[key],
      last: Math.round(Number(phases[key].last_ms || 0)),
      avg: Math.round(Number(phases[key].avg_ms || 0)),
      max: Math.round(Number(phases[key].max_ms || 0)),
      count: Number(phases[key].count || 0),
    }))
})

const jobDefs = [
  { key: 'maintenance', label: '维护（清理/压缩）', interval: 300 },
  { key: 'egress_probe', label: '出口代表探测', interval: 420 },
  { key: 'hot_probe', label: '当前节点热探测', interval: 60 },
  { key: 'active_probe', label: '主动补测', interval: 60 },
  { key: 'snapshots', label: '节点评分快照', interval: 300 },
  { key: 'provider_sync', label: 'provider 全量同步', interval: 1800 },
  { key: 'group_metrics', label: '分组指标记录', interval: 300 },
]

const jobRows = computed(() =>
  jobDefs.map((def) => {
    const raw = res.value?.[def.key] || {}
    const running = !!raw.running
    const failed = raw.ok === false
    return {
      key: def.key,
      label: def.label,
      interval: def.interval,
      last_ms: raw.last_ms ?? null,
      last_ts: raw.last_ts ?? 0,
      error: raw.error || '',
      stateLabel: running
        ? '运行中'
        : failed
          ? '失败'
          : raw.last_ts
            ? '正常'
            : '未运行',
      badgeClass: running
        ? 'badge-info'
        : failed
          ? 'badge-error'
          : raw.last_ts
            ? 'badge-success'
            : 'badge-ghost',
    }
  }),
)

async function saveResourceSettings() {
  if (!settings.value) return
  if (dangerCount.value > 0) {
    toast.error('存在超出可设置范围的参数，请先改回范围内或点击“用建议值”')
    return
  }
  saving.value = true
  try {
    const s = settings.value
    const patch = {
      resource: {
        max_loadavg: Number(s.resource.max_loadavg),
        min_mem_available_mb: Number(s.resource.min_mem_available_mb),
      },
      sampling: {
        poll_seconds: Number(s.sampling.poll_seconds),
        connections_poll_seconds: Number(
          s.sampling.connections_poll_seconds ?? 15,
        ),
        snapshot_interval_sec: Number(s.sampling.snapshot_interval_sec ?? 300),
        stale_minutes: Number(s.sampling.stale_minutes ?? 10),
        active: {
          enabled: !!s.sampling.active?.enabled,
          min_interval_sec: Number(s.sampling.active?.min_interval_sec ?? 60),
          max_nodes: Number(s.sampling.active?.max_nodes ?? 20),
          idle_max_nodes: Number(s.sampling.active?.idle_max_nodes ?? 40),
          timeout_ms: Number(s.sampling.active?.timeout_ms ?? 5000),
        },
      },
      database: {
        max_mb: Number(s.database.max_mb ?? 300),
        samples_days: Number(s.database.samples_days ?? 7),
        snapshots_days: Number(s.database.snapshots_days ?? 3),
        decisions_days: Number(s.database.decisions_days ?? 30),
      },
    }
    settings.value = await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify(patch),
    })
    ensureSettings()
    window.dispatchEvent(new CustomEvent('router-ui-settings-updated'))
    toast.success('资源控制设置已保存，下轮调度生效')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

function applyRecommendedAll() {
  for (const c of controls) setPath(c.path, c.recValue)
  toast.success('已填入建议值（未保存）')
}

async function load() {
  loading.value = true
  try {
    const [resourceData, healthData, cfData] = await Promise.all([
      api('/api/resources'),
      api('/api/health/overview'),
      api('/api/cf/status').catch(() => null),
    ])
    res.value = resourceData
    health.value = healthData
    if (cfData) cfStatus.value = cfData
    loadCfCharts().catch(() => {})
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

async function loadProviders() {
  try {
    providers.value = (await api('/api/providers')) || []
  } catch {
    providers.value = []
  }
}

async function loadCfCharts(force = false) {
  if (!settings.value) return
  if (!force && Date.now() - lastCfChartsAt < 60000) return
  lastCfChartsAt = Date.now()
  const accounts = settings.value.cloudflare?.accounts || []
  const histMap: Record<string, any[]> = {}
  await Promise.all(
    accounts
      .filter((a: any) => a?.name)
      .map(async (acc: any) => {
        try {
          const data = await api(
            `/api/cf/history?account=${encodeURIComponent(acc.name)}&hours=30`,
          )
          histMap[acc.name] = data.history || []
        } catch {
          histMap[acc.name] = []
        }
      }),
  )
  cfHistory.value = histMap
  const provSet = new Set<string>()
  for (const acc of accounts) {
    for (const p of acc.providers || []) provSet.add(String(p))
  }
  for (const p of settings.value.connections?.load_penalty?.providers || []) {
    provSet.add(String(p))
  }
  const stats: Record<string, any> = {}
  await Promise.all(
    Array.from(provSet).map(async (prov) => {
      try {
        stats[prov] = await api(
          `/api/connections/stats?scope_type=provider&scope_name=${encodeURIComponent(prov)}&hours=1`,
        )
      } catch {
        stats[prov] = null
      }
    }),
  )
  connStats.value = stats
}

function fmtUptime(sec?: number | null) {
  if (sec == null) return '--'
  const s = Math.max(0, Math.floor(sec))
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (d) return `${d} 天 ${h} 小时 ${m} 分`
  if (h) return `${h} 小时 ${m} 分`
  return `${m} 分 ${s % 60} 秒`
}

async function downloadDiagnostic() {
  try {
    const data = await api('/api/diagnostic')
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: 'application/json;charset=utf-8',
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `router-ui-diagnostic-${new Date().toISOString().slice(0, 19)}.json`
    link.click()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

function pct(used?: number, total?: number) {
  if (!total) return 0
  return Math.round((Number(used || 0) / Number(total)) * 100)
}

const dbPct = (data: any) => {
  const db = data?.db
  if (!db || !db.max_mb) return 0
  return Math.min(
    100,
    Math.round((Number(db.size_mb || 0) / Number(db.max_mb)) * 100),
  )
}

function onSettingsUpdated() {
  loadSettings()
}

onMounted(() => {
  load()
  loadSettings()
  loadProviders()
  window.addEventListener('router-ui-settings-updated', onSettingsUpdated)
  timer = setInterval(load, 10000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  window.removeEventListener('router-ui-settings-updated', onSettingsUpdated)
})
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2 text-xs">
      <button class="btn btn-ghost btn-sm" :disabled="loading" @click="load">
        <IconRefresh class="h-4 w-4" />刷新
      </button>
      <span class="text-base-content/50">
        每 10 秒自动刷新；数据来自路由器的 /proc 与文件系统统计。
      </span>
    </div>

    <div
      v-if="!res"
      class="rounded-2xl border border-dashed border-base-content/15 p-8 text-center text-sm text-base-content/50"
    >
      正在读取资源数据…
    </div>

    <template v-else>
      <div
        v-if="health"
        class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
      >
        <div class="mb-2 flex flex-wrap items-center gap-2">
          <span class="text-sm font-medium">运行健康</span>
          <span class="badge badge-ghost badge-xs">
            本地代理 {{ health.agent_version }}
          </span>
          <span class="badge badge-ghost badge-xs">
            配置 v{{ health.config_version }}
          </span>
          <span
            class="badge badge-xs"
            :class="health.mihomo_ok ? 'badge-success' : 'badge-error'"
          >
            {{ health.mihomo_ok ? '内核已连接' : '内核未连接' }}
          </span>
          <span
            v-if="health.last_error"
            class="badge badge-xs badge-error"
            :title="health.last_error"
          >
            最近错误：{{ health.last_error }}
          </span>
          <button class="btn btn-ghost btn-xs" @click="downloadDiagnostic">
            下载诊断包
          </button>
        </div>
        <div class="flex flex-wrap gap-x-4 gap-y-1 text-base-content/60">
          <span>模式 {{ health.mode }}</span>
          <span>评分方案 {{ health.scoring_plan }}</span>
          <span>启动 {{ fmtTime(health.started_at) }}</span>
          <span>上次 tick {{ fmtTime(health.last_tick) }}</span>
          <span v-if="health.active_probe">
            上次补测 {{ fmtTime(health.active_probe.last_ts) }} ·
            {{ health.active_probe.note || '--' }}
          </span>
          <span>
            数据库 {{ health.db?.size_mb ?? '--' }} MB /
            {{ health.db?.max_mb ?? '--' }}
            MB
          </span>
          <span v-if="health.db?.last_prune">
            上次清理 {{ fmtTime(health.db.last_prune.ts) }}，删除样本
            {{ health.db.last_prune.deleted?.samples ?? 0 }} 条
          </span>
          <span>
            组 {{ health.counts?.groups ?? '--' }} · 提供商
            {{ health.counts?.providers ?? '--' }} · 节点
            {{ health.counts?.nodes ?? '--' }} · 规则
            {{ health.counts?.rules ?? '--' }}
          </span>
        </div>
      </div>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">调度进程内存</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ res.rss_mb ?? '--' }} MB
          </div>
          <div class="text-xs text-base-content/50">
            虚拟内存 {{ res.vmsize_mb ?? '--' }} MB · 线程
            {{ res.threads ?? '--' }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">调度进程 CPU</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ res.cpu_pct_avg ?? '--' }}%
          </div>
          <div class="text-xs text-base-content/50">
            累计 CPU {{ res.cpu_seconds ?? '--' }} 秒 · 已运行
            {{ fmtUptime(res.uptime_sec) }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">路由器负载</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ (res.loadavg || [])[0] ?? '--' }}
          </div>
          <div class="text-xs text-base-content/50">
            1/5/15 分钟：{{ (res.loadavg || []).join(' / ') || '--' }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">路由器可用内存</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ res.mem_available_mb ?? '--' }} MB
          </div>
          <div class="text-xs text-base-content/50">
            总内存 {{ res.mem_total_mb ?? '--' }} MB · 已用
            {{
              pct(
                (res.mem_total_mb || 0) - (res.mem_available_mb || 0),
                res.mem_total_mb,
              )
            }}%
          </div>
        </div>
      </div>

      <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">
            每轮调度耗时（最近 2 小时）
          </div>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div class="rounded-xl bg-base-100/50 p-2">
              <div class="text-base-content/50">最近一轮</div>
              <div class="mt-1 text-lg font-semibold">
                {{ res.tick?.last_ms ?? '--' }} ms
              </div>
            </div>
            <div class="rounded-xl bg-base-100/50 p-2">
              <div class="text-base-content/50">平均</div>
              <div class="mt-1 text-lg font-semibold">
                {{ res.tick?.avg_ms ?? '--' }} ms
              </div>
            </div>
            <div class="rounded-xl bg-base-100/50 p-2">
              <div class="text-base-content/50">最大</div>
              <div class="mt-1 text-lg font-semibold">
                {{ res.tick?.max_ms ?? '--' }} ms
              </div>
            </div>
          </div>
          <div class="mt-2 text-xs text-base-content/50">
            共 {{ res.tick?.count ?? 0 }} 轮样本；正常每 60 秒一轮。
          </div>
        </div>

        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">数据库</div>
          <div class="text-xs text-base-content/50">
            路径：<span class="break-all">{{ res.db?.path || '--' }}</span>
          </div>
          <div class="mt-2 flex items-center justify-between text-xs">
            <span
              >{{ res.db?.size_mb ?? '--' }} MB / 上限
              {{ res.db?.max_mb ?? '--' }} MB</span
            >
            <span>{{ dbPct(res) }}%</span>
          </div>
          <div class="mt-1 h-2 w-full overflow-hidden rounded bg-base-300">
            <div
              class="h-2 rounded"
              :class="
                dbPct(res) >= 90
                  ? 'bg-error'
                  : dbPct(res) >= 70
                    ? 'bg-warning'
                    : 'bg-success'
              "
              :style="{ width: `${dbPct(res)}%` }"
            ></div>
          </div>
          <div class="mt-2 flex flex-wrap items-center gap-2 text-xs">
            <span
              class="badge badge-xs"
              :class="res.paused ? 'badge-warning' : 'badge-success'"
            >
              {{ res.paused ? '调度已暂停' : '调度运行中' }}
            </span>
            <span
              class="badge badge-xs"
              :class="res.resource_paused ? 'badge-warning' : 'badge-ghost'"
            >
              {{
                res.resource_paused
                  ? '资源保护已暂停测速/切换'
                  : '资源保护未触发'
              }}
            </span>
          </div>
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 flex items-center justify-between text-sm font-medium">
          <span>调度分段耗时（最近 2 小时）</span>
          <span class="text-xs text-base-content/50">单位 ms</span>
        </div>
        <div v-if="phaseRows.length" class="overflow-x-auto">
          <table class="table table-xs">
            <thead>
              <tr>
                <th>阶段</th>
                <th>最近</th>
                <th>平均</th>
                <th>最大</th>
                <th>样本</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in phaseRows" :key="p.key">
                <td>{{ p.label }}</td>
                <td>{{ p.last }} ms</td>
                <td>{{ p.avg }} ms</td>
                <td>{{ p.max }} ms</td>
                <td>{{ p.count }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="text-xs text-base-content/50">
          暂无可用的分段数据（需要至少一轮 tick）。
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 flex items-center justify-between text-sm font-medium">
          <span>后台任务状态</span>
          <span class="text-xs text-base-content/50">
            已移出 tick 的重动作，单飞运行
          </span>
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
          <div
            v-for="job in jobRows"
            :key="job.key"
            class="rounded-xl bg-base-100/50 p-3 text-xs"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="font-medium">{{ job.label }}</span>
              <span class="badge badge-xs" :class="job.badgeClass">
                {{ job.stateLabel }}
              </span>
            </div>
            <div class="mt-1 text-base-content/60">
              最近耗时 {{ job.last_ms ?? '--' }} ms · 约每 {{ job.interval }} 秒
            </div>
            <div class="text-base-content/50">
              最近运行 {{ job.last_ts ? fmtTime(job.last_ts) : '--' }}
            </div>
            <div v-if="job.error" class="mt-1 break-all text-error">
              {{ job.error }}
            </div>
          </div>
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 text-sm font-medium">磁盘占用</div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div
            v-for="(disk, key) in res.disk || {}"
            :key="key"
            class="rounded-xl bg-base-100/50 p-3"
          >
            <div class="flex items-center justify-between text-xs">
              <span class="font-medium">
                {{
                  key === 'opt'
                    ? '/opt'
                    : key === 'root'
                      ? '/（根/overlay）'
                      : '数据库所在分区'
                }}
              </span>
              <span class="text-base-content/50">{{ disk?.path || '--' }}</span>
            </div>
            <div v-if="disk?.error" class="mt-1 text-xs text-error">
              {{ disk.error }}
            </div>
            <template v-else>
              <div class="mt-2 text-xs text-base-content/60">
                可用 {{ disk.free_gb ?? '--' }} GB / 共
                {{ disk.total_gb ?? '--' }} GB
              </div>
              <div class="mt-1 h-2 w-full overflow-hidden rounded bg-base-300">
                <div
                  class="h-2 rounded bg-info"
                  :style="{ width: `${pct(disk.used_gb, disk.total_gb)}%` }"
                ></div>
              </div>
              <div class="mt-1 text-[11px] text-base-content/50">
                已用 {{ disk.used_gb ?? '--' }} GB（{{
                  pct(disk.used_gb, disk.total_gb)
                }}%）
              </div>
            </template>
          </div>
        </div>
      </div>

      <div
        class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
      >
        <div class="mb-3 flex flex-wrap items-center gap-2">
          <span class="text-sm font-medium">CF 账户与连接负载</span>
          <span class="badge badge-ghost badge-xs">
            轮询 {{ settings?.cloudflare?.poll_seconds ?? 300 }} 秒 · 失败重试
            {{ settings?.cloudflare?.retry_times ?? 3 }} 次
          </span>
          <button
            class="btn btn-primary btn-sm"
            :disabled="cfSaving || !settings"
            @click="saveCfSettings"
          >
            {{ cfSaving ? '保存/刷新中…' : '保存 CF 与负载设置' }}
          </button>
          <button
            class="btn btn-ghost btn-sm"
            :disabled="cfSaving"
            @click="refreshCf"
          >
            立即刷新 CF
          </button>
          <button
            class="btn btn-ghost btn-sm"
            :disabled="!settings"
            @click="addCfAccount"
          >
            添加 CF 账户
          </button>
          <span class="text-base-content/40">
            账户总量按 UTC 00:00（北京时间 08:00）重置；超过 15
            分钟未刷新视为陈旧，不触发额度规则。
          </span>
        </div>

        <div v-if="!settings" class="text-base-content/50">正在读取设置…</div>
        <template v-else>
          <div class="mb-3 flex flex-wrap items-center gap-3">
            <label class="flex items-center gap-1">
              <input
                v-model="settings.cloudflare.enabled"
                type="checkbox"
                class="toggle toggle-success toggle-xs"
              />
              启用 CF 统计轮询
            </label>
            <label class="flex items-center gap-1">
              轮询间隔（秒）
              <input
                v-model.number="settings.cloudflare.poll_seconds"
                type="number"
                class="input-bordered input w-20 input-xs"
                min="60"
                max="3600"
              />
            </label>
            <label class="flex items-center gap-1">
              陈旧阈值（分钟）
              <input
                v-model.number="settings.cloudflare.stale_minutes"
                type="number"
                class="input-bordered input w-16 input-xs"
                min="5"
                max="120"
              />
            </label>
            <label class="flex items-center gap-1">
              每日额度
              <input
                v-model.number="settings.cloudflare.daily_limit"
                type="number"
                class="input-bordered input w-24 input-xs"
                min="1"
              />
            </label>
            <label class="flex items-center gap-1">
              重试次数
              <input
                v-model.number="settings.cloudflare.retry_times"
                type="number"
                class="input-bordered input w-14 input-xs"
                min="0"
                max="10"
              />
            </label>
            <label class="flex items-center gap-1">
              超时（秒）
              <input
                v-model.number="settings.cloudflare.timeout_sec"
                type="number"
                class="input-bordered input w-14 input-xs"
                min="3"
                max="60"
              />
            </label>
          </div>

          <div
            v-if="!settings.cloudflare.accounts.length"
            class="mb-3 rounded-xl border border-dashed border-base-content/15 p-3 text-base-content/50"
          >
            还没有 CF 账户。点击“添加 CF 账户”，填写名称、Account ID、只读 API
            Token，并勾选绑定的代理提供商（例如 cf456）。
          </div>

          <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div
              v-for="(acc, idx) in settings.cloudflare.accounts"
              :key="`${idx}-${acc.name}`"
              class="rounded-2xl border p-3"
              :class="cfStatusMeta(cfStatusFor(acc)?.status).card"
            >
              <div class="mb-2 flex flex-wrap items-center gap-2">
                <span class="font-medium">
                  CF 账户 {{ idx + 1 }}
                  <template v-if="acc.name"> · {{ acc.name }}</template>
                </span>
                <span
                  class="badge badge-xs"
                  :class="cfStatusMeta(cfStatusFor(acc)?.status).badge"
                >
                  {{ cfStatusMeta(cfStatusFor(acc)?.status).label }}
                </span>
                <span
                  v-if="cfStatusFor(acc)?.token_configured"
                  class="badge badge-ghost badge-xs"
                >
                  Token 已配置
                </span>
                <button
                  class="btn ml-auto btn-ghost btn-xs"
                  :disabled="cfBusy[idx]"
                  @click="testCfAccount(acc, idx)"
                >
                  {{ cfBusy[idx] ? '测试中…' : '测试只读连接' }}
                </button>
                <button
                  class="btn btn-ghost text-error btn-xs"
                  @click="removeCfAccount(idx)"
                >
                  删除
                </button>
              </div>

              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <label class="flex flex-col gap-1">
                  名称（与提供商对应，例如 cf456）
                  <input
                    v-model="acc.name"
                    class="input-bordered input input-xs"
                    placeholder="cf456"
                  />
                </label>
                <label class="flex flex-col gap-1">
                  Account ID
                  <input
                    v-model="acc.account_id"
                    class="input-bordered input input-xs"
                    placeholder="Cloudflare Account ID"
                  />
                </label>
                <label class="flex flex-col gap-1 sm:col-span-2">
                  只读 API Token
                  <input
                    v-model="acc.api_token"
                    type="password"
                    class="input-bordered input input-xs"
                    :placeholder="
                      tokenConfigured(acc)
                        ? '已配置，留空不修改'
                        : '粘贴只读 API Token'
                    "
                  />
                </label>
                <label class="flex items-center gap-1">
                  每日额度
                  <input
                    v-model.number="acc.daily_limit"
                    type="number"
                    class="input-bordered input w-24 input-xs"
                    min="1"
                  />
                </label>
                <label class="flex items-center gap-1">
                  <input
                    v-model="acc.enabled"
                    type="checkbox"
                    class="toggle toggle-success toggle-xs"
                  />
                  启用此账户
                </label>
              </div>

              <div class="mt-2">
                <div class="mb-1 text-base-content/50">
                  绑定代理提供商（账户总量归到这些提供商；策略组/集合自动推导）
                </div>
                <div class="flex flex-wrap gap-2">
                  <label
                    v-for="p in providers"
                    :key="`${idx}-prov-${p.name}`"
                    class="flex cursor-pointer items-center gap-1 rounded-lg border border-base-content/10 px-2 py-1"
                  >
                    <input
                      type="checkbox"
                      class="checkbox checkbox-xs"
                      :checked="acc.providers.includes(p.name)"
                      @change="toggleList(acc.providers, p.name)"
                    />
                    <span>{{ p.name }}</span>
                  </label>
                </div>
              </div>

              <div
                v-if="cfStatusFor(acc)"
                class="mt-3 rounded-xl bg-base-100/40 p-2"
              >
                <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <span>
                    今日请求
                    <b>{{ cfStatusFor(acc).requests }}</b>
                    / {{ cfStatusFor(acc).daily_limit }}
                  </span>
                  <span>
                    已用 <b>{{ cfStatusFor(acc).used_pct }}%</b>
                  </span>
                  <span>
                    剩余
                    <b>{{ cfStatusFor(acc).remaining_pct }}%</b>
                  </span>
                  <span>
                    错误 {{ cfStatusFor(acc).errors }} · 子请求
                    {{ cfStatusFor(acc).subrequests }}
                  </span>
                </div>
                <div
                  class="mt-1 h-2 w-full overflow-hidden rounded bg-base-300"
                >
                  <div
                    class="h-2 rounded"
                    :class="
                      cfStatusFor(acc).used_pct >= 80
                        ? 'bg-error'
                        : cfStatusFor(acc).used_pct >= 60
                          ? 'bg-warning'
                          : 'bg-success'
                    "
                    :style="{
                      width: `${Math.min(100, Number(cfStatusFor(acc).used_pct || 0))}%`,
                    }"
                  ></div>
                </div>
                <div
                  class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-base-content/50"
                >
                  <span>
                    最近成功 {{ fmtTime(cfStatusFor(acc).last_success_at) }}
                    <span v-if="cfStatusFor(acc).age_sec != null">
                      （{{ cfStatusFor(acc).age_sec }} 秒前）
                    </span>
                  </span>
                  <span v-if="cfStatusFor(acc).fetched_at">
                    刷新 {{ fmtTime(cfStatusFor(acc).fetched_at) }}
                  </span>
                  <span v-if="cfStatusFor(acc).consecutive_failures">
                    连续失败 {{ cfStatusFor(acc).consecutive_failures }} 次
                  </span>
                  <span>
                    重置 {{ fmtTime(cfStatusFor(acc).reset_at) }}（UTC 00:00 /
                    北京时间 08:00）
                  </span>
                </div>
                <div
                  v-if="cfStatusFor(acc).last_error"
                  class="mt-1 break-all text-error"
                >
                  最近错误：{{ cfStatusFor(acc).last_error }}
                </div>
              </div>

              <div
                v-if="cfTestResults[idx]"
                class="mt-2 rounded-xl border p-2"
                :class="
                  cfTestResults[idx].ok
                    ? 'border-success/40 bg-success/5'
                    : 'border-error/40 bg-error/5'
                "
              >
                <template v-if="cfTestResults[idx].ok">
                  测试成功：今日 {{ cfTestResults[idx].requests }} 请求，错误
                  {{ cfTestResults[idx].errors }}，已用
                  {{ cfTestResults[idx].used_pct }}%，剩余
                  {{ cfTestResults[idx].remaining_pct }}%（重试
                  {{ cfTestResults[idx].retry_count }} 次）
                </template>
                <template v-else>
                  测试失败：{{
                    cfTestResults[idx].error || cfTestResults[idx].status
                  }}
                </template>
              </div>
            </div>
          </div>

          <div class="mt-4 grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div
              class="rounded-2xl border border-base-content/10 bg-base-100/30 p-3"
            >
              <div class="mb-2 font-medium">CF 今日请求数曲线</div>
              <ChartBox
                v-if="cfRequestOptions.series?.length"
                :options="cfRequestOptions"
                :height="220"
              />
              <div v-else class="py-6 text-center text-base-content/40">
                保存账户并刷新后显示曲线
              </div>
            </div>
            <div
              class="rounded-2xl border border-base-content/10 bg-base-100/30 p-3"
            >
              <div class="mb-2 font-medium">
                CF 提供商连接负载（最近 1 小时）
              </div>
              <div
                v-if="settings.connections.load_penalty.providers.length"
                class="mb-2 flex flex-wrap gap-x-3 gap-y-1 text-base-content/60"
              >
                <span
                  v-for="p in settings.connections.load_penalty.providers"
                  :key="`cs-${p}`"
                >
                  {{ p }}：活跃 {{ connStats[p]?.current?.active ?? '--' }} · 5
                  分钟平均 {{ connStats[p]?.current?.avg_5m ?? '--' }} · 新增
                  {{ connStats[p]?.current?.new_5m ?? '--' }}
                </span>
              </div>
              <ChartBox
                v-if="cfConnectionOptions.series?.length"
                :options="cfConnectionOptions"
                :height="240"
              />
              <div v-else class="py-6 text-center text-base-content/40">
                等待连接采样（每 15 秒一次）
              </div>
            </div>
          </div>

          <div
            class="mt-4 rounded-2xl border border-base-content/10 bg-base-100/30 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2 font-medium">
              CF 各时间段请求数（每 10 分钟增量）
              <span class="text-[11px] font-normal text-base-content/50">
                柱越高表示该时间段请求越集中；跨天重置时按当天当前请求数计算。
              </span>
            </div>
            <ChartBox
              v-if="cfRequestDeltaOptions.series?.length"
              :options="cfRequestDeltaOptions"
              :height="250"
            />
            <div v-else class="py-6 text-center text-base-content/40">
              保存账户并刷新后显示各时间段请求数
            </div>
          </div>

          <div
            class="mt-4 rounded-2xl border border-base-content/10 bg-base-100/30 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="font-medium">连接负载惩罚</span>
              <label class="flex cursor-pointer items-center gap-1">
                <input
                  v-model="settings.connections.load_penalty.enabled"
                  type="checkbox"
                  class="toggle toggle-success toggle-xs"
                />
                启用（可关闭）
              </label>
              <span class="text-base-content/40">
                只在推荐/排序时临时扣分，不改基础评分和历史记录；默认只对下面勾选的
                CF 提供商生效。
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-3">
              <label class="flex items-center gap-1">
                起始连接数
                <input
                  v-model.number="
                    settings.connections.load_penalty.start_connections
                  "
                  type="number"
                  class="input-bordered input w-20 input-xs"
                  min="1"
                />
              </label>
              <label class="flex items-center gap-1">
                最大扣分（分）
                <input
                  v-model.number="settings.connections.load_penalty.max_penalty"
                  type="number"
                  class="input-bordered input w-16 input-xs"
                  min="0"
                  max="100"
                />
              </label>
              <span class="text-base-content/50">
                计算公式：超过起始值后按 (活跃连接 − 起始) ÷ 起始 × 最大扣分
                线性扣分，封顶最大扣分
              </span>
            </div>
            <div class="mt-2 flex flex-wrap gap-2">
              <label
                v-for="p in providers"
                :key="`lp-${p.name}`"
                class="flex cursor-pointer items-center gap-1 rounded-lg border border-base-content/10 px-2 py-1"
              >
                <input
                  type="checkbox"
                  class="checkbox checkbox-xs"
                  :checked="
                    settings.connections.load_penalty.providers.includes(p.name)
                  "
                  @change="
                    toggleList(
                      settings.connections.load_penalty.providers,
                      p.name,
                    )
                  "
                />
                <span>{{ p.name }}</span>
              </label>
            </div>
          </div>
        </template>
      </div>

      <div
        class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
      >
        <div class="mb-2 flex flex-wrap items-center gap-2">
          <span class="text-sm font-medium">资源控制与优化设置</span>
          <span class="badge badge-ghost badge-xs">
            正常 {{ controls.length - warnCount - dangerCount }} · 注意
            {{ warnCount }} · 禁止 {{ dangerCount }}
          </span>
          <button
            class="btn btn-primary btn-sm"
            :disabled="saving || !settings"
            @click="saveResourceSettings"
          >
            {{ saving ? '保存中…' : '保存资源设置' }}
          </button>
          <button
            class="btn btn-ghost btn-sm"
            :disabled="saving || !settings"
            @click="applyRecommendedAll"
          >
            全部用建议值
          </button>
          <button
            class="btn btn-ghost btn-sm"
            :disabled="saving || !settings"
            @click="loadSettings"
          >
            重新读取
          </button>
          <span class="text-base-content/40">
            红色“禁止”值无法保存（后端也会拒绝）；改动会影响调度频率、流量精度、数据库和资源保护。
          </span>
        </div>

        <div
          v-for="tip in diagTips"
          :key="tip.text"
          class="mb-2 rounded-xl border px-3 py-2"
          :class="
            tip.level === 'danger'
              ? 'border-error/40 bg-error/5 text-error'
              : 'border-warning/40 bg-warning/5 text-warning'
          "
        >
          {{ tip.text }}
        </div>

        <div
          v-if="!settings"
          class="rounded-xl border border-dashed border-base-content/15 p-4 text-center text-base-content/50"
        >
          正在读取资源设置…
        </div>
        <div v-else class="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <div
            v-for="c in controls"
            :key="c.path"
            class="rounded-2xl border p-3"
            :class="stateMeta[controlState(c)].card"
          >
            <div class="flex flex-wrap items-center gap-2">
              <span
                class="inline-block size-2 rounded-full"
                :class="stateMeta[controlState(c)].dot"
              ></span>
              <span class="font-medium">{{ c.label }}</span>
              <span
                class="badge badge-xs"
                :class="stateMeta[controlState(c)].badge"
              >
                {{ stateMeta[controlState(c)].label }}
              </span>
              <span class="ml-auto text-base-content/45">
                建议 {{ c.recText }}{{ c.unit ? ` ${c.unit}` : '' }}
              </span>
            </div>

            <div class="mt-2 flex flex-wrap items-center gap-2">
              <template v-if="c.kind === 'toggle'">
                <input
                  type="checkbox"
                  class="toggle toggle-sm toggle-success"
                  :checked="controlValue(c)"
                  @change="setControlValue(c, $event)"
                />
                <span class="text-base-content/60">
                  {{ controlValue(c) ? '已开启' : '已关闭' }}
                </span>
              </template>
              <template v-else>
                <input
                  type="number"
                  class="input-bordered input w-24 input-sm"
                  :value="controlValue(c)"
                  :min="c.min"
                  :max="c.max"
                  :step="c.step || 1"
                  @input="setControlValue(c, $event)"
                />
                <span class="text-base-content/60">{{ c.unit }}</span>
                <span class="text-base-content/40">
                  可设置范围 {{ c.min }}–{{ c.max }}（校验上下限）
                </span>
              </template>
              <button class="btn btn-ghost btn-xs" @click="useRecommended(c)">
                用建议值
              </button>
            </div>

            <div class="mt-2 text-base-content/60">{{ c.desc }}</div>
            <div class="mt-1 text-base-content/70">
              <span class="text-base-content/45">修改影响：</span>
              {{ c.impact }}
            </div>
            <div
              class="mt-1"
              :class="
                controlState(c) === 'danger'
                  ? 'text-error'
                  : 'text-base-content/50'
              "
            >
              <span class="text-base-content/45">禁止/风险：</span>
              {{ c.bad }}
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
