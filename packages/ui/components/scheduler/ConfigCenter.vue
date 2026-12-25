<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import ConfigValueEditor from '~/components/scheduler/ConfigValueEditor.vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'ConfigCenter' })

const { api, agentBase } = useSchedulerApi()
const secretExportAllowed = ref(true)

type Selection =
  | { kind: 'sub'; section: string; sub: string }
  | { kind: 'list'; section: string; key: string }
  | {
      kind: 'item'
      section: string
      key: string
      itemKey?: string
      index?: number
    }
  | { kind: 'rules' }
  | { kind: 'rule-providers' }
  | { kind: 'sub-rules' }
  | { kind: 'other' }

const SECTION_TREE: any[] = [
  {
    key: 'general',
    title: '全局与入站',
    prefix: '',
    subs: [
      {
        key: 'base',
        title: '基础设置',
        fields: [
          'mode',
          'log-level',
          'ipv6',
          'unified-delay',
          'tcp-concurrent',
          'find-process-mode',
          'keep-alive-interval',
          'keep-alive-idle',
          'disable-keep-alive',
        ],
      },
      {
        key: 'ports',
        title: '端口与入站',
        fields: [
          'port',
          'socks-port',
          'mixed-port',
          'redir-port',
          'tproxy-port',
          'allow-lan',
          'bind-address',
          'authentication',
          'skip-auth-prefixes',
        ],
      },
      {
        key: 'api',
        title: '外部控制与 UI',
        fields: [
          'external-controller',
          'external-controller-cors',
          'external-ui',
          'external-ui-name',
          'external-ui-url',
          'external-doh-server',
        ],
      },
      {
        key: 'perf',
        title: '性能与缓存',
        fields: [
          'profile',
          'geodata-loader',
          'geodata-mode',
          'geo-auto-update',
          'geo-update-interval',
          'geox-url',
          'etag-support',
          'interface-name',
          'routing-mark',
        ],
      },
    ],
  },
  {
    key: 'dns',
    title: 'DNS',
    prefix: 'dns.',
    subs: [
      {
        key: 'base',
        title: '基础',
        fields: [
          'enable',
          'listen',
          'ipv6',
          'enhanced-mode',
          'respect-rules',
          'prefer-h3',
          'use-hosts',
          'use-system-hosts',
          'cache-algorithm',
        ],
      },
      {
        key: 'fakeip',
        title: 'FakeIP',
        fields: [
          'fake-ip-range',
          'fake-ip-range6',
          'fake-ip-ttl',
          'fake-ip-filter-mode',
          'fake-ip-filter',
        ],
      },
      {
        key: 'upstream',
        title: '上游 DNS',
        fields: [
          'default-nameserver',
          'nameserver',
          'direct-nameserver',
          'proxy-server-nameserver',
          'direct-nameserver-follow-policy',
          'nameserver-policy',
          'proxy-server-nameserver-policy',
          'fallback',
          'fallback-filter',
        ],
      },
    ],
  },
  {
    key: 'sniffer',
    title: '嗅探',
    prefix: 'sniffer.',
    subs: [
      {
        key: 'all',
        title: '嗅探设置',
        fields: [
          'enable',
          'override-destination',
          'force-dns-mapping',
          'parse-pure-ip',
          'sniff',
          'skip-domain',
          'skip-src-address',
          'skip-dst-address',
        ],
      },
    ],
  },
  {
    key: 'providers',
    title: '代理提供商',
    dynamic: 'proxy-providers',
    itemType: 'provider',
    basePath: 'proxy-providers[]',
  },
  {
    key: 'proxies',
    title: '节点',
    dynamic: 'proxies',
    itemType: 'proxy',
    basePath: 'proxies[]',
  },
  {
    key: 'groups',
    title: '策略组',
    dynamic: 'proxy-groups',
    itemType: 'group',
    basePath: 'proxy-groups[]',
  },
  { key: 'rules', title: '规则与规则集', children: true },
  {
    key: 'listeners',
    title: 'Listeners 入站',
    dynamic: 'listeners',
    itemType: 'listener',
    basePath: 'listeners[]',
  },
  { key: 'other', title: '其它 / 扩展字段', other: true },
]

const loading = ref(false)
const busy = ref('')
const error = ref('')
const overview = ref<any>(null)
const profiles = ref<any[]>([])
const docs = ref<Record<string, any>>({})
const sections = ref<any[]>([])
const arrayTemplates = ref<Record<string, any>>({})

const current = ref<any>(null)
const data = ref<any>({})
const baseData = ref<any>({})
const dirty = ref(false)
const autoSavedAt = ref(0)
const saveNote = ref('')
const targetPath = ref('')
const importPath = ref('')
const selectedVersion = ref<number>(1)

const validation = ref<any>(null)
const diffResult = ref<any>(null)
const applyResult = ref<any>(null)
const pendingRestart = ref<any>(null)
const viewTab = ref<'edit' | 'validate' | 'diff' | 'audit' | 'apply'>('edit')

const selection = ref<Selection>({
  kind: 'sub',
  section: 'general',
  sub: 'base',
})
const expanded = ref<Record<string, boolean>>({ general: true })
const dirQuery = ref('')
const fieldQuery = ref('')
const showAllHelp = ref(false)
const listQuery = ref('')
const listLimit = ref(20)
let autosaveTimer: ReturnType<typeof setTimeout> | null = null
let autosaveInFlight = false

const files = computed<any[]>(() => overview.value?.files || [])
const activePath = computed(() => overview.value?.active_path || '')
const kernelVersion = computed(() => overview.value?.kernel?.version || '未知')
const processInfo = computed(() => overview.value?.process || null)
const configDir = computed(() => overview.value?.config_dir || '')

const targetOptions = computed(() =>
  files.value
    .filter((f) => f.kind !== 'backup' || f.is_active)
    .map((f) => ({
      path: f.path,
      label:
        (f.is_active ? '★ 当前生效：' : '') +
        f.name +
        (f.same_as_active ? '（与当前相同）' : ''),
    })),
)

const currentProfile = computed(() => {
  if (!current.value) return null
  return (
    profiles.value.find((p) => p.id === current.value.profileId) ||
    current.value.profile ||
    null
  )
})

const versions = computed<any[]>(() => currentProfile.value?.versions || [])
const uneditedCount = computed(
  () => profiles.value.filter((p) => p.unedited).length,
)

const allSectionKeys = computed(() => {
  const out = new Set<string>()
  for (const s of sections.value || []) {
    for (const k of s.keys || []) out.add(k)
  }
  return out
})

const docForPath = (path: string) => docs.value?.[path] || null

function dynamicItems(sec: any) {
  if (!sec.dynamic) return []
  const v = data.value?.[sec.dynamic]
  if (sec.dynamic === 'proxy-providers') {
    if (!v || typeof v !== 'object') return []
    return Object.keys(v).map((name) => ({
      key: name,
      itemKey: name,
      index: undefined,
      title: name,
      summary: `${v[name]?.type || '?'} · 间隔 ${v[name]?.interval ?? '--'}s`,
    }))
  }
  if (!Array.isArray(v)) return []
  return v.map((item: any, idx: number) => ({
    key: item?.name || `#${idx + 1}`,
    itemKey: undefined,
    index: idx,
    title: item?.name || `#${idx + 1}`,
    summary: itemSummaryFor(sec.dynamic, item),
  }))
}

function itemSummaryFor(key: string, item: any) {
  if (!item || typeof item !== 'object') return ''
  const parts: string[] = []
  if (item.type) parts.push(String(item.type))
  if (Array.isArray(item.proxies)) parts.push(`${item.proxies.length} 成员`)
  if (Array.isArray(item.use)) parts.push(`用 ${item.use.join('/')}`)
  if (key === 'listeners' && item.port) parts.push(`端口 ${item.port}`)
  if (key === 'proxy-providers' && item.path) parts.push(String(item.path))
  return parts.join(' · ')
}

function qmatch(text: string) {
  const q = dirQuery.value.trim().toLowerCase()
  if (!q) return true
  return String(text || '')
    .toLowerCase()
    .includes(q)
}

function subMatches(sec: any, sub: any) {
  if (qmatch(sub.title)) return true
  return sub.fields.some((f: string) => {
    const d = docForPath(`${sec.prefix || ''}${f}`)
    return qmatch(f) || qmatch(d?.label || '')
  })
}

const visibleTree = computed(() =>
  SECTION_TREE.filter((sec: any) => {
    const q = dirQuery.value.trim()
    if (!q) return true
    if (qmatch(sec.title)) return true
    if (sec.subs?.some((sub: any) => subMatches(sec, sub))) return true
    if (sec.dynamic) {
      return dynamicItems(sec).some((it: any) => qmatch(it.title))
    }
    if (sec.children)
      return qmatch('规则') || qmatch('规则集') || qmatch('子规则')
    if (sec.other) return qmatch('其它') || qmatch('扩展')
    return false
  }),
)

function sectionExpanded(key: string) {
  return !!dirQuery.value.trim() || !!expanded.value[key]
}

function toggleSection(key: string) {
  expanded.value = { ...expanded.value, [key]: !expanded.value[key] }
}

function ensureExpanded(key: string) {
  const next: Record<string, boolean> = {}
  for (const k of Object.keys(expanded.value)) next[k] = false
  next[key] = true
  expanded.value = next
}

function selectSub(sec: any, sub: any) {
  selection.value = { kind: 'sub', section: sec.key, sub: sub.key }
  ensureExpanded(sec.key)
  fieldQuery.value = dirQuery.value.trim()
  viewTab.value = 'edit'
}

function selectDynamicList(sec: any) {
  selection.value = { kind: 'list', section: sec.key, key: sec.dynamic }
  ensureExpanded(sec.key)
  fieldQuery.value = ''
  listQuery.value = ''
  listLimit.value = 20
  viewTab.value = 'edit'
}

function selectDynamicItem(sec: any, item: any) {
  selection.value = {
    kind: 'item',
    section: sec.key,
    key: sec.dynamic,
    itemKey:
      sec.dynamic === 'proxy-providers'
        ? (item.itemKey ?? item.key)
        : undefined,
    index: sec.dynamic === 'proxy-providers' ? undefined : item.index,
  }
  ensureExpanded(sec.key)
  fieldQuery.value = ''
  viewTab.value = 'edit'
}

