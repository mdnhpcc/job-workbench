import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, nextTick, ssrContextKey } from 'vue'
import type { Component } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'

const mocks = vi.hoisted(() => ({
  getCollectionConfig: vi.fn(),
  currentCollectionTask: vi.fn(),
  collectionResultSummaries: vi.fn(),
  createCollectionTask: vi.fn(),
  collectionJobDetail: vi.fn(),
  collectionTask: vi.fn(),
  continueCollectionTask: vi.fn(),
  pauseCollectionTask: vi.fn(),
  runCollectionTask: vi.fn(),
  getChromeCdpConfig: vi.fn(),
  getWorkspaceMode: vi.fn(),
  getRiskCooldown: vi.fn(),
  clearRiskCooldown: vi.fn(),
  notifyActivityPlatformChanged: vi.fn(),
  notifyBossActivityChanged: vi.fn(),
  elSuccess: vi.fn(),
  elError: vi.fn(),
  elInfo: vi.fn(),
  searchFormProps: [] as Array<Record<string, any>>,
  advSettingsProps: [] as Array<Record<string, any>>,
  latestSearchUpdate: null as null | ((v: any) => void),
  latestSettingsUpdate: null as null | ((v: any) => void),
}))

vi.mock('vue-router', () => ({
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('../api/collection', () => ({
  getCollectionConfig: mocks.getCollectionConfig,
  currentCollectionTask: mocks.currentCollectionTask,
  collectionResultSummaries: mocks.collectionResultSummaries,
  createCollectionTask: mocks.createCollectionTask,
  collectionJobDetail: mocks.collectionJobDetail,
  collectionTask: mocks.collectionTask,
  continueCollectionTask: mocks.continueCollectionTask,
  pauseCollectionTask: mocks.pauseCollectionTask,
  runCollectionTask: mocks.runCollectionTask,
}))

vi.mock('../api/settings', () => ({
  BOSS_ACTIVITY_EVENT: 'job-workbench:boss-activity-changed',
  ACTIVITY_PLATFORM_CHANGE_EVENT: 'job-workbench:activity-platform-changed',
  WORKSPACE_MODE_EVENT: 'job-workbench:workspace-mode-changed',
  getChromeCdpConfig: mocks.getChromeCdpConfig,
  getWorkspaceMode: mocks.getWorkspaceMode,
  getRiskCooldown: mocks.getRiskCooldown,
  clearRiskCooldown: mocks.clearRiskCooldown,
  notifyActivityPlatformChanged: mocks.notifyActivityPlatformChanged,
  notifyBossActivityChanged: mocks.notifyBossActivityChanged,
}))

vi.mock('../components/collection/SearchForm.vue', () => ({
  default: defineComponent({
    name: 'SearchForm',
    props: {
      modelValue: Object,
      cities: Array,
      options: Object,
      platform: String,
      platformFilters: Array,
    },
    emits: ['update:modelValue'],
    setup(props, { emit }) {
      mocks.latestSearchUpdate = v => emit('update:modelValue', v)
      return () => {
        mocks.searchFormProps.push({
          modelValue: props.modelValue,
          cities: props.cities,
          platform: props.platform,
          platformFilters: props.platformFilters,
        })
        return h('div', { class: 'search-form-stub', 'data-platform': props.platform })
      }
    },
  }),
}))

vi.mock('../components/collection/AdvancedSettings.vue', () => ({
  default: defineComponent({
    name: 'AdvancedSettings',
    props: {
      modelValue: Object,
      search: Object,
      platform: String,
      limits: Object,
    },
    emits: ['update:modelValue', 'update:search'],
    setup(props, { emit }) {
      mocks.latestSettingsUpdate = v => emit('update:modelValue', v)
      return () => {
        mocks.advSettingsProps.push({
          modelValue: props.modelValue,
          platform: props.platform,
          limits: props.limits,
        })
        return h('div', { class: 'adv-settings-stub', 'data-platform': props.platform })
      }
    },
  }),
}))

vi.mock('../components/collection/TaskProgress.vue', () => ({
  default: defineComponent({ name: 'TaskProgress', setup: () => () => h('div', { class: 'task-progress-stub' }) }),
}))

vi.mock('../components/collection/CollectionResults.vue', () => ({
  default: defineComponent({ name: 'CollectionResults', setup: () => () => h('div', { class: 'results-stub' }) }),
}))

vi.mock('../components/collection/JobDetailDialog.vue', () => ({
  default: defineComponent({ name: 'JobDetailDialog', setup: () => () => h('div', { class: 'detail-dialog-stub' }) }),
}))

vi.mock('element-plus', () => {
  const ElCard = defineComponent({
    setup(_props, { slots, attrs }) {
      return () => h('div', { ...attrs, class: ['el-card-stub', attrs.class] }, [slots.header?.(), slots.default?.()])
    },
  })
  const ElAlert = defineComponent({
    props: { title: String, type: String, closable: Boolean },
    setup(props, { slots, attrs }) {
      return () =>
        h('div', { ...attrs, class: ['el-alert-stub', attrs.class], 'data-type': props.type, 'data-title': props.title ?? '' }, [
          props.title ? h('span', { class: 'alert-title' }, props.title) : null,
          slots.default?.(),
        ])
    },
  })
  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, disabled: Boolean, loading: Boolean },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h('button', { ...attrs, disabled: props.disabled || props.loading, onClick: () => emit('click') }, slots.default?.())
    },
  })
  const ElTag = defineComponent({
    props: { type: String, effect: String, size: String },
    setup(_props, { slots, attrs }) {
      return () => h('span', { ...attrs, class: ['el-tag-stub', attrs.class] }, slots.default?.())
    },
  })
  const ElCheckbox = defineComponent({
    props: { modelValue: Boolean, disabled: Boolean },
    setup(_props, { slots, attrs }) {
      return () => h('label', { ...attrs, class: 'el-checkbox-stub' }, slots.default?.())
    },
  })
  const ElPopconfirm = defineComponent({
    setup(_props, { slots }) {
      return () => h('div', slots.reference?.())
    },
  })
  return {
    ElAlert,
    ElButton,
    ElCard,
    ElCheckbox,
    ElPopconfirm,
    ElTag,
    ElMessage: {
      success: mocks.elSuccess,
      error: mocks.elError,
      info: mocks.elInfo,
    },
  }
})

