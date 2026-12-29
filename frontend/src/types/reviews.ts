export type ReviewCandidate = { job_id:number; job_ref:string; title:string; company:string; city:string; salary:string; updated_at:string; screened:boolean }
export type ReviewItemSummary = {
  id: number
  job_id: number
  stable_job_id: string
  title: string
  company: string
  status: 'pending' | 'running' | 'success' | 'early_exit' | 'failed'
  error_code: string
  invocation_count: number
  correction_count: number
  base_score: number | null
  role_summary?: string | null
  early_exit_type?: string | null
  early_exit_reason?: string | null
  primary_reason: string | null
  finished_at: string | null
}
export type AutoGreetingSummary = {
  enabled: boolean
  status: 'running' | 'completed' | 'stopped' | 'failed' | 'disabled' | 'cancelled'
  eligible_count: number
  skipped_existing_count: number
  skipped_unavailable_count: number
  triggered_count: number
  success_count: number
  failed_count: number
  stop_reason: string
}
export type ReviewBatch = {
  id: string
  batch_seq?: number
  mode: 'fake' | 'production'
  reasoning_effort?: 'low' | 'high'
  auto_generate_greetings?: boolean
  auto_greeting_summary?: AutoGreetingSummary | null
  status: 'pending' | 'running' | 'interrupted' | 'completed' | 'failed'
  stop_reason: string
  concurrency_limit: number
  selection: Array<{ job_id: number; job_ref: string; title: string; company: string }>
  counts: Record<'pending' | 'running' | 'success' | 'early_exit' | 'failed', number>
  items: ReviewItemSummary[]
  created_at: string
  started_at: string | null
  finished_at: string | null
}
export type Policy = {
  id: string
  threshold: number
  single_day_off_adjustment: number
  double_day_off_adjustment: number
  alternate_weekends_adjustment: number
  full_insurance_housing_fund_adjustment: number
  bonus_preference_points: number
  bonus_preference_cap: number
  aggregation_version: string
  created_at: string
}
export type PolicyState = { policy: Policy; warnings: string[] }
export type BonusCheck = { id: string; rule?: string; status: 'match' | 'mismatch' | 'unknown'; basis: string }
export type ReviewOutput = {
  decision_type?: 'full' | 'early_exit'
  role_summary?: string
  early_exit_type?: string
  early_exit_reason?: string
  scores?: Record<string, number>
  base_score: number | null
  primary_reason?: string
  bottom_line_checks?: Array<{ id: string; rule?: string; status: 'hit' | 'clear' | 'unknown'; basis: string }>
  bonus_checks?: BonusCheck[]
  jd_hard_gaps?: string[]
  benefits?: { work_schedule: { category: string; basis: string }; social_insurance_housing_fund: { category: string; basis: string } }
}
export type ReviewProjection = {
  decision_type?: 'full' | 'early_exit'
  base_score: number | null
  benefit_adjustment: number
  bonus_adjustment: number
  bonus_matched_count?: number
  total_adjustment: number
  final_score: number | null
  excluded_by_bottom_line: boolean
  eligible: boolean
  threshold: number
}
export type JobCapabilities = {
  can_open_source_url: boolean
  can_send_via_connector: boolean
  can_monitor_chat: boolean
}
export type BoardItem = {
  review_item_id: number
  job_id: number
  job_ref: string
  platform?: string
  ingest_mode?: 'connector' | 'manual'
  capabilities?: JobCapabilities
  title: string
  company: string
  city?: string
  salary?: string
  availability: string
  detail_url?: string
  reviewed_at: string
  review: ReviewOutput
  projection: ReviewProjection
  latest_failure: string | null
  has_updates: boolean
  send_type: 'text_only' | 'image_text' | null
  note?: { job_id: number; content: string; updated_at: string } | null
  latest_greeting?: { id: string; text: string; review_status: 'ready' | 'needs_edit' } | null
  latest_resume_id?: string | null
  interview_record_count?: number
}
export type BoardPage = { items: BoardItem[]; page: number; page_size: number; total: number; policy: Policy }
export type ReviewRecordPage = {
  items: Array<{
    id: number
    batch_id: string
    batch_seq?: number | null
    job_id?: number
    status: string
    error_code: string
    base_score: number | null
    role_summary?: string | null
    early_exit_type?: string | null
    early_exit_reason?: string | null
    primary_reason: string | null
    finished_at: string | null
    stable_job_id: string
    title: string
    company: string
  }>
  page: number
  page_size: number
  total: number
}
export type ReviewItemDetail = {
  id: number
  status: string
  created_at: string
  finished_at: string | null
  input_summary: {
    job: { title: string; company: string; city: string; salary: string; employment_type: string; jd_text: string }
    candidate_facts: Array<{ section: string; text: string }>
    preferences: {
      target_directions?: string[]
      target_core_work?: string
      excluded_work?: string
      priorities: string[]
      bottom_lines: string[]
    }
    switches: { consider_ai_assistance?: boolean }
  }
  review?: {
    decision_type?: 'full' | 'early_exit'
    role_summary?: string
    early_exit_type?: string
    early_exit_reason?: string
    scores?: Record<string, number>
    base_score: number | null
    primary_reason?: string
    bottom_line_checks?: Array<{ rule: string; status: string; basis: string }>
    bonus_checks?: Array<{ rule: string; status: string; basis: string }>
    jd_hard_gaps?: string[]
    benefits?: { work_schedule: { category: string; basis: string }; social_insurance_housing_fund: { category: string; basis: string } }
  }
  historical_projection?: ReviewProjection
  completion_policy?: Pick<
    Policy,
    | 'threshold'
    | 'single_day_off_adjustment'
    | 'double_day_off_adjustment'
    | 'alternate_weekends_adjustment'
    | 'full_insurance_housing_fund_adjustment'
    | 'bonus_preference_points'
    | 'bonus_preference_cap'
  >
}