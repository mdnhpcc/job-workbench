import type { ReviewBatch } from '../types/reviews'

export const OPEN_MANUAL_PASTE_EVENT = 'job-workbench:open-manual-paste'
export const MANUAL_JOB_INGESTED_EVENT = 'job-workbench:manual-job-ingested'

export interface ManualJobIngestedEventDetail {
  job_id: number
  status: 'created' | 'reused' | 'updated'
  platform: string
  title: string
  company: string
  batch?: ReviewBatch
}

export function openManualPasteDialog(): void {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent(OPEN_MANUAL_PASTE_EVENT))
  }
}

export function notifyManualJobIngested(detail: ManualJobIngestedEventDetail): void {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent(MANUAL_JOB_INGESTED_EVENT, { detail }))
  }
}
