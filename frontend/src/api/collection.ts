import { api } from './client'
import type { CollectionJobDetail, CollectionResult, CollectionResultSummary, CollectionSettings, CollectionTask, LocalSalaryFilter, SearchSnapshot, SearchOptions } from '../types/collection'

export const getCollectionConfig = () => api<{mode:string;real_boss_authorized:boolean;cities:Record<string,string>;options:SearchOptions;defaults:CollectionSettings;local_salary_filter:LocalSalaryFilter}>('/api/collection/config')
export const currentCollectionTask = () => api<CollectionTask | null>('/api/collection/tasks/current')
export const collectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}`)
export const createCollectionTask = (search: SearchSnapshot, settings: CollectionSettings, fixture_id = 'local-basic') => api<CollectionTask>('/api/collection/tasks', { method: 'POST', body: JSON.stringify({ fixture_id, search, settings }) })
export const runCollectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}/run`, { method: 'POST', body: '{}' })
export const pauseCollectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}/pause`, { method: 'POST', body: '{}' })
export const continueCollectionTask = (id: string) => api<CollectionTask>(`/api/collection/tasks/${id}/continue`, { method: 'POST', body: '{}' })
export const collectionResults = (id: string) => api<CollectionResult[]>(`/api/collection/tasks/${id}/results`)
export const collectionResultSummaries = (id: string) => api<CollectionResultSummary[]>(`/api/collection/tasks/${id}/result-summaries`)
export const collectionJobDetail = (jobId: number) => api<CollectionJobDetail>(`/api/collection/jobs/${jobId}/detail`)
