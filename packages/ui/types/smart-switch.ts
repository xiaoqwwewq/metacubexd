export interface SmartSwitchHealth {
  ok: boolean
  version: string
  uptime: number
  lastPollAt: number
  lastTrafficAt: number
  lastDecisionAt: number
  lastError: string
  dryRun: boolean
  paused: boolean
  lan: boolean
  rules: number
  mode: string
}

export interface NodeMetric {
  name: string
  provider: string
  type: string
  alive: boolean
  source: string
  sampledAt: number
  samples: number
  ok: number
  successRate: number
  delayAvg: number
  delayP95: number
  stability: number
  score: number
  confidence: 'high' | 'low' | 'none'
  trafficTodayUp?: number
  trafficTodayDown?: number
  trafficToday?: number
}

export type GroupRole = 'candidate' | 'follow' | 'excluded'
export type GroupStatus = 'ok' | 'empty' | 'builtin-only'

export interface GroupMetric {
  name: string
  type: string
  now: string
  fixed: string
  hidden: boolean
  memberCount: number
  members: string[]
  nestedCount: number
  leafCount: number
  bestLeaf: string
  bestScore: number
  avgScore: number
  availableCount: number
  qualifiedCount: number
  connectionCount: number
  trafficToday: number
  mode: 'switchable' | 'follow'
  role: GroupRole
  status: GroupStatus
}

export interface ProviderMetric {
  name: string
  nodes: number
  available: number
  qualified: number
  bestScore: number
  avgScore: number
  updatedAt: string
  vehicleType: string
  trafficToday: number
}

export interface DiagnosticIssue {
  level: 'error' | 'warning' | 'info'
  code: string
  subject: string
  symptom: string
  impact: string
  suggestion: string
}

export interface RulePoolItem {
  member: string
  weight: number
  minScore: number
  minAvailable: number
  maxTrafficDay: number
  maxTrafficMonth: number
  timeWindows: string[]
}

export interface RuleAction {
  type: 'bestOfGroup' | 'keep'
  cascade: boolean
}

export interface RuleCondition {
  metric: string
  op: string
  value: number
}

export interface RuleWhen {
  op: 'AND' | 'OR'
  children: (RuleCondition | RuleWhen)[]
}

export interface SmartSwitchRule {
  id: string
  name: string
  enabled: boolean
  priority: number
  scope: { groups: string[]; types: string[]; mode: string }
  pool: RulePoolItem[]
  hardGates: RuleCondition[]
  when: RuleWhen
  action: RuleAction
  cooldownSec: number
  minDwellSec: number
  hysteresis: number
  manualFreezeHours: number
  fallback: string
  notify: boolean
}

export interface DecisionCandidate {
  member: string
  score: number
  available: number
  qualified: number
  trafficToday: number
  ok: boolean
  notes: string[]
  weight: number
}

export interface DecisionReason {
  metric?: string
  op?: string
  value?: number
  actual?: number
  ok?: boolean
  note?: string
  member?: string
}

export interface SmartSwitchDecision {
  ts: number
  trigger: string
  ruleId: string
  ruleName: string
  group: string
  from: string
  to: string
  result: string
  dryRun: boolean
  cascade?: boolean
  reasons: DecisionReason[]
  candidates: DecisionCandidate[]
}

export interface SwitchLogEntry {
  id: number
  ts: number
  trigger: string
  rule_id: string
  rule_name: string
  group_name: string
  from_node: string
  to_node: string
  cascade: 0 | 1
  dry_run: 0 | 1
  result: string
  reasons: DecisionReason[]
  candidates: DecisionCandidate[]
  traffic: Record<string, unknown>
}
