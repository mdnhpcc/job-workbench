<script setup lang="ts">
import { computed, defineComponent, h, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElAlert, ElButton, ElCheckbox, ElCollapse, ElCollapseItem, ElTag } from 'element-plus'
import { createLatestRequestGate } from '../../api/reviews'
import { materialHistory, previewPage } from '../../api/materials'
import { approveSending, runSendingBatch, sendingConfig } from '../../api/sending'
import type { MaterialRequest } from '../../types/materials'
import type { ApprovalItem } from '../../types/sending'
import { isSendNoticeCode, materialErrorLabel, sendNoticeLabel } from '../../utils/labels'

const CollapseWrapper = defineComponent({
  props: {
    embedded: Boolean,
    title: { type: String, required: true },
  },
  setup(wrapperProps, { slots }) {
    return () =>
      wrapperProps.embedded
        ? slots.default?.()
        : h(ElCollapse, null, () => h(ElCollapseItem, { title: wrapperProps.title }, () => slots.default?.()))
  },
})

const props = withDefaults(
  defineProps<{
    jobId: number
    company: string
    title: string
    refreshKey?: number
    embedded?: boolean
    initialSelected?: boolean
    canSendViaConnector?: boolean
  }>(),
  {
    canSendViaConnector: true,
  },
)
const emit = defineEmits<{ selection: [item: ApprovalItem | null]; sent: []; updated: []; 'edit-greeting': [] }>()

const connectorSendSupported = computed(() => props.canSendViaConnector !== false)

const history = ref<MaterialRequest[]>([])
const error = ref('')
const notice = ref('')
const busy = ref(false)
const sendImages = ref(false)
const selected = ref(Boolean(props.initialSelected))
const runtimeMode = ref<'disabled' | 'fixture' | 'production'>('disabled')

const modeMessage = computed(() => {
  if (runtimeMode.value === 'production') {
    return '确认后将通过本地 Chrome 向 BOSS 发送所审核文字及所选页图。'
  }
  if (runtimeMode.value === 'fixture') {
    return '确认后仅向本地虚构会话夹具发送。'
  }
  return '发送适配器已禁用。'
})

const ready = computed(() => {
  const resumeRequest = history.value.find(request => request.resume_versions.length > 0) ?? null
  const resume = resumeRequest?.resume_versions.at(-1) ?? null
  const greetingRequest = history.value.find(request => request.greeting_versions.length > 0) ?? null
  const greeting = greetingRequest?.greeting_versions.at(-1) ?? null
  if (!greetingRequest || !greeting) return null
  return { request: greetingRequest, resume, greeting }
})

const item = computed<ApprovalItem | null>(() => {
  if (ready.value?.greeting.review_status !== 'ready') return null
  if (!connectorSendSupported.value) return null
  const resume = ready.value.resume
  if (sendImages.value && !resume) return null
  return {
    job_id: props.jobId,
    resume_version_id: resume ? resume.id : null,
    greeting_version_id: ready.value.greeting.id,
    send_images: resume ? sendImages.value : false,
  }
})

const batchItem = computed<ApprovalItem | null>(() => {
  if (!connectorSendSupported.value) return null
  if (!ready.value || ready.value.greeting.review_status !== 'ready' || !ready.value.greeting.text.trim()) {
    return null
  }
  const resume = ready.value.resume
  return {
    job_id: props.jobId,
    resume_version_id: resume ? resume.id : null,
    greeting_version_id: ready.value.greeting.id,
    send_images: false,
  }
})

watch(
  () => ready.value?.resume,
  value => {
    if (!value) sendImages.value = false
  },
  { immediate: true },
)

function publishSelection() {
  emit('selection', connectorSendSupported.value && selected.value ? batchItem.value : null)
}

const historyGate = createLatestRequestGate<{ jobId: number; items: MaterialRequest[] }>({
  success({ jobId, items }) {
    if (props.jobId !== jobId) return
    history.value = items
    error.value = ''
    publishSelection()
  },
  error(value) {
    error.value = value instanceof Error ? materialErrorLabel(value.message) : '材料读取失败'
  },
  settled() {},
})

function load() {
  const jobId = props.jobId
  return historyGate.run(async () => ({
    jobId,
    items: await materialHistory(jobId),
  }))
}

async function confirm() {
  if (busy.value || !connectorSendSupported.value || !item.value || runtimeMode.value === 'disabled') return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const tasks = await approveSending([item.value])
    const executed = await runSendingBatch(tasks[0].batch_id)
    const noticedTask = executed.find(task => isSendNoticeCode(task.error_code))
    if (noticedTask) {
      notice.value = sendNoticeLabel(noticedTask.error_code)
    }
    selected.value = false
    emit('selection', null)
    emit('sent')
    await load()
  } catch (value) {
    error.value = value instanceof Error ? materialErrorLabel(value.message) : '发送失败'
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  try {
    runtimeMode.value = (await sendingConfig()).mode
    await load()
  } catch (value) {
    error.value = value instanceof Error ? value.message : '发送模式读取失败'
  }
})

