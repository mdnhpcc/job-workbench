import { ref } from 'vue'
import type { BoardStatus, FollowupBoard } from '../../api/reviews'
import type { ChatRepliesState, ChatScanSummary } from '../../api/monitoring'
import type { JobNote, SendingPolicyResponse } from '../../api/settings'
import type { ReviewItemDetail } from '../../types/reviews'
import type { ApprovalItem, FollowupAction, FollowupStatus } from '../../types/sending'
import { formatDateTime } from '../../utils/labels'
import { readSessionState, writeSessionState } from '../../utils/viewState'

export const VALID_BOARD_STATUSES = new Set<BoardStatus>([
  'pending_contact',
  'awaiting_reply',
  'communicating',
  'interviewable',
  'rejected',
  'hidden',
  'early_exit',
])

export const BOARD_STATUS_LABELS: Record<BoardStatus, string> = {
  pending_contact: '待沟通',
  awaiting_reply: '已联系，待回复',
  communicating: '沟通中',
  interviewable: '可面试',
  rejected: '被拒绝',
  hidden: '已隐藏',
  early_exit: '已早退',
}

export const FOLLOWUP_ACTIONS_BY_STATUS: Record<FollowupStatus, FollowupAction[]> = {
  pending_contact: ['awaiting_reply', 'hidden'],
  awaiting_reply: ['communicating', 'interviewable', 'rejected', 'restore', 'hidden'],
  communicating: ['interviewable', 'rejected', 'restore', 'hidden'],
  interviewable: ['rejected', 'restore', 'hidden'],
  rejected: ['restore', 'hidden'],
  hidden: ['restore'],
}

export const FOLLOWUP_ACTION_LABELS: Record<FollowupAction, string> = {
  awaiting_reply: '标记已联系',
  communicating: '标记已收到回复',
  interviewable: '标记可面试',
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
  const ambiguousText = summary.ambiguous_companies.length
    ? `；以下公司存在多个跟进中岗位，已跳过自动流转：${summary.ambiguous_companies.join('、')}`
    : ''
  return {
    type: summary.ambiguous_companies.length ? 'warning' : 'success',
    title: `已扫描 ${summary.scanned_count} 条会话，识别 ${summary.matched_replies} 条 HR 回复，自动流转 ${summary.transitioned_count} 岗至「沟通中」${ambiguousText}`,
  }
}

export function formatBoardEmptyDescription(search: string, status: BoardStatus): string {
  if (search.trim()) return '未找到匹配当前搜索条件的岗位，可清空搜索条件或切换看板状态'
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
  sort: string
  pageSize: number
}

export const BOARD_STATE_KEY = 'jw:view:board'
const VALID_BOARD_SORTS = new Set(['score', 'base_score', 'recent', 'status_updated'])
const VALID_BOARD_PAGE_SIZES = new Set([10, 20])
const DEFAULT_BOARD_STATE: BoardViewState = {
  status: 'pending_contact',
  search: '',
  sort: 'score',
  pageSize: 10,
}

export function loadInitialBoardState(queryStatus: unknown): BoardViewState {
  const saved = readSessionState<Partial<BoardViewState>>(BOARD_STATE_KEY, DEFAULT_BOARD_STATE)
  const savedStatus = parseStatusQuery(saved?.status) ?? DEFAULT_BOARD_STATE.status
  const explicitStatus = parseStatusQuery(queryStatus)
  return {
    status: explicitStatus ?? savedStatus,
    search: typeof saved?.search === 'string' ? saved.search : DEFAULT_BOARD_STATE.search,
    sort: typeof saved?.sort === 'string' && VALID_BOARD_SORTS.has(saved.sort) ? saved.sort : DEFAULT_BOARD_STATE.sort,
    pageSize: typeof saved?.pageSize === 'number' && VALID_BOARD_PAGE_SIZES.has(saved.pageSize) ? saved.pageSize : DEFAULT_BOARD_STATE.pageSize,
  }
}

export function buildBatchGreetingApproval(item: {
  job_id: number
  latest_greeting?: { id: string; text: string; review_status: 'ready' | 'needs_edit' } | null
  latest_resume_id?: string | null
}): ApprovalItem | null {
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
  writeSessionState<BoardViewState>(BOARD_STATE_KEY, state)
}
