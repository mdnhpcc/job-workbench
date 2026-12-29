<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElButton, ElCard, ElEmpty, ElMessage, ElPagination, ElSkeleton } from 'element-plus'
import { boardPage, createLatestRequestGate, reviewItem, type BoardStatus, type FollowupBoard } from '../api/reviews'
import { createMaterialBatch, materialConfig } from '../api/materials'
import { getOverviewSummary } from '../api/overview'
import BoardBatchProgress from '../components/board/BoardBatchProgress.vue'
import { createBoardBatchController } from '../components/board/boardBatchController'
import { createBoardMonitorController } from '../components/board/boardMonitorController'
import BoardToolbar from '../components/board/BoardToolbar.vue'
import BoardTopNConfirmDialog from '../components/board/BoardTopNConfirmDialog.vue'
import { createBoardTopNController } from '../components/board/boardTopN'
import BoardJobCard from '../components/board/BoardJobCard.vue'
import JobNoteDialog from '../components/board/JobNoteDialog.vue'
import ReviewDetailDrawer from '../components/reviews/ReviewDetailDrawer.vue'
import JobWorkspaceDrawer, { type WorkspaceTab } from '../components/board/JobWorkspaceDrawer.vue'
import SendQueue from '../components/sending/SendQueue.vue'
import { approveSending, recentSending, runSendingBatch, sendingConfig, setFollowup } from '../api/sending'
import { addCompanyBlacklist, getWorkspaceMode, notifyBossActivityChanged, saveJobNote, WORKSPACE_MODE_EVENT, type JobNote } from '../api/settings'
import { MANUAL_JOB_INGESTED_EVENT } from '../utils/manualPasteEvents'
import {
  applyOptimisticCompanyBlacklist, applyOptimisticNotePatch, applyOptimisticStatusTransition,
  buildBatchGreetingApproval, captureBoardSnapshot, createReviewDetailController,
  formatBoardEmptyDescription, loadInitialBoardState, normalizedCompanyKey,
  parseFocusQuery, parseStatusQuery, saveBoardViewState, syncApprovedWithBoard,
} from '../components/board/boardHelpers'
import type { MaterialRequestKind } from '../types/materials'
import type { BoardItem } from '../types/reviews'
import type { ApprovalItem, Followup, FollowupAction, FollowupStatus } from '../types/sending'
import { materialErrorLabel, materialRequestKindLabel, runtimeModeLabel } from '../utils/labels'

const route = useRoute()
const router = useRouter()
const initialBoardState = loadInitialBoardState(route.query.status)
const data = ref<FollowupBoard | null>(null)
const statusCounts = ref<Record<BoardStatus, number> | null>(null)
const search = ref(initialBoardState.search)
const platform = ref(initialBoardState.platform ?? '')
const sort = ref(initialBoardState.sort)
const status = ref<BoardStatus>(initialBoardState.status)
const focusedJobId = ref<number | null>(parseFocusQuery(route.query.focus))
const page = ref(initialBoardState.page)
const pageSize = ref(initialBoardState.pageSize)
const persistBoardState = () => saveBoardViewState({ status: status.value, search: search.value, platform: platform.value, sort: sort.value, page: page.value, pageSize: pageSize.value })
watch([status, search, sort, page, pageSize], persistBoardState)
watch(platform, persistBoardState)
const loading = ref(false)
const error = ref('')
const selected = ref<number[]>([])
const batching = ref(false)
const batchMessage = ref('')
const changingFollowups = ref(new Set<number>())
const batchedMaterials = ref<Record<number, string>>({})
const materialTicks = ref<Record<number, number>>({})
const approved = ref<Record<number, ApprovalItem>>({})
const sendBusy = ref(false)
const queueKey = ref(0)
const sendMode = ref<'disabled' | 'fixture' | 'production'>('disabled')
const sendModeMessage = ref('运行模式：已禁用。发送适配器已禁用。')
const materialMode = ref<'disabled' | 'fixture' | 'production'>('disabled')
const bossConnectorEnabled = ref(true)
const workspaceModeReady = ref(false)
const blacklistingCompanies = ref(new Set<string>())
const reviewDetail = createReviewDetailController(reviewItem)
const workspace = reactive<{ open: boolean; tab: WorkspaceTab; snapshot: (BoardItem & { followup: Followup }) | null }>({
  open: false, tab: 'materials', snapshot: null,
})
const noteDialog = reactive<{ open: boolean; job: (BoardItem & { followup: Followup }) | null; draft: string; saving: boolean; error: string }>({
  open: false, job: null, draft: '', saving: false, error: '',
})

