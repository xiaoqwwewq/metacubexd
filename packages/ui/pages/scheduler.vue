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
import CfGroupsPanel from '~/components/scheduler/CfGroupsPanel.vue'
import ChartBox from '~/components/scheduler/ChartBox.vue'
import ConditionNode from '~/components/scheduler/ConditionNode.vue'
import ConfigCenter from '~/components/scheduler/ConfigCenter.vue'
import ConfigDiagnostics from '~/components/scheduler/ConfigDiagnostics.vue'
import LatencyHeatmap from '~/components/scheduler/LatencyHeatmap.vue'
import NodeStatsPanel from '~/components/scheduler/NodeStatsPanel.vue'
import OverviewPanel from '~/components/scheduler/OverviewPanel.vue'
import PassiveTrafficPanel from '~/components/scheduler/PassiveTrafficPanel.vue'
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
  hot_probe?: {
    enabled?: boolean
    last_ts?: number
    note?: string
    stats?: Record<string, any>
  }
  egress?: {
    enabled?: boolean
    groups?: string[]
    last_ts?: number
    note?: string
    stats?: Record<string, any>
  }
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
const accessInfo = ref<any>(null)
const secretExportAllowed = computed(
  () => accessInfo.value?.access?.secret_export !== false,
)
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
    'nodestats',
    'resources',
    'cfgroups',
    'passive',
    'overview',
    'charts',
    'rules2',
    'rules',
    'sets',
    'traffic',
    'settings',
    'logs',
    'config',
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
const egressMeta = ref<any>(null)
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
  | 'nodestats'
  | 'resources'
  | 'cfgroups'
  | 'passive'
  | 'overview'
  | 'charts'
  | 'rules2'
  | 'rules'
  | 'sets'
  | 'traffic'
  | 'settings'
  | 'logs'
  | 'config'
>('status')
const tabs = [
  { key: 'status', label: '状态' },
  { key: 'recommend', label: '推荐' },
  { key: 'research', label: '研究' },
  { key: 'nodestats', label: '节点统计' },
  { key: 'resources', label: '资源' },
  { key: 'cfgroups', label: 'CF 同 IP 分组' },
  { key: 'passive', label: '流量观测' },
  { key: 'overview', label: '总览' },
  { key: 'charts', label: '图表' },
  { key: 'rules2', label: '规则画布' },
  { key: 'sets', label: '集合' },
  { key: 'traffic', label: '流量额度' },
  { key: 'settings', label: '设置' },
  { key: 'logs', label: '日志' },
  { key: 'config', label: '配置' },
] as const
let timer: ReturnType<typeof setInterval> | null = null

function setAccessList(
  key: 'allow_networks' | 'deny_networks' | 'allowed_hosts',
  event: Event,
) {
  const raw = (event.target as HTMLInputElement).value || ''
  const items = raw
    .split(/[\s,;]+/)
    .map((x) => x.trim())
    .filter(Boolean)
  if (settings.value?.router?.access) {
    settings.value.router.access[key] = items
  }
}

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

const siteSitesText = computed(() =>
  (settings.value?.egress?.site_check_sites || []).join('\n'),
)

