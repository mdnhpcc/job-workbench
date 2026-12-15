<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCard, ElPopconfirm, ElTag } from 'element-plus'
import {
  cancelSending,
  continueSending,
  continueSendingBatch,
  recentSending,
  resolveSending,
  runSendingBatch,
  sendingBatchSummary,
} from '../../api/sending'
import type { BatchSummary, SendTask } from '../../types/sending'
import { formatDateTime, isSendNoticeCode, sendErrorLabel, sendNoticeLabel, sendStepStatusLabel } from '../../utils/labels'

const ATTENTION_STATUSES = new Set<SendTask['status']>([
  'running',
  'pending',
  'paused',
  'interrupted',
  'failed',
  'needs_review',
])
const DANGER_STATUSES = new Set<SendTask['status']>(['failed', 'needs_review'])
const CANCELLABLE_STATUSES = new Set<SendTask['status']>([
  'pending',
  'failed',
  'interrupted',
  'paused',
])

const emit = defineEmits<{ updated: [] }>()

const items = ref<SendTask[]>([])
const summaries = ref<Record<string, BatchSummary>>({})
const error = ref('')
const busy = ref(false)
const expanded = ref(false)
const userToggled = ref(false)

const statusLabels: Record<SendTask['status'], string> = {
  pending: '待执行',
  running: '执行中',
  interrupted: '待继续',
  sent: '已发送',
  failed: '失败',
  needs_review: '待核对',
  paused: '已暂停',
  cancelled: '已取消',
}

function statusTagType(status: SendTask['status']): 'success' | 'danger' | 'warning' | 'info' | 'primary' {
  if (status === 'sent') return 'success'
  if (status === 'failed' || status === 'needs_review') return 'danger'
  if (status === 'paused' || status === 'interrupted') return 'warning'
  if (status === 'running' || status === 'pending') return 'primary'
  return 'info'
}

const attentionCount = computed(() => items.value.length)
const hasAttention = computed(() => attentionCount.value > 0)
const hasDanger = computed(() => items.value.some(item => DANGER_STATUSES.has(item.status)))

const batchGroups = computed(() => {
  const seen = new Map<string, { batchId: string; createdAt: string; tasks: SendTask[] }>()
  for (const item of items.value) {
    const existing = seen.get(item.batch_id)
    if (existing) {
      existing.tasks.push(item)
      if (item.approved_at && (!existing.createdAt || item.approved_at < existing.createdAt)) {
        existing.createdAt = item.approved_at
      }
    } else {
      seen.set(item.batch_id, {
        batchId: item.batch_id,
        createdAt: item.approved_at,
        tasks: [item],
      })
    }
  }
  return [...seen.values()]
})

function canCancel(item: SendTask): boolean {
  return CANCELLABLE_STATUSES.has(item.status)
}

function syncExpanded() {
  if (!userToggled.value) {
    expanded.value = hasAttention.value
  }
}

function toggleExpanded() {
  userToggled.value = true
  expanded.value = !expanded.value
}

let timer: ReturnType<typeof setInterval> | undefined
let disposed = false

function stopRunningPoll() {
  if (timer !== undefined) {
    clearInterval(timer)
    timer = undefined
  }
}

function syncRunningPoll() {
  if (disposed) {
    stopRunningPoll()
    return
  }
  const hasRunning = items.value.some(item => item.status === 'running')
  if (hasRunning && timer === undefined && typeof setInterval === 'function') {
    timer = setInterval(() => {
      void load()
    }, 1000)
  } else if (!hasRunning) {
    stopRunningPoll()
  }
}

function isAttentionTask(item: SendTask): boolean {
  return ATTENTION_STATUSES.has(item.status) && !(item.status === 'failed' && item.error_code === 'JOB_CLOSED')
}

function closedCount(summary: BatchSummary): number {
  return Math.max(0, summary.closed ?? 0)
}

function actionableFailedCount(summary: BatchSummary): number {
  return Math.max(0, summary.failed - closedCount(summary))
}

async function load() {
  try {
    const tasks = (await recentSending()).filter(isAttentionTask)
    if (disposed) return
    const batchIds = [...new Set(tasks.map(item => item.batch_id))]
    const results = batchIds.length ? await Promise.all(batchIds.map(id => sendingBatchSummary(id))) : []
    if (disposed) return
    items.value = tasks
    summaries.value = Object.fromEntries(batchIds.map((id, index) => [id, results[index]]))
    error.value = ''
    syncExpanded()
    syncRunningPoll()
  } catch (value) {
    if (disposed) return
    error.value = value instanceof Error ? value.message : '发送队列读取失败'
  }
}

async function act(action: () => Promise<unknown>) {
  busy.value = true
  try {
    await action()
    if (disposed) return
    await load()
    if (disposed) return
    emit('updated')
  } catch (value) {
    if (disposed) return
    error.value = value instanceof Error ? value.message : '操作失败'
  } finally {
    if (!disposed) busy.value = false
  }
}

onMounted(() => {
  void load()
})

onBeforeUnmount(() => {
  disposed = true
  stopRunningPoll()
})

