import { ref } from 'vue'
import type { BoardStatus, FollowupBoard } from '../../api/reviews'
import type { ChatRepliesState, ChatScanSummary } from '../../api/monitoring'
import type { JobNote, SendingPolicyResponse } from '../../api/settings'
import type { BoardItem, JobCapabilities, ReviewItemDetail } from '../../types/reviews'
import type { MaterialRequest } from '../../types/materials'
import type { ApprovalItem, BatchSummary, FollowupAction, FollowupStatus } from '../../types/sending'
import type { BoardBatchProgressState } from './BoardBatchProgress.vue'
import { formatDateTime } from '../../utils/labels'
import { readSessionState, writeSessionState } from '../../utils/viewState'

export const VALID_BOARD_STATUSES = new Set<BoardStatus>([
  'pending_contact',
  'awaiting_reply',
  'communicating',
  'interviewable',
  'offer',
  'rejected',
  'hidden',
  'early_exit',
])

export const BOARD_STATUS_LABELS: Record<BoardStatus, string> = {
  pending_contact: '待沟通',
  awaiting_reply: '已联系，待回复',
  communicating: '沟通中',
  interviewable: '可面试',
  offer: '已拿 Offer',
  rejected: '被拒绝',
  hidden: '已隐藏',
  early_exit: '预筛淘汰',
}

export const BOARD_SORT_LABELS: Record<string, string> = {
  score: '总分降序',
  base_score: '匹配分降序',
  recent: '最近精筛',
  status_updated: '状态更新时间',
}

export const BOARD_PLATFORM_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: '', label: '全部平台' },
  { value: 'boss', label: 'BOSS直聘' },
  { value: 'liepin', label: '猎聘' },
  { value: 'zhilian', label: '智联招聘' },
  { value: '51job', label: '前程无忧' },
  { value: 'lagou', label: '拉勾' },
  { value: 'maimai', label: '脉脉' },
  { value: 'manual', label: '手动粘贴' },
  { value: 'other', label: '其他平台' },
]

export const VALID_BOARD_PLATFORMS = new Set(BOARD_PLATFORM_OPTIONS.map(opt => opt.value))

export function normalizeBoardPlatform(raw: unknown): string {
  if (typeof raw !== 'string') return ''
  const clean = raw.trim().toLowerCase()
  if (!clean || clean === 'all') return ''
  return VALID_BOARD_PLATFORMS.has(clean) ? clean : ''
}

export function boardSortLabel(sort: string): string {
  return BOARD_SORT_LABELS[sort] ?? sort
}

export const FOLLOWUP_ACTIONS_BY_STATUS: Record<FollowupStatus, FollowupAction[]> = {
  pending_contact: ['awaiting_reply', 'hidden'],
  awaiting_reply: ['communicating', 'interviewable', 'rejected', 'restore', 'hidden'],
  communicating: ['interviewable', 'rejected', 'restore', 'hidden'],
  interviewable: ['offer', 'rejected', 'restore', 'hidden'],
  offer: ['rejected', 'restore', 'hidden'],
  rejected: ['restore', 'hidden'],
  hidden: ['restore'],
}

export const FOLLOWUP_ACTION_LABELS: Record<FollowupAction, string> = {
  awaiting_reply: '标记已联系',
  communicating: '标记已收到回复',
  interviewable: '标记可面试',
  offer: '标记已拿 Offer',
  rejected: '标记被拒绝',
  hidden: '隐藏',
  restore: '恢复',
}

export function followupActionLabel(status: FollowupStatus, action: FollowupAction): string {
  if (action === 'restore') {
    return status === 'hidden' ? '恢复' : '撤回上一步'
  }
  return FOLLOWUP_ACTION_LABELS[action]
}

export function parseStatusQuery(raw: unknown): BoardStatus | null {
  const value = typeof raw === 'string' ? raw : ''
  return VALID_BOARD_STATUSES.has(value as BoardStatus) ? (value as BoardStatus) : null
}

export function parseFocusQuery(raw: unknown): number | null {
  if (typeof raw !== 'string' || !raw.trim()) return null
  const num = Number(raw)
  return Number.isInteger(num) && num > 0 ? num : null
}

export function formatScoreBreakdown(baseScore: number | null, totalAdjustment: number): string {
  if (baseScore === null) return '—'
  const sign = totalAdjustment >= 0 ? '+' : ''
  return `${baseScore}${sign}${totalAdjustment}`
}

