import { api } from './client'
import type { ResumeThemeId } from '../types/materials'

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
  os_family?: 'windows' | 'darwin' | 'linux'
  shell_label?: string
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
  platform?: string
  active: boolean
  remaining_seconds: number
  remaining_minutes: number
  module: string
  reason_code: string
  triggered_at: string
  expires_at: string
  message: string
}

export interface ActivityPlatformSummary {
  platform: string
  display_name: string
  supports_sending: boolean
  cooldown_active: boolean
}

export interface BossDailyActivity {
  platform?: string
  display_name?: string
  supports_sending?: boolean
  platforms?: ActivityPlatformSummary[]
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

export type WorkspaceModeSource = 'explicit' | 'auto_detected' | 'default_pure'

export interface WorkspaceModeState {
  boss_connector_enabled: boolean
  source: WorkspaceModeSource
  updated_at: string
}

export interface ResumeDefaultsConfig {
  theme_id: ResumeThemeId
  font_size_px: number
  line_height: number
  page_margin_mm: number
  source: 'default' | 'saved'
  updated_at: string
}

export interface ResumeDefaultsSavePayload {
  theme_id: ResumeThemeId
  font_size_px: number
  line_height: number
  page_margin_mm: number
}

export const BOSS_ACTIVITY_EVENT = 'job-workbench:boss-activity-changed'
export const ACTIVITY_PLATFORM_CHANGE_EVENT = 'job-workbench:activity-platform-changed'
export const WORKSPACE_MODE_EVENT = 'job-workbench:workspace-mode-changed'

export function notifyBossActivityChanged(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(BOSS_ACTIVITY_EVENT))
  }
}

export function notifyActivityPlatformChanged(platform: string): void {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(
      new CustomEvent(ACTIVITY_PLATFORM_CHANGE_EVENT, {
        detail: { platform },
      }),
    )
  }
}

export function notifyWorkspaceModeChanged(enabled?: boolean): void {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(
      new CustomEvent(WORKSPACE_MODE_EVENT, {
        detail: { boss_connector_enabled: enabled },
      }),
    )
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

function platformQuery(platform: string): string {
  const clean = (platform || 'boss').trim().toLowerCase()
  return !clean || clean === 'boss' ? '' : `?platform=${encodeURIComponent(clean)}`
}

export const getBossDailyActivity = (platform = 'boss') =>
  api<BossDailyActivity>(`/api/settings/boss-activity/today${platformQuery(platform)}`)

export const getRiskCooldown = (platform = 'boss') =>
  api<RiskCooldownStatus>(`/api/settings/risk-cooldown${platformQuery(platform)}`)

export const clearRiskCooldown = (platform = 'boss') =>
  api<RiskCooldownStatus>(`/api/settings/risk-cooldown/clear${platformQuery(platform)}`, {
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

export const getWorkspaceMode = () =>
  api<WorkspaceModeState>('/api/settings/workspace-mode')

export const saveWorkspaceMode = (boss_connector_enabled: boolean) =>
  api<WorkspaceModeState>('/api/settings/workspace-mode', {
    method: 'PUT',
    body: JSON.stringify({ boss_connector_enabled }),
  })

export const getResumeDefaults = () =>
  api<ResumeDefaultsConfig>('/api/settings/resume-defaults')

export const saveResumeDefaults = (payload: ResumeDefaultsSavePayload) =>
  api<ResumeDefaultsConfig>('/api/settings/resume-defaults', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const resetResumeDefaults = () =>
  api<ResumeDefaultsConfig>('/api/settings/resume-defaults/reset', {
    method: 'POST',
    body: '{}',
  })
