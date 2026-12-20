<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import { computed, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'TrafficPanel' })

interface Row {
  key: string
  scopeType: string
  scopeName: string
  label: string
}

const { api } = useSchedulerApi()
const quotas = ref<Record<string, any>>({})
const usage = ref<Record<string, any>>({})
const usageMonth = ref<Record<string, any>>({})
const providers = ref<{ name: string }[]>([])
const sets = ref<{ id: string; name: string }[]>([])
const loading = ref(false)
const refreshing = ref(false)

const rows = computed<Row[]>(() => {
  const out: Row[] = [
    {
      key: 'global',
      scopeType: 'kernel',
      scopeName: '',
      label: '全局 / 内核总',
    },
  ]
  for (const p of providers.value) {
    out.push({
      key: `provider:${p.name}`,
      scopeType: 'provider',
      scopeName: p.name,
      label: `机场 · ${p.name}`,
    })
  }
  for (const s of sets.value) {
    out.push({
      key: `set:${s.id}`,
      scopeType: 'set',
      scopeName: s.id,
      label: `集合 · ${s.name || s.id}`,
    })
  }
  return out
})

function quota(key: string) {
  if (!quotas.value[key]) quotas.value[key] = {}
  return quotas.value[key]
}

function pad(n: number) {
  return String(n).padStart(2, '0')
}

