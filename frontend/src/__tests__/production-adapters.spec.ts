import { afterEach, describe, expect, it, vi } from 'vitest'
import { createReviewBatch, reviewConfig } from '../api/reviews'
import { materialConfig } from '../api/materials'
import { sendingConfig } from '../api/sending'

const response=(value:unknown)=>({ok:true,status:200,json:async()=>value}) as Response

describe('production adapter UI contract',()=>{
  afterEach(()=>vi.unstubAllGlobals())

  it('reads all modes without issuing model or send requests',async()=>{
    const fetchMock=vi.fn((url:string)=>{
      if(url.endsWith('/api/reviews/config'))return Promise.resolve(response({mode:'disabled',real_model_authorized:false}))
      if(url.endsWith('/api/materials/config'))return Promise.resolve(response({mode:'fixture',real_model_authorized:false}))
      if(url.endsWith('/api/sending/config'))return Promise.resolve(response({mode:'production',real_platform_authorized:true}))
      throw new Error('unexpected external request')
    })
    vi.stubGlobal('fetch',fetchMock)
    expect((await reviewConfig()).mode).toBe('disabled')
    expect((await materialConfig()).mode).toBe('fixture')
    expect((await sendingConfig()).mode).toBe('production')
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('sends explicit production mode when a review batch is requested',async()=>{
    const fetchMock=vi.fn((url:string,_init?:RequestInit)=>Promise.resolve(response(url.endsWith('/api/session')?{session_token:'test-token'}:{id:'batch'})))
    vi.stubGlobal('fetch',fetchMock)
    await createReviewBatch({mode:'production',job_ids:[7]})
    const call=fetchMock.mock.calls.find(([url])=>url.endsWith('/api/reviews/batches'))
    expect(call).toBeDefined()
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({mode:'production',job_ids:[7]})
  })
})
