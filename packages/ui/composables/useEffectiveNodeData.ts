import type { MaybeRefOrGetter } from 'vue'
import type { Proxy } from '~/types'
import { computed, toValue } from 'vue'
import { useBackendNodesStore } from '~/stores/backendNodes'
import { useConfigStore } from '~/stores/config'
import { useProxiesStore } from '~/stores/proxies'
import { getLatencyClassName } from '~/utils'

// Merge the router agent's latest samples with the kernel snapshot so cards
// show whichever reading is newer, while keeping the kernel path as fallback.
export function useEffectiveNodeData(
  proxyName: MaybeRefOrGetter<string>,
  testUrl: MaybeRefOrGetter<string | null>,
) {
  const backend = useBackendNodesStore()
  const proxies = useProxiesStore()
  const config = useConfigStore()

  const name = computed(() => toValue(proxyName))
  const url = computed(() => toValue(testUrl) ?? null)
  const info = computed<any>(() => backend.nodes[name.value])

  const localHistory = computed<Proxy['history']>(
    () => proxies.getLatencyHistoryByName(name.value, url.value) || [],
  )
  const backendRecent = computed<any[]>(() =>
    Array.isArray(info.value?.recent) ? info.value.recent : [],
  )
  const backendLatestTs = computed(() => {
    const arr = backendRecent.value
    return arr.length ? Number(arr[arr.length - 1]?.ts || 0) : 0
  })
  const localLatestTs = computed(() => {
    const arr = localHistory.value
    const last = arr[arr.length - 1] as any
    if (!last?.time) return 0
    const ms = Date.parse(String(last.time))
    return Number.isFinite(ms) ? Math.floor(ms / 1000) : 0
  })
  const urlMatches = computed(() => {
    if (!info.value) return false
    if (!info.value.test_url) return true
    if (!url.value) return true
    return String(url.value) === String(info.value.test_url)
  })
  const useBackend = computed(
    () =>
      !!info.value &&
      urlMatches.value &&
      backendRecent.value.length > 0 &&
      backendLatestTs.value >= localLatestTs.value,
  )

  const history = computed<Proxy['history']>(() => {
    if (useBackend.value) {
      return backendRecent.value.map((row: any) => ({
        time: new Date(Number(row.ts) * 1000).toISOString(),
        delay: row.ok && Number(row.delay) > 0 ? Number(row.delay) : 0,
      }))
    }
    return localHistory.value
  })

  const latency = computed<number | undefined>(() => {
    if (useBackend.value) {
      const arr = backendRecent.value
      const last = arr[arr.length - 1]
      return last && last.ok && Number(last.delay) > 0
        ? Number(last.delay)
        : config.latencyQualityMap.NOT_CONNECTED
    }
    return proxies.getLatencyByName(name.value, url.value)
  })

  const stabilityBar = computed(() =>
    history.value.map((result) => ({
      colorClass: getLatencyClassName(
        result.delay || 0,
        config.latencyQualityMap,
      ),
    })),
  )

  const historyReversed = computed<Proxy['history']>(() =>
    history.value.toReversed(),
  )

  return {
    info,
    history,
    latency,
    stabilityBar,
    historyReversed,
    useBackend,
  }
}
