<script setup lang="ts">
import { computed } from 'vue'
import { ElAlert, ElButton, ElDialog, ElTag } from 'element-plus'
import type { SendingPolicyResponse } from '../../api/settings'
import { platformLabel } from '../../utils/labels'
import { boardSortLabel } from './boardHelpers'
import { hasReadyGreeting, type TopNPreview } from './boardTopN'

const props = defineProps<{
  modelValue: boolean
  preview: TopNPreview | null
  submitting: boolean
  disabled: boolean
  sendingPolicy: SendingPolicyResponse | null
  sendWindowStatusText: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  confirm: []
}>()

const dialogTitle = computed(() => {
  if (!props.preview) return '批量操作确认'
  return props.preview.kind === 'greeting'
    ? `确认批量定制前 ${props.preview.requestedCount} 岗招呼语`
    : `人工确认：批量发送前 ${props.preview.requestedCount} 岗招呼语`
})

const searchSummary = computed(() => {
  const trimmed = props.preview?.search.trim() ?? ''
  const plat = props.preview?.platform?.trim() ?? ''
  const platText = plat && plat !== 'all' ? platformLabel(plat) : ''
  if (trimmed && platText) return `平台「${platText}」 · 关键词「${trimmed}」`
  if (platText) return `平台「${platText}」`
  if (trimmed) return `关键词「${trimmed}」`
  return '全部待沟通岗位'
})

const sortSummary = computed(() => (props.preview ? boardSortLabel(props.preview.sort) : ''))

const shortfallAlertTitle = computed(() => {
  if (!props.preview) return ''
  const actual = props.preview.items.length
  const target = props.preview.requestedCount
  if (actual >= target) return ''
  if (props.preview.kind === 'greeting') {
    return `当前仅命中 ${actual} 岗（少于目标前 ${target} 岗），将按实际 ${actual} 岗执行批量定制`
  }
  return `当前仅命中 ${actual} 岗可发送（少于目标前 ${target} 岗），将按实际 ${actual} 岗执行纯文字发送`
})

const sendSkipSummary = computed(() => {
  if (!props.preview || props.preview.kind !== 'send') return ''
  const parts: string[] = []
  if (props.preview.skippedUnsupportedCount > 0) {
    parts.push(`跳过 ${props.preview.skippedUnsupportedCount} 岗暂不支持连接器发送`)
  }
  if (props.preview.skippedNoGreetingCount > 0) {
    parts.push(`跳过 ${props.preview.skippedNoGreetingCount} 岗未备好可用招呼语`)
  }
  if (props.preview.skippedActiveTaskCount > 0) {
    parts.push(`跳过 ${props.preview.skippedActiveTaskCount} 岗已有进行中或待处理发送任务`)
  }
  return parts.join('；')
})

const isSendWindowBlocked = computed(
  () => Boolean(props.sendingPolicy?.window_enabled && !props.sendingPolicy.window_status.allowed),
)

const displaySendWindowText = computed(
  () => props.sendWindowStatusText || '发送窗口状态：以当前发送安全策略为准',
)