function selectSimple(
  kind: 'rules' | 'rule-providers' | 'sub-rules' | 'other',
) {
  selection.value = { kind } as Selection
  ensureExpanded(kind === 'other' ? 'other' : 'rules')
  fieldQuery.value = ''
  listQuery.value = ''
  listLimit.value = 20
  viewTab.value = 'edit'
}

function isActive(node: any) {
  const s = selection.value
  if (node.type === 'sub')
    return s.kind === 'sub' && s.section === node.section && s.sub === node.sub
  if (node.type === 'list')
    return s.kind === 'list' && s.section === node.section
  if (node.type === 'item') {
    if (s.kind !== 'item' || s.section !== node.section) return false
    if (node.itemKey !== undefined) return s.itemKey === node.itemKey
    return s.index === node.index
  }
  return s.kind === node.type
}

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v))
}

function fmtTime(ts?: number) {
  if (!ts) return '--'
  return new Date(ts * 1000).toLocaleString()
}

function kindLabel(kind: string) {
  if (kind === 'active') return '当前生效'
  if (kind === 'backup') return '备份'
  if (kind === 'profile') return '方案文件'
  return '其它配置'
}

function defaultForDoc(d: any) {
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

function parsePromptValue(raw: string) {
  const t = raw.trim()
  if (t === 'true') return true
  if (t === 'false') return false
  if (t === '[]') return []
  if (t === '{}') return {}
  if (t !== '' && !Number.isNaN(Number(t))) return Number(t)
  return raw
}

// -------- top-level data ops --------
const changedKeys = computed(() => {
  const out = new Set<string>()
  const a = data.value || {}
  const b = baseData.value || {}
  for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
    if (JSON.stringify(a[k]) !== JSON.stringify(b[k])) out.add(k)
  }
  return out
})

function sectionChanged(sec: any) {
  if (sec.dynamic) return changedKeys.value.has(sec.dynamic)
  if (sec.subs) {
    return sec.subs.some((sub: any) =>
      sub.fields.some((f: string) =>
        changedKeys.value.has(sec.prefix ? sec.key : f),
      ),
    )
  }
  if (sec.children)
    return ['rules', 'rule-providers', 'sub-rules'].some((k) =>
      changedKeys.value.has(k),
    )
  if (sec.other) {
    for (const k of changedKeys.value) {
      if (!allSectionKeys.value.has(k)) return true
    }
  }
  return false
}

function updateData(next: any) {
  data.value = next
  dirty.value = true
}

function setTopField(key: string, value: any) {
  updateData({ ...data.value, [key]: value })
}

function setNestedField(parentKey: string, field: string, value: any) {
  const parent =
    data.value[parentKey] && typeof data.value[parentKey] === 'object'
      ? { ...data.value[parentKey] }
      : {}
  parent[field] = value
  updateData({ ...data.value, [parentKey]: parent })
}

function removeSubField(sec: any, field: string) {
  if (!confirm(`删除字段 ${field}？只影响当前草稿，可回退版本。`)) return
  if (sec.prefix) {
    const parent = { ...(data.value[sec.key] || {}) }
    delete parent[field]
    updateData({ ...data.value, [sec.key]: parent })
  } else {
    const next = { ...data.value }
    delete next[field]
    updateData(next)
  }
}

function addSubField(sec: any, field: string) {
  const d = docForPath(`${sec.prefix || ''}${field}`)
  const val = defaultForDoc(d || { type: 'string' })
  if (sec.prefix) setNestedField(sec.key, field, val)
  else setTopField(field, val)
  toast.success(`已添加字段 ${field}，记得保存`)
}

// -------- dynamic list/item ops --------
function listItemsFor(sel: any) {
  const sec = SECTION_TREE.find((x: any) => x.key === sel.section)
  if (!sec?.dynamic) return []
  const q = listQuery.value.trim().toLowerCase()
  return dynamicItems(sec).filter(
    (it: any) =>
      !q ||
      String(it.title).toLowerCase().includes(q) ||
      String(it.summary).toLowerCase().includes(q),
  )
}

function itemObject(sel: any) {
  if (sel.kind !== 'item') return null
  const v = data.value?.[sel.key]
  if (sel.key === 'proxy-providers') {
    return v && typeof v === 'object' ? (v[sel.itemKey] ?? null) : null
  }
  return Array.isArray(v) && sel.index != null ? (v[sel.index] ?? null) : null
}

function itemBasePath(sel: any) {
  if (sel.key === 'proxy-providers') return 'proxy-providers[]'
  if (sel.key === 'proxies') return 'proxies[]'
  if (sel.key === 'proxy-groups') return 'proxy-groups[]'
  if (sel.key === 'listeners') return 'listeners[]'
  if (sel.key === 'rule-providers') return 'rule-providers[]'
  return `${sel.key}[]`
}

function updateItemObject(sel: any, next: any) {
  const v = data.value?.[sel.key]
  if (sel.key === 'proxy-providers' || sel.key === 'rule-providers') {
    const map = { ...(v || {}) }
    const oldKey = sel.itemKey
    const newName = sel.key === 'proxy-providers' ? next?.name : oldKey
    if (oldKey && newName && newName !== oldKey && !(newName in map)) {
      const rebuilt: Record<string, any> = {}
      for (const k of Object.keys(map)) {
        rebuilt[k === oldKey ? newName : k] = k === oldKey ? next : map[k]
      }
      updateData({ ...data.value, [sel.key]: rebuilt })
      selection.value = { ...sel, itemKey: newName }
      return
    }
    map[oldKey] = next
    updateData({ ...data.value, [sel.key]: map })
    return
  }
  const arr = [...(v || [])]
  arr[sel.index] = next
  updateData({ ...data.value, [sel.key]: arr })
}

function setItemField(sel: any, key: string, value: any) {
  const item = itemObject(sel)
  if (!item) return
  const next = { ...item, [key]: value }
  updateItemObject(sel, next)
}

function removeItemField(sel: any, key: string) {
  if (!confirm(`删除字段 ${key}？只影响当前草稿。`)) return
  const item = itemObject(sel)
  if (!item) return
  const next = { ...item }
  delete next[key]
  updateItemObject(sel, next)
}

function addItemFieldKnown(sel: any, d: any) {
  const key = d.path.split('.').pop()
  setItemField(sel, key, defaultForDoc(d))
}

function addItemCustomField(sel: any) {
  const key = prompt('输入要新增的字段名')
  if (!key?.trim()) return
  const clean = key.trim()
  const item = itemObject(sel) || {}
  if (clean in item) {
    alert('字段已存在')
    return
  }
  const raw = prompt(
    '输入初始值（留空=空字符串；true/false=布尔；数字=数字；[]/{}=容器）',
    '',
  )
  if (raw === null) return
  setItemField(sel, clean, parsePromptValue(raw))
}

function itemMissingDocs(sel: any) {
  const base = itemBasePath(sel)
  const prefix = `${base}.`
  const item = itemObject(sel) || {}
  const existing = new Set(Object.keys(item))
  return Object.values(docs.value || {}).filter((d: any) => {
    if (!d.path.startsWith(prefix)) return false
    const rest = d.path.slice(prefix.length)
    return (
      !!rest &&
      !rest.includes('.') &&
      !rest.includes('[') &&
      !existing.has(rest)
    )
  }) as any[]
}

function addDynamicItem() {
  const sel = selection.value
  if (sel.kind !== 'list') return
  const sec = SECTION_TREE.find((x: any) => x.key === sel.section)
  if (!sec?.dynamic) return
  if (sec.dynamic === 'proxy-providers') {
    const name = prompt('新提供商名称（例如 newairport）')
    if (!name?.trim()) return
    const key = name.trim()
    const map = { ...(data.value['proxy-providers'] || {}) }
    if (key in map) {
      alert('提供商名称已存在')
      return
    }
    map[key] = clone(
      arrayTemplates.value['proxy-providers'] || {
        type: 'http',
        url: '',
        path: `./proxy_providers/${key}.yaml`,
        interval: 3600,
      },
    )
    updateData({ ...data.value, 'proxy-providers': map })
    selectDynamicItem(sec, { key, title: key })
    return
  }
  const tpl = clone(arrayTemplates.value[sec.dynamic] || {})
  if (sec.dynamic === 'proxy-groups' && !tpl.name) tpl.name = `新策略组`
  if (sec.dynamic === 'listeners' && tpl.port)
    tpl.port = 30000 + (data.value.listeners?.length || 0)
  const arr = [...(data.value[sec.dynamic] || []), tpl]
  updateData({ ...data.value, [sec.dynamic]: arr })
  selectDynamicItem(sec, {
    index: arr.length - 1,
    title: tpl.name || `#${arr.length}`,
  })
}

function removeDynamicItem(item: any) {
  const sel = selection.value
  if (sel.kind !== 'list' && sel.kind !== 'item') return
  const sec = SECTION_TREE.find((x: any) => x.key === sel.section)
  if (!sec?.dynamic) return
  if (!confirm(`删除 ${item.title}？只影响当前草稿，可回退版本。`)) return
  if (sec.dynamic === 'proxy-providers') {
    const map = { ...(data.value['proxy-providers'] || {}) }
    delete map[item.key]
    updateData({ ...data.value, 'proxy-providers': map })
  } else {
    const arr = [...(data.value[sec.dynamic] || [])]
    arr.splice(item.index, 1)
    updateData({ ...data.value, [sec.dynamic]: arr })
  }
  if (sel.kind === 'item') selectDynamicList(sec)
}

function moveDynamicItem(index: number, delta: number) {
  const sel = selection.value
  if (sel.kind !== 'list' && sel.kind !== 'item') return
  const sec = SECTION_TREE.find((x: any) => x.key === sel.section)
  if (!sec?.dynamic || sec.dynamic === 'proxy-providers') return
  const arr = [...(data.value[sec.dynamic] || [])]
  const target = index + delta
  if (target < 0 || target >= arr.length) return
  const tmp = arr[index]
  arr[index] = arr[target]
  arr[target] = tmp
  updateData({ ...data.value, [sec.dynamic]: arr })
  if (sel.kind === 'item') {
    selection.value = { ...sel, index: target }
  }
}