export function formatSendWindowStatus(policy: SendingPolicyResponse | null): string {
  if (!policy) return ''
  if (!policy.window_enabled) return '发送窗口：已关闭限制 · 当前可发送'
  const windowsText = policy.send_windows.map(win => `${win.start}–${win.end}`).join(' / ')
  return policy.window_status.allowed
    ? `发送窗口：${windowsText} · 当前可发送`
    : `发送窗口：${windowsText} · 当前不在发送窗口，下一时段：${policy.window_status.next_window_text}`
}

export function formatMonitorStatus(monitor: ChatRepliesState | null): string {
  const lastScan = monitor?.last_scan_at ? formatDateTime(monitor.last_scan_at) : '尚未扫描'
  const autoText = monitor?.auto_enabled ? `开启（每 ${monitor.interval_minutes} 分钟）` : '关闭'
  return `上次扫描：${lastScan} · 自动监测：${autoText} · 今日扫描 ${monitor?.scans_today ?? 0}/${monitor?.daily_scan_limit ?? 40}`
}

export function formatScanNotice(summary: ChatScanSummary): { type: 'success' | 'warning'; title: string } {
  const autoRejectedCount = summary.auto_rejected_count ?? 0
  const autoRejectedText = autoRejectedCount > 0
    ? `，自动标记 ${autoRejectedCount} 岗为「被拒绝」`
    : ''
  const ambiguousText = summary.ambiguous_companies.length
    ? `；以下公司存在多个跟进中岗位，已跳过自动流转：${summary.ambiguous_companies.join('、')}`
    : ''
  return {
    type: summary.ambiguous_companies.length ? 'warning' : 'success',
    title: `已扫描 ${summary.scanned_count} 条会话，识别 ${summary.matched_replies} 条 HR 回复，自动流转 ${summary.transitioned_count} 岗至「沟通中」${autoRejectedText}${ambiguousText}`,
  }
}

export function formatBoardEmptyDescription(search: string, status: BoardStatus, platform = ''): string {
  const hasSearch = Boolean(search.trim())
  const hasPlatform = Boolean(normalizeBoardPlatform(platform))
  if (hasSearch && hasPlatform) {
    return '未找到匹配当前搜索与来源平台筛选条件的岗位，可清空筛选条件或切换看板状态'
  }
  if (hasPlatform) {
    return '当前来源平台筛选下暂无岗位，可清空筛选条件或切换看板状态'
  }
  if (hasSearch) return '未找到匹配当前搜索条件的岗位，可清空搜索条件或切换看板状态'
  if (status !== 'pending_contact') return '当前状态下暂无岗位，可切换回待沟通或前往精筛更多岗位'
  return '当前暂无待沟通岗位，可先前往岗位采集或模型筛选补充候选岗位'
}

export function safeExternalJobUrl(raw?: string): string | null {
  const trimmed = raw?.trim()
  if (!trimmed) return null
  try {
    const parsed = new URL(trimmed)
    if ((parsed.protocol === 'http:' || parsed.protocol === 'https:') && Boolean(parsed.hostname)) {
      return parsed.href
    }
    return null
  } catch {
    return null
  }
}

export function resolveJobCapabilities(
  item: Pick<BoardItem, 'capabilities' | 'detail_url'>,
): JobCapabilities {
  if (item.capabilities) {
    return {
      can_open_source_url: Boolean(item.capabilities.can_open_source_url),
      can_send_via_connector: Boolean(item.capabilities.can_send_via_connector),
      can_monitor_chat: Boolean(item.capabilities.can_monitor_chat),
    }
  }
  return {
    can_open_source_url: Boolean(safeExternalJobUrl(item.detail_url)),
    can_send_via_connector: true,
    can_monitor_chat: true,
  }
}

export const BOSS_CHAT_URL = 'https://www.zhipin.com/web/geek/chat'

export function openExternalJob(url?: string): void {
  const href = safeExternalJobUrl(url)
  if (href && typeof window !== 'undefined') {
    window.open(href, '_blank', 'noopener,noreferrer')
  }
}

export function openBossChat(): void {
  openExternalJob(BOSS_CHAT_URL)
}

export function normalizedCompanyKey(value: string): string {
  return value.trim().replace(/\s+/g, ' ').toLowerCase()
}

export function cloneBoardSnapshot(board: FollowupBoard | null): FollowupBoard | null {
  if (!board) return null
  return {
    ...board,
    policy: { ...board.policy },
    items: board.items.map(item => ({
      ...item,
      capabilities: item.capabilities ? { ...item.capabilities } : undefined,
      followup: { ...item.followup },
      note: item.note ? { ...item.note } : null,
      latest_greeting: item.latest_greeting ? { ...item.latest_greeting } : null,
    })),
  }
}

