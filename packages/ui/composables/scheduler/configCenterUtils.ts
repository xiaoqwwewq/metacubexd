export function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v))
}

export function fmtTime(ts?: number) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString()
}

export function kindLabel(kind: string) {
  if (kind === 'active') return '当前生效'
  if (kind === 'backup') return '备份'
  if (kind === 'profile') return '方案文件'
  return '其它配置'
}

export function defaultForDoc(d: any) {
  if (d?.default !== undefined && d?.default !== null) return clone(d.default)
  switch (d?.type) {
    case 'bool':
      return false
    case 'int':
    case 'number':
      return 0
    case 'list':
      return []
    case 'object':
      return {}
    case 'select':
      return d.options?.[0] || ''
    default:
      return ''
  }
}

export function parsePromptValue(raw: string) {
  const t = raw.trim()
  if (t === 'true') return true
  if (t === 'false') return false
  if (t === '[]') return []
  if (t === '{}') return {}
  if (t !== '' && !Number.isNaN(Number(t))) return Number(t)
  return raw
}

export function errorLine(item: any) {
  return typeof item === 'string' ? item : String(item?.text || item)
}

export function diffKindLabel(kind: string) {
  if (kind === 'added') return '新增'
  if (kind === 'removed') return '删除'
  return '修改'
}

export function diffKindClass(kind: string) {
  if (kind === 'added') return 'badge-success'
  if (kind === 'removed') return 'badge-error'
  return 'badge-warning'
}
