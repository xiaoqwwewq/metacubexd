<script setup lang="ts">
import { IconAlertTriangle, IconRefresh } from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'ConfigDiagnostics' })

const { api } = useSchedulerApi()
const data = ref<any>(null)
const loading = ref(false)
const applying = ref('')
let timer: ReturnType<typeof setInterval> | null = null

const statusMeta = computed(() => {
  const st = data.value?.status || 'ok'
  if (st === 'error')
    return {
      badge: 'badge-error',
      box: 'border-error/40 bg-error/5',
      label: '发现会卡死配置的问题',
    }
  if (st === 'warning')
    return {
      badge: 'badge-warning',
      box: 'border-warning/40 bg-warning/5',
      label: '有需要注意的配置',
    }
  return {
    badge: 'badge-success',
    box: 'border-success/40 bg-success/5',
    label: '未发现配置卡死问题',
  }
})

function sevClass(sev: string) {
  if (sev === 'error') return 'border-error/40 bg-error/5'
  if (sev === 'warning') return 'border-warning/40 bg-warning/5'
  return 'border-info/40 bg-info/5'
}

function sevBadge(sev: string) {
  if (sev === 'error') return 'badge-error'
  if (sev === 'warning') return 'badge-warning'
  return 'badge-info'
}

function sevLabel(sev: string) {
  if (sev === 'error') return '严重'
  if (sev === 'warning') return '注意'
  return '提示'
}

function fmtTime(ts?: number) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString()
}

async function refresh() {
  if (loading.value) return
  loading.value = true
  try {
    data.value = await api('/api/diagnostics/config')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    loading.value = false
  }
}

async function applyFix(issue: any, fix: any) {
  if (!confirm(`将应用建议：${fix.label}\n\n这会写入路由器配置，是否继续？`)) {
    return
  }
  applying.value = `${issue.id}:${fix.label}`
  try {
    await api('/api/settings', {
      method: 'POST',
      body: JSON.stringify(fix.patch),
    })
    toast.success(`已应用：${fix.label}`)
    window.dispatchEvent(new CustomEvent('router-ui-settings-updated'))
    await refresh()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    applying.value = ''
  }
}

function onSettingsUpdated() {
  refresh()
}

onMounted(() => {
  refresh()
  timer = setInterval(refresh, 15000)
  window.addEventListener('router-ui-settings-updated', onSettingsUpdated)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  window.removeEventListener('router-ui-settings-updated', onSettingsUpdated)
})
</script>

<template>
  <div
    class="rounded-2xl border p-4 text-xs"
    :class="statusMeta.box"
    data-testid="config-diagnostics"
  >
    <div class="flex flex-wrap items-center gap-2">
      <IconAlertTriangle class="h-4 w-4" />
      <span class="text-sm font-medium">配置体检</span>
      <span class="badge badge-sm" :class="statusMeta.badge">
        {{ statusMeta.label }}
      </span>
      <span v-if="data?.summary" class="text-base-content/60">
        严重 {{ data.summary.error ?? 0 }} · 注意
        {{ data.summary.warning ?? 0 }} · 提示 {{ data.summary.info ?? 0 }}
      </span>
      <span class="ml-auto text-base-content/50">
        上次检查 {{ fmtTime(data?.ts) }}
      </span>
      <button class="btn btn-ghost btn-xs" :disabled="loading" @click="refresh">
        <IconRefresh class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" />
        重新检查
      </button>
    </div>
    <p class="mt-1 text-base-content/60">
      自动检查“健康门槛样本数 >
      实际测速样本数”“测速间隔超过数据新鲜度”“规则依赖空组”等会卡住自动切换的配置组合；每
      15 秒刷新。每个问题都注明对应设置项，可一键应用建议。
    </p>

    <div
      v-if="data?.status === 'ok'"
      class="mt-3 rounded-xl border border-success/40 bg-base-100/50 p-3 text-success"
    >
      当前配置没有检测到卡死问题。
    </div>

    <div v-else class="mt-3 grid grid-cols-1 gap-2">
      <div
        v-for="issue in data?.issues || []"
        :key="issue.id"
        class="rounded-xl border p-3"
        :class="sevClass(issue.severity)"
      >
        <div class="flex flex-wrap items-center gap-2">
          <span class="badge badge-xs" :class="sevBadge(issue.severity)">
            {{ sevLabel(issue.severity) }}
          </span>
          <span class="font-medium">{{ issue.title }}</span>
        </div>
        <div class="mt-1 text-base-content/80">{{ issue.detail }}</div>
        <div v-if="issue.setting" class="mt-1 text-base-content/60">
          对应设置：<span class="font-medium">{{ issue.setting }}</span>
        </div>
        <div v-if="issue.suggestion" class="mt-1 text-base-content/70">
          建议：{{ issue.suggestion }}
        </div>
        <div v-if="issue.fixes?.length" class="mt-2 flex flex-wrap gap-2">
          <button
            v-for="fix in issue.fixes"
            :key="fix.label"
            class="btn btn-outline btn-xs"
            :disabled="!!applying"
            @click="applyFix(issue, fix)"
          >
            {{
              applying === `${issue.id}:${fix.label}` ? '应用中…' : fix.label
            }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
