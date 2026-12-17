<script setup lang="ts">
import { IconPlus, IconTrash } from '@tabler/icons-vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

defineOptions({ name: 'RuleGraph' })

const props = defineProps<{
  rule: any
  metrics: { key: string; label: string; unit: string }[]
}>()

const emit = defineEmits<{
  (e: 'layout', value: Record<string, { x: number; y: number }>): void
  (e: 'update:condition', value: any): void
  (e: 'update:actions', value: any[]): void
}>()

interface GraphNode {
  id: string
  kind: 'logic' | 'metric' | 'ref' | 'action'
  label: string
  sub?: string
  depth: number
  defaultX: number
  defaultY: number
  canAccept: boolean
  removeAction: boolean
}

interface GraphEdge {
  from: string
  to: string
  kind: 'child' | 'action'
}

const positions = ref<Record<string, { x: number; y: number }>>({})
const drag = ref<{
  id: string
  sx: number
  sy: number
  ox: number
  oy: number
} | null>(null)
const link = ref<{ fromId: string; x: number; y: number } | null>(null)
const containerRef = ref<HTMLDivElement>()

const metricLabels = computed(() => {
  const map: Record<string, string> = {}
  for (const item of props.metrics) map[item.key] = item.label
  return map
})

function genId(prefix = 'n') {
  return `${prefix}-${Math.random().toString(36).slice(2, 8)}`
}

function childrenOf(node: any) {
  return node?.items || node?.conditions || []
}

function ensureIds(node: any) {
  if (!node || typeof node !== 'object') return
  if (!node.nid) node.nid = genId('n')
  for (const child of childrenOf(node)) ensureIds(child)
}

function ensureActionIds() {
  for (const action of props.rule.actions || []) {
    if (!action.aid) action.aid = genId('a')
  }
}

function nodeType(node: any) {
  if (!node) return 'and'
  return (
    node.type ||
    (node.metric
      ? 'metric'
      : node.logic === 'any'
        ? 'or'
        : node.logic === 'not'
          ? 'not'
          : 'and')
  )
}

function buildGraph() {
  ensureIds(props.rule.condition || {})
  ensureActionIds()
  const nodes: GraphNode[] = []
  const edges: GraphEdge[] = []
  let cursor = 0

  function walk(node: any, depth: number): number {
    const type = nodeType(node)
    const id = node.nid
    if (type === 'metric' || node?.metric) {
      const scope = node.scope || {}
      const scopeLabel =
        scope.type === 'group'
          ? scope.name
          : scope.type === 'provider'
            ? `机场 ${scope.name}`
            : scope.type === 'set'
              ? `集合 ${scope.name}`
              : '全局'
      const index = cursor
      cursor += 1
      nodes.push({
        id,
        kind: 'metric',
        label: metricLabels.value[node.metric] || node.metric,
        sub: `${scopeLabel} · ${node.op} ${node.value}${
          node.period === 'month' ? ' · 本月' : ''
        }`,
        depth,
        defaultX: 30 + index * 210,
        defaultY: 30 + depth * 120,
        canAccept: false,
        removeAction: true,
      })
      return index
    }
    if (type === 'ref') {
      const index = cursor
      cursor += 1
      nodes.push({
        id,
        kind: 'ref',
        label: '子规则',
        sub: node.rule_id || '未选择',
        depth,
        defaultX: 30 + index * 210,
        defaultY: 30 + depth * 120,
        canAccept: false,
        removeAction: true,
      })
      return index
    }
    const logicLabel = type === 'or' ? '或者' : type === 'not' ? '取反' : '并且'
    const self: GraphNode = {
      id,
      kind: 'logic',
      label: logicLabel,
      depth,
      defaultX: 0,
      defaultY: 30 + depth * 120,
      canAccept: true,
      removeAction: true,
    }
    nodes.push(self)
    const childNodes = childrenOf(node)
    const xs: number[] = []
    childNodes.forEach((child: any) => {
      edges.push({ from: id, to: child.nid, kind: 'child' })
      const x = walk(child, depth + 1)
      xs.push(x)
    })
    self.defaultX = xs.length
      ? 30 + ((Math.min(...xs) + Math.max(...xs)) / 2) * 210
      : 30 + cursor * 210
    return xs.length ? Math.min(...xs) : cursor
  }

  const root = props.rule.condition || {}
  if (root.nid) {
    walk(root, 0)
  }

  const actionX = 60 + cursor * 210
  ;(props.rule.actions || []).forEach((action: any, index: number) => {
    const id = action.aid
    nodes.push({
      id,
      kind: 'action',
      label:
        action.type === 'switch_group'
          ? '切换策略组'
          : action.type === 'notify'
            ? '发通知'
            : action.type === 'pause'
              ? '暂停调度'
              : action.type === 'resume'
                ? '恢复调度'
                : '只告警',
      sub:
        action.type === 'switch_group'
          ? `${action.group || ''} → ${targetText(action.to)}`
          : action.message || '',
      depth: 0,
      defaultX: actionX,
      defaultY: 30 + index * 100,
      canAccept: false,
      removeAction: true,
    })
    if (root.nid) edges.push({ from: root.nid, to: id, kind: 'action' })
  })

  return { nodes, edges }
}

