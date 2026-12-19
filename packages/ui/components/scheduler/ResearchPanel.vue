<script setup lang="ts">
import type Highcharts from 'highcharts'
import { IconDownload, IconRefresh } from '@tabler/icons-vue'
import { computed, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import ChartBox from '~/components/scheduler/ChartBox.vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'ResearchPanel' })

const { api } = useSchedulerApi()
const groups = ref<any[]>([])
const leaves = ref<any[]>([])
const settings = ref<any>(null)
const selectedGroups = ref<string[]>([])
const selectedNodes = ref<string[]>([])
const groupSearch = ref('')
const nodeSearch = ref('')
const hours = ref(6)
const useOverride = ref(false)
const override = ref<any>(null)
const result = ref<any>(null)
const loading = ref(false)
const metric = ref<string>('total')
const showSnapshots = ref(true)
let timer: ReturnType<typeof setTimeout> | null = null

const palette = [
  '#36c5f0',
  '#f2c94c',
  '#6fcf97',
  '#9b8afb',
  '#f08a5d',
  '#eb5757',
  '#56ccf2',
  '#bb6bd9',
  '#27ae60',
  '#e91e63',
]

const formula = computed(() => result.value?.formula || settings.value?.scoring)
const nodes = computed(() => result.value?.nodes || [])
const groupInfos = computed(() => result.value?.groups || [])

const groupOptions = computed(() => {
  const keyword = groupSearch.value.trim().toLowerCase()
  return groups.value
    .filter((g) => g.name !== 'GLOBAL')
    .filter((g) => !keyword || g.name.toLowerCase().includes(keyword))
})

const nodeOptions = computed(() => {
  const keyword = nodeSearch.value.trim().toLowerCase()
  return leaves.value
    .filter((n) => !keyword || n.node.toLowerCase().includes(keyword))
    .slice(0, 100)
})

const weights = computed(() => formula.value?.weights || {})
const weightTotal = computed(
  () =>
    Number(weights.value.latency || 0) +
    Number(weights.value.stability || 0) +
    Number(weights.value.successRate || 0),
)
function weightPct(key: 'latency' | 'stability' | 'successRate') {
  const total = weightTotal.value
  if (!total) return 0
  return Math.round((Number(weights.value[key] || 0) / total) * 1000) / 10
}

function contribution(
  score?: number | null,
  key: 'latency' | 'stability' | 'successRate' = 'latency',
) {
  if (score == null) return '--'
  return ((Number(score) * weightPct(key)) / 100).toFixed(1)
}
function loss(
  score?: number | null,
  key: 'latency' | 'stability' | 'successRate' = 'latency',
) {
  if (score == null) return '--'
  return (((100 - Number(score)) * weightPct(key)) / 100).toFixed(1)
}

function lossItems(node: any) {
  const items: { loss: number; text: string }[] = []
  if (node.score == null) {
    const noScore = (node.ineligible_reasons || []).filter(
      (r: any) => r.code === 'no_score',
    )
    if (noScore.length) {
      for (const r of noScore) {
        items.push({
          loss: 999,
          text: `${r.text} → ${r.setting || ''}`,
        })
      }
    } else {
      items.push({ loss: 999, text: '样本不足或数据过期，无法评分' })
    }
  }
  if (!node.recent_pass) {
    const reasons = node.gate_reasons || []
    if (reasons.length) {
      for (const r of reasons) {
        items.push({
          loss: 500,
          text: `${r.text} → ${r.setting || ''}`,
        })
      }
    } else {
      items.push({
        loss: 500,
        text: `最近 ${node.recent_total ?? 0} 次未通过健康门槛：成功 ${node.recent_ok ?? 0}/${node.recent_total ?? 0}`,
      })
    }
  }
  if (node.stale) {
    items.push({
      loss: 400,
      text: node.stale_reason?.text
        ? `${node.stale_reason.text} → ${node.stale_reason.setting || ''}`
        : '数据过期，不参与推荐',
    })
  }
  if (node.latency != null) {
    items.push({
      loss: Number(loss(node.latency, 'latency')),
      text: `延迟分 ${node.latency}（中位 ${node.median_ms ?? '--'}ms，权重 ${weightPct('latency')}%），损失 ${loss(node.latency, 'latency')} 分`,
    })
  }
  if (node.stability != null) {
    items.push({
      loss: Number(loss(node.stability, 'stability')),
      text: `稳定性分 ${node.stability}（CV ${node.cv ?? '--'}，权重 ${weightPct('stability')}%），损失 ${loss(node.stability, 'stability')} 分`,
    })
  }
  if (node.success != null) {
    items.push({
      loss: Number(loss(node.success, 'successRate')),
      text: `成功率分 ${node.success}（${node.success_pct ?? '--'}%，权重 ${weightPct('successRate')}%），损失 ${loss(node.success, 'successRate')} 分`,
    })
  }
  if (node.color?.available) {
    const c = node.color
    items.push({
      loss: Math.abs(Number(c.adj || 0)) + 1,
      text: `颜色修正 ${c.adj > 0 ? '+' : ''}${c.adj} 分（序列 ${c.string || '--'}，最新${colorLabel(c.latest_color)}，连续绿 ${c.green_streak}，连续红 ${c.red_streak}，断档 ${c.gap_count} 处；奖励 +${c.reward} / 最新 -${c.latest_penalty} / 其他 -${c.other_penalty} / 断档 -${c.gap_penalty} / 连续红 -${c.red_penalty}）`,
    })
    if (node.score_plan !== 'classic') {
      items.push({
        loss: 0,
        text: `方案 ${planLabel(node.score_plan)}：基础分 ${node.base_score ?? '--'}，颜色质量 ${node.color_quality ?? '--'}`,
      })
    }
  }
  if (node.only_fallback) {
    items.push({
      loss: 300,
      text: `连续红次数达到阈值（≥${formula.value?.color?.fallback_red_streak ?? 3}），仅作最后兜底`,
    })
  }
  if (node.load_penalty > 0) {
    items.push({
      loss: Number(node.load_penalty) + 1,
      text: `连接负载惩罚 -${node.load_penalty}（当前连接 ${node.load_connections ?? 0} 条），只影响推荐排序，不改基础分和历史`,
    })
  }
  return items.sort((a, b) => b.loss - a.loss)
}

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

function toggleGroup(name: string) {
  selectedGroups.value = selectedGroups.value.includes(name)
    ? selectedGroups.value.filter((item) => item !== name)
    : [...selectedGroups.value, name]
}
function toggleNode(name: string) {
  selectedNodes.value = selectedNodes.value.includes(name)
    ? selectedNodes.value.filter((item) => item !== name)
    : [...selectedNodes.value, name]
}

function colorFor(index: number) {
  return palette[index % palette.length]
}

function chartSeries(
  node: any,
  index: number,
  withSubs: boolean,
): Highcharts.SeriesOptionsType[] {
  const history = node.history || {}
  const series: Highcharts.SeriesOptionsType[] = [
    {
      type: 'spline',
      name: node.node,
      color: colorFor(index),
      data: history.total || [],
    } as Highcharts.SeriesOptionsType,
  ]
  if (withSubs) {
    series.push(
      {
        type: 'spline',
        name: '延迟分',
        color: '#9b8afb',
        dashStyle: 'ShortDot',
        data: history.latency || [],
      } as Highcharts.SeriesOptionsType,
      {
        type: 'spline',
        name: '稳定性分',
        color: '#6fcf97',
        dashStyle: 'ShortDot',
        data: history.stability || [],
      } as Highcharts.SeriesOptionsType,
      {
        type: 'spline',
        name: '成功率',
        color: '#f2c94c',
        dashStyle: 'ShortDot',
        data: history.success || [],
      } as Highcharts.SeriesOptionsType,
    )
  }
  if (showSnapshots.value && node.snapshots?.length) {
    series.push({
      type: 'spline',
      name: '快照总分',
      color: colorFor(index),
      dashStyle: 'ShortDash',
      opacity: 0.6,
      data: node.snapshots.map((item: any) => [item.ts * 1000, item.score]),
    } as Highcharts.SeriesOptionsType)
  }
  return series
}

const combinedOptions = computed<Highcharts.Options>(() => ({
  chart: { type: 'spline', backgroundColor: 'transparent' },
  credits: { enabled: false },
  title: { text: undefined },
  xAxis: { type: 'datetime' },
  yAxis: { title: { text: '分' }, min: 0, max: 100 },
  tooltip: { shared: true },
  legend: { enabled: true },
  series: nodes.value.flatMap((node: any, index: number) => {
    const series = [
      {
        type: 'spline',
        name: node.node,
        color: colorFor(index),
        data: (node.history || {})[metric.value] || [],
      } as Highcharts.SeriesOptionsType,
    ]
    if (
      metric.value === 'total' &&
      showSnapshots.value &&
      node.snapshots?.length
    ) {
      series.push({
        type: 'spline',
        name: `${node.node}（快照）`,
        color: colorFor(index),
        dashStyle: 'ShortDash',
        opacity: 0.55,
        data: node.snapshots.map((item: any) => [item.ts * 1000, item.score]),
      } as Highcharts.SeriesOptionsType)
    }
    return series
  }),
}))

function cardOptions(node: any, index: number): Highcharts.Options {
  return {
    chart: { type: 'spline', backgroundColor: 'transparent', height: 180 },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '分' }, min: 0, max: 100 },
    tooltip: { shared: true },
    legend: { enabled: true },
    series: chartSeries(node, index, true),
  }
}

