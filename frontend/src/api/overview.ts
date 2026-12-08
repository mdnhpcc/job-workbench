import { api } from './client'
import type { BoardStatus } from './reviews'
import type { BossDailyActivity, SendWindow } from './settings'

export interface OverviewReadiness {
  facts_saved: boolean
  preferences_saved: boolean
  profile_ready: boolean
  api_key_configured: boolean
  chrome_cdp_url: string
  adapter_mode: string
}

export interface OverviewFunnel {
  active_jobs: number
  screened_jobs: number
  passed_jobs: number
  early_exit_jobs: number
  contacted_jobs: number
  replied_jobs: number
  pass_rate: number
  reply_rate: number
  threshold: number
  status_counts: Record<BoardStatus, number>
}

export interface OverviewSendingWindow {
  window_enabled: boolean
  allowed: boolean
  message: string
  next_window_text: string
  send_windows: SendWindow[]
}

export interface OverviewHrReplyItem {
  job_id: number
  company: string
  title: string
  hr_name: string
  latest_message: string
  unread_count: number
  time_text: string
  detected_at: string
  chat_url: string
  board_status: BoardStatus
}

export interface OverviewMonitorSummary {
  auto_enabled: boolean
  interval_minutes: number
  scans_today: number
  daily_scan_limit: number
  last_scan_at: string | null
  safety_alert: string
}

export interface OverviewSummary {
  readiness: OverviewReadiness
  funnel: OverviewFunnel
  boss_activity: BossDailyActivity
  sending_window: OverviewSendingWindow
  recent_hr_replies: OverviewHrReplyItem[]
  monitor_summary: OverviewMonitorSummary
}

export const getOverviewSummary = () => api<OverviewSummary>('/api/overview/summary')
