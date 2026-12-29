import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'

import router from '../router'
import MasterGuideBanner from '../components/candidate/MasterGuideBanner.vue'
import masterGuideSource from '../components/candidate/MasterGuideBanner.vue?raw'
import masterPreviewSource from '../components/candidate/MasterPreviewDialog.vue?raw'
import CandidateProfileView from './CandidateProfileView.vue'
import candidateProfileSource from './CandidateProfileView.vue?raw'
import BoardJobCard from '../components/board/BoardJobCard.vue'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import JobWorkspaceDrawer from '../components/board/JobWorkspaceDrawer.vue'
import workspaceDrawerSource from '../components/board/JobWorkspaceDrawer.vue?raw'
import ResumeWorkspaceDialog from '../components/materials/ResumeWorkspaceDialog.vue'
import resumeWorkspaceSource from '../components/materials/ResumeWorkspaceDialog.vue?raw'
import { formatShortFactId } from '../components/materials/materialPanelModel'
import CollectionResults from '../components/collection/CollectionResults.vue'
import collectionResultsSource from '../components/collection/CollectionResults.vue?raw'
import CollectionView from './CollectionView.vue'
import collectionViewSource from './CollectionView.vue?raw'
import OverviewView from './OverviewView.vue'
import overviewSource from './OverviewView.vue?raw'
import { MATERIAL_ERROR_LABELS } from '../utils/labels'
import type { BoardItem } from '../types/reviews'
import type { Followup } from '../types/sending'

const mocks = vi.hoisted(() => ({
  getCurrentProfile: vi.fn(),
  getWorkspaceMode: vi.fn(),
  getCollectionConfig: vi.fn(),
  currentCollectionTask: vi.fn(),
}))

vi.mock('vue-router', async () => {
  const actual = await vi.importActual<typeof import('vue-router')>('vue-router')
  return {
    ...actual,
    useRouter: () => ({ push: vi.fn() }),
    RouterLink: defineComponent({
      props: { to: [String, Object] },
      setup(props, { slots }) {
        return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
      },
    }),
  }
})

vi.mock('../api/candidates', () => ({
  getCurrentProfile: mocks.getCurrentProfile,
  previewMasterFacts: vi.fn(),
  saveFacts: vi.fn(),
  savePreferences: vi.fn(),
  saveSelection: vi.fn(),
}))

vi.mock('../api/collection', () => ({
  collectionJobDetail: vi.fn(),
  collectionResultSummaries: vi.fn(async () => []),
  collectionTask: vi.fn(),
  continueCollectionTask: vi.fn(),
  createCollectionTask: vi.fn(),
  currentCollectionTask: mocks.currentCollectionTask,
  getCollectionConfig: mocks.getCollectionConfig,
  pauseCollectionTask: vi.fn(),
  runCollectionTask: vi.fn(),
}))

vi.mock('../api/settings', () => ({
  BOSS_ACTIVITY_EVENT: 'jw:boss-activity',
  WORKSPACE_MODE_EVENT: 'jw:workspace-mode',
  clearRiskCooldown: vi.fn(),
  getChromeCdpConfig: vi.fn(async () => ({ cdp_url: 'http://127.0.0.1:9223', shell_label: 'Windows PowerShell' })),
  getRiskCooldown: vi.fn(async () => null),
  getWorkspaceMode: mocks.getWorkspaceMode,
  notifyActivityPlatformChanged: vi.fn(),
  notifyBossActivityChanged: vi.fn(),
  saveJobNote: vi.fn(),
  saveResumeDefaults: vi.fn(),
}))

