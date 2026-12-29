import type { Ref } from 'vue'
import { computed, ref, watch } from 'vue'

export const SCHEDULER_TABS = [
  { key: 'status', label: '状态' },
  { key: 'recommend', label: '推荐' },
  { key: 'research', label: '研究' },
  { key: 'nodestats', label: '节点统计' },
  { key: 'resources', label: '资源' },
  { key: 'cfgroups', label: 'CF 同 IP 分组' },
  { key: 'passive', label: '流量观测' },
  { key: 'overview', label: '总览' },
  { key: 'charts', label: '图表' },
  { key: 'rules2', label: '规则画布' },
  { key: 'sets', label: '集合' },
  { key: 'traffic', label: '流量额度' },
  { key: 'settings', label: '设置' },
  { key: 'logs', label: '日志' },
  { key: 'config', label: '配置' },
] as const

// 'rules' is an internal tab key (settings can restore it) that has no tab button
export type SchedulerTab = (typeof SCHEDULER_TABS)[number]['key'] | 'rules'
const VALID_TAB_KEYS: SchedulerTab[] = [
  ...SCHEDULER_TABS.map((tab) => tab.key),
  'rules',
]

export function useSchedulerPrefs(options: {
  api: (path: string, options?: RequestInit) => Promise<any>
  settings: Ref<any>
}) {
  const { api, settings } = options
  const activeTab = ref<SchedulerTab>('status')
  const logScope = ref<'all' | 'enabled' | 'disabled' | 'selected'>('all')
  const logModeFilter = ref('all')
  const logSearch = ref('')
  const logSelectedGroups = ref<string[]>([])
  let prefsReady = false
  let prefsTimer: ReturnType<typeof setTimeout> | null = null
  const prefsLogs = computed(() => ({
    scope: logScope.value,
    mode: logModeFilter.value,
    search: logSearch.value,
    groups: logSelectedGroups.value,
  }))

  function saveUiPrefs(patch: Record<string, any>) {
    if (!prefsReady) return
    if (prefsTimer) clearTimeout(prefsTimer)
    prefsTimer = setTimeout(async () => {
      try {
        const res = await api('/api/settings', {
          method: 'POST',
          body: JSON.stringify({ ui_prefs: patch }),
        })
        if (settings.value && res?.ui_prefs) {
          settings.value.ui_prefs = res.ui_prefs
        }
      } catch {
        // preferences are non-critical; keep the local value
      }
    }, 300)
  }

  function applyUiPrefs() {
    const prefs = settings.value?.ui_prefs || {}
    if (VALID_TAB_KEYS.includes(prefs.active_tab)) {
      activeTab.value = prefs.active_tab as SchedulerTab
    }
    const logs = prefs.logs || {}
    logScope.value = ['all', 'enabled', 'disabled', 'selected'].includes(
      logs.scope,
    )
      ? logs.scope
      : 'all'
    logModeFilter.value = logs.mode || 'all'
    logSearch.value = logs.search || ''
    logSelectedGroups.value = Array.isArray(logs.groups) ? logs.groups : []
    prefsReady = true
  }

  function setTab(key: SchedulerTab) {
    activeTab.value = key
    saveUiPrefs({ active_tab: key })
  }

  watch(prefsLogs, (value) => {
    saveUiPrefs({ logs: { ...value } })
  })

  return {
    activeTab,
    tabs: SCHEDULER_TABS,
    logScope,
    logModeFilter,
    logSearch,
    logSelectedGroups,
    saveUiPrefs,
    applyUiPrefs,
    setTab,
  }
}
