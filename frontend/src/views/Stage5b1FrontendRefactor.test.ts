import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import settingsSource from './SettingsView.vue?raw'
import boardSource from './JobBoardView.vue?raw'
import collectionSource from './CollectionView.vue?raw'
import preferenceEditorSource from '../components/candidate/PreferenceEditor.vue?raw'
import type { BoardStatus, FollowupBoard } from '../api/reviews'
import {
  applyOptimisticCompanyBlacklist,
  applyOptimisticNotePatch,
  applyOptimisticStatusTransition,
  cloneBoardSnapshot,
  cloneStatusCounts,
} from '../components/board/boardHelpers'

const apiMocks = vi.hoisted(() => ({
  boardPage: vi.fn(),
  reviewItem: vi.fn(),
  getOverviewSummary: vi.fn(),
  sendingConfig: vi.fn(),
  materialConfig: vi.fn(),
  getSendingPolicy: vi.fn(),
  getChatReplies: vi.fn(),
  setFollowup: vi.fn(),
  addCompanyBlacklist: vi.fn(),
  saveJobNote: vi.fn(),
  getCompanyBlacklist: vi.fn(),
  removeCompanyBlacklist: vi.fn(),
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
  createMaterialBatch: vi.fn(),
  materialConfig: apiMocks.materialConfig,
}))

vi.mock('../api/sending', () => ({
  approveSending: vi.fn(),
  recentSending: vi.fn(async () => []),
  runSendingBatch: vi.fn(),
  sendingConfig: apiMocks.sendingConfig,
  setFollowup: apiMocks.setFollowup,
  sendingQueue: vi.fn(async () => []),
}))

vi.mock('../api/settings', () => ({
  addCompanyBlacklist: apiMocks.addCompanyBlacklist,
  getCompanyBlacklist: apiMocks.getCompanyBlacklist,
  removeCompanyBlacklist: apiMocks.removeCompanyBlacklist,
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

vi.mock('../components/board/BoardToolbar.vue', async () => {
  const VueMod = await import('vue')
  const { compileScript, compileTemplate, parse } = await import('vue/compiler-sfc')
  const actual = await vi.importActual<typeof import('../components/board/BoardToolbar.vue')>('../components/board/BoardToolbar.vue')
  const raw = (await import('../components/board/BoardToolbar.vue?raw')).default
  const { descriptor } = parse(raw, { filename: 'BoardToolbar.vue' })
  const bindings = compileScript(descriptor, { id: 'BoardToolbar.vue' }).bindings
  const { code } = compileTemplate({ source: descriptor.template!.content, filename: 'BoardToolbar.vue', id: 'BoardToolbar.vue', compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] } })
  return { default: { ...actual.default, render: new Function('Vue', code)(VueMod) } }
})

vi.mock('../components/board/BoardJobCard.vue', async () => {
  const VueMod = await import('vue')
  const { compileScript, compileTemplate, parse } = await import('vue/compiler-sfc')
  const actual = await vi.importActual<typeof import('../components/board/BoardJobCard.vue')>('../components/board/BoardJobCard.vue')
  const raw = (await import('../components/board/BoardJobCard.vue?raw')).default
  const { descriptor } = parse(raw, { filename: 'BoardJobCard.vue' })
  const bindings = compileScript(descriptor, { id: 'BoardJobCard.vue' }).bindings
  const { code } = compileTemplate({ source: descriptor.template!.content, filename: 'BoardJobCard.vue', id: 'BoardJobCard.vue', compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] } })
  return { default: { ...actual.default, render: new Function('Vue', code)(VueMod) } }
})

