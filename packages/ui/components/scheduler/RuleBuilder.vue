<script setup lang="ts">
import {
  IconAlertTriangle,
  IconArrowDown,
  IconArrowUp,
  IconPlayerPlay,
  IconPlus,
  IconTrash,
} from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import ConditionNode from '~/components/scheduler/ConditionNode.vue'
import RuleGraph from '~/components/scheduler/RuleGraph.vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'RuleBuilder' })

interface RuleAction {
  type: 'switch_group' | 'notify' | 'pause' | 'resume' | 'alert'
  group?: string
  to?: string
  message?: string
}
interface Rule {
  id: string
  name: string
  enabled: boolean
  emergency?: boolean
  priority?: number
  rule_type?: 'group' | 'global'
  group?: string
  condition: Record<string, any>
  actions: RuleAction[]
  for_minutes?: number
  cooldown_sec?: number
  layout?: Record<string, { x: number; y: number }>
}
interface PreviewResult {
  name?: string
  ready: boolean
  condition_ready?: boolean
  action_ready?: boolean
  reason?: string
  condition?: Record<string, any>
  targets?: string[]
  actions?: {
    type?: string
    group?: string
    target?: string | null
    note?: string
  }[]
  blocked_by?: string[]
  last_fire?: number | null
  errors?: string[]
  warnings?: string[]
}

const { api } = useSchedulerApi()
const rules = ref<Rule[]>([])
const metrics = ref<{ key: string; label: string; unit: string }[]>([])
const operators = ref<{ key: string; label: string }[]>([])
const groups = ref<string[]>([])
const groupEnabled = ref<Record<string, boolean>>({})
const providers = ref<string[]>([])
const sets = ref<{ id: string; name: string }[]>([])
const priorityMode = ref<'per_target' | 'global'>('per_target')
const maxTargets = ref(2)
const previews = ref<Record<string, PreviewResult>>({})
const canvasOpen = ref<Record<string, boolean>>({})
const saving = ref(false)
const previewing = ref<string | null>(null)
const viewMode = ref<'directory' | 'edit'>('directory')
const editingId = ref('')
const dirFilter = ref<
  'all' | 'ready' | 'false' | 'waiting' | 'cooldown' | 'disabled' | 'error'
>('all')
const dirSearch = ref('')
const navSearch = ref('')
const navCollapsed = ref(false)
const savedRuleMap = ref<Record<string, string>>({})
const savedOrder = ref<string[]>([])
const previewIntervalSec = ref(15)
const refreshingPreviews = ref(false)
const rootEl = ref<HTMLElement | null>(null)
let previewTimer: ReturnType<typeof setInterval> | null = null
const dirFilters = [
  { key: 'all', label: '全部' },
  { key: 'ready', label: '可执行' },
  { key: 'false', label: '条件不满足' },
  { key: 'waiting', label: '等待持续' },
  { key: 'cooldown', label: '冷却中' },
  { key: 'disabled', label: '已禁用' },
  { key: 'error', label: '有错误' },
] as const

const metricLabels = computed(() => {
  const map: Record<string, string> = {}
  for (const item of metrics.value) map[item.key] = item.label
  return map
})

const actionTargets = computed(() => [
  { value: 'best_leaf', label: '最佳节点（组内直接叶子）' },
  { value: 'best_child', label: '最佳子组（组内直接子组）' },
  { value: 'best_path', label: '沿路径切换（组 → 子组 → 叶子）' },
  ...sets.value.map((s) => ({
    value: `set:${s.id}`,
    label: `集合最佳 · ${s.name}`,
  })),
  ...groups.value
    .filter((g) => g !== 'GLOBAL')
    .map((g) => ({ value: `group:${g}`, label: `指定组 · ${g}` })),
])

const targetGroups = computed(() => groups.value.filter((g) => g !== 'GLOBAL'))

function groupLabel(name: string) {
  return groupEnabled.value[name] === false ? `${name}（未启用）` : name
}

function scopeText(scope: any, rule: Rule) {
  const type = scope?.type || 'group'
  const name = scope?.name || rule.group || ''
  if (type === 'group') return name || '未选组'
  if (type === 'provider') return `机场 ${name || '未选'}`
  if (type === 'set') return `集合 ${name || '未选'}`
  if (type === 'node') return `节点 ${name || '未选'}`
  return name ? `全局 ${name}` : '全局'
}

function describeCondition(
  node: any,
  rule: Rule,
  refDepth = 0,
  nested = false,
): string {
  if (!node || typeof node !== 'object') return '空条件'
  if (node.type === 'ref') {
    if (refDepth > 3) return '引用子规则'
    const target = rules.value.find((item) => item.id === node.rule_id)
    return `引用《${
      target ? ruleTitle(target, refDepth + 1) : node.rule_id || '未选子规则'
    }》`
  }
  if (node.metric) {
    if (node.metric === 'time_window') {
      return `时间在 ${node.value || '未设置'}`
    }
    const label = metricLabels.value[node.metric] || node.metric
    const op =
      operators.value.find((item) => item.key === (node.op || 'lt'))?.label ||
      node.op ||
      ''
    const period =
      node.period === 'month'
        ? '本月'
        : node.metric.startsWith('traffic_') ||
            node.metric.startsWith('provider_')
          ? '今日'
          : ''
    return `${scopeText(node.scope, rule)} ${period}${label} ${op} ${
      node.value ?? ''
    }`
      .replace(/\s+/g, ' ')
      .trim()
  }
  const children = node.items || node.conditions || []
  if (!children.length) return '空条件'
  const type =
    node.type ||
    (node.logic === 'any' ? 'or' : node.logic === 'not' ? 'not' : 'and')
  if (type === 'not') {
    return `非（${children
      .map((child: any) => describeCondition(child, rule, refDepth, true))
      .join(' 且 ')}）`
  }
  const joiner = type === 'or' ? ' 或 ' : ' 且 '
  const text = children
    .map((child: any) => describeCondition(child, rule, refDepth, true))
    .join(joiner)
  return nested && children.length > 1 ? `（${text}）` : text
}

