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
  getChromeCdpConfig: vi.fn(),
  saveChromeCdpConfig: vi.fn(),
  testChromeCdp: vi.fn(),
  getKeyStatus: vi.fn(),
  saveKey: vi.fn(),
  deleteKey: vi.fn(),
  testApiKey: vi.fn(),
  getModelProviderConfig: vi.fn(),
  saveModelProviderConfig: vi.fn(),
  resetModelProviderConfig: vi.fn(),
  getResumeDefaults: vi.fn(),
  saveResumeDefaults: vi.fn(),
  resetResumeDefaults: vi.fn(),
  getBossDailyActivity: vi.fn(),
  clearRiskCooldown: vi.fn(),
  materialHistory: vi.fn(),
  materialRequest: vi.fn(),
  materialConfig: vi.fn(),
  editGreeting: vi.fn(),
  regenerateGreeting: vi.fn(),
  approveSending: vi.fn(),
  runSendingBatch: vi.fn(),
  sendingConfig: vi.fn(),
  recentSending: vi.fn(),
  sendingBatchSummary: vi.fn(),
  interviewRecords: vi.fn(),
  interviewResumes: vi.fn(),
  extractInterviewGaps: vi.fn(),
  deleteInterviewRecord: vi.fn(),
  createInterviewRecord: vi.fn(),
  updateInterviewRecord: vi.fn(),
  prepareInterview: vi.fn(),
}))

const routeState = reactive({ fullPath: '/settings' })

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('../api/settings', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/settings')>()
  return {
    ...actual,
    getChromeCdpConfig: mocks.getChromeCdpConfig,
    saveChromeCdpConfig: mocks.saveChromeCdpConfig,
    testChromeCdp: mocks.testChromeCdp,
    getKeyStatus: mocks.getKeyStatus,
    saveKey: mocks.saveKey,
    deleteKey: mocks.deleteKey,
    testApiKey: mocks.testApiKey,
    getModelProviderConfig: mocks.getModelProviderConfig,
    saveModelProviderConfig: mocks.saveModelProviderConfig,
    resetModelProviderConfig: mocks.resetModelProviderConfig,
    getResumeDefaults: mocks.getResumeDefaults,
    saveResumeDefaults: mocks.saveResumeDefaults,
    resetResumeDefaults: mocks.resetResumeDefaults,
    getBossDailyActivity: mocks.getBossDailyActivity,
    clearRiskCooldown: mocks.clearRiskCooldown,
  }
})

vi.mock('../api/materials', () => ({
  materialHistory: mocks.materialHistory,
  materialRequest: mocks.materialRequest,
  materialConfig: mocks.materialConfig,
  editGreeting: mocks.editGreeting,
  regenerateGreeting: mocks.regenerateGreeting,
  previewPage: (id: string, page: number) => `/api/materials/${id}/page/${page}`,
  downloadResume: vi.fn(),
  downloadResumePng: vi.fn(),
  interviewRecords: mocks.interviewRecords,
  interviewResumes: mocks.interviewResumes,
  extractInterviewGaps: mocks.extractInterviewGaps,
  deleteInterviewRecord: mocks.deleteInterviewRecord,
  createInterviewRecord: mocks.createInterviewRecord,
  updateInterviewRecord: mocks.updateInterviewRecord,
  prepareInterview: mocks.prepareInterview,
}))

vi.mock('../api/sending', () => ({
  approveSending: mocks.approveSending,
  runSendingBatch: mocks.runSendingBatch,
  sendingConfig: mocks.sendingConfig,
  recentSending: mocks.recentSending,
  sendingBatchSummary: mocks.sendingBatchSummary,
}))