watch(
  () => props.initialSelected,
  value => {
    selected.value = Boolean(value)
  },
  { immediate: true },
)

watch(
  [() => props.jobId, () => props.refreshKey],
  ([jobId], [prevJobId]) => {
    if (jobId !== prevJobId) {
      historyGate.invalidate()
      selected.value = Boolean(props.initialSelected)
      history.value = []
      error.value = ''
      notice.value = ''
    }
    load()
  },
)

onBeforeUnmount(() => {
  historyGate.invalidate()
})
</script>
<template>
  <CollapseWrapper :embedded="embedded" title="审核并确认发送">
    <div class="approval">
      <el-alert
        v-if="!connectorSendSupported"
        type="warning"
        :closable="false"
        title="当前岗位暂不支持通过连接器发送（非 BOSS 平台、手动占位岗位或缺少有效原帖链接），请复制招呼语后前往原平台人工投递。"
      />
      <el-alert v-if="runtimeMode === 'disabled'" type="warning" :closable="false" :title="modeMessage" />
      <el-alert
        v-if="runtimeMode === 'production'"
        type="info"
        :closable="false"
        title="发送时将在专用 Chrome 中自动打开后台标签页完成发送并安全关闭；若该浏览器同时开着 BOSS 聊天页，受 BOSS 单会话机制影响原聊天页可能短暂提示重连。"
      />
        <el-alert v-if="notice" type="warning" :closable="true" :title="notice" @close="notice = ''" />
        <el-alert v-if="error" type="error" :closable="false" :title="error" />
        <p><b>{{ company }} · {{ title }}</b></p>
        <el-button @click="load">刷新材料版本</el-button>
        <div v-if="ready">
          <div class="ready-tags">
            <el-tag v-if="ready.resume" type="success" effect="light">
              定制简历已就绪（{{ ready.resume.artifact.pages.length }} 页）
            </el-tag>
            <el-tag v-else type="info">当前无定制简历（仅发送招呼语）</el-tag>
            <el-tag
              :type="ready.greeting.review_status === 'ready' ? 'success' : 'warning'"
              effect="light"
            >
              {{ ready.greeting.review_status === 'ready' ? '招呼语已就绪' : '招呼语待修改' }}
            </el-tag>
          </div>
          <el-alert
            v-if="ready.greeting.review_status === 'needs_edit'"
            type="warning"
            :closable="false"
            title="内容需人工修改后使用；系统不会发送。"
          />
          <div class="greeting-readonly">
            <div class="greeting-readonly-head">
              <span class="greeting-readonly-label">待发送招呼语</span>
              <el-button size="small" type="primary" plain @click="emit('edit-greeting')">
                前往修改招呼语
              </el-button>
            </div>
            <p class="greeting-readonly-text">{{ ready.greeting.text }}</p>
          </div>
          <template v-if="ready.resume">
            <p>页图审核（{{ ready.resume.artifact.pages.length }} 页）</p>
            <div class="pages">
              <figure v-for="page in ready.resume.artifact.pages" :key="page.page">
                <img
                  :src="previewPage(ready.resume.id, page.page)"
                  :alt="`第 ${page.page} 页简历预览`"
                />
                <figcaption>第 {{ page.page }} 页</figcaption>
              </figure>
            </div>
          </template>
          <el-checkbox v-model="sendImages" :disabled="!ready.resume">
            确认附带全部页图；否则仅发送文字
          </el-checkbox>
          <p v-if="!ready.resume" class="note">当前无定制简历，仅发送招呼语。</p>
          <div class="actions">
            <el-checkbox
              v-model="selected"
              :disabled="!batchItem || runtimeMode === 'disabled'"
              @change="publishSelection"
            >
              加入批量招呼发送名单
            </el-checkbox>
            <span class="batch-text-only-hint">批量发送仅发文字招呼语</span>
            <el-button
              type="primary"
              :loading="busy"
              :disabled="!item || runtimeMode === 'disabled'"
              @click="confirm"
            >
              确认本岗并发送
            </el-button>
          </div>
        </div>
      <p v-else>尚无已就绪的招呼语；请先生成或编辑招呼语。</p>
    </div>
  </CollapseWrapper>
</template>
<style scoped>
.approval {
  display: grid;
  gap: 10px;
}

.approval p {
  margin: 0;
}

.ready-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.note {
  font-size: 13px;
  color: #475569;
}

.greeting-readonly {
  display: grid;
  gap: 8px;
  padding: 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.greeting-readonly-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.greeting-readonly-label {
  font-size: 13px;
  font-weight: 600;
  color: #334155;
}

.greeting-readonly-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 14px;
  line-height: 1.6;
  color: #1e293b;
}

.pages {
  display: flex;
  gap: 12px;
  overflow: auto;
}

.pages figure {
  margin: 0;
  min-width: 150px;
  width: 150px;
}

.pages img {
  width: 100%;
  border: 1px solid #ddd;
}

.pages figcaption {
  font-size: 11px;
  overflow-wrap: anywhere;
}

.actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.batch-text-only-hint {
  font-size: 12px;
  color: #64748b;
}
</style>
