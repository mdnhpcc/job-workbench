import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'

const mocks = vi.hoisted(() => ({
  getSendingPolicy: vi.fn(),
  getChatReplies: vi.fn(),
  scanChatReplies: vi.fn(),
  createManualJob: vi.fn(),
  reviewConfig: vi.fn(),
  createReviewBatch: vi.fn(),
  runReviewBatch: vi.fn(),
  routerPush: vi.fn(),
  elSuccess: vi.fn(),
  elWarning: vi.fn(),
  elError: vi.fn(),
  elInfo: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: mocks.routerPush, replace: vi.fn() }),
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('../api/monitoring', () => ({
  getChatReplies: mocks.getChatReplies,
  scanChatReplies: mocks.scanChatReplies,
}))

vi.mock('../api/settings', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/settings')>()
  return {
    ...actual,
    getSendingPolicy: mocks.getSendingPolicy,
    saveJobNote: vi.fn(async () => ({ job_id: 1, note: null })),
  }
})

vi.mock('../api/collection', () => ({
  createManualJob: mocks.createManualJob,
}))

vi.mock('../api/reviews', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/reviews')>()
  return {
    ...actual,
    reviewConfig: mocks.reviewConfig,
    createReviewBatch: mocks.createReviewBatch,
    runReviewBatch: mocks.runReviewBatch,
  }
})

vi.mock('../components/materials/MaterialPanel.vue', () => ({
  default: defineComponent({ name: 'MaterialPanel', setup: () => () => h('div', { class: 'material-panel-stub' }) }),
}))
vi.mock('../components/materials/MockInterviewPanel.vue', () => ({
  default: defineComponent({ name: 'MockInterviewPanel', setup: () => () => h('div', { class: 'interview-panel-stub' }) }),
}))
vi.mock('../components/materials/InterviewArchivePanel.vue', () => ({
  default: defineComponent({ name: 'InterviewArchivePanel', setup: () => () => h('div', { class: 'interview-archive-panel-stub' }) }),
}))
vi.mock('../components/sending/ApprovalPanel.vue', () => ({
  default: defineComponent({ name: 'ApprovalPanel', setup: () => () => h('div', { class: 'approval-panel-stub' }) }),
}))

vi.mock('element-plus', () => {
  const pass = (tag = 'div', cls?: string) =>
    defineComponent({
      props: {
        title: String,
        description: String,
        type: String,
        label: String,
        name: String,
        value: [String, Number, Boolean],
        modelValue: [String, Number, Boolean],
        disabled: Boolean,
        loading: Boolean,
      },
      emits: ['update:modelValue', 'change', 'click'],
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: cls, ...attrs, 'data-label': props.label, 'data-name': props.name }, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            props.label ? h('span', { class: 'stub-label' }, props.label) : null,
            slots.header?.(),
            slots.default?.(),
            slots.footer?.(),
            slots.reference?.(),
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
          {
            ...attrs,
            type: 'button',
            disabled: props.disabled || props.loading,
            onClick: () => {
              if (!props.disabled && !props.loading) emit('click')
            },
          },
          slots.default?.(),
        )
    },
  })
  const ElCheckbox = defineComponent({
    props: { modelValue: Boolean, disabled: Boolean },
    emits: ['change', 'update:modelValue'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'label',
          { ...attrs, class: 'el-checkbox-stub', 'data-disabled': String(Boolean(props.disabled)) },
          [
            h('input', {
              type: 'checkbox',
              checked: Boolean(props.modelValue),
              disabled: props.disabled,
              onChange: () => emit('change', !props.modelValue),
            }),
            slots.default?.(),
          ],
        )
    },
  })
  const ElSelect = defineComponent({
    props: { modelValue: [String, Number] },
    emits: ['update:modelValue'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'select',
          {
            ...attrs,
            value: props.modelValue ?? '',
            onChange: (value: string) => emit('update:modelValue', value),
          },
          slots.default?.(),
        )
    },
  })
  const ElOption = defineComponent({
    props: { label: String, value: [String, Number] },
    setup(props) {
      return () => h('option', { value: props.value }, props.label)
    },
  })
  const ElInput = defineComponent({
    props: { modelValue: String, placeholder: String, type: String },
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () =>
        h(props.type === 'textarea' ? 'textarea' : 'input', {
          ...attrs,
          value: props.modelValue ?? '',
          onInput: (val: string) => emit('update:modelValue', val),
        })
    },
  })
  const ElDialog = defineComponent({
    props: { modelValue: Boolean, title: String },
    emits: ['update:modelValue'],
    setup(props, { slots }) {
      return () =>
        props.modelValue
          ? h('div', { class: 'el-dialog-stub' }, [slots.header?.(), slots.default?.(), slots.footer?.()])
          : null
    },
  })
  const ElDrawer = defineComponent({
    props: { modelValue: Boolean },
    emits: ['update:modelValue'],
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-drawer-stub' }, [slots.header?.(), slots.default?.()]) : null)
    },
  })
  return {
    ElAlert: pass('div', 'el-alert-stub'),
    ElButton,
    ElCard: pass('div', 'el-card-stub'),
    ElCheckbox,
    ElDialog,
    ElDrawer,
    ElEmpty: pass('div', 'el-empty-stub'),
    ElInput,
    ElOption,
    ElPopconfirm: pass('div'),
    ElSelect,
    ElTabPane: pass('div', 'el-tab-pane-stub'),
    ElTabs: pass('div', 'el-tabs-stub'),
    ElTag: pass('span', 'el-tag-stub'),
    ElMessage: {
      success: mocks.elSuccess,
      warning: mocks.elWarning,
      error: mocks.elError,
      info: mocks.elInfo,
    },
  }
})

