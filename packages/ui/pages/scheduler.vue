<script setup lang="ts">
import type {
  Decision,
  GroupInfo,
  Metric,
  Operator,
  ProviderInfo,
  Rule,
  Status,
  TestResult,
} from '~/composables/scheduler/types'
import { IconAlertTriangle, IconRefresh } from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import CfGroupsPanel from '~/components/scheduler/CfGroupsPanel.vue'
import ChartsTab from '~/components/scheduler/ChartsTab.vue'
import ConfigCenter from '~/components/scheduler/ConfigCenter.vue'
import ConfigDiagnostics from '~/components/scheduler/ConfigDiagnostics.vue'
import LogsTab from '~/components/scheduler/LogsTab.vue'
import NodeStatsPanel from '~/components/scheduler/NodeStatsPanel.vue'
import OverviewPanel from '~/components/scheduler/OverviewPanel.vue'
import PassiveTrafficPanel from '~/components/scheduler/PassiveTrafficPanel.vue'
import RecommendPanel from '~/components/scheduler/RecommendPanel.vue'
import ResearchPanel from '~/components/scheduler/ResearchPanel.vue'
import ResourcesPanel from '~/components/scheduler/ResourcesPanel.vue'

import RuleBuilder from '~/components/scheduler/RuleBuilder.vue'
import RulesTab from '~/components/scheduler/RulesTab.vue'
import SetsPanel from '~/components/scheduler/SetsPanel.vue'
import SettingsBackupCard from '~/components/scheduler/SettingsBackupCard.vue'
import SettingsBehaviorCards from '~/components/scheduler/SettingsBehaviorCards.vue'
import SettingsDatabaseCard from '~/components/scheduler/SettingsDatabaseCard.vue'
import SettingsGroupsTelegramCards from '~/components/scheduler/SettingsGroupsTelegramCards.vue'
import SettingsProbeCard from '~/components/scheduler/SettingsProbeCard.vue'
import SettingsScoringCards from '~/components/scheduler/SettingsScoringCards.vue'
import SettingsStatsAccessCards from '~/components/scheduler/SettingsStatsAccessCards.vue'
import StatusTab from '~/components/scheduler/StatusTab.vue'
import TrafficPanel from '~/components/scheduler/TrafficPanel.vue'
import {
  fmtTime,
  formatDetail,
  logModeLabel,
  logModeOptions,
  logReasonText,
  logResultText,
  logSummaryText,
  modeLabel,
  ruleOf,
  scoreClass,
} from '~/composables/scheduler/format'
import {
  buildSettingsPayload,
  ensureSettingsForms,
} from '~/composables/scheduler/settingsForms'
import { useSchedulerCharts } from '~/composables/scheduler/useSchedulerCharts'
import { useSchedulerEgress } from '~/composables/scheduler/useSchedulerEgress'
import { useSchedulerPrefs } from '~/composables/scheduler/useSchedulerPrefs'

defineOptions({ name: 'SchedulerPage' })
useHead({ title: '智能调度' })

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
const providers = ref<ProviderInfo[]>([])
const settings = ref<any>(null)
const egressMeta = ref<any>(null)
const storage = ref<any>(null)
const healthOverview = ref<any>(null)
const dbStats = ref<any>(null)
const exportGroups = ref<string[]>([])
const exportProviders = ref<string[]>([])
const rules = ref<Rule[]>([])
const metrics = ref<Metric[]>([])
const operators = ref<Operator[]>([])
const groupNames = ref<string[]>([])
const testResults = ref<TestResult[]>([])
const error = ref('')
const saving = ref(false)

const {
  activeTab,
  tabs,
  logScope,
  logModeFilter,
  logSearch,
  logSelectedGroups,
  applyUiPrefs,
  setTab,
} = useSchedulerPrefs({ api, settings })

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

const {
  egressGroupEntries,
  ensureEgressGroups,
  egressGroupOptions,
  egressProviderOptions,
  egressInternalOptions,
  addEgressGroup,
  removeEgressGroup,
  onEgressGroupSelect,
  onEgressProviderChange,
  egressMappingStatus,
  egressStatusClass,
  loadEgressMeta,
} = useSchedulerEgress({ api, settings, egressMeta })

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
  ensureSettingsForms(settings.value, targetGroupNames.value, providers.value)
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
  await savePatch(buildSettingsPayload(s))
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