defineExpose({ load })
</script>
<template>
  <el-card v-if="hasAttention || error" shadow="never" class="send-queue">
    <header class="queue-header">
      <div class="queue-heading">
        <h2>待处理发送任务</h2>
        <el-tag
          v-if="hasAttention"
          :type="hasDanger ? 'danger' : 'warning'"
          effect="light"
          size="small"
        >
          有 {{ attentionCount }} 条待处理任务
        </el-tag>
      </div>
      <div class="queue-header-actions">
        <el-button size="small" :disabled="busy" @click="load">刷新队列</el-button>
        <el-button
          size="small"
          plain
          :aria-expanded="expanded"
          @click="toggleExpanded"
        >
          {{ expanded ? '收起' : '展开' }}
        </el-button>
      </div>
    </header>

    <el-alert v-if="error" type="error" :closable="false" :title="error" />

    <div v-if="expanded && hasAttention" class="queue-body">
      <section v-for="batch in batchGroups" :key="batch.batchId" class="batch">
        <div class="batch-head">
          <h3>发送批次 · {{ formatDateTime(batch.createdAt) || '近期' }}</h3>
          <div class="batch-actions">
            <el-button
              v-if="summaries[batch.batchId]?.pending && !summaries[batch.batchId]?.paused && !summaries[batch.batchId]?.needs_review"
              size="small"
              type="primary"
              :disabled="busy"
              @click="act(() => runSendingBatch(batch.batchId))"
            >
              执行已确认批次
            </el-button>
            <el-button
              v-if="(summaries[batch.batchId]?.paused || summaries[batch.batchId]?.interrupted) && !summaries[batch.batchId]?.needs_review"
              size="small"
              type="primary"
              plain
              :disabled="busy"
              @click="act(() => continueSendingBatch(batch.batchId))"
            >
              主动继续批次
            </el-button>
          </div>
        </div>
        <p v-if="summaries[batch.batchId]" class="batch-summary">
          总数 {{ summaries[batch.batchId].total }}
          · 成功 {{ summaries[batch.batchId].sent }}
          <template v-if="closedCount(summaries[batch.batchId]) > 0">
            · 关闭/停招 {{ closedCount(summaries[batch.batchId]) }}
          </template>
          · 失败 {{ actionableFailedCount(summaries[batch.batchId]) }}
          · 暂停 {{ summaries[batch.batchId].paused }}
          · 待核对 {{ summaries[batch.batchId].needs_review }}
          · 已取消 {{ summaries[batch.batchId].cancelled }}
          · 待继续 {{ summaries[batch.batchId].pending + summaries[batch.batchId].interrupted }}
        </p>

        <article v-for="item in batch.tasks" :key="item.id" class="task-card">
          <div class="task-head">
            <b>{{ item.company }} · {{ item.title }}</b>
            <el-tag :type="statusTagType(item.status)" size="small">
              {{ statusLabels[item.status] }}
            </el-tag>
          </div>
          <p class="task-meta">
            审批 {{ formatDateTime(item.approved_at) }} · {{ item.snapshot.send_images ? '图文' : '仅文字' }}
          </p>
          <el-alert
            v-if="item.status === 'sent' && isSendNoticeCode(item.error_code)"
            type="warning"
            :closable="false"
            :title="sendNoticeLabel(item.error_code)"
          />
          <p v-else-if="item.error_code" class="task-error">{{ sendErrorLabel(item.error_code) }}</p>
          <ol class="step-list">
            <li v-for="step in item.steps" :key="step.id">
              {{ step.kind === 'image' ? '页图' : '文字' }} {{ step.ordinal }}：{{ sendStepStatusLabel(step.status, item.status) }}（尝试 {{ step.attempt_count }} 次）
            </li>
          </ol>

          <div class="task-actions">
            <el-button
              v-if="item.status === 'failed' || (item.status === 'interrupted' && !summaries[batch.batchId]?.paused)"
              size="small"
              type="primary"
              plain
              :disabled="busy"
              @click="act(() => continueSending(item.id))"
            >
              手动继续未完成步骤
            </el-button>
            <el-popconfirm
              v-if="canCancel(item)"
              title="确认放弃此发送任务？放弃后可重新核对并发送。"
              confirm-button-text="确认放弃"
              cancel-button-text="取消"
              @confirm="act(() => cancelSending(item.id))"
            >
              <template #reference>
                <el-button size="small" type="danger" plain :disabled="busy">
                  放弃此任务
                </el-button>
              </template>
            </el-popconfirm>
            <template v-if="item.status === 'needs_review'">
              <p class="review-prompt">结果未知，请先人工核对对应会话记录。</p>
              <el-button size="small" type="success" plain :disabled="busy" @click="act(() => resolveSending(item.id, true))">
                已确认送达
              </el-button>
              <el-button size="small" type="warning" plain :disabled="busy" @click="act(() => resolveSending(item.id, false))">
                已确认未送达
              </el-button>
            </template>
          </div>
        </article>
      </section>
    </div>
  </el-card>
</template>
<style scoped>
.send-queue {
  border-radius: 12px;
  border: 1px solid #e6ebf2;
}

.queue-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.queue-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.queue-heading h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #1e293b;
}

.queue-header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.queue-body {
  margin-top: 12px;
  display: grid;
  gap: 12px;
}

.empty-hint {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 13px;
}

.batch {
  padding-top: 12px;
  border-top: 1px solid #e2e9f3;
  display: grid;
  gap: 10px;
}

.batch-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.batch-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #334155;
}

.batch-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.batch-summary {
  margin: 0;
  font-size: 13px;
  color: #64748b;
}

.task-card {
  padding: 12px;
  border: 1px solid #e6ebf2;
  border-radius: 8px;
  background: #fafbfd;
  display: grid;
  gap: 6px;
}

.task-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.task-meta {
  margin: 0;
  font-size: 13px;
  color: #64748b;
}

.task-error {
  margin: 0;
  font-size: 13px;
  color: #c2410c;
}

.step-list {
  margin: 2px 0;
  padding-left: 20px;
  font-size: 13px;
  color: #475569;
}

.task-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 4px;
}

.review-prompt {
  width: 100%;
  margin: 0;
  font-size: 13px;
  color: #b45309;
}
</style>