function duplicateDynamicItem(index: number) {
  const sel = selection.value
  if (sel.kind !== 'list' && sel.kind !== 'item') return
  const sec = SECTION_TREE.find((x: any) => x.key === sel.section)
  if (!sec?.dynamic || sec.dynamic === 'proxy-providers') return
  const arr = [...(data.value[sec.dynamic] || [])]
  const copy = clone(arr[index])
  if (copy && typeof copy === 'object' && copy.name)
    copy.name = `${copy.name} 副本`
  arr.splice(index + 1, 0, copy)
  updateData({ ...data.value, [sec.dynamic]: arr })
}

// -------- rules ops --------
const filteredRules = computed(() => {
  const arr = data.value?.rules || []
  const q = listQuery.value.trim().toLowerCase()
  return (Array.isArray(arr) ? arr : [])
    .map((rule: any, idx: number) => ({ rule, idx }))
    .filter((x: any) => !q || String(x.rule).toLowerCase().includes(q))
})

const visibleRules = computed(() => {
  if (listLimit.value >= filteredRules.value.length) return filteredRules.value
  return filteredRules.value.slice(0, listLimit.value)
})

function onRuleInput(idx: number, event: Event) {
  updateRule(idx, (event.target as HTMLInputElement).value)
}

function updateRule(idx: number, value: string) {
  const arr = [...(data.value.rules || [])]
  arr[idx] = value
  updateData({ ...data.value, rules: arr })
}

function moveRule(idx: number, delta: number) {
  const arr = [...(data.value.rules || [])]
  const target = idx + delta
  if (target < 0 || target >= arr.length) return
  const tmp = arr[idx]
  arr[idx] = arr[target]
  arr[target] = tmp
  updateData({ ...data.value, rules: arr })
}

function deleteRule(idx: number) {
  if (!confirm(`删除第 ${idx + 1} 条规则？只影响当前草稿。`)) return
  const arr = [...(data.value.rules || [])]
  arr.splice(idx, 1)
  updateData({ ...data.value, rules: arr })
}

function addRule() {
  const text = prompt(
    '输入新规则（例如 DOMAIN-SUFFIX,example.com,DIRECT）',
    'MATCH,DIRECT',
  )
  if (!text?.trim()) return
  const arr = [...(data.value.rules || []), text.trim()]
  updateData({ ...data.value, rules: arr })
}

const ruleProviderRows = computed(() => {
  const map = data.value?.['rule-providers'] || {}
  const q = listQuery.value.trim().toLowerCase()
  return Object.keys(map)
    .map((name) => ({ name, item: map[name] }))
    .filter(
      (x: any) =>
        !q ||
        x.name.toLowerCase().includes(q) ||
        String(x.item?.path || '')
          .toLowerCase()
          .includes(q),
    )
})

function selectRuleProvider(name: string) {
  selection.value = {
    kind: 'item',
    section: 'rules',
    key: 'rule-providers',
    itemKey: name,
  }
  viewTab.value = 'edit'
}

function addRuleProvider() {
  const name = prompt('新规则集名称（例如 geosite-example）')
  if (!name?.trim()) return
  const key = name.trim()
  const map = { ...(data.value['rule-providers'] || {}) }
  if (key in map) {
    alert('规则集名称已存在')
    return
  }
  map[key] = clone(
    arrayTemplates.value['rule-providers'] || {
      type: 'file',
      behavior: 'domain',
      format: 'mrs',
      path: `./rules/${key}.mrs`,
    },
  )
  updateData({ ...data.value, 'rule-providers': map })
  selectRuleProvider(key)
}

function deleteRuleProvider(name: string) {
  if (
    !confirm(`删除规则集 ${name}？只影响当前草稿；引用它的规则需要同步修改。`)
  )
    return
  const map = { ...(data.value['rule-providers'] || {}) }
  delete map[name]
  updateData({ ...data.value, 'rule-providers': map })
  if (selection.value.kind === 'item' && selection.value.itemKey === name) {
    selectSimple('rule-providers')
  }
}

// -------- other ops --------
const otherKeys = computed(() =>
  Object.keys(data.value || {}).filter((k) => !allSectionKeys.value.has(k)),
)

const otherMissingDocs = computed(() => {
  const existing = new Set(Object.keys(data.value || {}))
  return Object.values(docs.value || {}).filter((d: any) => {
    if (existing.has(d.path)) return false
    if (d.path.includes('.') || d.path.includes('[')) return false
    return !allSectionKeys.value.has(d.path)
  }) as any[]
})

function addTopDocField(d: any) {
  updateData({ ...data.value, [d.path]: defaultForDoc(d) })
  toast.success(`已添加 ${d.label}（${d.path}）`)
}

function onAddOtherField(event: Event) {
  const el = event.target as HTMLSelectElement
  const d = otherMissingDocs.value.find((x: any) => x.path === el.value)
  if (d) addTopDocField(d)
  el.value = ''
}

function addCustomTopField() {
  const key = prompt('输入顶级字段名（例如 hosts / ntp / tun）')
  if (!key?.trim()) return
  const clean = key.trim()
  if (clean in data.value) {
    alert('字段已存在')
    return
  }
  const raw = prompt(
    '输入初始值（留空=空字符串；true/false=布尔；数字=数字；[]/{}=容器）',
    '',
  )
  if (raw === null) return
  updateData({ ...data.value, [clean]: parsePromptValue(raw) })
}

// -------- profile / version / workdraft --------
async function refreshOverview() {
  loading.value = true
  try {
    const res = await api('/api/config-center/overview')
    overview.value = res
    profiles.value = res.profiles || []
    const schema = res.schema || {}
    docs.value = schema.fields || {}
    sections.value = schema.sections || []
    arrayTemplates.value = schema.array_templates || {}
    if (!targetPath.value) targetPath.value = res.active_path || ''
    if (!importPath.value) importPath.value = res.active_path || ''
  } catch (e: any) {
    error.value = String(e?.message || e)
  } finally {
    loading.value = false
  }
}

function stopAutosave() {
  if (autosaveTimer) {
    clearTimeout(autosaveTimer)
    autosaveTimer = null
  }
}

function scheduleAutosave() {
  if (!current.value || !dirty.value) return
  stopAutosave()
  autosaveTimer = setTimeout(async () => {
    if (!current.value || !dirty.value || autosaveInFlight) return
    autosaveInFlight = true
    try {
      const res = await api('/api/config-center/workdraft', {
        method: 'POST',
        body: JSON.stringify({
          profile_id: current.value.profileId,
          version: current.value.version?.version,
          data: data.value,
        }),
      })
      autoSavedAt.value = res.ts || Math.floor(Date.now() / 1000)
    } catch {
      // autosave is best-effort; keep editing
    } finally {
      autosaveInFlight = false
    }
  }, 1500)
}

watch(
  data,
  () => {
    if (dirty.value) scheduleAutosave()
  },
  { deep: true },
)

