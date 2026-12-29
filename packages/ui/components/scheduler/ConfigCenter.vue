<script setup lang="ts">
import { IconRefresh } from '@tabler/icons-vue'
import ConfigValueEditor from '~/components/scheduler/ConfigValueEditor.vue'
import {
  diffKindClass,
  diffKindLabel,
  errorLine,
  fmtTime,
  kindLabel,
} from '~/composables/scheduler/configCenterUtils'
import { useConfigCenter } from '~/composables/scheduler/useConfigCenter'

defineOptions({ name: 'ConfigCenter' })

const {
  loading,
  busy,
  error,
  profiles,
  docs,
  arrayTemplates,
  current,
  data,
  dirty,
  autoSavedAt,
  saveNote,
  targetPath,
  importPath,
  versions,
  selectedVersion,
  validation,
  diffResult,
  applyResult,
  pendingRestart,
  viewTab,
  selection,
  dirQuery,
  fieldQuery,
  showAllHelp,
  listQuery,
  listLimit,
  files,
  activePath,
  kernelVersion,
  processInfo,
  configDir,
  targetOptions,
  currentProfile,
  uneditedCount,
  dynamicItems,
  itemSummaryFor,
  qmatch,
  subMatches,
  visibleTree,
  sectionExpanded,
  toggleSection,
  selectSub,
  selectDynamicList,
  selectDynamicItem,
  selectSimple,
  isActive,
  changedKeys,
  sectionChanged,
  setTopField,
  removeSubField,
  itemObject,
  itemBasePath,
  setItemField,
  removeItemField,
  addItemCustomField,
  itemMissingDocs,
  addDynamicItem,
  removeDynamicItem,
  moveDynamicItem,
  duplicateDynamicItem,
  filteredRules,
  visibleRules,
  onRuleInput,
  moveRule,
  deleteRule,
  addRule,
  addRuleProvider,
  deleteRuleProvider,
  otherKeys,
  otherMissingDocs,
  onAddOtherField,
  addCustomTopField,
  refreshOverview,
  onSelectProfile,
  onSelectVersion,
  importFile,
  createBlank,
  deleteProfile,
  cleanupUnedited,
  saveVersion,
  discardChanges,
  validateCurrent,
  compare,
  applyConfig,
  restartAndApply,
  restoreVersion,
  exportYaml,
  currentSec,
  breadcrumb,
  visibleSubFields,
  missingSubFields,
  fieldValueFor,
  updateSubField,
  onAddSubField,
  visibleListItems,
  totalListItems,
  onListSelect,
  backToList,
  onRootItemField,
  auditCount,
  currentAudit,
  selectedFileInfo,
} = useConfigCenter()
</script>