vi.mock('element-plus', () => {
  const makeStub = (tag = 'div', name?: string) =>
    defineComponent({
      name,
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
            'data-loading': props.loading ? 'true' : 'false',
            onClick: () => emit('click'),
          },
          slots.default?.(),
        )
    },
  })
  const ElInput = defineComponent({
    props: { modelValue: String, type: String, placeholder: String, maxlength: [String, Number], rows: Number, showWordLimit: Boolean, clearable: Boolean, showPassword: Boolean },
    emits: ['update:modelValue', 'input'],
    setup(props, { emit, attrs }) {
      return () =>
        h(props.type === 'textarea' ? 'textarea' : 'input', {
          ...attrs,
          type: props.type,
          value: props.modelValue ?? '',
          placeholder: props.placeholder,
          onInput: (val: unknown) => {
            const next = typeof val === 'string' ? val : ((val as { target?: { value?: string } })?.target?.value ?? '')
            emit('update:modelValue', next)
            emit('input', next)
          },
        })
    },
  })
  const ElInputNumber = defineComponent({
    props: { modelValue: Number, min: Number, max: Number, step: Number, precision: Number, stepStrictly: Boolean, size: String, disabled: Boolean },
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () =>
        h('input', {
          ...attrs,
          type: 'number',
          value: props.modelValue ?? '',
          'data-precision': props.precision,
          'data-step-strictly': props.stepStrictly,
          disabled: props.disabled,
          onInput: (val: unknown) => emit('update:modelValue', val),
        })
    },
  })
  const ElAlert = defineComponent({
    props: { title: String, type: String, closable: Boolean },
    emits: ['close'],
    setup(props, { slots, attrs }) {
      return () =>
        h('div', { ...attrs, class: ['el-alert-stub', `el-alert--${props.type ?? 'info'}`, attrs.class], 'data-title': props.title ?? '' }, [
          props.title ? h('span', props.title) : null,
          slots.default?.(),
        ])
    },
  })
  const ElDialog = defineComponent({
    props: { modelValue: Boolean, title: String, width: String },
    emits: ['update:modelValue'],
    setup(props, { slots, attrs }) {
      return () => (props.modelValue ? h('div', { ...attrs, class: ['el-dialog-stub', attrs.class], 'data-title': props.title }, [slots.default?.(), slots.footer?.()]) : null)
    },
  })
  const ElDrawer = defineComponent({
    props: { modelValue: Boolean, title: String, size: String },
    emits: ['update:modelValue'],
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-drawer-stub', 'data-title': props.title }, slots.default?.()) : null)
    },
  })
  const ElCollapse = defineComponent({
    props: { modelValue: [Array, String] },
    emits: ['update:modelValue'],
    setup(props, { slots, emit }) {
      return () => h('div', { class: 'el-collapse-stub', 'data-model-value': JSON.stringify(props.modelValue ?? []), onToggle: (next: string[]) => emit('update:modelValue', next) }, slots.default?.())
    },
  })
  const ElCollapseItem = defineComponent({
    props: { title: String, name: String },
    setup(props, { slots }) {
      return () => h('div', { class: 'el-collapse-item-stub', 'data-name': props.name, 'data-title': props.title }, slots.default?.())
    },
  })
  const ElCheckbox = defineComponent({
    props: { modelValue: Boolean, disabled: Boolean },
    emits: ['update:modelValue', 'change'],
    setup(props, { slots, emit }) {
      return () =>
        h('label', [
          h('input', {
            type: 'checkbox',
            checked: props.modelValue,
            disabled: props.disabled,
            onChange: (next: unknown) => {
              const checked = typeof next === 'boolean' ? next : Boolean((next as { target?: { checked?: boolean } })?.target?.checked)
              emit('update:modelValue', checked)
              emit('change', checked)
            },
          }),
          slots.default?.(),
        ])
    },
  })
  const ElSelect = defineComponent({
    props: { modelValue: [String, Number], disabled: Boolean, placeholder: String },
    emits: ['update:modelValue', 'change'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h('select', {
          ...attrs,
          value: props.modelValue ?? '',
          'data-placeholder': props.placeholder ?? '',
          placeholder: props.placeholder,
          disabled: props.disabled,
          onChange: (val: unknown) => {
            const next = typeof val === 'string' || typeof val === 'number' ? val : ((val as { target?: { value?: string } })?.target?.value ?? '')
            emit('update:modelValue', next)
            emit('change', next)
          },
        }, slots.default?.())
    },
  })
  const ElOption = defineComponent({
    props: { label: String, value: [String, Number] },
    setup(props) {
      return () => h('option', { value: props.value }, props.label)
    },
  })
  const ElPopconfirm = defineComponent({
    props: { title: String, confirmButtonText: String },
    emits: ['confirm'],
    setup(_props, { slots, emit }) {
      return () => h('div', { class: 'el-popconfirm-stub', onConfirm: () => emit('confirm') }, slots.reference?.())
    },
  })
  const ElSkeleton = defineComponent({ setup: () => () => h('div', { class: 'el-skeleton-stub' }) })
  const ElTag = defineComponent({
    props: { type: String, size: String, effect: String },
    setup(_props, { slots }) {
      return () => h('span', { class: 'el-tag-stub' }, slots.default?.())
    },
  })
  const ElEmpty = defineComponent({ props: { description: String }, setup: props => () => h('div', props.description ?? '') })
  const ElCard = makeStub('div', 'ElCard')
  const ElForm = makeStub('form', 'ElForm')
  const ElFormItem = defineComponent({
    props: { label: String },
    setup(props, { slots }) {
      return () => h('div', { class: 'el-form-item-stub', 'data-label': props.label }, slots.default?.())
    },
  })
  const ElSwitch = defineComponent({
    props: { modelValue: Boolean, disabled: Boolean },
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () => h('input', { ...attrs, type: 'checkbox', checked: props.modelValue, onChange: (val: boolean) => emit('update:modelValue', val) })
    },
  })
  return {
    ElAlert,
    ElButton,
    ElCard,
    ElCheckbox,
    ElCollapse,
    ElCollapseItem,
    ElDialog,
    ElDrawer,
    ElEmpty,
    ElForm,
    ElFormItem,
    ElInput,
    ElInputNumber,
    ElOption,
    ElPopconfirm,
    ElSelect,
    ElSkeleton,
    ElSwitch,
    ElTag,
    ElMessage: {
      success: mocks.elSuccess,
      error: mocks.elError,
      info: mocks.elInfo,
      warning: mocks.elWarning,
    },
  }
})

