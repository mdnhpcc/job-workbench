<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElAlert, ElButton, ElDialog, ElInputNumber, ElTag } from 'element-plus'
import { downloadResume, downloadResumePng } from '../../api/materials'
import type { SourceOrder } from '../../api/materials'
import type { CandidateFacts, ResumeSectionKey } from '../../types/candidate'
import { DEFAULT_SECTION_ORDER, SECTION_LABELS } from '../../types/candidate'
import type { MaterialLayout, MaterialRequest, ResumeVersion } from '../../types/materials'
import ResumePreview from './ResumePreview.vue'
import {
  activeLayoutForResume,
  canMoveProjectContent,
  canMoveWorkContent,
  canReorderSubprojectBlocks,
  cloneSourceOrder,
  countRemovedOrderItems,
  dragReorderItem,
  hasSourceOrderChanges,
  isLayoutPresetActive,
  LAYOUT_PRESETS,
  moveArrayItem,
  removeProject,
  removeProjectContentItem,
  removeSkillItem,
  removeWorkContentItem,
  removeWorkExperience,
  removeWorkSubproject,
  reorderSubprojectBlocks,
  resolveFactLabel,
  selectedOrder,
  workDisplayBlocks,
  workSubprojectOrderMode,
  type WorkDisplayBlock,
} from './materialPanelModel'

const props = defineProps<{
  modelValue: boolean
  resume: ResumeVersion | null
  previousOrder?: SourceOrder | null
  originOrder?: SourceOrder | null
  previousResume?: ResumeVersion | null
  originResume?: ResumeVersion | null
  material: MaterialRequest | null
  busy: boolean
  isReflowing: boolean
  workspaceError: string
  syncTick: number
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'apply-layout': [layout: MaterialLayout]
  'reorder': [order: SourceOrder]
}>()

const font = ref(12.0)
const leading = ref(1.42)
const margin = ref(11)
const layoutMode = ref<'stacked' | 'side-by-side'>('stacked')
const sourceOrder = ref<SourceOrder | null>(null)
const orderUndoStack = ref<SourceOrder[]>([])

const isLocked = computed(() => props.busy || props.isReflowing)
const currentLayout = computed<MaterialLayout>(() => ({
  font_size_px: font.value,
  line_height: leading.value,
  page_margin_mm: margin.value,
}))
const frozenFacts = computed(() => props.material?.frozen_input?.candidate_facts as CandidateFacts | undefined)
const subprojectMode = computed(() => workSubprojectOrderMode(props.material))
const isGeneral = computed(() => props.resume?.content.template_flow === 'general-v1')
const fixedProjectContentIds = computed(() => props.material?.source_fixed_project_content_ids ?? {})
const pageNumbers = computed(() => {
  const count = Math.max(props.resume?.artifact?.pdf?.page_count ?? 0, props.resume?.artifact?.pages?.length ?? 0)
  return count > 0 ? Array.from({ length: count }, (_, idx) => idx + 1) : []
})

function syncLayoutInputs() {
  const synced = activeLayoutForResume(props.resume, props.material)
  font.value = synced.font_size_px
  leading.value = synced.line_height
  margin.value = synced.page_margin_mm
}

function buildBaselineOrder(): SourceOrder | null {
  if (!props.resume) return null
  const base = selectedOrder(
    props.resume.content,
    [...DEFAULT_SECTION_ORDER],
  )
  if (base) {
    for (const [parent, fixed] of Object.entries(fixedProjectContentIds.value)) {
      const values = base.project_content_ids[parent]
      if (values) {
        const presentFixed = fixed.filter(id => values.includes(id))
        base.project_content_ids[parent] = [...presentFixed, ...values.filter(id => !presentFixed.includes(id))]
      }
    }
  }
  return base
}

const baselineOrder = computed(() => buildBaselineOrder())
const removedCount = computed(() => countRemovedOrderItems(baselineOrder.value, sourceOrder.value))
const hasOrderChanges = computed(() => hasSourceOrderChanges(baselineOrder.value, sourceOrder.value))