function onSiteSitesInput(e: Event) {
  if (!settings.value?.egress) return
  const raw = (e.target as HTMLTextAreaElement | null)?.value || ''
  settings.value.egress.site_check_sites = raw
    .split(String.fromCharCode(10))
    .map((x: string) => x.trim())
    .filter(Boolean)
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

async function loadAccess() {
  try {
    accessInfo.value = await api('/api/health')
  } catch {
    // 访问被拒时由 error 横幅提示，这里不覆盖已有信息
  }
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

async function loadEgressMeta() {
  try {
    egressMeta.value = await api('/api/egress/meta')
  } catch {
    // keep previous metadata if the endpoint is temporarily unavailable
  }
}

const egressGroupEntries = computed(() =>
  Object.entries((settings.value?.egress?.groups || {}) as Record<string, any>),
)

function ensureEgressGroups() {
  if (!settings.value.egress) settings.value.egress = {}
  if (
    !settings.value.egress.groups ||
    typeof settings.value.egress.groups !== 'object'
  ) {
    settings.value.egress.groups = {}
  }
  return settings.value.egress.groups as Record<string, any>
}

function egressMetaGroup(name: string) {
  return (
    (egressMeta.value?.groups || []).find((item: any) => item.name === name) ||
    null
  )
}

function egressInternalGroup(name: string) {
  return (
    (egressMeta.value?.internal_groups || []).find(
      (item: any) => item.name === name,
    ) || null
  )
}

function cfAccountMatch(provider: string) {
  const accounts = settings.value?.cloudflare?.accounts || []
  return (
    accounts.find(
      (account: any) =>
        String(account?.name || '') === provider ||
        (account?.providers || []).map(String).includes(provider),
    ) || null
  )
}

function egressGroupOptions(current: string) {
  const names = (egressMeta.value?.groups || [])
    .filter((item: any) => item.can_egress || item.name === current)
    .map((item: any) => item.name)
  if (current && !names.includes(current)) names.unshift(current)
  return names
}

function egressProviderOptions(current: string) {
  const names = [...(egressMeta.value?.providers || [])]
  if (current && !names.includes(current)) names.unshift(current)
  return names
}

function egressInternalOptions(current: string) {
  const names = (egressMeta.value?.internal_groups || []).map(
    (item: any) => item.name,
  )
  if (current && !names.includes(current)) names.unshift(current)
  return names
}

function guessEgressProvider(groupName: string) {
  const meta = egressMetaGroup(groupName)
  const provs: string[] = meta?.providers || []
  if (provs.length === 1) return provs[0]
  const lower = String(groupName || '').toLowerCase()
  const byName = provs.find((provider) =>
    lower.includes(String(provider).toLowerCase()),
  )
  if (byName) return byName
  return provs[0] || egressMeta.value?.providers?.[0] || ''
}

function findHiddenEgressGroup(kind: 'rep' | 'probe', provider: string) {
  const names = (egressMeta.value?.internal_groups || []).map(
    (item: any) => item.name,
  )
  const key = String(provider || '').toLowerCase()
  if (!key) return ''
  const exact = `__${kind}_${key}`
  const exactHit = names.find((name: string) => name.toLowerCase() === exact)
  if (exactHit) return exactHit
  return (
    names.find(
      (name: string) =>
        name.toLowerCase().includes(`__${kind}`) &&
        name.toLowerCase().includes(key),
    ) || ''
  )
}

function autoFillEgressMapping(groupName: string) {
  const groups = ensureEgressGroups()
  const mapping = groups[groupName]
  if (!mapping) return
  const meta = egressMetaGroup(groupName)
  const provs: string[] = meta?.providers || []
  if (
    !mapping.provider ||
    (provs.length > 0 && !provs.includes(mapping.provider))
  ) {
    mapping.provider = guessEgressProvider(groupName)
  }
  if (!mapping.rep_group || !egressInternalGroup(mapping.rep_group)) {
    mapping.rep_group = findHiddenEgressGroup('rep', mapping.provider)
  }
  if (!mapping.probe_group || !egressInternalGroup(mapping.probe_group)) {
    mapping.probe_group = findHiddenEgressGroup('probe', mapping.provider)
  }
}

function addEgressGroup() {
  const groups = ensureEgressGroups()
  const used = new Set(Object.keys(groups))
  const candidate = (egressMeta.value?.groups || []).find(
    (item: any) => item.can_egress && !used.has(item.name),
  )
  if (!candidate) {
    toast.info('没有可添加的 -IPv4 出口策略组')
    return
  }
  groups[candidate.name] = {
    provider: guessEgressProvider(candidate.name),
    rep_group: '',
    probe_group: '',
  }
  autoFillEgressMapping(candidate.name)
}

function removeEgressGroup(name: string) {
  const groups = ensureEgressGroups()
  if (
    !confirm(
      `移除出口组映射「${name}」？保存后该组不再使用同 IP 分组与代表轮询。`,
    )
  )
    return
  delete groups[name]
  settings.value.egress.groups = { ...groups }
}

function renameEgressGroup(oldName: string, newName: string) {
  if (!newName || oldName === newName) return
  const groups = ensureEgressGroups()
  if (groups[newName]) {
    toast.warning('该策略组已经有出口映射')
    return
  }
  const mapping = { ...groups[oldName] }
  delete groups[oldName]
  groups[newName] = mapping
  settings.value.egress.groups = { ...groups }
  autoFillEgressMapping(newName)
}

function onEgressGroupSelect(oldName: string, event: Event) {
  renameEgressGroup(oldName, (event.target as HTMLSelectElement).value)
}

function onEgressProviderChange(groupName: string) {
  const mapping = ensureEgressGroups()[groupName]
  if (!mapping) return
  const rep = findHiddenEgressGroup('rep', mapping.provider)
  const probe = findHiddenEgressGroup('probe', mapping.provider)
  if (rep) mapping.rep_group = rep
  if (probe) mapping.probe_group = probe
}

function egressMappingStatus(groupName: string, mapping: any) {
  const items: { tone: 'ok' | 'warn' | 'error' | 'info'; text: string }[] = []
  if (!mapping?.provider) {
    items.push({ tone: 'error', text: '未选择 provider' })
  }
  const meta = egressMetaGroup(groupName)
  if (!meta) {
    items.push({ tone: 'error', text: '当前 mihomo 中不存在该策略组' })
  } else {
    if (!meta.can_egress) {
      items.push({
        tone: 'error',
        text: '该组没有 -IPv4 出口节点，无法启用同 IP 分组',
      })
    } else {
      items.push({
        tone: 'ok',
        text: `检测到 ${meta.ipv4_node_count} 个 -IPv4 节点 / ${meta.ip_count} 个 IP`,
      })
    }
    if (meta.type && meta.type !== 'Selector') {
      items.push({
        tone: 'warn',
        text: `策略组类型是 ${meta.type}，自动切换只支持 Selector`,
      })
    }
  }
  if (mapping?.provider) {
    const account = cfAccountMatch(mapping.provider)
    if (account) {
      items.push({
        tone: 'ok',
        text: `CF 账户已关联：${account.name}（可读用量/80% 暂停）`,
      })
    } else {
      items.push({
        tone: 'warn',
        text: `CF 账户未关联：到资源页 CF 账户的 providers 加入 ${mapping.provider}，否则没有用量和 80% 暂停`,
      })
    }
  }
  if (mapping?.rep_group) {
    const internal = egressInternalGroup(mapping.rep_group)
    if (!internal || !internal.node_count) {
      items.push({
        tone: 'warn',
        text: 'rep_group 为空或不存在，将自动使用动态代表模式',
      })
    } else {
      items.push({
        tone: 'ok',
        text: `代表组正常（${internal.node_count} 节点）`,
      })
    }
  } else {
    items.push({
      tone: 'info',
      text: '未填代表组：自动按 IP 动态选代表',
    })
  }
  if (mapping?.probe_group) {
    const internal = egressInternalGroup(mapping.probe_group)
    if (!internal || !internal.node_count) {
      items.push({
        tone: 'error',
        text: 'probe_group 为空或不存在：故障/兄弟单测不可用',
      })
    } else {
      items.push({
        tone: 'ok',
        text: `单测组正常（${internal.node_count} 节点）`,
      })
    }
  } else {
    items.push({
      tone: 'error',
      text: '缺少 probe_group：故障补测/兄弟补测无法执行',
    })
  }
  return items
}

function egressStatusClass(tone: string) {
  if (tone === 'ok') return 'bg-success/15 text-success'
  if (tone === 'warn') return 'bg-warning/15 text-warning'
  if (tone === 'error') return 'bg-error/15 text-error'
  return 'bg-info/15 text-info'
}

async function saveEgressGroups() {
  const groups: Record<string, any> = {}
  for (const [name, value] of Object.entries(ensureEgressGroups())) {
    groups[name] = {
      provider: String((value as any)?.provider || '').trim(),
      rep_group: String((value as any)?.rep_group || '').trim(),
      probe_group: String((value as any)?.probe_group || '').trim(),
    }
  }
  await savePatch({ egress: { groups } })
  await loadEgressMeta()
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
  if (includeSecrets && !secretExportAllowed.value) {
    toast.error(
      '含密钥导出只允许在路由器本机（127.0.0.1:51890）执行；如需在内网导出，请在“设置 → 访问控制”里开启“允许内网导出密钥”',
    )
    return
  }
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
      loadAccess(),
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
  if (!settings.value.sampling.hot_probe) {
    settings.value.sampling.hot_probe = {
      enabled: true,
      interval_sec: 60,
      timeout_ms: 3000,
      concurrency: 2,
      candidate_count: 3,
    }
  }
  if (settings.value.sampling.provider_sync_interval_sec === undefined) {
    settings.value.sampling.provider_sync_interval_sec = 1800
  }
  if (!settings.value.egress) {
    settings.value.egress = {
      enabled: true,
      groups: {},
      rep_probe_interval_sec: 420,
      current_ip_sibling_probe: true,
      rep_timeout_ms: 3000,
      same_ip_min_score: 60,
      same_ip_timeout_ms: 2000,
      other_ip_candidates: 3,
      cf_pause_pct: 80,
      same_ip_recent_sec: 900,
      large_group_threshold: 150,
      rep_topk_enabled: true,
      rep_topk_count: 5,
      rep_topk_candidate_min_score: 60,
      rep_topk_candidate_max_age_sec: 840,
      rep_topk_full_interval_sec: 21600,
      rep_topk_full_cooldown_sec: 300,
      rep_topk_full_max_per_hour: 6,
    }
  }
  const egr = settings.value.egress
  if (egr.rep_topk_enabled === undefined) egr.rep_topk_enabled = true
  if (egr.rep_topk_count === undefined) egr.rep_topk_count = 5
  if (egr.rep_topk_candidate_min_score === undefined)
    egr.rep_topk_candidate_min_score = 60
  if (egr.rep_topk_candidate_max_age_sec === undefined)
    egr.rep_topk_candidate_max_age_sec = 840
  if (egr.rep_topk_full_interval_sec === undefined)
    egr.rep_topk_full_interval_sec = 21600
  if (egr.rep_topk_full_cooldown_sec === undefined)
    egr.rep_topk_full_cooldown_sec = 300
  if (egr.rep_topk_full_max_per_hour === undefined)
    egr.rep_topk_full_max_per_hour = 6
  if (egr.rep_topk_fill_site_ok === undefined) egr.rep_topk_fill_site_ok = true
  if (egr.site_check_enabled === undefined) egr.site_check_enabled = true
  if (!Array.isArray(egr.site_check_sites)) {
    egr.site_check_sites = [
      'https://locmod.com/',
      'https://www.xgdn.com/148.html',
      'https://www.cloudflare.com/',
    ]
  }
  if (egr.site_check_rounds === undefined) egr.site_check_rounds = 3
  if (egr.site_check_pass_ratio === undefined) egr.site_check_pass_ratio = 0.5
  if (egr.site_check_min_pass === undefined) egr.site_check_min_pass = 0
  if (egr.site_check_interval_sec === undefined)
    egr.site_check_interval_sec = 14400
  if (egr.site_check_timeout_ms === undefined) egr.site_check_timeout_ms = 8000
  if (egr.site_check_max_age_sec === undefined)
    egr.site_check_max_age_sec = 43200
  if (egr.site_gate_enabled === undefined) egr.site_gate_enabled = true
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
  if (!settings.value.database) {
    settings.value.database = {
      path: '',
      max_mb: 100,
      samples_days: 7,
      decisions_days: 30,
      snapshots_days: 3,
      cf_days: 30,
      connection_days: 3,
      passive_days: 14,
    }
  }
  if (!settings.value.node_stats) {
    settings.value.node_stats = {
      enabled: true,
      path: '',
      max_mb: 200,
      raw_days: 7,
      snapshot_days: 30,
      hourly_days: 365,
    }
  }
  if (settings.value.database.cf_days === undefined) {
    settings.value.database.cf_days = 30
  }
  if (settings.value.database.connection_days === undefined) {
    settings.value.database.connection_days = 3
  }
  if (settings.value.database.passive_days === undefined) {
    settings.value.database.passive_days = 14
  }
  if (!settings.value.router) settings.value.router = {}
  if (!settings.value.router.access) {
    settings.value.router.access = {
      enabled: true,
      allow_loopback: true,
      allow_private: true,
      allow_local_subnets: true,
      allow_networks: [],
      deny_networks: [],
      allow_public: false,
      host_check: true,
      allowed_hosts: [],
      cors_any_origin: false,
      secret_export_local_only: true,
      allow_secret_export_private: false,
    }
  }
  const acc = settings.value.router.access
  if (!Array.isArray(acc.allow_networks)) acc.allow_networks = []
  if (!Array.isArray(acc.deny_networks)) acc.deny_networks = []
  if (!Array.isArray(acc.allowed_hosts)) acc.allowed_hosts = []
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
  if (!settings.value.rule_priority_mode) {
    settings.value.rule_priority_mode = 'per_target'
  }
  if (settings.value.max_targets_per_round === undefined) {
    settings.value.max_targets_per_round = 2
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
      loadAccess(),
      loadEgressMeta(),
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
  if (status.value?.mode === mode) return
  const tips: Record<string, string> = {
    off: '关闭智能调度（切到「关闭」）？将停止自动推荐、自动切换与规则执行。',
    recommend: '切到「仅推荐」？只推荐节点，不会自动切换。',
    switch:
      '开启「推荐并自动切换」？干跑期内只记录，不会真的切换；干跑结束后会按规则自动切换。',
  }
  const text = tips[mode] || `确认切换到「${modeLabel(mode)}」？`
  if (!confirm(text)) return
  await savePatch({ mode })
}
function setAllSettingsCards(open: boolean) {
  if (typeof document === 'undefined') return
  document
    .querySelectorAll<HTMLDetailsElement>('details.settings-body')
    .forEach((el) => {
      el.open = open
    })
}

async function saveSettings() {
  const s = settings.value
  if (!s) return
  await savePatch({
    manage_all_groups: !!s.manage_all_groups,
    rule_priority_mode: s.rule_priority_mode || 'per_target',
    max_targets_per_round: Number(s.max_targets_per_round ?? 2),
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
      hot_probe: {
        enabled: s.sampling.hot_probe?.enabled !== false,
        interval_sec: Number(s.sampling.hot_probe?.interval_sec ?? 60),
        timeout_ms: Number(s.sampling.hot_probe?.timeout_ms ?? 3000),
        concurrency: Number(s.sampling.hot_probe?.concurrency ?? 2),
        candidate_count: Number(s.sampling.hot_probe?.candidate_count ?? 3),
      },
      provider_sync_interval_sec: Number(
        s.sampling.provider_sync_interval_sec ?? 1800,
      ),
    },
    egress: {
      enabled: s.egress?.enabled !== false,
      groups: s.egress?.groups || {},
      rep_probe_interval_sec: Number(s.egress?.rep_probe_interval_sec ?? 420),
      current_ip_sibling_probe: s.egress?.current_ip_sibling_probe !== false,
      rep_timeout_ms: Number(s.egress?.rep_timeout_ms ?? 3000),
      same_ip_min_score: Number(s.egress?.same_ip_min_score ?? 60),
      same_ip_timeout_ms: Number(s.egress?.same_ip_timeout_ms ?? 2000),
      other_ip_candidates: Number(s.egress?.other_ip_candidates ?? 3),
      cf_pause_pct: Number(s.egress?.cf_pause_pct ?? 80),
      same_ip_recent_sec: Number(s.egress?.same_ip_recent_sec ?? 900),
      large_group_threshold: Number(s.egress?.large_group_threshold ?? 150),
      rep_topk_enabled: s.egress?.rep_topk_enabled !== false,
      rep_topk_count: Number(s.egress?.rep_topk_count ?? 5),
      rep_topk_candidate_min_score: Number(
        s.egress?.rep_topk_candidate_min_score ?? 60,
      ),
      rep_topk_candidate_max_age_sec: Number(
        s.egress?.rep_topk_candidate_max_age_sec ?? 840,
      ),
      rep_topk_full_interval_sec: Number(
        s.egress?.rep_topk_full_interval_sec ?? 21600,
      ),
      rep_topk_full_cooldown_sec: Number(
        s.egress?.rep_topk_full_cooldown_sec ?? 300,
      ),
      rep_topk_full_max_per_hour: Number(
        s.egress?.rep_topk_full_max_per_hour ?? 6,
      ),
      rep_topk_fill_site_ok: s.egress?.rep_topk_fill_site_ok !== false,
      site_check_enabled: s.egress?.site_check_enabled !== false,
      site_check_sites: Array.isArray(s.egress?.site_check_sites)
        ? s.egress.site_check_sites
        : [],
      site_check_rounds: Number(s.egress?.site_check_rounds ?? 3),
      site_check_pass_ratio: Number(s.egress?.site_check_pass_ratio ?? 0.5),
      site_check_min_pass: Number(s.egress?.site_check_min_pass ?? 0),
      site_check_interval_sec: Number(
        s.egress?.site_check_interval_sec ?? 14400,
      ),
      site_check_timeout_ms: Number(s.egress?.site_check_timeout_ms ?? 8000),
      site_check_max_age_sec: Number(s.egress?.site_check_max_age_sec ?? 43200),
      site_gate_enabled: s.egress?.site_gate_enabled !== false,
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
      rule_margin: Number(s.anti_flap.rule_margin ?? 3),
      emergency_enabled: s.anti_flap.emergency_enabled !== false,
      emergency_cooldown_sec: Number(s.anti_flap.emergency_cooldown_sec ?? 60),
      emergency_max_switches_per_hour: Number(
        s.anti_flap.emergency_max_switches_per_hour ?? 15,
      ),
    },
    groups: s.groups || {},
    database: {
      path: s.database?.path || '',
      max_mb: Number(s.database?.max_mb ?? 100),
      samples_days: Number(s.database?.samples_days ?? 7),
      decisions_days: Number(s.database?.decisions_days ?? 30),
      snapshots_days: Number(s.database?.snapshots_days ?? 3),
      cf_days: Number(s.database?.cf_days ?? 30),
      connection_days: Number(s.database?.connection_days ?? 3),
      passive_days: Number(s.database?.passive_days ?? 14),
    },
    node_stats: {
      enabled: !!s.node_stats?.enabled,
      path: s.node_stats?.path || '',
      max_mb: Number(s.node_stats?.max_mb ?? 200),
      raw_days: Number(s.node_stats?.raw_days ?? 7),
      snapshot_days: Number(s.node_stats?.snapshot_days ?? 30),
      hourly_days: Number(s.node_stats?.hourly_days ?? 365),
    },
    router: {
      access: {
        enabled: s.router?.access?.enabled !== false,
        allow_loopback: s.router?.access?.allow_loopback !== false,
        allow_private: s.router?.access?.allow_private !== false,
        allow_local_subnets: s.router?.access?.allow_local_subnets !== false,
        allow_public: false,
        host_check: s.router?.access?.host_check !== false,
        cors_any_origin: !!s.router?.access?.cors_any_origin,
        secret_export_local_only:
          s.router?.access?.secret_export_local_only !== false,
        allow_secret_export_private:
          !!s.router?.access?.allow_secret_export_private,
        allow_networks: (s.router?.access?.allow_networks || [])
          .map((x: string) => String(x).trim())
          .filter(Boolean),
        deny_networks: (s.router?.access?.deny_networks || [])
          .map((x: string) => String(x).trim())
          .filter(Boolean),
        allowed_hosts: (s.router?.access?.allowed_hosts || [])
          .map((x: string) => String(x).trim())
          .filter(Boolean),
      },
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
  try {
    const entries = await Promise.all(
      (providersData || []).map(async (p: any) => {
        try {
          const res = await api(
            `/api/traffic?scope_type=provider&scope_name=${encodeURIComponent(p.name)}&period=month`,
          )
          return [p.name, res?.usage || null]
        } catch {
          return [p.name, null]
        }
      }),
    )
    providerUsage.value = Object.fromEntries(entries)
  } catch {
    providerUsage.value = {}
  }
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
      const usage = providerUsage.value[p.name]
      if (usage && usage.remaining_pct != null) {
        return {
          name: p.name,
          remaining: Math.max(0, Math.min(100, Number(usage.remaining_pct))),
        }
      }
      const quota =
        (settings.value?.traffic_quotas || {})[`provider:${p.name}`] || {}
      const total = Number(quota.monthly_limit_gb || 0)
      const used = Number(quota.manual_used_monthly_gb || 0)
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
    Promise.all([loadSettings(), loadEgressMeta()])
      .then(() => ensureForms())
      .catch((e) => toast.error(String(e?.message || e)))
  }
})

function onSettingsUpdated() {
  Promise.all([loadSettings(), loadEgressMeta()])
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
          v-if="accessInfo?.access"
          class="badge badge-ghost badge-sm"
          :title="`来源 ${accessInfo.access.source || '--'}｜${accessInfo.access.secret_export ? '可在本机导出密钥' : '含密钥导出仅限路由器本机'}`"
        >
          {{
            accessInfo.access.loopback
              ? '本机'
              : accessInfo.access.lan
                ? '局域网'
                : '非局域网'
          }}
          · {{ accessInfo.access.source || '--' }}
        </span>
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
    <div role="tablist" class="tabs-boxed tabs max-w-full flex-wrap">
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
      <div
        class="rounded-xl border border-base-content/10 bg-base-200 p-3 text-xs text-base-content/60"
      >
        状态页说明：顶部显示调度器/内核连接、资源保护、手动冻结；下方是各组当前节点与推荐。
        自动切换受“设置 → 冻结与干跑 /
        防抖与规则执行方式”限制；资源保护触发时测速与切换会暂停但不会断开网络。
      </div>
      <ConfigDiagnostics />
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

    <!-- Node long-term stats tab -->
    <template v-if="activeTab === 'nodestats'">
      <NodeStatsPanel />
    </template>

    <!-- Resources tab -->
    <template v-if="activeTab === 'resources'">
      <ResourcesPanel />
    </template>

    <!-- CF same egress IP groups tab -->
    <template v-if="activeTab === 'cfgroups'">
      <CfGroupsPanel />
    </template>

    <!-- Research tab -->
    <template v-if="activeTab === 'research'">
      <ResearchPanel />
    </template>

    <!-- Passive traffic observation tab -->
    <template v-if="activeTab === 'passive'">
      <PassiveTrafficPanel />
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
      <div
        class="rounded-xl border border-base-content/10 bg-base-200 p-3 text-xs text-base-content/60"
      >
        图表说明：流量/连接数来自调度器记录；分数/合格数按当前评分规则从历史样本重算；
        延迟曲线每个策略组一张、单列显示，展示评分前 5 节点并高亮当前使用节点。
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
      <div
        class="sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded-2xl border border-primary/30 bg-base-200/95 p-3 text-xs shadow"
      >
        <span class="text-sm font-medium">智能调度设置</span>
        <span class="text-base-content/50">
          修改后点右侧“保存全部设置”才会写入路由器；各卡片已标注作用、影响与范围。
        </span>
        <button class="btn btn-ghost btn-xs" @click="setAllSettingsCards(true)">
          全部展开
        </button>
        <button
          class="btn btn-ghost btn-xs"
          @click="setAllSettingsCards(false)"
        >
          全部收起
        </button>
        <button
          class="btn ml-auto btn-primary btn-sm"
          :disabled="saving"
          @click="saveSettings"
        >
          {{ saving ? '保存中…' : '保存全部设置' }}
        </button>
      </div>

      <ConfigDiagnostics />

      <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <!-- 1. scoring -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">① 评分方案与权重</span>
            <span class="badge badge-ghost badge-xs"
              >决定节点怎么打分和排序</span
            >
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              三项权重按总和归一（不是必须加起来 100，页面会显示归一后比例）；
              评分方案决定最终分怎么算；合格线用于规则里的“合格节点数”。
            </p>
            <div
              class="mb-3 grid grid-cols-[6.5rem_minmax(0,1fr)_5.5rem] items-center gap-2"
            >
              <div>
                <div class="font-medium">延迟权重</div>
                <div class="text-[10px] leading-tight text-base-content/40">
                  延迟越低分越高
                </div>
              </div>
              <input
                v-model.number="settings.scoring.weights.latency"
                type="range"
                min="0"
                max="100"
                class="weight-range"
                :style="{
                  '--fill': `${settings.scoring.weights.latency}%`,
                  '--color': '#38bdf8',
                }"
              />
              <div class="text-right">
                <div class="text-sm font-semibold text-[#38bdf8]">
                  {{ normalizedWeights.latency }}%
                </div>
                <div class="text-[10px] text-base-content/40">
                  归一后 · 原始 {{ settings.scoring.weights.latency }}
                </div>
              </div>
            </div>
            <div
              class="mb-3 grid grid-cols-[6.5rem_minmax(0,1fr)_5.5rem] items-center gap-2"
            >
              <div>
                <div class="font-medium">稳定性权重</div>
                <div class="text-[10px] leading-tight text-base-content/40">
                  延迟波动越小分越高
                </div>
              </div>
              <input
                v-model.number="settings.scoring.weights.stability"
                type="range"
                min="0"
                max="100"
                class="weight-range"
                :style="{
                  '--fill': `${settings.scoring.weights.stability}%`,
                  '--color': '#a78bfa',
                }"
              />
              <div class="text-right">
                <div class="text-sm font-semibold text-[#a78bfa]">
                  {{ normalizedWeights.stability }}%
                </div>
                <div class="text-[10px] text-base-content/40">
                  归一后 · 原始 {{ settings.scoring.weights.stability }}
                </div>
              </div>
            </div>
            <div
              class="mb-3 grid grid-cols-[6.5rem_minmax(0,1fr)_5.5rem] items-center gap-2"
            >
              <div>
                <div class="font-medium">成功率权重</div>
                <div class="text-[10px] leading-tight text-base-content/40">
                  成功比例越高分越高
                </div>
              </div>
              <input
                v-model.number="settings.scoring.weights.successRate"
                type="range"
                min="0"
                max="100"
                class="weight-range"
                :style="{
                  '--fill': `${settings.scoring.weights.successRate}%`,
                  '--color': '#f472b6',
                }"
              />
              <div class="text-right">
                <div class="text-sm font-semibold text-[#f472b6]">
                  {{ normalizedWeights.successRate }}%
                </div>
                <div class="text-[10px] text-base-content/40">
                  归一后 · 原始 {{ settings.scoring.weights.successRate }}
                </div>
              </div>
            </div>

            <div class="mb-3 flex flex-wrap items-start gap-3">
              <label class="flex flex-col gap-1">
                评分方案
                <select
                  v-model="settings.scoring.score_plan"
                  class="select-bordered select select-xs"
                >
                  <option value="classic">经典（延迟+稳定+成功）</option>
                  <option value="overlay">叠加（基础分+颜色修正）</option>
                  <option value="independent">独立（延迟+颜色质量）</option>
                </select>
                <span class="max-w-56 text-[11px] text-base-content/40">
                  {{
                    settings.scoring.score_plan === 'classic'
                      ? '只使用原有三项权重，不应用颜色修正'
                      : settings.scoring.score_plan === 'overlay'
                        ? '基础三项分 + 颜色修正；当前推荐使用'
                        : '延迟分 + 颜色序列质量，稳定性/成功率权重合并给颜色质量'
                  }}
                </span>
              </label>
              <label class="flex flex-col gap-1">
                评分模式
                <select
                  v-model="settings.scoring.score_mode"
                  class="select-bordered select select-xs"
                >
                  <option value="window">窗口聚合</option>
                  <option value="recent">最近 N 次</option>
                </select>
                <span class="max-w-56 text-[11px] text-base-content/40">
                  窗口聚合看“统计窗口”；最近 N 次只看最新 N
                  条样本；两种模式都必须再通过健康门槛
                </span>
              </label>
              <label
                v-if="settings.scoring.score_mode === 'recent'"
                class="flex flex-col gap-1"
              >
                最近 N 次
                <input
                  v-model.number="settings.scoring.recent_n"
                  type="number"
                  min="2"
                  max="30"
                  class="input-bordered input w-16 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  数值越小越敏感（2–30）
                </span>
              </label>
            </div>

            <div class="mb-3 flex flex-wrap items-start gap-3">
              <label class="flex flex-col gap-1">
                合格分数线
                <input
                  v-model.number="settings.scoring.qualified_score"
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  0–100；分数 ≥
                  此值且过健康门槛才叫“合格节点”，规则里的合格数量按它算
                </span>
              </label>
              <label class="flex flex-col gap-1">
                最小样本数
                <input
                  v-model.number="settings.scoring.min_samples"
                  type="number"
                  min="1"
                  max="100"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  样本不足不评分；最近 N 次模式下取 min(此值, N)
                </span>
              </label>
              <label class="flex flex-col gap-1">
                统计窗口（分钟）
                <input
                  v-model.number="settings.scoring.window_minutes"
                  type="number"
                  min="1"
                  max="1440"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  只统计最近多少分钟；越短越敏感，越长越平滑
                </span>
              </label>
            </div>
            <div class="rounded-xl bg-base-100/40 p-2 text-base-content/50">
              提示：颜色评分自身的“最新红节点低于合格线”分数为
              <b class="text-base-content/80">
                {{
                  (
                    Number(settings.scoring.qualified_score || 0) +
                    Number(settings.scoring.color?.latest_red_penalty || 0) *
                      Number(settings.scoring.color?.intensity ?? 1)
                  ).toFixed(0)
                }}
              </b>
              分：基础分低于该值且最新为红的节点会掉到合格线以下。
            </div>
          </details>
        </section>

        <!-- 2. health gate -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">② 健康门槛</span>
            <label class="flex cursor-pointer items-center gap-1">
              <input
                v-model="settings.scoring.health_gate.enabled"
                type="checkbox"
                class="toggle toggle-xs"
              />
              启用
            </label>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              硬性资格检查：最近 N
              次测速里失败太多、成功率不够或延迟/稳定性分太低的节点，直接不参与评分排名和规则最佳选择；
              与颜色评分扣分是两套机制，可能同时影响同一节点。
            </p>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <label class="flex flex-col gap-1">
                检查最近 N 次
                <input
                  v-model.number="settings.scoring.health_gate.last_n"
                  type="number"
                  min="1"
                  max="20"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  建议 4–8；越大要求越严，需要更多样本
                </span>
              </label>
              <label class="flex flex-col gap-1">
                允许失败次数
                <input
                  v-model.number="settings.scoring.health_gate.max_fail"
                  type="number"
                  min="0"
                  max="20"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  0 = 最近 N 次一次都不能失败；越大越宽松
                </span>
              </label>
              <label class="flex flex-col gap-1">
                最近成功率下限（%）
                <input
                  v-model.number="settings.scoring.health_gate.min_success_pct"
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  最近 N 次成功比例低于此值不参与推荐
                </span>
              </label>
              <label class="flex flex-col gap-1">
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
                <span class="text-[11px] text-base-content/40">
                  延迟分低于此值直接判不健康（0–100）
                </span>
              </label>
              <label class="flex flex-col gap-1">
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
                <span class="text-[11px] text-base-content/40">
                  稳定性分低于此值直接判不健康（0–100）
                </span>
              </label>
            </div>
          </details>
        </section>

        <!-- 3. color scoring -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium"
              >③ 颜色评分（最近颜色 / 连续性 / 新鲜度）</span
            >
            <span class="badge badge-xs badge-success">
              绿 ≤ {{ settings.scoring.color?.green_max_ms }}ms
            </span>
            <span class="badge badge-xs badge-warning">
              黄 ≤ {{ settings.scoring.color?.yellow_max_ms }}ms
            </span>
            <span class="badge badge-xs badge-error">
              红 &gt; 黄阈值 或 失败/超时
            </span>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              只看主评分 URL
              最近时间内的真实测速：最新一次是什么颜色、最近几次是否连续绿、有没有断档、样本是否过期。
              所有参数保存到路由器，研究页可先试算不保存；最新样本超过采样新鲜度（{{
                settings.sampling?.stale_minutes ?? 10
              }}
              分钟）直接视为过期，不评分不推荐。
            </p>

            <div class="mb-3 rounded-xl bg-base-100/40 p-3">
              <div class="mb-2 font-medium text-base-content/80">
                颜色定义与观察窗口
              </div>
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                <label class="flex flex-col gap-1">
                  绿阈值（≤ 绿色，ms）
                  <input
                    v-model.number="settings.scoring.color.green_max_ms"
                    type="number"
                    min="1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    延迟 ≤ 此值为绿；越小要求越快
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  黄阈值（≤ 黄色，ms）
                  <input
                    v-model.number="settings.scoring.color.yellow_max_ms"
                    type="number"
                    min="1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    延迟在此与绿阈值之间为黄；超过为红（必须 ≥ 绿阈值）
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  颜色窗口（分钟）
                  <input
                    v-model.number="settings.scoring.color.window_minutes"
                    type="number"
                    min="1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    只取最近多少分钟的样本看颜色/断档；越短越新，越长越稳定
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  观察最近 N 次
                  <input
                    v-model.number="settings.scoring.color.observe_n"
                    type="number"
                    min="1"
                    max="30"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    看最近多少次颜色（1–30）；越大越平滑
                  </span>
                </label>
              </div>
            </div>

            <div class="mb-3 rounded-xl bg-base-100/40 p-3">
              <div class="mb-2 font-medium text-base-content/80">
                连续绿奖励（有上限，防止一直涨分）
              </div>
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                <label class="flex flex-col gap-1">
                  每次连续绿奖励（分）
                  <input
                    v-model.number="settings.scoring.color.green_reward"
                    type="number"
                    step="0.1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    每多一次连续绿加多少分
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  连续绿奖励上限（分）
                  <input
                    v-model.number="settings.scoring.color.green_reward_cap"
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    无论多绿，奖励最多这么多
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  连续绿封顶次数
                  <input
                    v-model.number="
                      settings.scoring.color.green_reward_max_streak
                    "
                    type="number"
                    min="1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    连续绿达到这次数后不再增加奖励
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  红后回绿迟滞（次）
                  <input
                    v-model.number="settings.scoring.color.green_recovery_delay"
                    type="number"
                    min="0"
                    max="10"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    刚红过之后，前几次绿暂不恢复连续绿奖励，防止红绿抖动刷分
                  </span>
                </label>
              </div>
            </div>

            <div class="mb-3 rounded-xl bg-base-100/40 p-3">
              <div class="mb-2 font-medium text-base-content/80">
                扣分规则（最新一次 + 最近几次）
              </div>
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                <label class="flex flex-col gap-1">
                  最新黄扣分（分）
                  <input
                    v-model.number="
                      settings.scoring.color.latest_yellow_penalty
                    "
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    离现在最近一条测速为黄时扣分
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  最新红扣分（分）
                  <input
                    v-model.number="settings.scoring.color.latest_red_penalty"
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    最近一条为红/失败时扣分；越大越不愿意选刚变差的节点
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  其他黄每个扣分
                  <input
                    v-model.number="settings.scoring.color.other_yellow_penalty"
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    除最新外，观察窗口里每个黄再扣多少
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  其他红每个扣分
                  <input
                    v-model.number="settings.scoring.color.other_red_penalty"
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    除最新外，观察窗口里每个红再扣多少
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  其他黄红累计扣分上限
                  <input
                    v-model.number="settings.scoring.color.penalty_cap"
                    type="number"
                    step="1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    其他颜色累计扣分最多扣到多少
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  连续红 ≥2 额外扣分
                  <input
                    v-model.number="settings.scoring.color.red_streak_penalty"
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    连续两次红再额外扣分；红防抖开启时生效
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  连续红 ≥N 标“仅兜底”
                  <input
                    v-model.number="settings.scoring.color.fallback_red_streak"
                    type="number"
                    min="1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    连续红达到次数标“仅兜底”，有其它节点时不优先；不禁止
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  颜色强度（0–2）
                  <input
                    v-model.number="settings.scoring.color.intensity"
                    type="number"
                    min="0"
                    max="2"
                    step="0.1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    0=颜色完全不参与；1=按设置；2=颜色影响加倍
                  </span>
                </label>
              </div>
            </div>

            <div class="mb-3 rounded-xl bg-base-100/40 p-3">
              <div class="mb-2 font-medium text-base-content/80">
                断档与样本年龄
              </div>
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                <label class="flex flex-col gap-1">
                  断档间隔（分钟）
                  <input
                    v-model.number="settings.scoring.color.gap_minutes"
                    type="number"
                    min="1"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    相邻两次测速间隔超过此值就算断档，不把断档前后连成连续绿
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  每处断档扣分
                  <input
                    v-model.number="settings.scoring.color.gap_penalty"
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    每出现一处断档扣多少
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  断档扣分上限
                  <input
                    v-model.number="settings.scoring.color.gap_penalty_cap"
                    type="number"
                    step="0.5"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    断档扣分最多扣多少
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  最旧样本年龄权重（0–1）
                  <input
                    v-model.number="settings.scoring.color.recency_decay_floor"
                    type="number"
                    min="0"
                    max="1"
                    step="0.05"
                    class="input-bordered input input-xs"
                  />
                  <span class="text-[11px] text-base-content/40">
                    窗口内越旧样本权重越低；0.5=最旧只算一半权重
                  </span>
                </label>
              </div>
              <div class="mt-2 flex flex-wrap items-center gap-4">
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
            </div>
            <div class="text-[11px] text-base-content/40">
              叠加公式：最终分 = clamp(基础分 + 连续绿奖励 − 最新黄/红扣分 −
              其他黄红扣分 − 断档扣分 − 连续红额外扣分, 0, 100)。
              独立方案：延迟分与颜色质量分按权重合并。红不禁止推荐，连续红到阈值只作最后兜底。
            </div>
          </details>
        </section>

        <!-- 4. sampling -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">④ 采样与数据新鲜度</span>
            <span class="badge badge-ghost badge-xs">
              控制多久读一次、多久算过期
            </span>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              调度器每轮从 mihomo
              读节点/连接并写数据库；这里改的是调度频率和样本时间口径。
              资源保护阈值、连接采样、评分快照和数据库大小等也在“资源”页集中控制。
            </p>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <label class="flex flex-col gap-1">
                完整调度轮询间隔（秒）
                <input
                  v-model.number="settings.sampling.poll_seconds"
                  type="number"
                  min="20"
                  max="600"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  20–600；改小更新更快但 CPU 和请求增加；建议 60，压力大可
                  90–120
                </span>
              </label>
              <label class="flex flex-col gap-1">
                数据新鲜度（分钟）
                <input
                  v-model.number="settings.sampling.stale_minutes"
                  type="number"
                  min="2"
                  max="120"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  2–120；样本超过此时间算过期，不评分、不推荐；建议 10
                </span>
              </label>
              <label class="flex flex-col gap-1">
                最小测试间隔（秒）
                <input
                  v-model.number="settings.sampling.min_test_interval_sec"
                  type="number"
                  min="10"
                  max="3600"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  保留参数；主动补测实际由下方“补测最小间隔”控制
                </span>
              </label>
              <div class="flex flex-col gap-1 text-base-content/50">
                <span>连接/流量采样间隔、评分快照间隔</span>
                <span class="text-[11px]">
                  在“资源”页 → 资源控制与优化设置里修改（当前连接采样 15
                  秒、评分快照 300 秒）。
                </span>
              </div>
            </div>
          </details>
        </section>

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
            <button
              class="btn btn-ghost btn-xs"
              :disabled="saving"
              @click="probeNow"
            >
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
                    0–10；当前节点失败时是否触发一次该组候选补测；建议
                    3（0=关闭）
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
                    秒轮询节拍实际约 7.5 分钟，45 分钟窗口可保留约 6
                    轮，避免只剩 3 条样本）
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
                        v-model.number="
                          settings.egress.rep_topk_candidate_min_score
                        "
                        type="number"
                        min="0"
                        max="100"
                        class="input-bordered input w-20 input-xs"
                      />
                    </label>
                    <label class="flex flex-col gap-1">
                      周期全量刷新（秒）
                      <input
                        v-model.number="
                          settings.egress.rep_topk_full_interval_sec
                        "
                        type="number"
                        min="0"
                        max="86400"
                        class="input-bordered input w-24 input-xs"
                      />
                    </label>
                    <label class="flex flex-col gap-1">
                      全量补齐冷却（秒）
                      <input
                        v-model.number="
                          settings.egress.rep_topk_full_cooldown_sec
                        "
                        type="number"
                        min="0"
                        max="3600"
                        class="input-bordered input w-24 input-xs"
                      />
                    </label>
                    <label class="flex flex-col gap-1">
                      每小时全量上限
                      <input
                        v-model.number="
                          settings.egress.rep_topk_full_max_per_hour
                        "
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
                    开启后每个间隔只测最优 K 个备选 IP
                    组的代表；候选失败、过期或当前 IP
                    变化时触发一次全量代表轮询并重新补满 K 个。关闭则每次全量。
                  </p>
                  <label class="mt-2 flex items-center gap-2 text-xs">
                    <input
                      v-model="settings.egress.rep_topk_fill_site_ok"
                      type="checkbox"
                      class="toggle toggle-xs"
                    />
                    候选不足 K 时用站点合格 IP
                    组补齐（旧分数高优先，进入代表轮询）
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
                    对每组 50 个代表节点逐个站点做真实请求；站点合格才进入同 IP
                    优先和 Top-K 备选。空清单或关闭开关即停用。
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
                    今日 CF
                    已用达到此比例时暂停代表轮询，保留当前节点热探测；建议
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
                    v-model.number="
                      settings.sampling.provider_sync_interval_sec
                    "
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
                <div
                  class="mb-1 flex flex-wrap items-center justify-between gap-2"
                >
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="font-medium text-base-content/80"
                      >出口组映射</span
                    >
                    <span class="badge badge-ghost badge-xs">
                      {{ egressGroupEntries.length }} 个
                    </span>
                  </div>
                  <div class="flex flex-wrap items-center gap-1.5">
                    <button
                      class="btn btn-ghost btn-xs"
                      @click="loadEgressMeta"
                    >
                      刷新候选
                    </button>
                    <button
                      class="btn btn-outline btn-xs"
                      @click="addEgressGroup"
                    >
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
                <p
                  class="mb-2 text-[11px] leading-relaxed text-base-content/50"
                >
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
                    <div
                      class="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4"
                    >
                      <label class="flex flex-col gap-1">
                        策略组
                        <select
                          class="select-bordered select w-full select-xs"
                          :value="groupName"
                          @change="
                            onEgressGroupSelect(String(groupName), $event)
                          "
                        >
                          <option
                            v-for="name in egressGroupOptions(
                              String(groupName),
                            )"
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
                    还没有出口组映射，点击“添加出口组”自动选择带 -IPv4
                    的候选策略组。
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

        <!-- 6. freeze / dry run -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑥ 冻结与干跑</span>
            <span class="badge badge-ghost badge-xs"
              >保护人工操作与首次上线</span
            >
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              冻结：你在面板手动切换某个策略组后，该组暂时不自动切换；
              干跑：新开启自动切换后先只记录“会怎么切”不真正切。
            </p>
            <div class="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div class="flex flex-col gap-1">
                <label class="flex items-center gap-1">
                  <input
                    v-model="settings.freeze.enabled"
                    type="checkbox"
                    class="toggle toggle-xs"
                  />
                  手动切换后冻结
                </label>
                <span class="text-[11px] text-base-content/40">
                  开启后手动切组会锁定该组；关闭后手动切换不会冻结
                </span>
              </div>
              <label class="flex flex-col gap-1">
                冻结时长（小时）
                <input
                  v-model.number="settings.freeze.hours"
                  type="number"
                  min="0"
                  max="72"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  0–72；从最后一次手动切换开始算，期满自动恢复智能接管
                </span>
              </label>
              <label class="flex flex-col gap-1">
                干跑时长（小时）
                <input
                  v-model.number="settings.dry_run.hours"
                  type="number"
                  min="0"
                  max="168"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  0=不干跑；开启自动切换时从此刻起只观察记录、不真实切换
                </span>
              </label>
              <div class="flex flex-col gap-1 text-base-content/50">
                <span>当前干跑状态</span>
                <span v-if="status?.dry_run?.active" class="text-[11px]">
                  干跑中：到 {{ fmtTime(status.dry_run.until) }}
                </span>
                <span v-else class="text-[11px]">当前不在干跑</span>
              </div>
            </div>
            <div class="flex flex-wrap gap-2">
              <button
                class="btn btn-ghost btn-xs"
                :disabled="saving"
                @click="resetDryRun"
              >
                重置干跑
              </button>
              <button
                class="btn btn-ghost btn-xs"
                :disabled="saving"
                @click="endDryRun"
              >
                提前结束干跑
              </button>
            </div>
          </details>
        </section>

        <!-- 7. anti flap + rule execution -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑦ 防抖与规则执行方式</span>
            <span class="badge badge-ghost badge-xs"
              >避免来回切、控制每轮改几个组</span
            >
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              普通冷却和每小时上限约束“自动评分切换”和“普通规则切换”；领先分数与连续确认轮数只约束自动评分切换。
              标记为“紧急”的规则使用下面的紧急开关/紧急冷却/紧急上限，可绕过普通冷却与冻结，用于当前节点真正故障时快速切走；普通规则动作选“最佳叶子/集合”时，当前节点在目标内且领先不足“规则组内领先门槛”会保持当前，避免同分乱切。
            </p>
            <div class="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
              <label class="flex flex-col gap-1">
                切换冷却（秒）
                <input
                  v-model.number="settings.anti_flap.cooldown_sec"
                  type="number"
                  min="0"
                  max="86400"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  同一个目标组切换后多少秒内不再切；0=关闭冷却；当前 900 秒=15
                  分钟
                </span>
              </label>
              <label class="flex flex-col gap-1">
                每小时最多切（次/组）
                <input
                  v-model.number="settings.anti_flap.max_switches_per_hour"
                  type="number"
                  min="1"
                  max="100"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  每个目标组最近 60 分钟最多切几次；不是所有组合计；当前 3
                </span>
              </label>
              <label class="flex flex-col gap-1">
                领先分数（分）
                <input
                  v-model.number="settings.anti_flap.margin"
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  仅自动评分切换：新推荐必须比当前高多少分才切；不影响规则
                </span>
              </label>
              <label class="flex flex-col gap-1">
                连续确认轮数
                <input
                  v-model.number="settings.anti_flap.confirm_rounds"
                  type="number"
                  min="1"
                  max="10"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  仅自动评分切换：推荐结果连续几轮一致才切；规则不需要等确认
                </span>
              </label>
              <label class="flex flex-col gap-1">
                规则组内领先门槛（分）
                <input
                  v-model.number="settings.anti_flap.rule_margin"
                  type="number"
                  min="0"
                  max="100"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  规则动作选“最佳叶子/集合”时，当前节点已在目标内且领先不足此分则保持当前；当前不在目标内（流量均摊）或当前不合格时不受限；0=关闭
                </span>
              </label>
              <label class="flex flex-col gap-1">
                紧急规则使用独立冷却
                <span class="flex items-center gap-1">
                  <input
                    v-model="settings.anti_flap.emergency_enabled"
                    type="checkbox"
                    class="toggle toggle-xs"
                  />
                  <span class="text-[11px] text-base-content/50">
                    开启后 emergency=true 的规则走下方紧急冷却，不受普通 300
                    秒冷却限制
                  </span>
                </span>
              </label>
              <label class="flex flex-col gap-1">
                紧急切换冷却（秒）
                <input
                  v-model.number="settings.anti_flap.emergency_cooldown_sec"
                  type="number"
                  min="0"
                  max="3600"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  紧急规则切换后多少秒内不再紧急切；建议 60；0=不限制（不建议）
                </span>
              </label>
              <label class="flex flex-col gap-1">
                紧急每小时最多切（次/组）
                <input
                  v-model.number="
                    settings.anti_flap.emergency_max_switches_per_hour
                  "
                  type="number"
                  min="1"
                  max="100"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  防止候选节点也故障时反复切；建议 12–15
                </span>
              </label>
            </div>
            <div class="rounded-xl bg-base-100/40 p-3">
              <div class="mb-2 font-medium text-base-content/80">
                规则执行模式（与“规则画布”顶部同一配置）
              </div>
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <label class="flex flex-col gap-1">
                  优先级模式
                  <select
                    v-model="settings.rule_priority_mode"
                    class="select-bordered select select-xs"
                  >
                    <option value="per_target">
                      B 并行（按目标组各自第一条命中）
                    </option>
                    <option value="global">A 保守（一轮只执行一条规则）</option>
                  </select>
                  <span class="text-[11px] text-base-content/40">
                    per_target=
                    每个目标组各自取从上往下第一条命中，互不阻塞；global=
                    一轮只执行最靠前的一条命中规则
                  </span>
                </label>
                <label class="flex flex-col gap-1">
                  每轮最多改几个目标组
                  <input
                    v-model.number="settings.max_targets_per_round"
                    type="number"
                    min="1"
                    max="10"
                    class="input-bordered input w-24 input-xs"
                    :disabled="settings.rule_priority_mode === 'global'"
                  />
                  <span class="text-[11px] text-base-content/40">
                    仅 B 并行模式生效，1–10；当前 6 正好覆盖全部 6
                    个可切目标组；改小会让部分组延后到下一轮；紧急规则可突破；global
                    模式最多改 1 个组
                  </span>
                </label>
              </div>
            </div>
          </details>
        </section>

        <!-- 8. UI / logs -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑧ 界面与日志显示</span>
            <span class="badge badge-ghost badge-xs">只影响页面体验</span>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              这两个参数只影响“规则目录体检自动刷新”的页面刷新和相同规则日志去重，不影响评分与切换本身。
            </p>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <label class="flex flex-col gap-1">
                规则目录体检自动刷新（秒，0=关闭）
                <input
                  v-model.number="settings.ui.rule_preview_refresh_sec"
                  type="number"
                  min="0"
                  max="300"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  0–300；小=体检结果更及时但请求更多；0=不自动刷新
                </span>
              </label>
              <label class="flex flex-col gap-1">
                日志去重（分钟）
                <input
                  v-model.number="settings.ui.log_dedupe_minutes"
                  type="number"
                  min="0"
                  max="120"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  同一规则、同一组、同一结果在多少分钟内不重复写日志；0=不去重
                </span>
              </label>
            </div>
          </details>
        </section>

        <!-- 9. groups opt-in -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑨ 按组管理</span>
            <label class="flex cursor-pointer items-center gap-1">
              <input
                v-model="settings.manage_all_groups"
                type="checkbox"
                class="toggle toggle-xs"
              />
              管理所有策略组
            </label>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              “管理所有策略组”开启时忽略下面勾选、所有 Selector
              组都纳入自动调度的管理范围；
              关闭时只有勾选“管理”的组会被自动切换（状态页仍展示所有组推荐）。
              “冻结”=允许手动切换后冻结该组；“仅规则”=关闭该组的自动评分选择，只由规则切换它。
            </p>
            <details class="mb-2">
              <summary
                class="sub-toggle cursor-pointer text-[11px] text-base-content/50"
              >
                <span class="when-closed"
                  >▸ 策略组列表（管理 / 冻结 / 仅规则，点击展开勾选）</span
                >
                <span class="when-open">▾ 收起策略组列表</span>
              </summary>
              <div class="grid grid-cols-1 gap-1 sm:grid-cols-2 lg:grid-cols-3">
                <div
                  v-for="name in targetGroupNames"
                  :key="name"
                  class="flex items-center gap-2 truncate rounded-lg bg-base-100/30 px-2 py-1"
                >
                  <label
                    class="flex cursor-pointer items-center gap-1"
                    title="纳入智能调度管理：自动评分和规则都可切换该组"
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
                    title="允许手动切换后冻结该组；取消勾选则手动切该组不冻结"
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
                    title="仅规则：关闭自动评分选择，只由规则切换；适合流量均摊的叶子机场组"
                  >
                    <input
                      v-model="settings.groups[name].rule_only"
                      type="checkbox"
                      class="checkbox checkbox-xs"
                    />
                    <span>仅规则</span>
                  </label>
                  <span class="truncate text-base-content/70" :title="name">{{
                    name
                  }}</span>
                </div>
              </div>
            </details>

            <details v-if="poolGroups.length" class="mt-3">
              <summary
                class="sub-toggle cursor-pointer text-[11px] text-base-content/50"
              >
                <span class="when-closed"
                  >▸ 候选池配置（仅“组套组”的组，点击展开）</span
                >
                <span class="when-open">▾ 收起候选池配置</span>
              </summary>

              <div class="mb-1 text-base-content/50">
                候选池（仅“组套组”的组，如 🚀
                节点选择）：白名单优先，只从勾选的直接子组里选；候选池为空时用“空池兜底组”，再没有就回到全部直接成员。
              </div>
              <div
                v-for="g in poolGroups"
                :key="g.name"
                class="mb-2 rounded-xl bg-base-100/40 p-2"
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
                    <span class="text-base-content/40">
                      候选池为空时才用这个兜底子组
                    </span>
                  </label>
                </details>
              </div>
            </details>
            <details class="mt-3">
              <summary
                class="sub-toggle cursor-pointer text-[11px] text-base-content/50"
              >
                <span class="when-closed"
                  >▸
                  组级颜色阈值覆盖（留空继承全局；只影响该组推荐和规则解析，比如
                  cf456 整体偏慢可单独放宽）</span
                >
                <span class="when-open">▾ 收起组级颜色阈值覆盖</span>
              </summary>

              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div
                  v-for="name in targetGroupNames"
                  :key="`ct-${name}`"
                  class="rounded-xl bg-base-100/40 p-2"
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
                    <span class="text-[11px] text-base-content/40">
                      留空=用全局；填数字=该组单独生效
                    </span>
                  </div>
                </div>
              </div>
            </details>
          </details>
        </section>

        <!-- 10. telegram -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑩ Telegram 通知</span>
            <span class="badge badge-ghost badge-xs">可选，按事件推送手机</span>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              Token 只存路由器、页面不返回明文（留空不修改）；默认通过本机 7890
              代理发送；每小时上限限制自动通知频率，避免刷屏。
              事件：switch=实际切换、fallback=兜底切换、freeze=手动冻结、error=程序异常、rule=规则通知、failure=连续失败、provider_update=机场更新。
            </p>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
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
                <span class="text-[11px] text-base-content/40">
                  默认 http://127.0.0.1:7890；留空则直连 Telegram API
                </span>
              </label>
            </div>
            <div class="mt-3 flex flex-wrap items-center gap-3">
              <label
                v-for="(value, key) in settings.telegram.events"
                :key="key"
                class="flex cursor-pointer items-center gap-1 rounded-lg border border-base-content/10 px-2 py-1"
              >
                <input
                  v-model="settings.telegram.events[key]"
                  type="checkbox"
                  class="checkbox checkbox-xs"
                />
                {{ key }}
              </label>
              <label class="flex items-center gap-1">
                每小时最多通知
                <input
                  v-model.number="settings.telegram.max_per_hour"
                  type="number"
                  min="1"
                  max="200"
                  class="input-bordered input w-16 input-xs"
                />
              </label>
              <button
                class="btn btn-sm"
                :disabled="saving"
                @click="saveTelegram"
              >
                保存通知
              </button>
              <button class="btn btn-ghost btn-sm" @click="testTelegram">
                发测试消息
              </button>
            </div>
          </details>
        </section>

        <!-- 12. database -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑫ 数据库与存储</span>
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
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              样本、评分快照、决策日志、CF 统计历史和连接负载统计都存在这个
              SQLite 数据库；超过上限或超过保留天数会自动清理最旧数据。
              修改数据库路径后需要重启调度程序，新路径是空库、旧数据不迁移（建议先在“配置备份与数据导出”里备份）。
            </p>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
                数据库路径（留空 = 数据目录下的 agent.db）
                <input
                  v-model="settings.database.path"
                  placeholder="/opt/router-ui/data/agent.db"
                  class="input-bordered input input-sm"
                />
              </label>
              <label class="flex flex-col gap-1">
                样本保留（天）
                <input
                  v-model.number="settings.database.samples_days"
                  type="number"
                  min="1"
                  max="30"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–30；保留原始延迟样本多少天，越大库越大
                </span>
              </label>
              <label class="flex flex-col gap-1">
                决策日志保留（天）
                <input
                  v-model.number="settings.database.decisions_days"
                  type="number"
                  min="1"
                  max="180"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–180；切换/规则/设置日志保留天数
                </span>
              </label>
              <label class="flex flex-col gap-1">
                评分快照保留（天）
                <input
                  v-model.number="settings.database.snapshots_days"
                  type="number"
                  min="1"
                  max="14"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–14；每 5 分钟一次的评分快照保留天数
                </span>
              </label>
              <label class="flex flex-col gap-1">
                数据库上限（MB）
                <input
                  v-model.number="settings.database.max_mb"
                  type="number"
                  min="20"
                  max="2000"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  20–2000；超限会删最旧一半样本并 VACUUM；不要超过磁盘剩余
                </span>
              </label>
              <label class="flex flex-col gap-1">
                CF 统计历史保留（天）
                <input
                  v-model.number="settings.database.cf_days"
                  type="number"
                  min="1"
                  max="365"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–365；每日请求数历史记录，供曲线和趋势查看
                </span>
              </label>
              <label class="flex flex-col gap-1">
                连接负载统计保留（天）
                <input
                  v-model.number="settings.database.connection_days"
                  type="number"
                  min="1"
                  max="60"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–60；按分钟聚合的连接负载历史保留天数
                </span>
              </label>
              <label class="flex flex-col gap-1">
                被动流量统计保留（天）
                <input
                  v-model.number="settings.database.passive_days"
                  type="number"
                  min="1"
                  max="90"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–90；流量观测页签的分钟级节点吞吐历史保留天数
                </span>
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
                      {{ item.free_gb ?? '--' }} /
                      {{ item.total_gb ?? '--' }} GB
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
                保存全部设置
              </button>
              <button
                class="btn btn-sm btn-warning"
                :disabled="saving"
                @click="restartAgent"
              >
                立即重启调度程序
              </button>
              <span class="text-base-content/40">
                重启由 procd 自动拉起，约 5
                秒不可用；修改数据库路径后需重启才生效。
              </span>
            </div>
          </details>
        </section>

        <!-- 13. config backup / node data export -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑬ 配置备份与数据导出</span>
            <button
              class="btn btn-ghost btn-xs"
              :disabled="saving"
              @click="downloadDiagnostic"
            >
              下载诊断包
            </button>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-2 text-base-content/50">
              导出配置默认脱敏（不含 Telegram Token / mihomo Secret / CF API
              Token）；导入前自动备份旧配置，敏感字段留空保持现有。
              节点数据包用于离线模拟和研究：包含节点清单、原始测速时间线、评分快照、当前配置和规则。
            </p>
            <div class="flex flex-wrap items-center gap-2">
              <button class="btn btn-sm" @click="downloadConfig(false)">
                导出配置（脱敏）
              </button>
              <button
                class="btn btn-ghost btn-sm"
                @click="downloadConfig(true)"
              >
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
            <div v-if="dbStats" class="mt-2 text-base-content/60">
              库大小 {{ dbStats.size_mb }} MB / {{ dbStats.limits?.max_mb }} MB
              · 样本 {{ dbStats.tables?.samples ?? '--' }} 条 · 决策
              {{ dbStats.tables?.decisions ?? '--' }} 条 · 快照
              {{ dbStats.tables?.node_score_snapshots ?? '--' }} 条
              <span v-if="dbStats.last_prune">
                · 上次清理 {{ fmtTime(dbStats.last_prune.ts) }}，删除样本
                {{ dbStats.last_prune.deleted?.samples ?? 0 }} 条，库
                {{ dbStats.last_prune.size_mb ?? '--' }} MB
              </span>
            </div>

            <div class="mt-3 rounded-xl bg-base-100/40 p-2">
              <div class="mb-2 font-medium">
                节点数据包导出（ZIP：节点清单 / 测速时间线 / 评分快照 /
                当前配置）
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
          </details>
        </section>

        <!-- 14. node long-term stats db -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑭ 节点长期统计（独立数据库）</span>
            <span class="badge badge-ghost badge-xs"
              >只记录已启用策略组涉及的节点</span
            >
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              独立于上面的
              agent.db，长期记录节点延迟、评分、绿黄红走势，用于“节点统计”页的排行和详情图表。
              只记录“按组管理”中已启用策略组涉及的节点；节点连接参数变化会重新统计，节点消失会删除其档案。
              超过保留天数或数据库上限会自动删最旧数据；修改路径后下一次维护自动切换，不需要重启调度程序。
            </p>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.node_stats.enabled"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">启用节点长期统计</span>
                  <span class="text-[11px] text-base-content/40">
                    关闭后不写入长期统计数据库，已有历史保留但不再新增
                  </span>
                </span>
              </label>
              <label class="flex flex-col gap-1 sm:col-span-2">
                独立数据库路径（留空 = 数据目录下的 node_stats.db）
                <input
                  v-model="settings.node_stats.path"
                  placeholder="/opt/router-ui/data/node_stats.db"
                  class="input-bordered input input-sm"
                />
                <span class="text-[11px] text-base-content/40">
                  单独存放长期统计，不与 agent.db 共用清理策略
                </span>
              </label>
              <label class="flex flex-col gap-1">
                数据库上限（MB）
                <input
                  v-model.number="settings.node_stats.max_mb"
                  type="number"
                  min="20"
                  max="5000"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  20–5000；超过后按最旧优先删除样本/快照/小时聚合并压缩
                </span>
              </label>
              <label class="flex flex-col gap-1">
                原始样本保留（天）
                <input
                  v-model.number="settings.node_stats.raw_days"
                  type="number"
                  min="1"
                  max="90"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–90；延迟折线图和绿黄红走势的原始明细保留天数
                </span>
              </label>
              <label class="flex flex-col gap-1">
                评分快照保留（天）
                <input
                  v-model.number="settings.node_stats.snapshot_days"
                  type="number"
                  min="1"
                  max="365"
                  class="input-bordered input w-20 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  1–365；评分折线图快照保留天数
                </span>
              </label>
              <label class="flex flex-col gap-1">
                小时聚合保留（天）
                <input
                  v-model.number="settings.node_stats.hourly_days"
                  type="number"
                  min="7"
                  max="3650"
                  class="input-bordered input w-24 input-xs"
                />
                <span class="text-[11px] text-base-content/40">
                  7–3650；用于 30 天/半年/全部时间范围的走势图与长期排行
                </span>
              </label>
            </div>
          </details>
        </section>

        <!-- 15. access control -->
        <section
          class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
        >
          <div class="mb-1 flex flex-wrap items-center gap-2">
            <span class="font-medium">⑮ 访问控制（仅局域网）</span>
            <span class="badge badge-ghost badge-xs">
              当前来源 {{ accessInfo?.access?.source || '--' }}
            </span>
            <span
              v-if="accessInfo?.access"
              class="badge badge-xs"
              :class="
                accessInfo.access.loopback || accessInfo.access.lan
                  ? 'badge-success'
                  : 'badge-warning'
              "
            >
              {{
                accessInfo.access.loopback
                  ? '本机'
                  : accessInfo.access.lan
                    ? '局域网'
                    : '非局域网'
              }}
            </span>
            <span
              v-if="accessInfo?.access"
              class="badge badge-xs"
              :class="
                accessInfo.access.secret_export
                  ? 'badge-success'
                  : 'badge-warning'
              "
            >
              {{
                accessInfo.access.secret_export
                  ? '可导出密钥'
                  : '密钥导出已限制'
              }}
            </span>
          </div>
          <details class="settings-body mt-2">
            <summary
              class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
            >
              <span class="when-closed">▸ 展开详细设置</span>
              <span class="when-open">▾ 收起详细设置</span>
            </summary>
            <p class="mb-3 text-base-content/50">
              51890 只对「本机 + 局域网」开放：公网来源一律
              403，公网域名解析回内网的 Host 头也会被拒绝（防 DNS
              重绑定）。含密钥的配置导出默认只能在路由器本机执行。保存后即时生效，不需要重启调度程序。
            </p>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.enabled"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">启用访问控制</span>
                  <span class="text-[11px] text-base-content/40"
                    >关闭后不再限制（不建议）</span
                  >
                </span>
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.allow_private"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">允许局域网访问</span>
                  <span class="text-[11px] text-base-content/40"
                    >10/8、172.16/12、192.168/16、169.254、100.64、fc00::/7、fe80::/10</span
                  >
                </span>
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.allow_loopback"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">允许本机访问</span>
                  <span class="text-[11px] text-base-content/40"
                    >127.0.0.1 / ::1；本机脚本依赖它</span
                  >
                </span>
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.allow_local_subnets"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">允许路由器自身网段</span>
                  <span class="text-[11px] text-base-content/40"
                    >手机/电脑用路由器全局 IPv6 地址访问时也能通过</span
                  >
                </span>
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.host_check"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">校验 Host 头</span>
                  <span class="text-[11px] text-base-content/40"
                    >只接受 IP、单段主机名、.lan/.local/.home.arpa 等</span
                  >
                </span>
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.secret_export_local_only"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">含密钥导出仅限本机</span>
                  <span class="text-[11px] text-base-content/40"
                    >Telegram Token / mihomo Secret / CF API Token</span
                  >
                </span>
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.allow_secret_export_private"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">允许内网导出密钥</span>
                  <span class="text-[11px] text-base-content/40"
                    >开启后局域网设备也能导出明文密钥，请谨慎</span
                  >
                </span>
              </label>
              <label class="flex items-center gap-2">
                <input
                  v-model="settings.router.access.cors_any_origin"
                  type="checkbox"
                  class="toggle toggle-sm"
                />
                <span>
                  <span class="block font-medium">CORS 允许任意来源</span>
                  <span class="text-[11px] text-base-content/40"
                    >默认关闭，只回显内网来源；一般不要开启</span
                  >
                </span>
              </label>
              <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
                额外允许网段（逗号或空格分隔，可留空）
                <input
                  :value="
                    (settings.router.access.allow_networks || []).join(' ')
                  "
                  placeholder="例如 2408:8266:b321:1950::/64"
                  class="input-bordered input input-sm"
                  @change="setAccessList('allow_networks', $event)"
                />
                <span class="text-[11px] text-base-content/40"
                  >用于非 RFC1918 的自定义网段；优先级高于默认判断</span
                >
              </label>
              <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
                拒绝网段（逗号或空格分隔，可留空）
                <input
                  :value="
                    (settings.router.access.deny_networks || []).join(' ')
                  "
                  placeholder="例如 10.10.10.66/32"
                  class="input-bordered input input-sm"
                  @change="setAccessList('deny_networks', $event)"
                />
                <span class="text-[11px] text-base-content/40"
                  >优先级最高，命中即拒绝；可用于封禁某台 LAN 设备</span
                >
              </label>
              <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
                允许的 Host（逗号或空格分隔，可留空）
                <input
                  :value="
                    (settings.router.access.allowed_hosts || []).join(' ')
                  "
                  placeholder="例如 router.example.com"
                  class="input-bordered input input-sm"
                  @change="setAccessList('allowed_hosts', $event)"
                />
                <span class="text-[11px] text-base-content/40"
                  >用域名访问面板时填这里；IP 与内网后缀无需填写</span
                >
              </label>
            </div>
          </details>
        </section>
      </div>
    </template>

    <!-- Config center -->
    <template v-if="activeTab === 'config'">
      <ConfigCenter />
    </template>

    <!-- Logs tab -->
    <template v-if="activeTab === 'logs'">
      <div
        class="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border border-base-content/10 bg-base-200 p-3 text-xs"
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
        <span class="w-full text-[11px] text-base-content/40">
          类型说明：实际切换=真正调用了内核切组；规则命中=规则条件命中但未实际切换（含原因）；干跑=只记录不切换；
          仅推荐=只推荐模式；手动/系统=设置修改、冻结、数据库等；补测=主动补测；提供商更新=机场节点变化。
        </span>
      </div>
      <div
        class="shrink-0 overflow-x-auto rounded-2xl border border-base-content/10 bg-base-200 p-4"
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
        class="shrink-0 overflow-x-auto rounded-2xl border border-base-content/10 bg-base-200 p-4"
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

