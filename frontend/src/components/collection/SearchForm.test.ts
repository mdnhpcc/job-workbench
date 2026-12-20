import { afterEach, describe, expect, it, vi } from 'vitest'
import { createRenderer, defineComponent, h, nextTick, ref } from 'vue'
import SearchForm from './SearchForm.vue'
import type { SearchOptions, SearchSnapshot } from '../../types/collection'

const controls = vi.hoisted(() => [] as {name:string; props:Record<string,unknown>; update:(value:unknown)=>void}[])
vi.mock('element-plus', async () => {
  const { defineComponent, h } = await import('vue')
  const wrapper = defineComponent({ setup(_props,{slots}) { return () => h('wrapper', slots.default?.()) } })
  const control = (name:string) => defineComponent({
    props:{modelValue:{},multiple:Boolean,filterable:Boolean}, emits:['update:modelValue'],
    setup(props,{emit,slots}) {
      controls.push({name,props,update:value=>emit('update:modelValue',value)})
      return () => h('control', slots.default?.())
    },
  })
  return {ElForm:wrapper,ElFormItem:wrapper,ElOption:wrapper,ElInput:control('input'),ElSelect:control('select')}
})

const defaults = ():SearchSnapshot => ({filter_version:2,keywords:['Python'],cities:['广州'],accepted_types:['full_time'],salary_band:null,experience:[],education:[],company_size:[],connector_mode:'fixture',cdp_url:null})
const options:SearchOptions={accepted_types:[{label:'全职',value:'full_time'}],salary_band:[{label:'10-20K',value:'10_20k'}],experience:[{label:'经验不限',value:'any_experience'},{label:'1-3年',value:'1_3'}],education:[{label:'本科',value:'bachelor'}],company_size:[{label:'20-99人',value:'20_99'}]}
// Vue's actual component is mounted through its native custom renderer. Only
// Element Plus input widgets are replaced; no DOM emulator dependency is added.
function mount() {
  controls.length=0
  const state=ref(defaults())
  const renderer=createRenderer<any,any>({
    createElement:tag=>({tag,children:[]}),createText:text=>({text}),createComment:text=>({text}),
    setText:(node,text)=>{node.text=text},setElementText:(node,text)=>{node.text=text},
    parentNode:node=>node.parent,nextSibling:()=>null,patchProp:()=>{},
    insert:(node,parent)=>{parent.children.push(node);node.parent=parent},remove:()=>{},
  })
  const App=defineComponent({setup:()=>()=>h(SearchForm,{modelValue:state.value,'onUpdate:modelValue':(value:SearchSnapshot)=>{state.value=value},cities:['广州','深圳'],options})})
  const root={children:[]}
  renderer.render(h(App),root)
  return {state,unmount:()=>renderer.render(null,root)}
}

describe('seven search controls',()=>{
  afterEach(()=>vi.unstubAllGlobals())
  it('keeps keyword spaces, single city/type/salary and all multi selections; clear means unrestricted',async()=>{
    const {state,unmount}=mount()
    try {
      expect(controls).toHaveLength(7)
      expect(controls.map(c=>Boolean(c.props.multiple))).toEqual([false,false,false,false,true,true,true])
      expect(controls[1].props.filterable).toBe(true)
      controls[0].update('ai 全栈');await nextTick()
      controls[1].update('深圳');await nextTick()
      controls[2].update('part_time');await nextTick()
      controls[3].update('10_20k');await nextTick()
      controls[4].update(['any_experience','1_3']);await nextTick()
      controls[5].update(['college','bachelor']);await nextTick()
      controls[6].update(['20_99','100_499']);await nextTick()
      expect(state.value).toMatchObject({keywords:['ai 全栈'],cities:['深圳'],accepted_types:['part_time'],salary_band:'10_20k',experience:['any_experience','1_3'],education:['college','bachelor'],company_size:['20_99','100_499']})
      controls[2].update('');await nextTick();controls[3].update('');await nextTick()
      controls[4].update([]);controls[5].update([]);controls[6].update([]);await nextTick()
      expect(state.value).toMatchObject({accepted_types:[],salary_band:null,experience:[],education:[],company_size:[]})
      expect(state.value).not.toHaveProperty('minimum_salary_k')
    } finally {unmount()}
  })
  it('serializes all fields and reads the frozen task unchanged on refresh and continue',async()=>{
    const {state,unmount}=mount()
    try {
      controls[0].update('ai 全栈');await nextTick()
      controls[4].update(['under_1','1_3']);await nextTick()
      const frozen=JSON.parse(JSON.stringify(state.value))
      const task={id:'TEST ONLY',search:frozen,status:'paused'}
      const fetchMock=vi.fn().mockImplementation(async(url:string,_init?:RequestInit)=>({ok:true,status:200,json:async()=>url.endsWith('/session')?{session_token:'TEST ONLY'}:task}))
      vi.stubGlobal('fetch',fetchMock)
      const {createCollectionTask,collectionTask,continueCollectionTask}=await import('../../api/collection')
      const settings={max_batches_per_combo:10,delay_multiplier:1.5,daily_list_limit:60,daily_detail_limit:150,refresh_existing_jobs:false,refresh_encounter_interval:5,skip_headhunter:false,skip_daily_or_hourly:false,skip_inactive_hr:false}
      await createCollectionTask(state.value,settings)
      const creation=fetchMock.mock.calls.find(([url])=>url.endsWith('/tasks'))!
      expect(JSON.parse(String((creation[1] as RequestInit).body)).search).toEqual(frozen)
      expect((await collectionTask('TEST ONLY')).search).toEqual(frozen)
      expect((await continueCollectionTask('TEST ONLY')).search).toEqual(frozen)
    } finally {unmount()}
  })
})
