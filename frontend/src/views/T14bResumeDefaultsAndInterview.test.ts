import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, createSSRApp, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ID_INJECTION_KEY } from 'element-plus'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'
import ResumeDefaultsCard from '../components/settings/ResumeDefaultsCard.vue'
import resumeDefaultsCardSource from '../components/settings/ResumeDefaultsCard.vue?raw'
import MasterPreviewDialog from '../components/candidate/MasterPreviewDialog.vue'
import masterPreviewDialogSource from '../components/candidate/MasterPreviewDialog.vue?raw'
import MockInterviewPanel from '../components/materials/MockInterviewPanel.vue'
import mockInterviewPanelSource from '../components/materials/MockInterviewPanel.vue?raw'
import SettingsView from '../views/SettingsView.vue'
import { getResumeDefaults, resetResumeDefaults, saveResumeDefaults } from '../api/settings'
import { interviewResumes, prepareInterview } from '../api/materials'
import type { ResumeThemeId } from '../types/materials'

vi.mock('element-plus', async () => {
  const passthrough = (tag = 'div', className?: string) =>
    defineComponent({
      props: {
        modelValue: [Boolean, Array, Number, String],
        title: String,
        type: String,
        size: String,
        effect: String,
        name: String,
        label: [String, Number],
        value: [String, Number, Boolean],
        disabled: Boolean,
        closable: Boolean,
        loading: Boolean,
        plain: Boolean,
        shadow: String,
        width: String,
        rows: Number,
        animated: Boolean,
      },
      emits: ['update:modelValue', 'change', 'click', 'tab-change'],
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: className, ...attrs }, [
            slots.header?.(),
            props.title ? h('span', props.title) : null,
            props.label !== undefined ? h('span', String(props.label)) : null,
            slots.default?.(),
            slots.footer?.(),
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
            disabled: props.disabled,
            onClick: () => {
              if (!props.disabled) emit('click')
            },
          },
          slots.default?.(),
        )
    },
  })
  const ElCheckbox = defineComponent({
    props: { modelValue: Boolean, disabled: Boolean },
    emits: ['update:modelValue'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h('label', { class: 'el-checkbox-stub', ...attrs }, [
          h('input', {
            type: 'checkbox',
            checked: props.modelValue,
            disabled: props.disabled,
            onChange: (event: any) => emit('update:modelValue', Boolean(event?.target?.checked)),
          }),
          slots.default?.(),
        ])
    },
  })
  return {
    ID_INJECTION_KEY: Symbol('id'),
    ElAlert: passthrough('div', 'el-alert-stub'),
    ElButton,
    ElCard: passthrough('div', 'el-card-stub'),
    ElCheckbox,
    ElCollapse: passthrough('div', 'el-collapse-stub'),
    ElCollapseItem: passthrough('div', 'el-collapse-item-stub'),
    ElDialog: defineComponent({
      props: { modelValue: Boolean, title: String },
      emits: ['update:modelValue'],
      setup(props, { slots, attrs }) {
        return () =>
          props.modelValue
            ? h('div', { class: 'el-dialog-stub', ...attrs }, [slots.default?.(), slots.footer?.()])
            : null
      },
    }),
    ElInput: passthrough('input', 'el-input-stub'),
    ElInputNumber: defineComponent({
      props: { modelValue: Number, disabled: Boolean },
      emits: ['update:modelValue'],
      setup(props) {
        return () => h('input', { type: 'number', value: props.modelValue, disabled: props.disabled })
      },
    }),
    ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
    ElOption: passthrough('option', 'el-option-stub'),
    ElPopconfirm: passthrough('div', 'el-popconfirm-stub'),
    ElSelect: passthrough('select', 'el-select-stub'),
    ElSkeleton: passthrough('div', 'el-skeleton-stub'),
    ElSwitch: passthrough('button', 'el-switch-stub'),
    ElTabPane: passthrough('div', 'el-tab-pane-stub'),
    ElTabs: passthrough('div', 'el-tabs-stub'),
    ElTag: passthrough('span', 'el-tag-stub'),
  }
})