export function cloneStatusCounts(
  counts: Record<BoardStatus, number> | null,
): Record<BoardStatus, number> | null {
  return counts ? { ...counts } : null
}

export function applyOptimisticStatusTransition(
  board: FollowupBoard | null,
  counts: Record<BoardStatus, number> | null,
  jobId: number,
  currentStatus: BoardStatus,
  action: FollowupAction,
): { board: FollowupBoard | null; statusCounts: Record<BoardStatus, number> | null } {
  const nextCounts = cloneStatusCounts(counts)
  if (!board) {
    return { board: null, statusCounts: nextCounts }
  }
  const existed = board.items.some(item => item.job_id === jobId)
  const nextItems = board.items.filter(item => item.job_id !== jobId)
  const nextBoard: FollowupBoard = {
    ...board,
    total: existed ? Math.max(0, board.total - 1) : board.total,
    items: nextItems,
  }
  if (nextCounts && existed) {
    nextCounts[currentStatus] = Math.max(0, (nextCounts[currentStatus] ?? 0) - 1)
    if (action !== 'restore') {
      nextCounts[action] = (nextCounts[action] ?? 0) + 1
    }
  }
  return { board: nextBoard, statusCounts: nextCounts }
}

export function applyOptimisticCompanyBlacklist(
  board: FollowupBoard | null,
  counts: Record<BoardStatus, number> | null,
  company: string,
  currentStatus: BoardStatus,
): {
  board: FollowupBoard | null
  statusCounts: Record<BoardStatus, number> | null
  removedJobIds: Set<number>
} {
  const targetNorm = normalizedCompanyKey(company)
  const removedJobIds = new Set<number>()
  const nextCounts = cloneStatusCounts(counts)
  if (!board || !targetNorm) {
    return { board: cloneBoardSnapshot(board), statusCounts: nextCounts, removedJobIds }
  }
  const nextItems = board.items.filter(item => {
    const matched = normalizedCompanyKey(item.company).includes(targetNorm)
    if (matched) removedJobIds.add(item.job_id)
    return !matched
  })
  const removedCount = removedJobIds.size
  const nextBoard: FollowupBoard = {
    ...board,
    total: Math.max(0, board.total - removedCount),
    items: nextItems,
  }
  if (nextCounts && removedCount > 0) {
    nextCounts[currentStatus] = Math.max(0, (nextCounts[currentStatus] ?? 0) - removedCount)
  }
  return { board: nextBoard, statusCounts: nextCounts, removedJobIds }
}

export function applyOptimisticNotePatch(
  board: FollowupBoard | null,
  jobId: number,
  note: JobNote | null,
): FollowupBoard | null {
  if (!board) return null
  return {
    ...board,
    items: board.items.map(item =>
      item.job_id === jobId ? { ...item, note: note ? { ...note } : null } : item,
    ),
  }
}

export interface BoardOptimisticSnapshot {
  board: FollowupBoard | null
  statusCounts: Record<BoardStatus, number> | null
  selected: number[]
  approved: Record<number, ApprovalItem>
}

export function captureBoardSnapshot(
  board: FollowupBoard | null,
  statusCounts: Record<BoardStatus, number> | null,
  selected: number[],
  approved: Record<number, ApprovalItem>,
): BoardOptimisticSnapshot {
  return {
    board: cloneBoardSnapshot(board),
    statusCounts: cloneStatusCounts(statusCounts),
    selected: [...selected],
    approved: { ...approved },
  }
}

export function createReviewDetailController(fetchDetail: (id: number) => Promise<ReviewItemDetail>) {
  const open = ref(false)
  const loading = ref(false)
  const error = ref('')
  const detail = ref<ReviewItemDetail | null>(null)
  let generation = 0

  async function openDetail(reviewItemId: number) {
    const mine = ++generation
    detail.value = null
    error.value = ''
    open.value = true
    loading.value = true
    try {
      const value = await fetchDetail(reviewItemId)
      if (mine === generation && open.value) {
        detail.value = value
        error.value = ''
      }
    } catch (err) {
      if (mine === generation && open.value) {
        error.value = err instanceof Error ? err.message : '精筛详情读取失败'
      }
    } finally {
      if (mine === generation) loading.value = false
    }
  }

  function setVisible(value: boolean) {
    open.value = value
    if (!value) {
      generation += 1
      detail.value = null
      error.value = ''
      loading.value = false
    }
  }

  function dispose() {
    generation += 1
  }

  return { open, loading, error, detail, openDetail, setVisible, dispose }
}