import ChromeCdpCard from './settings/ChromeCdpCard.vue'
import chromeCdpCardSource from './settings/ChromeCdpCard.vue?raw'
import ModelProviderCard from './settings/ModelProviderCard.vue'
import modelProviderCardSource from './settings/ModelProviderCard.vue?raw'
import ResumeDefaultsCard from './settings/ResumeDefaultsCard.vue'
import resumeDefaultsCardSource from './settings/ResumeDefaultsCard.vue?raw'
import ResumeWorkspaceDialog from './materials/ResumeWorkspaceDialog.vue'
import resumeWorkspaceDialogSource from './materials/ResumeWorkspaceDialog.vue?raw'
import MasterPreviewDialog from './candidate/MasterPreviewDialog.vue'
import masterPreviewDialogSource from './candidate/MasterPreviewDialog.vue?raw'
import ReviewDetailDrawer from './reviews/ReviewDetailDrawer.vue'
import reviewDetailDrawerSource from './reviews/ReviewDetailDrawer.vue?raw'
import GreetingEditor from './materials/GreetingEditor.vue'
import greetingEditorSource from './materials/GreetingEditor.vue?raw'
import ApprovalPanel from './sending/ApprovalPanel.vue'
import approvalPanelSource from './sending/ApprovalPanel.vue?raw'
import InterviewArchivePanel from './materials/InterviewArchivePanel.vue'
import interviewArchivePanelSource from './materials/InterviewArchivePanel.vue?raw'
import MockInterviewPanel from './materials/MockInterviewPanel.vue'
import mockInterviewPanelSource from './materials/MockInterviewPanel.vue?raw'
import BossActivityBar from './BossActivityBar.vue'
import bossActivityBarSource from './BossActivityBar.vue?raw'
import BoardTopNConfirmDialog from './board/BoardTopNConfirmDialog.vue'
import boardTopNDialogSource from './board/BoardTopNConfirmDialog.vue?raw'
import BoardToolbar from './board/BoardToolbar.vue'
import boardToolbarSource from './board/BoardToolbar.vue?raw'
import AdvancedSettings from './collection/AdvancedSettings.vue'
import advancedSettingsSource from './collection/AdvancedSettings.vue?raw'
import { BOARD_MATERIAL_BATCH_KEY, createBoardBatchController } from './board/boardBatchController'
import { latestReflowFailureMessage } from './materials/materialPanelModel'
import {
  collectionStopReasonLabel,
  materialErrorLabel,
  riskCooldownModuleLabel,
  sendErrorLabel,
} from '../utils/labels'
import {
  DEFAULT_SCREENING_STATE,
  loadScreeningViewState,
  SCREENING_STATE_KEY,
} from '../utils/screeningPrefs'
import type { MaterialLayout, MaterialRequest, ResumeVersion } from '../types/materials'
import type { ReviewItemDetail } from '../types/reviews'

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

async function flush(turns = 8) {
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
  }
}

function createSessionStorageMock(seed: Record<string, string> = {}) {
  const store = new Map(Object.entries(seed))
  return {
    getItem: vi.fn((key: string) => store.get(key) ?? null),
    setItem: vi.fn((key: string, val: string) => { store.set(key, val) }),
    removeItem: vi.fn((key: string) => { store.delete(key) }),
    clear: vi.fn(() => { store.clear() }),
  }
}

function makeResumeVersion(id = 'rv-1'): ResumeVersion {
  return {
    id,
    version_no: 1,
    parent_version_id: null,
    job_id: 1,
    status: 'completed',
    content: { template_flow: 'general-v1', projects: [], work_experiences: [], skills: [] },
    artifact: {
      pages: [{ page: 1, path: 'p1.png', sha256: 'abc' }],
      pdf: { path: 'r.pdf', page_count: 1, sha256: 'def' },
      page_fit: { applied_layout: { font_size_px: 12, line_height: 1.42, page_margin_mm: 11, theme_id: 'classic-blue' } },
    },
    created_at: '2026-12-27T00:00:00Z',
  } as unknown as ResumeVersion
}