import CollectionView from './CollectionView.vue'
import collectionViewSource from './CollectionView.vue?raw'
import BoardJobCard from '../components/board/BoardJobCard.vue'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'

interface VNodeStub {
  kind: 'element' | 'text' | 'comment'
  tag?: string
  text?: string
  props: Record<string, any>
  children: VNodeStub[]
  parent: VNodeStub | null
}

function createHostRenderer() {
  return createRenderer<VNodeStub, VNodeStub>({
    patchProp(el, key, _prev, next) {
      el.props[key] = next
    },
    insert(child, parent, anchor) {
      if (child.parent) {
        const oldIdx = child.parent.children.indexOf(child)
        if (oldIdx >= 0) child.parent.children.splice(oldIdx, 1)
      }
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove(child) {
      if (!child.parent) return
      const idx = child.parent.children.indexOf(child)
      if (idx >= 0) child.parent.children.splice(idx, 1)
      child.parent = null
    },
    createElement: tag => ({ kind: 'element', tag, props: {}, children: [], parent: null }),
    createText: text => ({ kind: 'text', text, props: {}, children: [], parent: null }),
    createComment: text => ({ kind: 'comment', text, props: {}, children: [], parent: null }),
    setText: (node, text) => { node.text = text },
    setElementText: (node, text) => { node.children = [{ kind: 'text', text, props: {}, children: [], parent: node }] },
    parentNode: node => node.parent,
    nextSibling: node => {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? (node.parent.children[idx + 1] ?? null) : null
    },
  }).createApp
}

async function clientTsComponent(component: Component, source: string, filename: string): Promise<Component> {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] },
  })
  expect(errors).toEqual([])
  const stripped = await transformWithEsbuild(code, `${filename}.ts`, { loader: 'ts' })
  return { ...component, render: new Function('Vue', stripped.code)(Vue) }
}

