<script setup lang="ts">
interface Props {
  values: number[]
  width?: number
  height?: number
  label?: string
}

const props = withDefaults(defineProps<Props>(), {
  width: 96,
  height: 28,
  label: '',
})

const path = computed(() => {
  const values = props.values
  if (values.length < 2) return ''
  const max = Math.max(...values)
  const min = Math.min(...values)
  const span = max - min || 1
  const w = props.width
  const h = props.height - 4
  return values
    .map((value, index) => {
      const x = (index / (values.length - 1)) * w
      const y = props.height - 2 - ((value - min) / span) * h
      return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')
})

const lastValue = computed(() => props.values[props.values.length - 1] ?? 0)
</script>

<template>
  <svg
    :width="width"
    :height="height"
    :viewBox="`0 0 ${width} ${height}`"
    class="overflow-visible text-primary"
    role="img"
    :aria-label="label || `trend`"
  >
    <title>{{ label || `trend` }}</title>
    <path
      v-if="path"
      :d="path"
      fill="none"
      stroke="currentColor"
      stroke-width="1.6"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <circle
      v-if="path"
      :cx="width"
      :cy="
        height -
        2 -
        ((lastValue - Math.min(...values)) /
          (Math.max(...values) - Math.min(...values) || 1)) *
          (height - 4)
      "
      r="2.2"
      fill="currentColor"
    />
    <text
      v-if="!path"
      :x="width / 2"
      :y="height / 2"
      text-anchor="middle"
      class="fill-base-content/40 text-[9px]"
    >
      —
    </text>
  </svg>
</template>
