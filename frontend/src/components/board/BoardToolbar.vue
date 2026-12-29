<script setup lang="ts">
import { RouterLink } from 'vue-router'
import { ElAlert, ElButton, ElCard, ElInput, ElOption, ElSelect } from 'element-plus'
import type { BoardStatus, FollowupBoard } from '../../api/reviews'
import type { SendingPolicyResponse } from '../../api/settings'
import type { MaterialRequestKind } from '../../types/materials'
import { BOARD_PLATFORM_OPTIONS, BOARD_STATUS_LABELS } from './boardHelpers'
import { clampTopN, MAX_TOP_N, MIN_TOP_N, type TopNActionKind } from './boardTopN'
import { openManualPasteDialog } from '../../utils/manualPasteEvents'

const boardStatusKeys = Object.keys(BOARD_STATUS_LABELS) as BoardStatus[]

withDefaults(defineProps<{
  status: BoardStatus
  search: string
  platform?: string
  sort: string
  statusCounts: Record<BoardStatus, number> | null
  data: FollowupBoard | null
  selectedCount: number
  approvedCount: number
  materialMode: 'disabled' | 'fixture' | 'production'
  sendMode: 'disabled' | 'fixture' | 'production'
  sendModeMessage: string
  batching: boolean
  sendBusy: boolean
  anyBatchRunning: boolean
  topN: number
  topNPreparing: TopNActionKind | null
  scanningReplies: boolean
  sendingPolicy: SendingPolicyResponse | null
  sendWindowStatusText: string
  monitorStatusText: string
  error: string
  safetyAlert: string
  scanNotice: { type: 'success' | 'warning' | 'error'; title: string } | null
  batchMessage: string
  bossConnectorEnabled?: boolean
}>(), {
  platform: '',
  bossConnectorEnabled: true,
})

const emit = defineEmits<{
  'update:status': [value: BoardStatus]
  'update:search': [value: string]
  'update:platform': [value: string]
  'update:sort': [value: string]
  change: []
  batch: [requestKind: MaterialRequestKind]
  'confirm-batch': []
  'refresh-replies': []
  'update:top-n': [value: number]
  'topn-greeting': []
  'topn-send': []
}>()

function onStatusChange(value: BoardStatus) {
  emit('update:status', value)
  emit('change')
}

function onSearchInput(value: string) {
  emit('update:search', value)
  emit('change')
}

function onPlatformChange(value: string) {
  emit('update:platform', value)
  emit('change')
}

function onSortChange(value: string) {
  emit('update:sort', value)
  emit('change')
}

function onTopNInput(event: Event) {
  const target = event.target as HTMLInputElement | null
  const raw = target?.value?.trim() ?? ''
  if (!raw) return
  const num = Number(raw)
  if (Number.isInteger(num) && num >= MIN_TOP_N && num <= MAX_TOP_N) {
    emit('update:top-n', num)
  }
}

function onTopNChange(event: Event) {
  const target = event.target as HTMLInputElement | null
  const normalized = clampTopN(target?.value)
  if (target) target.value = String(normalized)
  emit('update:top-n', normalized)
}
</script>

