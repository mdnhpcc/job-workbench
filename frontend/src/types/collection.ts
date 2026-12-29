export type CollectionPlatform = 'boss' | 'liepin' | '51job' | 'zhilian'

export interface LiepinFilters {
  salaryCode: string | null
  workYearCode: string | null
  eduLevel: string | null
  sortType: string | null
}

export interface Job51Filters {
  salary: string[]
  workYear: string[]
  degree: string[]
  jobType: string[]
  companyType: string[]
  companySize: string[]
}

export interface ZhilianFilters {
  sl: string | null
  el: string[]
  we: string[]
  ct: string[]
  fs: string[]
  cs: string[]
  et: string[]
}

export interface SearchSnapshot {
  filter_version: 2
  keywords: string[]
  cities: string[]
  salary_band: string | null
  accepted_types: string[]
  experience: string[]
  education: string[]
  company_size: string[]
  liepin_filters?: LiepinFilters | null
  job51_filters?: Job51Filters | null
  zhilian_filters?: ZhilianFilters | null
  connector_mode?: 'fixture' | 'chrome'
  cdp_url?: string | null
}

export type SearchOptions = Record<'accepted_types'|'salary_band'|'experience'|'education'|'company_size', {value:string;label:string}[]>

export interface PlatformFilterOption {
  value: string
  label: string
}

export interface PlatformFilterDefinition {
  key: string
  label: string
  multi: boolean
  options: PlatformFilterOption[]
}

export interface PlatformSettingsBound {
  min: number
  max: number
}

export interface PlatformSettingsLimits {
  max_batches_per_combo?: PlatformSettingsBound
  delay_multiplier?: PlatformSettingsBound
  daily_list_limit?: PlatformSettingsBound
  daily_detail_limit?: PlatformSettingsBound
  refresh_encounter_interval?: PlatformSettingsBound
}

export interface PlatformCollectionConfig {
  platform: string
  display_name: string
  pagination_mode: 'scroll_load' | 'direct_page'
  capabilities: {
    can_open_source_url: boolean
    can_send_via_connector: boolean
    can_monitor_chat: boolean
  }
  cities: Record<string, string>
  filters: PlatformFilterDefinition[]
  defaults: CollectionSettings
  limits: PlatformSettingsLimits
  delay_profile: {
    list_seconds: number[]
    detail_seconds: number[]
  }
}

export interface CollectionConfigResponse {
  mode: string
  real_boss_authorized: boolean
  cities: Record<string, string>
  options: SearchOptions
  limits?: PlatformSettingsLimits
  defaults: CollectionSettings
  local_salary_filter: LocalSalaryFilter
  platforms?: Record<string, PlatformCollectionConfig>
}

export interface CollectionSettings {
  max_batches_per_combo: number
  delay_multiplier: number
  daily_list_limit: number
  daily_detail_limit: number
  refresh_existing_jobs: boolean
  refresh_encounter_interval: number
  skip_headhunter: boolean
  skip_daily_or_hourly: boolean
  skip_inactive_hr: boolean
  filter_irrelevant_titles?: boolean
}

type OptionalSetting =
  | 'refresh_existing_jobs'
  | 'refresh_encounter_interval'
  | 'skip_headhunter'
  | 'skip_daily_or_hourly'
  | 'skip_inactive_hr'
  | 'filter_irrelevant_titles'

export interface LocalSalaryFilter {
  min_k: number | null
  max_k: number | null
}

export interface CollectionTask {
  id: string
  platform: CollectionPlatform
  fixture_id: string
  status: string
  stop_reason: string
  search: SearchSnapshot
  local_salary_filter?: LocalSalaryFilter
  settings: Omit<CollectionSettings, OptionalSetting> & Partial<Pick<CollectionSettings, OptionalSetting>>
  counts: Record<string, number>
  progress: { combinations: {city:string;keyword:string;completed_batches:number;batches:{page:number;status:string;attempts:number}[]}[];completed_batches:number;total_batches:number;quota_date:string;list_used:number;detail_used:number }
  created_at: string
  updated_at: string
}

export interface CollectionResultSummary {
  id: number
  stable_job_id: string
  title: string
  company: string
  city: string
  salary: string
  availability: string
}

export interface CollectionJobDetail extends CollectionResultSummary {
  description: string
}

export interface CollectionResult {
  id: number
  stable_job_id: string
  title: string
  company: string
  availability: string
  description: string
  payload: { city: string; salary: string; duties: string[]; requirements: string[]; benefits: string[] }
}

export type ManualConflictAction = 'detect' | 'reuse' | 'update_detail' | 'force_create'

export interface ManualJobIngestPayload {
  jd_text: string
  platform?: string | null
  source_url?: string | null
  title?: string | null
  company?: string | null
  city?: string | null
  salary?: string | null
  conflict_action?: ManualConflictAction
  target_job_id?: number | null
}

export interface ManualJobSummary {
  job_id: number
  platform: string
  ingest_mode: string
  stable_job_id: string
  normalized_url: string | null
  title: string
  company: string
  city: string
  salary: string
  availability: string
  updated_at: string
  capabilities: {
    can_open_source_url: boolean
    can_send_via_connector: boolean
    can_monitor_chat: boolean
  }
}

export interface ManualJobIngestResponse {
  status: 'created' | 'duplicate' | 'reused' | 'updated'
  match_type: null | 'exact_url' | 'jd_fingerprint' | 'target_job_id'
  created: boolean
  job: ManualJobSummary
  duplicates?: ManualJobSummary[]
}
