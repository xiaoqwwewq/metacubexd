<script setup lang="ts">
import { computed, ref } from 'vue'

defineOptions({ name: 'ConfigValueEditor' })

const props = defineProps<{
  modelValue: any
  fieldPath: string
  fieldKey: string
  docs: Record<string, any>
  arrayTemplates: Record<string, any>
  depth?: number
  showAllHelp?: boolean
}>()

const emit = defineEmits<{ 'update:modelValue': [value: any] }>()

const open = ref(false)
const helpOpen = ref(false)
const showAll = ref(false)
const itemOpen = ref<Record<number, boolean>>({})

const doc = computed(() => props.docs?.[props.fieldPath] || null)
const label = computed(() => doc.value?.label || props.fieldKey || '值')
const isSensitive = computed(
  () =>
    !!doc.value?.sensitive ||
    [
      'password',
      'uuid',
      'secret',
      'token',
      'private-key',
      'users',
      'authentication',
    ].includes(String(props.fieldKey || '').toLowerCase()),
)

function clone<T>(v: T): T {
  return v === undefined ? v : JSON.parse(JSON.stringify(v))
}

function update(v: any) {
  emit('update:modelValue', v)
}

function childPath(key: string) {
  return props.fieldPath ? `${props.fieldPath}.${key}` : key
}

const isObject = computed(
  () =>
    props.modelValue !== null &&
    typeof props.modelValue === 'object' &&
    !Array.isArray(props.modelValue),
)

const isArray = computed(() => Array.isArray(props.modelValue))

const isArrayOfObjects = computed(
  () =>
    isArray.value &&
    props.modelValue.length > 0 &&
    props.modelValue.every(
      (x: any) => x !== null && typeof x === 'object' && !Array.isArray(x),
    ),
)

const needsObjectArray = computed(() =>
  [
    'proxies',
    'proxy-groups',
    'listeners',
    'proxies[]',
    'proxy-groups[]',
    'listeners[]',
  ].includes(props.fieldPath),
)

const itemPath = computed(() => {
  if (props.fieldPath.endsWith('[]')) return props.fieldPath
  return `${props.fieldPath}[]`
})

function shortVal(v: any) {
  if (v === null) return 'null'
  if (Array.isArray(v)) return `[${v.length} 项]`
  if (typeof v === 'object') return `{${Object.keys(v).length} 字段}`
  const s = String(v)
  return s.length > 24 ? `${s.slice(0, 24)}…` : s
}

const objectSummary = computed(() => {
  if (!isObject.value) return ''
  const entries = Object.entries(props.modelValue || {})
  if (!entries.length) return '空对象'
  const parts = entries
    .filter(([, v]) => v === null || typeof v !== 'object')
    .slice(0, 4)
    .map(([k, v]) => `${k}: ${shortVal(v)}`)
  if (parts.length) return parts.join(' · ')
  return `${entries.length} 个字段`
})

const arraySummary = computed(() => {
  if (!isArray.value) return ''
  const arr = props.modelValue || []
  if (!arr.length) return '空列表'
  if (isArrayOfObjects.value) {
    const names = arr
      .slice(0, 4)
      .map((x: any) => x?.name || x?.type || '?')
      .join('、')
    return `${arr.length} 项${arr.length > 4 ? '…' : ''} · ${names}`
  }
  const vals = arr
    .slice(0, 3)
    .map((x: any) => shortVal(x))
    .join('、')
  return `${arr.length} 项 · ${vals}${arr.length > 3 ? '…' : ''}`
})

function itemSummary(item: any) {
  if (!item || typeof item !== 'object') return ''
  const parts = []
  if (item.type) parts.push(`类型 ${item.type}`)
  if (Array.isArray(item.proxies)) parts.push(`成员 ${item.proxies.length}`)
  if (Array.isArray(item.use)) parts.push(`提供商 ${item.use.join('/')}`)
  if (item.port) parts.push(`端口 ${item.port}`)
  if (item.interval) parts.push(`间隔 ${item.interval}s`)
  if (item.path) parts.push(String(item.path))
  if (!parts.length) {
    const keys = Object.keys(item)
    return keys.length ? `${keys.length} 个字段` : '空对象'
  }
  return parts.slice(0, 4).join(' · ')
}

const visibleItems = computed(() => {
  const arr = props.modelValue || []
  if (showAll.value || arr.length <= 30) return arr
  return arr.slice(0, 30)
})

