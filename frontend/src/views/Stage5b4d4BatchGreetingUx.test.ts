import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'

import BoardJobCard from '../components/board/BoardJobCard.vue'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import ApprovalPanel from '../components/sending/ApprovalPanel.vue'
import approvalPanelSource from '../components/sending/ApprovalPanel.vue?raw'
import jobBoardSource from './JobBoardView.vue?raw'
import overviewSource from './OverviewView.vue?raw'
import { BOSS_CHAT_URL, openBossChat } from '../components/board/boardHelpers'
import type { BoardItem } from '../types/reviews'
import type { ApprovalItem, Followup } from '../types/sending'

vi.mock('element-plus', () => {
  const passthrough = (tag = 'div') =>
    defineComponent({
      props: { title: String, type: String, closable: Boolean, effect: String, size: String },
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, attrs, [
            props.title ? h('span', props.title) : null,
            slots.reference?.(),
            slots.default?.(),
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
    props: { modelValue: Boolean, disabled: Boolean, title: String },
    emits: ['update:modelValue', 'change'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'label',
          {
            ...attrs,
            'data-checkbox': 'true',
            'data-checked': String(Boolean(props.modelValue)),
            'data-disabled': String(Boolean(props.disabled)),
            title: props.title ?? attrs.title,
            onClick: () => {
              if (props.disabled) return
              const next = !props.modelValue
              emit('update:modelValue', next)
              emit('change', next)
            },
          },
          slots.default?.(),
        )
    },
  })
  return {
    ElAlert: passthrough('div'),
    ElButton,
    ElCheckbox,
    ElCollapse: passthrough('div'),
    ElCollapseItem: passthrough('div'),
    ElPopconfirm: passthrough('span'),
    ElTag: passthrough('span'),
  }
})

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

function node(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, children: [] }
}

function remove(child: TestNode) {
  const parent = child.parent
  if (!parent) return
  parent.children.splice(parent.children.indexOf(child), 1)
  child.parent = undefined
}