async function loadOptions() {
  try {
    const [overview, nodeData, cfg] = await Promise.all([
      api('/api/overview'),
      api('/api/nodes'),
      api('/api/settings'),
    ])
    groups.value = overview.groups || []
    leaves.value = nodeData || []
    settings.value = cfg
    normalizeOverride()
    if (!selectedGroups.value.length) {
      const enabledName = (overview.groups || []).find(
        (g: any) => cfg.groups?.[g.name]?.enabled && g.name !== 'GLOBAL',
      )?.name
      if (enabledName) selectedGroups.value = [enabledName]
    }
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

async function fetchResearch() {
  if (!selectedGroups.value.length && !selectedNodes.value.length) {
    result.value = null
    return
  }
  loading.value = true
  try {
    result.value = await api('/api/research', {
      method: 'POST',
      body: JSON.stringify({
        groups: selectedGroups.value,
        nodes: selectedNodes.value,
        hours: hours.value,
        override: useOverride.value ? override.value : null,
      }),
    })
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

function scheduleFetch() {
  if (timer) clearTimeout(timer)
  timer = setTimeout(fetchResearch, 400)
}

function normalizeOverride() {
  const sc = JSON.parse(JSON.stringify(settings.value?.scoring || {}))
  if (!sc.weights) sc.weights = {}
  if (!sc.health_gate) sc.health_gate = {}
  const defaults: Record<string, any> = {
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
  if (!sc.color) sc.color = {}
  for (const [key, value] of Object.entries(defaults)) {
    if (sc.color[key] === undefined) sc.color[key] = value
  }
  if (!sc.score_plan) sc.score_plan = 'overlay'
  override.value = sc
}

function resetOverride() {
  normalizeOverride()
}

function planLabel(plan?: string) {
  return (
    { classic: '经典', overlay: '叠加', independent: '独立' }[plan || ''] ||
    plan ||
    '--'
  )
}

function colorLabel(color?: string) {
  return { green: '绿', yellow: '黄', red: '红' }[color || ''] || color || '--'
}

function exportCsv() {
  if (!nodes.value.length) return
  const rows: string[][] = [
    [
      'node',
      'source',
      'ts',
      'total',
      'base_score',
      'color_adj',
      'color_quality',
      'color_string',
      'plan',
      'latency',
      'stability',
      'success',
    ],
  ]
  for (const node of nodes.value) {
    const history = node.history || {}
    const total = history.total || []
    const base = history.base_score || []
    const colorAdj = history.color_adj || []
    const colorQuality = history.color_quality || []
    const latency = history.latency || []
    const stability = history.stability || []
    const success = history.success || []
    total.forEach((point: [number, number], index: number) => {
      rows.push([
        node.node,
        'recomputed',
        String(point[0]),
        String(point[1]),
        String(base[index]?.[1] ?? ''),
        String(colorAdj[index]?.[1] ?? ''),
        String(colorQuality[index]?.[1] ?? ''),
        node.color_string || '',
        node.score_plan || '',
        String(latency[index]?.[1] ?? ''),
        String(stability[index]?.[1] ?? ''),
        String(success[index]?.[1] ?? ''),
      ])
    })
    for (const snap of node.snapshots || []) {
      rows.push([
        node.node,
        'snapshot',
        String(snap.ts * 1000),
        String(snap.score ?? ''),
        String(snap.base_score ?? ''),
        String(snap.color_adj ?? ''),
        String(snap.color_quality ?? ''),
        '',
        snap.score_plan || '',
        '',
        '',
        '',
      ])
    }
  }
  const csv = rows.map((row) => row.join(',')).join('\n')
  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `score-research-${new Date().toISOString().slice(0, 19)}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

watch(
  [selectedGroups, selectedNodes, hours, useOverride, override],
  scheduleFetch,
  { deep: true },
)

onMounted(loadOptions)
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2 text-xs">
      <span class="font-medium">评分研究</span>
      <button
        class="btn btn-ghost btn-sm"
        :disabled="loading"
        @click="fetchResearch"
      >
        <IconRefresh class="h-4 w-4" />刷新
      </button>
      <button
        class="btn btn-ghost btn-sm"
        :disabled="!nodes.length"
        @click="exportCsv"
      >
        <IconDownload class="h-4 w-4" />导出 CSV
      </button>
      <span class="text-base-content/50">
        选择多个策略组和自定义叶子节点，按当前/试算配置重算评分与历史。
      </span>
    </div>

    <!-- Selectors -->
    <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-1 flex items-center gap-2 text-sm font-medium">
          策略组
          <span class="text-xs text-base-content/50"
            >已选 {{ selectedGroups.length }} 个</span
          >
        </div>
        <input
          v-model="groupSearch"
          class="input-bordered input mb-2 w-full input-xs"
          placeholder="搜索策略组"
        />
        <div class="max-h-44 space-y-1 overflow-auto pr-1 text-xs">
          <label
            v-for="group in groupOptions"
            :key="group.name"
            class="flex cursor-pointer items-center gap-1"
          >
            <input
              type="checkbox"
              class="checkbox checkbox-xs"
              :checked="selectedGroups.includes(group.name)"
              @change="toggleGroup(group.name)"
            />
            <span class="truncate" :title="group.name">
              {{ group.name }}
            </span>
            <span class="text-base-content/40">{{ group.type }}</span>
          </label>
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-1 text-sm font-medium">
          自定义叶子节点
          <span class="text-xs text-base-content/50"
            >已选 {{ selectedNodes.length }} 个</span
          >
        </div>
        <div v-if="selectedNodes.length" class="mb-2 flex flex-wrap gap-1">
          <button
            v-for="name in selectedNodes"
            :key="name"
            class="badge gap-1 badge-xs badge-primary"
            @click="toggleNode(name)"
          >
            {{ name }}
            <span>×</span>
          </button>
        </div>
        <input
          v-model="nodeSearch"
          class="input-bordered input mb-2 w-full input-xs"
          placeholder="搜索节点"
        />
        <div class="max-h-44 space-y-1 overflow-auto pr-1 text-xs">
          <label
            v-for="node in nodeOptions"
            :key="node.node"
            class="flex cursor-pointer items-center gap-1"
          >
            <input
              type="checkbox"
              class="checkbox checkbox-xs"
              :checked="selectedNodes.includes(node.node)"
              @change="toggleNode(node.node)"
            />
            <span class="truncate" :title="node.node">{{ node.node }}</span>
            <span class="text-base-content/40">
              {{ node.provider || '' }}
            </span>
          </label>
        </div>
      </div>
    </div>

    <!-- Formula -->
    <div
      v-if="formula"
      class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
    >
      <div class="mb-1 flex flex-wrap items-center gap-2">
        <span class="font-medium">当前评分方法</span>
        <span v-if="useOverride" class="badge badge-xs badge-warning">
          试算模式（未保存）
        </span>
        <span class="text-base-content/50">
          模式：{{
            formula.score_mode === 'recent'
              ? `最近 ${formula.recent_n} 次`
              : `窗口 ${formula.window_minutes} 分钟`
          }}
          · 最小样本 {{ formula.min_samples }} · 合格线
          {{ formula.qualified_score }}
        </span>
      </div>
      <div class="text-base-content/60">
        权重：延迟 {{ weightPct('latency') }}% · 稳定性
        {{ weightPct('stability') }}% · 成功率
        {{ weightPct('successRate') }}%（按总和归一）
      </div>
      <div class="text-base-content/60">
        健康门槛：{{ formula.health_gate?.enabled ? '开' : '关' }} · 最近
        {{ formula.health_gate?.last_n ?? 4 }} 次 · 允许失败
        {{ formula.health_gate?.max_fail ?? 0 }} · 成功率 ≥
        {{ formula.health_gate?.min_success_pct ?? 100 }}% · 延迟分下限
        {{ formula.health_gate?.min_latency_score ?? 0 }} · 稳定性分下限
        {{ formula.health_gate?.min_stability_score ?? 0 }}
      </div>
      <div class="mt-1 text-base-content/60">
        评分方案：{{ planLabel(formula.score_plan) }} · 颜色阈值（绿≤{{
          formula.color?.green_max_ms ?? 350
        }}ms / 黄≤{{ formula.color?.yellow_max_ms ?? 600 }}ms / 其余红） ·
        颜色窗口 {{ formula.color?.window_minutes ?? 30 }} 分钟 · 观察
        {{ formula.color?.observe_n ?? 6 }} 次 · 断档
        {{ formula.color?.gap_minutes ?? 15 }} 分钟{{
          formula.color?.gap_adaptive === false ? '（固定）' : '（自适应）'
        }}
        · 强度 {{ formula.color?.intensity ?? 1 }}
      </div>
      <div class="mt-1 text-base-content/40">
        经典 = 延迟分 × 权重 + 稳定性分 × 权重 + 成功率 × 权重；叠加 = 基础分 +
        颜色修正；独立 = 延迟分 × 延迟权重 + 颜色质量分 ×
        剩余权重。历史曲线按当前/试算配置从历史样本重算。
      </div>
    </div>

    <!-- Trial -->
    <details class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
      <summary class="cursor-pointer text-sm font-medium">
        试算模式（临时改参数，不保存）
      </summary>
      <div
        v-if="override"
        class="mt-3 grid grid-cols-1 gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4"
      >
        <label class="flex items-center gap-2">
          <input
            v-model="useOverride"
            type="checkbox"
            class="toggle toggle-xs"
          />
          启用试算
        </label>
        <label class="flex items-center gap-1">
          评分模式
          <select
            v-model="override.score_mode"
            class="select-bordered select select-xs"
          >
            <option value="window">窗口聚合</option>
            <option value="recent">最近 N 次</option>
          </select>
        </label>
        <label class="flex items-center gap-1">
          窗口（分钟）
          <input
            v-model.number="override.window_minutes"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          最近 N 次
          <input
            v-model.number="override.recent_n"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          最小样本
          <input
            v-model.number="override.min_samples"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          合格线
          <input
            v-model.number="override.qualified_score"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          延迟权重
          <input
            v-model.number="override.weights.latency"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          稳定性权重
          <input
            v-model.number="override.weights.stability"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          成功率权重
          <input
            v-model.number="override.weights.successRate"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          评分方案
          <select
            v-model="override.score_plan"
            class="select-bordered select select-xs"
          >
            <option value="classic">经典</option>
            <option value="overlay">叠加</option>
            <option value="independent">独立</option>
          </select>
        </label>
        <label class="flex items-center gap-1">
          绿阈值 ms
          <input
            v-model.number="override.color.green_max_ms"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          黄阈值 ms
          <input
            v-model.number="override.color.yellow_max_ms"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          颜色窗口 分
          <input
            v-model.number="override.color.window_minutes"
            type="number"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          观察次数
          <input
            v-model.number="override.color.observe_n"
            type="number"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          颜色强度
          <input
            v-model.number="override.color.intensity"
            type="number"
            step="0.1"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          最新黄扣分
          <input
            v-model.number="override.color.latest_yellow_penalty"
            type="number"
            step="0.5"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          最新红扣分
          <input
            v-model.number="override.color.latest_red_penalty"
            type="number"
            step="0.5"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          其他黄扣分
          <input
            v-model.number="override.color.other_yellow_penalty"
            type="number"
            step="0.5"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          其他红扣分
          <input
            v-model.number="override.color.other_red_penalty"
            type="number"
            step="0.5"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          断档分钟
          <input
            v-model.number="override.color.gap_minutes"
            type="number"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          断档扣分
          <input
            v-model.number="override.color.gap_penalty"
            type="number"
            step="0.5"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          连续红扣分
          <input
            v-model.number="override.color.red_streak_penalty"
            type="number"
            step="0.5"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          仅兜底红次数
          <input
            v-model.number="override.color.fallback_red_streak"
            type="number"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          <input
            v-model="override.color.red_debounce"
            type="checkbox"
            class="toggle toggle-xs"
          />
          红防抖
        </label>
        <label class="flex items-center gap-1">
          <input
            v-model="override.color.gap_adaptive"
            type="checkbox"
            class="toggle toggle-xs"
          />
          断档自适应
        </label>
        <label class="flex items-center gap-1">
          <input
            v-model="override.color.recency_decay"
            type="checkbox"
            class="toggle toggle-xs"
          />
          年龄衰减
        </label>
        <label class="flex items-center gap-1">
          健康门槛
          <input
            v-model="override.health_gate.enabled"
            type="checkbox"
            class="toggle toggle-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          最近 N 次
          <input
            v-model.number="override.health_gate.last_n"
            type="number"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          允许失败
          <input
            v-model.number="override.health_gate.max_fail"
            type="number"
            class="input-bordered input w-14 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          成功率下限 %
          <input
            v-model.number="override.health_gate.min_success_pct"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          延迟分下限
          <input
            v-model.number="override.health_gate.min_latency_score"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <label class="flex items-center gap-1">
          稳定性分下限
          <input
            v-model.number="override.health_gate.min_stability_score"
            type="number"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <button class="btn btn-ghost btn-xs" @click="resetOverride">
          恢复当前设置
        </button>
      </div>
    </details>

    <!-- Group info -->
    <div
      v-if="groupInfos.length"
      class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
    >
      <div class="mb-2 text-sm font-medium">已选策略组</div>
      <div v-for="info in groupInfos" :key="info.group" class="mb-1 break-all">
        <b>{{ info.group }}</b>
        ：当前 {{ info.current || '--' }}
        <template
          v-if="info.current_leaf && info.current_leaf !== info.current"
        >
          （叶子 {{ info.current_leaf }}）
        </template>
        → 推荐 {{ info.recommended || '无' }}
        <span v-if="info.score != null">（{{ info.score }} 分）</span>
        <span
          v-if="info.frozen_until"
          class="ml-2 badge badge-xs badge-warning"
        >
          冻结至 {{ fmtTime(info.frozen_until) }}
        </span>
      </div>
    </div>

    <!-- Combined chart -->
    <div
      v-if="nodes.length"
      class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
    >
      <div class="mb-2 flex flex-wrap items-center gap-2 text-sm font-medium">
        对比折线
        <select v-model="metric" class="select-bordered select select-xs">
          <option value="total">总分</option>
          <option value="latency">延迟分</option>
          <option value="stability">稳定性分</option>
          <option value="success">成功率</option>
          <option value="base_score">基础分（旧）</option>
          <option value="color_adj">颜色修正</option>
          <option value="color_quality">颜色质量</option>
        </select>
        <label class="flex items-center gap-1 text-xs font-normal">
          <input
            v-model="showSnapshots"
            type="checkbox"
            class="checkbox checkbox-xs"
          />
          显示快照历史（虚线）
        </label>
      </div>
      <ChartBox :options="combinedOptions" />
    </div>

    <!-- Node cards -->
    <div
      v-for="(node, index) in nodes"
      :key="node.node"
      class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-sm font-semibold">{{ node.node }}</span>
        <span
          v-for="role in node.roles"
          :key="role"
          class="badge badge-xs badge-info"
        >
          {{ role }}
        </span>
        <span class="badge badge-ghost badge-xs">{{
          node.provider || '--'
        }}</span>
        <span class="ml-auto text-xs text-base-content/50">
          总分
          <span class="text-base font-semibold">
            {{ node.score ?? '--' }}
          </span>
        </span>
      </div>

      <div class="mt-2 grid grid-cols-1 gap-2 text-xs sm:grid-cols-3">
        <div class="rounded-xl bg-base-100/50 p-2">
          <div class="flex justify-between">
            <span>延迟分</span><b>{{ node.latency ?? '--' }}</b>
          </div>
          <div class="text-base-content/50">
            中位 {{ node.median_ms ?? '--' }}ms · 权重
            {{ weightPct('latency') }}% · 贡献
            {{ contribution(node.latency, 'latency') }}
          </div>
        </div>
        <div class="rounded-xl bg-base-100/50 p-2">
          <div class="flex justify-between">
            <span>稳定性分</span><b>{{ node.stability ?? '--' }}</b>
          </div>
          <div class="text-base-content/50">
            CV {{ node.cv ?? '--' }} · 权重 {{ weightPct('stability') }}% · 贡献
            {{ contribution(node.stability, 'stability') }}
          </div>
        </div>
        <div class="rounded-xl bg-base-100/50 p-2">
          <div class="flex justify-between">
            <span>成功率</span><b>{{ node.success ?? '--' }}</b>
          </div>
          <div class="text-base-content/50">
            {{ node.success_pct ?? '--' }}% · 权重
            {{ weightPct('successRate') }}% · 贡献
            {{ contribution(node.success, 'successRate') }}
          </div>
        </div>
      </div>

      <div
        class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-base-content/60"
      >
        <span>样本 {{ node.samples ?? 0 }}</span>
        <span
          >最近 {{ node.recent_total ?? 0 }} 次成功
          {{ node.recent_ok ?? 0 }}</span
        >
        <span
          class="badge badge-xs"
          :class="node.recent_pass ? 'badge-success' : 'badge-error'"
        >
          {{ node.recent_pass ? '健康门槛通过' : '最近未达标' }}
        </span>
        <span class="badge badge-ghost badge-xs">
          方案 {{ planLabel(node.score_plan) }}
        </span>
        <span v-if="node.color_string" class="badge badge-ghost badge-xs">
          颜色 {{ node.color_string }}
        </span>
        <span
          v-if="node.color_adj != null"
          class="badge badge-xs"
          :class="
            node.color_adj > 0
              ? 'badge-success'
              : node.color_adj < 0
                ? 'badge-warning'
                : 'badge-ghost'
          "
        >
          修正 {{ node.color_adj > 0 ? '+' : '' }}{{ node.color_adj }}
        </span>
        <span
          v-if="node.color_quality != null"
          class="badge badge-ghost badge-xs"
        >
          颜色质量 {{ node.color_quality }}
        </span>
        <span v-if="node.only_fallback" class="badge badge-xs badge-error">
          仅兜底
        </span>
        <span v-if="node.load_penalty > 0" class="badge badge-xs badge-warning">
          负载 -{{ node.load_penalty }}（{{ node.load_connections ?? 0 }}
          连接）→ 排序分
          {{ node.effective_score }}
        </span>
        <span>最后测速 {{ fmtTime(node.last_ts) }}</span>
      </div>

      <div
        v-if="!node.eligible && node.ineligible_reasons?.length"
        class="mt-2 rounded-xl border border-error/40 bg-error/5 p-2 text-xs"
      >
        <div class="font-medium text-error">
          为什么不可用（不参与推荐和切换）
        </div>
        <div v-for="(r, ri) in node.ineligible_reasons" :key="ri" class="mt-1">
          <div class="text-base-content/80">· {{ r.text }}</div>
          <div v-if="r.setting" class="text-base-content/50">
            → 去调整：{{ r.setting }}
          </div>
        </div>
      </div>

      <div class="mt-2 rounded-xl bg-base-100/40 p-2 text-xs">
        <div class="mb-1 font-medium">为什么是这个分数</div>
        <div
          v-for="(item, li) in lossItems(node)"
          :key="li"
          class="text-base-content/70"
        >
          · {{ item.text }}
        </div>
      </div>

      <div class="mt-2">
        <div class="mb-1 text-xs text-base-content/50">
          历史评分（实线总局/子分，虚线快照总分）
        </div>
        <ChartBox :options="cardOptions(node, Number(index))" :height="180" />
      </div>

      <div class="mt-2">
        <div class="mb-1 text-xs text-base-content/50">最近 10 条测速</div>
        <div class="grid grid-cols-2 gap-1 sm:grid-cols-5">
          <div
            v-for="(sample, si) in node.recent || []"
            :key="si"
            class="flex items-center justify-between rounded-lg border border-base-content/10 px-2 py-1 text-[11px]"
            :class="sample.ok ? 'bg-base-100/50' : 'bg-error/10'"
          >
            <span class="text-base-content/60">{{ fmtTime(sample.ts) }}</span>
            <span>{{ sample.ok ? `${sample.delay} ms` : '失败' }}</span>
          </div>
        </div>
      </div>
    </div>

    <div
      v-if="!nodes.length"
      class="rounded-2xl border border-dashed border-base-content/15 p-8 text-center text-sm text-base-content/50"
    >
      选择策略组或自定义叶子节点后，这里会显示评分拆解和历史曲线。
    </div>
  </div>
</template>
