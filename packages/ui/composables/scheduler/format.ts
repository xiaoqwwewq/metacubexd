import type { Decision } from './types'

export const modeLabel = (mode?: string) =>
  ({ off: '关闭', recommend: '只推荐', switch: '自动切换' })[mode || ''] ||
  mode ||
  '--'

export const scoreClass = (score?: number | null) => {
  if (score == null) return 'text-base-content/40'
  if (score >= 80) return 'text-success'
  if (score >= 65) return 'text-warning'
  return 'text-error'
}

export function fmtTime(ts?: number | null) {
  if (!ts) return '--'
  const d = new Date(ts * 1000)
  return d.toLocaleString('zh-CN', { hour12: false })
}

export function ruleOf(d: Decision) {
  const detail = d.detail || {}
  if (detail.rule) {
    return {
      name: String(detail.rule),
      priority: detail.priority ? Number(detail.priority) : null,
    }
  }
  const match = /^rule(?:_global|_alert|_pause)?:(.+)$/.exec(d.reason || '')
  return match ? { name: match[1]!, priority: null } : null
}

export const logModeOptions = [
  { value: 'all', label: '全部类型' },
  { value: 'switch', label: '实际切换' },
  { value: 'rule', label: '规则命中未执行' },
  { value: 'dry_run', label: '干跑' },
  { value: 'recommend', label: '仅推荐' },
  { value: 'manual', label: '手动/系统' },
  { value: 'probe', label: '补测' },
  { value: 'provider_update', label: '提供商更新' },
]

export const outcomeLabels: Record<string, string> = {
  switched: '已切换',
  dry_run: '干跑记录',
  recommend: '仅推荐',
  same: '已在目标节点/组',
  frozen: '冻结中，未执行',
  cooldown: '防抖冷却中，未执行',
  rate_limit: '超过每小时切换上限，未执行',
  paused: '调度暂停',
  not_selector: '目标不是 Selector 组',
  error: '切换失败',
  no_target: '解析不到目标',
  priority_limit: '受每轮目标组上限限制',
  sent: '通知已发送',
  failed: '通知发送失败',
  paused_action: '已暂停调度',
  resumed: '已恢复调度',
  alert: '告警',
  blocked: '未执行',
  no_action: '无动作',
}

export function logModeLabel(mode?: string) {
  return (
    {
      switch: '实际切换',
      rule: '规则命中',
      dry_run: '干跑',
      recommend: '仅推荐',
      manual: '手动/系统',
      probe: '补测',
      provider_update: '提供商更新',
    }[mode || ''] ||
    mode ||
    '--'
  )
}

export function logResultText(d: Decision) {
  const outcome = d.detail?.outcome
  if (outcome) return outcomeLabels[outcome] || outcome
  if (d.mode === 'switch') return '已切换'
  if (d.mode === 'dry_run') return '干跑（未实际切换）'
  if (d.mode === 'recommend') return '仅推荐'
  return logModeLabel(d.mode)
}

export const reasonLabels: Record<string, string> = {
  score: '按评分自动切换',
  fallback: '自动组兜底切换',
  pool_correct: '拉回候选池',
  pool_unavailable: '候选池内无可用',
  manual_switch_detected: '检测到手动切换',
  settings_update: '设置变更',
  db_backup: '数据库备份',
  db_prune: '数据库清理',
  config_import: '导入配置',
  provider_update: '提供商更新',
  active_probe: '主动补测',
  pool_cleanup: '候选池清理',
}

export function logReasonText(d: Decision) {
  const rule = ruleOf(d)
  const outcome = d.detail?.outcome
  if (rule) {
    const suffix =
      d.mode === 'switch' || d.mode === 'dry_run' || d.mode === 'recommend'
        ? ''
        : outcome
          ? `（${outcomeLabels[outcome] || outcome}）`
          : ''
    return `规则：${rule.name}${rule.priority ? ` P${rule.priority}` : ''}${suffix}`
  }
  if (reasonLabels[d.reason || '']) return reasonLabels[d.reason || '']
  return d.reason || '--'
}

export function logSummaryText(d: Decision) {
  const detail = d.detail || {}
  if (detail.summary) return detail.summary
  const penalty = Number(detail.load_penalty || 0)
  const penaltyText =
    penalty > 0
      ? ` · 基础分 ${detail.base_score ?? detail.score ?? '--'} · 负载 -${penalty}（连接 ${detail.load_connections ?? '--'}）`
      : ''
  if (d.mode === 'switch') return `执行切换${penaltyText}`
  if (d.mode === 'dry_run') return `干跑记录（未实际切换）${penaltyText}`
  if (d.mode === 'recommend') return `仅推荐${penaltyText}`
  if (d.mode === 'rule')
    return (
      (detail.outcome
        ? outcomeLabels[detail.outcome] || detail.outcome
        : '规则命中') + penaltyText
    )
  return '--'
}

export function formatDetail(d: Decision) {
  try {
    return JSON.stringify(d.detail || {}, null, 2)
  } catch {
    return String(d.detail)
  }
}