vi.mock('../components/candidate/FactEditor.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/candidate/ImportPreview.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/candidate/PreferenceEditor.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/candidate/SelectionEditor.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/candidate/MasterPreviewDialog.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/candidate/ResumeModeExamplesDialog.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/collection/SearchForm.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/collection/AdvancedSettings.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/collection/TaskProgress.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/collection/JobDetailDialog.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('../components/materials/MaterialPanel.vue', () => ({ default: defineComponent({ render: () => h('div', { class: 'material-panel-stub' }) }) }))
vi.mock('../components/materials/MockInterviewPanel.vue', () => ({ default: defineComponent({ render: () => h('div', { class: 'mock-interview-stub' }) }) }))
vi.mock('../components/sending/ApprovalPanel.vue', () => ({ default: defineComponent({ render: () => h('div', { class: 'approval-panel-stub' }) }) }))
vi.mock('../components/materials/ResumePreview.vue', () => ({ default: defineComponent({ render: () => h('div', { class: 'resume-preview-stub' }) }) }))
vi.mock('../components/materials/InterviewArchivePanel.vue', () => ({
  default: defineComponent({
    name: 'InterviewArchivePanel',
    emits: ['updated', 'go-mock-interview'],
    setup(_props, { emit }) {
      return () =>
        h(
          'button',
          {
            type: 'button',
            class: 'emit-go-mock-btn',
            onClick: () => emit('go-mock-interview'),
          },
          '触发前往模拟面试',
        )
    },
  }),
}))

vi.mock('element-plus', () => {
  const pass = (tag = 'div', cls?: string) =>
    defineComponent({
      props: {
        modelValue: [String, Number, Boolean, Array],
        title: String,
        description: String,
        type: String,
        name: String,
        label: String,
        size: String,
        effect: String,
        closable: Boolean,
        top: String,
      },
      emits: ['update:modelValue', 'change', 'click'],
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: cls, 'data-name': props.name, 'data-top': props.top, ...attrs }, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            slots.title?.(),
            slots.header?.({ titleId: 't', titleClass: 'tc' }),
            slots.default?.(),
            slots.reference?.(),
            slots.footer?.(),
          ])
      },
    })

  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, text: Boolean, disabled: Boolean, loading: Boolean, href: String, tag: String },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'button',
          {
            ...attrs,
            type: 'button',
            disabled: props.disabled || props.loading,
            onClick: (e: unknown) => emit('click', e),
          },
          slots.default?.(),
        )
    },
  })

  const ElTabs = defineComponent({
    props: { modelValue: String },
    emits: ['update:modelValue'],
    setup(props, { slots, attrs }) {
      return () => h('div', { ...attrs, class: ['el-tabs-stub', attrs.class], 'data-active-tab': props.modelValue }, slots.default?.())
    },
  })

  const ElDialog = defineComponent({
    props: { modelValue: Boolean, title: String, top: String, width: String },
    emits: ['update:modelValue'],
    setup(props, { slots, attrs }) {
      return () =>
        props.modelValue
          ? h('div', { class: 'el-dialog-stub', 'data-top': props.top, ...attrs }, [
              slots.header?.({ titleId: 't', titleClass: 'tc' }),
              slots.default?.(),
              slots.footer?.(),
            ])
          : null
    },
  })

  const ElDrawer = defineComponent({
    props: { modelValue: Boolean, size: String },
    emits: ['update:modelValue'],
    setup(props, { slots, attrs }) {
      return () =>
        props.modelValue
          ? h('div', { class: 'el-drawer-stub', ...attrs }, [slots.header?.(), slots.default?.()])
          : null
    },
  })

  return {
    ElAlert: pass('div', 'el-alert-stub'),
    ElButton,
    ElCard: pass('div', 'el-card-stub'),
    ElCheckbox: pass('label', 'el-checkbox-stub'),
    ElDialog,
    ElDrawer,
    ElEmpty: pass('div', 'el-empty-stub'),
    ElInput: pass('input', 'el-input-stub'),
    ElInputNumber: pass('input', 'el-input-number-stub'),
    ElMessage: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
    ElOption: pass('option'),
    ElPopconfirm: pass('div'),
    ElProgress: pass('div'),
    ElSelect: pass('select'),
    ElSkeleton: pass('div'),
    ElTable: pass('table'),
    ElTableColumn: pass('col'),
    ElTabPane: pass('div', 'el-tab-pane-stub'),
    ElTabs,
    ElTag: pass('span', 'el-tag-stub'),
  }
})

interface TestNode {
  tag?: string
  text?: string
  props: Record<string, any>
  style: Record<string, string>
  parent?: TestNode
  children: TestNode[]
}

function node(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, style: { display: '' }, children: [] }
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

function hasClass(target: TestNode, cls: string): boolean {
  const raw = target.props.class
  if (typeof raw === 'string') return raw.split(/\s+/).includes(cls)
  if (Array.isArray(raw)) return raw.includes(cls)
  return false
}

async function clientTsComponent(component: Component, source: string, filename: string) {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', hoistStatic: false, bindingMetadata: bindings, expressionPlugins: ['typescript'] },
  })
  expect(errors).toEqual([])
  const stripped = await transformWithEsbuild(code, `${filename}.ts`, { loader: 'ts' })
  return { ...component, render: new Function('Vue', stripped.code)(Vue) }
}

