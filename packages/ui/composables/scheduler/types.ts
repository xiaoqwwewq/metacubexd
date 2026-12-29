export interface Metric {
  key: string
  label: string
  unit: string
}
export interface Operator {
  key: string
  label: string
}
export interface RuleAction {
  type: 'switch' | 'alert'
  group?: string
  to?: string
}
export interface Rule {
  name: string
  enabled: boolean
  group?: string
  provider?: string
  condition: Record<string, any>
  action: RuleAction
}
export interface GroupInfo {
  name: string
  type?: string
  now?: string
  score?: number | null
  target?: string | null
  path?: string[]
  qualified_count?: number
  frozen_until?: number | null
  last_manual_switch_at?: number | null
  last_switch_at?: number | null
  direct_groups?: string[]
  candidates?: string[]
  fallback_group?: string
  pool_active?: boolean
  pool_members?: string[]
  rule_controlled?: boolean
  current_in_pool?: boolean
  pool_unavailable?: boolean
}
export interface Decision {
  id: number
  ts: number
  mode: string
  group_name: string
  from_node?: string
  to_node?: string
  reason?: string
  detail?: Record<string, any>
}
export interface ProviderInfo {
  name: string
  vehicleType?: string
  nodes?: number
  updated_at?: string
  manual?: Record<string, any>
}
export interface TestResult {
  name?: string
  matched: boolean
  metrics: Record<string, number | string | null>
}
export interface Status {
  mode: string
  mihomo_ok: boolean
  version?: string
  last_tick?: number
  last_error?: string
  last_rule_hit?: string | null
  resource_paused?: boolean
  resource?: { loadavg?: number; mem_available_mb?: number }
  dry_run?: { active: boolean; until?: number | null }
  freeze?: { enabled: boolean; hours: number }
  active_probe?: { enabled?: boolean; last_ts?: number; note?: string }
  hot_probe?: {
    enabled?: boolean
    last_ts?: number
    note?: string
    stats?: Record<string, any>
  }
  egress?: {
    enabled?: boolean
    groups?: string[]
    last_ts?: number
    note?: string
    stats?: Record<string, any>
  }
  counts?: Record<string, number>
}
