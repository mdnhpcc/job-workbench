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
  taskProgressProps: [] as Array<Record<string, any>>,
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
  default: defineComponent({
    name: 'TaskProgress',
    props: { task: Object, options: Object, platformConfig: Object },
    setup(props) {
      return () => {
        mocks.taskProgressProps.push({ task: props.task, platformConfig: props.platformConfig })
        return h('div', { class: 'task-progress-stub', 'data-task-id': props.task?.id, 'data-platform': props.task?.platform })
      }
    },
  }),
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
        h(
          'button',
          { ...attrs, disabled: props.disabled || props.loading, onClick: () => emit('click') },
          slots.default?.(),
        )
    },
  })
  return {
    ElAlert,
    ElButton,
    ElCard,
    ElMessage: {
      success: mocks.elSuccess,
      error: mocks.elError,
      info: mocks.elInfo,
    },
  }
})

import CollectionView from './CollectionView.vue'
import collectionViewSource from './CollectionView.vue?raw'
import searchFormSource from '../components/collection/SearchForm.vue?raw'
import advancedSettingsSource from '../components/collection/AdvancedSettings.vue?raw'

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

function mountStub(component: Component) {
  const createApp = createHostRenderer()
  const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
  const app = createApp(component)
  app.provide(ssrContextKey, {})
  app.mount(root)
  activeUnmounts.push(() => app.unmount())
  return root
}

function buildMultiPlatformConfig() {
  const liepinCities = Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`城市${i + 1}`, String(100 + i)]))
  return {
    mode: 'explicit_local_chrome',
    real_boss_authorized: false,
    cities: { 广州: '101280100', 深圳: '101280600' },
    options: {
      accepted_types: [{ value: 'full_time', label: '全职' }],
      salary_band: [],
      experience: [],
      education: [],
      company_size: [],
    },
    local_salary_filter: { min_k: 12, max_k: 25 },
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
          max_batches_per_combo: 5,
          delay_multiplier: 1.5,
          daily_list_limit: 60,
          daily_detail_limit: 150,
          refresh_existing_jobs: false,
          refresh_encounter_interval: 5,
          skip_headhunter: false,
          skip_daily_or_hourly: false,
          skip_inactive_hr: false,
        },
        limits: {
          max_batches_per_combo: { min: 1, max: 10 },
          delay_multiplier: { min: 1, max: 5 },
          daily_list_limit: { min: 1, max: 150 },
          daily_detail_limit: { min: 1, max: 2000 },
          refresh_encounter_interval: { min: 3, max: 20 },
        },
        delay_profile: { list_seconds: [2, 5], detail_seconds: [4, 10] },
      },
      liepin: {
        platform: 'liepin',
        display_name: '猎聘',
        pagination_mode: 'direct_page',
        capabilities: { can_open_source_url: true, can_send_via_connector: false, can_monitor_chat: false },
        cities: liepinCities,
        filters: [
          { key: 'salaryCode', label: '页面年薪档位（猎聘官网年薪筛选，区别于本地月薪筛选）', multi: false, options: [{ value: '', label: '不限' }, { value: '2', label: '10-15万' }] },
          { key: 'workYearCode', label: '工作经验', multi: false, options: [{ value: '', label: '不限' }, { value: '1$3', label: '1-3年' }] },
          { key: 'eduLevel', label: '学历要求', multi: false, options: [{ value: '', label: '不限' }, { value: '040', label: '本科' }] },
          { key: 'sortType', label: '排序方式', multi: false, options: [{ value: '', label: '默认排序' }, { value: '2', label: '最新' }] },
        ],
        defaults: {
          max_batches_per_combo: 2,
          delay_multiplier: 1.0,
          daily_list_limit: 15,
          daily_detail_limit: 40,
          refresh_existing_jobs: false,
          refresh_encounter_interval: 5,
          skip_headhunter: false,
          skip_daily_or_hourly: false,
          skip_inactive_hr: false,
        },
        limits: {
          max_batches_per_combo: { min: 1, max: 5 },
          delay_multiplier: { min: 1, max: 5 },
          daily_list_limit: { min: 1, max: 30 },
          daily_detail_limit: { min: 1, max: 100 },
          refresh_encounter_interval: { min: 3, max: 20 },
        },
        delay_profile: { list_seconds: [20, 35], detail_seconds: [15, 28] },
      },
    },
  }
}

