<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'ResourcesPanel' })

const { api } = useSchedulerApi()
const res = ref<any>(null)
const health = ref<any>(null)
const loading = ref(false)
let timer: ReturnType<typeof setInterval> | null = null

async function load() {
  loading.value = true
  try {
    const [resourceData, healthData] = await Promise.all([
      api('/api/resources'),
      api('/api/health/overview'),
    ])
    res.value = resourceData
    health.value = healthData
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

function fmtUptime(sec?: number | null) {
  if (sec == null) return '--'
  const s = Math.max(0, Math.floor(sec))
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (d) return `${d} 天 ${h} 小时 ${m} 分`
  if (h) return `${h} 小时 ${m} 分`
  return `${m} 分 ${s % 60} 秒`
}

async function downloadDiagnostic() {
  try {
    const data = await api('/api/diagnostic')
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: 'application/json;charset=utf-8',
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `router-ui-diagnostic-${new Date().toISOString().slice(0, 19)}.json`
    link.click()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

function pct(used?: number, total?: number) {
  if (!total) return 0
  return Math.round((Number(used || 0) / Number(total)) * 100)
}

const dbPct = (data: any) => {
  const db = data?.db
  if (!db || !db.max_mb) return 0
  return Math.min(
    100,
    Math.round((Number(db.size_mb || 0) / Number(db.max_mb)) * 100),
  )
}

onMounted(() => {
  load()
  timer = setInterval(load, 10000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-2 text-xs">
      <button class="btn btn-ghost btn-sm" :disabled="loading" @click="load">
        <IconRefresh class="h-4 w-4" />刷新
      </button>
      <span class="text-base-content/50">
        每 10 秒自动刷新；数据来自路由器的 /proc 与文件系统统计。
      </span>
    </div>

    <div
      v-if="!res"
      class="rounded-2xl border border-dashed border-base-content/15 p-8 text-center text-sm text-base-content/50"
    >
      正在读取资源数据…
    </div>

    <template v-else>
      <div
        v-if="health"
        class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
      >
        <div class="mb-2 flex flex-wrap items-center gap-2">
          <span class="text-sm font-medium">运行健康</span>
          <span class="badge badge-ghost badge-xs">
            本地代理 {{ health.agent_version }}
          </span>
          <span class="badge badge-ghost badge-xs">
            配置 v{{ health.config_version }}
          </span>
          <span
            class="badge badge-xs"
            :class="health.mihomo_ok ? 'badge-success' : 'badge-error'"
          >
            {{ health.mihomo_ok ? '内核已连接' : '内核未连接' }}
          </span>
          <span
            v-if="health.last_error"
            class="badge badge-xs badge-error"
            :title="health.last_error"
          >
            最近错误：{{ health.last_error }}
          </span>
          <button class="btn btn-ghost btn-xs" @click="downloadDiagnostic">
            下载诊断包
          </button>
        </div>
        <div class="flex flex-wrap gap-x-4 gap-y-1 text-base-content/60">
          <span>模式 {{ health.mode }}</span>
          <span>评分方案 {{ health.scoring_plan }}</span>
          <span>启动 {{ fmtTime(health.started_at) }}</span>
          <span>上次 tick {{ fmtTime(health.last_tick) }}</span>
          <span v-if="health.active_probe">
            上次补测 {{ fmtTime(health.active_probe.last_ts) }} ·
            {{ health.active_probe.note || '--' }}
          </span>
          <span>
            数据库 {{ health.db?.size_mb ?? '--' }} MB /
            {{ health.db?.max_mb ?? '--' }}
            MB
          </span>
          <span v-if="health.db?.last_prune">
            上次清理 {{ fmtTime(health.db.last_prune.ts) }}，删除样本
            {{ health.db.last_prune.deleted?.samples ?? 0 }} 条
          </span>
          <span>
            组 {{ health.counts?.groups ?? '--' }} · 提供商
            {{ health.counts?.providers ?? '--' }} · 节点
            {{ health.counts?.nodes ?? '--' }} · 规则
            {{ health.counts?.rules ?? '--' }}
          </span>
        </div>
      </div>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">调度进程内存</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ res.rss_mb ?? '--' }} MB
          </div>
          <div class="text-xs text-base-content/50">
            虚拟内存 {{ res.vmsize_mb ?? '--' }} MB · 线程
            {{ res.threads ?? '--' }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">调度进程 CPU</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ res.cpu_pct_avg ?? '--' }}%
          </div>
          <div class="text-xs text-base-content/50">
            累计 CPU {{ res.cpu_seconds ?? '--' }} 秒 · 已运行
            {{ fmtUptime(res.uptime_sec) }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">路由器负载</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ (res.loadavg || [])[0] ?? '--' }}
          </div>
          <div class="text-xs text-base-content/50">
            1/5/15 分钟：{{ (res.loadavg || []).join(' / ') || '--' }}
          </div>
        </div>
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="text-xs text-base-content/50">路由器可用内存</div>
          <div class="mt-1 text-2xl font-semibold">
            {{ res.mem_available_mb ?? '--' }} MB
          </div>
          <div class="text-xs text-base-content/50">
            总内存 {{ res.mem_total_mb ?? '--' }} MB · 已用
            {{
              pct(
                (res.mem_total_mb || 0) - (res.mem_available_mb || 0),
                res.mem_total_mb,
              )
            }}%
          </div>
        </div>
      </div>

      <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">
            每轮调度耗时（最近 2 小时）
          </div>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div class="rounded-xl bg-base-100/50 p-2">
              <div class="text-base-content/50">最近一轮</div>
              <div class="mt-1 text-lg font-semibold">
                {{ res.tick?.last_ms ?? '--' }} ms
              </div>
            </div>
            <div class="rounded-xl bg-base-100/50 p-2">
              <div class="text-base-content/50">平均</div>
              <div class="mt-1 text-lg font-semibold">
                {{ res.tick?.avg_ms ?? '--' }} ms
              </div>
            </div>
            <div class="rounded-xl bg-base-100/50 p-2">
              <div class="text-base-content/50">最大</div>
              <div class="mt-1 text-lg font-semibold">
                {{ res.tick?.max_ms ?? '--' }} ms
              </div>
            </div>
          </div>
          <div class="mt-2 text-xs text-base-content/50">
            共 {{ res.tick?.count ?? 0 }} 轮样本；正常每 60 秒一轮。
          </div>
        </div>

        <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
          <div class="mb-2 text-sm font-medium">数据库</div>
          <div class="text-xs text-base-content/50">
            路径：<span class="break-all">{{ res.db?.path || '--' }}</span>
          </div>
          <div class="mt-2 flex items-center justify-between text-xs">
            <span
              >{{ res.db?.size_mb ?? '--' }} MB / 上限
              {{ res.db?.max_mb ?? '--' }} MB</span
            >
            <span>{{ dbPct(res) }}%</span>
          </div>
          <div class="mt-1 h-2 w-full overflow-hidden rounded bg-base-300">
            <div
              class="h-2 rounded"
              :class="
                dbPct(res) >= 90
                  ? 'bg-error'
                  : dbPct(res) >= 70
                    ? 'bg-warning'
                    : 'bg-success'
              "
              :style="{ width: `${dbPct(res)}%` }"
            ></div>
          </div>
          <div class="mt-2 flex flex-wrap items-center gap-2 text-xs">
            <span
              class="badge badge-xs"
              :class="res.paused ? 'badge-warning' : 'badge-success'"
            >
              {{ res.paused ? '调度已暂停' : '调度运行中' }}
            </span>
            <span
              class="badge badge-xs"
              :class="res.resource_paused ? 'badge-warning' : 'badge-ghost'"
            >
              {{
                res.resource_paused
                  ? '资源保护已暂停测速/切换'
                  : '资源保护未触发'
              }}
            </span>
          </div>
        </div>
      </div>

      <div class="rounded-2xl border border-base-content/10 bg-base-200 p-4">
        <div class="mb-2 text-sm font-medium">磁盘占用</div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div
            v-for="(disk, key) in res.disk || {}"
            :key="key"
            class="rounded-xl bg-base-100/50 p-3"
          >
            <div class="flex items-center justify-between text-xs">
              <span class="font-medium">
                {{
                  key === 'opt'
                    ? '/opt'
                    : key === 'root'
                      ? '/（根/overlay）'
                      : '数据库所在分区'
                }}
              </span>
              <span class="text-base-content/50">{{ disk?.path || '--' }}</span>
            </div>
            <div v-if="disk?.error" class="mt-1 text-xs text-error">
              {{ disk.error }}
            </div>
            <template v-else>
              <div class="mt-2 text-xs text-base-content/60">
                可用 {{ disk.free_gb ?? '--' }} GB / 共
                {{ disk.total_gb ?? '--' }} GB
              </div>
              <div class="mt-1 h-2 w-full overflow-hidden rounded bg-base-300">
                <div
                  class="h-2 rounded bg-info"
                  :style="{ width: `${pct(disk.used_gb, disk.total_gb)}%` }"
                ></div>
              </div>
              <div class="mt-1 text-[11px] text-base-content/50">
                已用 {{ disk.used_gb ?? '--' }} GB（{{
                  pct(disk.used_gb, disk.total_gb)
                }}%）
              </div>
            </template>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