function actionTargetText(to?: string) {
  const value = to || 'best_leaf'
  if (value === 'best_leaf') return '组内直接最佳叶子'
  if (value === 'best_child') return '最佳子组'
  if (value === 'best_path') return '沿路径切换的最佳叶子'
  if (value.startsWith('set:')) return `集合 ${value.slice(4)} 最佳节点`
  if (value.startsWith('group:')) return value.slice(6)
  if (value.startsWith('node:')) return value.slice(5)
  return value
}

function describeAction(action: RuleAction) {
  if (action.type === 'switch_group') {
    return `把 ${action.group || '未选组'} 切到 ${actionTargetText(action.to)}`
  }
  if (action.type === 'notify') {
    return `发通知「${action.message || '规则命中'}」`
  }
  if (action.type === 'pause') return '暂停调度'
  if (action.type === 'resume') return '恢复调度'
  return '只告警'
}

function describeActions(actions: RuleAction[] = []) {
  if (!actions.length) return '无动作'
  return actions.map(describeAction).join(' → ')
}

function previewActionText(action: any) {
  if (action.type === 'switch_group') {
    if (Array.isArray(action.steps) && action.steps.length) {
      const chain = (
        action.path || action.steps.map((s: any) => s.target)
      ).join(' → ')
      return `沿路径切：${chain}`
    }
    return `${action.group} 切到 ${action.target || '（无可用目标）'}${
      action.note ? ` · ${action.note}` : ''
    }`
  }
  if (action.type === 'notify') return '发通知'
  if (action.type === 'pause') return '暂停调度'
  if (action.type === 'resume') return '恢复调度'
  return '只告警'
}

function ruleTitle(rule: Rule, refDepth = 0): string {
  if (refDepth > 3) return rule.name || rule.id
  const prefix = rule.rule_type === 'global' ? '【全局】' : ''
  const condition = describeCondition(rule.condition, rule, refDepth, false)
  return `${prefix}当 ${condition} 时，${describeActions(rule.actions)}`
}

function statusOf(rule: Rule) {
  if (!rule.enabled) {
    return { key: 'disabled', label: '已禁用', cls: 'badge-ghost' }
  }
  const preview = previews.value[rule.id]
  if (!preview) {
    return { key: 'unknown', label: '未体检', cls: 'badge-ghost' }
  }
  if (preview.errors?.length) {
    return { key: 'error', label: '有错误', cls: 'badge-error' }
  }
  if (preview.condition_ready && preview.action_ready === false) {
    return {
      key: 'error',
      label: '条件满足但无可用目标',
      cls: 'badge-error',
    }
  }
  if (preview.reason === 'no_target') {
    return {
      key: 'error',
      label: '条件满足但无可用目标',
      cls: 'badge-error',
    }
  }
  if (preview.ready) {
    return { key: 'ready', label: '可执行', cls: 'badge-success' }
  }
  if (preview.reason === 'waiting_duration') {
    return { key: 'waiting', label: '等待持续', cls: 'badge-warning' }
  }
  if (preview.reason === 'cooldown') {
    return { key: 'cooldown', label: '冷却中', cls: 'badge-info' }
  }
  return { key: 'false', label: '条件不满足', cls: 'badge-ghost' }
}

