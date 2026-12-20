import { api } from './client'

export interface KeyStatus {
  configured: boolean
  last_four: string | null
  status: 'not_configured' | 'saved_unverified' | 'verified' | 'verification_failed'
}

export interface ApiKeyTestResult {
  ok: boolean
  status: string
  message: string
  available_models?: string[]
  base_url?: string
}

export interface ModelProviderPreset {
  id: string
  label: string
  base_url: string
  default_model: string
  models: string[]
  supports_deepseek_thinking: boolean
}

export interface ModelProviderConfig {
  provider_id: string
  base_url: string
  model: string
  is_deepseek_official: boolean
  source: 'default' | 'saved'
  updated_at: string | null
  presets: ModelProviderPreset[]
}

export interface ModelProviderSavePayload {
  provider_id: string
  base_url: string
  model: string
}

export type ChromeCdpSource = 'saved' | 'env' | 'default'

export interface ChromeCdpConfig {
  cdp_url: string
  source: ChromeCdpSource
  saved_cdp_url: string
  env_cdp_url: string
  default_cdp_url: string
  port: number
  launch_command: string
}

export interface ChromeCdpTestResult {
  ok: boolean
  status: string
  cdp_url: string
  browser: string
  boss_tab_open: boolean
  boss_tab_count: number
  message: string
}

export type ActivityLevel = 'normal' | 'warning' | 'danger'

export interface RiskCooldownStatus {
  active: boolean
  remaining_seconds: number
  remaining_minutes: number
  module: string
  reason_code: string
  triggered_at: string
  expires_at: string
  message: string
}

export interface BossDailyActivity {
  date: string
  list_used: number
  list_limit: number
  list_level: ActivityLevel
  detail_used: number
  detail_limit: number
  detail_level: ActivityLevel
  jobs_added_today: number
  sent_today: number
  sent_limit: number
  sent_level: ActivityLevel
  risk_cooldown?: RiskCooldownStatus
}

export interface SendWindow {
  start: string
  end: string
}

export interface SendingPolicy {
  window_enabled: boolean
  send_windows: SendWindow[]
  browse_min_seconds: number
  browse_max_seconds: number
  interval_min_seconds: number
  interval_mean_seconds: number
  interval_max_seconds: number
  daily_send_limit: number
}

export interface SendWindowStatus {
  allowed: boolean
  window_enabled: boolean
  active_window: SendWindow | null
  next_window_text: string
  message: string
}

export interface SendingPolicyResponse extends SendingPolicy {
  window_status: SendWindowStatus
  sent_today: number
  remaining_today: number
}

export interface CompanyBlacklistItem {
  company: string
  reason: string
  created_at: string
}

export interface CompanyBlacklistState {
  items: CompanyBlacklistItem[]
  count: number
}

export interface CompanyBlacklistAddResponse extends CompanyBlacklistState {
  added_count: number
  skipped_count: number
}

export interface CompanyBlacklistRemoveResponse extends CompanyBlacklistState {
  removed: boolean
}

export interface JobNote {
  job_id: number
  content: string
  updated_at: string
}

export interface JobNotesState {
  notes: Record<string, JobNote>
}

export interface JobNoteSaveResponse {
  job_id: number
  note: JobNote | null
}

export interface JobNoteDeleteResponse {
  job_id: number
  note: null
  removed: boolean
}

export const BOSS_ACTIVITY_EVENT = 'job-workbench:boss-activity-changed'

export function notifyBossActivityChanged(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(BOSS_ACTIVITY_EVENT))
  }
}

export const getKeyStatus = () => api<KeyStatus>('/api/settings/api-key')
export const saveKey = (api_key: string) =>
  api<KeyStatus>('/api/settings/api-key', { method: 'PUT', body: JSON.stringify({ api_key }) })
export const deleteKey = () =>
  api<KeyStatus>('/api/settings/api-key', { method: 'DELETE', body: '{}' })
export const testApiKey = (payload?: { provider_id?: string; base_url?: string }) =>
  api<ApiKeyTestResult>('/api/settings/api-key/test', {
    method: 'POST',
    body: JSON.stringify(payload ?? {}),
  })

export const getModelProviderConfig = () =>
  api<ModelProviderConfig>('/api/settings/model-provider')

export const saveModelProviderConfig = (payload: ModelProviderSavePayload) =>
  api<ModelProviderConfig>('/api/settings/model-provider', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const resetModelProviderConfig = () =>
  api<ModelProviderConfig>('/api/settings/model-provider/reset', {
    method: 'POST',
    body: '{}',
  })

export const getChromeCdpConfig = () => api<ChromeCdpConfig>('/api/settings/chrome-cdp')
export const saveChromeCdpConfig = (cdp_url: string) =>
  api<ChromeCdpConfig>('/api/settings/chrome-cdp', {
    method: 'PUT',
    body: JSON.stringify({ cdp_url }),
  })
export const testChromeCdp = (cdp_url?: string) =>
  api<ChromeCdpTestResult>('/api/settings/chrome-cdp/test', {
    method: 'POST',
    body: JSON.stringify(cdp_url && cdp_url.trim() ? { cdp_url } : {}),
  })

export const getBossDailyActivity = () =>
  api<BossDailyActivity>('/api/settings/boss-activity/today')

export const getRiskCooldown = () =>
  api<RiskCooldownStatus>('/api/settings/risk-cooldown')

export const clearRiskCooldown = () =>
  api<RiskCooldownStatus>('/api/settings/risk-cooldown/clear', {
    method: 'POST',
    body: '{}',
  })

export const getSendingPolicy = () =>
  api<SendingPolicyResponse>('/api/settings/sending-policy')

export const saveSendingPolicy = (payload: SendingPolicy) =>
  api<SendingPolicyResponse>('/api/settings/sending-policy', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const resetSendingPolicy = () =>
  api<SendingPolicyResponse>('/api/settings/sending-policy/reset', {
    method: 'POST',
    body: '{}',
  })

export const collectionDefaults = () =>
  api<{
    mode: string
    real_boss_authorized: boolean
    defaults: {
      max_batches_per_combo: number
      delay_multiplier: number
      daily_list_limit: number
      daily_detail_limit: number
    }
  }>('/api/collection/config')

export const refreshBossCities = () =>
  api<{ count: number }>('/api/settings/boss-cities/refresh', { method: 'POST', body: '{}' })

export const getCompanyBlacklist = () =>
  api<CompanyBlacklistState>('/api/settings/company-blacklist')

export const addCompanyBlacklist = (payload: {
  company?: string
  companies_text?: string
  reason?: string
}) =>
  api<CompanyBlacklistAddResponse>('/api/settings/company-blacklist', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const removeCompanyBlacklist = (company: string) =>
  api<CompanyBlacklistRemoveResponse>(
    `/api/settings/company-blacklist?company=${encodeURIComponent(company)}`,
    { method: 'DELETE', body: '{}' },
  )

export const getJobNotes = () => api<JobNotesState>('/api/settings/job-notes')

export const saveJobNote = (jobId: number, content: string) =>
  api<JobNoteSaveResponse>(`/api/settings/job-notes/${jobId}`, {
    method: 'PUT',
    body: JSON.stringify({ content }),
  })

export const deleteJobNote = (jobId: number) =>
  api<JobNoteDeleteResponse>(`/api/settings/job-notes/${jobId}`, {
    method: 'DELETE',
    body: '{}',
  })
