<script setup lang="ts">
import { IconPlus, IconTrash } from '@tabler/icons-vue'
import { computed } from 'vue'

defineOptions({ name: 'ConditionNode' })

const props = withDefaults(
  defineProps<{
    node: ConditionNodeData
    metrics: {
      key: string
      label: string
      unit: string
      desc?: string
      example?: string
      scope?: string
      compare?: boolean
    }[]
    operators: { key: string; label: string; desc?: string }[]
    depth: number
    groups?: string[]
    providers?: string[]
    sets?: { id: string; name: string }[]
    rules?: { id: string; name: string }[]
    defaultGroup?: string
  }>(),
  {
    groups: () => [],
    providers: () => [],
    sets: () => [],
    rules: () => [],
    defaultGroup: '',
  },
)

const emit = defineEmits<{
  (e: 'update:node', value: ConditionNodeData): void
  (e: 'remove'): void
}>()

interface ConditionNodeData {
  metric?: string
  op?: string
  value?: string | number
  period?: 'today' | 'month'
  logic?: 'all' | 'any' | 'not'
  type?: string
  scope?: { type: string; name: string }
  compare_scope?: { type: string; name: string }
  rule_id?: string
  items?: ConditionNodeData[]
  conditions?: ConditionNodeData[]
}

const isRef = computed(() => props.node.type === 'ref')
const isLeaf = computed(() => !!props.node.metric)
const children = computed(() => props.node.items ?? props.node.conditions ?? [])
const canNest = computed(() => props.depth < 3)
const logic = computed(() => props.node.logic ?? 'all')
const scopeType = computed(() => props.node.scope?.type || 'group')
const scopeName = computed(
  () => props.node.scope?.name ?? props.defaultGroup ?? '',
)

const scopeOptions = computed(() => optionsFor(scopeType.value))

function optionsFor(type: string) {
  if (type === 'group') return props.groups
  if (type === 'provider') return props.providers
  if (type === 'set') return props.sets.map((s) => s.id)
  if (type === 'node') return []
  return []
}

const selectedMetric = computed(() =>
  props.metrics.find((item) => item.key === props.node.metric),
)
const selectedOperator = computed(() =>
  props.operators.find((item) => item.key === (props.node.op || 'lt')),
)
const needsCompare = computed(() => !!selectedMetric.value?.compare)
const compareType = computed(() => props.node.compare_scope?.type || 'group')
const compareName = computed(
  () =>
    props.node.compare_scope?.name || optionsFor(compareType.value)[0] || '',
)
const compareOptions = computed(() => optionsFor(compareType.value))

function onCompareType(event: Event) {
  const type = (event.target as HTMLSelectElement).value
  update({ compare_scope: { type, name: optionsFor(type)[0] || '' } })
}

function onCompareName(event: Event) {
  update({
    compare_scope: {
      type: compareType.value,
      name: (event.target as HTMLSelectElement).value,
    },
  })
}

const showPeriod = computed(() => {
  const metric = props.node.metric || ''
  return (
    metric.startsWith('traffic_') ||
    metric === 'provider_remaining_pct' ||
    metric === 'provider_expire_days'
  )
})

function scopeLabel(name: string) {
  if (scopeType.value === 'set') {
    const item = props.sets.find((s) => s.id === name)
    return item ? `${item.name}（${item.id}）` : name
  }
  return name
}

function update(patch: Partial<ConditionNodeData>) {
  emit('update:node', { ...props.node, ...patch })
}

function onMetric(event: Event) {
  const metric = (event.target as HTMLSelectElement).value
  const patch: Partial<ConditionNodeData> = { metric, type: 'metric' }
  const def = props.metrics.find((item) => item.key === metric)
  if (def?.compare && !props.node.compare_scope) {
    const useProvider = metric.startsWith('cf_')
    patch.compare_scope = {
      type: useProvider ? 'provider' : 'group',
      name: useProvider ? props.providers[0] || '' : props.groups[0] || '',
    }
  }
  update(patch)
}

function onOperator(event: Event) {
  update({ op: (event.target as HTMLSelectElement).value })
}

function onPeriod(event: Event) {
  update({
    period: (event.target as HTMLSelectElement).value as 'today' | 'month',
  })
}

function onValue(event: Event) {
  update({ value: (event.target as HTMLInputElement).value })
}

function onLogic(event: Event) {
  update({
    logic: (event.target as HTMLSelectElement).value as 'all' | 'any' | 'not',
    type:
      (event.target as HTMLSelectElement).value === 'any'
        ? 'or'
        : (event.target as HTMLSelectElement).value === 'not'
          ? 'not'
          : 'and',
  })
}

function onScopeType(event: Event) {
  const type = (event.target as HTMLSelectElement).value
  let name = ''
  if (type === 'group') name = props.groups[0] || ''
  if (type === 'provider') name = props.providers[0] || ''
  if (type === 'set') name = props.sets[0]?.id || ''
  update({ scope: { type, name } })
}

function onScopeName(event: Event) {
  update({
    scope: {
      type: scopeType.value,
      name: (event.target as HTMLSelectElement).value,
    },
  })
}

function onRef(event: Event) {
  update({ rule_id: (event.target as HTMLSelectElement).value })
}

function updateChild(index: number, value: ConditionNodeData) {
  const next = [...children.value]
  next[index] = value
  update({ items: next, conditions: undefined })
}

function addCondition() {
  update({
    items: [
      ...children.value,
      {
        type: 'metric',
        metric: 'group_qualified_count',
        op: 'lt',
        value: 2,
        scope: {
          type: 'group',
          name: props.defaultGroup || props.groups[0] || '',
        },
      },
    ],
    conditions: undefined,
  })
}

