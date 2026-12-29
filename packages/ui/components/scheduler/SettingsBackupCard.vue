<script setup lang="ts">
import { ref } from 'vue'

defineProps<{
  saving: boolean
  dbStats: any
  exportGroups: string[]
  exportProviders: string[]
  groups: any[]
  providers: any[]
  fmtTime: (...args: any[]) => any
  backupDb: (...args: any[]) => any
  downloadConfig: (...args: any[]) => any
  downloadDiagnostic: (...args: any[]) => any
  exportPack: (...args: any[]) => any
  loadDbStats: (...args: any[]) => any
  pruneDb: (...args: any[]) => any
  toggleExportGroup: (...args: any[]) => any
  toggleExportProvider: (...args: any[]) => any
  importConfig: (...args: any[]) => any
}>()

const configFileInput = ref<HTMLInputElement | null>(null)

function pickConfigFile() {
  configFileInput.value?.click()
}
</script>

<template>
  <!-- 13. config backup / node data export -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑬ 配置备份与数据导出</span>
      <button
        class="btn btn-ghost btn-xs"
        :disabled="saving"
        @click="downloadDiagnostic"
      >
        下载诊断包
      </button>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-2 text-base-content/50">
        导出配置默认脱敏（不含 Telegram Token / mihomo Secret / CF API
        Token）；导入前自动备份旧配置，敏感字段留空保持现有。
        节点数据包用于离线模拟和研究：包含节点清单、原始测速时间线、评分快照、当前配置和规则。
      </p>
      <div class="flex flex-wrap items-center gap-2">
        <button class="btn btn-sm" @click="downloadConfig(false)">
          导出配置（脱敏）
        </button>
        <button class="btn btn-ghost btn-sm" @click="downloadConfig(true)">
          导出配置（含敏感）
        </button>
        <button class="btn btn-sm" :disabled="saving" @click="pickConfigFile">
          导入配置
        </button>
        <input
          ref="configFileInput"
          type="file"
          accept=".json,application/json"
          class="hidden"
          @change="importConfig"
        />
        <button class="btn btn-sm" :disabled="saving" @click="backupDb">
          备份数据库
        </button>
        <button
          class="btn btn-ghost btn-sm"
          :disabled="saving"
          @click="pruneDb"
        >
          立即清理数据库
        </button>
        <button class="btn btn-ghost btn-sm" @click="loadDbStats">
          刷新清理统计
        </button>
      </div>
      <div v-if="dbStats" class="mt-2 text-base-content/60">
        库大小 {{ dbStats.size_mb }} MB / {{ dbStats.limits?.max_mb }} MB · 样本
        {{ dbStats.tables?.samples ?? '--' }} 条 · 决策
        {{ dbStats.tables?.decisions ?? '--' }} 条 · 快照
        {{ dbStats.tables?.node_score_snapshots ?? '--' }} 条
        <span v-if="dbStats.last_prune">
          · 上次清理 {{ fmtTime(dbStats.last_prune.ts) }}，删除样本
          {{ dbStats.last_prune.deleted?.samples ?? 0 }} 条，库
          {{ dbStats.last_prune.size_mb ?? '--' }} MB
        </span>
      </div>

      <div class="mt-3 rounded-xl bg-base-100/40 p-2">
        <div class="mb-2 font-medium">
          节点数据包导出（ZIP：节点清单 / 测速时间线 / 评分快照 / 当前配置）
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div>
            <div class="mb-1 text-base-content/50">策略组</div>
            <div class="max-h-28 space-y-1 overflow-auto">
              <label
                v-for="g in groups.filter((x) => x.name !== 'GLOBAL')"
                :key="`eg-${g.name}`"
                class="flex cursor-pointer items-center gap-1"
              >
                <input
                  type="checkbox"
                  class="checkbox checkbox-xs"
                  :checked="exportGroups.includes(g.name)"
                  @change="toggleExportGroup(g.name)"
                />
                <span class="truncate" :title="g.name">{{ g.name }}</span>
              </label>
            </div>
          </div>
          <div>
            <div class="mb-1 text-base-content/50">代理提供商</div>
            <div class="max-h-28 space-y-1 overflow-auto">
              <label
                v-for="p in providers"
                :key="`ep-${p.name}`"
                class="flex cursor-pointer items-center gap-1"
              >
                <input
                  type="checkbox"
                  class="checkbox checkbox-xs"
                  :checked="exportProviders.includes(p.name)"
                  @change="toggleExportProvider(p.name)"
                />
                <span class="truncate" :title="p.name">{{ p.name }}</span>
              </label>
            </div>
          </div>
        </div>
        <div class="mt-2 flex flex-wrap items-center gap-2">
          <button class="btn btn-primary btn-sm" @click="exportPack">
            导出节点数据包
          </button>
          <span class="text-base-content/40">
            用于离线分析和本地模拟；不修改路由器设置，只读取数据库与当前内核状态。
          </span>
        </div>
      </div>
    </details>
  </section>
</template>
