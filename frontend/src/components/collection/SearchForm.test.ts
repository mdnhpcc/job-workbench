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

  it('renders config-driven single-select filters for liepin and normalizes empty values to null',async()=>{
    controls.length=0
    const state=ref<SearchSnapshot>({
      filter_version:2,keywords:['后端'],cities:['深圳'],accepted_types:[],salary_band:null,
      experience:[],education:[],company_size:[],
      liepin_filters:{salaryCode:null,workYearCode:null,eduLevel:null,sortType:null},
      connector_mode:'chrome',cdp_url:'http://127.0.0.1:9223',
    })
    const liepinFilters=[
      {key:'salaryCode',label:'页面年薪档位',multi:false,options:[{value:'',label:'不限'},{value:'2',label:'10-15万'}]},
      {key:'workYearCode',label:'工作经验',multi:false,options:[{value:'',label:'不限'},{value:'1$3',label:'1-3年'}]},
      {key:'eduLevel',label:'学历要求',multi:false,options:[{value:'',label:'不限'},{value:'040',label:'本科'}]},
      {key:'sortType',label:'排序方式',multi:false,options:[{value:'',label:'默认排序'},{value:'2',label:'最新'}]},
    ]
    const renderer=createRenderer<any,any>({
      createElement:tag=>({tag,children:[]}),createText:text=>({text}),createComment:text=>({text}),
      setText:(node,text)=>{node.text=text},setElementText:(node,text)=>{node.text=text},
      parentNode:node=>node.parent,nextSibling:()=>null,patchProp:()=>{},
      insert:(node,parent)=>{parent.children.push(node);node.parent=parent},remove:()=>{},
    })
    const App=defineComponent({
      setup:()=>()=>h(SearchForm,{
        modelValue:state.value,
        'onUpdate:modelValue':(value:SearchSnapshot)=>{state.value=value},
        cities:['深圳','广州'],
        options,
        platform:'liepin',
        platformFilters:liepinFilters,
      }),
    })
    const root={children:[]}
    renderer.render(h(App),root)
    try {
      expect(controls).toHaveLength(6)
      expect(controls.map(c=>Boolean(c.props.multiple))).toEqual([false,false,false,false,false,false])
      controls[2].update('2');await nextTick()
      controls[3].update('1$3');await nextTick()
      controls[4].update('040');await nextTick()
      controls[5].update('2');await nextTick()
      expect(state.value.liepin_filters).toEqual({salaryCode:'2',workYearCode:'1$3',eduLevel:'040',sortType:'2'})
      controls[2].update('');await nextTick()
      controls[5].update('');await nextTick()
      expect(state.value.liepin_filters).toEqual({salaryCode:null,workYearCode:'1$3',eduLevel:'040',sortType:null})
    } finally {renderer.render(null,root)}
  })

  it.each(['51job', 'zhilian'] as const)('renders only keyword and city for %s without touching liepin_filters', async (platform) => {
    controls.length = 0
    const state = ref<SearchSnapshot>({
      filter_version: 2,
      keywords: ['Python'],
      cities: ['广州'],
      accepted_types: [],
      salary_band: null,
      experience: [],
      education: [],
      company_size: [],
      connector_mode: 'chrome',
      cdp_url: 'http://127.0.0.1:9223',
    })
    const renderer = createRenderer<any, any>({
      createElement: tag => ({ tag, children: [] }),
      createText: text => ({ text }),
      createComment: text => ({ text }),
      setText: (node, text) => { node.text = text },
      setElementText: (node, text) => { node.text = text },
      parentNode: node => node.parent,
      nextSibling: () => null,
      patchProp: () => {},
      insert: (node, parent) => { parent.children.push(node); node.parent = parent },
      remove: () => {},
    })
    const App = defineComponent({
      setup: () => () => h(SearchForm, {
        modelValue: state.value,
        'onUpdate:modelValue': (value: SearchSnapshot) => { state.value = value },
        cities: ['北京', '上海', '广州', '深圳', '杭州', '成都', '武汉', '南京', '苏州'],
        options,
        platform,
        platformFilters: [],
      }),
    })
    const root = { children: [] }
    renderer.render(h(App), root)
    try {
      expect(controls).toHaveLength(2)
      controls[0].update('AI 工程')
      await nextTick()
      controls[1].update('深圳')
      await nextTick()
      expect(state.value.keywords).toEqual(['AI 工程'])
      expect(state.value.cities).toEqual(['深圳'])
      expect(state.value).not.toHaveProperty('liepin_filters')
    } finally {
      renderer.render(null, root)
    }
  })

  it('renders config-driven 6-group multi-select filters for 51job (including 8-option multi salary) and updates job51_filters cleanly', async () => {
    controls.length = 0
    const state = ref<SearchSnapshot>({
      filter_version: 2,
      keywords: ['Python'],
      cities: ['广州'],
      accepted_types: [],
      salary_band: null,
      experience: [],
      education: [],
      company_size: [],
      job51_filters: { salary: [], workYear: [], degree: [], jobType: [], companyType: [], companySize: [] },
      connector_mode: 'chrome',
      cdp_url: 'http://127.0.0.1:9223',
    })
    const job51Filters = [
      {
        key: 'salary',
        label: '月薪范围（多选）',
        multi: true,
        options: [
          { value: '201', label: '8千以下' },
          { value: '06', label: '0.8-1万' },
          { value: '07', label: '1-1.5万' },
          { value: '08', label: '1.5-2万' },
          { value: '09', label: '2-3万' },
          { value: '10', label: '3-4万' },
          { value: '11', label: '4-5万' },
          { value: '12', label: '5万以上' },
        ],
      },
      { key: 'workYear', label: '工作年限（多选）', multi: true, options: [{ value: '02', label: '1-3年' }, { value: '03', label: '3-5年' }] },
      { key: 'degree', label: '学历要求（多选）', multi: true, options: [{ value: '04', label: '本科' }] },
      { key: 'jobType', label: '工作类型（多选）', multi: true, options: [{ value: '01', label: '全职' }] },
      { key: 'companyType', label: '公司性质（多选）', multi: true, options: [{ value: '05', label: '民营' }] },
      { key: 'companySize', label: '公司规模（多选）', multi: true, options: [{ value: '03', label: '150-500人' }] },
    ]
    const renderer = createRenderer<any, any>({
      createElement: tag => ({ tag, children: [] }),
      createText: text => ({ text }),
      createComment: text => ({ text }),
      setText: (node, text) => { node.text = text },
      setElementText: (node, text) => { node.text = text },
      parentNode: node => node.parent,
      nextSibling: () => null,
      patchProp: () => {},
      insert: (node, parent) => { parent.children.push(node); node.parent = parent },
      remove: () => {},
    })
    const App = defineComponent({
      setup: () => () => h(SearchForm, {
        modelValue: state.value,
        'onUpdate:modelValue': (value: SearchSnapshot) => { state.value = value },
        cities: ['北京', '上海', '广州'],
        options,
        platform: '51job',
        platformFilters: job51Filters,
      }),
    })
    const root = { children: [] }
    renderer.render(h(App), root)
    try {
      expect(controls).toHaveLength(8)
      expect(controls.map(c => Boolean(c.props.multiple))).toEqual([false, false, true, true, true, true, true, true])
      controls[2].update(['201', '07', '08']); await nextTick()
      controls[3].update(['02', '03']); await nextTick()
      controls[4].update(['04']); await nextTick()
      controls[5].update(['01']); await nextTick()
      controls[6].update(['05']); await nextTick()
      controls[7].update(['03']); await nextTick()
      expect(state.value.job51_filters).toEqual({
        salary: ['201', '07', '08'],
        workYear: ['02', '03'],
        degree: ['04'],
        jobType: ['01'],
        companyType: ['05'],
        companySize: ['03'],
      })
      controls[2].update([]); await nextTick()
      expect(state.value.job51_filters?.salary).toEqual([])
      expect(state.value).not.toHaveProperty('liepin_filters')
      expect(state.value).not.toHaveProperty('zhilian_filters')
    } finally {
      renderer.render(null, root)
    }
  })

  it('renders config-driven 7-group filters for zhilian (1 single + 6 multi) and updates zhilian_filters cleanly', async () => {
    controls.length = 0
    const state = ref<SearchSnapshot>({
      filter_version: 2,
      keywords: ['Python'],
      cities: ['北京'],
      accepted_types: [],
      salary_band: null,
      experience: [],
      education: [],
      company_size: [],
      zhilian_filters: { sl: null, el: [], we: [], ct: [], fs: [], cs: [], et: [] },
      connector_mode: 'chrome',
      cdp_url: 'http://127.0.0.1:9223',
    })
    const zhilianFilters = [
      { key: 'sl', label: '薪资范围（智联官网筛选）', multi: false, options: [{ value: '', label: '不限' }, { value: '10001,15000', label: '10K-15K' }] },
      { key: 'el', label: '学历要求（多选）', multi: true, options: [{ value: '4', label: '本科' }] },
      { key: 'we', label: '工作经验（多选）', multi: true, options: [{ value: '-1', label: '经验不限' }, { value: '0103', label: '1-3年' }] },
      { key: 'ct', label: '公司性质（多选）', multi: true, options: [{ value: '5', label: '民营' }] },
      { key: 'fs', label: '融资阶段（多选）', multi: true, options: [{ value: '7', label: '已上市' }] },
      { key: 'cs', label: '公司人数（多选）', multi: true, options: [{ value: '3', label: '100-299人' }] },
      { key: 'et', label: '工作性质（多选）', multi: true, options: [{ value: '2', label: '全职' }] },
    ]
    const renderer = createRenderer<any, any>({
      createElement: tag => ({ tag, children: [] }),
      createText: text => ({ text }),
      createComment: text => ({ text }),
      setText: (node, text) => { node.text = text },
      setElementText: (node, text) => { node.text = text },
      parentNode: node => node.parent,
      nextSibling: () => null,
      patchProp: () => {},
      insert: (node, parent) => { parent.children.push(node); node.parent = parent },
      remove: () => {},
    })
    const App = defineComponent({
      setup: () => () => h(SearchForm, {
        modelValue: state.value,
        'onUpdate:modelValue': (value: SearchSnapshot) => { state.value = value },
        cities: ['北京', '上海', '广州'],
        options,
        platform: 'zhilian',
        platformFilters: zhilianFilters,
      }),
    })
    const root = { children: [] }
    renderer.render(h(App), root)
    try {
      expect(controls).toHaveLength(9)
      expect(controls.map(c => Boolean(c.props.multiple))).toEqual([false, false, false, true, true, true, true, true, true])
      controls[2].update('10001,15000'); await nextTick()
      controls[3].update(['4']); await nextTick()
      controls[4].update(['-1', '0103']); await nextTick()
      controls[5].update(['5']); await nextTick()
      controls[6].update(['7']); await nextTick()
      controls[7].update(['3']); await nextTick()
      controls[8].update(['2']); await nextTick()
      expect(state.value.zhilian_filters).toEqual({
        sl: '10001,15000',
        el: ['4'],
        we: ['-1', '0103'],
        ct: ['5'],
        fs: ['7'],
        cs: ['3'],
        et: ['2'],
      })
      controls[2].update(''); await nextTick()
      expect(state.value.zhilian_filters?.sl).toBeNull()
      expect(state.value).not.toHaveProperty('liepin_filters')
      expect(state.value).not.toHaveProperty('job51_filters')
    } finally {
      renderer.render(null, root)
    }
  })
})