const normalizeOrderSectionFallback = (order: SourceOrder): SourceOrder => {
  if (order.section_order?.length) return cloneSourceOrder(order)
  return {
    ...cloneSourceOrder(order),
    section_order: [...DEFAULT_SECTION_ORDER],
  }
}

const buildOrderForVersion = (target: ResumeVersion | null | undefined): SourceOrder | null => {
  if (!target) return null
  return selectedOrder(
    target.content,
    [...DEFAULT_SECTION_ORDER],
  )
}

const previousOrder = computed(() =>
  props.previousOrder
    ? normalizeOrderSectionFallback(props.previousOrder)
    : buildOrderForVersion(props.previousResume),
)
const originOrder = computed(() =>
  props.originOrder
    ? normalizeOrderSectionFallback(props.originOrder)
    : buildOrderForVersion(props.originResume),
)
const canUndoToPrevious = computed(
  () => !!previousOrder.value && hasSourceOrderChanges(baselineOrder.value, previousOrder.value),
)
const canRestoreOrigin = computed(
  () =>
    !!originOrder.value
    && hasSourceOrderChanges(baselineOrder.value, originOrder.value)
    && (!previousOrder.value || hasSourceOrderChanges(previousOrder.value, originOrder.value)),
)

function undoLastOrderStep() {
  if (isLocked.value || orderUndoStack.value.length === 0) return
  const prev = orderUndoStack.value.pop()
  if (prev) sourceOrder.value = prev
}

function undoToPreviousVersion() {
  if (isLocked.value || !canUndoToPrevious.value || !previousOrder.value) return
  emit('reorder', cloneSourceOrder(previousOrder.value))
}

function restoreOriginVersion() {
  if (isLocked.value || !canRestoreOrigin.value || !originOrder.value) return
  emit('reorder', cloneSourceOrder(originOrder.value))
}

function syncOrderFromResume() {
  sourceOrder.value = buildBaselineOrder()
  orderUndoStack.value = []
}

function removeProjectItem(projectId: string, index: number) {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (removeProjectContentItem(sourceOrder.value, projectId, index)) {
    orderUndoStack.value.push(snapshot)
  }
}

function removeWholeProject(projectId: string) {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (removeProject(sourceOrder.value, projectId)) {
    orderUndoStack.value.push(snapshot)
  }
}

function removeWorkItem(workId: string, index: number) {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (removeWorkContentItem(sourceOrder.value, workId, index)) {
    orderUndoStack.value.push(snapshot)
  }
}

function removeWholeWorkSubproject(workId: string, groupId: string) {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (removeWorkSubproject(sourceOrder.value, frozenFacts.value, workId, groupId)) {
    orderUndoStack.value.push(snapshot)
  }
}

function removeWholeWork(workId: string) {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (removeWorkExperience(sourceOrder.value, workId)) {
    orderUndoStack.value.push(snapshot)
  }
}

function removeSkill(index: number) {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (removeSkillItem(sourceOrder.value, index)) {
    orderUndoStack.value.push(snapshot)
  }
}

watch(
  [() => props.resume, () => props.material],
  () => {
    syncLayoutInputs()
    syncOrderFromResume()
  },
  { immediate: true },
)

watch(
  () => props.syncTick,
  () => {
    syncLayoutInputs()
  },
)

watch(
  () => props.isReflowing,
  (nowReflowing, wasReflowing) => {
    if (wasReflowing && !nowReflowing && props.workspaceError) {
      syncLayoutInputs()
    }
  },
)

function selectPreset(layout: MaterialLayout) {
  if (isLocked.value || !props.resume) return
  font.value = layout.font_size_px
  leading.value = layout.line_height
  margin.value = layout.page_margin_mm
  emit('apply-layout', { ...layout })
}

function applyCurrentLayout() {
  if (isLocked.value || !props.resume) return
  emit('apply-layout', { ...currentLayout.value })
}

