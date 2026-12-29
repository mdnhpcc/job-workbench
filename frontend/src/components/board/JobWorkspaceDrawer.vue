<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElAlert, ElButton, ElDrawer, ElInput, ElMessage, ElTabPane, ElTabs, ElTag } from 'element-plus'
import { saveJobNote, type JobNote } from '../../api/settings'
import { formatDateTime } from '../../utils/labels'
import MaterialPanel from '../materials/MaterialPanel.vue'
import InterviewArchivePanel from '../materials/InterviewArchivePanel.vue'
import MockInterviewPanel from '../materials/MockInterviewPanel.vue'
import ApprovalPanel from '../sending/ApprovalPanel.vue'
import { resolveJobCapabilities } from './boardHelpers'
import type { BoardItem } from '../../types/reviews'
import type { ApprovalItem, Followup, FollowupStatus } from '../../types/sending'

export type WorkspaceTab = 'materials' | 'approval' | 'interview' | 'interview_archive'

const props = withDefaults(defineProps<{
  modelValue: boolean
  job: (BoardItem & { followup: Followup }) | null
  activeTab: WorkspaceTab
  batchRequestId?: string
  refreshTick?: number
  approvedItem?: ApprovalItem | null
  bossConnectorEnabled?: boolean
  changingFollowup?: boolean
}>(), {
  bossConnectorEnabled: true,
  changingFollowup: false,
})

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'update:activeTab': [value: WorkspaceTab]
  updated: [jobId: number]
  selection: [jobId: number, item: ApprovalItem | null]
  sent: []
  'note-updated': [jobId: number, note: JobNote | null]
  'change-status': [item: BoardItem & { followup: Followup }, status: FollowupStatus]
}>()

const showApprovalTab = computed(() =>
  Boolean(props.bossConnectorEnabled && props.job && resolveJobCapabilities(props.job).can_send_via_connector),
)

const tabModel = computed<WorkspaceTab>({
  get: () => props.activeTab,
  set: value => emit('update:activeTab', value),
})

watch(
  () => [showApprovalTab.value, props.activeTab, props.job?.job_id] as const,
  ([canApprove, currentTab]) => {
    if (!canApprove && currentTab === 'approval') {
      emit('update:activeTab', 'materials')
    }
  },
  { immediate: true },
)

const editingNote = ref(false)
const noteDraft = ref('')
const noteSaving = ref(false)
const noteError = ref('')

watch(
  () => [props.modelValue, props.job?.job_id, props.job?.note?.content ?? ''] as const,
  ([open, , content]) => {
    if (!open || !editingNote.value) {
      noteDraft.value = content
      editingNote.value = false
      noteError.value = ''
    }
  },
)

function startEditNote() {
  noteDraft.value = props.job?.note?.content ?? ''
  noteError.value = ''
  editingNote.value = true
}

function cancelEditNote() {
  editingNote.value = false
  noteDraft.value = props.job?.note?.content ?? ''
  noteError.value = ''
}

async function submitDrawerNote(clear = false) {
  const target = props.job
  if (!target || noteSaving.value) return
  noteSaving.value = true
  noteError.value = ''
  try {
    const resp = await saveJobNote(target.job_id, clear ? '' : noteDraft.value)
    emit('note-updated', target.job_id, resp.note)
    noteDraft.value = resp.note?.content ?? ''
    editingNote.value = false
    ElMessage.success(resp.note ? '岗位备注已保存' : '岗位备注已清空')
  } catch (value) {
    noteError.value = value instanceof Error ? value.message : '岗位备注保存失败'
  } finally {
    noteSaving.value = false
  }
}

function handleUpdated() {
  if (props.job) emit('updated', props.job.job_id)
}