function collectText(node: VNodeStub): string {
  if (node.kind === 'text') return node.text ?? ''
  if (node.kind === 'comment') return ''
  return node.children.map(collectText).join('')
}

function findAll(node: VNodeStub, predicate: (n: VNodeStub) => boolean): VNodeStub[] {
  const hits = predicate(node) ? [node] : []
  return [...hits, ...node.children.flatMap(child => findAll(child, predicate))]
}

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await Promise.resolve()
    await nextTick()
  }
}

const activeUnmounts: Array<() => void> = []

function mountStub(component: Component, props: Record<string, unknown> = {}) {
  const createApp = createHostRenderer()
  const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
  const app = createApp(component, props)
  app.provide(ssrContextKey, {})
  app.mount(root)
  activeUnmounts.push(() => app.unmount())
  return root
}

function buildFourPlatformConfig() {
  const makeCities = (count: number) =>
    Object.fromEntries(Array.from({ length: count }, (_, i) => [`城${i + 1}`, String(1000 + i)]))
  return {
    mode: 'explicit_local_chrome',
    real_boss_authorized: false,
    cities: { 广州: '101280100', 深圳: '101280600' },
    options: { accepted_types: [], salary_band: [], experience: [], education: [], company_size: [] },
    local_salary_filter: { min_k: null, max_k: null },
    defaults: {
      max_batches_per_combo: 5,
      delay_multiplier: 1.5,
      daily_list_limit: 60,
      daily_detail_limit: 150,
      refresh_existing_jobs: false,
      refresh_encounter_interval: 5,
      skip_headhunter: false,
      skip_daily_or_hourly: false,
      skip_inactive_hr: false,
      filter_irrelevant_titles: false,
    },
    platforms: {
      boss: {
        platform: 'boss',
        display_name: 'BOSS直聘',
        pagination_mode: 'scroll_load',
        capabilities: { can_open_source_url: true, can_send_via_connector: true, can_monitor_chat: true },
        cities: { 广州: '101280100', 深圳: '101280600' },
        filters: [],
        defaults: {
          max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150,
          refresh_existing_jobs: false, refresh_encounter_interval: 5,
          skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false, filter_irrelevant_titles: false,
        },
        limits: { max_batches_per_combo: { min: 1, max: 10 }, daily_list_limit: { min: 1, max: 150 }, daily_detail_limit: { min: 1, max: 2000 } },
        delay_profile: { list_seconds: [2, 5], detail_seconds: [4, 10] },
      },
      liepin: {
        platform: 'liepin',
        display_name: '猎聘',
        pagination_mode: 'direct_page',
        capabilities: { can_open_source_url: true, can_send_via_connector: false, can_monitor_chat: false },
        cities: makeCities(65),
        filters: [],
        defaults: {
          max_batches_per_combo: 3, delay_multiplier: 1.0, daily_list_limit: 20, daily_detail_limit: 100,
          refresh_existing_jobs: false, refresh_encounter_interval: 5,
          skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false, filter_irrelevant_titles: false,
        },
        limits: { max_batches_per_combo: { min: 1, max: 10 }, daily_list_limit: { min: 1, max: 100 }, daily_detail_limit: { min: 1, max: 500 } },
        delay_profile: { list_seconds: [20, 35], detail_seconds: [15, 28] },
      },
      '51job': {
        platform: '51job',
        display_name: '前程无忧',
        pagination_mode: 'direct_page',
        capabilities: { can_open_source_url: true, can_send_via_connector: false, can_monitor_chat: false },
        cities: { 北京: '010000', 上海: '020000', 广州: '030200', ...makeCities(157) },
        filters: [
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
          { key: 'workYear', label: '工作年限（多选）', multi: true, options: [{ value: '02', label: '1-3年' }] },
          { key: 'degree', label: '学历要求（多选）', multi: true, options: [{ value: '04', label: '本科' }] },
          { key: 'jobType', label: '工作类型（多选）', multi: true, options: [{ value: '01', label: '全职' }] },
          { key: 'companyType', label: '公司性质（多选）', multi: true, options: [{ value: '05', label: '民营' }] },
          { key: 'companySize', label: '公司规模（多选）', multi: true, options: [{ value: '03', label: '150-500人' }] },
        ],
        defaults: {
          max_batches_per_combo: 3, delay_multiplier: 1.0, daily_list_limit: 20, daily_detail_limit: 120,
          refresh_existing_jobs: false, refresh_encounter_interval: 5,
          skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false, filter_irrelevant_titles: false,
        },
        limits: { max_batches_per_combo: { min: 1, max: 10 }, daily_list_limit: { min: 1, max: 50 }, daily_detail_limit: { min: 1, max: 500 } },
        delay_profile: { list_seconds: [2, 3], detail_seconds: [0, 0] },
      },
      zhilian: {
        platform: 'zhilian',
        display_name: '智联招聘',
        pagination_mode: 'direct_page',
        capabilities: { can_open_source_url: true, can_send_via_connector: false, can_monitor_chat: false },
        cities: { 北京: '530', 上海: '538', 广州: '763', ...makeCities(249) },
        filters: [
          { key: 'sl', label: '薪资范围（智联官网筛选）', multi: false, options: [{ value: '', label: '不限' }, { value: '10001,15000', label: '10K-15K' }] },
          { key: 'el', label: '学历要求（多选）', multi: true, options: [{ value: '4', label: '本科' }] },
          { key: 'we', label: '工作经验（多选）', multi: true, options: [{ value: '-1', label: '经验不限' }, { value: '0103', label: '1-3年' }] },
          { key: 'ct', label: '公司性质（多选）', multi: true, options: [{ value: '5', label: '民营' }] },
          { key: 'fs', label: '融资阶段（多选）', multi: true, options: [{ value: '7', label: '已上市' }] },
          { key: 'cs', label: '公司人数（多选）', multi: true, options: [{ value: '3', label: '100-299人' }] },
          { key: 'et', label: '工作性质（多选）', multi: true, options: [{ value: '2', label: '全职' }] },
        ],
        defaults: {
          max_batches_per_combo: 3, delay_multiplier: 1.0, daily_list_limit: 20, daily_detail_limit: 100,
          refresh_existing_jobs: false, refresh_encounter_interval: 5,
          skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false, filter_irrelevant_titles: false,
        },
        limits: { max_batches_per_combo: { min: 1, max: 10 }, daily_list_limit: { min: 1, max: 100 }, daily_detail_limit: { min: 1, max: 500 } },
        delay_profile: { list_seconds: [15, 30], detail_seconds: [10, 22] },
      },
    },
  }
}

