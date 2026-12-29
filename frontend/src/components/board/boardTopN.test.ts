import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardStatus, FollowupBoard } from '../../api/reviews'
import type { BoardItem } from '../../types/reviews'
import type { Followup, SendTask } from '../../types/sending'
import {
  BOARD_TOP_N_KEY,
  clampTopN,
  collectBlockedSendJobIds,
  collectTopNGreetingCandidates,
  collectTopNSendCandidates,
  createBoardTopNController,
  DEFAULT_TOP_N,
  formatEmptySendNotice,
  hasReadyGreeting,
  loadSavedTopN,
  saveTopN,
  TOP_N_FETCH_PAGE_SIZE,
} from './boardTopN'

function makeJob(
  jobId: number,
  overrides: Partial<BoardItem & { followup: Followup }> = {},
): BoardItem & { followup: Followup } {
  return {
    review_item_id: 1000 + jobId,
    job_id: jobId,
    job_ref: `job-${jobId}`,
    title: `AI 工程师 #${jobId}`,
    company: `测试科技 ${jobId}`,
    city: '深圳',
    salary: '15-25K',
    availability: 'active',
    detail_url: `https://www.zhipin.com/job_detail/${jobId}.html`,
    reviewed_at: '2026-12-20T10:00:00+08:00',
    review: {
      decision_type: 'full',
      base_score: 82,
      role_summary: '负责核心业务研发',
      primary_reason: '匹配度高',
    },
    projection: {
      decision_type: 'full',
      base_score: 82,
      benefit_adjustment: 3,
      bonus_adjustment: 0,
      total_adjustment: 3,
      final_score: 85,
      excluded_by_bottom_line: false,
      eligible: true,
      threshold: 75,
    },
    latest_failure: null,
    has_updates: false,
    send_type: null,
    note: null,
    latest_greeting: null,
    latest_resume_id: `res_${jobId}`,
    followup: {
      status: 'pending_contact',
      version_seq: 1,
      status_updated_at: '2026-12-20T10:00:00+08:00',
    },
    ...overrides,
  }
}

function makeBoardResponse(
  items: Array<BoardItem & { followup: Followup }>,
  page: number,
  pageSize: number,
  total: number,
): FollowupBoard {
  return {
    items,
    page,
    page_size: pageSize,
    total,
    policy: {
      id: 'pol-1',
      threshold: 75,
      single_day_off_adjustment: -10,
      double_day_off_adjustment: 5,
      alternate_weekends_adjustment: -5,
      full_insurance_housing_fund_adjustment: 5,
      bonus_preference_points: 5,
      bonus_preference_cap: 15,
      aggregation_version: 'v1',
      created_at: '2026-12-20T00:00:00+08:00',
    },
  }
}

