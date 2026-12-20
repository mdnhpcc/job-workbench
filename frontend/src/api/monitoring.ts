import { api } from './client'
import type { SendWindowStatus } from './settings'

export interface ChatMonitorPolicy {
  auto_enabled: boolean
  interval_minutes: number
  daily_scan_limit: number
  only_within_send_window: boolean
  auto_reject_enabled?: boolean
}

export interface ChatScanSummary {
  scanned_count: number
  matched_replies: number
  transitioned_count: number
  auto_rejected_count?: number
  ambiguous_companies: string[]
}

export interface ChatMonitorPolicyResponse extends ChatMonitorPolicy {
  window_status: SendWindowStatus
  scans_today: number
  last_scan_at: string | null
  last_scan_status: string
  last_scan_summary: ChatScanSummary | null
  safety_alert: string
  last_error_code: string
  last_error_message: string
}

export interface HrReplyItem {
  job_id: number
  company: string
  title: string
  hr_name: string
  latest_message: string
  time_text: string
  unread_count: number
  chat_url: string
  detected_at: string
  transitioned_to_communicating: boolean
  auto_rejected?: boolean
}

export interface ChatRepliesState {
  scans_today: number
  daily_scan_limit: number
  auto_enabled: boolean
  interval_minutes: number
  only_within_send_window: boolean
  auto_reject_enabled?: boolean
  last_scan_at: string | null
  last_scan_status: string
  last_scan_summary: ChatScanSummary | null
  last_error_code: string
  last_error_message: string
  safety_alert: string
  replies_by_job: Record<string, HrReplyItem>
  scan_result?: ChatScanSummary
}

export const getChatMonitorPolicy = () =>
  api<ChatMonitorPolicyResponse>('/api/monitoring/chat-policy')

export const saveChatMonitorPolicy = (payload: ChatMonitorPolicy) =>
  api<ChatMonitorPolicyResponse>('/api/monitoring/chat-policy', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const resetChatMonitorPolicy = () =>
  api<ChatMonitorPolicyResponse>('/api/monitoring/chat-policy/reset', {
    method: 'POST',
    body: '{}',
  })

export const getChatReplies = () =>
  api<ChatRepliesState>('/api/monitoring/chat-replies')

export const scanChatReplies = () =>
  api<ChatRepliesState>('/api/monitoring/chat-replies/scan', {
    method: 'POST',
    body: '{}',
  })
