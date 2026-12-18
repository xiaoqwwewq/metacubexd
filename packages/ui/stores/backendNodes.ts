import { defineStore } from 'pinia'
import { ref } from 'vue'

function getAgentBase() {
  if (typeof window === 'undefined') return ''
  if (window.location.port === '51890') return window.location.origin
  return `${window.location.protocol}//${window.location.hostname}:51890`
}

export const useBackendNodesStore = defineStore('backendNodes', () => {
  const nodes = ref<Record<string, any>>({})
  const recommendations = ref<Record<string, string>>({})
  const updatedAt = ref(0)
  const loading = ref(false)
  const error = ref('')

  let timer: ReturnType<typeof setInterval> | null = null
  let visibilityHandler: (() => void) | null = null
  let inflight = false

  async function refresh() {
    if (inflight) return
    inflight = true
    loading.value = true
    try {
      const base = getAgentBase()
      const [nodesRes, recRes] = await Promise.all([
        fetch(`${base}/api/nodes?recent=10`),
        fetch(`${base}/api/recommendations`),
      ])
      if (!nodesRes.ok || !recRes.ok) {
        throw new Error(`backend HTTP ${nodesRes.status}/${recRes.status}`)
      }
      const nodeList = await nodesRes.json()
      const recList = await recRes.json()
      const nodeMap: Record<string, any> = {}
      for (const item of Array.isArray(nodeList) ? nodeList : []) {
        if (item?.node) nodeMap[item.node] = item
      }
      const recMap: Record<string, string> = {}
      for (const item of Array.isArray(recList) ? recList : []) {
        if (item?.group && item?.recommended) {
          recMap[item.group] = item.recommended
        }
      }
      nodes.value = nodeMap
      recommendations.value = recMap
      updatedAt.value = Date.now()
      error.value = ''
    } catch (e: any) {
      error.value = String(e?.message || e)
    } finally {
      loading.value = false
      inflight = false
    }
  }

  function start(intervalMs = 15000) {
    if (timer) return
    refresh()
    timer = setInterval(() => {
      if (typeof document === 'undefined' || !document.hidden) refresh()
    }, intervalMs)
    if (typeof document !== 'undefined') {
      visibilityHandler = () => {
        if (!document.hidden) refresh()
      }
      document.addEventListener('visibilitychange', visibilityHandler)
    }
  }

  function stop() {
    if (timer) clearInterval(timer)
    timer = null
    if (visibilityHandler && typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', visibilityHandler)
      visibilityHandler = null
    }
  }

  return {
    nodes,
    recommendations,
    updatedAt,
    loading,
    error,
    refresh,
    start,
    stop,
  }
})