function addGroup() {
  if (!canNest.value) return
  update({
    items: [
      ...children.value,
      {
        type: 'and',
        logic: 'all',
        items: [
          {
            type: 'metric',
            metric: 'group_qualified_count',
            op: 'lt',
            value: 2,
            scope: {
              type: 'group',
              name: props.defaultGroup || props.groups[0] || '',
            },
          },
        ],
      },
    ],
    conditions: undefined,
  })
}

function addRef() {
  update({
    items: [
      ...children.value,
      { type: 'ref', rule_id: props.rules[0]?.id || '' },
    ],
    conditions: undefined,
  })
}

function removeChild(index: number) {
  const next = [...children.value]
  next.splice(index, 1)
  update({ items: next, conditions: undefined })
}

function placeholder() {
  return props.node.metric === 'time_window' ? '00:00-07:00' : '数值'
}
</script>

<template>
  <template v-if="isRef">
    <div class="flex flex-wrap items-center gap-1 text-xs">
      <span class="text-base-content/50">引用子规则</span>
      <select
        class="select-bordered select select-sm"
        :value="node.rule_id"
        @change="onRef"
      >
        <option v-for="item in rules" :key="item.id" :value="item.id">
          {{ item.name || item.id }}
        </option>
      </select>
      <button class="btn btn-ghost btn-xs" @click="emit('remove')">
        <IconTrash class="h-4 w-4" />
      </button>
    </div>
  </template>
  <template v-else-if="isLeaf">
    <div>
      <div class="flex flex-wrap items-center gap-1">
        <select
          class="select-bordered select select-sm"
          :value="node.metric"
          @change="onMetric"
        >
          <option v-for="m in metrics" :key="m.key" :value="m.key">
            {{ m.label }}
          </option>
        </select>
        <select
          class="select-bordered select select-sm"
          :value="scopeType"
          @change="onScopeType"
        >
          <option value="group">策略组</option>
          <option value="provider">机场</option>
          <option value="set">集合</option>
          <option value="kernel">全局</option>
        </select>
        <select
          v-if="scopeType !== 'kernel'"
          class="select-bordered select max-w-48 select-sm"
          :value="scopeName"
          @change="onScopeName"
        >
          <option v-for="name in scopeOptions" :key="name" :value="name">
            {{ scopeLabel(name) }}
          </option>
        </select>
        <select
          v-if="showPeriod"
          class="select-bordered select select-sm"
          :value="node.period || 'today'"
          @change="onPeriod"
        >
          <option value="today">今日</option>
          <option value="month">本月</option>
        </select>
        <template v-if="needsCompare">
          <span class="text-base-content/40">对比</span>
          <select
            class="select-bordered select select-sm"
            :value="compareType"
            @change="onCompareType"
          >
            <option value="group">策略组</option>
            <option value="provider">机场</option>
            <option value="set">集合</option>
            <option value="kernel">全局</option>
          </select>
          <select
            v-if="compareType !== 'kernel'"
            class="select-bordered select max-w-48 select-sm"
            :value="compareName"
            @change="onCompareName"
          >
            <option v-for="name in compareOptions" :key="name" :value="name">
              {{ name }}
            </option>
          </select>
        </template>
        <select
          class="select-bordered select select-sm"
          :value="node.op"
          @change="onOperator"
        >
          <option v-for="o in operators" :key="o.key" :value="o.key">
            {{ o.label }}
          </option>
        </select>
        <input
          class="input-bordered input w-24 input-sm"
          :placeholder="placeholder()"
          :value="node.value"
          @input="onValue"
        />
        <button
          v-if="depth > 1"
          class="btn btn-ghost btn-xs"
          title="删除条件"
          @click="emit('remove')"
        >
          <IconTrash class="h-4 w-4" />
        </button>
      </div>
      <div
        v-if="selectedMetric?.desc"
        class="mt-1 text-[11px] text-base-content/50"
      >
        {{ selectedMetric.desc }}
        <span v-if="selectedMetric.example">
          示例：{{ selectedMetric.example }}。</span
        >
        <span v-if="selectedOperator?.desc">
          比较符：{{ selectedOperator.desc }}。</span
        >
        <span v-if="selectedMetric.scope">
          适用：{{ selectedMetric.scope }}。</span
        >
      </div>
    </div>
  </template>
  <div v-else class="rounded-xl border border-base-content/10 p-2">
    <div class="mb-2 flex flex-wrap items-center gap-2">
      <select
        class="select-bordered select select-sm"
        :value="logic"
        @change="onLogic"
      >
        <option value="all">全部满足（并且）</option>
        <option value="any">任一满足（或者）</option>
        <option value="not">取反（非）</option>
      </select>
      <button class="btn btn-ghost btn-xs" @click="addCondition">
        <IconPlus class="h-4 w-4" />条件
      </button>
      <button v-if="canNest" class="btn btn-ghost btn-xs" @click="addGroup">
        <IconPlus class="h-4 w-4" />分组
      </button>
      <button v-if="rules.length" class="btn btn-ghost btn-xs" @click="addRef">
        <IconPlus class="h-4 w-4" />子规则
      </button>
      <button
        v-if="depth > 1"
        class="btn btn-ghost btn-xs"
        title="删除分组"
        @click="emit('remove')"
      >
        <IconTrash class="h-4 w-4" />
      </button>
    </div>
    <div class="flex flex-col gap-2 pl-2">
      <ConditionNode
        v-for="(child, index) in children"
        :key="index"
        :node="child"
        :metrics="metrics"
        :operators="operators"
        :groups="groups"
        :providers="providers"
        :sets="sets"
        :rules="rules"
        :default-group="defaultGroup"
        :depth="depth + 1"
        @update:node="(value: ConditionNodeData) => updateChild(index, value)"
        @remove="removeChild(index)"
      />
    </div>
  </div>
</template>
