import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import boardSource from './JobBoardView.vue?raw'
import type { BoardStatus, FollowupBoard } from '../api/reviews'
import type { BoardItem } from '../types/reviews'
import type { Followup, SendTask } from '../types/sending'
import { BOARD_TOP_N_KEY } from '../components/board/boardTopN'

const apiMocks = vi.hoisted(() => ({
  boardPage: vi.fn(),
  reviewItem: vi.fn(),
  getOverviewSummary: vi.fn(),
  sendingConfig: vi.fn(),
  materialConfig: vi.fn(),
  createMaterialBatch: vi.fn(),
  materialRequest: vi.fn(),
  approveSending: vi.fn(),
  runSendingBatch: vi.fn(),
  sendingBatchSummary: vi.fn(),
  recentSending: vi.fn(),
  getSendingPolicy: vi.fn(),
  getChatReplies: vi.fn(),
  setFollowup: vi.fn(),
  addCompanyBlacklist: vi.fn(),
  saveJobNote: vi.fn(),
  elMessageError: vi.fn(),
  elMessageSuccess: vi.fn(),
  elMessageInfo: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('../api/reviews', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/reviews')>()
  return {
    ...actual,
    boardPage: apiMocks.boardPage,
    reviewItem: apiMocks.reviewItem,
  }
})

vi.mock('../api/overview', () => ({
  getOverviewSummary: apiMocks.getOverviewSummary,
}))

vi.mock('../api/materials', () => ({
  createMaterialBatch: apiMocks.createMaterialBatch,
  materialConfig: apiMocks.materialConfig,
  materialRequest: apiMocks.materialRequest,
}))

vi.mock('../api/sending', () => ({
  approveSending: apiMocks.approveSending,
  recentSending: apiMocks.recentSending,
  runSendingBatch: apiMocks.runSendingBatch,
  sendingBatchSummary: apiMocks.sendingBatchSummary,
  sendingConfig: apiMocks.sendingConfig,
  setFollowup: apiMocks.setFollowup,
}))

vi.mock('../api/settings', () => ({
  addCompanyBlacklist: apiMocks.addCompanyBlacklist,
  getSendingPolicy: apiMocks.getSendingPolicy,
  getWorkspaceMode: vi.fn(async () => ({ boss_connector_enabled: true, source: 'auto_detected', updated_at: '' })),
  WORKSPACE_MODE_EVENT: 'job-workbench:workspace-mode-changed',
  notifyBossActivityChanged: vi.fn(),
  saveJobNote: apiMocks.saveJobNote,
}))

vi.mock('../api/monitoring', () => ({
  getChatReplies: apiMocks.getChatReplies,
  scanChatReplies: vi.fn(),
}))

vi.mock('../components/sending/SendQueue.vue', () => ({ default: { render: () => null } }))
vi.mock('../components/reviews/ReviewDetailDrawer.vue', () => ({ default: { render: () => null } }))
vi.mock('../components/board/JobWorkspaceDrawer.vue', () => ({ default: { render: () => null } }))

async function compileMockSfc(
  actual: { default: Component },
  raw: string,
  filename: string,
) {
  const VueMod = await import('vue')
  const { descriptor } = parse(raw, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] },
  })
  return { default: { ...actual.default, render: new Function('Vue', code)(VueMod) } }
}

vi.mock('../components/board/BoardToolbar.vue', async () =>
  compileMockSfc(
    await vi.importActual<{ default: Component }>('../components/board/BoardToolbar.vue'),
    (await import('../components/board/BoardToolbar.vue?raw')).default,
    'BoardToolbar.vue',
  ),
)

vi.mock('../components/board/BoardTopNConfirmDialog.vue', async () =>
  compileMockSfc(
    await vi.importActual<{ default: Component }>('../components/board/BoardTopNConfirmDialog.vue'),
    (await import('../components/board/BoardTopNConfirmDialog.vue?raw')).default,
    'BoardTopNConfirmDialog.vue',
  ),
)

vi.mock('../components/board/BoardBatchProgress.vue', async () =>
  compileMockSfc(
    await vi.importActual<{ default: Component }>('../components/board/BoardBatchProgress.vue'),
    (await import('../components/board/BoardBatchProgress.vue?raw')).default,
    'BoardBatchProgress.vue',
  ),
)