export interface BoardViewState {
  status: BoardStatus
  search: string
  platform?: string
  sort: string
  page: number
  pageSize: number
}

export const BOARD_STATE_KEY = 'jw:view:board'
const VALID_BOARD_SORTS = new Set(['score', 'base_score', 'recent', 'status_updated'])
const VALID_BOARD_PAGE_SIZES = new Set([10, 20])
const DEFAULT_BOARD_STATE: BoardViewState = {
  status: 'pending_contact',
  search: '',
  sort: 'score',
  page: 1,
  pageSize: 10,
}

export function loadInitialBoardState(queryStatus: unknown): BoardViewState {
  const saved = readSessionState<Partial<BoardViewState>>(BOARD_STATE_KEY, DEFAULT_BOARD_STATE)
  const savedStatus = parseStatusQuery(saved?.status) ?? DEFAULT_BOARD_STATE.status
  const explicitStatus = parseStatusQuery(queryStatus)
  const rawPage = Number(saved?.page)
  const savedPage = Number.isInteger(rawPage) && rawPage >= 1 ? rawPage : DEFAULT_BOARD_STATE.page
  const statusChangedByQuery = explicitStatus !== null && explicitStatus !== savedStatus
  const restoredPlatform = normalizeBoardPlatform(saved?.platform)
  return {
    status: explicitStatus ?? savedStatus,
    search: typeof saved?.search === 'string' ? saved.search : DEFAULT_BOARD_STATE.search,
    ...(restoredPlatform ? { platform: restoredPlatform } : {}),
    sort: typeof saved?.sort === 'string' && VALID_BOARD_SORTS.has(saved.sort) ? saved.sort : DEFAULT_BOARD_STATE.sort,
    page: statusChangedByQuery ? 1 : savedPage,
    pageSize: typeof saved?.pageSize === 'number' && VALID_BOARD_PAGE_SIZES.has(saved.pageSize) ? saved.pageSize : DEFAULT_BOARD_STATE.pageSize,
  }
}

export function buildBatchGreetingApproval(item: {
  job_id: number
  detail_url?: string
  capabilities?: JobCapabilities
  latest_greeting?: { id: string; text: string; review_status: 'ready' | 'needs_edit' } | null
  latest_resume_id?: string | null
}): ApprovalItem | null {
  if (!resolveJobCapabilities(item).can_send_via_connector) {
    return null
  }
  const greeting = item.latest_greeting
  if (!greeting || greeting.review_status !== 'ready' || !greeting.text.trim()) {
    return null
  }
  return {
    job_id: item.job_id,
    resume_version_id: item.latest_resume_id ?? null,
    greeting_version_id: greeting.id,
    send_images: false,
  }
}

export function syncApprovedWithBoard(
  current: Record<number, ApprovalItem>,
  board: FollowupBoard,
): Record<number, ApprovalItem> {
  if (!Object.keys(current).length) return current
  let changed = false
  const next: Record<number, ApprovalItem> = { ...current }
  for (const item of board.items) {
    if (!next[item.job_id]) continue
    const fresh = buildBatchGreetingApproval(item)
    if (!fresh) {
      delete next[item.job_id]
      changed = true
      continue
    }
    if (
      next[item.job_id].greeting_version_id !== fresh.greeting_version_id ||
      next[item.job_id].resume_version_id !== fresh.resume_version_id ||
      next[item.job_id].send_images !== false
    ) {
      next[item.job_id] = fresh
      changed = true
    }
  }
  return changed ? next : current
}

export function saveBoardViewState(state: BoardViewState): void {
  const normalizedPlatform = normalizeBoardPlatform(state.platform)
  const payload: BoardViewState = {
    status: state.status,
    search: state.search,
    sort: state.sort,
    page: state.page,
    pageSize: state.pageSize,
    ...(normalizedPlatform ? { platform: normalizedPlatform } : {}),
  }
  writeSessionState<BoardViewState>(BOARD_STATE_KEY, payload)
}

const TERMINAL_MATERIAL_STATUSES = new Set<MaterialRequest['status']>([
  'completed',
  'partial',
  'failed',
  'interrupted',
])