<style scoped>
.weight-range {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 8px;
  border-radius: 9999px;
  background: color-mix(in oklab, var(--color) 18%, transparent);
  background: linear-gradient(
    90deg,
    var(--color) 0%,
    var(--color) var(--fill, 0%),
    color-mix(in oklab, var(--color) 18%, transparent) var(--fill, 0%),
    color-mix(in oklab, var(--color) 18%, transparent) 100%
  );
  outline: none;
  cursor: pointer;
}

.weight-range::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 18px;
  height: 18px;
  border-radius: 9999px;
  background: color-mix(in oklab, var(--color) 30%, #0b1220);
  border: 3px solid var(--color);
  box-shadow: 0 0 0 3px color-mix(in oklab, var(--color) 22%, transparent);
  cursor: pointer;
}

.weight-range::-moz-range-thumb {
  width: 18px;
  height: 18px;
  border-radius: 9999px;
  background: color-mix(in oklab, var(--color) 30%, #0b1220);
  border: 3px solid var(--color);
  box-shadow: 0 0 0 3px color-mix(in oklab, var(--color) 22%, transparent);
  cursor: pointer;
}

.weight-range::-moz-range-track {
  background: transparent;
}

.settings-toggle {
  position: absolute;
  top: 0.7rem;
  right: 0.7rem;
  z-index: 20;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 30px;
  padding: 0.35rem 0.7rem;
  border-radius: 0.65rem;
  border: 1px solid color-mix(in oklab, var(--color-info) 60%, transparent);
  background: color-mix(in oklab, var(--color-info) 18%, var(--color-base-100));
  color: var(--color-info);
  font-weight: 600;
  line-height: 1.1;
  list-style: none;
  box-shadow: 0 2px 10px color-mix(in oklab, var(--color-info) 24%, transparent);
  transition:
    background-color 150ms ease,
    color 150ms ease,
    transform 150ms ease,
    box-shadow 150ms ease;
}
.settings-toggle:hover {
  transform: translateY(-1px);
  box-shadow: 0 4px 14px color-mix(in oklab, var(--color-info) 32%, transparent);
}
.settings-toggle:active {
  transform: translateY(0) scale(0.98);
}
details[open] > .settings-toggle {
  border-color: color-mix(in oklab, var(--color-warning) 55%, transparent);
  background: color-mix(
    in oklab,
    var(--color-warning) 20%,
    var(--color-base-100)
  );
  color: var(--color-warning);
  box-shadow: 0 2px 10px
    color-mix(in oklab, var(--color-warning) 24%, transparent);
}
section {
  position: relative;
}
section > div:first-child {
  padding-right: 7.8rem;
}
@media (max-width: 640px) {
  .settings-toggle {
    top: 0.55rem;
    right: 0.55rem;
    min-height: 32px;
    padding: 0.4rem 0.55rem;
    font-size: 10px;
  }
  section > div:first-child {
    padding-right: 7rem;
  }
}
.settings-toggle::-webkit-details-marker {
  display: none;
}
.settings-toggle .when-open {
  display: none;
}
details[open] > .settings-toggle .when-open {
  display: inline;
}
details[open] > .settings-toggle .when-closed {
  display: none;
}
.sub-toggle {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  margin: 0.5rem 0 0.25rem;
  padding: 0.15rem 0.5rem;
  border-radius: 0.45rem;
  border: 1px solid
    color-mix(in oklab, var(--color-base-content) 14%, transparent);
  background: color-mix(in oklab, var(--color-base-content) 6%, transparent);
  cursor: pointer;
  list-style: none;
  user-select: none;
  line-height: 1.4;
}
.sub-toggle:hover {
  background: color-mix(in oklab, var(--color-base-content) 10%, transparent);
}
.sub-toggle::-webkit-details-marker {
  display: none;
}
.sub-toggle .when-open {
  display: none;
}
details[open] > .sub-toggle .when-open {
  display: inline;
}
details[open] > .sub-toggle .when-closed {
  display: none;
}
</style>