function mount(component: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => node(tag),
    createText: text => node(undefined, text),
    createComment: () => node(),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.text = text },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _, value) => { target.props[key] = value },
    insert(child, parent, anchor) {
      remove(child)
      parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
      child.parent = parent
    },
    remove,
  })
  const root = node()
  const app = renderer.createApp({ render: () => component })
  app.provide(ssrContextKey, {})
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function findNodes(root: TestNode, pred: (n: TestNode) => boolean): TestNode[] {
  return [...(pred(root) ? [root] : []), ...root.children.flatMap(child => findNodes(child, pred))]
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

function makeBoardItem(overrides: Partial<BoardItem & { followup: Followup }> = {}): BoardItem & { followup: Followup } {
  return {
    review_item_id: 101,
    job_id: 11,
    job_ref: 'job-11',
    title: 'AI 后端工程师',
    company: '星辰智算',
    availability: 'active',
    detail_url: 'https://www.zhipin.com/job_detail/job-11.html',
    reviewed_at: '2026-12-07T10:00:00+08:00',
    review: {
      decision_type: 'full',
      role_summary: '负责核心 Agent 编排与高并发服务研发',
      base_score: 88,
      primary_reason: '工程背景高度匹配',
    },
    projection: {
      decision_type: 'full',
      base_score: 88,
      benefit_adjustment: 0,
      bonus_adjustment: 0,
      total_adjustment: 0,
      final_score: 88,
      excluded_by_bottom_line: false,
      eligible: true,
      threshold: 75,
    },
    latest_failure: null,
    has_updates: false,
    send_type: null,
    note: null,
    latest_greeting: {
      id: 'gr_ready_1',
      text: '您好，我有 5 年分布式后端与 Agent 工程经验，期待进一步沟通。',
      review_status: 'ready',
    },
    latest_resume_id: 'res_1',
    followup: {
      status: 'pending_contact',
      version_seq: 1,
      status_updated_at: '2026-12-07T10:00:00+08:00',
    },
    ...overrides,
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('Stage 5B-4D-4 batch greeting UX, card greeting preview, text-only batch sending, and unified BOSS chat URL', () => {
  it('renders ready greeting right under 核心主责, enables 加入批量招呼发送名单 beside 加入批量定制名单, and emits toggle-approval', () => {
    const toggleApproval = vi.fn()
    const comp = clientComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')
    const item = makeBoardItem()
    const { root, unmount } = mount(
      h(comp, {
        item,
        status: 'pending_contact',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        sendDisabled: false,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [],
        'onToggle-approval': toggleApproval,
      }),
    )

    try {
      const fullText = collectText(root)
      const roleIdx = fullText.indexOf('核心主责：负责核心 Agent 编排与高并发服务研发')
      const greetingIdx = fullText.indexOf('招呼语：您好，我有 5 年分布式后端与 Agent 工程经验，期待进一步沟通。')
      const reasonIdx = fullText.indexOf('工程背景高度匹配')
      expect(roleIdx).toBeGreaterThan(-1)
      expect(greetingIdx).toBeGreaterThan(roleIdx)
      expect(reasonIdx).toBeGreaterThan(greetingIdx)

      const selectRow = findNodes(root, n => n.props.class === 'card-select-row')
      expect(selectRow.length).toBe(1)
      const checkboxes = findNodes(selectRow[0], n => n.props['data-checkbox'] === 'true')
      expect(checkboxes.length).toBe(2)
      expect(collectText(checkboxes[0])).toContain('加入批量定制名单')
      expect(collectText(checkboxes[1])).toContain('加入批量招呼发送名单')
      expect(checkboxes[1].props['data-disabled']).toBe('false')

      checkboxes[1].props.onClick()
      expect(toggleApproval).toHaveBeenCalledWith(item, true)
    } finally {
      unmount()
    }
  })

  it('hides greeting block and disables 加入批量招呼发送名单 with helpful title when greeting is missing or needs_edit', () => {
    const comp = clientComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')

    for (const latestGreeting of [
      null,
      { id: 'gr_edit', text: '需要修改的招呼语', review_status: 'needs_edit' as const },
    ]) {
      const item = makeBoardItem({ latest_greeting: latestGreeting })
      const { root, unmount } = mount(
        h(comp, {
          item,
          status: 'pending_contact',
          threshold: 75,
          focused: false,
          selected: false,
          approved: false,
          sendDisabled: false,
          changingFollowup: false,
          blacklisting: false,
          hrReplies: [],
        }),
      )
      try {
        expect(findNodes(root, n => n.props.class === 'greeting-preview')).toHaveLength(0)
        const checkboxes = findNodes(root, n => n.props['data-checkbox'] === 'true')
        const approvalBox = checkboxes.find(n => collectText(n).includes('加入批量招呼发送名单'))
        expect(approvalBox).toBeDefined()
        expect(approvalBox!.props['data-disabled']).toBe('true')
        expect(approvalBox!.props.title).toBe('请先生成并确认招呼语')
      } finally {
        unmount()
      }
    }
  })

  it('opens exact https://www.zhipin.com/web/geek/chat on BoardJobCard and OverviewView', () => {
    const openMock = vi.fn()
    vi.stubGlobal('window', { open: openMock })

    expect(BOSS_CHAT_URL).toBe('https://www.zhipin.com/web/geek/chat')
    openBossChat()
    expect(openMock).toHaveBeenCalledWith('https://www.zhipin.com/web/geek/chat', '_blank', 'noopener,noreferrer')
    openMock.mockReset()

    const comp = clientComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')
    const { root, unmount } = mount(
      h(comp, {
        item: makeBoardItem({
          followup: {
            status: 'communicating',
            version_seq: 2,
            status_updated_at: '2026-12-07T10:15:00+08:00',
          },
        }),
        status: 'communicating',
        threshold: 75,
        focused: false,
        selected: false,
        approved: false,
        sendDisabled: false,
        changingFollowup: false,
        blacklisting: false,
        hrReplies: [
          {
            job_id: 11,
            company: '星辰智算',
            title: 'AI 后端工程师',
            hr_name: '陈经理',
            latest_message: '方便聊聊吗',
            time_text: '10:20',
            unread_count: 2,
            chat_url: 'https://www.zhipin.com/web/geek/chat?id=legacy-404',
            detected_at: '2026-12-07T10:20:00+08:00',
            transitioned_to_communicating: false,
          },
        ],
      }),
    )
    try {
      const btn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('打开 BOSS 聊天'))[0]
      expect(btn).toBeDefined()
      btn.props.onClick()
      expect(openMock).toHaveBeenCalledWith('https://www.zhipin.com/web/geek/chat', '_blank', 'noopener,noreferrer')
      // Non-pending_contact card hides greeting preview & selection checkboxes
      expect(findNodes(root, n => n.props.class === 'greeting-preview')).toHaveLength(0)
      expect(findNodes(root, n => n.props.class === 'card-select-row')).toHaveLength(0)
    } finally {
      unmount()
    }

    expect(overviewSource).toContain("import { openBossChat } from '../components/board/boardHelpers'")
    expect(overviewSource).toContain('@click="openBossChat()"')
    expect(boardJobCardSource).toContain('@click="openBossChat()"')
  })

  it('renames ApprovalPanel batch checkbox to 加入批量招呼发送名单 and enforces send_images=false on batch selection', async () => {
    expect(approvalPanelSource).not.toContain('加入批量审核名单')
    expect(approvalPanelSource).toContain('加入批量招呼发送名单')
    expect(approvalPanelSource).toContain('批量发送仅发文字招呼语')

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/api/sending/config')) {
          return new Response(JSON.stringify({ mode: 'fixture', message: '夹具模式' }), { status: 200 })
        }
        if (url.includes('/api/materials/jobs/11/history')) {
          return new Response(
            JSON.stringify([
              {
                id: 'mat_1',
                job_id: 11,
                job_ref: 'job-11',
                title: 'AI 后端工程师',
                company: '星辰智算',
                mode: 'fake',
                request_kind: 'both',
                status: 'completed',
                resume_status: 'success',
                greeting_status: 'success',
                error_code: '',
                correction_count: 0,
                resume_versions: [
                  {
                    id: 'res_1',
                    artifact: { pages: [{ page: 1, sha256: 'abc', bytes: 100 }] },
                  },
                ],
                greeting_versions: [
                  {
                    id: 'gr_ready_1',
                    text: '您好，期待沟通。',
                    review_status: 'ready',
                  },
                ],
                artifact_cleanup: [],
                version_changes: [],
                material_update_available: false,
                created_at: '2026-12-07T10:00:00+08:00',
                finished_at: '2026-12-07T10:01:00+08:00',
              },
            ]),
            { status: 200 },
          )
        }
        return new Response('{}', { status: 200 })
      }),
    )

    const selections: Array<ApprovalItem | null> = []
    const comp = clientComponent(ApprovalPanel, approvalPanelSource, 'ApprovalPanel.vue')
    const { root, unmount } = mount(
      h(comp, {
        embedded: true,
        jobId: 11,
        company: '星辰智算',
        title: 'AI 后端工程师',
        initialSelected: false,
        onSelection: (item: ApprovalItem | null) => selections.push(item),
      }),
    )

    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('加入批量招呼发送名单')
      })

      const checkboxes = findNodes(root, n => n.props['data-checkbox'] === 'true')
      const sendImgBox = checkboxes.find(n => collectText(n).includes('确认附带全部页图'))!
      const batchBox = checkboxes.find(n => collectText(n).includes('加入批量招呼发送名单'))!

      // Even if user enables sendImages for single-job send, batch selection MUST remain send_images: false!
      sendImgBox.props.onClick()
      batchBox.props.onClick()

      const last = selections.at(-1)
      expect(last).toEqual({
        job_id: 11,
        resume_version_id: 'res_1',
        greeting_version_id: 'gr_ready_1',
        send_images: false,
      })
    } finally {
      unmount()
    }
  })

  it('enforces send_images=false in JobBoardView selectApproval, toggleApproval, confirmBatch, and refreshes board on drawer update', () => {
    expect(jobBoardSource).toContain('if (item) values[jobId] = { ...item, send_images: false }')
    expect(jobBoardSource).toContain('const items = Object.values(approved.value).map(item => ({ ...item, send_images: false }))')
    expect(jobBoardSource).toContain('@toggle-approval="toggleApproval"')
    expect(jobBoardSource).toContain(':send-disabled="sendMode === \'disabled\'"')
    expect(jobBoardSource).toContain('@updated="handleDrawerUpdated"')
    expect(jobBoardSource).toContain('syncApprovedWithBoard')
  })
})