import BoardJobCard from '../components/board/BoardJobCard.vue'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import JobWorkspaceDrawer from '../components/board/JobWorkspaceDrawer.vue'
import workspaceDrawerSource from '../components/board/JobWorkspaceDrawer.vue?raw'
import BoardToolbar from '../components/board/BoardToolbar.vue'
import boardToolbarSource from '../components/board/BoardToolbar.vue?raw'
import ManualJobPasteDialog from '../components/collection/ManualJobPasteDialog.vue'
import manualPasteSource from '../components/collection/ManualJobPasteDialog.vue?raw'
import { createBoardMonitorController } from '../components/board/boardMonitorController'
import {
  BOARD_PLATFORM_OPTIONS,
  BOARD_STATE_KEY,
  formatBoardEmptyDescription,
  loadInitialBoardState,
  saveBoardViewState,
} from '../components/board/boardHelpers'
import {
  collectTopNGreetingCandidates,
  createBoardTopNController,
  TOP_N_FETCH_PAGE_SIZE,
} from '../components/board/boardTopN'
import { readScreeningPrefs, saveScreeningViewState, SCREENING_STATE_KEY } from '../utils/screeningPrefs'
import type { BoardItem } from '../types/reviews'
import type { Followup } from '../types/sending'
import type { FollowupBoard } from '../api/reviews'

interface TestNode {
  tag?: string
  text?: string
  props: Record<string, any>
  parent?: TestNode
  children: TestNode[]
}

function node(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, children: [] }
}

function remove(child: TestNode) {
  if (!child.parent) return
  const idx = child.parent.children.indexOf(child)
  if (idx >= 0) child.parent.children.splice(idx, 1)
  child.parent = undefined
}