const graph = computed(() => buildGraph())

const nodeDefaults = computed(() => {
  const map: Record<string, { x: number; y: number }> = {}
  for (const node of graph.value.nodes) {
    map[node.id] = { x: node.defaultX, y: node.defaultY }
  }
  return map
})

ensureIds(props.rule.condition || {})
ensureActionIds()
positions.value = props.rule.layout ? { ...props.rule.layout } : {}

const width = computed(() => {
  let max = 600
  for (const node of graph.value.nodes) {
    max = Math.max(max, (pos(node.id)?.x || 0) + 260)
  }
  return max
})

const height = computed(() => {
  let max = 300
  for (const node of graph.value.nodes) {
    max = Math.max(max, (pos(node.id)?.y || 0) + 110)
  }
  return max
})

function pos(id: string) {
  return positions.value[id] || nodeDefaults.value[id] || { x: 0, y: 0 }
}

function edgePath(from: string, to: string) {
  const a = pos(from)
  const b = pos(to)
  const x1 = a.x + 176
  const y1 = a.y + 34
  const x2 = b.x
  const y2 = b.y + 34
  const mid = (x1 + x2) / 2
  return `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`
}

const linkPath = computed(() => {
  if (!link.value) return ''
  const a = pos(link.value.fromId)
  const x1 = a.x + 176
  const y1 = a.y + 34
  const mid = (x1 + link.value.x) / 2
  return `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${link.value.y}, ${link.value.x} ${link.value.y}`
})

