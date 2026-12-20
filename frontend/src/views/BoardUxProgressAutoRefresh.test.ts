import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it, vi } from 'vitest'
import { ID_INJECTION_KEY } from 'element-plus'

import BoardJobCard from '../components/board/BoardJobCard.vue'
import BoardBatchProgress from '../components/board/BoardBatchProgress.vue'
import {
  BOARD_STATE_KEY,
  evaluateAutoMonitorUpdate,
  formatScanNotice,
  loadInitialBoardState,
  saveBoardViewState,
  summarizeMaterialBatchProgress,
  summarizeSendingBatchProgress,
} from '../components/board/boardHelpers'
import boardViewSource from './JobBoardView.vue?raw'
import screeningViewSource from './ScreeningView.vue?raw'
import boardMonitorControllerSource from '../components/board/boardMonitorController.ts?raw'
import overviewViewSource from './OverviewView.vue?raw'
import bossActivityBarSource from '../components/BossActivityBar.vue?raw'
import sendingPolicyCardSource from '../components/settings/SendingPolicyCard.vue?raw'
import chatMonitorPolicyCardSource from '../components/settings/ChatMonitorPolicyCard.vue?raw'
import collectionViewSource from './CollectionView.vue?raw'
import type { ChatRepliesState } from '../api/monitoring'
import type { BoardItem, ReviewBatch } from '../types/reviews'
import type { Followup } from '../types/sending'
import { isReviewBatchActive, pollReviewBatchAction } from './screeningPollModel'

function sampleBoardItem(overrides: Partial<BoardItem> = {}): BoardItem & { followup: Followup } {
  return {
    review_item_id: 10,
    job_id: 289,
    job_ref: 'fixture-289',
    title: '全栈工程师',
    company: '万声通讯实业有限公司',
    city: '广州',
    salary: '12-15K',
    availability: 'active',
    detail_url: 'https://fixture.invalid/289',
    reviewed_at: '2026-12-14T08:00:00+00:00',
    review: {
      decision_type: 'full',
      role_summary: '负责全栈业务系统开发',
      base_score: 82,
      primary_reason: '技术栈匹配度高',
      bottom_line_checks: [],
      bonus_checks: [],
    },
    projection: {
      decision_type: 'full',
      base_score: 82,
      benefit_adjustment: 0,
      bonus_adjustment: 2,
      total_adjustment: 2,
      final_score: 84,
      excluded_by_bottom_line: false,
      eligible: true,
      threshold: 65,
    },
    latest_failure: null,
    has_updates: false,
    send_type: null,
    note: null,
    latest_greeting: null,
    latest_resume_id: null,
    followup: {
      status: 'pending_contact',
      version_seq: 1,
      status_updated_at: '2026-12-14T08:00:00+00:00',
    },
    ...overrides,
  }
}