const emptyStateDescription = computed(() => formatBoardEmptyDescription(search.value, status.value, platform.value))
const hasActiveFilters = computed(() => Boolean(search.value.trim() || platform.value))
const workspaceJob = computed(() =>
  workspace.snapshot ? (data.value?.items.find(item => item.job_id === workspace.snapshot?.job_id) ?? workspace.snapshot) : null,
)

function scrollToFocused() {
  if (focusedJobId.value !== null) void nextTick(() => document.getElementById(`board-job-${focusedJobId.value}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'center' }))
}
const gate = createLatestRequestGate<FollowupBoard>({
  success: value => { page.value = value.page; data.value = value; error.value = ''; approved.value = syncApprovedWithBoard(approved.value, value); scrollToFocused() },
  error: value => { error.value = value instanceof Error ? value.message : '看板读取失败' },
  settled: () => { loading.value = false },
})
async function refreshStatusCounts() {
  const overview = await getOverviewSummary().catch(() => null)
  if (overview?.funnel?.status_counts) statusCounts.value = overview.funnel.status_counts
}
function load(silent = false) {
  if (!silent) loading.value = true
  const [reqSearch, reqSort, reqStatus, reqPlatform, reqSize] = [search.value, sort.value, status.value, platform.value, pageSize.value]
  let reqPage = page.value
  return gate.run(async () => {
    while (true) {
      const result = reqPlatform ? await boardPage(reqSearch, reqSort, reqPage, reqSize, reqStatus, reqPlatform) : await boardPage(reqSearch, reqSort, reqPage, reqSize, reqStatus)
      const lastPage = Math.max(1, Math.ceil(result.total / reqSize))
      if (reqPage <= lastPage) return result
      reqPage = lastPage
    }
  })
}
const batchCtrl = createBoardBatchController({
  getConnectorEnabled: () => workspaceModeReady.value && bossConnectorEnabled.value,
  onMaterialComplete: jobIds => { for (const jobId of jobIds) bumpMaterialTick(jobId); void refreshStatusCounts(); void load(true) },
  onSendCountIncrease: () => notifyBossActivityChanged(),
  onSendingComplete: () => { queueKey.value++; notifyBossActivityChanged(); void refreshStatusCounts(); void load(true) },
})
const anyBatchRunning = computed(() => batching.value || sendBusy.value || batchCtrl.progress.value?.status === 'running')
const monitor = createBoardMonitorController({
  getSendMode: () => sendMode.value, getConnectorEnabled: () => workspaceModeReady.value && bossConnectorEnabled.value,
  clearError: () => { error.value = '' }, onRefreshBoard: () => load(true), onRefreshCounts: refreshStatusCounts,
})
function resetSelection(clearData = true) { selected.value = []; approved.value = {}; workspace.open = false; if (clearData) data.value = null }
function change() { page.value = 1; resetSelection(); topN.closeDialog(); void refreshStatusCounts(); void load() }
function clearSearch() { search.value = ''; platform.value = ''; change() }
function switchToPendingContact() { status.value = 'pending_contact'; change() }
function changePage(value: number) { if (value !== page.value) { page.value = value; resetSelection(); void load() } }
function changePageSize(value: number) { if (value !== pageSize.value) { pageSize.value = value; page.value = 1; resetSelection(); void load() } }

watch(() => route.query, query => {
  const nextStatus = parseStatusQuery(query.status)
  focusedJobId.value = parseFocusQuery(query.focus)
  if (nextStatus && nextStatus !== status.value) { status.value = nextStatus; change() }
  else scrollToFocused()
})
watch(bossConnectorEnabled, (next, prev) => {
  if (!next) { approved.value = {}; monitor.reset(); topN.closeDialog() }
  else if (next && !prev && workspaceModeReady.value) void monitor.init()
})
async function loadWorkspaceMode() {
  const modeState = await getWorkspaceMode().catch(() => null)
  if (modeState && typeof modeState.boss_connector_enabled === 'boolean') bossConnectorEnabled.value = modeState.boss_connector_enabled
  workspaceModeReady.value = true
}
const onModeEvent = (e: Event) => {
  const enabled = (e as CustomEvent<{ boss_connector_enabled?: boolean }>).detail?.boss_connector_enabled
  if (typeof enabled === 'boolean') bossConnectorEnabled.value = enabled
}
const onManualIngested = () => { void refreshStatusCounts(); void load(true) }
onMounted(async () => {
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener(WORKSPACE_MODE_EVENT, onModeEvent); window.addEventListener(MANUAL_JOB_INGESTED_EVENT, onManualIngested)
  }
  await loadWorkspaceMode()
  const queryStatus = parseStatusQuery(route.query.status)
  if (queryStatus && queryStatus !== status.value) { status.value = queryStatus; page.value = 1 }
  focusedJobId.value = parseFocusQuery(route.query.focus); void refreshStatusCounts(); void load()
  try { const config = await sendingConfig(); sendMode.value = config.mode; sendModeMessage.value = `运行模式：${runtimeModeLabel(config.mode)}。${config.message}` }
  catch (value) { error.value = value instanceof Error ? value.message : '发送模式读取失败' }
  materialMode.value = await materialConfig().then(c => c.mode).catch(() => 'disabled')
  if (bossConnectorEnabled.value) await monitor.init()
  void batchCtrl.restoreActive()
})

const bumpMaterialTick = (jobId: number) => { materialTicks.value[jobId] = (materialTicks.value[jobId] ?? 0) + 1 }
const handleDrawerUpdated = (jobId: number) => { bumpMaterialTick(jobId); void load() }
const openWorkspaceDrawer = (item: BoardItem & { followup: Followup }, tab: WorkspaceTab) => {
  workspace.snapshot = item; workspace.tab = tab; workspace.open = true
}

async function submitMaterialBatch(jobIds: number[], requestKind: MaterialRequestKind = 'both') {
  if (!jobIds.length || materialMode.value === 'disabled' || anyBatchRunning.value) return
  batching.value = true; batchMessage.value = ''; error.value = ''
  try {
    const mode = materialMode.value === 'production' ? 'production' : 'fake'
    const created = await createMaterialBatch(jobIds, { mode, request_kind: requestKind })
    for (const item of created) { batchedMaterials.value[item.job_id] = item.id; bumpMaterialTick(item.job_id) }
    const createdJobs = new Set(created.map(item => item.job_id))
    selected.value = selected.value.filter(jobId => !createdJobs.has(jobId))
    const label = materialRequestKindLabel(requestKind)
    if (created.length) batchCtrl.trackMaterials(label, created.map(item => item.id), created.map(item => item.job_id))
    else batchMessage.value = `已将 0 个岗位加入「${label}」队列`
  } catch (value) { error.value = value instanceof Error ? materialErrorLabel(value.message) : '批量入队失败' }
  finally { batching.value = false }
}
const batch = (requestKind: MaterialRequestKind = 'both') => submitMaterialBatch(selected.value, requestKind)
const toggle = (jobId: number, checked: boolean) => { selected.value = checked ? [...selected.value, jobId] : selected.value.filter(value => value !== jobId) }
const selectApproval = (jobId: number, item: ApprovalItem | null) => {
  if (item && !bossConnectorEnabled.value) return
  const values = { ...approved.value }
  if (item) values[jobId] = { ...item, send_images: false }; else delete values[jobId]
  approved.value = values
}
const toggleApproval = (item: BoardItem & { followup: Followup }, checked: boolean) => {
  if (!checked) { selectApproval(item.job_id, null); return }
  if (!bossConnectorEnabled.value) return
  const next = buildBatchGreetingApproval(item); if (next) selectApproval(item.job_id, next)
}
async function submitSendingApprovals(rawItems: ApprovalItem[], clearAllApproved = false) {
  if (!bossConnectorEnabled.value) return
  const items = rawItems.map(item => ({ ...item, send_images: false }))
  if (!items.length || sendMode.value === 'disabled' || anyBatchRunning.value) return
  sendBusy.value = true; batchMessage.value = ''; error.value = ''
  let finishTracking: (() => Promise<void>) | null = null
  try {
    const tasks = await approveSending(items)
    if (tasks.length) { finishTracking = batchCtrl.startSending(tasks[0].batch_id, tasks.length); await runSendingBatch(tasks[0].batch_id) }
    if (clearAllApproved) approved.value = {}
    else { const sentIds = new Set(items.map(item => item.job_id)); approved.value = Object.fromEntries(Object.entries(approved.value).filter(([k]) => !sentIds.has(Number(k)))) }
  } catch (value) { error.value = value instanceof Error ? value.message : '批量确认失败' }
  finally {
    if (finishTracking) await finishTracking()
    queueKey.value++; notifyBossActivityChanged(); void refreshStatusCounts(); void load(true); sendBusy.value = false
  }
}
async function confirmBatch() {
  const items = Object.values(approved.value).map(item => ({ ...item, send_images: false }))
  await submitSendingApprovals(items, true)
}

const topN = createBoardTopNController({
  getStatus: () => status.value, getSearch: () => search.value, getSort: () => sort.value, getPlatform: () => platform.value,
  getMaterialMode: () => materialMode.value, getSendMode: () => sendMode.value, isBatchBusy: () => anyBatchRunning.value,
  fetchBoardPage: boardPage, fetchRecentSending: recentSending,
  executeMaterialBatch: jobIds => submitMaterialBatch(jobIds, 'greeting'),
  executeSendingBatch: items => submitSendingApprovals(items, false),
  notifyInfo: message => ElMessage.info(message), onError: message => { error.value = message }, clearError: () => { error.value = '' },
})

function handleQueueUpdated() { notifyBossActivityChanged(); void refreshStatusCounts(); void load(true) }
function handleDrawerSent() {
  const jobId = workspaceJob.value?.job_id; if (jobId !== undefined) selectApproval(jobId, null)
  queueKey.value++; notifyBossActivityChanged(); void refreshStatusCounts(); void load()
}

async function changeStatus(jobId: number, action: FollowupAction, version: number, resumeVersionId?: string | null) {
  if (changingFollowups.value.has(jobId)) return
  changingFollowups.value.add(jobId); error.value = ''
  const bindable = action === 'awaiting_reply' || action === 'communicating' || action === 'interviewable'
  const bindResumeId = bindable ? (resumeVersionId ?? data.value?.items.find(i => i.job_id === jobId)?.latest_resume_id ?? null) : null
  const snap = captureBoardSnapshot(data.value, statusCounts.value, selected.value, approved.value)
  const optimistic = applyOptimisticStatusTransition(data.value, statusCounts.value, jobId, status.value, action)
  data.value = optimistic.board; statusCounts.value = optimistic.statusCounts
  toggle(jobId, false); selectApproval(jobId, null)
  try {
    const updated = bindResumeId ? await setFollowup(jobId, action, version, bindResumeId) : await setFollowup(jobId, action, version)
    if (bindResumeId) ElMessage.success('已标记投递进度，并绑定当前定制简历版本（模拟面试将优先使用）')
    if (workspace.snapshot?.job_id === jobId && updated && typeof updated.status === 'string') {
      workspace.snapshot = { ...workspace.snapshot, followup: { ...workspace.snapshot.followup, status: updated.status, version_seq: typeof updated.version_seq === 'number' ? updated.version_seq : workspace.snapshot.followup.version_seq } }
    }
    if (bindable) bumpMaterialTick(jobId)
    void refreshStatusCounts(); await load()
  } catch (value) {
    data.value = snap.board; statusCounts.value = snap.statusCounts; selected.value = snap.selected; approved.value = snap.approved
    const message = value instanceof Error ? value.message : '状态更新失败'
    error.value = message; ElMessage.error(message)
  } finally { changingFollowups.value.delete(jobId) }
}
function handleDrawerChangeStatus(item: BoardItem & { followup: Followup }, nextStatus: FollowupStatus) {
  if (nextStatus !== 'pending_contact') return changeStatus(item.job_id, nextStatus, item.followup.version_seq, item.latest_resume_id ?? null)
}

async function blacklistCompany(item: BoardItem & { followup: Followup }) {
  const company = item.company.trim()
  if (!company || blacklistingCompanies.value.has(company)) return
  blacklistingCompanies.value.add(company); error.value = ''
  const snap = captureBoardSnapshot(data.value, statusCounts.value, selected.value, approved.value)
  const dialogsSnap = { wsOpen: workspace.open, wsJob: workspace.snapshot, noteOpen: noteDialog.open, noteJob: noteDialog.job }
  const optimistic = applyOptimisticCompanyBlacklist(data.value, statusCounts.value, company, status.value)
  data.value = optimistic.board; statusCounts.value = optimistic.statusCounts
  const affected = optimistic.removedJobIds; affected.add(item.job_id)
  selected.value = selected.value.filter(jobId => !affected.has(jobId))
  approved.value = Object.fromEntries(Object.entries(approved.value).filter(([key]) => !affected.has(Number(key))))
  const norm = normalizedCompanyKey(company)
  if (workspaceJob.value && normalizedCompanyKey(workspaceJob.value.company).includes(norm)) { workspace.open = false; workspace.snapshot = null }
  if (noteDialog.job && normalizedCompanyKey(noteDialog.job.company).includes(norm)) { noteDialog.open = false; noteDialog.job = null }
  try {
    await addCompanyBlacklist({ company })
    ElMessage.success(`已将「${company}」加入公司黑名单`)
    void refreshStatusCounts(); await load()
  } catch (value) {
    data.value = snap.board; statusCounts.value = snap.statusCounts; selected.value = snap.selected; approved.value = snap.approved
    workspace.open = dialogsSnap.wsOpen; workspace.snapshot = dialogsSnap.wsJob
    noteDialog.open = dialogsSnap.noteOpen; noteDialog.job = dialogsSnap.noteJob
    const message = value instanceof Error ? value.message : '加入公司黑名单失败'
    error.value = message; ElMessage.error(message)
  } finally {
    blacklistingCompanies.value.delete(company)
  }
}

function openNoteDialog(item: BoardItem & { followup: Followup }) { noteDialog.job = item; noteDialog.draft = item.note?.content ?? ''; noteDialog.error = ''; noteDialog.open = true }
function handleNoteUpdated(jobId: number, note: JobNote | null) {
  data.value = applyOptimisticNotePatch(data.value, jobId, note)
  if (workspace.snapshot?.job_id === jobId) workspace.snapshot = { ...workspace.snapshot, note: note ? { ...note } : null }
  if (noteDialog.job?.job_id === jobId) noteDialog.job = { ...noteDialog.job, note: note ? { ...note } : null }
}
async function saveNoteDialog(clear = false) {
  const target = noteDialog.job; if (!target || noteDialog.saving) return
  noteDialog.saving = true; noteDialog.error = ''
  const previousNote = target.note ? { ...target.note } : null
  const trimmed = clear ? '' : noteDialog.draft.trim()
  handleNoteUpdated(target.job_id, trimmed ? { job_id: target.job_id, content: trimmed, updated_at: new Date().toISOString() } : null)
  try {
    const resp = await saveJobNote(target.job_id, clear ? '' : noteDialog.draft)
    handleNoteUpdated(target.job_id, resp.note); noteDialog.open = false; noteDialog.job = null
    ElMessage.success(resp.note ? '岗位备注已保存' : '岗位备注已清空')
  } catch (value) {
    handleNoteUpdated(target.job_id, previousNote); noteDialog.error = value instanceof Error ? value.message : '岗位备注保存失败'
  } finally { noteDialog.saving = false }
}
onBeforeUnmount(() => {
  if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
    window.removeEventListener(WORKSPACE_MODE_EVENT, onModeEvent); window.removeEventListener(MANUAL_JOB_INGESTED_EVENT, onManualIngested)
  }
  monitor.dispose(); batchCtrl.dispose(); gate.invalidate(); reviewDetail.dispose()
})
</script>

<template>
  <section class="board">
    <BoardToolbar
      v-model:status="status" v-model:search="search" v-model:platform="platform" v-model:sort="sort"
      :status-counts="statusCounts" :data="data" :selected-count="selected.length" :approved-count="Object.keys(approved).length"
      :material-mode="materialMode" :send-mode="sendMode" :send-mode-message="sendModeMessage"
      :batching="batching" :send-busy="sendBusy" :any-batch-running="anyBatchRunning"
      :top-n="topN.topN.value" :top-n-preparing="topN.preparingKind.value" :scanning-replies="monitor.scanningReplies.value"
      :sending-policy="monitor.sendingPolicy.value" :send-window-status-text="monitor.sendWindowStatusText.value" :monitor-status-text="monitor.monitorStatusText.value"
      :error="error" :safety-alert="monitor.monitorState.value?.safety_alert ?? ''" :scan-notice="monitor.scanNotice.value" :batch-message="batchMessage"
      :boss-connector-enabled="workspaceModeReady && bossConnectorEnabled"
      @change="change" @batch="batch" @confirm-batch="confirmBatch" @refresh-replies="monitor.refreshReplies"
      @update:top-n="topN.setTopN" @topn-greeting="topN.openGreetingPreview" @topn-send="topN.openSendPreview"
    />
    <BoardBatchProgress v-if="batchCtrl.progress.value" :progress="batchCtrl.progress.value" @dismiss="batchCtrl.dismiss" />
    <div v-if="loading && !data" class="board-skeleton" aria-label="看板加载中">
      <div v-for="n in 3" :key="n" class="job-card skeleton-card"><el-skeleton :rows="4" animated /></div>
    </div>
    <el-card v-else-if="!loading && !data?.items.length" shadow="never" class="board-empty-card">
      <el-empty :description="emptyStateDescription">
        <div class="empty-actions">
          <el-button v-if="hasActiveFilters" type="primary" @click="clearSearch">{{ platform ? '清空筛选条件' : '清空搜索条件' }}</el-button>
          <el-button v-if="status !== 'pending_contact'" @click="switchToPendingContact">查看待联系岗位</el-button>
          <el-button type="primary" :plain="hasActiveFilters" @click="router.push('/screening')">前往模型筛选</el-button>
          <el-button @click="router.push('/jobs')">前往岗位采集</el-button>
        </div>
      </el-empty>
    </el-card>
    <BoardJobCard
      v-for="item in data?.items ?? []" :key="item.review_item_id"
      :item="item" :status="status" :threshold="data?.policy.threshold ?? 0"
      :focused="focusedJobId === item.job_id" :selected="selected.includes(item.job_id)"
      :approved="Boolean(approved[item.job_id])" :send-disabled="sendMode === 'disabled'"
      :boss-connector-enabled="workspaceModeReady && bossConnectorEnabled"
      :changing-followup="changingFollowups.has(item.job_id)"
      :blacklisting="blacklistingCompanies.has(item.company)"
      :hr-replies="monitor.chatReplies.value[String(item.job_id)] ? [monitor.chatReplies.value[String(item.job_id)]] : []"
      @toggle="toggle" @toggle-approval="toggleApproval" @open-review-detail="reviewDetail.openDetail" @open-workspace="openWorkspaceDrawer"
      @open-note="openNoteDialog" @change-status="changeStatus" @blacklist-company="blacklistCompany"
    />
    <el-pagination
      v-if="data && data.total > 0" class="board-pagination" layout="total, sizes, prev, pager, next, jumper"
      :total="data.total" :page-sizes="[10, 20]" :page-size="pageSize" :current-page="page"
      @current-change="changePage" @size-change="changePageSize"
    />
    <SendQueue v-if="workspaceModeReady && bossConnectorEnabled" :key="queueKey" @updated="handleQueueUpdated" />
    <ReviewDetailDrawer
      :model-value="reviewDetail.open.value" :loading="reviewDetail.loading.value"
      :error="reviewDetail.error.value" :detail="reviewDetail.detail.value"
      @update:model-value="reviewDetail.setVisible"
    />
    <JobWorkspaceDrawer
      :model-value="workspace.open" :job="workspaceJob" :active-tab="workspace.tab"
      :batch-request-id="workspaceJob ? batchedMaterials[workspaceJob.job_id] : undefined"
      :refresh-tick="workspaceJob ? (materialTicks[workspaceJob.job_id] ?? 0) : 0"
      :approved-item="workspaceJob ? (approved[workspaceJob.job_id] ?? null) : null"
      :boss-connector-enabled="workspaceModeReady && bossConnectorEnabled"
      :changing-followup="Boolean(workspaceJob && changingFollowups.has(workspaceJob.job_id))"
      @update:model-value="value => workspace.open = value" @update:active-tab="tab => workspace.tab = tab"
      @updated="handleDrawerUpdated" @selection="selectApproval" @sent="handleDrawerSent" @note-updated="handleNoteUpdated"
      @change-status="handleDrawerChangeStatus"
    />
    <JobNoteDialog
      v-model="noteDialog.open" v-model:draft="noteDialog.draft"
      :job="noteDialog.job" :saving="noteDialog.saving" :error="noteDialog.error"
      @clear-error="noteDialog.error = ''" @save="saveNoteDialog"
    />
    <BoardTopNConfirmDialog
      v-if="topN.dialogOpen.value" :model-value="topN.dialogOpen.value" :preview="topN.preview.value"
      :submitting="topN.submitting.value" :disabled="anyBatchRunning"
      :sending-policy="monitor.sendingPolicy.value" :send-window-status-text="monitor.sendWindowStatusText.value"
      @update:model-value="topN.setDialogOpen" @confirm="topN.confirm"
    />
  </section>
</template>

<style scoped>
.board { max-width: 1180px; margin: 0 auto; display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
.board-skeleton { display: grid; gap: 16px; }
.job-card.skeleton-card, .board-empty-card { padding: 20px 22px; background: #ffffff; border: 1px solid #e6ebf2; border-radius: 12px; box-shadow: 0 1px 3px rgb(15 23 42 / 4%); }
.empty-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; }
.board-pagination { justify-content: flex-end; }
@media (max-width: 959px) { :global(body:has(.board)) { min-width: 700px; } }
</style>
