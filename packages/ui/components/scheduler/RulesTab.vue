<script setup lang="ts">
import {
  IconArrowDown,
  IconArrowUp,
  IconCheck,
  IconPlayerPlay,
  IconPlus,
  IconTrash,
} from '@tabler/icons-vue'
import ConditionNode from '~/components/scheduler/ConditionNode.vue'

defineProps<{
  saving: boolean
  testResults: any[]
  targetGroupNames: any[]
  providers: any[]
  metrics: any[]
  operators: any[]
  actionTargets: any[]
  addRule: (...args: any[]) => any
  testRules: (...args: any[]) => any
  saveRules: (...args: any[]) => any
  moveRule: (...args: any[]) => any
  removeRule: (...args: any[]) => any
}>()

const rules = defineModel<any[]>('rules', { required: true })
</script>

<template>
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
      <select v-model="rule.provider" class="select-bordered select select-sm">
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
          <option v-for="t in actionTargets" :key="t.value" :value="t.value">
            {{ t.label }}
          </option>
        </select>
      </template>
    </div>
  </div>
</template>
