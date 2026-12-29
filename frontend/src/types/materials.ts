import type { CandidateFacts, ResumeSectionKey, ResumeSelection } from './candidate'

export type ResumeSourceOrder = {
  project_ids: string[]
  project_content_ids: Record<string, string[]>
  skill_ids: string[]
  work_content_ids: Record<string, string[]>
  section_order?: ResumeSectionKey[]
}

export type ResumeContent = Record<string, unknown> & {
  section_order?: ResumeSectionKey[]
}

export type ResumeThemeId = 'classic-blue' | 'ink-compact' | 'modern-slate' | 'executive-pine'

export type MaterialLayout = {
  font_size_px: number
  line_height: number
  page_margin_mm: number
  theme_id?: ResumeThemeId
}

export type PrunedItemInfo = {
  id: string
  short_id: string
  section: string
  parent_title: string
  text: string
  priority: 'high' | 'medium' | 'low' | 'candidate' | string
}

export type PageFitInfo = {
  status: 'ok' | 'auto_tightened' | 'over_target' | 'sparse_tail'
  target_pages: 'auto' | '1' | '2'
  actual_pages: number
  last_page_fill_ratio: number | null
  auto_tightened: boolean
  applied_layout: MaterialLayout
  trimmed_count?: number
  pruned_items?: PrunedItemInfo[]
  message: string
}

export type MaterialConfig = {
  mode: 'disabled' | 'fixture' | 'production'
  real_model_authorized: boolean
  message: string
  batch_limit: number
}

export type MaterialArtifact = {
  html: { bytes: number; sha256: string }
  pdf: {
    bytes: number
    sha256: string
    page_count: number
    a4_points: number[]
    last_page_fill_ratio?: number
  }
  pages: Array<{ page: number; bytes: number; sha256: string }>
  page_fit?: PageFitInfo
  cleanup?: { status: 'cleaning' | 'cleanup_failed' | 'cleaned'; error: string }
}

export type ResumeVersion = {
  id: string
  request_id: string
  parent_version_id: string | null
  content: ResumeContent
  artifact: MaterialArtifact
  created_at: string
}

export type GreetingVersion = {
  id: string
  request_id: string
  resume_version_id: string | null
  parent_version_id: string | null
  source: 'fake' | 'model' | 'manual'
  text: string
  evidence_ids: string[]
  review_status: 'ready' | 'needs_edit'
  created_at: string
}

export type MaterialRequestKind = 'both' | 'resume' | 'greeting'

export type MaterialRequest = {
  frozen_input?: {
    candidate_facts?: CandidateFacts
    resume_selection?: ResumeSelection
  }
  layout?: Partial<MaterialLayout>
  source_fixed_project_content_ids?: Record<string, string[]>
  previous_resume_order?: ResumeSourceOrder | null
  origin_resume_order?: ResumeSourceOrder | null
  id: string
  job_id: number
  job_ref: string
  title: string
  company: string
  mode: 'fake' | 'production' | 'local_reflow'
  request_kind?: MaterialRequestKind
  status: 'pending' | 'running' | 'interrupted' | 'completed' | 'partial' | 'failed'
  resume_status: 'pending' | 'success' | 'failed' | 'skipped'
  greeting_status: 'pending' | 'success' | 'failed' | 'skipped'
  error_code: string
  correction_count: number
  resume_versions: ResumeVersion[]
  greeting_versions: GreetingVersion[]
  artifact_cleanup: Array<{ resume_version_id: string; status: 'cleaning' | 'cleanup_failed' | 'cleaned'; error: string }>
  version_changes: string[]
  material_update_available: boolean
  created_at: string
  finished_at: string | null
}

export type InterviewRound = 'round1' | 'round2' | 'hr'
export type InterviewMode = 'simulation' | 'training'
export type InterviewFollowup = 'intensive' | 'standard'
export type InterviewDuration = 15 | 30 | 45
export type InterviewResumeOption = {
  resume_version_id: string
  created_at: string
  has_image_send_record: boolean
  has_manual_apply_record?: boolean
  is_submitted?: boolean
  send_note: string
}
export type InterviewOptions = {
  job_id: number
  resumes: InterviewResumeOption[]
  preferred_resume_version_id: string | null
  facts_fallback_available?: boolean
  facts_fallback_id?: string
  job_availability?: 'active' | 'paused' | 'closed' | string
  has_job_note?: boolean
  job_note_preview?: string
  jd_hard_gaps?: string[]
  has_jd_hard_gaps?: boolean
  past_exposed_gaps?: string[]
  has_past_exposed_gaps?: boolean
  interview_record_count?: number
}

export type InterviewRecord = {
  id: number
  job_id: number
  round_name: string
  interview_at: string | null
  resume_version_id: string | null
  notes_text: string
  external_debrief_text: string
  exposed_gaps: string[]
  created_at: string
  updated_at: string
}

export type InterviewRecordListResponse = {
  job_id: number
  items: InterviewRecord[]
  aggregated_exposed_gaps: string[]
}

export type InterviewRecordPayload = {
  round_name: string
  interview_at?: string | null
  resume_version_id?: string | null
  notes_text?: string
  external_debrief_text?: string
  exposed_gaps?: string[]
}

export type ExtractExposedGapsResponse = {
  exposed_gaps: string[]
}
export type InterviewResult = {
  job_id: number
  fact_version_id: string
  resume_version_id: string
  shared_jd_preparation_id: number
  has_image_send_record: boolean
  has_manual_apply_record?: boolean
  is_submitted?: boolean
  send_note: string
  interview_round?: InterviewRound
  resume_source?: 'tailored_resume' | 'facts_master'
  job_availability?: string
  interview_char_count?: number
  debrief_char_count?: number
  interview_text: string
  debrief_text: string
}
