import {api,resolveApiBaseUrl} from './client'
import type {ExtractExposedGapsResponse,GreetingVersion,InterviewDuration,InterviewFollowup,InterviewMode,InterviewOptions,InterviewRecord,InterviewRecordListResponse,InterviewRecordPayload,InterviewResult,InterviewRound,MaterialConfig,MaterialRequest,MaterialRequestKind,ResumeThemeId} from '../types/materials'
import type {ResumeSectionKey} from '../types/candidate'

export const materialConfig=()=>api<MaterialConfig>('/api/materials/config')
export const createMaterial=(job_id:number,review_item_id:number,options:{mode?:'fake'|'production';request_kind?:MaterialRequestKind;greeting_preference?:string}={})=>api<MaterialRequest>('/api/materials/requests',{method:'POST',body:JSON.stringify({mode:options.mode??'fake',request_kind:options.request_kind??'both',job_id,review_item_id,greeting_preference:options.greeting_preference??''})})
export const createMaterialBatch=(job_ids:number[],options:{mode?:'fake'|'production';request_kind?:MaterialRequestKind;greeting_preference?:string}={})=>api<MaterialRequest[]>('/api/materials/batch',{method:'POST',body:JSON.stringify({mode:options.mode??'fake',request_kind:options.request_kind??'both',job_ids,greeting_preference:options.greeting_preference??''})})
export const materialRequest=(id:string)=>api<MaterialRequest>(`/api/materials/requests/${encodeURIComponent(id)}`)
export const materialHistory=(jobId:number)=>api<MaterialRequest[]>(`/api/materials/jobs/${jobId}/history`)
export const continueMaterial=(id:string)=>api<MaterialRequest>(`/api/materials/requests/${encodeURIComponent(id)}/continue`,{method:'POST',body:'{}'})
export const editGreeting=(payload:{request_id:string;resume_version_id:string|null;expected_current_greeting_id:string|null;text:string;evidence_ids:string[]})=>api<GreetingVersion>('/api/materials/greetings/edit',{method:'POST',body:JSON.stringify(payload)})
export const regenerateGreeting=(payload:{request_id:string;resume_version_id:string|null;expected_current_greeting_id:string|null})=>api<GreetingVersion>('/api/materials/greetings/regenerate',{method:'POST',body:JSON.stringify(payload)})
export const reflowResume=(payload:{resume_version_id:string;expected_current_resume_id:string;font_size_px:number;line_height:number;page_margin_mm:number;theme_id?:ResumeThemeId})=>api<MaterialRequest>('/api/materials/resumes/reflow',{method:'POST',body:JSON.stringify(payload)})
export const previewPage=(resumeId:string,page:number)=>`${resolveApiBaseUrl()}/api/materials/resumes/${encodeURIComponent(resumeId)}/pages/${page}`
export type SourceOrder={project_ids:string[];project_content_ids:Record<string,string[]>;skill_ids:string[];work_content_ids:Record<string,string[]>;section_order?:ResumeSectionKey[]}
export const reorderSource=(resumeId:string,order:SourceOrder)=>api<MaterialRequest>('/api/materials/resumes/source-order',{method:'POST',body:JSON.stringify({resume_version_id:resumeId,expected_current_resume_id:resumeId,...order})})
export const downloadResume=(resumeId:string,kind:'html'|'pdf')=>`${resolveApiBaseUrl()}/api/materials/resumes/${encodeURIComponent(resumeId)}/download/${kind}`
export const downloadResumePng=(resumeId:string,page:number)=>`${resolveApiBaseUrl()}/api/materials/resumes/${encodeURIComponent(resumeId)}/download/png/${page}`
export const interviewResumes=(jobId:number)=>api<InterviewOptions>(`/api/materials/jobs/${jobId}/interview/resumes`,{cache:'no-store'})
export const prepareInterview=(jobId:number,payload:{resume_version_id:string;interview_round?:InterviewRound;interview_mode:InterviewMode;followup_style:InterviewFollowup;duration_minutes:InterviewDuration;extra_context?:string;include_job_note?:boolean;include_jd_hard_gaps?:boolean;include_past_exposed_gaps?:boolean})=>api<InterviewResult>(`/api/materials/jobs/${jobId}/interview/prepare`,{method:'POST',cache:'no-store',body:JSON.stringify(payload)})
export const interviewRecords=(jobId:number)=>api<InterviewRecordListResponse>(`/api/materials/jobs/${jobId}/interview/records`,{cache:'no-store'})
export const createInterviewRecord=(jobId:number,payload:InterviewRecordPayload)=>api<InterviewRecord>(`/api/materials/jobs/${jobId}/interview/records`,{method:'POST',cache:'no-store',body:JSON.stringify(payload)})
export const updateInterviewRecord=(jobId:number,recordId:number,payload:InterviewRecordPayload)=>api<InterviewRecord>(`/api/materials/jobs/${jobId}/interview/records/${recordId}`,{method:'PUT',cache:'no-store',body:JSON.stringify(payload)})
export const deleteInterviewRecord=(jobId:number,recordId:number)=>api<{deleted:boolean;id:number;job_id:number}>(`/api/materials/jobs/${jobId}/interview/records/${recordId}`,{method:'DELETE',cache:'no-store'})
export const extractInterviewGaps=(jobId:number,debrief_text:string)=>api<ExtractExposedGapsResponse>(`/api/materials/jobs/${jobId}/interview/extract-gaps`,{method:'POST',cache:'no-store',body:JSON.stringify({debrief_text})})
