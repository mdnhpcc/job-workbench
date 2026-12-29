import { afterEach, describe, expect, it, vi } from 'vitest'
import { createLatestRequestGate, createReviewBatch, reviewCandidates, reviewItem, savePolicy } from '../api/reviews'
import { routes } from '../router'

const response=(payload:unknown)=>({ok:true,status:200,json:async()=>payload}) as Response
const deferred=<T>()=>{let resolve!:(value:T)=>void;let reject!:(value:unknown)=>void;const promise=new Promise<T>((yes,no)=>{resolve=yes;reject=no});return{promise,resolve,reject}}

describe('stage four review UI contract',()=>{
  afterEach(()=>vi.unstubAllGlobals())

  it('replaces screening and board placeholders while preserving all seven routes',()=>{
    expect(routes.filter(route=>route.meta?.title).map(route=>route.path)).toEqual(['/overview','/candidates','/jobs','/screening','/board','/diagnostics','/settings'])
    expect(String((routes.find(route=>route.path==='/screening')?.component as {__name?:string})?.__name)).toBe('ScreeningView')
    expect(String((routes.find(route=>route.path==='/board')?.component as {__name?:string})?.__name)).toBe('JobBoardView')
  })

  it('sends explicit fake mode and expected-version policy writes through the local API',async()=>{
    const fetchMock=vi.fn()
      .mockResolvedValueOnce(response({session_token:'stage4-session'}))
      .mockResolvedValueOnce(response({id:'review-1',mode:'fake',status:'pending'}))
      .mockResolvedValueOnce(response({policy:{id:'policy-2'},warnings:[]}))
    vi.stubGlobal('fetch',fetchMock)
    await createReviewBatch({mode:'fake',job_ids:[2,4]})
    const batchInit=fetchMock.mock.calls[1][1] as RequestInit
    expect(JSON.parse(String(batchInit.body))).toEqual({job_ids:[2,4],search:'',mode:'fake'})
    await savePolicy({expected_policy_id:'policy-1',threshold:80,single_day_off_adjustment:-20,double_day_off_adjustment:8,alternate_weekends_adjustment:0,full_insurance_housing_fund_adjustment:0,bonus_preference_points:0,bonus_preference_cap:10})
    const policyInit=fetchMock.mock.calls[2][1] as RequestInit
    expect(JSON.parse(String(policyInit.body))).toMatchObject({expected_policy_id:'policy-1',threshold:80,double_day_off_adjustment:8})
  })

  it('requests screened candidates only when explicitly enabled and exposes frozen detail',async()=>{
    const fetchMock=vi.fn()
      .mockResolvedValueOnce(response([]))
      .mockResolvedValueOnce(response({id:7,frozen_input:{schema_version:'job-fit-review-input-v1'}}))
    vi.stubGlobal('fetch',fetchMock)
    await reviewCandidates('Python',25,true)
    expect(String(fetchMock.mock.calls[0][0])).toContain('/api/reviews/candidates?search=Python&limit=25&include_screened=true')
    await reviewItem(7)
    expect(String(fetchMock.mock.calls[1][0])).toContain('/api/reviews/items/7')
  })

  it('prevents stale success error and finally from replacing the latest request state',async()=>{
    const first=deferred<string>(),second=deferred<string>(),third=deferred<string>()
    const state={value:'initial',error:'',loading:true,settled:0}
    const gate=createLatestRequestGate<string>({success:value=>{state.value=value},error:error=>{state.error=String(error)},settled:()=>{state.loading=false;state.settled+=1}})
    const one=gate.run(()=>first.promise)
    const two=gate.run(()=>second.promise)
    second.resolve('latest-success');await two
    first.resolve('stale-success');await one
    expect(state).toEqual({value:'latest-success',error:'',loading:false,settled:1})

    state.loading=true
    const staleError=gate.run(()=>third.promise)
    const latest=gate.run(async()=> 'newest')
    await latest;third.reject(new Error('stale-error'));await staleError
    expect(state.value).toBe('newest')
    expect(state.error).toBe('')
    expect(state.loading).toBe(false)
    expect(state.settled).toBe(2)
  })

  it('keeps independent history and detail generations and invalidates a closed detail',async()=>{
    const history=deferred<string>(),detail=deferred<string>()
    const state={history:'',detail:'',historySettled:0,detailSettled:0}
    const historyGate=createLatestRequestGate<string>({success:value=>{state.history=value},error:()=>{},settled:()=>{state.historySettled+=1}})
    const detailGate=createLatestRequestGate<string>({success:value=>{state.detail=value},error:()=>{},settled:()=>{state.detailSettled+=1}})
    const historyRun=historyGate.run(()=>history.promise)
    const detailRun=detailGate.run(()=>detail.promise)
    detailGate.invalidate()
    detail.resolve('closed-stale-detail')
    history.resolve('latest-history')
    await Promise.all([historyRun,detailRun])
    expect(state).toEqual({history:'latest-history',detail:'',historySettled:1,detailSettled:0})
  })
})
