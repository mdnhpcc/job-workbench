import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, h, nextTick, reactive, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import BossActivityBar from './BossActivityBar.vue'
import barSource from './BossActivityBar.vue?raw'
import {
  ACTIVITY_PLATFORM_CHANGE_EVENT,
  BOSS_ACTIVITY_EVENT,
  notifyActivityPlatformChanged,
  notifyBossActivityChanged,
} from '../api/settings'

const routeState = reactive({ fullPath: '/settings' })

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
}))

vi.mock('element-plus', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    ElMessage: {
      error: vi.fn(),
      success: vi.fn(),
      info: vi.fn(),
      warning: vi.fn(),
    },
    ElSelect: defineComponent({
      props: {
        modelValue: [String, Number],
        disabled: Boolean,
        placeholder: String,
        size: String,
        popperClass: String,
      },
      emits: ['update:modelValue', 'change'],
      setup(props, { slots, emit, attrs }) {
        return () =>
          h(
            'select',
            {
              ...attrs,
              value: props.modelValue ?? '',
              disabled: props.disabled,
              onChange: (val: unknown) => {
                const next =
                  typeof val === 'string' || typeof val === 'number'
                    ? val
                    : ((val as { target?: { value?: string } })?.target?.value ?? '')
                emit('update:modelValue', next)
                emit('change', next)
              },
            },
            slots.default?.(),
          )
      },
    }),
    ElOption: defineComponent({
      props: { label: String, value: [String, Number] },
      setup(props) {
        return () => h('option', { value: props.value }, props.label)
      },
    }),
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
  const self = root.text ?? ''
  return self + root.children.map(collectText).join('')
}

function createWindowMock() {
  const target = new EventTarget()
  return {
    addEventListener: vi.fn((type: string, listener: EventListenerOrEventListenerObject) => {
      target.addEventListener(type, listener)
    }),
    removeEventListener: vi.fn((type: string, listener: EventListenerOrEventListenerObject) => {
      target.removeEventListener(type, listener)
    }),
    dispatchEvent: vi.fn((event: Event) => target.dispatchEvent(event)),
  }
}