afterEach(() => {
  while (activeUnmounts.length) {
    activeUnmounts.pop()?.()
  }
  mocks.searchFormProps.length = 0
  mocks.advSettingsProps.length = 0
  mocks.taskProgressProps.length = 0
  mocks.latestSearchUpdate = null
  mocks.latestSettingsUpdate = null
  vi.clearAllMocks()
})

describe('T2-3B multi-platform collection UI, drafts, limits, read-only hints, and cooldown banner', () => {
  it('supports pure mode collapse/expand with multi-platform wording', async () => {
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: false, source: 'default_pure', updated_at: '' })
    mocks.getCollectionConfig.mockResolvedValue(buildMultiPlatformConfig())
    mocks.getChromeCdpConfig.mockResolvedValue({ cdp_url: 'http://127.0.0.1:9223', os_family: 'windows', shell_label: 'Windows PowerShell' })
    mocks.currentCollectionTask.mockResolvedValue(null)
    mocks.getRiskCooldown.mockResolvedValue({ active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' })

    const View = await clientTsComponent(CollectionView, collectionViewSource, 'CollectionView.vue')
    const root = mountStub(View)
    await flush()

    const collapsedText = collectText(root)
    expect(collapsedText).toContain('当前为纯净通用模式，自动采集（BOSS 直聘 / 猎聘 / 前程无忧 / 智联招聘）已默认折叠')
    const expandBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('展开自动采集'))[0]
    expect(expandBtn).toBeDefined()
    expandBtn.props.onClick()
    await flush()

    expect(collectText(root)).toContain('收起自动采集')
    expect(findAll(root, n => n.props.role === 'tab')).toHaveLength(2)
  })

  it('switches between BOSS and Liepin with isolated drafts, tasks, activity event sync, and payload normalization', async () => {
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: true, source: 'explicit', updated_at: '' })
    mocks.getCollectionConfig.mockResolvedValue(buildMultiPlatformConfig())
    mocks.getChromeCdpConfig.mockResolvedValue({ cdp_url: 'http://127.0.0.1:9223', os_family: 'windows', shell_label: 'Windows PowerShell' })

    const bossTask = {
      id: 'boss-task-1',
      platform: 'boss',
      fixture_id: 'local-basic',
      status: 'completed',
      stop_reason: 'batch_limit_end_unknown',
      search: { filter_version: 2, keywords: ['Go'], cities: ['广州'], salary_band: null, accepted_types: [], experience: [], education: [], company_size: [], connector_mode: 'chrome', cdp_url: 'http://127.0.0.1:9223' },
      settings: { max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150 },
      counts: {},
      progress: { combinations: [], completed_batches: 5, total_batches: 5, quota_date: '2026-12-26', list_used: 5, detail_used: 10 },
      created_at: '',
      updated_at: '',
    }
    mocks.currentCollectionTask.mockImplementation(async (platform?: string) => (platform === 'liepin' ? null : bossTask))
    mocks.collectionResultSummaries.mockResolvedValue([])
    mocks.getRiskCooldown.mockImplementation(async (platform?: string) =>
      platform === 'liepin'
        ? { active: true, remaining_seconds: 540, remaining_minutes: 9, module: 'collection', reason_code: 'liepin_login_wall_consecutive', triggered_at: '', expires_at: '', message: '猎聘冷却中' }
        : { active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' },
    )
    mocks.clearRiskCooldown.mockResolvedValue({ active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' })
    mocks.createCollectionTask.mockImplementation(async (search: any, settings: any, fixture_id: string, platform?: string) => ({
      id: `${platform ?? 'boss'}-created`,
      platform: platform ?? 'boss',
      fixture_id: fixture_id ?? 'local-basic',
      status: 'pending',
      stop_reason: '',
      search,
      settings,
      counts: {},
      progress: { combinations: [], completed_batches: 0, total_batches: 2, quota_date: '2026-12-26', list_used: 0, detail_used: 0 },
      created_at: '',
      updated_at: '',
    }))

    const View = await clientTsComponent(CollectionView, collectionViewSource, 'CollectionView.vue')
    const root = mountStub(View)
    await flush()

    // Initial BOSS state
    expect(mocks.searchFormProps.at(-1)?.platform).toBe('boss')
    expect(mocks.taskProgressProps.at(-1)?.task?.id).toBe('boss-task-1')

    // User edits BOSS draft
    mocks.latestSearchUpdate?.({
      ...mocks.searchFormProps.at(-1)!.modelValue,
      keywords: ['Rust'],
    })
    await flush()

    // Switch to Liepin
    const liepinTab = findAll(root, n => n.props.role === 'tab' && collectText(n).includes('猎聘'))[0]
    liepinTab.props.onClick()
    await flush()

    expect(mocks.notifyActivityPlatformChanged).toHaveBeenCalledWith('liepin')
    expect(mocks.currentCollectionTask).toHaveBeenCalledWith('liepin')
    expect(mocks.searchFormProps.at(-1)?.platform).toBe('liepin')
    expect(mocks.searchFormProps.at(-1)?.cities).toHaveLength(40)
    expect(mocks.searchFormProps.at(-1)?.platformFilters).toHaveLength(4)
    expect(mocks.advSettingsProps.at(-1)?.limits).toMatchObject({
      max_batches_per_combo: { min: 1, max: 5 },
      daily_list_limit: { min: 1, max: 30 },
      daily_detail_limit: { min: 1, max: 100 },
    })
    expect(mocks.advSettingsProps.at(-1)?.modelValue).toMatchObject({
      max_batches_per_combo: 2,
      daily_list_limit: 15,
      daily_detail_limit: 40,
    })

    // Read-only notice and Liepin CDP URL guide
    const lpText = collectText(root)
    expect(lpText).toContain('猎聘为只读采集')
    expect(lpText).toContain('https://www.liepin.com')
    // Task progress from BOSS must NOT bleed into Liepin
    expect(findAll(root, n => String(n.props.class ?? '').includes('task-progress-stub'))).toHaveLength(0)

    // In-card cooldown fallback banner appears and supports one-click clear
    const cooldownAlert = findAll(root, n => String(n.props.class ?? '').includes('card-cooldown-alert'))[0]
    expect(cooldownAlert).toBeDefined()
    expect(cooldownAlert.props['data-title']).toContain('猎聘账号风控冷却中')
    expect(cooldownAlert.props['data-title']).toContain('连续触发登录墙')
    const clearBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('解除冷却'))[0]
    clearBtn.props.onClick()
    await flush()
    expect(mocks.clearRiskCooldown).toHaveBeenCalledWith('liepin')
    expect(mocks.notifyBossActivityChanged).toHaveBeenCalled()
    expect(findAll(root, n => String(n.props.class ?? '').includes('card-cooldown-alert'))).toHaveLength(0)

    // User fills Liepin draft (with null filter values) and creates a Liepin task
    mocks.latestSearchUpdate?.({
      ...mocks.searchFormProps.at(-1)!.modelValue,
      keywords: ['Python'],
      cities: ['城市1'],
      liepin_filters: { salaryCode: '2', workYearCode: null, eduLevel: '040', sortType: null },
    })
    await flush()
    const createBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('创建本地任务'))[0]
    createBtn.props.onClick()
    await flush()

    expect(mocks.createCollectionTask).toHaveBeenCalledWith(
      expect.objectContaining({
        keywords: ['Python'],
        cities: ['城市1'],
        salary_band: null,
        accepted_types: [],
        experience: [],
        education: [],
        company_size: [],
        liepin_filters: { salaryCode: '2', workYearCode: '', eduLevel: '040', sortType: '' },
      }),
      expect.objectContaining({ max_batches_per_combo: 2, daily_list_limit: 15, daily_detail_limit: 40 }),
      'local-basic',
      'liepin',
    )

    // Switch back to BOSS -> draft ('Rust') and BOSS task ('boss-task-1') are preserved untouched
    const bossTab = findAll(root, n => n.props.role === 'tab' && collectText(n).includes('BOSS直聘'))[0]
    bossTab.props.onClick()
    await flush()
    expect(mocks.notifyActivityPlatformChanged).toHaveBeenCalledWith('boss')
    expect(mocks.searchFormProps.at(-1)?.modelValue?.keywords).toEqual(['Rust'])
    expect(mocks.taskProgressProps.at(-1)?.task?.id).toBe('boss-task-1')
  })

  it('SearchForm and AdvancedSettings adapt cleanly for Liepin (hidden inactive HR switch, dynamic limits, null normalization)', () => {
    expect(searchFormSource).toContain('platformFilters')
    expect(searchFormSource).toContain('互不冲突')
    expect(searchFormSource).toContain("typeof value === 'string' && value.trim() ? value.trim() : null")
    expect(advancedSettingsSource).toContain('v-if="isBoss" label="跳过长期不活跃岗位"')
    expect(advancedSettingsSource).toContain('<p v-if="isBoss"><b>跳过长期不活跃岗位</b>')
    expect(advancedSettingsSource).toContain('dailyListMax')
    expect(advancedSettingsSource).toContain('dailyDetailMax')
    expect(advancedSettingsSource).toContain('maxBatchesMax')
  })
})
