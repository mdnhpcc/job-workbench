<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCheckbox, ElPopconfirm, ElTag } from 'element-plus'
import type { BoardStatus } from '../../api/reviews'
import type { HrReplyItem } from '../../api/monitoring'
import type { BoardItem } from '../../types/reviews'
import type { Followup, FollowupAction } from '../../types/sending'
import { earlyExitTypeLabel, formatDateTime, materialErrorLabel, platformLabel } from '../../utils/labels'
import type { WorkspaceTab } from './JobWorkspaceDrawer.vue'
import {
  BOARD_STATUS_LABELS,
  FOLLOWUP_ACTIONS_BY_STATUS,
  followupActionLabel,
  formatScoreBreakdown,
  openBossChat,
  openExternalJob,
  resolveJobCapabilities,
  safeExternalJobUrl,
} from './boardHelpers'

const props = withDefaults(defineProps<{
  item: BoardItem & { followup: Followup }
  status: BoardStatus
  threshold: number
  focused: boolean
  selected: boolean
  approved: boolean
  sendDisabled?: boolean
  changingFollowup: boolean
  blacklisting: boolean
  hrReplies: HrReplyItem[]
  bossConnectorEnabled?: boolean
}>(), {
  bossConnectorEnabled: true,
})

const emit = defineEmits<{
  toggle: [jobId: number, checked: boolean]
  'toggle-approval': [item: BoardItem & { followup: Followup }, checked: boolean]
  'open-review-detail': [reviewItemId: number]
  'open-workspace': [item: BoardItem & { followup: Followup }, tab: WorkspaceTab]
  'open-note': [item: BoardItem & { followup: Followup }]
  'change-status': [jobId: number, action: FollowupAction, versionSeq: number, resumeVersionId?: string | null]
  'blacklist-company': [item: BoardItem & { followup: Followup }]
}>()

const capabilities = computed(() => resolveJobCapabilities(props.item))
const canOpenSourceUrl = computed(
  () => capabilities.value.can_open_source_url && Boolean(safeExternalJobUrl(props.item.detail_url)),
)
const canSendViaConnector = computed(() => capabilities.value.can_send_via_connector)
const canSendAction = computed(() => props.bossConnectorEnabled && canSendViaConnector.value)
const canMonitorChat = computed(() => props.bossConnectorEnabled && capabilities.value.can_monitor_chat)

const hasReadyGreeting = computed(() =>
  Boolean(
    props.item.latest_greeting &&
    props.item.latest_greeting.review_status === 'ready' &&
    props.item.latest_greeting.text.trim(),
  ),
)

const approvalDisabled = computed(
  () => !canSendViaConnector.value || !hasReadyGreeting.value || Boolean(props.sendDisabled),
)

const approvalDisabledTitle = computed(() => {
  if (!canSendViaConnector.value) {
    return '当前岗位暂不支持通过连接器发送，请复制招呼语后前往原平台人工投递'
  }
  if (!hasReadyGreeting.value) return '请先生成并确认招呼语'
  if (props.sendDisabled) return '发送适配器已禁用'
  return undefined
})

const sendActionDisabledTitle = computed(() =>
  !canSendViaConnector.value
    ? '当前岗位暂不支持通过连接器发送，请复制招呼语后前往原平台人工投递'
    : undefined,
)

const jobMetaPrefix = computed(() =>
  [props.item.company, props.item.city?.trim(), props.item.salary?.trim()]
    .filter(Boolean)
    .join(' · '),
)

const moreOpen = ref(false)
const menuWrapRef = ref<HTMLElement | null>(null)

function handleDocumentClick(event: MouseEvent) {
  if (!moreOpen.value) return
  const target = event.target as Node | null
  if (menuWrapRef.value && target && !menuWrapRef.value.contains(target)) {
    moreOpen.value = false
  }
}

function handleDocumentKeydown(event: KeyboardEvent) {
  if (moreOpen.value && event.key === 'Escape') {
    moreOpen.value = false
  }
}

