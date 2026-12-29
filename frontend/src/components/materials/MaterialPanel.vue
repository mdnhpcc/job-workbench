<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElAlert, ElButton } from 'element-plus'
import {
  continueMaterial,
  createMaterial,
  materialConfig,
  materialHistory,
  reflowResume,
  reorderSource,
} from '../../api/materials'
import type { SourceOrder } from '../../api/materials'
import { createLatestRequestGate } from '../../api/reviews'
import type { MaterialConfig, MaterialLayout, MaterialRequest, MaterialRequestKind } from '../../types/materials'
import { materialStatusLabel, resolveMaterialApiError } from '../../utils/labels'
import GreetingEditor from './GreetingEditor.vue'
import ResumeWorkspaceDialog from './ResumeWorkspaceDialog.vue'
import {
  findOriginResumeVersion,
  findPreviousResumeVersion,
  isLocalReflowActive,
  latestReflowFailureMessage,
  resolveModelAvailable,
} from './materialPanelModel'

const props = defineProps<{ jobId: number; reviewItemId: number; open: boolean; batchRequestId?: string; refreshTick?: number }>()
const emit = defineEmits<{ updated: [] }>()
const history = ref<MaterialRequest[]>([])
const busy = ref(false)
const error = ref('')
const reflowError = ref('')
const syncTick = ref(0)
const workspaceDialogVisible = ref(false)
let timer: number | undefined

const latest = computed(() => history.value[0] ?? null)
const material = computed(() => history.value.find(item => item.resume_versions.length > 0) ?? null)
const resume = computed(() => material.value?.resume_versions.at(-1) ?? null)
const previousResume = computed(() => findPreviousResumeVersion(history.value, resume.value))
const originResume = computed(() => findOriginResumeVersion(history.value, resume.value))
const greetingRequest = computed(() => history.value.find(item => item.greeting_versions.length > 0) ?? null)
const greeting = computed(() => greetingRequest.value?.greeting_versions.at(-1) ?? null)
const isReflowing = computed(() => isLocalReflowActive(history.value))
const latestReflowError = computed(() => latestReflowFailureMessage(history.value))
const workspaceError = computed(() => reflowError.value || latestReflowError.value)
const hasActiveRequest = computed(() => history.value.some(x => ['pending', 'running'].includes(x.status)))

const historyGate = createLatestRequestGate<MaterialRequest[]>({
  success: value => {
    const hadActive = history.value.some(x => ['pending', 'running'].includes(x.status))
    history.value = value
    error.value = ''
    const nowActive = value.some(x => ['pending', 'running'].includes(x.status))
    if (hadActive && !nowActive) emit('updated')
  },
  error: value => {
    error.value = resolveMaterialApiError(value, '材料历史读取失败')
  },
  settled: () => {},
})

async function load() {
  await historyGate.run(() => materialHistory(props.jobId))
}

async function handleMaterialUpdated() {
  await load()
  emit('updated')
}

const config = ref<MaterialConfig | null>(null)
const modelAvailable = computed(() => resolveModelAvailable(config.value))
const activeMode = computed<'fake' | 'production'>(() =>
  config.value?.mode === 'production' ? 'production' : 'fake',
)

async function loadConfig() {
  config.value = null
  try {
    const value = await materialConfig()
    if (!['disabled', 'fixture', 'production'].includes(value.mode)) {
      throw new Error('材料模型配置无效，暂不能调用。')
    }
    config.value = value
  } catch {
    config.value = null
  }
}

async function generate(requestKind: MaterialRequestKind = 'both') {
  if (!modelAvailable.value || busy.value || hasActiveRequest.value) return
  busy.value = true
  error.value = ''
  reflowError.value = ''
  try {
    await createMaterial(props.jobId, props.reviewItemId, {
      mode: activeMode.value,
      request_kind: requestKind,
    })
    await load()
    emit('updated')
  } catch (e) {
    error.value = resolveMaterialApiError(e, '生成请求失败')
  } finally {
    busy.value = false
  }
}

async function resumeRun() {
  if (!modelAvailable.value || busy.value || !latest.value) return
  busy.value = true
  error.value = ''
  try {
    await continueMaterial(latest.value.id)
    await load()
    emit('updated')
  } catch (e) {
    error.value = resolveMaterialApiError(e, '继续失败')
  } finally {
    busy.value = false
  }
}

async function applyLayout(layout: MaterialLayout) {
  if (!resume.value || busy.value || isReflowing.value) return
  busy.value = true
  reflowError.value = ''
  try {
    await reflowResume({
      resume_version_id: resume.value.id,
      expected_current_resume_id: resume.value.id,
      font_size_px: layout.font_size_px,
      line_height: layout.line_height,
      page_margin_mm: layout.page_margin_mm,
      ...(layout.theme_id ? { theme_id: layout.theme_id } : {}),
    })
    await handleMaterialUpdated()
  } catch (e) {
    reflowError.value = resolveMaterialApiError(e, '重排失败')
    syncTick.value += 1
  } finally {
    busy.value = false
  }
}