function createMemorySessionStorage() {
  const store = new Map<string, string>()
  return {
    getItem: vi.fn((k: string) => store.get(k) ?? null),
    setItem: vi.fn((k: string, v: string) => { store.set(k, v) }),
    removeItem: vi.fn((k: string) => { store.delete(k) }),
    clear: vi.fn(() => { store.clear() }),
  }
}

function makeBoardItem(overrides: Partial<BoardItem> = {}): BoardItem & { followup: Followup } {
  return {
    job_id: 201,
    review_item_id: 301,
    title: '全栈研发工程师',
    company: '星图科技',
    city: '上海',
    salary: '25-40K',
    platform: 'liepin',
    detail_url: 'https://www.liepin.com/job/201.shtml',
    has_updates: false,
    latest_failure: '',
    send_type: null,
    latest_greeting: null,
    capabilities: {
      can_open_source_url: true,
      can_send_via_connector: false,
      can_monitor_chat: false,
    },
    review: {
      decision_type: 'full',
      role_summary: '主导核心服务研发',
      primary_reason: '匹配度高',
      early_exit_type: null,
      early_exit_reason: null,
      jd_hard_gaps: [],
    },
    projection: {
      base_score: 84,
      total_adjustment: 0,
      final_score: 84,
      eligible: true,
      excluded_by_bottom_line: false,
    },
    followup: {
      job_id: 201,
      status: 'pending_contact',
      version_seq: 1,
      status_updated_at: '2026-12-28T09:00:00+08:00',
    },
    ...overrides,
  } as unknown as BoardItem & { followup: Followup }
}