function startDrag(event: PointerEvent, id: string) {
  if (link.value) return
  event.preventDefault()
  const origin = pos(id)
  drag.value = {
    id,
    sx: event.clientX,
    sy: event.clientY,
    ox: origin.x,
    oy: origin.y,
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', endDrag)
}

function onMove(event: PointerEvent) {
  if (!drag.value) return
  const { id, sx, sy, ox, oy } = drag.value
  positions.value = {
    ...positions.value,
    [id]: { x: ox + event.clientX - sx, y: oy + event.clientY - sy },
  }
}

function endDrag() {
  if (!drag.value) return
  drag.value = null
  window.removeEventListener('pointermove', onMove)
  window.removeEventListener('pointerup', endDrag)
  emit('layout', { ...nodeDefaults.value, ...positions.value })
}

function canvasPoint(event: PointerEvent) {
  const el = containerRef.value
  if (!el) return { x: 0, y: 0 }
  const rect = el.getBoundingClientRect()
  return {
    x: event.clientX - rect.left + el.scrollLeft,
    y: event.clientY - rect.top + el.scrollTop,
  }
}

function startLink(event: PointerEvent, id: string) {
  event.preventDefault()
  event.stopPropagation()
  const point = canvasPoint(event)
  link.value = { fromId: id, x: point.x, y: point.y }
  window.addEventListener('pointermove', onLinkMove)
  window.addEventListener('pointerup', endLink)
}

function onLinkMove(event: PointerEvent) {
  if (!link.value) return
  const point = canvasPoint(event)
  link.value = { ...link.value, x: point.x, y: point.y }
}

function endLink(event: PointerEvent) {
  const source = link.value
  link.value = null
  window.removeEventListener('pointermove', onLinkMove)
  window.removeEventListener('pointerup', endLink)
  if (!source) return
  const target = document
    .elementFromPoint(event.clientX, event.clientY)
    ?.closest('[data-in-node]') as HTMLElement | null
  const targetId = target?.dataset.inNode
  if (targetId) connect(source.fromId, targetId)
}

function cloneCondition() {
  return JSON.parse(JSON.stringify(props.rule.condition || {}))
}

function findNode(node: any, id: string): any {
  if (!node || typeof node !== 'object') return null
  if (node.nid === id) return node
  for (const child of childrenOf(node)) {
    const found = findNode(child, id)
    if (found) return found
  }
  return null
}

function findParent(node: any, id: string, parent: any = null): any {
  if (!node || typeof node !== 'object') return undefined
  if (node.nid === id) return parent
  for (const child of childrenOf(node)) {
    const found = findParent(child, id, node)
    if (found !== undefined) return found
  }
  return undefined
}

function isDescendant(node: any, id: string): boolean {
  for (const child of childrenOf(node)) {
    if (child.nid === id || isDescendant(child, id)) return true
  }
  return false
}

function connect(fromId: string, toId: string) {
  if (!fromId || !toId || fromId === toId) return
  const root = cloneCondition()
  if (root.nid === fromId) return
  const target = findNode(root, toId)
  const source = findNode(root, fromId)
  const parent = findParent(root, fromId)
  if (!target || !source || !parent) return
  if (!target.canAccept && !Array.isArray(target.items)) {
    if (!Array.isArray(target.conditions)) return
  }
  if (!Array.isArray(target.items) && !Array.isArray(target.conditions)) return
  if (isDescendant(source, toId) || target.nid === source.nid) return
  const listKey = Array.isArray(parent.items) ? 'items' : 'conditions'
  parent[listKey] = parent[listKey].filter((item: any) => item.nid !== fromId)
  if (Array.isArray(target.items)) target.items.push(source)
  else if (Array.isArray(target.conditions)) target.conditions.push(source)
  else target.items = [source]
  emit('update:condition', root)
}

function removeNode(id: string) {
  if (!id || props.rule.condition?.nid === id) return
  const root = cloneCondition()
  const parent = findParent(root, id)
  if (!parent) return
  const listKey = Array.isArray(parent.items) ? 'items' : 'conditions'
  parent[listKey] = parent[listKey].filter((item: any) => item.nid !== id)
  emit('update:condition', root)
}

function removeAction(id: string) {
  emit(
    'update:actions',
    (props.rule.actions || []).filter((action: any) => action.aid !== id),
  )
}

function onEdgeClick(edge: GraphEdge) {
  if (edge.kind === 'child') {
    if (confirm('删除这条连线及连到条件树上的节点？')) removeNode(edge.to)
  } else if (confirm('删除这条动作？')) {
    removeAction(edge.to)
  }
}

function newNode(kind: 'metric' | 'group') {
  const group = props.rule.group || ''
  const metric = {
    nid: genId('n'),
    type: 'metric',
    metric: 'group_qualified_count',
    scope: { type: 'group', name: group },
    op: 'lt',
    value: 2,
  }
  if (kind === 'metric') return metric
  return {
    nid: genId('n'),
    type: 'and',
    logic: 'all',
    items: [metric],
  }
}

function addNode(kind: 'metric' | 'group') {
  let root = cloneCondition()
  if (!Array.isArray(root.items) && !Array.isArray(root.conditions)) {
    const old = root
    if (!old.nid) old.nid = genId('n')
    root = { nid: genId('n'), type: 'and', logic: 'all', items: [old] }
  }
  const node = newNode(kind)
  if (Array.isArray(root.items)) root.items.push(node)
  else if (Array.isArray(root.conditions)) root.conditions.push(node)
  positions.value = {
    ...positions.value,
    [node.nid]: { x: 40 + (graph.value.nodes.length % 4) * 210, y: 260 },
  }
  emit('update:condition', root)
}

function addAction() {
  const group = props.rule.group || ''
  const action = {
    aid: genId('a'),
    type: 'switch_group',
    group,
    to: 'best_leaf',
  }
  emit('update:actions', [...(props.rule.actions || []), action])
}

function targetText(to?: string) {
  const value = to || 'best_leaf'
  if (value === 'best_leaf') return '最佳叶子'
  if (value === 'best_child') return '最佳子组'
  if (value === 'best_path') return '沿路径最佳叶子'
  return value
}

function nodeClass(kind: GraphNode['kind']) {
  if (kind === 'logic') return 'border-info/50 bg-info/10'
  if (kind === 'metric') return 'border-success/40 bg-success/10'
  if (kind === 'ref') return 'border-secondary/40 bg-secondary/10'
  return 'border-warning/40 bg-warning/10'
}

watch(
  () =>
    JSON.stringify(props.rule.condition) + JSON.stringify(props.rule.actions),
  () => {
    ensureIds(props.rule.condition || {})
    ensureActionIds()
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('pointermove', onMove)
  window.removeEventListener('pointerup', endDrag)
  window.removeEventListener('pointermove', onLinkMove)
  window.removeEventListener('pointerup', endLink)
})
</script>

<template>
  <div class="rounded-xl border border-base-content/10 bg-base-100/30">
    <div
      class="flex flex-wrap items-center gap-1 border-b border-base-content/10 px-2 py-1.5 text-xs"
    >
      <span class="text-base-content/50">画布：</span>
      <button class="btn btn-ghost btn-xs" @click="addNode('metric')">
        <IconPlus class="h-3.5 w-3.5" />条件
      </button>
      <button class="btn btn-ghost btn-xs" @click="addNode('group')">
        <IconPlus class="h-3.5 w-3.5" />分组
      </button>
      <button class="btn btn-ghost btn-xs" @click="addAction">
        <IconPlus class="h-3.5 w-3.5" />动作
      </button>
      <span class="ml-2 text-base-content/40">
        从节点右侧圆点拖到另一个节点的左侧圆点即可连线；点连线可删除。
      </span>
    </div>
    <div
      ref="containerRef"
      class="relative overflow-auto"
      :style="{ height: `${Math.min(460, height)}px` }"
    >
      <div
        class="relative"
        :style="{ width: `${width}px`, height: `${height}px` }"
      >
        <svg
          class="absolute inset-0"
          :width="width"
          :height="height"
          style="pointer-events: none"
        >
          <path
            v-for="(edge, index) in graph.edges"
            :key="`e-${index}`"
            :d="edgePath(edge.from, edge.to)"
            fill="none"
            stroke="rgba(125,139,156,0.45)"
            stroke-width="1.5"
            style="pointer-events: stroke; cursor: pointer"
            @click="onEdgeClick(edge)"
          />
          <path
            v-if="link"
            :d="linkPath"
            fill="none"
            stroke="#36c5f0"
            stroke-width="2"
            stroke-dasharray="5 4"
          />
        </svg>
        <div
          v-for="node in graph.nodes"
          :key="node.id"
          class="absolute w-44 rounded-xl border p-2 text-[11px] shadow-sm select-none"
          :class="nodeClass(node.kind)"
          :data-in-node="node.canAccept ? node.id : null"
          :style="{ left: `${pos(node.id).x}px`, top: `${pos(node.id).y}px` }"
          @pointerdown="startDrag($event, node.id)"
        >
          <div class="flex items-start gap-1">
            <div class="min-w-0 flex-1">
              <div class="truncate font-medium">{{ node.label }}</div>
              <div
                v-if="node.sub"
                class="truncate text-base-content/60"
                :title="node.sub"
              >
                {{ node.sub }}
              </div>
            </div>
            <button
              v-if="node.removeAction"
              class="btn shrink-0 btn-ghost px-0 btn-xs"
              title="删除节点"
              @pointerdown.stop
              @click.stop="
                node.kind === 'action'
                  ? removeAction(node.id)
                  : removeNode(node.id)
              "
            >
              <IconTrash class="h-3 w-3" />
            </button>
          </div>
          <div
            v-if="node.canAccept"
            class="absolute top-1/2 -left-1.5 h-3 w-3 -translate-y-1/2 rounded-full border border-info bg-base-100"
            :data-in-node="node.id"
            :aria-label="`连接到 ${node.label}`"
            role="button"
            title="把其他节点的右侧圆点拖到这里"
          ></div>
          <div
            class="absolute top-1/2 -right-1.5 h-3 w-3 -translate-y-1/2 cursor-crosshair rounded-full border border-primary bg-primary/70"
            :aria-label="`从 ${node.label} 连线`"
            role="button"
            title="拖到另一个节点的左侧圆点"
            @pointerdown.stop="startLink($event, node.id)"
          ></div>
        </div>
      </div>
    </div>
  </div>
</template>