onMounted(() => {
  if (typeof document !== 'undefined') {
    document.addEventListener('click', handleDocumentClick)
    document.addEventListener('keydown', handleDocumentKeydown)
  }
})

onBeforeUnmount(() => {
  if (typeof document !== 'undefined') {
    document.removeEventListener('click', handleDocumentClick)
    document.removeEventListener('keydown', handleDocumentKeydown)
  }
})

const showSourceBadge = computed(() =>
  Boolean((props.item.platform && props.item.platform !== 'boss') || props.item.ingest_mode === 'manual'),
)

const sourceBadgeText = computed(() => {
  if (props.item.ingest_mode === 'manual' && props.item.platform === 'boss') {
    return '手动粘贴 · BOSS直聘'
  }
  return platformLabel(props.item.platform)
})

const sourceBadgeClass = computed(() => {
  if (props.item.platform === 'liepin') return 'source-badge source-badge--liepin'
  if (props.item.platform === '51job') return 'source-badge source-badge--51job'
  if (props.item.platform === 'zhilian') return 'source-badge source-badge--zhilian'
  if (props.item.ingest_mode === 'manual' || props.item.platform === 'manual') {
    return 'source-badge source-badge--manual'
  }
  return 'source-badge'
})

const hardGaps = computed(() =>
  (props.item.review.jd_hard_gaps ?? []).map(g => String(g ?? '').trim()).filter(Boolean),
)
const visibleHardGaps = computed(() => hardGaps.value.slice(0, 3))
const extraHardGapCount = computed(() => Math.max(0, hardGaps.value.length - 3))

const BIND_RESUME_ACTIONS = new Set<FollowupAction>(['awaiting_reply', 'communicating', 'interviewable'])

function handleMenuStatusChange(action: FollowupAction) {
  moreOpen.value = false
  const bindResumeId = BIND_RESUME_ACTIONS.has(action) ? (props.item.latest_resume_id ?? null) : null
  emit('change-status', props.item.job_id, action, props.item.followup.version_seq, bindResumeId)
}

function handleMarkManualApplied() {
  emit(
    'change-status',
    props.item.job_id,
    'awaiting_reply',
    props.item.followup.version_seq,
    props.item.latest_resume_id ?? null,
  )
}

function handleBlacklistConfirm() {
  moreOpen.value = false
  emit('blacklist-company', props.item)
}
</script>