vi.mock('../api/settings', () => ({
  WORKSPACE_MODE_EVENT: 'job-workbench:workspace-mode-changed',
  BOSS_ACTIVITY_EVENT: 'job-workbench:boss-activity-changed',
  getWorkspaceMode: vi.fn(async () => ({ boss_connector_enabled: false, source: 'default_pure', updated_at: '' })),
  getResumeDefaults: vi.fn(async () => ({
    theme_id: 'classic-blue',
    font_size_px: 12.0,
    line_height: 1.42,
    page_margin_mm: 11,
    source: 'default',
    updated_at: '',
  })),
  saveResumeDefaults: vi.fn(async (payload: any) => ({
    ...payload,
    source: 'saved',
    updated_at: '2026-12-25T10:00:00+08:00',
  })),
  resetResumeDefaults: vi.fn(async () => ({
    theme_id: 'classic-blue',
    font_size_px: 12.0,
    line_height: 1.42,
    page_margin_mm: 11,
    source: 'default',
    updated_at: '',
  })),
  getModelProviderConfig: vi.fn(async () => ({ provider_id: 'deepseek', base_url: 'https://api.deepseek.com', model: 'deepseek-chat', is_deepseek_official: true, source: 'default', updated_at: null, presets: [] })),
  getKeyStatus: vi.fn(async () => ({ configured: false, last_four: null, status: 'not_configured' })),
  getChromeCdpConfig: vi.fn(async () => ({ cdp_url: 'http://127.0.0.1:9223', source: 'default', saved_cdp_url: '', env_cdp_url: '', default_cdp_url: 'http://127.0.0.1:9223', port: 9223, launch_command: '' })),
  getCompanyBlacklist: vi.fn(async () => ({ items: [], count: 0 })),
  getSendingPolicy: vi.fn(async () => ({ window_enabled: true, send_windows: [], browse_min_seconds: 5, browse_max_seconds: 10, interval_min_seconds: 10, interval_mean_seconds: 20, interval_max_seconds: 30, daily_send_limit: 50, window_status: { allowed: true, window_enabled: true, active_window: null, next_window_text: '', message: '' }, sent_today: 0, remaining_today: 50 })),
  notifyBossActivityChanged: vi.fn(),
  notifyWorkspaceModeChanged: vi.fn(),
}))

vi.mock('../api/materials', () => ({
  materialConfig: vi.fn(async () => ({ mode: 'fixture', real_model_authorized: false, message: '', batch_limit: 50 })),
  interviewResumes: vi.fn(async () => ({
    job_id: 42,
    resumes: [
      {
        resume_version_id: 'rv-1',
        created_at: '2026-12-25T10:00:00+08:00',
        has_image_send_record: false,
        has_manual_apply_record: false,
        is_submitted: false,
        send_note: '未记录简历发送',
      },
    ],
    preferred_resume_version_id: 'rv-1',
    facts_fallback_available: true,
    facts_fallback_id: '__facts_master__',
    job_availability: 'active',
    has_job_note: false,
    job_note_preview: '',
    jd_hard_gaps: ['缺乏 Kubernetes 生产经验', '缺乏 Go 微服务经验'],
    has_jd_hard_gaps: true,
  })),
  prepareInterview: vi.fn(async () => ({
    job_id: 42,
    fact_version_id: 'f1',
    resume_version_id: 'rv-1',
    shared_jd_preparation_id: 1,
    has_image_send_record: false,
    has_manual_apply_record: false,
    is_submitted: false,
    send_note: '未记录简历发送',
    interview_round: 'round1',
    resume_source: 'tailored_resume',
    job_availability: 'active',
    interview_char_count: 100,
    debrief_char_count: 50,
    interview_text: '面试文本',
    debrief_text: '复盘文本',
  })),
}))

vi.mock('../api/reviews', () => ({
  policyState: vi.fn(async () => null),
  reviewConfig: vi.fn(async () => ({ mode: 'fixture', real_model_authorized: false })),
}))

vi.mock('../api/sending', () => ({
  sendingConfig: vi.fn(async () => ({ mode: 'fixture', real_boss_authorized: false })),
}))

vi.mock('../api/monitoring', () => ({
  getChatMonitorPolicy: vi.fn(async () => ({
    enabled: false,
    interval_minutes: 15,
    daily_scan_limit: 20,
    respect_send_window: true,
    auto_reject_enabled: true,
  })),
  saveChatMonitorPolicy: vi.fn(),
  resetChatMonitorPolicy: vi.fn(),
}))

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
  return { ...(component as Record<string, unknown>), render: new Function('Vue', stripped.code)(Vue) } as Component
}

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
  const parent = child.parent
  if (!parent) return
  parent.children.splice(parent.children.indexOf(child), 1)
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
    patchProp: (target, key, _prev, value) => { target.props[key] = value },
    insert(child, parent, anchor) {
      remove(child)
      parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
      child.parent = parent
    },
    remove,
  })
  const root = node('root')
  const app = renderer.createApp({ render: () => vnode })
  app.provide(ssrContextKey, { modules: new Set() })
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

function findNodes(root: TestNode, predicate: (n: TestNode) => boolean, out: TestNode[] = []): TestNode[] {
  if (predicate(root)) out.push(root)
  for (const child of root.children) findNodes(child, predicate, out)
  return out
}

