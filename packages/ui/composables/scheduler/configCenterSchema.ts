export type Selection =
  | { kind: 'sub'; section: string; sub: string }
  | { kind: 'list'; section: string; key: string }
  | {
      kind: 'item'
      section: string
      key: string
      itemKey?: string
      index?: number
    }
  | { kind: 'rules' }
  | { kind: 'rule-providers' }
  | { kind: 'sub-rules' }
  | { kind: 'other' }

export const SECTION_TREE: any[] = [
  {
    key: 'general',
    title: '全局与入站',
    prefix: '',
    subs: [
      {
        key: 'base',
        title: '基础设置',
        fields: [
          'mode',
          'log-level',
          'ipv6',
          'unified-delay',
          'tcp-concurrent',
          'find-process-mode',
          'keep-alive-interval',
          'keep-alive-idle',
          'disable-keep-alive',
        ],
      },
      {
        key: 'ports',
        title: '端口与入站',
        fields: [
          'port',
          'socks-port',
          'mixed-port',
          'redir-port',
          'tproxy-port',
          'allow-lan',
          'bind-address',
          'authentication',
          'skip-auth-prefixes',
        ],
      },
      {
        key: 'api',
        title: '外部控制与 UI',
        fields: [
          'external-controller',
          'external-controller-cors',
          'external-ui',
          'external-ui-name',
          'external-ui-url',
          'external-doh-server',
        ],
      },
      {
        key: 'perf',
        title: '性能与缓存',
        fields: [
          'profile',
          'geodata-loader',
          'geodata-mode',
          'geo-auto-update',
          'geo-update-interval',
          'geox-url',
          'etag-support',
          'interface-name',
          'routing-mark',
        ],
      },
    ],
  },
  {
    key: 'dns',
    title: 'DNS',
    prefix: 'dns.',
    subs: [
      {
        key: 'base',
        title: '基础',
        fields: [
          'enable',
          'listen',
          'ipv6',
          'enhanced-mode',
          'respect-rules',
          'prefer-h3',
          'use-hosts',
          'use-system-hosts',
          'cache-algorithm',
        ],
      },
      {
        key: 'fakeip',
        title: 'FakeIP',
        fields: [
          'fake-ip-range',
          'fake-ip-range6',
          'fake-ip-ttl',
          'fake-ip-filter-mode',
          'fake-ip-filter',
        ],
      },
      {
        key: 'upstream',
        title: '上游 DNS',
        fields: [
          'default-nameserver',
          'nameserver',
          'direct-nameserver',
          'proxy-server-nameserver',
          'direct-nameserver-follow-policy',
          'nameserver-policy',
          'proxy-server-nameserver-policy',
          'fallback',
          'fallback-filter',
        ],
      },
    ],
  },
  {
    key: 'sniffer',
    title: '嗅探',
    prefix: 'sniffer.',
    subs: [
      {
        key: 'all',
        title: '嗅探设置',
        fields: [
          'enable',
          'override-destination',
          'force-dns-mapping',
          'parse-pure-ip',
          'sniff',
          'skip-domain',
          'skip-src-address',
          'skip-dst-address',
        ],
      },
    ],
  },
  {
    key: 'providers',
    title: '代理提供商',
    dynamic: 'proxy-providers',
    itemType: 'provider',
    basePath: 'proxy-providers[]',
  },
  {
    key: 'proxies',
    title: '节点',
    dynamic: 'proxies',
    itemType: 'proxy',
    basePath: 'proxies[]',
  },
  {
    key: 'groups',
    title: '策略组',
    dynamic: 'proxy-groups',
    itemType: 'group',
    basePath: 'proxy-groups[]',
  },
  { key: 'rules', title: '规则与规则集', children: true },
  {
    key: 'listeners',
    title: 'Listeners 入站',
    dynamic: 'listeners',
    itemType: 'listener',
    basePath: 'listeners[]',
  },
  { key: 'other', title: '其它 / 扩展字段', other: true },
]