function makeReviewDetail(id: number): ReviewItemDetail {
  return {
    id,
    status: 'success',
    created_at: '2026-12-27T00:00:00Z',
    finished_at: '2026-12-27T00:01:00Z',
    input_summary: {
      job: { title: `岗位 ${id}`, company: '公司A', city: '上海', salary: '20K', employment_type: 'full_time', jd_text: `JD ${id}` },
      candidate_facts: [],
      preferences: { priorities: [], bottom_lines: [] },
      switches: { consider_ai_assistance: true },
    },
    review: {
      decision_type: 'full',
      role_summary: '后端研发',
      scores: { core_responsibility_match: 38, transferable_capability: 20, hard_requirements_match: 12, tools_industry_match: 10 },
      base_score: 80,
      primary_reason: '匹配良好',
      bottom_line_checks: [],
      bonus_checks: [],
      benefits: { work_schedule: { category: 'double_day_off', basis: '' }, social_insurance_housing_fund: { category: 'full', basis: '' } },
    },
  }
}

afterEach(() => {
  while (activeUnmounts.length) activeUnmounts.pop()?.()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('Card 3 component & util boundary coverage (Domains 1, 2, 3, 4, 5, 7, 8)', () => {
  it('Domain 8 (P1-21): maps all 9 internal error codes to Chinese and defaults empty cooldown module to 平台交互', () => {
    const codes = [
      'LOCAL_REFLOW_FAILED',
      'MATERIAL_GENERATION_FAILED',
      'GREETING_CORRECTION_REQUEST_FAILED',
      'BOSS_LIST_PARSE_FAILED',
      'REAL_PLATFORM_NOT_AUTHORIZED',
      'IPC_PROTOCOL_ERROR',
      'CDP_DISCONNECTED',
      'zhilian_split_context_missing',
      'INVALID_API_KEY',
    ]
    for (const code of codes) {
      const label = materialErrorLabel(code)
      expect(label).not.toBe(code)
      expect(/[\u4e00-\u9fa5]/.test(label)).toBe(true)
    }
    expect(collectionStopReasonLabel('zhilian_split_context_missing')).toContain('智联招聘')
    expect(sendErrorLabel('CDP_DISCONNECTED')).toContain('调试口')
    expect(riskCooldownModuleLabel('')).toBe('平台交互')
    expect(riskCooldownModuleLabel('   ')).toBe('平台交互')
  })

  it('Domain 3: falls back cleanly when sessionStorage screening prefs are corrupted or out of range', () => {
    vi.stubGlobal('window', {
      sessionStorage: createSessionStorageMock({ [SCREENING_STATE_KEY]: '{broken-json' }),
    })
    expect(loadScreeningViewState()).toEqual(DEFAULT_SCREENING_STATE)

    vi.stubGlobal('window', {
      sessionStorage: createSessionStorageMock({
        [SCREENING_STATE_KEY]: JSON.stringify({
          mode: 'invalid',
          quantity: 999,
          reasoningEffort: 'extreme',
          recordsPage: -5,
          recordsPageSize: 99,
        }),
      }),
    })
    expect(loadScreeningViewState()).toEqual(DEFAULT_SCREENING_STATE)
  })

  it('Domain 4 (P1-21): local reflow failure returns friendly Chinese message', () => {
    const failedReq = {
      id: 'req-1',
      mode: 'local_reflow',
      status: 'failed',
      error_code: 'LOCAL_REFLOW_FAILED',
    } as unknown as MaterialRequest
    const message = latestReflowFailureMessage([failedReq])
    expect(message).not.toBe('LOCAL_REFLOW_FAILED')
    expect(message).toContain('排版重排')
  })

  it('Domain 1 & 8 (P1-23): ChromeCdpCard rejects invalid URLs/ports, renders linux command, and shows multi-platform login hint', async () => {
    mocks.getChromeCdpConfig.mockResolvedValue({
      cdp_url: 'http://127.0.0.1:9223',
      source: 'default',
      saved_cdp_url: '',
      env_cdp_url: '',
      default_cdp_url: 'http://127.0.0.1:9223',
      port: 9223,
      launch_command: '',
      os_family: 'linux',
      shell_label: '终端（Shell）',
    })
    const Card = await clientTsComponent(ChromeCdpCard, chromeCdpCardSource, 'ChromeCdpCard.vue')
    const root = mountComp(Card)
    await flush()

    const text = collectText(root)
    expect(text).toContain('google-chrome --remote-debugging-port=9223')
    expect(text).toContain('猎聘')
    expect(text).toContain('前程无忧')
    expect(text).toContain('智联招聘')

    const input = findAll(root, n => n.tag === 'input')[0]
    const saveBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('保存地址'))[0]
    const invalidUrls = [
      'http://192.168.1.10:9223',
      'http://user:pass@127.0.0.1:9223',
      'https://127.0.0.1:9223',
      'http://127.0.0.1:0',
      'http://127.0.0.1:65536',
    ]
    for (const bad of invalidUrls) {
      input.props.onInput(bad)
      await flush(2)
      await saveBtn.props.onClick()
      await flush(2)
      expect(mocks.saveChromeCdpConfig).not.toHaveBeenCalled()
    }
    expect(mocks.elError).toHaveBeenCalled()
  })

  it('Domain 8 (P1-23): AdvancedSettings CDP input placeholder uses 9223', async () => {
    const Adv = await clientTsComponent(AdvancedSettings, advancedSettingsSource, 'AdvancedSettings.vue')
    const root = mountComp(Adv, {
      modelValue: {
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
      search: {
        filter_version: 2,
        keywords: [],
        cities: [],
        salary_band: null,
        accepted_types: [],
        experience: [],
        education: [],
        company_size: [],
        connector_mode: 'chrome',
        cdp_url: 'http://127.0.0.1:9223',
      },
    })
    await flush()
    const cdpInput = findAll(root, n => n.tag === 'input' && typeof n.props.placeholder === 'string')[0]
    expect(cdpInput?.props.placeholder).toBe('http://127.0.0.1:9223')
  })

  it('Domain 1 (Card 2 deferred): ModelProviderCard blocks whitespace-only API key without calling saveKey', async () => {
    mocks.getKeyStatus.mockResolvedValue({ configured: false, last_four: null, status: 'not_configured' })
    mocks.getModelProviderConfig.mockResolvedValue({
      provider_id: 'deepseek',
      base_url: 'https://api.deepseek.com',
      model: 'deepseek-flash',
      is_deepseek_official: true,
      source: 'default',
      updated_at: null,
      presets: [],
    })
    const Card = await clientTsComponent(ModelProviderCard, modelProviderCardSource, 'ModelProviderCard.vue')
    const root = mountComp(Card)
    await flush()

    const keyInput = findAll(root, n => n.tag === 'input' && n.props.type === 'password')[0]
    expect(keyInput).toBeDefined()
    keyInput.props.onInput('    \t  ')
    await flush(2)
    const saveKeyBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('保存或更换'))[0]
    await saveKeyBtn.props.onClick()
    await flush(2)
    expect(mocks.saveKey).not.toHaveBeenCalled()
    expect(mocks.elError).toHaveBeenCalledWith(expect.stringContaining('空白'))
  })

  it('Domain 2 (P1-17): BoardToolbar hides disabled-send alert in pure mode and boardBatchController skips recentSending', async () => {
    const Toolbar = await clientTsComponent(BoardToolbar, boardToolbarSource, 'BoardToolbar.vue')
    const root = mountComp(Toolbar, {
      status: 'pending_contact',
      search: '',
      platform: '',
      sort: 'score',
      statusCounts: null,
      data: null,
      selectedCount: 0,
      approvedCount: 0,
      materialMode: 'fixture',
      sendMode: 'disabled',
      sendModeMessage: '运行模式：已禁用。发送适配器已禁用。',
      batching: false,
      sendBusy: false,
      anyBatchRunning: false,
      topN: 5,
      topNPreparing: null,
      scanningReplies: false,
      sendingPolicy: null,
      sendWindowStatusText: '',
      monitorStatusText: '',
      error: '',
      safetyAlert: '',
      scanNotice: null,
      batchMessage: '',
      bossConnectorEnabled: false,
    })
    expect(collectText(root)).not.toContain('发送适配器已禁用')

    vi.stubGlobal('window', {
      sessionStorage: createSessionStorageMock({
        [BOARD_MATERIAL_BATCH_KEY]: JSON.stringify({ title: '批量定制', requestIds: ['m1'], jobIds: [1] }),
      }),
    })
    mocks.materialRequest.mockResolvedValue({ id: 'm1', job_id: 1, status: 'completed', resume_status: 'success', greeting_status: 'success' })
    const ctrl = createBoardBatchController({
      getConnectorEnabled: () => false,
      onMaterialComplete: vi.fn(),
      onSendCountIncrease: vi.fn(),
    })
    await ctrl.restoreActive()
    await flush()
    expect(mocks.recentSending).not.toHaveBeenCalled()
    expect(mocks.materialRequest).toHaveBeenCalledWith('m1')
    ctrl.dispose()
  })

  it('Domain 8 (P1-19): BoardTopNConfirmDialog displays effective platform filter in summary bar', async () => {
    const Dialog = await clientTsComponent(BoardTopNConfirmDialog, boardTopNDialogSource, 'BoardTopNConfirmDialog.vue')
    const root = mountComp(Dialog, {
      modelValue: true,
      preview: {
        kind: 'greeting',
        requestedCount: 5,
        search: '',
        platform: 'liepin',
        sort: 'score',
        existingReadyCount: 0,
        items: [],
      },
      submitting: false,
      disabled: false,
      sendingPolicy: null,
      sendWindowStatusText: '',
    })
    await flush()
    expect(collectText(root)).toContain('猎聘')
    expect(collectText(root)).not.toContain('全部待沟通岗位')
  })

  it('Domain 4 (P1-20): ResumeDefaultsCard rejects decimal/empty page margin and ResumeWorkspaceDialog always emits theme_id', async () => {
    mocks.getResumeDefaults.mockResolvedValue({
      theme_id: 'classic-blue',
      font_size_px: 12,
      line_height: 1.42,
      page_margin_mm: 11,
      source: 'default',
    })
    const DefaultsCard = await clientTsComponent(ResumeDefaultsCard, resumeDefaultsCardSource, 'ResumeDefaultsCard.vue')
    const defRoot = mountComp(DefaultsCard)
    await flush()
    const numInputs = findAll(defRoot, n => n.tag === 'input' && n.props.type === 'number')
    const marginInput = numInputs[2]
    expect(marginInput.props['data-precision']).toBe(0)
    expect(marginInput.props['data-step-strictly']).toBe(true)

    marginInput.props.onInput(11.5)
    await flush(2)
    const saveBtn = findAll(defRoot, n => n.tag === 'button' && collectText(n).includes('保存默认配置'))[0]
    await saveBtn.props.onClick()
    expect(mocks.saveResumeDefaults).not.toHaveBeenCalled()
    expect(mocks.elError).toHaveBeenCalled()

    const emitted: MaterialLayout[] = []
    const Dialog = await clientTsComponent(ResumeWorkspaceDialog, resumeWorkspaceDialogSource, 'ResumeWorkspaceDialog.vue')
    const wsRoot = mountComp(Dialog, {
      modelValue: true,
      resume: makeResumeVersion('rv-1'),
      material: { id: 'm-1', layout: { font_size_px: 12, line_height: 1.42, page_margin_mm: 11, theme_id: 'classic-blue' } },
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
      'onApply-layout': (layout: MaterialLayout) => emitted.push(layout),
    })
    await flush()
    const compactBtn = findAll(wsRoot, n => n.tag === 'button' && collectText(n).trim() === '紧凑')[0]
    expect(compactBtn).toBeDefined()
    compactBtn.props.onClick()
    await flush(2)
    expect(emitted[0]?.theme_id).toBe('classic-blue')
  })

  it('Domain 4: MasterPreviewDialog shows error without hanging loading and keeps iframe sandbox empty', async () => {
    const Dialog = await clientTsComponent(MasterPreviewDialog, masterPreviewDialogSource, 'MasterPreviewDialog.vue')
    const okRoot = mountComp(Dialog, { modelValue: true, loading: false, html: '<p>preview</p>', error: '', themeId: 'classic-blue' })
    const iframe = findAll(okRoot, n => n.tag === 'iframe')[0]
    expect(iframe?.props.sandbox).toBe('')

    const errRoot = mountComp(Dialog, { modelValue: true, loading: false, html: '', error: '渲染失败', themeId: 'ink-compact' })
    expect(collectText(errRoot)).toContain('渲染失败')
    const themeBtns = findAll(errRoot, n => n.tag === 'button' && n.props['data-preview-theme'])
    expect(themeBtns.every(b => !b.props.disabled)).toBe(true)
  })

  it('Domain 3: ReviewDetailDrawer collapses JD section when switching jobs', async () => {
    const Drawer = await clientTsComponent(ReviewDetailDrawer, reviewDetailDrawerSource, 'ReviewDetailDrawer.vue')
    const detailRef = Vue.ref<ReviewItemDetail | null>(makeReviewDetail(1))
    const Host = defineComponent({
      setup: () => () => h(Drawer, { modelValue: true, loading: false, error: '', detail: detailRef.value }),
    })
    const createApp = createHostRenderer()
    const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
    const app = createApp(Host)
    app.provide(ssrContextKey, {})
    app.mount(root)
    activeUnmounts.push(() => app.unmount())
    await flush()

    const collapse = findAll(root, n => String(n.props.class ?? '').includes('el-collapse-stub'))[0]
    collapse.props.onToggle(['jd'])
    await flush(2)
    expect(collapse.props['data-model-value']).toBe('["jd"]')

    detailRef.value = makeReviewDetail(2)
    await flush(2)
    expect(collapse.props['data-model-value']).toBe('[]')
  })

  it('Domain 5 (P0-7): ApprovalPanel drops stale materialHistory response on job switch and guards confirm re-entry', async () => {
    mocks.sendingConfig.mockResolvedValue({ mode: 'fixture', message: 'fixture' })
    const resolvers: Record<number, (val: MaterialRequest[]) => void> = {}
    mocks.materialHistory.mockImplementation((jobId: number) => new Promise(resolve => { resolvers[jobId] = resolve }))

    const Panel = await clientTsComponent(ApprovalPanel, approvalPanelSource, 'ApprovalPanel.vue')
    const jobIdRef = Vue.ref(101)
    const Host = defineComponent({
      setup: () => () => h(Panel, { jobId: jobIdRef.value, company: '公司', title: '岗位', embedded: true }),
    })
    const createApp = createHostRenderer()
    const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
    const app = createApp(Host)
    app.provide(ssrContextKey, {})
    app.mount(root)
    activeUnmounts.push(() => app.unmount())
    await flush()

    jobIdRef.value = 202
    await flush()
    resolvers[202]([
      {
        id: 'm202',
        resume_versions: [],
        greeting_versions: [{ id: 'g202', text: '岗位202招呼语', review_status: 'ready', evidence_ids: [] }],
      } as unknown as MaterialRequest,
    ])
    await flush()
    expect(collectText(root)).toContain('岗位202招呼语')

    // Stale job 101 arrives later -> must NOT overwrite job 202
    resolvers[101]([
      {
        id: 'm101',
        resume_versions: [],
        greeting_versions: [{ id: 'g101', text: '旧岗位101招呼语', review_status: 'ready', evidence_ids: [] }],
      } as unknown as MaterialRequest,
    ])
    await flush()
    expect(collectText(root)).toContain('岗位202招呼语')
    expect(collectText(root)).not.toContain('旧岗位101招呼语')

    // Re-entrant confirm guard
    let resolveApprove!: (val: unknown) => void
    mocks.approveSending.mockImplementation(() => new Promise(resolve => { resolveApprove = resolve }))
    mocks.runSendingBatch.mockResolvedValue([])
    const sendBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('确认本岗并发送'))[0]
    const p1 = sendBtn.props.onClick()
    const p2 = sendBtn.props.onClick()
    await flush(2)
    expect(mocks.approveSending).toHaveBeenCalledTimes(1)
    resolveApprove([{ batch_id: 'b-1' }])
    await Promise.all([p1, p2])
  })

  it('Domain 5 (P1-22): GreetingEditor clears error on switch and blocks re-entrant save', async () => {
    mocks.materialConfig.mockResolvedValue({ mode: 'fixture', real_model_authorized: false })
    let rejectEdit!: (err: Error) => void
    mocks.editGreeting.mockImplementationOnce(() => new Promise((_, reject) => { rejectEdit = reject }))

    const Editor = await clientTsComponent(GreetingEditor, greetingEditorSource, 'GreetingEditor.vue')
    const jobIdRef = Vue.ref(1)
    const greetingRef = Vue.ref({ id: 'g1', text: '你好1', review_status: 'ready', evidence_ids: [] })
    const Host = defineComponent({
      setup: () => () => h(Editor, { jobId: jobIdRef.value, requestId: 'r1', greeting: greetingRef.value, modelAvailable: true }),
    })
    const createApp = createHostRenderer()
    const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
    const app = createApp(Host)
    app.provide(ssrContextKey, {})
    app.mount(root)
    activeUnmounts.push(() => app.unmount())
    await flush()

    const saveBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('保存新版本'))[0]
    const p1 = saveBtn.props.onClick()
    const p2 = saveBtn.props.onClick()
    await flush(2)
    expect(mocks.editGreeting).toHaveBeenCalledTimes(1)
    rejectEdit(new Error('保存错误'))
    await Promise.all([p1, p2])
    await flush()
    expect(collectText(root)).toContain('保存错误')

    jobIdRef.value = 2
    greetingRef.value = { id: 'g2', text: '你好2', review_status: 'ready', evidence_ids: [] }
    await flush()
    expect(collectText(root)).not.toContain('保存错误')
  })

  it('Domain 5 (P1-22): InterviewArchivePanel discards stale extract gaps across job switch and resets form on deleting editing record', async () => {
    mocks.interviewResumes.mockResolvedValue({ resumes: [], preferred_resume_version_id: null, facts_fallback_available: false })
    mocks.interviewRecords.mockResolvedValue({
      items: [{ id: 9, round_name: '一面', interview_at: null, resume_version_id: null, notes_text: 'n', external_debrief_text: '复盘内容', exposed_gaps: ['并发'], created_at: '', updated_at: '' }],
      aggregated_exposed_gaps: ['并发'],
    })
    let resolveExtract!: (val: { exposed_gaps: string[] }) => void
    mocks.extractInterviewGaps.mockImplementation(() => new Promise(resolve => { resolveExtract = resolve }))
    mocks.deleteInterviewRecord.mockResolvedValue({ ok: true })

    const Panel = await clientTsComponent(InterviewArchivePanel, interviewArchivePanelSource, 'InterviewArchivePanel.vue')
    const jobIdRef = Vue.ref(11)
    const Host = defineComponent({
      setup: () => () => h(Panel, { jobId: jobIdRef.value, open: true }),
    })
    const createApp = createHostRenderer()
    const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
    const app = createApp(Host)
    app.provide(ssrContextKey, {})
    app.mount(root)
    activeUnmounts.push(() => app.unmount())
    await flush()

    // Enter edit mode for record 9
    const editBtn = findAll(root, n => n.tag === 'button' && collectText(n).trim() === '编辑')[0]
    editBtn.props.onClick()
    await flush()

    // Trigger async gap extraction then switch job before it resolves
    const extractBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('提取短板'))[0]
    const pendingExtract = extractBtn.props.onClick()
    jobIdRef.value = 22
    await flush()
    resolveExtract({ exposed_gaps: ['旧岗位短板'] })
    await pendingExtract
    await flush()
    expect(collectText(root)).not.toContain('旧岗位短板')

    // Re-enter edit on job 22 and delete the editing record -> form closes
    const editBtn2 = findAll(root, n => n.tag === 'button' && collectText(n).trim() === '编辑')[0]
    editBtn2.props.onClick()
    await flush()
    const popconfirms = findAll(root, n => String(n.props.class ?? '').includes('el-popconfirm-stub'))
    await popconfirms[0].props.onConfirm()
    await flush()
    expect(mocks.deleteInterviewRecord).toHaveBeenCalledWith(22, 9)
    expect(collectText(root)).not.toContain('保存修改')
  })

  it('Domain 5: MockInterviewPanel invalidates stale generated text when parameters change', async () => {
    mocks.interviewResumes.mockResolvedValue({
      resumes: [],
      preferred_resume_version_id: '__facts_master__',
      facts_fallback_available: true,
      facts_fallback_id: '__facts_master__',
      has_job_note: false,
      has_jd_hard_gaps: false,
      has_past_exposed_gaps: false,
    })
    mocks.prepareInterview.mockResolvedValue({
      interview_text: '模拟面试提示词内容XYZ',
      debrief_text: '复盘提示词内容',
      interview_char_count: 11,
      debrief_char_count: 7,
      settings_summary: {},
    })
    const Panel = await clientTsComponent(MockInterviewPanel, mockInterviewPanelSource, 'MockInterviewPanel.vue')
    const root = mountComp(Panel, { jobId: 77, embedded: true, open: true })
    await flush()

    const genBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('准备两份文本'))[0]
    await genBtn.props.onClick()
    await flush()
    expect(collectText(root)).toContain('模拟面试提示词内容XYZ')

    const roundSelect = findAll(root, n => n.tag === 'select')[1]
    expect(roundSelect).toBeDefined()
    roundSelect.props.onChange('round2')
    await flush()
    expect(collectText(root)).not.toContain('模拟面试提示词内容XYZ')
  })

  it('Domain 7 (P0-8): BossActivityBar shows error on clearCooldown failure and fetches once on success', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)
    const activeData = {
      platform: 'boss',
      display_name: 'BOSS直聘',
      supports_sending: true,
      date: '2026-12-27',
      list_used: 1,
      list_limit: 60,
      list_level: 'normal',
      detail_used: 2,
      detail_limit: 150,
      detail_level: 'normal',
      jobs_added_today: 1,
      sent_today: 0,
      sent_limit: 150,
      sent_level: 'normal',
      risk_cooldown: { active: true, remaining_seconds: 600, remaining_minutes: 10, module: 'collection', reason_code: 'safety_captcha', triggered_at: '', expires_at: '', message: '冷却中' },
    }
    mocks.getBossDailyActivity.mockResolvedValue(activeData)
    mocks.clearRiskCooldown.mockRejectedValueOnce(new Error('解除接口异常'))

    const Bar = await clientTsComponent(BossActivityBar, bossActivityBarSource, 'BossActivityBar.vue')
    const root = mountComp(Bar)
    await flush()

    const clearBtn = findAll(root, n => n.tag === 'button' && collectText(n).includes('解除冷却'))[0]
    await clearBtn.props.onClick()
    await flush()
    expect(mocks.elError).toHaveBeenCalledWith('解除接口异常')

    mocks.getBossDailyActivity.mockClear()
    mocks.clearRiskCooldown.mockResolvedValueOnce({ ...activeData.risk_cooldown, active: false, remaining_minutes: 0 })
    await clearBtn.props.onClick()
    await flush()
    expect(mocks.getBossDailyActivity).toHaveBeenCalledTimes(1)
  })

  it('BUG-3: BoardToolbar passes placeholder="全部平台" to .platform-select when platform is empty', async () => {
    const Toolbar = await clientTsComponent(BoardToolbar, boardToolbarSource, 'BoardToolbar.vue')
    const root = mountComp(Toolbar, {
      status: 'pending_contact',
      search: '',
      platform: '',
      sort: 'score',
      statusCounts: null,
      data: null,
      selectedCount: 0,
      approvedCount: 0,
      materialMode: 'fixture',
      sendMode: 'disabled',
      sendModeMessage: '',
      batching: false,
      sendBusy: false,
      anyBatchRunning: false,
      topN: 5,
      topNPreparing: null,
      scanningReplies: false,
      sendingPolicy: null,
      sendWindowStatusText: '',
      monitorStatusText: '',
      error: '',
      safetyAlert: '',
      scanNotice: null,
      batchMessage: '',
      bossConnectorEnabled: false,
    })
    await flush()
    const platformSelect = findAll(root, n => String(n.props.class ?? '').includes('platform-select'))[0]
    expect(platformSelect).toBeDefined()
    expect(platformSelect.props.placeholder).toBe('全部平台')
  })
})
