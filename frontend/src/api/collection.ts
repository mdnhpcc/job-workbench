import { api } from './client'
import type { CollectionConfigResponse, CollectionJobDetail, CollectionResult, CollectionResultSummary, CollectionSettings, CollectionTask, ManualJobIngestPayload, ManualJobIngestResponse, SearchSnapshot } from '../types/collection'
export { OPEN_MANUAL_PASTE_EVENT, MANUAL_JOB_INGESTED_EVENT, openManualPasteDialog, notifyManualJobIngested } from '../utils/manualPasteEvents'
export type { ManualJobIngestedEventDetail } from '../utils/manualPasteEvents'

export const getCollectionConfig = () => api<CollectionConfigResponse>('/api/collection/config')
export const currentCollectionTask = (platform?: string) => api<CollectionTask | null>(platform ? `/api/collection/tasks/current?platform=${encodeURIComponent(platform)}` : '/api/collection/tasks/current')
export const collectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}`)
export const createCollectionTask = (search: SearchSnapshot, settings: CollectionSettings, fixture_id = 'local-basic', platform?: string) => api<CollectionTask>('/api/collection/tasks', { method: 'POST', body: JSON.stringify(platform ? { platform, fixture_id, search, settings } : { fixture_id, search, settings }) })
export const runCollectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}/run`, { method: 'POST', body: '{}' })
export const pauseCollectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}/pause`, { method: 'POST', body: '{}' })
export const continueCollectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}/continue`, { method: 'POST', body: '{}' })
export const collectionResults = (id: string) => api<CollectionResult[]>(`/api/collection/tasks/${id}/results`)
export const collectionResultSummaries = (id: string) => api<CollectionResultSummary[]>(`/api/collection/tasks/${id}/result-summaries`)
export const collectionJobDetail = (jobId: number) => api<CollectionJobDetail>(`/api/collection/jobs/${jobId}/detail`)
export const createManualJob = (payload: ManualJobIngestPayload) => api<ManualJobIngestResponse>('/api/collection/manual-jobs', { method: 'POST', body: JSON.stringify(payload) })