<template>
  <template v-if="bossConnectorEnabled">
    <el-alert v-if="sendMode === 'disabled'" type="warning" :closable="false" :title="sendModeMessage" />
  </template>
  <el-alert v-if="error" type="error" :closable="false" :title="error" />
  <el-alert v-if="safetyAlert" type="error" :closable="false" :title="safetyAlert" />
  <el-alert v-if="scanNotice" :type="scanNotice.type" :closable="false" :title="scanNotice.title" />
  <el-alert v-if="batchMessage" type="success" :closable="false" :title="batchMessage" />
  <el-card shadow="never" class="toolbar-card">
    <div class="toolbar-filter-row">
      <el-select
        :model-value="status"
        aria-label="看板状态"
        class="status-select"
        @update:model-value="onStatusChange"
      >
        <el-option
          v-for="value in boardStatusKeys"
          :key="value"
          :label="`${BOARD_STATUS_LABELS[value]} (${statusCounts?.[value] ?? 0})`"
          :value="value"
        />
      </el-select>
      <el-input
        :model-value="search"
        class="search-input"
        clearable
        placeholder="岗位编号／公司／标题"
        @update:model-value="onSearchInput"
      />
      <el-select
        :model-value="platform"
        aria-label="来源平台"
        class="platform-select"
        placeholder="全部平台"
        @update:model-value="onPlatformChange"
      >
        <el-option
          v-for="opt in BOARD_PLATFORM_OPTIONS"
          :key="opt.value || 'all'"
          :label="opt.label"
          :value="opt.value"
        />
      </el-select>
      <el-select
        :model-value="sort"
        aria-label="排序方式"
        class="sort-select"
        @update:model-value="onSortChange"
      >
        <el-option label="总分降序" value="score" />
        <el-option label="匹配分降序" value="base_score" />
        <el-option label="最近精筛" value="recent" />
        <el-option label="状态更新时间" value="status_updated" />
      </el-select>
      <span v-if="data" class="toolbar-stat tabular-nums">门槛 {{ data.policy.threshold }} · 共 {{ data.total }} 岗</span>
      <el-button type="primary" plain @click="openManualPasteDialog()">
        粘贴岗位 JD
      </el-button>
    </div>
    <div
      v-if="status === 'pending_contact' || bossConnectorEnabled"
      class="toolbar-action-row"
    >
      <div v-if="status === 'pending_contact'" class="batch-action-group">
        <el-button
          size="small"
          :disabled="!selectedCount || materialMode === 'disabled'"
          :loading="batching"
          @click="emit('batch', 'greeting')"
        >
          批量生成招呼语（{{ selectedCount }}）
        </el-button>
        <el-button
          size="small"
          :disabled="!selectedCount || materialMode === 'disabled'"
          :loading="batching"
          @click="emit('batch', 'resume')"
        >
          批量生成定制简历（{{ selectedCount }}）
        </el-button>
        <el-button
          size="small"
          :disabled="!selectedCount || materialMode === 'disabled'"
          :loading="batching"
          @click="emit('batch', 'both')"
        >
          一键批量定制（{{ selectedCount }}）
        </el-button>
      </div>
      <div v-if="bossConnectorEnabled && status !== 'early_exit'" class="send-action-group">
        <el-button
          size="small"
          type="primary"
          :disabled="sendMode === 'disabled' || !approvedCount"
          :loading="sendBusy"
          @click="emit('confirm-batch')"
        >
          确认所选 {{ approvedCount }} 岗并发送
        </el-button>
        <div
          v-if="sendingPolicy"
          class="send-window-strip"
          :class="{ blocked: sendingPolicy.window_enabled && !sendingPolicy.window_status.allowed }"
        >
          <span>{{ sendWindowStatusText }}</span>
          <RouterLink to="/settings?tab=safety" class="policy-adjust-link">调整策略</RouterLink>
        </div>
      </div>
      <div v-if="bossConnectorEnabled" class="monitor-action-group">
        <el-button
          size="small"
          :disabled="sendMode === 'disabled'"
          :loading="scanningReplies"
          @click="emit('refresh-replies')"
        >
          刷新 HR 回复
        </el-button>
        <div class="monitor-status-strip">
          <span>{{ monitorStatusText }}</span>
          <RouterLink to="/settings?tab=safety" class="policy-adjust-link">调整监测</RouterLink>
        </div>
      </div>
    </div>
    <div v-if="status === 'pending_contact'" class="topn-bar">
      <label class="topn-input-group">
        <span>按当前筛选与排序取前</span>
        <input
          class="topn-number-input tabular-nums"
          type="number"
          :min="MIN_TOP_N"
          :max="MAX_TOP_N"
          step="1"
          aria-label="前 N 岗数量"
          :value="topN"
          :disabled="anyBatchRunning || topNPreparing !== null"
          @input="onTopNInput"
          @change="onTopNChange"
        />
        <span>岗</span>
      </label>
      <el-button
        :disabled="materialMode === 'disabled' || anyBatchRunning || topNPreparing !== null"
        :loading="topNPreparing === 'greeting'"
        @click="emit('topn-greeting')"
      >
        批量定制前 {{ topN }} 岗招呼语
      </el-button>
      <el-button
        v-if="bossConnectorEnabled"
        type="primary"
        plain
        :disabled="sendMode === 'disabled' || anyBatchRunning || topNPreparing !== null"
        :loading="topNPreparing === 'send'"
        @click="emit('topn-send')"
      >
        批量发送前 {{ topN }} 岗招呼语
      </el-button>
      <span class="topn-bar-hint">
        {{ bossConnectorEnabled ? '两项动作独立执行，均先弹窗确认；批量发送仅发纯文字' : '批量定制将先弹窗确认，完成后可一键复制招呼语人工投递' }}
      </span>
    </div>
  </el-card>
</template>

<style scoped>
.toolbar-card {
  padding: 14px 18px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
}

.toolbar-card :deep(.el-card__body) {
  padding: 0;
  display: grid;
  gap: 10px;
}

.toolbar-filter-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.toolbar-filter-row .status-select {
  width: 195px;
}

.toolbar-filter-row .search-input {
  flex: 1;
  min-width: 180px;
  max-width: 280px;
}

.toolbar-filter-row .platform-select {
  width: 132px;
}

.toolbar-filter-row .sort-select {
  width: 142px;
}

.toolbar-stat {
  font-size: 12px;
  color: #475569;
  white-space: nowrap;
  margin-left: auto;
}

.toolbar-action-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
  padding-top: 8px;
  border-top: 1px dashed #e2e8f0;
}

.batch-action-group,
.send-action-group,
.monitor-action-group {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.batch-action-group :deep(.el-button + .el-button),
.send-action-group :deep(.el-button + .el-button),
.monitor-action-group :deep(.el-button + .el-button) {
  margin-left: 0;
}

.send-window-strip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  font-size: 12px;
  line-height: 1.4;
  color: #1e40af;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 999px;
}

.send-window-strip.blocked {
  color: #b45309;
  background: #fffbeb;
  border-color: #fde68a;
}

.monitor-status-strip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  font-size: 12px;
  line-height: 1.4;
  color: #1e40af;
  background: #f4f8ff;
  border: 1px solid #dbe7fb;
  border-radius: 999px;
}

.policy-adjust-link {
  color: #2563eb;
  font-weight: 600;
  text-decoration: none;
}

.policy-adjust-link:hover {
  text-decoration: underline;
}

.topn-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px dashed #e2e8f0;
}

.topn-input-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #334155;
}

.topn-number-input {
  width: 64px;
  height: 32px;
  padding: 0 8px;
  font-size: 13px;
  color: #0f172a;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  text-align: center;
}

.topn-number-input:disabled {
  background: #f1f5f9;
  color: #94a3b8;
  cursor: not-allowed;
}

.topn-bar-hint {
  font-size: 12px;
  color: #64748b;
}
</style>
