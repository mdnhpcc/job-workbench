import { ref } from 'vue'
import { materialRequest } from '../../api/materials'
import { recentSending, sendingBatchSummary } from '../../api/sending'
import type { SendTask } from '../../types/sending'
import { readSessionState, writeSessionState } from '../../utils/viewState'
import type { BoardBatchProgressState } from './BoardBatchProgress.vue'
import { summarizeMaterialBatchProgress, summarizeSendingBatchProgress } from './boardHelpers'

export const BOARD_MATERIAL_BATCH_KEY = 'jw:board:active-material-batch'

interface PersistedMaterialBatch {
  title: string
  requestIds: string[]
  jobIds: number[]
}

function saveActiveMaterialBatch(value: PersistedMaterialBatch | null) {
  writeSessionState<PersistedMaterialBatch | null>(BOARD_MATERIAL_BATCH_KEY, value)
}

function readActiveMaterialBatch(): PersistedMaterialBatch | null {
  const saved = readSessionState<PersistedMaterialBatch | null>(BOARD_MATERIAL_BATCH_KEY, null)
  if (!saved || typeof saved.title !== 'string' || !Array.isArray(saved.requestIds) || !saved.requestIds.length) {
    return null
  }
  const requestIds = saved.requestIds.filter((id): id is string => typeof id === 'string' && id.trim().length > 0)
  if (!requestIds.length) return null
  const jobIds = Array.isArray(saved.jobIds)
    ? saved.jobIds.filter((id): id is number => typeof id === 'number' && Number.isInteger(id))
    : []
  return { title: saved.title, requestIds, jobIds }
}

const MAX_INTER_TASK_SLEEP_MS = 150_000
const MAX_IDLE_POLL_TICKS_WITHOUT_RUNNING = 85
const MAX_CONSECUTIVE_MATERIAL_MISSING_TICKS = 3

export function findActiveSendingBatchId(tasks: SendTask[], nowMs = Date.now()): string | null {
  const grouped = new Map<string, SendTask[]>()
  for (const task of tasks) {
    const list = grouped.get(task.batch_id)
    if (list) list.push(task)
    else grouped.set(task.batch_id, [task])
  }
  for (const [batchId, batchTasks] of grouped.entries()) {
    const hasRunning = batchTasks.some(item => item.status === 'running')
    if (hasRunning) return batchId
    const hasPending = batchTasks.some(item => item.status === 'pending')
    const hasProcessed = batchTasks.some(item => item.status === 'sent' || item.status === 'failed')
    const hasStopped = batchTasks.some(
      item => item.status === 'paused' || item.status === 'needs_review' || item.status === 'interrupted',
    )
    if (hasPending && hasProcessed && !hasStopped) {
      const latestUpdatedMs = batchTasks.reduce((maxMs, item) => {
        const parsed = Date.parse(item.updated_at || item.approved_at || '')
        return Number.isFinite(parsed) ? Math.max(maxMs, parsed) : maxMs
      }, 0)
      if (latestUpdatedMs > 0 && nowMs - latestUpdatedMs <= MAX_INTER_TASK_SLEEP_MS) {
        return batchId
      }
    }
  }
  return null
}

