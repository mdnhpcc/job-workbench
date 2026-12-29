import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import OverviewView from './OverviewView.vue'
import overviewSource from './OverviewView.vue?raw'
import type { OverviewSummary } from '../api/overview'

const routerPushMock = vi.fn()

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPushMock }),
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('element-plus', () => {
  const passthrough = (tag = 'div') =>
    defineComponent({
      props: { title: String, description: String, type: String, percentage: Number, status: String },
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, attrs, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            slots.title?.(),
            slots.header?.(),
            slots.default?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, disabled: Boolean },
    emits: ['click'],
    setup(_props, { slots, emit, attrs }) {
      return () => h('button', { ...attrs, type: 'button', onClick: () => emit('click') }, slots.default?.())
    },
  })
  return {
    ElAlert: passthrough('div'),
    ElButton,
    ElCard: passthrough('div'),
    ElEmpty: passthrough('div'),
    ElProgress: passthrough('div'),
    ElSkeleton: passthrough('div'),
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

function findByTag(root: TestNode, tag: string): TestNode[] {
  return [...(root.tag === tag ? [root] : []), ...root.children.flatMap(child => findByTag(child, tag))]
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

function makeSummary(overrides: Partial<OverviewSummary> = {}): OverviewSummary {
  return {
    readiness: {
      facts_saved: true,
      preferences_saved: true,
      profile_ready: true,
      api_key_configured: true,
      chrome_cdp_url: 'http://127.0.0.1:9223',
      adapter_mode: 'fixture',
    },
    funnel: {
      active_jobs: 12,
      screened_jobs: 10,
      passed_jobs: 6,
      early_exit_jobs: 2,
      contacted_jobs: 4,
      replied_jobs: 2,
      pass_rate: 0.6,
      reply_rate: 0.5,
      threshold: 75,
      status_counts: {
        pending_contact: 3,
        awaiting_reply: 1,
        communicating: 1,
        interviewable: 1,
        offer: 0,
        rejected: 1,
        hidden: 0,
        early_exit: 2,
      },
    },
    boss_activity: {
      date: '2026-12-04',
      list_used: 3,
      list_limit: 60,
      list_level: 'normal',
      detail_used: 8,
      detail_limit: 150,
      detail_level: 'normal',
      jobs_added_today: 5,
      sent_today: 2,
      sent_limit: 100,
      sent_level: 'normal',
    },
    sending_window: {
      window_enabled: true,
      allowed: true,
      message: '当前位于允许发送时段（09:00–12:00）内。',
      next_window_text: '',
      send_windows: [{ start: '09:00', end: '12:00' }],
    },
    recent_hr_replies: [
      {
        job_id: 42,
        company: '虚构云智科技',
        title: 'Python 后端工程师',
        hr_name: '陈经理',
        latest_message: '方便约一下周三下午沟通吗？',
        unread_count: 2,
        time_text: '10:15',
        detected_at: '2026-12-04T10:15:00+08:00',
        chat_url: 'https://www.zhipin.com/web/geek/chat?id=42',
        board_status: 'communicating',
      },
    ],
    monitor_summary: {
      auto_enabled: false,
      interval_minutes: 15,
      scans_today: 2,
      daily_scan_limit: 40,
      last_scan_at: '2026-12-04T10:16:00+08:00',
      safety_alert: '',
    },
    ...overrides,
  }
}

afterEach(() => {
  routerPushMock.mockReset()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('OverviewView', () => {
  it('renders 4 clickable KPI cards, navigates on click, hides readiness alert when complete, and opens BOSS chat without 已阅', async () => {
    const openMock = vi.fn()
    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      open: openMock,
    })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(makeSummary()), { status: 200 })))

    const comp = clientComponent(OverviewView, overviewSource, 'OverviewView.vue')
    const { root, unmount } = mount(h(comp))

    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('在招岗位')
      })
      const text = collectText(root)
      expect(text).toContain('已精筛 / 通过')
      expect(text).toContain('待沟通 / 等回复')
      expect(text).toContain('沟通中 / 可面试')
      expect(text).toContain('已拿 Offer')
      expect(text).toContain('通过率 60%')
      expect(text).toContain('回复率 50%')
      expect(text).not.toContain('开始前建议先补齐')
      expect(text).toContain('最新 HR 回复动态')
      expect(text).toContain('虚构云智科技 · Python 后端工程师')
      expect(text).toContain('未读 2')
      expect(text).toContain('打开 BOSS 聊天')
      expect(text).toContain('去看板处理')
      expect(text).not.toContain('已阅')
      expect(overviewSource).not.toContain('已阅')

      const buttons = findByTag(root, 'button')
      const kpiJobs = buttons.find(b => collectText(b).includes('在招岗位'))
      const kpiScreen = buttons.find(b => collectText(b).includes('已精筛 / 通过'))
      const kpiPending = buttons.find(b => collectText(b).includes('待沟通 / 等回复'))
      const kpiComm = buttons.find(b => collectText(b).includes('沟通中 / 可面试'))
      const openChatBtn = buttons.find(b => collectText(b).includes('打开 BOSS 聊天'))
      const goBoardBtn = buttons.find(b => collectText(b).includes('去看板处理'))

      kpiJobs!.props.onClick()
      kpiScreen!.props.onClick()
      kpiPending!.props.onClick()
      kpiComm!.props.onClick()
      goBoardBtn!.props.onClick()
      openChatBtn!.props.onClick()

      expect(routerPushMock.mock.calls.map(c => c[0])).toEqual([
        '/jobs',
        '/screening',
        '/board?status=pending_contact',
        '/board?status=communicating',
        '/board?status=communicating&focus=42',
      ])
      expect(openMock).toHaveBeenCalledWith(
        'https://www.zhipin.com/web/geek/chat',
        '_blank',
        'noopener,noreferrer',
      )
    } finally {
      unmount()
    }
  })

  it('shows readiness alert only when profile or api key is incomplete', async () => {
    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      open: vi.fn(),
    })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(makeSummary({
      readiness: {
        facts_saved: false,
        preferences_saved: true,
        profile_ready: false,
        api_key_configured: false,
        chrome_cdp_url: 'http://127.0.0.1:9223',
        adapter_mode: 'disabled',
      },
    })), { status: 200 })))

    const comp = clientComponent(OverviewView, overviewSource, 'OverviewView.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('开始前建议先补齐')
      })
      const text = collectText(root)
      expect(text).toContain('候选人事实资料')
      expect(text).toContain('模型 API Key')
      expect(text).toContain('完善候选人资料')
      expect(text).toContain('配置 API Key')
      expect(overviewSource).toContain('to="/settings?tab=connect"')
      expect(overviewSource).toContain('to="/settings?tab=safety"')
      expect(overviewSource).toContain('to="/diagnostics"')
      expect(overviewSource).toContain('未计入空闲时段折扣及不同模型/服务商差价')
      const diagLinks = findByTag(root, 'a').filter(a => a.props.href === '/diagnostics')
      expect(diagLinks.length).toBeGreaterThanOrEqual(2)
    } finally {
      unmount()
    }
  })
})
