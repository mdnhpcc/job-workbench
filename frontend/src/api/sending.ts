import {api} from './client'
import type {ApprovalItem,BatchSummary,FollowupAction,FollowupStatus,FollowupVersion,SendTask} from '../types/sending'

export const sendingConfig=()=>api<{mode:'disabled'|'fixture'|'production';real_platform_authorized:boolean;batch_limit:number;message:string}>('/api/sending/config')

export const approveSending=(items:ApprovalItem[],batchId=`approval-${crypto.randomUUID()}`)=>api<SendTask[]>('/api/sending/approvals',{method:'POST',body:JSON.stringify({batch_id:batchId,items})})
export const runSendingBatch=(batchId:string)=>api<SendTask[]>(`/api/sending/batches/${encodeURIComponent(batchId)}/run`,{method:'POST',body:'{}'})
export const continueSendingBatch=(batchId:string)=>api<SendTask[]>(`/api/sending/batches/${encodeURIComponent(batchId)}/continue`,{method:'POST',body:'{}'})
export const sendingBatchSummary=(batchId:string)=>api<BatchSummary>(`/api/sending/batches/${encodeURIComponent(batchId)}/summary`)
export const recentSending=()=>api<SendTask[]>('/api/sending/tasks/recent')
export const cancelSending=(taskId:string)=>api<SendTask>(`/api/sending/tasks/${encodeURIComponent(taskId)}/cancel`,{method:'POST',body:'{}'})
export const continueSending=(taskId:string)=>api<SendTask>(`/api/sending/tasks/${encodeURIComponent(taskId)}/continue`,{method:'POST',body:'{}'})
export const resolveSending=(taskId:string,confirmed_sent:boolean)=>api<SendTask>(`/api/sending/tasks/${encodeURIComponent(taskId)}/resolve`,{method:'POST',body:JSON.stringify({confirmed_sent})})
export const followupHistory=(jobId:number)=>api<FollowupVersion[]>(`/api/sending/jobs/${jobId}/followup`)
export const setFollowup=(jobId:number,status:FollowupAction,expected_version_seq:number,resume_version_id?:string|null)=>{
  const body:Record<string,unknown>={status,expected_version_seq}
  if(typeof resume_version_id==='string'&&resume_version_id.trim().length>0){
    body.resume_version_id=resume_version_id.trim()
  }
  return api<{job_id:number;status:FollowupStatus;version_seq:number;resume_version_id?:string|null}>(`/api/sending/jobs/${jobId}/followup`,{method:'POST',body:JSON.stringify(body)})
}