<template>
  <article
    :id="`board-job-${item.job_id}`"
    :class="['job-card', { 'is-focused': focused }]"
  >
    <div class="job-top">
      <div class="job-top-main">
        <div
          v-if="status === 'pending_contact' && item.review.decision_type !== 'early_exit'"
          class="card-select-row"
        >
          <el-checkbox
            :model-value="selected"
            @change="value => emit('toggle', item.job_id, Boolean(value))"
          >
            加入批量定制名单
          </el-checkbox>
          <span v-if="canSendAction" :title="approvalDisabledTitle" class="batch-approval-wrap">
            <el-checkbox
              :model-value="approved"
              :disabled="approvalDisabled"
              :title="approvalDisabledTitle"
              @change="value => emit('toggle-approval', item, Boolean(value))"
            >
              加入批量招呼发送名单
            </el-checkbox>
          </span>
        </div>
        <h2>{{ item.title }}</h2>
        <p class="job-meta tabular-nums">{{ jobMetaPrefix ? `${jobMetaPrefix} · ` : '' }}岗位 #{{ item.job_id }}</p>
        <div class="job-tags">
          <el-tag v-if="showSourceBadge" type="info" effect="plain" :class="sourceBadgeClass">{{ sourceBadgeText }}</el-tag>
          <el-tag v-if="item.review.decision_type === 'early_exit'" type="warning">预筛淘汰</el-tag>
          <el-tag v-else type="success">{{ BOARD_STATUS_LABELS[item.followup.status] }}</el-tag>
          <el-tag v-if="approved" type="primary">已加入批量发送</el-tag>
          <el-tag v-if="item.send_type" type="info">
            {{ item.send_type === 'image_text' ? '图片与文字已发送' : '仅文字已发送' }}
          </el-tag>
          <button
            v-if="(item.interview_record_count ?? 0) > 0"
            type="button"
            class="interview-archive-badge"
            @click="emit('open-workspace', item, 'interview_archive')"
          >
            已记录 {{ item.interview_record_count }} 轮面试
          </button>
          <el-tag v-if="item.has_updates" type="warning">有更新可应用</el-tag>
          <el-tag v-if="item.latest_failure" type="danger">
            最近重筛失败：{{ materialErrorLabel(item.latest_failure) }}
          </el-tag>
        </div>
      </div>
      <div class="job-top-right">
        <div
          v-if="item.review.decision_type === 'early_exit' || item.projection.final_score === null"
          class="score score-early tabular-nums"
        >
          <b>—</b>
          <span>预筛淘汰</span>
        </div>
        <div v-else class="score tabular-nums">
          <b>{{ item.projection.final_score }}</b>
          <span>{{ formatScoreBreakdown(item.projection.base_score, item.projection.total_adjustment) }}</span>
        </div>
        <div class="card-side-actions" role="group" aria-label="岗位快捷入口">
          <el-button class="side-action-btn" type="primary" plain @click="emit('open-review-detail', item.review_item_id)">
            精筛详情
          </el-button>
          <el-button
            class="side-action-btn"
            :disabled="!canOpenSourceUrl"
            @click="openExternalJob(item.detail_url)"
          >
            原岗位页面
          </el-button>
        </div>
      </div>
    </div>

    <template v-if="item.review.decision_type === 'early_exit'">
      <p class="reason">
        <b>{{ earlyExitTypeLabel(item.review.early_exit_type ?? '') }}：</b>{{ item.review.early_exit_reason }}
      </p>
      <div class="early-exit-actions" role="group" aria-label="预筛淘汰岗位操作">
        <el-button size="small" @click="emit('open-note', item)">
          {{ item.note?.content ? '编辑备注' : '备注' }}
        </el-button>
        <el-popconfirm
          confirm-button-text="确认拉黑"
          cancel-button-text="取消"
          title="加入公司黑名单后，该公司将在采集、精筛和看板中全部隐藏（可在设置中移出恢复），确认拉黑？"
          @confirm="emit('blacklist-company', item)"
        >
          <template #reference>
            <el-button
              size="small"
              type="danger"
              plain
              :loading="blacklisting"
            >
              拉黑该公司
            </el-button>
          </template>
        </el-popconfirm>
      </div>
    </template>

    <template v-else>
      <template v-if="canMonitorChat">
        <div
          v-for="reply in hrReplies"
          :key="`reply-${reply.job_id}`"
          class="hr-reply-strip"
        >
          <div class="hr-reply-main">
            <el-tag v-if="reply.unread_count > 0" type="danger" size="small">未读 {{ reply.unread_count }}</el-tag>
            <span class="hr-reply-text">
              HR 最新回复（{{ reply.hr_name || 'HR' }} · {{ reply.time_text || formatDateTime(reply.detected_at) }}）：{{ reply.latest_message }}
            </span>
          </div>
          <el-button
            size="small"
            type="primary"
            plain
            @click="openBossChat()"
          >
            打开 BOSS 聊天
          </el-button>
        </div>
      </template>
      <el-alert
        v-if="item.followup.status !== 'hidden' && item.projection.base_score !== null && item.projection.base_score < threshold"
        type="warning"
        :closable="false"
        :title="`当前模型匹配分 ${item.projection.base_score} 低于门槛 ${threshold}`"
        class="card-warning-alert"
      />
      <el-alert
        v-if="item.followup.status !== 'hidden' && item.projection.excluded_by_bottom_line"
        type="error"
        :closable="false"
        title="命中硬性底线，请核对精筛依据"
        class="card-warning-alert"
      />
      <p v-if="item.review.role_summary" class="role-summary">
        <b>核心主责：</b>{{ item.review.role_summary }}
      </p>
      <div v-if="visibleHardGaps.length" class="hard-gaps-strip">
        <span class="hard-gaps-label">JD 硬缺口：</span>
        <el-tag
          v-for="(gap, idx) in visibleHardGaps"
          :key="`gap-${idx}-${gap}`"
          size="small"
          type="warning"
          effect="plain"
        >
          {{ gap }}
        </el-tag>
        <span v-if="extraHardGapCount > 0" class="hard-gaps-extra">+{{ extraHardGapCount }}</span>
      </div>
      <p
        v-if="status === 'pending_contact' && hasReadyGreeting && item.latest_greeting"
        class="greeting-preview"
      >
        <b>招呼语：</b>{{ item.latest_greeting.text }}
      </p>
      <p class="reason">{{ item.review.primary_reason }}</p>
      <div class="followup" role="group" aria-label="岗位操作">
        <el-button
          size="small"
          type="primary"
          plain
          @click="emit('open-workspace', item, 'materials')"
        >
          定制简历与招呼语
        </el-button>
        <el-button
          v-if="canSendAction"
          size="small"
          type="primary"
          plain
          :disabled="!canSendViaConnector"
          :title="sendActionDisabledTitle"
          @click="emit('open-workspace', item, 'approval')"
        >
          审核并确认发送
        </el-button>
        <el-button
          v-else-if="item.followup.status === 'pending_contact'"
          size="small"
          type="primary"
          plain
          :disabled="changingFollowup"
          @click="handleMarkManualApplied"
        >
          标记已投递
        </el-button>
        <el-button
          size="small"
          @click="emit('open-workspace', item, 'interview')"
        >
          模拟面试
        </el-button>
        <div ref="menuWrapRef" class="more-menu-wrap">
          <el-button
            size="small"
            class="more-menu-trigger"
            :aria-expanded="moreOpen"
            aria-haspopup="menu"
            @click="moreOpen = !moreOpen"
          >
            更多 ▾
          </el-button>
          <div v-if="moreOpen" class="more-menu-panel" role="menu">
            <el-button
              v-for="action in FOLLOWUP_ACTIONS_BY_STATUS[item.followup.status]"
              :key="action"
              size="small"
              role="menuitem"
              class="more-menu-item"
              :disabled="changingFollowup"
              @click="handleMenuStatusChange(action)"
            >
              {{ followupActionLabel(item.followup.status, action) }}
            </el-button>
            <el-button
              size="small"
              role="menuitem"
              class="more-menu-item"
              @click="moreOpen = false; emit('open-note', item)"
            >
              {{ item.note?.content ? '编辑备注' : '备注' }}
            </el-button>
            <div class="more-menu-divider" role="separator" />
            <el-popconfirm
              confirm-button-text="确认拉黑"
              cancel-button-text="取消"
              title="加入公司黑名单后，该公司将在采集、精筛和看板中全部隐藏（可在设置中移出恢复），确认拉黑？"
              @confirm="handleBlacklistConfirm"
            >
              <template #reference>
                <el-button
                  size="small"
                  type="danger"
                  plain
                  role="menuitem"
                  class="more-menu-item more-menu-danger"
                  :loading="blacklisting"
                >
                  拉黑该公司
                </el-button>
              </template>
            </el-popconfirm>
          </div>
        </div>
        <span v-if="item.followup.status_updated_at" class="tabular-nums">
          更新于 {{ formatDateTime(item.followup.status_updated_at) }}
        </span>
      </div>
    </template>

    <div v-if="item.note?.content" class="job-note-strip">
      <span class="job-note-text"><b>备注：</b>{{ item.note.content }}</span>
      <span v-if="item.note.updated_at" class="job-note-time tabular-nums">
        {{ formatDateTime(item.note.updated_at) }}
      </span>
    </div>
  </article>