function makeSendTask(jobId: number, status: SendTask['status']): SendTask {
  return {
    id: `task-${jobId}-${status}`,
    batch_id: 'batch-existing',
    job_id: jobId,
    stable_job_id: `job-${jobId}`,
    title: `AI 工程师 #${jobId}`,
    company: `测试科技 ${jobId}`,
    status,
    error_code: '',
    approved_at: '2026-12-20T09:00:00+08:00',
    updated_at: '2026-12-20T09:05:00+08:00',
    finished_at: status === 'sent' || status === 'failed' || status === 'cancelled' ? '2026-12-20T09:06:00+08:00' : null,
    snapshot: {
      resume_version_id: `res_${jobId}`,
      greeting_version_id: `gr_${jobId}`,
      greeting_text: '您好，期待沟通',
      send_images: false,
      pages: [],
    },
    steps: [],
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('boardTopN helpers, cross-page collection, and controller', () => {
  it('validates, clamps, persists, and restores Top-N values in sessionStorage', () => {
    expect(clampTopN(undefined)).toBe(DEFAULT_TOP_N)
    expect(clampTopN('')).toBe(DEFAULT_TOP_N)
    expect(clampTopN('abc')).toBe(DEFAULT_TOP_N)
    expect(clampTopN(0)).toBe(1)
    expect(clampTopN(-8)).toBe(1)
    expect(clampTopN(51)).toBe(50)
    expect(clampTopN('25')).toBe(25)
    expect(clampTopN(12.4)).toBe(12)

    const store = new Map<string, string>()
    vi.stubGlobal('window', {
      sessionStorage: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => {
          store.set(key, value)
        },
      },
    })

    expect(loadSavedTopN()).toBe(10)
    expect(saveTopN(18)).toBe(18)
    expect(loadSavedTopN()).toBe(18)
    expect(saveTopN(99)).toBe(50)
    expect(loadSavedTopN()).toBe(50)

    store.set(BOARD_TOP_N_KEY, JSON.stringify(0))
    expect(loadSavedTopN()).toBe(10)
    store.set(BOARD_TOP_N_KEY, JSON.stringify(3.5))
    expect(loadSavedTopN()).toBe(10)
    store.set(BOARD_TOP_N_KEY, 'not-json')
    expect(loadSavedTopN()).toBe(10)
  })

  it('collects Top-N greeting candidates across pages without skipping jobs that already have ready greetings', async () => {
    const page1 = [
      makeJob(1, { latest_greeting: { id: 'g1', text: '已有可用招呼语 1', review_status: 'ready' } }),
      makeJob(2, { latest_greeting: null }),
      makeJob(3, { latest_greeting: { id: 'g3', text: '需修改', review_status: 'needs_edit' } }),
    ]
    const page2 = [
      makeJob(3, { latest_greeting: { id: 'g3', text: '需修改', review_status: 'needs_edit' } }),
      makeJob(4, { latest_greeting: { id: 'g4', text: '已有可用招呼语 4', review_status: 'ready' } }),
      makeJob(5, { latest_greeting: null }),
    ]

    const fetchBoardPage = vi.fn(
      async (
        _search: string,
        _sort: string,
        page: number,
        _pageSize: number,
        _status?: BoardStatus,
      ) => {
        if (page === 1) return makeBoardResponse(page1, 1, 3, 6)
        return makeBoardResponse(page2, 2, 3, 6)
      },
    )

    const preview = await collectTopNGreetingCandidates({
      requestedCount: 4,
      search: 'Python',
      sort: 'base_score',
      fetchBoardPage,
    })

    expect(fetchBoardPage).toHaveBeenCalledTimes(2)
    expect(fetchBoardPage).toHaveBeenNthCalledWith(1, 'Python', 'base_score', 1, TOP_N_FETCH_PAGE_SIZE, 'pending_contact')
    expect(fetchBoardPage).toHaveBeenNthCalledWith(2, 'Python', 'base_score', 2, TOP_N_FETCH_PAGE_SIZE, 'pending_contact')
    expect(preview.items.map(i => i.job_id)).toEqual([1, 2, 3, 4])
    expect(preview.existingReadyCount).toBe(2)
    expect(hasReadyGreeting(page1[0])).toBe(true)
    expect(hasReadyGreeting(page1[2])).toBe(false)
  })

  it('collects Top-N send candidates across pages, excludes active send tasks and unready greetings, and enforces send_images=false', async () => {
    const page1 = [
      makeJob(101, { latest_greeting: { id: 'g101', text: '已挂起任务', review_status: 'ready' } }),
      makeJob(102, { latest_greeting: { id: 'g102', text: '   ', review_status: 'ready' } }),
      makeJob(103, { latest_greeting: { id: 'g103', text: '待修改文案', review_status: 'needs_edit' } }),
      makeJob(104, { latest_greeting: { id: 'g104', text: '您好，匹配 104', review_status: 'ready' } }),
    ]
    const page2 = [
      makeJob(105, { latest_greeting: { id: 'g105', text: '待核对任务', review_status: 'ready' } }),
      makeJob(106, { latest_greeting: { id: 'g106', text: '上次失败可重试', review_status: 'ready' } }),
      makeJob(107, { latest_greeting: { id: 'g107', text: '上次取消可重发', review_status: 'ready' } }),
      makeJob(108, { latest_greeting: { id: 'g108', text: '多出的岗位', review_status: 'ready' } }),
    ]

    const tasks: SendTask[] = [
      makeSendTask(101, 'pending'),
      makeSendTask(105, 'needs_review'),
      makeSendTask(201, 'running'),
      makeSendTask(202, 'paused'),
      makeSendTask(203, 'interrupted'),
      makeSendTask(106, 'failed'),
      makeSendTask(107, 'cancelled'),
      makeSendTask(204, 'sent'),
    ]

    expect([...collectBlockedSendJobIds(tasks)].sort((a, b) => a - b)).toEqual([101, 105, 201, 202, 203])

    const fetchBoardPage = vi.fn(async (_search: string, _sort: string, page: number) =>
      page === 1 ? makeBoardResponse(page1, 1, 4, 8) : makeBoardResponse(page2, 2, 4, 8),
    )
    const fetchRecentSending = vi.fn(async () => tasks)

    const preview = await collectTopNSendCandidates({
      requestedCount: 3,
      search: 'AI',
      sort: 'score',
      fetchBoardPage,
      fetchRecentSending,
    })

    expect(fetchRecentSending).toHaveBeenCalledTimes(1)
    expect(fetchBoardPage).toHaveBeenCalledTimes(2)
    expect(preview.items.map(entry => entry.item.job_id)).toEqual([104, 106, 107])
    expect(preview.items.every(entry => entry.approval.send_images === false)).toBe(true)
    expect(preview.items[0].approval).toEqual({
      job_id: 104,
      resume_version_id: 'res_104',
      greeting_version_id: 'g104',
      send_images: false,
    })
    expect(preview.skippedActiveTaskCount).toBe(2)
    expect(preview.skippedNoGreetingCount).toBe(2)
  })

  it('notifies directly without opening dialog when 0 jobs qualify and keeps greeting/send executions strictly separate', async () => {
    const executeMaterialBatch = vi.fn(async () => {})
    const executeSendingBatch = vi.fn(async () => {})
    const notifyInfo = vi.fn()
    const onError = vi.fn()
    const fetchBoardPage = vi.fn(async () => makeBoardResponse([], 1, 50, 0))
    const fetchRecentSending = vi.fn(async () => [])

    const ctrl = createBoardTopNController({
      getStatus: () => 'pending_contact',
      getSearch: () => '',
      getSort: () => 'score',
      getMaterialMode: () => 'fixture',
      getSendMode: () => 'fixture',
      isBatchBusy: () => false,
      fetchBoardPage,
      fetchRecentSending,
      executeMaterialBatch,
      executeSendingBatch,
      notifyInfo,
      onError,
      clearError: vi.fn(),
    })

    await ctrl.openGreetingPreview()
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(notifyInfo).toHaveBeenCalledWith('当前筛选条件下没有可定制招呼语的待沟通岗位')

    fetchBoardPage.mockResolvedValueOnce(
      makeBoardResponse([makeJob(11, { latest_greeting: null })], 1, 50, 1),
    )
    await ctrl.openSendPreview()
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(notifyInfo).toHaveBeenLastCalledWith(
      formatEmptySendNotice({
        kind: 'send',
        requestedCount: 10,
        search: '',
        sort: 'score',
        boardTotal: 1,
        scannedCount: 1,
        items: [],
        skippedUnsupportedCount: 0,
        skippedNoGreetingCount: 1,
        skippedActiveTaskCount: 0,
      }),
    )

    fetchBoardPage.mockResolvedValueOnce(
      makeBoardResponse(
        [makeJob(21, { latest_greeting: { id: 'g21', text: '您好 21', review_status: 'ready' } })],
        1,
        50,
        1,
      ),
    )
    await ctrl.openGreetingPreview()
    expect(ctrl.dialogOpen.value).toBe(true)
    await ctrl.confirm()
    expect(executeMaterialBatch).toHaveBeenCalledWith([21])
    expect(executeSendingBatch).not.toHaveBeenCalled()
    expect(ctrl.dialogOpen.value).toBe(false)

    fetchBoardPage.mockResolvedValueOnce(
      makeBoardResponse(
        [makeJob(21, { latest_greeting: { id: 'g21', text: '您好 21', review_status: 'ready' } })],
        1,
        50,
        1,
      ),
    )
    await ctrl.openSendPreview()
    expect(ctrl.dialogOpen.value).toBe(true)
    await ctrl.confirm()
    expect(executeSendingBatch).toHaveBeenCalledWith([
      { job_id: 21, resume_version_id: 'res_21', greeting_version_id: 'g21', send_images: false },
    ])
    expect(executeMaterialBatch).toHaveBeenCalledTimes(1)
  })

  it('cancels greeting and send previews via closeDialog and setDialogOpen(false) without executing any batch', async () => {
    const executeMaterialBatch = vi.fn(async () => {})
    const executeSendingBatch = vi.fn(async () => {})
    const readyJob = makeJob(41, {
      latest_greeting: { id: 'g41', text: '您好，期待沟通 41', review_status: 'ready' },
    })
    const fetchBoardPage = vi.fn(async () => makeBoardResponse([readyJob], 1, 50, 1))
    const fetchRecentSending = vi.fn(async () => [])

    const ctrl = createBoardTopNController({
      getStatus: () => 'pending_contact',
      getSearch: () => '',
      getSort: () => 'score',
      getMaterialMode: () => 'fixture',
      getSendMode: () => 'fixture',
      isBatchBusy: () => false,
      fetchBoardPage,
      fetchRecentSending,
      executeMaterialBatch,
      executeSendingBatch,
      notifyInfo: vi.fn(),
      onError: vi.fn(),
      clearError: vi.fn(),
    })

    // Action ① cancel via closeDialog()
    await ctrl.openGreetingPreview()
    expect(ctrl.dialogOpen.value).toBe(true)
    expect(ctrl.preview.value?.kind).toBe('greeting')
    ctrl.closeDialog()
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(ctrl.preview.value).toBeNull()
    expect(executeMaterialBatch).not.toHaveBeenCalled()
    expect(executeSendingBatch).not.toHaveBeenCalled()

    // Action ① cancel via setDialogOpen(false)
    await ctrl.openGreetingPreview()
    expect(ctrl.dialogOpen.value).toBe(true)
    expect(ctrl.preview.value?.kind).toBe('greeting')
    ctrl.setDialogOpen(false)
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(ctrl.preview.value).toBeNull()
    expect(executeMaterialBatch).not.toHaveBeenCalled()
    expect(executeSendingBatch).not.toHaveBeenCalled()

    // Action ② cancel via closeDialog()
    await ctrl.openSendPreview()
    expect(ctrl.dialogOpen.value).toBe(true)
    expect(ctrl.preview.value?.kind).toBe('send')
    ctrl.closeDialog()
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(ctrl.preview.value).toBeNull()
    expect(executeSendingBatch).not.toHaveBeenCalled()
    expect(executeMaterialBatch).not.toHaveBeenCalled()

    // Action ② cancel via setDialogOpen(false)
    await ctrl.openSendPreview()
    expect(ctrl.dialogOpen.value).toBe(true)
    expect(ctrl.preview.value?.kind).toBe('send')
    ctrl.setDialogOpen(false)
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(ctrl.preview.value).toBeNull()
    expect(executeSendingBatch).not.toHaveBeenCalled()
    expect(executeMaterialBatch).not.toHaveBeenCalled()
  })

  it('drops stale scan results when status, search, or sort changes mid-scan', async () => {
    let status: BoardStatus = 'pending_contact'
    let search = 'Python'
    const sort = 'score'
    let resolvePage!: (board: FollowupBoard) => void
    const notifyInfo = vi.fn()
    const fetchBoardPage = vi.fn(
      () => new Promise<FollowupBoard>(resolve => { resolvePage = resolve }),
    )

    const ctrl = createBoardTopNController({
      getStatus: () => status,
      getSearch: () => search,
      getSort: () => sort,
      getMaterialMode: () => 'fixture',
      getSendMode: () => 'fixture',
      isBatchBusy: () => false,
      fetchBoardPage,
      fetchRecentSending: vi.fn(async () => []),
      executeMaterialBatch: vi.fn(async () => {}),
      executeSendingBatch: vi.fn(async () => {}),
      notifyInfo,
      onError: vi.fn(),
      clearError: vi.fn(),
    })

    const greetingPromise = ctrl.openGreetingPreview()
    search = 'Go'
    resolvePage(makeBoardResponse([makeJob(31)], 1, 50, 1))
    await greetingPromise
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(ctrl.preview.value).toBeNull()
    expect(notifyInfo).not.toHaveBeenCalled()

    const sendPromise = ctrl.openSendPreview()
    await vi.waitFor(() => {
      expect(fetchBoardPage).toHaveBeenCalledTimes(2)
    })
    status = 'awaiting_reply'
    resolvePage(makeBoardResponse([], 1, 50, 0))
    await sendPromise
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(notifyInfo).not.toHaveBeenCalled()
  })

  it('skips jobs whose capabilities disallow connector sending, counts skippedUnsupportedCount, and preserves legacy fixtures without capabilities', async () => {
    const page1 = [
      makeJob(301, {
        platform: 'liepin',
        ingest_mode: 'manual',
        capabilities: {
          can_open_source_url: true,
          can_send_via_connector: false,
          can_monitor_chat: false,
        },
        latest_greeting: { id: 'g301', text: '猎聘岗位招呼语', review_status: 'ready' },
      }),
      makeJob(302, {
        platform: 'manual',
        ingest_mode: 'manual',
        detail_url: '',
        capabilities: {
          can_open_source_url: false,
          can_send_via_connector: false,
          can_monitor_chat: false,
        },
        latest_greeting: { id: 'g302', text: '手动粘贴招呼语', review_status: 'ready' },
      }),
      // Legacy fixture without capabilities field -> defaults to connector-send-capable
      makeJob(303, {
        latest_greeting: { id: 'g303', text: '旧夹具岗位招呼语', review_status: 'ready' },
      }),
    ]
    const preview = await collectTopNSendCandidates({
      requestedCount: 5,
      search: '',
      sort: 'score',
      fetchBoardPage: vi.fn(async () => makeBoardResponse(page1, 1, 50, 3)),
      fetchRecentSending: vi.fn(async () => []),
    })

    expect(preview.items.map(entry => entry.item.job_id)).toEqual([303])
    expect(preview.skippedUnsupportedCount).toBe(2)
    expect(preview.skippedNoGreetingCount).toBe(0)
    expect(preview.skippedActiveTaskCount).toBe(0)

    const emptyNotice = formatEmptySendNotice({
      kind: 'send',
      requestedCount: 5,
      search: '',
      sort: 'score',
      boardTotal: 2,
      scannedCount: 2,
      items: [],
      skippedUnsupportedCount: 2,
      skippedNoGreetingCount: 0,
      skippedActiveTaskCount: 0,
    })
    expect(emptyNotice).toContain('2 岗暂不支持连接器发送')
  })
})