const confirmButtonLabel = computed(() => {
  if (!props.preview) return '确认执行'
  const count = props.preview.items.length
  return props.preview.kind === 'greeting'
    ? `确认定制 ${count} 岗招呼语`
    : `确认纯文字发送 ${count} 岗`
})
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="dialogTitle"
    width="680px"
    @update:model-value="value => emit('update:modelValue', value)"
  >
    <div v-if="preview" class="topn-dialog-body">
      <div class="topn-summary-bar">
        <span>筛选：{{ searchSummary }}</span>
        <span>排序：{{ sortSummary }}</span>
        <span class="tabular-nums">命中：{{ preview.items.length }} / {{ preview.requestedCount }} 岗</span>
      </div>

      <el-alert
        v-if="shortfallAlertTitle"
        type="warning"
        :closable="false"
        :title="shortfallAlertTitle"
      />

      <template v-if="preview.kind === 'greeting'">
        <el-alert
          v-if="preview.existingReadyCount > 0"
          type="info"
          :closable="false"
          :title="`其中 ${preview.existingReadyCount} 岗已有可用招呼语，本次仍将重新生成新版本；本动作仅生成招呼语，不会自动发送。`"
        />
        <p v-else class="topn-hint">本动作仅将命中岗位加入招呼语生成队列，完成后可核对正文再决定是否发送，绝不自动发送。</p>

        <ul class="topn-list">
          <li v-for="(item, idx) in preview.items" :key="item.job_id" class="topn-item">
            <div class="topn-item-head">
              <div class="topn-item-main">
                <span class="topn-rank tabular-nums">#{{ idx + 1 }}</span>
                <strong class="topn-title">{{ item.title }}</strong>
                <span class="topn-company">{{ item.company }}</span>
                <span class="topn-job-id tabular-nums">岗位 #{{ item.job_id }}</span>
              </div>
              <div class="topn-item-tags">
                <el-tag size="small" effect="light">总分 {{ item.projection.final_score ?? '—' }}</el-tag>
                <el-tag
                  v-if="hasReadyGreeting(item)"
                  type="success"
                  size="small"
                  effect="light"
                >
                  已有可用招呼语
                </el-tag>
                <el-tag v-else type="info" size="small" effect="light">待生成</el-tag>
              </div>
            </div>
          </li>
        </ul>
      </template>

      <template v-else>
        <el-alert
          :type="isSendWindowBlocked ? 'warning' : 'info'"
          :closable="false"
          :title="displaySendWindowText"
        />
        <el-alert
          v-if="sendSkipSummary"
          type="info"
          :closable="false"
          :title="`筛选排除说明：${sendSkipSummary}`"
        />
        <p class="topn-hint">
          本次仅发送纯文字招呼语（不附带简历图片），请核对以下 {{ preview.items.length }} 岗的岗位信息与招呼语正文后确认发送。
        </p>

        <ul class="topn-list">
          <li v-for="(entry, idx) in preview.items" :key="entry.item.job_id" class="topn-item send-item">
            <div class="topn-item-head">
              <div class="topn-item-main">
                <span class="topn-rank tabular-nums">#{{ idx + 1 }}</span>
                <strong class="topn-title">{{ entry.item.title }}</strong>
                <span class="topn-company">{{ entry.item.company }}</span>
                <span class="topn-job-id tabular-nums">岗位 #{{ entry.item.job_id }}</span>
              </div>
              <div class="topn-item-tags">
                <el-tag size="small" effect="light">总分 {{ entry.item.projection.final_score ?? '—' }}</el-tag>
                <el-tag type="primary" size="small" effect="light">纯文字</el-tag>
              </div>
            </div>
            <p class="topn-greeting-preview">{{ entry.greetingText }}</p>
          </li>
        </ul>
      </template>
    </div>

    <template #footer>
      <div class="topn-dialog-footer">
        <el-button :disabled="submitting" @click="emit('update:modelValue', false)">取消</el-button>
        <el-button
          type="primary"
          :loading="submitting"
          :disabled="disabled || !preview?.items.length"
          @click="emit('confirm')"
        >
          {{ confirmButtonLabel }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.topn-dialog-body {
  display: grid;
  gap: 10px;
}

.topn-summary-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 8px 12px;
  font-size: 13px;
  color: #334155;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.topn-hint {
  margin: 0;
  font-size: 12px;
  color: #64748b;
}

.topn-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 8px;
  max-height: 360px;
  overflow-y: auto;
}

.topn-item {
  padding: 10px 12px;
  border: 1px solid #e6ebf2;
  border-radius: 8px;
  background: #ffffff;
}

.topn-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.topn-item-main {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}

.topn-rank {
  color: #64748b;
  font-weight: 600;
}

.topn-title {
  color: #0f172a;
}

.topn-company {
  color: #475569;
}

.topn-job-id {
  font-size: 12px;
  color: #94a3b8;
}

.topn-item-tags {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.topn-greeting-preview {
  margin: 8px 0 0;
  padding: 8px 10px;
  font-size: 12px;
  line-height: 1.5;
  color: #1e293b;
  background: #f8fafc;
  border-radius: 6px;
  white-space: pre-wrap;
  word-break: break-word;
}

.topn-dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