export function summarizeMaterialBatchProgress(
  title: string,
  requests: Pick<MaterialRequest, 'status'>[],
  expectedTotal = requests.length,
): { state: BoardBatchProgressState; done: boolean } {
  const total = Math.max(expectedTotal, requests.length)
  const completed = requests.filter(item => TERMINAL_MATERIAL_STATUSES.has(item.status)).length
  const success = requests.filter(item => item.status === 'completed').length
  const failed = requests.filter(
    item => item.status === 'failed' || item.status === 'partial' || item.status === 'interrupted',
  ).length
  const done = total > 0 && completed >= total
  const status: BoardBatchProgressState['status'] = !done
    ? 'running'
    : failed === 0
      ? 'completed'
      : success > 0
        ? 'partial'
        : 'failed'
  const detail = !done
    ? '后台生成中，完成后将自动刷新看板'
    : failed === 0
      ? '已自动刷新看板卡片，可直接勾选发送'
      : '已自动刷新看板；失败岗位可在对应岗位的「定制简历与招呼语」中重试'
  return {
    done,
    state: {
      kind: 'material',
      title,
      status,
      total,
      completed,
      success,
      failed,
      detail,
    },
  }
}

export function summarizeSendingBatchProgress(
  summary: BatchSummary,
  isRunning: boolean,
): BoardBatchProgressState {
  const total = summary.total
  const success = summary.sent
  const closed = Math.max(0, summary.closed ?? 0)
  const actionableFailed = Math.max(0, summary.failed - closed)
  const needsReview = summary.needs_review
  const paused = summary.paused
  const cancelled = summary.cancelled
  const completed = Math.min(total, success + summary.failed + needsReview + cancelled)
  const hasActionableIssue =
    paused > 0 || actionableFailed > 0 || needsReview > 0 || summary.interrupted > 0 || summary.pending > 0
  let status: BoardBatchProgressState['status']
  if (isRunning) {
    status = 'running'
  } else if (paused > 0) {
    status = 'paused'
  } else if (!hasActionableIssue && cancelled === 0 && completed >= total && total > 0 && (success > 0 || closed > 0)) {
    status = 'completed'
  } else if (success > 0 || closed > 0) {
    status = 'partial'
  } else {
    status = 'failed'
  }
  const detail = isRunning
    ? '按安全间隔依次发送中，完成后将自动刷新看板'
    : hasActionableIssue
      ? '存在未完成或异常任务，可在页面底部「待处理发送任务」中继续或核对'
      : closed > 0
        ? `已完成（其中 ${closed} 个岗位已关闭/停招，已自动移出待沟通）`
        : '已全部发送完成并自动刷新看板'
  return {
    kind: 'sending',
    title: '批量发送招呼语',
    status,
    total,
    completed,
    success,
    failed: actionableFailed,
    closed,
    needsReview,
    paused,
    cancelled,
    detail,
  }
}

export function evaluateAutoMonitorUpdate(
  previousScanAt: string | null | undefined,
  next: ChatRepliesState,
): {
  nextObservedScanAt: string | null
  shouldRefreshBoard: boolean
  notice: { type: 'success' | 'warning' | 'error'; title: string } | null | undefined
} {
  if (previousScanAt === undefined) {
    return {
      nextObservedScanAt: next.last_scan_at ?? null,
      shouldRefreshBoard: false,
      notice: undefined,
    }
  }
  if (!next.last_scan_at || next.last_scan_at === previousScanAt) {
    return {
      nextObservedScanAt: previousScanAt,
      shouldRefreshBoard: false,
      notice: undefined,
    }
  }
  if (next.last_scan_status === 'ok' && next.last_scan_summary) {
    const formatted = formatScanNotice(next.last_scan_summary)
    return {
      nextObservedScanAt: next.last_scan_at,
      shouldRefreshBoard: true,
      notice: {
        type: formatted.type,
        title: `自动监测：${formatted.title}`,
      },
    }
  }
  if (next.last_scan_status === 'safety_stopped') {
    return {
      nextObservedScanAt: next.last_scan_at,
      shouldRefreshBoard: false,
      notice: null,
    }
  }
  if (next.last_scan_status === 'error') {
    return {
      nextObservedScanAt: next.last_scan_at,
      shouldRefreshBoard: false,
      notice: {
        type: 'error',
        title: `自动监测异常：${next.last_error_message || '聊天回复扫描失败'}`,
      },
    }
  }
  return {
    nextObservedScanAt: next.last_scan_at,
    shouldRefreshBoard: true,
    notice: undefined,
  }
}
