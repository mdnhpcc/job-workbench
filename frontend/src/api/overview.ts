import { api } from './client'
import type { BoardStatus } from './reviews'
import type { BossDailyActivity, SendWindow, WorkspaceModeSource } from './settings'

export interface OverviewReadiness {
  facts_saved: boolean
  preferences_saved: boolean
  selection_saved?: boolean
  profile_ready: boolean
  api_key_configured: boolean
  chrome_cdp_url: string
  adapter_mode: string
  boss_connector_enabled?: boolean
  workspace_mode_source?: WorkspaceModeSource
  sandbox_active?: boolean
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

export interface OverviewModelUsageBucket {
  call_count: number
  success_count: number
  failed_count: number
  prompt_tokens: number
  prompt_cache_hit_tokens: number
  prompt_cache_miss_tokens: number
  completion_tokens: number
  total_tokens: number
  reasoning_tokens: number
  by_stage: Record<string, Record<string, number>>
  by_model: Record<string, Record<string, number>>
  cache_hit_rate: number
  estimated_cost_cny: number
  estimated_saved_cny: number
}

export interface OverviewModelUsagePricing {
  currency: string
  input_cache_hit_per_million: number
  input_cache_miss_per_million: number
  output_per_million: number
  note: string
}

export interface OverviewModelUsage {
  all_time: OverviewModelUsageBucket
  last_7_days: OverviewModelUsageBucket
  pricing_reference: OverviewModelUsagePricing
}

export interface OverviewSummary {
  readiness: OverviewReadiness
  funnel: OverviewFunnel
  boss_activity: BossDailyActivity
  sending_window: OverviewSendingWindow
  recent_hr_replies: OverviewHrReplyItem[]
  monitor_summary: OverviewMonitorSummary
  model_usage?: OverviewModelUsage
}

export const getOverviewSummary = () => api<OverviewSummary>('/api/overview/summary')

export type DiagnosticsGapScope = 'all_screened' | 'high_score_rejected' | 'passed'

export interface DiagnosticsFunnel {
  active_jobs: number
  screened_jobs: number
  passed_jobs: number
  early_exit_jobs: number
  contacted_jobs: number
  replied_jobs: number
  interviewable_jobs: number
  offer_jobs?: number
  rejected_jobs: number
  awaiting_reply_jobs: number
  stale_awaiting_jobs: number
  threshold: number
  screened_to_passed_rate: number
  passed_to_contacted_rate: number
  contacted_to_replied_rate: number
  replied_to_interviewable_rate: number
  contacted_to_interviewable_rate: number
}

export interface DiagnosticsPlatformRow {
  platform: string
  active_jobs: number
  screened_jobs: number
  passed_jobs: number
  contacted_jobs: number
  replied_jobs: number
  interviewable_jobs: number
  offer_jobs?: number
  rejected_jobs: number
  pass_rate: number
  reply_rate: number
  interview_rate: number
}

export interface HighScoreRejectionItem {
  job_id: number
  review_item_id: number
  company: string
  title: string
  city: string
  salary: string
  platform: string
  base_score: number
  final_score: number
  total_adjustment: number
  scores: Record<string, number>
  diagnosis_kind: 'rejected' | 'stale_no_reply'
  followup_status: string
  board_status: BoardStatus
  status_updated_at: string | null
  days_waiting: number | null
  primary_reason: string
  jd_hard_gaps: string[]
  bottom_line_triggered: boolean
}

export interface HardGapMatchedJob {
  job_id: number
  company: string
  title: string
  platform: string
  base_score: number
  final_score: number
  followup_status: string
  board_status: BoardStatus
  diagnosis_kind: 'rejected' | 'stale_no_reply' | null
  matched_gap_text: string
}

export interface HardGapClusterItem {
  gap_key: string
  label: string
  aliases: string[]
  job_count: number
  share: number
  rejected_or_stale_count: number
  jobs: HardGapMatchedJob[]
}

export interface OverviewDiagnostics {
  generated_at: string
  filters: {
    min_score: number
    stale_days: number
    gap_scope: DiagnosticsGapScope
  }
  funnel: DiagnosticsFunnel
  platform_breakdown: DiagnosticsPlatformRow[]
  high_score_rejections: {
    min_score: number
    stale_days: number
    total_count: number
    rejected_count: number
    stale_no_reply_count: number
    high_score_contacted_total: number
    items: HighScoreRejectionItem[]
  }
  hard_gap_diagnostics: {
    scope: DiagnosticsGapScope
    sampled_jobs: number
    jobs_with_gaps: number
    unique_gap_count: number
    items: HardGapClusterItem[]
  }
}

export interface DiagnosticsQueryParams {
  min_score?: number
  stale_days?: number
  gap_scope?: DiagnosticsGapScope
}

export const getOverviewDiagnostics = (params: DiagnosticsQueryParams = {}) => {
  const query = new URLSearchParams()
  if (params.min_score !== undefined) {
    query.set('min_score', String(params.min_score))
  }
  if (params.stale_days !== undefined) {
    query.set('stale_days', String(params.stale_days))
  }
  if (params.gap_scope !== undefined) {
    query.set('gap_scope', params.gap_scope)
  }
  const qs = query.toString()
  return api<OverviewDiagnostics>(`/api/overview/diagnostics${qs ? `?${qs}` : ''}`)
}