export function createBoardBatchController(hooks: {
  getConnectorEnabled?: () => boolean
  onMaterialComplete: (jobIds: number[]) => void
  onSendCountIncrease: () => void
  onSendingComplete?: () => void
}) {
  const isConnectorEnabled = () => (hooks.getConnectorEnabled ? hooks.getConnectorEnabled() : true)
  const progress = ref<BoardBatchProgressState | null>(null)
  let materialTimer: ReturnType<typeof setInterval> | undefined
  let sendingTimer: ReturnType<typeof setInterval> | undefined
  let generation = 0
  let disposed = false

  function stopTimers() {
    if (materialTimer !== undefined) {
      clearInterval(materialTimer)
      materialTimer = undefined
    }
    if (sendingTimer !== undefined) {
      clearInterval(sendingTimer)
      sendingTimer = undefined
    }
  }

  function dismiss() {
    if (progress.value?.status !== 'running') {
      progress.value = null
      saveActiveMaterialBatch(null)
    }
  }

  function trackMaterials(
    title: string,
    requestIds: string[],
    jobIds: number[],
    options?: { restored?: boolean },
  ) {
    stopTimers()
    const gen = ++generation
    let inFlight = false
    let consecutiveMissingTicks = 0
    saveActiveMaterialBatch({ title, requestIds, jobIds })
    progress.value = {
      kind: 'material',
      title,
      status: 'running',
      total: requestIds.length,
      completed: 0,
      success: 0,
      failed: 0,
      detail: '后台生成中，完成后将自动刷新看板',
    }
    const tick = async () => {
      if (disposed || gen !== generation || inFlight) return
      inFlight = true
      try {
        const results = await Promise.all(requestIds.map(id => materialRequest(id).catch(() => null)))
        if (disposed || gen !== generation) return
        const valid = results.filter((item): item is NonNullable<typeof item> => item !== null)
        const missingCount = requestIds.length - valid.length
        if (missingCount === 0) {
          consecutiveMissingTicks = 0
        } else {
          consecutiveMissingTicks++
        }
        if (missingCount > 0 && consecutiveMissingTicks >= MAX_CONSECUTIVE_MATERIAL_MISSING_TICKS) {
          stopTimers()
          saveActiveMaterialBatch(null)
          if (!valid.length && options?.restored) {
            progress.value = null
            return
          }
          const { state } = summarizeMaterialBatchProgress(title, valid, requestIds.length)
          progress.value = {
            ...state,
            status: state.success > 0 ? 'partial' : 'failed',
            completed: Math.min(requestIds.length, state.completed + missingCount),
            failed: state.failed + missingCount,
            detail: '部分任务状态读取失败或已过期，请刷新看板核对结果',
          }
          if (state.success > 0) {
            hooks.onMaterialComplete(jobIds)
          }
          return
        }
        if (!valid.length) return
        const { state, done } = summarizeMaterialBatchProgress(title, valid, requestIds.length)
        progress.value = state
        if (done) {
          stopTimers()
          saveActiveMaterialBatch(null)
          hooks.onMaterialComplete(jobIds)
        }
      } finally {
        inFlight = false
      }
    }
    if (typeof setInterval === 'function') {
      materialTimer = setInterval(() => {
        void tick()
      }, 1500)
    }
    void tick()
  }

  function startSending(batchId: string, total: number): () => Promise<void> {
    stopTimers()
    saveActiveMaterialBatch(null)
    const gen = ++generation
    let inFlight = false
    let finished = false
    let lastSent = 0
    progress.value = {
      kind: 'sending',
      title: '批量发送招呼语',
      status: 'running',
      total,
      completed: 0,
      success: 0,
      failed: 0,
      closed: 0,
      needsReview: 0,
      paused: 0,
      cancelled: 0,
      detail: '按安全间隔依次发送中，完成后将自动刷新看板',
    }
    const poll = async () => {
      if (disposed || finished || gen !== generation || inFlight) return
      inFlight = true
      try {
        const summary = await sendingBatchSummary(batchId)
        if (disposed || finished || gen !== generation) return
        progress.value = summarizeSendingBatchProgress(summary, true)
        if (summary.sent > lastSent) {
          lastSent = summary.sent
          hooks.onSendCountIncrease()
        }
      } catch {
        /* wait for final summary once batch settles */
      } finally {
        inFlight = false
      }
    }
    if (typeof setInterval === 'function') {
      sendingTimer = setInterval(() => {
        void poll()
      }, 1500)
    }
    return async () => {
      finished = true
      stopTimers()
      if (disposed || gen !== generation) return
      const finalSummary = await sendingBatchSummary(batchId).catch(() => null)
      if (disposed || gen !== generation) return
      if (finalSummary) {
        progress.value = summarizeSendingBatchProgress(finalSummary, false)
      } else if (progress.value) {
        progress.value = {
          ...progress.value,
          status: progress.value.success > 0 ? 'partial' : 'failed',
          detail: '最终进度读取失败，可在页面底部「待处理发送任务」或刷新看板核对结果',
        }
      }
    }
  }

  function resumeSending(batchId: string) {
    stopTimers()
    const gen = ++generation
    let inFlight = false
    let lastSent = -1
    let lastSignature = ''
    let idleTicksWithoutRunning = 0
    const poll = async () => {
      if (disposed || gen !== generation || inFlight) return
      inFlight = true
      try {
        const summary = await sendingBatchSummary(batchId)
        if (disposed || gen !== generation) return
        const signature = `${summary.sent}:${summary.failed}:${summary.cancelled}:${summary.running}:${summary.paused}:${summary.needs_review}:${summary.interrupted}`
        if (summary.running > 0 || signature !== lastSignature) {
          idleTicksWithoutRunning = 0
          lastSignature = signature
        } else {
          idleTicksWithoutRunning++
        }
        const inInterTaskSleep =
          summary.running === 0 &&
          summary.pending > 0 &&
          summary.paused === 0 &&
          summary.needs_review === 0 &&
          summary.interrupted === 0 &&
          idleTicksWithoutRunning < MAX_IDLE_POLL_TICKS_WITHOUT_RUNNING
        const stillRunning = summary.running > 0 || inInterTaskSleep
        progress.value = summarizeSendingBatchProgress(summary, stillRunning)
        if (lastSent >= 0 && summary.sent > lastSent) {
          hooks.onSendCountIncrease()
        }
        lastSent = summary.sent
        if (!stillRunning) {
          stopTimers()
          hooks.onSendingComplete?.()
        }
      } catch {
        stopTimers()
        if (!disposed && gen === generation && progress.value?.status === 'running') {
          progress.value = {
            ...progress.value,
            status: progress.value.success > 0 ? 'partial' : 'failed',
            detail: '进度轮询失败，请刷新看板或在底部「待处理发送任务」核对结果',
          }
        }
      } finally {
        inFlight = false
      }
    }
    if (typeof setInterval === 'function') {
      sendingTimer = setInterval(() => {
        void poll()
      }, 1500)
    }
    void poll()
  }

  async function restoreActive() {
    const isRunning = () => progress.value?.status === 'running'
    if (disposed || isRunning()) return
    if (isConnectorEnabled()) {
      let tasks: SendTask[] = []
      try {
        const fetched = await recentSending()
        if (Array.isArray(fetched)) tasks = fetched
      } catch {
        tasks = []
      }
      if (disposed || isRunning()) return
      const activeBatchId = findActiveSendingBatchId(tasks)
      if (activeBatchId) {
        resumeSending(activeBatchId)
        return
      }
    }
    const savedMaterials = readActiveMaterialBatch()
    if (savedMaterials) {
      trackMaterials(savedMaterials.title, savedMaterials.requestIds, savedMaterials.jobIds, { restored: true })
    }
  }

  function dispose() {
    disposed = true
    stopTimers()
  }

  return { progress, dismiss, trackMaterials, startSending, resumeSending, restoreActive, dispose }
}
