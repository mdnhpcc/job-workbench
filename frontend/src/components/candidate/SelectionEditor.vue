<script setup lang="ts">
import { ElAlert, ElCard, ElCheckbox, ElInputNumber, ElRadioButton, ElRadioGroup, ElTag } from 'element-plus'
import { computed, watch } from 'vue'
import type { CandidateFacts, ResumeSelection, WorkFact } from '../../types/candidate'
import { SELECTION_LIMITS } from '../../types/candidate'
import {
  effectiveProjectItemLimit,
  effectiveWorkOverviewLimit,
  effectiveWorkSubprojectLimit,
  ensureSelectionDefaults,
  estimatePageRange,
  findGroupSelection,
  findParentSelection,
  isParentEnabled,
  isWorkSubprojectIncluded,
  splitWorkContent,
  toggleContent,
  toggleParent,
  toggleSkill,
  toggleWorkSubproject,
  toggleWorkSubprojectFixed,
} from './selectionEditorModel'

const props = defineProps<{ facts: CandidateFacts }>()
const selection = defineModel<ResumeSelection>({ required: true })

watch(
  [() => props.facts, selection],
  () => {
    ensureSelectionDefaults(props.facts, selection.value)
  },
  { immediate: true },
)

const pageEstimate = computed(() => estimatePageRange(props.facts, selection.value))

const setProjectLimit = (projectId: string, value: number | undefined) => {
  const parent = findParentSelection(selection.value.projects, projectId)
  if (parent) parent.item_display_count = Math.max(0, Math.min(SELECTION_LIMITS.projectItems, value ?? 0))
}

const setWorkOverviewLimit = (work: WorkFact, value: number | undefined) => {
  const parent = findParentSelection(selection.value.work_experiences, work.id)
  if (parent) parent.item_display_count = Math.max(0, Math.min(SELECTION_LIMITS.workItems, value ?? 0))
}

const setWorkSubprojectLimit = (workId: string, groupId: string, value: number | undefined) => {
  const parent = findParentSelection(selection.value.work_experiences, workId)
  if (!parent) return
  parent.group_selections ??= []
  let gs = findGroupSelection(parent, groupId)
  const bounded = Math.max(0, Math.min(SELECTION_LIMITS.workItems, value ?? 0))
  if (!gs) parent.group_selections.push({ id: groupId, fixed: false, item_display_count: bounded })
  else gs.item_display_count = bounded
}

const hasFixedOverviewItems = (work: WorkFact): boolean => {
  const workSel = findParentSelection(selection.value.work_experiences, work.id)
  if (!workSel || !workSel.fixed_content_ids.length) return false
  const fixedSet = new Set(workSel.fixed_content_ids)
  return splitWorkContent(work).overviewItems.some(item => fixedSet.has(item.id))
}

const hasFixedSubprojectItems = (work: WorkFact, groupId: string): boolean => {
  const workSel = findParentSelection(selection.value.work_experiences, work.id)
  if (!workSel || !workSel.fixed_content_ids.length) return false
  const fixedSet = new Set(workSel.fixed_content_ids)
  return work.content.some(item => item.group_id === groupId && fixedSet.has(item.id))
}

const structuralTitlePrefix = (work: WorkFact, groupId?: string): string => {
  if (!groupId) return ''
  const group = work.groups?.find(g => g.id === groupId)
  if (!group || group.title_kind === 'content') return ''
  return `${group.title}：`
}
</script>

