<script setup lang="ts">
import { computed } from 'vue'
import { ElButton, ElCard, ElProgress, ElTag } from 'element-plus'

export interface BoardBatchProgressState {
  kind: 'material' | 'sending'
  title: string
  status: 'running' | 'completed' | 'partial' | 'paused' | 'failed'
  total: number
  completed: number
  success: number
  failed: number
  closed?: number
  needsReview?: number
  paused?: number
  cancelled?: number
  detail?: string
}

const props = defineProps<{
  progress: BoardBatchProgressState
}>()

const emit = defineEmits<{
  dismiss: []
}>()

const percentage = computed(() => {
  if (props.progress.total <= 0) return 0
  return Math.min(100, Math.round((props.progress.completed / props.progress.total) * 100))
})

const statusLabel = computed(() => {
  switch (props.progress.status) {
    case 'running':
      return '执行中'
    case 'completed':
      return '已完成'
    case 'partial':
      return '部分完成'
    case 'paused':
      return '已暂停'
    case 'failed':
    default:
      return '已失败'
  }
})

const tagType = computed<'primary' | 'success' | 'warning' | 'danger'>(() => {
  switch (props.progress.status) {
    case 'running':
      return 'primary'
    case 'completed':
      return 'success'
    case 'partial':
    case 'paused':
      return 'warning'
    case 'failed':
    default:
      return 'danger'
  }
})

const progressBarStatus = computed<'' | 'success' | 'warning' | 'exception'>(() => {
  switch (props.progress.status) {
    case 'completed':
      return 'success'
    case 'partial':
    case 'paused':
      return 'warning'
    case 'failed':
      return 'exception'
    default:
      return ''
  }
})

const summaryText = computed(() => {
  const p = props.progress
  if (p.kind === 'sending') {
    const parts = [
      `已处理 ${p.completed} / ${p.total} 岗`,
      `成功 ${p.success}`,
    ]
    if ((p.closed ?? 0) > 0) parts.push(`关闭/停招 ${p.closed}`)
    if (p.failed > 0) parts.push(`失败 ${p.failed}`)
    if ((p.needsReview ?? 0) > 0) parts.push(`待核对 ${p.needsReview}`)
    if ((p.paused ?? 0) > 0) parts.push(`暂停 ${p.paused}`)
    if ((p.cancelled ?? 0) > 0) parts.push(`取消 ${p.cancelled}`)
    return parts.join(' · ')
  }
  const parts = [
    `已完成 ${p.completed} / ${p.total} 岗`,
    `成功 ${p.success}`,
  ]
  if (p.failed > 0) parts.push(`失败 ${p.failed}`)
  return parts.join(' · ')
})
</script>

<template>
  <el-card shadow="never" class="batch-progress-card" aria-label="批量任务进度">
    <template #header>
      <div class="progress-head">
        <div class="progress-title-group">
          <b>任务进度 · {{ progress.title }}</b>
          <el-tag :type="tagType" size="small" effect="light">{{ statusLabel }}</el-tag>
        </div>
        <el-button
          v-if="progress.status !== 'running'"
          size="small"
          text
          @click="emit('dismiss')"
        >
          关闭
        </el-button>
      </div>
    </template>
    <el-progress :percentage="percentage" :status="progressBarStatus" />
    <p class="progress-summary tabular-nums">
      <span>{{ summaryText }}</span>
      <span v-if="progress.detail" class="progress-detail">{{ progress.detail }}</span>
    </p>
  </el-card>
</template>

<style scoped>
.batch-progress-card {
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
}

.progress-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.progress-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.progress-title-group b {
  font-size: 15px;
  color: #1e293b;
}

.progress-summary {
  margin: 12px 0 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  font-size: 13px;
  color: #475569;
}

.progress-detail {
  color: #64748b;
}
</style>
