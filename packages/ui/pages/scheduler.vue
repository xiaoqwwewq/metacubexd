<script setup lang="ts">
import type Highcharts from 'highcharts'
import {
  IconAlertTriangle,
  IconArrowDown,
  IconArrowUp,
  IconCheck,
  IconPlayerPlay,
  IconPlus,
  IconRefresh,
  IconTrash,
} from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import ChartBox from '~/components/scheduler/ChartBox.vue'
import ConditionNode from '~/components/scheduler/ConditionNode.vue'
import LatencyHeatmap from '~/components/scheduler/LatencyHeatmap.vue'
import OverviewPanel from '~/components/scheduler/OverviewPanel.vue'
import RecommendPanel from '~/components/scheduler/RecommendPanel.vue'
import ResearchPanel from '~/components/scheduler/ResearchPanel.vue'
import ResourcesPanel from '~/components/scheduler/ResourcesPanel.vue'
import RuleBuilder from '~/components/scheduler/RuleBuilder.vue'
import SetsPanel from '~/components/scheduler/SetsPanel.vue'
import TrafficPanel from '~/components/scheduler/TrafficPanel.vue'

defineOptions({ name: 'SchedulerPage' })
useHead({ title: '智能调度' })

interface Metric {
  key: string
  label: string
  unit: string
}
interface Operator {
  key: string
  label: string
}
interface RuleAction {
  type: 'switch' | 'alert'
  group?: string
  to?: string
}
interface Rule {
  name: string
  enabled: boolean
  group?: string
  provider?: string
  condition: Record<string, any>
  action: RuleAction
}
interface GroupInfo {
  name: string
  type?: string
  now?: string
  score?: number | null
  target?: string | null
  path?: string[]
  qualified_count?: number
  frozen_until?: number | null
  last_manual_switch_at?: number | null
  last_switch_at?: number | null
  direct_groups?: string[]
  candidates?: string[]
  fallback_group?: string
  pool_active?: boolean
  pool_members?: string[]
  rule_controlled?: boolean
  current_in_pool?: boolean
  pool_unavailable?: boolean
}
interface Decision {
  id: number
  ts: number
  mode: string
  group_name: string
  from_node?: string
  to_node?: string
  reason?: string
  detail?: Record<string, any>
}
interface ProviderInfo {
  name: string
  vehicleType?: string
  nodes?: number
  updated_at?: string
  manual?: Record<string, any>
}
interface TestResult {
  name?: string
  matched: boolean
  metrics: Record<string, number | string | null>
}
interface Status {
  mode: string
  mihomo_ok: boolean
  version?: string
  last_tick?: number
  last_error?: string
  last_rule_hit?: string | null
  resource_paused?: boolean
  resource?: { loadavg?: number; mem_available_mb?: number }
  dry_run?: { active: boolean; until?: number | null }
  freeze?: { enabled: boolean; hours: number }
  active_probe?: { enabled?: boolean; last_ts?: number; note?: string }
  counts?: Record<string, number>
}

const agentBase = computed(() => {
  if (typeof window === 'undefined') return ''
  if (window.location.port === '51890') return window.location.origin
  return `${window.location.protocol}//${window.location.hostname}:51890`
})

async function api(path: string, options: RequestInit = {}) {
  const res = await fetch(agentBase.value + path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  const text = await res.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = text
  }
  if (!res.ok) {
    throw new Error(data?.error || `HTTP ${res.status}`)
  }
  return data
}

const status = ref<Status | null>(null)
const groups = ref<GroupInfo[]>([])
const decisions = ref<Decision[]>([])
const logScope = ref<'all' | 'enabled' | 'disabled' | 'selected'>('all')
const logModeFilter = ref('all')
const logSearch = ref('')
const logSelectedGroups = ref<string[]>([])
let prefsReady = false
let prefsTimer: ReturnType<typeof setTimeout> | null = null
const prefsLogs = computed(() => ({
  scope: logScope.value,
  mode: logModeFilter.value,
  search: logSearch.value,
  groups: logSelectedGroups.value,
}))

function saveUiPrefs(patch: Record<string, any>) {
  if (!prefsReady) return
  if (prefsTimer) clearTimeout(prefsTimer)
  prefsTimer = setTimeout(async () => {
    try {
      const res = await api('/api/settings', {
        method: 'POST',
        body: JSON.stringify({ ui_prefs: patch }),
      })
      if (settings.value && res?.ui_prefs) {
        settings.value.ui_prefs = res.ui_prefs
      }
    } catch {
      // preferences are non-critical; keep the local value
    }
  }, 300)
}

function applyUiPrefs() {
  const prefs = settings.value?.ui_prefs || {}
  const validTabs = [
    'status',
    'recommend',
    'research',
    'resources',
    'overview',
    'charts',
    'rules2',
    'rules',
    'sets',
    'traffic',
    'settings',
    'logs',
  ]
  if (validTabs.includes(prefs.active_tab)) {
    activeTab.value = prefs.active_tab
  }
  const logs = prefs.logs || {}
  logScope.value = ['all', 'enabled', 'disabled', 'selected'].includes(
    logs.scope,
  )
    ? logs.scope
    : 'all'
  logModeFilter.value = logs.mode || 'all'
  logSearch.value = logs.search || ''
  logSelectedGroups.value = Array.isArray(logs.groups) ? logs.groups : []
  prefsReady = true
}
const providers = ref<ProviderInfo[]>([])
const settings = ref<any>(null)
const storage = ref<any>(null)
const healthOverview = ref<any>(null)
const dbStats = ref<any>(null)
const exportGroups = ref<string[]>([])
const exportProviders = ref<string[]>([])
const configFileInput = ref<HTMLInputElement | null>(null)
const rules = ref<Rule[]>([])
const metrics = ref<Metric[]>([])
const operators = ref<Operator[]>([])
const groupNames = ref<string[]>([])
const testResults = ref<TestResult[]>([])
const error = ref('')
const saving = ref(false)
const activeTab = ref<
  | 'status'
  | 'recommend'
  | 'research'
  | 'resources'
  | 'overview'
  | 'charts'
  | 'rules2'
  | 'rules'
  | 'sets'
  | 'traffic'
  | 'settings'
  | 'logs'
>('status')
const tabs = [
  { key: 'status', label: '状态' },
  { key: 'recommend', label: '推荐' },
  { key: 'research', label: '研究' },
  { key: 'resources', label: '资源' },
  { key: 'overview', label: '总览' },
  { key: 'charts', label: '图表' },
  { key: 'rules2', label: '规则画布' },
  { key: 'sets', label: '集合' },
  { key: 'traffic', label: '流量额度' },
  { key: 'settings', label: '设置' },
  { key: 'logs', label: '日志' },
] as const
let timer: ReturnType<typeof setInterval> | null = null

function setTab(key: (typeof tabs)[number]['key']) {
  activeTab.value = key
  saveUiPrefs({ active_tab: key })
}

watch(prefsLogs, (value) => {
  saveUiPrefs({ logs: { ...value } })
})

const modeLabel = (mode?: string) =>
  ({ off: '关闭', recommend: '只推荐', switch: '自动切换' })[mode || ''] ||
  mode ||
  '--'

const scoreClass = (score?: number | null) => {
  if (score == null) return 'text-base-content/40'
  if (score >= 80) return 'text-success'
  if (score >= 65) return 'text-warning'
  return 'text-error'
}

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  const d = new Date(ts * 1000)
  return d.toLocaleString('zh-CN', { hour12: false })
}

function ruleOf(d: Decision) {
  const detail = d.detail || {}
  if (detail.rule) {
    return {
      name: String(detail.rule),
      priority: detail.priority ? Number(detail.priority) : null,
    }
  }
  const match = /^rule(?:_global|_alert|_pause)?:(.+)$/.exec(d.reason || '')
  return match ? { name: match[1]!, priority: null } : null
}

const normalizedWeights = computed(() => {
  const weights = settings.value?.scoring?.weights
  if (!weights) return { latency: 0, stability: 0, successRate: 0 }
  const total =
    Number(weights.latency) +
    Number(weights.stability) +
    Number(weights.successRate)
  if (!total) return { latency: 0, stability: 0, successRate: 0 }
  return {
    latency: Math.round((Number(weights.latency) / total) * 1000) / 10,
    stability: Math.round((Number(weights.stability) / total) * 1000) / 10,
    successRate: Math.round((Number(weights.successRate) / total) * 1000) / 10,
  }
})

const frozenGroups = computed(() =>
  groups.value.filter(
    (g) => g.frozen_until && g.frozen_until * 1000 > Date.now(),
  ),
)

const poolGroups = computed(() =>
  groups.value.filter(
    (g) => g.name !== 'GLOBAL' && (g.direct_groups?.length || 0) > 0,
  ),
)

const actionTargets = computed(() =>
  ['best_leaf', 'best_child', ...groupNames.value.map((n) => `group:${n}`)].map(
    (value) => ({
      value,
      label:
        value === 'best_leaf'
          ? '最佳节点'
          : value === 'best_child'
            ? '最佳子组'
            : `指定组：${value.replace('group:', '')}`,
    }),
  ),
)

const targetGroupNames = computed(() =>
  groupNames.value.filter((name) => name !== 'GLOBAL'),
)

async function loadStatus() {
  status.value = await api('/api/status')
}

async function loadGroups() {
  groups.value = await api('/api/groups')
}

async function loadDecisions() {
  decisions.value = await api('/api/decisions?limit=300')
}

const enabledGroupSet = computed(() => {
  const set = new Set<string>()
  if (settings.value?.manage_all_groups) {
    for (const g of groups.value || []) {
      if (g.name !== 'GLOBAL') set.add(g.name)
    }
  }
  for (const [name, profile] of Object.entries(settings.value?.groups || {})) {
    if ((profile as any)?.enabled) set.add(name)
  }
  return set
})

const logGroupOptions = computed(() => {
  const set = new Set<string>()
  for (const g of groups.value || []) {
    if (g.name !== 'GLOBAL') set.add(g.name)
  }
  for (const d of decisions.value) {
    if (d.group_name && d.group_name !== '-') set.add(d.group_name)
  }
  return Array.from(set).sort()
})

const logModeOptions = [
  { value: 'all', label: '全部类型' },
  { value: 'switch', label: '实际切换' },
  { value: 'rule', label: '规则命中未执行' },
  { value: 'dry_run', label: '干跑' },
  { value: 'recommend', label: '仅推荐' },
  { value: 'manual', label: '手动/系统' },
  { value: 'probe', label: '补测' },
  { value: 'provider_update', label: '提供商更新' },
]

