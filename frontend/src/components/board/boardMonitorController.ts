import { computed, ref } from 'vue'
import { getChatReplies, scanChatReplies, type ChatRepliesState } from '../../api/monitoring'
import { getSendingPolicy, type SendingPolicyResponse } from '../../api/settings'
import { useVisibilityPoll } from '../../utils/visibilityPoll'
import {
  evaluateAutoMonitorUpdate,
  formatMonitorStatus,
  formatScanNotice,
  formatSendWindowStatus,
} from './boardHelpers'

export function createBoardMonitorController(hooks: {
  getSendMode: () => 'disabled' | 'fixture' | 'production'
  getConnectorEnabled?: () => boolean
  clearError: () => void
  onRefreshBoard: () => Promise<void> | void
  onRefreshCounts: () => Promise<void> | void
}) {
  const isConnectorEnabled = () => (hooks.getConnectorEnabled ? hooks.getConnectorEnabled() : true)
  const sendingPolicy = ref<SendingPolicyResponse | null>(null)
  const monitorState = ref<ChatRepliesState | null>(null)
  const scanningReplies = ref(false)
  const scanNotice = ref<{ type: 'success' | 'warning' | 'error'; title: string } | null>(null)
  let lastObservedScanAt: string | null | undefined = undefined
  let disposed = false

  const sendWindowStatusText = computed(() => formatSendWindowStatus(sendingPolicy.value))
  const chatReplies = computed(() => monitorState.value?.replies_by_job ?? {})
  const monitorStatusText = computed(() => formatMonitorStatus(monitorState.value))

  async function init() {
    if (!isConnectorEnabled()) return
    sendingPolicy.value = await getSendingPolicy().catch(() => null)
    const initialReplies = await getChatReplies().catch(() => null)
    if (!disposed && initialReplies) {
      monitorState.value = initialReplies
      lastObservedScanAt = initialReplies.last_scan_at ?? null
    }
  }

  async function pollBackgroundState() {
    if (!isConnectorEnabled()) return
    const [policyResp, repliesResp] = await Promise.all([
      getSendingPolicy().catch(() => null),
      getChatReplies().catch(() => null),
    ])
    if (disposed) return
    if (policyResp) sendingPolicy.value = policyResp
    if (repliesResp) {
      monitorState.value = repliesResp
      const outcome = evaluateAutoMonitorUpdate(lastObservedScanAt, repliesResp)
      lastObservedScanAt = outcome.nextObservedScanAt
      if (outcome.notice !== undefined) scanNotice.value = outcome.notice
      if (outcome.shouldRefreshBoard) {
        void hooks.onRefreshCounts()
        void hooks.onRefreshBoard()
      }
    }
  }

  async function refreshReplies() {
    if (!isConnectorEnabled() || hooks.getSendMode() === 'disabled' || scanningReplies.value) return
    scanningReplies.value = true
    hooks.clearError()
    scanNotice.value = null
    try {
      const result = await scanChatReplies()
      monitorState.value = result
      if (result.last_scan_at) lastObservedScanAt = result.last_scan_at
      if (result.scan_result) scanNotice.value = formatScanNotice(result.scan_result)
      void hooks.onRefreshCounts()
      await hooks.onRefreshBoard()
      const refreshed = await getChatReplies().catch(() => monitorState.value)
      monitorState.value = refreshed
      if (refreshed?.last_scan_at) lastObservedScanAt = refreshed.last_scan_at
    } catch (value) {
      scanNotice.value = { type: 'error', title: value instanceof Error ? value.message : '刷新 HR 回复失败' }
      const refreshed = await getChatReplies().catch(() => monitorState.value)
      monitorState.value = refreshed
      if (refreshed?.last_scan_at) lastObservedScanAt = refreshed.last_scan_at
    } finally {
      scanningReplies.value = false
    }
  }

  function reset() {
    sendingPolicy.value = null
    monitorState.value = null
    scanNotice.value = null
    lastObservedScanAt = undefined
  }

  function dispose() {
    disposed = true
  }

  useVisibilityPoll(pollBackgroundState, 30_000)

  return {
    sendingPolicy,
    monitorState,
    scanningReplies,
    scanNotice,
    sendWindowStatusText,
    chatReplies,
    monitorStatusText,
    init,
    pollBackgroundState,
    refreshReplies,
    reset,
    dispose,
  }
}