afterEach(() => {
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

describe('Card B UX polish', () => {
  it('router scrollBehavior resets scroll to top on navigation', () => {
    const sb = router.options.scrollBehavior
    expect(typeof sb).toBe('function')
    expect(sb!({} as any, {} as any, null)).toEqual({ top: 0 })
  })

  it('MasterGuideBanner defaults to collapsed and toggles cleanly on click', async () => {
    const comp = await clientTsComponent(MasterGuideBanner, masterGuideSource, 'MasterGuideBanner.vue')
    const { root, unmount } = mount(
      h(comp, {
        facts: {
          schema_version: 2,
          basics: { name: '张三' },
          work_experiences: [],
          projects: [],
          educations: [],
          skills: [],
        },
      }),
    )
    try {
      const body = findNodes(root, n => hasClass(n, 'guide-body'))[0]
      expect(body.style.display).toBe('none')
      expect(collectText(root)).toContain('展开提示')

      const toggleBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '展开提示')[0]
      toggleBtn.props.onClick()
      await Vue.nextTick()

      expect(collectText(root)).toContain('收起提示')
      expect(findNodes(root, n => hasClass(n, 'guide-body'))[0].style.display).toBe('')
    } finally {
      unmount()
    }
  })

  it('MasterPreviewDialog configures master-preview-dialog class and top="4vh" with viewport-bounded height', () => {
    expect(masterPreviewSource).toContain('class="master-preview-dialog"')
    expect(masterPreviewSource).toContain('top="4vh"')
    expect(masterPreviewSource).toContain('max-height:92vh')
    expect(masterPreviewSource).toContain('height:min(58vh,500px)')
  })

  it('CandidateProfileView shows jump button when selection is unconfirmed and switches to selection tab', async () => {
    const storage = createMemorySessionStorage()
    vi.stubGlobal('window', { sessionStorage: storage })
    mocks.getCurrentProfile.mockResolvedValue({
      facts: { id: 'fact-1', payload: { schema_version: 2, basics: { name: '张三' }, work_experiences: [], projects: [], educations: [], skills: [] } },
      preferences: { id: 'pref-1', payload: {} },
      selection: { id: 'sel-1', payload: { display_counts_confirmed: false, projects: [], work_experiences: [], fixed_skill_ids: [], candidate_skill_ids: [], project_display_count: 0, project_item_display_count: 0, skill_display_count: 0, work_item_display_count: 0 } },
    })

    const comp = await clientTsComponent(CandidateProfileView, candidateProfileSource, 'CandidateProfileView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('立即前往简历选择 →')
      })
      const tabsEl = () => findNodes(root, n => hasClass(n, 'el-tabs-stub'))[0]
      expect(tabsEl().props['data-active-tab']).toBe('facts')

      const jumpBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '立即前往简历选择 →')[0]
      jumpBtn.props.onClick()
      await Vue.nextTick()

      expect(tabsEl().props['data-active-tab']).toBe('selection')
      expect(collectText(root)).not.toContain('立即前往简历选择 →')
    } finally {
      unmount()
    }
  })

  it('OverviewView includes 简历选择确认 when readiness.selection_saved is false', async () => {
    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      open: vi.fn(),
    })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
      readiness: {
        facts_saved: true,
        preferences_saved: true,
        selection_saved: false,
        profile_ready: false,
        api_key_configured: true,
        chrome_cdp_url: 'http://127.0.0.1:9223',
        adapter_mode: 'fixture',
        boss_connector_enabled: false,
      },
      funnel: {
        active_jobs: 0,
        screened_jobs: 0,
        passed_jobs: 0,
        early_exit_jobs: 0,
        contacted_jobs: 0,
        replied_jobs: 0,
        pass_rate: 0,
        reply_rate: 0,
        threshold: 75,
        status_counts: {
          pending_contact: 0, awaiting_reply: 0, communicating: 0, interviewable: 0,
          offer: 0, rejected: 0, hidden: 0, early_exit: 0,
        },
      },
      boss_activity: { date: '2026-12-28', list_used: 0, list_limit: 60, list_level: 'normal', detail_used: 0, detail_limit: 150, detail_level: 'normal', jobs_added_today: 0, sent_today: 0, sent_limit: 100, sent_level: 'normal' },
      sending_window: { window_enabled: true, allowed: true, message: '允许发送', next_window_text: '', send_windows: [] },
      recent_hr_replies: [],
      monitor_summary: { auto_enabled: false, interval_minutes: 15, scans_today: 0, daily_scan_limit: 40, last_scan_at: null, safety_alert: '' },
    }), { status: 200 })))

    const comp = await clientTsComponent(OverviewView, overviewSource, 'OverviewView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('简历选择确认')
      })
      expect(collectText(root)).toContain('1. 导入简历并保存候选人资料与偏好（含简历选择确认）')
    } finally {
      unmount()
    }
  })

  it('BoardJobCard renders up to 3 jd_hard_gaps with +N overflow, hides empty, and localizes latest_failure', async () => {
    const comp = await clientTsComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')

    const withGaps = mount(
      h(comp, {
        item: makeBoardItem({
          latest_failure: 'MODEL_TIMEOUT',
          review: {
            decision_type: 'full',
            role_summary: '主导后端',
            primary_reason: '匹配',
            early_exit_type: null,
            early_exit_reason: null,
            jd_hard_gaps: ['需 5 年 K8s', '需 Go 语言', '需英文流利', '需硕士学历', '  '],
          } as any,
        }),
        status: 'pending_contact',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [],
      }),
    )
    try {
      const strip = findNodes(withGaps.root, n => hasClass(n, 'hard-gaps-strip'))
      expect(strip).toHaveLength(1)
      const stripText = collectText(strip[0])
      expect(stripText).toContain('JD 硬缺口：')
      expect(stripText).toContain('需 5 年 K8s')
      expect(stripText).toContain('需 Go 语言')
      expect(stripText).toContain('需英文流利')
      expect(stripText).not.toContain('需硕士学历')
      expect(stripText).toContain('+1')
      expect(collectText(withGaps.root)).toContain(`最近重筛失败：${MATERIAL_ERROR_LABELS.MODEL_TIMEOUT}`)
    } finally {
      withGaps.unmount()
    }

    const emptyGaps = mount(
      h(comp, {
        item: makeBoardItem({ latest_failure: 'BATCH_STOPPED' }),
        status: 'pending_contact',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [],
      }),
    )
    try {
      expect(findNodes(emptyGaps.root, n => hasClass(n, 'hard-gaps-strip'))).toHaveLength(0)
      expect(collectText(emptyGaps.root)).toContain(`最近重筛失败：${MATERIAL_ERROR_LABELS.BATCH_STOPPED}`)
    } finally {
      emptyGaps.unmount()
    }
  })

  it('JobWorkspaceDrawer shows 1-line read-only reassurance for non-BOSS job and switches tab on go-mock-interview', async () => {
    const onUpdateActiveTab = vi.fn()
    const comp = await clientTsComponent(JobWorkspaceDrawer, workspaceDrawerSource, 'JobWorkspaceDrawer.vue')
    const { root, unmount } = mount(
      h(comp, {
        modelValue: true,
        job: makeBoardItem(),
        activeTab: 'interview_archive',
        bossConnectorEnabled: true,
        'onUpdate:activeTab': onUpdateActiveTab,
      }),
    )
    try {
      const hint = findNodes(root, n => hasClass(n, 'drawer-readonly-hint'))
      expect(hint).toHaveLength(1)
      expect(collectText(hint[0])).toContain('当前为只读/手动投递岗位')

      const emitBtn = findNodes(root, n => hasClass(n, 'emit-go-mock-btn'))[0]
      emitBtn.props.onClick()
      expect(onUpdateActiveTab).toHaveBeenCalledWith('interview')
    } finally {
      unmount()
    }
  })

  it('formatShortFactId truncates long UUIDs and preserves short IDs; ResumeWorkspaceDialog defaults side-by-side on wide screens', async () => {
    expect(formatShortFactId('pc1')).toBe('pc1')
    expect(formatShortFactId('12345678901234')).toBe('12345678901234')
    expect(formatShortFactId('12345678901234567890')).toBe('1234567890…')

    const storage = createMemorySessionStorage()
    vi.stubGlobal('window', { innerWidth: 1280, sessionStorage: storage })

    const comp = await clientTsComponent(ResumeWorkspaceDialog, resumeWorkspaceSource, 'ResumeWorkspaceDialog.vue')
    const { root, unmount } = mount(
      h(comp, {
        modelValue: true,
        resume: {
          id: 'res-1',
          request_id: 'req-1',
          parent_version_id: null,
          content: { template_flow: 'general-v1', projects: [], work_experiences: [], skills: [] },
          artifact: { html: { bytes: 1, sha256: 'a' }, pdf: { bytes: 1, sha256: 'b', page_count: 1, a4_points: [595, 842] }, pages: [] },
          created_at: '2026-12-28',
        },
        material: null,
        busy: false,
        isReflowing: false,
        workspaceError: '',
        syncTick: 0,
      }),
    )
    try {
      const grid = findNodes(root, n => hasClass(n, 'workspace-grid'))[0]
      expect(hasClass(grid, 'side-by-side')).toBe(true)

      const toggleBtn = findNodes(root, n => hasClass(n, 'layout-mode-toggle'))[0]
      expect(collectText(toggleBtn).trim()).toBe('切换为上下排布')
      toggleBtn.props.onClick()
      await Vue.nextTick()

      expect(hasClass(findNodes(root, n => hasClass(n, 'workspace-grid'))[0], 'stacked')).toBe(true)
      expect(storage.setItem).toHaveBeenCalledWith('jw:resume-workspace:layout-mode', JSON.stringify('stacked'))
    } finally {
      unmount()
    }
  })

  it('CollectionResults uses 本次自动采集结果 and CollectionView warns in pure mode when auto collection expands', async () => {
    const resultsComp = await clientTsComponent(CollectionResults, collectionResultsSource, 'CollectionResults.vue')
    const resultsMounted = mount(h(resultsComp, { results: [] }))
    try {
      const text = collectText(resultsMounted.root)
      expect(text).toContain('本次自动采集结果')
      expect(text).toContain('本次自动采集尚无新增岗位')
      expect(text).not.toContain('合格入库结果')
    } finally {
      resultsMounted.unmount()
    }

    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      setInterval: vi.fn(() => 1),
      clearInterval: vi.fn(),
    })
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: false, source: 'default_pure' })
    mocks.getCollectionConfig.mockResolvedValue({
      cities: { 北京: '1' },
      options: { accepted_types: [], salary_band: [], experience: [], education: [], company_size: [] },
      defaults: { max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150, refresh_existing_jobs: false, refresh_encounter_interval: 5, skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false },
      platforms: {},
    })
    mocks.currentCollectionTask.mockResolvedValue(null)

    const viewComp = await clientTsComponent(CollectionView, collectionViewSource, 'CollectionView.vue')
    const viewMounted = mount(h(viewComp))
    try {
      await vi.waitFor(() => {
        expect(collectText(viewMounted.root)).toContain('展开自动采集')
      })
      const expandBtn = findNodes(viewMounted.root, n => n.tag === 'button' && collectText(n).trim() === '展开自动采集')[0]
      expandBtn.props.onClick()
      await Vue.nextTick()

      const alertText = collectText(viewMounted.root)
      expect(alertText).toContain('当前处于纯净通用模式，设置页的 Chrome 调试口配置已隐藏')
      expect(alertText).toContain('前往开启连接器 →')
    } finally {
      viewMounted.unmount()
    }
  })
})