function mount(vnode: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => node(tag),
    createText: text => node(undefined, text),
    createComment: () => node(),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.children = []; target.text = text },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _prev, next) => { target.props[key] = next },
    insert(child, parent, anchor) {
      remove(child)
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      parent.children.splice(idx >= 0 ? idx : parent.children.length, 0, child)
      child.parent = parent
    },
    remove,
  })
  const root = node('root')
  const app = renderer.createApp({ render: () => vnode })
  app.provide(ssrContextKey, {})
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function findNodes(root: TestNode, predicate: (n: TestNode) => boolean): TestNode[] {
  return [...(predicate(root) ? [root] : []), ...root.children.flatMap(child => findNodes(child, predicate))]
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

async function clientTsComponent(component: Component, source: string, filename: string) {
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

function makeJob(overrides: Partial<BoardItem & { followup: Followup }> = {}): BoardItem & { followup: Followup } {
  return {
    job_id: 501,
    review_item_id: 5001,
    job_ref: 'boss-501',
    platform: 'boss',
    ingest_mode: 'connector',
    title: '高级 Python 后端工程师',
    company: '星海科技',
    city: '杭州',
    salary: '25-40K',
    availability: 'active',
    detail_url: 'https://www.zhipin.com/job_detail/501.html',
    reviewed_at: '2026-12-25T10:00:00+08:00',
    latest_resume_id: 'resume_501',
    latest_greeting: { id: 'g_501', text: '您好，期待沟通', review_status: 'ready' },
    capabilities: {
      can_open_source_url: true,
      can_send_via_connector: true,
      can_monitor_chat: true,
    },
    review: { decision_type: 'full', base_score: 88, primary_reason: '高度匹配' },
    projection: {
      base_score: 88,
      benefit_adjustment: 0,
      bonus_adjustment: 0,
      total_adjustment: 0,
      final_score: 88,
      excluded_by_bottom_line: false,
      eligible: true,
      threshold: 75,
    },
    followup: { status: 'pending_contact', version_seq: 3, status_updated_at: null },
    latest_failure: null,
    has_updates: false,
    send_type: null,
    note: null,
    ...overrides,
  }
}

function makeBoard(items: Array<BoardItem & { followup: Followup }>): FollowupBoard {
  return {
    items,
    page: 1,
    page_size: 50,
    total: items.length,
    policy: {
      id: 'pol-1',
      threshold: 75,
      single_day_off_adjustment: -10,
      double_day_off_adjustment: 0,
      alternate_weekends_adjustment: 0,
      full_insurance_housing_fund_adjustment: 0,
      bonus_preference_points: 5,
      bonus_preference_cap: 10,
      aggregation_version: 'v2',
      created_at: '2026-12-25',
    },
  }
}

function makeMemorySessionStorage() {
  const store = new Map<string, string>()
  return {
    store,
    sessionStorage: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => { store.set(key, value) },
      removeItem: (key: string) => { store.delete(key) },
    },
  }
}

afterEach(() => {
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

describe('T1-4C pure mode monitor sleep, card/drawer linkage, platform filter, and screening prefs inheritance', () => {
  it('boardMonitorController stays silent in pure mode and initializes immediately when connector is enabled', async () => {
    mocks.getSendingPolicy.mockResolvedValue({ window_enabled: false, send_windows: [], window_status: { allowed: true, next_window_text: '' } })
    mocks.getChatReplies.mockResolvedValue({ scans_today: 0, daily_scan_limit: 40, auto_enabled: false, interval_minutes: 15, last_scan_at: null, replies_by_job: {} })
    mocks.scanChatReplies.mockResolvedValue({ scans_today: 1, daily_scan_limit: 40, auto_enabled: false, interval_minutes: 15, last_scan_at: '2026-12-25T10:00:00Z', replies_by_job: {} })

    let connectorEnabled = false
    let ctrl!: ReturnType<typeof createBoardMonitorController>
    const Host = defineComponent({
      setup() {
        ctrl = createBoardMonitorController({
          getSendMode: () => 'fixture',
          getConnectorEnabled: () => connectorEnabled,
          clearError: vi.fn(),
          onRefreshBoard: vi.fn(),
          onRefreshCounts: vi.fn(),
        })
        return () => h('div')
      },
    })
    const { unmount } = mount(h(Host))
    try {
      await ctrl.init()
      await ctrl.pollBackgroundState()
      await ctrl.refreshReplies()
      expect(mocks.getSendingPolicy).not.toHaveBeenCalled()
      expect(mocks.getChatReplies).not.toHaveBeenCalled()
      expect(mocks.scanChatReplies).not.toHaveBeenCalled()

      // Switch connector on -> init & refresh work immediately
      connectorEnabled = true
      await ctrl.init()
      expect(mocks.getSendingPolicy).toHaveBeenCalledTimes(1)
      expect(mocks.getChatReplies).toHaveBeenCalledTimes(1)
    } finally {
      ctrl.dispose()
      unmount()
    }
  })

  it('BoardJobCard hides batch-send checkbox & send button in pure mode and shows 标记已投递 only on pending_contact', async () => {
    const CardComp = await clientTsComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')
    const onChangeStatus = vi.fn()

    // Pure mode on pending_contact BOSS job: hides batch-send checkbox & 审核并确认发送, shows 标记已投递
    const purePending = mount(
      h(CardComp, {
        item: makeJob(),
        status: 'pending_contact',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        bossConnectorEnabled: false,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [],
        onChangeStatus,
      }),
    )
    try {
      const text = collectText(purePending.root)
      expect(text).toContain('加入批量定制名单')
      expect(text).not.toContain('加入批量招呼发送名单')
      expect(text).not.toContain('审核并确认发送')
      expect(text).toContain('标记已投递')
      const btn = findNodes(purePending.root, n => n.tag === 'button' && collectText(n).trim() === '标记已投递')[0]
      btn.props.onClick()
      expect(onChangeStatus).toHaveBeenCalledWith(501, 'awaiting_reply', 3, 'resume_501')
    } finally {
      purePending.unmount()
    }

    // Pure mode on awaiting_reply job: neither 审核并确认发送 nor 标记已投递 is rendered
    const pureAwaiting = mount(
      h(CardComp, {
        item: makeJob({ followup: { status: 'awaiting_reply', version_seq: 4, status_updated_at: null } }),
        status: 'awaiting_reply',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        bossConnectorEnabled: false,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [],
      }),
    )
    try {
      const text = collectText(pureAwaiting.root)
      expect(text).not.toContain('审核并确认发送')
      expect(text).not.toContain('标记已投递')
    } finally {
      pureAwaiting.unmount()
    }

    // Connector enabled on non-connector job in awaiting_reply: also hides disabled 审核并确认发送
    const liepinAwaiting = mount(
      h(CardComp, {
        item: makeJob({
          platform: 'liepin',
          capabilities: { can_open_source_url: true, can_send_via_connector: false, can_monitor_chat: false },
          followup: { status: 'awaiting_reply', version_seq: 4, status_updated_at: null },
        }),
        status: 'awaiting_reply',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        bossConnectorEnabled: true,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [],
      }),
    )
    try {
      const text = collectText(liepinAwaiting.root)
      expect(text).not.toContain('审核并确认发送')
      expect(text).not.toContain('标记已投递')
    } finally {
      liepinAwaiting.unmount()
    }
  })

  it('JobWorkspaceDrawer hides approval tab, auto-falls back to materials, and triggers 标记已投递 in pure/non-connector mode', async () => {
    const DrawerComp = await clientTsComponent(JobWorkspaceDrawer, workspaceDrawerSource, 'JobWorkspaceDrawer.vue')
    const onUpdateActiveTab = vi.fn()
    const onChangeStatus = vi.fn()
    const job = makeJob()

    const mounted = mount(
      h(DrawerComp, {
        modelValue: true,
        job,
        activeTab: 'approval',
        bossConnectorEnabled: false,
        changingFollowup: false,
        'onUpdate:activeTab': onUpdateActiveTab,
        onChangeStatus,
      }),
    )
    try {
      await Vue.nextTick()
      expect(onUpdateActiveTab).toHaveBeenCalledWith('materials')
      const panes = findNodes(mounted.root, n => n.props.class === 'el-tab-pane-stub')
      expect(panes.map(p => p.props['data-name'])).toEqual(['materials', 'interview', 'interview_archive'])

      const markBtn = findNodes(mounted.root, n => n.tag === 'button' && collectText(n).trim() === '标记已投递')[0]
      expect(markBtn).toBeDefined()
      markBtn.props.onClick()
      expect(onChangeStatus).toHaveBeenCalledWith(job, 'awaiting_reply')
    } finally {
      mounted.unmount()
    }

    // Connector enabled + connector-capable job shows approval tab and hides 标记已投递
    const connectorMounted = mount(
      h(DrawerComp, {
        modelValue: true,
        job,
        activeTab: 'approval',
        bossConnectorEnabled: true,
        changingFollowup: false,
      }),
    )
    try {
      const panes = findNodes(connectorMounted.root, n => n.props.class === 'el-tab-pane-stub')
      expect(panes.map(p => p.props['data-name'])).toEqual(['materials', 'approval', 'interview', 'interview_archive'])
      expect(findNodes(connectorMounted.root, n => n.tag === 'button' && collectText(n).trim() === '标记已投递')).toHaveLength(0)
    } finally {
      connectorMounted.unmount()
    }
  })

  it('persists board platform filter, renders platform selector in BoardToolbar, and links platform into Top-N & stale guard', async () => {
    const { sessionStorage, store } = makeMemorySessionStorage()
    vi.stubGlobal('window', { sessionStorage })

    // Legacy cache without platform defaults to ''
    store.set(BOARD_STATE_KEY, JSON.stringify({ status: 'pending_contact', search: '', sort: 'score', page: 1, pageSize: 10 }))
    expect(loadInitialBoardState(undefined).platform ?? '').toBe('')

    saveBoardViewState({ status: 'pending_contact', search: '', platform: 'liepin', sort: 'score', page: 1, pageSize: 10 })
    expect(loadInitialBoardState(undefined).platform).toBe('liepin')
    expect(formatBoardEmptyDescription('', 'pending_contact', 'liepin')).toContain('来源平台')
    expect(BOARD_PLATFORM_OPTIONS.map(o => o.value)).toEqual([
      '', 'boss', 'liepin', 'zhilian', '51job', 'lagou', 'maimai', 'manual', 'other',
    ])

    // BoardToolbar emits update:platform & change
    const ToolbarComp = await clientTsComponent(BoardToolbar, boardToolbarSource, 'BoardToolbar.vue')
    const onUpdatePlatform = vi.fn()
    const onChange = vi.fn()
    const toolbar = mount(
      h(ToolbarComp, {
        status: 'pending_contact',
        search: '',
        platform: '',
        sort: 'score',
        statusCounts: null,
        data: null,
        selectedCount: 0,
        approvedCount: 0,
        materialMode: 'fixture',
        sendMode: 'fixture',
        sendModeMessage: '',
        batching: false,
        sendBusy: false,
        anyBatchRunning: false,
        topN: 10,
        topNPreparing: null,
        scanningReplies: false,
        sendingPolicy: null,
        sendWindowStatusText: '',
        monitorStatusText: '',
        error: '',
        safetyAlert: '',
        scanNotice: null,
        batchMessage: '',
        'onUpdate:platform': onUpdatePlatform,
        onChange,
      }),
    )
    try {
      const platformSelect = findNodes(toolbar.root, n => n.tag === 'select' && n.props['aria-label'] === '来源平台')[0]
      expect(platformSelect).toBeDefined()
      platformSelect.props.onChange('liepin')
      expect(onUpdatePlatform).toHaveBeenCalledWith('liepin')
      expect(onChange).toHaveBeenCalledTimes(1)
    } finally {
      toolbar.unmount()
    }

    // Top-N passes platform to fetchBoardPage and drops stale response if platform changes mid-scan
    const fetchBoardPage = vi.fn(async () => makeBoard([makeJob({ job_id: 901, platform: 'liepin' })]))
    const preview = await collectTopNGreetingCandidates({
      requestedCount: 5,
      search: 'Python',
      sort: 'score',
      platform: 'liepin',
      fetchBoardPage,
    })
    expect(fetchBoardPage).toHaveBeenCalledWith('Python', 'score', 1, TOP_N_FETCH_PAGE_SIZE, 'pending_contact', 'liepin')
    expect(preview.platform).toBe('liepin')

    let currentPlatform = 'liepin'
    let resolveDeferred!: (board: FollowupBoard) => void
    const deferredFetch = vi.fn(() => new Promise<FollowupBoard>(resolve => { resolveDeferred = resolve }))
    const topNCtrl = createBoardTopNController({
      getStatus: () => 'pending_contact',
      getSearch: () => '',
      getSort: () => 'score',
      getPlatform: () => currentPlatform,
      getMaterialMode: () => 'fixture',
      getSendMode: () => 'fixture',
      isBatchBusy: () => false,
      fetchBoardPage: deferredFetch,
      fetchRecentSending: vi.fn(async () => []),
      executeMaterialBatch: vi.fn(async () => {}),
      executeSendingBatch: vi.fn(async () => {}),
      notifyInfo: vi.fn(),
      onError: vi.fn(),
      clearError: vi.fn(),
    })
    const pending = topNCtrl.openGreetingPreview()
    currentPlatform = 'zhilian'
    resolveDeferred(makeBoard([makeJob({ job_id: 902, platform: 'liepin' })]))
    await pending
    expect(topNCtrl.dialogOpen.value).toBe(false)
    expect(topNCtrl.preview.value).toBeNull()
  })

  it('ManualJobPasteDialog inherits reasoningEffort and autoGenerateGreetings from screening sessionStorage prefs', async () => {
    const { sessionStorage, store } = makeMemorySessionStorage()
    vi.stubGlobal('window', {
      sessionStorage,
      dispatchEvent: vi.fn(),
    })

    // Default prefs when sessionStorage is empty
    expect(readScreeningPrefs()).toEqual({ reasoningEffort: 'high', autoGenerateGreetings: true })

    // Persist low + false as ScreeningView would
    saveScreeningViewState({
      mode: 'quantity',
      quantity: 3,
      reasoningEffort: 'low',
      autoGenerateGreetings: false,
      hideOutOfSalaryRange: true,
      recordsPage: 1,
      recordsPageSize: 10,
    })
    expect(JSON.parse(store.get(SCREENING_STATE_KEY) || '{}')).toMatchObject({
      reasoningEffort: 'low',
      autoGenerateGreetings: false,
    })
    expect(readScreeningPrefs()).toEqual({ reasoningEffort: 'low', autoGenerateGreetings: false })

    mocks.createManualJob.mockResolvedValue({
      status: 'created',
      job: {
        job_id: 777,
        platform: 'liepin',
        title: 'Python 后端工程师',
        company: '虚构猎聘科技',
      },
    })
    mocks.reviewConfig.mockResolvedValue({ mode: 'fixture' })
    mocks.createReviewBatch.mockResolvedValue({ id: 'batch-777' })
    mocks.runReviewBatch.mockResolvedValue({ id: 'batch-777' })

    const DialogComp = await clientTsComponent(ManualJobPasteDialog, manualPasteSource, 'ManualJobPasteDialog.vue')
    const { root, unmount } = mount(h(DialogComp, { modelValue: true }))
    try {
      const textarea = findNodes(root, n => n.tag === 'textarea')[0]
      textarea.props.onInput('岗位职责：负责 Python 后端接口研发与自动化测试保障，虚构测试岗位，双休五险一金。')
      await Vue.nextTick()

      const submitBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '保存并立即精筛')[0]
      expect(submitBtn).toBeDefined()
      submitBtn.props.onClick()

      await vi.waitFor(() => {
        expect(mocks.createReviewBatch).toHaveBeenCalledWith({
          mode: 'fake',
          job_ids: [777],
          reasoning_effort: 'low',
          auto_generate_greetings: false,
        })
      })
    } finally {
      unmount()
    }
  })
})
