import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import labelsSource from '../utils/labels.ts?raw'
import boardHelpersSource from '../components/board/boardHelpers.ts?raw'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import workspaceDrawerSource from '../components/board/JobWorkspaceDrawer.vue?raw'
import reviewDetailSource from '../components/reviews/ReviewDetailDrawer.vue?raw'
import reviewProgressSource from '../components/reviews/ReviewProgress.vue?raw'
import reviewResultSource from '../components/reviews/ReviewResult.vue?raw'
import overviewSource from './OverviewView.vue?raw'
import selectionEditorSource from '../components/candidate/SelectionEditor.vue?raw'
import BoardJobCard from '../components/board/BoardJobCard.vue'
import OverviewView from './OverviewView.vue'
import type { OverviewSummary } from '../api/overview'
import type { BoardItem } from '../types/reviews'
import type { Followup } from '../types/sending'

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
  const passthrough = (tag = 'div', className?: string) =>
    defineComponent({
      props: { title: String, description: String, type: String, percentage: Number, status: String },
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: className, ...attrs }, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            slots.title?.(),
            slots.header?.(),
            slots.default?.(),
            slots.reference?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, disabled: Boolean, loading: Boolean },
    emits: ['click'],
    setup(_props, { slots, emit, attrs }) {
      return () => h('button', { ...attrs, type: 'button', onClick: () => emit('click') }, slots.default?.())
    },
  })
  return {
    ElAlert: passthrough('div', 'el-alert-stub'),
    ElButton,
    ElCard: passthrough('div', 'el-card-stub'),
    ElCheckbox: passthrough('label', 'el-checkbox-stub'),
    ElEmpty: passthrough('div', 'el-empty-stub'),
    ElPopconfirm: passthrough('div', 'el-popconfirm-stub'),
    ElProgress: passthrough('div', 'el-progress-stub'),
    ElSkeleton: passthrough('div', 'el-skeleton-stub'),
    ElTag: passthrough('span', 'el-tag-stub'),
  }
})

interface TestNode {
  kind: 'element' | 'text' | 'comment'
  tag?: string
  props: Record<string, unknown>
  children: TestNode[]
  parent: TestNode | null
  text: string
}