async function reorder(order: SourceOrder) {
  if (!resume.value || busy.value || isReflowing.value) return
  busy.value = true
  reflowError.value = ''
  try {
    await reorderSource(resume.value.id, order)
    await handleMaterialUpdated()
  } catch (e) {
    reflowError.value = resolveMaterialApiError(e, '本地排序失败')
    syncTick.value += 1
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  loadConfig()
  load()
  timer = window.setInterval(() => {
    if (hasActiveRequest.value) load()
  }, 600)
})

watch(
  [() => props.jobId, () => props.open, () => props.batchRequestId, () => props.refreshTick],
  ([jobId, open, batchRequestId, refreshTick], [previousJobId, wasOpen, previousBatchRequestId, previousRefreshTick]) => {
    if (jobId !== previousJobId) {
      historyGate.invalidate()
      history.value = []
      reflowError.value = ''
      workspaceDialogVisible.value = false
      load()
    } else if ((open && !wasOpen) || batchRequestId !== previousBatchRequestId || refreshTick !== previousRefreshTick) {
      load()
    }
  },
)

onBeforeUnmount(() => {
  historyGate.invalidate()
  if (timer) clearInterval(timer)
})
</script>

<template>
  <section class="material-panel" aria-label="简历与招呼语">
    <el-alert v-if="error" type="error" :closable="false" :title="error" />
    <el-alert
      v-if="latest?.status === 'partial'"
      type="warning"
      :closable="false"
      :title="`本次部分完成：简历${materialStatusLabel(latest.resume_status)}，招呼语${materialStatusLabel(latest.greeting_status)}。已成功部分仍可单独查看和处理。`"
    />
    <el-alert
      v-if="latest && material && latest.id !== material.id && latest.status === 'pending'"
      type="info"
      :closable="false"
      title="新版定制简历正在排队中，请稍候（当前暂显示最近一次可用简历）。"
    />
    <el-alert
      v-else-if="latest && material && latest.id !== material.id && latest.status === 'running'"
      type="info"
      :closable="false"
      title="正在生成新版定制简历，请稍候（当前暂显示最近一次可用简历）。"
    />
    <el-alert
      v-else-if="latest && material && latest.id !== material.id"
      type="info"
      :closable="false"
      title="最新请求未生成新简历，当前显示最近一次可用简历。"
    />
    <el-alert v-if="material?.material_update_available" type="warning" :closable="false" title="材料可更新：冻结输入已有新版本。" />

    <div class="actions">
      <el-button
        type="primary"
        :loading="busy"
        :disabled="!modelAvailable || hasActiveRequest"
        @click="generate('greeting')"
      >
        生成招呼语
      </el-button>
      <el-button
        :loading="busy"
        :disabled="!modelAvailable || hasActiveRequest"
        @click="generate('resume')"
      >
        定制简历
      </el-button>
      <el-button
        :loading="busy"
        :disabled="!modelAvailable || hasActiveRequest"
        @click="generate('both')"
      >
        一键定制（简历+招呼语）
      </el-button>
      <el-button v-if="latest?.status === 'interrupted'" :disabled="!modelAvailable || busy" @click="resumeRun">
        继续未完成部分
      </el-button>
      <el-button
        v-if="resume"
        type="primary"
        class="workspace-trigger-btn"
        @click="workspaceDialogVisible = true"
      >
        预览与微调简历
      </el-button>
    </div>

    <ResumeWorkspaceDialog
      v-model="workspaceDialogVisible"
      :resume="resume"
      :previous-order="material?.previous_resume_order ?? null"
      :origin-order="material?.origin_resume_order ?? null"
      :previous-resume="previousResume"
      :origin-resume="originResume"
      :material="material"
      :busy="busy"
      :is-reflowing="isReflowing"
      :workspace-error="workspaceError"
      :sync-tick="syncTick"
      @apply-layout="applyLayout"
      @reorder="reorder"
    />

    <GreetingEditor :model-available="modelAvailable" :request-id="greetingRequest?.id ?? null" :resume="resume" :greeting="greeting" @saved="handleMaterialUpdated" />
  </section>
</template>

<style scoped>
.material-panel {
  display: grid;
  gap: 16px;
  padding: 20px 24px;
  margin-top: 8px;
  background: #fafcff;
  border: 1px solid #e2e9f3;
  border-radius: 10px;
}

.actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
</style>