afterEach(() => {
  while (activeUnmounts.length) activeUnmounts.pop()?.()
  mocks.searchFormProps.length = 0
  mocks.advSettingsProps.length = 0
  mocks.latestSearchUpdate = null
  mocks.latestSettingsUpdate = null
  vi.clearAllMocks()
})

describe('T2-5C four-platform CollectionView and BoardJobCard badges', () => {
  it('renders 4 platform tabs, dynamic liepin copy, 51job/zhilian guides, clean payloads, and zhilian cooldown clear', async () => {
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: true, source: 'explicit', updated_at: '' })
    mocks.getCollectionConfig.mockResolvedValue(buildFourPlatformConfig())
    mocks.getChromeCdpConfig.mockResolvedValue({ cdp_url: 'http://127.0.0.1:9223', os_family: 'windows', shell_label: 'Windows PowerShell' })
    mocks.currentCollectionTask.mockResolvedValue(null)
    mocks.collectionResultSummaries.mockResolvedValue([])
    mocks.getRiskCooldown.mockImplementation(async (platform?: string) =>
      platform === 'zhilian'
        ? { active: true, remaining_seconds: 600, remaining_minutes: 10, module: 'collection', reason_code: 'safety_login_required', triggered_at: '', expires_at: '', message: '智联冷却' }
        : { active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' },
    )
    mocks.clearRiskCooldown.mockResolvedValue({ active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' })
    mocks.createCollectionTask.mockImplementation(async (search: any, settings: any, fixture_id: string, platform?: string) => ({
      id: `${platform ?? 'boss'}-task`,
      platform: platform ?? 'boss',
      fixture_id,
      status: 'pending',
      stop_reason: '',
      search,
      settings,
      counts: {},
      progress: { combinations: [], completed_batches: 0, total_batches: 3, quota_date: '2026-12-27', list_used: 0, detail_used: 0 },
      created_at: '',
      updated_at: '',
    }))

    const View = await clientTsComponent(CollectionView, collectionViewSource, 'CollectionView.vue')
    const root = mountStub(View)
    await flush()

    const tabs = findAll(root, n => n.props.role === 'tab')
    expect(tabs).toHaveLength(4)

    // Liepin dynamic copy (65 cities, 1-10 batches, default 3)
    const liepinTab = tabs.find(t => collectText(t).includes('猎聘'))!
    liepinTab.props.onClick()
    await flush()
    const lpText = collectText(root)
    expect(lpText).toContain('内置 65 城')
    expect(lpText).toContain('每次任务最多 1–10 批，默认 3 批')

    // 51job tab: clean snapshot without liepin_filters, filter_irrelevant_titles default false, foreground tab guide
    const job51Tab = findAll(root, n => n.props.role === 'tab').find(t => collectText(t).includes('前程无忧'))!
    job51Tab.props.onClick()
    await flush()
    const j51Text = collectText(root)
    expect(j51Text).toContain('搜索条件（前程无忧只读自动采集）')
    expect(j51Text).toContain('前程无忧为只读采集')
    expect(j51Text).toContain('内置 160 城')
    expect(j51Text).toContain('6 项官网筛选条件')
    expect(j51Text).toContain('https://we.51job.com')
    expect(j51Text).toContain('前台标签页')
    expect(j51Text).not.toContain('过滤标题不相关岗位')
    expect(mocks.searchFormProps.at(-1)?.platformFilters).toHaveLength(6)
    expect(mocks.searchFormProps.at(-1)?.modelValue).not.toHaveProperty('liepin_filters')
    expect(mocks.searchFormProps.at(-1)?.modelValue).not.toHaveProperty('zhilian_filters')
    expect(mocks.advSettingsProps.at(-1)?.modelValue?.filter_irrelevant_titles).toBe(false)

    mocks.latestSearchUpdate?.({
      ...mocks.searchFormProps.at(-1)!.modelValue,
      keywords: ['Python'],
      cities: ['广州'],
      job51_filters: {
        salary: ['201', '07'],
        workYear: ['02'],
        degree: ['04'],
        jobType: ['01'],
        companyType: ['05'],
        companySize: ['03'],
      },
    })
    mocks.latestSettingsUpdate?.({
      ...mocks.advSettingsProps.at(-1)!.modelValue,
      filter_irrelevant_titles: false,
    })
    await flush()

    findAll(root, n => n.tag === 'button' && collectText(n).includes('创建本地任务'))[0].props.onClick()
    await flush()
    const [j51Search, j51Settings, , j51Platform] = mocks.createCollectionTask.mock.calls.at(-1)!
    expect(j51Platform).toBe('51job')
    expect(j51Search).not.toHaveProperty('liepin_filters')
    expect(j51Search).not.toHaveProperty('zhilian_filters')
    expect(j51Search.job51_filters).toEqual({
      salary: ['201', '07'],
      workYear: ['02'],
      degree: ['04'],
      jobType: ['01'],
      companyType: ['05'],
      companySize: ['03'],
    })
    expect(j51Settings.filter_irrelevant_titles).toBe(false)

    // Switch to Zhilian: cooldown banner + clear + clean payload with zhilian_filters and without other platforms' filters
    const zhilianTab = findAll(root, n => n.props.role === 'tab').find(t => collectText(t).includes('智联招聘'))!
    zhilianTab.props.onClick()
    await flush()
    const zlText = collectText(root)
    expect(zlText).toContain('搜索条件（智联招聘只读自动采集）')
    expect(zlText).toContain('智联招聘为只读采集')
    expect(zlText).toContain('内置 252 城，不支持「全国」')
    expect(zlText).toContain('7 项官网筛选条件')
    expect(zlText).toContain('https://www.zhaopin.com')
    expect(mocks.searchFormProps.at(-1)?.platformFilters).toHaveLength(7)
    expect(mocks.searchFormProps.at(-1)?.modelValue).not.toHaveProperty('liepin_filters')
    expect(mocks.searchFormProps.at(-1)?.modelValue).not.toHaveProperty('job51_filters')

    const cooldownAlert = findAll(root, n => String(n.props.class ?? '').includes('card-cooldown-alert'))[0]
    expect(cooldownAlert?.props['data-title']).toContain('智联招聘账号风控冷却中')
    expect(cooldownAlert?.props['data-title']).toContain('智联招聘登录失效')
    findAll(root, n => n.tag === 'button' && collectText(n).includes('解除冷却'))[0].props.onClick()
    await flush()
    expect(mocks.clearRiskCooldown).toHaveBeenCalledWith('zhilian')
    expect(mocks.elSuccess).toHaveBeenCalledWith('已解除智联招聘风控冷却')

    mocks.latestSearchUpdate?.({
      ...mocks.searchFormProps.at(-1)!.modelValue,
      keywords: ['Python'],
      cities: ['北京'],
      zhilian_filters: {
        sl: '10001,15000',
        el: ['4'],
        we: ['-1', '0103'],
        ct: ['5'],
        fs: ['7'],
        cs: ['3'],
        et: ['2'],
      },
    })
    await flush()
    findAll(root, n => n.tag === 'button' && collectText(n).includes('创建本地任务'))[0].props.onClick()
    await flush()
    const [zlSearch, zlSettings, , zlPlatform] = mocks.createCollectionTask.mock.calls.at(-1)!
    expect(zlPlatform).toBe('zhilian')
    expect(zlSearch).not.toHaveProperty('liepin_filters')
    expect(zlSearch).not.toHaveProperty('job51_filters')
    expect(zlSearch.zhilian_filters).toEqual({
      sl: '10001,15000',
      el: ['4'],
      we: ['-1', '0103'],
      ct: ['5'],
      fs: ['7'],
      cs: ['3'],
      et: ['2'],
    })
    expect(zlSettings).not.toHaveProperty('filter_irrelevant_titles')
  })

  it('forces filter_irrelevant_titles=false for new 51job tasks even when hydrating a legacy task with true', async () => {
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: true, source: 'explicit', updated_at: '' })
    mocks.getCollectionConfig.mockResolvedValue(buildFourPlatformConfig())
    mocks.getChromeCdpConfig.mockResolvedValue({ cdp_url: 'http://127.0.0.1:9223', os_family: 'windows', shell_label: 'Windows PowerShell' })
    mocks.collectionResultSummaries.mockResolvedValue([])
    mocks.getRiskCooldown.mockResolvedValue({ active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' })
    mocks.currentCollectionTask.mockImplementation(async (platform?: string) => {
      if (platform !== '51job') return null
      return {
        id: 'legacy-51job-task',
        platform: '51job',
        fixture_id: 'local-basic',
        status: 'completed',
        stop_reason: 'confirmed_site_end',
        search: {
          filter_version: 2,
          keywords: ['Python'],
          cities: ['广州'],
          salary_band: null,
          accepted_types: [],
          experience: [],
          education: [],
          company_size: [],
          job51_filters: {
            salary: ['07'],
            workYear: [],
            degree: [],
            jobType: [],
            companyType: [],
            companySize: [],
          },
          connector_mode: 'chrome',
          cdp_url: 'http://127.0.0.1:9223',
        },
        settings: {
          max_batches_per_combo: 3,
          delay_multiplier: 1.0,
          daily_list_limit: 20,
          daily_detail_limit: 120,
          refresh_existing_jobs: false,
          refresh_encounter_interval: 5,
          skip_headhunter: false,
          skip_daily_or_hourly: false,
          skip_inactive_hr: false,
          filter_irrelevant_titles: true,
        },
        counts: {},
        progress: { combinations: [], completed_batches: 1, total_batches: 1, quota_date: '2026-12-27', list_used: 1, detail_used: 2 },
        created_at: '',
        updated_at: '',
      }
    })
    mocks.createCollectionTask.mockImplementation(async (search: any, settings: any, fixture_id: string, platform?: string) => ({
      id: 'new-51job-task',
      platform: platform ?? '51job',
      fixture_id,
      status: 'pending',
      stop_reason: '',
      search,
      settings,
      counts: {},
      progress: { combinations: [], completed_batches: 0, total_batches: 1, quota_date: '2026-12-28', list_used: 0, detail_used: 0 },
      created_at: '',
      updated_at: '',
    }))

    const View = await clientTsComponent(CollectionView, collectionViewSource, 'CollectionView.vue')
    const root = mountStub(View)
    await flush()

    const job51Tab = findAll(root, n => n.props.role === 'tab').find(t => collectText(t).includes('前程无忧'))!
    job51Tab.props.onClick()
    await flush()

    expect(mocks.advSettingsProps.at(-1)?.modelValue?.filter_irrelevant_titles).toBe(false)

    findAll(root, n => n.tag === 'button' && collectText(n).includes('创建本地任务'))[0].props.onClick()
    await flush()
    const [, submittedSettings, , submittedPlatform] = mocks.createCollectionTask.mock.calls.at(-1)!
    expect(submittedPlatform).toBe('51job')
    expect(submittedSettings.filter_irrelevant_titles).toBe(false)
  })

  it.each([
    ['liepin', 'auto', '猎聘', 'source-badge--liepin'],
    ['51job', 'auto', '前程无忧', 'source-badge--51job'],
    ['zhilian', 'auto', '智联招聘', 'source-badge--zhilian'],
    ['boss', 'manual', '手动粘贴 · BOSS直聘', 'source-badge--manual'],
  ] as const)('BoardJobCard renders platform badge class %s and isolates read-only actions', async (platform, ingestMode, label, badgeClass) => {
    const Card = await clientTsComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')
    const item = {
      job_id: 42,
      review_item_id: 1,
      platform,
      ingest_mode: ingestMode,
      title: 'Python 后端',
      company: '虚构公司',
      city: '广州',
      salary: '15-20K',
      detail_url: 'https://jobs.51job.com/all/15400001.html',
      capabilities: {
        can_open_source_url: true,
        can_send_via_connector: false,
        can_monitor_chat: false,
      },
      review: {
        decision_type: 'full',
        base_score: 80,
        primary_reason: '匹配',
        role_summary: '后端研发',
      },
      projection: {
        decision_type: 'full',
        base_score: 80,
        total_adjustment: 0,
        final_score: 80,
        excluded_by_bottom_line: false,
      },
      followup: {
        status: 'pending_contact',
        version_seq: 1,
        status_updated_at: '',
      },
    }
    const root = mountStub(Card, {
      item,
      status: 'pending_contact',
      threshold: 70,
      focused: false,
      selected: false,
      approved: false,
      changingFollowup: false,
      blacklisting: false,
      hrReplies: [],
      bossConnectorEnabled: true,
    })
    await flush()

    const badge = findAll(root, n => String(n.props.class ?? '').includes('source-badge'))[0]
    expect(badge).toBeDefined()
    expect(String(badge.props.class)).toContain(badgeClass)
    expect(collectText(badge)).toContain(label)
    expect(collectText(root)).not.toContain('加入批量招呼发送名单')
    expect(collectText(root)).not.toContain('审核并确认发送')
    expect(collectText(root)).toContain('标记已投递')
    expect(collectText(root)).toContain('原岗位页面')
  })
})
