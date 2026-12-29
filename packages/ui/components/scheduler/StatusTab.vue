<script setup lang="ts">
import ConfigDiagnostics from '~/components/scheduler/ConfigDiagnostics.vue'

defineProps<{
  status: any
  frozenGroups: any[]
  groups: any[]
  saving: boolean
  fmtTime: (...args: any[]) => any
  scoreClass: (...args: any[]) => any
  unfreezeAll: (...args: any[]) => any
  unfreezeGroup: (...args: any[]) => any
  addCurrentToPool: (...args: any[]) => any
  switchPoolBest: (...args: any[]) => any
}>()
</script>

<template>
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
        {{ status?.mihomo_ok ? `已连接 ${status.version || ''}` : '未连接' }}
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
              <span v-if="g.rule_controlled" class="badge badge-xs badge-info">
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
