<script setup lang="ts">
import {
  IconChevronDown,
  IconChevronRight,
  IconRefresh,
} from '@tabler/icons-vue'
import { computed, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'OverviewPanel' })

interface Row {
  key: string
  name: string
  kind: 'group' | 'set'
  type?: string
  current?: string
  score?: number | null
  avg?: number | null
  min?: number | null
  qualified?: number
  total?: number
  connections?: number
  traffic?: number
  frozenUntil?: number | null
  lastSwitch?: number | null
  members: string[]
}

interface NodeInfo {
  node: string
  provider?: string
  score?: number | null
  latency?: number | null
  success?: number | null
  samples?: number
  qualified?: boolean
  stale?: boolean
}

const { api } = useSchedulerApi()
const groups = ref<any[]>([])
const sets = ref<any[]>([])
const nodes = ref<NodeInfo[]>([])
const selected = ref<string[]>([])
const expanded = ref<string[]>([])
const search = ref('')
const loading = ref(false)

const STORAGE_KEY = 'scheduler-overview-selected'

const nodeMap = computed(() => {
  const map: Record<string, NodeInfo> = {}
  for (const node of nodes.value) map[node.node] = node
  return map
})

const rows = computed<Row[]>(() => {
  const out: Row[] = []
  for (const g of groups.value) {
    out.push({
      key: `group:${g.name}`,
      name: g.name,
      kind: 'group',
      type: g.type,
      current: g.now,
      score: g.score,
      avg: g.avg_score,
      min: g.min_score,
      qualified: g.qualified_count,
      total: g.node_count,
      connections: g.connections,
      traffic: g.traffic_today_gb,
      frozenUntil: g.frozen_until,
      lastSwitch: g.last_switch_at,
      members: g.members || [],
    })
  }
  for (const s of sets.value) {
    const members = s.members || []
    let best: NodeInfo | null = null
    for (const name of members) {
      const info = nodeMap.value[name]
      if (
        info &&
        info.score != null &&
        (!best || (info.score || 0) > (best.score || 0))
      ) {
        best = info
      }
    }
    out.push({
      key: `set:${s.id}`,
      name: s.name || s.id,
      kind: 'set',
      type: '集合',
      current: best?.node,
      score: s.avg_score,
      avg: s.avg_score,
      min: s.min_score,
      qualified: s.qualified,
      total: s.count,
      connections: s.connections,
      traffic: s.traffic_today_gb,
      members,
    })
  }
  return out
})

const filtered = computed(() => {
  const keyword = search.value.trim().toLowerCase()
  if (!keyword) return rows.value
  return rows.value.filter((row) => row.name.toLowerCase().includes(keyword))
})

const selectedSet = computed(() => new Set(selected.value))

function isSelected(row: Row) {
  return selectedSet.value.has(row.key)
}

function toggle(row: Row) {
  const next = new Set(selected.value)
  if (next.has(row.key)) next.delete(row.key)
  else next.add(row.key)
  selected.value = [...next]
}

function toggleExpand(row: Row) {
  const next = new Set(expanded.value)
  if (next.has(row.key)) next.delete(row.key)
  else next.add(row.key)
  expanded.value = [...next]
}

function selectVisible() {
  selected.value = filtered.value.map((row) => row.key)
}

function clearSelection() {
  selected.value = []
}

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

function scoreClass(score?: number | null) {
  if (score == null) return 'text-base-content/40'
  if (score >= 80) return 'text-success'
  if (score >= 65) return 'text-warning'
  return 'text-error'
}

function memberInfo(row: Row): NodeInfo[] {
  return row.members
    .map((name) => nodeMap.value[name])
    .filter((item): item is NodeInfo => !!item)
    .sort((a, b) => (b.score || 0) - (a.score || 0))
}