vi.mock('../components/board/JobNoteDialog.vue', async () => {
  const VueMod = await import('vue')
  const { compileScript, compileTemplate, parse } = await import('vue/compiler-sfc')
  const actual = await vi.importActual<typeof import('../components/board/JobNoteDialog.vue')>('../components/board/JobNoteDialog.vue')
  const raw = (await import('../components/board/JobNoteDialog.vue?raw')).default
  const { descriptor } = parse(raw, { filename: 'JobNoteDialog.vue' })
  const bindings = compileScript(descriptor, { id: 'JobNoteDialog.vue' }).bindings
  const { code } = compileTemplate({ source: descriptor.template!.content, filename: 'JobNoteDialog.vue', id: 'JobNoteDialog.vue', compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] } })
  return { default: { ...actual.default, render: new Function('Vue', code)(VueMod) } }
})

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
            slots.reference?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { disabled: Boolean, loading: Boolean, type: String, plain: Boolean, size: String },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'button',
          { ...attrs, type: 'button', disabled: props.disabled, onClick: () => emit('click') },
          slots.default?.(),
        )
    },
  })
  const ElPopconfirm = defineComponent({
    props: { title: String, confirmButtonText: String, cancelButtonText: String },
    emits: ['confirm'],
    setup(_props, { slots, emit }) {
      return () =>
        h('div', { 'data-popconfirm': 'true', onConfirm: () => emit('confirm') }, [
          slots.reference?.(),
        ])
    },
  })
  const ElSkeleton = defineComponent({
    props: { rows: Number, animated: Boolean },
    setup(props) {
      return () => h('div', { class: 'el-skeleton-stub', 'data-rows': props.rows })
    },
  })
  return {
    ElAlert: container('div', 'el-alert-stub'),
    ElButton,
    ElCard: container('div', 'el-card-stub'),
    ElCheckbox: container('label', 'el-checkbox-stub'),
    ElDialog: defineComponent({
      props: { modelValue: Boolean, title: String, width: String },
      emits: ['update:modelValue'],
      setup(props, { slots }) {
        return () =>
          props.modelValue
            ? h('div', { class: 'el-dialog-stub', 'data-title': props.title }, [
                slots.default?.(),
                slots.footer?.(),
              ])
            : null
      },
    }),
    ElEmpty: container('div', 'el-empty-stub'),
    ElInput: defineComponent({
      props: { modelValue: String, placeholder: String, type: String },
      emits: ['update:modelValue', 'input'],
      setup(props, { emit, attrs }) {
        return () =>
          h('input', {
            ...attrs,
            value: props.modelValue ?? '',
            placeholder: props.placeholder,
            onInput: (val: string) => {
              emit('update:modelValue', val)
              emit('input', val)
            },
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
    ElPopconfirm,
    ElSelect: container('select', 'el-select-stub'),
    ElSkeleton,
    ElTag: container('span', 'el-tag-stub'),
  }
})

import JobBoardView from './JobBoardView.vue'
import CompanyBlacklistCard from '../components/settings/CompanyBlacklistCard.vue'
import blacklistCardSource from '../components/settings/CompanyBlacklistCard.vue?raw'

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

function mount(component: VNode) {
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
  const app = renderer.createApp({ render: () => component })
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

function makeBoard(overrides: Partial<FollowupBoard> = {}): FollowupBoard {
  return {
    total: 2,
    page: 1,
    page_size: 10,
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
      created_at: '2026-12-05T00:00:00+08:00',
    },
    items: [
      {
        review_item_id: 101,
        job_id: 11,
        job_ref: 'job-11',
        title: 'Python 后端工程师',
        company: '星辰智联科技有限公司',
        availability: 'active',
        detail_url: 'https://www.zhipin.com/job_detail/11.html',
        reviewed_at: '2026-12-05T09:50:00+08:00',
        review: {
          decision_type: 'full',
          base_score: 80,
          role_summary: '负责 Python 后端服务开发',
          primary_reason: '核心技能高度匹配',
        },
        projection: {
          base_score: 80,
          benefit_adjustment: 5,
          bonus_adjustment: 0,
          total_adjustment: 5,
          final_score: 85,
          excluded_by_bottom_line: false,
          eligible: true,
          threshold: 75,
        },
        followup: {
          status: 'pending_contact',
          version_seq: 1,
          status_updated_at: '2026-12-05T10:00:00+08:00',
        },
        note: {
          job_id: 11,
          content: '原备注内容',
          updated_at: '2026-12-05T09:00:00+08:00',
        },
        has_updates: false,
        send_type: null,
        latest_failure: null,
      },
      {
        review_item_id: 102,
        job_id: 12,
        job_ref: 'job-12',
        title: '全栈开发工程师',
        company: '海风云计算有限公司',
        availability: 'active',
        detail_url: 'https://www.zhipin.com/job_detail/12.html',
        reviewed_at: '2026-12-05T09:50:00+08:00',
        review: {
          decision_type: 'full',
          base_score: 76,
          role_summary: '负责 Web 平台研发',
          primary_reason: '经验契合',
        },
        projection: {
          base_score: 76,
          benefit_adjustment: 0,
          bonus_adjustment: 0,
          total_adjustment: 0,
          final_score: 76,
          excluded_by_bottom_line: false,
          eligible: true,
          threshold: 75,
        },
        followup: {
          status: 'pending_contact',
          version_seq: 1,
          status_updated_at: '2026-12-05T10:00:00+08:00',
        },
        note: null,
        has_updates: false,
        send_type: null,
        latest_failure: null,
      },
    ],
    ...overrides,
  }
}

function makeCounts(): Record<BoardStatus, number> {
  return {
    pending_contact: 2,
    awaiting_reply: 1,
    communicating: 0,
    interviewable: 0,
    offer: 0,
    rejected: 0,
    hidden: 0,
    early_exit: 0,
  }
}

function setupDefaultBoardApis(boardPayload: FollowupBoard = makeBoard()) {
  apiMocks.boardPage.mockResolvedValue(boardPayload)
  apiMocks.getOverviewSummary.mockResolvedValue({ funnel: { status_counts: makeCounts() } })
  apiMocks.sendingConfig.mockResolvedValue({ mode: 'fixture', message: 'fixture mode' })
  apiMocks.materialConfig.mockResolvedValue({ mode: 'fixture' })
  apiMocks.getSendingPolicy.mockResolvedValue(null)
  apiMocks.getChatReplies.mockResolvedValue(null)
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('Stage 5B-1 Frontend Refactor, UX Enhancements, and Optimistic Rollback', () => {
  it('keeps SettingsView.vue and JobBoardView.vue each <= 400 lines and expands minified SFCs cleanly', () => {
    const settingsLines = settingsSource.split(/\r?\n/).length
    const boardLines = boardSource.split(/\r?\n/).length
    expect(settingsLines).toBeLessThanOrEqual(400)
    expect(boardLines).toBeLessThanOrEqual(400)

    for (const [name, src] of [
      ['CollectionView.vue', collectionSource],
      ['PreferenceEditor.vue', preferenceEditorSource],
    ] as const) {
      const styleMatch = src.match(/<style[^>]*>([\s\S]*?)<\/style>/)
      expect(styleMatch, `${name} style block`).not.toBeNull()
      const styleLines = styleMatch![1].split(/\r?\n/)
      for (const line of styleLines) {
        expect(line.length, `${name} style line too long`).toBeLessThan(300)
      }
      expect(src.split(/\r?\n/).length).toBeGreaterThan(120)
    }

    expect(preferenceEditorSource).toContain('.grid > label')
    expect(preferenceEditorSource).toContain('.choices :deep(.el-checkbox)')
    expect(preferenceEditorSource).toContain('margin-right: 0;')
  })

  it('provides pure optimistic state helpers that cleanly transition, filter, patch, and restore snapshots', () => {
    const board = makeBoard()
    const counts = makeCounts()
    const boardSnap = cloneBoardSnapshot(board)
    const countsSnap = cloneStatusCounts(counts)

    const statusResult = applyOptimisticStatusTransition(board, counts, 11, 'pending_contact', 'awaiting_reply')
    expect(statusResult.board?.items.map(i => i.job_id)).toEqual([12])
    expect(statusResult.board?.total).toBe(1)
    expect(statusResult.statusCounts?.pending_contact).toBe(1)
    expect(statusResult.statusCounts?.awaiting_reply).toBe(2)
    expect(board.items.map(i => i.job_id)).toEqual([11, 12])
    expect(boardSnap?.items.map(i => i.job_id)).toEqual([11, 12])
    expect(countsSnap?.pending_contact).toBe(2)

    const blResult = applyOptimisticCompanyBlacklist(board, counts, '星辰智联科技有限公司', 'pending_contact')
    expect(blResult.board?.items.map(i => i.job_id)).toEqual([12])
    expect(blResult.board?.total).toBe(1)
    expect(blResult.statusCounts?.pending_contact).toBe(1)
    expect([...blResult.removedJobIds]).toEqual([11])

    const patched = applyOptimisticNotePatch(board, 11, {
      job_id: 11,
      content: '新备注',
      updated_at: '2026-12-06T00:00:00Z',
    })
    expect(patched?.items[0].note?.content).toBe('新备注')
    expect(board.items[0].note?.content).toBe('原备注内容')
  })

  it('renders 3 skeleton cards during initial loading and actionable empty-state guides when empty', async () => {
    let resolveBoard!: (value: FollowupBoard) => void
    apiMocks.boardPage.mockImplementation(
      () =>
        new Promise<FollowupBoard>(resolve => {
          resolveBoard = resolve
        }),
    )
    apiMocks.getOverviewSummary.mockResolvedValue({ funnel: { status_counts: makeCounts() } })
    apiMocks.sendingConfig.mockResolvedValue({ mode: 'fixture', message: 'fixture mode' })
    apiMocks.materialConfig.mockResolvedValue({ mode: 'fixture' })
    apiMocks.getSendingPolicy.mockResolvedValue(null)
    apiMocks.getChatReplies.mockResolvedValue(null)

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-skeleton-stub').length).toBe(3)
      })
      expect(boardSource).toContain('<el-skeleton')
      expect(boardSource).toContain('skeleton-card')

      resolveBoard(makeBoard({ total: 0, items: [] }))
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-empty-stub').length).toBe(1)
      })
      const emptyText = collectText(root)
      expect(emptyText).toContain('前往模型筛选')
      expect(emptyText).toContain('前往岗位采集')
      expect(boardSource).toContain('清空搜索条件')
      expect(boardSource).toContain('/screening')
      expect(boardSource).toContain('/jobs')
    } finally {
      unmount()
    }
  })

  it('rolls back optimistic status change, company blacklist, and note edit on API rejection', async () => {
    setupDefaultBoardApis()
    apiMocks.setFollowup.mockRejectedValueOnce(new Error('状态更新接口异常'))
    apiMocks.addCompanyBlacklist.mockRejectedValueOnce(new Error('黑名单接口异常'))
    apiMocks.saveJobNote.mockRejectedValueOnce(new Error('备注接口异常'))
    vi.stubGlobal('window', { open: vi.fn() })

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('Python 后端工程师')
      })

      const openMoreMenu = async () => {
        const moreBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '更多 ▾')[0]
        expect(moreBtn).toBeDefined()
        moreBtn.props.onClick()
        await Vue.nextTick()
      }

      // 1) Optimistic status change -> reject -> rollback
      await openMoreMenu()
      const contactBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '标记已联系')[0]
      expect(contactBtn).toBeDefined()
      contactBtn.props.onClick()
      await vi.waitFor(() => {
        expect(apiMocks.elMessageError).toHaveBeenCalledWith('状态更新接口异常')
      })
      expect(collectText(root)).toContain('Python 后端工程师')
      expect(collectText(root)).toContain('门槛 75 · 共 2 岗')

      // 2) Optimistic blacklist -> reject -> rollback
      await openMoreMenu()
      const popconfirm = findNodes(root, n => n.props['data-popconfirm'] === 'true')[0]
      expect(popconfirm).toBeDefined()
      popconfirm.props.onConfirm()
      await vi.waitFor(() => {
        expect(apiMocks.elMessageError).toHaveBeenCalledWith('黑名单接口异常')
      })
      expect(collectText(root)).toContain('星辰智联科技有限公司')
      expect(collectText(root)).toContain('门槛 75 · 共 2 岗')

      // 3) Optimistic note edit -> reject -> rollback and keep dialog open with error
      await openMoreMenu()
      const editNoteBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '编辑备注')[0]
      expect(editNoteBtn).toBeDefined()
      editNoteBtn.props.onClick()
      await vi.waitFor(() => {
        expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(1)
      })
      const saveNoteBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '保存备注')[0]
      saveNoteBtn.props.onClick()
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('备注接口异常')
      })
      expect(findNodes(root, n => n.props.class === 'el-dialog-stub').length).toBe(1)
      expect(collectText(root)).toContain('原备注内容')
    } finally {
      unmount()
    }
  })

  it('rolls back optimistic company blacklist removal in CompanyBlacklistCard on API rejection', async () => {
    apiMocks.getCompanyBlacklist.mockResolvedValue({
      items: [{ company: '测试外包有限公司', reason: '外包', created_at: '2026-12-05T10:00:00+08:00' }],
      count: 1,
    })
    apiMocks.removeCompanyBlacklist.mockRejectedValueOnce(new Error('移出失败'))

    const comp = clientComponent(CompanyBlacklistCard, blacklistCardSource, 'CompanyBlacklistCard.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('测试外包有限公司')
      })
      const removeBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '移出')[0]
      removeBtn.props.onClick()
      await vi.waitFor(() => {
        expect(apiMocks.elMessageError).toHaveBeenCalledWith('移出失败')
      })
      expect(collectText(root)).toContain('测试外包有限公司')
      expect(collectText(root)).toContain('已拉黑 1 家')
    } finally {
      unmount()
    }
  })

  it('renders model-match threshold wording, low base_score warning, direct mark-interviewable, and undo button on awaiting_reply card', async () => {
    const baseItem = makeBoard().items[0]
    const awaitingBoard = makeBoard({
      total: 1,
      items: [
        {
          ...baseItem,
          projection: {
            ...baseItem.projection,
            base_score: 70,
            benefit_adjustment: 10,
            bonus_adjustment: 0,
            total_adjustment: 10,
            final_score: 80,
            eligible: false,
            threshold: 75,
          },
          followup: {
            status: 'awaiting_reply',
            version_seq: 3,
            status_updated_at: '2026-12-06T10:00:00+08:00',
          },
        },
      ],
    })
    setupDefaultBoardApis(awaitingBoard)
    apiMocks.setFollowup.mockResolvedValue({
      job_id: 11,
      status: 'interviewable',
      previous_status: 'awaiting_reply',
      version_seq: 4,
    })

    const comp = clientComponent(JobBoardView, boardSource, 'JobBoardView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('门槛 75 · 共 1 岗')
      })
      const renderedText = collectText(root)
      expect(renderedText).toContain('当前模型匹配分 70 低于门槛 75')
      expect(renderedText).not.toContain('当前总分')

      const moreBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '更多 ▾')[0]
      expect(moreBtn).toBeDefined()
      moreBtn.props.onClick()
      await Vue.nextTick()

      const interviewBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '标记可面试')[0]
      const undoBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '撤回上一步')[0]
      expect(interviewBtn).toBeDefined()
      expect(undoBtn).toBeDefined()

      interviewBtn.props.onClick()
      await vi.waitFor(() => {
        expect(apiMocks.setFollowup).toHaveBeenCalledWith(11, 'interviewable', 3)
      })
    } finally {
      unmount()
    }
  })
})
