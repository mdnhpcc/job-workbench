import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'
import OverviewView from './OverviewView.vue'
import overviewSource from './OverviewView.vue?raw'
import BoardToolbar from '../components/board/BoardToolbar.vue'
import boardToolbarSource from '../components/board/BoardToolbar.vue?raw'
import BoardJobCard from '../components/board/BoardJobCard.vue'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import WorkspaceModeCard from '../components/settings/WorkspaceModeCard.vue'
import workspaceModeCardSource from '../components/settings/WorkspaceModeCard.vue?raw'
import GreetingEditor from '../components/materials/GreetingEditor.vue'
import greetingEditorSource from '../components/materials/GreetingEditor.vue?raw'
import MaterialPanel from '../components/materials/MaterialPanel.vue'
import materialPanelSource from '../components/materials/MaterialPanel.vue?raw'
import ResumeWorkspaceDialog from '../components/materials/ResumeWorkspaceDialog.vue'
import resumeWorkspaceSource from '../components/materials/ResumeWorkspaceDialog.vue?raw'
import MockInterviewPanel from '../components/materials/MockInterviewPanel.vue'
import mockInterviewSource from '../components/materials/MockInterviewPanel.vue?raw'
import {
  MANUAL_INGEST_ERROR_LABELS,
  MATERIAL_ERROR_LABELS,
  PLATFORM_LABELS,
  SEND_ERROR_LABELS,
  inferPlatformFromUrl,
  platformLabel,
  resolveManualIngestError,
} from '../utils/labels'
import { OPEN_MANUAL_PASTE_EVENT } from '../utils/manualPasteEvents'
import { WORKSPACE_MODE_EVENT } from '../api/settings'
import { setFollowup } from '../api/sending'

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

const mocks = vi.hoisted(() => ({
  elSuccess: vi.fn(),
  elError: vi.fn(),
  elInfo: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('element-plus', () => {
  const pass = (tag = 'div', cls?: string) =>
    defineComponent({
      props: { title: String, description: String, type: String, modelValue: [String, Number, Boolean], disabled: Boolean, loading: Boolean },
      emits: ['update:modelValue', 'change', 'click'],
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: cls, ...attrs }, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            slots.header?.(),
            slots.default?.(),
            slots.reference?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, disabled: Boolean, loading: Boolean, href: String, tag: String },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h('button', { ...attrs, type: 'button', disabled: props.disabled || props.loading, onClick: () => emit('click') }, slots.default?.())
    },
  })
  const ElSwitch = defineComponent({
    props: { modelValue: Boolean, disabled: Boolean, loading: Boolean },
    emits: ['change', 'update:modelValue'],
    setup(props, { emit, attrs }) {
      return () =>
        h('button', {
          ...attrs,
          class: 'el-switch-stub',
          role: 'switch',
          'aria-checked': String(Boolean(props.modelValue)),
          disabled: props.disabled || props.loading,
          onClick: () => emit('change', !props.modelValue),
        })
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
          onInput: (v: string) => emit('update:modelValue', v),
        })
    },
  })
  const ElDialog = defineComponent({
    props: { modelValue: Boolean, title: String },
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-dialog-stub' }, [slots.header?.({ titleId: 't', titleClass: 'tc' }), slots.default?.()]) : null)
    },
  })
  return {
    ElAlert: pass('div', 'el-alert-stub'),
    ElButton,
    ElCard: pass('div', 'el-card-stub'),
    ElCheckbox: pass('label', 'el-checkbox-stub'),
    ElCollapse: pass('div', 'el-collapse-stub'),
    ElCollapseItem: pass('div', 'el-collapse-item-stub'),
    ElDialog,
    ElEmpty: pass('div', 'el-empty-stub'),
    ElInput,
    ElInputNumber: pass('input'),
    ElOption: pass('option'),
    ElPopconfirm: pass('div'),
    ElProgress: pass('div'),
    ElSelect: pass('select'),
    ElSkeleton: pass('div'),
    ElSwitch,
    ElTag: pass('span', 'el-tag-stub'),
    ElMessage: {
      success: mocks.elSuccess,
      error: mocks.elError,
      info: mocks.elInfo,
    },
  }
})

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

