import { ref } from 'vue'
import type { BoardStatus, FollowupBoard } from '../../api/reviews'
import type { BoardItem } from '../../types/reviews'
import type { ApprovalItem, Followup, SendTask } from '../../types/sending'
import { readSessionState, writeSessionState } from '../../utils/viewState'
import { buildBatchGreetingApproval, resolveJobCapabilities } from './boardHelpers'

export type BoardJobItem = BoardItem & { followup: Followup }
export type TopNActionKind = 'greeting' | 'send'

export const BOARD_TOP_N_KEY = 'jw:board:top-n'
export const DEFAULT_TOP_N = 10
export const MIN_TOP_N = 1
export const MAX_TOP_N = 50
export const TOP_N_FETCH_PAGE_SIZE = 50
const MAX_SCAN_PAGES = 200

export const ACTIVE_SEND_TASK_STATUSES = new Set<SendTask['status']>([
  'pending',
  'running',
  'paused',
  'needs_review',
  'interrupted',
])

export function clampTopN(raw: unknown, fallback = DEFAULT_TOP_N): number {
  if (raw === null || raw === undefined) return fallback
  if (typeof raw === 'string' && !raw.trim()) return fallback
  const num = Number(raw)
  if (!Number.isFinite(num)) return fallback
  const integer = Math.round(num)
  if (integer < MIN_TOP_N) return MIN_TOP_N
  if (integer > MAX_TOP_N) return MAX_TOP_N
  return integer
}

export function loadSavedTopN(): number {
  const saved = readSessionState<unknown>(BOARD_TOP_N_KEY, null)
  if (
    typeof saved === 'number' &&
    Number.isInteger(saved) &&
    saved >= MIN_TOP_N &&
    saved <= MAX_TOP_N
  ) {
    return saved
  }
  return DEFAULT_TOP_N
}

export function saveTopN(value: unknown): number {
  const normalized = clampTopN(value)
  writeSessionState<number>(BOARD_TOP_N_KEY, normalized)
  return normalized
}

export function hasReadyGreeting(item: Pick<BoardItem, 'latest_greeting'>): boolean {
  const greeting = item.latest_greeting
  return Boolean(greeting && greeting.review_status === 'ready' && greeting.text.trim().length > 0)
}

export function collectBlockedSendJobIds(tasks: SendTask[]): Set<number> {
  const blocked = new Set<number>()
  for (const task of tasks) {
    if (ACTIVE_SEND_TASK_STATUSES.has(task.status)) {
      blocked.add(task.job_id)
    }
  }
  return blocked
}

export interface TopNGreetingPreview {
  kind: 'greeting'
  requestedCount: number
  search: string
  sort: string
  platform?: string
  boardTotal: number
  items: BoardJobItem[]
  existingReadyCount: number
}

export interface TopNSendCandidate {
  item: BoardJobItem
  approval: ApprovalItem
  greetingText: string
}

export interface TopNSendPreview {
  kind: 'send'
  requestedCount: number
  search: string
  sort: string
  platform?: string
  boardTotal: number
  scannedCount: number
  items: TopNSendCandidate[]
  skippedUnsupportedCount: number
  skippedNoGreetingCount: number
  skippedActiveTaskCount: number
}

export type TopNPreview = TopNGreetingPreview | TopNSendPreview

export type FetchBoardPageFn = (
  search: string,
  sort: string,
  page: number,
  pageSize: number,
  status?: BoardStatus,
  platform?: string,
) => Promise<FollowupBoard>

export async function collectTopNGreetingCandidates(params: {
  requestedCount: number
  search: string
  sort: string
  platform?: string
  fetchBoardPage: FetchBoardPageFn
}): Promise<TopNGreetingPreview> {
  const targetCount = clampTopN(params.requestedCount)
  const normalizedPlatform = (params.platform ?? '').trim().toLowerCase()
  const activePlatform = normalizedPlatform && normalizedPlatform !== 'all' ? normalizedPlatform : ''
  const items: BoardJobItem[] = []
  const seen = new Set<number>()
  let boardTotal = 0
  let page = 1

  while (items.length < targetCount && page <= MAX_SCAN_PAGES) {
    const resp = activePlatform
      ? await params.fetchBoardPage(
          params.search,
          params.sort,
          page,
          TOP_N_FETCH_PAGE_SIZE,
          'pending_contact',
          activePlatform,
        )
      : await params.fetchBoardPage(
          params.search,
          params.sort,
          page,
          TOP_N_FETCH_PAGE_SIZE,
          'pending_contact',
        )
    boardTotal = resp.total
    for (const item of resp.items) {
      if (seen.has(item.job_id)) continue
      seen.add(item.job_id)
      items.push(item)
      if (items.length >= targetCount) break
    }
    const effectivePageSize = resp.page_size > 0 ? resp.page_size : TOP_N_FETCH_PAGE_SIZE
    if (resp.items.length === 0 || page * effectivePageSize >= resp.total) {
      break
    }
    page += 1
  }

  const existingReadyCount = items.filter(item => hasReadyGreeting(item)).length
  return {
    kind: 'greeting',
    requestedCount: targetCount,
    search: params.search,
    sort: params.sort,
    ...(activePlatform ? { platform: activePlatform } : {}),
    boardTotal,
    items,
    existingReadyCount,
  }
}

