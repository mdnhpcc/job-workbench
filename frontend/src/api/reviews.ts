import { api } from './client'
import type { BoardItem, BoardPage, PolicyState, ReviewBatch, ReviewCandidate, ReviewItemDetail, ReviewRecordPage } from '../types/reviews'
import type { Followup, FollowupStatus } from '../types/sending'

export type BoardStatus = FollowupStatus | 'early_exit'
export type FollowupBoard = Omit<BoardPage, 'items'> & { items: Array<BoardItem & { followup: Followup }> }

export const reviewConfig = () => api<{mode:string;real_model_authorized:boolean;message:string;max_batch_size:number;max_concurrency:number}>('/api/reviews/config')
export const reviewCandidates = (search='', limit=50, includeScreened=false, filterBySalary=false) => api<ReviewCandidate[]>(`/api/reviews/candidates?search=${encodeURIComponent(search)}&limit=${limit}&include_screened=${includeScreened}&filter_by_salary=${filterBySalary}`)
export const createReviewBatch = (payload:{mode:'fake'|'production';job_ids?:number[];quantity?:number;search?:string;filter_by_salary?:boolean;reasoning_effort?:'low'|'high';auto_generate_greetings?:boolean}) => api<ReviewBatch>('/api/reviews/batches',{method:'POST',body:JSON.stringify({job_ids:[],search:'',...payload})})
export const runReviewBatch = (id:string) => api<ReviewBatch>(`/api/reviews/batches/${encodeURIComponent(id)}/run`,{method:'POST',body:'{}'})
export const currentReviewBatch = () => api<ReviewBatch|null>('/api/reviews/batches/current')
export const reviewBatch = (id:string) => api<ReviewBatch>(`/api/reviews/batches/${encodeURIComponent(id)}`)
export const reviewRecords = (page=1,pageSize=20) => api<ReviewRecordPage>(`/api/reviews/records?page=${page}&page_size=${pageSize}`)
export const reviewItem = (id:number) => api<ReviewItemDetail>(`/api/reviews/items/${id}`)
export const boardPage = (search:string,sort:string,page:number,pageSize:number,status:BoardStatus='pending_contact',platform='') => {
  const cleanPlatform = platform.trim().toLowerCase()
  const platformQuery = cleanPlatform && cleanPlatform !== 'all' ? `&platform=${encodeURIComponent(cleanPlatform)}` : ''
  return api<FollowupBoard>(`/api/reviews/board?search=${encodeURIComponent(search)}&sort=${encodeURIComponent(sort)}&page=${page}&page_size=${pageSize}&status=${encodeURIComponent(status)}${platformQuery}`)
}
export const policyState = () => api<PolicyState>('/api/reviews/policy')
export const savePolicy = (payload:{expected_policy_id:string;threshold:number;single_day_off_adjustment:number;double_day_off_adjustment:number;alternate_weekends_adjustment:number;full_insurance_housing_fund_adjustment:number;bonus_preference_points:number;bonus_preference_cap:number}) => api<PolicyState>('/api/reviews/policy',{method:'POST',body:JSON.stringify(payload)})

export function createLatestRequestGate<T>(handlers:{success:(value:T)=>void;error:(error:unknown)=>void;settled:()=>void}) {
  let generation=0
  return {
    invalidate(){ generation+=1 },
    async run(request:()=>Promise<T>){
      const mine=++generation
      try { const value=await request(); if(mine===generation) handlers.success(value) }
      catch(error){ if(mine===generation) handlers.error(error) }
      finally { if(mine===generation) handlers.settled() }
    },
  }
}
