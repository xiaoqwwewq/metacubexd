<script setup lang="ts">
import type Highcharts from 'highcharts'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { loadHighcharts } from '~/composables/useHighcharts'

const props = defineProps<{
  options: Highcharts.Options
  height?: number
}>()

const el = ref<HTMLDivElement>()
let chart: Highcharts.Chart | null = null
let hc: typeof Highcharts | null = null

onMounted(async () => {
  hc = await loadHighcharts()
  if (el.value && hc) {
    chart = hc.chart(el.value, props.options)
  }
})

watch(
  () => props.options,
  (options) => {
    if (chart) chart.update(options, true, true)
  },
  { deep: true },
)

onBeforeUnmount(() => {
  chart?.destroy()
})
</script>

<template>
  <div ref="el" :style="{ height: `${height ?? 260}px` }" />
</template>
