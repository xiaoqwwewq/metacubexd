<script setup lang="ts">
defineProps<{
  status: any
  saving: boolean
  fmtTime: (...args: any[]) => any
  endDryRun: (...args: any[]) => any
  resetDryRun: (...args: any[]) => any
}>()

const settings = defineModel<any>('settings', { required: true })
</script>

<template>
  <!-- 6. freeze / dry run -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑥ 冻结与干跑</span>
      <span class="badge badge-ghost badge-xs">保护人工操作与首次上线</span>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        冻结：你在面板手动切换某个策略组后，该组暂时不自动切换；
        干跑：新开启自动切换后先只记录“会怎么切”不真正切。
      </p>
      <div class="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div class="flex flex-col gap-1">
          <label class="flex items-center gap-1">
            <input
              v-model="settings.freeze.enabled"
              type="checkbox"
              class="toggle toggle-xs"
            />
            手动切换后冻结
          </label>
          <span class="text-[11px] text-base-content/40">
            开启后手动切组会锁定该组；关闭后手动切换不会冻结
          </span>
        </div>
        <label class="flex flex-col gap-1">
          冻结时长（小时）
          <input
            v-model.number="settings.freeze.hours"
            type="number"
            min="0"
            max="72"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            0–72；从最后一次手动切换开始算，期满自动恢复智能接管
          </span>
        </label>
        <label class="flex flex-col gap-1">
          干跑时长（小时）
          <input
            v-model.number="settings.dry_run.hours"
            type="number"
            min="0"
            max="168"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            0=不干跑；开启自动切换时从此刻起只观察记录、不真实切换
          </span>
        </label>
        <div class="flex flex-col gap-1 text-base-content/50">
          <span>当前干跑状态</span>
          <span v-if="status?.dry_run?.active" class="text-[11px]">
            干跑中：到 {{ fmtTime(status.dry_run.until) }}
          </span>
          <span v-else class="text-[11px]">当前不在干跑</span>
        </div>
      </div>
      <div class="flex flex-wrap gap-2">
        <button
          class="btn btn-ghost btn-xs"
          :disabled="saving"
          @click="resetDryRun"
        >
          重置干跑
        </button>
        <button
          class="btn btn-ghost btn-xs"
          :disabled="saving"
          @click="endDryRun"
        >
          提前结束干跑
        </button>
      </div>
    </details>
  </section>

  <!-- 7. anti flap + rule execution -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑦ 防抖与规则执行方式</span>
      <span class="badge badge-ghost badge-xs"
        >避免来回切、控制每轮改几个组</span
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
        普通冷却和每小时上限约束“自动评分切换”和“普通规则切换”；领先分数与连续确认轮数只约束自动评分切换。
        标记为“紧急”的规则使用下面的紧急开关/紧急冷却/紧急上限，可绕过普通冷却与冻结，用于当前节点真正故障时快速切走；普通规则动作选“最佳叶子/集合”时，当前节点在目标内且领先不足“规则组内领先门槛”会保持当前，避免同分乱切。
      </p>
      <div class="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label class="flex flex-col gap-1">
          切换冷却（秒）
          <input
            v-model.number="settings.anti_flap.cooldown_sec"
            type="number"
            min="0"
            max="86400"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            同一个目标组切换后多少秒内不再切；0=关闭冷却；当前 900 秒=15 分钟
          </span>
        </label>
        <label class="flex flex-col gap-1">
          每小时最多切（次/组）
          <input
            v-model.number="settings.anti_flap.max_switches_per_hour"
            type="number"
            min="1"
            max="100"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            每个目标组最近 60 分钟最多切几次；不是所有组合计；当前 3
          </span>
        </label>
        <label class="flex flex-col gap-1">
          领先分数（分）
          <input
            v-model.number="settings.anti_flap.margin"
            type="number"
            min="0"
            max="100"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            仅自动评分切换：新推荐必须比当前高多少分才切；不影响规则
          </span>
        </label>
        <label class="flex flex-col gap-1">
          连续确认轮数
          <input
            v-model.number="settings.anti_flap.confirm_rounds"
            type="number"
            min="1"
            max="10"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            仅自动评分切换：推荐结果连续几轮一致才切；规则不需要等确认
          </span>
        </label>
        <label class="flex flex-col gap-1">
          规则组内领先门槛（分）
          <input
            v-model.number="settings.anti_flap.rule_margin"
            type="number"
            min="0"
            max="100"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            规则动作选“最佳叶子/集合”时，当前节点已在目标内且领先不足此分则保持当前；当前不在目标内（流量均摊）或当前不合格时不受限；0=关闭
          </span>
        </label>
        <label class="flex flex-col gap-1">
          紧急规则使用独立冷却
          <span class="flex items-center gap-1">
            <input
              v-model="settings.anti_flap.emergency_enabled"
              type="checkbox"
              class="toggle toggle-xs"
            />
            <span class="text-[11px] text-base-content/50">
              开启后 emergency=true 的规则走下方紧急冷却，不受普通 300
              秒冷却限制
            </span>
          </span>
        </label>
        <label class="flex flex-col gap-1">
          紧急切换冷却（秒）
          <input
            v-model.number="settings.anti_flap.emergency_cooldown_sec"
            type="number"
            min="0"
            max="3600"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            紧急规则切换后多少秒内不再紧急切；建议 60；0=不限制（不建议）
          </span>
        </label>
        <label class="flex flex-col gap-1">
          紧急每小时最多切（次/组）
          <input
            v-model.number="settings.anti_flap.emergency_max_switches_per_hour"
            type="number"
            min="1"
            max="100"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            防止候选节点也故障时反复切；建议 12–15
          </span>
        </label>
      </div>
      <div class="rounded-xl bg-base-100/40 p-3">
        <div class="mb-2 font-medium text-base-content/80">
          规则执行模式（与“规则画布”顶部同一配置）
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label class="flex flex-col gap-1">
            优先级模式
            <select
              v-model="settings.rule_priority_mode"
              class="select-bordered select select-xs"
            >
              <option value="per_target">
                B 并行（按目标组各自第一条命中）
              </option>
              <option value="global">A 保守（一轮只执行一条规则）</option>
            </select>
            <span class="text-[11px] text-base-content/40">
              per_target= 每个目标组各自取从上往下第一条命中，互不阻塞；global=
              一轮只执行最靠前的一条命中规则
            </span>
          </label>
          <label class="flex flex-col gap-1">
            每轮最多改几个目标组
            <input
              v-model.number="settings.max_targets_per_round"
              type="number"
              min="1"
              max="10"
              class="input-bordered input w-24 input-xs"
              :disabled="settings.rule_priority_mode === 'global'"
            />
            <span class="text-[11px] text-base-content/40">
              仅 B 并行模式生效，1–10；当前 6 正好覆盖全部 6
              个可切目标组；改小会让部分组延后到下一轮；紧急规则可突破；global
              模式最多改 1 个组
            </span>
          </label>
        </div>
      </div>
    </details>
  </section>

  <!-- 8. UI / logs -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">⑧ 界面与日志显示</span>
      <span class="badge badge-ghost badge-xs">只影响页面体验</span>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        这两个参数只影响“规则目录体检自动刷新”的页面刷新和相同规则日志去重，不影响评分与切换本身。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label class="flex flex-col gap-1">
          规则目录体检自动刷新（秒，0=关闭）
          <input
            v-model.number="settings.ui.rule_preview_refresh_sec"
            type="number"
            min="0"
            max="300"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            0–300；小=体检结果更及时但请求更多；0=不自动刷新
          </span>
        </label>
        <label class="flex flex-col gap-1">
          日志去重（分钟）
          <input
            v-model.number="settings.ui.log_dedupe_minutes"
            type="number"
            min="0"
            max="120"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            同一规则、同一组、同一结果在多少分钟内不重复写日志；0=不去重
          </span>
        </label>
      </div>
    </details>
  </section>
</template>