function clientComponent(component: Component, source: string, filename: string) {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] },
  })
  expect(errors).toEqual([])
  return { ...component, render: new Function('Vue', code)(Vue) }
}

function makeOverview(enabled: boolean, activeJobs = 0) {
  return {
    readiness: {
      facts_saved: true,
      preferences_saved: true,
      profile_ready: true,
      api_key_configured: true,
      chrome_cdp_url: 'http://127.0.0.1:9223',
      adapter_mode: 'fixture',
      boss_connector_enabled: enabled,
      workspace_mode_source: enabled ? 'explicit' : 'default_pure',
    },
    funnel: {
      active_jobs: activeJobs,
      screened_jobs: 0,
      passed_jobs: 0,
      early_exit_jobs: 0,
      contacted_jobs: 0,
      replied_jobs: 0,
      pass_rate: 0,
      reply_rate: 0,
      threshold: 75,
      status_counts: {
        pending_contact: 0,
        awaiting_reply: 0,
        communicating: 0,
        interviewable: 0,
        offer: 0,
        rejected: 0,
        hidden: 0,
        early_exit: 0,
      },
    },
    boss_activity: {
      date: '2026-12-25',
      list_used: 0,
      list_limit: 60,
      list_level: 'normal',
      detail_used: 0,
      detail_limit: 150,
      detail_level: 'normal',
      jobs_added_today: 0,
      sent_today: 0,
      sent_limit: 100,
      sent_level: 'normal',
    },
    sending_window: {
      window_enabled: true,
      allowed: true,
      message: '允许发送',
      next_window_text: '',
      send_windows: [],
    },
    recent_hr_replies: [],
    monitor_summary: {
      auto_enabled: false,
      interval_minutes: 15,
      scans_today: 0,
      daily_scan_limit: 40,
      last_scan_at: null,
      safety_alert: '',
    },
  }
}