vi.mock('../components/board/BoardJobCard.vue', () => ({ default: { render: () => null } }))
vi.mock('../components/board/JobNoteDialog.vue', () => ({ default: { render: () => null } }))

vi.mock('element-plus', () => {
  const container = (tag = 'div', className?: string) =>
    defineComponent({
      props: { title: String, description: String, type: String, modelValue: [String, Boolean, Number] },
      emits: ['update:modelValue', 'click'],
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: className, ...attrs }, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            slots.header?.(),
            slots.default?.(),
            slots.footer?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { disabled: Boolean, loading: Boolean, type: String, plain: Boolean, size: String, text: Boolean },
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
  const ElSelect = defineComponent({
    props: { modelValue: String },
    emits: ['update:modelValue'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'select',
          {
            ...attrs,
            value: props.modelValue,
            onChange: (val: string) => emit('update:modelValue', val),
          },
          slots.default?.(),
        )
    },
  })
  return {
    ElAlert: container('div', 'el-alert-stub'),
    ElButton,
    ElCard: container('div', 'el-card-stub'),
    ElDialog: defineComponent({
      props: { modelValue: Boolean, title: String, width: String },
      emits: ['update:modelValue'],
      setup(props, { slots }) {
        return () =>
          props.modelValue
            ? h('div', { class: 'el-dialog-stub', 'data-title': props.title }, [
                h('div', { class: 'el-dialog-title' }, props.title ?? ''),
                slots.default?.(),
                slots.footer?.(),
              ])
            : null
      },
    }),
    ElEmpty: container('div', 'el-empty-stub'),
    ElInput: defineComponent({
      props: { modelValue: String, placeholder: String },
      emits: ['update:modelValue'],
      setup(props, { emit, attrs }) {
        return () =>
          h('input', {
            ...attrs,
            value: props.modelValue ?? '',
            placeholder: props.placeholder,
            onInput: (val: string) => emit('update:modelValue', val),
          })
      },
    }),
    ElMessage: {
      error: apiMocks.elMessageError,
      success: apiMocks.elMessageSuccess,
      info: apiMocks.elMessageInfo,
    },
    ElOption: container('option'),
    ElPagination: container('div', 'el-pagination-stub'),
    ElProgress: container('div', 'el-progress-stub'),
    ElSelect,
    ElSkeleton: container('div', 'el-skeleton-stub'),
    ElTag: container('span', 'el-tag-stub'),
  }
})

import JobBoardView from './JobBoardView.vue'

function clientComponent(component: Component, source: string, filename: string) {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings },
  })
  expect(errors).toEqual([])
  return { ...component, render: new Function('Vue', code)(Vue) }
}

interface TestNode {
  tag?: string
  text?: string
  props: Record<string, any>
  parent?: TestNode
  children: TestNode[]
}

function createNode(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, children: [] }
}

function removeNode(child: TestNode) {
  const parent = child.parent
  if (!parent) return
  parent.children.splice(parent.children.indexOf(child), 1)
  child.parent = undefined
}

