<script setup lang="ts">
defineProps<{
  decisions: any[]
  enabledGroupSet: any
  filteredDecisions: any[]
  logGroupOptions: any[]
  logModeOptions: any[]
  notifyRows: any[]
  fmtTime: (...args: any[]) => any
  formatDetail: (...args: any[]) => any
  logModeLabel: (...args: any[]) => any
  logReasonText: (...args: any[]) => any
  logResultText: (...args: any[]) => any
  logSummaryText: (...args: any[]) => any
  ruleOf: (...args: any[]) => any
  toggleLogGroup: (...args: any[]) => any
  exportDecisionsCsv: (...args: any[]) => any
}>()
const logScope = defineModel<any>('logScope', { required: true })
const logModeFilter = defineModel<any>('logModeFilter', { required: true })
const logSearch = defineModel<any>('logSearch', { required: true })
const logSelectedGroups = defineModel<string[]>('logSelectedGroups', {
  required: true,
})
</script>

<template>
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
      <select v-model="logModeFilter" class="select-bordered select select-xs">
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