function fmtTs(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

const directoryRows = computed(() =>
  rules.value
    .map((rule, index) => ({ rule, index }))
    .sort((a, b) => {
      const ea = a.rule.emergency ? 0 : 1
      const eb = b.rule.emergency ? 0 : 1
      if (ea !== eb) return ea - eb
      const pa = Number(a.rule.priority || 5)
      const pb = Number(b.rule.priority || 5)
      if (pa !== pb) return pa - pb
      return a.index - b.index
    }),
)

const dirCounts = computed(() => {
  const counts: Record<string, number> = {
    all: directoryRows.value.length,
    ready: 0,
    false: 0,
    waiting: 0,
    cooldown: 0,
    disabled: 0,
    error: 0,
    unknown: 0,
  }
  for (const { rule } of directoryRows.value) {
    const key = statusOf(rule).key
    counts[key] = (counts[key] || 0) + 1
  }
  return counts
})

const filteredDirectory = computed(() => {
  const keyword = dirSearch.value.trim().toLowerCase()
  return directoryRows.value.filter(({ rule }) => {
    const status = statusOf(rule).key
    if (dirFilter.value !== 'all' && status !== dirFilter.value) return false
    if (!keyword) return true
    const text = `${ruleTitle(rule)} ${rule.name || ''}`.toLowerCase()
    return text.includes(keyword)
  })
})

const currentEditingRule = computed(
  () => rules.value.find((rule) => rule.id === editingId.value) || null,
)

function snapshotRules() {
  const map: Record<string, string> = {}
  rules.value.forEach((rule) => {
    map[rule.id] = JSON.stringify(rule)
  })
  savedRuleMap.value = map
  savedOrder.value = rules.value.map((rule) => rule.id)
}

const dirtyIds = computed(() => {
  const out = new Set<string>()
  const order = savedOrder.value
  rules.value.forEach((rule, index) => {
    if (savedRuleMap.value[rule.id] !== JSON.stringify(rule)) out.add(rule.id)
    const savedIndex = order.indexOf(rule.id)
    if (savedIndex < 0 || savedIndex !== index) out.add(rule.id)
  })
  return out
})

function ruleNavName(rule: Rule, index: number) {
  const name = (rule.name || '').trim()
  return name || `未命名规则 #${index + 1}`
}

const navRows = computed(() => {
  const keyword = navSearch.value.trim().toLowerCase()
  return directoryRows.value.filter(({ rule, index }) => {
    if (!keyword) return true
    return ruleNavName(rule, index).toLowerCase().includes(keyword)
  })
})

function discardRuleChanges(id: string) {
  const index = rules.value.findIndex((rule) => rule.id === id)
  if (index < 0) return
  const savedJson = savedRuleMap.value[id]
  if (!savedJson) {
    if (!confirm('这条规则还没有保存过，放弃修改会移除它，是否继续？')) return
    rules.value.splice(index, 1)
    if (editingId.value === id) {
      editingId.value = ''
      viewMode.value = 'directory'
    }
    toast.success('已移除未保存的新规则（未写入路由器）')
    refreshPreviews()
    return
  }
  if (
    !confirm(
      '放弃这条规则未保存的修改，恢复为上次保存的内容？\n\n只恢复当前编辑中的草稿，不会写入路由器。',
    )
  ) {
    return
  }
  const saved = JSON.parse(savedJson)
  const targetIndex = savedOrder.value.indexOf(id)
  rules.value.splice(index, 1)
  rules.value.splice(
    targetIndex < 0 ? index : Math.min(targetIndex, rules.value.length),
    0,
    saved,
  )
  toast.success('已放弃未保存修改，未保存标记已取消')
  refreshPreviews()
}

function discardAllChanges() {
  if (!dirtyIds.value.size) return
  if (
    !confirm(
      `放弃全部 ${dirtyIds.value.size} 条规则的未保存修改，恢复为上次保存状态？\n\n新增但未保存的规则会被移除；不会写入路由器。`,
    )
  ) {
    return
  }
  rules.value = savedOrder.value
    .map((id) => savedRuleMap.value[id])
    .filter(Boolean)
    .map((text) => JSON.parse(text))
  if (
    editingId.value &&
    !rules.value.some((rule) => rule.id === editingId.value)
  ) {
    editingId.value = ''
    viewMode.value = 'directory'
  }
  toast.success('已放弃全部未保存修改，未保存标记已取消')
  refreshPreviews()
}

function normalizeCondition(node: any, defaultGroup: string): any {
  if (!node || typeof node !== 'object') return { type: 'and', items: [] }
  if (node.type === 'ref')
    return { type: 'ref', nid: node.nid, rule_id: node.rule_id || '' }
  if (node.metric) {
    return {
      ...node,
      type: 'metric',
      scope: node.scope || { type: 'group', name: defaultGroup || '' },
      op: node.op || 'lt',
    }
  }
  const rawChildren = node.items || node.conditions || []
  const type =
    node.type ||
    (node.logic === 'any' ? 'or' : node.logic === 'not' ? 'not' : 'and')
  return {
    nid: node.nid,
    type,
    logic: type === 'or' ? 'any' : type === 'not' ? 'not' : 'all',
    items: rawChildren.map((child: any) =>
      normalizeCondition(child, defaultGroup),
    ),
  }
}

function normalizeRule(rule: any): Rule {
  if (rule.actions) {
    return {
      ...rule,
      id: rule.id || rule.name || `r-${Math.random().toString(36).slice(2, 8)}`,
      enabled: rule.enabled !== false,
      priority: Number(rule.priority || 5),
      condition: normalizeCondition(rule.condition, rule.group || ''),
      actions: rule.actions,
      for_minutes: Number(rule.for_minutes || 0),
      cooldown_sec: Number(rule.cooldown_sec || 0),
    }
  }
  const action = rule.action || {}
  return {
    id: rule.id || rule.name || `r-${Math.random().toString(36).slice(2, 8)}`,
    name: rule.name || '未命名规则',
    enabled: rule.enabled !== false,
    emergency: false,
    priority: Number(rule.priority || 5),
    rule_type: 'group',
    group: rule.group,
    condition: normalizeCondition(rule.condition, rule.group || ''),
    actions: [
      {
        type: action.type === 'alert' ? 'alert' : 'switch_group',
        group: action.group,
        to: action.to || 'best_leaf',
      },
    ],
    for_minutes: Number(rule.for_minutes || 0),
    cooldown_sec: Number(rule.cooldown_sec || 0),
  }
}

function newRule(): Rule {
  const group = targetGroups.value.includes('🚀 节点选择')
    ? '🚀 节点选择'
    : targetGroups.value[0] || ''
  return {
    id: `r-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    name: '新规则',
    enabled: true,
    emergency: false,
    priority: 5,
    rule_type: 'group',
    group,
    condition: {
      type: 'and',
      logic: 'all',
      items: [
        {
          type: 'metric',
          metric: 'group_qualified_count',
          scope: { type: 'group', name: group },
          op: 'lt',
          value: 2,
        },
      ],
    },
    actions: [{ type: 'switch_group', group, to: 'best_leaf' }],
    for_minutes: 0,
    cooldown_sec: 0,
  }
}

async function load() {
  try {
    const data = await api('/api/rules')
    metrics.value = data.metrics || []
    operators.value = data.operators || []
    groups.value = data.groups || []
    groupEnabled.value = data.group_enabled || {}
    providers.value = data.providers || []
    sets.value = data.sets || []
    priorityMode.value = data.priority_mode || 'per_target'
    maxTargets.value = Number(data.max_targets_per_round || 2)
    previewIntervalSec.value = Number(data.preview_refresh_sec ?? 15)
    rules.value = (data.rules || []).map(normalizeRule)
    snapshotRules()
    if (
      viewMode.value === 'edit' &&
      !rules.value.some((rule) => rule.id === editingId.value)
    ) {
      viewMode.value = 'directory'
    }
    restartPreviewTimer()
    if (viewMode.value === 'directory') {
      await refreshPreviews()
    } else if (currentEditingRule.value) {
      await previewRule(currentEditingRule.value)
    }
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

function openRule(rule: Rule) {
  editingId.value = rule.id
  viewMode.value = 'edit'
  rootEl.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function backToDirectory() {
  viewMode.value = 'directory'
  rootEl.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  refreshPreviews()
}

async function refreshPreviews() {
  if (!rules.value.length) {
    previews.value = {}
    return
  }
  refreshingPreviews.value = true
  try {
    const data = await api('/api/rules/preview-all', {
      method: 'POST',
      body: JSON.stringify({ rules: rules.value }),
    })
    const next: Record<string, PreviewResult> = {}
    ;(data.results || []).forEach((result: PreviewResult, index: number) => {
      const rule = rules.value[index]
      if (rule) next[rule.id] = result
    })
    previews.value = next
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    refreshingPreviews.value = false
  }
}

function restartPreviewTimer() {
  if (previewTimer) clearInterval(previewTimer)
  previewTimer = null
  const seconds = Number(previewIntervalSec.value)
  if (seconds > 0) {
    previewTimer = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return
      refreshPreviews()
    }, seconds * 1000)
  }
}

async function saveRefreshInterval() {
  let seconds = Number(previewIntervalSec.value)
  if (!Number.isFinite(seconds) || seconds < 0) seconds = 0
  seconds = Math.min(300, Math.round(seconds))
  previewIntervalSec.value = seconds
  restartPreviewTimer()
  try {
    await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({ ui: { rule_preview_refresh_sec: seconds } }),
    })
    toast.success(
      seconds > 0
        ? `目录体检自动刷新已保存：${seconds} 秒`
        : '目录体检自动刷新已关闭',
    )
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

function onVisibilityChange() {
  if (typeof document !== 'undefined' && !document.hidden) {
    refreshPreviews()
  }
}

function addRule() {
  const rule = newRule()
  rules.value.push(rule)
  openRule(rule)
}

function removeRule(index: number) {
  if (!confirm(`删除规则 ${rules.value[index]?.name || ''}？`)) return
  const [removed] = rules.value.splice(index, 1)
  if (removed && editingId.value === removed.id) {
    viewMode.value = 'directory'
    editingId.value = ''
  }
}

function moveRule(index: number, direction: number) {
  const target = index + direction
  if (target < 0 || target >= rules.value.length) return
  const [rule] = rules.value.splice(index, 1)
  if (rule) rules.value.splice(target, 0, rule)
}

function toggleCanvas(rule: Rule) {
  canvasOpen.value = {
    ...canvasOpen.value,
    [rule.id]: !canvasOpen.value[rule.id],
  }
}

function addAction(rule: Rule) {
  rule.actions.push({
    type: 'switch_group',
    group: targetGroups.value[0] || '',
    to: 'best_leaf',
  })
}

function removeAction(rule: Rule, index: number) {
  rule.actions.splice(index, 1)
}

async function savePriority(silent = false) {
  try {
    await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({
        rule_priority_mode: priorityMode.value,
        max_targets_per_round: Number(maxTargets.value),
      }),
    })
    toast.success(silent ? '执行模式已自动保存' : '执行模式已保存')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

let priorityTimer: ReturnType<typeof setTimeout> | null = null
watch([priorityMode, maxTargets], () => {
  if (priorityTimer) clearTimeout(priorityTimer)
  priorityTimer = setTimeout(savePriority, 600, true)
})

async function saveRules() {
  saving.value = true
  try {
    await api('/api/rules', {
      method: 'POST',
      body: JSON.stringify({ rules: rules.value }),
    })
    toast.success('规则已保存')
    await load()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function previewRule(rule: Rule) {
  previewing.value = rule.id
  try {
    const result = await api('/api/rules/preview', {
      method: 'POST',
      body: JSON.stringify({ rule }),
    })
    previews.value = { ...previews.value, [rule.id]: result }
    if (result.errors?.length) toast.error(result.errors.join('; '))
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    previewing.value = null
  }
}

function flattenCondition(node: any, out: any[] = []): any[] {
  if (!node) return out
  if (node.type === 'metric') {
    const scope = node.scope || {}
    const scopeLabel =
      scope.type === 'group'
        ? `组 ${scope.name}`
        : scope.type === 'provider'
          ? `机场 ${scope.name}`
          : scope.type === 'set'
            ? `集合 ${scope.name}`
            : '全局'
    const compare = node.compare_scope
      ? node.compare_scope.type === 'group'
        ? ` · 对比组 ${node.compare_scope.name}`
        : node.compare_scope.type === 'set'
          ? ` · 对比集合 ${node.compare_scope.name}`
          : node.compare_scope.type === 'provider'
            ? ` · 对比机场 ${node.compare_scope.name}`
            : ' · 对比全局'
      : ''
    out.push({
      text: `${metricLabels.value[node.metric] || node.metric} · ${scopeLabel}${compare} · 当前 ${node.actual ?? '--'} · 条件 ${node.op} ${node.value}`,
      pass: node.pass,
    })
  } else if (node.type === 'ref') {
    out.push({
      text: `引用子规则 ${node.rule_id} → ${node.pass ? '满足' : '不满足'}`,
      pass: node.pass,
    })
  } else {
    for (const child of node.items || node.conditions || []) {
      flattenCondition(child, out)
    }
  }
  return out
}

function reasonLabel(reason?: string) {
  return (
    {
      ok: '已满足，可执行',
      condition_false: '条件不满足',
      waiting_duration: '等待持续时长',
      cooldown: '冷却中',
      no_target: '条件满足，但动作无可用目标',
      error: '体检异常',
    }[reason || ''] ||
    reason ||
    '--'
  )
}

onMounted(() => {
  load()
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onBeforeUnmount(() => {
  if (previewTimer) clearInterval(previewTimer)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <div ref="rootEl" class="flex flex-col gap-4">
    <!-- Priority mode -->
    <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
      <div class="mb-2 text-sm font-medium">执行模式</div>
      <div class="grid grid-cols-1 gap-2 md:grid-cols-2">
        <label
          class="flex cursor-pointer gap-2 rounded-xl border p-3 text-xs"
          :class="
            priorityMode === 'per_target'
              ? 'border-primary/50 bg-primary/10'
              : 'border-base-content/10'
          "
        >
          <input
            v-model="priorityMode"
            type="radio"
            value="per_target"
            class="radio radio-xs"
          />
          <span>
            <span class="block font-medium">B 并行模式（默认）</span>
            每个目标组各自取从上往下第一条命中，互不阻塞；一轮最多改
            <input
              v-model.number="maxTargets"
              type="number"
              min="1"
              max="10"
              class="input-bordered input w-14 input-xs"
            />
            个组。例：节点选择命中规则 2、cf456 命中规则 4，本轮两个组都会动。
          </span>
        </label>
        <label
          class="flex cursor-pointer gap-2 rounded-xl border p-3 text-xs"
          :class="
            priorityMode === 'global'
              ? 'border-primary/50 bg-primary/10'
              : 'border-base-content/10'
          "
        >
          <input
            v-model="priorityMode"
            type="radio"
            value="global"
            class="radio radio-xs"
          />
          <span>
            <span class="block font-medium">A 保守模式</span>
            一轮只执行最靠前的一条命中规则，最多改 1 个组。例：规则 2 命中 →
            只切节点选择，cf456 的问题下一轮再说。
          </span>
        </label>
      </div>
      <div class="mt-2 flex flex-wrap items-center gap-2">
        <button class="btn btn-sm" @click="savePriority(false)">
          立即保存执行模式
        </button>
        <span class="text-xs text-success/80">
          修改数字或模式后会自动保存（约 0.6 秒）
        </span>
        <span class="text-xs text-base-content/50">
          子规则不参与顶层排序，只在被引用时计算；紧急规则可突破每轮上限。
        </span>
      </div>
    </div>

    <!-- Actions -->
    <div class="flex flex-wrap items-center gap-2">
      <button class="btn btn-primary btn-sm" @click="addRule">
        <IconPlus class="h-4 w-4" />新增规则
      </button>
      <button
        v-if="viewMode === 'directory'"
        class="btn btn-sm"
        :disabled="saving"
        @click="saveRules"
      >
        保存全部规则
      </button>
      <button
        v-if="navCollapsed"
        class="btn btn-ghost btn-xs"
        @click="navCollapsed = false"
      >
        展开规则导航
      </button>
      <span v-if="dirtyIds.size" class="badge badge-xs badge-warning">
        未保存 {{ dirtyIds.size }} 条
      </span>
      <button
        v-if="dirtyIds.size"
        class="btn btn-ghost text-warning btn-xs"
        @click="discardAllChanges"
      >
        放弃全部修改
      </button>
      <span class="text-xs text-base-content/50">
        运行时按“紧急 → 优先级 1–9（数字小优先）→
        列表顺序”排序；同级可多个，同级按列表从上到下。
      </span>
    </div>

    <!-- Rule workspace: persistent left rule navigation + right content -->
    <div
      class="grid min-w-0 grid-cols-1 items-start gap-3"
      :class="navCollapsed ? '' : 'lg:grid-cols-[15rem_minmax(0,1fr)]'"
    >
      <aside
        v-if="!navCollapsed"
        class="flex min-w-0 flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-2 lg:sticky lg:top-2 lg:max-h-[calc(100vh-5rem)] lg:overflow-y-auto"
      >
        <div class="flex flex-wrap items-center gap-1 px-1">
          <span class="text-xs font-medium">规则导航</span>
          <span class="badge badge-ghost badge-xs">
            {{ navRows.length }}/{{ rules.length }}
          </span>
          <button
            class="btn ml-auto btn-ghost btn-xs"
            title="收起规则导航"
            @click="navCollapsed = true"
          >
            收起
          </button>
        </div>
        <input
          v-model="navSearch"
          class="input-bordered input w-full input-xs"
          placeholder="搜索规则名称"
        />
        <div
          v-if="!navRows.length"
          class="rounded-lg border border-dashed border-base-content/20 p-3 text-center text-[11px] text-base-content/45"
        >
          {{ rules.length ? '没有匹配的规则名称' : '还没有规则' }}
        </div>
        <div class="flex flex-col gap-1">
          <button
            v-for="item in navRows"
            :key="`nav-${item.rule.id}`"
            class="rounded-lg border px-2 py-1.5 text-left transition"
            :class="
              item.rule.id === editingId
                ? 'border-primary bg-primary/10'
                : 'border-base-content/10 bg-base-100/30 hover:border-primary/40'
            "
            @click="openRule(item.rule)"
          >
            <div class="flex items-center gap-1">
              <span class="text-[10px] text-base-content/40">
                #{{ item.index + 1 }}
              </span>
              <span
                class="min-w-0 flex-1 truncate text-xs font-medium"
                :title="ruleNavName(item.rule, item.index)"
              >
                {{ ruleNavName(item.rule, item.index) }}
              </span>
              <span
                v-if="dirtyIds.has(item.rule.id)"
                class="badge shrink-0 badge-xs badge-warning"
                title="有修改尚未保存；可在编辑页点“放弃此规则修改”或顶部“放弃全部修改”取消，无需保存"
              >
                未保存
              </span>
            </div>
            <div
              class="mt-0.5 flex flex-wrap items-center gap-1 text-[10px] text-base-content/45"
            >
              <span class="badge badge-ghost badge-xs">
                P{{ item.rule.priority || 5 }}
              </span>
              <span class="badge badge-xs" :class="statusOf(item.rule).cls">
                {{ statusOf(item.rule).label }}
              </span>
            </div>
          </button>
        </div>
      </aside>

      <div class="flex min-w-0 flex-col gap-3">
        <!-- Rule directory -->
        <template v-if="viewMode === 'directory'">
          <div
            class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
          >
            <div class="flex flex-wrap items-center gap-2 text-xs">
              <span class="font-medium">规则目录</span>
              <span class="text-base-content/50">
                {{ rules.length }} 条 · 可执行 {{ dirCounts.ready || 0 }} ·
                不满足 {{ dirCounts.false || 0 }} · 等待
                {{ dirCounts.waiting || 0 }} · 禁用
                {{ dirCounts.disabled || 0 }}
              </span>
              <input
                v-model="dirSearch"
                class="input-bordered input ml-auto w-48 input-xs"
                placeholder="搜索标题 / 名称"
              />
              <label class="flex items-center gap-1">
                体检自动刷新
                <input
                  v-model.number="previewIntervalSec"
                  type="number"
                  min="0"
                  max="300"
                  class="input-bordered input w-16 input-xs"
                  @change="saveRefreshInterval"
                />
                秒
              </label>
              <button
                class="btn btn-ghost btn-xs"
                :disabled="refreshingPreviews"
                @click="refreshPreviews"
              >
                {{ refreshingPreviews ? '刷新中…' : '刷新体检' }}
              </button>
            </div>
            <div class="mt-2 flex flex-wrap gap-1">
              <button
                v-for="filter in dirFilters"
                :key="filter.key"
                class="btn btn-xs"
                :class="dirFilter === filter.key ? 'btn-primary' : 'btn-ghost'"
                @click="dirFilter = filter.key"
              >
                {{ filter.label }} {{ dirCounts[filter.key] || 0 }}
              </button>
            </div>
            <div class="mt-1 text-[11px] text-base-content/40">
              0 秒 =
              关闭自动刷新；间隔保存在路由器配置里，重启后仍生效。体检只计算当前值，不会执行动作。
            </div>
          </div>

          <div
            v-if="!rules.length"
            class="rounded-2xl border border-dashed border-base-content/15 p-8 text-center text-sm text-base-content/50"
          >
            还没有规则。点击“新增规则”，用下拉框点选条件与动作。
          </div>
          <div
            v-else-if="!filteredDirectory.length"
            class="rounded-2xl border border-dashed border-base-content/15 p-6 text-center text-sm text-base-content/50"
          >
            没有符合当前筛选的规则。
          </div>

          <div
            v-for="item in filteredDirectory"
            :key="item.rule.id"
            class="cursor-pointer rounded-2xl border border-base-content/10 bg-base-200 p-4 transition hover:border-primary/40"
            @click="openRule(item.rule)"
          >
            <div class="flex flex-wrap items-center gap-2">
              <span class="badge badge-sm badge-neutral"
                >#{{ item.index + 1 }}</span
              >
              <span class="badge badge-xs badge-info">
                P{{ item.rule.priority || 5 }}
              </span>
              <span
                v-if="item.rule.emergency"
                class="badge badge-xs badge-error"
              >
                紧急
              </span>
              <span class="badge badge-ghost badge-xs">
                {{ item.rule.rule_type === 'global' ? '全局' : '按组' }}
              </span>
              <span
                class="min-w-0 flex-1 truncate text-sm font-semibold"
                :title="ruleTitle(item.rule)"
              >
                {{ ruleTitle(item.rule) }}
              </span>
              <span class="badge badge-sm" :class="statusOf(item.rule).cls">
                {{ statusOf(item.rule).label }}
              </span>
            </div>
            <div
              class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-base-content/50"
            >
              <span v-if="item.rule.name">名称：{{ item.rule.name }}</span>
              <span>
                目标：{{
                  (item.rule.actions || [])
                    .filter((action) => action.type === 'switch_group')
                    .map((action) => action.group)
                    .filter(Boolean)
                    .join('、') || '无切换'
                }}
              </span>
              <span>
                最近命中：
                {{
                  previews[item.rule.id]?.last_fire
                    ? fmtTs(previews[item.rule.id]!.last_fire)
                    : '--'
                }}
              </span>
            </div>

            <div
              v-if="previews[item.rule.id]"
              class="mt-2 rounded-xl bg-base-100/40 p-2"
            >
              <div class="mb-1 flex flex-wrap items-center gap-2 text-[11px]">
                <span class="text-base-content/60">
                  {{ reasonLabel(previews[item.rule.id]!.reason) }}
                </span>
                <span
                  v-if="
                    previews[item.rule.id]!.condition_ready &&
                    previews[item.rule.id]!.blocked_by?.length
                  "
                  class="text-warning"
                >
                  条件满足，但本轮目标组已被前面的规则处理：{{
                    previews[item.rule.id]!.blocked_by!.join('、')
                  }}
                </span>
              </div>
              <div
                v-for="(line, li) in flattenCondition(
                  previews[item.rule.id]!.condition,
                )"
                :key="li"
                class="mb-0.5 flex items-center gap-1 text-[11px]"
              >
                <span
                  class="badge badge-xs"
                  :class="line.pass ? 'badge-success' : 'badge-ghost'"
                >
                  {{ line.pass ? '通过' : '不通过' }}
                </span>
                <span class="truncate" :title="line.text">{{ line.text }}</span>
              </div>
              <div class="mt-1 text-[11px] text-base-content/60">
                将执行：
                <template
                  v-for="(action, ai) in previews[item.rule.id]!.actions || []"
                  :key="ai"
                >
                  <span v-if="ai > 0"> → </span>
                  <span>{{ previewActionText(action) }}</span>
                </template>
              </div>
              <div
                v-if="previews[item.rule.id]!.errors?.length"
                class="mt-1 text-[11px] text-error"
              >
                {{ previews[item.rule.id]!.errors!.join('；') }}
              </div>
              <div
                v-if="previews[item.rule.id]!.warnings?.length"
                class="mt-1 text-[11px] text-warning"
              >
                警告：{{ previews[item.rule.id]!.warnings!.join('；') }}
              </div>
            </div>
            <div v-else class="mt-2 text-[11px] text-base-content/40">
              正在体检…
            </div>

            <div class="mt-2 flex items-center justify-end text-xs">
              <button
                class="btn btn-ghost btn-xs"
                @click.stop="openRule(item.rule)"
              >
                编辑
              </button>
            </div>
          </div>
        </template>

        <!-- Edit view -->
        <template v-if="viewMode === 'edit'">
          <!-- Edit breadcrumb -->
          <div
            class="flex flex-wrap items-center gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-3 text-xs"
          >
            <button class="btn btn-ghost btn-sm" @click="backToDirectory">
              ← 返回规则目录
            </button>
            <button
              v-if="navCollapsed"
              class="btn btn-ghost btn-xs"
              @click="navCollapsed = false"
            >
              展开规则导航
            </button>
            <span class="text-base-content/50">正在编辑</span>
            <span class="min-w-0 flex-1 truncate font-medium">
              {{
                currentEditingRule
                  ? ruleNavName(
                      currentEditingRule,
                      rules.findIndex((r) => r.id === currentEditingRule!.id),
                    )
                  : ''
              }}
            </span>
            <span
              v-if="currentEditingRule && dirtyIds.has(currentEditingRule.id)"
              class="badge badge-xs badge-warning"
            >
              未保存
            </span>
            <button
              v-if="currentEditingRule && dirtyIds.has(currentEditingRule.id)"
              class="btn btn-ghost text-warning btn-xs"
              @click="discardRuleChanges(currentEditingRule.id)"
            >
              放弃此规则修改
            </button>
            <span v-if="currentEditingRule" class="badge badge-xs badge-info">
              P{{ currentEditingRule.priority || 5 }}
            </span>
            <span
              v-if="currentEditingRule"
              class="badge badge-xs"
              :class="statusOf(currentEditingRule).cls"
            >
              {{ statusOf(currentEditingRule).label }}
            </span>
          </div>

          <template v-for="(rule, index) in rules" :key="rule.id">
            <div
              v-if="editingId === rule.id"
              class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
            >
              <!-- Header -->
              <div class="mb-3 flex flex-wrap items-center gap-2">
                <span class="badge badge-sm badge-neutral"
                  >#{{ index + 1 }}</span
                >
                <span class="badge badge-xs badge-info" title="优先级，1 最高">
                  P{{ rule.priority || 5 }}
                </span>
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
                <label class="flex items-center gap-1 text-xs">
                  优先级
                  <select
                    v-model.number="rule.priority"
                    class="select-bordered select select-xs"
                  >
                    <option v-for="level in 9" :key="level" :value="level">
                      {{ level
                      }}{{
                        level === 1 ? '（最高）' : level === 9 ? '（最低）' : ''
                      }}
                    </option>
                  </select>
                </label>
                <label class="flex items-center gap-1 text-xs">
                  类型
                  <select
                    v-model="rule.rule_type"
                    class="select-bordered select select-xs"
                  >
                    <option value="group">按组规则</option>
                    <option value="global">全局规则</option>
                  </select>
                </label>
                <label class="flex cursor-pointer items-center gap-1 text-xs">
                  <input
                    v-model="rule.emergency"
                    type="checkbox"
                    class="checkbox checkbox-xs"
                  />
                  紧急（可突破每轮 2 组上限与冻结）
                </label>
                <span class="ml-auto flex items-center gap-1">
                  <button class="btn btn-ghost btn-xs" @click="saveRules">
                    保存此规则
                  </button>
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

              <!-- Canvas -->
              <div class="mb-3">
                <div
                  class="mb-1 flex flex-wrap items-center gap-2 text-xs text-base-content/50"
                >
                  <button
                    class="btn btn-ghost btn-xs"
                    @click="toggleCanvas(rule)"
                  >
                    {{ canvasOpen[rule.id] ? '收起画布' : '展开画布' }}
                  </button>
                  <span>
                    画布默认隐藏；展开后可拖动节点、拖圆点连线（连线结构决定条件与动作）。
                  </span>
                </div>
                <RuleGraph
                  v-if="canvasOpen[rule.id]"
                  :rule="rule"
                  :metrics="metrics"
                  @layout="(layout) => (rule.layout = layout)"
                  @update:condition="(value) => (rule.condition = value)"
                  @update:actions="(value) => (rule.actions = value)"
                />
              </div>

              <!-- Flow -->
              <div
                class="grid grid-cols-1 gap-3 lg:grid-cols-[1fr_auto_1.4fr_auto_1fr]"
              >
                <div class="rounded-xl bg-base-100/40 p-2 text-xs">
                  <div class="mb-1 text-base-content/50">数据源</div>
                  <template v-if="rule.rule_type !== 'global'">
                    <div>
                      默认组（只给没有单独选择数据源的条件兜底；已选数据源的条件以自己选的为准）
                    </div>
                    <select
                      v-model="rule.group"
                      class="select-bordered select mt-1 select-sm"
                    >
                      <option v-for="g in targetGroups" :key="g" :value="g">
                        {{ groupLabel(g) }}
                      </option>
                    </select>
                  </template>
                  <template v-else>
                    <div class="text-base-content/60">
                      全局规则不绑定组；下面每个条件都要自己选择数据源（策略组 /
                      机场 / 集合）。
                    </div>
                  </template>
                </div>
                <div
                  class="hidden items-center justify-center text-base-content/30 lg:flex"
                >
                  →
                </div>
                <div class="rounded-xl bg-base-100/40 p-2">
                  <div class="mb-1 text-xs text-base-content/50">条件</div>
                  <ConditionNode
                    :node="rule.condition"
                    :metrics="metrics"
                    :operators="operators"
                    :groups="groups"
                    :providers="providers"
                    :sets="sets"
                    :rules="rules.map((r) => ({ id: r.id, name: r.name }))"
                    :default-group="
                      rule.rule_type === 'global' ? '' : rule.group || ''
                    "
                    :depth="1"
                    @update:node="(value) => (rule.condition = value)"
                  />
                </div>
                <div
                  class="hidden items-center justify-center text-base-content/30 lg:flex"
                >
                  →
                </div>
                <div class="rounded-xl bg-base-100/40 p-2 text-xs">
                  <div
                    class="mb-1 flex items-center justify-between text-base-content/50"
                  >
                    <span>动作（按顺序执行）</span>
                    <button
                      class="btn btn-ghost btn-xs"
                      @click="addAction(rule)"
                    >
                      <IconPlus class="h-4 w-4" />动作
                    </button>
                  </div>
                  <div class="flex flex-col gap-2">
                    <div
                      v-for="(action, ai) in rule.actions"
                      :key="ai"
                      class="flex flex-wrap items-center gap-1 rounded-lg border border-base-content/10 p-1"
                    >
                      <select
                        v-model="action.type"
                        class="select-bordered select select-xs"
                      >
                        <option value="switch_group">切换策略组</option>
                        <option value="notify">发通知</option>
                        <option value="pause">暂停调度</option>
                        <option value="resume">恢复调度</option>
                        <option value="alert">只告警</option>
                      </select>
                      <template v-if="action.type === 'switch_group'">
                        <select
                          v-model="action.group"
                          class="select-bordered select select-xs"
                        >
                          <option v-for="g in targetGroups" :key="g" :value="g">
                            {{ groupLabel(g) }}
                          </option>
                        </select>
                        <span
                          v-if="
                            action.group && groupEnabled[action.group] === false
                          "
                          class="text-warning"
                        >
                          未启用（保存会被拒绝）
                        </span>
                        <select
                          v-model="action.to"
                          class="select-bordered select select-xs"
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
                      <input
                        v-if="action.type === 'notify'"
                        v-model="action.message"
                        class="input-bordered input flex-1 input-xs"
                        placeholder="通知内容"
                      />
                      <button
                        class="btn btn-ghost btn-xs"
                        @click="removeAction(rule, ai)"
                      >
                        <IconTrash class="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <!-- Advanced -->
              <div class="mt-3 flex flex-wrap items-center gap-3 text-xs">
                <label class="flex items-center gap-1">
                  持续满足
                  <input
                    v-model.number="rule.for_minutes"
                    type="number"
                    min="0"
                    class="input-bordered input w-16 input-xs"
                  />
                  分钟
                </label>
                <label class="flex items-center gap-1">
                  冷却
                  <input
                    v-model.number="rule.cooldown_sec"
                    type="number"
                    min="0"
                    class="input-bordered input w-20 input-xs"
                  />
                  秒
                </label>
                <button
                  class="btn items-center gap-1 btn-sm"
                  :disabled="previewing === rule.id"
                  @click="previewRule(rule)"
                >
                  <IconPlayerPlay class="h-4 w-4" />预览 / 体检
                </button>
              </div>

              <!-- Preview result -->
              <div
                v-if="previews[rule.id]"
                class="mt-3 rounded-xl border p-3 text-xs"
                :class="
                  previews[rule.id]!.ready
                    ? 'border-success/40 bg-success/10'
                    : 'border-base-content/10 bg-base-100/40'
                "
              >
                <div class="mb-1 flex flex-wrap items-center gap-2">
                  <span
                    class="badge badge-sm"
                    :class="
                      previews[rule.id]!.ready ? 'badge-success' : 'badge-ghost'
                    "
                  >
                    {{ previews[rule.id]!.ready ? '可执行' : '不执行' }}
                  </span>
                  <span class="text-base-content/60">
                    {{ reasonLabel(previews[rule.id]!.reason) }}
                  </span>
                  <span
                    v-if="
                      previews[rule.id]!.condition_ready &&
                      previews[rule.id]!.blocked_by?.length
                    "
                    class="text-warning"
                  >
                    条件满足，但本轮目标组已被前面的规则处理：{{
                      previews[rule.id]!.blocked_by!.join('、')
                    }}
                  </span>
                </div>
                <div
                  v-for="(line, li) in flattenCondition(
                    previews[rule.id]!.condition,
                  )"
                  :key="li"
                  class="mb-0.5 flex items-center gap-1"
                >
                  <span
                    class="badge badge-xs"
                    :class="line.pass ? 'badge-success' : 'badge-ghost'"
                  >
                    {{ line.pass ? '通过' : '不通过' }}
                  </span>
                  <span>{{ line.text }}</span>
                </div>
                <div class="mt-1 text-base-content/60">
                  将执行：
                  <template
                    v-for="(action, ai) in previews[rule.id]!.actions || []"
                    :key="ai"
                  >
                    <span v-if="ai > 0"> → </span>
                    <span>{{ previewActionText(action) }}</span>
                  </template>
                </div>
                <div
                  v-if="previews[rule.id]!.errors?.length"
                  class="mt-1 flex flex-wrap items-center gap-1 text-error"
                >
                  <IconAlertTriangle class="h-4 w-4" />
                  {{ previews[rule.id]!.errors!.join('；') }}
                </div>
                <div
                  v-if="previews[rule.id]!.warnings?.length"
                  class="mt-1 text-warning"
                >
                  警告：{{ previews[rule.id]!.warnings!.join('；') }}
                </div>
              </div>
            </div>
          </template>
        </template>
      </div>
    </div>
  </div>
</template>
