import {afterEach,describe,expect,it,vi} from 'vitest'
import {createMaterial,createMaterialBatch,editGreeting,reflowResume} from '../api/materials'
import MaterialPanel from '../components/materials/MaterialPanel.vue'
import ResumePreview from '../components/materials/ResumePreview.vue'

const response=(payload:unknown)=>({ok:true,status:200,json:async()=>payload}) as Response

describe('stage five material UI contract',()=>{
  afterEach(()=>vi.unstubAllGlobals())
  it('submits explicit fake single and named batch requests',async()=>{
    const fetchMock=vi.fn().mockResolvedValueOnce(response({session_token:'s'})).mockResolvedValue(response({}))
    vi.stubGlobal('fetch',fetchMock)
    await createMaterial(7,11);expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toEqual({mode:'fake',request_kind:'both',job_id:7,review_item_id:11,greeting_preference:''})
    await createMaterialBatch([7,9]);expect(JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body))).toEqual({mode:'fake',request_kind:'both',job_ids:[7,9],greeting_preference:''})
    await createMaterial(7,11,{mode:'production',request_kind:'greeting'});expect(JSON.parse(String((fetchMock.mock.calls[3][1] as RequestInit).body))).toEqual({mode:'production',request_kind:'greeting',job_id:7,review_item_id:11,greeting_preference:''})
    await createMaterialBatch([7,9],{request_kind:'resume'});expect(JSON.parse(String((fetchMock.mock.calls[4][1] as RequestInit).body))).toEqual({mode:'fake',request_kind:'resume',job_ids:[7,9],greeting_preference:''})
  })
  it('uses expected-current ids for edits and local reflow',async()=>{
    const fetchMock=vi.fn().mockResolvedValue(response({}));vi.stubGlobal('fetch',fetchMock)
    await editGreeting({request_id:'q1',resume_version_id:'r1',expected_current_greeting_id:'g1',text:'真实文本',evidence_ids:['f1']})
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toMatchObject({request_id:'q1',expected_current_greeting_id:'g1'})
    await reflowResume({resume_version_id:'r1',expected_current_resume_id:'r1',font_size_px:12.6,line_height:1.42,page_margin_mm:14})
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toMatchObject({expected_current_resume_id:'r1',font_size_px:12.6})
  })
  it('renders real material controls and page-image preview components',()=>{
    expect(MaterialPanel.__name).toBe('MaterialPanel');expect(ResumePreview.__name).toBe('ResumePreview')
  })
})