async function load() {
  loading.value = true
  try {
    const [overview, nodeData] = await Promise.all([
      api('/api/overview'),
      api('/api/nodes'),
    ])
    groups.value = overview.groups || []
    sets.value = overview.sets || []
    nodes.value = nodeData || []
    const stored = localStorage.getItem(STORAGE_KEY)
    if (stored) {
      const parsed = JSON.parse(stored)
      if (Array.isArray(parsed)) selected.value = parsed
    }
    if (!selected.value.length) {
      selected.value = groups.value
        .filter((g) => g.name !== 'GLOBAL')
        .slice(0, 6)
        .map((g) => `group:${g.name}`)
    }
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

watch(
  selected,
  (value) => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(value))
  },
  { deep: true },
)

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2 text-xs">
      <input
        v-model="search"
        class="input-bordered input w-52 input-sm"
        placeholder="搜索组 / 集合"
      />
      <button class="btn btn-ghost btn-sm" @click="selectVisible">
        全选当前
      </button>
      <button class="btn btn-ghost btn-sm" @click="clearSelection">清空</button>
      <button class="btn btn-ghost btn-sm" :disabled="loading" @click="load">
        <IconRefresh class="h-4 w-4" />刷新
      </button>
      <span class="text-base-content/50">
        勾选的组/集合会作为图表对比对象（{{ selected.length }} 个已选）
      </span>
    </div>

    <div
      class="overflow-auto rounded-2xl border border-base-content/10 bg-base-200 p-3"
    >
      <table class="table min-w-[1200px] table-xs">
        <thead>
          <tr>
            <th class="w-8"></th>
            <th>组 / 集合</th>
            <th>当前节点</th>
            <th>当前分</th>
            <th>平均 / 最低</th>
            <th>合格 / 总数</th>
            <th>连接数</th>
            <th>今日流量</th>
            <th>冻结至</th>
            <th>最近切换</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in filtered" :key="row.key">
            <tr class="hover">
              <td>
                <input
                  type="checkbox"
                  class="checkbox checkbox-xs"
                  :checked="isSelected(row)"
                  @change="toggle(row)"
                />
              </td>
              <td>
                <button
                  class="flex items-center gap-1 text-left font-medium"
                  @click="toggleExpand(row)"
                >
                  <IconChevronDown
                    v-if="expanded.includes(row.key)"
                    class="h-4 w-4"
                  />
                  <IconChevronRight v-else class="h-4 w-4" />
                  {{ row.name }}
                  <span class="badge badge-ghost badge-xs">{{ row.type }}</span>
                </button>
              </td>
              <td class="max-w-[15rem] truncate" :title="row.current">
                {{ row.current || '--' }}
              </td>
              <td :class="scoreClass(row.score)">{{ row.score ?? '--' }}</td>
              <td>{{ row.avg ?? '--' }} / {{ row.min ?? '--' }}</td>
              <td>
                <span class="font-medium">{{ row.qualified ?? 0 }}</span>
                <span class="text-base-content/40">
                  / {{ row.total ?? 0 }}</span
                >
              </td>
              <td>{{ row.connections ?? 0 }}</td>
              <td>{{ row.traffic ?? 0 }} GB</td>
              <td class="text-xs">
                <span
                  v-if="row.frozenUntil && row.frozenUntil * 1000 > Date.now()"
                  class="badge badge-xs badge-warning"
                >
                  {{ fmtTime(row.frozenUntil) }}
                </span>
                <span v-else class="text-base-content/30">--</span>
              </td>
              <td class="text-xs text-base-content/50">
                {{ fmtTime(row.lastSwitch) }}
              </td>
            </tr>
            <tr v-if="expanded.includes(row.key)">
              <td></td>
              <td colspan="9" class="bg-base-100/40">
                <div class="overflow-auto">
                  <table class="table table-xs">
                    <thead>
                      <tr>
                        <th>节点</th>
                        <th>机场</th>
                        <th>分数</th>
                        <th>延迟</th>
                        <th>成功率</th>
                        <th>样本</th>
                        <th>状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr
                        v-for="node in memberInfo(row).slice(0, 60)"
                        :key="node.node"
                      >
                        <td class="max-w-[18rem] truncate">{{ node.node }}</td>
                        <td class="text-base-content/50">
                          {{ node.provider || '--' }}
                        </td>
                        <td :class="scoreClass(node.score)">
                          {{ node.score ?? '--' }}
                        </td>
                        <td>
                          {{
                            node.latency != null ? `${node.latency} ms` : '--'
                          }}
                        </td>
                        <td>
                          {{ node.success != null ? `${node.success}%` : '--' }}
                        </td>
                        <td>{{ node.samples ?? 0 }}</td>
                        <td>
                          <span
                            class="badge badge-xs"
                            :class="
                              node.stale
                                ? 'badge-warning'
                                : node.qualified
                                  ? 'badge-success'
                                  : 'badge-ghost'
                            "
                          >
                            {{
                              node.stale
                                ? '过期'
                                : node.qualified
                                  ? '合格'
                                  : '样本不足'
                            }}
                          </span>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                  <div
                    v-if="memberInfo(row).length > 60"
                    class="p-2 text-xs text-base-content/50"
                  >
                    仅显示前 60 个，共 {{ memberInfo(row).length }} 个节点。
                  </div>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
  </div>
</template>