function dayString(date: Date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

function daysInMonth(year: number, month: number) {
  return new Date(year, month + 1, 0).getDate()
}

function monthStartKey(resetDay: number) {
  const today = new Date()
  const reset = Math.max(1, Number(resetDay) || 1)
  let year = today.getFullYear()
  let month = today.getMonth()
  if (today.getDate() < reset) {
    month -= 1
    if (month < 0) {
      month = 11
      year -= 1
    }
  }
  const day = Math.min(reset, daysInMonth(year, month))
  return dayString(new Date(year, month, day))
}

function setManual(key: string, period: 'daily' | 'monthly') {
  const q = quota(key)
  const value =
    q[period === 'daily' ? 'manual_used_daily_gb' : 'manual_used_monthly_gb']
  if (value === '' || value == null) {
    if (period === 'daily') {
      q.manual_daily_key = null
    } else {
      q.manual_monthly_key = null
    }
    return
  }
  if (period === 'daily') {
    q.manual_daily_key = dayString(new Date())
  } else {
    q.manual_monthly_key = monthStartKey(q.reset_day || 1)
  }
}

function clearManual(key: string) {
  const q = quota(key)
  q.manual_used_daily_gb = null
  q.manual_used_monthly_gb = null
  q.manual_daily_key = null
  q.manual_monthly_key = null
}

async function load() {
  loading.value = true
  try {
    const [settings, prov, setData] = await Promise.all([
      api('/api/settings'),
      api('/api/providers'),
      api('/api/sets'),
    ])
    quotas.value = settings.traffic_quotas || {}
    providers.value = prov || []
    sets.value = setData.sets || []
    await refreshUsage()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

function sourceLabel(usage: any) {
  if (!usage) return '--'
  if (usage.manual) return '手动覆盖'
  if (usage.source === 'kernel_counter') return '内核总计数器校准'
  return '节点连接增量估算'
}

async function refreshUsage() {
  refreshing.value = true
  try {
    const nextToday: Record<string, any> = {}
    const nextMonth: Record<string, any> = {}
    await Promise.all(
      rows.value.map(async (row) => {
        try {
          const base = `/api/traffic?scope_type=${encodeURIComponent(row.scopeType)}&scope_name=${encodeURIComponent(row.scopeName)}`
          const [today, month] = await Promise.all([
            api(`${base}&period=today`),
            api(`${base}&period=month`),
          ])
          nextToday[row.key] = today.usage
          nextMonth[row.key] = month.usage
        } catch {
          nextToday[row.key] = null
          nextMonth[row.key] = null
        }
      }),
    )
    usage.value = nextToday
    usageMonth.value = nextMonth
  } finally {
    refreshing.value = false
  }
}

async function save() {
  loading.value = true
  try {
    const settings = await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify({ traffic_quotas: quotas.value }),
    })
    quotas.value = settings.traffic_quotas || {}
    toast.success('流量额度已保存')
    await refreshUsage()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2">
      <button class="btn btn-primary btn-sm" :disabled="loading" @click="save">
        保存额度
      </button>
      <button
        class="btn btn-ghost btn-sm"
        :disabled="refreshing"
        @click="refreshUsage"
      >
        <IconRefresh class="h-4 w-4" />刷新用量
      </button>
      <span class="text-xs text-base-content/50">
        每日 00:00 重置；每月按各自的“重置日”重置。规则与额度用“上传 +
        下载合计”。 全局按内核 uploadTotal/downloadTotal
        总计数器校准（更接近真实总量）；机场、组、集合、节点按连接增量估算，短连接/重启空档可能漏记；手动修正优先。
        原“设置页 → 机场额度（手工填写）”已合并到本页机场行：填每月额度 / 到期日
        / 手动修正即可（旧值会自动迁移）。
      </span>
    </div>

    <div
      class="overflow-auto rounded-2xl border border-base-content/10 bg-base-200 p-4"
    >
      <table class="table min-w-[1500px] table-xs">
        <thead>
          <tr>
            <th>对象</th>
            <th>每日上限 GB</th>
            <th>每月额度 GB</th>
            <th>重置日</th>
            <th>到期日</th>
            <th>今日已用（上 + 下）</th>
            <th>本月已用 / 剩余</th>
            <th>手动修正（今日 / 本月）</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.key">
            <td class="font-medium whitespace-nowrap">{{ row.label }}</td>
            <td>
              <input
                v-model.number="quota(row.key).daily_limit_gb"
                type="number"
                step="0.1"
                class="input-bordered input w-24 input-xs"
                placeholder="不限"
              />
            </td>
            <td>
              <input
                v-model.number="quota(row.key).monthly_limit_gb"
                type="number"
                step="0.1"
                class="input-bordered input w-24 input-xs"
                placeholder="不限"
              />
            </td>
            <td>
              <input
                v-model.number="quota(row.key).reset_day"
                type="number"
                min="1"
                max="31"
                class="input-bordered input w-16 input-xs"
                placeholder="1"
              />
            </td>
            <td>
              <input
                v-model="quota(row.key).expire_at"
                type="date"
                class="input-bordered input input-xs"
              />
            </td>
            <td class="whitespace-nowrap">
              {{ usage[row.key]?.used_gb ?? '--' }} GB
              <div class="text-base-content/40">
                / {{ usage[row.key]?.limit_gb ?? '不限' }}
              </div>
              <div class="text-base-content/50">
                上 {{ usage[row.key]?.auto_up_gb ?? '--' }} / 下
                {{ usage[row.key]?.auto_down_gb ?? '--' }} GB
              </div>
              <div class="mt-1 flex flex-wrap gap-1">
                <span
                  class="badge badge-xs"
                  :class="
                    usage[row.key]?.source === 'kernel_counter'
                      ? 'badge-success'
                      : 'badge-ghost'
                  "
                >
                  {{ sourceLabel(usage[row.key]) }}
                </span>
                <span
                  v-if="usage[row.key]?.estimate"
                  class="badge badge-xs badge-warning"
                >
                  估算
                </span>
                <span
                  v-if="
                    usage[row.key]?.scope_type !== 'group' &&
                    usage[row.key]?.scope_type !== 'set' &&
                    usage[row.key]?.scope_type !== 'node' &&
                    usage[row.key]?.source === 'kernel_counter'
                  "
                  class="badge badge-ghost badge-xs"
                  :title="`节点连接估算 ${usage[row.key]?.node_estimate_gb ?? '--'} GB，未归因差 ${usage[row.key]?.unattributed_gb ?? '--'} GB`"
                >
                  未归因 {{ usage[row.key]?.unattributed_gb ?? '--' }} GB
                </span>
              </div>
            </td>
            <td class="whitespace-nowrap">
              {{ usageMonth[row.key]?.used_gb ?? '--' }} GB
              <div class="text-base-content/40">
                剩余 {{ usageMonth[row.key]?.remaining_gb ?? '不限额' }} GB（{{
                  usageMonth[row.key]?.remaining_pct ?? '--'
                }}%）
              </div>
              <div class="text-base-content/50">
                上 {{ usageMonth[row.key]?.auto_up_gb ?? '--' }} / 下
                {{ usageMonth[row.key]?.auto_down_gb ?? '--' }} GB
              </div>
              <div class="mt-1 flex flex-wrap gap-1">
                <span
                  class="badge badge-xs"
                  :class="
                    usageMonth[row.key]?.source === 'kernel_counter'
                      ? 'badge-success'
                      : 'badge-ghost'
                  "
                >
                  {{ sourceLabel(usageMonth[row.key]) }}
                </span>
                <span
                  v-if="usageMonth[row.key]?.estimate"
                  class="badge badge-xs badge-warning"
                >
                  估算
                </span>
              </div>
            </td>
            <td>
              <div class="flex items-center gap-1">
                <input
                  v-model.number="quota(row.key).manual_used_daily_gb"
                  type="number"
                  step="0.1"
                  class="input-bordered input w-20 input-xs"
                  placeholder="今日"
                  @change="setManual(row.key, 'daily')"
                />
                <input
                  v-model.number="quota(row.key).manual_used_monthly_gb"
                  type="number"
                  step="0.1"
                  class="input-bordered input w-20 input-xs"
                  placeholder="本月"
                  @change="setManual(row.key, 'monthly')"
                />
                <button
                  class="btn btn-ghost btn-xs"
                  @click="clearManual(row.key)"
                >
                  清除
                </button>
              </div>
              <div
                v-if="usage[row.key]?.manual"
                class="mt-1 badge badge-xs badge-warning"
              >
                当前周期已手动覆盖
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
