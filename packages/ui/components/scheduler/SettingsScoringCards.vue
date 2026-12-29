<script setup lang="ts">
defineProps<{
  normalizedWeights: { latency: number; stability: number; successRate: number }
}>()

const settings = defineModel<any>('settings', { required: true })
</script>

<template>
  <!-- 1. scoring -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">① 评分方案与权重</span>
      <span class="badge badge-ghost badge-xs">决定节点怎么打分和排序</span>
    </div>
    <details class="settings-body mt-2">
      <summary
        class="settings-toggle flex cursor-pointer items-center gap-1 text-[11px] text-base-content/50 select-none"
      >
        <span class="when-closed">▸ 展开详细设置</span>
        <span class="when-open">▾ 收起详细设置</span>
      </summary>
      <p class="mb-3 text-base-content/50">
        三项权重按总和归一（不是必须加起来 100，页面会显示归一后比例）；
        评分方案决定最终分怎么算；合格线用于规则里的“合格节点数”。
      </p>
      <div
        class="mb-3 grid grid-cols-[6.5rem_minmax(0,1fr)_5.5rem] items-center gap-2"
      >
        <div>
          <div class="font-medium">延迟权重</div>
          <div class="text-[10px] leading-tight text-base-content/40">
            延迟越低分越高
          </div>
        </div>
        <input
          v-model.number="settings.scoring.weights.latency"
          type="range"
          min="0"
          max="100"
          class="weight-range"
          :style="{
            '--fill': `${settings.scoring.weights.latency}%`,
            '--color': '#38bdf8',
          }"
        />
        <div class="text-right">
          <div class="text-sm font-semibold text-[#38bdf8]">
            {{ normalizedWeights.latency }}%
          </div>
          <div class="text-[10px] text-base-content/40">
            归一后 · 原始 {{ settings.scoring.weights.latency }}
          </div>
        </div>
      </div>
      <div
        class="mb-3 grid grid-cols-[6.5rem_minmax(0,1fr)_5.5rem] items-center gap-2"
      >
        <div>
          <div class="font-medium">稳定性权重</div>
          <div class="text-[10px] leading-tight text-base-content/40">
            延迟波动越小分越高
          </div>
        </div>
        <input
          v-model.number="settings.scoring.weights.stability"
          type="range"
          min="0"
          max="100"
          class="weight-range"
          :style="{
            '--fill': `${settings.scoring.weights.stability}%`,
            '--color': '#a78bfa',
          }"
        />
        <div class="text-right">
          <div class="text-sm font-semibold text-[#a78bfa]">
            {{ normalizedWeights.stability }}%
          </div>
          <div class="text-[10px] text-base-content/40">
            归一后 · 原始 {{ settings.scoring.weights.stability }}
          </div>
        </div>
      </div>
      <div
        class="mb-3 grid grid-cols-[6.5rem_minmax(0,1fr)_5.5rem] items-center gap-2"
      >
        <div>
          <div class="font-medium">成功率权重</div>
          <div class="text-[10px] leading-tight text-base-content/40">
            成功比例越高分越高
          </div>
        </div>
        <input
          v-model.number="settings.scoring.weights.successRate"
          type="range"
          min="0"
          max="100"
          class="weight-range"
          :style="{
            '--fill': `${settings.scoring.weights.successRate}%`,
            '--color': '#f472b6',
          }"
        />
        <div class="text-right">
          <div class="text-sm font-semibold text-[#f472b6]">
            {{ normalizedWeights.successRate }}%
          </div>
          <div class="text-[10px] text-base-content/40">
            归一后 · 原始 {{ settings.scoring.weights.successRate }}
          </div>
        </div>
      </div>

      <div class="mb-3 flex flex-wrap items-start gap-3">
        <label class="flex flex-col gap-1">
          评分方案
          <select
            v-model="settings.scoring.score_plan"
            class="select-bordered select select-xs"
          >
            <option value="classic">经典（延迟+稳定+成功）</option>
            <option value="overlay">叠加（基础分+颜色修正）</option>
            <option value="independent">独立（延迟+颜色质量）</option>
          </select>
          <span class="max-w-56 text-[11px] text-base-content/40">
            {{
              settings.scoring.score_plan === 'classic'
                ? '只使用原有三项权重，不应用颜色修正'
                : settings.scoring.score_plan === 'overlay'
                  ? '基础三项分 + 颜色修正；当前推荐使用'
                  : '延迟分 + 颜色序列质量，稳定性/成功率权重合并给颜色质量'
            }}
          </span>
        </label>
        <label class="flex flex-col gap-1">
          评分模式
          <select
            v-model="settings.scoring.score_mode"
            class="select-bordered select select-xs"
          >
            <option value="window">窗口聚合</option>
            <option value="recent">最近 N 次</option>
          </select>
          <span class="max-w-56 text-[11px] text-base-content/40">
            窗口聚合看“统计窗口”；最近 N 次只看最新 N
            条样本；两种模式都必须再通过健康门槛
          </span>
        </label>
        <label
          v-if="settings.scoring.score_mode === 'recent'"
          class="flex flex-col gap-1"
        >
          最近 N 次
          <input
            v-model.number="settings.scoring.recent_n"
            type="number"
            min="2"
            max="30"
            class="input-bordered input w-16 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            数值越小越敏感（2–30）
          </span>
        </label>
      </div>

      <div class="mb-3 flex flex-wrap items-start gap-3">
        <label class="flex flex-col gap-1">
          合格分数线
          <input
            v-model.number="settings.scoring.qualified_score"
            type="number"
            min="0"
            max="100"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            0–100；分数 ≥ 此值且过健康门槛才叫“合格节点”，规则里的合格数量按它算
          </span>
        </label>
        <label class="flex flex-col gap-1">
          最小样本数
          <input
            v-model.number="settings.scoring.min_samples"
            type="number"
            min="1"
            max="100"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            样本不足不评分；最近 N 次模式下取 min(此值, N)
          </span>
        </label>
        <label class="flex flex-col gap-1">
          统计窗口（分钟）
          <input
            v-model.number="settings.scoring.window_minutes"
            type="number"
            min="1"
            max="1440"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            只统计最近多少分钟；越短越敏感，越长越平滑
          </span>
        </label>
      </div>
      <div class="rounded-xl bg-base-100/40 p-2 text-base-content/50">
        提示：颜色评分自身的“最新红节点低于合格线”分数为
        <b class="text-base-content/80">
          {{
            (
              Number(settings.scoring.qualified_score || 0) +
              Number(settings.scoring.color?.latest_red_penalty || 0) *
                Number(settings.scoring.color?.intensity ?? 1)
            ).toFixed(0)
          }}
        </b>
        分：基础分低于该值且最新为红的节点会掉到合格线以下。
      </div>
    </details>
  </section>

  <!-- 2. health gate -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">② 健康门槛</span>
      <label class="flex cursor-pointer items-center gap-1">
        <input
          v-model="settings.scoring.health_gate.enabled"
          type="checkbox"
          class="toggle toggle-xs"
        />
        启用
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
        硬性资格检查：最近 N
        次测速里失败太多、成功率不够或延迟/稳定性分太低的节点，直接不参与评分排名和规则最佳选择；
        与颜色评分扣分是两套机制，可能同时影响同一节点。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label class="flex flex-col gap-1">
          检查最近 N 次
          <input
            v-model.number="settings.scoring.health_gate.last_n"
            type="number"
            min="1"
            max="20"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            建议 4–8；越大要求越严，需要更多样本
          </span>
        </label>
        <label class="flex flex-col gap-1">
          允许失败次数
          <input
            v-model.number="settings.scoring.health_gate.max_fail"
            type="number"
            min="0"
            max="20"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            0 = 最近 N 次一次都不能失败；越大越宽松
          </span>
        </label>
        <label class="flex flex-col gap-1">
          最近成功率下限（%）
          <input
            v-model.number="settings.scoring.health_gate.min_success_pct"
            type="number"
            min="0"
            max="100"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            最近 N 次成功比例低于此值不参与推荐
          </span>
        </label>
        <label class="flex flex-col gap-1">
          延迟分下限（0=不限）
          <input
            v-model.number="settings.scoring.health_gate.min_latency_score"
            type="number"
            min="0"
            max="100"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            延迟分低于此值直接判不健康（0–100）
          </span>
        </label>
        <label class="flex flex-col gap-1">
          稳定性分下限（0=不限）
          <input
            v-model.number="settings.scoring.health_gate.min_stability_score"
            type="number"
            min="0"
            max="100"
            class="input-bordered input w-20 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            稳定性分低于此值直接判不健康（0–100）
          </span>
        </label>
      </div>
    </details>
  </section>

  <!-- 3. color scoring -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs lg:col-span-2"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">③ 颜色评分（最近颜色 / 连续性 / 新鲜度）</span>
      <span class="badge badge-xs badge-success">
        绿 ≤ {{ settings.scoring.color?.green_max_ms }}ms
      </span>
      <span class="badge badge-xs badge-warning">
        黄 ≤ {{ settings.scoring.color?.yellow_max_ms }}ms
      </span>
      <span class="badge badge-xs badge-error">
        红 &gt; 黄阈值 或 失败/超时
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
        只看主评分 URL
        最近时间内的真实测速：最新一次是什么颜色、最近几次是否连续绿、有没有断档、样本是否过期。
        所有参数保存到路由器，研究页可先试算不保存；最新样本超过采样新鲜度（{{
          settings.sampling?.stale_minutes ?? 10
        }}
        分钟）直接视为过期，不评分不推荐。
      </p>

      <div class="mb-3 rounded-xl bg-base-100/40 p-3">
        <div class="mb-2 font-medium text-base-content/80">
          颜色定义与观察窗口
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <label class="flex flex-col gap-1">
            绿阈值（≤ 绿色，ms）
            <input
              v-model.number="settings.scoring.color.green_max_ms"
              type="number"
              min="1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              延迟 ≤ 此值为绿；越小要求越快
            </span>
          </label>
          <label class="flex flex-col gap-1">
            黄阈值（≤ 黄色，ms）
            <input
              v-model.number="settings.scoring.color.yellow_max_ms"
              type="number"
              min="1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              延迟在此与绿阈值之间为黄；超过为红（必须 ≥ 绿阈值）
            </span>
          </label>
          <label class="flex flex-col gap-1">
            颜色窗口（分钟）
            <input
              v-model.number="settings.scoring.color.window_minutes"
              type="number"
              min="1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              只取最近多少分钟的样本看颜色/断档；越短越新，越长越稳定
            </span>
          </label>
          <label class="flex flex-col gap-1">
            观察最近 N 次
            <input
              v-model.number="settings.scoring.color.observe_n"
              type="number"
              min="1"
              max="30"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              看最近多少次颜色（1–30）；越大越平滑
            </span>
          </label>
        </div>
      </div>

      <div class="mb-3 rounded-xl bg-base-100/40 p-3">
        <div class="mb-2 font-medium text-base-content/80">
          连续绿奖励（有上限，防止一直涨分）
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <label class="flex flex-col gap-1">
            每次连续绿奖励（分）
            <input
              v-model.number="settings.scoring.color.green_reward"
              type="number"
              step="0.1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              每多一次连续绿加多少分
            </span>
          </label>
          <label class="flex flex-col gap-1">
            连续绿奖励上限（分）
            <input
              v-model.number="settings.scoring.color.green_reward_cap"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              无论多绿，奖励最多这么多
            </span>
          </label>
          <label class="flex flex-col gap-1">
            连续绿封顶次数
            <input
              v-model.number="settings.scoring.color.green_reward_max_streak"
              type="number"
              min="1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              连续绿达到这次数后不再增加奖励
            </span>
          </label>
          <label class="flex flex-col gap-1">
            红后回绿迟滞（次）
            <input
              v-model.number="settings.scoring.color.green_recovery_delay"
              type="number"
              min="0"
              max="10"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              刚红过之后，前几次绿暂不恢复连续绿奖励，防止红绿抖动刷分
            </span>
          </label>
        </div>
      </div>

      <div class="mb-3 rounded-xl bg-base-100/40 p-3">
        <div class="mb-2 font-medium text-base-content/80">
          扣分规则（最新一次 + 最近几次）
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <label class="flex flex-col gap-1">
            最新黄扣分（分）
            <input
              v-model.number="settings.scoring.color.latest_yellow_penalty"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              离现在最近一条测速为黄时扣分
            </span>
          </label>
          <label class="flex flex-col gap-1">
            最新红扣分（分）
            <input
              v-model.number="settings.scoring.color.latest_red_penalty"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              最近一条为红/失败时扣分；越大越不愿意选刚变差的节点
            </span>
          </label>
          <label class="flex flex-col gap-1">
            其他黄每个扣分
            <input
              v-model.number="settings.scoring.color.other_yellow_penalty"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              除最新外，观察窗口里每个黄再扣多少
            </span>
          </label>
          <label class="flex flex-col gap-1">
            其他红每个扣分
            <input
              v-model.number="settings.scoring.color.other_red_penalty"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              除最新外，观察窗口里每个红再扣多少
            </span>
          </label>
          <label class="flex flex-col gap-1">
            其他黄红累计扣分上限
            <input
              v-model.number="settings.scoring.color.penalty_cap"
              type="number"
              step="1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              其他颜色累计扣分最多扣到多少
            </span>
          </label>
          <label class="flex flex-col gap-1">
            连续红 ≥2 额外扣分
            <input
              v-model.number="settings.scoring.color.red_streak_penalty"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              连续两次红再额外扣分；红防抖开启时生效
            </span>
          </label>
          <label class="flex flex-col gap-1">
            连续红 ≥N 标“仅兜底”
            <input
              v-model.number="settings.scoring.color.fallback_red_streak"
              type="number"
              min="1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              连续红达到次数标“仅兜底”，有其它节点时不优先；不禁止
            </span>
          </label>
          <label class="flex flex-col gap-1">
            颜色强度（0–2）
            <input
              v-model.number="settings.scoring.color.intensity"
              type="number"
              min="0"
              max="2"
              step="0.1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              0=颜色完全不参与；1=按设置；2=颜色影响加倍
            </span>
          </label>
        </div>
      </div>

      <div class="mb-3 rounded-xl bg-base-100/40 p-3">
        <div class="mb-2 font-medium text-base-content/80">断档与样本年龄</div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <label class="flex flex-col gap-1">
            断档间隔（分钟）
            <input
              v-model.number="settings.scoring.color.gap_minutes"
              type="number"
              min="1"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              相邻两次测速间隔超过此值就算断档，不把断档前后连成连续绿
            </span>
          </label>
          <label class="flex flex-col gap-1">
            每处断档扣分
            <input
              v-model.number="settings.scoring.color.gap_penalty"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              每出现一处断档扣多少
            </span>
          </label>
          <label class="flex flex-col gap-1">
            断档扣分上限
            <input
              v-model.number="settings.scoring.color.gap_penalty_cap"
              type="number"
              step="0.5"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              断档扣分最多扣多少
            </span>
          </label>
          <label class="flex flex-col gap-1">
            最旧样本年龄权重（0–1）
            <input
              v-model.number="settings.scoring.color.recency_decay_floor"
              type="number"
              min="0"
              max="1"
              step="0.05"
              class="input-bordered input input-xs"
            />
            <span class="text-[11px] text-base-content/40">
              窗口内越旧样本权重越低；0.5=最旧只算一半权重
            </span>
          </label>
        </div>
        <div class="mt-2 flex flex-wrap items-center gap-4">
          <label class="flex cursor-pointer items-center gap-1">
            <input
              v-model="settings.scoring.color.gap_adaptive"
              type="checkbox"
              class="toggle toggle-xs"
            />
            断档自适应（max(设定间隔, 采样周期×2)）
          </label>
          <label class="flex cursor-pointer items-center gap-1">
            <input
              v-model="settings.scoring.color.red_debounce"
              type="checkbox"
              class="toggle toggle-xs"
            />
            红防抖（仅连续红 ≥2 才额外扣）
          </label>
          <label class="flex cursor-pointer items-center gap-1">
            <input
              v-model="settings.scoring.color.recency_decay"
              type="checkbox"
              class="toggle toggle-xs"
            />
            样本年龄衰减（越旧权重越低）
          </label>
        </div>
      </div>
      <div class="text-[11px] text-base-content/40">
        叠加公式：最终分 = clamp(基础分 + 连续绿奖励 − 最新黄/红扣分 −
        其他黄红扣分 − 断档扣分 − 连续红额外扣分, 0, 100)。
        独立方案：延迟分与颜色质量分按权重合并。红不禁止推荐，连续红到阈值只作最后兜底。
      </div>
    </details>
  </section>

  <!-- 4. sampling -->
  <section
    class="rounded-2xl border border-base-content/10 bg-base-200 p-4 text-xs"
  >
    <div class="mb-1 flex flex-wrap items-center gap-2">
      <span class="font-medium">④ 采样与数据新鲜度</span>
      <span class="badge badge-ghost badge-xs">
        控制多久读一次、多久算过期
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
        调度器每轮从 mihomo
        读节点/连接并写数据库；这里改的是调度频率和样本时间口径。
        资源保护阈值、连接采样、评分快照和数据库大小等也在“资源”页集中控制。
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label class="flex flex-col gap-1">
          完整调度轮询间隔（秒）
          <input
            v-model.number="settings.sampling.poll_seconds"
            type="number"
            min="20"
            max="600"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            20–600；改小更新更快但 CPU 和请求增加；建议 60，压力大可 90–120
          </span>
        </label>
        <label class="flex flex-col gap-1">
          数据新鲜度（分钟）
          <input
            v-model.number="settings.sampling.stale_minutes"
            type="number"
            min="2"
            max="120"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            2–120；样本超过此时间算过期，不评分、不推荐；建议 10
          </span>
        </label>
        <label class="flex flex-col gap-1">
          最小测试间隔（秒）
          <input
            v-model.number="settings.sampling.min_test_interval_sec"
            type="number"
            min="10"
            max="3600"
            class="input-bordered input w-24 input-xs"
          />
          <span class="text-[11px] text-base-content/40">
            保留参数；主动补测实际由下方“补测最小间隔”控制
          </span>
        </label>
        <div class="flex flex-col gap-1 text-base-content/50">
          <span>连接/流量采样间隔、评分快照间隔</span>
          <span class="text-[11px]">
            在“资源”页 → 资源控制与优化设置里修改（当前连接采样 15 秒、评分快照
            300 秒）。
          </span>
        </div>
      </div>
    </details>
  </section>
</template>
