import { describe, it, expect, vi } from 'vitest'
import source from './ScreeningView.vue?raw'
import drawerSource from '../components/reviews/ReviewDetailDrawer.vue?raw'
import { pollReviewBatchAction } from './screeningPollModel'
import type { ReviewBatch } from '../types/reviews'

describe('review completion and readable history', () => {
  it.each(['production', 'fake'] as const)('uses the completed batch mode for %s completion', async mode => {
    const batch = { value: { id: 'TEST ONLY', mode, status: 'running' } as unknown as ReviewBatch }
    const recordsPage = { value: 3 }
    const loadCandidates = vi.fn(async () => {})
    const loadRecords = vi.fn(async () => {})
    const notifySuccess = vi.fn()
    const notifyError = vi.fn()

    await pollReviewBatchAction({
      batch,
      recordsPage,
      stopPolling: vi.fn(),
      scheduleNext: vi.fn(),
      reviewBatch: vi.fn(async () => ({ id: 'TEST ONLY', mode, status: 'completed' }) as unknown as ReviewBatch),
      loadCandidates,
      loadRecords,
      notifySuccess,
      notifyError,
    })

    expect(notifySuccess).toHaveBeenCalledWith(mode === 'production' ? '真实模型精筛已结束' : '本地模拟精筛已结束')
    expect(loadRecords).toHaveBeenCalledWith(1)
    expect(notifyError).not.toHaveBeenCalled()
  })

  it('reads the projected snapshot in shared ReviewDetailDrawer and identifies it as this run rather than current data', () => {
    expect(source).toContain('<ReviewDetailDrawer')
    expect(source).not.toContain('<el-drawer')
    expect(source).toContain('recordsPageSize: 10')
    expect(source).toContain('const recordsPage = ref(initialScreeningState.recordsPage)')
    expect(source).toContain('const recordsPageSize = ref(initialScreeningState.recordsPageSize)')
    expect(source).toContain('await Promise.all([loadCandidates(), loadRecords()])')
    expect(source).toContain('changeRecordsPageSize')
    expect(drawerSource).toContain('title="精筛详情"')
    expect(drawerSource).toContain('正在读取精筛详情…')
    expect(drawerSource).not.toContain('本次精筛采用的冻结资料')
    expect(drawerSource).toContain('detail.input_summary.job.jd_text')
    expect(drawerSource).toContain('title="岗位正文"')
    expect(drawerSource).not.toContain('岗位正文（冻结快照）')
    expect(drawerSource).not.toContain('冻结时间')
    expect(drawerSource).toContain('精筛时间：')
    expect(drawerSource).toContain('jdCollapse')
    expect(drawerSource).toContain('detail-hero')
    expect(drawerSource).toContain('score-banner')
    expect(drawerSource).toContain('dim-grid')
    expect(drawerSource).toContain('reason-card')
    expect(drawerSource).toContain('checks-card')
    expect(drawerSource).not.toContain('detail.input_summary.candidate_facts')
    expect(drawerSource).not.toContain('本次采用的事实资料')
    expect(drawerSource).not.toContain('employmentLabel')
    expect(drawerSource).not.toContain('用工：')
    expect(drawerSource).not.toContain('本次采用的偏好')
    expect(drawerSource).not.toContain('完成时配置')
    expect(drawerSource).not.toContain('single_day_off_adjustment')
    expect(drawerSource).toContain('detail.review.primary_reason')
    expect(drawerSource).toContain('detail.completion_policy.threshold')
    expect(drawerSource).toContain('bonus_checks')
    expect(drawerSource).toContain('formatDateTime(detail.finished_at || detail.created_at)')
    expect(drawerSource).toContain('scoreMax(')
    expect(drawerSource).toContain('/ 100')
    expect(drawerSource).not.toContain('JSON.stringify')
    expect(drawerSource).not.toContain('detail.frozen_input')
    expect(drawerSource).not.toContain('completion_policy.id')
  })
})
