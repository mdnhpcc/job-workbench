<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElAlert, ElButton, ElCard, ElMessage } from 'element-plus'
import ReviewSelection from '../components/reviews/ReviewSelection.vue'
import ReviewProgress from '../components/reviews/ReviewProgress.vue'
import ReviewResult from '../components/reviews/ReviewResult.vue'
import ReviewDetailDrawer from '../components/reviews/ReviewDetailDrawer.vue'
import JobDetailDialog from '../components/collection/JobDetailDialog.vue'
import { collectionJobDetail } from '../api/collection'
import { getModelProviderConfig } from '../api/settings'
import {
  createLatestRequestGate,
  createReviewBatch,
  currentReviewBatch,
  reviewBatch,
  reviewCandidates,
  reviewConfig,
  reviewItem,
  reviewRecords,
  runReviewBatch,
} from '../api/reviews'
import { isReviewBatchActive, pollReviewBatchAction } from './screeningPollModel'
import type { CollectionJobDetail } from '../types/collection'
import type {
  ReviewBatch,
  ReviewCandidate,
  ReviewItemDetail,
  ReviewRecordPage,
} from '../types/reviews'
import { runtimeModeLabel } from '../utils/labels'
import {
  MANUAL_JOB_INGESTED_EVENT,
  openManualPasteDialog,
  type ManualJobIngestedEventDetail,
} from '../utils/manualPasteEvents'
import {
  DEFAULT_SCREENING_STATE,
  VALID_RECORDS_PAGE_SIZES,
  loadScreeningViewState,
  saveScreeningViewState,
} from '../utils/screeningPrefs'

const SCREENING_STATE_KEY = 'jw:view:screening'
const initialScreeningState = loadScreeningViewState(SCREENING_STATE_KEY, {
  ...DEFAULT_SCREENING_STATE,
  autoGenerateGreetings: true,
  hideOutOfSalaryRange: true,
  recordsPageSize: 10,
})

const jobs = ref<ReviewCandidate[]>([])
const selected = ref<number[]>([])
const mode = ref<'checked' | 'quantity'>(initialScreeningState.mode)
const quantity = ref(initialScreeningState.quantity)
const reasoningEffort = ref<'low' | 'high'>(initialScreeningState.reasoningEffort)
const isDeepseekOfficial = ref(true)
const autoGenerateGreetings = ref(initialScreeningState.autoGenerateGreetings)
const hideOutOfSalaryRange = ref(initialScreeningState.hideOutOfSalaryRange)
const batch = ref<ReviewBatch | null>(null)
const records = ref<ReviewRecordPage | null>(null)
const recordsPage = ref(initialScreeningState.recordsPage)
const recordsPageSize = ref(initialScreeningState.recordsPageSize)

watch(
  [mode, quantity, reasoningEffort, autoGenerateGreetings, hideOutOfSalaryRange, recordsPage, recordsPageSize],
  ([nextMode, nextQty, nextEffort, nextAutoGreeting, nextHideSalary, nextRecordsPage, nextRecordsPageSize]) => {
    saveScreeningViewState(
      {
        mode: nextMode,
        quantity: nextQty,
        reasoningEffort: nextEffort,
        autoGenerateGreetings: nextAutoGreeting,
        hideOutOfSalaryRange: nextHideSalary,
        recordsPage: nextRecordsPage,
        recordsPageSize: nextRecordsPageSize,
      },
      SCREENING_STATE_KEY,
    )
  },
)
const detail = ref<ReviewItemDetail | null>(null)
const candidateLoading = ref(false)
const startLoading = ref(false)
const recordsLoading = ref(false)
const detailLoading = ref(false)
const candidateError = ref('')
const recordsError = ref('')
const detailError = ref('')
const detailVisible = ref(false)
const jobDetail = ref<CollectionJobDetail | null>(null)
const jobDetailLoading = ref(false)
const jobDetailError = ref('')
const jobDetailVisible = ref(false)
const runtimeMode = ref<'disabled' | 'fixture' | 'production'>('disabled')
let timer: number | undefined

const candidateGate = createLatestRequestGate<ReviewCandidate[]>({
  success(value) {
    jobs.value = value
    selected.value = selected.value.filter(id => value.some(job => job.job_id === id))
    candidateError.value = ''
  },
  error(error) {
    candidateError.value = error instanceof Error ? error.message : '候选岗位读取失败'
  },
  settled() {
    candidateLoading.value = false
  },
})