function handleSelection(item: ApprovalItem | null) {
  if (props.job) emit('selection', props.job.job_id, item)
}
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    size="min(760px, 92vw)"
    class="job-workspace-drawer"
    @update:model-value="value => emit('update:modelValue', value)"
  >
    <template #header>
      <div v-if="job" class="drawer-header">
        <div class="drawer-title-group">
          <strong class="drawer-title">{{ job.title }}</strong>
          <span class="drawer-company">{{ job.company }} · 岗位 #{{ job.job_id }}</span>
        </div>
        <div class="drawer-header-actions">
          <el-button
            v-if="!showApprovalTab && job.followup.status === 'pending_contact'"
            size="small"
            type="primary"
            plain
            :disabled="changingFollowup"
            @click="emit('change-status', job, 'awaiting_reply')"
          >
            标记已投递
          </el-button>
          <el-tag
            v-if="job.projection.final_score !== null"
            type="primary"
            effect="light"
            class="score-pill tabular-nums"
          >
            总分 {{ job.projection.final_score }}
          </el-tag>
          <el-tag v-else type="warning" effect="light">预筛淘汰</el-tag>
        </div>
      </div>
    </template>

    <div v-if="job" class="drawer-note-bar">
      <div class="drawer-note-head">
        <div class="drawer-note-summary">
          <span class="drawer-note-label">岗位备注</span>
          <span v-if="!editingNote && job.note?.content" class="drawer-note-content">
            {{ job.note.content }}
          </span>
          <span v-else-if="!editingNote" class="drawer-note-placeholder">暂无备注</span>
          <span v-if="!editingNote && job.note?.updated_at" class="drawer-note-time tabular-nums">
            {{ formatDateTime(job.note.updated_at) }}
          </span>
        </div>
        <el-button v-if="!editingNote" size="small" @click="startEditNote">
          {{ job.note?.content ? '编辑备注' : '添加备注' }}
        </el-button>
      </div>
      <div v-if="editingNote" class="drawer-note-editor">
        <el-input
          v-model="noteDraft"
          type="textarea"
          :rows="3"
          maxlength="2000"
          show-word-limit
          placeholder="记录面试进度、薪资沟通细节或关注点…"
          @input="noteError = ''"
        />
        <el-alert
          v-if="noteError"
          type="error"
          :closable="false"
          :title="noteError"
          class="drawer-note-error"
        />
        <div class="drawer-note-actions">
          <el-button
            v-if="job.note?.content"
            size="small"
            type="danger"
            plain
            :loading="noteSaving"
            @click="submitDrawerNote(true)"
          >
            清空
          </el-button>
          <el-button size="small" :disabled="noteSaving" @click="cancelEditNote">取消</el-button>
          <el-button size="small" type="primary" :loading="noteSaving" @click="submitDrawerNote(false)">
            保存
          </el-button>
        </div>
      </div>
    </div>

    <el-alert
      v-if="job && !resolveJobCapabilities(job).can_send_via_connector"
      type="info"
      :closable="false"
      class="drawer-readonly-hint"
      title="当前为只读/手动投递岗位：请在「定制简历与招呼语」复制材料后前往原岗位页面人工投递，完成后点击右上角「标记已投递」推进跟进状态。"
    />

    <el-tabs v-if="job" v-model="tabModel" class="workspace-tabs">
      <el-tab-pane label="定制简历与招呼语" name="materials">
        <MaterialPanel
          :open="modelValue && activeTab === 'materials'"
          :job-id="job.job_id"
          :review-item-id="job.review_item_id"
          :batch-request-id="batchRequestId"
          :refresh-tick="refreshTick"
          @updated="handleUpdated"
        />
      </el-tab-pane>
      <el-tab-pane v-if="showApprovalTab" label="审核并确认发送" name="approval">
        <ApprovalPanel
          embedded
          :can-send-via-connector="resolveJobCapabilities(job).can_send_via_connector"
          :initial-selected="Boolean(approvedItem)"
          :job-id="job.job_id"
          :company="job.company"
          :title="job.title"
          :refresh-key="refreshTick"
          @selection="handleSelection"
          @updated="handleUpdated"
          @sent="emit('sent')"
          @edit-greeting="emit('update:activeTab', 'materials')"
        />
      </el-tab-pane>
      <el-tab-pane label="模拟面试" name="interview">
        <MockInterviewPanel
          embedded
          :job-id="job.job_id"
          :open="modelValue && activeTab === 'interview'"
          :refresh-key="refreshTick"
        />
      </el-tab-pane>
      <el-tab-pane label="面试档案" name="interview_archive">
        <InterviewArchivePanel
          :job-id="job.job_id"
          :open="modelValue && activeTab === 'interview_archive'"
          :refresh-key="refreshTick"
          @updated="handleUpdated"
          @go-mock-interview="emit('update:activeTab', 'interview')"
        />
      </el-tab-pane>
    </el-tabs>
  </el-drawer>
</template>

<style scoped>
.drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-right: 12px;
}

.drawer-title-group {
  display: grid;
  gap: 3px;
}

.drawer-title {
  font-size: 16px;
  font-weight: 700;
  color: #17233d;
}

.drawer-company {
  font-size: 13px;
  color: #64748b;
}

.drawer-header-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.score-pill {
  font-weight: 600;
}

.drawer-readonly-hint {
  margin-bottom: 10px;
}

.workspace-tabs :deep(.el-tabs__content) {
  padding-top: 6px;
}

.drawer-note-bar {
  margin-bottom: 12px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  display: grid;
  gap: 8px;
}

.drawer-note-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.drawer-note-summary {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  flex: 1;
  min-width: 0;
}

.drawer-note-label {
  font-size: 12px;
  font-weight: 600;
  color: #334155;
  flex-shrink: 0;
}

.drawer-note-content {
  font-size: 13px;
  color: #1e293b;
  white-space: pre-wrap;
  word-break: break-word;
}

.drawer-note-placeholder {
  font-size: 13px;
  color: #94a3b8;
}

.drawer-note-time {
  font-size: 12px;
  color: #64748b;
}

.drawer-note-editor {
  display: grid;
  gap: 8px;
}

.drawer-note-error {
  margin-top: 2px;
}

.drawer-note-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
