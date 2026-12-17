import { computed } from 'vue'

export function useSchedulerApi() {
  const agentBase = computed(() => {
    if (typeof window === 'undefined') return ''
    if (window.location.port === '51890') return window.location.origin
    return `${window.location.protocol}//${window.location.hostname}:51890`
  })

  async function api(path: string, options: RequestInit = {}) {
    const res = await fetch(agentBase.value + path, {
      headers: { 'Content-Type': 'application/json' },
      ...options,
    })
    const text = await res.text()
    let data: any = null
    try {
      data = text ? JSON.parse(text) : null
    } catch {
      data = text
    }
    if (!res.ok) {
      throw new Error(data?.error || `HTTP ${res.status}`)
    }
    return data
  }

  return { agentBase, api }
}
