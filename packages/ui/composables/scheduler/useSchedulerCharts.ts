import type Highcharts from 'highcharts'
import type { Ref } from 'vue'
import type { Decision, ProviderInfo } from './types'
import { computed, ref } from 'vue'

export function useSchedulerCharts(options: {
  api: (path: string, options?: RequestInit) => Promise<any>
  settings: Ref<any>
  decisions: Ref<Decision[]>
  providers: Ref<ProviderInfo[]>
  targetGroupNames: Ref<string[]>
}) {
  const { api, settings, decisions, providers, targetGroupNames } = options
  // pre-existing bug fixed here: the page used providerUsage without declaring it
  const providerUsage = ref<Record<string, any>>({})
  const chartRangeHours = ref(6)
  const chartSelection = ref<string[]>([])
  const metricSeries = ref<Record<string, [number, number][]>>({})
  const latencySamples = ref<any[]>([])
  const topByGroup = ref<Record<string, string[]>>({})
  const usageRows = ref<{ ts: number; group_name: string; node: string }[]>([])
  const notifyRows = ref<
    { ts: number; event: string; ok: number; error?: string }[]
  >([])
  const nodeRows = ref<
    {
      node: string
      score: number | null
      qualified: boolean
      provider?: string
    }[]
  >([])
  const chartProviders = ref<{ name: string }[]>([])
  const chartDecisions = ref<{ ts: number; reason?: string; mode?: string }[]>(
    [],
  )
  const chartOverview = ref<{ groups?: any[]; sets?: any[] }>({})

  function bucketLatency(rows: any[], bucketSec: number): [number, number][] {
    const buckets: Record<number, number[]> = {}
    for (const row of rows) {
      if (!row.ok || !row.delay) continue
      const key = Math.floor(row.ts / bucketSec) * bucketSec
      ;(buckets[key] ||= []).push(row.delay)
    }
    return Object.entries(buckets)
      .map(([key, values]) => {
        values.sort((a, b) => a - b)
        return [Number(key) * 1000, values[Math.floor(values.length / 2)]] as [
          number,
          number,
        ]
      })
      .sort((a, b) => a[0] - b[0])
  }

  function readSelection() {
    try {
      const raw = localStorage.getItem('scheduler-overview-selected')
      const parsed = raw ? JSON.parse(raw) : []
      chartSelection.value = Array.isArray(parsed) ? parsed : []
    } catch {
      chartSelection.value = []
    }
    if (!chartSelection.value.length) {
      chartSelection.value = targetGroupNames.value
        .filter((name) => name !== 'GLOBAL')
        .slice(0, 4)
        .map((name) => `group:${name}`)
    }
  }

  function selectionMetric(key: string, metric: string) {
    const [kind, name] = key.split(':', 2)
    if (kind === 'group') return `group_${metric}:${name}`
    if (kind === 'set') return `set_${metric}:${name}`
    return ''
  }

  function selectionLabel(key: string) {
    const [kind, name] = key.split(':', 2)
    return kind === 'group' ? name : `集合·${name}`
  }

  const chartPalette = [
    '#f2c94c',
    '#36c5f0',
    '#6fcf97',
    '#9b8afb',
    '#f08a5d',
    '#eb5757',
    '#56ccf2',
    '#bb6bd9',
    '#27ae60',
    '#e91e63',
  ]

  function selectionMembers(key: string): string[] {
    const [kind, name] = key.split(':', 2)
    if (kind === 'group') {
      const group = (chartOverview.value.groups || []).find(
        (item: any) => item.name === name,
      )
      return group?.members || []
    }
    const set = (chartOverview.value.sets || []).find(
      (item: any) => item.id === name,
    )
    return set?.members || []
  }

  function selectionCurrent(key: string): string {
    const [kind, name] = key.split(':', 2)
    if (kind === 'group') {
      const group = (chartOverview.value.groups || []).find(
        (item: any) => item.name === name,
      )
      return group?.now || ''
    }
    const members = selectionMembers(key)
    const scoreMap = new Map(
      nodeRows.value.map((node) => [node.node, node.score || 0]),
    )
    const sorted = [...members].sort(
      (a, b) => (scoreMap.get(b) || 0) - (scoreMap.get(a) || 0),
    )
    return sorted[0] || ''
  }

  async function loadCharts() {
    readSelection()
    const since = Math.floor(Date.now() / 1000) - chartRangeHours.value * 3600
    const providersData = await api('/api/providers')
    chartProviders.value = providersData || []
    try {
      const entries = await Promise.all(
        (providersData || []).map(async (p: any) => {
          try {
            const res = await api(
              `/api/traffic?scope_type=provider&scope_name=${encodeURIComponent(p.name)}&period=month`,
            )
            return [p.name, res?.usage || null]
          } catch {
            return [p.name, null]
          }
        }),
      )
      providerUsage.value = Object.fromEntries(entries)
    } catch {
      providerUsage.value = {}
    }
    const keys = ['traffic_up', 'traffic_down', 'connections', 'tick_ms']
    for (const key of chartSelection.value) {
      keys.push(selectionMetric(key, 'score'))
      keys.push(selectionMetric(key, 'qualified'))
      keys.push(selectionMetric(key, 'connections'))
    }
    for (const provider of chartProviders.value) {
      keys.push(`provider_down:${provider.name}`)
    }
    const [data, nodesData, overviewData, decisionsData] = await Promise.all([
      api(
        `/api/metrics?keys=${encodeURIComponent(keys.filter(Boolean).join(','))}&since=${since}`,
      ),
      api('/api/nodes'),
      api('/api/overview'),
      api('/api/decisions?limit=500'),
    ])
    metricSeries.value = data.series || {}
    nodeRows.value = nodesData
    chartOverview.value = overviewData || {}
    chartDecisions.value = decisionsData || []
    const scoreMap = new Map(
      nodeRows.value.map((node) => [node.node, node.score || 0]),
    )
    const topMap: Record<string, string[]> = {}
    const allTop: string[] = []
    for (const key of chartSelection.value) {
      const members = selectionMembers(key)
      const top = [...members]
        .sort((a, b) => (scoreMap.get(b) || 0) - (scoreMap.get(a) || 0))
        .slice(0, 5)
      topMap[key] = top
      allTop.push(...top)
    }
    topByGroup.value = topMap
    const uniqueTop = [...new Set(allTop)]
    if (uniqueTop.length) {
      latencySamples.value = await api(
        `/api/samples?nodes=${encodeURIComponent(uniqueTop.join(','))}&since=${since}&limit=20000`,
      )
    } else {
      latencySamples.value = []
    }
    usageRows.value = await api(`/api/selections?since=${since}&limit=3000`)
    notifyRows.value = await api('/api/notify-log?limit=200')
  }

  const trafficOptions = computed<Highcharts.Options>(() => {
    const interval = Number(settings.value?.sampling?.poll_seconds || 60)
    const rate = (key: string) =>
      (metricSeries.value[key] || []).map(
        ([ts, value]) =>
          [ts * 1000, Math.round((value || 0) / interval)] as [number, number],
      )
    return {
      chart: { type: 'areaspline', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { type: 'datetime' },
      yAxis: { title: { text: 'B/s' } },
      tooltip: { shared: true },
      series: [
        { name: '上行', data: rate('traffic_up'), color: '#36c5f0' },
        { name: '下行', data: rate('traffic_down'), color: '#f08a5d' },
      ],
    }
  })

  function bucketSecondsFor(hours: number) {
    if (hours <= 1) return 60
    if (hours <= 6) return 300
    return 900
  }

  const latencyCharts = computed(() => {
    const bucketSec = bucketSecondsFor(chartRangeHours.value)
    return chartSelection.value.map((key) => {
      const [kind, name] = key.split(':', 2)
      const members = topByGroup.value[key] || []
      const current = selectionCurrent(key)
      return {
        key,
        title: kind === 'group' ? name : `集合·${name}`,
        members,
        current,
        options: {
          chart: { type: 'spline', backgroundColor: 'transparent' },
          credits: { enabled: false },
          title: { text: undefined },
          xAxis: { type: 'datetime' },
          yAxis: { title: { text: 'ms' }, min: 0 },
          tooltip: { shared: true },
          legend: { enabled: true },
          series: members.map((node, index) => {
            const rows = latencySamples.value.filter((row) => row.node === node)
            return {
              type: 'spline',
              name: node === current ? `★ ${node}` : node,
              color:
                node === current
                  ? '#eb5757'
                  : chartPalette[index % chartPalette.length],
              lineWidth: node === current ? 3 : 1.5,
              marker: { enabled: node === current, radius: 3 },
              data: bucketLatency(rows, bucketSec),
            } as Highcharts.SeriesOptionsType
          }),
        } as Highcharts.Options,
      }
    })
  })

  const heatmapGroups = computed(() =>
    chartSelection.value.map((key) => {
      const [kind, name] = key.split(':', 2)
      return {
        key,
        title: kind === 'group' ? name : `集合·${name}`,
        members: (topByGroup.value[key] || []).slice(0, 8),
      }
    }),
  )

  const connectionsOptions = computed<Highcharts.Options>(() => {
    const series: Highcharts.SeriesOptionsType[] = chartSelection.value.map(
      (key, index) => ({
        type: 'spline',
        name: selectionLabel(key),
        color: chartPalette[index % chartPalette.length],
        data: (
          metricSeries.value[selectionMetric(key, 'connections')] || []
        ).map(([ts, value]) => [ts * 1000, value] as [number, number]),
      }),
    )
    if (!series.length) {
      series.push({
        type: 'spline',
        name: '连接数',
        color: '#6fcf97',
        data: (metricSeries.value.connections || []).map(
          ([ts, value]) => [ts * 1000, value] as [number, number],
        ),
      })
    }
    return {
      chart: { type: 'spline', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { type: 'datetime' },
      yAxis: { title: { text: '条' }, min: 0 },
      legend: { enabled: true },
      series,
    }
  })

  const tickOptions = computed<Highcharts.Options>(() => ({
    chart: { type: 'column', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: 'ms' }, min: 0 },
    series: [
      {
        name: '每轮耗时',
        data: (metricSeries.value.tick_ms || []).map(
          ([ts, value]) => [ts * 1000, value] as [number, number],
        ),
        color: '#9b8afb',
      },
    ],
  }))

  const scoreOptions = computed<Highcharts.Options>(() => ({
    chart: { type: 'spline', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '分数' }, min: 0, max: 100 },
    tooltip: { shared: true },
    legend: { enabled: true },
    series: chartSelection.value.map((key, index) => ({
      type: 'spline',
      name: selectionLabel(key),
      color: chartPalette[index % chartPalette.length],
      data: (metricSeries.value[selectionMetric(key, 'score')] || []).map(
        ([ts, value]) => [ts * 1000, value] as [number, number],
      ),
    })),
  }))

  const qualifiedOptions = computed<Highcharts.Options>(() => ({
    chart: { type: 'spline', backgroundColor: 'transparent' },
    credits: { enabled: false },
    title: { text: undefined },
    xAxis: { type: 'datetime' },
    yAxis: { title: { text: '个' }, min: 0 },
    tooltip: { shared: true },
    legend: { enabled: true },
    series: chartSelection.value.map((key, index) => ({
      type: 'spline',
      name: selectionLabel(key),
      color: chartPalette[index % chartPalette.length],
      data: (metricSeries.value[selectionMetric(key, 'qualified')] || []).map(
        ([ts, value]) => [ts * 1000, value] as [number, number],
      ),
    })),
  }))

  const distributionOptions = computed<Highcharts.Options>(() => {
    const top = [...nodeRows.value]
      .filter((n) => n.score != null)
      .sort((a, b) => (b.score || 0) - (a.score || 0))
      .slice(0, 20)
    return {
      chart: { type: 'column', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { categories: top.map((n) => n.node.slice(0, 18)) },
      yAxis: { title: { text: '分' }, min: 0, max: 100 },
      legend: { enabled: false },
      series: [
        { name: '分数', data: top.map((n) => n.score), color: '#36c5f0' },
      ],
    }
  })

  const usageOptions = computed<Highcharts.Options>(() => {
    const firstGroup = chartSelection.value.find((key) =>
      key.startsWith('group:'),
    )
    const groupName = firstGroup ? firstGroup.split(':')[1] : ''
    const rows = groupName
      ? usageRows.value.filter((r) => r.group_name === groupName)
      : usageRows.value
    const names = [...new Set(rows.map((r) => r.node))]
    const index = new Map(names.map((name, i) => [name, i]))
    return {
      chart: { type: 'line', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { type: 'datetime' },
      yAxis: {
        categories: names.map((n) => n.slice(0, 24)),
        min: -0.5,
        max: Math.max(0, names.length - 0.5),
        title: { text: undefined },
      },
      legend: { enabled: false },
      series: [
        {
          name: '当前节点',
          step: 'left',
          data: rows.map(
            (r) => [r.ts * 1000, index.get(r.node)] as [number, number],
          ),
          color: '#f08a5d',
        },
      ],
    }
  })

  const decisionOptions = computed<Highcharts.Options>(() => {
    const buckets: Record<number, number> = {}
    for (const d of decisions.value) {
      if (d.mode !== 'switch') continue
      const hour = Math.floor(d.ts / 3600) * 3600
      buckets[hour] = (buckets[hour] || 0) + 1
    }
    return {
      chart: { type: 'column', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { type: 'datetime' },
      yAxis: { title: { text: '次/小时' }, min: 0, allowDecimals: false },
      series: [
        {
          name: '切换次数',
          data: Object.entries(buckets).map(
            ([ts, value]) => [Number(ts) * 1000, value] as [number, number],
          ),
          color: '#9b8afb',
        },
      ],
    }
  })

  const quotaOptions = computed<Highcharts.Options>(() => {
    const rows = providers.value
      .map((p) => {
        const usage = providerUsage.value[p.name]
        if (usage && usage.remaining_pct != null) {
          return {
            name: p.name,
            remaining: Math.max(0, Math.min(100, Number(usage.remaining_pct))),
          }
        }
        const quota =
          (settings.value?.traffic_quotas || {})[`provider:${p.name}`] || {}
        const total = Number(quota.monthly_limit_gb || 0)
        const used = Number(quota.manual_used_monthly_gb || 0)
        return {
          name: p.name,
          remaining: total > 0 ? Math.round((100 * (total - used)) / total) : 0,
        }
      })
      .filter((r) => r.remaining > 0)
    return {
      chart: { type: 'bar', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { categories: rows.map((r) => r.name) },
      yAxis: { title: { text: '%' }, min: 0, max: 100 },
      legend: { enabled: false },
      series: [
        { name: '剩余', data: rows.map((r) => r.remaining), color: '#6fcf97' },
      ],
    }
  })

  const notifyOptions = computed<Highcharts.Options>(() => {
    const ok = notifyRows.value.filter((r) => r.ok).length
    const fail = notifyRows.value.length - ok
    return {
      chart: { type: 'pie', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      series: [
        {
          type: 'pie',
          name: '通知',
          data: [
            { name: '成功', y: ok, color: '#6fcf97' },
            { name: '失败', y: fail, color: '#eb5757' },
          ],
        },
      ],
    }
  })

  const providerTrafficOptions = computed<Highcharts.Options>(() => {
    const interval = Number(settings.value?.sampling?.poll_seconds || 60)
    const series: Highcharts.SeriesOptionsType[] = chartProviders.value.map(
      (provider, index) => ({
        type: 'area',
        name: provider.name,
        color: chartPalette[index % chartPalette.length],
        data: (metricSeries.value[`provider_down:${provider.name}`] || []).map(
          ([ts, value]) =>
            [ts * 1000, Math.round((value || 0) / interval)] as [
              number,
              number,
            ],
        ),
      }),
    )
    return {
      chart: { type: 'area', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { type: 'datetime' },
      yAxis: { title: { text: '下行 B/s' }, min: 0 },
      legend: { enabled: true },
      plotOptions: { area: { stacking: 'normal', lineWidth: 1 } },
      series,
    }
  })

  const ruleHitOptions = computed<Highcharts.Options>(() => {
    const buckets: Record<string, Record<number, number>> = {}
    const hours = new Set<number>()
    for (const decision of chartDecisions.value) {
      const match = /^rule(?:_global|_alert|_pause)?:(.+)$/.exec(
        decision.reason || '',
      )
      if (!match) continue
      const name = match[1]!
      const hour = Math.floor(decision.ts / 3600) * 3600
      hours.add(hour)
      if (!buckets[name]) buckets[name] = {}
      buckets[name][hour] = (buckets[name][hour] || 0) + 1
    }
    const sortedHours = [...hours].sort((a, b) => a - b)
    const series: Highcharts.SeriesOptionsType[] = Object.entries(buckets).map(
      ([name, values], index) => ({
        type: 'column',
        name,
        color: chartPalette[index % chartPalette.length],
        data: sortedHours.map(
          (hour) => [hour * 1000, values[hour] || 0] as [number, number],
        ),
      }),
    )
    return {
      chart: { type: 'column', backgroundColor: 'transparent' },
      credits: { enabled: false },
      title: { text: undefined },
      xAxis: { type: 'datetime' },
      yAxis: { title: { text: '命中次数' }, min: 0, allowDecimals: false },
      legend: { enabled: true },
      plotOptions: { column: { stacking: 'normal' } },
      series,
    }
  })
  return {
    chartRangeHours,
    chartSelection,
    notifyRows,
    loadCharts,
    trafficOptions,
    latencyCharts,
    heatmapGroups,
    connectionsOptions,
    tickOptions,
    scoreOptions,
    qualifiedOptions,
    distributionOptions,
    usageOptions,
    decisionOptions,
    quotaOptions,
    notifyOptions,
    providerTrafficOptions,
    ruleHitOptions,
  }
}