const filteredDecisions = computed(() => {
  const enabled = enabledGroupSet.value
  const keyword = logSearch.value.trim().toLowerCase()
  return decisions.value.filter((d) => {
    if (logScope.value === 'enabled' && !enabled.has(d.group_name)) return false
    if (logScope.value === 'disabled' && enabled.has(d.group_name)) return false
    if (
      logScope.value === 'selected' &&
      !logSelectedGroups.value.includes(d.group_name)
    ) {
      return false
    }
    if (logModeFilter.value !== 'all' && d.mode !== logModeFilter.value) {
      return false
    }
    if (!keyword) return true
    const rule = ruleOf(d)
    const haystack = [
      d.group_name,
      d.from_node,
      d.to_node,
      d.reason,
      d.mode,
      rule?.name,
      d.detail?.summary,
      d.detail?.outcome,
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return haystack.includes(keyword)
  })
})

function toggleLogGroup(name: string) {
  logSelectedGroups.value = logSelectedGroups.value.includes(name)
    ? logSelectedGroups.value.filter((item) => item !== name)
    : [...logSelectedGroups.value, name]
}

const outcomeLabels: Record<string, string> = {
  switched: '已切换',
  dry_run: '干跑记录',
  recommend: '仅推荐',
  same: '已在目标节点/组',
  frozen: '冻结中，未执行',
  cooldown: '防抖冷却中，未执行',
  rate_limit: '超过每小时切换上限，未执行',
  paused: '调度暂停',
  not_selector: '目标不是 Selector 组',
  error: '切换失败',
  no_target: '解析不到目标',
  priority_limit: '受每轮目标组上限限制',
  sent: '通知已发送',
  failed: '通知发送失败',
  paused_action: '已暂停调度',
  resumed: '已恢复调度',
  alert: '告警',
  blocked: '未执行',
  no_action: '无动作',
}

function logModeLabel(mode?: string) {
  return (
    {
      switch: '实际切换',
      rule: '规则命中',
      dry_run: '干跑',
      recommend: '仅推荐',
      manual: '手动/系统',
      probe: '补测',
      provider_update: '提供商更新',
    }[mode || ''] ||
    mode ||
    '--'
  )
}

function logResultText(d: Decision) {
  const outcome = d.detail?.outcome
  if (outcome) return outcomeLabels[outcome] || outcome
  if (d.mode === 'switch') return '已切换'
  if (d.mode === 'dry_run') return '干跑（未实际切换）'
  if (d.mode === 'recommend') return '仅推荐'
  return logModeLabel(d.mode)
}

const reasonLabels: Record<string, string> = {
  score: '按评分自动切换',
  fallback: '自动组兜底切换',
  pool_correct: '拉回候选池',
  pool_unavailable: '候选池内无可用',
  manual_switch_detected: '检测到手动切换',
  settings_update: '设置变更',
  db_backup: '数据库备份',
  db_prune: '数据库清理',
  config_import: '导入配置',
  provider_update: '提供商更新',
  active_probe: '主动补测',
  pool_cleanup: '候选池清理',
}

function logReasonText(d: Decision) {
  const rule = ruleOf(d)
  const outcome = d.detail?.outcome
  if (rule) {
    const suffix =
      d.mode === 'switch' || d.mode === 'dry_run' || d.mode === 'recommend'
        ? ''
        : outcome
          ? `（${outcomeLabels[outcome] || outcome}）`
          : ''
    return `规则：${rule.name}${rule.priority ? ` P${rule.priority}` : ''}${suffix}`
  }
  if (reasonLabels[d.reason || '']) return reasonLabels[d.reason || '']
  return d.reason || '--'
}

function logSummaryText(d: Decision) {
  const detail = d.detail || {}
  if (detail.summary) return detail.summary
  const penalty = Number(detail.load_penalty || 0)
  const penaltyText =
    penalty > 0
      ? ` · 基础分 ${detail.base_score ?? detail.score ?? '--'} · 负载 -${penalty}（连接 ${detail.load_connections ?? '--'}）`
      : ''
  if (d.mode === 'switch') return `执行切换${penaltyText}`
  if (d.mode === 'dry_run') return `干跑记录（未实际切换）${penaltyText}`
  if (d.mode === 'recommend') return `仅推荐${penaltyText}`
  if (d.mode === 'rule')
    return (
      (detail.outcome
        ? outcomeLabels[detail.outcome] || detail.outcome
        : '规则命中') + penaltyText
    )
  return '--'
}

function formatDetail(d: Decision) {
  try {
    return JSON.stringify(d.detail || {}, null, 2)
  } catch {
    return String(d.detail)
  }
}

function exportDecisionsCsv() {
  const rows: string[][] = [
    [
      'time',
      'mode',
      'group',
      'rule',
      'priority',
      'from',
      'to',
      'result',
      'summary',
      'reason',
      'outcome',
    ],
  ]
  for (const d of filteredDecisions.value) {
    const rule = ruleOf(d)
    rows.push([
      fmtTime(d.ts),
      logModeLabel(d.mode),
      d.group_name || '',
      rule?.name || '',
      rule?.priority != null ? String(rule.priority) : '',
      d.from_node || '',
      d.to_node || '',
      logResultText(d),
      logSummaryText(d),
      logReasonText(d),
      d.detail?.outcome || '',
    ])
  }
  const csv = rows
    .map((row) =>
      row.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(','),
    )
    .join('\n')
  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `router-ui-decisions-${new Date().toISOString().slice(0, 19)}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

async function loadProviders() {
  providers.value = await api('/api/providers')
}

async function loadSettings() {
  settings.value = await api('/api/settings')
}

async function loadStorage() {
  storage.value = await api('/api/storage')
}

async function loadHealthOverview() {
  healthOverview.value = await api('/api/health/overview')
}

async function loadDbStats() {
  dbStats.value = await api('/api/db/stats')
}

async function backupDb() {
  saving.value = true
  try {
    const res = await api('/api/db/backup', { method: 'POST', body: '{}' })
    toast.success(`已备份：${res.path}（${res.size_mb} MB）`)
    await loadDbStats()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function pruneDb() {
  if (!confirm('立即按当前保留策略清理数据库并可能执行 VACUUM？')) return
  saving.value = true
  try {
    const res = await api('/api/db/prune', { method: 'POST', body: '{}' })
    const stats = res.stats || {}
    toast.success(
      `清理完成：删除样本 ${stats.deleted?.samples ?? 0} 条，库 ${stats.size_mb ?? '--'} MB`,
    )
    await loadDbStats()
    await loadStorage()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

function downloadConfig(includeSecrets = false) {
  if (
    includeSecrets &&
    !confirm('导出内容将包含 Telegram Token 和 mihomo Secret，继续？')
  ) {
    return
  }
  window.open(
    `${agentBase.value}/api/config/export?include_secrets=${includeSecrets ? 1 : 0}`,
    '_blank',
  )
}

function pickConfigFile() {
  configFileInput.value?.click()
}

async function importConfig(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  try {
    const text = await file.text()
    const parsed = JSON.parse(text)
    const cfg =
      parsed?.config && typeof parsed.config === 'object'
        ? parsed.config
        : parsed
    if (
      !confirm(
        '导入将覆盖当前智能调度配置（敏感字段留空则保持现有），并自动备份旧配置。继续？',
      )
    ) {
      return
    }
    saving.value = true
    const res = await api('/api/config/import', {
      method: 'POST',
      body: JSON.stringify({ config: cfg }),
    })
    toast.success(
      res?.backup ? `已导入，旧配置备份：${res.backup}` : '已导入配置',
    )
    await loadAll()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

function exportPack() {
  if (!exportGroups.value.length && !exportProviders.value.length) {
    if (!confirm('未选择策略组或提供商，将导出全部节点数据，继续？')) return
  }
  const params = new URLSearchParams()
  if (exportGroups.value.length)
    params.set('groups', exportGroups.value.join(','))
  if (exportProviders.value.length)
    params.set('providers', exportProviders.value.join(','))
  window.open(
    `${agentBase.value}/api/export/pack?${params.toString()}`,
    '_blank',
  )
}

function toggleExportGroup(value: string) {
  exportGroups.value = exportGroups.value.includes(value)
    ? exportGroups.value.filter((item) => item !== value)
    : [...exportGroups.value, value]
}

function toggleExportProvider(value: string) {
  exportProviders.value = exportProviders.value.includes(value)
    ? exportProviders.value.filter((item) => item !== value)
    : [...exportProviders.value, value]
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

async function loadRules() {
  const data = await api('/api/rules')
  metrics.value = data.metrics || []
  operators.value = data.operators || []
  groupNames.value = data.groups || []
  rules.value = JSON.parse(JSON.stringify(data.rules || []))
}

async function loadNotify() {
  notifyRows.value = await api('/api/notify-log?limit=200')
}

async function refreshLive() {
  try {
    await Promise.all([
      loadStatus(),
      loadGroups(),
      loadDecisions(),
      loadNotify(),
    ])
    error.value = ''
  } catch (e: any) {
    error.value = String(e?.message || e)
  }
}

function ensureForms() {
  if (!settings.value) return
  if (!settings.value.sampling) settings.value.sampling = {}
  if (!settings.value.sampling.active) {
    settings.value.sampling.active = {
      enabled: false,
      stale_minutes: 10,
      max_nodes: 20,
      concurrency: 4,
      idle_window: '02:00-06:00',
      idle_max_nodes: 40,
      idle_concurrency: 6,
      timeout_ms: 5000,
      min_interval_sec: 60,
      test_url: '',
    }
  }
  if (!settings.value.groups) settings.value.groups = {}
  for (const name of targetGroupNames.value) {
    if (!settings.value.groups[name]) settings.value.groups[name] = {}
    if (settings.value.groups[name].freeze_enabled === undefined) {
      settings.value.groups[name].freeze_enabled = true
    }
    if (!Array.isArray(settings.value.groups[name].candidates)) {
      settings.value.groups[name].candidates = []
    }
    if (settings.value.groups[name].fallback_group === undefined) {
      settings.value.groups[name].fallback_group = ''
    }
    if (settings.value.groups[name].rule_only === undefined) {
      settings.value.groups[name].rule_only = false
    }
    if (!settings.value.groups[name].color_thresholds) {
      settings.value.groups[name].color_thresholds = {
        green_max_ms: null,
        yellow_max_ms: null,
      }
    }
  }
  if (!settings.value.providers_manual) settings.value.providers_manual = {}
  if (!settings.value.database) {
    settings.value.database = {
      path: '',
      max_mb: 100,
      samples_days: 7,
      decisions_days: 30,
      snapshots_days: 3,
    }
  }
  if (!settings.value.ui) {
    settings.value.ui = { rule_preview_refresh_sec: 15 }
  }
  if (!settings.value.ui_prefs) {
    settings.value.ui_prefs = {
      active_tab: 'status',
      recommend: { only_enabled: false, only_selector: false },
      logs: { scope: 'all', mode: 'all', search: '', groups: [] },
    }
  }
  if (settings.value.ui.log_dedupe_minutes === undefined) {
    settings.value.ui.log_dedupe_minutes = 5
  }
  if (!settings.value.scoring) settings.value.scoring = {}
  if (!settings.value.scoring.health_gate) {
    settings.value.scoring.health_gate = {
      enabled: true,
      last_n: 4,
      max_fail: 0,
      min_success_pct: 100,
      min_latency_score: 0,
      min_stability_score: 0,
    }
  }
  if (!settings.value.scoring.score_mode) {
    settings.value.scoring.score_mode = 'window'
  }
  if (!settings.value.scoring.recent_n) {
    settings.value.scoring.recent_n = 4
  }
  if (!settings.value.scoring.score_plan) {
    settings.value.scoring.score_plan = 'overlay'
  }
  const colorDefaults: Record<string, any> = {
    green_max_ms: 350,
    yellow_max_ms: 600,
    window_minutes: 30,
    observe_n: 6,
    green_reward: 1.5,
    green_reward_cap: 6,
    green_reward_max_streak: 4,
    latest_yellow_penalty: 8,
    latest_red_penalty: 16,
    other_yellow_penalty: 2,
    other_red_penalty: 4,
    penalty_cap: 24,
    gap_minutes: 15,
    gap_adaptive: true,
    gap_penalty: 5,
    gap_penalty_cap: 10,
    red_streak_penalty: 8,
    fallback_red_streak: 3,
    red_debounce: true,
    intensity: 1,
    recency_decay: true,
    recency_decay_floor: 0.5,
    green_recovery_delay: 1,
  }
  if (!settings.value.scoring.color) {
    settings.value.scoring.color = { ...colorDefaults }
  } else {
    for (const [key, value] of Object.entries(colorDefaults)) {
      if (settings.value.scoring.color[key] === undefined) {
        settings.value.scoring.color[key] = value
      }
    }
  }
  for (const provider of providers.value) {
    if (!settings.value.providers_manual[provider.name]) {
      settings.value.providers_manual[provider.name] = {
        total_gb: 0,
        used_gb: 0,
        expire_at: '',
      }
    }
  }
}

async function loadAll() {
  try {
    await Promise.all([
      loadSettings(),
      loadRules(),
      loadProviders(),
      loadStorage(),
      loadHealthOverview(),
      loadDbStats(),
    ])
    ensureForms()
    applyUiPrefs()
    await refreshLive()
  } catch (e: any) {
    error.value = String(e?.message || e)
  }
}

async function savePatch(patch: Record<string, any>) {
  saving.value = true
  try {
    settings.value = await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify(patch),
    })
    window.dispatchEvent(new CustomEvent('router-ui-settings-updated'))
    toast.success('已保存')
    await refreshLive()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function setMode(mode: string) {
  if (
    mode === 'switch' &&
    !confirm('开启“推荐并自动切换”？干跑期内只记录，不会真的切换。')
  ) {
    return
  }
  await savePatch({ mode })
}

async function saveSettings() {
  const s = settings.value
  if (!s) return
  await savePatch({
    manage_all_groups: !!s.manage_all_groups,
    scoring: {
      weights: {
        latency: Number(s.scoring.weights.latency),
        stability: Number(s.scoring.weights.stability),
        successRate: Number(s.scoring.weights.successRate),
      },
      qualified_score: Number(s.scoring.qualified_score),
      min_samples: Number(s.scoring.min_samples),
      window_minutes: Number(s.scoring.window_minutes),
      score_mode: s.scoring.score_mode || 'window',
      recent_n: Number(s.scoring.recent_n ?? 4),
      score_plan: s.scoring.score_plan || 'overlay',
      color: {
        green_max_ms: Number(s.scoring.color.green_max_ms),
        yellow_max_ms: Number(s.scoring.color.yellow_max_ms),
        window_minutes: Number(s.scoring.color.window_minutes),
        observe_n: Number(s.scoring.color.observe_n),
        green_reward: Number(s.scoring.color.green_reward),
        green_reward_cap: Number(s.scoring.color.green_reward_cap),
        green_reward_max_streak: Number(
          s.scoring.color.green_reward_max_streak,
        ),
        latest_yellow_penalty: Number(s.scoring.color.latest_yellow_penalty),
        latest_red_penalty: Number(s.scoring.color.latest_red_penalty),
        other_yellow_penalty: Number(s.scoring.color.other_yellow_penalty),
        other_red_penalty: Number(s.scoring.color.other_red_penalty),
        penalty_cap: Number(s.scoring.color.penalty_cap),
        gap_minutes: Number(s.scoring.color.gap_minutes),
        gap_adaptive: !!s.scoring.color.gap_adaptive,
        gap_penalty: Number(s.scoring.color.gap_penalty),
        gap_penalty_cap: Number(s.scoring.color.gap_penalty_cap),
        red_streak_penalty: Number(s.scoring.color.red_streak_penalty),
        fallback_red_streak: Number(s.scoring.color.fallback_red_streak),
        red_debounce: !!s.scoring.color.red_debounce,
        intensity: Number(s.scoring.color.intensity),
        recency_decay: !!s.scoring.color.recency_decay,
        recency_decay_floor: Number(s.scoring.color.recency_decay_floor),
        green_recovery_delay: Number(s.scoring.color.green_recovery_delay),
      },
      health_gate: {
        enabled: !!s.scoring.health_gate?.enabled,
        last_n: Number(s.scoring.health_gate?.last_n ?? 4),
        max_fail: Number(s.scoring.health_gate?.max_fail ?? 0),
        min_success_pct: Number(s.scoring.health_gate?.min_success_pct ?? 100),
        min_latency_score: Number(
          s.scoring.health_gate?.min_latency_score ?? 0,
        ),
        min_stability_score: Number(
          s.scoring.health_gate?.min_stability_score ?? 0,
        ),
      },
    },
    sampling: {
      min_test_interval_sec: Number(s.sampling.min_test_interval_sec),
      poll_seconds: Number(s.sampling.poll_seconds),
      stale_minutes: Number(s.sampling.stale_minutes),
      active: {
        enabled: !!s.sampling.active?.enabled,
        stale_minutes: Number(s.sampling.active?.stale_minutes ?? 10),
        max_nodes: Number(s.sampling.active?.max_nodes ?? 20),
        concurrency: Number(s.sampling.active?.concurrency ?? 4),
        idle_window: s.sampling.active?.idle_window || '02:00-06:00',
        idle_max_nodes: Number(s.sampling.active?.idle_max_nodes ?? 40),
        idle_concurrency: Number(s.sampling.active?.idle_concurrency ?? 6),
        timeout_ms: Number(s.sampling.active?.timeout_ms ?? 5000),
        min_interval_sec: Number(s.sampling.active?.min_interval_sec ?? 60),
        test_url: s.sampling.active?.test_url || '',
      },
    },
    freeze: {
      enabled: !!s.freeze.enabled,
      hours: Number(s.freeze.hours),
    },
    dry_run: { hours: Number(s.dry_run.hours) },
    anti_flap: {
      cooldown_sec: Number(s.anti_flap.cooldown_sec),
      max_switches_per_hour: Number(s.anti_flap.max_switches_per_hour),
      margin: Number(s.anti_flap.margin),
      confirm_rounds: Number(s.anti_flap.confirm_rounds),
    },
    groups: s.groups || {},
    providers_manual: s.providers_manual || {},
    database: {
      path: s.database?.path || '',
      max_mb: Number(s.database?.max_mb ?? 100),
      samples_days: Number(s.database?.samples_days ?? 7),
      decisions_days: Number(s.database?.decisions_days ?? 30),
      snapshots_days: Number(s.database?.snapshots_days ?? 3),
    },
    ui: {
      rule_preview_refresh_sec: Number(s.ui?.rule_preview_refresh_sec ?? 15),
      log_dedupe_minutes: Number(s.ui?.log_dedupe_minutes ?? 5),
    },
  })
  await loadStorage()
}

async function restartAgent() {
  if (
    !confirm(
      '将重启调度程序（约 5 秒不可用）。如果刚改过数据库路径，重启后才会生效。继续？',
    )
  ) {
    return
  }
  saving.value = true
  try {
    const res = await api('/api/restart', { method: 'POST', body: '{}' })
    toast.success(res?.message || '重启命令已发送')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function resetDryRun() {
  saving.value = true
  try {
    settings.value = await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({ reset_dry_run: true }),
    })
    toast.success('干跑已重置')
    await refreshLive()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function probeNow() {
  saving.value = true
  try {
    const res = await api('/api/probe', { method: 'POST', body: '{}' })
    if (res?.ok) toast.success(res.note || '补测完成')
    else toast.error(res?.note || '补测未执行')
    await refreshLive()
    await loadSettings()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function unfreezeGroup(
  name: string,
  options: { evaluate?: boolean; reset_anti_flap?: boolean } = {},
) {
  saving.value = true
  try {
    await api('/api/unfreeze', {
      method: 'POST',
      body: JSON.stringify({ group: name, ...options }),
    })
    toast.success(`已解除冻结：${name}`)
    await refreshLive()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function addCurrentToPool(group: GroupInfo) {
  if (!group.now) return
  if (
    !confirm(
      `把当前子组「${group.now}」加入「${group.name}」的候选池？加入后它可能再次被自动选中。`,
    )
  ) {
    return
  }
  saving.value = true
  try {
    await api('/api/pool', {
      method: 'POST',
      body: JSON.stringify({
        group: group.name,
        op: 'add',
        member: group.now,
      }),
    })
    toast.success(`已加入候选池：${group.now}`)
    await refreshLive()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function switchPoolBest(name: string) {
  if (!confirm(`把「${name}」切到候选池内最佳节点？`)) return
  saving.value = true
  try {
    const res = await api('/api/pool/switch-best', {
      method: 'POST',
      body: JSON.stringify({ group: name }),
    })
    toast.success(
      res?.unchanged
        ? `已经在候选池最佳：${res.target}`
        : `已切换：${name} → ${res?.target || ''}`,
    )
    await refreshLive()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function unfreezeAll() {
  const list = frozenGroups.value.map((g) => g.name)
  if (!list.length) return
  if (!confirm(`解除 ${list.length} 个策略组的冻结？`)) return
  saving.value = true
  try {
    for (const name of list) {
      await api('/api/unfreeze', {
        method: 'POST',
        body: JSON.stringify({ group: name }),
      })
    }
    toast.success(`已解除 ${list.length} 个组的冻结`)
    await refreshLive()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function endDryRun() {
  await savePatch({
    dry_run: { hours: 0, until: Math.floor(Date.now() / 1000) },
  })
}

function newRule(): Rule {
  const group = targetGroupNames.value[0] || '🚀 节点选择'
  return {
    name: '新规则',
    enabled: true,
    group,
    condition: {
      logic: 'all',
      conditions: [{ metric: 'group_qualified_count', op: 'lt', value: 2 }],
    },
    action: {
      type: 'switch',
      group: groupNames.value.includes('🚀 节点选择') ? '🚀 节点选择' : group,
      to: 'best_child',
    },
  }
}

function addRule() {
  rules.value.push(newRule())
}

function removeRule(index: number) {
  rules.value.splice(index, 1)
}

function moveRule(index: number, direction: number) {
  const target = index + direction
  if (target < 0 || target >= rules.value.length) return
  const [rule] = rules.value.splice(index, 1)
  if (rule) rules.value.splice(target, 0, rule)
}

async function saveRules() {
  saving.value = true
  try {
    await api('/api/rules', {
      method: 'POST',
      body: JSON.stringify({ rules: rules.value }),
    })
    toast.success('规则已保存')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function testRules() {
  try {
    const data = await api('/api/rules/test', {
      method: 'POST',
      body: JSON.stringify({ rules: rules.value }),
    })
    testResults.value = data.results || []
    toast.success('试算完成')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

async function saveTelegram() {
  await savePatch({ telegram: settings.value.telegram })
}

async function testTelegram() {
  try {
    await saveTelegram()
    await api('/api/telegram/test', { method: 'POST', body: '{}' })
    toast.success('测试消息已发送')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

// ---- charts --------------------------------------------------------------
const chartRangeHours = ref(6)
const chartSelection = ref<string[]>([])
const metricSeries = ref<Record<string, [number, number][]>>({})
const latencySamples = ref<any[]>([])
const topByGroup = ref<Record<string, string[]>>({})
const usageRows = ref<{ ts: number; group_name: string; node: string }[]>([])
const notifyRows = ref<
  { ts: number; event: string; ok: number; error?: string }[]
>([])
const nodeRows = ref<
  {
    node: string
    score: number | null
    qualified: boolean
    provider?: string
  }[]
>([])
const chartProviders = ref<{ name: string }[]>([])
const chartDecisions = ref<{ ts: number; reason?: string; mode?: string }[]>([])
const chartOverview = ref<{ groups?: any[]; sets?: any[] }>({})

function bucketLatency(rows: any[], bucketSec: number): [number, number][] {
  const buckets: Record<number, number[]> = {}
  for (const row of rows) {
    if (!row.ok || !row.delay) continue
    const key = Math.floor(row.ts / bucketSec) * bucketSec
    ;(buckets[key] ||= []).push(row.delay)
  }
  return Object.entries(buckets)
    .map(([key, values]) => {
      values.sort((a, b) => a - b)
      return [Number(key) * 1000, values[Math.floor(values.length / 2)]] as [
        number,
        number,
      ]
    })
    .sort((a, b) => a[0] - b[0])
}

function readSelection() {
  try {
    const raw = localStorage.getItem('scheduler-overview-selected')
    const parsed = raw ? JSON.parse(raw) : []
    chartSelection.value = Array.isArray(parsed) ? parsed : []
  } catch {
    chartSelection.value = []
  }
  if (!chartSelection.value.length) {
    chartSelection.value = targetGroupNames.value
      .filter((name) => name !== 'GLOBAL')
      .slice(0, 4)
      .map((name) => `group:${name}`)
  }
}

function selectionMetric(key: string, metric: string) {
  const [kind, name] = key.split(':', 2)
  if (kind === 'group') return `group_${metric}:${name}`
  if (kind === 'set') return `set_${metric}:${name}`
  return ''
}

function selectionLabel(key: string) {
  const [kind, name] = key.split(':', 2)
  return kind === 'group' ? name : `集合·${name}`
}

const chartPalette = [
  '#f2c94c',
  '#36c5f0',
  '#6fcf97',
  '#9b8afb',
  '#f08a5d',
  '#eb5757',
  '#56ccf2',
  '#bb6bd9',
  '#27ae60',
  '#e91e63',
]

function selectionMembers(key: string): string[] {
  const [kind, name] = key.split(':', 2)
  if (kind === 'group') {
    const group = (chartOverview.value.groups || []).find(
      (item: any) => item.name === name,
    )
    return group?.members || []
  }
  const set = (chartOverview.value.sets || []).find(
    (item: any) => item.id === name,
  )
  return set?.members || []
}

function selectionCurrent(key: string): string {
  const [kind, name] = key.split(':', 2)
  if (kind === 'group') {
    const group = (chartOverview.value.groups || []).find(
      (item: any) => item.name === name,
    )
    return group?.now || ''
  }
  const members = selectionMembers(key)
  const scoreMap = new Map(
    nodeRows.value.map((node) => [node.node, node.score || 0]),
  )
  const sorted = [...members].sort(
    (a, b) => (scoreMap.get(b) || 0) - (scoreMap.get(a) || 0),
  )
  return sorted[0] || ''
}

async function loadCharts() {
  readSelection()
  const since = Math.floor(Date.now() / 1000) - chartRangeHours.value * 3600
  const providersData = await api('/api/providers')
  chartProviders.value = providersData || []
  const keys = ['traffic_up', 'traffic_down', 'connections', 'tick_ms']
  for (const key of chartSelection.value) {
    keys.push(selectionMetric(key, 'score'))
    keys.push(selectionMetric(key, 'qualified'))
    keys.push(selectionMetric(key, 'connections'))
  }
  for (const provider of chartProviders.value) {
    keys.push(`provider_down:${provider.name}`)
  }
  const [data, nodesData, overviewData, decisionsData] = await Promise.all([
    api(
      `/api/metrics?keys=${encodeURIComponent(keys.filter(Boolean).join(','))}&since=${since}`,
    ),
    api('/api/nodes'),
    api('/api/overview'),
    api('/api/decisions?limit=500'),
  ])
  metricSeries.value = data.series || {}
  nodeRows.value = nodesData
  chartOverview.value = overviewData || {}
  chartDecisions.value = decisionsData || []
  const scoreMap = new Map(
    nodeRows.value.map((node) => [node.node, node.score || 0]),
  )
  const topMap: Record<string, string[]> = {}
  const allTop: string[] = []
  for (const key of chartSelection.value) {
    const members = selectionMembers(key)
    const top = [...members]
      .sort((a, b) => (scoreMap.get(b) || 0) - (scoreMap.get(a) || 0))
      .slice(0, 5)
    topMap[key] = top
    allTop.push(...top)
  }
  topByGroup.value = topMap
  const uniqueTop = [...new Set(allTop)]
  if (uniqueTop.length) {
    latencySamples.value = await api(
      `/api/samples?nodes=${encodeURIComponent(uniqueTop.join(','))}&since=${since}&limit=20000`,
    )
  } else {
    latencySamples.value = []
  }
  usageRows.value = await api(`/api/selections?since=${since}&limit=3000`)
  notifyRows.value = await api('/api/notify-log?limit=200')
}

const trafficOptions = computed<Highcharts.Options>(() => {
  const interval = Number(settings.value?.sampling?.poll_seconds || 60)
  const rate = (key: string) =>
    (metricSeries.value[key] || []).map(
      ([ts, value]) =>
        [ts * 1000, Math.round((value || 0) / interval)] as [number, number],
    )
  return {
    chart: { type: 'areaspline', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: 'B/s' } },
    tooltip: { shared: true },
    series: [
      { name: '上行', data: rate('traffic_up'), color: '#36c5f0' },
      { name: '下行', data: rate('traffic_down'), color: '#f08a5d' },
    ],
  }
})

function bucketSecondsFor(hours: number) {
  if (hours <= 1) return 60
  if (hours <= 6) return 300
  return 900
}

const latencyCharts = computed(() => {
  const bucketSec = bucketSecondsFor(chartRangeHours.value)
  return chartSelection.value.map((key) => {
    const [kind, name] = key.split(':', 2)
    const members = topByGroup.value[key] || []
    const current = selectionCurrent(key)
    return {
      key,
      title: kind === 'group' ? name : `集合·${name}`,
      members,
      current,
      options: {
        chart: { type: 'spline', backgroundColor: 'transparent' },
        credits: { enabled: false },
        title: { text: undefined },
        xAxis: { type: 'datetime' },
        yAxis: { title: { text: 'ms' }, min: 0 },
        tooltip: { shared: true },
        legend: { enabled: true },
        series: members.map((node, index) => {
          const rows = latencySamples.value.filter((row) => row.node === node)
          return {
            type: 'spline',
            name: node === current ? `★ ${node}` : node,
            color:
              node === current
                ? '#eb5757'
                : chartPalette[index % chartPalette.length],
            lineWidth: node === current ? 3 : 1.5,
            marker: { enabled: node === current, radius: 3 },
            data: bucketLatency(rows, bucketSec),
          } as Highcharts.SeriesOptionsType
        }),
      } as Highcharts.Options,
    }
  })
})

const heatmapGroups = computed(() =>
  chartSelection.value.map((key) => {
    const [kind, name] = key.split(':', 2)
    return {
      key,
      title: kind === 'group' ? name : `集合·${name}`,
      members: (topByGroup.value[key] || []).slice(0, 8),
    }
  }),
)

const connectionsOptions = computed<Highcharts.Options>(() => {
  const series: Highcharts.SeriesOptionsType[] = chartSelection.value.map(
    (key, index) => ({
      type: 'spline',
      name: selectionLabel(key),
      color: chartPalette[index % chartPalette.length],
      data: (metricSeries.value[selectionMetric(key, 'connections')] || []).map(
        ([ts, value]) => [ts * 1000, value] as [number, number],
      ),
    }),
  )
  if (!series.length) {
    series.push({
      type: 'spline',
      name: '连接数',
      color: '#6fcf97',
      data: (metricSeries.value.connections || []).map(
        ([ts, value]) => [ts * 1000, value] as [number, number],
      ),
    })
  }
  return {
    chart: { type: 'spline', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '条' }, min: 0 },
    legend: { enabled: true },
    series,
  }
})

const tickOptions = computed<Highcharts.Options>(() => ({
  chart: { type: 'column', backgroundColor: 'transparent' },
  credits: { enabled: false },
  title: { text: undefined },
  xAxis: { type: 'datetime' },
  yAxis: { title: { text: 'ms' }, min: 0 },
  series: [
    {
      name: '每轮耗时',
      data: (metricSeries.value.tick_ms || []).map(
        ([ts, value]) => [ts * 1000, value] as [number, number],
      ),
      color: '#9b8afb',
    },
  ],
}))

const scoreOptions = computed<Highcharts.Options>(() => ({
  chart: { type: 'spline', backgroundColor: 'transparent' },
  credits: { enabled: false },
  title: { text: undefined },
  xAxis: { type: 'datetime' },
  yAxis: { title: { text: '分数' }, min: 0, max: 100 },
  tooltip: { shared: true },
  legend: { enabled: true },
  series: chartSelection.value.map((key, index) => ({
    type: 'spline',
    name: selectionLabel(key),
    color: chartPalette[index % chartPalette.length],
    data: (metricSeries.value[selectionMetric(key, 'score')] || []).map(
      ([ts, value]) => [ts * 1000, value] as [number, number],
    ),
  })),
}))

const qualifiedOptions = computed<Highcharts.Options>(() => ({
  chart: { type: 'spline', backgroundColor: 'transparent' },
  credits: { enabled: false },
  title: { text: undefined },
  xAxis: { type: 'datetime' },
  yAxis: { title: { text: '个' }, min: 0 },
  tooltip: { shared: true },
  legend: { enabled: true },
  series: chartSelection.value.map((key, index) => ({
    type: 'spline',
    name: selectionLabel(key),
    color: chartPalette[index % chartPalette.length],
    data: (metricSeries.value[selectionMetric(key, 'qualified')] || []).map(
      ([ts, value]) => [ts * 1000, value] as [number, number],
    ),
  })),
}))

const distributionOptions = computed<Highcharts.Options>(() => {
  const top = [...nodeRows.value]
    .filter((n) => n.score != null)
    .sort((a, b) => (b.score || 0) - (a.score || 0))
    .slice(0, 20)
  return {
    chart: { type: 'column', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { categories: top.map((n) => n.node.slice(0, 18)) },
    yAxis: { title: { text: '分' }, min: 0, max: 100 },
    legend: { enabled: false },
    series: [{ name: '分数', data: top.map((n) => n.score), color: '#36c5f0' }],
  }
})

const usageOptions = computed<Highcharts.Options>(() => {
  const firstGroup = chartSelection.value.find((key) =>
    key.startsWith('group:'),
  )
  const groupName = firstGroup ? firstGroup.split(':')[1] : ''
  const rows = groupName
    ? usageRows.value.filter((r) => r.group_name === groupName)
    : usageRows.value
  const names = [...new Set(rows.map((r) => r.node))]
  const index = new Map(names.map((name, i) => [name, i]))
  return {
    chart: { type: 'line', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: {
      categories: names.map((n) => n.slice(0, 24)),
      min: -0.5,
      max: Math.max(0, names.length - 0.5),
      title: { text: undefined },
    },
    legend: { enabled: false },
    series: [
      {
        name: '当前节点',
        step: 'left',
        data: rows.map(
          (r) => [r.ts * 1000, index.get(r.node)] as [number, number],
        ),
        color: '#f08a5d',
      },
    ],
  }
})

const decisionOptions = computed<Highcharts.Options>(() => {
  const buckets: Record<number, number> = {}
  for (const d of decisions.value) {
    if (d.mode !== 'switch') continue
    const hour = Math.floor(d.ts / 3600) * 3600
    buckets[hour] = (buckets[hour] || 0) + 1
  }
  return {
    chart: { type: 'column', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '次/小时' }, min: 0, allowDecimals: false },
    series: [
      {
        name: '切换次数',
        data: Object.entries(buckets).map(
          ([ts, value]) => [Number(ts) * 1000, value] as [number, number],
        ),
        color: '#9b8afb',
      },
    ],
  }
})

const quotaOptions = computed<Highcharts.Options>(() => {
  const rows = providers.value
    .map((p) => {
      const manual = (settings.value?.providers_manual || {})[p.name] || {}
      const total = Number(manual.total_gb || 0)
      const used = Number(manual.used_gb || 0)
      return {
        name: p.name,
        remaining: total > 0 ? Math.round((100 * (total - used)) / total) : 0,
      }
    })
    .filter((r) => r.remaining > 0)
  return {
    chart: { type: 'bar', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { categories: rows.map((r) => r.name) },
    yAxis: { title: { text: '%' }, min: 0, max: 100 },
    legend: { enabled: false },
    series: [
      { name: '剩余', data: rows.map((r) => r.remaining), color: '#6fcf97' },
    ],
  }
})

const notifyOptions = computed<Highcharts.Options>(() => {
  const ok = notifyRows.value.filter((r) => r.ok).length
  const fail = notifyRows.value.length - ok
  return {
    chart: { type: 'pie', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    series: [
      {
        type: 'pie',
        name: '通知',
        data: [
          { name: '成功', y: ok, color: '#6fcf97' },
          { name: '失败', y: fail, color: '#eb5757' },
        ],
      },
    ],
  }
})

const providerTrafficOptions = computed<Highcharts.Options>(() => {
  const interval = Number(settings.value?.sampling?.poll_seconds || 60)
  const series: Highcharts.SeriesOptionsType[] = chartProviders.value.map(
    (provider, index) => ({
      type: 'area',
      name: provider.name,
      color: chartPalette[index % chartPalette.length],
      data: (metricSeries.value[`provider_down:${provider.name}`] || []).map(
        ([ts, value]) =>
          [ts * 1000, Math.round((value || 0) / interval)] as [number, number],
      ),
    }),
  )
  return {
    chart: { type: 'area', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '下行 B/s' }, min: 0 },
    legend: { enabled: true },
    plotOptions: { area: { stacking: 'normal', lineWidth: 1 } },
    series,
  }
})

const ruleHitOptions = computed<Highcharts.Options>(() => {
  const buckets: Record<string, Record<number, number>> = {}
  const hours = new Set<number>()
  for (const decision of chartDecisions.value) {
    const match = /^rule(?:_global|_alert|_pause)?:(.+)$/.exec(
      decision.reason || '',
    )
    if (!match) continue
    const name = match[1]!
    const hour = Math.floor(decision.ts / 3600) * 3600
    hours.add(hour)
    if (!buckets[name]) buckets[name] = {}
    buckets[name][hour] = (buckets[name][hour] || 0) + 1
  }
  const sortedHours = [...hours].sort((a, b) => a - b)
  const series: Highcharts.SeriesOptionsType[] = Object.entries(buckets).map(
    ([name, values], index) => ({
      type: 'column',
      name,
      color: chartPalette[index % chartPalette.length],
      data: sortedHours.map(
        (hour) => [hour * 1000, values[hour] || 0] as [number, number],
      ),
    }),
  )
  return {
    chart: { type: 'column', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '命中次数' }, min: 0, allowDecimals: false },
    legend: { enabled: true },
    plotOptions: { column: { stacking: 'normal' } },
    series,
  }
})

watch(activeTab, (tab) => {
  if (tab === 'charts') {
    loadCharts().catch((e) => toast.error(String(e?.message || e)))
  }
  if (tab === 'settings') {
    loadSettings()
      .then(() => ensureForms())
      .catch((e) => toast.error(String(e?.message || e)))
  }
})

function onSettingsUpdated() {
  loadSettings()
    .then(() => ensureForms())
    .catch(() => {})
}

onMounted(async () => {
  await loadAll()
  window.addEventListener('router-ui-settings-updated', onSettingsUpdated)
  timer = setInterval(refreshLive, 5000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  window.removeEventListener('router-ui-settings-updated', onSettingsUpdated)
})
</script>

<template>
  <div
    class="mx-auto flex min-h-0 w-full max-w-7xl flex-1 flex-col gap-4 overflow-y-auto p-3 sm:p-5"
  >
    <!-- Header -->
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h1 class="text-xl font-bold">智能调度</h1>
        <p class="text-xs text-base-content/50">
          路由器常驻 · 与旧“自动切换到推荐节点”互斥 · 同一套评分公式
        </p>
      </div>
      <div class="flex items-center gap-2">
        <span
          class="badge"
          :class="status?.mode === 'switch' ? 'badge-success' : 'badge-ghost'"
        >
          {{ modeLabel(status?.mode) }}
        </span>
        <button
          class="btn btn-ghost btn-sm"
          :disabled="saving"
          @click="loadAll"
        >
          <IconRefresh class="h-4 w-4" />刷新
        </button>
      </div>
    </div>

    <div v-if="error" class="alert text-sm alert-warning">
      <IconAlertTriangle class="h-4 w-4" />
      <span>
        无法连接调度程序（{{ agentBase || '本机' }}）：{{
          error
        }}。请确认路由器上的 agent 已启动（端口 51890）。
      </span>
    </div>

    <!-- Mode -->
    <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
      <div class="mb-2 text-xs font-medium text-base-content/50">运行模式</div>
      <div class="flex flex-wrap gap-2">
        <button
          v-for="m in ['off', 'recommend', 'switch']"
          :key="m"
          class="btn btn-sm"
          :class="status?.mode === m ? 'btn-primary' : 'btn-ghost'"
          :disabled="saving"
          @click="setMode(m)"
        >
          {{ modeLabel(m) }}
        </button>
        <span class="ml-auto self-center text-xs text-base-content/50">
          <template v-if="status?.dry_run?.active">
            干跑中，至 {{ fmtTime(status.dry_run.until) }}（只记录不切换）
          </template>
          <template v-else>未在干跑期</template>
        </span>
      </div>
    </div>

    <!-- Tabs -->
    <div role="tablist" class="tabs-boxed tabs w-fit">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        class="tab"
        :class="{ 'tab-active': activeTab === tab.key }"
        @click="setTab(tab.key)"
      >
        {{ tab.label }}
      </button>
    </div>

    <!-- Status tab -->
    <template v-if="activeTab === 'status'">
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">调度器</div>
          <div class="mt-1 text-lg font-semibold">
            {{ status?.last_tick ? '运行中' : '等待首轮' }}
          </div>
          <div class="text-xs text-base-content/50">
            上次评估 {{ fmtTime(status?.last_tick) }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">内核</div>
          <div class="mt-1 text-lg font-semibold">
            {{
              status?.mihomo_ok ? `已连接 ${status.version || ''}` : '未连接'
            }}
          </div>
          <div class="text-xs text-base-content/50">
            组 {{ status?.counts?.groups ?? '--' }} · 机场
            {{ status?.counts?.providers ?? '--' }} · 节点
            {{ status?.counts?.nodes ?? '--' }} · 规则
            {{ status?.counts?.rules ?? '--' }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">资源</div>
          <div class="mt-1 text-lg font-semibold">
            {{ status?.resource_paused ? '已暂停测速/切换' : '正常' }}
          </div>
          <div class="text-xs text-base-content/50">
            负载 {{ status?.resource?.loadavg ?? '--' }} · 可用内存
            {{ status?.resource?.mem_available_mb ?? '--' }} MB
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">冻结中</div>
          <div class="mt-1 text-lg font-semibold">
            {{ frozenGroups.length }} 个组
          </div>
          <div class="text-xs text-base-content/50">
            {{
              status?.freeze?.enabled
                ? `手动切换后冻结 ${status?.freeze?.hours} 小时`
                : '冻结已关闭'
            }}
          </div>
        </div>
      </div>

      <div
        v-if="frozenGroups.length"
        class="rounded-2xl border border-warning/30 bg-warning/10 p-4"
      >
        <div class="mb-2 flex flex-wrap items-center gap-2">
          <span class="text-sm font-medium">冻结中的策略组</span>
          <span class="text-xs text-base-content/50">
            手动切换后按设置冻结；解除后仍受防抖冷却和每小时次数限制。
          </span>
          <button class="btn ml-auto btn-ghost btn-xs" @click="unfreezeAll">
            全部解除
          </button>
        </div>
        <div class="space-y-1 text-xs">
          <div
            v-for="g in frozenGroups"
            :key="g.name"
            class="flex flex-wrap items-center gap-2 rounded-lg bg-base-100/40 p-2"
          >
            <span class="font-medium">{{ g.name }}</span>
            <span class="text-base-content/50">
              冻结至 {{ fmtTime(g.frozen_until) }}
            </span>
            <span class="ml-auto flex flex-wrap gap-1">
              <button
                class="btn btn-ghost btn-xs"
                :disabled="saving"
                @click="unfreezeGroup(g.name)"
              >
                解除冻结
              </button>
              <button
                class="btn btn-ghost btn-xs"
                :disabled="saving"
                @click="unfreezeGroup(g.name, { evaluate: true })"
              >
                解除并立即评估
              </button>
              <button
                class="btn btn-ghost btn-xs"
                :disabled="saving"
                @click="
                  unfreezeGroup(g.name, {
                    evaluate: true,
                    reset_anti_flap: true,
                  })
                "
              >
                解除并重置防抖
              </button>
            </span>
          </div>
        </div>
      </div>

      <div
        class="overflow-auto rounded-2xl border border-base-content/10 bg-base-200 p-4"
      >
        <table class="table table-sm">
          <thead>
            <tr>
              <th>策略组</th>
              <th>类型</th>
              <th>当前</th>
              <th>推荐</th>
              <th>分数</th>
              <th>合格</th>
              <th>冻结</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="g in groups" :key="g.name">
              <td class="font-medium">
                <div>{{ g.name }}</div>
                <div class="mt-0.5 flex flex-wrap gap-1">
                  <span
                    v-if="g.pool_active && g.current_in_pool === false"
                    class="badge badge-xs badge-warning"
                  >
                    当前不在候选池
                  </span>
                  <span
                    v-if="g.pool_unavailable"
                    class="badge badge-xs badge-error"
                  >
                    候选池内无可用节点
                  </span>
                  <span v-if="g.pool_active" class="badge badge-ghost badge-xs">
                    候选 {{ g.pool_members?.length ?? 0 }} 个
                  </span>
                  <span
                    v-if="g.rule_controlled"
                    class="badge badge-xs badge-info"
                  >
                    由规则选择
                  </span>
                </div>
              </td>
              <td class="text-base-content/50">{{ g.type }}</td>
              <td class="max-w-[16rem] truncate" :title="g.now">
                {{ g.now || '--' }}
              </td>
              <td class="max-w-[16rem] truncate" :title="g.target || ''">
                {{ g.target || '--' }}
              </td>
              <td :class="scoreClass(g.score)">{{ g.score ?? '--' }}</td>
              <td>{{ g.qualified_count ?? 0 }}</td>
              <td class="text-xs">
                <span
                  v-if="g.frozen_until && g.frozen_until * 1000 > Date.now()"
                  class="badge badge-sm badge-warning"
                >
                  {{ fmtTime(g.frozen_until) }}
                </span>
                <span v-else class="text-base-content/30">--</span>
              </td>
              <td>
                <div class="flex flex-wrap gap-1">
                  <button
                    v-if="g.frozen_until && g.frozen_until * 1000 > Date.now()"
                    class="btn btn-ghost btn-xs"
                    :disabled="saving"
                    @click="unfreezeGroup(g.name)"
                  >
                    解除
                  </button>
                  <button
                    v-if="g.pool_active && g.current_in_pool === false && g.now"
                    class="btn btn-ghost btn-xs"
                    :disabled="saving"
                    @click="addCurrentToPool(g)"
                  >
                    加入候选池
                  </button>
                  <button
                    v-if="g.pool_active && g.current_in_pool === false"
                    class="btn btn-ghost btn-xs"
                    :disabled="saving"
                    @click="switchPoolBest(g.name)"
                  >
                    切到池内最佳
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- Recommend tab -->
    <template v-if="activeTab === 'recommend'">
      <RecommendPanel />
    </template>

    <!-- Resources tab -->
    <template v-if="activeTab === 'resources'">
      <ResourcesPanel />
    </template>

    <!-- Research tab -->
    <template v-if="activeTab === 'research'">
      <ResearchPanel />
    </template>

    <!-- Overview tab -->
    <template v-if="activeTab === 'overview'">
      <OverviewPanel />
    </template>

    <!-- Sets tab -->
    <template v-if="activeTab === 'sets'">
      <SetsPanel />
    </template>

    <!-- Traffic tab -->
    <template v-if="activeTab === 'traffic'">
      <TrafficPanel />
    </template>

    <!-- Rule builder (v2) -->
    <template v-if="activeTab === 'rules2'">
      <RuleBuilder />
    </template>

    <!-- Charts tab -->
    <template v-if="activeTab === 'charts'">
      <div class="flex flex-wrap items-center gap-2 text-xs">
        <span class="text-base-content/50">
          图表对象：{{ chartSelection.length }} 个（在“总览”里勾选）
        </span>
        <button class="btn btn-ghost btn-xs" @click="activeTab = 'overview'">
          去总览勾选
        </button>
        <label class="flex items-center gap-1">
          时间范围
          <select
            v-model.number="chartRangeHours"
            class="select-bordered select select-sm"
            @change="loadCharts()"
          >
            <option :value="1">1 小时</option>
            <option :value="6">6 小时</option>
            <option :value="24">24 小时</option>
          </select>
        </label>
        <button class="btn btn-ghost btn-sm" @click="loadCharts()">
          <IconRefresh class="h-4 w-4" />刷新图表
        </button>
      </div>

      <div class="grid grid-cols-1 gap-4">
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">实时流量波形</div>
          <ChartBox :options="trafficOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">分数趋势（多对象对比）</div>
          <ChartBox :options="scoreOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">合格节点数（多对象对比）</div>
          <ChartBox :options="qualifiedOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">连接数曲线</div>
          <ChartBox :options="connectionsOptions" />
        </div>

        <div
          v-for="chart in latencyCharts"
          :key="`lat-${chart.key}`"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
        >
          <div
            class="mb-2 flex flex-wrap items-center justify-between gap-2 text-sm font-medium"
          >
            <span>延迟曲线 · {{ chart.title }}</span>
            <span class="text-xs text-base-content/50">
              评分前 5 节点 · 红色 ★ 为当前使用节点
            </span>
          </div>
          <ChartBox v-if="chart.members.length" :options="chart.options" />
          <div v-else class="p-4 text-center text-xs text-base-content/50">
            该对象暂无节点数据。
          </div>
        </div>

        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">机场流量堆叠（下行）</div>
          <ChartBox :options="providerTrafficOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">使用节点时间轴</div>
          <ChartBox :options="usageOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">执行耗时（每轮）</div>
          <ChartBox :options="tickOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">分数分布（前 20 节点）</div>
          <ChartBox :options="distributionOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">切换时间线（每小时次数）</div>
          <ChartBox :options="decisionOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">机场剩余额度（手填）</div>
          <ChartBox :options="quotaOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">规则命中时间线</div>
          <ChartBox :options="ruleHitOptions" />
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">通知发送统计</div>
          <ChartBox :options="notifyOptions" />
        </div>

        <div
          v-for="item in heatmapGroups"
          :key="`heat-${item.key}`"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
        >
          <div class="mb-2 text-sm font-medium">
            延迟热力图 · {{ item.title }}（评分前 8 节点）
          </div>
          <LatencyHeatmap :members="item.members" :hours="chartRangeHours" />
        </div>
      </div>
    </template>

    <!-- Rules tab -->
    <template v-if="activeTab === 'rules'">
      <div class="flex flex-wrap items-center gap-2">
        <button class="btn btn-primary btn-sm" @click="addRule">
          <IconPlus class="h-4 w-4" />新增规则
        </button>
        <button class="btn btn-sm" :disabled="saving" @click="testRules">
          <IconPlayerPlay class="h-4 w-4" />试算
        </button>
        <button class="btn btn-sm" :disabled="saving" @click="saveRules">
          <IconCheck class="h-4 w-4" />保存规则
        </button>
        <span class="text-xs text-base-content/50">
          从上到下，先命中先执行；子规则最多 3 层
        </span>
      </div>

      <div
        v-if="testResults.length"
        class="rounded-2xl border border-info/30 bg-info/10 p-4 text-xs"
      >
        <div class="mb-2 font-medium">试算结果（不执行切换）</div>
        <div v-for="(r, i) in testResults" :key="i" class="mb-1">
          <span
            class="badge badge-sm"
            :class="r.matched ? 'badge-success' : 'badge-ghost'"
          >
            {{ r.matched ? '命中' : '未命中' }}
          </span>
          <span class="ml-2 font-medium">{{ r.name || `规则 ${i + 1}` }}</span>
          <span class="ml-2 text-base-content/60">
            合格 {{ r.metrics.group_qualified_count ?? '--' }} · 平均分
            {{ r.metrics.group_avg_score ?? '--' }} · 失败率
            {{ r.metrics.group_fail_rate ?? '--' }}% · 当前分
            {{ r.metrics.current_score ?? '--' }} · 领先
            {{ r.metrics.score_delta ?? '--' }}
          </span>
        </div>
      </div>

      <div
        v-if="!rules.length"
        class="rounded-2xl border border-dashed border-base-content/15 p-8 text-center text-sm text-base-content/50"
      >
        还没有规则。点击“新增规则”，用下拉框点选条件和动作。
      </div>

      <div
        v-for="(rule, index) in rules"
        :key="index"
        class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
      >
        <div class="mb-3 flex flex-wrap items-center gap-2">
          <span class="badge badge-sm badge-neutral">#{{ index + 1 }}</span>
          <input
            v-model="rule.name"
            class="input-bordered input w-48 input-sm"
            placeholder="规则名称"
          />
          <label class="flex cursor-pointer items-center gap-1 text-xs">
            <input
              v-model="rule.enabled"
              type="checkbox"
              class="toggle toggle-sm"
            />
            启用
          </label>
          <span class="ml-auto flex gap-1">
            <button
              class="btn btn-ghost btn-xs"
              :disabled="index === 0"
              @click="moveRule(index, -1)"
            >
              <IconArrowUp class="h-4 w-4" />
            </button>
            <button
              class="btn btn-ghost btn-xs"
              :disabled="index === rules.length - 1"
              @click="moveRule(index, 1)"
            >
              <IconArrowDown class="h-4 w-4" />
            </button>
            <button
              class="btn btn-ghost text-error btn-xs"
              @click="removeRule(index)"
            >
              <IconTrash class="h-4 w-4" />
            </button>
          </span>
        </div>

        <div class="mb-3 flex flex-wrap items-center gap-2 text-xs">
          <span class="text-base-content/50">评估来源组</span>
          <select v-model="rule.group" class="select-bordered select select-sm">
            <option v-for="g in targetGroupNames" :key="g" :value="g">
              {{ g }}
            </option>
          </select>
          <span class="text-base-content/50">机场（可选）</span>
          <select
            v-model="rule.provider"
            class="select-bordered select select-sm"
          >
            <option value="">无</option>
            <option v-for="p in providers" :key="p.name" :value="p.name">
              {{ p.name }}
            </option>
          </select>
        </div>

        <div class="mb-3 rounded-xl bg-base-100/40 p-2">
          <div class="mb-1 text-xs text-base-content/50">条件</div>
          <ConditionNode
            :node="rule.condition"
            :metrics="metrics"
            :operators="operators"
            :depth="1"
            @update:node="(value) => (rule.condition = value)"
          />
        </div>

        <div class="flex flex-wrap items-center gap-2 text-xs">
          <span class="text-base-content/50">动作</span>
          <select
            v-model="rule.action.type"
            class="select-bordered select select-sm"
          >
            <option value="switch">切换策略组</option>
            <option value="alert">只告警不切换</option>
          </select>
          <template v-if="rule.action.type === 'switch'">
            <select
              v-model="rule.action.group"
              class="select-bordered select select-sm"
            >
              <option v-for="g in targetGroupNames" :key="g" :value="g">
                {{ g }}
              </option>
            </select>
            <span class="text-base-content/50">切到</span>
            <select
              v-model="rule.action.to"
              class="select-bordered select select-sm"
            >
              <option
                v-for="t in actionTargets"
                :key="t.value"
                :value="t.value"
              >
                {{ t.label }}
              </option>
            </select>
          </template>
        </div>
      </div>
    </template>

    <!-- Settings tab -->
    <template v-if="activeTab === 'settings' && settings">
      <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <!-- scoring -->
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-1 font-medium">评分权重</div>
          <p class="mb-3 text-xs text-base-content/50">
            三项按总和归一，默认 50 / 30 / 20。
          </p>
          <label class="mb-2 block text-xs">
            延迟 {{ settings.scoring.weights.latency }}
            <span class="text-base-content/40"
              >（归一后 {{ normalizedWeights.latency }}%）</span
            >
            <input
              v-model.number="settings.scoring.weights.latency"
              type="range"
              min="0"
              max="100"
              class="range w-full range-sm"
            />
          </label>
          <label class="mb-2 block text-xs">
            稳定性 {{ settings.scoring.weights.stability }}
            <span class="text-base-content/40"
              >（归一后 {{ normalizedWeights.stability }}%）</span
            >
            <input
              v-model.number="settings.scoring.weights.stability"
              type="range"
              min="0"
              max="100"
              class="range w-full range-sm"
            />
          </label>
          <label class="mb-3 block text-xs">
            成功率 {{ settings.scoring.weights.successRate }}
            <span class="text-base-content/40"
              >（归一后 {{ normalizedWeights.successRate }}%）</span
            >
            <input
              v-model.number="settings.scoring.weights.successRate"
              type="range"
              min="0"
              max="100"
              class="range w-full range-sm"
            />
          </label>
          <div class="mb-3 flex flex-wrap items-center gap-3 text-xs">
            <label class="flex items-center gap-1">
              评分模式
              <select
                v-model="settings.scoring.score_mode"
                class="select-bordered select select-xs"
              >
                <option value="window">窗口聚合</option>
                <option value="recent">最近 N 次</option>
              </select>
            </label>
            <label
              v-if="settings.scoring.score_mode === 'recent'"
              class="flex items-center gap-1"
            >
              最近 N 次
              <input
                v-model.number="settings.scoring.recent_n"
                type="number"
                min="2"
                max="30"
                class="input-bordered input w-16 input-xs"
              />
            </label>
            <span class="text-base-content/40">
              窗口聚合看统计窗口；最近 N 次只看最新 N
              条样本，两种模式都可叠加健康门槛。
            </span>
          </div>
          <div class="mb-3 flex flex-wrap items-center gap-2 text-xs">
            <label class="flex items-center gap-1">
              评分方案
              <select
                v-model="settings.scoring.score_plan"
                class="select-bordered select select-xs"
              >
                <option value="classic">经典（延迟 + 稳定 + 成功）</option>
                <option value="overlay">叠加（基础分 + 颜色修正）</option>
                <option value="independent">独立（延迟 + 颜色质量）</option>
              </select>
            </label>
            <span class="text-base-content/40">
              {{
                settings.scoring.score_plan === 'classic'
                  ? '只使用原有三项权重，不应用颜色修正'
                  : settings.scoring.score_plan === 'overlay'
                    ? '基础三项分 + 颜色修正（推荐）'
                    : '延迟分 + 颜色序列质量，替代稳定性/成功率权重'
              }}
            </span>
            <span class="badge badge-xs badge-info">
              基础分低于
              {{
                (
                  Number(settings.scoring.qualified_score || 0) +
                  Number(settings.scoring.color?.latest_red_penalty || 0) *
                    Number(settings.scoring.color?.intensity ?? 1)
                ).toFixed(0)
              }}
              的最新红节点会低于合格线
            </span>
          </div>
          <div class="flex flex-wrap items-center gap-3 text-xs">
            <label class="flex items-center gap-1">
              合格分数线
              <input
                v-model.number="settings.scoring.qualified_score"
                type="number"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              最小样本数
              <input
                v-model.number="settings.scoring.min_samples"
                type="number"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              统计窗口（分钟）
              <input
                v-model.number="settings.scoring.window_minutes"
                type="number"
                class="input-bordered input w-20 input-xs"
              />
            </label>
          </div>
          <div class="mt-3 rounded-xl bg-base-100/40 p-2">
            <div class="mb-1 flex flex-wrap items-center gap-2 text-xs">
              <span class="font-medium">最近健康门槛</span>
              <label class="flex cursor-pointer items-center gap-1">
                <input
                  v-model="settings.scoring.health_gate.enabled"
                  type="checkbox"
                  class="toggle toggle-xs"
                />
                启用
              </label>
              <span class="text-base-content/40">
                最近 N 次测速不达标（失败或延迟为 0）的节点不参与最佳推荐
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-3 text-xs">
              <label class="flex items-center gap-1">
                最近 N 次
                <input
                  v-model.number="settings.scoring.health_gate.last_n"
                  type="number"
                  min="1"
                  max="20"
                  class="input-bordered input w-14 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                允许失败次数
                <input
                  v-model.number="settings.scoring.health_gate.max_fail"
                  type="number"
                  min="0"
                  max="20"
                  class="input-bordered input w-14 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                最近成功率下限（%）
                <input
                  v-model.number="settings.scoring.health_gate.min_success_pct"
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                延迟分下限（0=不限）
                <input
                  v-model.number="
                    settings.scoring.health_gate.min_latency_score
                  "
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                稳定性分下限（0=不限）
                <input
                  v-model.number="
                    settings.scoring.health_gate.min_stability_score
                  "
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
            </div>
          </div>
        </div>

        <!-- color scoring -->
        <div
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium"
              >颜色评分（最近颜色 / 连续性 / 新鲜度）</span
            >
            <span class="badge badge-xs badge-success"
              >绿 ≤ {{ settings.scoring.color?.green_max_ms }}ms</span
            >
            <span class="badge badge-xs badge-warning"
              >黄 ≤ {{ settings.scoring.color?.yellow_max_ms }}ms</span
            >
            <span class="badge badge-xs badge-error"
              >红 &gt; 黄阈值 或 失败/超时</span
            >
          </div>
          <p class="mb-3 text-xs text-base-content/50">
            阈值、奖惩、窗口全部保存到路由器，换浏览器/重启仍生效；修改后保存，研究页可先试算不保存。
            最新一期 = 主评分 URL 最近一条测速；最新样本超过采样新鲜度（{{
              settings.sampling?.stale_minutes ?? 10
            }}
            分钟）视为过期，不评分不推荐。
          </p>
          <div
            class="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4"
          >
            <label class="flex flex-col gap-1">
              绿阈值（≤ 此延迟为绿，ms）
              <input
                v-model.number="settings.scoring.color.green_max_ms"
                type="number"
                min="1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              黄阈值（≤ 此延迟为黄，超过为红，ms）
              <input
                v-model.number="settings.scoring.color.yellow_max_ms"
                type="number"
                min="1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              颜色窗口（分钟，只取窗口内样本）
              <input
                v-model.number="settings.scoring.color.window_minutes"
                type="number"
                min="1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              观察最近 N 次
              <input
                v-model.number="settings.scoring.color.observe_n"
                type="number"
                min="1"
                max="30"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              连续绿每次奖励（分）
              <input
                v-model.number="settings.scoring.color.green_reward"
                type="number"
                step="0.1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              连续绿奖励上限（分）
              <input
                v-model.number="settings.scoring.color.green_reward_cap"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              连续绿封顶次数（达到后不再涨）
              <input
                v-model.number="settings.scoring.color.green_reward_max_streak"
                type="number"
                min="1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              最新黄扣分（分）
              <input
                v-model.number="settings.scoring.color.latest_yellow_penalty"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              最新红扣分（分）
              <input
                v-model.number="settings.scoring.color.latest_red_penalty"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              其他黄每个扣分
              <input
                v-model.number="settings.scoring.color.other_yellow_penalty"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              其他红每个扣分
              <input
                v-model.number="settings.scoring.color.other_red_penalty"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              其他黄红累计扣分上限
              <input
                v-model.number="settings.scoring.color.penalty_cap"
                type="number"
                step="1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              断档间隔（分钟）
              <input
                v-model.number="settings.scoring.color.gap_minutes"
                type="number"
                min="1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              每处断档扣分
              <input
                v-model.number="settings.scoring.color.gap_penalty"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              断档扣分上限
              <input
                v-model.number="settings.scoring.color.gap_penalty_cap"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              连续红 ≥2 额外扣分
              <input
                v-model.number="settings.scoring.color.red_streak_penalty"
                type="number"
                step="0.5"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              连续红 ≥N 标“仅兜底”（不禁止，最后选）
              <input
                v-model.number="settings.scoring.color.fallback_red_streak"
                type="number"
                min="1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              颜色强度（0–2，默认 1）
              <input
                v-model.number="settings.scoring.color.intensity"
                type="number"
                min="0"
                max="2"
                step="0.1"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              最旧样本年龄权重（0–1）
              <input
                v-model.number="settings.scoring.color.recency_decay_floor"
                type="number"
                min="0"
                max="1"
                step="0.05"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              红后回绿迟滞（第几次绿才恢复奖励）
              <input
                v-model.number="settings.scoring.color.green_recovery_delay"
                type="number"
                min="0"
                max="10"
                class="input-bordered input input-sm"
              />
            </label>
          </div>
          <div class="mt-3 flex flex-wrap items-center gap-4 text-xs">
            <label class="flex cursor-pointer items-center gap-1">
              <input
                v-model="settings.scoring.color.gap_adaptive"
                type="checkbox"
                class="toggle toggle-xs"
              />
              断档自适应（max(设定间隔, 采样周期×2)）
            </label>
            <label class="flex cursor-pointer items-center gap-1">
              <input
                v-model="settings.scoring.color.red_debounce"
                type="checkbox"
                class="toggle toggle-xs"
              />
              红防抖（仅连续红 ≥2 才额外扣）
            </label>
            <label class="flex cursor-pointer items-center gap-1">
              <input
                v-model="settings.scoring.color.recency_decay"
                type="checkbox"
                class="toggle toggle-xs"
              />
              样本年龄衰减（越旧权重越低）
            </label>
          </div>
          <div class="mt-2 text-xs text-base-content/40">
            叠加：最终分 = clamp(基础分 + 连续绿奖励 - 最新黄/红扣分 -
            其他黄红扣分 - 断档扣分 - 连续红额外扣分, 0, 100)。
            独立：延迟分与颜色质量分按权重合并。红不禁止推荐；连续红达到阈值仅作最后兜底。
          </div>
        </div>

        <!-- sampling / freeze / dry run -->
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-1 font-medium">采样与保护</div>
          <p class="mb-3 text-xs text-base-content/50">
            优先读内核数据；补测只在必要时发生。
          </p>
          <div class="mb-3 flex flex-wrap items-center gap-3 text-xs">
            <label class="flex items-center gap-1">
              最小测试间隔（秒）
              <input
                v-model.number="settings.sampling.min_test_interval_sec"
                type="number"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              数据新鲜度（分钟）
              <input
                v-model.number="settings.sampling.stale_minutes"
                type="number"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              轮询间隔（秒）
              <input
                v-model.number="settings.sampling.poll_seconds"
                type="number"
                class="input-bordered input w-20 input-xs"
              />
            </label>
          </div>
          <div class="mb-3 flex flex-wrap items-center gap-3 text-xs">
            <label class="flex cursor-pointer items-center gap-1">
              <input
                v-model="settings.freeze.enabled"
                type="checkbox"
                class="toggle toggle-sm"
              />
              手动切换后冻结
            </label>
            <label class="flex items-center gap-1">
              时长（小时）
              <input
                v-model.number="settings.freeze.hours"
                type="number"
                class="input-bordered input w-16 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              干跑（小时）
              <input
                v-model.number="settings.dry_run.hours"
                type="number"
                class="input-bordered input w-16 input-xs"
              />
            </label>
          </div>
          <div class="mb-3 flex flex-wrap items-center gap-3 text-xs">
            <label class="flex items-center gap-1">
              冷却（秒）
              <input
                v-model.number="settings.anti_flap.cooldown_sec"
                type="number"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              每小时最多切
              <input
                v-model.number="settings.anti_flap.max_switches_per_hour"
                type="number"
                class="input-bordered input w-14 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              领先分数
              <input
                v-model.number="settings.anti_flap.margin"
                type="number"
                class="input-bordered input w-14 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              连续确认轮数
              <input
                v-model.number="settings.anti_flap.confirm_rounds"
                type="number"
                class="input-bordered input w-14 input-xs"
              />
            </label>
          </div>
          <div class="mb-3 flex flex-wrap items-center gap-3 text-xs">
            <label class="flex items-center gap-1">
              规则目录体检自动刷新（秒，0=关闭）
              <input
                v-model.number="settings.ui.rule_preview_refresh_sec"
                type="number"
                min="0"
                max="300"
                class="input-bordered input w-16 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              日志去重（分钟，同规则同组同结果）
              <input
                v-model.number="settings.ui.log_dedupe_minutes"
                type="number"
                min="0"
                max="120"
                class="input-bordered input w-16 input-xs"
              />
            </label>
            <span class="text-base-content/40">
              在“规则画布”顶部也可直接改，修改即保存
            </span>
          </div>
          <div class="mb-3 rounded-xl bg-base-100/40 p-2">
            <div class="mb-2 flex flex-wrap items-center gap-2 text-xs">
              <span class="font-medium">主动补测（内核没有数据时）</span>
              <label class="flex cursor-pointer items-center gap-1">
                <input
                  v-model="settings.sampling.active.enabled"
                  type="checkbox"
                  class="toggle toggle-xs"
                />
                启用
              </label>
              <span class="text-base-content/40">
                只测“按组管理”里启用组的节点，默认关闭。
              </span>
              <button
                class="btn btn-ghost btn-xs"
                :disabled="saving"
                @click="probeNow"
              >
                立即补测一次
              </button>
            </div>
            <div class="flex flex-wrap items-center gap-3 text-xs">
              <label class="flex items-center gap-1">
                过期阈值（分钟）
                <input
                  v-model.number="settings.sampling.active.stale_minutes"
                  type="number"
                  class="input-bordered input w-16 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                每轮上限（个）
                <input
                  v-model.number="settings.sampling.active.max_nodes"
                  type="number"
                  class="input-bordered input w-16 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                并发
                <input
                  v-model.number="settings.sampling.active.concurrency"
                  type="number"
                  class="input-bordered input w-14 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                单次超时（毫秒）
                <input
                  v-model.number="settings.sampling.active.timeout_ms"
                  type="number"
                  class="input-bordered input w-20 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                最小间隔（秒）
                <input
                  v-model.number="settings.sampling.active.min_interval_sec"
                  type="number"
                  class="input-bordered input w-16 input-xs"
                />
              </label>
            </div>
            <div class="mt-2 flex flex-wrap items-center gap-3 text-xs">
              <label class="flex items-center gap-1">
                闲时时段
                <input
                  v-model="settings.sampling.active.idle_window"
                  placeholder="02:00-06:00"
                  class="input-bordered input w-28 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                闲时每轮上限
                <input
                  v-model.number="settings.sampling.active.idle_max_nodes"
                  type="number"
                  class="input-bordered input w-16 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                闲时并发
                <input
                  v-model.number="settings.sampling.active.idle_concurrency"
                  type="number"
                  class="input-bordered input w-14 input-xs"
                />
              </label>
              <label class="flex flex-1 items-center gap-1">
                测速地址
                <input
                  v-model="settings.sampling.active.test_url"
                  placeholder="留空用默认"
                  class="input-bordered input min-w-40 flex-1 input-xs"
                />
              </label>
            </div>
            <div class="mt-1 text-xs text-base-content/40">
              最近一次补测：{{ fmtTime(status?.active_probe?.last_ts) }} ·
              {{ status?.active_probe?.note || '--' }}
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <label class="flex cursor-pointer items-center gap-1">
              <input
                v-model="settings.manage_all_groups"
                type="checkbox"
                class="toggle toggle-sm"
              />
              管理所有策略组
            </label>
            <span class="text-base-content/40">关闭时只管理下方勾选的组</span>
            <button
              class="btn btn-primary btn-sm"
              :disabled="saving"
              @click="saveSettings"
            >
              保存设置
            </button>
            <button
              class="btn btn-ghost btn-sm"
              :disabled="saving"
              @click="resetDryRun"
            >
              重置干跑
            </button>
            <button
              class="btn btn-ghost btn-sm"
              :disabled="saving"
              @click="endDryRun"
            >
              提前结束干跑
            </button>
          </div>
        </div>

        <!-- groups opt-in -->
        <div
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 lg:col-span-2"
        >
          <div class="mb-1 font-medium">按组管理</div>
          <p class="mb-3 text-xs text-base-content/50">
            不开启“管理所有策略组”时，只有勾选的组会被自动切换；状态页仍会显示所有组的推荐。
          </p>
          <div class="grid grid-cols-2 gap-1 sm:grid-cols-3 lg:grid-cols-4">
            <div
              v-for="name in targetGroupNames"
              :key="name"
              class="flex items-center gap-1 truncate text-xs"
            >
              <label
                class="flex cursor-pointer items-center gap-1"
                title="纳入智能调度管理"
              >
                <input
                  v-model="settings.groups[name].enabled"
                  type="checkbox"
                  class="checkbox checkbox-xs"
                />
                <span>管理</span>
              </label>
              <label
                class="flex cursor-pointer items-center gap-1"
                title="允许手动切换后冻结该组"
              >
                <input
                  v-model="settings.groups[name].freeze_enabled"
                  type="checkbox"
                  class="checkbox checkbox-xs"
                />
                <span>冻结</span>
              </label>
              <label
                class="flex cursor-pointer items-center gap-1"
                title="关闭自动评分选择，只由规则切换该组"
              >
                <input
                  v-model="settings.groups[name].rule_only"
                  type="checkbox"
                  class="checkbox checkbox-xs"
                />
                <span>仅规则</span>
              </label>
              <span class="truncate" :title="name">{{ name }}</span>
            </div>
          </div>
          <div v-if="poolGroups.length" class="mt-4">
            <div class="mb-1 text-xs text-base-content/50">
              候选池（仅“组套组”的策略组）：白名单优先；候选池为空时用空池兜底；都没有则回到全部直接成员。
            </div>
            <div
              v-for="g in poolGroups"
              :key="g.name"
              class="mb-2 rounded-xl bg-base-100/40 p-2 text-xs"
            >
              <details>
                <summary class="cursor-pointer">
                  {{ g.name }} · 已选
                  {{ settings.groups[g.name]?.candidates?.length || 0 }} /
                  {{ g.direct_groups?.length || 0 }}
                  <span
                    v-if="settings.groups[g.name]?.fallback_group"
                    class="text-base-content/50"
                  >
                    · 空池兜底 {{ settings.groups[g.name].fallback_group }}
                  </span>
                </summary>
                <div class="mt-2 flex flex-wrap gap-2">
                  <label
                    v-for="child in g.direct_groups"
                    :key="child"
                    class="flex cursor-pointer items-center gap-1"
                  >
                    <input
                      v-model="settings.groups[g.name].candidates"
                      type="checkbox"
                      class="checkbox checkbox-xs"
                      :value="child"
                    />
                    <span>{{ child }}</span>
                  </label>
                </div>
                <label class="mt-2 flex flex-wrap items-center gap-1">
                  空池兜底策略组
                  <select
                    v-model="settings.groups[g.name].fallback_group"
                    class="select-bordered select select-xs"
                  >
                    <option value="">不设置（回到全部直接成员）</option>
                    <option
                      v-for="child in g.direct_groups"
                      :key="child"
                      :value="child"
                    >
                      {{ child }}
                    </option>
                  </select>
                </label>
              </details>
            </div>
          </div>
          <div class="mt-4">
            <div class="mb-1 text-xs text-base-content/50">
              组级颜色阈值覆盖（留空继承全局；只影响该组推荐与规则解析）
            </div>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div
                v-for="name in targetGroupNames"
                :key="`ct-${name}`"
                class="rounded-xl bg-base-100/40 p-2 text-xs"
              >
                <div class="mb-1 truncate font-medium" :title="name">
                  {{ name }}
                </div>
                <div class="flex flex-wrap items-center gap-2">
                  <label class="flex items-center gap-1">
                    绿≤
                    <input
                      v-model.number="
                        settings.groups[name].color_thresholds.green_max_ms
                      "
                      type="number"
                      placeholder="继承"
                      class="input-bordered input w-16 input-xs"
                    />
                  </label>
                  <label class="flex items-center gap-1">
                    黄≤
                    <input
                      v-model.number="
                        settings.groups[name].color_thresholds.yellow_max_ms
                      "
                      type="number"
                      placeholder="继承"
                      class="input-bordered input w-16 input-xs"
                    />
                  </label>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- telegram -->
        <div
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 lg:col-span-2"
        >
          <div class="mb-1 font-medium">Telegram 通知</div>
          <p class="mb-3 text-xs text-base-content/50">
            默认走本机 7890 代理；Token 只存路由器，页面不返回明文，留空不修改。
          </p>
          <div
            class="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4"
          >
            <label class="flex items-center gap-2">
              <input
                v-model="settings.telegram.enabled"
                type="checkbox"
                class="toggle toggle-sm"
              />
              启用
            </label>
            <label class="flex flex-col gap-1">
              Bot Token
              <input
                v-model="settings.telegram.token"
                type="password"
                :placeholder="
                  settings._secrets_configured?.telegram_token
                    ? '已配置，留空不修改'
                    : '未配置'
                "
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              Chat ID
              <input
                v-model="settings.telegram.chat_id"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex flex-col gap-1">
              代理地址
              <input
                v-model="settings.telegram.proxy"
                class="input-bordered input input-sm"
              />
            </label>
          </div>
          <div class="mt-3 flex flex-wrap gap-3 text-xs">
            <label
              v-for="(value, key) in settings.telegram.events"
              :key="key"
              class="flex cursor-pointer items-center gap-1"
            >
              <input
                v-model="settings.telegram.events[key]"
                type="checkbox"
                class="checkbox checkbox-xs"
              />
              {{ key }}
            </label>
            <label class="flex items-center gap-1">
              每小时上限
              <input
                v-model.number="settings.telegram.max_per_hour"
                type="number"
                class="input-bordered input w-16 input-xs"
              />
            </label>
            <button class="btn btn-sm" :disabled="saving" @click="saveTelegram">
              保存通知
            </button>
            <button class="btn btn-ghost btn-sm" @click="testTelegram">
              发测试消息
            </button>
          </div>
        </div>

        <!-- manual provider quota -->
        <div
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 lg:col-span-2"
        >
          <div class="mb-1 font-medium">机场额度（手工填写）</div>
          <p class="mb-3 text-xs text-base-content/50">
            程序不自行统计流量，只读这里填的数字用于规则判断。
          </p>
          <div class="overflow-auto">
            <table class="table table-xs">
              <thead>
                <tr>
                  <th>机场</th>
                  <th>总额度 GB</th>
                  <th>已用 GB</th>
                  <th>到期日</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="p in providers" :key="p.name">
                  <td>{{ p.name }}</td>
                  <td>
                    <input
                      v-model.number="
                        settings.providers_manual[p.name].total_gb
                      "
                      type="number"
                      class="input-bordered input w-24 input-xs"
                    />
                  </td>
                  <td>
                    <input
                      v-model.number="settings.providers_manual[p.name].used_gb"
                      type="number"
                      class="input-bordered input w-24 input-xs"
                    />
                  </td>
                  <td>
                    <input
                      v-model="settings.providers_manual[p.name].expire_at"
                      type="date"
                      class="input-bordered input input-xs"
                    />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- database -->
        <div
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">数据库与存储</span>
            <span v-if="storage" class="badge badge-ghost badge-xs">
              {{ storage.db_size_mb }} MB / {{ storage.limits?.max_mb }} MB
            </span>
            <span
              v-if="storage"
              class="badge badge-xs"
              :class="storage.writable ? 'badge-success' : 'badge-error'"
            >
              {{ storage.writable ? '当前目录可写' : '当前目录不可写' }}
            </span>
            <button class="btn btn-ghost btn-xs" @click="loadStorage">
              刷新存储信息
            </button>
          </div>
          <p class="mb-3 text-xs text-base-content/50">
            默认数据库在
            <code>{{
              storage?.db_path || '/opt/router-ui/data/agent.db'
            }}</code>。
            修改路径后需要重启调度程序才生效，新路径会创建一个空数据库，旧数据不会自动迁移。
          </p>
          <div class="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
            <label class="flex flex-col gap-1 sm:col-span-2">
              数据库路径（留空 = 数据目录下的 agent.db）
              <input
                v-model="settings.database.path"
                placeholder="/opt/router-ui/data/agent.db"
                class="input-bordered input input-sm"
              />
            </label>
            <label class="flex items-center gap-1">
              样本保留（天）
              <input
                v-model.number="settings.database.samples_days"
                type="number"
                min="1"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              决策保留（天）
              <input
                v-model.number="settings.database.decisions_days"
                type="number"
                min="1"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              评分快照保留（天）
              <input
                v-model.number="settings.database.snapshots_days"
                type="number"
                min="1"
                class="input-bordered input w-20 input-xs"
              />
            </label>
            <label class="flex items-center gap-1">
              数据库上限（MB）
              <input
                v-model.number="settings.database.max_mb"
                type="number"
                min="10"
                class="input-bordered input w-24 input-xs"
              />
            </label>
          </div>

          <div v-if="storage?.candidates?.length" class="mt-3 overflow-auto">
            <table class="table table-xs">
              <thead>
                <tr>
                  <th>候选目录</th>
                  <th>存在</th>
                  <th>可写</th>
                  <th>可用 / 总量</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in storage.candidates" :key="item.path">
                  <td class="break-all">{{ item.path }}</td>
                  <td>{{ item.exists ? '是' : '否' }}</td>
                  <td>
                    <span
                      class="badge badge-xs"
                      :class="item.writable ? 'badge-success' : 'badge-error'"
                    >
                      {{ item.writable ? '可写' : '不可写' }}
                    </span>
                  </td>
                  <td>
                    {{ item.free_gb ?? '--' }} / {{ item.total_gb ?? '--' }} GB
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="mt-3 flex flex-wrap items-center gap-2">
            <button
              class="btn btn-primary btn-sm"
              :disabled="saving"
              @click="saveSettings"
            >
              保存数据库设置
            </button>
            <button
              class="btn btn-sm btn-warning"
              :disabled="saving"
              @click="restartAgent"
            >
              立即重启调度程序
            </button>
            <span class="text-xs text-base-content/40">
              重启由 procd 自动拉起，约 5 秒不可用。
            </span>
          </div>
        </div>

        <!-- config backup / node data export -->
        <div
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">配置备份与数据导出</span>
            <button
              class="btn btn-ghost btn-xs"
              :disabled="saving"
              @click="downloadDiagnostic"
            >
              下载诊断包
            </button>
          </div>
          <p class="mb-2 text-xs text-base-content/50">
            导出配置默认脱敏（不含 Telegram Token / mihomo
            Secret）；导入前自动备份旧配置，敏感字段留空保持现有。
          </p>
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <button class="btn btn-sm" @click="downloadConfig(false)">
              导出配置（脱敏）
            </button>
            <button class="btn btn-ghost btn-sm" @click="downloadConfig(true)">
              导出配置（含敏感）
            </button>
            <button
              class="btn btn-sm"
              :disabled="saving"
              @click="pickConfigFile"
            >
              导入配置
            </button>
            <input
              ref="configFileInput"
              type="file"
              accept=".json,application/json"
              class="hidden"
              @change="importConfig"
            />
            <button class="btn btn-sm" :disabled="saving" @click="backupDb">
              备份数据库
            </button>
            <button
              class="btn btn-ghost btn-sm"
              :disabled="saving"
              @click="pruneDb"
            >
              立即清理数据库
            </button>
            <button class="btn btn-ghost btn-sm" @click="loadDbStats">
              刷新清理统计
            </button>
          </div>
          <div v-if="dbStats" class="mt-2 text-xs text-base-content/60">
            库大小 {{ dbStats.size_mb }} MB / {{ dbStats.limits?.max_mb }} MB ·
            样本 {{ dbStats.tables?.samples ?? '--' }} 条 · 决策
            {{ dbStats.tables?.decisions ?? '--' }} 条 · 快照
            {{ dbStats.tables?.node_score_snapshots ?? '--' }} 条
            <span v-if="dbStats.last_prune">
              · 上次清理 {{ fmtTime(dbStats.last_prune.ts) }}，删除样本
              {{ dbStats.last_prune.deleted?.samples ?? 0 }} 条，库
              {{ dbStats.last_prune.size_mb ?? '--' }} MB
            </span>
          </div>

          <div class="mt-3 rounded-xl bg-base-100/40 p-2 text-xs">
            <div class="mb-2 font-medium">
              节点数据包导出（ZIP：节点清单 / 测速时间线 / 评分快照 / 当前配置）
            </div>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <div class="mb-1 text-base-content/50">策略组</div>
                <div class="max-h-28 space-y-1 overflow-auto">
                  <label
                    v-for="g in groups.filter((x) => x.name !== 'GLOBAL')"
                    :key="`eg-${g.name}`"
                    class="flex cursor-pointer items-center gap-1"
                  >
                    <input
                      type="checkbox"
                      class="checkbox checkbox-xs"
                      :checked="exportGroups.includes(g.name)"
                      @change="toggleExportGroup(g.name)"
                    />
                    <span class="truncate" :title="g.name">{{ g.name }}</span>
                  </label>
                </div>
              </div>
              <div>
                <div class="mb-1 text-base-content/50">代理提供商</div>
                <div class="max-h-28 space-y-1 overflow-auto">
                  <label
                    v-for="p in providers"
                    :key="`ep-${p.name}`"
                    class="flex cursor-pointer items-center gap-1"
                  >
                    <input
                      type="checkbox"
                      class="checkbox checkbox-xs"
                      :checked="exportProviders.includes(p.name)"
                      @change="toggleExportProvider(p.name)"
                    />
                    <span class="truncate" :title="p.name">{{ p.name }}</span>
                  </label>
                </div>
              </div>
            </div>
            <div class="mt-2 flex flex-wrap items-center gap-2">
              <button class="btn btn-primary btn-sm" @click="exportPack">
                导出节点数据包
              </button>
              <span class="text-base-content/40">
                用于离线分析和本地模拟；不修改路由器设置，只读取数据库与当前内核状态。
              </span>
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- Logs tab -->
    <template v-if="activeTab === 'logs'">
      <div
        class="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border border-base-content/10 bg-base-200 p-3 text-xs"
      >
        <span class="font-medium whitespace-nowrap">日志筛选</span>
        <label class="flex items-center gap-1">
          范围
          <select v-model="logScope" class="select-bordered select select-xs">
            <option value="all">全部</option>
            <option value="enabled">已启用组</option>
            <option value="disabled">未启用组</option>
            <option value="selected">指定组</option>
          </select>
        </label>
        <details v-if="logScope === 'selected'" class="relative">
          <summary class="cursor-pointer">
            选择组（{{ logSelectedGroups.length }}）
          </summary>
          <div
            class="absolute z-20 mt-1 max-h-56 w-64 overflow-auto rounded-xl border border-base-content/10 bg-base-100 p-2 shadow"
          >
            <label
              v-for="name in logGroupOptions"
              :key="`lg-${name}`"
              class="flex cursor-pointer items-center gap-1 py-0.5"
            >
              <input
                type="checkbox"
                class="checkbox checkbox-xs"
                :checked="logSelectedGroups.includes(name)"
                @change="toggleLogGroup(name)"
              />
              <span class="truncate" :title="name">{{ name }}</span>
              <span
                v-if="enabledGroupSet.has(name)"
                class="ml-auto badge badge-xs badge-success"
              >
                已启用
              </span>
            </label>
          </div>
        </details>
        <label class="flex items-center gap-1">
          类型
          <select
            v-model="logModeFilter"
            class="select-bordered select select-xs"
          >
            <option
              v-for="opt in logModeOptions"
              :key="opt.value"
              :value="opt.value"
            >
              {{ opt.label }}
            </option>
          </select>
        </label>
        <input
          v-model="logSearch"
          class="input-bordered input w-52 input-xs"
          placeholder="搜索组 / 规则 / 节点 / 原因"
        />
        <button class="btn btn-ghost btn-xs" @click="exportDecisionsCsv">
          导出筛选结果 CSV
        </button>
        <span class="text-base-content/40">
          显示 {{ filteredDecisions.length }} / {{ decisions.length }} 条
        </span>
      </div>
      <div
        class="overflow-auto rounded-2xl border border-base-content/10 bg-base-200 p-4"
      >
        <table class="table min-w-[1200px] table-xs">
          <thead>
            <tr>
              <th class="whitespace-nowrap">时间</th>
              <th class="whitespace-nowrap">类型</th>
              <th class="whitespace-nowrap">组</th>
              <th class="whitespace-nowrap">规则</th>
              <th class="min-w-[220px] whitespace-nowrap">结果 / 动作</th>
              <th class="min-w-[220px] whitespace-nowrap">变化</th>
              <th class="min-w-[180px] whitespace-nowrap">原因</th>
              <th class="w-24 whitespace-nowrap">详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="d in filteredDecisions" :key="d.id">
              <td class="whitespace-nowrap text-base-content/50">
                {{ fmtTime(d.ts) }}
              </td>
              <td>
                <span
                  class="inline-flex items-center gap-1 rounded-md border border-base-content/15 bg-base-100/30 px-1.5 py-0.5 text-[11px] font-medium whitespace-nowrap text-base-content/80"
                >
                  <span
                    class="h-1.5 w-1.5 rounded-sm"
                    :class="
                      d.mode === 'switch'
                        ? 'bg-success'
                        : d.mode === 'dry_run'
                          ? 'bg-warning'
                          : d.mode === 'rule'
                            ? 'bg-base-content/50'
                            : 'bg-base-content/30'
                    "
                  ></span>
                  {{ logModeLabel(d.mode) }}
                </span>
              </td>
              <td class="whitespace-nowrap">{{ d.group_name }}</td>
              <td class="whitespace-nowrap">
                <template v-if="ruleOf(d)">
                  <span class="badge badge-xs badge-info">
                    {{ ruleOf(d)!.name }}
                  </span>
                  <span
                    v-if="ruleOf(d)!.priority"
                    class="ml-1 text-xs text-base-content/50"
                  >
                    P{{ ruleOf(d)!.priority }}
                  </span>
                </template>
                <span v-else class="text-base-content/30">--</span>
              </td>
              <td class="min-w-[220px] text-base-content/70">
                <div class="whitespace-nowrap">{{ logResultText(d) }}</div>
                <div class="mt-0.5 text-[11px] leading-4 text-base-content/45">
                  {{ logSummaryText(d) }}
                </div>
              </td>
              <td class="min-w-[220px] whitespace-nowrap">
                <template v-if="d.from_node || d.to_node">
                  {{ d.from_node || '--' }} → {{ d.to_node || '--' }}
                </template>
                <span v-else class="text-base-content/30">--</span>
              </td>
              <td class="min-w-[180px] whitespace-nowrap text-base-content/60">
                {{ logReasonText(d) }}
              </td>
              <td class="align-top">
                <details v-if="d.detail && Object.keys(d.detail).length">
                  <summary
                    class="cursor-pointer whitespace-nowrap text-base-content/50"
                  >
                    展开
                  </summary>
                  <pre
                    class="mt-1 max-h-56 w-[280px] max-w-[280px] overflow-auto rounded-lg bg-base-100/60 p-2 text-[10px] break-all whitespace-pre-wrap"
                    >{{ formatDetail(d) }}</pre>
                </details>
                <span v-else class="text-base-content/30">--</span>
              </td>
            </tr>
          </tbody>
        </table>
        <div
          v-if="!filteredDecisions.length"
          class="py-6 text-center text-xs text-base-content/50"
        >
          当前筛选条件下没有日志
        </div>
      </div>

      <div
        class="overflow-auto rounded-2xl border border-base-content/10 bg-base-200 p-4"
      >
        <div class="mb-2 text-sm font-medium">Telegram 通知记录</div>
        <table class="table table-xs">
          <thead>
            <tr>
              <th>时间</th>
              <th>事件</th>
              <th>结果</th>
              <th>错误</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="n in notifyRows" :key="`${n.ts}-${n.event}`">
              <td class="whitespace-nowrap text-base-content/50">
                {{ fmtTime(n.ts) }}
              </td>
              <td>{{ n.event }}</td>
              <td>
                <span
                  class="badge badge-xs"
                  :class="n.ok ? 'badge-success' : 'badge-error'"
                >
                  {{ n.ok ? '成功' : '失败' }}
                </span>
              </td>
              <td class="max-w-[20rem] truncate text-base-content/50">
                {{ n.error || '--' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>