async function flushPromises() {
  for (let i = 0; i < 6; i++) {
    await Vue.nextTick()
    await Promise.resolve()
  }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('T1-4B resume defaults, master preview themes, and interview hard gaps', () => {
  it('SettingsView Tab 2 is renamed to 评分、看板与简历 and mounts ResumeDefaultsCard', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/settings', component: SettingsView }],
    })
    await router.push('/settings?tab=board')
    await router.isReady()

    const app = createSSRApp(SettingsView)
    app.use(router)
    app.provide(ID_INJECTION_KEY, { prefix: 500, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('评分、看板与简历')
    expect(html).toContain('默认简历起手配置')
    expect(html).toContain('仅对后续新生成的定制简历与候选人母版预览生效')
  })

  it('ResumeDefaultsCard loads, selects theme & preset, saves, and resets', async () => {
    const CardComp = await clientTsComponent(ResumeDefaultsCard, resumeDefaultsCardSource, 'ResumeDefaultsCard.vue')
    const { root, unmount } = mount(h(CardComp))
    try {
      await flushPromises()
      expect(getResumeDefaults).toHaveBeenCalledTimes(1)

      const pineBtn = findNodes(root, n => n.props['data-theme-id'] === 'executive-pine')[0]
      expect(pineBtn).toBeDefined()
      pineBtn.props.onClick()
      await Vue.nextTick()

      const spaciousBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '舒展')[0]
      expect(spaciousBtn).toBeDefined()
      spaciousBtn.props.onClick()
      await Vue.nextTick()

      const saveBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '保存默认配置')[0]
      await saveBtn.props.onClick()
      await flushPromises()
      expect(saveResumeDefaults).toHaveBeenCalledWith({
        theme_id: 'executive-pine',
        font_size_px: 13.4,
        line_height: 1.52,
        page_margin_mm: 16,
      })

      const resetBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '恢复系统默认')[0]
      await resetBtn.props.onClick()
      await flushPromises()
      expect(resetResumeDefaults).toHaveBeenCalledTimes(1)
    } finally {
      unmount()
    }
  })

  it('MasterPreviewDialog renders 4 theme switch buttons and emits select-theme', async () => {
    const DialogComp = await clientTsComponent(MasterPreviewDialog, masterPreviewDialogSource, 'MasterPreviewDialog.vue')
    const picked: ResumeThemeId[] = []
    const loading = Vue.ref(false)
    const Host = defineComponent({
      setup() {
        return () =>
          h(DialogComp, {
            modelValue: true,
            loading: loading.value,
            html: '<html><body>预览</body></html>',
            error: '',
            themeId: 'modern-slate',
            onSelectTheme: (id: ResumeThemeId) => picked.push(id),
          })
      },
    })
    const { root, unmount } = mount(h(Host))
    try {
      const btns = findNodes(root, n => typeof n.props['data-preview-theme'] === 'string')
      expect(btns.map(b => b.props['data-preview-theme'])).toEqual([
        'classic-blue',
        'ink-compact',
        'modern-slate',
        'executive-pine',
      ])
      btns[1].props.onClick()
      await Vue.nextTick()
      expect(picked).toEqual(['ink-compact'])

      loading.value = true
      await Vue.nextTick()
      for (const btn of findNodes(root, n => typeof n.props['data-preview-theme'] === 'string')) {
        expect(btn.props.disabled).toBe(true)
      }
    } finally {
      unmount()
    }
  })

  it('MockInterviewPanel keeps JD hard gaps unchecked by default and sends include_jd_hard_gaps when checked', async () => {
    const PanelComp = await clientTsComponent(MockInterviewPanel, mockInterviewPanelSource, 'MockInterviewPanel.vue')
    const { root, unmount } = mount(h(PanelComp, { jobId: 42, embedded: true, open: true }))
    try {
      await flushPromises()
      expect(interviewResumes).toHaveBeenCalledWith(42)
      expect(collectText(root)).toContain('附带精筛识别的 JD 硬缺口')
      expect(collectText(root)).toContain('共 2 项')

      const checkbox = findNodes(root, n => n.tag === 'input' && n.props.type === 'checkbox')[0]
      expect(checkbox).toBeDefined()
      expect(checkbox.props.checked).toBe(false)

      // Default prepare sends include_jd_hard_gaps: false
      const prepareBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '准备两份文本')[0]
      await prepareBtn.props.onClick()
      await flushPromises()
      expect(prepareInterview).toHaveBeenLastCalledWith(
        42,
        expect.objectContaining({ include_jd_hard_gaps: false }),
      )

      // Check the box and prepare again -> sends include_jd_hard_gaps: true
      checkbox.props.onChange({ target: { checked: true } })
      await Vue.nextTick()
      await prepareBtn.props.onClick()
      await flushPromises()
      expect(prepareInterview).toHaveBeenLastCalledWith(
        42,
        expect.objectContaining({ include_jd_hard_gaps: true }),
      )
    } finally {
      unmount()
    }
  })
})