async function loadVersion(
  profileId: string,
  version?: number,
  skipPrompt = false,
) {
  if (
    dirty.value &&
    !confirm(
      '当前草稿有未保存修改（已尝试自动暂存），切换方案/版本会离开当前编辑，是否继续？',
    )
  ) {
    return
  }
  busy.value = 'load'
  try {
    const q = version
      ? `?id=${encodeURIComponent(profileId)}&version=${version}`
      : `?id=${encodeURIComponent(profileId)}`
    const res = await api(`/api/config-center/profile${q}`)
    current.value = {
      profileId,
      profile: res.profile,
      version: res.version,
      audit: res.audit,
    }
    baseData.value = clone(res.data || {})
    selectedVersion.value = res.version?.version || 1
    let initial = clone(res.data || {})
    let restored = false
    const wd = res.workdraft
    if (
      wd &&
      wd.data &&
      JSON.stringify(wd.data) !== JSON.stringify(res.data) &&
      !skipPrompt
    ) {
      if (
        confirm(
          `发现未保存的临时草稿（${fmtTime(wd.ts)}），是否恢复这些修改？\n\n取消 = 丢弃临时草稿，使用已保存版本。`,
        )
      ) {
        initial = clone(wd.data)
        restored = true
      } else {
        await api('/api/config-center/workdraft/discard', {
          method: 'POST',
          body: JSON.stringify({ profile_id: profileId }),
        })
      }
    }
    data.value = initial
    dirty.value = restored
    autoSavedAt.value = restored ? wd?.ts || 0 : 0
    validation.value = null
    diffResult.value = null
    applyResult.value = null
    pendingRestart.value = null
    viewTab.value = 'edit'
    const src = res.version?.source_path
    if (src && targetOptions.value.some((x) => x.path === src)) {
      targetPath.value = src
    }
    if (restored) {
      toast.info('已恢复未保存的临时草稿，可继续编辑或点“保存为新版本”')
    }
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

function onSelectProfile(event: Event) {
  const id = (event.target as HTMLSelectElement).value
  const p = profiles.value.find((x) => x.id === id)
  if (p) loadVersion(p.id, p.latest_version)
}

function onSelectVersion(event: Event) {
  const v = Number((event.target as HTMLSelectElement).value)
  if (current.value) loadVersion(current.value.profileId, v)
}

async function refreshProfilesOnly() {
  try {
    const res = await api('/api/config-center/overview')
    profiles.value = res.profiles || []
    overview.value = res
  } catch {
    // ignore refresh errors
  }
}

async function importFile() {
  if (!importPath.value) {
    toast.error('请先选择要导入的配置文件')
    return
  }
  busy.value = 'import'
  try {
    const res = await api('/api/config-center/import', {
      method: 'POST',
      body: JSON.stringify({ path: importPath.value }),
    })
    toast.success(`已导入为草稿：${res.profile?.name || ''}`)
    await refreshProfilesOnly()
    await loadVersion(res.profile.id, 1, true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

async function createBlank() {
  const name = prompt('新方案名称', '自定义配置方案')
  if (!name) return
  busy.value = 'create'
  try {
    const res = await api('/api/config-center/create', {
      method: 'POST',
      body: JSON.stringify({ name }),
    })
    toast.success('已创建空白方案')
    await refreshProfilesOnly()
    await loadVersion(res.profile.id, 1, true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

async function deleteProfile() {
  if (!current.value) return
  const name = currentProfile.value?.name || current.value.profileId
  if (
    !confirm(
      `删除方案“${name}”及其全部草稿版本/临时草稿？\n\n只删除配置中心里的草稿，不会删除或修改 /cus/mihomo 下任何真实配置文件。`,
    )
  ) {
    return
  }
  busy.value = 'delete'
  try {
    await api('/api/config-center/delete', {
      method: 'POST',
      body: JSON.stringify({ profile_id: current.value.profileId }),
    })
    toast.success('方案已删除')
    current.value = null
    data.value = {}
    baseData.value = {}
    dirty.value = false
    await refreshOverview()
    if (profiles.value.length) {
      const p = profiles.value[0]
      await loadVersion(p.id, p.latest_version, true)
    }
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

async function cleanupUnedited() {
  const n = uneditedCount.value
  if (!n) {
    toast.info('没有未编辑草稿需要清理')
    return
  }
  if (
    !confirm(
      `清理 ${n} 个从未编辑、也未应用过的草稿方案？\n\n只删除配置中心草稿，不影响真实配置文件和已编辑过的方案。`,
    )
  ) {
    return
  }
  busy.value = 'cleanup'
  try {
    const res = await api('/api/config-center/cleanup', {
      method: 'POST',
      body: JSON.stringify({}),
    })
    toast.success(`已清理 ${res.count} 个未编辑草稿`)
    const currentId = current.value?.profileId
    await refreshOverview()
    if (currentId && !profiles.value.some((p) => p.id === currentId)) {
      current.value = null
      data.value = {}
      if (profiles.value.length) {
        const p = profiles.value[0]
        await loadVersion(p.id, p.latest_version, true)
      }
    }
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

async function saveVersion(note?: string) {
  if (!current.value) return null
  busy.value = 'save'
  try {
    const res = await api('/api/config-center/save', {
      method: 'POST',
      body: JSON.stringify({
        profile_id: current.value.profileId,
        data: data.value,
        note: note || saveNote.value || '编辑保存',
      }),
    })
    stopAutosave()
    current.value.version = res.version
    current.value.profile = res.profile
    baseData.value = clone(res.data || data.value)
    data.value = clone(res.data || data.value)
    dirty.value = false
    autoSavedAt.value = 0
    saveNote.value = ''
    await refreshProfilesOnly()
    try {
      const prof = await api(
        `/api/config-center/profile?id=${encodeURIComponent(current.value.profileId)}&version=${res.version.version}`,
      )
      current.value.audit = prof.audit
    } catch {
      // ignore
    }
    toast.success(`已保存为 v${res.version.version}`)
    return res.version.version
  } catch (e: any) {
    toast.error(String(e?.message || e))
    return null
  } finally {
    busy.value = ''
  }
}

async function discardChanges() {
  if (!current.value) return
  if (!dirty.value && !autoSavedAt.value) return
  if (!confirm('放弃当前未保存的修改并恢复为选中版本？')) return
  stopAutosave()
  try {
    await api('/api/config-center/workdraft/discard', {
      method: 'POST',
      body: JSON.stringify({ profile_id: current.value.profileId }),
    })
  } catch {
    // ignore
  }
  dirty.value = false
  autoSavedAt.value = 0
  await loadVersion(
    current.value.profileId,
    current.value.version?.version,
    true,
  )
}

async function ensureSaved() {
  if (!current.value) return null
  if (dirty.value) return await saveVersion('应用前自动保存')
  return current.value.version?.version
}

async function validateCurrent() {
  if (!current.value) return
  busy.value = 'validate'
  try {
    const res = await api('/api/config-center/validate', {
      method: 'POST',
      body: JSON.stringify({
        profile_id: current.value.profileId,
        version: current.value.version?.version,
        data: data.value,
        target_path: targetPath.value,
        run_kernel: true,
      }),
    })
    validation.value = res
    viewTab.value = 'validate'
    if (res.ok) toast.success('校验通过')
    else toast.error('校验未通过，请查看校验结果')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

async function compare(mode: 'active' | 'prev') {
  if (!current.value) return
  const ver = await ensureSaved()
  if (!ver) return
  busy.value = 'diff'
  try {
    let url = `/api/config-center/diff?id=${encodeURIComponent(current.value.profileId)}&version=${ver}&against=`
    url +=
      mode === 'active'
        ? 'active'
        : `version&against_version=${Math.max(1, ver - 1)}`
    diffResult.value = await api(url)
    viewTab.value = 'diff'
    if (!diffResult.value.changes?.length) toast.success('没有差异')
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

async function applyConfig(force = false, restart = false) {
  if (!current.value) return
  const ver = await ensureSaved()
  if (!ver) return
  if (!targetPath.value) {
    toast.error('请选择目标文件')
    return
  }
  busy.value = 'apply'
  try {
    const url = restart
      ? '/api/config-center/apply-restart'
      : '/api/config-center/apply'
    const res = await api(url, {
      method: 'POST',
      body: JSON.stringify({
        profile_id: current.value.profileId,
        version: ver,
        target_path: targetPath.value,
        force,
        note: saveNote.value || '',
      }),
    })
    applyResult.value = res
    viewTab.value = 'apply'
    if (res.validation) validation.value = res.validation
    if (!res.ok && res.status === 'restart_required') {
      pendingRestart.value = res
      toast.warning('包含需要重启的字段，已禁止自动生效')
      return
    }
    if (!res.ok && res.status === 'conflict' && !force) {
      const ok = confirm(
        `${res.message}\n\n目标文件：${targetPath.value}\n确认覆盖目标文件吗？`,
      )
      if (ok) {
        busy.value = ''
        await applyConfig(true, restart)
      }
      return
    }
    if (!res.ok) {
      toast.error(res.message || '应用失败')
      return
    }
    pendingRestart.value = null
    toast.success(res.message || '应用成功')
    window.dispatchEvent(new CustomEvent('router-ui-settings-updated'))
    await refreshProfilesOnly()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

async function restartAndApply() {
  if (!pendingRestart.value) return
  const ok = confirm(
    '即将执行“重启 mihomo 并应用”。\n\n重启内核会让代理连接短暂中断（通常几秒），可能影响当前上网；如果新配置启动失败会自动回滚并重启旧配置。\n\n确认继续吗？',
  )
  if (!ok) return
  await applyConfig(true, true)
}

async function restoreVersion() {
  if (!current.value) return
  const v = selectedVersion.value
  if (
    !confirm(
      `以 v${v} 的内容恢复为新版本？会生成一个新版本号，不会删除历史，也不会直接改路由器配置。`,
    )
  ) {
    return
  }
  busy.value = 'restore'
  try {
    const res = await api('/api/config-center/restore', {
      method: 'POST',
      body: JSON.stringify({
        profile_id: current.value.profileId,
        version: v,
        note: `恢复自 v${v}`,
      }),
    })
    toast.success(`已生成恢复版本 v${res.version.version}`)
    await refreshProfilesOnly()
    await loadVersion(current.value.profileId, res.version.version, true)
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    busy.value = ''
  }
}

function exportYaml(includeSecrets = false) {
  if (!current.value) return
  if (includeSecrets && !secretExportAllowed.value) {
    toast.error(
      '含凭据导出只允许在路由器本机（127.0.0.1:51890）执行；如需内网导出，请在“设置 → 访问控制”开启“允许内网导出密钥”',
    )
    return
  }
  if (
    includeSecrets &&
    !confirm('包含明文密码/订阅链接等凭据，确认导出吗？请妥善保管导出的文件。')
  ) {
    return
  }
  const ver = current.value.version?.version
  const url = `${agentBase.value}/api/config-center/export?id=${encodeURIComponent(current.value.profileId)}${
    ver ? `&version=${ver}` : ''
  }${includeSecrets ? '&secrets=1' : ''}`
  window.open(url, '_blank')
}

// -------- right panel calculations --------
const currentSec = computed<any>(() => {
  const s = selection.value
  if (s.kind === 'rule-providers')
    return SECTION_TREE.find((x) => x.key === 'rules')
  if (s.kind === 'item' && s.key === 'rule-providers')
    return SECTION_TREE.find((x) => x.key === 'rules')
  if (s.kind === 'rules' || s.kind === 'sub-rules')
    return SECTION_TREE.find((x) => x.key === 'rules')
  if (s.kind === 'other') return SECTION_TREE.find((x) => x.key === 'other')
  return SECTION_TREE.find((x) => x.key === s.section) || SECTION_TREE[0]
})

const currentSub = computed(() => {
  const s = selection.value
  if (s.kind !== 'sub') return null
  return (currentSec.value.subs || []).find((x: any) => x.key === s.sub) || null
})

const breadcrumb = computed(() => {
  const s = selection.value
  if (s.kind === 'sub') {
    const sub = currentSub.value
    return `${currentSec.value.title} › ${sub?.title || ''}`
  }
  if (s.kind === 'list') return `${currentSec.value.title} › 列表`
  if (s.kind === 'item') {
    const item = itemObject(s)
    return `${currentSec.value.title} › ${s.itemKey || item?.name || `#${(s.index ?? 0) + 1}`}`
  }
  if (s.kind === 'rules') return '规则与规则集 › 路由规则'
  if (s.kind === 'rule-providers') return '规则与规则集 › 规则集'
  if (s.kind === 'sub-rules') return '规则与规则集 › 子规则'
  return '其它 / 扩展字段'
})

function parentObjectForSub() {
  const sec = currentSec.value
  if (sec.prefix) {
    return data.value?.[sec.key] && typeof data.value[sec.key] === 'object'
      ? data.value[sec.key]
      : {}
  }
  return data.value || {}
}

const visibleSubFields = computed(() => {
  const sec = currentSec.value
  const sub = currentSub.value
  if (!sub) return []
  const parent = parentObjectForSub()
  const q = fieldQuery.value.trim().toLowerCase()
  return (sub.fields || [])
    .map((field: string) => {
      const path = `${sec.prefix || ''}${field}`
      const d = docForPath(path)
      return {
        field,
        path,
        label: d?.label || field,
        desc: d?.desc || '',
        exists: field in parent,
      }
    })
    .filter(
      (x: any) =>
        x.exists &&
        (!q ||
          x.field.toLowerCase().includes(q) ||
          x.label.toLowerCase().includes(q) ||
          x.desc.toLowerCase().includes(q)),
    )
})

const missingSubFields = computed(() => {
  const sec = currentSec.value
  const sub = currentSub.value
  if (!sub) return []
  const parent = parentObjectForSub()
  return (sub.fields || [])
    .filter((f: string) => !(f in parent))
    .map((field: string) => ({
      field,
      path: `${sec.prefix || ''}${field}`,
      doc: docForPath(`${sec.prefix || ''}${field}`),
    }))
    .filter((x: any) => x.doc)
})

function fieldValueFor(field: string) {
  const sec = currentSec.value
  if (sec.prefix) return (data.value[sec.key] || {})[field]
  return data.value[field]
}

function updateSubField(field: string, value: any) {
  const sec = currentSec.value
  if (sec.prefix) setNestedField(sec.key, field, value)
  else setTopField(field, value)
}

function onAddSubField(event: Event) {
  const el = event.target as HTMLSelectElement
  const rec = missingSubFields.value.find((x: any) => x.field === el.value)
  if (rec) addSubField(currentSec.value, rec.field)
  el.value = ''
}

const visibleListItems = computed(() => {
  const s = selection.value
  if (s.kind === 'rule-providers') {
    return ruleProviderRows.value.map((x) => ({
      key: x.name,
      index: undefined,
      title: x.name,
      summary: `${x.item?.type || '?'} · ${x.item?.behavior || '?'} · ${x.item?.format || '?'} · ${x.item?.path || ''}`,
      raw: x,
    }))
  }
  if (s.kind !== 'list') return []
  const items = listItemsFor(s)
  return items.slice(0, listLimit.value)
})

const totalListItems = computed(() => {
  const s = selection.value
  if (s.kind === 'rule-providers') return ruleProviderRows.value.length
  if (s.kind === 'list') return listItemsFor(s).length
  return 0
})

function onListSelect(item: any) {
  const s = selection.value
  if (s.kind === 'rule-providers') {
    selectRuleProvider(item.key)
    return
  }
  const sec = SECTION_TREE.find((x: any) => x.key === s.section)
  if (sec) selectDynamicItem(sec, item)
}

function backToList() {
  const s = selection.value
  if (s.kind === 'item' && s.key === 'rule-providers') {
    selectSimple('rule-providers')
    return
  }
  const sec = SECTION_TREE.find((x: any) => x.key === s.section)
  if (sec) selectDynamicList(sec)
}

function onRootItemField(sel: any, event: Event) {
  const el = event.target as HTMLSelectElement
  const d = itemMissingDocs(sel).find((x: any) => x.path === el.value)
  if (d) addItemFieldKnown(sel, d)
  el.value = ''
}

function errorLine(item: any) {
  return typeof item === 'string' ? item : String(item?.text || item)
}

function auditCount() {
  const a = validation.value?.audit || current.value?.audit
  return (
    (a?.removed_present?.length || 0) +
    (a?.deprecated_present?.length || 0) +
    (a?.available?.length || 0)
  )
}

function diffKindLabel(kind: string) {
  if (kind === 'added') return '新增'
  if (kind === 'removed') return '删除'
  return '修改'
}

function diffKindClass(kind: string) {
  if (kind === 'added') return 'badge-success'
  if (kind === 'removed') return 'badge-error'
  return 'badge-warning'
}

const currentAudit = computed(
  () => validation.value?.audit || current.value?.audit || null,
)

const selectedFileInfo = computed(() =>
  files.value.find((f) => f.path === importPath.value),
)

onMounted(async () => {
  try {
    const health = await api('/api/health')
    secretExportAllowed.value = health?.access?.secret_export !== false
  } catch {
    // 访问被拒时后端会返回 403，这里只是提前提示
  }
  await refreshOverview()
  if (profiles.value.length) {
    const p = profiles.value[0]
    await loadVersion(p.id, p.latest_version, true)
  }
})

onBeforeUnmount(() => {
  stopAutosave()
})
</script>

<template>
  <div class="flex min-w-0 flex-col gap-3 text-xs">
    <!-- Header / toolbar -->
    <div
      class="flex flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-3"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-sm font-medium">配置中心</span>
        <span class="badge badge-sm badge-info">内核 {{ kernelVersion }}</span>
        <span class="text-base-content/55">
          目录 <code>{{ configDir || '--' }}</code>
        </span>
        <span v-if="processInfo" class="hidden text-base-content/40 lg:inline">
          PID {{ processInfo.pid }} · {{ (processInfo.argv || []).join(' ') }}
        </span>
        <span v-if="dirty" class="badge badge-xs badge-warning">
          未保存修改
          <template v-if="autoSavedAt">
            · 已自动暂存 {{ fmtTime(autoSavedAt) }}</template
          >
        </span>
        <span v-else-if="current" class="badge badge-xs badge-success">
          已保存 v{{ current.version?.version }}
        </span>
        <button
          class="btn ml-auto btn-ghost btn-xs"
          :disabled="loading"
          @click="refreshOverview"
        >
          <IconRefresh
            class="h-3.5 w-3.5"
            :class="{ 'animate-spin': loading }"
          />
          刷新
        </button>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <label class="flex items-center gap-1">
          配置文件
          <select
            v-model="importPath"
            class="select-bordered select max-w-[16rem] select-xs"
          >
            <option v-for="f in files" :key="f.path" :value="f.path">
              {{ f.is_active ? '★ ' : '' }}{{ f.name }}（{{ kindLabel(f.kind)
              }}{{ f.same_as_active && !f.is_active ? '·同当前' : '' }}）
            </option>
          </select>
        </label>
        <button
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="importFile"
        >
          导入为草稿
        </button>
        <span v-if="selectedFileInfo" class="text-[10px] text-base-content/45">
          提供商 {{ selectedFileInfo.summary?.providers ?? 0 }} · 组
          {{ selectedFileInfo.summary?.groups ?? 0 }} · 规则
          {{ selectedFileInfo.summary?.rules ?? 0 }} · 入站
          {{ selectedFileInfo.summary?.listeners ?? 0 }}
        </span>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <label class="flex items-center gap-1">
          方案
          <select
            class="select-bordered select max-w-[16rem] select-xs"
            :value="current?.profileId || ''"
            :disabled="!profiles.length"
            @change="onSelectProfile"
          >
            <option v-if="!profiles.length" value="">（无草稿）</option>
            <option v-for="p in profiles" :key="p.id" :value="p.id">
              {{ p.name }} · v{{ p.latest_version
              }}{{ p.has_workdraft ? ' · 有临时草稿' : ''
              }}{{ p.unedited ? ' · 未编辑' : '' }}
            </option>
          </select>
        </label>
        <button
          class="btn btn-ghost btn-xs"
          :disabled="!!busy"
          @click="createBlank"
        >
          新建
        </button>
        <button
          class="btn btn-ghost text-error btn-xs"
          :disabled="!current || !!busy"
          @click="deleteProfile"
        >
          删除方案
        </button>
        <button
          class="btn btn-ghost btn-xs"
          :disabled="!!busy || !uneditedCount"
          @click="cleanupUnedited"
        >
          清理未编辑草稿{{ uneditedCount ? `(${uneditedCount})` : '' }}
        </button>
        <template v-if="current">
          <span class="mx-1 h-4 w-px bg-base-content/15" />
          <label class="flex items-center gap-1">
            版本
            <select
              class="select-bordered select select-xs"
              :value="selectedVersion"
              @change="onSelectVersion"
            >
              <option
                v-for="v in [...versions].reverse()"
                :key="v.version"
                :value="v.version"
              >
                v{{ v.version
                }}{{
                  v.version === currentProfile?.latest_version ? '（最新）' : ''
                }}
                · {{ v.note || '无备注' }}
              </option>
            </select>
          </label>
          <button
            class="btn btn-ghost btn-xs"
            :disabled="
              !!busy || selectedVersion === currentProfile?.latest_version
            "
            @click="restoreVersion"
          >
            恢复此版本
          </button>
          <input
            v-model="saveNote"
            class="input-bordered input w-40 input-xs"
            placeholder="版本备注（可选）"
          />
          <button
            class="btn btn-primary btn-xs"
            :disabled="!!busy"
            @click="saveVersion()"
          >
            {{ busy === 'save' ? '保存中…' : '保存为新版本' }}
          </button>
          <button
            class="btn btn-ghost btn-xs"
            :disabled="!dirty || !!busy"
            @click="discardChanges"
          >
            放弃修改
          </button>
        </template>
      </div>

      <div
        v-if="current"
        class="flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
      >
        <label class="flex items-center gap-1">
          目标
          <select
            v-model="targetPath"
            class="select-bordered select max-w-[20rem] select-xs"
          >
            <option
              v-for="opt in targetOptions"
              :key="opt.path"
              :value="opt.path"
            >
              {{ opt.label }}
            </option>
          </select>
        </label>
        <button
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="validateCurrent"
        >
          {{ busy === 'validate' ? '校验中…' : '校验' }}
        </button>
        <button
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="compare('active')"
        >
          对比当前生效
        </button>
        <button
          v-if="(current.version?.version || 1) > 1"
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="compare('prev')"
        >
          对比上一版
        </button>
        <button
          class="btn btn-success btn-xs"
          :disabled="!!busy"
          @click="applyConfig(false, false)"
        >
          {{
            targetPath === activePath
              ? '应用到当前生效（热重载）'
              : '写入目标方案文件'
          }}
        </button>
        <button
          v-if="pendingRestart"
          class="btn btn-error btn-xs"
          :disabled="!!busy"
          @click="restartAndApply"
        >
          重启 mihomo 并应用
        </button>
        <button class="btn btn-ghost btn-xs" @click="exportYaml(false)">
          导出脱敏 YAML
        </button>
        <button class="btn btn-ghost btn-xs" @click="exportYaml(true)">
          导出含凭据
        </button>
        <span class="text-[10px] text-base-content/40">
          保存版本/自动暂存都不会改真实配置；只有“应用/写入”才会写文件，写当前生效会热重载，需重启字段会拦截。
        </span>
      </div>
    </div>

    <div v-if="error" class="alert text-xs alert-error">
      <span>{{ error }}</span>
    </div>

    <div
      v-if="!current"
      class="rounded-2xl border border-base-content/10 bg-base-200 p-6 text-center text-base-content/55"
    >
      还没有草稿方案：在上方选择配置文件后点击“导入为草稿”，或点“新建”创建空白方案。
      <div class="mt-2 text-[11px] text-base-content/40">
        已识别 {{ files.length }} 个配置文件（当前生效
        {{ activePath || '--' }}），编辑只在草稿中进行。
      </div>
    </div>

    <div
      v-else
      class="grid min-w-0 grid-cols-1 items-start gap-3 lg:grid-cols-[15rem_minmax(0,1fr)]"
    >
      <!-- Left: directory -->
      <aside
        class="flex min-w-0 flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-2 lg:sticky lg:top-2 lg:max-h-[calc(100vh-5rem)] lg:overflow-y-auto"
      >
        <input
          v-model="dirQuery"
          class="input-bordered input w-full input-xs"
          placeholder="搜索目录 / 组 / 节点 / 字段名"
        />
        <div
          v-if="currentProfile"
          class="rounded-lg bg-base-100/40 px-2 py-1 text-[10px] text-base-content/50"
        >
          {{ currentProfile.name }} · v{{ current.version?.version }}
          <span v-if="dirty" class="text-warning"> · 未保存</span>
        </div>

        <nav class="flex flex-col gap-0.5">
          <div v-for="sec in visibleTree" :key="sec.key" class="min-w-0">
            <button
              class="flex w-full items-center gap-1 rounded-lg px-2 py-1.5 text-left hover:bg-base-100/60"
              :class="
                selection.kind !== 'sub' && selection.section === sec.key
                  ? 'bg-primary/10 font-medium text-primary'
                  : 'font-medium'
              "
              @click="toggleSection(sec.key)"
            >
              <span class="w-3 text-[10px] text-base-content/45">
                {{ sectionExpanded(sec.key) ? '▾' : '▸' }}
              </span>
              <span class="truncate">{{ sec.title }}</span>
              <span
                v-if="sec.dynamic"
                class="ml-auto badge badge-ghost badge-xs"
              >
                {{ dynamicItems(sec).length }}
              </span>
              <span
                v-else-if="sec.children"
                class="ml-auto badge badge-ghost badge-xs"
              >
                {{
                  (data.rules?.length || 0) +
                  Object.keys(data['rule-providers'] || {}).length
                }}
              </span>
              <span
                v-else-if="sec.other"
                class="ml-auto badge badge-ghost badge-xs"
              >
                {{ otherKeys.length }}
              </span>
              <span
                v-if="sectionChanged(sec)"
                class="h-1.5 w-1.5 rounded-full bg-warning"
                title="该分类有修改"
              />
            </button>

            <div
              v-if="sectionExpanded(sec.key)"
              class="ml-2 flex flex-col gap-0.5 border-l border-base-content/10 pl-1.5"
            >
              <!-- static subs -->
              <template v-if="sec.subs">
                <template v-for="sub in sec.subs" :key="sub.key">
                  <button
                    v-if="
                      !dirQuery.trim() ||
                      qmatch(sub.title) ||
                      subMatches(sec, sub)
                    "
                    class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                    :class="
                      isActive({ type: 'sub', section: sec.key, sub: sub.key })
                        ? 'bg-primary/15 font-medium text-primary'
                        : 'text-base-content/75'
                    "
                    @click="selectSub(sec, sub)"
                  >
                    <span class="truncate">{{ sub.title }}</span>
                    <span class="ml-auto badge badge-ghost badge-xs">
                      {{
                        (sub.fields || []).filter(
                          (f: string) =>
                            f in (sec.prefix ? data[sec.key] || {} : data),
                        ).length
                      }}
                    </span>
                  </button>
                </template>
              </template>

              <!-- dynamic list -->
              <template v-if="sec.dynamic">
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'list', section: sec.key })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectDynamicList(sec)"
                >
                  <span>全部列表</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ dynamicItems(sec).length }}
                  </span>
                </button>
                <template
                  v-for="item in dynamicItems(sec).filter((x: any) =>
                    qmatch(x.title),
                  )"
                  :key="`${sec.key}:${item.itemKey ?? item.key}:${item.index ?? ''}`"
                >
                  <button
                    class="flex w-full items-center gap-1 rounded-lg px-2 py-1 pl-4 text-left hover:bg-base-100/60"
                    :class="
                      isActive({
                        type: 'item',
                        section: sec.key,
                        itemKey: item.itemKey,
                        index: item.index,
                        key: item.key,
                      })
                        ? 'bg-primary/15 font-medium text-primary'
                        : 'text-base-content/65'
                    "
                    :title="`${item.title}${item.summary ? ` · ${item.summary}` : ''}`"
                    @click="selectDynamicItem(sec, item)"
                  >
                    <span class="truncate">{{ item.title }}</span>
                    <span
                      v-if="changedKeys.has(sec.dynamic)"
                      class="ml-auto h-1.5 w-1.5 shrink-0 rounded-full bg-warning/70"
                    />
                  </button>
                </template>
              </template>

              <!-- rules children -->
              <template v-if="sec.children">
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'rules' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('rules')"
                >
                  <span>路由规则</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ data.rules?.length || 0 }}
                  </span>
                </button>
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'rule-providers' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('rule-providers')"
                >
                  <span>规则集</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ Object.keys(data['rule-providers'] || {}).length }}
                  </span>
                </button>
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'sub-rules' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('sub-rules')"
                >
                  <span>子规则</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ Object.keys(data['sub-rules'] || {}).length }}
                  </span>
                </button>
              </template>

              <!-- other -->
              <template v-if="sec.other">
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'other' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('other')"
                >
                  <span>扩展字段与未归类段</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ otherKeys.length }}
                  </span>
                </button>
              </template>
            </div>
          </div>
        </nav>
      </aside>

      <!-- Right: detail + results -->
      <main class="flex min-w-0 flex-col gap-3">
        <!-- Result tabs -->
        <div
          class="flex flex-wrap items-center gap-1 rounded-2xl border border-base-content/10 bg-base-200 p-2"
        >
          <button
            class="btn btn-xs"
            :class="viewTab === 'edit' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'edit'"
          >
            编辑
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'validate' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'validate'"
          >
            校验
            <span
              v-if="validation"
              class="ml-1 badge badge-xs"
              :class="validation.ok ? 'badge-success' : 'badge-error'"
            >
              {{ validation.ok ? '通过' : validation.errors?.length || 0 }}
            </span>
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'diff' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'diff'"
          >
            差异
            <span v-if="diffResult" class="ml-1 badge badge-ghost badge-xs">
              {{ diffResult.changes?.length || 0 }}
            </span>
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'audit' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'audit'"
          >
            审计
            <span v-if="currentAudit" class="ml-1 badge badge-ghost badge-xs">
              {{ auditCount() }}
            </span>
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'apply' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'apply'"
          >
            应用结果
          </button>
          <label
            class="ml-auto flex cursor-pointer items-center gap-1 text-[11px] text-base-content/55"
          >
            <input
              v-model="showAllHelp"
              type="checkbox"
              class="checkbox checkbox-xs"
            />
            显示全部说明
          </label>
          <span class="truncate text-[11px] text-base-content/50">
            {{ breadcrumb }}
          </span>
        </div>

        <!-- Edit view -->
        <template v-if="viewTab === 'edit'">
          <!-- static sub fields -->
          <section
            v-if="selection.kind === 'sub'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">{{ breadcrumb }}</span>
              <span class="text-[11px] text-base-content/50">
                {{ visibleSubFields.length }} 个字段 · 字段说明点 ? 查看
              </span>
              <input
                v-model="fieldQuery"
                class="input-bordered input ml-auto w-44 input-xs"
                placeholder="筛选当前字段"
              />
            </div>
            <p
              v-if="currentSec.desc"
              class="mb-2 text-[11px] text-base-content/50"
            >
              {{ currentSec.desc }}
            </p>
            <div class="grid grid-cols-1 gap-1.5">
              <div
                v-for="f in visibleSubFields"
                :key="f.field"
                class="flex items-start gap-1"
              >
                <div class="min-w-0 flex-1">
                  <ConfigValueEditor
                    :model-value="fieldValueFor(f.field)"
                    :field-path="f.path"
                    :field-key="f.field"
                    :docs="docs"
                    :array-templates="arrayTemplates"
                    :depth="1"
                    :show-all-help="showAllHelp"
                    @update:model-value="(v) => updateSubField(f.field, v)"
                  />
                </div>
                <button
                  class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
                  title="删除该字段（只影响草稿）"
                  @click="removeSubField(currentSec, f.field)"
                >
                  移除
                </button>
              </div>
              <div
                v-if="!visibleSubFields.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                {{
                  fieldQuery
                    ? '没有匹配当前筛选的字段'
                    : '这个分组暂时没有已配置字段'
                }}
              </div>
            </div>
            <div
              class="mt-2 flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
            >
              <span class="text-[11px] text-base-content/45"
                >添加可选字段：</span
              >
              <select
                v-if="missingSubFields.length"
                class="select-bordered select w-64 max-w-full select-xs"
                value=""
                @change="onAddSubField"
              >
                <option value="">＋ 选择 1.19.33 支持的可选字段</option>
                <option
                  v-for="m in missingSubFields"
                  :key="m.field"
                  :value="m.field"
                >
                  {{ m.doc.label }}（{{ m.field }}）
                </option>
              </select>
              <span v-else class="text-[11px] text-base-content/35">
                该分组可选字段都已存在
              </span>
            </div>
          </section>

          <!-- dynamic list -->
          <section
            v-else-if="
              selection.kind === 'list' || selection.kind === 'rule-providers'
            "
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">{{ breadcrumb }}</span>
              <span class="badge badge-ghost badge-xs"
                >{{ totalListItems }} 项</span
              >
              <input
                v-model="listQuery"
                class="input-bordered input ml-auto w-44 input-xs"
                placeholder="搜索名称 / 摘要"
              />
              <button
                class="btn btn-primary btn-xs"
                @click="
                  selection.kind === 'rule-providers'
                    ? addRuleProvider()
                    : addDynamicItem()
                "
              >
                ＋ 新增
              </button>
            </div>
            <p
              v-if="currentSec.desc"
              class="mb-2 text-[11px] text-base-content/50"
            >
              {{ currentSec.desc }}
            </p>
            <div class="flex flex-col gap-1">
              <div
                v-for="item in visibleListItems"
                :key="`${item.key}:${item.index ?? ''}`"
                class="flex flex-wrap items-center gap-1 rounded-lg border border-base-content/10 bg-base-100/30 px-2 py-1"
              >
                <button
                  class="flex min-w-0 flex-1 items-center gap-2 text-left"
                  @click="onListSelect(item)"
                >
                  <span class="badge badge-ghost badge-xs"
                    >#{{ (item.index ?? 0) + 1 }}</span
                  >
                  <span class="truncate font-medium">{{ item.title }}</span>
                  <span
                    class="hidden truncate text-[11px] text-base-content/45 md:inline"
                  >
                    {{ item.summary }}
                  </span>
                </button>
                <div class="flex flex-wrap gap-0.5">
                  <button
                    v-if="
                      selection.kind !== 'rule-providers' &&
                      selection.section !== 'providers'
                    "
                    class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                    :disabled="(item.index ?? 0) === 0"
                    @click="moveDynamicItem(item.index, -1)"
                  >
                    上移
                  </button>
                  <button
                    v-if="
                      selection.kind !== 'rule-providers' &&
                      selection.section !== 'providers'
                    "
                    class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                    :disabled="(item.index ?? 0) === totalListItems - 1"
                    @click="moveDynamicItem(item.index, 1)"
                  >
                    下移
                  </button>
                  <button
                    v-if="
                      selection.kind !== 'rule-providers' &&
                      selection.section !== 'providers'
                    "
                    class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                    @click="duplicateDynamicItem(item.index)"
                  >
                    复制
                  </button>
                  <button
                    class="btn h-6 min-h-0 btn-ghost px-1 text-error btn-xs"
                    @click="
                      selection.kind === 'rule-providers'
                        ? deleteRuleProvider(item.key)
                        : removeDynamicItem(item)
                    "
                  >
                    删除
                  </button>
                </div>
              </div>
              <div
                v-if="!visibleListItems.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                没有匹配项
              </div>
              <div
                v-if="totalListItems > visibleListItems.length"
                class="text-center"
              >
                <button class="btn btn-ghost btn-xs" @click="listLimit += 20">
                  加载更多（还有
                  {{ totalListItems - visibleListItems.length }} 项）
                </button>
              </div>
            </div>
          </section>

          <!-- dynamic item detail -->
          <section
            v-else-if="selection.kind === 'item'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <button class="btn btn-ghost btn-xs" @click="backToList">
                ← 返回列表
              </button>
              <span class="text-sm font-medium">{{ breadcrumb }}</span>
              <span
                v-if="itemObject(selection)"
                class="badge badge-ghost badge-xs"
              >
                {{ itemSummaryFor(selection.key, itemObject(selection)) }}
              </span>
              <div class="ml-auto flex flex-wrap gap-1">
                <button
                  v-if="
                    selection.key !== 'proxy-providers' &&
                    selection.key !== 'rule-providers'
                  "
                  class="btn btn-ghost btn-xs"
                  :disabled="(selection.index ?? 0) === 0"
                  @click="moveDynamicItem(selection.index ?? 0, -1)"
                >
                  上移
                </button>
                <button
                  v-if="
                    selection.key !== 'proxy-providers' &&
                    selection.key !== 'rule-providers'
                  "
                  class="btn btn-ghost btn-xs"
                  :disabled="
                    (selection.index ?? 0) >=
                    (data[selection.key]?.length || 0) - 1
                  "
                  @click="moveDynamicItem(selection.index ?? 0, 1)"
                >
                  下移
                </button>
                <button
                  v-if="
                    selection.key !== 'proxy-providers' &&
                    selection.key !== 'rule-providers'
                  "
                  class="btn btn-ghost btn-xs"
                  @click="duplicateDynamicItem(selection.index ?? 0)"
                >
                  复制
                </button>
                <button
                  v-if="itemObject(selection)"
                  class="btn btn-ghost text-error btn-xs"
                  @click="
                    selection.key === 'rule-providers'
                      ? deleteRuleProvider(selection.itemKey)
                      : removeDynamicItem({
                          title:
                            itemObject(selection)?.name ||
                            selection.itemKey ||
                            '该项',
                          key: selection.itemKey,
                          index: selection.index,
                        })
                  "
                >
                  删除该项
                </button>
              </div>
            </div>

            <div v-if="itemObject(selection)" class="grid grid-cols-1 gap-1.5">
              <div
                v-for="(val, key) in itemObject(selection)"
                :key="String(key)"
                class="flex items-start gap-1"
              >
                <div class="min-w-0 flex-1">
                  <ConfigValueEditor
                    :model-value="val"
                    :field-path="`${itemBasePath(selection)}.${String(key)}`"
                    :field-key="String(key)"
                    :docs="docs"
                    :array-templates="arrayTemplates"
                    :depth="1"
                    :show-all-help="showAllHelp"
                    @update:model-value="
                      (v) => setItemField(selection, String(key), v)
                    "
                  />
                </div>
                <button
                  class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
                  title="删除字段（只影响草稿）"
                  @click="removeItemField(selection, String(key))"
                >
                  移除
                </button>
              </div>
              <div
                class="mt-1 flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
              >
                <select
                  v-if="itemMissingDocs(selection).length"
                  class="select-bordered select w-60 max-w-full select-xs"
                  value=""
                  @change="(e) => onRootItemField(selection, e)"
                >
                  <option value="">＋ 添加字段（含可选字段）</option>
                  <option
                    v-for="d in itemMissingDocs(selection)"
                    :key="d.path"
                    :value="d.path"
                  >
                    {{ d.label }}（{{ d.path }}）
                  </option>
                </select>
                <button
                  class="btn btn-ghost btn-xs"
                  @click="addItemCustomField(selection)"
                >
                  ＋ 自定义字段
                </button>
              </div>
            </div>
            <div v-else class="text-base-content/45">该条目为空或不存在</div>
          </section>

          <!-- rules list -->
          <section
            v-else-if="selection.kind === 'rules'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">路由规则</span>
              <span class="badge badge-ghost badge-xs"
                >{{ data.rules?.length || 0 }} 条</span
              >
              <input
                v-model="listQuery"
                class="input-bordered input ml-auto w-48 input-xs"
                placeholder="搜索规则内容"
              />
              <button class="btn btn-primary btn-xs" @click="addRule">
                ＋ 新增规则
              </button>
            </div>
            <p class="mb-2 text-[11px] text-base-content/50">
              从上到下匹配，第一条命中生效；可上移/下移调整顺序。输入框直接编辑规则文本，只影响当前草稿。
            </p>
            <div class="flex flex-col gap-1">
              <div
                v-for="row in visibleRules"
                :key="row.idx"
                class="flex flex-wrap items-center gap-1 rounded-lg border border-base-content/10 bg-base-100/30 px-2 py-1"
              >
                <span class="w-8 text-[10px] text-base-content/40"
                  >#{{ row.idx + 1 }}</span
                >
                <input
                  type="text"
                  class="input-bordered input min-w-0 flex-1 font-mono input-xs"
                  :value="row.rule"
                  @input="onRuleInput(row.idx, $event)"
                />
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                  :disabled="row.idx === 0"
                  @click="moveRule(row.idx, -1)"
                >
                  上移
                </button>
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                  :disabled="row.idx === (data.rules?.length || 0) - 1"
                  @click="moveRule(row.idx, 1)"
                >
                  下移
                </button>
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 text-error btn-xs"
                  @click="deleteRule(row.idx)"
                >
                  删除
                </button>
              </div>
              <div
                v-if="!visibleRules.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                没有匹配规则
              </div>
              <div
                v-if="filteredRules.length > visibleRules.length"
                class="text-center"
              >
                <button class="btn btn-ghost btn-xs" @click="listLimit += 15">
                  加载更多（还有
                  {{ filteredRules.length - visibleRules.length }} 条）
                </button>
              </div>
            </div>
          </section>

          <!-- sub-rules -->
          <section
            v-else-if="selection.kind === 'sub-rules'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 text-sm font-medium">子规则</div>
            <p class="mb-2 text-[11px] text-base-content/50">
              子规则默认折叠；展开后可编辑/添加子规则块。
            </p>
            <ConfigValueEditor
              :model-value="data['sub-rules'] || {}"
              field-path="sub-rules"
              field-key="sub-rules"
              :docs="docs"
              :array-templates="arrayTemplates"
              :depth="1"
              :show-all-help="showAllHelp"
              @update:model-value="(v) => setTopField('sub-rules', v)"
            />
          </section>

          <!-- other / extension -->
          <section
            v-else-if="selection.kind === 'other'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">其它 / 扩展字段</span>
              <span class="badge badge-ghost badge-xs"
                >{{ otherKeys.length }} 项</span
              >
            </div>
            <p class="mb-2 text-[11px] text-base-content/50">
              未归类的顶级字段（如 hosts/ntp/tun/experimental
              或自定义字段）；未知字段会原样保留。
            </p>
            <div class="grid grid-cols-1 gap-1.5">
              <div
                v-for="k in otherKeys"
                :key="k"
                class="flex items-start gap-1"
              >
                <div class="min-w-0 flex-1">
                  <ConfigValueEditor
                    :model-value="data[k]"
                    :field-path="k"
                    :field-key="k"
                    :docs="docs"
                    :array-templates="arrayTemplates"
                    :depth="1"
                    :show-all-help="showAllHelp"
                    @update:model-value="(v) => setTopField(k, v)"
                  />
                </div>
                <button
                  class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
                  @click="removeSubField({ key: 'other', prefix: '' }, k)"
                >
                  移除
                </button>
              </div>
              <div
                v-if="!otherKeys.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                没有未归类的顶级字段
              </div>
            </div>
            <div
              class="mt-2 flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
            >
              <select
                v-if="otherMissingDocs.length"
                class="select-bordered select w-64 max-w-full select-xs"
                value=""
                @change="onAddOtherField"
              >
                <option value="">＋ 添加 1.19.33 支持的顶级字段</option>
                <option
                  v-for="d in otherMissingDocs"
                  :key="d.path"
                  :value="d.path"
                >
                  {{ d.label }}（{{ d.path }}）
                </option>
              </select>
              <button class="btn btn-ghost btn-xs" @click="addCustomTopField">
                ＋ 自定义顶级字段
              </button>
            </div>
          </section>
        </template>

        <!-- Validate result -->
        <section
          v-else-if="viewTab === 'validate'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!validation" class="text-base-content/45">
            还没有校验结果：点击顶部“校验”按钮运行（会调用真实 mihomo -t）。
          </div>
          <template v-else>
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">校验结果</span>
              <span
                class="badge badge-xs"
                :class="validation.ok ? 'badge-success' : 'badge-error'"
              >
                {{ validation.ok ? '通过' : '未通过' }}
              </span>
              <span class="badge badge-ghost badge-xs">
                内核测试：{{
                  validation.kernel_test?.skipped
                    ? '跳过'
                    : validation.kernel_test?.ok
                      ? '通过'
                      : '失败'
                }}
              </span>
              <button
                class="btn ml-auto btn-ghost btn-xs"
                @click="viewTab = 'edit'"
              >
                返回编辑
              </button>
            </div>
            <div
              v-if="validation.errors?.length"
              class="mb-2 rounded-xl border border-error/40 bg-error/5 p-2"
            >
              <div class="font-medium text-error">错误（必须修复）</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="(e, i) in validation.errors" :key="i">
                  {{ errorLine(e) }}
                </li>
              </ul>
            </div>
            <div
              v-if="validation.warnings?.length"
              class="mb-2 rounded-xl border border-warning/40 bg-warning/5 p-2"
            >
              <div class="font-medium text-warning">警告（建议检查）</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="(w, i) in validation.warnings" :key="i">
                  {{ errorLine(w) }}
                </li>
              </ul>
            </div>
            <div
              v-if="validation.restart_required?.length"
              class="mb-2 rounded-xl border border-error/40 bg-error/5 p-2"
            >
              <div class="font-medium text-error">需要重启才能生效的字段</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="r in validation.restart_required" :key="r.key">
                  {{ r.label }}（{{ r.key }}）：{{ r.reason }}
                </li>
              </ul>
              <div class="mt-1 text-[11px] text-base-content/60">
                应用当前生效文件时会被拦截，需要点击顶部“重启 mihomo
                并应用”手动确认。
              </div>
            </div>
            <div
              v-if="validation.scheduler_impact?.length"
              class="mb-2 rounded-xl border border-warning/40 bg-warning/5 p-2"
            >
              <div class="font-medium text-warning">对智能调度的影响</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="(imp, i) in validation.scheduler_impact" :key="i">
                  {{ imp.text || imp }}
                </li>
              </ul>
            </div>
            <div
              v-if="
                !validation.errors?.length &&
                !validation.warnings?.length &&
                !validation.restart_required?.length
              "
              class="mb-2 rounded-xl border border-success/40 bg-success/5 p-2 text-success"
            >
              没有错误、警告或需重启字段。
            </div>
            <details v-if="validation.kernel_test?.output" class="text-[11px]">
              <summary class="cursor-pointer text-base-content/60">
                内核校验输出（mihomo -t）
              </summary>
              <pre
                class="mt-1 max-h-56 overflow-auto rounded-lg bg-base-100/60 p-2 text-[10px] whitespace-pre-wrap"
                >{{ validation.kernel_test.output }}</pre>
            </details>
          </template>
        </section>

        <!-- Diff -->
        <section
          v-else-if="viewTab === 'diff'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!diffResult" class="text-base-content/45">
            还没有差异结果：点击顶部“对比当前生效”或“对比上一版”。
          </div>
          <template v-else>
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">结构化差异</span>
              <span class="text-base-content/50"
                >对比对象：{{ diffResult.against_label }}</span
              >
              <span class="badge badge-ghost badge-xs"
                >{{ diffResult.changes?.length || 0 }} 处</span
              >
              <button
                class="btn ml-auto btn-ghost btn-xs"
                @click="viewTab = 'edit'"
              >
                返回编辑
              </button>
            </div>
            <div
              v-if="!diffResult.changes?.length"
              class="text-base-content/50"
            >
              没有差异。
            </div>
            <div
              v-else
              class="max-h-96 overflow-auto rounded-xl border border-base-content/10 bg-base-100/30"
            >
              <table class="table table-xs">
                <thead>
                  <tr>
                    <th>类型</th>
                    <th>字段 / 条目</th>
                    <th>原值</th>
                    <th>新值</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(c, i) in diffResult.changes" :key="i">
                    <td>
                      <span
                        class="badge badge-xs"
                        :class="diffKindClass(c.kind)"
                      >
                        {{ diffKindLabel(c.kind) }}
                      </span>
                    </td>
                    <td class="break-all">{{ c.path }}</td>
                    <td class="max-w-[16rem] break-all whitespace-pre-wrap">
                      {{ c.before ?? '—' }}
                    </td>
                    <td class="max-w-[16rem] break-all whitespace-pre-wrap">
                      {{ c.after ?? '—' }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </section>

        <!-- Audit -->
        <section
          v-else-if="viewTab === 'audit'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!currentAudit" class="text-base-content/45">
            正在加载审计信息…
          </div>
          <template v-else>
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">字段审计</span>
              <span class="badge badge-xs badge-info"
                >内核 {{ currentAudit.kernel_version || kernelVersion }}</span
              >
              <span class="text-base-content/50"
                >当前配置字段 {{ currentAudit.present_count }} 项</span
              >
              <button
                class="btn ml-auto btn-ghost btn-xs"
                @click="viewTab = 'edit'"
              >
                返回编辑
              </button>
            </div>
            <div
              v-if="currentAudit.removed_present?.length"
              class="mb-2 rounded-xl border border-error/40 bg-error/5 p-2 text-error"
            >
              已移除字段（校验会拦截）：
              <span
                v-for="r in currentAudit.removed_present"
                :key="r.path"
                class="mr-2"
              >
                {{ r.path }} → {{ r.replacement || '请删除' }}
              </span>
            </div>
            <div
              v-if="currentAudit.deprecated_present?.length"
              class="mb-2 rounded-xl border border-warning/40 bg-warning/5 p-2 text-warning"
            >
              旧字段：
              <span
                v-for="r in currentAudit.deprecated_present"
                :key="r.path"
                class="mr-2"
              >
                {{ r.path }}（{{ r.note }}）
              </span>
            </div>
            <div v-if="currentAudit.available?.length">
              <div class="mb-1 text-base-content/60">
                1.19.33 支持但当前未显式配置的可选字段（不必须，按需）：
              </div>
              <div class="grid grid-cols-1 gap-1 md:grid-cols-2">
                <div
                  v-for="a in currentAudit.available"
                  :key="a.path"
                  class="rounded border border-base-content/10 bg-base-100/30 p-1.5"
                >
                  <div class="flex flex-wrap items-center gap-1">
                    <span class="font-medium">{{ a.label }}</span>
                    <code class="text-[10px] text-base-content/45">{{
                      a.path
                    }}</code>
                    <span class="badge badge-ghost badge-xs">{{ a.type }}</span>
                    <span class="badge badge-ghost badge-xs">
                      {{ a.reload === 'restart' ? '需重启' : '热重载' }}
                    </span>
                  </div>
                  <div class="text-[10px] text-base-content/55">
                    {{ a.desc }}
                  </div>
                  <div v-if="a.effect" class="text-[10px] text-base-content/40">
                    影响：{{ a.effect }}
                  </div>
                </div>
              </div>
            </div>
            <div
              v-if="
                !currentAudit.removed_present?.length &&
                !currentAudit.deprecated_present?.length &&
                !currentAudit.available?.length
              "
              class="text-base-content/50"
            >
              没有发现废弃字段或待补充的可选字段。
            </div>
          </template>
        </section>

        <!-- Apply result -->
        <section
          v-else-if="viewTab === 'apply'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!applyResult" class="text-base-content/45">
            还没有应用记录：点击顶部“应用/热重载”或“写入目标方案文件”。
          </div>
          <template v-else>
            <div
              class="rounded-xl border p-3"
              :class="
                applyResult.ok
                  ? 'border-success/50 bg-success/5'
                  : 'border-error/50 bg-error/5'
              "
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium">应用结果</span>
                <span
                  class="badge badge-xs"
                  :class="applyResult.ok ? 'badge-success' : 'badge-error'"
                >
                  {{ applyResult.status || (applyResult.ok ? 'ok' : 'failed') }}
                </span>
                <span>{{ applyResult.message }}</span>
                <button
                  class="btn ml-auto btn-ghost btn-xs"
                  @click="viewTab = 'edit'"
                >
                  返回编辑
                </button>
              </div>
              <div class="mt-1 text-[11px] text-base-content/55">
                目标：{{ applyResult.target_path || targetPath }}
                <template v-if="applyResult.backup_path">
                  · 备份：{{ applyResult.backup_path }}</template
                >
                <template v-if="applyResult.is_active">
                  · 当前生效文件</template
                >
                <template v-if="applyResult.rolled_back"> · 已回滚</template>
              </div>
            </div>
            <div
              v-if="pendingRestart"
              class="mt-2 rounded-xl border border-error/50 bg-error/5 p-2 text-error"
            >
              {{ pendingRestart.message }}
              <ul class="mt-1 list-disc pl-4">
                <li
                  v-for="r in pendingRestart.restart_required || []"
                  :key="r.key"
                >
                  {{ r.label }}（{{ r.key }}）—— {{ r.reason }}
                </li>
              </ul>
              <button
                class="btn mt-2 btn-error btn-xs"
                :disabled="!!busy"
                @click="restartAndApply"
              >
                重启 mihomo 并应用
              </button>
            </div>
          </template>
        </section>
      </main>
    </div>
  </div>
</template>