const {
  chartRangeHours,
  chartSelection,
  notifyRows,
  loadCharts,
  trafficOptions,
  latencyCharts,
  heatmapGroups,
  connectionsOptions,
  tickOptions,
  scoreOptions,
  qualifiedOptions,
  distributionOptions,
  usageOptions,
  decisionOptions,
  quotaOptions,
  notifyOptions,
  providerTrafficOptions,
  ruleHitOptions,
} = useSchedulerCharts({
  api,
  settings,
  decisions,
  providers,
  targetGroupNames,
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
    class="mx-auto flex min-h-0 w-full max-w-7xl flex-1 flex-col gap-4 overflow-y-auto p-3 sm:p-5 [&>*]:shrink-0"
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
      <StatusTab
        :status="status"
        :frozen-groups="frozenGroups"
        :groups="groups"
        :saving="saving"
        :fmt-time="fmtTime"
        :score-class="scoreClass"
        :unfreeze-all="unfreezeAll"
        :unfreeze-group="unfreezeGroup"
        :add-current-to-pool="addCurrentToPool"
        :switch-pool-best="switchPoolBest"
      />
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
      <ChartsTab
        v-model:chart-range-hours="chartRangeHours"
        :chart-selection="chartSelection"
        :load-charts="loadCharts"
        :set-tab="setTab"
        :traffic-options="trafficOptions"
        :score-options="scoreOptions"
        :qualified-options="qualifiedOptions"
        :connections-options="connectionsOptions"
        :latency-charts="latencyCharts"
        :provider-traffic-options="providerTrafficOptions"
        :usage-options="usageOptions"
        :tick-options="tickOptions"
        :distribution-options="distributionOptions"
        :decision-options="decisionOptions"
        :quota-options="quotaOptions"
        :rule-hit-options="ruleHitOptions"
        :notify-options="notifyOptions"
        :heatmap-groups="heatmapGroups"
      />
    </template>

    <!-- Rules tab -->
    <template v-if="activeTab === 'rules'">
      <RulesTab
        v-model:rules="rules"
        :saving="saving"
        :test-results="testResults"
        :target-group-names="targetGroupNames"
        :providers="providers"
        :metrics="metrics"
        :operators="operators"
        :action-targets="actionTargets"
        :add-rule="addRule"
        :test-rules="testRules"
        :save-rules="saveRules"
        :move-rule="moveRule"
        :remove-rule="removeRule"
      />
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

      <div class="settings-grid grid grid-cols-1 gap-4 lg:grid-cols-2">
        <!-- 1-4. scoring / health gate / color scoring / sampling -->
        <SettingsScoringCards
          v-model:settings="settings"
          :normalized-weights="normalizedWeights"
        />

        <!-- 5. active probe -->
        <SettingsProbeCard
          v-model:settings="settings"
          :providers="providers"
          :saving="saving"
          :status="status"
          :site-sites-text="siteSitesText"
          :fmt-time="fmtTime"
          :on-site-sites-input="onSiteSitesInput"
          :probe-now="probeNow"
          :save-egress-groups="saveEgressGroups"
          :egress-group-entries="egressGroupEntries"
          :egress-group-options="egressGroupOptions"
          :egress-provider-options="egressProviderOptions"
          :egress-internal-options="egressInternalOptions"
          :egress-mapping-status="egressMappingStatus"
          :egress-status-class="egressStatusClass"
          :add-egress-group="addEgressGroup"
          :remove-egress-group="removeEgressGroup"
          :on-egress-group-select="onEgressGroupSelect"
          :on-egress-provider-change="onEgressProviderChange"
          :load-egress-meta="loadEgressMeta"
        />

        <!-- 6-8. freeze / anti-flap / ui-logs -->
        <SettingsBehaviorCards
          v-model:settings="settings"
          :status="status"
          :saving="saving"
          :fmt-time="fmtTime"
          :end-dry-run="endDryRun"
          :reset-dry-run="resetDryRun"
        />

        <!-- 9-10. groups opt-in / telegram -->
        <SettingsGroupsTelegramCards
          v-model:settings="settings"
          :groups="groups"
          :pool-groups="poolGroups"
          :target-group-names="targetGroupNames"
          :error="error"
          :saving="saving"
          :save-telegram="saveTelegram"
          :test-telegram="testTelegram"
        />

        <!-- 12. database -->
        <SettingsDatabaseCard
          v-model:settings="settings"
          :storage="storage"
          :db-stats="dbStats"
          :saving="saving"
          :load-storage="loadStorage"
          :load-db-stats="loadDbStats"
          :restart-agent="restartAgent"
          :save-settings="saveSettings"
        />

        <!-- 13. config backup / node data export -->
        <SettingsBackupCard
          :saving="saving"
          :db-stats="dbStats"
          :export-groups="exportGroups"
          :export-providers="exportProviders"
          :groups="groups"
          :providers="providers"
          :fmt-time="fmtTime"
          :backup-db="backupDb"
          :download-config="downloadConfig"
          :download-diagnostic="downloadDiagnostic"
          :export-pack="exportPack"
          :load-db-stats="loadDbStats"
          :prune-db="pruneDb"
          :toggle-export-group="toggleExportGroup"
          :toggle-export-provider="toggleExportProvider"
          :import-config="importConfig"
        />

        <!-- 14-15. node stats db / access control -->
        <SettingsStatsAccessCards
          v-model:settings="settings"
          :access-info="accessInfo"
          :set-access-list="setAccessList"
        />
      </div>
    </template>

    <!-- Config center -->
    <template v-if="activeTab === 'config'">
      <ConfigCenter />
    </template>

    <!-- Logs tab -->
    <template v-if="activeTab === 'logs'">
      <LogsTab
        v-model:log-scope="logScope"
        v-model:log-mode-filter="logModeFilter"
        v-model:log-search="logSearch"
        v-model:log-selected-groups="logSelectedGroups"
        :decisions="decisions"
        :enabled-group-set="enabledGroupSet"
        :filtered-decisions="filteredDecisions"
        :log-group-options="logGroupOptions"
        :log-mode-options="logModeOptions"
        :notify-rows="notifyRows"
        :fmt-time="fmtTime"
        :format-detail="formatDetail"
        :log-mode-label="logModeLabel"
        :log-reason-text="logReasonText"
        :log-result-text="logResultText"
        :log-summary-text="logSummaryText"
        :rule-of="ruleOf"
        :toggle-log-group="toggleLogGroup"
        :export-decisions-csv="exportDecisionsCsv"
      />
    </template>
  </div>
</template>

<style scoped>
.settings-grid :deep(.weight-range) {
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

.settings-grid :deep(.weight-range::-webkit-slider-thumb) {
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

.settings-grid :deep(.weight-range::-moz-range-thumb) {
  width: 18px;
  height: 18px;
  border-radius: 9999px;
  background: color-mix(in oklab, var(--color) 30%, #0b1220);
  border: 3px solid var(--color);
  box-shadow: 0 0 0 3px color-mix(in oklab, var(--color) 22%, transparent);
  cursor: pointer;
}

.settings-grid :deep(.weight-range::-moz-range-track) {
  background: transparent;
}

.settings-grid :deep(.settings-toggle) {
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
.settings-grid :deep(.settings-toggle:hover) {
  transform: translateY(-1px);
  box-shadow: 0 4px 14px color-mix(in oklab, var(--color-info) 32%, transparent);
}
.settings-grid :deep(.settings-toggle:active) {
  transform: translateY(0) scale(0.98);
}
.settings-grid :deep(details[open] > .settings-toggle) {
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
.settings-grid :deep(section) {
  position: relative;
}
.settings-grid :deep(section > div:first-child) {
  padding-right: 7.8rem;
}
@media (max-width: 640px) {
  .settings-grid :deep(.settings-toggle) {
    top: 0.55rem;
    right: 0.55rem;
    min-height: 32px;
    padding: 0.4rem 0.55rem;
    font-size: 10px;
  }
  .settings-grid :deep(section > div:first-child) {
    padding-right: 7rem;
  }
}
.settings-grid :deep(.settings-toggle::-webkit-details-marker) {
  display: none;
}
.settings-grid :deep(.settings-toggle .when-open) {
  display: none;
}
.settings-grid :deep(details[open] > .settings-toggle .when-open) {
  display: inline;
}
.settings-grid :deep(details[open] > .settings-toggle .when-closed) {
  display: none;
}
.settings-grid :deep(.sub-toggle) {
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
.settings-grid :deep(.sub-toggle:hover) {
  background: color-mix(in oklab, var(--color-base-content) 10%, transparent);
}
.settings-grid :deep(.sub-toggle::-webkit-details-marker) {
  display: none;
}
.settings-grid :deep(.sub-toggle .when-open) {
  display: none;
}
.settings-grid :deep(details[open] > .sub-toggle .when-open) {
  display: inline;
}
.settings-grid :deep(details[open] > .sub-toggle .when-closed) {
  display: none;
}
</style>
