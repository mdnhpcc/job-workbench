import { api } from './client'
import { notifyWorkspaceModeChanged } from './settings'

export interface SandboxCapabilities {
  external_collection: boolean
  external_sending: boolean
  chat_scan: boolean
  real_api_key_mutation: boolean
  local_ai_fixture: boolean
  manual_paste_jd: boolean
  resume_reflow_export: boolean
  interview_prep_and_records: boolean
}

export interface SandboxStatus {
  active: boolean
  persona_name: string
  entered_at: string | null
  sandbox_dir_exists: boolean
  capabilities: SandboxCapabilities
}

export const SANDBOX_STATE_EVENT = 'jw:sandbox-state-changed'

export function notifySandboxStateChanged(status: SandboxStatus): void {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent<SandboxStatus>(SANDBOX_STATE_EVENT, { detail: status }))
  }
  notifyWorkspaceModeChanged()
}

export const getSandboxStatus = () => api<SandboxStatus>('/api/sandbox/status')

export async function enterSandbox(): Promise<SandboxStatus> {
  const status = await api<SandboxStatus>('/api/sandbox/enter', { method: 'POST' })
  notifySandboxStateChanged(status)
  return status
}

export async function resetSandbox(): Promise<SandboxStatus> {
  const status = await api<SandboxStatus>('/api/sandbox/reset', { method: 'POST' })
  notifySandboxStateChanged(status)
  return status
}

export async function exitSandbox(): Promise<SandboxStatus> {
  const status = await api<SandboxStatus>('/api/sandbox/exit', { method: 'POST' })
  notifySandboxStateChanged(status)
  return status
}
