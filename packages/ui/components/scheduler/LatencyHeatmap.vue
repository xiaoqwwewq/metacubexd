<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useSchedulerApi } from '~/composables/useSchedulerApi'

const props = defineProps<{
  members: string[]
  hours: number
}>()

const { api } = useSchedulerApi()
const samples = ref<any[]>([])
const loading = ref(false)

const bucketSeconds = computed(() => {
  if (props.hours <= 1) return 60
  if (props.hours <= 6) return 300
  return 900
})

const bucketCount = computed(() =>
  Math.max(1, Math.ceil((props.hours * 3600) / bucketSeconds.value)),
)

const endTime = computed(() => Math.floor(Date.now() / 1000))

const startTime = computed(
  () => endTime.value - bucketCount.value * bucketSeconds.value,
)

const matrix = computed(() => {
  const rows = props.members.map((node) => {
    const buckets: Record<number, number[]> = {}
    for (const row of samples.value) {
      if (row.node !== node || !row.ok || !row.delay) continue
      const index = Math.floor((row.ts - startTime.value) / bucketSeconds.value)
      if (index < 0 || index >= bucketCount.value) continue
      ;(buckets[index] ||= []).push(row.delay)
    }
    const values: (number | null)[] = []
    for (let i = 0; i < bucketCount.value; i += 1) {
      const list = buckets[i]
      if (!list || !list.length) {
        values.push(null)
        continue
      }
      list.sort((a, b) => a - b)
      values.push(list[Math.floor(list.length / 2)]!)
    }
    return { node, values }
  })
  return rows
})

function cellColor(value: number | null) {
  if (value == null) return '#232e3a'
  if (value <= 100) return '#2e7d32'
  if (value <= 200) return '#7cb342'
  if (value <= 400) return '#f2c94c'
  if (value <= 800) return '#f08a5d'
  return '#eb5757'
}

function cellTitle(node: string, index: number, value: number | null) {
  const ts = (startTime.value + index * bucketSeconds.value) * 1000
  const time = new Date(ts).toLocaleTimeString('zh-CN', { hour12: false })
  return `${node}\n${time} · ${value == null ? '无数据' : `${value} ms`}`
}

function timeLabels() {
  const labels: { index: number; text: string }[] = []
  const step = Math.max(1, Math.floor(bucketCount.value / 6))
  for (let i = 0; i < bucketCount.value; i += step) {
    const ts = (startTime.value + i * bucketSeconds.value) * 1000
    labels.push({
      index: i,
      text: new Date(ts).toLocaleTimeString('zh-CN', {
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }),
    })
  }
  return labels
}

async function load() {
  if (!props.members.length) {
    samples.value = []
    return
  }
  loading.value = true
  try {
    const since = Math.floor(Date.now() / 1000) - props.hours * 3600
    samples.value = await api(`/api/samples?since=${since}&limit=20000`)
  } catch {
    samples.value = []
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.members.join(','), props.hours],
  () => {
    load()
  },
  { immediate: true },
)
</script>

<template>
  <div class="min-h-24">
    <div
      v-if="!members.length"
      class="p-4 text-center text-xs text-base-content/50"
    >
      先在“总览”勾选一个策略组或集合。
    </div>
    <div v-else class="overflow-auto">
      <div
        class="grid gap-0.5 text-[10px]"
        :style="{
          gridTemplateColumns: `minmax(9rem, 11rem) repeat(${bucketCount}, 14px)`,
        }"
      >
        <!-- time header -->
        <div></div>
        <div v-for="i in bucketCount" :key="`h-${i}`" class="relative h-4">
          <span
            v-if="timeLabels().find((l) => l.index === i - 1)"
            class="absolute -translate-x-1/2 text-base-content/50"
          >
            {{ timeLabels().find((l) => l.index === i - 1)?.text }}
          </span>
        </div>
        <template v-for="row in matrix" :key="row.node">
          <div class="truncate pr-1 text-base-content/70" :title="row.node">
            {{ row.node.slice(0, 26) }}
          </div>
          <div
            v-for="(value, index) in row.values"
            :key="index"
            class="h-4 w-3.5 cursor-default rounded-[2px]"
            :style="{ backgroundColor: cellColor(value) }"
            :title="cellTitle(row.node, index, value)"
          ></div>
        </template>
      </div>
      <div
        class="mt-2 flex items-center gap-3 text-[10px] text-base-content/50"
      >
        <span>延迟（中位数）：</span>
        <span
          ><i
            class="inline-block h-2 w-2 rounded-[2px]"
            style="background: #2e7d32"
          ></i>
          ≤100ms</span
        >
        <span
          ><i
            class="inline-block h-2 w-2 rounded-[2px]"
            style="background: #7cb342"
          ></i>
          ≤200ms</span
        >
        <span
          ><i
            class="inline-block h-2 w-2 rounded-[2px]"
            style="background: #f2c94c"
          ></i>
          ≤400ms</span
        >
        <span
          ><i
            class="inline-block h-2 w-2 rounded-[2px]"
            style="background: #f08a5d"
          ></i>
          ≤800ms</span
        >
        <span
          ><i
            class="inline-block h-2 w-2 rounded-[2px]"
            style="background: #eb5757"
          ></i>
          &gt;800ms</span
        >
        <span v-if="loading">加载中…</span>
      </div>
    </div>
  </div>
</template>