afterEach(() => {
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

describe('T1-2B pure mode, manual paste events, last-mile UX, and label coverage', () => {
  it('covers all required T1-2A error codes, platform labels, and URL platform inference', () => {
    const requiredCodes = [
      'JD_TEXT_TOO_SHORT',
      'JD_TEXT_TOO_LONG',
      'SOURCE_URL_TOO_LONG',
      'INVALID_SOURCE_URL',
      'UNSUPPORTED_PLATFORM',
      'EXACT_URL_DUPLICATE_CANNOT_FORCE_CREATE',
      'TARGET_JOB_MISMATCH',
      'TARGET_JOB_REQUIRED',
      'TARGET_JOB_NOT_FOUND',
      'PREPARATION_CACHE_CONFLICT',
      'CLEANED_JD_INSUFFICIENT',
      'REDACTION_RETENTION_FAILED',
      'PRIVACY_REMAINS',
      'SOURCE_METADATA_DRIFT',
      'JOB_CLOSED',
      'RESUME_BINDING_NOT_ALLOWED_FOR_STATUS',
      'RESUME_VERSION_INVALID_FOR_JOB',
      'INVALID_WORKSPACE_MODE',
      'WORKSPACE_MODE_STORE_UNAVAILABLE',
      'UNSAFE_EXPORT_PATH',
      'RESUME_ARTIFACT_MISSING',
    ]
    for (const code of requiredCodes) {
      expect(MANUAL_INGEST_ERROR_LABELS[code], `MANUAL_INGEST_ERROR_LABELS.${code}`).toBeTruthy()
      expect(MATERIAL_ERROR_LABELS[code], `MATERIAL_ERROR_LABELS.${code}`).toBeTruthy()
    }
    expect(SEND_ERROR_LABELS.RESUME_BINDING_NOT_ALLOWED_FOR_STATUS).toBeTruthy()
    expect(SEND_ERROR_LABELS.RESUME_VERSION_INVALID_FOR_JOB).toBeTruthy()
    expect(resolveManualIngestError({ code: 'EXACT_URL_DUPLICATE_CANNOT_FORCE_CREATE' }, 'fallback')).toContain('相同原帖链接')

    expect(PLATFORM_LABELS.boss).toBe('BOSS直聘')
    expect(PLATFORM_LABELS.liepin).toBe('猎聘')
    expect(PLATFORM_LABELS.zhilian).toBe('智联招聘')
    expect(PLATFORM_LABELS['51job']).toBe('前程无忧')
    expect(PLATFORM_LABELS.lagou).toBe('拉勾')
    expect(PLATFORM_LABELS.maimai).toBe('脉脉')
    expect(PLATFORM_LABELS.manual).toBe('手动粘贴')
    expect(PLATFORM_LABELS.other).toBe('其他平台')

    expect(platformLabel('liepin')).toBe('猎聘')
    expect(platformLabel(undefined)).toBe('手动粘贴')
    expect(platformLabel('unknown_xyz')).toBe('其他平台')

    expect(inferPlatformFromUrl('https://www.zhipin.com/job_detail/1.html')).toBe('boss')
    expect(inferPlatformFromUrl('https://m.liepin.com/job/2.shtml')).toBe('liepin')
    expect(inferPlatformFromUrl('https://jobs.zhaopin.com/3.htm')).toBe('zhilian')
    expect(inferPlatformFromUrl('https://jobs.51job.com/4.html')).toBe('51job')
    expect(inferPlatformFromUrl('https://www.lagou.com/wn/jobs/5.html')).toBe('lagou')
    expect(inferPlatformFromUrl('https://maimai.cn/job/6')).toBe('maimai')
    expect(inferPlatformFromUrl('https://careers.acme.example/role')).toBe('other')
    expect(inferPlatformFromUrl('')).toBe('manual')
    expect(inferPlatformFromUrl('javascript:alert(1)')).toBe('manual')
  })

  it('setFollowup omits resume_version_id when empty and includes it only when non-empty', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify({ job_id: 10, status: 'awaiting_reply', version_seq: 2 }), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await setFollowup(10, 'awaiting_reply', 1)
    const call1 = fetchMock.mock.calls.find(c => String(c[0]).includes('/followup'))!
    expect(JSON.parse(String(call1[1]?.body))).toEqual({
      status: 'awaiting_reply',
      expected_version_seq: 1,
    })

    await setFollowup(10, 'awaiting_reply', 1, 'resume_abc')
    const call2 = fetchMock.mock.calls.filter(c => String(c[0]).includes('/followup'))[1]
    expect(JSON.parse(String(call2[1]?.body))).toEqual({
      status: 'awaiting_reply',
      expected_version_seq: 1,
      resume_version_id: 'resume_abc',
    })
  })

  it('renders OverviewView pure mode banner and step 3 paste button when boss_connector_enabled is false', async () => {
    const dispatchMock = vi.fn()
    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: dispatchMock,
      open: vi.fn(),
    })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(makeOverview(false, 0)), { status: 200 })))

    const comp = clientComponent(OverviewView, overviewSource, 'OverviewView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('纯净通用模式已启用')
      })
      const text = collectText(root)
      expect(text).not.toContain('最新 HR 回复动态')
      expect(text).not.toContain('今日 BOSS 交互与发送窗口')
      expect(text).toContain('3. 粘贴任意平台岗位 JD 快速入库')

      const pasteBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('粘贴岗位 JD'))[0]
      expect(pasteBtn).toBeDefined()
      pasteBtn.props.onClick()
      expect(dispatchMock).toHaveBeenCalledWith(expect.objectContaining({ type: OPEN_MANUAL_PASTE_EVENT }))
    } finally {
      unmount()
    }
  })

  it('hides BOSS-only controls in BoardToolbar during pure mode while keeping paste and material batching', () => {
    const comp = clientComponent(BoardToolbar, boardToolbarSource, 'BoardToolbar.vue')
    const { root, unmount } = mount(
      h(comp, {
        status: 'pending_contact',
        search: '',
        sort: 'score',
        statusCounts: null,
        data: null,
        selectedCount: 1,
        approvedCount: 1,
        materialMode: 'fixture',
        sendMode: 'fixture',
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
      }),
    )
    try {
      const text = collectText(root)
      expect(text).toContain('粘贴岗位 JD')
      expect(text).toContain('批量生成招呼语（1）')
      expect(text).toContain('批量定制前 5 岗招呼语')
      expect(text).not.toContain('确认所选 1 岗并发送')
      expect(text).not.toContain('刷新 HR 回复')
      expect(text).not.toContain('批量发送前 5 岗招呼语')
    } finally {
      unmount()
    }
  })

  it('WorkspaceModeCard toggles mode, emits event, and rolls back on failure', async () => {
    const dispatchMock = vi.fn()
    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: dispatchMock,
    })
    let putShouldFail = false
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith('/api/session')) {
        return new Response(JSON.stringify({ session_token: 'tok' }), { status: 200 })
      }
      if (init?.method === 'PUT') {
        if (putShouldFail) return new Response(JSON.stringify({ error: { code: 'WORKSPACE_MODE_STORE_UNAVAILABLE', message: '存储失败' } }), { status: 500 })
        const body = JSON.parse(String(init.body))
        return new Response(JSON.stringify({ boss_connector_enabled: body.boss_connector_enabled, source: 'explicit', updated_at: '2026-12-25T10:00:00Z' }), { status: 200 })
      }
      return new Response(JSON.stringify({ boss_connector_enabled: false, source: 'default_pure', updated_at: '' }), { status: 200 })
    }))

    const changed = vi.fn()
    const comp = clientComponent(WorkspaceModeCard, workspaceModeCardSource, 'WorkspaceModeCard.vue')
    const { root, unmount } = mount(h(comp, { onChanged: changed }))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('纯净通用模式')
        expect(collectText(root)).toContain('新环境默认纯净模式')
      })

      const sw = findNodes(root, n => n.props.role === 'switch')[0]
      sw.props.onClick()
      await vi.waitFor(() => {
        expect(changed).toHaveBeenCalledWith(true)
        expect(collectText(root)).toContain('已开启四平台浏览器连接器')
      })
      expect(dispatchMock).toHaveBeenCalledWith(expect.objectContaining({ type: WORKSPACE_MODE_EVENT }))

      putShouldFail = true
      findNodes(root, n => n.props.role === 'switch')[0].props.onClick()
      await vi.waitFor(() => {
        expect(mocks.elError).toHaveBeenCalled()
        expect(collectText(root)).toContain('已开启四平台浏览器连接器')
      })
    } finally {
      unmount()
    }
  })

  it('BoardJobCard renders source badges and 标记已投递 binding latest_resume_id for non-connector jobs', () => {
    const onChangeStatus = vi.fn()
    const comp = clientComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')
    const { root, unmount } = mount(
      h(comp, {
        item: {
          job_id: 77,
          review_item_id: 707,
          job_ref: 'liepin:77',
          platform: 'liepin',
          ingest_mode: 'manual',
          title: '架构师',
          company: '蓝天科技',
          availability: 'active',
          detail_url: 'https://www.liepin.com/job/77.shtml',
          reviewed_at: '2026-12-25',
          latest_resume_id: 'resume_v99',
          capabilities: {
            can_open_source_url: true,
            can_send_via_connector: false,
            can_monitor_chat: false,
          },
          review: { decision_type: 'full', base_score: 88, primary_reason: '匹配' },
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
          followup: { status: 'pending_contact', version_seq: 2, status_updated_at: null },
          latest_failure: null,
          has_updates: false,
          send_type: null,
        },
        status: 'pending_contact',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [],
        onChangeStatus,
      }),
    )
    try {
      expect(collectText(root)).toContain('猎聘')
      const markBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '标记已投递')[0]
      expect(markBtn).toBeDefined()
      markBtn.props.onClick()
      expect(onChangeStatus).toHaveBeenCalledWith(77, 'awaiting_reply', 2, 'resume_v99')
    } finally {
      unmount()
    }
  })

  it('BoardJobCard displays 手动粘贴 · BOSS直聘 for manually pasted BOSS jobs', () => {
    const comp = clientComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')
    const { root, unmount } = mount(
      h(comp, {
        item: {
          job_id: 78,
          review_item_id: 708,
          job_ref: 'manual:abc',
          platform: 'boss',
          ingest_mode: 'manual',
          title: '前端工程师',
          company: '待识别公司',
          availability: 'active',
          reviewed_at: '2026-12-25',
          capabilities: {
            can_open_source_url: false,
            can_send_via_connector: false,
            can_monitor_chat: false,
          },
          review: { decision_type: 'full', base_score: 80, primary_reason: '匹配' },
          projection: {
            base_score: 80,
            benefit_adjustment: 0,
            bonus_adjustment: 0,
            total_adjustment: 0,
            final_score: 80,
            excluded_by_bottom_line: false,
            eligible: true,
            threshold: 75,
          },
          followup: { status: 'pending_contact', version_seq: 1, status_updated_at: null },
          latest_failure: null,
          has_updates: false,
          send_type: null,
        },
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
      expect(collectText(root)).toContain('手动粘贴 · BOSS直聘')
    } finally {
      unmount()
    }
  })

  it('GreetingEditor copies text and degrades cleanly on clipboard failure', async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('denied'))
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ mode: 'fixture', real_model_authorized: false, message: '', batch_limit: 5 }), { status: 200 })))

    const comp = clientComponent(GreetingEditor, greetingEditorSource, 'GreetingEditor.vue')
    const { root, unmount } = mount(
      h(comp, {
        requestId: 'req-1',
        greeting: {
          id: 'g-1',
          request_id: 'req-1',
          resume_version_id: null,
          parent_version_id: null,
          source: 'manual',
          text: '您好，看到贵司招聘后端工程师，我很感兴趣。',
          evidence_ids: ['e1'],
          review_status: 'ready',
          created_at: '2026-12-25',
        },
      }),
    )
    try {
      const copyBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('一键复制招呼语'))[0]
      copyBtn.props.onClick()
      await vi.waitFor(() => {
        expect(writeText).toHaveBeenCalledWith('您好，看到贵司招聘后端工程师，我很感兴趣。')
        expect(collectText(root)).toContain('已复制招呼语')
      })

      copyBtn.props.onClick()
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('复制失败，请手动选中复制')
      })
    } finally {
      unmount()
    }
  })

  it('MaterialPanel and ResumeWorkspaceDialog do not render open-folder button and keep PDF/HTML export buttons', async () => {
    vi.stubGlobal('window', {
      setInterval: vi.fn(() => 1),
      clearInterval: vi.fn(),
    })
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).includes('/config')) {
        return new Response(JSON.stringify({ mode: 'fixture', real_model_authorized: false, message: '', batch_limit: 5 }), { status: 200 })
      }
      if (String(url).includes('/history')) {
        return new Response(JSON.stringify([{
          id: 'req_1',
          job_id: 9,
          job_ref: 'job-9',
          title: '后端',
          company: '测试',
          mode: 'fake',
          status: 'completed',
          resume_status: 'success',
          greeting_status: 'success',
          error_code: '',
          correction_count: 0,
          resume_versions: [{
            id: 'res_1',
            request_id: 'req_1',
            parent_version_id: null,
            content: { template_flow: 'general-v1', projects: [], work_experiences: [], skills: [] },
            artifact: { html: { bytes: 10, sha256: 'a' }, pdf: { bytes: 20, sha256: 'b', page_count: 1, a4_points: [595, 842] }, pages: [] },
            created_at: '2026-12-25',
          }],
          greeting_versions: [],
          artifact_cleanup: [],
          version_changes: [],
          material_update_available: false,
          created_at: '2026-12-25',
          finished_at: '2026-12-25',
        }]), { status: 200 })
      }
      return new Response('{}', { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)

    // 1) MaterialPanel no longer renders 打开 PDF 所在目录
    const panelComp = clientComponent(
      {
        ...MaterialPanel,
        components: {
          ...(MaterialPanel as { components?: Record<string, Component> }).components,
          ResumeWorkspaceDialog: defineComponent({ render: () => null }),
          GreetingEditor: defineComponent({ render: () => null }),
        },
      },
      materialPanelSource,
      'MaterialPanel.vue',
    )
    const panel = mount(h(panelComp, { jobId: 9, reviewItemId: 99, open: true }))
    try {
      await vi.waitFor(() => {
        expect(findNodes(panel.root, n => n.tag === 'button' && collectText(n).includes('预览与微调简历')).length).toBe(1)
      })
      expect(collectText(panel.root)).not.toContain('打开 PDF 所在目录')
    } finally {
      panel.unmount()
    }

    // 2) ResumeWorkspaceDialog no longer renders 打开 PDF 所在目录, keeps PDF & HTML exports
    const dlgComp = await clientTsComponent(ResumeWorkspaceDialog, resumeWorkspaceSource, 'ResumeWorkspaceDialog.vue')
    const dlg = mount(
      h(dlgComp, {
        modelValue: true,
        resume: {
          id: 'res_1',
          request_id: 'req_1',
          parent_version_id: null,
          content: { template_flow: 'general-v1', projects: [], work_experiences: [], skills: [] },
          artifact: { html: { bytes: 10, sha256: 'a' }, pdf: { bytes: 20, sha256: 'b', page_count: 1, a4_points: [595, 842] }, pages: [] },
          created_at: '2026-12-25',
        },
        material: null,
        busy: false,
        isReflowing: false,
        workspaceError: '',
        syncTick: 0,
      }),
    )
    try {
      expect(collectText(dlg.root)).not.toContain('打开 PDF 所在目录')
      const exportPdfBtn = findNodes(dlg.root, n => n.tag === 'button' && collectText(n).includes('导出 PDF'))
      const exportHtmlBtn = findNodes(dlg.root, n => n.tag === 'button' && collectText(n).includes('导出可编辑 HTML'))
      expect(exportPdfBtn.length).toBe(1)
      expect(exportHtmlBtn.length).toBe(1)
    } finally {
      dlg.unmount()
    }
  })

  it('MockInterviewPanel reloads interview resumes when reopened or when refreshKey changes', async () => {
    let callIdx = 0
    const fetchMock = vi.fn(async (url: string) => {
      if (String(url).includes('/interview/resumes')) {
        callIdx += 1
        if (callIdx === 1) {
          return new Response(
            JSON.stringify({
              job_id: 4,
              resumes: [],
              preferred_resume_version_id: null,
              facts_fallback_available: true,
              facts_fallback_id: '__facts_master__',
            }),
            { status: 200 },
          )
        }
        return new Response(
          JSON.stringify({
            job_id: 4,
            resumes: [
              {
                resume_version_id: 'res_bound_4',
                created_at: '2026-12-25T10:00:00+08:00',
                has_image_send_record: false,
                has_manual_apply_record: true,
                send_note: '已记录手动投递使用',
              },
            ],
            preferred_resume_version_id: 'res_bound_4',
            facts_fallback_available: true,
            facts_fallback_id: '__facts_master__',
          }),
          { status: 200 },
        )
      }
      return new Response('{}', { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)

    const panelComp = await clientTsComponent(MockInterviewPanel, mockInterviewSource, 'MockInterviewPanel.vue')
    const open = Vue.ref(false)
    const refreshKey = Vue.ref(0)
    const { root, unmount } = mount(
      h(
        defineComponent({
          setup() {
            return () => h(panelComp, { jobId: 4, embedded: true, open: open.value, refreshKey: refreshKey.value })
          },
        }),
      ),
    )
    try {
      await Vue.nextTick()
      // Should not fetch while mounted in hidden tab (open === false)
      expect(fetchMock).not.toHaveBeenCalled()

      // First open -> loads fallback response
      open.value = true
      await vi.waitFor(() => {
        expect(callIdx).toBe(1)
        expect(collectText(root)).toContain('本岗尚无成功定制简历')
      })

      // Close then reopen -> re-fetches and reflects newly bound tailored resume
      open.value = false
      await Vue.nextTick()
      open.value = true
      await vi.waitFor(() => {
        expect(callIdx).toBe(2)
        expect(collectText(root)).toContain('已记录手动投递使用')
      })

      // refreshKey change while open -> re-fetches again
      refreshKey.value += 1
      await vi.waitFor(() => {
        expect(callIdx).toBe(3)
      })
    } finally {
      unmount()
    }
  })
})
