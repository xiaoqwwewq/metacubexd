<script setup lang="ts">
import type Highcharts from 'highcharts'
import { IconRefresh } from '@tabler/icons-vue'
import { computed, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import ChartBox from '~/components/scheduler/ChartBox.vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'RecommendPanel' })

const { api } = useSchedulerApi()
const rows = ref<any[]>([])
const settings = ref<any>(null)
const loading = ref(false)
const onlyEnabled = ref(false)
const onlySelector = ref(false)
let prefsReady = false
let prefsTimer: ReturnType<typeof setTimeout> | null = null

function saveRecommendPrefs() {
  if (!prefsReady) return
  if (prefsTimer) clearTimeout(prefsTimer)
  prefsTimer = setTimeout(async () => {
    try {
      const res = await api('/api/settings', {
        method: 'POST',
        body: JSON.stringify({
          ui_prefs: {
            recommend: {
              only_enabled: !!onlyEnabled.value,
              only_selector: !!onlySelector.value,
            },
          },
        }),
      })
      if (settings.value && res?.ui_prefs)
        settings.value.ui_prefs = res.ui_prefs
    } catch {
      // keep local state if saving preference fails
    }
  }, 300)
}

async function load() {
  loading.value = true
  try {
    const [rec, cfg] = await Promise.all([
      api('/api/recommendations'),
      api('/api/settings'),
    ])
    rows.value = rec || []
    settings.value = cfg
    const prefs = cfg?.ui_prefs?.recommend || {}
    onlyEnabled.value = !!prefs.only_enabled
    onlySelector.value = !!prefs.only_selector
    prefsReady = true
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

async function addCurrentToPool(row: any) {
  if (!row.current) return
  if (
    !confirm(
      `把当前子组「${row.current}」加入「${row.group}」的候选池？加入后它可能再次被自动选中。`,
    )
  ) {
    return
  }
  try {
    await api('/api/pool', {
      method: 'POST',
      body: JSON.stringify({
        group: row.group,
        op: 'add',
        member: row.current,
      }),
    })
    toast.success(`已加入候选池：${row.current}`)
    await load()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

async function switchPoolBest(name: string) {
  if (!confirm(`把「${name}」切到候选池内最佳节点？`)) return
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
    await load()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

const visibleRows = computed(() =>
  rows.value
    .filter((row) => (onlyEnabled.value ? row.enabled : true))
    .filter((row) => (onlySelector.value ? row.manageable : true)),
)

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour12: false })
}

function fmtDateTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

function fmtAge(sec?: number | null) {
  if (sec == null) return '--'
  if (sec >= 3600) return `${Math.floor(sec / 3600)} 小时前`
  if (sec >= 60) return `${Math.floor(sec / 60)} 分钟前`
  return `${Math.max(0, Math.floor(sec))} 秒前`
}

function scoreClass(score?: number | null, threshold = 65) {
  if (score == null) return 'text-base-content/40'
  if (score >= 80) return 'text-success'
  if (score >= threshold) return 'text-warning'
  return 'text-error'
}

function barClass(value?: number | null) {
  if (value == null) return 'bg-base-content/20'
  if (value >= 80) return 'bg-success'
  if (value >= 65) return 'bg-warning'
  return 'bg-error'
}

function weightPct(row: any, key: 'latency' | 'stability' | 'successRate') {
  const w = row.weights || {}
  const total =
    Number(w.latency || 0) +
    Number(w.stability || 0) +
    Number(w.successRate || 0)
  if (!total) return 0
  return Math.round((Number(w[key] || 0) / total) * 1000) / 10
}

function weighted(score?: number | null, pct?: number) {
  if (score == null || !pct) return '--'
  return (Math.round((Number(score) * Number(pct)) / 10) / 10).toFixed(1)
}

function scoreChartOptions(row: any): Highcharts.Options {
  const series = row.best_leaf?.score_series || {}
  const make = (
    name: string,
    data: [number, number][] | undefined,
    color: string,
  ) =>
    ({
      type: 'spline',
      name,
      color,
      data: data || [],
    }) as Highcharts.SeriesOptionsType
  return {
    chart: { type: 'spline', backgroundColor: 'transparent', height: 180 },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '分' }, min: 0, max: 100 },
    tooltip: { shared: true },
    legend: { enabled: true },
    series: [
      make('延迟分', series.latency, '#36c5f0'),
      make('稳定性分', series.stability, '#6fcf97'),
      make('成功率', series.success, '#f2c94c'),
    ],
  }
}

const minSamples = computed(() => {
  const scoring = settings.value?.scoring || {}
  const base = Number(scoring.min_samples ?? 5)
  if (scoring.score_mode === 'recent') {
    return Math.min(base, Number(scoring.recent_n ?? 4))
  }
  return base
})
const windowMinutes = computed(() =>
  Number(settings.value?.scoring?.window_minutes ?? 45),
)
const recentN = computed(() => Number(settings.value?.scoring?.recent_n ?? 4))
const scoreModeLabel = computed(() =>
  settings.value?.scoring?.score_mode === 'recent'
    ? `最近 ${recentN.value} 次`
    : `窗口 ${windowMinutes.value} 分钟`,
)
const scorePlanLabel = computed(
  () =>
    (
      ({ classic: '经典', overlay: '叠加', independent: '独立' }) as Record<
        string,
        string
      >
    )[settings.value?.scoring?.score_plan || 'overlay'] ||
    settings.value?.scoring?.score_plan ||
    '--',
)

watch([onlyEnabled, onlySelector], saveRecommendPrefs)

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2 text-xs">
      <button class="btn btn-ghost btn-sm" :disabled="loading" @click="load">
        <IconRefresh class="h-4 w-4" />刷新
      </button>
      <label class="flex cursor-pointer items-center gap-1">
        <input
          v-model="onlyEnabled"
          type="checkbox"
          class="checkbox checkbox-xs"
        />
        只看已启用组
      </label>
      <label class="flex cursor-pointer items-center gap-1">
        <input
          v-model="onlySelector"
          type="checkbox"
          class="checkbox checkbox-xs"
        />
        只看可自动切换（Selector）
      </label>
      <span class="text-base-content/50">
        每个策略组的最佳节点；评分方案 {{ scorePlanLabel }}、评分模式
        {{ scoreModeLabel }}、最少 {{ minSamples }} 个样本；合格线
        {{ settings?.scoring?.qualified_score ?? 65 }} 分。
      </span>
    </div>
    <div
      class="rounded-xl border border-base-content/10 bg-base-200 p-3 text-xs text-base-content/60"
    >
      阅读说明：组分数是最终排序分（基础分 +/- 颜色修正 - 连接负载扣分）；颜色串
      G=绿、Y=黄、R=红（按时间先后）；
      “仅兜底”表示连续红达到阈值，有其它可用节点时不优先；负载徽章表示当前连接数超过阈值被临时扣分。
    </div>

    <div
      v-if="!visibleRows.length"
      class="rounded-2xl border border-dashed border-base-content/15 p-8 text-center text-sm text-base-content/50"
    >
      暂无策略组数据。
    </div>

    <div
      v-for="row in visibleRows"
      :key="row.group"
      class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
    >
      <!-- header -->
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-sm font-semibold">{{ row.group }}</span>
        <span
          class="badge badge-xs"
          :class="row.type === 'Selector' ? 'badge-primary' : 'badge-ghost'"
        >
          {{ row.type || '--' }}
        </span>
        <span
          v-if="!row.enabled"
          class="badge badge-ghost badge-xs"
          title="未在“设置 → 按组管理”勾选，不会自动切换或主动补测"
        >
          未启用
        </span>
        <span
          v-if="!row.manageable"
          class="badge badge-ghost badge-xs"
          title="只有 Selector 组会被自动切换"
        >
          非 Selector（不会自动切）
        </span>
        <span
          v-if="row.recommended && row.recommended === row.current"
          class="badge badge-xs badge-success"
        >
          已是当前
        </span>
        <span
          v-if="row.frozen_until && row.frozen_until * 1000 > Date.now()"
          class="badge badge-xs badge-warning"
        >
          冻结至 {{ fmtTime(row.frozen_until) }}
        </span>
        <span v-if="row.pool_active" class="badge badge-ghost badge-xs">
          候选 {{ row.pool_members?.length ?? 0 }} 个
        </span>
        <span v-if="row.rule_controlled" class="badge badge-xs badge-info">
          由规则选择
        </span>
        <span
          v-if="row.pool_active && row.current_in_pool === false"
          class="badge badge-xs badge-warning"
        >
          当前不在候选池
        </span>
        <span v-if="row.pool_unavailable" class="badge badge-xs badge-error">
          候选池内无可用节点
        </span>
        <span class="ml-auto text-xs text-base-content/50">
          推荐分
          <span
            class="text-base font-semibold"
            :class="scoreClass(row.score, row.qualified_score)"
          >
            {{ row.score ?? '--' }}
          </span>
          · 合格 {{ row.qualified_count ?? 0 }} 个 · 健康
          {{ row.healthy_count ?? '--' }}/{{ row.node_count ?? '--' }}
        </span>
      </div>

      <!-- current / recommended -->
      <div class="mt-2 flex flex-wrap items-center gap-2 text-xs">
        <span class="text-base-content/50">当前</span>
        <span class="rounded-lg bg-base-100/60 px-2 py-1 font-medium">
          {{ row.current || '--' }}
          <span
            v-if="row.current_info?.score != null"
            class="ml-1"
            :class="scoreClass(row.current_info.score, row.qualified_score)"
          >
            {{ row.current_info.score }} 分
          </span>
        </span>
        <span class="text-base-content/40">→</span>
        <span class="text-base-content/50">推荐</span>
        <span
          class="rounded-lg bg-primary/10 px-2 py-1 font-medium text-primary"
        >
          {{ row.recommended || '暂无' }}
        </span>
      </div>

      <div
        v-if="row.pool_active && row.current_in_pool === false"
        class="mt-2 flex flex-wrap items-center gap-2 rounded-xl border border-warning/40 bg-warning/10 p-2 text-xs"
      >
        <span class="text-warning">
          <template v-if="row.rule_controlled">
            当前节点不在候选池。该组父组由规则选择，自动评分不会切父组；请检查规则或手动切换。
          </template>
          <template v-else>
            当前节点不在候选池：有可用候选时会自动切到池内最佳；池内无可用则保持当前。
          </template>
        </span>
        <button
          v-if="row.current"
          class="btn btn-ghost btn-xs"
          @click="addCurrentToPool(row)"
        >
          加入候选池
        </button>
        <button class="btn btn-ghost btn-xs" @click="switchPoolBest(row.group)">
          切到池内最佳
        </button>
      </div>
      <div v-if="row.pool_unavailable" class="mt-2 text-xs text-error">
        候选池内没有可用节点，保持当前，不会切到池外或 DIRECT。
      </div>

      <div
        v-if="
          row.recommended &&
          row.score != null &&
          row.score < (row.qualified_score ?? 65)
        "
        class="mt-2 text-xs text-error"
      >
        推荐分低于合格线 {{ row.qualified_score }}，不会自动切换。
      </div>

      <!-- path -->
      <div class="mt-2 flex flex-wrap items-center gap-1 text-xs">
        <span class="text-base-content/50">路径</span>
        <template v-if="row.path?.length">
          <template v-for="(name, index) in row.path" :key="index">
            <span v-if="Number(index) > 0" class="text-base-content/40">→</span>
            <span class="rounded bg-base-100/60 px-1.5 py-0.5">{{ name }}</span>
          </template>
        </template>
        <span v-else class="text-base-content/40">--</span>
      </div>

      <template v-if="row.best_leaf">
        <!-- score breakdown -->
        <div class="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
          <div class="rounded-xl bg-base-100/50 p-2">
            <div class="flex items-center justify-between text-xs">
              <span>延迟分（权重 {{ weightPct(row, 'latency') }}%）</span>
              <span class="font-semibold">{{
                row.best_leaf.latency ?? '--'
              }}</span>
            </div>
            <div class="mt-1 h-1.5 w-full overflow-hidden rounded bg-base-300">
              <div
                class="h-1.5 rounded"
                :class="barClass(row.best_leaf.latency)"
                :style="{ width: `${row.best_leaf.latency ?? 0}%` }"
              ></div>
            </div>
            <div class="mt-1 text-[11px] text-base-content/50">
              中位延迟 {{ row.best_leaf.median_ms ?? '--' }} ms（50ms=100
              分，5000ms=0 分）
            </div>
            <div class="mt-0.5 text-[11px] text-base-content/70">
              子分 {{ row.best_leaf.latency ?? '--' }} × 权重
              {{ weightPct(row, 'latency') }}% = 归一贡献
              {{ weighted(row.best_leaf.latency, weightPct(row, 'latency')) }}
              分
            </div>
          </div>
          <div class="rounded-xl bg-base-100/50 p-2">
            <div class="flex items-center justify-between text-xs">
              <span>稳定性分（权重 {{ weightPct(row, 'stability') }}%）</span>
              <span class="font-semibold">{{
                row.best_leaf.stability ?? '--'
              }}</span>
            </div>
            <div class="mt-1 h-1.5 w-full overflow-hidden rounded bg-base-300">
              <div
                class="h-1.5 rounded"
                :class="barClass(row.best_leaf.stability)"
                :style="{ width: `${row.best_leaf.stability ?? 0}%` }"
              ></div>
            </div>
            <div class="mt-1 text-[11px] text-base-content/50">
              变异系数 CV {{ row.best_leaf.cv ?? '--' }}（≤0.1=100 分，≥0.5=0
              分）
            </div>
            <div class="mt-0.5 text-[11px] text-base-content/70">
              子分 {{ row.best_leaf.stability ?? '--' }} × 权重
              {{ weightPct(row, 'stability') }}% = 归一贡献
              {{
                weighted(row.best_leaf.stability, weightPct(row, 'stability'))
              }}
              分
            </div>
          </div>
          <div class="rounded-xl bg-base-100/50 p-2">
            <div class="flex items-center justify-between text-xs">
              <span>成功率（权重 {{ weightPct(row, 'successRate') }}%）</span>
              <span class="font-semibold">{{
                row.best_leaf.success ?? '--'
              }}</span>
            </div>
            <div class="mt-1 h-1.5 w-full overflow-hidden rounded bg-base-300">
              <div
                class="h-1.5 rounded"
                :class="barClass(row.best_leaf.success)"
                :style="{ width: `${row.best_leaf.success ?? 0}%` }"
              ></div>
            </div>
            <div class="mt-1 text-[11px] text-base-content/50">
              成功 {{ row.best_leaf.ok ?? 0 }} /
              {{ row.best_leaf.samples ?? 0 }}（{{
                row.best_leaf.success_pct ?? '--'
              }}%）
            </div>
            <div class="mt-0.5 text-[11px] text-base-content/70">
              子分 {{ row.best_leaf.success ?? '--' }} × 权重
              {{ weightPct(row, 'successRate') }}% = 归一贡献
              {{
                weighted(row.best_leaf.success, weightPct(row, 'successRate'))
              }}
              分
            </div>
          </div>
        </div>

        <!-- meta -->
        <div
          class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-base-content/70"
        >
          <span
            >最佳节点：<b>{{ row.best_leaf.node }}</b></span
          >
          <span>机场：{{ row.best_leaf.provider || '--' }}</span>
          <span>样本：{{ row.best_leaf.samples ?? 0 }} 个</span>
          <span>
            最近 {{ row.best_leaf.recent_total ?? '--' }} 次：{{
              row.best_leaf.recent_ok ?? '--'
            }}
            成功（{{ row.best_leaf.recent_success_pct ?? '--' }}%）
          </span>
          <span
            class="badge badge-xs"
            :class="row.best_leaf.recent_pass ? 'badge-success' : 'badge-error'"
          >
            {{ row.best_leaf.recent_pass ? '健康门槛通过' : '最近未达标' }}
          </span>
          <span
            v-if="row.best_leaf.color_string"
            class="badge badge-ghost badge-xs"
          >
            颜色 {{ row.best_leaf.color_string }}
          </span>
          <span
            v-if="row.best_leaf.color_adj != null"
            class="badge badge-xs"
            :class="
              row.best_leaf.color_adj > 0
                ? 'badge-success'
                : row.best_leaf.color_adj < 0
                  ? 'badge-warning'
                  : 'badge-ghost'
            "
          >
            修正 {{ row.best_leaf.color_adj > 0 ? '+' : ''
            }}{{ row.best_leaf.color_adj }}
          </span>
          <span
            v-if="row.best_leaf.only_fallback"
            class="badge badge-xs badge-error"
          >
            仅兜底
          </span>
          <span
            v-if="row.best_leaf.load_penalty > 0"
            class="badge badge-xs badge-warning"
            :title="`基础分 ${row.best_leaf.score}，当前连接 ${row.best_leaf.load_connections} 条，负载扣分 ${row.best_leaf.load_penalty}，最终 ${row.best_leaf.effective_score}`"
          >
            负载 -{{ row.best_leaf.load_penalty }}（{{
              row.best_leaf.load_connections
            }}
            条连接）
          </span>
          <span
            >最后测速：{{ fmtDateTime(row.best_leaf.last_ts) }}（{{
              fmtAge(row.best_leaf.age_sec)
            }}）</span
          >
          <span>连接数：{{ row.best_leaf.connections ?? 0 }}</span>
          <span
            class="badge badge-xs"
            :class="
              row.best_leaf.stale
                ? 'badge-warning'
                : row.best_leaf.qualified
                  ? 'badge-success'
                  : 'badge-ghost'
            "
          >
            {{
              row.best_leaf.stale
                ? '数据过期'
                : row.best_leaf.qualified
                  ? '合格'
                  : '未达合格线'
            }}
          </span>
        </div>

        <!-- score series -->
        <div class="mt-3">
          <div class="mb-1 text-xs text-base-content/50">
            分数走势（最近 6 小时，10 分钟一桶）：延迟分 / 稳定性分 / 成功率
          </div>
          <ChartBox
            v-if="row.best_leaf.score_series"
            :options="scoreChartOptions(row)"
            :height="180"
          />
        </div>

        <!-- recent 10 samples -->
        <div class="mt-3">
          <div class="mb-1 text-xs text-base-content/50">
            最近 10 条测速记录（时间 · 延迟 · 结果）
          </div>
          <div
            v-if="row.best_leaf.recent?.length"
            class="grid grid-cols-2 gap-1 sm:grid-cols-5"
          >
            <div
              v-for="(sample, index) in row.best_leaf.recent"
              :key="index"
              class="flex items-center justify-between rounded-lg border border-base-content/10 px-2 py-1 text-[11px]"
              :class="sample.ok ? 'bg-base-100/50' : 'bg-error/10'"
            >
              <span class="text-base-content/60">{{ fmtTime(sample.ts) }}</span>
              <span class="font-medium">
                {{ sample.ok ? `${sample.delay} ms` : '失败' }}
              </span>
            </div>
          </div>
          <div v-else class="text-xs text-base-content/40">暂无测速样本</div>
        </div>
      </template>

      <div
        v-else
        class="mt-3 rounded-xl border border-dashed border-base-content/15 p-3 text-xs text-base-content/50"
      >
        暂无足够评分数据（模式 {{ scoreModeLabel }}、最少
        {{ minSamples }} 个样本），该组不会被推荐。
        <template v-if="row.node_count">
          当前健康节点 {{ row.healthy_count ?? 0 }}/{{ row.node_count }}； 最近
          {{ row.gate_last_n || 4 }} 次测速需全部达到成功与延迟要求才会推荐。
        </template>
      </div>
    </div>
  </div>
</template>
