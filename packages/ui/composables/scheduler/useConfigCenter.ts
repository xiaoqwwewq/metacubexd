import type { Selection } from './configCenterSchema'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'
import { SECTION_TREE } from './configCenterSchema'
import {
  clone,
  defaultForDoc,
  fmtTime,
  parsePromptValue,
} from './configCenterUtils'

export function useConfigCenter() {
  const { api, agentBase } = useSchedulerApi()
  const secretExportAllowed = ref(true)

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
  const kernelVersion = computed(
    () => overview.value?.kernel?.version || '未知',
  )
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
      return (
        s.kind === 'sub' && s.section === node.section && s.sub === node.sub
      )
    if (node.type === 'list')
      return s.kind === 'list' && s.section === node.section
    if (node.type === 'item') {
      if (s.kind !== 'item' || s.section !== node.section) return false
      if (node.itemKey !== undefined) return s.itemKey === node.itemKey
      return s.index === node.index
    }
    return s.kind === node.type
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
    if (listLimit.value >= filteredRules.value.length)
      return filteredRules.value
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
      !confirm(
        '包含明文密码/订阅链接等凭据，确认导出吗？请妥善保管导出的文件。',
      )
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
    return (
      (currentSec.value.subs || []).find((x: any) => x.key === s.sub) || null
    )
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

  function auditCount() {
    const a = validation.value?.audit || current.value?.audit
    return (
      (a?.removed_present?.length || 0) +
      (a?.deprecated_present?.length || 0) +
      (a?.available?.length || 0)
    )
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

  return {
    loading,
    busy,
    error,
    profiles,
    docs,
    arrayTemplates,
    current,
    data,
    dirty,
    autoSavedAt,
    saveNote,
    targetPath,
    importPath,
    versions,
    selectedVersion,
    validation,
    diffResult,
    applyResult,
    pendingRestart,
    viewTab,
    selection,
    dirQuery,
    fieldQuery,
    showAllHelp,
    listQuery,
    listLimit,
    files,
    activePath,
    kernelVersion,
    processInfo,
    configDir,
    targetOptions,
    currentProfile,
    uneditedCount,
    dynamicItems,
    itemSummaryFor,
    qmatch,
    subMatches,
    visibleTree,
    sectionExpanded,
    toggleSection,
    selectSub,
    selectDynamicList,
    selectDynamicItem,
    selectSimple,
    isActive,
    changedKeys,
    sectionChanged,
    setTopField,
    removeSubField,
    itemObject,
    itemBasePath,
    setItemField,
    removeItemField,
    addItemCustomField,
    itemMissingDocs,
    addDynamicItem,
    removeDynamicItem,
    moveDynamicItem,
    duplicateDynamicItem,
    filteredRules,
    visibleRules,
    onRuleInput,
    moveRule,
    deleteRule,
    addRule,
    addRuleProvider,
    deleteRuleProvider,
    otherKeys,
    otherMissingDocs,
    onAddOtherField,
    addCustomTopField,
    refreshOverview,
    onSelectProfile,
    onSelectVersion,
    importFile,
    createBlank,
    deleteProfile,
    cleanupUnedited,
    saveVersion,
    discardChanges,
    validateCurrent,
    compare,
    applyConfig,
    restartAndApply,
    restoreVersion,
    exportYaml,
    currentSec,
    breadcrumb,
    visibleSubFields,
    missingSubFields,
    fieldValueFor,
    updateSubField,
    onAddSubField,
    visibleListItems,
    totalListItems,
    onListSelect,
    backToList,
    onRootItemField,
    auditCount,
    currentAudit,
    selectedFileInfo,
  }
}
