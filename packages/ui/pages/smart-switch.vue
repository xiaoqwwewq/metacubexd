<script setup lang="ts">
import type {
  DecisionReason,
  GroupMetric,
  SmartSwitchRule,
  SwitchLogEntry,
} from '~/types/smart-switch'
import {
  IconActivity,
  IconAlertTriangle,
  IconChartBar,
  IconCircleCheck,
  IconClock,
  IconPlayerPause,
  IconPlayerPlay,
  IconRefresh,
  IconSettings,
  IconWand,
} from '@tabler/icons-vue'
import dayjs from 'dayjs'
import { toast } from 'vue-sonner'
import { useSmartSwitchApi } from '~/composables/useSmartSwitchApi'

const { t } = useI18n()
useHead({ title: computed(() => t('smartSwitch.title')) })

const api = useSmartSwitchApi()
const { state } = api
const activeTab = ref<'overview' | 'rules' | 'logs' | 'diagnostics'>('overview')
const logFilter = ref<'all' | 'dry' | 'real'>('all')
const ruleDraft = ref('')
const ruleErrors = ref<string[]>([])
const rulesDirty = ref(false)
const showSettings = ref(false)
const historyMap = ref<Record<string, number[]>>({})

let timer: ReturnType<typeof setInterval> | undefined

onMounted(() => {
  void api.refreshAll()
  timer = setInterval(() => void api.refreshAll(true), 15000)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})

watch(
  () => state.rules,
  (rules) => {
    if (!rulesDirty.value) ruleDraft.value = JSON.stringify(rules, null, 2)
  },
  { immediate: true, deep: true },
)

const controlledGroups = computed(() => {
  const names = new Set<string>()
  for (const rule of state.rules) {
    if (rule.enabled) rule.scope.groups.forEach((g) => names.add(g))
  }
  return names
})

const primaryGroup = computed(() => {
  const name = [...controlledGroups.value][0] || '🚀 节点选择'
  return state.groups.find((group) => group.name === name) || null
})

const bestCandidate = computed(() => {
  if (!state.decisions.length) return null
  const decision = state.decisions[0]
  if (!decision || !decision.candidates.length) return null
  return decision.candidates.find((c) => c.ok) || decision.candidates[0] || null
})

const qualifiedTotal = computed(() =>
  state.providers.reduce((sum, provider) => sum + provider.qualified, 0),
)

const todayTraffic = computed(() => {
  const nodes = state.nodes.reduce(
    (sum, node) => sum + (node.trafficToday || 0),
    0,
  )
  return nodes
})

const sortedGroups = computed(() =>
  [...state.groups].sort((a, b) => b.bestScore - a.bestScore),
)

const filteredLogs = computed(() => {
  return state.logs.filter((log) => {
    if (logFilter.value === 'dry') return !!log.dry_run
    if (logFilter.value === 'real') return !log.dry_run
    return true
  })
})

const switchCounts = computed(() => ({
  switched: state.counts.switched || 0,
  would: state.counts['would-switch'] || 0,
}))

function formatBytes(value: number) {
  if (!value) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = value
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit++
  }
  return `${size.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`
}

function formatTime(ts: number) {
  return ts ? dayjs(ts * 1000).format('MM-DD HH:mm:ss') : '—'
}

function resultTone(result: string) {
  if (result === 'switched') return 'text-success'
  if (result === 'would-switch') return 'text-info'
  if (result === 'error') return 'text-error'
  if (result === 'paused') return 'text-warning'
  return 'opacity-50'
}

function resultLabel(result: string) {
  return t(`smartSwitch.results.${result}`)
}

function reasonText(reason: DecisionReason) {
  if (reason.note) return reason.note
  if (reason.metric) {
    const actual = reason.actual ?? '—'
    return `${reason.metric} ${reason.op} ${reason.value} (${actual}) ${reason.ok ? '✓' : '✗'}`
  }
  if (reason.op === 'AND' || reason.op === 'OR')
    return `${reason.op} ${reason.ok ? '✓' : '✗'}`
  return ''
}

