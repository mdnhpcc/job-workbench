import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import ManualJobPasteDialog from './ManualJobPasteDialog.vue'
import dialogSource from './ManualJobPasteDialog.vue?raw'
import { MANUAL_JOB_INGESTED_EVENT } from '../../utils/manualPasteEvents'

const routerPushMock = vi.fn()
const apiMocks = vi.hoisted(() => ({
  createManualJob: vi.fn(),
  reviewConfig: vi.fn(),
  createReviewBatch: vi.fn(),
  runReviewBatch: vi.fn(),
  msgSuccess: vi.fn(),
  msgWarning: vi.fn(),
  msgError: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPushMock }),
}))

vi.mock('../../api/collection', () => ({
  createManualJob: apiMocks.createManualJob,
}))

vi.mock('../../api/reviews', () => ({
  reviewConfig: apiMocks.reviewConfig,
  createReviewBatch: apiMocks.createReviewBatch,
  runReviewBatch: apiMocks.runReviewBatch,
}))

vi.mock('element-plus', () => {
  const ElAlert = defineComponent({
    props: { title: String, type: String },
    setup(props) {
      return () => h('div', { class: `el-alert-stub alert-${props.type ?? 'info'}` }, props.title ?? '')
    },
  })
  const ElButton = defineComponent({
    props: { type: String, plain: Boolean, loading: Boolean, disabled: Boolean },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'button',
          { ...attrs, type: 'button', disabled: props.disabled || props.loading, onClick: () => emit('click') },
          slots.default?.(),
        )
    },
  })
  const ElDialog = defineComponent({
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
  })
  const ElInput = defineComponent({
    props: { modelValue: String, type: String, placeholder: String, id: String },
    emits: ['update:modelValue'],
    setup(props, { emit, attrs }) {
      return () =>
        h(props.type === 'textarea' ? 'textarea' : 'input', {
          ...attrs,
          id: props.id,
          value: props.modelValue ?? '',
          placeholder: props.placeholder,
          onInput: (value: string | Event) => {
            const next = typeof value === 'string' ? value : (value.target as HTMLInputElement).value
            emit('update:modelValue', next)
          },
        })
    },
  })
  const ElTag = defineComponent({
    props: { size: String, type: String },
    setup(_props, { slots }) {
      return () => h('span', { class: 'el-tag-stub' }, slots.default?.())
    },
  })
  return {
    ElAlert,
    ElButton,
    ElDialog,
    ElInput,
    ElTag,
    ElMessage: {
      success: apiMocks.msgSuccess,
      warning: apiMocks.msgWarning,
      error: apiMocks.msgError,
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

function makeNode(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, children: [] }
}

function removeNode(child: TestNode) {
  if (!child.parent) return
  const idx = child.parent.children.indexOf(child)
  if (idx >= 0) child.parent.children.splice(idx, 1)
  child.parent = undefined
}

function mount(vnode: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => makeNode(tag),
    createText: text => makeNode(undefined, text),
    createComment: () => makeNode(),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.children = []; target.text = text },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _prev, next) => { target.props[key] = next },
    insert(child, parent, anchor) {
      removeNode(child)
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      parent.children.splice(idx >= 0 ? idx : parent.children.length, 0, child)
      child.parent = parent
    },
    remove: removeNode,
  })
  const root = makeNode('root')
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

const VALID_JD = '负责 Python FastAPI 后端服务研发，维护高可用 SQLite 与异步任务系统，有 3 年以上工程实践经验。'

const sampleJob = (overrides: Record<string, unknown> = {}) => ({
  job_id: 12,
  platform: 'liepin',
  ingest_mode: 'manual',
  stable_job_id: 'liepin:12',
  normalized_url: 'https://www.liepin.com/job/19123456.shtml',
  title: 'Python 后端工程师',
  company: '星海科技',
  city: '上海',
  salary: '25-40K',
  availability: 'active',
  updated_at: '2026-12-25T10:00:00+08:00',
  capabilities: {
    can_open_source_url: true,
    can_send_via_connector: false,
    can_monitor_chat: false,
  },
  ...overrides,
})