</template>

<style scoped>
.job-card {
  padding: 20px 22px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}

.job-card.is-focused {
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgb(37 99 235 / 12%);
}

.job-card p {
  color: #475569;
}

.job-meta {
  margin: 4px 0 8px;
  color: #64748b !important;
  font-size: 13px;
}

.job-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.source-badge--liepin {
  color: #c2410c;
  background: #fff7ed;
  border-color: #fed7aa;
}

.source-badge--51job {
  color: #1d4ed8;
  background: #eff6ff;
  border-color: #bfdbfe;
}

.source-badge--zhilian {
  color: #0f766e;
  background: #f0fdfa;
  border-color: #99f6e4;
}

.source-badge--manual {
  color: #6d28d9;
  background: #f5f3ff;
  border-color: #ddd6fe;
}

.interview-archive-badge {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 9px;
  font-size: 12px;
  font-weight: 500;
  color: #1d4ed8;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 4px;
  cursor: pointer;
  font-family: inherit;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.interview-archive-badge:hover {
  background: #dbeafe;
  border-color: #93c5fd;
}

.job-top,
.followup {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.job-top {
  align-items: flex-start;
  gap: 18px;
}

.job-top-main {
  flex: 1;
  min-width: 280px;
}

.card-select-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
}

.batch-approval-wrap {
  display: inline-flex;
  align-items: center;
}

.job-top h2 {
  margin: 6px 0 4px;
  font-size: 18px;
  color: #17233d;
}

.job-top-right {
  display: grid;
  gap: 10px;
  justify-items: stretch;
  flex-shrink: 0;
  min-width: 212px;
}

.card-side-actions {
  display: grid;
  grid-template-columns: repeat(2, minmax(98px, 1fr));
  gap: 8px;
}

.card-side-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.side-action-btn {
  height: 40px;
  padding: 0 14px;
  font-weight: 500;
}

.score {
  display: grid;
  text-align: center;
  padding: 10px 18px;
  background: #eff6ff;
  border: 1px solid #dbeafe;
  border-radius: 10px;
}

.score b {
  font-size: 28px;
  color: #2563eb;
}

.score span {
  font-size: 12px;
  color: #64748b;
}

.score-early {
  background: #fffbeb;
  border-color: #fde68a;
}

.score-early b {
  color: #b45309;
}

.hr-reply-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin: 12px 0;
  padding: 10px 14px;
  background: linear-gradient(90deg, #eff6ff 0%, #fffbeb 100%);
  border: 1px solid #bfdbfe;
  border-left: 4px solid #2563eb;
  border-radius: 8px;
}

.hr-reply-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 240px;
}

