<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import ChartBox from '~/components/scheduler/ChartBox.vue'
import LatencyHeatmap from '~/components/scheduler/LatencyHeatmap.vue'

defineProps<{
  chartSelection: any[]
  loadCharts: (...args: any[]) => any
  setTab: (...args: any[]) => any
  trafficOptions: any
  scoreOptions: any
  qualifiedOptions: any
  connectionsOptions: any
  latencyCharts: any[]
  providerTrafficOptions: any
  usageOptions: any
  tickOptions: any
  distributionOptions: any
  decisionOptions: any
  quotaOptions: any
  ruleHitOptions: any
  notifyOptions: any
  heatmapGroups: any[]
}>()

const chartRangeHours = defineModel<number>('chartRangeHours', {
  required: true,
})
</script>

<template>
  <div class="flex flex-wrap items-center gap-2 text-xs">
    <span class="text-base-content/50">
      图表对象：{{ chartSelection.length }} 个（在“总览”里勾选）
    </span>
    <button class="btn btn-ghost btn-xs" @click="setTab('overview')">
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
