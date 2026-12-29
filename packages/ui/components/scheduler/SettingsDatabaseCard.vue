<script setup lang="ts">
defineProps<{
  storage: any
  saving: boolean
  loadStorage: (...args: any[]) => any
  restartAgent: (...args: any[]) => any
  saveSettings: (...args: any[]) => any
}>()

const settings = defineModel<any>('settings', { required: true })
</script>

<template>
  <!-- 12. database -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑫ 数据库与存储</span>
      <span v-if="storage" class="badge badge-ghost badge-xs">
        {{ storage.db_size_mb }} MB / {{ storage.limits?.max_mb }} MB
      </span>
      <span
        v-if="storage"
        class="badge badge-xs"
        :class="storage.writable ? 'badge-success' : 'badge-error'"
      >
        {{ storage.writable ? '当前目录可写' : '当前目录不可写' }}
      </span>
      <button class="btn btn-ghost btn-xs" @click="loadStorage">
        刷新存储信息
      </button>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        样本、评分快照、决策日志、CF 统计历史和连接负载统计都存在这个 SQLite
        数据库；超过上限或超过保留天数会自动清理最旧数据。
        修改数据库路径后需要重启调度程序，新路径是空库、旧数据不迁移（建议先在“配置备份与数据导出”里备份）。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
          数据库路径（留空 = 数据目录下的 agent.db）
          <input
            v-model="settings.database.path"
            placeholder="/opt/router-ui/data/agent.db"
            class="input-bordered input input-sm"
          />
        </label>
        <label class="flex flex-col gap-1">
          样本保留（天）
          <input
            v-model.number="settings.database.samples_days"
            type="number"
            min="1"
            max="30"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–30；保留原始延迟样本多少天，越大库越大
          </span>
        </label>
        <label class="flex flex-col gap-1">
          决策日志保留（天）
          <input
            v-model.number="settings.database.decisions_days"
            type="number"
            min="1"
            max="180"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–180；切换/规则/设置日志保留天数
          </span>
        </label>
        <label class="flex flex-col gap-1">
          评分快照保留（天）
          <input
            v-model.number="settings.database.snapshots_days"
            type="number"
            min="1"
            max="14"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–14；每 5 分钟一次的评分快照保留天数
          </span>
        </label>
        <label class="flex flex-col gap-1">
          数据库上限（MB）
          <input
            v-model.number="settings.database.max_mb"
            type="number"
            min="20"
            max="2000"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            20–2000；超限会删最旧一半样本并 VACUUM；不要超过磁盘剩余
          </span>
        </label>
        <label class="flex flex-col gap-1">
          CF 统计历史保留（天）
          <input
            v-model.number="settings.database.cf_days"
            type="number"
            min="1"
            max="365"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–365；每日请求数历史记录，供曲线和趋势查看
          </span>
        </label>
        <label class="flex flex-col gap-1">
          连接负载统计保留（天）
          <input
            v-model.number="settings.database.connection_days"
            type="number"
            min="1"
            max="60"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–60；按分钟聚合的连接负载历史保留天数
          </span>
        </label>
        <label class="flex flex-col gap-1">
          被动流量统计保留（天）
          <input
            v-model.number="settings.database.passive_days"
            type="number"
            min="1"
            max="90"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            1–90；流量观测页签的分钟级节点吞吐历史保留天数
          </span>
        </label>
      </div>

      <div v-if="storage?.candidates?.length" class="mt-3 overflow-auto">
        <table class="table table-xs">
          <thead>
            <tr>
              <th>候选目录</th>
              <th>存在</th>
              <th>可写</th>
              <th>可用 / 总量</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in storage.candidates" :key="item.path">
              <td class="break-all">{{ item.path }}</td>
              <td>{{ item.exists ? '是' : '否' }}</td>
              <td>
                <span
                  class="badge badge-xs"
                  :class="item.writable ? 'badge-success' : 'badge-error'"
                >
                  {{ item.writable ? '可写' : '不可写' }}
                </span>
              </td>
              <td>
                {{ item.free_gb ?? '--' }} / {{ item.total_gb ?? '--' }} GB
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="mt-3 flex flex-wrap items-center gap-2">
        <button
          class="btn btn-primary btn-sm"
          :disabled="saving"
          @click="saveSettings"
        >
          保存全部设置
        </button>
        <button
          class="btn btn-sm btn-warning"
          :disabled="saving"
          @click="restartAgent"
        >
          立即重启调度程序
        </button>
        <span class="text-base-content/40">
          重启由 procd 自动拉起，约 5 秒不可用；修改数据库路径后需重启才生效。
        </span>
      </div>
    </details>
  </section>
</template>