function directChildDocs(basePath: string) {
  const prefix = basePath ? `${basePath}.` : ''
  return Object.values(props.docs || {}).filter((d: any) => {
    if (!d.path.startsWith(prefix)) return false
    const rest = d.path.slice(prefix.length)
    return !!rest && !rest.includes('.') && !rest.includes('[')
  }) as any[]
}

function missingChildrenFor(obj: any, basePath: string) {
  const existing = new Set(Object.keys(obj || {}))
  return directChildDocs(basePath).filter(
    (d: any) => !existing.has(d.path.split('.').pop()),
  )
}

const rootMissing = computed(() => {
  if (!isObject.value) return []
  return missingChildrenFor(props.modelValue, props.fieldPath)
})

function defaultForDoc(d: any) {
  if (d.default !== undefined && d.default !== null) return clone(d.default)
  switch (d.type) {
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

function addFieldTo(obj: any, basePath: string, key: string, value: any) {
  const next = clone(obj || {})
  next[key] = value
  return next
}

function addKnownField(obj: any, basePath: string, d: any) {
  const key = d.path.split('.').pop()
  update(addFieldTo(obj, basePath, key, defaultForDoc(d)))
}

function addCustomField(obj: any, basePath: string) {
  const key = window.prompt('输入要新增的字段名（例如 health-check）')
  if (!key || !key.trim()) return
  const clean = key.trim()
  if (obj && clean in obj) {
    window.alert('字段已存在')
    return
  }
  const raw = window.prompt(
    `输入 ${clean} 的初始值（留空=空字符串；true/false=布尔；数字=数字；[]=空数组；{}=空对象）`,
    '',
  )
  if (raw === null) return
  update(addFieldTo(obj, basePath, clean, parsePromptValue(raw)))
}

function openAddFieldSelect(obj: any, basePath: string, event: Event) {
  const sel = event.target as HTMLSelectElement
  const val = sel.value
  if (!val) return
  const d = directChildDocs(basePath).find((x: any) => x.path === val)
  if (d) addKnownField(obj, basePath, d)
  sel.value = ''
}

function removeField(obj: any, key: string) {
  if (!window.confirm(`删除字段 ${key}？只影响当前草稿，可回退版本。`)) return
  const next = clone(obj || {})
  delete next[key]
  update(next)
}

function setNested(obj: any, key: string, value: any) {
  const next = clone(obj || {})
  next[key] = value
  update(next)
}

function setItemField(item: any, key: string, value: any) {
  const next = clone(item || {})
  next[key] = value
  update(next)
}

function removeItemField(item: any, key: string) {
  if (!window.confirm(`删除字段 ${key}？只影响当前草稿。`)) return
  const next = clone(item || {})
  delete next[key]
  update(next)
}

function arrayTemplate() {
  const base = props.fieldPath.replace(/\[\]$/, '')
  const key = base.split('.').pop() || props.fieldKey
  const tpl =
    props.arrayTemplates?.[base] ??
    props.arrayTemplates?.[key] ??
    props.arrayTemplates?.[props.fieldKey]
  if (tpl && typeof tpl === 'object') return clone(tpl)
  return {}
}

function addArrayItem() {
  const arr = clone(props.modelValue || [])
  if (isArrayOfObjects.value || (arr.length === 0 && needsObjectArray.value)) {
    arr.push(arrayTemplate())
  } else {
    arr.push(typeof arr[0] === 'object' && arr.length ? arrayTemplate() : '')
  }
  update(arr)
}

function removeArrayItem(index: number) {
  if (!window.confirm(`删除第 ${index + 1} 项？只影响当前草稿。`)) return
  const arr = clone(props.modelValue || [])
  arr.splice(index, 1)
  update(arr)
}

function moveArrayItem(index: number, delta: number) {
  const arr = clone(props.modelValue || [])
  const target = index + delta
  if (target < 0 || target >= arr.length) return
  const tmp = arr[index]
  arr[index] = arr[target]
  arr[target] = tmp
  update(arr)
}

function duplicateArrayItem(index: number) {
  const arr = clone(props.modelValue || [])
  const copy = clone(arr[index])
  if (copy && typeof copy === 'object' && copy.name) {
    copy.name = `${copy.name} 副本`
  }
  arr.splice(index + 1, 0, copy)
  update(arr)
}

function arrayItemTitle(item: any, index: number) {
  if (item && typeof item === 'object' && item.name) return String(item.name)
  if (typeof item === 'string') return item || `条目 ${index + 1}`
  return `条目 ${index + 1}`
}

function toggleItem(index: number) {
  itemOpen.value = { ...itemOpen.value, [index]: !itemOpen.value[index] }
}

function onNumberInput(event: Event) {
  const raw = (event.target as HTMLInputElement).value
  if (raw === '') {
    update(null)
    return
  }
  const num = Number(raw)
  update(Number.isFinite(num) ? num : raw)
}

function onTextInput(event: Event) {
  update((event.target as HTMLInputElement).value)
}

function onBoolInput(event: Event) {
  update((event.target as HTMLInputElement).checked)
}

function onSelectInput(event: Event) {
  update((event.target as HTMLSelectElement).value)
}

function setScalarArrayItem(index: number, value: any) {
  const arr = clone(props.modelValue || [])
  arr[index] = value
  update(arr)
}

function onScalarArrayInput(index: number, event: Event) {
  setScalarArrayItem(index, (event.target as HTMLInputElement).value)
}

function titleText() {
  const desc = doc.value?.desc
  return `${props.fieldPath}${desc ? `：${desc}` : ''}`
}

function helpBadges() {
  const out: string[] = []
  if (doc.value?.reload === 'restart') out.push('需重启')
  if (doc.value?.status === 'removed') out.push('已移除')
  else if (doc.value?.status === 'deprecated') out.push('旧字段')
  else if (doc.value?.suggest) out.push('可选')
  return out
}
</script>

<template>
  <div class="min-w-0">
    <!-- boolean -->
    <div
      v-if="typeof modelValue === 'boolean'"
      class="rounded-lg border border-base-content/10 bg-base-100/30 px-2 py-1.5"
    >
      <div class="flex flex-wrap items-center gap-2">
        <div class="flex w-48 shrink-0 items-center gap-1">
          <span class="truncate font-medium" :title="titleText()">{{
            label
          }}</span>
          <button
            v-if="doc"
            class="btn h-5 min-h-0 btn-ghost px-1 btn-xs"
            title="点击查看字段说明"
            @click="helpOpen = !helpOpen"
          >
            ?
          </button>
          <span
            v-for="b in helpBadges()"
            :key="b"
            class="badge badge-xs"
            :class="
              b === '需重启' || b === '已移除'
                ? 'badge-error'
                : b === '旧字段'
                  ? 'badge-warning'
                  : 'badge-ghost'
            "
          >
            {{ b }}
          </span>
        </div>
        <label class="flex cursor-pointer items-center gap-2">
          <input
            type="checkbox"
            class="toggle toggle-primary toggle-xs"
            :checked="modelValue"
            @change="onBoolInput"
          />
          <span class="text-[11px] text-base-content/60">
            {{ modelValue ? '开启' : '关闭' }}
          </span>
        </label>
      </div>
      <div
        v-if="(helpOpen || showAllHelp) && doc"
        class="mt-1 rounded-lg bg-base-100/70 p-2 text-[11px] text-base-content/60"
      >
        <div>{{ doc.desc }}</div>
        <div v-if="doc.effect">影响：{{ doc.effect }}</div>
        <div>
          默认：{{ doc.default ?? '—' }} · 生效：{{
            doc.reload === 'restart' ? '需重启内核' : '热重载'
          }}
          · 支持：{{ doc.since }}
        </div>
      </div>
    </div>

    <!-- number -->
    <div
      v-else-if="typeof modelValue === 'number'"
      class="rounded-lg border border-base-content/10 bg-base-100/30 px-2 py-1.5"
    >
      <div class="flex flex-wrap items-center gap-2">
        <div class="flex w-48 shrink-0 items-center gap-1">
          <span class="truncate font-medium" :title="titleText()">{{
            label
          }}</span>
          <button
            v-if="doc"
            class="btn h-5 min-h-0 btn-ghost px-1 btn-xs"
            @click="helpOpen = !helpOpen"
          >
            ?
          </button>
          <span
            v-for="b in helpBadges()"
            :key="b"
            class="badge badge-xs"
            :class="
              b === '需重启' || b === '已移除'
                ? 'badge-error'
                : b === '旧字段'
                  ? 'badge-warning'
                  : 'badge-ghost'
            "
          >
            {{ b }}
          </span>
        </div>
        <input
          type="number"
          class="input-bordered input w-32 input-xs"
          :value="modelValue"
          @input="onNumberInput"
        />
      </div>
      <div
        v-if="(helpOpen || showAllHelp) && doc"
        class="mt-1 rounded-lg bg-base-100/70 p-2 text-[11px] text-base-content/60"
      >
        <div>{{ doc.desc }}</div>
        <div v-if="doc.effect">影响：{{ doc.effect }}</div>
        <div>
          默认：{{ doc.default ?? '—' }} · 生效：{{
            doc.reload === 'restart' ? '需重启内核' : '热重载'
          }}
          · 支持：{{ doc.since }}
        </div>
      </div>
    </div>

    <!-- string / select / null -->
    <div
      v-else-if="
        typeof modelValue === 'string' ||
        modelValue === null ||
        typeof modelValue === 'undefined'
      "
      class="rounded-lg border border-base-content/10 bg-base-100/30 px-2 py-1.5"
    >
      <div class="flex flex-wrap items-center gap-2">
        <div class="flex w-48 shrink-0 items-center gap-1">
          <span class="truncate font-medium" :title="titleText()">{{
            label
          }}</span>
          <button
            v-if="doc"
            class="btn h-5 min-h-0 btn-ghost px-1 btn-xs"
            @click="helpOpen = !helpOpen"
          >
            ?
          </button>
          <span
            v-for="b in helpBadges()"
            :key="b"
            class="badge badge-xs"
            :class="
              b === '需重启' || b === '已移除'
                ? 'badge-error'
                : b === '旧字段'
                  ? 'badge-warning'
                  : 'badge-ghost'
            "
          >
            {{ b }}
          </span>
        </div>
        <select
          v-if="doc?.options?.length"
          class="select-bordered select min-w-40 select-xs"
          :value="modelValue ?? ''"
          @change="onSelectInput"
        >
          <option v-for="opt in doc.options" :key="opt" :value="opt">
            {{ opt }}
          </option>
          <option
            v-if="modelValue && !doc.options.includes(modelValue)"
            :value="modelValue"
          >
            {{ modelValue }}
          </option>
        </select>
        <input
          v-else
          type="text"
          class="input-bordered input min-w-0 flex-1 input-xs"
          :value="modelValue ?? ''"
          :placeholder="modelValue === null ? 'null（输入内容改为字符串）' : ''"
          :autocomplete="isSensitive ? 'new-password' : 'off'"
          @input="onTextInput"
        />
        <span
          v-if="isSensitive && modelValue === '********'"
          class="badge badge-xs badge-warning"
        >
          已隐藏，不改保持不变
        </span>
      </div>
      <div
        v-if="(helpOpen || showAllHelp) && doc"
        class="mt-1 rounded-lg bg-base-100/70 p-2 text-[11px] text-base-content/60"
      >
        <div>{{ doc.desc }}</div>
        <div v-if="doc.effect">影响：{{ doc.effect }}</div>
        <div>
          默认：{{ doc.default ?? '—' }} · 生效：{{
            doc.reload === 'restart' ? '需重启内核' : '热重载'
          }}
          · 支持：{{ doc.since }}
        </div>
      </div>
    </div>

    <!-- object (collapsed by default) -->
    <div
      v-else-if="isObject"
      class="overflow-hidden rounded-lg border border-base-content/10 bg-base-100/30"
    >
      <div class="flex flex-wrap items-center gap-1 px-2 py-1.5">
        <button
          class="flex min-w-0 flex-1 items-center gap-1 text-left"
          @click="open = !open"
        >
          <span class="text-[10px] text-base-content/50">{{
            open ? '▾' : '▸'
          }}</span>
          <span class="truncate font-medium">{{ label }}</span>
          <code class="hidden text-[10px] text-base-content/35 sm:inline">{{
            fieldPath
          }}</code>
          <span class="truncate text-[11px] text-base-content/45">{{
            objectSummary
          }}</span>
        </button>
        <button
          v-if="doc"
          class="btn h-5 min-h-0 btn-ghost px-1 btn-xs"
          @click="helpOpen = !helpOpen"
        >
          ?
        </button>
        <span
          v-for="b in helpBadges()"
          :key="b"
          class="badge badge-xs"
          :class="
            b === '需重启' || b === '已移除'
              ? 'badge-error'
              : b === '旧字段'
                ? 'badge-warning'
                : 'badge-ghost'
          "
        >
          {{ b }}
        </span>
      </div>
      <div
        v-if="(helpOpen || showAllHelp) && doc"
        class="border-t border-base-content/10 bg-base-100/60 p-2 text-[11px] text-base-content/60"
      >
        <div>{{ doc.desc }}</div>
        <div v-if="doc.effect">影响：{{ doc.effect }}</div>
        <div>
          默认：{{ doc.default ?? '—' }} · 生效：{{
            doc.reload === 'restart' ? '需重启内核' : '热重载'
          }}
          · 支持：{{ doc.since }}
        </div>
      </div>
      <div
        v-if="open"
        class="grid grid-cols-1 gap-1.5 border-t border-base-content/10 p-2"
      >
        <div
          v-for="(val, key) in modelValue"
          :key="`${fieldPath}.${String(key)}`"
          class="flex items-start gap-1"
        >
          <div class="min-w-0 flex-1">
            <ConfigValueEditor
              :model-value="val"
              :field-path="childPath(String(key))"
              :field-key="String(key)"
              :docs="docs"
              :array-templates="arrayTemplates"
              :depth="(depth || 0) + 1"
              @update:model-value="(v) => setNested(modelValue, String(key), v)"
            />
          </div>
          <button
            class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
            title="删除字段（只影响草稿，可回退版本）"
            @click="removeField(modelValue, String(key))"
          >
            移除
          </button>
        </div>
        <div class="flex flex-wrap items-center gap-2 pt-1">
          <select
            v-if="rootMissing.length"
            class="select-bordered select w-60 max-w-full select-xs"
            value=""
            @change="(e) => openAddFieldSelect(modelValue, fieldPath, e)"
          >
            <option value="">＋ 添加字段（含可选/新版本字段）</option>
            <option v-for="d in rootMissing" :key="d.path" :value="d.path">
              {{ d.label }}（{{ d.path }}）
            </option>
          </select>
          <button
            class="btn btn-ghost btn-xs"
            @click="addCustomField(modelValue, fieldPath)"
          >
            ＋ 自定义字段
          </button>
        </div>
      </div>
    </div>

    <!-- array (collapsed by default) -->
    <div
      v-else-if="isArray"
      class="overflow-hidden rounded-lg border border-base-content/10 bg-base-100/30"
    >
      <div class="flex flex-wrap items-center gap-1 px-2 py-1.5">
        <button
          class="flex min-w-0 flex-1 items-center gap-1 text-left"
          @click="open = !open"
        >
          <span class="text-[10px] text-base-content/50">{{
            open ? '▾' : '▸'
          }}</span>
          <span class="font-medium">{{ label }}</span>
          <code class="hidden text-[10px] text-base-content/35 sm:inline">{{
            fieldPath
          }}</code>
          <span class="truncate text-[11px] text-base-content/45">{{
            arraySummary
          }}</span>
        </button>
        <button
          v-if="doc"
          class="btn h-5 min-h-0 btn-ghost px-1 btn-xs"
          @click="helpOpen = !helpOpen"
        >
          ?
        </button>
        <span
          v-for="b in helpBadges()"
          :key="b"
          class="badge badge-xs"
          :class="
            b === '需重启' || b === '已移除'
              ? 'badge-error'
              : b === '旧字段'
                ? 'badge-warning'
                : 'badge-ghost'
          "
        >
          {{ b }}
        </span>
      </div>
      <div
        v-if="(helpOpen || showAllHelp) && doc"
        class="border-t border-base-content/10 bg-base-100/60 p-2 text-[11px] text-base-content/60"
      >
        <div>{{ doc.desc }}</div>
        <div v-if="doc.effect">影响：{{ doc.effect }}</div>
        <div>
          默认：{{ doc.default ?? '—' }} · 生效：{{
            doc.reload === 'restart' ? '需重启内核' : '热重载'
          }}
          · 支持：{{ doc.since }}
        </div>
      </div>
      <div
        v-if="open"
        class="grid grid-cols-1 gap-1.5 border-t border-base-content/10 p-2"
      >
        <!-- array of objects: each item collapsed to a row -->
        <template
          v-if="
            isArrayOfObjects || (modelValue.length === 0 && needsObjectArray)
          "
        >
          <div
            v-for="(item, idx) in visibleItems"
            :key="idx"
            class="overflow-hidden rounded-lg border border-base-content/10 bg-base-100/40"
          >
            <div class="flex flex-wrap items-center gap-1 px-2 py-1">
              <button
                class="flex min-w-0 flex-1 items-center gap-1 text-left"
                @click="toggleItem(idx)"
              >
                <span class="text-[10px] text-base-content/50">
                  {{ itemOpen[idx] ? '▾' : '▸' }}
                </span>
                <span class="badge badge-outline badge-xs">#{{ idx + 1 }}</span>
                <span class="max-w-[20rem] truncate font-medium">
                  {{ arrayItemTitle(item, idx) }}
                </span>
                <span
                  class="hidden truncate text-[11px] text-base-content/45 md:inline"
                >
                  {{ itemSummary(item) }}
                </span>
              </button>
              <div class="flex flex-wrap gap-0.5">
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                  :disabled="idx === 0"
                  @click="moveArrayItem(idx, -1)"
                >
                  上移
                </button>
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                  :disabled="idx === modelValue.length - 1"
                  @click="moveArrayItem(idx, 1)"
                >
                  下移
                </button>
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                  @click="duplicateArrayItem(idx)"
                >
                  复制
                </button>
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 text-error btn-xs"
                  @click="removeArrayItem(idx)"
                >
                  删除
                </button>
              </div>
            </div>
            <div
              v-if="itemOpen[idx]"
              class="grid grid-cols-1 gap-1.5 border-t border-base-content/10 p-2"
            >
              <div
                v-for="(val, key) in item"
                :key="String(key)"
                class="flex items-start gap-1"
              >
                <div class="min-w-0 flex-1">
                  <ConfigValueEditor
                    :model-value="val"
                    :field-path="`${itemPath}.${String(key)}`"
                    :field-key="String(key)"
                    :docs="docs"
                    :array-templates="arrayTemplates"
                    :depth="(depth || 0) + 1"
                    @update:model-value="
                      (v) => setItemField(item, String(key), v)
                    "
                  />
                </div>
                <button
                  class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
                  @click="removeItemField(item, String(key))"
                >
                  移除
                </button>
              </div>
              <div class="flex flex-wrap items-center gap-2 pt-1">
                <select
                  v-if="missingChildrenFor(item, itemPath).length"
                  class="select-bordered select w-60 max-w-full select-xs"
                  value=""
                  @change="(e) => openAddFieldSelect(item, itemPath, e)"
                >
                  <option value="">＋ 添加字段</option>
                  <option
                    v-for="d in missingChildrenFor(item, itemPath)"
                    :key="d.path"
                    :value="d.path"
                  >
                    {{ d.label }}（{{ d.path }}）
                  </option>
                </select>
                <button
                  class="btn btn-ghost btn-xs"
                  @click="addCustomField(item, itemPath)"
                >
                  ＋ 自定义字段
                </button>
              </div>
            </div>
          </div>
        </template>

        <!-- array of scalars compact rows -->
        <template v-else>
          <div
            v-for="(item, idx) in visibleItems"
            :key="idx"
            class="flex flex-wrap items-center gap-1"
          >
            <span class="w-8 text-[10px] text-base-content/40"
              >#{{ idx + 1 }}</span
            >
            <input
              type="text"
              class="input-bordered input min-w-0 flex-1 input-xs"
              :value="item"
              @input="onScalarArrayInput(idx, $event)"
            />
            <button
              class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
              :disabled="idx === 0"
              @click="moveArrayItem(idx, -1)"
            >
              上移
            </button>
            <button
              class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
              :disabled="idx === modelValue.length - 1"
              @click="moveArrayItem(idx, 1)"
            >
              下移
            </button>
            <button
              class="btn h-6 min-h-0 btn-ghost px-1 text-error btn-xs"
              @click="removeArrayItem(idx)"
            >
              删除
            </button>
          </div>
        </template>

        <div v-if="modelValue.length > 30 && !showAll" class="text-center">
          <button class="btn btn-ghost btn-xs" @click="showAll = true">
            显示全部（还有 {{ modelValue.length - 30 }} 项）
          </button>
        </div>
        <div v-if="modelValue.length > 30 && showAll" class="text-center">
          <button class="btn btn-ghost btn-xs" @click="showAll = false">
            收起为前 30 项
          </button>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button class="btn btn-outline btn-xs" @click="addArrayItem">
            ＋ 新增{{ isArrayOfObjects || needsObjectArray ? '条目' : '一项' }}
          </button>
          <span class="text-[11px] text-base-content/40">
            {{
              isArrayOfObjects || needsObjectArray
                ? '条目默认收起，点击行展开编辑；顺序可用上移/下移调整'
                : '顺序有意义，可用上移/下移调整'
            }}
          </span>
        </div>
      </div>
    </div>

    <!-- fallback -->
    <div v-else class="rounded-lg border border-base-content/10 p-2">
      <span class="font-medium">{{ label }}</span>
      <pre class="mt-1 text-[11px] break-all whitespace-pre-wrap">{{
        JSON.stringify(modelValue, null, 2)
      }}</pre>
    </div>
  </div>
</template>