const recordsGate = createLatestRequestGate<ReviewRecordPage>({
  success(value) {
    recordsPage.value = value.page
    recordsPageSize.value = value.page_size
    records.value = value
    recordsError.value = ''
  },
  error(error) {
    recordsError.value = error instanceof Error ? error.message : '精筛历史读取失败'
  },
  settled() {
    recordsLoading.value = false
  },
})

const detailGate = createLatestRequestGate<ReviewItemDetail>({
  success(value) {
    if (detailVisible.value) {
      detail.value = value
      detailError.value = ''
    }
  },
  error(error) {
    if (detailVisible.value) {
      detailError.value = error instanceof Error ? error.message : '冻结详情读取失败'
    }
  },
  settled() {
    detailLoading.value = false
  },
})

const jobDetailGate = createLatestRequestGate<CollectionJobDetail>({
  success(value) {
    if (jobDetailVisible.value) {
      jobDetail.value = value
      jobDetailError.value = ''
    }
  },
  error(error) {
    if (jobDetailVisible.value) {
      jobDetailError.value = error instanceof Error ? error.message : '岗位详情读取失败'
    }
  },
  settled() {
    jobDetailLoading.value = false
  },
})

function openJobDetail(jobId: number) {
  jobDetail.value = null
  jobDetailError.value = ''
  jobDetailVisible.value = true
  jobDetailLoading.value = true
  return jobDetailGate.run(() => collectionJobDetail(jobId))
}

function setJobDetailVisible(value: boolean) {
  jobDetailVisible.value = value
  if (!value) {
    jobDetailGate.invalidate()
    jobDetail.value = null
    jobDetailError.value = ''
    jobDetailLoading.value = false
  }
}

function loadCandidates() {
  candidateLoading.value = true
  return candidateGate.run(() =>
    reviewCandidates('', 50, false, hideOutOfSalaryRange.value),
  )
}

function setHideOutOfSalaryRange(value: boolean) {
  hideOutOfSalaryRange.value = value
  void loadCandidates()
}

function loadRecords(page = recordsPage.value, pageSize = recordsPageSize.value) {
  let reqPage = Number.isInteger(page) && page >= 1 ? page : 1
  const reqSize = VALID_RECORDS_PAGE_SIZES.has(pageSize) ? pageSize : DEFAULT_SCREENING_STATE.recordsPageSize
  recordsPage.value = reqPage
  recordsPageSize.value = reqSize
  recordsLoading.value = true
  return recordsGate.run(async () => {
    while (true) {
      const result = await reviewRecords(reqPage, reqSize)
      const lastPage = Math.max(1, Math.ceil(result.total / reqSize))
      if (reqPage <= lastPage) return result
      reqPage = lastPage
    }
  })
}

function changeRecordsPageSize(size: number) {
  return loadRecords(1, size)
}

function openDetail(id: number) {
  detail.value = null
  detailError.value = ''
  detailVisible.value = true
  detailLoading.value = true
  return detailGate.run(() => reviewItem(id))
}

function setDetailVisible(value: boolean) {
  detailVisible.value = value
  if (!value) {
    detailGate.invalidate()
    detail.value = null
    detailError.value = ''
    detailLoading.value = false
  }
}

function stopPolling() {
  if (timer !== undefined) {
    window.clearTimeout(timer)
    timer = undefined
  }
}

function poll() {
  return pollReviewBatchAction({
    batch,
    recordsPage,
    stopPolling,
    scheduleNext: delayMs => {
      timer = window.setTimeout(poll, delayMs)
    },
    reviewBatch,
    loadCandidates,
    loadRecords,
    notifySuccess: message => {
      ElMessage.success(message)
    },
    notifyError: message => {
      ElMessage.error(message)
    },
  })
}

async function start() {
  if (startLoading.value) return
  if (runtimeMode.value === 'disabled') {
    ElMessage.error('模型适配器已禁用')
    return
  }
  startLoading.value = true
  try {
    const selectedMode = runtimeMode.value === 'production' ? ('production' as const) : ('fake' as const)
    const payload =
      mode.value === 'checked'
        ? {
            mode: selectedMode,
            job_ids: selected.value,
            reasoning_effort: reasoningEffort.value,
            auto_generate_greetings: autoGenerateGreetings.value,
          }
        : {
            mode: selectedMode,
            quantity: quantity.value,
            search: '',
            filter_by_salary: hideOutOfSalaryRange.value,
            reasoning_effort: reasoningEffort.value,
            auto_generate_greetings: autoGenerateGreetings.value,
          }
    batch.value = await createReviewBatch(payload)
    batch.value = await runReviewBatch(batch.value.id)
    stopPolling()
    timer = window.setTimeout(poll, 80)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '精筛启动失败')
  } finally {
    startLoading.value = false
  }
}