<template>
  <div class="selection">
    <el-card shadow="never">
      <template #header><b>目标页数、排序方式与总体上限</b></template>
      <p class="rule-copy">
        左侧勾选框控制是否<b>纳入候选</b>（取消即<b>已停用</b>，但会保留内部全部固定/候选勾选与条数上限，重新勾选即可一键恢复）；
        右侧勾选框控制是否<b>固定</b>（必须入选）。完整要点算 1 条，换行不增条；项目与工作子项目的独立技术栈直接展示且<b>不占条数</b>。所有数量均为上限，固定项占相应名额；
        候选项目/子项目不相关时允许选 0 条并自动隐藏。<b>固定工作经历在 0 条要点时仍展示公司、职位和时间（防空窗）</b>。
      </p>

      <div class="controls-grid">
        <div class="control-block">
          <span class="control-label">目标页数（控页策略）</span>
          <el-radio-group v-model="selection.target_pages" aria-label="目标页数">
            <el-radio-button value="2">目标 2 页（推荐）</el-radio-button>
            <el-radio-button value="1">目标 1 页</el-radio-button>
            <el-radio-button value="auto">自然排版（不限）</el-radio-button>
          </el-radio-group>
        </div>

        <div class="control-block">
          <span class="control-label">同公司下工作子项目排序</span>
          <el-radio-group v-model="selection.work_subproject_order_mode" aria-label="工作子项目排序方式">
            <el-radio-button value="chronological">严格按时间倒序（默认）</el-radio-button>
            <el-radio-button value="relevance">按岗位相关性重排</el-radio-button>
          </el-radio-group>
        </div>
      </div>

      <div class="counts">
        <label>
          <span>独立项目总数上限</span>
          <el-input-number v-model="selection.project_display_count" :min="0" :max="SELECTION_LIMITS.projects" />
        </label>
        <label>
          <span>专业技能条数上限</span>
          <el-input-number v-model="selection.skill_display_count" :min="0" :max="SELECTION_LIMITS.skills" />
        </label>
        <label>
          <span>固定项目/子项目保底条数</span>
          <el-input-number v-model="selection.fixed_min_items" :min="0" :max="SELECTION_LIMITS.workItems" />
          <small class="hint">仅对勾选「固定」的项目/工作子项目生效（默认 3，0 表示不限）；候选项目/子项目默认需至少 2 条直接/强相关要点才入选。</small>
        </label>
      </div>

      <div class="estimate-box" :class="{ danger: pageEstimate.fixedExceedsTarget, warn: !pageEstimate.fixedExceedsTarget && pageEstimate.maxExceedsTarget }">
        <strong>本地预计篇幅（0 Token）：</strong>
        <span>{{ pageEstimate.label }}</span>
        <el-alert
          v-if="pageEstimate.warning"
          :type="pageEstimate.fixedExceedsTarget ? 'error' : 'warning'"
          :closable="false"
          :title="pageEstimate.warning"
          class="estimate-alert"
        />
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header><b>工作经历：公司与子项目候选／固定</b></template>
      <div v-if="!props.facts.work_experiences.length" class="hint">暂无工作经历。</div>
      <div
        v-for="work in props.facts.work_experiences"
        :key="work.id"
        class="parent-block"
        :class="{ 'is-disabled': !isParentEnabled(findParentSelection(selection.work_experiences, work.id)) }"
      >
        <div class="parent-head">
          <div class="subproject-meta">
            <el-checkbox
              :model-value="isParentEnabled(findParentSelection(selection.work_experiences, work.id))"
              @change="v => toggleParent(selection.work_experiences, work, Boolean(v), selection)"
            >
              <b>{{ work.company || '未命名公司' }}</b> · {{ work.position || '未填职位' }}
              <span v-if="work.time" class="meta-time">（{{ work.time }}）</span>
            </el-checkbox>
            <el-tag
              size="small"
              effect="plain"
              :type="isParentEnabled(findParentSelection(selection.work_experiences, work.id)) ? 'primary' : 'info'"
            >
              {{ isParentEnabled(findParentSelection(selection.work_experiences, work.id)) ? '纳入候选' : '已停用' }}
            </el-tag>
          </div>
          <el-checkbox
            v-if="isParentEnabled(findParentSelection(selection.work_experiences, work.id))"
            v-model="findParentSelection(selection.work_experiences, work.id)!.fixed"
          >
            固定公司（0 要点仍保底展示公司/职位/时间）
          </el-checkbox>
        </div>

        <p
          v-if="findParentSelection(selection.work_experiences, work.id) && !isParentEnabled(findParentSelection(selection.work_experiences, work.id))"
          class="hint disabled-hint"
        >
          已暂停纳入简历，内部固定/候选勾选与条数上限已保留，重新勾选即可一键恢复
        </p>

        <template v-if="isParentEnabled(findParentSelection(selection.work_experiences, work.id))">
          <div
            v-if="splitWorkContent(work).overviewItems.length || !splitWorkContent(work).subprojects.length"
            class="bucket-card"
          >
            <div class="bucket-head">
              <span class="bucket-title">公司概览／职责要点</span>
              <label class="inline-limit">
                <span>本项上限</span>
                <el-input-number
                  size="small"
                  :model-value="effectiveWorkOverviewLimit(selection, findParentSelection(selection.work_experiences, work.id))"
                  :min="0"
                  :max="SELECTION_LIMITS.workItems"
                  @update:model-value="v => setWorkOverviewLimit(work, v)"
                />
              </label>
            </div>
            <div v-if="!splitWorkContent(work).overviewItems.length" class="hint">该工作经历暂无概览要点。</div>
            <p
              v-else-if="!findParentSelection(selection.work_experiences, work.id)?.fixed && hasFixedOverviewItems(work)"
              class="hint cond-fixed-hint"
            >
              保留的内部固定要点仅在本项入选时必带，不匹配或超页时整段不出现
            </p>
            <div v-if="splitWorkContent(work).overviewItems.length" class="children">
              <div v-for="item in splitWorkContent(work).overviewItems" :key="item.id" class="child-row">
                <span>{{ structuralTitlePrefix(work, item.group_id) }}{{ item.text }}</span>
                <div class="child-actions">
                  <el-checkbox
                    :model-value="findParentSelection(selection.work_experiences, work.id)!.candidate_content_ids.includes(item.id)"
                    @change="v => toggleContent(findParentSelection(selection.work_experiences, work.id)!, item.id, 'candidate', Boolean(v))"
                  >
                    候选
                  </el-checkbox>
                  <el-checkbox
                    :model-value="findParentSelection(selection.work_experiences, work.id)!.fixed_content_ids.includes(item.id)"
                    @change="v => toggleContent(findParentSelection(selection.work_experiences, work.id)!, item.id, 'fixed', Boolean(v))"
                  >
                    固定
                  </el-checkbox>
                </div>
              </div>
            </div>
          </div>

          <div
            v-for="sub in splitWorkContent(work).subprojects"
            :key="sub.group.id"
            class="bucket-card subproject-card"
            :class="{ 'is-disabled': !isWorkSubprojectIncluded(findParentSelection(selection.work_experiences, work.id), work, sub.group.id) }"
          >
            <div class="bucket-head">
              <div class="subproject-meta">
                <el-checkbox
                  :model-value="isWorkSubprojectIncluded(findParentSelection(selection.work_experiences, work.id), work, sub.group.id)"
                  @change="v => toggleWorkSubproject(selection, work, sub.group.id, Boolean(v))"
                >
                  <b>{{ sub.group.title || '未命名工作子项目' }}</b>
                </el-checkbox>
                <el-tag
                  size="small"
                  effect="plain"
                  :type="isWorkSubprojectIncluded(findParentSelection(selection.work_experiences, work.id), work, sub.group.id) ? 'primary' : 'info'"
                >
                  {{ isWorkSubprojectIncluded(findParentSelection(selection.work_experiences, work.id), work, sub.group.id) ? '纳入候选' : '已停用' }}
                </el-tag>
                <el-tag v-if="sub.group.time" size="small" type="info">{{ sub.group.time }}</el-tag>
                <span v-if="sub.group.tech_stack" class="stack-pill">技术栈：{{ sub.group.tech_stack }}</span>
              </div>
              <div
                v-if="isWorkSubprojectIncluded(findParentSelection(selection.work_experiences, work.id), work, sub.group.id)"
                class="subproject-controls"
              >
                <el-checkbox
                  :model-value="!!findGroupSelection(findParentSelection(selection.work_experiences, work.id), sub.group.id)?.fixed"
                  @change="v => toggleWorkSubprojectFixed(selection, work, sub.group.id, Boolean(v))"
                >
                  固定子项目
                </el-checkbox>
                <label class="inline-limit">
                  <span>子项目条数上限</span>
                  <el-input-number
                    size="small"
                    :model-value="effectiveWorkSubprojectLimit(selection, findParentSelection(selection.work_experiences, work.id), sub.group.id)"
                    :min="0"
                    :max="SELECTION_LIMITS.workItems"
                    @update:model-value="v => setWorkSubprojectLimit(work.id, sub.group.id, v)"
                  />
                </label>
              </div>
            </div>

            <p
              v-if="findGroupSelection(findParentSelection(selection.work_experiences, work.id), sub.group.id)?.enabled === false"
              class="hint disabled-hint"
            >
              已暂停纳入简历，内部固定/候选勾选与条数上限已保留，重新勾选即可一键恢复
            </p>
            <template v-else>
              <p
                v-if="findGroupSelection(findParentSelection(selection.work_experiences, work.id), sub.group.id)?.fixed && !findParentSelection(selection.work_experiences, work.id)?.fixed"
                class="hint"
              >
                候选公司下的固定子项目只在所属工作经历入选时生效。
              </p>
              <p
                v-if="(!findParentSelection(selection.work_experiences, work.id)?.fixed || !findGroupSelection(findParentSelection(selection.work_experiences, work.id), sub.group.id)?.fixed) && hasFixedSubprojectItems(work, sub.group.id)"
                class="hint cond-fixed-hint"
              >
                保留的内部固定要点仅在本项入选时必带，不匹配或超页时整段不出现
              </p>
              <p v-if="!sub.items.length" class="hint">本子项目暂无要点；如需展示，请先在事实资料中补充至少 1 条。</p>
              <div v-else class="children">
                <div v-for="item in sub.items" :key="item.id" class="child-row">
                  <span>{{ item.text }}</span>
                  <div class="child-actions">
                    <el-checkbox
                      :model-value="findParentSelection(selection.work_experiences, work.id)!.candidate_content_ids.includes(item.id)"
                      @change="v => toggleContent(findParentSelection(selection.work_experiences, work.id)!, item.id, 'candidate', Boolean(v))"
                    >
                      候选
                    </el-checkbox>
                    <el-checkbox
                      :model-value="findParentSelection(selection.work_experiences, work.id)!.fixed_content_ids.includes(item.id)"
                      @change="v => toggleContent(findParentSelection(selection.work_experiences, work.id)!, item.id, 'fixed', Boolean(v))"
                    >
                      固定
                    </el-checkbox>
                  </div>
                </div>
              </div>
            </template>
          </div>
        </template>
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header><b>项目：候选／固定</b></template>
      <div v-if="!props.facts.projects.length" class="hint">暂无独立项目经历（纯工作经历模式下将自动隐藏项目板块）。</div>
      <div
        v-for="project in props.facts.projects"
        :key="project.id"
        class="parent-block"
        :class="{ 'is-disabled': !isParentEnabled(findParentSelection(selection.projects, project.id)) }"
      >
        <div class="parent-head">
          <div class="subproject-meta">
            <el-checkbox
              :model-value="isParentEnabled(findParentSelection(selection.projects, project.id))"
              @change="v => toggleParent(selection.projects, project, Boolean(v), selection)"
            >
              <b>{{ project.name || '未命名项目' }}</b>
              <span v-if="project.time" class="meta-time">（{{ project.time }}）</span>
            </el-checkbox>
            <el-tag
              size="small"
              effect="plain"
              :type="isParentEnabled(findParentSelection(selection.projects, project.id)) ? 'primary' : 'info'"
            >
              {{ isParentEnabled(findParentSelection(selection.projects, project.id)) ? '纳入候选' : '已停用' }}
            </el-tag>
            <span v-if="project.tech_stack" class="stack-pill">技术栈：{{ project.tech_stack }}</span>
          </div>
          <div v-if="isParentEnabled(findParentSelection(selection.projects, project.id))" class="subproject-controls">
            <el-checkbox v-model="findParentSelection(selection.projects, project.id)!.fixed">固定项目</el-checkbox>
            <label class="inline-limit">
              <span>本项目条数上限</span>
              <el-input-number
                size="small"
                :model-value="effectiveProjectItemLimit(selection, findParentSelection(selection.projects, project.id))"
                :min="0"
                :max="SELECTION_LIMITS.projectItems"
                @update:model-value="v => setProjectLimit(project.id, v)"
              />
            </label>
          </div>
        </div>

        <p
          v-if="findParentSelection(selection.projects, project.id) && !isParentEnabled(findParentSelection(selection.projects, project.id))"
          class="hint disabled-hint"
        >
          已暂停纳入简历，内部固定/候选勾选与条数上限已保留，重新勾选即可一键恢复
        </p>

        <template v-if="isParentEnabled(findParentSelection(selection.projects, project.id))">
          <p
            v-if="!findParentSelection(selection.projects, project.id)?.fixed && findParentSelection(selection.projects, project.id)!.fixed_content_ids.length > 0"
            class="hint cond-fixed-hint"
          >
            保留的内部固定要点仅在本项入选时必带，不匹配或超页时整段不出现
          </p>
          <div class="children">
            <div v-for="item in project.content" :key="item.id" class="child-row">
              <span>{{ item.group_id ? (project.groups?.find(group => group.id === item.group_id)?.title + '：') : '' }}{{ item.text }}</span>
              <div class="child-actions">
                <el-checkbox
                  :model-value="findParentSelection(selection.projects, project.id)!.candidate_content_ids.includes(item.id)"
                  @change="v => toggleContent(findParentSelection(selection.projects, project.id)!, item.id, 'candidate', Boolean(v))"
                >
                  候选
                </el-checkbox>
                <el-checkbox
                  :model-value="findParentSelection(selection.projects, project.id)!.fixed_content_ids.includes(item.id)"
                  @change="v => toggleContent(findParentSelection(selection.projects, project.id)!, item.id, 'fixed', Boolean(v))"
                >
                  固定
                </el-checkbox>
              </div>
            </div>
          </div>
        </template>
      </div>
      <p class="hint">候选项目中的固定子条目只在项目入选时生效，不会强制项目入选。</p>
    </el-card>

    <el-card shadow="never">
      <template #header><b>技能</b></template>
      <div v-for="skill in props.facts.skills" :key="skill.id" class="child-row">
        <span>{{ skill.text }}</span>
        <div class="child-actions">
          <el-checkbox
            :model-value="selection.candidate_skill_ids.includes(skill.id)"
            @change="v => toggleSkill(selection, skill.id, 'candidate', Boolean(v))"
          >
            候选
          </el-checkbox>
          <el-checkbox
            :model-value="selection.fixed_skill_ids.includes(skill.id)"
            @change="v => toggleSkill(selection, skill.id, 'fixed', Boolean(v))"
          >
            固定
          </el-checkbox>
        </div>
      </div>
    </el-card>

    <el-card shadow="never" class="confirm-card">
      <el-checkbox v-model="selection.display_counts_confirmed">我已确认本版本显示数量</el-checkbox>
    </el-card>
  </div>
