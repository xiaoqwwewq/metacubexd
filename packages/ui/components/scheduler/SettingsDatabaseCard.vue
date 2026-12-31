<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  storage: any
  dbStats: any
  saving: boolean
  loadStorage: (...args: any[]) => any
  loadDbStats: (...args: any[]) => any
  restartAgent: (...args: any[]) => any
  saveSettings: (...args: any[]) => any
}>()

const settings = defineModel<any>('settings', { required: true })

const ROLL_STATE_TEXT: Record<string, string> = {
  idle: '空闲（未到阈值）',
  mirroring: '双写中',
  switching: '切换中',
  switched: '已切换，等待清理旧库',
}
const ROLL_ACTION_TEXT: Record<string, string> = {
  begin: '建新库并开始双写',
  switch: '切换到新库',
  cleanup: '已删除旧库',
  abort: '已中止',
}
const rollStateText = computed(
  () =>
    ROLL_STATE_TEXT[props.dbStats?.roll?.state] ||
    props.dbStats?.roll?.state ||
    '--',
)
const rollBadgeClass = computed(() => {
  const st = props.dbStats?.roll?.state
  if (st === 'mirroring' || st === 'switched') return 'badge-warning'
  if (st === 'switching') return 'badge-info'
  return 'badge-ghost'
})
const rollHistory = computed<any[]>(() => props.dbStats?.roll_history || [])
const rollActionLabel = ROLL_ACTION_TEXT

function fmtTime(ts: number) {
  if (!ts) return '--'
  const d = new Date(ts * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
function rollEventText(ev: any) {
  if (ev.action === 'begin')
    return `库 ${ev.size_mb ?? '--'} / ${ev.cap_mb ?? '--'} MB，预热 ${ev.warm_ms ?? '--'} ms`
  if (ev.action === 'switch')
    return `旧库 ${ev.prev_mb ?? '--'} MB → ${ev.prev || '--'}；切换 ${ev.switch_ms ?? '--'} ms；双写持续约 ${Math.round((ev.mirror_age_sec || 0) / 60)} 分钟`
  if (ev.action === 'cleanup')
    return `已删 ${ev.prev || '--'}（切换后约 ${Math.round((ev.age_sec || 0) / 60)} 分钟，无报错）`
  if (ev.action === 'abort') return `原因：${ev.reason || '--'}`
  return JSON.stringify(ev)
}
async function refreshRoll() {
  await Promise.all([props.loadDbStats(), props.loadStorage()])
}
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

      <div class="mt-4 rounded-xl border border-base-content/10 p-3">
        <div class="mb-1 flex flex-wrap items-center gap-2">
          <span class="font-medium"
            >双库滚动（自动换库，避免大库原地 VACUUM）</span
          >
          <label class="flex cursor-pointer items-center gap-1">
            <input
              v-model="settings.database.roll_enabled"
              type="checkbox"
              class="toggle toggle-xs"
            />
            启用
          </label>
          <span
            v-if="dbStats?.roll"
            class="badge badge-xs"
            :class="rollBadgeClass"
          >
            当前：{{ rollStateText }} · {{ dbStats.roll.size_mb }} /
            {{ dbStats.roll.cap_mb }} MB（{{ dbStats.roll.pct }}%）
          </span>
          <button class="btn btn-ghost btn-xs" @click="refreshRoll">
            刷新滚动状态
          </button>
        </div>
        <p class="mb-2 text-[11px] text-base-content/50">
          库文件达到上限的“建新库阈值”时创建 agent.db.next：拷入运行状态 + 最近
          N
          小时的窗口数据并预热，随后所有写入同时进两库；到“切换阈值”时瞬间切到新库，旧库改名
          .prev-时间戳；切换后正常运行“清理等待”秒且无报错就删除旧库。事件写入
          decisions（db_roll_*）并在下方列出。
        </p>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <label class="flex flex-col gap-1">
            建新库阈值（%）
            <input
              v-model.number="settings.database.roll_start_pct"
              type="number"
              min="10"
              max="80"
              step="1"
              class="input-bordered input w-20 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              10–80；达到上限的该百分比时建 next 并开始双写
            </span>
          </label>
          <label class="flex flex-col gap-1">
            切换阈值（%）
            <input
              v-model.number="settings.database.roll_switch_pct"
              type="number"
              min="40"
              max="98"
              step="1"
              class="input-bordered input w-20 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              40–98，必须大于建新库阈值；达到即切到 next
            </span>
          </label>
          <label class="flex flex-col gap-1">
            预热窗口（小时）
            <input
              v-model.number="settings.database.roll_warm_hours"
              type="number"
              min="0.5"
              max="24"
              step="0.5"
              class="input-bordered input w-20 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              0.5–24；建 next 时拷多久的样本/快照过去
            </span>
          </label>
          <label class="flex flex-col gap-1">
            切换后清理等待（秒）
            <input
              v-model.number="settings.database.roll_cleanup_sec"
              type="number"
              min="0"
              max="86400"
              step="10"
              class="input-bordered input w-24 input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              0–86400；切换后正常无报错多久才删旧库并记日志
            </span>
          </label>
        </div>
        <div
          v-if="dbStats?.roll"
          class="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-base-content/60"
        >
          <span
            >状态：<b>{{ rollStateText }}</b></span
          >
          <span v-if="dbStats.roll.mirror">
            双写：{{ dbStats.roll.mirror.active ? '进行中' : '未开启' }} · 写入
            {{ dbStats.roll.mirror.writes }} · 错误
            {{ dbStats.roll.mirror.errors }}
          </span>
          <span v-if="dbStats.roll.started_at">
            开始：{{ fmtTime(dbStats.roll.started_at) }}
          </span>
          <span v-if="dbStats.roll.warm_ms != null">
            预热 {{ dbStats.roll.warm_ms }} ms
          </span>
          <span v-if="dbStats.roll.switched_at">
            切换：{{ fmtTime(dbStats.roll.switched_at) }}
          </span>
          <span v-if="dbStats.roll.prev">旧库：{{ dbStats.roll.prev }}</span>
          <span v-if="dbStats.roll.mirror?.last_error" class="text-error">
            最近错误：{{ dbStats.roll.mirror.last_error }}
          </span>
        </div>
        <div v-if="rollHistory.length" class="mt-2 max-h-40 overflow-auto">
          <table class="table table-xs">
            <thead>
              <tr>
                <th>时间</th>
                <th>事件</th>
                <th>详情</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(ev, i) in rollHistory" :key="i">
                <td class="whitespace-nowrap">{{ fmtTime(ev.ts) }}</td>
                <td class="whitespace-nowrap">
                  {{ rollActionLabel[ev.action] || ev.action }}
                </td>
                <td class="break-all">{{ rollEventText(ev) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="mt-2 text-[11px] text-base-content/40">
          还没有滚动事件（达到建新库阈值后会出现 begin / switch / cleanup /
          abort 记录）。
        </div>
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
