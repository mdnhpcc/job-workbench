import { ref } from 'vue'
import { materialRequest } from '../../api/materials'
import { sendingBatchSummary } from '../../api/sending'
import type { BoardBatchProgressState } from './BoardBatchProgress.vue'
import { summarizeMaterialBatchProgress, summarizeSendingBatchProgress } from './boardHelpers'

export function createBoardBatchController(hooks: {
  onMaterialComplete: (jobIds: number[]) => void
  onSendCountIncrease: () => void
}) {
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
    }
  }

  function trackMaterials(title: string, requestIds: string[], jobIds: number[]) {
    stopTimers()
    const gen = ++generation
    let inFlight = false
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
        if (!valid.length) return
        const { state, done } = summarizeMaterialBatchProgress(title, valid, requestIds.length)
        progress.value = state
        if (done) {
          stopTimers()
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
    const gen = ++generation
    let inFlight = false
    let lastSent = 0
    progress.value = {
      kind: 'sending',
      title: '批量发送招呼语',
      status: 'running',
      total,
      completed: 0,
      success: 0,
      failed: 0,
      needsReview: 0,
      paused: 0,
      cancelled: 0,
      detail: '按安全间隔依次发送中，完成后将自动刷新看板',
    }
    const poll = async () => {
      if (disposed || gen !== generation || inFlight) return
      inFlight = true
      try {
        const summary = await sendingBatchSummary(batchId)
        if (disposed || gen !== generation) return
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

  function dispose() {
    disposed = true
    stopTimers()
  }

  return { progress, dismiss, trackMaterials, startSending, dispose }
}
