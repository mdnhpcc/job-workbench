<script setup lang="ts">
import { RouterLink } from 'vue-router'
import { ElAlert, ElButton, ElCard, ElInput, ElOption, ElSelect } from 'element-plus'
import type { BoardStatus, FollowupBoard } from '../../api/reviews'
import type { SendingPolicyResponse } from '../../api/settings'
import type { MaterialRequestKind } from '../../types/materials'
import { BOARD_STATUS_LABELS } from './boardHelpers'

const boardStatusKeys = Object.keys(BOARD_STATUS_LABELS) as BoardStatus[]

defineProps<{
  status: BoardStatus
  search: string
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
  scanningReplies: boolean
  sendingPolicy: SendingPolicyResponse | null
  sendWindowStatusText: string
  monitorStatusText: string
  error: string
  safetyAlert: string
  scanNotice: { type: 'success' | 'warning' | 'error'; title: string } | null
  batchMessage: string
}>()

const emit = defineEmits<{
  'update:status': [value: BoardStatus]
  'update:search': [value: string]
  'update:sort': [value: string]
  change: []
  batch: [requestKind: MaterialRequestKind]
  'confirm-batch': []
  'refresh-replies': []
}>()

function onStatusChange(value: BoardStatus) {
  emit('update:status', value)
  emit('change')
}

function onSearchInput(value: string) {
  emit('update:search', value)
  emit('change')
}

function onSortChange(value: string) {
  emit('update:sort', value)
  emit('change')
}
</script>

<template>
  <el-alert v-if="sendMode === 'disabled'" type="warning" :closable="false" :title="sendModeMessage" />
  <el-alert v-if="error" type="error" :closable="false" :title="error" />
  <el-alert v-if="safetyAlert" type="error" :closable="false" :title="safetyAlert" />
  <el-alert v-if="scanNotice" :type="scanNotice.type" :closable="false" :title="scanNotice.title" />
  <el-alert v-if="batchMessage" type="success" :closable="false" :title="batchMessage" />
  <el-card shadow="never" class="toolbar-card">
    <div class="filters">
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
        clearable
        placeholder="岗位编号／公司／标题"
        @update:model-value="onSearchInput"
      />
      <el-select
        :model-value="sort"
        aria-label="排序方式"
        @update:model-value="onSortChange"
      >
        <el-option label="总分降序" value="score" />
        <el-option label="匹配分降序" value="base_score" />
        <el-option label="最近精筛" value="recent" />
        <el-option label="状态更新时间" value="status_updated" />
      </el-select>
      <span v-if="data" class="tabular-nums">当前模型匹配分门槛：{{ data.policy.threshold }} 分 · 共 {{ data.total }} 个</span>
      <template v-if="status === 'pending_contact'">
        <el-button
          :disabled="!selectedCount || materialMode === 'disabled'"
          :loading="batching"
          @click="emit('batch', 'greeting')"
        >
          批量生成招呼语（{{ selectedCount }}）
        </el-button>
        <el-button
          :disabled="!selectedCount || materialMode === 'disabled'"
          :loading="batching"
          @click="emit('batch', 'resume')"
        >
          批量生成定制简历（{{ selectedCount }}）
        </el-button>
        <el-button
          :disabled="!selectedCount || materialMode === 'disabled'"
          :loading="batching"
          @click="emit('batch', 'both')"
        >
          一键批量定制（{{ selectedCount }}）
        </el-button>
      </template>
      <div v-if="status !== 'early_exit'" class="send-action-group">
        <el-button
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
      <div class="monitor-action-group">
        <el-button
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
  </el-card>
</template>

<style scoped>
.toolbar-card {
  padding: 20px 22px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
}

.filters {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.filters .el-input {
  max-width: 380px;
}

.filters .el-select {
  width: 170px;
}

.filters .status-select {
  width: 215px;
}

.send-action-group,
.monitor-action-group {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.send-window-strip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  font-size: 12px;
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
  gap: 8px;
  padding: 5px 10px;
  font-size: 12px;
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
</style>