function mount(vnode: VNode) {
  const root: TestNode = { kind: 'element', tag: 'root', props: {}, children: [], parent: null, text: '' }
  const { createApp } = createRenderer<TestNode, TestNode>({
    createElement: tag => ({ kind: 'element', tag, props: {}, children: [], parent: null, text: '' }),
    createText: text => ({ kind: 'text', props: {}, children: [], parent: null, text }),
    createComment: text => ({ kind: 'comment', props: {}, children: [], parent: null, text }),
    setText: (node, text) => { node.text = text },
    setElementText: (node, text) => { node.children = []; node.text = text },
    patchProp: (node, key, _prev, next) => { node.props[key] = next },
    insert: (child, parent, anchor) => {
      if (child.parent) {
        const idx = child.parent.children.indexOf(child)
        if (idx >= 0) child.parent.children.splice(idx, 1)
      }
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove: node => {
      if (!node.parent) return
      const idx = node.parent.children.indexOf(node)
      if (idx >= 0) node.parent.children.splice(idx, 1)
      node.parent = null
    },
    parentNode: node => node.parent,
    nextSibling: node => {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? node.parent.children[idx + 1] ?? null : null
    },
  })
  const app = createApp(defineComponent({ render: () => vnode }))
  app.provide(ssrContextKey, { modules: new Set() })
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function collectText(node: TestNode): string {
  if (node.kind === 'text') return node.text
  if (node.kind === 'comment') return ''
  return `${node.text}${node.children.map(collectText).join('')}`
}

function findNodes(node: TestNode, predicate: (n: TestNode) => boolean, out: TestNode[] = []): TestNode[] {
  if (predicate(node)) out.push(node)
  for (const child of node.children) findNodes(child, predicate, out)
  return out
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
  if (errors.length) throw new Error(`template compile error: ${String(errors[0])}`)
  return { ...(component as Record<string, unknown>), render: new Function('Vue', code)(Vue) } as Component
}

function makeSummary(overrides: Partial<OverviewSummary> = {}): OverviewSummary {
  return {
    readiness: {
      facts_saved: true,
      preferences_saved: true,
      profile_ready: true,
      api_key_configured: true,
      chrome_cdp_url: 'http://127.0.0.1:9223',
      adapter_mode: 'disabled',
    },
    funnel: {
      active_jobs: 0,
      screened_jobs: 0,
      passed_jobs: 0,
      early_exit_jobs: 1,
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
        early_exit: 1,
      },
    },
    boss_activity: {
      date: '2026-12-24',
      list_used: 0,
      list_limit: 50,
      list_level: 'normal',
      detail_used: 0,
      detail_limit: 100,
      detail_level: 'normal',
      jobs_added_today: 0,
      sent_today: 0,
      sent_limit: 30,
      sent_level: 'normal',
    },
    sending_window: {
      window_enabled: true,
      allowed: true,
      message: '允许发送',
      next_window_text: '',
      send_windows: [],
    },
    monitor_summary: {
      auto_enabled: false,
      interval_minutes: 30,
      scans_today: 0,
      daily_scan_limit: 40,
      last_scan_at: null,
      safety_alert: '',
    },
    recent_hr_replies: [],
    ...overrides,
  }
}

function makeBoardItem(): BoardItem & { followup: Followup } {
  return {
    job_id: 101,
    review_item_id: 201,
    title: '全栈工程师',
    company: '星云科技',
    city: '杭州',
    salary: '20-35K',
    detail_url: 'https://www.zhipin.com/job_detail/abc123.html',
    has_updates: false,
    latest_failure: '',
    send_type: null,
    latest_greeting: null,
    note: { job_id: 101, content: '内推优先跟进', updated_at: '2026-12-24T09:00:00+08:00' },
    review: {
      decision_type: 'full',
      role_summary: '主导 AI 全栈应用研发',
      primary_reason: '核心技术栈高度匹配',
      early_exit_type: null,
      early_exit_reason: null,
    },
    projection: {
      base_score: 86,
      total_adjustment: 4,
      final_score: 90,
      eligible: true,
      excluded_by_bottom_line: false,
    },
    followup: {
      job_id: 101,
      status: 'pending_contact',
      version_seq: 1,
      status_updated_at: '2026-12-24T08:00:00+08:00',
    },
  } as unknown as BoardItem & { followup: Followup }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('T0-1 UX cleanup', () => {
  it('replaces all user-facing 早退 wording with 预筛淘汰 across target sources', () => {
    const targets = [
      labelsSource,
      boardHelpersSource,
      boardJobCardSource,
      workspaceDrawerSource,
      reviewDetailSource,
      reviewProgressSource,
      reviewResultSource,
      overviewSource,
    ]
    for (const src of targets) {
      expect(src).not.toContain('早退')
    }
    expect(overviewSource).toContain('预筛淘汰 {{ summary.funnel.early_exit_jobs }}')
    expect(reviewDetailSource).toContain('预筛淘汰判定结果')
    expect(reviewDetailSource).toContain('淘汰原因：')
  })

  it('keeps SelectionEditor rule copy concise and preserves core guidance', () => {
    const match = selectionEditorSource.match(/<p class="rule-copy">([\s\S]*?)<\/p>/)
    expect(match).toBeTruthy()
    const plain = match![1].replace(/<[^>]+>/g, '').replace(/\s+/g, '')
    expect(plain.length).toBeLessThan(120)
    expect(plain).toContain('纳入候选')
    expect(plain).toContain('固定')
    expect(plain).toContain('防空窗')
  })

  it('declutters BoardJobCard to 3 primary buttons + 更多 ▾ while preserving notes strip', async () => {
    const comp = clientComponent(BoardJobCard, boardJobCardSource, 'BoardJobCard.vue')
    const { root, unmount } = mount(
      h(comp, {
        item: makeBoardItem(),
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
      const followup = findNodes(root, n => n.props.class === 'followup')[0]
      const initialButtons = findNodes(followup, n => n.tag === 'button').map(b => collectText(b).trim())
      expect(initialButtons).toEqual(['定制简历与招呼语', '审核并确认发送', '模拟面试', '更多 ▾'])
      expect(collectText(root)).toContain('内推优先跟进')

      const moreBtn = findNodes(followup, n => n.tag === 'button' && collectText(n).trim() === '更多 ▾')[0]
      ;(moreBtn.props.onClick as () => void)()
      await Vue.nextTick()

      const expandedButtons = findNodes(followup, n => n.tag === 'button').map(b => collectText(b).trim())
      expect(expandedButtons).toContain('标记已联系')
      expect(expandedButtons).toContain('隐藏')
      expect(expandedButtons).toContain('编辑备注')
      expect(expandedButtons).toContain('拉黑该公司')
    } finally {
      unmount()
    }
  })

  it('shows Overview 3-step onboarding card for empty job list, toggles model guide, and dismisses cleanly', async () => {
    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      open: vi.fn(),
    })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(makeSummary()), { status: 200 })))

    const comp = clientComponent(OverviewView, overviewSource, 'OverviewView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('快速上手 3 步指南')
      })
      const initialText = collectText(root)
      expect(initialText).toContain('预筛淘汰 1')
      expect(initialText).toContain('1. 导入简历并保存候选人资料与偏好（含简历选择确认）')
      expect(initialText).toContain('2. 配置模型 API Key（实测约 ¥0.01/次）')
      expect(initialText).toContain('3. 前往采集首批目标岗位')
      expect(initialText).not.toContain('示例沙盒')
      expect(overviewSource).not.toContain('示例沙盒')

      const guideBtn = findNodes(root, n => n.tag === 'button' && collectText(n).includes('查看国内主流模型 3 步配置指引'))[0]
      expect(guideBtn).toBeDefined()
      ;(guideBtn.props.onClick as () => void)()
      await Vue.nextTick()

      const expandedText = collectText(root)
      expect(expandedText).toContain('DeepSeek')
      expect(expandedText).toContain('通义千问')
      expect(expandedText).toContain('智谱 GLM')
      expect(expandedText).toContain('Kimi')
      expect(expandedText).toContain('自定义 OpenAI 兼容接口')
      expect(expandedText).toContain('如火山方舟、硅基流动等')
      expect(expandedText).not.toContain('在预设中选择硅基流动')

      const dismissBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '暂不提示')[0]
      ;(dismissBtn.props.onClick as () => void)()
      await Vue.nextTick()
      expect(collectText(root)).not.toContain('快速上手 3 步指南')
    } finally {
      unmount()
    }
  })
})