<template>
  <div class="flex min-w-0 flex-col gap-3 text-xs">
    <!-- Header / toolbar -->
    <div
      class="flex flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-3"
    >
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-sm font-medium">配置中心</span>
        <span class="badge badge-sm badge-info">内核 {{ kernelVersion }}</span>
        <span class="text-base-content/55">
          目录 <code>{{ configDir || '--' }}</code>
        </span>
        <span v-if="processInfo" class="hidden text-base-content/40 lg:inline">
          PID {{ processInfo.pid }} · {{ (processInfo.argv || []).join(' ') }}
        </span>
        <span v-if="dirty" class="badge badge-xs badge-warning">
          未保存修改
          <template v-if="autoSavedAt">
            · 已自动暂存 {{ fmtTime(autoSavedAt) }}</template
          >
        </span>
        <span v-else-if="current" class="badge badge-xs badge-success">
          已保存 v{{ current.version?.version }}
        </span>
        <button
          class="btn ml-auto btn-ghost btn-xs"
          :disabled="loading"
          @click="refreshOverview"
        >
          <IconRefresh
            class="h-3.5 w-3.5"
            :class="{ 'animate-spin': loading }"
          />
          刷新
        </button>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <label class="flex items-center gap-1">
          配置文件
          <select
            v-model="importPath"
            class="select-bordered select max-w-[16rem] select-xs"
          >
            <option v-for="f in files" :key="f.path" :value="f.path">
              {{ f.is_active ? '★ ' : '' }}{{ f.name }}（{{ kindLabel(f.kind)
              }}{{ f.same_as_active && !f.is_active ? '·同当前' : '' }}）
            </option>
          </select>
        </label>
        <button
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="importFile"
        >
          导入为草稿
        </button>
        <span v-if="selectedFileInfo" class="text-[10px] text-base-content/45">
          提供商 {{ selectedFileInfo.summary?.providers ?? 0 }} · 组
          {{ selectedFileInfo.summary?.groups ?? 0 }} · 规则
          {{ selectedFileInfo.summary?.rules ?? 0 }} · 入站
          {{ selectedFileInfo.summary?.listeners ?? 0 }}
        </span>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <label class="flex items-center gap-1">
          方案
          <select
            class="select-bordered select max-w-[16rem] select-xs"
            :value="current?.profileId || ''"
            :disabled="!profiles.length"
            @change="onSelectProfile"
          >
            <option v-if="!profiles.length" value="">（无草稿）</option>
            <option v-for="p in profiles" :key="p.id" :value="p.id">
              {{ p.name }} · v{{ p.latest_version
              }}{{ p.has_workdraft ? ' · 有临时草稿' : ''
              }}{{ p.unedited ? ' · 未编辑' : '' }}
            </option>
          </select>
        </label>
        <button
          class="btn btn-ghost btn-xs"
          :disabled="!!busy"
          @click="createBlank"
        >
          新建
        </button>
        <button
          class="btn btn-ghost text-error btn-xs"
          :disabled="!current || !!busy"
          @click="deleteProfile"
        >
          删除方案
        </button>
        <button
          class="btn btn-ghost btn-xs"
          :disabled="!!busy || !uneditedCount"
          @click="cleanupUnedited"
        >
          清理未编辑草稿{{ uneditedCount ? `(${uneditedCount})` : '' }}
        </button>
        <template v-if="current">
          <span class="mx-1 h-4 w-px bg-base-content/15" />
          <label class="flex items-center gap-1">
            版本
            <select
              class="select-bordered select select-xs"
              :value="selectedVersion"
              @change="onSelectVersion"
            >
              <option
                v-for="v in [...versions].reverse()"
                :key="v.version"
                :value="v.version"
              >
                v{{ v.version
                }}{{
                  v.version === currentProfile?.latest_version ? '（最新）' : ''
                }}
                · {{ v.note || '无备注' }}
              </option>
            </select>
          </label>
          <button
            class="btn btn-ghost btn-xs"
            :disabled="
              !!busy || selectedVersion === currentProfile?.latest_version
            "
            @click="restoreVersion"
          >
            恢复此版本
          </button>
          <input
            v-model="saveNote"
            class="input-bordered input w-40 input-xs"
            placeholder="版本备注（可选）"
          />
          <button
            class="btn btn-primary btn-xs"
            :disabled="!!busy"
            @click="saveVersion()"
          >
            {{ busy === 'save' ? '保存中…' : '保存为新版本' }}
          </button>
          <button
            class="btn btn-ghost btn-xs"
            :disabled="!dirty || !!busy"
            @click="discardChanges"
          >
            放弃修改
          </button>
        </template>
      </div>

      <div
        v-if="current"
        class="flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
      >
        <label class="flex items-center gap-1">
          目标
          <select
            v-model="targetPath"
            class="select-bordered select max-w-[20rem] select-xs"
          >
            <option
              v-for="opt in targetOptions"
              :key="opt.path"
              :value="opt.path"
            >
              {{ opt.label }}
            </option>
          </select>
        </label>
        <button
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="validateCurrent"
        >
          {{ busy === 'validate' ? '校验中…' : '校验' }}
        </button>
        <button
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="compare('active')"
        >
          对比当前生效
        </button>
        <button
          v-if="(current.version?.version || 1) > 1"
          class="btn btn-outline btn-xs"
          :disabled="!!busy"
          @click="compare('prev')"
        >
          对比上一版
        </button>
        <button
          class="btn btn-success btn-xs"
          :disabled="!!busy"
          @click="applyConfig(false, false)"
        >
          {{
            targetPath === activePath
              ? '应用到当前生效（热重载）'
              : '写入目标方案文件'
          }}
        </button>
        <button
          v-if="pendingRestart"
          class="btn btn-error btn-xs"
          :disabled="!!busy"
          @click="restartAndApply"
        >
          重启 mihomo 并应用
        </button>
        <button class="btn btn-ghost btn-xs" @click="exportYaml(false)">
          导出脱敏 YAML
        </button>
        <button class="btn btn-ghost btn-xs" @click="exportYaml(true)">
          导出含凭据
        </button>
        <span class="text-[10px] text-base-content/40">
          保存版本/自动暂存都不会改真实配置；只有“应用/写入”才会写文件，写当前生效会热重载，需重启字段会拦截。
        </span>
      </div>
    </div>

    <div v-if="error" class="alert text-xs alert-error">
      <span>{{ error }}</span>
    </div>

    <div
      v-if="!current"
      class="rounded-2xl border border-base-content/10 bg-base-200 p-6 text-center text-base-content/55"
    >
      还没有草稿方案：在上方选择配置文件后点击“导入为草稿”，或点“新建”创建空白方案。
      <div class="mt-2 text-[11px] text-base-content/40">
        已识别 {{ files.length }} 个配置文件（当前生效
        {{ activePath || '--' }}），编辑只在草稿中进行。
      </div>
    </div>

    <div
      v-else
      class="grid min-w-0 grid-cols-1 items-start gap-3 lg:grid-cols-[15rem_minmax(0,1fr)]"
    >
      <!-- Left: directory -->
      <aside
        class="flex min-w-0 flex-col gap-2 rounded-2xl border border-base-content/10 bg-base-200 p-2 lg:sticky lg:top-2 lg:max-h-[calc(100vh-5rem)] lg:overflow-y-auto"
      >
        <input
          v-model="dirQuery"
          class="input-bordered input w-full input-xs"
          placeholder="搜索目录 / 组 / 节点 / 字段名"
        />
        <div
          v-if="currentProfile"
          class="rounded-lg bg-base-100/40 px-2 py-1 text-[10px] text-base-content/50"
        >
          {{ currentProfile.name }} · v{{ current.version?.version }}
          <span v-if="dirty" class="text-warning"> · 未保存</span>
        </div>

        <nav class="flex flex-col gap-0.5">
          <div v-for="sec in visibleTree" :key="sec.key" class="min-w-0">
            <button
              class="flex w-full items-center gap-1 rounded-lg px-2 py-1.5 text-left hover:bg-base-100/60"
              :class="
                selection.kind !== 'sub' && selection.section === sec.key
                  ? 'bg-primary/10 font-medium text-primary'
                  : 'font-medium'
              "
              @click="toggleSection(sec.key)"
            >
              <span class="w-3 text-[10px] text-base-content/45">
                {{ sectionExpanded(sec.key) ? '▾' : '▸' }}
              </span>
              <span class="truncate">{{ sec.title }}</span>
              <span
                v-if="sec.dynamic"
                class="ml-auto badge badge-ghost badge-xs"
              >
                {{ dynamicItems(sec).length }}
              </span>
              <span
                v-else-if="sec.children"
                class="ml-auto badge badge-ghost badge-xs"
              >
                {{
                  (data.rules?.length || 0) +
                  Object.keys(data['rule-providers'] || {}).length
                }}
              </span>
              <span
                v-else-if="sec.other"
                class="ml-auto badge badge-ghost badge-xs"
              >
                {{ otherKeys.length }}
              </span>
              <span
                v-if="sectionChanged(sec)"
                class="h-1.5 w-1.5 rounded-full bg-warning"
                title="该分类有修改"
              />
            </button>

            <div
              v-if="sectionExpanded(sec.key)"
              class="ml-2 flex flex-col gap-0.5 border-l border-base-content/10 pl-1.5"
            >
              <!-- static subs -->
              <template v-if="sec.subs">
                <template v-for="sub in sec.subs" :key="sub.key">
                  <button
                    v-if="
                      !dirQuery.trim() ||
                      qmatch(sub.title) ||
                      subMatches(sec, sub)
                    "
                    class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                    :class="
                      isActive({ type: 'sub', section: sec.key, sub: sub.key })
                        ? 'bg-primary/15 font-medium text-primary'
                        : 'text-base-content/75'
                    "
                    @click="selectSub(sec, sub)"
                  >
                    <span class="truncate">{{ sub.title }}</span>
                    <span class="ml-auto badge badge-ghost badge-xs">
                      {{
                        (sub.fields || []).filter(
                          (f: string) =>
                            f in (sec.prefix ? data[sec.key] || {} : data),
                        ).length
                      }}
                    </span>
                  </button>
                </template>
              </template>

              <!-- dynamic list -->
              <template v-if="sec.dynamic">
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'list', section: sec.key })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectDynamicList(sec)"
                >
                  <span>全部列表</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ dynamicItems(sec).length }}
                  </span>
                </button>
                <template
                  v-for="item in dynamicItems(sec).filter((x: any) =>
                    qmatch(x.title),
                  )"
                  :key="`${sec.key}:${item.itemKey ?? item.key}:${item.index ?? ''}`"
                >
                  <button
                    class="flex w-full items-center gap-1 rounded-lg px-2 py-1 pl-4 text-left hover:bg-base-100/60"
                    :class="
                      isActive({
                        type: 'item',
                        section: sec.key,
                        itemKey: item.itemKey,
                        index: item.index,
                        key: item.key,
                      })
                        ? 'bg-primary/15 font-medium text-primary'
                        : 'text-base-content/65'
                    "
                    :title="`${item.title}${item.summary ? ` · ${item.summary}` : ''}`"
                    @click="selectDynamicItem(sec, item)"
                  >
                    <span class="truncate">{{ item.title }}</span>
                    <span
                      v-if="changedKeys.has(sec.dynamic)"
                      class="ml-auto h-1.5 w-1.5 shrink-0 rounded-full bg-warning/70"
                    />
                  </button>
                </template>
              </template>

              <!-- rules children -->
              <template v-if="sec.children">
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'rules' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('rules')"
                >
                  <span>路由规则</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ data.rules?.length || 0 }}
                  </span>
                </button>
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'rule-providers' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('rule-providers')"
                >
                  <span>规则集</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ Object.keys(data['rule-providers'] || {}).length }}
                  </span>
                </button>
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'sub-rules' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('sub-rules')"
                >
                  <span>子规则</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ Object.keys(data['sub-rules'] || {}).length }}
                  </span>
                </button>
              </template>

              <!-- other -->
              <template v-if="sec.other">
                <button
                  class="flex w-full items-center gap-1 rounded-lg px-2 py-1 text-left hover:bg-base-100/60"
                  :class="
                    isActive({ type: 'other' })
                      ? 'bg-primary/15 font-medium text-primary'
                      : 'text-base-content/75'
                  "
                  @click="selectSimple('other')"
                >
                  <span>扩展字段与未归类段</span>
                  <span class="ml-auto badge badge-ghost badge-xs">
                    {{ otherKeys.length }}
                  </span>
                </button>
              </template>
            </div>
          </div>
        </nav>
      </aside>

      <!-- Right: detail + results -->
      <main class="flex min-w-0 flex-col gap-3">
        <!-- Result tabs -->
        <div
          class="flex flex-wrap items-center gap-1 rounded-2xl border border-base-content/10 bg-base-200 p-2"
        >
          <button
            class="btn btn-xs"
            :class="viewTab === 'edit' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'edit'"
          >
            编辑
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'validate' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'validate'"
          >
            校验
            <span
              v-if="validation"
              class="ml-1 badge badge-xs"
              :class="validation.ok ? 'badge-success' : 'badge-error'"
            >
              {{ validation.ok ? '通过' : validation.errors?.length || 0 }}
            </span>
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'diff' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'diff'"
          >
            差异
            <span v-if="diffResult" class="ml-1 badge badge-ghost badge-xs">
              {{ diffResult.changes?.length || 0 }}
            </span>
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'audit' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'audit'"
          >
            审计
            <span v-if="currentAudit" class="ml-1 badge badge-ghost badge-xs">
              {{ auditCount() }}
            </span>
          </button>
          <button
            class="btn btn-xs"
            :class="viewTab === 'apply' ? 'btn-primary' : 'btn-ghost'"
            @click="viewTab = 'apply'"
          >
            应用结果
          </button>
          <label
            class="ml-auto flex cursor-pointer items-center gap-1 text-[11px] text-base-content/55"
          >
            <input
              v-model="showAllHelp"
              type="checkbox"
              class="checkbox checkbox-xs"
            />
            显示全部说明
          </label>
          <span class="truncate text-[11px] text-base-content/50">
            {{ breadcrumb }}
          </span>
        </div>

        <!-- Edit view -->
        <template v-if="viewTab === 'edit'">
          <!-- static sub fields -->
          <section
            v-if="selection.kind === 'sub'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">{{ breadcrumb }}</span>
              <span class="text-[11px] text-base-content/50">
                {{ visibleSubFields.length }} 个字段 · 字段说明点 ? 查看
              </span>
              <input
                v-model="fieldQuery"
                class="input-bordered input ml-auto w-44 input-xs"
                placeholder="筛选当前字段"
              />
            </div>
            <p
              v-if="currentSec.desc"
              class="mb-2 text-[11px] text-base-content/50"
            >
              {{ currentSec.desc }}
            </p>
            <div class="grid grid-cols-1 gap-1.5">
              <div
                v-for="f in visibleSubFields"
                :key="f.field"
                class="flex items-start gap-1"
              >
                <div class="min-w-0 flex-1">
                  <ConfigValueEditor
                    :model-value="fieldValueFor(f.field)"
                    :field-path="f.path"
                    :field-key="f.field"
                    :docs="docs"
                    :array-templates="arrayTemplates"
                    :depth="1"
                    :show-all-help="showAllHelp"
                    @update:model-value="(v) => updateSubField(f.field, v)"
                  />
                </div>
                <button
                  class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
                  title="删除该字段（只影响草稿）"
                  @click="removeSubField(currentSec, f.field)"
                >
                  移除
                </button>
              </div>
              <div
                v-if="!visibleSubFields.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                {{
                  fieldQuery
                    ? '没有匹配当前筛选的字段'
                    : '这个分组暂时没有已配置字段'
                }}
              </div>
            </div>
            <div
              class="mt-2 flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
            >
              <span class="text-[11px] text-base-content/45"
                >添加可选字段：</span
              >
              <select
                v-if="missingSubFields.length"
                class="select-bordered select w-64 max-w-full select-xs"
                value=""
                @change="onAddSubField"
              >
                <option value="">＋ 选择 1.19.33 支持的可选字段</option>
                <option
                  v-for="m in missingSubFields"
                  :key="m.field"
                  :value="m.field"
                >
                  {{ m.doc.label }}（{{ m.field }}）
                </option>
              </select>
              <span v-else class="text-[11px] text-base-content/35">
                该分组可选字段都已存在
              </span>
            </div>
          </section>

          <!-- dynamic list -->
          <section
            v-else-if="
              selection.kind === 'list' || selection.kind === 'rule-providers'
            "
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">{{ breadcrumb }}</span>
              <span class="badge badge-ghost badge-xs"
                >{{ totalListItems }} 项</span
              >
              <input
                v-model="listQuery"
                class="input-bordered input ml-auto w-44 input-xs"
                placeholder="搜索名称 / 摘要"
              />
              <button
                class="btn btn-primary btn-xs"
                @click="
                  selection.kind === 'rule-providers'
                    ? addRuleProvider()
                    : addDynamicItem()
                "
              >
                ＋ 新增
              </button>
            </div>
            <p
              v-if="currentSec.desc"
              class="mb-2 text-[11px] text-base-content/50"
            >
              {{ currentSec.desc }}
            </p>
            <div class="flex flex-col gap-1">
              <div
                v-for="item in visibleListItems"
                :key="`${item.key}:${item.index ?? ''}`"
                class="flex flex-wrap items-center gap-1 rounded-lg border border-base-content/10 bg-base-100/30 px-2 py-1"
              >
                <button
                  class="flex min-w-0 flex-1 items-center gap-2 text-left"
                  @click="onListSelect(item)"
                >
                  <span class="badge badge-ghost badge-xs"
                    >#{{ (item.index ?? 0) + 1 }}</span
                  >
                  <span class="truncate font-medium">{{ item.title }}</span>
                  <span
                    class="hidden truncate text-[11px] text-base-content/45 md:inline"
                  >
                    {{ item.summary }}
                  </span>
                </button>
                <div class="flex flex-wrap gap-0.5">
                  <button
                    v-if="
                      selection.kind !== 'rule-providers' &&
                      selection.section !== 'providers'
                    "
                    class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                    :disabled="(item.index ?? 0) === 0"
                    @click="moveDynamicItem(item.index, -1)"
                  >
                    上移
                  </button>
                  <button
                    v-if="
                      selection.kind !== 'rule-providers' &&
                      selection.section !== 'providers'
                    "
                    class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                    :disabled="(item.index ?? 0) === totalListItems - 1"
                    @click="moveDynamicItem(item.index, 1)"
                  >
                    下移
                  </button>
                  <button
                    v-if="
                      selection.kind !== 'rule-providers' &&
                      selection.section !== 'providers'
                    "
                    class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                    @click="duplicateDynamicItem(item.index)"
                  >
                    复制
                  </button>
                  <button
                    class="btn h-6 min-h-0 btn-ghost px-1 text-error btn-xs"
                    @click="
                      selection.kind === 'rule-providers'
                        ? deleteRuleProvider(item.key)
                        : removeDynamicItem(item)
                    "
                  >
                    删除
                  </button>
                </div>
              </div>
              <div
                v-if="!visibleListItems.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                没有匹配项
              </div>
              <div
                v-if="totalListItems > visibleListItems.length"
                class="text-center"
              >
                <button class="btn btn-ghost btn-xs" @click="listLimit += 20">
                  加载更多（还有
                  {{ totalListItems - visibleListItems.length }} 项）
                </button>
              </div>
            </div>
          </section>

          <!-- dynamic item detail -->
          <section
            v-else-if="selection.kind === 'item'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <button class="btn btn-ghost btn-xs" @click="backToList">
                ← 返回列表
              </button>
              <span class="text-sm font-medium">{{ breadcrumb }}</span>
              <span
                v-if="itemObject(selection)"
                class="badge badge-ghost badge-xs"
              >
                {{ itemSummaryFor(selection.key, itemObject(selection)) }}
              </span>
              <div class="ml-auto flex flex-wrap gap-1">
                <button
                  v-if="
                    selection.key !== 'proxy-providers' &&
                    selection.key !== 'rule-providers'
                  "
                  class="btn btn-ghost btn-xs"
                  :disabled="(selection.index ?? 0) === 0"
                  @click="moveDynamicItem(selection.index ?? 0, -1)"
                >
                  上移
                </button>
                <button
                  v-if="
                    selection.key !== 'proxy-providers' &&
                    selection.key !== 'rule-providers'
                  "
                  class="btn btn-ghost btn-xs"
                  :disabled="
                    (selection.index ?? 0) >=
                    (data[selection.key]?.length || 0) - 1
                  "
                  @click="moveDynamicItem(selection.index ?? 0, 1)"
                >
                  下移
                </button>
                <button
                  v-if="
                    selection.key !== 'proxy-providers' &&
                    selection.key !== 'rule-providers'
                  "
                  class="btn btn-ghost btn-xs"
                  @click="duplicateDynamicItem(selection.index ?? 0)"
                >
                  复制
                </button>
                <button
                  v-if="itemObject(selection)"
                  class="btn btn-ghost text-error btn-xs"
                  @click="
                    selection.key === 'rule-providers'
                      ? deleteRuleProvider(selection.itemKey)
                      : removeDynamicItem({
                          title:
                            itemObject(selection)?.name ||
                            selection.itemKey ||
                            '该项',
                          key: selection.itemKey,
                          index: selection.index,
                        })
                  "
                >
                  删除该项
                </button>
              </div>
            </div>

            <div v-if="itemObject(selection)" class="grid grid-cols-1 gap-1.5">
              <div
                v-for="(val, key) in itemObject(selection)"
                :key="String(key)"
                class="flex items-start gap-1"
              >
                <div class="min-w-0 flex-1">
                  <ConfigValueEditor
                    :model-value="val"
                    :field-path="`${itemBasePath(selection)}.${String(key)}`"
                    :field-key="String(key)"
                    :docs="docs"
                    :array-templates="arrayTemplates"
                    :depth="1"
                    :show-all-help="showAllHelp"
                    @update:model-value="
                      (v) => setItemField(selection, String(key), v)
                    "
                  />
                </div>
                <button
                  class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
                  title="删除字段（只影响草稿）"
                  @click="removeItemField(selection, String(key))"
                >
                  移除
                </button>
              </div>
              <div
                class="mt-1 flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
              >
                <select
                  v-if="itemMissingDocs(selection).length"
                  class="select-bordered select w-60 max-w-full select-xs"
                  value=""
                  @change="(e) => onRootItemField(selection, e)"
                >
                  <option value="">＋ 添加字段（含可选字段）</option>
                  <option
                    v-for="d in itemMissingDocs(selection)"
                    :key="d.path"
                    :value="d.path"
                  >
                    {{ d.label }}（{{ d.path }}）
                  </option>
                </select>
                <button
                  class="btn btn-ghost btn-xs"
                  @click="addItemCustomField(selection)"
                >
                  ＋ 自定义字段
                </button>
              </div>
            </div>
            <div v-else class="text-base-content/45">该条目为空或不存在</div>
          </section>

          <!-- rules list -->
          <section
            v-else-if="selection.kind === 'rules'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">路由规则</span>
              <span class="badge badge-ghost badge-xs"
                >{{ data.rules?.length || 0 }} 条</span
              >
              <input
                v-model="listQuery"
                class="input-bordered input ml-auto w-48 input-xs"
                placeholder="搜索规则内容"
              />
              <button class="btn btn-primary btn-xs" @click="addRule">
                ＋ 新增规则
              </button>
            </div>
            <p class="mb-2 text-[11px] text-base-content/50">
              从上到下匹配，第一条命中生效；可上移/下移调整顺序。输入框直接编辑规则文本，只影响当前草稿。
            </p>
            <div class="flex flex-col gap-1">
              <div
                v-for="row in visibleRules"
                :key="row.idx"
                class="flex flex-wrap items-center gap-1 rounded-lg border border-base-content/10 bg-base-100/30 px-2 py-1"
              >
                <span class="w-8 text-[10px] text-base-content/40"
                  >#{{ row.idx + 1 }}</span
                >
                <input
                  type="text"
                  class="input-bordered input min-w-0 flex-1 font-mono input-xs"
                  :value="row.rule"
                  @input="onRuleInput(row.idx, $event)"
                />
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                  :disabled="row.idx === 0"
                  @click="moveRule(row.idx, -1)"
                >
                  上移
                </button>
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 btn-xs"
                  :disabled="row.idx === (data.rules?.length || 0) - 1"
                  @click="moveRule(row.idx, 1)"
                >
                  下移
                </button>
                <button
                  class="btn h-6 min-h-0 btn-ghost px-1 text-error btn-xs"
                  @click="deleteRule(row.idx)"
                >
                  删除
                </button>
              </div>
              <div
                v-if="!visibleRules.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                没有匹配规则
              </div>
              <div
                v-if="filteredRules.length > visibleRules.length"
                class="text-center"
              >
                <button class="btn btn-ghost btn-xs" @click="listLimit += 15">
                  加载更多（还有
                  {{ filteredRules.length - visibleRules.length }} 条）
                </button>
              </div>
            </div>
          </section>

          <!-- sub-rules -->
          <section
            v-else-if="selection.kind === 'sub-rules'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 text-sm font-medium">子规则</div>
            <p class="mb-2 text-[11px] text-base-content/50">
              子规则默认折叠；展开后可编辑/添加子规则块。
            </p>
            <ConfigValueEditor
              :model-value="data['sub-rules'] || {}"
              field-path="sub-rules"
              field-key="sub-rules"
              :docs="docs"
              :array-templates="arrayTemplates"
              :depth="1"
              :show-all-help="showAllHelp"
              @update:model-value="(v) => setTopField('sub-rules', v)"
            />
          </section>

          <!-- other / extension -->
          <section
            v-else-if="selection.kind === 'other'"
            class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">其它 / 扩展字段</span>
              <span class="badge badge-ghost badge-xs"
                >{{ otherKeys.length }} 项</span
              >
            </div>
            <p class="mb-2 text-[11px] text-base-content/50">
              未归类的顶级字段（如 hosts/ntp/tun/experimental
              或自定义字段）；未知字段会原样保留。
            </p>
            <div class="grid grid-cols-1 gap-1.5">
              <div
                v-for="k in otherKeys"
                :key="k"
                class="flex items-start gap-1"
              >
                <div class="min-w-0 flex-1">
                  <ConfigValueEditor
                    :model-value="data[k]"
                    :field-path="k"
                    :field-key="k"
                    :docs="docs"
                    :array-templates="arrayTemplates"
                    :depth="1"
                    :show-all-help="showAllHelp"
                    @update:model-value="(v) => setTopField(k, v)"
                  />
                </div>
                <button
                  class="btn h-6 min-h-0 shrink-0 btn-ghost px-1 text-error btn-xs"
                  @click="removeSubField({ key: 'other', prefix: '' }, k)"
                >
                  移除
                </button>
              </div>
              <div
                v-if="!otherKeys.length"
                class="rounded-xl border border-dashed border-base-content/20 p-3 text-center text-base-content/45"
              >
                没有未归类的顶级字段
              </div>
            </div>
            <div
              class="mt-2 flex flex-wrap items-center gap-2 border-t border-base-content/10 pt-2"
            >
              <select
                v-if="otherMissingDocs.length"
                class="select-bordered select w-64 max-w-full select-xs"
                value=""
                @change="onAddOtherField"
              >
                <option value="">＋ 添加 1.19.33 支持的顶级字段</option>
                <option
                  v-for="d in otherMissingDocs"
                  :key="d.path"
                  :value="d.path"
                >
                  {{ d.label }}（{{ d.path }}）
                </option>
              </select>
              <button class="btn btn-ghost btn-xs" @click="addCustomTopField">
                ＋ 自定义顶级字段
              </button>
            </div>
          </section>
        </template>

        <!-- Validate result -->
        <section
          v-else-if="viewTab === 'validate'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!validation" class="text-base-content/45">
            还没有校验结果：点击顶部“校验”按钮运行（会调用真实 mihomo -t）。
          </div>
          <template v-else>
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">校验结果</span>
              <span
                class="badge badge-xs"
                :class="validation.ok ? 'badge-success' : 'badge-error'"
              >
                {{ validation.ok ? '通过' : '未通过' }}
              </span>
              <span class="badge badge-ghost badge-xs">
                内核测试：{{
                  validation.kernel_test?.skipped
                    ? '跳过'
                    : validation.kernel_test?.ok
                      ? '通过'
                      : '失败'
                }}
              </span>
              <button
                class="btn ml-auto btn-ghost btn-xs"
                @click="viewTab = 'edit'"
              >
                返回编辑
              </button>
            </div>
            <div
              v-if="validation.errors?.length"
              class="mb-2 rounded-xl border border-error/40 bg-error/5 p-2"
            >
              <div class="font-medium text-error">错误（必须修复）</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="(e, i) in validation.errors" :key="i">
                  {{ errorLine(e) }}
                </li>
              </ul>
            </div>
            <div
              v-if="validation.warnings?.length"
              class="mb-2 rounded-xl border border-warning/40 bg-warning/5 p-2"
            >
              <div class="font-medium text-warning">警告（建议检查）</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="(w, i) in validation.warnings" :key="i">
                  {{ errorLine(w) }}
                </li>
              </ul>
            </div>
            <div
              v-if="validation.restart_required?.length"
              class="mb-2 rounded-xl border border-error/40 bg-error/5 p-2"
            >
              <div class="font-medium text-error">需要重启才能生效的字段</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="r in validation.restart_required" :key="r.key">
                  {{ r.label }}（{{ r.key }}）：{{ r.reason }}
                </li>
              </ul>
              <div class="mt-1 text-[11px] text-base-content/60">
                应用当前生效文件时会被拦截，需要点击顶部“重启 mihomo
                并应用”手动确认。
              </div>
            </div>
            <div
              v-if="validation.scheduler_impact?.length"
              class="mb-2 rounded-xl border border-warning/40 bg-warning/5 p-2"
            >
              <div class="font-medium text-warning">对智能调度的影响</div>
              <ul class="mt-1 list-disc pl-4">
                <li v-for="(imp, i) in validation.scheduler_impact" :key="i">
                  {{ imp.text || imp }}
                </li>
              </ul>
            </div>
            <div
              v-if="
                !validation.errors?.length &&
                !validation.warnings?.length &&
                !validation.restart_required?.length
              "
              class="mb-2 rounded-xl border border-success/40 bg-success/5 p-2 text-success"
            >
              没有错误、警告或需重启字段。
            </div>
            <details v-if="validation.kernel_test?.output" class="text-[11px]">
              <summary class="cursor-pointer text-base-content/60">
                内核校验输出（mihomo -t）
              </summary>
              <pre
                class="mt-1 max-h-56 overflow-auto rounded-lg bg-base-100/60 p-2 text-[10px] whitespace-pre-wrap"
                >{{ validation.kernel_test.output }}</pre>
            </details>
          </template>
        </section>

        <!-- Diff -->
        <section
          v-else-if="viewTab === 'diff'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!diffResult" class="text-base-content/45">
            还没有差异结果：点击顶部“对比当前生效”或“对比上一版”。
          </div>
          <template v-else>
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">结构化差异</span>
              <span class="text-base-content/50"
                >对比对象：{{ diffResult.against_label }}</span
              >
              <span class="badge badge-ghost badge-xs"
                >{{ diffResult.changes?.length || 0 }} 处</span
              >
              <button
                class="btn ml-auto btn-ghost btn-xs"
                @click="viewTab = 'edit'"
              >
                返回编辑
              </button>
            </div>
            <div
              v-if="!diffResult.changes?.length"
              class="text-base-content/50"
            >
              没有差异。
            </div>
            <div
              v-else
              class="max-h-96 overflow-auto rounded-xl border border-base-content/10 bg-base-100/30"
            >
              <table class="table table-xs">
                <thead>
                  <tr>
                    <th>类型</th>
                    <th>字段 / 条目</th>
                    <th>原值</th>
                    <th>新值</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(c, i) in diffResult.changes" :key="i">
                    <td>
                      <span
                        class="badge badge-xs"
                        :class="diffKindClass(c.kind)"
                      >
                        {{ diffKindLabel(c.kind) }}
                      </span>
                    </td>
                    <td class="break-all">{{ c.path }}</td>
                    <td class="max-w-[16rem] break-all whitespace-pre-wrap">
                      {{ c.before ?? '—' }}
                    </td>
                    <td class="max-w-[16rem] break-all whitespace-pre-wrap">
                      {{ c.after ?? '—' }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </section>

        <!-- Audit -->
        <section
          v-else-if="viewTab === 'audit'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!currentAudit" class="text-base-content/45">
            正在加载审计信息…
          </div>
          <template v-else>
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium">字段审计</span>
              <span class="badge badge-xs badge-info"
                >内核 {{ currentAudit.kernel_version || kernelVersion }}</span
              >
              <span class="text-base-content/50"
                >当前配置字段 {{ currentAudit.present_count }} 项</span
              >
              <button
                class="btn ml-auto btn-ghost btn-xs"
                @click="viewTab = 'edit'"
              >
                返回编辑
              </button>
            </div>
            <div
              v-if="currentAudit.removed_present?.length"
              class="mb-2 rounded-xl border border-error/40 bg-error/5 p-2 text-error"
            >
              已移除字段（校验会拦截）：
              <span
                v-for="r in currentAudit.removed_present"
                :key="r.path"
                class="mr-2"
              >
                {{ r.path }} → {{ r.replacement || '请删除' }}
              </span>
            </div>
            <div
              v-if="currentAudit.deprecated_present?.length"
              class="mb-2 rounded-xl border border-warning/40 bg-warning/5 p-2 text-warning"
            >
              旧字段：
              <span
                v-for="r in currentAudit.deprecated_present"
                :key="r.path"
                class="mr-2"
              >
                {{ r.path }}（{{ r.note }}）
              </span>
            </div>
            <div v-if="currentAudit.available?.length">
              <div class="mb-1 text-base-content/60">
                1.19.33 支持但当前未显式配置的可选字段（不必须，按需）：
              </div>
              <div class="grid grid-cols-1 gap-1 md:grid-cols-2">
                <div
                  v-for="a in currentAudit.available"
                  :key="a.path"
                  class="rounded border border-base-content/10 bg-base-100/30 p-1.5"
                >
                  <div class="flex flex-wrap items-center gap-1">
                    <span class="font-medium">{{ a.label }}</span>
                    <code class="text-[10px] text-base-content/45">{{
                      a.path
                    }}</code>
                    <span class="badge badge-ghost badge-xs">{{ a.type }}</span>
                    <span class="badge badge-ghost badge-xs">
                      {{ a.reload === 'restart' ? '需重启' : '热重载' }}
                    </span>
                  </div>
                  <div class="text-[10px] text-base-content/55">
                    {{ a.desc }}
                  </div>
                  <div v-if="a.effect" class="text-[10px] text-base-content/40">
                    影响：{{ a.effect }}
                  </div>
                </div>
              </div>
            </div>
            <div
              v-if="
                !currentAudit.removed_present?.length &&
                !currentAudit.deprecated_present?.length &&
                !currentAudit.available?.length
              "
              class="text-base-content/50"
            >
              没有发现废弃字段或待补充的可选字段。
            </div>
          </template>
        </section>

        <!-- Apply result -->
        <section
          v-else-if="viewTab === 'apply'"
          class="rounded-2xl border border-base-content/10 bg-base-200 p-3"
        >
          <div v-if="!applyResult" class="text-base-content/45">
            还没有应用记录：点击顶部“应用/热重载”或“写入目标方案文件”。
          </div>
          <template v-else>
            <div
              class="rounded-xl border p-3"
              :class="
                applyResult.ok
                  ? 'border-success/50 bg-success/5'
                  : 'border-error/50 bg-error/5'
              "
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium">应用结果</span>
                <span
                  class="badge badge-xs"
                  :class="applyResult.ok ? 'badge-success' : 'badge-error'"
                >
                  {{ applyResult.status || (applyResult.ok ? 'ok' : 'failed') }}
                </span>
                <span>{{ applyResult.message }}</span>
                <button
                  class="btn ml-auto btn-ghost btn-xs"
                  @click="viewTab = 'edit'"
                >
                  返回编辑
                </button>
              </div>
              <div class="mt-1 text-[11px] text-base-content/55">
                目标：{{ applyResult.target_path || targetPath }}
                <template v-if="applyResult.backup_path">
                  · 备份：{{ applyResult.backup_path }}</template
                >
                <template v-if="applyResult.is_active">
                  · 当前生效文件</template
                >
                <template v-if="applyResult.rolled_back"> · 已回滚</template>
              </div>
            </div>
            <div
              v-if="pendingRestart"
              class="mt-2 rounded-xl border border-error/50 bg-error/5 p-2 text-error"
            >
              {{ pendingRestart.message }}
              <ul class="mt-1 list-disc pl-4">
                <li
                  v-for="r in pendingRestart.restart_required || []"
                  :key="r.key"
                >
                  {{ r.label }}（{{ r.key }}）—— {{ r.reason }}
                </li>
              </ul>
              <button
                class="btn mt-2 btn-error btn-xs"
                :disabled="!!busy"
                @click="restartAndApply"
              >
                重启 mihomo 并应用
              </button>
            </div>
          </template>
        </section>
      </main>
    </div>
  </div>
</template>
