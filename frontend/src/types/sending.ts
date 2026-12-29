export type ApprovalItem={job_id:number;resume_version_id:string|null;greeting_version_id:string;send_images:boolean}
export type SendStep={id:number;ordinal:number;kind:'image'|'text';status:'pending'|'critical'|'success'|'failed'|'needs_review';attempt_count:number;error_code:string}
export type SendTask={id:string;batch_id:string;job_id:number;stable_job_id:string;title:string;company:string;status:'pending'|'running'|'interrupted'|'sent'|'failed'|'needs_review'|'paused'|'cancelled';error_code:string;approved_at:string;updated_at:string;finished_at:string|null;snapshot:{resume_version_id:string|null;greeting_version_id:string;greeting_text:string;send_images:boolean;pages:Array<{page:number;sha256:string}>};steps:SendStep[]}
export type BatchSummary={sent:number;failed:number;closed?:number;paused:number;needs_review:number;cancelled:number;pending:number;running:number;interrupted:number;total:number}
export type FollowupStatus='pending_contact'|'awaiting_reply'|'communicating'|'interviewable'|'offer'|'rejected'|'hidden'
export type FollowupAction=Exclude<FollowupStatus,'pending_contact'>|'restore'
export type Followup={status:FollowupStatus;version_seq:number;status_updated_at:string|null}
export type FollowupVersion={seq:number;job_id:number;status:FollowupStatus;previous_status:FollowupStatus|null;source:'manual'|'send';note:string;resume_version_id?:string|null;created_at:string}
