import { api } from './client'
import type { CandidateFacts, CurrentProfile, ImportPreview, ImportResolution, JobPreferences, ResumeSelection, Versioned } from '../types/candidate'
import type { ResumeThemeId } from '../types/materials'

export const getCurrentProfile = () => api<CurrentProfile>('/api/candidate/current')
export const createImportIntent = (filename: string, size: number) => api<{ intent_token: string }>('/api/candidate/import-intents', { method: 'POST', body: JSON.stringify({ filename, size }) })
export const createImportPreview = (intent_token: string, filename: string, content_base64: string, flow:'general'|'model'='general') => api<ImportPreview>('/api/candidate/import-previews', { method: 'POST', body: JSON.stringify({ intent_token, filename, content_base64, flow }) })
export const importModelConfig=()=>api<{mode:'disabled'|'fixture'|'production';real_model_authorized:boolean}>('/api/candidate/import-model/config')
export const classifyImport=(preview_id:string,send_resume_text_confirmed:boolean)=>api<ImportPreview>('/api/candidate/import-model/classify',{method:'POST',body:JSON.stringify({preview_id,send_resume_text_confirmed})})
// Edits can leave presentation entries for deleted text in an existing draft.
// Keep every surviving binding intact; the backend still validates its content.
const factsForSave = (facts: CandidateFacts): CandidateFacts => {
  if (!facts.presentation) return facts
  const ids = new Set([
    ...facts.basic_info, ...(facts.summary ?? []), ...facts.education, ...facts.certificates, ...facts.skills,
    ...facts.projects.flatMap(item => item.content), ...facts.work_experiences.flatMap(item => item.content),
  ].map(item => item.id))
  return { ...facts, presentation: Object.fromEntries(Object.entries(facts.presentation).filter(([id]) => ids.has(id))) }
}
export const previewMasterFacts = (payload: CandidateFacts, themeId?: ResumeThemeId) => api<{ html: string; theme_id?: ResumeThemeId }>('/api/candidate/facts/preview', { method: 'POST', body: JSON.stringify({ payload: factsForSave(payload), ...(themeId ? { theme_id: themeId } : {}) }) })
export const saveFacts = (expected: string | null, payload: CandidateFacts, selection: ResumeSelection | null, preview: string | null, handled_unclassified_sources:string[] = [], unclassified_resolutions:ImportResolution[] = [], review_confirmed=false) => api<{ facts: Versioned<CandidateFacts>; selection: Versioned<ResumeSelection> }>('/api/candidate/facts', { method: 'POST', body: JSON.stringify({ expected_current_fact_version_id: expected, payload: factsForSave(payload), selection, import_preview_id: preview, handled_unclassified_sources, unclassified_resolutions, review_confirmed }) })
export const savePreferences = (expected: string | null, payload: JobPreferences) => api<Versioned<JobPreferences>>('/api/candidate/preferences', { method: 'POST', body: JSON.stringify({ expected_current_preference_version_id: expected, payload }) })
export const saveSelection = (factId: string, expected: string | null, payload: ResumeSelection) => api<Versioned<ResumeSelection>>('/api/candidate/selection', { method: 'POST', body: JSON.stringify({ expected_current_fact_version_id: factId, expected_current_selection_version_id: expected, payload }) })