afterEach(() => {
  routeState.fullPath = '/settings'
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('BossActivityBar', () => {
  it('renders counts and threshold classes, refreshes on event/route/click, and cleans up listener', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)

    let callCount = 0
    const fetchMock = vi.fn(async () => {
      callCount++
      if (callCount === 1) {
        return new Response(JSON.stringify({
          date: '2026-12-04',
          list_used: 48,
          list_limit: 60,
          list_level: 'warning',
          detail_used: 150,
          detail_limit: 150,
          detail_level: 'danger',
          jobs_added_today: 12,
          sent_today: 5,
          sent_limit: 50,
          sent_level: 'normal',
        }))
      }
      return new Response(JSON.stringify({
        date: '2026-12-04',
        list_used: 49,
        list_limit: 60,
        list_level: 'warning',
        detail_used: 150,
        detail_limit: 150,
        detail_level: 'danger',
        jobs_added_today: 13,
        sent_today: 6,
        sent_limit: 50,
        sent_level: 'normal',
      }))
    })
    vi.stubGlobal('fetch', fetchMock)

    const comp = clientComponent(BossActivityBar, barSource, 'BossActivityBar.vue')
    const { root, unmount } = mount(h(comp))

    await vi.waitFor(() => {
      expect(collectText(root)).toContain('列表 48/60')
    })
    const spans = findByTag(root, 'span')
    const listChip = spans.find(s => collectText(s).includes('列表 48/60'))
    const detailChip = spans.find(s => collectText(s).includes('详情 150/150'))
    const sentChip = spans.find(s => collectText(s).includes('已发送 5/50'))
    expect(listChip?.props.class).toContain('level-warning')
    expect(detailChip?.props.class).toContain('level-danger')
    expect(sentChip?.props.class).toContain('level-normal')
    expect(collectText(root)).toContain('入库 12 岗')
    expect(winMock.addEventListener).toHaveBeenCalledWith(BOSS_ACTIVITY_EVENT, expect.any(Function))

    notifyBossActivityChanged()
    await vi.waitFor(() => {
      expect(collectText(root)).toContain('列表 49/60')
    })
    expect(collectText(root)).toContain('入库 13 岗')
    expect(collectText(root)).toContain('已发送 6/50')

    const beforeRouteCount = fetchMock.mock.calls.length
    routeState.fullPath = '/jobs'
    await nextTick()
    await vi.waitFor(() => {
      expect(fetchMock.mock.calls.length).toBeGreaterThan(beforeRouteCount)
    })

    const refreshBtn = findByTag(root, 'button')[0]
    const beforeClickCount = fetchMock.mock.calls.length
    refreshBtn.props.onClick()
    await vi.waitFor(() => {
      expect(fetchMock.mock.calls.length).toBeGreaterThan(beforeClickCount)
    })

    unmount()
    expect(winMock.removeEventListener).toHaveBeenCalledWith(BOSS_ACTIVITY_EVENT, expect.any(Function))
  })

  it('shows non-blocking fallback note when activity fetch fails', async () => {
    vi.stubGlobal('window', createWindowMock())
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 500 })))

    const comp = clientComponent(BossActivityBar, barSource, 'BossActivityBar.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('统计暂不可用')
      })
    } finally {
      unmount()
    }
  })

  it('resets loading button cleanly when a silent event refresh overlaps a manual refresh', async () => {
    vi.stubGlobal('window', createWindowMock())
    const pendingResolvers: Array<(resp: Response) => void> = []
    const makeOk = (sent: number) =>
      new Response(JSON.stringify({
        date: '2026-12-14',
        list_used: 1,
        list_limit: 60,
        list_level: 'normal',
        detail_used: 2,
        detail_limit: 150,
        detail_level: 'normal',
        jobs_added_today: 2,
        sent_today: sent,
        sent_limit: 150,
        sent_level: 'normal',
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })

    let call = 0
    vi.stubGlobal('fetch', vi.fn(() => {
      call++
      if (call === 1) return Promise.resolve(makeOk(1))
      return new Promise<Response>(resolve => {
        pendingResolvers.push(resolve)
      })
    }))

    const comp = clientComponent(BossActivityBar, barSource, 'BossActivityBar.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('已发送 1/150')
      })

      const refreshBtn = findByTag(root, 'button')[0]
      refreshBtn.props.onClick()
      await nextTick()
      expect(refreshBtn.props.disabled).toBe(true)

      // Trigger an overlapping silent refresh via BOSS_ACTIVITY_EVENT before manual request finishes
      notifyBossActivityChanged()
      await vi.waitFor(() => {
        expect(pendingResolvers.length).toBe(2)
      })

      // Resolve manual request first, then silent request second
      pendingResolvers[0](makeOk(2))
      await nextTick()
      pendingResolvers[1](makeOk(3))

      await vi.waitFor(() => {
        expect(collectText(root)).toContain('已发送 3/150')
        expect(refreshBtn.props.disabled).toBe(false)
      })
    } finally {
      unmount()
    }
  })

  it('displays risk cooldown badge with source/reason/remaining minutes and supports manual clear', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)

    let cleared = false
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/api/session')) {
        return new Response(JSON.stringify({ session_token: 'tok-test' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.endsWith('/api/settings/risk-cooldown/clear') && init?.method === 'POST') {
        cleared = true
        return new Response(JSON.stringify({
          active: false,
          remaining_seconds: 0,
          remaining_minutes: 0,
          module: '',
          reason_code: '',
          triggered_at: '',
          expires_at: '',
          message: '',
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return new Response(JSON.stringify({
        date: '2026-12-20',
        list_used: 3,
        list_limit: 60,
        list_level: 'normal',
        detail_used: 5,
        detail_limit: 150,
        detail_level: 'normal',
        jobs_added_today: 4,
        sent_today: 1,
        sent_limit: 150,
        sent_level: 'normal',
        risk_cooldown: cleared
          ? {
            active: false,
            remaining_seconds: 0,
            remaining_minutes: 0,
            module: '',
            reason_code: '',
            triggered_at: '',
            expires_at: '',
            message: '',
          }
          : {
            active: true,
            remaining_seconds: 780,
            remaining_minutes: 13,
            module: 'collection',
            reason_code: 'safety_captcha',
            triggered_at: '2026-12-20T10:00:00+08:00',
            expires_at: '2026-12-20T10:15:00+08:00',
            message: '账号风控冷却中',
          },
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)

    const comp = clientComponent(BossActivityBar, barSource, 'BossActivityBar.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('风控冷却中')
      })
      const text = collectText(root)
      expect(text).toContain('岗位采集')
      expect(text).toContain('验证码/安全验证')
      expect(text).toContain('剩 13 分钟')

      const clearBtn = findByTag(root, 'button').find(b => collectText(b).includes('解除冷却'))
      expect(clearBtn).toBeDefined()
      clearBtn!.props.onClick()

      await vi.waitFor(() => {
        expect(cleared).toBe(true)
        expect(collectText(root)).not.toContain('风控冷却中')
      })
    } finally {
      unmount()
    }
  })

  it('switches to liepin via native select, hides sent chip, shows liepin cooldown and clears liepin cooldown', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)

    let liepinCleared = false
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/api/session')) {
        return new Response(JSON.stringify({ session_token: 'tok-lp' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.includes('/api/settings/risk-cooldown/clear?platform=liepin') && init?.method === 'POST') {
        liepinCleared = true
        return new Response(JSON.stringify({
          platform: 'liepin',
          active: false,
          remaining_seconds: 0,
          remaining_minutes: 0,
          module: '',
          reason_code: '',
          triggered_at: '',
          expires_at: '',
          message: '',
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.includes('/api/settings/boss-activity/today?platform=liepin')) {
        return new Response(JSON.stringify({
          platform: 'liepin',
          display_name: '猎聘',
          supports_sending: false,
          platforms: [
            { platform: 'boss', display_name: 'BOSS直聘', supports_sending: true, cooldown_active: false },
            { platform: 'liepin', display_name: '猎聘', supports_sending: false, cooldown_active: !liepinCleared },
          ],
          date: '2026-12-26',
          list_used: 3,
          list_limit: 15,
          list_level: 'normal',
          detail_used: 8,
          detail_limit: 40,
          detail_level: 'normal',
          jobs_added_today: 2,
          sent_today: 0,
          sent_limit: 0,
          sent_level: 'normal',
          risk_cooldown: liepinCleared
            ? { active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' }
            : { active: true, remaining_seconds: 600, remaining_minutes: 10, module: 'collection', reason_code: 'liepin_login_wall_consecutive', triggered_at: '', expires_at: '', message: '猎聘冷却中' },
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return new Response(JSON.stringify({
        platform: 'boss',
        display_name: 'BOSS直聘',
        supports_sending: true,
        platforms: [
          { platform: 'boss', display_name: 'BOSS直聘', supports_sending: true, cooldown_active: false },
          { platform: 'liepin', display_name: '猎聘', supports_sending: false, cooldown_active: !liepinCleared },
        ],
        date: '2026-12-26',
        list_used: 1,
        list_limit: 60,
        list_level: 'normal',
        detail_used: 2,
        detail_limit: 150,
        detail_level: 'normal',
        jobs_added_today: 1,
        sent_today: 4,
        sent_limit: 150,
        sent_level: 'normal',
        risk_cooldown: { active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' },
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)

    const comp = clientComponent(BossActivityBar, barSource, 'BossActivityBar.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('已发送 4/150')
      })

      // Cross-platform alert dot appears while viewing BOSS because Liepin is in cooldown
      const dot = findByTag(root, 'span').find(s => String(s.props.class ?? '').includes('cross-platform-cooldown-dot'))
      expect(dot).toBeDefined()
      expect(dot?.props.title).toContain('猎聘正处于风控冷却中')

      // Switch to Liepin via native select
      const select = findByTag(root, 'select')[0]
      expect(select).toBeDefined()
      expect(select.props['aria-label']).toBe('切换今日交互平台')
      select.props.onChange({ target: { value: 'liepin' } })

      await vi.waitFor(() => {
        expect(collectText(root)).toContain('列表 3/15')
        expect(collectText(root)).toContain('详情 8/40')
        expect(collectText(root)).toContain('连续触发登录墙')
      })
      expect(collectText(root)).not.toContain('已发送')
      // Alert dot disappears while viewing the cooled platform itself
      expect(findByTag(root, 'span').find(s => String(s.props.class ?? '').includes('cross-platform-cooldown-dot'))).toBeUndefined()

      // Clear Liepin cooldown
      const clearBtn = findByTag(root, 'button').find(b => collectText(b).includes('解除冷却'))
      expect(clearBtn).toBeDefined()
      clearBtn!.props.onClick()

      await vi.waitFor(() => {
        expect(liepinCleared).toBe(true)
        expect(collectText(root)).not.toContain('风控冷却中')
      })
    } finally {
      unmount()
    }
  })

  it('syncs platform on ACTIVITY_PLATFORM_CHANGE_EVENT, ignores stale responses, and cleans up listener', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)

    const resolvers: Array<{ url: string; resolve: (resp: Response) => void }> = []
    const fetchMock = vi.fn((url: string) => {
      return new Promise<Response>(resolve => {
        resolvers.push({ url, resolve })
      })
    })
    vi.stubGlobal('fetch', fetchMock)

    const comp = clientComponent(BossActivityBar, barSource, 'BossActivityBar.vue')
    const { root, unmount } = mount(h(comp))
    try {
      expect(winMock.addEventListener).toHaveBeenCalledWith(ACTIVITY_PLATFORM_CHANGE_EVENT, expect.any(Function))
      await vi.waitFor(() => {
        expect(resolvers.length).toBe(1)
      })

      // Dispatch platform switch to liepin BEFORE the slow initial BOSS request finishes
      notifyActivityPlatformChanged('liepin')
      await vi.waitFor(() => {
        expect(resolvers.length).toBe(2)
      })
      expect(resolvers[1].url).toContain('/api/settings/boss-activity/today?platform=liepin')

      // Resolve Liepin first
      resolvers[1].resolve(new Response(JSON.stringify({
        platform: 'liepin',
        display_name: '猎聘',
        supports_sending: false,
        date: '2026-12-26',
        list_used: 2,
        list_limit: 15,
        list_level: 'normal',
        detail_used: 4,
        detail_limit: 40,
        detail_level: 'normal',
        jobs_added_today: 1,
        sent_today: 0,
        sent_limit: 0,
        sent_level: 'normal',
      }), { status: 200 }))
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('列表 2/15')
      })

      // Resolve slow stale BOSS request second -> must NOT overwrite Liepin display
      resolvers[0].resolve(new Response(JSON.stringify({
        platform: 'boss',
        display_name: 'BOSS直聘',
        supports_sending: true,
        date: '2026-12-26',
        list_used: 55,
        list_limit: 60,
        list_level: 'warning',
        detail_used: 120,
        detail_limit: 150,
        detail_level: 'warning',
        jobs_added_today: 10,
        sent_today: 9,
        sent_limit: 150,
        sent_level: 'normal',
      }), { status: 200 }))
      await nextTick()
      await nextTick()
      expect(collectText(root)).toContain('列表 2/15')
      expect(collectText(root)).not.toContain('列表 55/60')
    } finally {
      unmount()
      expect(winMock.removeEventListener).toHaveBeenCalledWith(ACTIVITY_PLATFORM_CHANGE_EVENT, expect.any(Function))
    }
  })

  it('includes 4 platforms in fallback options and supports zhilian/51job cooldown dot and clear', async () => {
    const winMock = createWindowMock()
    vi.stubGlobal('window', winMock)

    let zhilianCleared = false
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/api/session')) {
        return new Response(JSON.stringify({ session_token: 'tok-zl' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.includes('/api/settings/risk-cooldown/clear?platform=zhilian') && init?.method === 'POST') {
        zhilianCleared = true
        return new Response(JSON.stringify({
          platform: 'zhilian',
          active: false,
          remaining_seconds: 0,
          remaining_minutes: 0,
          module: '',
          reason_code: '',
          triggered_at: '',
          expires_at: '',
          message: '',
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.includes('platform=zhilian')) {
        return new Response(JSON.stringify({
          platform: 'zhilian',
          display_name: '智联招聘',
          supports_sending: false,
          date: '2026-12-27',
          list_used: 1,
          list_limit: 20,
          list_level: 'normal',
          detail_used: 2,
          detail_limit: 100,
          detail_level: 'normal',
          jobs_added_today: 2,
          sent_today: 0,
          sent_limit: 0,
          sent_level: 'normal',
          risk_cooldown: zhilianCleared
            ? { active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' }
            : { active: true, remaining_seconds: 600, remaining_minutes: 10, module: 'collection', reason_code: 'safety_login_required', triggered_at: '', expires_at: '', message: '智联冷却中' },
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.includes('platform=51job')) {
        return new Response(JSON.stringify({
          platform: '51job',
          supports_sending: false,
          date: '2026-12-27',
          list_used: 2,
          list_limit: 20,
          list_level: 'normal',
          detail_used: 2,
          detail_limit: 120,
          detail_level: 'normal',
          jobs_added_today: 2,
          sent_today: 0,
          sent_limit: 0,
          sent_level: 'normal',
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return new Response(JSON.stringify({
        platform: 'boss',
        display_name: 'BOSS直聘',
        supports_sending: true,
        date: '2026-12-27',
        list_used: 0,
        list_limit: 60,
        list_level: 'normal',
        detail_used: 0,
        detail_limit: 150,
        detail_level: 'normal',
        jobs_added_today: 0,
        sent_today: 0,
        sent_limit: 150,
        sent_level: 'normal',
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)

    const comp = clientComponent(BossActivityBar, barSource, 'BossActivityBar.vue')
    const { root, unmount } = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('列表 0/60')
      })
      const options = findByTag(root, 'option').map(o => o.props.value)
      expect(options).toEqual(['boss', 'liepin', '51job', 'zhilian'])

      const select = findByTag(root, 'select')[0]
      select.props.onChange({ target: { value: '51job' } })
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('列表 2/20')
      })
      expect(collectText(root)).not.toContain('已发送')
      expect(findByTag(root, 'div')[0].props['aria-label']).toBe('今日 前程无忧 交互')

      select.props.onChange({ target: { value: 'zhilian' } })
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('智联招聘登录失效')
      })
      expect(collectText(root)).not.toContain('已发送')
      const clearBtn = findByTag(root, 'button').find(b => collectText(b).includes('解除冷却'))
      expect(clearBtn).toBeDefined()
      clearBtn!.props.onClick()
      await vi.waitFor(() => {
        expect(zhilianCleared).toBe(true)
        expect(collectText(root)).not.toContain('风控冷却中')
      })
    } finally {
      unmount()
    }
  })
})