.hr-reply-text {
  font-size: 13px;
  font-weight: 500;
  color: #1e3a5f;
  line-height: 1.5;
}

.card-warning-alert {
  margin-top: 10px;
}

.role-summary {
  margin: 10px 0 4px;
  color: #1e293b !important;
  line-height: 1.55;
}

.hard-gaps-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin: 6px 0 4px;
}

.hard-gaps-label {
  font-size: 12px;
  font-weight: 600;
  color: #b45309;
}

.hard-gaps-extra {
  font-size: 12px;
  font-weight: 600;
  color: #b45309;
}

.greeting-preview {
  margin: 6px 0 4px;
  padding: 8px 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-left: 3px solid #2563eb;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.55;
  color: #1e293b !important;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.reason {
  margin: 6px 0 0;
  font-size: 14px;
  line-height: 1.6;
}

.followup {
  justify-content: flex-start;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid #f1f5f9;
}

.followup :deep(.el-button + .el-button) {
  margin-left: 0;
}

.followup > span {
  margin-left: auto;
  font-size: 12px;
  color: #64748b;
}

.more-menu-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.more-menu-panel {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 20;
  min-width: 148px;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  box-shadow: 0 10px 24px rgb(15 23 42 / 12%);
}

.more-menu-item {
  width: 100%;
  justify-content: flex-start;
  margin-left: 0 !important;
}

.more-menu-divider {
  height: 1px;
  margin: 2px 4px;
  background: #f1f5f9;
}

.more-menu-danger {
  color: #dc2626;
}

.early-exit-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid #f1f5f9;
}

.early-exit-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.job-note-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
  padding: 7px 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-left: 3px solid #64748b;
  border-radius: 6px;
  font-size: 13px;
  color: #334155;
}

.job-note-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  min-width: 0;
}

.job-note-time {
  flex-shrink: 0;
  font-size: 12px;
  color: #64748b;
}
</style>