function logReasons(log: SwitchLogEntry) {
  return log.reasons
    .map((reason) => reasonText(reason))
    .filter(Boolean)
    .join(' · ')
}

function setTab(tab: 'overview' | 'rules' | 'logs' | 'diagnostics') {
  activeTab.value = tab
  if (tab === 'logs') void api.refreshLogs()
}

async function onValidateRules() {
  let parsed: SmartSwitchRule[]
  try {
    parsed = JSON.parse(ruleDraft.value) as SmartSwitchRule[]
  } catch (error) {
    ruleErrors.value = [error instanceof Error ? error.message : String(error)]
    return
  }
  const result = await api.validateRules(parsed)
  ruleErrors.value = result.errors || []
  if (result.ok) toast.success(t('smartSwitch.rules.valid'))
}

async function onSaveRules() {
  let parsed: SmartSwitchRule[]
  try {
    parsed = JSON.parse(ruleDraft.value) as SmartSwitchRule[]
  } catch (error) {
    ruleErrors.value = [error instanceof Error ? error.message : String(error)]
    return
  }
  const result = await api.saveRules(parsed)
  ruleErrors.value = result.errors || []
  if (result.ok) {
    rulesDirty.value = false
    toast.success(t('smartSwitch.rules.saved'))
    await api.refreshAll()
  } else {
    toast.error(t('smartSwitch.rules.saveFailed'))
  }
}

function onResetRules() {
  rulesDirty.value = false
  ruleDraft.value = JSON.stringify(state.rules, null, 2)
  ruleErrors.value = []
}

async function toggleDryRun() {
  if (!state.health) return
  await api.setDryRun(!state.health.dryRun)
}

async function togglePause() {
  if (!state.health) return
  await api.pause(!state.health.paused)
}

async function onManualSwitch(group: GroupMetric) {
  if (!group.bestLeaf || group.bestLeaf === group.now) return
  if (
    !window.confirm(
      t('smartSwitch.actions.confirmSwitch', {
        from: group.now,
        to: group.bestLeaf,
      }),
    )
  )
    return
  try {
    await api.manualSwitch(group.name, group.bestLeaf)
    toast.success(t('smartSwitch.actions.switched'))
  } catch (error) {
    toast.error(error instanceof Error ? error.message : String(error))
  }
}

async function loadHistory(group: GroupMetric) {
  if (historyMap.value[group.name]) return
  try {
    const result = await api.groupHistory(group.name)
    historyMap.value[group.name] = result.history.map((h) => h.best_score || 0)
  } catch {
    historyMap.value[group.name] = []
  }
}

function saveApiSettings() {
  showSettings.value = false
  void api.refreshAll()
}
</script>

