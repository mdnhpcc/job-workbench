<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElAlert, ElCard, ElMessage } from 'element-plus'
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
import { pollReviewBatchAction } from './screeningPollModel'
import type { CollectionJobDetail } from '../types/collection'
import type {
  ReviewBatch,
  ReviewCandidate,
  ReviewItemDetail,
  ReviewRecordPage,
} from '../types/reviews'
import { runtimeModeLabel } from '../utils/labels'
import { readSessionState, writeSessionState } from '../utils/viewState'

interface ScreeningViewState {
  mode: 'checked' | 'quantity'
  quantity: number
  reasoningEffort: 'low' | 'high'
  autoGenerateGreetings: boolean
  hideOutOfSalaryRange: boolean
  recordsPage: number
  recordsPageSize: number
}

const SCREENING_STATE_KEY = 'jw:view:screening'
const VALID_RECORDS_PAGE_SIZES = new Set([10, 20, 50])
const DEFAULT_SCREENING_STATE: ScreeningViewState = {
  mode: 'quantity',
  quantity: 2,
  reasoningEffort: 'high',
  autoGenerateGreetings: true,
  hideOutOfSalaryRange: true,
  recordsPage: 1,
  recordsPageSize: 10,
}

function loadInitialScreeningState(): ScreeningViewState {
  const saved = readSessionState<Partial<ScreeningViewState>>(SCREENING_STATE_KEY, DEFAULT_SCREENING_STATE)
  const rawQty = Number(saved?.quantity)
  const validQty = Number.isInteger(rawQty) && rawQty >= 1 && rawQty <= 50 ? rawQty : DEFAULT_SCREENING_STATE.quantity
  const rawPage = Number(saved?.recordsPage)
  const validPage = Number.isInteger(rawPage) && rawPage >= 1 ? rawPage : DEFAULT_SCREENING_STATE.recordsPage
  const rawPageSize = Number(saved?.recordsPageSize)
  const validPageSize = VALID_RECORDS_PAGE_SIZES.has(rawPageSize) ? rawPageSize : DEFAULT_SCREENING_STATE.recordsPageSize
  return {
    mode: saved?.mode === 'checked' || saved?.mode === 'quantity' ? saved.mode : DEFAULT_SCREENING_STATE.mode,
    quantity: validQty,
    reasoningEffort: saved?.reasoningEffort === 'low' || saved?.reasoningEffort === 'high' ? saved.reasoningEffort : DEFAULT_SCREENING_STATE.reasoningEffort,
    autoGenerateGreetings: typeof saved?.autoGenerateGreetings === 'boolean' ? saved.autoGenerateGreetings : DEFAULT_SCREENING_STATE.autoGenerateGreetings,
    hideOutOfSalaryRange: typeof saved?.hideOutOfSalaryRange === 'boolean' ? saved.hideOutOfSalaryRange : DEFAULT_SCREENING_STATE.hideOutOfSalaryRange,
    recordsPage: validPage,
    recordsPageSize: validPageSize,
  }
}

const initialScreeningState = loadInitialScreeningState()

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
    const cleanQty = Number.isInteger(nextQty) && nextQty >= 1 && nextQty <= 50 ? nextQty : DEFAULT_SCREENING_STATE.quantity
    const cleanPage = Number.isInteger(nextRecordsPage) && nextRecordsPage >= 1 ? nextRecordsPage : DEFAULT_SCREENING_STATE.recordsPage
    const cleanPageSize = VALID_RECORDS_PAGE_SIZES.has(nextRecordsPageSize) ? nextRecordsPageSize : DEFAULT_SCREENING_STATE.recordsPageSize
    writeSessionState<ScreeningViewState>(SCREENING_STATE_KEY, {
      mode: nextMode,
      quantity: cleanQty,
      reasoningEffort: nextEffort,
      autoGenerateGreetings: nextAutoGreeting,
      hideOutOfSalaryRange: nextHideSalary,
      recordsPage: cleanPage,
      recordsPageSize: cleanPageSize,
    })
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

onMounted(async () => {
  try {
    const [config, providerCfg] = await Promise.all([
      reviewConfig(),
      getModelProviderConfig().catch(() => null),
    ])
    runtimeMode.value = config.mode as typeof runtimeMode.value
    isDeepseekOfficial.value = providerCfg ? providerCfg.is_deepseek_official : true
    await Promise.all([loadCandidates(), loadRecords()])
    batch.value = await currentReviewBatch()
    if (batch.value && ['pending', 'running'].includes(batch.value.status)) {
      timer = window.setTimeout(poll, 80)
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '精筛工作台读取失败')
  }
})

onBeforeUnmount(() => {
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
      <template #header><b>选择岗位</b></template>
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
</style>
