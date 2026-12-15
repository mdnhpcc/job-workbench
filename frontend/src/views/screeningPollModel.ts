import type { ReviewBatch } from '../types/reviews'

export interface RefBox<T> {
  value: T
}

export interface PollReviewBatchContext {
  batch: RefBox<ReviewBatch | null>
  recordsPage: RefBox<number>
  stopPolling: () => void
  scheduleNext: (delayMs: number) => void
  reviewBatch: (id: string) => Promise<ReviewBatch>
  loadCandidates: () => Promise<unknown>
  loadRecords: (page: number) => Promise<unknown>
  notifySuccess: (message: string) => void
  notifyError: (message: string) => void
}

export function isReviewBatchActive(batch: ReviewBatch | null | undefined): boolean {
  if (!batch) return false
  return ['pending', 'running'].includes(batch.status) || batch.auto_greeting_summary?.status === 'running'
}

export async function pollReviewBatchAction(ctx: PollReviewBatchContext): Promise<void> {
  if (!isReviewBatchActive(ctx.batch.value)) {
    ctx.stopPolling()
    return
  }
  const batchId = ctx.batch.value!.id
  try {
    ctx.batch.value = await ctx.reviewBatch(batchId)
    if (isReviewBatchActive(ctx.batch.value)) {
      ctx.scheduleNext(180)
      return
    }
    ctx.recordsPage.value = 1
    await Promise.all([ctx.loadCandidates(), ctx.loadRecords(1)])
    ctx.notifySuccess(
      ctx.batch.value.mode === 'production' ? '真实模型精筛已结束' : '本地模拟精筛已结束',
    )
  } catch (error) {
    ctx.notifyError(error instanceof Error ? error.message : '批次读取失败')
    ctx.stopPolling()
  }
}
