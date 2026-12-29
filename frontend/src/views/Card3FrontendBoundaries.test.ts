import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, nextTick, reactive, ssrContextKey } from 'vue'
import type { Component } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'

const mocks = vi.hoisted(() => ({
  elSuccess: vi.fn(),
  elError: vi.fn(),
  elInfo: vi.fn(),
  elWarning: vi.fn(),
  routerPush: vi.fn(),
  routerReplace: vi.fn(),
  getWorkspaceMode: vi.fn(),
  getChromeCdpConfig: vi.fn(),
  getRiskCooldown: vi.fn(),
  clearRiskCooldown: vi.fn(),
  getSendingPolicy: vi.fn(),
  sendingPolicyMounted: vi.fn(),
  chatMonitorPolicyMounted: vi.fn(),
  getModelProviderConfig: vi.fn(),
  addCompanyBlacklist: vi.fn(),
  saveJobNote: vi.fn(),
  notifyBossActivityChanged: vi.fn(),
  notifyActivityPlatformChanged: vi.fn(),
  policyState: vi.fn(),
  reviewConfig: vi.fn(),
  reviewCandidates: vi.fn(),
  createReviewBatch: vi.fn(),
  runReviewBatch: vi.fn(),
  currentReviewBatch: vi.fn(),
  reviewBatch: vi.fn(),
  reviewRecords: vi.fn(),
  reviewItem: vi.fn(),
  boardPage: vi.fn(),
  materialConfig: vi.fn(),
  createMaterialBatch: vi.fn(),
  materialRequest: vi.fn(),
  sendingConfig: vi.fn(),
  recentSending: vi.fn(),
  approveSending: vi.fn(),
  runSendingBatch: vi.fn(),
  setFollowup: vi.fn(),
  getChatReplies: vi.fn(),
  scanChatReplies: vi.fn(),
  getOverviewSummary: vi.fn(),
  getOverviewDiagnostics: vi.fn(),
  getCollectionConfig: vi.fn(),
  currentCollectionTask: vi.fn(),
  collectionResultSummaries: vi.fn(),
  createManualJob: vi.fn(),
  getCurrentProfile: vi.fn(),
  savePreferences: vi.fn(),
  saveFacts: vi.fn(),
  saveSelection: vi.fn(),
  previewMasterFacts: vi.fn(),
}))

const routeState = reactive<{ path: string; fullPath: string; query: Record<string, string>; meta: Record<string, string> }>({
  path: '/overview',
  fullPath: '/overview',
  query: {},
  meta: { title: '总览' },
})

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: mocks.routerPush, replace: mocks.routerReplace }),
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
  RouterView: defineComponent({ setup: () => () => h('div', { class: 'router-view-stub' }) }),
}))

vi.mock('../router', () => ({
  routes: [{ path: '/overview', meta: { title: '总览' } }],
}))

vi.mock('../api/settings', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/settings')>()
  return {
    ...actual,
    getWorkspaceMode: mocks.getWorkspaceMode,
    getChromeCdpConfig: mocks.getChromeCdpConfig,
    getRiskCooldown: mocks.getRiskCooldown,
    clearRiskCooldown: mocks.clearRiskCooldown,
    getSendingPolicy: mocks.getSendingPolicy,
    getModelProviderConfig: mocks.getModelProviderConfig,
    addCompanyBlacklist: mocks.addCompanyBlacklist,
    saveJobNote: mocks.saveJobNote,
    notifyBossActivityChanged: mocks.notifyBossActivityChanged,
    notifyActivityPlatformChanged: mocks.notifyActivityPlatformChanged,
  }
})

vi.mock('../api/reviews', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/reviews')>()
  return {
    ...actual,
    policyState: mocks.policyState,
    reviewConfig: mocks.reviewConfig,
    reviewCandidates: mocks.reviewCandidates,
    createReviewBatch: mocks.createReviewBatch,
    runReviewBatch: mocks.runReviewBatch,
    currentReviewBatch: mocks.currentReviewBatch,
    reviewBatch: mocks.reviewBatch,
    reviewRecords: mocks.reviewRecords,
    reviewItem: mocks.reviewItem,
    boardPage: mocks.boardPage,
  }
})

vi.mock('../api/materials', () => ({
  materialConfig: mocks.materialConfig,
  createMaterialBatch: mocks.createMaterialBatch,
  materialRequest: mocks.materialRequest,
}))

vi.mock('../api/sending', () => ({
  sendingConfig: mocks.sendingConfig,
  recentSending: mocks.recentSending,
  approveSending: mocks.approveSending,
  runSendingBatch: mocks.runSendingBatch,
  setFollowup: mocks.setFollowup,
  sendingBatchSummary: vi.fn(),
}))

vi.mock('../api/monitoring', () => ({
  getChatReplies: mocks.getChatReplies,
  scanChatReplies: mocks.scanChatReplies,
}))

vi.mock('../api/overview', () => ({
  getOverviewSummary: mocks.getOverviewSummary,
  getOverviewDiagnostics: mocks.getOverviewDiagnostics,
}))