function submitOrder() {
  if (isLocked.value || !props.resume || !sourceOrder.value) return
  emit('reorder', {
    project_ids: [...sourceOrder.value.project_ids],
    project_content_ids: Object.fromEntries(
      Object.entries(sourceOrder.value.project_content_ids).map(([key, ids]) => [key, [...ids]]),
    ),
    skill_ids: [...sourceOrder.value.skill_ids],
    work_content_ids: Object.fromEntries(
      Object.entries(sourceOrder.value.work_content_ids).map(([key, ids]) => [key, [...ids]]),
    ),
    ...(sourceOrder.value.section_order ? { section_order: [...sourceOrder.value.section_order] } : {}),
  })
}

const move = (values: string[], index: number, delta: number) => {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (moveArrayItem(values, index, delta)) {
    orderUndoStack.value.push(snapshot)
  }
}
const label = (id: string) => resolveFactLabel(frozenFacts.value, id)
const sectionLabel = (key: ResumeSectionKey) =>
  key === 'work_experiences' ? (frozenFacts.value?.work_section_title ?? SECTION_LABELS[key]) : SECTION_LABELS[key]

const blocksForWork = (workId: string): WorkDisplayBlock[] =>
  workDisplayBlocks(frozenFacts.value, workId, sourceOrder.value?.work_content_ids[workId] ?? [])

const moveSubproject = (workId: string, blockIdx: number, delta: -1 | 1) => {
  if (isLocked.value || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  const blocks = blocksForWork(workId)
  if (reorderSubprojectBlocks(sourceOrder.value.work_content_ids, workId, blocks, blockIdx, blockIdx + delta, subprojectMode.value)) {
    orderUndoStack.value.push(snapshot)
  }
}

type DragPayload =
  | { kind: 'item'; section: 'skills' | 'projects' | 'work_experiences'; parentId: string; index: number }
  | { kind: 'subproject'; workId: string; blockIndex: number }

const dragState = ref<DragPayload | null>(null)

const onDragStartItem = (
  section: 'skills' | 'projects' | 'work_experiences',
  parentId: string,
  index: number,
  event: DragEvent,
) => {
  if (isLocked.value) return
  dragState.value = { kind: 'item', section, parentId, index }
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', `${section}:${parentId}:${index}`)
  }
}

const onDropItem = (
  section: 'skills' | 'projects' | 'work_experiences',
  parentId: string,
  targetIndex: number,
) => {
  const drag = dragState.value
  dragState.value = null
  if (isLocked.value || !drag || drag.kind !== 'item' || drag.section !== section || drag.parentId !== parentId || !sourceOrder.value) {
    return
  }
  const values =
    section === 'skills'
      ? sourceOrder.value.skill_ids
      : section === 'projects'
        ? sourceOrder.value.project_content_ids[parentId]
        : sourceOrder.value.work_content_ids[parentId]
  if (!values) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (dragReorderItem(frozenFacts.value, section, parentId, values, fixedProjectContentIds.value, drag.index, targetIndex)) {
    orderUndoStack.value.push(snapshot)
  }
}

const onDragStartSubproject = (workId: string, blockIndex: number, event: DragEvent) => {
  if (isLocked.value || subprojectMode.value !== 'relevance') return
  dragState.value = { kind: 'subproject', workId, blockIndex }
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', `subproject:${workId}:${blockIndex}`)
  }
}