export async function collectTopNSendCandidates(params: {
  requestedCount: number
  search: string
  sort: string
  platform?: string
  fetchBoardPage: FetchBoardPageFn
  fetchRecentSending: () => Promise<SendTask[]>
}): Promise<TopNSendPreview> {
  const targetCount = clampTopN(params.requestedCount)
  const normalizedPlatform = (params.platform ?? '').trim().toLowerCase()
  const activePlatform = normalizedPlatform && normalizedPlatform !== 'all' ? normalizedPlatform : ''
  const recentTasks = await params.fetchRecentSending()
  const blockedJobIds = collectBlockedSendJobIds(Array.isArray(recentTasks) ? recentTasks : [])

  const items: TopNSendCandidate[] = []
  const seen = new Set<number>()
  let boardTotal = 0
  let scannedCount = 0
  let skippedUnsupportedCount = 0
  let skippedNoGreetingCount = 0
  let skippedActiveTaskCount = 0
  let page = 1

  while (items.length < targetCount && page <= MAX_SCAN_PAGES) {
    const resp = activePlatform
      ? await params.fetchBoardPage(
          params.search,
          params.sort,
          page,
          TOP_N_FETCH_PAGE_SIZE,
          'pending_contact',
          activePlatform,
        )
      : await params.fetchBoardPage(
          params.search,
          params.sort,
          page,
          TOP_N_FETCH_PAGE_SIZE,
          'pending_contact',
        )
    boardTotal = resp.total
    for (const item of resp.items) {
      if (seen.has(item.job_id)) continue
      seen.add(item.job_id)
      scannedCount += 1
      if (!resolveJobCapabilities(item).can_send_via_connector) {
        skippedUnsupportedCount += 1
        continue
      }
      if (blockedJobIds.has(item.job_id)) {
        skippedActiveTaskCount += 1
        continue
      }
      const approval = buildBatchGreetingApproval(item)
      if (!approval || !item.latest_greeting) {
        skippedNoGreetingCount += 1
        continue
      }
      items.push({
        item,
        approval: { ...approval, send_images: false },
        greetingText: item.latest_greeting.text.trim(),
      })
      if (items.length >= targetCount) break
    }
    const effectivePageSize = resp.page_size > 0 ? resp.page_size : TOP_N_FETCH_PAGE_SIZE
    if (resp.items.length === 0 || page * effectivePageSize >= resp.total) {
      break
    }
    page += 1
  }

  return {
    kind: 'send',
    requestedCount: targetCount,
    search: params.search,
    sort: params.sort,
    ...(activePlatform ? { platform: activePlatform } : {}),
    boardTotal,
    scannedCount,
    items,
    skippedUnsupportedCount,
    skippedNoGreetingCount,
    skippedActiveTaskCount,
  }
}

export function formatEmptySendNotice(preview: TopNSendPreview): string {
  if (preview.boardTotal === 0 || preview.scannedCount === 0) {
    return '当前筛选条件下没有待沟通岗位，无法批量发送招呼语'
  }
  const reasons: string[] = []
  if (preview.skippedUnsupportedCount > 0) {
    reasons.push(`${preview.skippedUnsupportedCount} 岗暂不支持连接器发送`)
  }
  if (preview.skippedNoGreetingCount > 0) {
    reasons.push(`${preview.skippedNoGreetingCount} 岗未备好可用招呼语`)
  }
  if (preview.skippedActiveTaskCount > 0) {
    reasons.push(`${preview.skippedActiveTaskCount} 岗已有进行中或待处理发送任务`)
  }
  if (!reasons.length) {
    return '当前筛选条件下没有可发送的待沟通岗位'
  }
  return `当前筛选条件下没有可发送的待沟通岗位（已跳过 ${reasons.join('，')}）`
}

export interface BoardTopNControllerDeps {
  getStatus: () => BoardStatus
  getSearch: () => string
  getSort: () => string
  getPlatform?: () => string
  getMaterialMode: () => 'disabled' | 'fixture' | 'production'
  getSendMode: () => 'disabled' | 'fixture' | 'production'
  isBatchBusy: () => boolean
  fetchBoardPage: FetchBoardPageFn
  fetchRecentSending: () => Promise<SendTask[]>
  executeMaterialBatch: (jobIds: number[]) => Promise<void>
  executeSendingBatch: (items: ApprovalItem[]) => Promise<void>
  notifyInfo: (message: string) => void
  onError: (message: string) => void
  clearError: () => void
}