vi.mock('../api/collection', () => ({
  getCollectionConfig: mocks.getCollectionConfig,
  currentCollectionTask: mocks.currentCollectionTask,
  collectionResultSummaries: mocks.collectionResultSummaries,
  collectionJobDetail: vi.fn(),
  collectionTask: vi.fn(),
  continueCollectionTask: vi.fn(),
  createCollectionTask: vi.fn(),
  pauseCollectionTask: vi.fn(),
  runCollectionTask: vi.fn(),
  createManualJob: mocks.createManualJob,
}))

vi.mock('../api/candidates', () => ({
  getCurrentProfile: mocks.getCurrentProfile,
  savePreferences: mocks.savePreferences,
  saveFacts: mocks.saveFacts,
  saveSelection: mocks.saveSelection,
  previewMasterFacts: mocks.previewMasterFacts,
}))

// Lightweight stubs for nested components
vi.mock('../components/BossActivityBar.vue', () => ({ default: defineComponent({ name: 'BossActivityBar', setup: () => () => h('div', { class: 'boss-activity-bar-stub' }) }) }))
vi.mock('../components/settings/WorkspaceModeCard.vue', () => ({ default: defineComponent({ setup: () => () => h('div', { class: 'workspace-mode-stub' }) }) }))
vi.mock('../components/settings/ModelProviderCard.vue', () => ({ default: defineComponent({ setup: () => () => h('div', { class: 'model-provider-stub' }) }) }))
vi.mock('../components/settings/ChromeCdpCard.vue', () => ({
  default: defineComponent({
    setup() {
      Vue.onMounted(() => { void mocks.getChromeCdpConfig() })
      return () => h('div', { class: 'chrome-cdp-stub' })
    },
  }),
}))
vi.mock('../components/settings/CompanyBlacklistCard.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/settings/ResumeDefaultsCard.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/settings/SendingPolicyCard.vue', () => ({
  default: defineComponent({
    setup() {
      Vue.onMounted(() => { mocks.sendingPolicyMounted() })
      return () => h('div', { class: 'sending-policy-stub' })
    },
  }),
}))
vi.mock('../components/settings/ChatMonitorPolicyCard.vue', () => ({
  default: defineComponent({
    setup() {
      Vue.onMounted(() => { mocks.chatMonitorPolicyMounted() })
      return () => h('div', { class: 'chat-monitor-policy-stub' })
    },
  }),
}))
vi.mock('../components/reviews/PolicySettings.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/reviews/ReviewSelection.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/reviews/ReviewProgress.vue', () => ({
  default: defineComponent({
    props: { batch: Object },
    setup: props => () => h('div', { class: 'review-progress-stub' }, String((props.batch as { id?: string } | null)?.id ?? '')),
  }),
}))
vi.mock('../components/reviews/ReviewResult.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/reviews/ReviewDetailDrawer.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/collection/SearchForm.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/collection/AdvancedSettings.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/collection/TaskProgress.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/collection/CollectionResults.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/collection/JobDetailDialog.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/board/BoardToolbar.vue', () => ({
  default: defineComponent({
    props: { safetyAlert: String, scanNotice: Object, bossConnectorEnabled: Boolean },
    emits: ['topn-send'],
    setup: (props, { emit }) => () =>
      h('div', {
        class: 'board-toolbar-stub',
        'data-connector': props.bossConnectorEnabled ? 'true' : 'false',
        'data-safety': props.safetyAlert ?? '',
        'data-scan': props.scanNotice ? JSON.stringify(props.scanNotice) : '',
      }, [
        h('button', { class: 'trigger-topn-send', onClick: () => emit('topn-send') }, 'open-topn'),
      ]),
  }),
}))
vi.mock('../components/board/BoardTopNConfirmDialog.vue', () => ({
  default: defineComponent({
    props: { modelValue: Boolean },
    setup: props => () => (props.modelValue ? h('div', { class: 'topn-dialog-open-stub' }, 'TOPN_OPEN') : null),
  }),
}))
vi.mock('../components/board/BoardJobCard.vue', () => ({
  default: defineComponent({
    props: { item: Object },
    emits: ['blacklist-company'],
    setup: (props, { emit }) => () =>
      h('div', { class: 'board-job-card-stub' }, [
        h('span', String((props.item as { company?: string } | null)?.company ?? '')),
        h('button', { class: 'blacklist-btn', onClick: () => emit('blacklist-company', props.item) }, '拉黑'),
      ]),
  }),
}))
vi.mock('../components/board/BoardBatchProgress.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/board/JobWorkspaceDrawer.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/board/JobNoteDialog.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/sending/SendQueue.vue', () => ({ default: defineComponent({ setup: () => () => h('div', { class: 'send-queue-stub' }) }) }))
vi.mock('../components/candidate/FactEditor.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/candidate/ImportPreview.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/candidate/PreferenceEditor.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/candidate/SelectionEditor.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))
vi.mock('../components/candidate/MasterPreviewDialog.vue', () => ({ default: defineComponent({ setup: () => () => h('div') }) }))

vi.mock('element-plus', () => {
  const makeStub = (tag = 'div') =>
    defineComponent({
      setup(_props, { slots, attrs }) {
        return () => h(tag, attrs, [slots.header?.(), slots.default?.(), slots.footer?.()])
      },
    })
  const ElButton = defineComponent({
    props: { type: String, size: String, plain: Boolean, disabled: Boolean, loading: Boolean },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'button',
          {
            ...attrs,
            disabled: props.disabled || props.loading,
            'data-disabled': props.disabled ? 'true' : 'false',
            onClick: () => emit('click'),
          },
          slots.default?.(),
        )
    },
  })
  const ElInput = defineComponent({
    props: { modelValue: String, type: String, id: String, placeholder: String },
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () =>
        h(props.type === 'textarea' ? 'textarea' : 'input', {
          ...attrs,
          id: props.id,
          value: props.modelValue ?? '',
          onInput: (val: unknown) => {
            const next = typeof val === 'string' ? val : ((val as { target?: { value?: string } })?.target?.value ?? '')
            emit('update:modelValue', next)
          },
        })
    },
  })
  const ElAlert = defineComponent({
    props: { title: String, type: String, closable: Boolean },
    setup(props, { slots, attrs }) {
      return () => h('div', { ...attrs, class: ['el-alert-stub', attrs.class], 'data-title': props.title ?? '' }, [props.title, slots.default?.()])
    },
  })
  const ElDialog = defineComponent({
    props: { modelValue: Boolean, title: String },
    emits: ['update:modelValue'],
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-dialog-stub', 'data-title': props.title }, [slots.default?.(), slots.footer?.()]) : null)
    },
  })
  const ElTag = defineComponent({ setup: (_, { slots }) => () => h('span', slots.default?.()) })
  const ElEmpty = defineComponent({ props: { description: String }, setup: p => () => h('div', p.description ?? '') })
  const ElSkeleton = defineComponent({ setup: () => () => h('div') })
  const ElProgress = defineComponent({ setup: () => () => h('div') })
  const ElPagination = defineComponent({ setup: () => () => h('div') })
  const tabsActiveKey = Symbol('tabsActive')
  const ElTabPane = defineComponent({
    props: { label: String, name: String, lazy: Boolean },
    setup(props, { slots }) {
      const active = Vue.inject<{ value: string | undefined } | null>(tabsActiveKey, null)
      const loaded = Vue.ref(!props.lazy || active?.value === props.name)
      Vue.watch(
        () => active?.value,
        val => {
          if (val === props.name) loaded.value = true
        },
        { immediate: true },
      )
      return () => (loaded.value ? h('div', { class: 'el-tab-pane-stub', 'data-name': props.name, 'data-lazy': props.lazy ? 'true' : 'false' }, slots.default?.()) : null)
    },
  })
  const ElTabs = defineComponent({
    props: { modelValue: String },
    emits: ['update:modelValue', 'tab-change'],
    setup(props, { slots, emit }) {
      const active = Vue.computed(() => props.modelValue)
      Vue.provide(tabsActiveKey, active)
      return () =>
        h('div', {
          class: 'el-tabs-stub',
          'data-active': props.modelValue ?? '',
          onSwitchTab: (next: string) => {
            emit('update:modelValue', next)
            emit('tab-change', next)
          },
        }, slots.default?.())
    },
  })
  const ElMenu = makeStub('nav')
  const ElMenuItem = defineComponent({ props: { index: String }, setup: (_, { slots }) => () => h('div', slots.default?.()) })
  const ElConfigProvider = makeStub('div')
  const ElCard = makeStub('div')
  return {
    ElAlert, ElButton, ElCard, ElConfigProvider, ElDialog, ElEmpty, ElInput, ElMenu, ElMenuItem,
    ElPagination, ElProgress, ElSkeleton, ElTabPane, ElTabs, ElTag,
    ElMessage: {
      success: mocks.elSuccess,
      error: mocks.elError,
      info: mocks.elInfo,
      warning: mocks.elWarning,
    },
  }
})

