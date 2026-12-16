import type {
  DiagnosticIssue,
  GroupMetric,
  NodeMetric,
  ProviderMetric,
  SmartSwitchDecision,
  SmartSwitchHealth,
  SmartSwitchRule,
  SwitchLogEntry,
} from '~/types/smart-switch'

export interface LocationLike {
  protocol: string
  hostname: string
  port: string
}

/**
 * Engine base URL: an explicit override wins; otherwise the engine is assumed on
 * the same host at :9095 (its default). When the panel itself is served by the
 * engine (port 9095), relative paths keep requests same-origin.
 */
export function resolveSmartSwitchBase(
  stored: string,
  loc: LocationLike,
): string {
  const trimmed = (stored || '').trim().replace(/\/+$/, '')
  if (trimmed) return trimmed
  if (loc.port === '9095') return ''
  return `${loc.protocol}//${loc.hostname}:9095`
}

export interface SmartSwitchState {
  health: SmartSwitchHealth | null
  groups: GroupMetric[]
  nodes: NodeMetric[]
  providers: ProviderMetric[]
  diagnostics: DiagnosticIssue[]
  rules: SmartSwitchRule[]
  decisions: SmartSwitchDecision[]
  logs: SwitchLogEntry[]
  counts: Record<string, number>
  error: string
  loading: boolean
  lastSync: number
  offline: boolean
}

export function useSmartSwitchApi() {
  const apiBase = useLocalStorage('smartSwitchApiBase', '')
  const apiToken = useLocalStorage('smartSwitchApiToken', '')
  const state = reactive<SmartSwitchState>({
    health: null,
    groups: [],
    nodes: [],
    providers: [],
    diagnostics: [],
    rules: [],
    decisions: [],
    logs: [],
    counts: {},
    error: '',
    loading: false,
    lastSync: 0,
    offline: false,
  })

  const base = computed(() =>
    resolveSmartSwitchBase(
      apiBase.value,
      import.meta.client
        ? {
            protocol: location.protocol,
            hostname: location.hostname,
            port: location.port,
          }
        : { protocol: 'http:', hostname: '127.0.0.1', port: '' },
    ),
  )

  async function request<T>(path: string, init?: RequestInit): Promise<T> {
    const headers: Record<string, string> = { Accept: 'application/json' }
    if (apiToken.value) headers['X-Engine-Token'] = apiToken.value
    if (init?.body) headers['Content-Type'] = 'application/json'
    const response = await fetch(`${base.value}${path}`, {
      ...init,
      headers: {
        ...headers,
        ...(init?.headers as Record<string, string> | undefined),
      },
      signal: AbortSignal.timeout(8000),
    })
    if (!response.ok) {
      const body = await response.text()
      throw new Error(
        `HTTP ${response.status}${body ? `: ${body.slice(0, 200)}` : ''}`,
      )
    }
    return (await response.json()) as T
  }

  async function refreshAll(quiet = false) {
    if (!quiet) state.loading = true
    try {
      const [
        health,
        groups,
        providers,
        diagnostics,
        nodes,
        rules,
        decisions,
        logs,
      ] = await Promise.all([
        request<SmartSwitchHealth>('/api/health'),
        request<{ groups: GroupMetric[] }>('/api/metrics/groups'),
        request<{ providers: ProviderMetric[] }>('/api/metrics/providers'),
        request<{ issues: DiagnosticIssue[] }>('/api/diagnostics'),
        request<{ nodes: NodeMetric[] }>('/api/metrics/nodes'),
        request<{ rules: SmartSwitchRule[] }>('/api/rules'),
        request<{ decisions: SmartSwitchDecision[] }>('/api/decisions'),
        request<{
          logs: SwitchLogEntry[]
          todayCounts: Record<string, number>
        }>('/api/logs?limit=100'),
      ])
      state.health = health
      state.groups = groups.groups || []
      state.providers = providers.providers || []
      state.diagnostics = diagnostics.issues || []
      state.nodes = nodes.nodes || []
      state.rules = rules.rules || []
      state.decisions = decisions.decisions || []
      state.logs = logs.logs || []
      state.counts = logs.todayCounts || {}
      state.error = ''
      state.offline = false
      state.lastSync = Date.now()
    } catch (error) {
      state.error = error instanceof Error ? error.message : String(error)
      state.offline = true
    } finally {
      state.loading = false
    }
  }

  async function refreshLogs(limit = 100) {
    try {
      const logs = await request<{
        logs: SwitchLogEntry[]
        todayCounts: Record<string, number>
      }>(`/api/logs?limit=${limit}`)
      state.logs = logs.logs || []
      state.counts = logs.todayCounts || {}
    } catch {
      /* keep previous logs; refreshAll surfaces the error */
    }
  }

  async function validateRules(rules: SmartSwitchRule[]) {
    try {
      return await request<{ ok: boolean; errors: string[] }>(
        '/api/rules/validate',
        {
          method: 'POST',
          body: JSON.stringify({ rules }),
        },
      )
    } catch (error) {
      return {
        ok: false,
        errors: [error instanceof Error ? error.message : String(error)],
      }
    }
  }

  async function saveRules(rules: SmartSwitchRule[]) {
    try {
      const result = await request<{
        ok: boolean
        errors?: string[]
        rules?: SmartSwitchRule[]
      }>('/api/rules', { method: 'PUT', body: JSON.stringify({ rules }) })
      if (result.ok && result.rules) state.rules = result.rules
      return result
    } catch (error) {
      return {
        ok: false,
        errors: [error instanceof Error ? error.message : String(error)],
      }
    }
  }

  async function setDryRun(enabled: boolean) {
    const result = await request<{ dryRun: boolean }>('/api/dryrun', {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    })
    await refreshAll()
    return result
  }

  async function pause(paused: boolean) {
    await request(paused ? '/api/pause' : '/api/resume', {
      method: 'POST',
      body: '{}',
    })
    await refreshAll()
  }

  async function manualSwitch(group: string, node: string) {
    await request('/api/switch', {
      method: 'POST',
      body: JSON.stringify({ group, node }),
    })
    await refreshAll()
  }

  async function groupHistory(name: string) {
    return request<{
      history: {
        ts: number
        now: string
        best_score: number
        qualified: number
      }[]
    }>(`/api/metrics/groups/${encodeURIComponent(name)}/history`)
  }

  return {
    state,
    base,
    apiBase,
    apiToken,
    refreshAll,
    refreshLogs,
    validateRules,
    saveRules,
    setDryRun,
    pause,
    manualSwitch,
    groupHistory,
  }
}
