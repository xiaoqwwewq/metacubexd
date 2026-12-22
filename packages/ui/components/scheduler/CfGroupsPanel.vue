<script setup lang="ts">
import {
  IconBolt,
  IconChevronDown,
  IconChevronRight,
  IconCloud,
  IconRefresh,
} from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'CfGroupsPanel' })

interface RecentColor {
  ts: number
  delay: number
  ok: boolean
  color: string
}
interface EgressNode {
  name: string
  domain: string
  ip: string
  provider: string
  is_current: boolean
  eligible: boolean
  qualified: boolean
  recent_pass: boolean
  stale: boolean
  has_samples?: boolean
  last_ts?: number
  sample_count?: number
  age_sec?: number | null
  score?: number | null
  base_score?: number | null
  load_penalty?: number
  load_connections?: number
  median_ms?: number | null
  success_pct?: number | null
  recent_ok?: number
  recent_total?: number
  latest_color?: string | null
  color_string?: string
  colors?: RecentColor[]
  reasons?: string[]
}
interface IpGroup {
  ip: string
  is_current: boolean
  node_count: number
  qualified_count: number
  eligible_count: number
  untested_count?: number
  best_score?: number | null
  best_node?: string | null
  nodes: EgressNode[]
}
interface CfAccount {
  name?: string
  requests?: number
  errors?: number
  daily_limit?: number
  used_pct?: number
  remaining_pct?: number
  status?: string
  stale?: boolean
  age_sec?: number | null
  reset_at?: number
}
interface ProviderBlock {
  group: string
  provider: string
  rep_group?: string
  probe_group?: string
  current_node: string
  current_ip: string
  node_count: number
  ip_group_count: number
  qualified_count: number
  eligible_count: number
  untested_count?: number
  cf_pause_pct?: number
  rep_probe_paused?: boolean
  rep_probe_interval_sec?: number
  last_rep_probe_ts?: number
  cf?: CfAccount | null
  cf_summary?: any
  groups: IpGroup[]
}
interface Overview {
  ok: boolean
  ts: number
  enabled: boolean
  same_ip_min_score: number
  freeze_hours: number
  providers: ProviderBlock[]
}

const { api } = useSchedulerApi()
const data = ref<Overview | null>(null)
const loading = ref(false)
const switching = ref('')
const error = ref('')
const collapsed = ref<Record<string, boolean>>({})
const lastCurrent = ref<Record<string, string>>({})
let timer: ReturnType<typeof setInterval> | null = null
let refreshing = false

const providers = computed(() => data.value?.providers || [])

function groupKey(provider: ProviderBlock, group: IpGroup) {
  return `${provider.group}|${group.ip}`
}

function isExpanded(provider: ProviderBlock, group: IpGroup) {
  const key = groupKey(provider, group)
  if (key in collapsed.value) return !collapsed.value[key]
  return group.is_current
}

function toggleGroup(provider: ProviderBlock, group: IpGroup) {
  const key = groupKey(provider, group)
  collapsed.value = { ...collapsed.value, [key]: isExpanded(provider, group) }
}

async function load(silent = false) {
  if (refreshing) return
  refreshing = true
  if (!silent) loading.value = true
  try {
    const res: Overview = await api('/api/egress/groups')
    data.value = res
    error.value = ''
    for (const provider of res.providers || []) {
      const prev = lastCurrent.value[provider.group]
      if (prev !== provider.current_ip) {
        lastCurrent.value[provider.group] = provider.current_ip
        const key = `${provider.group}|${provider.current_ip}`
        if (key in collapsed.value) {
          const next = { ...collapsed.value }
          delete next[key]
          collapsed.value = next
        }
      }
    }
  } catch (e: any) {
    error.value = String(e?.message || e)
    if (!silent) toast.error(error.value)
  } finally {
    loading.value = false
    refreshing = false
  }
}