function mount(vnode: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => createNode(tag),
    createText: text => createNode(undefined, text),
    createComment: () => createNode(),
    setText: (target, text) => {
      target.text = text
    },
    setElementText: (target, text) => {
      target.text = text
    },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _, value) => {
      target.props[key] = value
    },
    insert(child, parent, anchor) {
      removeNode(child)
      parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
      child.parent = parent
    },
    remove: removeNode,
  })
  const root = createNode()
  const app = renderer.createApp({ render: () => vnode })
  app.provide(ssrContextKey, {})
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function findNodes(root: TestNode, predicate: (node: TestNode) => boolean): TestNode[] {
  return [
    ...(predicate(root) ? [root] : []),
    ...root.children.flatMap(child => findNodes(child, predicate)),
  ]
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

function makeItem(
  jobId: number,
  overrides: Partial<BoardItem & { followup: Followup }> = {},
): BoardItem & { followup: Followup } {
  return {
    review_item_id: 200 + jobId,
    job_id: jobId,
    job_ref: `job-${jobId}`,
    title: `全栈开发工程师 ${jobId}`,
    company: `星云科技 ${jobId}`,
    availability: 'active',
    detail_url: `https://www.zhipin.com/job_detail/${jobId}.html`,
    reviewed_at: '2026-12-20T10:00:00+08:00',
    review: {
      decision_type: 'full',
      base_score: 80,
      role_summary: '负责 AI 应用开发',
      primary_reason: '经验高度契合',
    },
    projection: {
      decision_type: 'full',
      base_score: 80,
      benefit_adjustment: 5,
      bonus_adjustment: 0,
      total_adjustment: 5,
      final_score: 85,
      excluded_by_bottom_line: false,
      eligible: true,
      threshold: 75,
    },
    latest_failure: null,
    has_updates: false,
    send_type: null,
    note: null,
    latest_greeting: null,
    latest_resume_id: `res_${jobId}`,
    followup: {
      status: 'pending_contact',
      version_seq: 1,
      status_updated_at: '2026-12-20T10:00:00+08:00',
    },
    ...overrides,
  }
}

function makeBoard(items: Array<BoardItem & { followup: Followup }>, page = 1, pageSize = 10, total = items.length): FollowupBoard {
  return {
    items,
    page,
    page_size: pageSize,
    total,
    policy: {
      id: 'pol-1',
      threshold: 75,
      single_day_off_adjustment: -10,
      double_day_off_adjustment: 5,
      alternate_weekends_adjustment: -5,
      full_insurance_housing_fund_adjustment: 5,
      bonus_preference_points: 5,
      bonus_preference_cap: 15,
      aggregation_version: 'v1',
      created_at: '2026-12-20T00:00:00+08:00',
    },
  }
}

function makeCounts(): Record<BoardStatus, number> {
  return {
    pending_contact: 3,
    awaiting_reply: 1,
    communicating: 0,
    interviewable: 0,
    offer: 0,
    rejected: 0,
    hidden: 0,
    early_exit: 0,
  }
}

function setupSessionStorage() {
  const store = new Map<string, string>()
  vi.stubGlobal('window', {
    sessionStorage: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => {
        store.set(key, value)
      },
    },
  })
  return store
}

