<script setup lang="ts">
defineProps<{
  accessInfo: any
  setAccessList: (...args: any[]) => any
}>()

const settings = defineModel<any>('settings', { required: true })
</script>

<template>
  <!-- 14. node long-term stats db -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑭ 节点长期统计（独立数据库）</span>
      <span class="badge badge-ghost badge-xs"
        >只记录已启用策略组涉及的节点</span
      >
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        独立于上面的
        agent.db，长期记录节点延迟、评分、绿黄红走势，用于“节点统计”页的排行和详情图表。
        只记录“按组管理”中已启用策略组涉及的节点；节点连接参数变化会重新统计，节点消失会删除其档案。
        超过保留天数或数据库上限会自动删最旧数据；修改路径后下一次维护自动切换，不需要重启调度程序。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        <label class="flex items-center gap-2">
          <input
            v-model="settings.node_stats.enabled"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">启用节点长期统计</span>
            <span class="text-[11px] text-base-content/40">
              关闭后不写入长期统计数据库，已有历史保留但不再新增
            </span>
          </span>
        </label>
        <label class="flex flex-col gap-1 sm:col-span-2">
          独立数据库路径（留空 = 数据目录下的 node_stats.db）
          <input
            v-model="settings.node_stats.path"
            placeholder="/opt/router-ui/data/node_stats.db"
            class="input-bordered input input-sm"
          />
          <span class="text-[11px] text-base-content/40">
            单独存放长期统计，不与 agent.db 共用清理策略
          </span>
        </label>
        <label class="flex flex-col gap-1">
          数据库上限（MB）
          <input
            v-model.number="settings.node_stats.max_mb"
            type="number"
            min="20"
            max="5000"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            20–5000；超过后按最旧优先删除样本/快照/小时聚合并压缩
          </span>
        </label>
        <label class="flex flex-col gap-1">
          原始样本保留（天）
          <input
            v-model.number="settings.node_stats.raw_days"
            type="number"
            min="1"
            max="90"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–90；延迟折线图和绿黄红走势的原始明细保留天数
          </span>
        </label>
        <label class="flex flex-col gap-1">
          评分快照保留（天）
          <input
            v-model.number="settings.node_stats.snapshot_days"
            type="number"
            min="1"
            max="365"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–365；评分折线图快照保留天数
          </span>
        </label>
        <label class="flex flex-col gap-1">
          小时聚合保留（天）
          <input
            v-model.number="settings.node_stats.hourly_days"
            type="number"
            min="7"
            max="3650"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            7–3650；用于 30 天/半年/全部时间范围的走势图与长期排行
          </span>
        </label>
      </div>
    </details>
  </section>

  <!-- 15. access control -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑮ 访问控制（仅局域网）</span>
      <span class="badge badge-ghost badge-xs">
        当前来源 {{ accessInfo?.access?.source || '--' }}
      </span>
      <span
        v-if="accessInfo?.access"
        class="badge badge-xs"
        :class="
          accessInfo.access.loopback || accessInfo.access.lan
            ? 'badge-success'
            : 'badge-warning'
        "
      >
        {{
          accessInfo.access.loopback
            ? '本机'
            : accessInfo.access.lan
              ? '局域网'
              : '非局域网'
        }}
      </span>
      <span
        v-if="accessInfo?.access"
        class="badge badge-xs"
        :class="
          accessInfo.access.secret_export ? 'badge-success' : 'badge-warning'
        "
      >
        {{ accessInfo.access.secret_export ? '可导出密钥' : '密钥导出已限制' }}
      </span>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        51890 只对「本机 + 局域网」开放：公网来源一律 403，公网域名解析回内网的
        Host 头也会被拒绝（防 DNS
        重绑定）。含密钥的配置导出默认只能在路由器本机执行。保存后即时生效，不需要重启调度程序。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.enabled"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">启用访问控制</span>
            <span class="text-[11px] text-base-content/40"
              >关闭后不再限制（不建议）</span
            >
          </span>
        </label>
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.allow_private"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">允许局域网访问</span>
            <span class="text-[11px] text-base-content/40"
              >10/8、172.16/12、192.168/16、169.254、100.64、fc00::/7、fe80::/10</span
            >
          </span>
        </label>
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.allow_loopback"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">允许本机访问</span>
            <span class="text-[11px] text-base-content/40"
              >127.0.0.1 / ::1；本机脚本依赖它</span
            >
          </span>
        </label>
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.allow_local_subnets"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">允许路由器自身网段</span>
            <span class="text-[11px] text-base-content/40"
              >手机/电脑用路由器全局 IPv6 地址访问时也能通过</span
            >
          </span>
        </label>
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.host_check"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">校验 Host 头</span>
            <span class="text-[11px] text-base-content/40"
              >只接受 IP、单段主机名、.lan/.local/.home.arpa 等</span
            >
          </span>
        </label>
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.secret_export_local_only"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">含密钥导出仅限本机</span>
            <span class="text-[11px] text-base-content/40"
              >Telegram Token / mihomo Secret / CF API Token</span
            >
          </span>
        </label>
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.allow_secret_export_private"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">允许内网导出密钥</span>
            <span class="text-[11px] text-base-content/40"
              >开启后局域网设备也能导出明文密钥，请谨慎</span
            >
          </span>
        </label>
        <label class="flex items-center gap-2">
          <input
            v-model="settings.router.access.cors_any_origin"
            type="checkbox"
            class="toggle toggle-sm"
          />
          <span>
            <span class="block font-medium">CORS 允许任意来源</span>
            <span class="text-[11px] text-base-content/40"
              >默认关闭，只回显内网来源；一般不要开启</span
            >
          </span>
        </label>
        <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
          额外允许网段（逗号或空格分隔，可留空）
          <input
            :value="(settings.router.access.allow_networks || []).join(' ')"
            placeholder="例如 2408:8266:b321:1950::/64"
            class="input-bordered input input-sm"
            @change="setAccessList('allow_networks', $event)"
          />
          <span class="text-[11px] text-base-content/40"
            >用于非 RFC1918 的自定义网段；优先级高于默认判断</span
          >
        </label>
        <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
          拒绝网段（逗号或空格分隔，可留空）
          <input
            :value="(settings.router.access.deny_networks || []).join(' ')"
            placeholder="例如 10.10.10.66/32"
            class="input-bordered input input-sm"
            @change="setAccessList('deny_networks', $event)"
          />
          <span class="text-[11px] text-base-content/40"
            >优先级最高，命中即拒绝；可用于封禁某台 LAN 设备</span
          >
        </label>
        <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
          允许的 Host（逗号或空格分隔，可留空）
          <input
            :value="(settings.router.access.allowed_hosts || []).join(' ')"
            placeholder="例如 router.example.com"
            class="input-bordered input input-sm"
            @change="setAccessList('allowed_hosts', $event)"
          />
          <span class="text-[11px] text-base-content/40"
            >用域名访问面板时填这里；IP 与内网后缀无需填写</span
          >
        </label>
      </div>
    </details>
  </section>
</template>
