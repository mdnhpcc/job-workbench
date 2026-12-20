import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, h, nextTick, reactive, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import BossActivityBar from './BossActivityBar.vue'
import barSource from './BossActivityBar.vue?raw'
import { BOSS_ACTIVITY_EVENT, notifyBossActivityChanged } from '../api/settings'

const routeState = reactive({ fullPath: '/settings' })

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
}))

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
})
