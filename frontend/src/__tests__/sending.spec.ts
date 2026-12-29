import {afterEach,describe,expect,it,vi} from 'vitest'
import {createSSRApp} from 'vue'
import {renderToString} from 'vue/server-renderer'
import {ID_INJECTION_KEY} from 'element-plus'
import {approveSending,cancelSending,continueSendingBatch,runSendingBatch,sendingBatchSummary,setFollowup} from '../api/sending'
import ApprovalPanel from '../components/sending/ApprovalPanel.vue'
import approvalSource from '../components/sending/ApprovalPanel.vue?raw'
import SendQueue from '../components/sending/SendQueue.vue'
import JobBoardView from '../views/JobBoardView.vue'

const response=(payload:unknown)=>({ok:true,status:200,json:async()=>payload}) as Response

describe('stage 6A fixture-only send contract',()=>{
  afterEach(()=>vi.unstubAllGlobals())
  it('submits one explicit batch with paired versions and image choice',async()=>{
    const fetchMock=vi.fn().mockResolvedValueOnce(response({session_token:'s'})).mockResolvedValue(response([]))
    vi.stubGlobal('fetch',fetchMock)
    const items=[{job_id:7,resume_version_id:'resume-1',greeting_version_id:'greeting-1',send_images:true}]
    await approveSending(items,'approval-test0001')
    const payload=JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))
    expect(payload).toEqual({batch_id:'approval-test0001',items})
    await runSendingBatch('approval-test0001')
    expect(fetchMock.mock.calls[2][0]).toContain('/api/sending/batches/approval-test0001/run')
  })
  it('sends compare-and-swap followup changes',async()=>{
    const fetchMock=vi.fn().mockResolvedValueOnce(response({session_token:'s'})).mockResolvedValue(response({}))
    vi.stubGlobal('fetch',fetchMock)
    await setFollowup(7,'hidden',3)
    expect(JSON.parse(String((fetchMock.mock.lastCall?.[1] as RequestInit).body))).toEqual({status:'hidden',expected_version_seq:3})
  })
  it('requests cancellation, batch continuation and an exact summary',async()=>{
    const fetchMock=vi.fn().mockResolvedValue(response({sent:1,failed:0,paused:1,needs_review:0,cancelled:1,pending:0,running:0,interrupted:0,total:3}))
    vi.stubGlobal('fetch',fetchMock)
    await cancelSending('send-one')
    await continueSendingBatch('approval-test0001')
    const summary=await sendingBatchSummary('approval-test0001')
    expect(fetchMock.mock.calls.map(call=>call[0])).toEqual([
      'http://127.0.0.1:8000/api/sending/tasks/send-one/cancel',
      'http://127.0.0.1:8000/api/sending/batches/approval-test0001/continue',
      'http://127.0.0.1:8000/api/sending/batches/approval-test0001/summary',
    ])
    expect(summary.total).toBe(3)
    expect(summary.sent).toBe(1)
  })
  it('keeps approval, queue and board controls available',()=>{
    expect(ApprovalPanel.__name).toBe('ApprovalPanel')
    expect(SendQueue.__name).toBe('SendQueue')
    expect(JobBoardView.__name).toBe('JobBoardView')
  })
  it('renders read-only greeting preview in ApprovalPanel with edit-greeting emit and needs_edit send lock',()=>{
    expect(approvalSource).not.toContain('GreetingEditor')
    expect(approvalSource).toContain('待发送招呼语')
    expect(approvalSource).toContain('class="greeting-readonly-text"')
    expect(approvalSource).toContain("emit('edit-greeting')")
    expect(approvalSource).toContain('前往修改招呼语')
    expect(approvalSource).toContain("ready.greeting.review_status === 'needs_edit'")
    expect(approvalSource).toContain('内容需人工修改后使用；系统不会发送。')
    expect(approvalSource).toContain("if (ready.value?.greeting.review_status !== 'ready') return null")
    expect(approvalSource).toContain(':disabled="!item || runtimeMode === \'disabled\'"')
  })
  it('supports optional canSendViaConnector prop defaulting to enabled and showing a Chinese alert when false',async()=>{
    expect(approvalSource).toContain('canSendViaConnector?: boolean')
    expect(approvalSource).toContain('props.canSendViaConnector !== false')
    expect(approvalSource).toContain('v-if="!connectorSendSupported"')

    const unsupportedApp=createSSRApp(ApprovalPanel,{
      embedded:true,
      jobId:7,
      company:'猎聘测试公司',
      title:'Python 工程师',
      canSendViaConnector:false,
    })
    unsupportedApp.provide(ID_INJECTION_KEY,{prefix:900,current:0})
    const unsupportedHtml=await renderToString(unsupportedApp)
    expect(unsupportedHtml).toContain('当前岗位暂不支持通过连接器发送')

    const defaultApp=createSSRApp(ApprovalPanel,{
      embedded:true,
      jobId:8,
      company:'旧夹具公司',
      title:'后端工程师',
    })
    defaultApp.provide(ID_INJECTION_KEY,{prefix:901,current:0})
    const defaultHtml=await renderToString(defaultApp)
    expect(defaultHtml).not.toContain('当前岗位暂不支持通过连接器发送')
  })
})