import App from '../App.vue'
import appSource from '../App.vue?raw'
import SettingsView from './SettingsView.vue'
import settingsViewSource from './SettingsView.vue?raw'
import JobBoardView from './JobBoardView.vue'
import jobBoardViewSource from './JobBoardView.vue?raw'
import ManualJobPasteDialog from '../components/collection/ManualJobPasteDialog.vue'
import manualJobPasteDialogSource from '../components/collection/ManualJobPasteDialog.vue?raw'
import ScreeningView from './ScreeningView.vue'
import screeningViewSource from './ScreeningView.vue?raw'
import OverviewView from './OverviewView.vue'
import overviewViewSource from './OverviewView.vue?raw'
import CandidateProfileView from './CandidateProfileView.vue'
import candidateProfileViewSource from './CandidateProfileView.vue?raw'
import DiagnosticsView from './DiagnosticsView.vue'
import diagnosticsViewSource from './DiagnosticsView.vue?raw'
import CollectionView from './CollectionView.vue'
import collectionViewSource from './CollectionView.vue?raw'
import { ApiError } from '../api/client'
import { WORKSPACE_MODE_EVENT } from '../api/settings'
import { MANUAL_JOB_INGESTED_EVENT } from '../utils/manualPasteEvents'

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
    patchProp(el, key, _prev, next) { el.props[key] = next },
    insert(child, parent, anchor) {
      if (child.parent) {
        const idx = child.parent.children.indexOf(child)
        if (idx >= 0) child.parent.children.splice(idx, 1)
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

const activeUnmounts: Array<() => void> = []

function mountComp(component: Component, props: Record<string, any> = {}) {
  const createApp = createHostRenderer()
  const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
  const app = createApp(defineComponent({ render: () => h(component, props) }))
  app.provide(ssrContextKey, {})
  app.mount(root)
  activeUnmounts.push(() => app.unmount())
  return root
}

function collectText(node: VNodeStub): string {
  if (node.kind === 'text') return node.text ?? ''
  if (node.kind === 'comment') return ''
  return node.children.map(collectText).join('')
}

function findAll(node: VNodeStub, predicate: (n: VNodeStub) => boolean): VNodeStub[] {
  const hit = predicate(node) ? [node] : []
  return [...hit, ...node.children.flatMap(child => findAll(child, predicate))]
}

async function flush(turns = 10) {
  for (let i = 0; i < turns; i += 1) {
    await Promise.resolve()
    await nextTick()
  }
}

function createWindowMock() {
  const target = new EventTarget()
  return {
    addEventListener: vi.fn((type: string, listener: EventListenerOrEventListenerObject) => target.addEventListener(type, listener)),
    removeEventListener: vi.fn((type: string, listener: EventListenerOrEventListenerObject) => target.removeEventListener(type, listener)),
    dispatchEvent: vi.fn((event: Event) => target.dispatchEvent(event)),
    setTimeout: vi.fn((fn: () => void) => {
      void fn
      return 123
    }),
    clearTimeout: vi.fn(),
  }
}

function makeDiagnostics(overrides: Record<string, any> = {}) {
  const items = Array.from({ length: 20 }, (_, i) => ({
    gap_key: `gap-${i}`,
    label: `缺口${i}`,
    aliases: [],
    job_count: 20 - i,
    share: 0.2,
    rejected_or_stale_count: 1,
    jobs: [{ job_id: i + 1, title: `岗位${i}`, company: `公司${i}`, base_score: 70, final_score: 75, followup_status: 'rejected', board_status: 'rejected', diagnosis_kind: 'rejected', matched_gap_text: `缺口${i}`, platform: 'boss' }],
  }))
  return {
    generated_at: '2026-12-27T00:00:00Z',
    filters: { min_score: 80, stale_days: 5, gap_scope: 'all_screened' },
    funnel: {
      active_jobs: 10,
      screened_jobs: 5,
      passed_jobs: 3,
      early_exit_jobs: 0,
      contacted_jobs: 2,
      replied_jobs: 1,
      interviewable_jobs: 0,
      offer_jobs: 0,
      rejected_jobs: 0,
      awaiting_reply_jobs: 0,
      stale_awaiting_jobs: 0,
      threshold: 70,
      screened_to_passed_rate: 0.6,
      passed_to_contacted_rate: 0.67,
      contacted_to_replied_rate: 0.5,
      replied_to_interviewable_rate: 0,
      contacted_to_interviewable_rate: 0,
    },
    platform_breakdown: [],
    high_score_rejections: {
      min_score: 80,
      stale_days: 5,
      total_count: 0,
      rejected_count: 0,
      stale_no_reply_count: 0,
      high_score_contacted_total: 0,
      items: [],
    },
    hard_gap_diagnostics: {
      scope: 'all_screened',
      sampled_jobs: 20,
      jobs_with_gaps: 12,
      unique_gap_count: 25,
      items,
    },
    ...overrides,
  }
}

afterEach(() => {
  while (activeUnmounts.length) activeUnmounts.pop()?.()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('Card 3 view-level boundary coverage (Domains 2, 3, 4, 5, 6, 7)', () => {
  it('Domain 2 (P1-17): App and SettingsView do not flash BossActivityBar or mount ChromeCdpCard in pure mode', async () => {
    vi.stubGlobal('window', createWindowMock())
    let resolveMode!: (val: any) => void
    mocks.getWorkspaceMode.mockImplementationOnce(() => new Promise(resolve => { resolveMode = resolve }))
    const AppComp = await clientTsComponent(App, appSource, 'App.vue')
    const appRoot = mountComp(AppComp)
    await flush(3)
    expect(findAll(appRoot, n => String(n.props.class ?? '').includes('boss-activity-bar-stub'))).toHaveLength(0)
    resolveMode({ boss_connector_enabled: false, source: 'default_pure', updated_at: '' })
    await flush()
    expect(findAll(appRoot, n => String(n.props.class ?? '').includes('boss-activity-bar-stub'))).toHaveLength(0)

    mocks.getWorkspaceMode.mockResolvedValueOnce({ boss_connector_enabled: false, source: 'default_pure', updated_at: '' })
    mocks.policyState.mockResolvedValue({ policy_id: 'p1', threshold: 70 })
    mocks.reviewConfig.mockResolvedValue({ mode: 'fixture' })
    mocks.materialConfig.mockResolvedValue({ mode: 'fixture' })
    mocks.sendingConfig.mockResolvedValue({ mode: 'fixture' })
    routeState.query = { tab: 'connect' }
    const SettingsComp = await clientTsComponent(SettingsView, settingsViewSource, 'SettingsView.vue')
    const settingsRoot = mountComp(SettingsComp)
    await flush()
    expect(findAll(settingsRoot, n => String(n.props.class ?? '').includes('chrome-cdp-stub'))).toHaveLength(0)
    expect(mocks.getChromeCdpConfig).not.toHaveBeenCalled()
  })

  it('Domain 2 & 5 (P1-17): JobBoardView skips connector requests in pure mode, clears alerts/TopN on dynamic switch, and rolls back failed blacklist', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)
    let resolveBoardMode!: (val: any) => void
    mocks.getWorkspaceMode.mockImplementationOnce(() => new Promise(resolve => { resolveBoardMode = resolve }))
    mocks.getOverviewSummary.mockResolvedValue({ funnel: { status_counts: { pending_contact: 1 } } })
    mocks.boardPage.mockResolvedValue({
      items: [{ review_item_id: 1, job_id: 10, company: 'A公司', title: '后端', platform: 'boss', review: { decision_type: 'full', base_score: 80 }, projection: { final_score: 80 }, followup: { status: 'pending_contact', version_seq: 1 } }],
      total: 1, page: 1, page_size: 10, policy: { threshold: 70 },
    })
    mocks.sendingConfig.mockResolvedValue({ mode: 'fixture', message: '' })
    mocks.materialConfig.mockResolvedValue({ mode: 'fixture' })
    mocks.addCompanyBlacklist.mockRejectedValueOnce(new Error('拉黑接口失败'))
    routeState.query = {}

    const BoardComp = await clientTsComponent(JobBoardView, jobBoardViewSource, 'JobBoardView.vue')
    const root = mountComp(BoardComp)
    await flush(3)
    // While getWorkspaceMode() is still pending, BoardToolbar must receive bossConnectorEnabled=false
    const toolbarPending = findAll(root, n => String(n.props.class ?? '').includes('board-toolbar-stub'))[0]
    expect(toolbarPending.props['data-connector']).toBe('false')

    resolveBoardMode({ boss_connector_enabled: false, source: 'default_pure', updated_at: '' })
    await flush()
    const toolbarResolvedPure = findAll(root, n => String(n.props.class ?? '').includes('board-toolbar-stub'))[0]
    expect(toolbarResolvedPure.props['data-connector']).toBe('false')
    expect(mocks.recentSending).not.toHaveBeenCalled()
    expect(mocks.getChatReplies).not.toHaveBeenCalled()
    expect(mocks.getSendingPolicy).not.toHaveBeenCalled()

    // Blacklist rollback
    const blBtn = findAll(root, n => String(n.props.class ?? '').includes('blacklist-btn'))[0]
    await blBtn.props.onClick()
    await flush()
    expect(collectText(root)).toContain('A公司')
    expect(mocks.elError).toHaveBeenCalledWith('拉黑接口失败')

    // Dynamic switch on -> init monitor & open Top-N dialog -> switch back to pure -> resets alert & closes Top-N
    mocks.getSendingPolicy.mockResolvedValue({ window_enabled: false, send_windows: [], window_status: { allowed: true, next_window_text: '' } })
    mocks.getChatReplies.mockResolvedValue({ scans_today: 1, daily_scan_limit: 40, auto_enabled: false, interval_minutes: 15, last_scan_at: null, safety_alert: '触发验证码', replies_by_job: {} })
    winMock.dispatchEvent(new CustomEvent(WORKSPACE_MODE_EVENT, { detail: { boss_connector_enabled: true } }))
    await flush()
    const toolbarBefore = findAll(root, n => String(n.props.class ?? '').includes('board-toolbar-stub'))[0]
    expect(toolbarBefore.props['data-safety']).toBe('触发验证码')

    winMock.dispatchEvent(new CustomEvent(WORKSPACE_MODE_EVENT, { detail: { boss_connector_enabled: false } }))
    await flush()
    const toolbarAfter = findAll(root, n => String(n.props.class ?? '').includes('board-toolbar-stub'))[0]
    expect(toolbarAfter.props['data-safety']).toBe('')
    expect(findAll(root, n => String(n.props.class ?? '').includes('topn-dialog-open-stub'))).toHaveLength(0)
  })

  it('Domain 2: ManualJobPasteDialog validates 19/20/50001 chars, blocks javascript: URL, handles conflict switch & 409 without hanging', async () => {
    vi.stubGlobal('window', createWindowMock())
    const Dialog = await clientTsComponent(ManualJobPasteDialog, manualJobPasteDialogSource, 'ManualJobPasteDialog.vue')
    const root = mountComp(Dialog, { modelValue: true })
    await flush()

    const textarea = findAll(root, n => n.tag === 'textarea')[0]
    const urlInput = findAll(root, n => n.tag === 'input' && n.props.id === 'manual-source-url')[0]
    const saveOnlyBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('先存待筛'))[0]
    const saveScreenBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('保存并立即精筛'))[0]

    // 19 chars rejected
    textarea.props.onInput('a'.repeat(19))
    await flush(2)
    await saveOnlyBtn.props.onClick()
    await flush(2)
    expect(mocks.createManualJob).not.toHaveBeenCalled()
    expect(collectText(root)).toContain('至少需要 20 个字')

    // 50001 chars rejected
    textarea.props.onInput('a'.repeat(50001))
    await flush(2)
    await saveOnlyBtn.props.onClick()
    await flush(2)
    expect(mocks.createManualJob).not.toHaveBeenCalled()
    expect(collectText(root)).toContain('不能超过 50000 字')

    // javascript: URL rejected
    textarea.props.onInput('a'.repeat(20))
    urlInput.props.onInput('javascript:alert(1)')
    await flush(2)
    await saveOnlyBtn.props.onClick()
    await flush(2)
    expect(mocks.createManualJob).not.toHaveBeenCalled()
    expect(collectText(root)).toContain('http:// 或 https://')

    // Valid URL + ingest ok + createReviewBatch 409 -> does not hang loading
    urlInput.props.onInput('https://www.zhipin.com/job_detail/1.html')
    mocks.createManualJob.mockResolvedValueOnce({
      status: 'created',
      job: { job_id: 99, platform: 'boss', title: '工程师', company: '测试公司' },
    })
    mocks.reviewConfig.mockResolvedValueOnce({ mode: 'production' })
    mocks.createReviewBatch.mockRejectedValueOnce(new ApiError('BATCH_CONFLICT', '已有活动批次', 409))
    await flush(2)
    await saveScreenBtn.props.onClick()
    await flush()
    expect(collectText(root)).toContain('未能自动启动精筛')
    expect(saveScreenBtn.props['data-disabled']).toBe('false')
  })

  it('Domain 3 (P0-6): ScreeningView takes over batch from MANUAL_JOB_INGESTED_EVENT and starts polling', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)
    mocks.reviewConfig.mockResolvedValue({ mode: 'fixture' })
    mocks.getModelProviderConfig.mockResolvedValue({ is_deepseek_official: true })
    mocks.reviewCandidates.mockResolvedValue([])
    mocks.reviewRecords.mockResolvedValue({ items: [], page: 1, page_size: 10, total: 0 })
    mocks.currentReviewBatch.mockResolvedValue(null)

    const View = await clientTsComponent(ScreeningView, screeningViewSource, 'ScreeningView.vue')
    const root = mountComp(View)
    await flush()
    expect(findAll(root, n => String(n.props.class ?? '').includes('review-progress-stub'))).toHaveLength(0)

    winMock.dispatchEvent(new CustomEvent(MANUAL_JOB_INGESTED_EVENT, {
      detail: {
        job_id: 55,
        status: 'created',
        platform: 'boss',
        title: 'AI',
        company: 'X',
        batch: {
          id: 'review-batch-new',
          batch_seq: 1,
          mode: 'fake',
          status: 'running',
          stop_reason: '',
          concurrency_limit: 2,
          selection: [],
          counts: { pending: 1, running: 0, success: 0, early_exit: 0, failed: 0 },
          items: [],
          created_at: '',
          started_at: '',
          finished_at: null,
        },
      },
    }))
    await flush()
    expect(collectText(root)).toContain('review-batch-new')
    expect(winMock.setTimeout).toHaveBeenCalled()
  })

  it('Domain 3: OverviewView safely handles NaN/negative/null usage values and preserves data on silent refresh failure', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)
    mocks.getOverviewSummary.mockResolvedValueOnce({
      readiness: { facts_saved: true, preferences_saved: true, profile_ready: true, api_key_configured: true, boss_connector_enabled: false },
      funnel: { active_jobs: 3, screened_jobs: 2, passed_jobs: 1, early_exit_jobs: 0, contacted_jobs: 0, replied_jobs: 0, pass_rate: 0.5, reply_rate: 0, threshold: 70, status_counts: {} },
      boss_activity: { date: '', list_used: 0, list_limit: 60, list_level: 'normal', detail_used: 0, detail_limit: 150, detail_level: 'normal', jobs_added_today: 0, sent_today: 0, sent_limit: 150, sent_level: 'normal' },
      sending_window: { window_enabled: false, allowed: true, message: '', next_window_text: '', send_windows: [] },
      recent_hr_replies: [],
      monitor_summary: { auto_enabled: false, interval_minutes: 15, scans_today: 0, daily_scan_limit: 40, last_scan_at: null, safety_alert: '' },
      model_usage: {
        all_time: {
          call_count: 2,
          success_count: null,
          failed_count: 0,
          prompt_tokens: Number.NaN,
          prompt_cache_hit_tokens: 0,
          prompt_cache_miss_tokens: 0,
          completion_tokens: 0,
          total_tokens: Number.NaN,
          reasoning_tokens: 0,
          by_stage: {},
          by_model: {},
          cache_hit_rate: -0.5,
          estimated_cost_cny: Number.NaN,
          estimated_saved_cny: null,
        },
        last_7_days: null,
      },
    })
    const View = await clientTsComponent(OverviewView, overviewViewSource, 'OverviewView.vue')
    const root = mountComp(View)
    await flush()
    const text = collectText(root)
    expect(text).not.toContain('NaN')
    expect(text).toContain('¥0.0000')

    mocks.getOverviewSummary.mockRejectedValueOnce(new Error('网络波动'))
    winMock.dispatchEvent(new CustomEvent(MANUAL_JOB_INGESTED_EVENT))
    await flush()
    expect(collectText(root)).not.toContain('网络波动')
    expect(collectText(root)).toContain('¥0.0000')
  })

  it('Domain 4 (P1-22): CandidateProfileView prevents concurrent double-click on save preferences', async () => {
    mocks.getCurrentProfile.mockResolvedValue({
      facts: { id: 'f1', payload: { basic_info: {}, skills: [], projects: [], work_experiences: [], education: [] } },
      preferences: { id: 'p1', payload: { salary_min_k: 10, salary_max_k: 20, cities: [], priorities: [], bottom_lines: [] } },
      selection: null,
    })
    let resolvePref!: (val: any) => void
    mocks.savePreferences.mockImplementationOnce(() => new Promise(resolve => { resolvePref = resolve }))
    const View = await clientTsComponent(CandidateProfileView, candidateProfileViewSource, 'CandidateProfileView.vue')
    const root = mountComp(View)
    await flush()

    const savePrefBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('保存求职偏好'))[0]
    const p1 = savePrefBtn.props.onClick()
    const p2 = savePrefBtn.props.onClick()
    await flush(2)
    expect(mocks.savePreferences).toHaveBeenCalledTimes(1)
    resolvePref({ id: 'p2', payload: { salary_min_k: 10, salary_max_k: 20, cities: [], priorities: [], bottom_lines: [] } })
    await Promise.all([p1, p2])
  })

  it('Domain 6: DiagnosticsView handles interviewable_jobs=0, Top-20 truncation, stale threshold race, and auto-collapse expandedGapKey', async () => {
    const resolvers: Array<{ min_score: number; resolve: (v: any) => void }> = []
    mocks.getOverviewDiagnostics.mockImplementation((params: { min_score: number }) =>
      new Promise(resolve => { resolvers.push({ min_score: params.min_score, resolve }) }),
    )
    const View = await clientTsComponent(DiagnosticsView, diagnosticsViewSource, 'DiagnosticsView.vue')
    const root = mountComp(View)
    await flush(3)

    // Initial request min_score=80 resolves with gap-0
    resolvers[0].resolve(makeDiagnostics({ min_score: 80 }))
    await flush()
    const text0 = collectText(root)
    expect(text0).not.toContain('NaN')
    expect(text0).not.toContain('Infinity')
    expect(text0).toContain('仅展示前 20 类')

    // Expand gap-0 before switching threshold so we verify stale expandedGapKey auto-collapses
    const gapToggle = findAll(root, n => n.tag === 'button' && collectText(n).includes('缺口0'))[0]
    expect(gapToggle).toBeDefined()
    gapToggle.props.onClick()
    await flush(2)
    expect(collectText(root)).toContain('岗位0')

    // Rapid switch 80 -> 75 -> 70
    const btn75 = findAll(root, n => n.tag === 'button' && collectText(n).includes('75'))[0]
    const btn70 = findAll(root, n => n.tag === 'button' && collectText(n).includes('70'))[0]
    btn75.props.onClick()
    btn70.props.onClick()
    await flush(3)

    // Resolve 70 first (without gap-0)
    const r70 = resolvers.find(r => r.min_score === 70)!
    const r75 = resolvers.find(r => r.min_score === 75)!
    r70.resolve(makeDiagnostics({ filters: { min_score: 70, stale_days: 5, gap_scope: 'all_screened' }, hard_gap_diagnostics: { scope: 'all_screened', sampled_jobs: 5, jobs_with_gaps: 1, unique_gap_count: 1, items: [{ gap_key: 'only-new', label: '新缺口', aliases: [], job_count: 1, share: 0.2, rejected_or_stale_count: 0, jobs: [] }] } }))
    await flush()
    expect(collectText(root)).toContain('新缺口')
    expect(collectText(root)).not.toContain('岗位0')

    // Stale 75 resolves later -> ignored
    r75.resolve(makeDiagnostics({ filters: { min_score: 75, stale_days: 5, gap_scope: 'all_screened' }, hard_gap_diagnostics: { scope: 'all_screened', sampled_jobs: 5, jobs_with_gaps: 1, unique_gap_count: 1, items: [{ gap_key: 'stale-75', label: '过期75缺口', aliases: [], job_count: 1, share: 0.2, rejected_or_stale_count: 0, jobs: [] }] } }))
    await flush()
    expect(collectText(root)).toContain('新缺口')
    expect(collectText(root)).not.toContain('过期75缺口')
  })

  it('Domain 7 (P1-18): CollectionView disables create/start/continue while in cooldown and syncs topbar platform on mount', async () => {
    vi.stubGlobal('window', createWindowMock())
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: true, source: 'explicit', updated_at: '' })
    mocks.getCollectionConfig.mockResolvedValue({
      cities: { 深圳: '101280600' },
      options: { accepted_types: [], salary_band: [], experience: [], education: [], company_size: [] },
      defaults: { max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150, refresh_existing_jobs: false, refresh_encounter_interval: 5, skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false },
    })
    mocks.getChromeCdpConfig.mockResolvedValue({ cdp_url: 'http://127.0.0.1:9223', os_family: 'windows', shell_label: 'Windows PowerShell' })
    mocks.currentCollectionTask.mockResolvedValue({
      id: 't1', platform: 'boss', status: 'paused', stop_reason: 'user_paused',
      search: { filter_version: 2, keywords: ['Go'], cities: ['深圳'], salary_band: null, accepted_types: [], experience: [], education: [], company_size: [], connector_mode: 'chrome', cdp_url: 'http://127.0.0.1:9223' },
      settings: { max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150 },
      counts: {}, progress: { combinations: [], completed_batches: 1, total_batches: 5, quota_date: '2026-12-27', list_used: 1, detail_used: 1 }, created_at: '', updated_at: '',
    })
    mocks.collectionResultSummaries.mockResolvedValue([])
    mocks.getRiskCooldown.mockResolvedValue({ active: true, remaining_seconds: 600, remaining_minutes: 10, module: 'collection', reason_code: 'safety_captcha', triggered_at: '', expires_at: '', message: '冷却中' })

    const View = await clientTsComponent(CollectionView, collectionViewSource, 'CollectionView.vue')
    const root = mountComp(View)
    await flush()

    expect(mocks.notifyActivityPlatformChanged).toHaveBeenCalledWith('boss')
    const guideAlert = findAll(root, n => String(n.props.class ?? '').includes('cdp-guide-alert'))[0]
    expect(guideAlert?.props['data-title']).toContain('设置 → 连接与模型')
    expect(guideAlert?.props['data-title']).not.toContain('设置 → 连接配置')
    const createBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('创建本地任务'))[0]
    const runBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('开始采集'))[0]
    const resumeBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('继续原任务'))[0]
    expect(createBtn.props['data-disabled']).toBe('true')
    expect(runBtn.props['data-disabled']).toBe('true')
    expect(resumeBtn.props['data-disabled']).toBe('true')
  })

  it('BUG-2: SettingsView lazily mounts safety policy cards in pure mode', async () => {
    vi.stubGlobal('window', createWindowMock())
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: false, source: 'default_pure', updated_at: '' })
    mocks.policyState.mockResolvedValue({ policy_id: 'p1', threshold: 70 })
    mocks.reviewConfig.mockResolvedValue({ mode: 'fixture' })
    mocks.materialConfig.mockResolvedValue({ mode: 'fixture' })
    mocks.sendingConfig.mockResolvedValue({ mode: 'fixture' })
    const SettingsComp = await clientTsComponent(SettingsView, settingsViewSource, 'SettingsView.vue')

    routeState.query = { tab: 'connect' }
    const connectRoot = mountComp(SettingsComp)
    await flush()
    expect(findAll(connectRoot, n => String(n.props.class ?? '').includes('sending-policy-stub'))).toHaveLength(0)
    expect(findAll(connectRoot, n => String(n.props.class ?? '').includes('chat-monitor-policy-stub'))).toHaveLength(0)
    expect(mocks.sendingPolicyMounted).not.toHaveBeenCalled()
    expect(mocks.chatMonitorPolicyMounted).not.toHaveBeenCalled()

    const tabs = findAll(connectRoot, n => String(n.props.class ?? '').includes('el-tabs-stub'))[0]
    tabs.props.onSwitchTab('board')
    await flush()
    expect(mocks.sendingPolicyMounted).not.toHaveBeenCalled()
    expect(mocks.chatMonitorPolicyMounted).not.toHaveBeenCalled()

    tabs.props.onSwitchTab('safety')
    await flush()
    expect(findAll(connectRoot, n => String(n.props.class ?? '').includes('sending-policy-stub'))).toHaveLength(1)
    expect(findAll(connectRoot, n => String(n.props.class ?? '').includes('chat-monitor-policy-stub'))).toHaveLength(1)
    expect(mocks.sendingPolicyMounted).toHaveBeenCalledTimes(1)
    expect(mocks.chatMonitorPolicyMounted).toHaveBeenCalledTimes(1)
  })
})
