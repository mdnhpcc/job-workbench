export interface SearchSnapshot {
  filter_version: 2
  keywords: string[]
  cities: string[]
  salary_band: string | null
  accepted_types: string[]
  experience: string[]
  education: string[]
  company_size: string[]
  connector_mode?: 'fixture' | 'chrome'
  cdp_url?: string | null
}

export type SearchOptions = Record<'accepted_types'|'salary_band'|'experience'|'education'|'company_size', {value:string;label:string}[]>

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
}

type OptionalSetting =
  | 'refresh_existing_jobs'
  | 'refresh_encounter_interval'
  | 'skip_headhunter'
  | 'skip_daily_or_hourly'
  | 'skip_inactive_hr'

export interface LocalSalaryFilter {
  min_k: number | null
  max_k: number | null
}

export interface CollectionTask {
  id: string
  platform: 'boss'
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