</template>

<style scoped>
.selection{display:grid;min-width:0;max-width:100%;gap:16px}
.selection>*{min-width:0}
.rule-copy{margin:0 0 14px;color:#475569;font-size:13px;line-height:1.6}
.controls-grid{display:flex;flex-wrap:wrap;gap:16px 28px;margin-bottom:16px}
.control-block{display:grid;gap:8px}
.control-label{font-size:13px;font-weight:600;color:#334155}
.counts{display:flex;gap:24px;flex-wrap:wrap;margin-bottom:14px}
.counts label{display:grid;gap:6px;font-size:13px;color:#334155}
.estimate-box{padding:12px 14px;margin-bottom:14px;border:1px solid #dbe4f0;border-radius:8px;background:#f8fafc;display:grid;gap:8px;font-size:13px;color:#1e293b}
.estimate-box.warn{border-color:#f3d19e;background:#fdf6ec}
.estimate-box.danger{border-color:#fbc4c4;background:#fef0f0}
.estimate-alert{margin-top:4px}
.parent-block{padding:12px 0;border-bottom:1px solid #edf1f6;display:grid;gap:10px}
.parent-block:last-of-type{border-bottom:none}
.parent-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.meta-time{color:#64748b;font-size:13px}
.bucket-card{margin-left:18px;padding:12px 14px;border:1px solid #e2e8f0;border-radius:8px;background:#fafcff;display:grid;gap:8px}
.subproject-card{border-left:3px solid #2f6fbe;background:#ffffff}
.bucket-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.bucket-title{font-weight:600;color:#1e293b;font-size:14px}
.subproject-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.subproject-controls{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.inline-limit{display:flex;align-items:center;gap:8px;font-size:12px;color:#475569}
.stack-pill{font-size:12px;color:#475569;background:#f1f5f9;padding:2px 8px;border-radius:4px}
.children{min-width:0;display:grid;gap:6px}
.child-row{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;padding:6px 0;border-bottom:1px dashed #f0f3f8}
.child-row:last-child{border-bottom:none}
.child-row span{flex:1;min-width:0;overflow-wrap:anywhere}
.child-actions{display:flex;gap:12px;flex-shrink:0}
.parent-block.is-disabled{opacity:.72;background:#f8fafc;padding:12px 10px;border-radius:8px}
.subproject-card.is-disabled{border-left-color:#cbd5e1;background:#f8fafc;opacity:.78}
.disabled-hint{color:#64748b;background:#f1f5f9;padding:6px 10px;border-radius:6px;margin:2px 0 0}
.hint{color:#6b7890;font-size:12px;margin:4px 0}
.cond-fixed-hint{color:#9a6700}
</style>