export function createBoardTopNController(deps: BoardTopNControllerDeps) {
  const getPlatform = () => (deps.getPlatform ? deps.getPlatform() : '')
  const topN = ref<number>(loadSavedTopN())
  const preparingKind = ref<TopNActionKind | null>(null)
  const submitting = ref(false)
  const dialogOpen = ref(false)
  const preview = ref<TopNPreview | null>(null)

  function setTopN(value: unknown) {
    topN.value = saveTopN(value)
  }

  function closeDialog() {
    if (submitting.value) return
    dialogOpen.value = false
    preview.value = null
  }

  function setDialogOpen(value: boolean) {
    if (!value) closeDialog()
  }

  async function openGreetingPreview() {
    if (
      deps.getStatus() !== 'pending_contact' ||
      deps.getMaterialMode() === 'disabled' ||
      deps.isBatchBusy() ||
      preparingKind.value !== null ||
      submitting.value
    ) {
      return
    }
    const count = saveTopN(topN.value)
    topN.value = count
    const reqSearch = deps.getSearch()
    const reqSort = deps.getSort()
    const reqPlatform = getPlatform()
    preparingKind.value = 'greeting'
    deps.clearError()
    try {
      const next = await collectTopNGreetingCandidates({
        requestedCount: count,
        search: reqSearch,
        sort: reqSort,
        platform: reqPlatform,
        fetchBoardPage: deps.fetchBoardPage,
      })
      if (
        deps.getStatus() !== 'pending_contact' ||
        deps.getSearch() !== reqSearch ||
        deps.getSort() !== reqSort ||
        getPlatform() !== reqPlatform
      ) {
        return
      }
      if (!next.items.length) {
        deps.notifyInfo('当前筛选条件下没有可定制招呼语的待沟通岗位')
        return
      }
      preview.value = next
      dialogOpen.value = true
    } catch (err) {
      if (
        deps.getStatus() !== 'pending_contact' ||
        deps.getSearch() !== reqSearch ||
        deps.getSort() !== reqSort ||
        getPlatform() !== reqPlatform
      ) {
        return
      }
      deps.onError(err instanceof Error ? err.message : '读取前 N 岗列表失败')
    } finally {
      preparingKind.value = null
    }
  }

  async function openSendPreview() {
    if (
      deps.getStatus() !== 'pending_contact' ||
      deps.getSendMode() === 'disabled' ||
      deps.isBatchBusy() ||
      preparingKind.value !== null ||
      submitting.value
    ) {
      return
    }
    const count = saveTopN(topN.value)
    topN.value = count
    const reqSearch = deps.getSearch()
    const reqSort = deps.getSort()
    const reqPlatform = getPlatform()
    preparingKind.value = 'send'
    deps.clearError()
    try {
      const next = await collectTopNSendCandidates({
        requestedCount: count,
        search: reqSearch,
        sort: reqSort,
        platform: reqPlatform,
        fetchBoardPage: deps.fetchBoardPage,
        fetchRecentSending: deps.fetchRecentSending,
      })
      if (
        deps.getStatus() !== 'pending_contact' ||
        deps.getSearch() !== reqSearch ||
        deps.getSort() !== reqSort ||
        getPlatform() !== reqPlatform
      ) {
        return
      }
      if (!next.items.length) {
        deps.notifyInfo(formatEmptySendNotice(next))
        return
      }
      preview.value = next
      dialogOpen.value = true
    } catch (err) {
      if (
        deps.getStatus() !== 'pending_contact' ||
        deps.getSearch() !== reqSearch ||
        deps.getSort() !== reqSort ||
        getPlatform() !== reqPlatform
      ) {
        return
      }
      deps.onError(err instanceof Error ? err.message : '读取前 N 岗待发送列表失败')
    } finally {
      preparingKind.value = null
    }
  }

  async function confirm() {
    const current = preview.value
    if (!current || submitting.value || deps.isBatchBusy()) return
    if (current.kind === 'greeting' && deps.getMaterialMode() === 'disabled') return
    if (current.kind === 'send' && deps.getSendMode() === 'disabled') return

    submitting.value = true
    dialogOpen.value = false
    preview.value = null
    try {
      if (current.kind === 'greeting') {
        await deps.executeMaterialBatch(current.items.map(item => item.job_id))
      } else {
        await deps.executeSendingBatch(
          current.items.map(entry => ({ ...entry.approval, send_images: false })),
        )
      }
    } finally {
      submitting.value = false
    }
  }

  return {
    topN,
    preparingKind,
    submitting,
    dialogOpen,
    preview,
    setTopN,
    setDialogOpen,
    closeDialog,
    openGreetingPreview,
    openSendPreview,
    confirm,
  }
}