async function switchNode(provider: ProviderBlock, node: EgressNode) {
  if (switching.value) return
  const freezeNote =
    data.value?.freeze_hours && data.value.freeze_hours > 0
      ? `\n手动切换后该策略组会按设置冻结 ${data.value.freeze_hours} 小时。`
      : ''
  if (
    !confirm(
      `确认把「${provider.group}」切换到节点：\n${node.name}\n出口 IP：${node.ip}${freezeNote}`,
    )
  )
    return
  switching.value = node.name
  try {
    const res = await api('/api/egress/switch', {
      method: 'POST',
      body: JSON.stringify({ group: provider.group, node: node.name }),
    })
    if (res?.status === 'same') toast.info('当前已经是这个节点')
    else toast.success(`已切换到 ${node.domain}（${node.ip}）`)
    await load(true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    switching.value = ''
  }
}

async function switchIp(provider: ProviderBlock, group: IpGroup) {
  if (switching.value) return
  const freezeNote =
    data.value?.freeze_hours && data.value.freeze_hours > 0
      ? `\n手动切换后该策略组会按设置冻结 ${data.value.freeze_hours} 小时。`
      : ''
  if (
    !confirm(
      `确认把「${provider.group}」切换到出口 IP ${group.ip} 的最佳节点？\n最佳节点：${
        group.best_node || '--'
      }（评分 ${fmtScore(group.best_score)}）${freezeNote}`,
    )
  )
    return
  switching.value = provider.group + group.ip
  try {
    const res = await api('/api/egress/switch', {
      method: 'POST',
      body: JSON.stringify({ group: provider.group, ip: group.ip }),
    })
    if (res?.status === 'same') toast.info('当前已经是该 IP 的最佳节点')
    else toast.success(`已切换到 ${group.ip} 的最佳节点`)
    await load(true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    switching.value = ''
  }
}

function fmtScore(value?: number | null) {
  return value == null ? '--' : Math.round(Number(value)).toString()
}

function fmtMs(value?: number | null) {
  if (value == null) return '--'
  return `${Math.round(Number(value))} ms`
}

function fmtPct(value?: number | null) {
  return value == null ? '--' : `${Number(value).toFixed(1)}%`
}

function fmtAge(sec?: number | null) {
  if (sec == null) return '--'
  if (sec < 60) return `${Math.max(0, Math.round(sec))} 秒前`
  if (sec < 3600) return `${Math.round(sec / 60)} 分钟前`
  return `${(sec / 3600).toFixed(1)} 小时前`
}

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

function scoreColor(value?: number | null) {
  if (value == null) return 'text-base-content/40'
  if (value >= 80) return 'text-success'
  if (value >= 65) return 'text-warning'
  return 'text-error'
}

function colorBg(color?: string | null) {
  if (color === 'green') return 'bg-success'
  if (color === 'yellow') return 'bg-warning'
  if (color === 'red') return 'bg-error'
  return 'bg-base-content/20'
}

function nodeStatus(node: EgressNode) {
  if (node.is_current)
    return { text: '当前', cls: 'bg-primary/15 text-primary' }
  const noSamples =
    node.has_samples === false ||
    (node.age_sec == null &&
      !node.recent_total &&
      !(node.colors || []).length &&
      node.median_ms == null)
  if (noSamples)
    return { text: '未测', cls: 'bg-base-content/10 text-base-content/50' }
  if (node.eligible && node.qualified)
    return { text: '合格', cls: 'bg-success/15 text-success' }
  if (node.stale)
    return { text: '过期', cls: 'bg-base-content/10 text-base-content/50' }
  if (node.score == null)
    return {
      text: '样本不足',
      cls: 'bg-base-content/10 text-base-content/50',
    }
  if (!node.recent_pass)
    return { text: '未达标', cls: 'bg-warning/15 text-warning' }
  if (!node.qualified)
    return { text: '分数不足', cls: 'bg-warning/15 text-warning' }
  return { text: '可用', cls: 'bg-info/15 text-info' }
}

function cfTone(account?: CfAccount | null) {
  const pct = Number(account?.used_pct || 0)
  if (account?.status === 'auth_failed' || account?.stale) return 'error'
  if (pct >= 80) return 'error'
  if (pct >= 60) return 'warning'
  return 'success'
}

function cfStatusText(account?: CfAccount | null) {
  if (!account) return '未关联 CF 账户'
  const map: Record<string, string> = {
    ok: '正常',
    stale: '数据陈旧',
    retry: '重试中',
    pending: '等待首次拉取',
    unconfigured: '未配置',
    auth_failed: '认证失败',
    disabled: '已禁用',
  }
  return map[account.status || ''] || account.status || '未知'
}

function nodeReasons(node: EgressNode) {
  return (node.reasons || []).join('；')
}

onMounted(() => {
  load()
  timer = setInterval(load, 15000, true)
})
onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="space-y-4">
    <div
      class="flex flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-3"
    >
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-2 text-sm font-semibold">
          <IconCloud class="h-4 w-4 shrink-0 text-primary" />
          <span>CF 同出口 IP 分组</span>
          <span
            v-if="data"
            class="rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap"
            :class="
              data.enabled
                ? 'bg-success/15 text-success'
                : 'bg-base-content/10 text-base-content/50'
            "
          >
            {{ data.enabled ? '同 IP 优先已开启' : '同 IP 优先未开启' }}
          </span>
        </div>
        <div class="mt-1 text-xs leading-relaxed text-base-content/60">
          按 proxy IP 汇总节点；当前 IP
          默认展开，其余折叠。手动切换会按设置冻结对应策略组
          <span v-if="data?.freeze_hours"
            >（当前 {{ data.freeze_hours }} 小时）</span
          >。
        </div>
      </div>
      <div class="flex items-center gap-2 self-start sm:self-auto">
        <span v-if="data" class="text-[11px] text-base-content/50">
          更新 {{ fmtTime(data.ts) }}
        </span>
        <button
          class="btn gap-1 btn-ghost btn-sm"
          :disabled="loading"
          @click="load()"
        >
          <IconRefresh class="h-4 w-4" :class="{ 'animate-spin': loading }" />
          刷新
        </button>
      </div>
    </div>

    <div
      v-if="error"
      class="rounded-xl border border-error/40 bg-error/5 px-4 py-3 text-sm text-error"
    >
      {{ error }}
    </div>

    <div v-if="loading && !data" class="grid gap-3 sm:grid-cols-2">
      <div
        v-for="i in 2"
        :key="i"
        class="h-48 animate-pulse rounded-2xl border border-base-content/10 bg-base-200"
      />
    </div>

    <div
      v-else-if="data && !providers.length"
      class="rounded-2xl border border-dashed border-base-content/15 bg-base-200 px-4 py-10 text-center text-sm text-base-content/50"
    >
      还没有配置出口 IP 单元策略组，请到「设置 → 出口 IP 单元」里配置。
    </div>

    <section
      v-for="provider in providers"
      :key="provider.group"
      class="space-y-3 rounded-2xl border border-base-content/10 bg-base-200 p-3 sm:p-4"
    >
      <div
        class="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between"
      >
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-base font-semibold">{{ provider.provider }}</span>
            <span
              class="rounded-lg bg-base-100/70 px-2 py-0.5 text-xs text-base-content/70"
            >
              {{ provider.group }}
            </span>
            <span
              class="rounded-full bg-primary/15 px-2 py-0.5 text-[11px] font-medium whitespace-nowrap text-primary"
            >
              当前 IP · {{ provider.current_ip || '--' }}
            </span>
          </div>
          <div class="mt-2 text-xs leading-relaxed text-base-content/65">
            当前节点：
            <span class="font-medium text-base-content/90">
              {{ provider.current_node || '--' }}
            </span>
          </div>
          <div
            class="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-base-content/55"
          >
            <span>节点 {{ provider.node_count }}</span>
            <span>IP 分组 {{ provider.ip_group_count }}</span>
            <span>合格 {{ provider.qualified_count }}</span>
            <span>可用 {{ provider.eligible_count }}</span>
            <span v-if="provider.untested_count"
              >未测 {{ provider.untested_count }}</span
            >
            <span>
              代表轮询每
              {{
                Math.round((provider.rep_probe_interval_sec || 600) / 60)
              }}
              分钟
            </span>
            <span v-if="data">
              同 IP 优先最低分 {{ data.same_ip_min_score }}
            </span>
          </div>
          <div
            v-if="provider.rep_probe_paused"
            class="mt-2 rounded-lg border border-warning/40 bg-warning/10 px-2.5 py-1.5 text-[11px] leading-relaxed text-warning"
          >
            代表轮询已暂停：CF 已用
            {{ Number(provider.cf?.used_pct ?? 0).toFixed(1) }}% ≥ 暂停阈值
            {{ provider.cf_pause_pct ?? 80 }}%；其他 IP
            分组暂时没有新样本，当前节点热探测仍会继续。
          </div>
        </div>

        <div
          class="w-full rounded-xl border border-base-content/10 bg-base-100/55 p-3 lg:w-[360px]"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2 text-xs font-medium">
              <span
                class="h-2 w-2 rounded-full"
                :class="{
                  'bg-success': cfTone(provider.cf) === 'success',
                  'bg-warning': cfTone(provider.cf) === 'warning',
                  'bg-error': cfTone(provider.cf) === 'error',
                }"
              />
              CF 每日请求额度
              <span class="text-base-content/50">
                {{ provider.cf?.name || '' }}
              </span>
            </div>
            <span
              class="text-[11px]"
              :class="{
                'text-success': cfTone(provider.cf) === 'success',
                'text-warning': cfTone(provider.cf) === 'warning',
                'text-error': cfTone(provider.cf) === 'error',
              }"
            >
              {{ cfStatusText(provider.cf) }}
            </span>
          </div>

          <template v-if="provider.cf">
            <div class="mt-2 flex items-end justify-between gap-2">
              <div class="font-mono text-lg leading-none font-semibold">
                {{ Number(provider.cf.used_pct || 0).toFixed(1) }}%
              </div>
              <div class="text-[11px] text-base-content/55">
                {{ provider.cf.requests ?? 0 }} /
                {{ provider.cf.daily_limit ?? 100000 }} 次 · 剩余
                {{ Number(provider.cf.remaining_pct ?? 0).toFixed(1) }}%
              </div>
            </div>
            <div
              class="mt-2 h-2 w-full overflow-hidden rounded-full bg-base-300"
            >
              <div
                class="h-2 rounded-full transition-all"
                :class="{
                  'bg-success': cfTone(provider.cf) === 'success',
                  'bg-warning': cfTone(provider.cf) === 'warning',
                  'bg-error': cfTone(provider.cf) === 'error',
                }"
                :style="{
                  width: `${Math.min(100, Math.max(0, Number(provider.cf.used_pct || 0)))}%`,
                }"
              />
            </div>
            <div
              class="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-base-content/50"
            >
              <span>错误 {{ provider.cf.errors ?? 0 }}</span>
              <span>数据年龄 {{ fmtAge(provider.cf.age_sec) }}</span>
              <span v-if="provider.cf.reset_at">
                额度重置 {{ fmtTime(provider.cf.reset_at) }}
              </span>
            </div>
          </template>
          <div v-else class="mt-2 text-[11px] text-base-content/50">
            资源页的 CF 账户里没有绑定这个提供商，或尚未配置账户。
          </div>
        </div>
      </div>

      <div class="space-y-2">
        <div
          v-for="group in provider.groups"
          :key="group.ip"
          class="overflow-hidden rounded-xl border bg-base-100/45"
          :class="
            group.is_current
              ? 'border-primary/40 shadow-sm'
              : 'border-base-content/10'
          "
        >
          <div
            role="button"
            tabindex="0"
            class="flex w-full cursor-pointer flex-col gap-2 px-3 py-2.5 text-left transition-colors hover:bg-base-100/70 sm:flex-row sm:items-center sm:justify-between"
            @click="toggleGroup(provider, group)"
            @keydown.enter.prevent="toggleGroup(provider, group)"
            @keydown.space.prevent="toggleGroup(provider, group)"
          >
            <div
              class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1"
            >
              <component
                :is="
                  isExpanded(provider, group)
                    ? IconChevronDown
                    : IconChevronRight
                "
                class="h-4 w-4 shrink-0 text-base-content/50"
              />
              <span class="font-mono text-sm font-semibold">{{
                group.ip
              }}</span>
              <span
                v-if="group.is_current"
                class="rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-medium whitespace-nowrap text-primary"
              >
                当前出口
              </span>
              <span class="text-[11px] whitespace-nowrap text-base-content/55">
                {{ group.node_count }} 节点 · 合格 {{ group.qualified_count }} ·
                可用 {{ group.eligible_count }}
                <template v-if="group.untested_count">
                  · 未测 {{ group.untested_count }}
                </template>
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-2 pl-6 sm:pl-0">
              <span class="text-[11px] text-base-content/55">最高分</span>
              <span
                class="font-mono text-sm font-semibold"
                :class="scoreColor(group.best_score)"
              >
                {{ fmtScore(group.best_score) }}
              </span>
              <span
                class="max-w-[180px] truncate text-[11px] text-base-content/45"
                :title="group.best_node || ''"
              >
                {{ group.best_node || '' }}
              </span>
              <button
                class="btn gap-1 whitespace-nowrap btn-primary btn-xs"
                :disabled="!group.best_node || !!switching"
                @click.stop="switchIp(provider, group)"
              >
                <IconBolt class="h-3.5 w-3.5" />
                {{
                  switching === provider.group + group.ip
                    ? '切换中…'
                    : group.best_node
                      ? '切到此 IP 最佳'
                      : provider.rep_probe_paused
                        ? '额度暂停 · 未测'
                        : '暂无可用评分'
                }}
              </button>
            </div>
          </div>

          <div
            v-if="isExpanded(provider, group)"
            class="border-t border-base-content/10"
          >
            <div
              class="hidden items-center gap-2 px-3 py-1.5 text-[10px] tracking-wide text-base-content/40 uppercase sm:flex"
            >
              <span class="min-w-0 flex-1">节点（域名 - proxy IP）</span>
              <span class="w-[92px] text-right">当前延迟</span>
              <span class="w-[64px] text-right">评分</span>
              <span class="w-[110px] text-center">最近历史</span>
              <span class="w-[76px] text-right">操作</span>
            </div>
            <div
              v-for="node in group.nodes"
              :key="node.name"
              class="flex flex-col gap-2 border-t border-base-content/5 px-3 py-2.5 sm:flex-row sm:items-center sm:gap-2"
              :class="node.is_current ? 'bg-primary/5' : ''"
            >
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-1.5">
                  <span
                    class="truncate text-sm font-medium"
                    :class="node.is_current ? 'text-primary' : ''"
                    :title="node.name"
                  >
                    {{ node.domain }}
                  </span>
                  <span
                    class="rounded-full px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap"
                    :class="nodeStatus(node).cls"
                  >
                    {{ nodeStatus(node).text }}
                  </span>
                  <span
                    v-if="node.load_penalty && node.load_penalty > 0"
                    class="rounded-full bg-warning/15 px-1.5 py-0.5 text-[10px] text-warning"
                    :title="`连接数 ${node.load_connections ?? 0}，负载扣分 ${node.load_penalty}`"
                  >
                    负载 -{{ node.load_penalty }}
                  </span>
                </div>
                <div
                  class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-base-content/50"
                >
                  <span class="font-mono">{{ node.name }}</span>
                  <span
                    >成功 {{ node.recent_ok ?? 0 }}/{{
                      node.recent_total ?? 0
                    }}</span
                  >
                  <span
                    v-if="node.has_samples !== false && node.age_sec != null"
                    >样本 {{ fmtAge(node.age_sec) }}</span
                  >
                  <span v-else>尚无样本（未测）</span>
                </div>
                <div
                  v-if="!node.eligible && nodeReasons(node)"
                  class="mt-1 truncate text-[11px] text-warning/80"
                  :title="nodeReasons(node)"
                >
                  {{ nodeReasons(node) }}
                </div>
              </div>

              <div
                class="flex flex-wrap items-center gap-3 sm:flex-nowrap sm:gap-2"
              >
                <div
                  class="flex w-[92px] shrink-0 items-center gap-1.5 sm:justify-end"
                >
                  <span
                    class="h-2 w-2 shrink-0 rounded-full"
                    :class="colorBg(node.latest_color)"
                  />
                  <span
                    class="font-mono text-sm"
                    :class="{
                      'text-success': node.latest_color === 'green',
                      'text-warning': node.latest_color === 'yellow',
                      'text-error': node.latest_color === 'red',
                      'text-base-content/40': !node.latest_color,
                    }"
                  >
                    {{ fmtMs(node.median_ms) }}
                  </span>
                </div>

                <div class="w-[64px] shrink-0 text-right">
                  <span
                    class="font-mono text-sm font-semibold"
                    :class="scoreColor(node.score)"
                  >
                    {{ fmtScore(node.score) }}
                  </span>
                  <span
                    v-if="
                      node.base_score != null && node.base_score !== node.score
                    "
                    class="ml-1 text-[10px] text-base-content/40"
                    :title="`基础分 ${node.base_score} / 负载扣分 ${node.load_penalty || 0}`"
                  >
                    ({{ fmtScore(node.base_score) }})
                  </span>
                </div>

                <div
                  class="flex w-[110px] shrink-0 flex-col items-center gap-1"
                  :title="node.color_string || ''"
                >
                  <div class="flex h-3.5 items-end gap-0.5">
                    <span
                      v-for="(sample, idx) in (node.colors || []).slice(-8)"
                      :key="idx"
                      class="w-1.5 rounded-sm"
                      :class="[
                        colorBg(sample.color),
                        sample.color === 'red' ? 'h-3.5' : 'h-2.5',
                      ]"
                      :title="`${fmtTime(sample.ts)} · ${sample.ok ? `${sample.delay} ms` : '失败/超时'}`"
                    />
                    <span
                      v-if="!(node.colors || []).length"
                      class="text-[10px] text-base-content/35"
                    >
                      无记录
                    </span>
                  </div>
                  <span class="text-[10px] leading-none text-base-content/45">
                    {{ node.color_string || '--' }}
                  </span>
                </div>

                <div class="w-[76px] shrink-0 text-right">
                  <button
                    class="btn btn-ghost whitespace-nowrap btn-xs"
                    :disabled="node.is_current || !!switching"
                    @click="switchNode(provider, node)"
                  >
                    {{
                      node.is_current
                        ? '当前'
                        : switching === node.name
                          ? '切换中…'
                          : '切换'
                    }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