function setupDefaults(options: {
  materialMode?: 'disabled' | 'fixture' | 'production'
  sendMode?: 'disabled' | 'fixture' | 'production'
  windowAllowed?: boolean
} = {}) {
  apiMocks.getOverviewSummary.mockResolvedValue({ funnel: { status_counts: makeCounts() } })
  apiMocks.materialConfig.mockResolvedValue({ mode: options.materialMode ?? 'fixture' })
  apiMocks.sendingConfig.mockResolvedValue({
    mode: options.sendMode ?? 'fixture',
    message: options.sendMode === 'disabled' ? '发送适配器已禁用' : '夹具模式',
  })
  apiMocks.getSendingPolicy.mockResolvedValue({
    window_enabled: true,
    send_windows: [{ start: '09:00', end: '18:00' }],
    window_status: {
      allowed: options.windowAllowed ?? true,
      next_window_text: '明日 09:00',
    },
  })
  apiMocks.getChatReplies.mockResolvedValue(null)
  apiMocks.recentSending.mockResolvedValue([])
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('JobBoardView Top-N independent greeting & sending batch actions', () => {
  it('runs Top-N greeting customization with shortfall warning, existing-greeting badge, and never triggers sending', async () => {
    const store = setupSessionStorage()
    setupDefaults()

    const items = [
      makeItem(11, { latest_greeting: { id: 'g11', text: '已有可用招呼语 11', review_status: 'ready' } }),
      makeItem(12, { latest_greeting: null }),
      makeItem(13, { latest_greeting: { id: 'g13', text: '待修改 13', review_status: 'needs_edit' } }),
    ]
    apiMocks.boardPage.mockImplementation(async (_search, _sort, page, pageSize) =>
      makeBoard(items, page, pageSize, 3),
    )
    apiMocks.createMaterialBatch.mockResolvedValue([
      { id: 'req-11', job_id: 11, status: 'pending' },
      { id: 'req-12', job_id: 12, status: 'pending' },
      { id: 'req-13', job_id: 13, status: 'pending' },
    ])
    apiMocks.materialRequest.mockImplementation(async (id: string) => ({ id, status: 'completed' }))

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        const btn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量定制前 10 岗招呼语'))[0]
        expect(btn?.props.disabled).toBe(false)
      })

      const numInput = findNodes(root, n => n.tag === 'input' && n.props['aria-label'] === '前 N 岗数量')[0]
      expect(numInput).toBeDefined()
      numInput.props.onChange({ target: { value: '5' } })
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('批量定制前 5 岗招呼语')
      })
      expect(store.get(BOARD_TOP_N_KEY)).toBe('5')

      const topNGreetingBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('批量定制前 5 岗招呼语'),
      )[0]
      topNGreetingBtn.props.onClick()

      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(1)
      })
      expect(apiMocks.boardPage).toHaveBeenCalledWith('', 'score', 1, 50, 'pending_contact')
      const dialogText = collectText(findNodes(root, n => n.props.class === 'el-dialog-stub')[0])
      expect(dialogText).toContain('少于目标前 5 岗')
      expect(dialogText).toContain('已有可用招呼语')
      expect(dialogText).toContain('全栈开发工程师 11')
      expect(dialogText).toContain('全栈开发工程师 12')
      expect(dialogText).toContain('全栈开发工程师 13')

      const confirmBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('确认定制 3 岗招呼语'),
      )[0]
      confirmBtn.props.onClick()

      await vi.waitFor(() => {
        expect(apiMocks.createMaterialBatch).toHaveBeenCalledWith([11, 12, 13], {
          mode: 'fake',
          request_kind: 'greeting',
        })
      })
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('任务进度')
      })
      expect(apiMocks.approveSending).not.toHaveBeenCalled()
      expect(apiMocks.runSendingBatch).not.toHaveBeenCalled()
    } finally {
      unmount()
    }
  })

  it('runs Top-N text-only sending with forced human confirmation preview, skipping unready & active-task jobs', async () => {
    setupSessionStorage()
    setupDefaults({ windowAllowed: false })

    const items = [
      makeItem(21, {
        title: 'AI 架构师',
        company: '未来智能',
        latest_greeting: { id: 'g21', text: '您好，我对 AI 架构师岗位非常感兴趣。', review_status: 'ready' },
      }),
      makeItem(22, {
        title: '后端开发',
        company: '已排队公司',
        latest_greeting: { id: 'g22', text: '已有待发送任务', review_status: 'ready' },
      }),
      makeItem(23, {
        title: '前端开发',
        company: '无招呼语公司',
        latest_greeting: null,
      }),
    ]
    apiMocks.boardPage.mockImplementation(async (_search, _sort, page, pageSize) =>
      makeBoard(items, page, pageSize, 3),
    )
    const activeTask: SendTask = {
      id: 't-22',
      batch_id: 'b-old',
      job_id: 22,
      stable_job_id: 'job-22',
      title: '后端开发',
      company: '已排队公司',
      status: 'paused',
      error_code: '',
      approved_at: '2026-12-20T09:00:00+08:00',
      updated_at: '2026-12-20T09:01:00+08:00',
      finished_at: null,
      snapshot: {
        resume_version_id: 'res_22',
        greeting_version_id: 'g22',
        greeting_text: '已有待发送任务',
        send_images: false,
        pages: [],
      },
      steps: [],
    }
    apiMocks.recentSending.mockResolvedValue([activeTask])
    apiMocks.approveSending.mockResolvedValue([
      { ...activeTask, id: 't-21', batch_id: 'batch-topn-1', job_id: 21, status: 'pending' },
    ])
    apiMocks.runSendingBatch.mockResolvedValue([])
    apiMocks.sendingBatchSummary.mockResolvedValue({
      total: 1,
      pending: 0,
      running: 0,
      sent: 1,
      failed: 0,
      needs_review: 0,
      paused: 0,
      cancelled: 0,
      interrupted: 0,
    })

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        const btn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'))[0]
        expect(btn?.props.disabled).toBe(false)
        expect(collectText(root)).toContain('当前不在发送窗口')
      })

      const topNSendBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'),
      )[0]
      topNSendBtn.props.onClick()

      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(1)
      })
      const dialogText = collectText(findNodes(root, n => n.props.class === 'el-dialog-stub')[0])
      expect(dialogText).toContain('排序：总分降序')
      expect(dialogText).toContain('少于目标前 10 岗')
      expect(dialogText).toContain('按实际 1 岗执行纯文字发送')
      expect(dialogText).toContain('当前不在发送窗口')
      expect(dialogText).toContain('跳过 1 岗未备好可用招呼语')
      expect(dialogText).toContain('跳过 1 岗已有进行中或待处理发送任务')
      expect(dialogText).toContain('AI 架构师')
      expect(dialogText).toContain('未来智能')
      expect(dialogText).toContain('总分 85')
      expect(dialogText).toContain('您好，我对 AI 架构师岗位非常感兴趣。')
      expect(dialogText).not.toContain('已排队公司')
      expect(dialogText).not.toContain('无招呼语公司')

      const confirmBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('确认纯文字发送 1 岗'),
      )[0]
      confirmBtn.props.onClick()

      await vi.waitFor(() => {
        expect(apiMocks.approveSending).toHaveBeenCalledWith([
          {
            job_id: 21,
            resume_version_id: 'res_21',
            greeting_version_id: 'g21',
            send_images: false,
          },
        ])
        expect(apiMocks.runSendingBatch).toHaveBeenCalledWith('batch-topn-1')
      })
      expect(apiMocks.createMaterialBatch).not.toHaveBeenCalled()
    } finally {
      unmount()
    }
  })

  it('cancels both Top-N greeting and sending confirmation dialogs without triggering any backend mutation', async () => {
    setupSessionStorage()
    setupDefaults()

    const items = [
      makeItem(51, {
        title: '高级全栈工程师',
        company: '取消验证科技',
        latest_greeting: { id: 'g51', text: '您好，期待进一步沟通。', review_status: 'ready' },
      }),
    ]
    apiMocks.boardPage.mockImplementation(async (_search, _sort, page, pageSize) =>
      makeBoard(items, page, pageSize, 1),
    )

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        const greetingBtn = findNodes(
          root,
          n => n.tag === 'button' && collectText(n).includes('批量定制前 10 岗招呼语'),
        )[0]
        const sendBtn = findNodes(
          root,
          n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'),
        )[0]
        expect(greetingBtn?.props.disabled).toBe(false)
        expect(sendBtn?.props.disabled).toBe(false)
      })

      // Action ①: open greeting dialog then click 取消
      const greetingBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('批量定制前 10 岗招呼语'),
      )[0]
      greetingBtn.props.onClick()
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(1)
      })
      const greetingDialog = findNodes(root, n => n.props.class === 'el-dialog-stub')[0]
      expect(collectText(greetingDialog)).toContain('确认批量定制前 10 岗招呼语')
      const greetingCancelBtn = findNodes(
        greetingDialog,
        n => n.tag === 'button' && collectText(n).trim() === '取消',
      )[0]
      expect(greetingCancelBtn).toBeDefined()
      greetingCancelBtn.props.onClick()
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(0)
      })
      expect(apiMocks.createMaterialBatch).not.toHaveBeenCalled()
      expect(apiMocks.approveSending).not.toHaveBeenCalled()
      expect(apiMocks.runSendingBatch).not.toHaveBeenCalled()

      // Action ②: open send dialog then click 取消
      const sendBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'),
      )[0]
      sendBtn.props.onClick()
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(1)
      })
      const sendDialog = findNodes(root, n => n.props.class === 'el-dialog-stub')[0]
      expect(collectText(sendDialog)).toContain('人工确认：批量发送前 10 岗招呼语')
      const sendCancelBtn = findNodes(
        sendDialog,
        n => n.tag === 'button' && collectText(n).trim() === '取消',
      )[0]
      expect(sendCancelBtn).toBeDefined()
      sendCancelBtn.props.onClick()
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(0)
      })
      expect(apiMocks.approveSending).not.toHaveBeenCalled()
      expect(apiMocks.runSendingBatch).not.toHaveBeenCalled()
      expect(apiMocks.createMaterialBatch).not.toHaveBeenCalled()
    } finally {
      unmount()
    }
  })

  it('hides Top-N controls outside pending_contact and disables buttons when adapters are disabled or no candidates match', async () => {
    setupSessionStorage()
    setupDefaults({ materialMode: 'disabled', sendMode: 'fixture' })
    apiMocks.boardPage.mockResolvedValue(makeBoard([makeItem(31, { latest_greeting: null })], 1, 10, 1))

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        const btn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'))[0]
        expect(btn?.props.disabled).toBe(false)
      })

      const greetingBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('批量定制前 10 岗招呼语'),
      )[0]
      const sendBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'),
      )[0]
      expect(greetingBtn.props.disabled).toBe(true)
      expect(sendBtn.props.disabled).toBe(false)

      // 0 send candidates -> notifyInfo directly without opening dialog
      sendBtn.props.onClick()
      await vi.waitFor(() => {
        expect(apiMocks.elMessageInfo).toHaveBeenCalled()
      })
      expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(0)

      // Switch to awaiting_reply -> Top-N controls disappear while existing send button remains
      const statusSelect = findNodes(root, n => n.tag === 'select' && n.props['aria-label'] === '看板状态')[0]
      statusSelect.props.onChange('awaiting_reply')
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'topn-bar').length).toBe(0)
      })
      expect(collectText(root)).toContain('确认所选 0 岗并发送')
    } finally {
      unmount()
    }
  })

  it('disables both Top-N buttons while any batch is running', async () => {
    setupSessionStorage()
    setupDefaults()
    const items = [
      makeItem(41, { latest_greeting: { id: 'g41', text: '您好，匹配 41', review_status: 'ready' } }),
    ]
    apiMocks.boardPage.mockImplementation(async (_search, _sort, page, pageSize) =>
      makeBoard(items, page, pageSize, 1),
    )
    let resolveRun!: (value: SendTask[]) => void
    apiMocks.approveSending.mockResolvedValue([
      {
        id: 't-41',
        batch_id: 'batch-running-1',
        job_id: 41,
        stable_job_id: 'job-41',
        title: '全栈开发工程师 41',
        company: '星云科技 41',
        status: 'running',
        error_code: '',
        approved_at: '2026-12-20T09:00:00+08:00',
        updated_at: '2026-12-20T09:01:00+08:00',
        finished_at: null,
        snapshot: {
          resume_version_id: 'res_41',
          greeting_version_id: 'g41',
          greeting_text: '您好，匹配 41',
          send_images: false,
          pages: [],
        },
        steps: [],
      },
    ])
    apiMocks.runSendingBatch.mockImplementation(
      () => new Promise<SendTask[]>(resolve => { resolveRun = resolve }),
    )
    apiMocks.sendingBatchSummary.mockResolvedValue({
      total: 1,
      pending: 0,
      running: 0,
      sent: 1,
      failed: 0,
      needs_review: 0,
      paused: 0,
      cancelled: 0,
      interrupted: 0,
    })

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        const btn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'))[0]
        expect(btn?.props.disabled).toBe(false)
      })
      const sendBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'),
      )[0]
      sendBtn.props.onClick()
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(1)
      })
      const confirmBtn = findNodes(
        root,
        n => n.tag === 'button' && collectText(n).includes('确认纯文字发送 1 岗'),
      )[0]
      confirmBtn.props.onClick()

      await vi.waitFor(() => {
        const gBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量定制前 10 岗招呼语'))[0]
        const sBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'))[0]
        expect(gBtn?.props.disabled).toBe(true)
        expect(sBtn?.props.disabled).toBe(true)
      })

      resolveRun([])
      await vi.waitFor(() => {
        const gBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量定制前 10 岗招呼语'))[0]
        const sBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('批量发送前 10 岗招呼语'))[0]
        expect(gBtn?.props.disabled).toBe(false)
        expect(sBtn?.props.disabled).toBe(false)
      })
    } finally {
      unmount()
    }
  })
})
