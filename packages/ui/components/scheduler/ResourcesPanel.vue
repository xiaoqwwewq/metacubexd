<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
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
const loading = ref(false)
const saving = ref(false)
let timer: ReturnType<typeof setInterval> | null = null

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
    bad: '禁止 <1.0；长期 >4.0 基本失去保护，建议不超过 3.0。',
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
}

async function loadSettings() {
  try {
    settings.value = await api('/api/settings')
    ensureSettings()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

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

async function saveResourceSettings() {
  if (!settings.value) return
  if (dangerCount.value > 0) {
    toast.error('存在“禁止”状态的参数，请先改成安全范围或点击“用建议值”')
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
    const [resourceData, healthData] = await Promise.all([
      api('/api/resources'),
      api('/api/health/overview'),
    ])
    res.value = resourceData
    health.value = healthData
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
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
                  安全范围 {{ c.min }}–{{ c.max }}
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
