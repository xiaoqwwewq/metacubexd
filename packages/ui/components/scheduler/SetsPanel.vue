<script setup lang="ts">
import { IconCopy, IconEdit, IconPlus, IconTrash } from '@tabler/icons-vue'
import { computed, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

defineOptions({ name: 'SetsPanel' })

interface SetDef {
  id: string
  name: string
  op?: string
  operands?: string[]
  include_providers?: string[]
  include_keywords?: string[]
  exclude_keywords?: string[]
  regions?: string[]
  score_min?: number | null
  score_max?: number | null
  manual_only?: boolean
  manual_include?: string[]
  manual_exclude?: string[]
}

interface SetSummary {
  id: string
  name?: string
  count?: number
  qualified?: number
  avg_score?: number | null
  min_score?: number | null
  fail_rate?: number | null
  connections?: number
  traffic_today_gb?: number
  members?: string[]
  error?: string
}

const { api } = useSchedulerApi()
const sets = ref<SetDef[]>([])
const summary = ref<SetSummary[]>([])
const providers = ref<{ name: string }[]>([])
const editor = ref<any | null>(null)
const editingIndex = ref(-1)
const preview = ref<SetSummary | null>(null)
const previewing = ref(false)
const saving = ref(false)

const summaryMap = computed(() => {
  const map: Record<string, SetSummary> = {}
  for (const item of summary.value) {
    if (item.id) map[item.id] = item
  }
  return map
})

function splitList(text?: string) {
  return (text || '')
    .split(/[,，\n]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function toEditor(def: SetDef) {
  return {
    id: def.id,
    name: def.name || def.id,
    op: def.op || '',
    operands: [...(def.operands || [])],
    include_providers: [...(def.include_providers || [])],
    include_keywords_text: (def.include_keywords || []).join(', '),
    exclude_keywords_text: (def.exclude_keywords || []).join(', '),
    regions_text: (def.regions || []).join(', '),
    score_min: def.score_min ?? '',
    score_max: def.score_max ?? '',
    manual_only: !!def.manual_only,
    manual_include_text: (def.manual_include || []).join(', '),
    manual_exclude_text: (def.manual_exclude || []).join(', '),
  }
}

function toDefinition(ed: any): SetDef {
  const def: SetDef = {
    id: (ed.id || '').trim(),
    name: (ed.name || ed.id || '').trim(),
    include_providers: [...(ed.include_providers || [])],
    include_keywords: splitList(ed.include_keywords_text),
    exclude_keywords: splitList(ed.exclude_keywords_text),
    regions: splitList(ed.regions_text),
    manual_only: !!ed.manual_only,
    manual_include: splitList(ed.manual_include_text),
    manual_exclude: splitList(ed.manual_exclude_text),
  }
  if (ed.op && ed.operands?.length) {
    def.op = ed.op
    def.operands = [...ed.operands]
  }
  if (ed.score_min !== '' && ed.score_min != null)
    def.score_min = Number(ed.score_min)
  if (ed.score_max !== '' && ed.score_max != null)
    def.score_max = Number(ed.score_max)
  return def
}

async function load() {
  try {
    const [data, prov] = await Promise.all([
      api('/api/sets'),
      api('/api/providers'),
    ])
    sets.value = data.sets || []
    summary.value = data.summary || []
    providers.value = prov || []
  } catch (e: any) {
    toast.error(String(e?.message || e))
  }
}

function newSet() {
  editingIndex.value = -1
  preview.value = null
  editor.value = toEditor({ id: '', name: '' })
}

function editSet(index: number) {
  editingIndex.value = index
  preview.value = null
  editor.value = toEditor(sets.value[index]!)
}

function duplicateSet(index: number) {
  const copy = JSON.parse(JSON.stringify(sets.value[index]))
  copy.id = `${copy.id}-copy`
  copy.name = `${copy.name || copy.id} 副本`
  sets.value.push(copy)
  saveSets()
}

async function removeSet(index: number) {
  if (
    !confirm(`删除集合 ${sets.value[index]?.name || sets.value[index]?.id}？`)
  )
    return
  sets.value.splice(index, 1)
  await saveSets()
}

async function saveSets() {
  saving.value = true
  try {
    await api('/api/sets', {
      method: 'POST',
      body: JSON.stringify({ sets: sets.value }),
    })
    toast.success('集合已保存')
    await load()
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    saving.value = false
  }
}

async function saveEditor() {
  if (!editor.value) return
  const def = toDefinition(editor.value)
  if (!def.id) {
    toast.error('请填写集合 ID')
    return
  }
  const next = [...sets.value]
  if (editingIndex.value >= 0) next[editingIndex.value] = def
  else next.push(def)
  sets.value = next
  await saveSets()
  editor.value = null
  editingIndex.value = -1
}

async function runPreview() {
  if (!editor.value) return
  previewing.value = true
  try {
    preview.value = await api('/api/sets/preview', {
      method: 'POST',
      body: JSON.stringify({ definition: toDefinition(editor.value) }),
    })
  } catch (e: any) {
    toast.error(String(e?.message || e))
  } finally {
    previewing.value = false
  }
}

function operandOptions() {
  return sets.value.filter((s) => s.id !== editor.value?.id)
}

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-4">
    <div class="flex flex-wrap items-center gap-2">
      <button class="btn btn-primary btn-sm" @click="newSet">
        <IconPlus class="h-4 w-4" />新增集合
      </button>
      <span class="text-xs text-base-content/50">
        集合可作为规则条件的作用对象、动作目标，也会出现在图表里。
      </span>
    </div>

    <!-- Editor -->
    <div
      v-if="editor"
      class="rounded-2xl border border-primary/30 bg-base-200 p-4"
    >
      <div class="mb-3 text-sm font-medium">
        {{ editingIndex >= 0 ? '编辑集合' : '新建集合' }}
      </div>
      <div class="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
        <label class="flex flex-col gap-1">
          集合 ID（英文数字）
          <input
            v-model="editor.id"
            class="input-bordered input input-sm"
            placeholder="us_cheap"
          />
        </label>
        <label class="flex flex-col gap-1">
          显示名称
          <input
            v-model="editor.name"
            class="input-bordered input input-sm"
            placeholder="美西低倍率"
          />
        </label>
        <label class="flex flex-col gap-1">
          集合运算
          <select v-model="editor.op" class="select-bordered select select-sm">
            <option value="">不用运算（按下方条件筛选）</option>
            <option value="union">并集（任一集合）</option>
            <option value="intersect">交集（同时属于）</option>
            <option value="diff">差集（第一个减去其余）</option>
          </select>
        </label>
        <label class="flex flex-col gap-1">
          分数区间（下限 / 上限）
          <span class="flex gap-1">
            <input
              v-model="editor.score_min"
              type="number"
              class="input-bordered input w-1/2 input-sm"
              placeholder="最低分"
            />
            <input
              v-model="editor.score_max"
              type="number"
              class="input-bordered input w-1/2 input-sm"
              placeholder="最高分"
            />
          </span>
        </label>
      </div>

      <div v-if="editor.op" class="mt-3 text-xs">
        <div class="mb-1 text-base-content/50">
          选择参与运算的集合（按顺序）
        </div>
        <div class="flex flex-wrap gap-2">
          <label
            v-for="item in operandOptions()"
            :key="item.id"
            class="flex cursor-pointer items-center gap-1"
          >
            <input
              v-model="editor.operands"
              type="checkbox"
              class="checkbox checkbox-xs"
              :value="item.id"
            />
            {{ item.name || item.id }}
          </label>
        </div>
      </div>

      <div
        class="mt-3 grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3"
      >
        <div>
          <div class="mb-1 flex items-center gap-2">
            <input
              v-model="editor.manual_only"
              type="checkbox"
              class="checkbox checkbox-xs"
            />
            <span class="text-base-content/60"
              >纯手动集合（只使用手动勾选）</span
            >
          </div>
          <div class="mb-1 text-base-content/50">机场（可多选）</div>
          <div class="flex max-h-24 flex-wrap gap-2 overflow-auto">
            <label
              v-for="p in providers"
              :key="p.name"
              class="flex cursor-pointer items-center gap-1"
            >
              <input
                v-model="editor.include_providers"
                type="checkbox"
                class="checkbox checkbox-xs"
                :value="p.name"
              />
              {{ p.name }}
            </label>
          </div>
        </div>
        <label class="flex flex-col gap-1">
          名称包含关键字（逗号分隔）
          <textarea
            v-model="editor.include_keywords_text"
            rows="2"
            class="textarea-bordered textarea textarea-sm"
            placeholder="美国, US, 洛杉矶"
          />
        </label>
        <label class="flex flex-col gap-1">
          名称排除关键字（逗号分隔）
          <textarea
            v-model="editor.exclude_keywords_text"
            rows="2"
            class="textarea-bordered textarea textarea-sm"
            placeholder="到期, 官网, 试用"
          />
        </label>
        <label class="flex flex-col gap-1">
          地区 / 标签关键字（逗号分隔）
          <textarea
            v-model="editor.regions_text"
            rows="2"
            class="textarea-bordered textarea textarea-sm"
            placeholder="香港, 日本"
          />
        </label>
        <label class="flex flex-col gap-1">
          手动加入节点（逗号分隔）
          <textarea
            v-model="editor.manual_include_text"
            rows="2"
            class="textarea-bordered textarea textarea-sm"
          />
        </label>
        <label class="flex flex-col gap-1">
          手动排除节点（逗号分隔）
          <textarea
            v-model="editor.manual_exclude_text"
            rows="2"
            class="textarea-bordered textarea textarea-sm"
          />
        </label>
      </div>

      <div class="mt-3 flex flex-wrap gap-2">
        <button class="btn btn-sm" :disabled="previewing" @click="runPreview">
          预览匹配节点
        </button>
        <button
          class="btn btn-primary btn-sm"
          :disabled="saving"
          @click="saveEditor"
        >
          保存集合
        </button>
        <button class="btn btn-ghost btn-sm" @click="editor = null">
          取消
        </button>
      </div>

      <div
        v-if="preview"
        class="mt-3 rounded-xl border border-info/30 bg-info/10 p-3 text-xs"
      >
        <div class="font-medium">
          匹配 {{ preview.count ?? 0 }} 个节点 · 合格
          {{ preview.qualified ?? 0 }} · 平均 {{ preview.avg_score ?? '--' }} 分
          · 最低 {{ preview.min_score ?? '--' }} 分
        </div>
        <div class="mt-1 flex flex-wrap gap-1">
          <span
            v-for="node in (preview.members || []).slice(0, 40)"
            :key="node"
            class="badge badge-outline badge-xs"
          >
            {{ node.slice(0, 32) }}
          </span>
          <span
            v-if="(preview.members || []).length > 40"
            class="text-base-content/50"
          >
            还有 {{ (preview.members || []).length - 40 }} 个…
          </span>
        </div>
      </div>
    </div>

    <!-- List -->
    <div
      v-if="!sets.length"
      class="rounded-2xl border border-dashed border-base-content/15 p-8 text-center text-sm text-base-content/50"
    >
      还没有集合。点击“新增集合”创建第一个。
    </div>

    <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
      <div
        v-for="(item, index) in sets"
        :key="item.id"
        class="rounded-2xl border border-base-content/10 bg-base-200 p-4"
      >
        <div class="mb-2 flex flex-wrap items-center gap-2">
          <span class="font-medium">{{ item.name || item.id }}</span>
          <span class="badge badge-ghost badge-xs">{{ item.id }}</span>
          <span v-if="item.op" class="badge badge-xs badge-info">{{
            item.op
          }}</span>
          <span class="ml-auto flex gap-1">
            <button class="btn btn-ghost btn-xs" @click="editSet(index)">
              <IconEdit class="h-4 w-4" />
            </button>
            <button class="btn btn-ghost btn-xs" @click="duplicateSet(index)">
              <IconCopy class="h-4 w-4" />
            </button>
            <button
              class="btn btn-ghost text-error btn-xs"
              @click="removeSet(index)"
            >
              <IconTrash class="h-4 w-4" />
            </button>
          </span>
        </div>
        <div v-if="summaryMap[item.id]?.error" class="text-xs text-error">
          {{ summaryMap[item.id]?.error }}
        </div>
        <div v-else class="grid grid-cols-3 gap-2 text-xs sm:grid-cols-6">
          <div>
            <div class="text-base-content/50">节点数</div>
            <div class="text-base font-semibold">
              {{ summaryMap[item.id]?.count ?? '--' }}
            </div>
          </div>
          <div>
            <div class="text-base-content/50">合格</div>
            <div class="text-base font-semibold">
              {{ summaryMap[item.id]?.qualified ?? '--' }}
            </div>
          </div>
          <div>
            <div class="text-base-content/50">平均分</div>
            <div class="text-base font-semibold">
              {{ summaryMap[item.id]?.avg_score ?? '--' }}
            </div>
          </div>
          <div>
            <div class="text-base-content/50">最低分</div>
            <div class="text-base font-semibold">
              {{ summaryMap[item.id]?.min_score ?? '--' }}
            </div>
          </div>
          <div>
            <div class="text-base-content/50">连接数</div>
            <div class="text-base font-semibold">
              {{ summaryMap[item.id]?.connections ?? '--' }}
            </div>
          </div>
          <div>
            <div class="text-base-content/50">今日流量</div>
            <div class="text-base font-semibold">
              {{ summaryMap[item.id]?.traffic_today_gb ?? '--' }} GB
            </div>
          </div>
        </div>
        <div class="mt-2 text-xs text-base-content/50">
          条件：机场
          {{ (item.include_providers || []).join(' / ') || '不限' }} · 包含
          {{ (item.include_keywords || []).join(' / ') || '—' }} · 排除
          {{ (item.exclude_keywords || []).join(' / ') || '—' }}
        </div>
      </div>
    </div>
  </div>
</template>