async function handleManualJobIngested(event?: Event) {
  void loadCandidates()
  const detailBatch = (event as CustomEvent<ManualJobIngestedEventDetail> | undefined)?.detail?.batch
  const active = detailBatch ?? (await currentReviewBatch().catch(() => null))
  if (active) {
    const prevBatchId = batch.value?.id
    batch.value = active
    if (isReviewBatchActive(active)) {
      if (timer === undefined || prevBatchId !== active.id) {
        stopPolling()
        timer = window.setTimeout(poll, 80)
      }
    }
  }
}

onMounted(async () => {
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener(MANUAL_JOB_INGESTED_EVENT, handleManualJobIngested)
  }
  try {
    const [config, providerCfg] = await Promise.all([
      reviewConfig(),
      getModelProviderConfig().catch(() => null),
    ])
    runtimeMode.value = config.mode as typeof runtimeMode.value
    isDeepseekOfficial.value = providerCfg ? providerCfg.is_deepseek_official : true
    await Promise.all([loadCandidates(), loadRecords()])
    batch.value = await currentReviewBatch()
    if (isReviewBatchActive(batch.value)) {
      timer = window.setTimeout(poll, 80)
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '精筛工作台读取失败')
  }
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
    window.removeEventListener(MANUAL_JOB_INGESTED_EVENT, handleManualJobIngested)
  }
  candidateGate.invalidate()
  recordsGate.invalidate()
  detailGate.invalidate()
  jobDetailGate.invalidate()
  stopPolling()
})
</script>
<template>
  <section class="screening">
    <el-alert
      v-if="runtimeMode === 'disabled'"
      type="warning"
      :closable="false"
      :title="`运行模式：${runtimeModeLabel(runtimeMode)}。模型适配器已禁用。`"
    />
    <el-card shadow="never">
      <template #header>
        <div class="card-head-row">
          <b>选择岗位</b>
          <el-button size="small" type="primary" plain @click="openManualPasteDialog()">
            粘贴岗位 JD
          </el-button>
        </div>
      </template>
      <ReviewSelection
        :runtime-mode="runtimeMode"
        :jobs="jobs"
        :selected="selected"
        :mode="mode"
        :quantity="quantity"
        :reasoning-effort="reasoningEffort"
        :is-deepseek-official="isDeepseekOfficial"
        :auto-generate-greetings="autoGenerateGreetings"
        :loading="startLoading || candidateLoading"
        :hide-out-of-salary-range="hideOutOfSalaryRange"
        :error="candidateError"
        @update:selected="value => selected = value"
        @update:mode="value => mode = value"
        @update:quantity="value => quantity = value"
        @update:reasoning-effort="value => reasoningEffort = value"
        @update:auto-generate-greetings="value => autoGenerateGreetings = value"
        @update:hide-out-of-salary-range="setHideOutOfSalaryRange"
        @detail="openJobDetail"
        @start="start"
      />
    </el-card>
    <el-card v-if="batch" shadow="never">
      <template #header><b>批次进度</b></template>
      <ReviewProgress :batch="batch" />
    </el-card>
    <el-card shadow="never">
      <template #header><b>精筛记录（成功与失败均保留）</b></template>
      <p v-if="recordsLoading">正在读取精筛历史…</p>
      <p v-if="recordsError" class="error">{{ recordsError }}</p>
      <ReviewResult :records="records" @page="loadRecords" @page-size="changeRecordsPageSize" @detail="openDetail" />
    </el-card>
    <JobDetailDialog
      :model-value="jobDetailVisible"
      :loading="jobDetailLoading"
      :error="jobDetailError"
      :detail="jobDetail"
      @update:model-value="setJobDetailVisible"
    />
    <ReviewDetailDrawer
      :model-value="detailVisible"
      :loading="detailLoading"
      :error="detailError"
      :detail="detail"
      @update:model-value="setDetailVisible"
    />
  </section>
</template>
<style scoped>
.screening {
  max-width: 1180px;
  margin: 0 auto;
  display: grid;
  gap: 16px;
}

.el-card {
  padding: 22px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
}

.error {
  color: #b42318;
}

.card-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
</style>
