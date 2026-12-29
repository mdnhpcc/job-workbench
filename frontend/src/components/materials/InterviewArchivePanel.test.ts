import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'
import InterviewArchivePanel from './InterviewArchivePanel.vue'
import archivePanelSource from './InterviewArchivePanel.vue?raw'
import MockInterviewPanel from './MockInterviewPanel.vue'
import mockInterviewPanelSource from './MockInterviewPanel.vue?raw'
import {
  createInterviewRecord,
  deleteInterviewRecord,
  extractInterviewGaps,
  interviewRecords,
  interviewResumes,
  prepareInterview,
  updateInterviewRecord,
} from '../../api/materials'

vi.mock('element-plus', () => {
  const passthrough = (tag = 'div', className?: string) =>
    defineComponent({
      props: {
        modelValue: [Boolean, Array, Number, String],
        title: String,
        description: String,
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
        link: Boolean,
        rows: Number,
        placeholder: String,
      },
      emits: ['update:modelValue', 'change', 'click', 'close'],
      setup(props, { slots, emit, attrs }) {
        return () =>
          h(tag, { class: className, ...attrs }, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            props.label !== undefined ? h('span', String(props.label)) : null,
            slots.default?.(),
            props.closable
              ? h(
                  'button',
                  {
                    type: 'button',
                    class: 'tag-close-btn',
                    onClick: () => emit('close'),
                  },
                  '×',
                )
              : null,
          ])
      },
    })

  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, link: Boolean, disabled: Boolean, loading: Boolean },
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

  const ElInput = defineComponent({
    props: { modelValue: String, type: String, placeholder: String, maxlength: [String, Number], rows: Number },
    emits: ['update:modelValue', 'keyup'],
    setup(props, { emit, attrs }) {
      return () =>
        h(props.type === 'textarea' ? 'textarea' : 'input', {
          ...attrs,
          value: props.modelValue ?? '',
          placeholder: props.placeholder,
          onInput: (event: any) => emit('update:modelValue', String(event?.target?.value ?? '')),
        })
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

  const ElPopconfirm = defineComponent({
    props: { title: String, confirmButtonText: String, cancelButtonText: String },
    emits: ['confirm'],
    setup(_props, { slots, emit }) {
      return () =>
        h('span', { class: 'el-popconfirm-stub' }, [
          slots.reference?.(),
          h(
            'button',
            {
              type: 'button',
              class: 'popconfirm-confirm-btn',
              onClick: () => emit('confirm'),
            },
            '确认操作',
          ),
        ])
    },
  })

  return {
    ElAlert: passthrough('div', 'el-alert-stub'),
    ElButton,
    ElCheckbox,
    ElCollapse: passthrough('div', 'el-collapse-stub'),
    ElCollapseItem: passthrough('div', 'el-collapse-item-stub'),
    ElEmpty: passthrough('div', 'el-empty-stub'),
    ElInput,
    ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
    ElOption: passthrough('option', 'el-option-stub'),
    ElPopconfirm,
    ElSelect: passthrough('select', 'el-select-stub'),
    ElTag: passthrough('span', 'el-tag-stub'),
  }
})

vi.mock('../../api/materials', () => ({
  interviewRecords: vi.fn(),
  createInterviewRecord: vi.fn(),
  updateInterviewRecord: vi.fn(),
  deleteInterviewRecord: vi.fn(),
  extractInterviewGaps: vi.fn(),
  interviewResumes: vi.fn(),
  prepareInterview: vi.fn(),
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

describe('InterviewArchivePanel and MockInterviewPanel past exposed gaps linkage', () => {
  it('renders records, extracts and merges gaps without clearing manual ones, creates, edits, and deletes records', async () => {
    const existingRecord = {
      id: 101,
      job_id: 7,
      round_name: '技术一面',
      interview_at: '2026-12-26 10:00',
      resume_version_id: 'rv-7',
      notes_text: '聊了 SQLite 并发事务',
      external_debrief_text: '### 暴露短板清单（便于回填档案）\n- SQLite 锁机制回答偏笼统',
      exposed_gaps: ['SQLite 锁机制回答偏笼统'],
      created_at: '2026-12-26T10:30:00+08:00',
      updated_at: '2026-12-26T10:30:00+08:00',
    }
    vi.mocked(interviewRecords).mockResolvedValue({
      job_id: 7,
      items: [existingRecord],
      aggregated_exposed_gaps: ['SQLite 锁机制回答偏笼统'],
    })
    vi.mocked(interviewResumes).mockResolvedValue({
      job_id: 7,
      resumes: [
        {
          resume_version_id: 'rv-7',
          created_at: '2026-12-25T09:00:00+08:00',
          has_image_send_record: false,
          has_manual_apply_record: true,
          is_submitted: true,
          send_note: '已记录手动投递使用',
        },
      ],
      preferred_resume_version_id: 'rv-7',
      facts_fallback_available: true,
      facts_fallback_id: '__facts_master__',
    })
    vi.mocked(extractInterviewGaps).mockResolvedValue({
      exposed_gaps: ['缺少线上压测指标口径', '手动保留短板'],
    })
    vi.mocked(createInterviewRecord).mockResolvedValue({
      ...existingRecord,
      id: 102,
      round_name: '技术二面',
    })
    vi.mocked(updateInterviewRecord).mockResolvedValue({
      ...existingRecord,
      round_name: '技术一面（已复盘）',
    })
    vi.mocked(deleteInterviewRecord).mockResolvedValue({ deleted: true, id: 101, job_id: 7 })

    const updatedCount = vi.fn()
    const PanelComp = await clientTsComponent(InterviewArchivePanel, archivePanelSource, 'InterviewArchivePanel.vue')
    const { root, unmount } = mount(
      h(PanelComp, { jobId: 7, open: true, onUpdated: updatedCount }),
    )

    try {
      await flushPromises()
      expect(interviewRecords).toHaveBeenCalledWith(7)
      const initialText = collectText(root)
      expect(initialText).toContain('面试档案（共 1 轮）')
      expect(initialText).toContain('本岗累计暴露短板（共 1 项）')
      expect(initialText).toContain('SQLite 锁机制回答偏笼统')

      // 1. Create flow: add manual gap -> extract gaps merges without clearing manual gap -> remove one -> save
      const addBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '新增面试轮次')[0]
      addBtn.props.onClick()
      await Vue.nextTick()

      const presetBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '技术二面')[0]
      presetBtn.props.onClick()
      await Vue.nextTick()

      const manualInput = findNodes(
        root,
        n => n.tag === 'input' && String(n.props.placeholder || '').includes('输入单条短板'),
      )[0]
      manualInput.props.onInput({ target: { value: '手动保留短板' } })
      await Vue.nextTick()
      const addGapBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '添加短板')[0]
      addGapBtn.props.onClick()
      await Vue.nextTick()

      const debriefTextarea = findNodes(
        root,
        n => n.tag === 'textarea' && String(n.props.placeholder || '').includes('外部 AI'),
      )[0]
      debriefTextarea.props.onInput({ target: { value: '### 暴露短板清单（便于回填档案）\n- 缺少线上压测指标口径' } })
      await Vue.nextTick()

      const extractBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '一键提取短板')[0]
      await extractBtn.props.onClick()
      await flushPromises()

      expect(extractInterviewGaps).toHaveBeenCalledWith(
        7,
        '### 暴露短板清单（便于回填档案）\n- 缺少线上压测指标口径',
      )
      const afterExtractText = collectText(root)
      expect(afterExtractText).toContain('手动保留短板')
      expect(afterExtractText).toContain('缺少线上压测指标口径')
      expect(afterExtractText).toContain('新增 1 条')

      // Save created record
      const saveBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '保存记录')[0]
      await saveBtn.props.onClick()
      await flushPromises()

      expect(createInterviewRecord).toHaveBeenCalledWith(
        7,
        expect.objectContaining({
          round_name: '技术二面',
          resume_version_id: 'rv-7',
          exposed_gaps: ['手动保留短板', '缺少线上压测指标口径'],
        }),
      )
      expect(updatedCount).toHaveBeenCalledTimes(1)

      // 2. Edit flow
      const editBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '编辑')[0]
      editBtn.props.onClick()
      await Vue.nextTick()

      const roundInput = findNodes(
        root,
        n => n.tag === 'input' && String(n.props.placeholder || '').includes('技术一面'),
      )[0]
      roundInput.props.onInput({ target: { value: '技术一面（已复盘）' } })
      await Vue.nextTick()

      const saveEditBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '保存修改')[0]
      await saveEditBtn.props.onClick()
      await flushPromises()
      expect(updateInterviewRecord).toHaveBeenCalledWith(
        7,
        101,
        expect.objectContaining({ round_name: '技术一面（已复盘）' }),
      )
      expect(updatedCount).toHaveBeenCalledTimes(2)

      // 3. Delete flow
      const confirmDeleteBtn = findNodes(root, n => n.props.class === 'popconfirm-confirm-btn')[0]
      await confirmDeleteBtn.props.onClick()
      await flushPromises()
      expect(deleteInterviewRecord).toHaveBeenCalledWith(7, 101)
      expect(updatedCount).toHaveBeenCalledTimes(3)
    } finally {
      unmount()
    }
  })

  it('InterviewArchivePanel emits go-mock-interview when clicking 去模拟面试定向练习 →', async () => {
    vi.mocked(interviewRecords).mockResolvedValue({
      job_id: 7,
      aggregated_exposed_gaps: ['并发事务边界不熟'],
      items: [
        {
          id: 101,
          job_id: 7,
          round_name: '技术一面',
          interview_at: null,
          resume_version_id: null,
          notes_text: '问答要点',
          external_debrief_text: '',
          exposed_gaps: ['并发事务边界不熟'],
          created_at: '2026-12-26T09:00:00+08:00',
          updated_at: '2026-12-26T09:00:00+08:00',
        },
      ],
    })
    vi.mocked(interviewResumes).mockResolvedValue({
      job_id: 7,
      resumes: [],
      preferred_resume_version_id: null,
      facts_fallback_available: true,
      facts_fallback_id: '__facts_master__',
      job_availability: 'active',
      has_job_note: false,
      job_note_preview: '',
      jd_hard_gaps: [],
      has_jd_hard_gaps: false,
      past_exposed_gaps: ['并发事务边界不熟'],
      has_past_exposed_gaps: true,
      interview_record_count: 1,
    })

    const onGoMockInterview = vi.fn()
    const Comp = await clientTsComponent(InterviewArchivePanel, archivePanelSource, 'InterviewArchivePanel.vue')
    const { root, unmount } = mount(h(Comp, { jobId: 7, open: true, onGoMockInterview }))
    try {
      await flushPromises()
      const btn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '去模拟面试定向练习 →')[0]
      expect(btn).toBeDefined()
      btn.props.onClick()
      expect(onGoMockInterview).toHaveBeenCalledTimes(1)
    } finally {
      unmount()
    }
  })

  it('MockInterviewPanel checks past exposed gaps by default when present and allows unchecking', async () => {
    vi.mocked(interviewResumes).mockResolvedValue({
      job_id: 88,
      resumes: [
        {
          resume_version_id: 'rv-88',
          created_at: '2026-12-26T09:00:00+08:00',
          has_image_send_record: false,
          has_manual_apply_record: false,
          is_submitted: false,
          send_note: '未记录简历发送',
        },
      ],
      preferred_resume_version_id: 'rv-88',
      facts_fallback_available: true,
      facts_fallback_id: '__facts_master__',
      job_availability: 'active',
      has_job_note: false,
      job_note_preview: '',
      jd_hard_gaps: [],
      has_jd_hard_gaps: false,
      past_exposed_gaps: ['SQLite WAL 并发锁边界模糊', '缺少量化吞吐口径'],
      has_past_exposed_gaps: true,
      interview_record_count: 2,
    })
    vi.mocked(prepareInterview).mockResolvedValue({
      job_id: 88,
      fact_version_id: 'f-1',
      resume_version_id: 'rv-88',
      shared_jd_preparation_id: 1,
      has_image_send_record: false,
      has_manual_apply_record: false,
      is_submitted: false,
      send_note: '未记录简历发送',
      interview_round: 'round2',
      resume_source: 'tailored_resume',
      job_availability: 'active',
      interview_char_count: 120,
      debrief_char_count: 80,
      interview_text: '面试文本',
      debrief_text: '复盘文本',
    })

    const MockComp = await clientTsComponent(MockInterviewPanel, mockInterviewPanelSource, 'MockInterviewPanel.vue')
    const { root, unmount } = mount(h(MockComp, { jobId: 88, embedded: true, open: true }))
    try {
      await flushPromises()
      const text = collectText(root)
      expect(text).toContain('附带过往面试暴露短板（共 2 项）')
      expect(text).toContain('SQLite WAL 并发锁边界模糊')

      const checkboxes = findNodes(root, n => n.tag === 'input' && n.props.type === 'checkbox')
      expect(checkboxes).toHaveLength(1)
      expect(checkboxes[0].props.checked).toBe(true)

      const prepareBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '准备两份文本')[0]
      await prepareBtn.props.onClick()
      await flushPromises()
      expect(prepareInterview).toHaveBeenLastCalledWith(
        88,
        expect.objectContaining({ include_past_exposed_gaps: true }),
      )

      checkboxes[0].props.onChange({ target: { checked: false } })
      await Vue.nextTick()
      await prepareBtn.props.onClick()
      await flushPromises()
      expect(prepareInterview).toHaveBeenLastCalledWith(
        88,
        expect.objectContaining({ include_past_exposed_gaps: false }),
      )
    } finally {
      unmount()
    }
  })
})
