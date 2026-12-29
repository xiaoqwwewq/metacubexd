<script setup lang="ts">
defineProps<{
  error: any
  groups: any[]
  poolGroups: any[]
  targetGroupNames: any[]
  saving: boolean
  saveTelegram: (...args: any[]) => any
  testTelegram: (...args: any[]) => any
}>()

const settings = defineModel<any>('settings', { required: true })
</script>

<template>
  <!-- 9. groups opt-in -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑨ 按组管理</span>
      <label class="flex cursor-pointer items-center gap-1">
        <input
          v-model="settings.manage_all_groups"
          type="checkbox"
          class="toggle toggle-xs"
        />
        管理所有策略组
      </label>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        “管理所有策略组”开启时忽略下面勾选、所有 Selector
        组都纳入自动调度的管理范围；
        关闭时只有勾选“管理”的组会被自动切换（状态页仍展示所有组推荐）。
        “冻结”=允许手动切换后冻结该组；“仅规则”=关闭该组的自动评分选择，只由规则切换它。
      </p>
      <details class="mb-2">
        <summary
          class="sub-toggle cursor-pointer text-[11px] text-base-content/50"
        >
          <span class="when-closed"
            >▸ 策略组列表（管理 / 冻结 / 仅规则，点击展开勾选）</span
          >
          <span class="when-open">▾ 收起策略组列表</span>
        </summary>
        <div class="grid grid-cols-1 gap-1 sm:grid-cols-2 lg:grid-cols-3">
          <div
            v-for="name in targetGroupNames"
            :key="name"
            class="flex items-center gap-2 truncate rounded-lg bg-base-100/30 px-2 py-1"
          >
            <label
              class="flex cursor-pointer items-center gap-1"
              title="纳入智能调度管理：自动评分和规则都可切换该组"
            >
              <input
                v-model="settings.groups[name].enabled"
                type="checkbox"
                class="checkbox checkbox-xs"
              />
              <span>管理</span>
            </label>
            <label
              class="flex cursor-pointer items-center gap-1"
              title="允许手动切换后冻结该组；取消勾选则手动切该组不冻结"
            >
              <input
                v-model="settings.groups[name].freeze_enabled"
                type="checkbox"
                class="checkbox checkbox-xs"
              />
              <span>冻结</span>
            </label>
            <label
              class="flex cursor-pointer items-center gap-1"
              title="仅规则：关闭自动评分选择，只由规则切换；适合流量均摊的叶子机场组"
            >
              <input
                v-model="settings.groups[name].rule_only"
                type="checkbox"
                class="checkbox checkbox-xs"
              />
              <span>仅规则</span>
            </label>
            <span class="truncate text-base-content/70" :title="name">{{
              name
            }}</span>
          </div>
        </div>
      </details>

      <details v-if="poolGroups.length" class="mt-3">
        <summary
          class="sub-toggle cursor-pointer text-[11px] text-base-content/50"
        >
          <span class="when-closed"
            >▸ 候选池配置（仅“组套组”的组，点击展开）</span
          >
          <span class="when-open">▾ 收起候选池配置</span>
        </summary>

        <div class="mb-1 text-base-content/50">
          候选池（仅“组套组”的组，如 🚀
          节点选择）：白名单优先，只从勾选的直接子组里选；候选池为空时用“空池兜底组”，再没有就回到全部直接成员。
        </div>
        <div
          v-for="g in poolGroups"
          :key="g.name"
          class="mb-2 rounded-xl bg-base-100/40 p-2"
        >
          <details>
            <summary class="cursor-pointer">
              {{ g.name }} · 已选
              {{ settings.groups[g.name]?.candidates?.length || 0 }} /
              {{ g.direct_groups?.length || 0 }}
              <span
                v-if="settings.groups[g.name]?.fallback_group"
                class="text-base-content/50"
              >
                · 空池兜底 {{ settings.groups[g.name].fallback_group }}
              </span>
            </summary>
            <div class="mt-2 flex flex-wrap gap-2">
              <label
                v-for="child in g.direct_groups"
                :key="child"
                class="flex cursor-pointer items-center gap-1"
              >
                <input
                  v-model="settings.groups[g.name].candidates"
                  type="checkbox"
                  class="checkbox checkbox-xs"
                  :value="child"
                />
                <span>{{ child }}</span>
              </label>
            </div>
            <label class="mt-2 flex flex-wrap items-center gap-1">
              空池兜底策略组
              <select
                v-model="settings.groups[g.name].fallback_group"
                class="select-bordered select select-xs"
              >
                <option value="">不设置（回到全部直接成员）</option>
                <option
                  v-for="child in g.direct_groups"
                  :key="child"
                  :value="child"
                >
                  {{ child }}
                </option>
              </select>
              <span class="text-base-content/40">
                候选池为空时才用这个兜底子组
              </span>
            </label>
          </details>
        </div>
      </details>
      <details class="mt-3">
        <summary
          class="sub-toggle cursor-pointer text-[11px] text-base-content/50"
        >
          <span class="when-closed"
            >▸ 组级颜色阈值覆盖（留空继承全局；只影响该组推荐和规则解析，比如
            cf456 整体偏慢可单独放宽）</span
          >
          <span class="when-open">▾ 收起组级颜色阈值覆盖</span>
        </summary>

        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div
            v-for="name in targetGroupNames"
            :key="`ct-${name}`"
            class="rounded-xl bg-base-100/40 p-2"
          >
            <div class="mb-1 truncate font-medium" :title="name">
              {{ name }}
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <label class="flex items-center gap-1">
                绿≤
                <input
                  v-model.number="
                    settings.groups[name].color_thresholds.green_max_ms
                  "
                  type="number"
                  placeholder="继承"
                  class="input-bordered input w-16 input-xs"
                />
              </label>
              <label class="flex items-center gap-1">
                黄≤
                <input
                  v-model.number="
                    settings.groups[name].color_thresholds.yellow_max_ms
                  "
                  type="number"
                  placeholder="继承"
                  class="input-bordered input w-16 input-xs"
                />
              </label>
              <span class="text-[11px] text-base-content/40">
                留空=用全局；填数字=该组单独生效
              </span>
            </div>
          </div>
        </div>
      </details>
    </details>
  </section>

  <!-- 10. telegram -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑩ Telegram 通知</span>
      <span class="badge badge-ghost badge-xs">可选，按事件推送手机</span>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        Token 只存路由器、页面不返回明文（留空不修改）；默认通过本机 7890
        代理发送；每小时上限限制自动通知频率，避免刷屏。
        事件：switch=实际切换、fallback=兜底切换、freeze=手动冻结、error=程序异常、rule=规则通知、failure=连续失败、provider_update=机场更新。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <label class="flex items-center gap-2">
          <input
            v-model="settings.telegram.enabled"
            type="checkbox"
            class="toggle toggle-sm"
          />
          启用
        </label>
        <label class="flex flex-col gap-1">
          Bot Token
          <input
            v-model="settings.telegram.token"
            type="password"
            :placeholder="
              settings._secrets_configured?.telegram_token
                ? '已配置，留空不修改'
                : '未配置'
            "
            class="input-bordered input input-sm"
          />
        </label>
        <label class="flex flex-col gap-1">
          Chat ID
          <input
            v-model="settings.telegram.chat_id"
            class="input-bordered input input-sm"
          />
        </label>
        <label class="flex flex-col gap-1">
          代理地址
          <input
            v-model="settings.telegram.proxy"
            class="input-bordered input input-sm"
          />
          <span class="text-[11px] text-base-content/40">
            默认 http://127.0.0.1:7890；留空则直连 Telegram API
          </span>
        </label>
      </div>
      <div class="mt-3 flex flex-wrap items-center gap-3">
        <label
          v-for="(value, key) in settings.telegram.events"
          :key="key"
          class="flex cursor-pointer items-center gap-1 rounded-lg border border-base-content/10 px-2 py-1"
        >
          <input
            v-model="settings.telegram.events[key]"
            type="checkbox"
            class="checkbox checkbox-xs"
          />
          {{ key }}
        </label>
        <label class="flex items-center gap-1">
          每小时最多通知
          <input
            v-model.number="settings.telegram.max_per_hour"
            type="number"
            min="1"
            max="200"
            class="input-bordered input w-16 input-xs"
          />
        </label>
        <button class="btn btn-sm" :disabled="saving" @click="saveTelegram">
          保存通知
        </button>
        <button class="btn btn-ghost btn-sm" @click="testTelegram">
          发测试消息
        </button>
      </div>
    </details>
  </section>
</template>