<template>
  <div class="flex h-full min-h-0 flex-col gap-3 overflow-y-auto">
    <!-- header -->
    <div class="flex flex-wrap items-center gap-3">
      <div class="flex items-center gap-2">
        <IconWand :size="22" class="text-primary" />
        <h1 class="text-xl font-semibold">{{ t('smartSwitch.title') }}</h1>
      </div>
      <div class="flex flex-wrap items-center gap-2 text-xs">
        <span
          class="badge gap-1"
          :class="state.offline ? 'badge-error' : 'badge-success'"
        >
          {{
            state.offline ? t('smartSwitch.offline') : t('smartSwitch.online')
          }}
        </span>
        <span v-if="state.health?.dryRun" class="badge badge-info">{{
          t('smartSwitch.dryRun')
        }}</span>
        <span v-if="state.health?.paused" class="badge badge-warning">{{
          t('smartSwitch.paused')
        }}</span>
        <span v-if="state.lastSync" class="opacity-50">
          {{ t('smartSwitch.lastSync') }}
          {{ dayjs(state.lastSync).format('HH:mm:ss') }}
        </span>
      </div>
      <div class="ml-auto flex items-center gap-2">
        <button
          class="flex h-9 items-center gap-1.5 rounded-lg border border-base-content/10 bg-base-200/60 px-3 text-sm transition-colors hover:bg-base-300 disabled:opacity-40"
          :disabled="state.loading"
          @click="api.refreshAll()"
        >
          <IconRefresh :size="16" :class="{ 'animate-spin': state.loading }" />
          {{ t('smartSwitch.refresh') }}
        </button>
        <button
          v-if="state.health"
          class="flex h-9 items-center gap-1.5 rounded-lg border border-base-content/10 bg-base-200/60 px-3 text-sm transition-colors hover:bg-base-300"
          @click="toggleDryRun"
        >
          <IconActivity :size="16" />
          {{
            state.health.dryRun
              ? t('smartSwitch.endDryRun')
              : t('smartSwitch.startDryRun')
          }}
        </button>
        <button
          v-if="state.health"
          class="flex h-9 items-center gap-1.5 rounded-lg border border-base-content/10 bg-base-200/60 px-3 text-sm transition-colors hover:bg-base-300"
          @click="togglePause"
        >
          <IconPlayerPlay v-if="state.health.paused" :size="16" />
          <IconPlayerPause v-else :size="16" />
          {{
            state.health.paused
              ? t('smartSwitch.resume')
              : t('smartSwitch.pause')
          }}
        </button>
        <button
          class="flex h-9 w-9 items-center justify-center rounded-lg border border-base-content/10 bg-base-200/60 transition-colors hover:bg-base-300"
          :title="t('smartSwitch.settings')"
          @click="showSettings = !showSettings"
        >
          <IconSettings :size="16" />
        </button>
      </div>
    </div>

    <!-- offline / error -->
    <div
      v-if="state.offline"
      class="flex items-start gap-2 rounded-lg border border-error/30 bg-error/10 p-3 text-sm"
    >
      <IconAlertTriangle :size="18" class="mt-0.5 shrink-0 text-error" />
      <div class="flex flex-col gap-1">
        <span class="font-medium">{{ t('smartSwitch.offlineHint') }}</span>
        <span class="font-mono text-xs opacity-70">{{ state.error }}</span>
        <span class="text-xs opacity-60">
          {{ t('smartSwitch.baseHint') }}
          <code>{{ api.base.value || '(same origin)' }}</code>
        </span>
      </div>
    </div>

    <!-- settings -->
    <div
      v-if="showSettings"
      class="grid gap-2 rounded-lg border border-base-content/10 bg-base-200/60 p-3 text-sm sm:grid-cols-[1fr_1fr_auto]"
    >
      <label class="flex flex-col gap-1">
        <span class="text-xs opacity-60">{{ t('smartSwitch.apiBase') }}</span>
        <input
          v-model="api.apiBase.value"
          class="input-bordered input input-sm"
          placeholder="http://10.10.10.1:9095"
        />
      </label>
      <label class="flex flex-col gap-1">
        <span class="text-xs opacity-60">{{ t('smartSwitch.apiToken') }}</span>
        <input
          v-model="api.apiToken.value"
          type="password"
          class="input-bordered input input-sm"
          :placeholder="t('smartSwitch.apiTokenHint')"
        />
      </label>
      <button class="btn self-end btn-primary btn-sm" @click="saveApiSettings">
        {{ t('smartSwitch.save') }}
      </button>
    </div>

    <!-- KPI -->
    <div v-if="!state.offline" class="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <div class="rounded-lg border border-base-content/10 bg-base-200/60 p-3">
        <div class="text-xs opacity-60">{{ t('smartSwitch.kpi.current') }}</div>
        <div
          class="mt-1 truncate text-sm font-semibold"
          :title="primaryGroup?.now"
        >
          {{ primaryGroup?.now || '—' }}
        </div>
        <div class="mt-0.5 text-xs opacity-50">
          {{ primaryGroup?.name || '—' }}
        </div>
      </div>
      <div class="rounded-lg border border-base-content/10 bg-base-200/60 p-3">
        <div class="text-xs opacity-60">{{ t('smartSwitch.kpi.best') }}</div>
        <div class="mt-1 truncate text-sm font-semibold">
          {{ bestCandidate?.member || '—' }}
        </div>
        <div class="mt-0.5 text-xs opacity-50">
          {{ bestCandidate ? `${bestCandidate.score} 分` : '—' }}
        </div>
      </div>
      <div class="rounded-lg border border-base-content/10 bg-base-200/60 p-3">
        <div class="text-xs opacity-60">
          {{ t('smartSwitch.kpi.qualified') }}
        </div>
        <div class="mt-1 text-lg font-semibold">{{ qualifiedTotal }}</div>
        <div class="mt-0.5 text-xs opacity-50">
          {{ state.providers.length }} providers
        </div>
      </div>
      <div class="rounded-lg border border-base-content/10 bg-base-200/60 p-3">
        <div class="text-xs opacity-60">
          {{ t('smartSwitch.kpi.switches') }}
        </div>
        <div class="mt-1 text-lg font-semibold">
          {{ switchCounts.switched }}
          <span class="text-xs font-normal opacity-50"
            >/ {{ switchCounts.would }} dry</span
          >
        </div>
        <div class="mt-0.5 truncate text-xs opacity-50">
          {{ t('smartSwitch.kpi.traffic') }}: {{ formatBytes(todayTraffic) }}
        </div>
      </div>
    </div>

    <!-- tabs -->
    <div class="flex gap-2 rounded-lg bg-base-200/60 p-1 text-sm">
      <button
        v-for="tab in ['overview', 'rules', 'logs', 'diagnostics'] as const"
        :key="tab"
        class="flex-1 rounded-md px-3 py-1.5 transition-colors"
        :class="
          activeTab === tab
            ? 'bg-base-100 font-medium shadow-sm'
            : 'opacity-60 hover:opacity-100'
        "
        @click="setTab(tab)"
      >
        {{ t(`smartSwitch.tabs.${tab}`) }}
      </button>
    </div>

    <!-- overview -->
    <template v-if="activeTab === 'overview'">
      <div
        v-if="state.decisions.length"
        class="flex flex-col gap-2 rounded-lg border border-base-content/10 bg-base-200/60 p-3 text-sm"
      >
        <div class="flex items-center gap-2 font-medium">
          <IconChartBar :size="16" />
          {{ t('smartSwitch.decision.title') }}
        </div>
        <div
          v-for="decision in state.decisions"
          :key="`${decision.ruleId}-${decision.group}`"
          class="flex flex-col gap-1"
        >
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-mono text-xs">{{ decision.group }}</span>
            <span class="opacity-60"
              >{{ decision.from }} → {{ decision.to || '—' }}</span
            >
            <span
              class="text-xs font-medium"
              :class="resultTone(decision.result)"
            >
              {{ resultLabel(decision.result) }}
            </span>
            <span
              v-if="decision.candidates.length"
              class="ml-auto flex flex-wrap gap-1 text-[11px]"
            >
              <span
                v-for="candidate in decision.candidates.slice(0, 5)"
                :key="candidate.member"
                class="badge badge-sm"
                :class="
                  candidate.ok ? 'badge-success/20' : 'badge-ghost opacity-50'
                "
                :title="candidate.notes.join('; ')"
              >
                {{ candidate.member }} {{ candidate.score }}
              </span>
            </span>
          </div>
        </div>
      </div>

      <div class="overflow-x-auto rounded-lg border border-base-content/10">
        <table class="table w-full table-xs">
          <thead class="bg-base-200/60 text-xs">
            <tr>
              <th>{{ t('smartSwitch.groups.group') }}</th>
              <th>{{ t('smartSwitch.groups.type') }}</th>
              <th>{{ t('smartSwitch.groups.now') }}</th>
              <th>{{ t('smartSwitch.groups.bestLeaf') }}</th>
              <th class="text-right">{{ t('smartSwitch.groups.score') }}</th>
              <th class="text-right">
                {{ t('smartSwitch.groups.available') }}
              </th>
              <th class="text-right">
                {{ t('smartSwitch.groups.qualified') }}
              </th>
              <th class="text-right">
                {{ t('smartSwitch.groups.connections') }}
              </th>
              <th class="text-right">{{ t('smartSwitch.groups.traffic') }}</th>
              <th>{{ t('smartSwitch.groups.mode') }}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="group in sortedGroups"
              :key="group.name"
              class="hover:bg-base-200/40"
              :class="{ 'opacity-40': group.mode === 'follow' }"
            >
              <td class="max-w-56 truncate font-medium" :title="group.name">
                {{ group.name }}
              </td>
              <td class="text-xs opacity-60">{{ group.type }}</td>
              <td class="max-w-48 truncate text-xs" :title="group.now">
                {{ group.now }}
              </td>
              <td class="max-w-48 truncate text-xs" :title="group.bestLeaf">
                {{ group.bestLeaf || '—' }}
              </td>
              <td class="text-right font-mono">{{ group.bestScore || '—' }}</td>
              <td class="text-right font-mono">{{ group.availableCount }}</td>
              <td class="text-right font-mono">{{ group.qualifiedCount }}</td>
              <td class="text-right font-mono">{{ group.connectionCount }}</td>
              <td class="text-right font-mono">
                {{ formatBytes(group.trafficToday) }}
              </td>
              <td>
                <span
                  class="badge badge-xs"
                  :class="
                    group.role === 'candidate'
                      ? 'badge-primary/20'
                      : 'badge-ghost'
                  "
                >
                  {{ group.role }}
                </span>
              </td>
              <td class="text-right">
                <button
                  v-if="
                    controlledGroups.has(group.name) &&
                    group.bestLeaf &&
                    group.bestLeaf !== group.now
                  "
                  class="btn btn-ghost text-warning btn-xs"
                  :title="t('smartSwitch.actions.switchToBest')"
                  @click="onManualSwitch(group)"
                >
                  <IconWand :size="14" />
                </button>
                <span
                  v-if="historyMap[group.name]?.length"
                  class="ml-1 inline-flex"
                >
                  <ScoreSparkline
                    :values="historyMap[group.name]"
                    :label="`${group.name} trend`"
                  />
                </span>
                <button
                  v-else-if="controlledGroups.has(group.name)"
                  class="btn btn-ghost opacity-40 btn-xs"
                  :title="t('smartSwitch.groups.loadHistory')"
                  @click="loadHistory(group)"
                >
                  <IconClock :size="14" />
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- rules -->
    <template v-if="activeTab === 'rules'">
      <div
        class="rounded-lg border border-base-content/10 bg-base-200/60 p-3 text-xs opacity-70"
      >
        {{ t('smartSwitch.rules.hint') }}
      </div>
      <textarea
        v-model="ruleDraft"
        spellcheck="false"
        class="min-h-[380px] w-full flex-1 resize-y rounded-lg border border-base-content/10 bg-base-100 p-3 font-mono text-xs leading-relaxed focus:border-primary focus:outline-none"
        @input="rulesDirty = true"
      />
      <div class="flex flex-wrap items-center gap-2">
        <button class="btn btn-sm" @click="onValidateRules">
          {{ t('smartSwitch.rules.validate') }}
        </button>
        <button class="btn btn-primary btn-sm" @click="onSaveRules">
          {{ t('smartSwitch.rules.save') }}
        </button>
        <button
          class="btn btn-ghost btn-sm"
          :disabled="!rulesDirty"
          @click="onResetRules"
        >
          {{ t('smartSwitch.rules.reset') }}
        </button>
        <span
          v-if="!rulesDirty"
          class="flex items-center gap-1 text-xs opacity-50"
        >
          <IconCircleCheck :size="14" /> {{ t('smartSwitch.rules.noChanges') }}
        </span>
      </div>
      <ul
        v-if="ruleErrors.length"
        class="rounded-lg border border-error/30 bg-error/10 p-2 text-xs text-error"
      >
        <li v-for="error in ruleErrors" :key="error" class="py-0.5">
          • {{ error }}
        </li>
      </ul>
    </template>

    <!-- logs -->
    <template v-if="activeTab === 'logs'">
      <div class="flex items-center gap-2 text-sm">
        <div class="flex rounded-lg bg-base-200/60 p-1 text-xs">
          <button
            v-for="option in ['all', 'dry', 'real'] as const"
            :key="option"
            class="rounded-md px-3 py-1"
            :class="
              logFilter === option
                ? 'bg-base-100 font-medium shadow-sm'
                : 'opacity-60'
            "
            @click="logFilter = option"
          >
            {{ t(`smartSwitch.logs.filters.${option}`) }}
          </button>
        </div>
        <span class="ml-auto text-xs opacity-50"
          >{{ filteredLogs.length }} rows</span
        >
      </div>
      <div
        v-if="!filteredLogs.length"
        class="rounded-lg border border-base-content/10 p-6 text-center text-sm opacity-50"
      >
        {{ t('smartSwitch.logs.noLogs') }}
      </div>
      <div
        v-else
        class="overflow-x-auto rounded-lg border border-base-content/10"
      >
        <table class="table w-full table-xs">
          <thead class="bg-base-200/60 text-xs">
            <tr>
              <th>{{ t('smartSwitch.logs.time') }}</th>
              <th>{{ t('smartSwitch.logs.group') }}</th>
              <th>{{ t('smartSwitch.logs.fromTo') }}</th>
              <th>{{ t('smartSwitch.logs.result') }}</th>
              <th>{{ t('smartSwitch.logs.rule') }}</th>
              <th>{{ t('smartSwitch.logs.reasons') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="log in filteredLogs" :key="log.id" class="align-top">
              <td class="font-mono text-[11px] whitespace-nowrap">
                {{ formatTime(log.ts) }}
              </td>
              <td class="max-w-40 truncate text-xs">{{ log.group_name }}</td>
              <td class="max-w-56 text-xs">
                <span class="truncate"
                  >{{ log.from_node }} → {{ log.to_node || '—' }}</span
                >
                <span v-if="log.dry_run" class="ml-1 badge badge-xs badge-info"
                  >dry</span
                >
              </td>
              <td class="text-xs font-medium" :class="resultTone(log.result)">
                {{ resultLabel(log.result) }}
              </td>
              <td class="text-xs opacity-60">{{ log.rule_name || '—' }}</td>
              <td class="max-w-96 text-[11px] opacity-60">
                {{ logReasons(log) || '—' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- diagnostics -->
    <template v-if="activeTab === 'diagnostics'">
      <div
        v-if="!state.diagnostics.length"
        class="rounded-lg border border-base-content/10 p-6 text-center text-sm opacity-50"
      >
        {{ t('smartSwitch.diag.noIssues') }}
      </div>
      <div v-else class="flex flex-col gap-2">
        <div
          v-for="issue in state.diagnostics"
          :key="`${issue.code}-${issue.subject}`"
          class="rounded-lg border p-3 text-sm"
          :class="{
            'border-error/30 bg-error/10': issue.level === 'error',
            'border-warning/30 bg-warning/10': issue.level === 'warning',
            'border-base-content/10 bg-base-200/60': issue.level === 'info',
          }"
        >
          <div class="flex flex-wrap items-center gap-2">
            <span class="badge badge-xs">{{ issue.level }}</span>
            <span class="font-medium">{{ issue.subject }}</span>
            <span class="ml-auto font-mono text-[11px] opacity-50">{{
              issue.code
            }}</span>
          </div>
          <div class="mt-1 text-xs">{{ issue.symptom }}</div>
          <div class="mt-0.5 text-xs opacity-70">{{ issue.impact }}</div>
          <div class="mt-0.5 text-xs opacity-60">→ {{ issue.suggestion }}</div>
        </div>
      </div>
    </template>
  </div>
</template>
