import type { Ref } from 'vue'
import { computed } from 'vue'
import { toast } from 'vue-sonner'

export function useSchedulerEgress(options: {
  api: (path: string, options?: RequestInit) => Promise<any>
  settings: Ref<any>
  egressMeta: Ref<any>
}) {
  const { api, settings, egressMeta } = options
  async function loadEgressMeta() {
    try {
      egressMeta.value = await api('/api/egress/meta')
    } catch {
      // keep previous metadata if the endpoint is temporarily unavailable
    }
  }

  const egressGroupEntries = computed(() =>
    Object.entries(
      (settings.value?.egress?.groups || {}) as Record<string, any>,
    ),
  )

  function ensureEgressGroups() {
    if (!settings.value.egress) settings.value.egress = {}
    if (
      !settings.value.egress.groups ||
      typeof settings.value.egress.groups !== 'object'
    ) {
      settings.value.egress.groups = {}
    }
    return settings.value.egress.groups as Record<string, any>
  }

  function egressMetaGroup(name: string) {
    return (
      (egressMeta.value?.groups || []).find(
        (item: any) => item.name === name,
      ) || null
    )
  }

  function egressInternalGroup(name: string) {
    return (
      (egressMeta.value?.internal_groups || []).find(
        (item: any) => item.name === name,
      ) || null
    )
  }

  function cfAccountMatch(provider: string) {
    const accounts = settings.value?.cloudflare?.accounts || []
    return (
      accounts.find(
        (account: any) =>
          String(account?.name || '') === provider ||
          (account?.providers || []).map(String).includes(provider),
      ) || null
    )
  }

  function egressGroupOptions(current: string) {
    const names = (egressMeta.value?.groups || [])
      .filter((item: any) => item.can_egress || item.name === current)
      .map((item: any) => item.name)
    if (current && !names.includes(current)) names.unshift(current)
    return names
  }

  function egressProviderOptions(current: string) {
    const names = [...(egressMeta.value?.providers || [])]
    if (current && !names.includes(current)) names.unshift(current)
    return names
  }

  function egressInternalOptions(current: string) {
    const names = (egressMeta.value?.internal_groups || []).map(
      (item: any) => item.name,
    )
    if (current && !names.includes(current)) names.unshift(current)
    return names
  }

  function guessEgressProvider(groupName: string) {
    const meta = egressMetaGroup(groupName)
    const provs: string[] = meta?.providers || []
    if (provs.length === 1) return provs[0]
    const lower = String(groupName || '').toLowerCase()
    const byName = provs.find((provider) =>
      lower.includes(String(provider).toLowerCase()),
    )
    if (byName) return byName
    return provs[0] || egressMeta.value?.providers?.[0] || ''
  }

  function findHiddenEgressGroup(kind: 'rep' | 'probe', provider: string) {
    const names = (egressMeta.value?.internal_groups || []).map(
      (item: any) => item.name,
    )
    const key = String(provider || '').toLowerCase()
    if (!key) return ''
    const exact = `__${kind}_${key}`
    const exactHit = names.find((name: string) => name.toLowerCase() === exact)
    if (exactHit) return exactHit
    return (
      names.find(
        (name: string) =>
          name.toLowerCase().includes(`__${kind}`) &&
          name.toLowerCase().includes(key),
      ) || ''
    )
  }

  function autoFillEgressMapping(groupName: string) {
    const groups = ensureEgressGroups()
    const mapping = groups[groupName]
    if (!mapping) return
    const meta = egressMetaGroup(groupName)
    const provs: string[] = meta?.providers || []
    if (
      !mapping.provider ||
      (provs.length > 0 && !provs.includes(mapping.provider))
    ) {
      mapping.provider = guessEgressProvider(groupName)
    }
    if (!mapping.rep_group || !egressInternalGroup(mapping.rep_group)) {
      mapping.rep_group = findHiddenEgressGroup('rep', mapping.provider)
    }
    if (!mapping.probe_group || !egressInternalGroup(mapping.probe_group)) {
      mapping.probe_group = findHiddenEgressGroup('probe', mapping.provider)
    }
  }

  function addEgressGroup() {
    const groups = ensureEgressGroups()
    const used = new Set(Object.keys(groups))
    const candidate = (egressMeta.value?.groups || []).find(
      (item: any) => item.can_egress && !used.has(item.name),
    )
    if (!candidate) {
      toast.info('没有可添加的 -IPv4 出口策略组')
      return
    }
    groups[candidate.name] = {
      provider: guessEgressProvider(candidate.name),
      rep_group: '',
      probe_group: '',
    }
    autoFillEgressMapping(candidate.name)
  }

  function removeEgressGroup(name: string) {
    const groups = ensureEgressGroups()
    if (
      !confirm(
        `移除出口组映射「${name}」？保存后该组不再使用同 IP 分组与代表轮询。`,
      )
    )
      return
    delete groups[name]
    settings.value.egress.groups = { ...groups }
  }

  function renameEgressGroup(oldName: string, newName: string) {
    if (!newName || oldName === newName) return
    const groups = ensureEgressGroups()
    if (groups[newName]) {
      toast.warning('该策略组已经有出口映射')
      return
    }
    const mapping = { ...groups[oldName] }
    delete groups[oldName]
    groups[newName] = mapping
    settings.value.egress.groups = { ...groups }
    autoFillEgressMapping(newName)
  }

  function onEgressGroupSelect(oldName: string, event: Event) {
    renameEgressGroup(oldName, (event.target as HTMLSelectElement).value)
  }

  function onEgressProviderChange(groupName: string) {
    const mapping = ensureEgressGroups()[groupName]
    if (!mapping) return
    const rep = findHiddenEgressGroup('rep', mapping.provider)
    const probe = findHiddenEgressGroup('probe', mapping.provider)
    if (rep) mapping.rep_group = rep
    if (probe) mapping.probe_group = probe
  }

  function egressMappingStatus(groupName: string, mapping: any) {
    const items: { tone: 'ok' | 'warn' | 'error' | 'info'; text: string }[] = []
    if (!mapping?.provider) {
      items.push({ tone: 'error', text: '未选择 provider' })
    }
    const meta = egressMetaGroup(groupName)
    if (!meta) {
      items.push({ tone: 'error', text: '当前 mihomo 中不存在该策略组' })
    } else {
      if (!meta.can_egress) {
        items.push({
          tone: 'error',
          text: '该组没有 -IPv4 出口节点，无法启用同 IP 分组',
        })
      } else {
        items.push({
          tone: 'ok',
          text: `检测到 ${meta.ipv4_node_count} 个 -IPv4 节点 / ${meta.ip_count} 个 IP`,
        })
      }
      if (meta.type && meta.type !== 'Selector') {
        items.push({
          tone: 'warn',
          text: `策略组类型是 ${meta.type}，自动切换只支持 Selector`,
        })
      }
    }
    if (mapping?.provider) {
      const account = cfAccountMatch(mapping.provider)
      if (account) {
        items.push({
          tone: 'ok',
          text: `CF 账户已关联：${account.name}（可读用量/80% 暂停）`,
        })
      } else {
        items.push({
          tone: 'warn',
          text: `CF 账户未关联：到资源页 CF 账户的 providers 加入 ${mapping.provider}，否则没有用量和 80% 暂停`,
        })
      }
    }
    if (mapping?.rep_group) {
      const internal = egressInternalGroup(mapping.rep_group)
      if (!internal || !internal.node_count) {
        items.push({
          tone: 'warn',
          text: 'rep_group 为空或不存在，将自动使用动态代表模式',
        })
      } else {
        items.push({
          tone: 'ok',
          text: `代表组正常（${internal.node_count} 节点）`,
        })
      }
    } else {
      items.push({
        tone: 'info',
        text: '未填代表组：自动按 IP 动态选代表',
      })
    }
    if (mapping?.probe_group) {
      const internal = egressInternalGroup(mapping.probe_group)
      if (!internal || !internal.node_count) {
        items.push({
          tone: 'error',
          text: 'probe_group 为空或不存在：故障/兄弟单测不可用',
        })
      } else {
        items.push({
          tone: 'ok',
          text: `单测组正常（${internal.node_count} 节点）`,
        })
      }
    } else {
      items.push({
        tone: 'error',
        text: '缺少 probe_group：故障补测/兄弟补测无法执行',
      })
    }
    return items
  }

  function egressStatusClass(tone: string) {
    if (tone === 'ok') return 'bg-success/15 text-success'
    if (tone === 'warn') return 'bg-warning/15 text-warning'
    if (tone === 'error') return 'bg-error/15 text-error'
    return 'bg-info/15 text-info'
  }
  return {
    egressGroupEntries,
    ensureEgressGroups,
    egressMetaGroup,
    egressInternalGroup,
    cfAccountMatch,
    egressGroupOptions,
    egressProviderOptions,
    egressInternalOptions,
    guessEgressProvider,
    findHiddenEgressGroup,
    autoFillEgressMapping,
    addEgressGroup,
    removeEgressGroup,
    renameEgressGroup,
    onEgressGroupSelect,
    onEgressProviderChange,
    egressMappingStatus,
    egressStatusClass,
    loadEgressMeta,
  }
}