afterEach(() => {
  routerPushMock.mockReset()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

describe('ManualJobPasteDialog', () => {
  it('validates JD min length, invalid URL, infers platform live, and toggles collapsed optional metadata', async () => {
    const comp = clientComponent(ManualJobPasteDialog, dialogSource, 'ManualJobPasteDialog.vue')
    const { root, unmount } = mount(h(comp, { modelValue: true }))
    try {
      const saveOnlyBtn = () => findNodes(root, n => n.tag === 'button' && collectText(n).includes('先存待筛'))[0]
      const jdArea = () => findNodes(root, n => n.tag === 'textarea')[0]
      const urlInput = () => findNodes(root, n => n.props.id === 'manual-source-url')[0]

      // 1) Too short JD
      jdArea().props.onInput('太短的JD')
      await Vue.nextTick()
      saveOnlyBtn().props.onClick()
      await Vue.nextTick()
      expect(collectText(root)).toContain('至少需要 20 个字')
      expect(apiMocks.createManualJob).not.toHaveBeenCalled()

      // 2) Valid JD + invalid URL
      jdArea().props.onInput(VALID_JD)
      urlInput().props.onInput('ftp://invalid.example/job/1')
      await Vue.nextTick()
      expect(collectText(root)).toContain('必须为有效的 http:// 或 https:// 网址')
      saveOnlyBtn().props.onClick()
      await Vue.nextTick()
      expect(apiMocks.createManualJob).not.toHaveBeenCalled()

      // 3) Platform inference updates live
      urlInput().props.onInput('https://www.liepin.com/job/19123456.shtml')
      await Vue.nextTick()
      expect(collectText(root)).toContain('自动识别：猎聘')

      // 4) Optional metadata section starts collapsed and expands on click
      expect(collectText(root)).toContain('▸ 手动填写公司与岗位名（选填）')
      expect(findNodes(root, n => n.props.placeholder === '选填，例如：某科技有限公司').length).toBe(0)
      const toggleBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('手动填写公司与岗位名'))[0]
      toggleBtn.props.onClick()
      await Vue.nextTick()
      expect(findNodes(root, n => n.props.placeholder === '选填，例如：某科技有限公司').length).toBe(1)
    } finally {
      unmount()
    }
  })

  it('saves and keeps dialog open on 先存待筛, clearing form and emitting event', async () => {
    const dispatchMock = vi.fn()
    vi.stubGlobal('window', { dispatchEvent: dispatchMock })
    apiMocks.createManualJob.mockResolvedValue({
      status: 'created',
      match_type: null,
      created: true,
      job: sampleJob(),
    })

    const ingestedHandler = vi.fn()
    const updateModel = vi.fn()
    const comp = clientComponent(ManualJobPasteDialog, dialogSource, 'ManualJobPasteDialog.vue')
    const { root, unmount } = mount(
      h(comp, { modelValue: true, onIngested: ingestedHandler, 'onUpdate:modelValue': updateModel }),
    )
    try {
      findNodes(root, n => n.tag === 'textarea')[0].props.onInput(VALID_JD)
      findNodes(root, n => n.props.id === 'manual-source-url')[0].props.onInput('https://www.liepin.com/job/19123456.shtml')
      await Vue.nextTick()

      const saveOnlyBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('先存待筛'))[0]
      saveOnlyBtn.props.onClick()

      await vi.waitFor(() => {
        expect(apiMocks.createManualJob).toHaveBeenCalledWith({
          jd_text: VALID_JD,
          source_url: 'https://www.liepin.com/job/19123456.shtml',
          platform: 'liepin',
          conflict_action: 'detect',
        })
      })
      await vi.waitFor(() => {
        expect(ingestedHandler).toHaveBeenCalledWith(expect.objectContaining({ job_id: 12, platform: 'liepin', status: 'created' }))
      })
      expect(updateModel).not.toHaveBeenCalledWith(false)
      expect(findNodes(root, n => n.tag === 'textarea')[0].props.value).toBe('')
      expect(collectText(root)).toContain('可继续粘贴下一个')
      expect(dispatchMock).toHaveBeenCalledWith(
        expect.objectContaining({ type: MANUAL_JOB_INGESTED_EVENT }),
      )
    } finally {
      unmount()
    }
  })

  it('handles 保存并立即精筛 for both active model mode and disabled model mode', async () => {
    vi.stubGlobal('window', { dispatchEvent: vi.fn() })
    apiMocks.createManualJob.mockResolvedValue({
      status: 'created',
      match_type: null,
      created: true,
      job: sampleJob({ job_id: 21, platform: 'zhilian' }),
    })
    apiMocks.reviewConfig.mockResolvedValueOnce({ mode: 'fixture' })
    apiMocks.createReviewBatch.mockResolvedValueOnce({ id: 'batch-21' })
    apiMocks.runReviewBatch.mockResolvedValueOnce({ id: 'batch-21', status: 'completed' })

    const updateModel = vi.fn()
    const comp = clientComponent(ManualJobPasteDialog, dialogSource, 'ManualJobPasteDialog.vue')
    const { root, unmount } = mount(h(comp, { modelValue: true, 'onUpdate:modelValue': updateModel }))
    try {
      findNodes(root, n => n.tag === 'textarea')[0].props.onInput(VALID_JD)
      await Vue.nextTick()
      findNodes(root, n => n.tag === 'button' && collectText(n).includes('保存并立即精筛'))[0].props.onClick()

      await vi.waitFor(() => {
        expect(apiMocks.createReviewBatch).toHaveBeenCalledWith({
          mode: 'fake',
          job_ids: [21],
          reasoning_effort: 'high',
          auto_generate_greetings: true,
        })
        expect(apiMocks.runReviewBatch).toHaveBeenCalledWith('batch-21')
        expect(updateModel).toHaveBeenCalledWith(false)
        expect(routerPushMock).toHaveBeenCalledWith('/screening')
      })

      // Now test disabled model mode keeps saved job and guides user
      apiMocks.reviewConfig.mockResolvedValueOnce({ mode: 'disabled' })
      findNodes(root, n => n.tag === 'textarea')[0].props.onInput(VALID_JD)
      await Vue.nextTick()
      findNodes(root, n => n.tag === 'button' && collectText(n).includes('保存并立即精筛'))[0].props.onClick()

      await vi.waitFor(() => {
        expect(collectText(root)).toContain('模型尚未就绪')
        expect(collectText(root)).toContain('API Key')
      })
    } finally {
      unmount()
    }
  })

  it('enforces two-layer dedup: exact_url forbids force_create, jd_fingerprint allows all 3 actions', async () => {
    vi.stubGlobal('window', { dispatchEvent: vi.fn() })
    apiMocks.reviewConfig.mockResolvedValue({ mode: 'fixture' })
    apiMocks.createReviewBatch.mockResolvedValue({ id: 'batch-dup' })
    apiMocks.runReviewBatch.mockResolvedValue({ id: 'batch-dup', status: 'completed' })

    const comp = clientComponent(ManualJobPasteDialog, dialogSource, 'ManualJobPasteDialog.vue')
    const { root, unmount } = mount(h(comp, { modelValue: true }))
    try {
      // Layer 1: exact_url
      apiMocks.createManualJob.mockResolvedValueOnce({
        status: 'duplicate',
        match_type: 'exact_url',
        created: false,
        job: sampleJob({ job_id: 30 }),
        duplicates: [sampleJob({ job_id: 30 })],
      })
      findNodes(root, n => n.tag === 'textarea')[0].props.onInput(VALID_JD)
      await Vue.nextTick()
      findNodes(root, n => n.tag === 'button' && collectText(n).includes('保存并立即精筛'))[0].props.onClick()

      await vi.waitFor(() => {
        expect(collectText(root)).toContain('检测到相同原帖链接的已有岗位')
      })
      expect(collectText(root)).toContain('复用已有岗位')
      expect(collectText(root)).toContain('用新内容更新详情')
      expect(collectText(root)).not.toContain('仍作为新岗位保存')

      // Resolve exact_url via update_detail -> preserves save_and_screen intent
      apiMocks.createManualJob.mockResolvedValueOnce({
        status: 'updated',
        match_type: 'exact_url',
        created: false,
        job: sampleJob({ job_id: 30 }),
      })
      findNodes(root, n => n.tag === 'button' && collectText(n).includes('用新内容更新详情'))[0].props.onClick()
      await vi.waitFor(() => {
        expect(apiMocks.createManualJob).toHaveBeenLastCalledWith(
          expect.objectContaining({ conflict_action: 'update_detail', target_job_id: 30 }),
        )
        expect(apiMocks.createReviewBatch).toHaveBeenCalledWith({
          mode: 'fake',
          job_ids: [30],
          reasoning_effort: 'high',
          auto_generate_greetings: true,
        })
      })

      // Layer 2: jd_fingerprint -> exposes all 3 options including force_create
      apiMocks.createManualJob.mockResolvedValueOnce({
        status: 'duplicate',
        match_type: 'jd_fingerprint',
        created: false,
        job: sampleJob({ job_id: 40, platform: 'maimai' }),
        duplicates: [sampleJob({ job_id: 40, platform: 'maimai' })],
      })
      findNodes(root, n => n.tag === 'textarea')[0].props.onInput(VALID_JD)
      await Vue.nextTick()
      findNodes(root, n => n.tag === 'button' && collectText(n).includes('先存待筛'))[0].props.onClick()

      await vi.waitFor(() => {
        expect(collectText(root)).toContain('检测到高度相似或疑似重复的岗位')
      })
      const forceBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('仍作为新岗位保存'))[0]
      expect(forceBtn).toBeDefined()

      apiMocks.createManualJob.mockResolvedValueOnce({
        status: 'created',
        match_type: null,
        created: true,
        job: sampleJob({ job_id: 41, platform: 'manual' }),
      })
      forceBtn.props.onClick()
      await vi.waitFor(() => {
        expect(apiMocks.createManualJob).toHaveBeenLastCalledWith(
          expect.objectContaining({ conflict_action: 'force_create' }),
        )
      })
    } finally {
      unmount()
    }
  })
})