const onDropSubproject = (workId: string, targetBlockIndex: number) => {
  const drag = dragState.value
  dragState.value = null
  if (isLocked.value || !drag || drag.kind !== 'subproject' || drag.workId !== workId || !sourceOrder.value) return
  const snapshot = cloneSourceOrder(sourceOrder.value)
  if (
    reorderSubprojectBlocks(
      sourceOrder.value.work_content_ids,
      workId,
      blocksForWork(workId),
      drag.blockIndex,
      targetBlockIndex,
      subprojectMode.value,
    )
  ) {
    orderUndoStack.value.push(snapshot)
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="简历预览与版面微调"
    width="min(1280px, 95vw)"
    top="4vh"
    class="resume-workspace-dialog"
    @update:model-value="value => emit('update:modelValue', Boolean(value))"
  >
    <template #header="{ titleId, titleClass }">
      <div class="workspace-dialog-header">
        <span :id="titleId" :class="titleClass">简历预览与版面微调</span>
        <el-button
          size="small"
          plain
          class="layout-mode-toggle"
          @click="layoutMode = layoutMode === 'stacked' ? 'side-by-side' : 'stacked'"
        >
          {{ layoutMode === 'stacked' ? '切换为左右分栏' : '切换为上下排布' }}
        </el-button>
      </div>
    </template>
    <div class="workspace-grid" :class="layoutMode">
      <div class="workspace-preview-col">
        <ResumePreview :resume="resume" />
        <div v-if="resume" class="export-actions" role="group" aria-label="导出简历">
          <el-button
            tag="a"
            type="primary"
            plain
            class="export-btn"
            :href="downloadResume(resume.id, 'pdf')"
            download
          >
            导出 PDF
          </el-button>
          <el-button
            tag="a"
            class="export-btn"
            :href="downloadResume(resume.id, 'html')"
            download
          >
            导出可编辑 HTML
          </el-button>
          <el-button
            v-for="pageNo in pageNumbers"
            :key="pageNo"
            tag="a"
            class="export-btn"
            :href="downloadResumePng(resume.id, pageNo)"
            download
          >
            {{ pageNumbers.length <= 1 ? '导出 PNG' : `导出 PNG（第 ${pageNo} 页）` }}
          </el-button>
        </div>
      </div>

      <div class="workspace-controls-col">
        <p v-if="resume" class="note">
          项目与工作公司整段按时间倒序展示；版面微调与顺序调整均为 0 Token 本地重排，且两种调整互相保留、互不覆盖。
        </p>

        <section v-if="resume" class="layout-card" aria-label="版面微调（0 Token 本地重排）">
          <div class="layout-head">
            <strong>版面微调（0 Token 本地重排）</strong>
            <div class="preset-group">
              <el-button
                v-for="preset in LAYOUT_PRESETS"
                :key="preset.name"
                size="small"
                :type="isLayoutPresetActive(preset, currentLayout) ? 'primary' : 'default'"
                :disabled="isLocked"
                @click="selectPreset(preset.layout)"
              >
                {{ preset.name }}
              </el-button>
            </div>
          </div>

          <el-alert
            v-if="isReflowing"
            type="info"
            :closable="false"
            title="正在执行 0 Token 本地重排，完成后将自动更新预览…"
          />
          <el-alert
            v-if="workspaceError"
            type="error"
            :closable="false"
            :title="workspaceError"
          />

          <div class="layout-inputs">
            <label>
              <span>字号 (px)</span>
              <el-input-number v-model="font" :min="11.0" :max="15.0" :step="0.2" size="small" :disabled="isLocked" />
            </label>
            <label>
              <span>行距</span>
              <el-input-number v-model="leading" :min="1.22" :max="1.65" :step="0.02" size="small" :disabled="isLocked" />
            </label>
            <label>
              <span>页边距 (mm)</span>
              <el-input-number v-model="margin" :min="8" :max="22" :step="1" size="small" :disabled="isLocked" />
            </label>
          </div>
          <div class="layout-submit">
            <el-button type="primary" plain size="small" :loading="isLocked" :disabled="isLocked" @click="applyCurrentLayout">
              应用版面并生成新版本
            </el-button>
          </div>
        </section>

        <section v-if="sourceOrder" class="source-order">
          <h3>统一模板已选正文与技能排序（支持鼠标拖拽与按钮微调，0 Token）</h3>
          <p class="note">
            支持鼠标拖动「⋮⋮」手柄或使用上移／下移按钮调整顺序。已识别技术栈固定在项目标题下，正文只在原分组内移动；
            {{
              subprojectMode === 'relevance'
                ? '当前工作子项目为「按岗位相关性重排」模式，支持将整个工作子项目卡片上下拖动或整组移动。'
                : '当前工作子项目为「严格按时间倒序」模式，仅支持在各自子项目内微调条目顺序。'
            }}
          </p>

          <div v-if="sourceOrder.section_order?.length" class="order-section">
            <h4>简历大模块顺序</h4>
            <div
              v-for="(secKey, secIndex) in sourceOrder.section_order"
              :key="secKey"
              class="order-row"
            >
              <span class="row-text">{{ sectionLabel(secKey) }}</span>
              <el-button
                size="small"
                :disabled="isLocked || secIndex === 0"
                @click="move(sourceOrder.section_order!, secIndex, -1)"
              >
                模块上移
              </el-button>
              <el-button
                size="small"
                :disabled="isLocked || secIndex === sourceOrder.section_order!.length - 1"
                @click="move(sourceOrder.section_order!, secIndex, 1)"
              >
                模块下移
              </el-button>
            </div>
          </div>

          <div v-if="sourceOrder.project_ids.length" class="order-section">
            <h4>项目正文顺序</h4>
            <div v-for="id in sourceOrder.project_ids" :key="id" class="order-group">
              <div class="group-header-row">
                <b>{{ label(id) }}</b>
                <el-button
                  size="small"
                  type="danger"
                  plain
                  :disabled="isLocked"
                  @click="removeWholeProject(id)"
                >
                  移除整个项目
                </el-button>
              </div>
              <div
                v-for="(child, childIndex) in sourceOrder.project_content_ids[id]"
                :key="child"
                class="order-row"
                :draggable="!isLocked && !fixedProjectContentIds[id]?.includes(child)"
                @dragstart="e => onDragStartItem('projects', id, childIndex, e)"
                @dragover.prevent
                @drop.prevent="onDropItem('projects', id, childIndex)"
              >
                <span class="drag-handle" :class="{ disabled: isLocked || fixedProjectContentIds[id]?.includes(child) }">⋮⋮</span>
                <span class="row-text">
                  {{ label(child) }}
                  <b v-if="fixedProjectContentIds[id]?.includes(child)">（技术栈固定）</b>
                </span>
                <el-button
                  size="small"
                  :disabled="isLocked || !canMoveProjectContent(frozenFacts, sourceOrder, fixedProjectContentIds, id, childIndex, -1)"
                  @click="move(sourceOrder.project_content_ids[id]!, childIndex, -1)"
                >
                  条目上移
                </el-button>
                <el-button
                  size="small"
                  :disabled="isLocked || !canMoveProjectContent(frozenFacts, sourceOrder, fixedProjectContentIds, id, childIndex, 1)"
                  @click="move(sourceOrder.project_content_ids[id]!, childIndex, 1)"
                >
                  条目下移
                </el-button>
                <el-button
                  size="small"
                  type="danger"
                  plain
                  :disabled="isLocked"
                  @click="removeProjectItem(id, childIndex)"
                >
                  移除
                </el-button>
              </div>
            </div>
          </div>

          <template v-if="isGeneral && Object.keys(sourceOrder.work_content_ids).length">
            <div class="order-section">
              <div class="section-title-row">
                <h4>工作正文与子项目顺序（公司整段按时间倒序）</h4>
                <el-tag size="small" :type="subprojectMode === 'relevance' ? 'success' : 'info'">
                  {{ subprojectMode === 'relevance' ? '子项目可按相关性整组拖动' : '子项目严格按时间倒序' }}
                </el-tag>
              </div>
              <div v-for="(_, parentKey) in sourceOrder.work_content_ids" :key="parentKey" class="order-group">
                <div class="group-header-row">
                  <b>{{ label(String(parentKey)) }}</b>
                  <el-button
                    size="small"
                    type="danger"
                    plain
                    :disabled="isLocked"
                    @click="removeWholeWork(String(parentKey))"
                  >
                    移除整段工作经历
                  </el-button>
                </div>
                <div
                  v-for="(block, bIndex) in blocksForWork(String(parentKey))"
                  :key="`${block.type}-${block.groupId ?? 'ov'}-${bIndex}`"
                  class="work-block"
                  :class="{ draggable: !isLocked && subprojectMode === 'relevance' && block.type === 'subproject' }"
                  :draggable="!isLocked && subprojectMode === 'relevance' && block.type === 'subproject'"
                  @dragstart="e => onDragStartSubproject(String(parentKey), bIndex, e)"
                  @dragover.prevent
                  @drop.prevent="onDropSubproject(String(parentKey), bIndex)"
                >
                  <div class="work-block-head">
                    <span class="subproject-heading">
                      <span v-if="subprojectMode === 'relevance' && block.type === 'subproject'" class="drag-handle">⋮⋮</span>
                      {{ block.title }}
                      <small v-if="block.time">（{{ block.time }}）</small>
                    </span>
                    <div v-if="block.type === 'subproject'" class="block-actions">
                      <template v-if="subprojectMode === 'relevance'">
                        <el-button
                          size="small"
                          :disabled="isLocked || !canReorderSubprojectBlocks(blocksForWork(String(parentKey)), bIndex, bIndex - 1, subprojectMode)"
                          @click="moveSubproject(String(parentKey), bIndex, -1)"
                        >
                          子项目上移
                        </el-button>
                        <el-button
                          size="small"
                          :disabled="isLocked || !canReorderSubprojectBlocks(blocksForWork(String(parentKey)), bIndex, bIndex + 1, subprojectMode)"
                          @click="moveSubproject(String(parentKey), bIndex, 1)"
                        >
                          子项目下移
                        </el-button>
                      </template>
                      <el-button
                        v-if="block.groupId"
                        size="small"
                        type="danger"
                        plain
                        :disabled="isLocked"
                        @click="removeWholeWorkSubproject(String(parentKey), block.groupId)"
                      >
                        移除整个子项目
                      </el-button>
                    </div>
                  </div>
                  <div
                    v-for="entry in block.items"
                    :key="entry.id"
                    class="order-row"
                    :draggable="!isLocked"
                    @dragstart.stop="e => onDragStartItem('work_experiences', String(parentKey), entry.index, e)"
                    @dragover.prevent
                    @drop.stop.prevent="onDropItem('work_experiences', String(parentKey), entry.index)"
                  >
                    <span class="drag-handle" :class="{ disabled: isLocked }">⋮⋮</span>
                    <span class="row-text">{{ label(entry.id) }}</span>
                    <el-button
                      size="small"
                      :disabled="isLocked || !canMoveWorkContent(frozenFacts, sourceOrder, String(parentKey), entry.index, -1)"
                      @click="move(sourceOrder.work_content_ids[String(parentKey)]!, entry.index, -1)"
                    >
                      正文上移
                    </el-button>
                    <el-button
                      size="small"
                      :disabled="isLocked || !canMoveWorkContent(frozenFacts, sourceOrder, String(parentKey), entry.index, 1)"
                      @click="move(sourceOrder.work_content_ids[String(parentKey)]!, entry.index, 1)"
                    >
                      正文下移
                    </el-button>
                    <el-button
                      size="small"
                      type="danger"
                      plain
                      :disabled="isLocked"
                      @click="removeWorkItem(String(parentKey), entry.index)"
                    >
                      移除
                    </el-button>
                  </div>
                </div>
                <p v-if="!sourceOrder.work_content_ids[String(parentKey)]?.length" class="empty-work-hint">
                  已移除全部正文，将仅保留公司/职位/时间
                </p>
              </div>
            </div>
          </template>

          <div v-if="sourceOrder.skill_ids.length" class="order-section">
            <h4>技能顺序</h4>
            <div
              v-for="(id, index) in sourceOrder.skill_ids"
              :key="id"
              class="order-row"
              :draggable="!isLocked"
              @dragstart="e => onDragStartItem('skills', '', index, e)"
              @dragover.prevent
              @drop.prevent="onDropItem('skills', '', index)"
            >
              <span class="drag-handle" :class="{ disabled: isLocked }">⋮⋮</span>
              <span class="row-text">{{ label(id) }}</span>
              <el-button size="small" :disabled="isLocked || index === 0" @click="move(sourceOrder.skill_ids, index, -1)">
                技能上移
              </el-button>
              <el-button
                size="small"
                :disabled="isLocked || index === sourceOrder.skill_ids.length - 1"
                @click="move(sourceOrder.skill_ids, index, 1)"
              >
                技能下移
              </el-button>
              <el-button
                size="small"
                type="danger"
                plain
                :disabled="isLocked"
                @click="removeSkill(index)"
              >
                移除
              </el-button>
            </div>
          </div>

          <div class="order-submit-row">
            <el-button type="primary" plain :loading="isLocked" :disabled="isLocked" @click="submitOrder">
              应用顺序与删减并导出新版本
            </el-button>
            <el-button :disabled="isLocked || orderUndoStack.length === 0" @click="undoLastOrderStep">
              撤销上一步
            </el-button>
            <el-button :disabled="isLocked || !hasOrderChanges" @click="syncOrderFromResume">
              重置本版改动
            </el-button>
            <el-button
              v-if="canUndoToPrevious"
              :disabled="isLocked"
              @click="undoToPreviousVersion"
            >
              撤回至上一版（0 Token）
            </el-button>
            <el-button
              v-if="canRestoreOrigin"
              :disabled="isLocked"
              @click="restoreOriginVersion"
            >
              恢复初始版本（0 Token）
            </el-button>
            <span v-if="removedCount > 0" class="removed-count-hint">
              已暂存移除 {{ removedCount }} 条（仅作用于本次导出版本，不改动事实母版）
            </span>
          </div>
        </section>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
:deep(.resume-workspace-dialog .el-dialog__body) {
  padding: 20px 26px 26px;
}

.workspace-dialog-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-right: 28px;
  flex-wrap: wrap;
}

.workspace-grid {
  display: grid;
  gap: 28px;
  align-items: start;
}

.workspace-grid.stacked {
  grid-template-columns: minmax(0, 1fr);
}

.workspace-grid.side-by-side {
  grid-template-columns: minmax(0, 1.15fr) minmax(360px, 0.85fr);
}

.workspace-preview-col {
  display: grid;
  gap: 16px;
}

.export-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}