describe('Board UX upgrade: city/salary card display, batch progress bar, and visibility-aware auto-refresh', () => {
  it('renders city and salary on BoardJobCard and omits empty segments cleanly', async () => {
    const appWithMeta = createSSRApp(BoardJobCard, {
      item: sampleBoardItem({ city: '广州', salary: '12-15K' }),
      status: 'pending_contact',
      threshold: 65,
      focused: false,
      selected: false,
      approved: false,
      changingFollowup: false,
      blacklisting: false,
      hrReplies: [],
    })
    appWithMeta.provide(ID_INJECTION_KEY, { prefix: 701, current: 0 })
    const htmlWithMeta = await renderToString(appWithMeta)
    expect(htmlWithMeta).toContain('万声通讯实业有限公司 · 广州 · 12-15K · 岗位 #289')

    const appWithoutMeta = createSSRApp(BoardJobCard, {
      item: sampleBoardItem({ city: '', salary: '' }),
      status: 'pending_contact',
      threshold: 65,
      focused: false,
      selected: false,
      approved: false,
      changingFollowup: false,
      blacklisting: false,
      hrReplies: [],
    })
    appWithoutMeta.provide(ID_INJECTION_KEY, { prefix: 702, current: 0 })
    const htmlWithoutMeta = await renderToString(appWithoutMeta)
    expect(htmlWithoutMeta).toContain('万声通讯实业有限公司 · 岗位 #289')
    expect(htmlWithoutMeta).not.toContain('·  ·')
  })

  it('summarizes and renders material and sending batch progress bars cleanly', async () => {
    const runningMat = summarizeMaterialBatchProgress('生成招呼语', [
      { status: 'completed' },
      { status: 'running' },
      { status: 'pending' },
    ])
    expect(runningMat.done).toBe(false)
    expect(runningMat.state.status).toBe('running')
    expect(runningMat.state.completed).toBe(1)
    expect(runningMat.state.success).toBe(1)
    expect(runningMat.state.total).toBe(3)

    const runningApp = createSSRApp(BoardBatchProgress, { progress: runningMat.state })
    runningApp.provide(ID_INJECTION_KEY, { prefix: 703, current: 0 })
    const runningHtml = await renderToString(runningApp)
    expect(runningHtml).toContain('任务进度 · 生成招呼语')
    expect(runningHtml).toContain('执行中')
    expect(runningHtml).toContain('已完成 1 / 3 岗 · 成功 1')
    expect(runningHtml).not.toContain('关闭')

    const doneMat = summarizeMaterialBatchProgress('生成招呼语', [
      { status: 'completed' },
      { status: 'failed' },
    ])
    expect(doneMat.done).toBe(true)
    expect(doneMat.state.status).toBe('partial')
    expect(doneMat.state.failed).toBe(1)

    const doneApp = createSSRApp(BoardBatchProgress, { progress: doneMat.state })
    doneApp.provide(ID_INJECTION_KEY, { prefix: 704, current: 0 })
    const doneHtml = await renderToString(doneApp)
    expect(doneHtml).toContain('部分完成')
    expect(doneHtml).toContain('已完成 2 / 2 岗 · 成功 1 · 失败 1')
    expect(doneHtml).toContain('关闭')

    const sendingPaused = summarizeSendingBatchProgress(
      {
        total: 4,
        pending: 1,
        running: 0,
        sent: 2,
        failed: 0,
        needs_review: 0,
        paused: 1,
        cancelled: 0,
        interrupted: 0,
      },
      false,
    )
    expect(sendingPaused.status).toBe('paused')
    expect(sendingPaused.completed).toBe(2)

    const sendApp = createSSRApp(BoardBatchProgress, { progress: sendingPaused })
    sendApp.provide(ID_INJECTION_KEY, { prefix: 705, current: 0 })
    const sendHtml = await renderToString(sendApp)
    expect(sendHtml).toContain('任务进度 · 批量发送招呼语')
    expect(sendHtml).toContain('已暂停')
    expect(sendHtml).toContain('已处理 2 / 4 岗 · 成功 2 · 暂停 1')

    const sendingWithClosed = summarizeSendingBatchProgress(
      {
        total: 6,
        pending: 0,
        running: 0,
        sent: 5,
        failed: 1,
        closed: 1,
        needs_review: 0,
        paused: 0,
        cancelled: 0,
        interrupted: 0,
      },
      false,
    )
    expect(sendingWithClosed.status).toBe('completed')
    const closedApp = createSSRApp(BoardBatchProgress, { progress: sendingWithClosed })
    closedApp.provide(ID_INJECTION_KEY, { prefix: 706, current: 0 })
    const closedHtml = await renderToString(closedApp)
    expect(closedHtml).toContain('已完成')
    expect(closedHtml).toContain('已处理 6 / 6 岗 · 成功 5 · 关闭/停招 1')
    expect(closedHtml).not.toContain('失败 1')
  })

  it('evaluates background auto-monitor updates accurately without spurious initial toasts', () => {
    const baseState: ChatRepliesState = {
      auto_enabled: true,
      interval_minutes: 5,
      daily_scan_limit: 40,
      only_within_send_window: true,
      scans_today: 4,
      last_scan_at: '2026-12-14T08:42:01+00:00',
      last_scan_status: 'ok',
      last_error_code: '',
      last_error_message: '',
      safety_alert: '',
      last_scan_summary: {
        scanned_count: 10,
        matched_replies: 2,
        transitioned_count: 1,
        ambiguous_companies: [],
      },
      replies_by_job: {},
    }

    // Initial capture does not fire a toast
    const initial = evaluateAutoMonitorUpdate(undefined, baseState)
    expect(initial.nextObservedScanAt).toBe('2026-12-14T08:42:01+00:00')
    expect(initial.shouldRefreshBoard).toBe(false)
    expect(initial.notice).toBeUndefined()

    // Unchanged scan_at does nothing
    const unchanged = evaluateAutoMonitorUpdate(initial.nextObservedScanAt, baseState)
    expect(unchanged.shouldRefreshBoard).toBe(false)
    expect(unchanged.notice).toBeUndefined()

    // New successful background scan surfaces notice + refreshes board
    const nextOk = evaluateAutoMonitorUpdate(initial.nextObservedScanAt, {
      ...baseState,
      scans_today: 5,
      last_scan_at: '2026-12-14T08:47:01+00:00',
    })
    expect(nextOk.shouldRefreshBoard).toBe(true)
    expect(nextOk.notice?.type).toBe('success')
    expect(nextOk.notice?.title).toContain('自动监测：已扫描 10 条会话')
    expect(nextOk.notice?.title).toContain('自动流转 1 岗至「沟通中」')

    // Error scan surfaces error notice
    const nextErr = evaluateAutoMonitorUpdate(nextOk.nextObservedScanAt, {
      ...baseState,
      last_scan_at: '2026-12-14T08:52:01+00:00',
      last_scan_status: 'error',
      last_error_message: 'BOSS 调试口连接超时',
    })
    expect(nextErr.shouldRefreshBoard).toBe(false)
    expect(nextErr.notice).toEqual({
      type: 'error',
      title: '自动监测异常：BOSS 调试口连接超时',
    })

    // Safety stop clears stale notice so safety_alert stands out
    const nextSafety = evaluateAutoMonitorUpdate(nextErr.nextObservedScanAt, {
      ...baseState,
      last_scan_at: '2026-12-14T08:57:01+00:00',
      last_scan_status: 'safety_stopped',
      safety_alert: '检测到验证码，已暂停自动监测',
    })
    expect(nextSafety.shouldRefreshBoard).toBe(false)
    expect(nextSafety.notice).toBeNull()

    // formatScanNotice keeps original copy when auto_rejected_count is 0/omitted, and appends clause when > 0
    const noticeWithoutReject = formatScanNotice({
      scanned_count: 8,
      matched_replies: 2,
      transitioned_count: 1,
      auto_rejected_count: 0,
      ambiguous_companies: [],
    })
    expect(noticeWithoutReject).toEqual({
      type: 'success',
      title: '已扫描 8 条会话，识别 2 条 HR 回复，自动流转 1 岗至「沟通中」',
    })

    const noticeWithReject = formatScanNotice({
      scanned_count: 12,
      matched_replies: 3,
      transitioned_count: 1,
      auto_rejected_count: 2,
      ambiguous_companies: ['彩讯股份'],
    })
    expect(noticeWithReject).toEqual({
      type: 'warning',
      title: '已扫描 12 条会话，识别 3 条 HR 回复，自动流转 1 岗至「沟通中」，自动标记 2 岗为「被拒绝」；以下公司存在多个跟进中岗位，已跳过自动流转：彩讯股份',
    })
  })

  it('wires visibility-aware polling across board, overview, activity bar, settings safety cards, and live collection notifications', () => {
    expect(boardViewSource).toContain('<BoardBatchProgress')
    expect(boardViewSource).toContain('createBoardMonitorController')
    expect(boardMonitorControllerSource).toContain('useVisibilityPoll(pollBackgroundState, 30_000)')
    expect(boardMonitorControllerSource).toContain('evaluateAutoMonitorUpdate')
    expect(boardViewSource).toContain('@updated="handleQueueUpdated"')

    expect(overviewViewSource).toContain('useVisibilityPoll(() => load(true), 30_000)')
    expect(bossActivityBarSource).toContain('useVisibilityPoll(() => load(true), 30_000)')

    // Settings cards only refresh read-only live status without clobbering unsaved form inputs
    expect(sendingPolicyCardSource).toContain('useVisibilityPoll(refreshSendingPolicyStatusOnly, 30_000)')
    expect(sendingPolicyCardSource).toContain('sendingPolicyState.value = await getSendingPolicy()')
    expect(chatMonitorPolicyCardSource).toContain('useVisibilityPoll(refreshMonitorPolicyStatusOnly, 30_000)')
    expect(chatMonitorPolicyCardSource).toContain('monitorPolicy.value = await getChatMonitorPolicy()')

    expect(collectionViewSource).toContain('if (activityChanged) notifyBossActivityChanged()')
    expect(collectionViewSource).toContain('if (!activeExecution && prev?.status === \'running\' && next.status !== \'running\')')
    expect(boardViewSource).toContain('void batchCtrl.restoreActive()')
    expect(boardViewSource).toContain('onSendingComplete:')
    expect(screeningViewSource).toContain('if (isReviewBatchActive(batch.value))')
  })

  it('keeps polling Stage-2 auto_greeting_summary until completion even after Stage-1 review status settled', async () => {
    const runningStage2 = {
      id: 'batch-s2',
      mode: 'production',
      status: 'completed',
      auto_greeting_summary: { status: 'running', total: 2, completed: 1, failed: 0 },
    } as unknown as ReviewBatch
    const finishedStage2 = {
      id: 'batch-s2',
      mode: 'production',
      status: 'completed',
      auto_greeting_summary: { status: 'completed', total: 2, completed: 2, failed: 0 },
    } as unknown as ReviewBatch

    expect(isReviewBatchActive(runningStage2)).toBe(true)
    expect(isReviewBatchActive(finishedStage2)).toBe(false)

    const batch = { value: runningStage2 as ReviewBatch | null }
    const recordsPage = { value: 2 }
    const stopPolling = vi.fn()
    const scheduleNext = vi.fn()
    const loadCandidates = vi.fn(async () => {})
    const loadRecords = vi.fn(async () => {})
    const notifySuccess = vi.fn()
    const notifyError = vi.fn()
    const reviewBatchMock = vi.fn()
      .mockResolvedValueOnce(runningStage2)
      .mockResolvedValueOnce(finishedStage2)

    await pollReviewBatchAction({
      batch,
      recordsPage,
      stopPolling,
      scheduleNext,
      reviewBatch: reviewBatchMock,
      loadCandidates,
      loadRecords,
      notifySuccess,
      notifyError,
    })
    expect(reviewBatchMock).toHaveBeenCalledTimes(1)
    expect(scheduleNext).toHaveBeenCalledWith(180)
    expect(stopPolling).not.toHaveBeenCalled()
    expect(loadRecords).not.toHaveBeenCalled()

    await pollReviewBatchAction({
      batch,
      recordsPage,
      stopPolling,
      scheduleNext,
      reviewBatch: reviewBatchMock,
      loadCandidates,
      loadRecords,
      notifySuccess,
      notifyError,
    })
    expect(reviewBatchMock).toHaveBeenCalledTimes(2)
    expect(loadCandidates).toHaveBeenCalledTimes(1)
    expect(loadRecords).toHaveBeenCalledWith(1)
    expect(notifySuccess).toHaveBeenCalledWith('真实模型精筛已结束')
    expect(notifyError).not.toHaveBeenCalled()
  })

  it('persists and restores board page across module switches and resets page when explicit query status changes', () => {
    const store = new Map<string, string>()
    vi.stubGlobal('window', {
      sessionStorage: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => { store.set(key, value) },
      },
    })
    try {
      saveBoardViewState({ status: 'pending_contact', search: '全栈', sort: 'score', page: 4, pageSize: 20 })
      expect(loadInitialBoardState(undefined)).toEqual({
        status: 'pending_contact',
        search: '全栈',
        sort: 'score',
        page: 4,
        pageSize: 20,
      })
      // Same explicit status preserves saved page
      expect(loadInitialBoardState('pending_contact').page).toBe(4)
      // Explicit different status resets page to 1
      expect(loadInitialBoardState('awaiting_reply')).toMatchObject({
        status: 'awaiting_reply',
        page: 1,
      })
      // Invalid page values safely fall back to 1
      store.set(BOARD_STATE_KEY, JSON.stringify({ status: 'pending_contact', page: -2, pageSize: 10 }))
      expect(loadInitialBoardState(undefined).page).toBe(1)
      store.set(BOARD_STATE_KEY, JSON.stringify({ status: 'pending_contact', page: 2.5, pageSize: 10 }))
      expect(loadInitialBoardState(undefined).page).toBe(1)

      expect(boardViewSource).toContain('const page = ref(initialBoardState.page)')
      expect(boardViewSource).toContain('watch([status, search, sort, page, pageSize]')
      expect(screeningViewSource).toContain('const recordsPage = ref(initialScreeningState.recordsPage)')
      expect(screeningViewSource).toContain('const recordsPageSize = ref(initialScreeningState.recordsPageSize)')
      expect(screeningViewSource).toContain('Math.max(1, Math.ceil(result.total / reqSize))')
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