.export-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.export-btn {
  text-decoration: none;
}

.workspace-controls-col {
  display: grid;
  gap: 18px;
  max-height: 76vh;
  overflow-y: auto;
  padding-right: 4px;
}

.workspace-grid.stacked .workspace-controls-col {
  max-height: none;
  overflow-y: visible;
  padding-right: 0;
}

.note {
  margin: 0;
  color: #475569;
  font-size: 13px;
  line-height: 1.55;
}

.layout-card {
  padding: 16px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  display: grid;
  gap: 14px;
}

.layout-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.preset-group {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.preset-group :deep(.el-button + .el-button) {
  margin-left: 0;
}

.layout-inputs {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

.layout-inputs label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #334155;
}

.layout-submit {
  display: flex;
  justify-content: flex-start;
}

.source-order {
  display: grid;
  gap: 14px;
  padding: 16px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.source-order h3,
.source-order h4 {
  margin: 0;
}

.order-section {
  display: grid;
  gap: 10px;
}

.section-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.order-group {
  display: grid;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fcfdff;
}

.group-header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.work-block {
  padding: 8px 10px;
  border: 1px solid #edf1f6;
  border-radius: 6px;
  background: #ffffff;
  display: grid;
  gap: 6px;
}

.work-block.draggable {
  border-left: 3px solid #2f6fbe;
}

.work-block-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.subproject-heading {
  font-weight: 600;
  color: #1e293b;
  display: flex;
  align-items: center;
  gap: 6px;
}

.block-actions {
  display: flex;
  gap: 6px;
}

.order-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 4px;
  border-bottom: 1px dashed #f1f5f9;
}

.order-row:last-child {
  border-bottom: none;
}

.row-text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.drag-handle {
  cursor: grab;
  color: #64748b;
  user-select: none;
  padding: 0 4px;
  font-weight: 700;
}

.drag-handle.disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.empty-work-hint,
.removed-count-hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
}

.order-submit-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.order-submit-row :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 960px) {
  .workspace-grid.side-by-side {
    grid-template-columns: 1fr;
  }

  .workspace-grid.side-by-side .workspace-controls-col {
    max-height: none;
    overflow-y: visible;
    padding-right: 0;
  }
}
</style>
