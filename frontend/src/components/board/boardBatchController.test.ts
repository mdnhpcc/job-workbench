import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, h, ssrContextKey } from 'vue'
import type { Component, Slots, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'

const materialRequestMock = vi.fn()
const sendingBatchSummaryMock = vi.fn()
const recentSendingMock = vi.fn()

vi.mock('element-plus', () => {
  const passthrough = (tag: string) => ({
    props: ['title'],
    setup(props: { title?: string }, { slots }: { slots: Slots }) {
      return () => h(tag, {}, [props.title ?? null, slots.header?.(), slots.reference?.(), slots.default?.()])
    },
  })
  return {
    ElAlert: passthrough('div'),
    ElButton: passthrough('button'),
    ElCard: passthrough('section'),
    ElPopconfirm: passthrough('span'),
    ElTag: passthrough('span'),
  }
})

vi.mock('../../api/materials', () => ({
  materialRequest: (...args: unknown[]) => materialRequestMock(...args),
}))

vi.mock('../../api/sending', () => ({
  cancelSending: vi.fn(),
  continueSending: vi.fn(),
  continueSendingBatch: vi.fn(),
  recentSending: (...args: unknown[]) => recentSendingMock(...args),
  resolveSending: vi.fn(),
  runSendingBatch: vi.fn(),
  sendingBatchSummary: (...args: unknown[]) => sendingBatchSummaryMock(...args),
}))

import { BOARD_MATERIAL_BATCH_KEY, createBoardBatchController, findActiveSendingBatchId } from './boardBatchController'
import { summarizeSendingBatchProgress } from './boardHelpers'
import SendQueue from '../sending/SendQueue.vue'
import sendQueueSource from '../sending/SendQueue.vue?raw'
import { useVisibilityPoll } from '../../utils/visibilityPoll'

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
  props: Record<string, unknown>
  parent?: TestNode
  children: TestNode[]
}

function makeNode(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, children: [] }
}

function removeNode(child: TestNode) {
  const parent = child.parent
  if (!parent) return
  parent.children.splice(parent.children.indexOf(child), 1)
  child.parent = undefined
}

function mountComp(vnode: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => makeNode(tag),
    createText: text => makeNode(undefined, text),
    createComment: () => makeNode(),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.text = text },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _, value) => { target.props[key] = value },
    insert(child, parent, anchor) {
      removeNode(child)
      parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
      child.parent = parent
    },
    remove: removeNode,
  })
  const root = makeNode()
  const app = renderer.createApp({ render: () => vnode })
  app.provide(ssrContextKey, {})
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

afterEach(() => {
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('boardBatchController, SendQueue lifecycle, and visibilityPoll regression guards', () => {
  it('keeps material progress running on transient single-item poll failure and completes once all items settle', async () => {
    vi.useFakeTimers()
    const onMaterialComplete = vi.fn()
    const ctrl = createBoardBatchController({
      onMaterialComplete,
      onSendCountIncrease: vi.fn(),
    })

    // First tick: req-1 completed, req-2 transiently fails
    materialRequestMock
      .mockResolvedValueOnce({ id: 'req-1', status: 'completed' })
      .mockRejectedValueOnce(new Error('network blip'))
      // Second tick: both completed
      .mockResolvedValueOnce({ id: 'req-1', status: 'completed' })
      .mockResolvedValueOnce({ id: 'req-2', status: 'completed' })

    ctrl.trackMaterials('生成招呼语', ['req-1', 'req-2'], [101, 102])
    await vi.advanceTimersByTimeAsync(0)

    expect(ctrl.progress.value?.status).toBe('running')
    expect(ctrl.progress.value?.total).toBe(2)
    expect(ctrl.progress.value?.completed).toBe(1)
    expect(onMaterialComplete).not.toHaveBeenCalled()

    // Second tick resolves all requests
    await vi.advanceTimersByTimeAsync(1500)
    expect(ctrl.progress.value?.status).toBe('completed')
    expect(ctrl.progress.value?.completed).toBe(2)
    expect(ctrl.progress.value?.success).toBe(2)
    expect(onMaterialComplete).toHaveBeenCalledWith([101, 102])

    ctrl.dispose()
  })

  it('transitions sending progress to a dismissible terminal state if final sendingBatchSummary fails', async () => {
    vi.useFakeTimers()
    const onSendCountIncrease = vi.fn()
    const ctrl = createBoardBatchController({
      onMaterialComplete: vi.fn(),
      onSendCountIncrease,
    })

    // Poll tick succeeds with 1 sent, then final summary fetch fails
    sendingBatchSummaryMock
      .mockResolvedValueOnce({
        total: 2, pending: 0, running: 1, sent: 1, failed: 0, needs_review: 0, paused: 0, cancelled: 0, interrupted: 0,
      })
      .mockRejectedValueOnce(new Error('summary unavailable'))

    const finish = ctrl.startSending('batch-1', 2)
    await vi.advanceTimersByTimeAsync(1500)
    expect(ctrl.progress.value?.status).toBe('running')
    expect(ctrl.progress.value?.success).toBe(1)
    expect(onSendCountIncrease).toHaveBeenCalledTimes(1)

    await finish()
    expect(ctrl.progress.value?.status).toBe('partial')
    expect(ctrl.progress.value?.detail).toContain('最终进度读取失败')
    ctrl.dismiss()
    expect(ctrl.progress.value).toBeNull()

    ctrl.dispose()
  })

  it('reports non-completion detail when interrupted or pending tasks remain after sending stops', () => {
    const interruptedState = summarizeSendingBatchProgress(
      {
        total: 3, pending: 1, running: 0, sent: 1, failed: 0, needs_review: 0, paused: 0, cancelled: 0, interrupted: 1,
      },
      false,
    )
    expect(interruptedState.status).toBe('partial')
    expect(interruptedState.detail).toContain('待处理发送任务')
  })

  it('separates JOB_CLOSED count from actionable failures and marks sent+closed-only batch as completed', () => {
    const onlyClosedAndSent = summarizeSendingBatchProgress(
      {
        total: 6, pending: 0, running: 0, sent: 5, failed: 1, closed: 1, needs_review: 0, paused: 0, cancelled: 0, interrupted: 0,
      },
      false,
    )
    expect(onlyClosedAndSent.status).toBe('completed')
    expect(onlyClosedAndSent.success).toBe(5)
    expect(onlyClosedAndSent.closed).toBe(1)
    expect(onlyClosedAndSent.failed).toBe(0)
    expect(onlyClosedAndSent.detail).toContain('1 个岗位已关闭/停招')

    const mixedFailureAndClosed = summarizeSendingBatchProgress(
      {
        total: 4, pending: 0, running: 0, sent: 2, failed: 2, closed: 1, needs_review: 0, paused: 0, cancelled: 0, interrupted: 0,
      },
      false,
    )
    expect(mixedFailureAndClosed.status).toBe('partial')
    expect(mixedFailureAndClosed.closed).toBe(1)
    expect(mixedFailureAndClosed.failed).toBe(1)
    expect(mixedFailureAndClosed.detail).toContain('待处理发送任务')
  })

  it('prevents SendQueue from leaking 1s polling timers on unmount race and skips summary calls for sent/cancelled/closed-job batches', async () => {
    // Part 1: sent/cancelled/JOB_CLOSED-only tasks incur zero sendingBatchSummary calls
    recentSendingMock.mockResolvedValueOnce([
      { id: 't1', batch_id: 'b-done', job_id: 1, status: 'sent', approved_at: '2026-12-14T08:00:00Z', steps: [], snapshot: { send_images: false } },
      { id: 't2', batch_id: 'b-cancel', job_id: 2, status: 'cancelled', approved_at: '2026-12-14T08:01:00Z', steps: [], snapshot: { send_images: false } },
      { id: 't-closed', batch_id: 'b-closed', job_id: 9, status: 'failed', error_code: 'JOB_CLOSED', approved_at: '2026-12-14T08:01:30Z', steps: [], snapshot: { send_images: false } },
    ])
    const comp = clientComponent(SendQueue, sendQueueSource, 'SendQueue.vue')
    const first = mountComp(h(comp))
    await vi.waitFor(() => {
      expect(recentSendingMock).toHaveBeenCalledTimes(1)
    })
    expect(sendingBatchSummaryMock).not.toHaveBeenCalled()
    first.unmount()

    // Part 2: unmount while recentSending() is still in flight with a running task must not leak setInterval
    let resolveTasks!: (value: unknown[]) => void
    recentSendingMock.mockImplementationOnce(
      () => new Promise(resolve => { resolveTasks = resolve }),
    )
    const setIntervalSpy = vi.spyOn(globalThis, 'setInterval')
    const second = mountComp(h(comp))
    second.unmount()

    resolveTasks([
      { id: 't3', batch_id: 'b-run', job_id: 3, status: 'running', approved_at: '2026-12-14T08:02:00Z', steps: [], snapshot: { send_images: false } },
    ])
    await Promise.resolve()
    await Promise.resolve()

    expect(sendingBatchSummaryMock).not.toHaveBeenCalled()
    expect(setIntervalSpy).not.toHaveBeenCalled()
    setIntervalSpy.mockRestore()
  })

  it('recovers active sending batch on mount across refresh and handles inter-task sleep recency bounds', async () => {
    vi.useFakeTimers()
    const now = Date.parse('2026-12-15T10:00:00Z')
    vi.setSystemTime(now)

    // Inter-task sleep within 150s is detected; stale pending > 150s is ignored
    const baseSnapshot = { resume_version_id: null, greeting_version_id: 'g-1', greeting_text: 'hi', send_images: false, pages: [] }
    const makeTask = (id: string, batch_id: string, job_id: number, status: 'sent' | 'pending', approved_at: string, updated_at: string) => ({
      id,
      batch_id,
      job_id,
      stable_job_id: `job-${job_id}`,
      title: '后端工程师',
      company: '虚构科技',
      status,
      error_code: '',
      approved_at,
      updated_at,
      finished_at: null,
      steps: [],
      snapshot: baseSnapshot,
    })
    expect(findActiveSendingBatchId([
      makeTask('s1', 'b-sleep', 1, 'sent', '2026-12-15T09:58:00Z', '2026-12-15T09:59:40Z'),
      makeTask('s2', 'b-sleep', 2, 'pending', '2026-12-15T09:58:00Z', '2026-12-15T09:58:00Z'),
    ], now)).toBe('b-sleep')

    expect(findActiveSendingBatchId([
      makeTask('old1', 'b-stale', 1, 'sent', '2026-12-15T09:00:00Z', '2026-12-15T09:50:00Z'),
      makeTask('old2', 'b-stale', 2, 'pending', '2026-12-15T09:00:00Z', '2026-12-15T09:50:00Z'),
    ], now)).toBeNull()

    recentSendingMock.mockResolvedValueOnce([
      { id: 'r1', batch_id: 'b-active', job_id: 1, status: 'running', approved_at: '2026-12-15T09:59:50Z', updated_at: '2026-12-15T09:59:55Z', steps: [], snapshot: { send_images: false } },
      { id: 'r2', batch_id: 'b-active', job_id: 2, status: 'pending', approved_at: '2026-12-15T09:59:50Z', updated_at: '2026-12-15T09:59:50Z', steps: [], snapshot: { send_images: false } },
    ])
    sendingBatchSummaryMock
      .mockResolvedValueOnce({
        total: 2, pending: 1, running: 1, sent: 0, failed: 0, closed: 0, needs_review: 0, paused: 0, cancelled: 0, interrupted: 0,
      })
      .mockResolvedValueOnce({
        total: 2, pending: 0, running: 0, sent: 1, failed: 1, closed: 1, needs_review: 0, paused: 0, cancelled: 0, interrupted: 0,
      })

    const onSendCountIncrease = vi.fn()
    const onSendingComplete = vi.fn()
    const ctrl = createBoardBatchController({
      onMaterialComplete: vi.fn(),
      onSendCountIncrease,
      onSendingComplete,
    })

    await ctrl.restoreActive()
    expect(ctrl.progress.value?.status).toBe('running')
    expect(ctrl.progress.value?.total).toBe(2)

    await vi.advanceTimersByTimeAsync(1500)
    expect(ctrl.progress.value?.status).toBe('completed')
    expect(ctrl.progress.value?.success).toBe(1)
    expect(ctrl.progress.value?.closed).toBe(1)
    expect(onSendCountIncrease).toHaveBeenCalledTimes(1)
    expect(onSendingComplete).toHaveBeenCalledTimes(1)

    ctrl.dispose()
  })

  it('persists active material batch in sessionStorage, restores it across refresh, and clears on completion', async () => {
    vi.useFakeTimers()
    const store = new Map<string, string>()
    vi.stubGlobal('window', {
      sessionStorage: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => { store.set(key, value) },
      },
    })
    try {
      store.set(BOARD_MATERIAL_BATCH_KEY, JSON.stringify({
        title: '生成招呼语',
        requestIds: ['m-1', 'm-2'],
        jobIds: [11, 12],
      }))
      recentSendingMock.mockResolvedValueOnce([])
      materialRequestMock
        .mockResolvedValueOnce({ id: 'm-1', status: 'completed' })
        .mockResolvedValueOnce({ id: 'm-2', status: 'running' })
        .mockResolvedValueOnce({ id: 'm-1', status: 'completed' })
        .mockResolvedValueOnce({ id: 'm-2', status: 'completed' })

      const onMaterialComplete = vi.fn()
      const ctrl = createBoardBatchController({
        onMaterialComplete,
        onSendCountIncrease: vi.fn(),
      })

      await ctrl.restoreActive()
      await vi.advanceTimersByTimeAsync(0)
      expect(ctrl.progress.value?.status).toBe('running')
      expect(ctrl.progress.value?.completed).toBe(1)

      await vi.advanceTimersByTimeAsync(1500)
      expect(ctrl.progress.value?.status).toBe('completed')
      expect(onMaterialComplete).toHaveBeenCalledWith([11, 12])
      expect(JSON.parse(store.get(BOARD_MATERIAL_BATCH_KEY) || 'null')).toBeNull()
      ctrl.dispose()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('prevents an in-flight startSending poll from overwriting final summary after finish()', async () => {
    vi.useFakeTimers()
    let resolveStalePoll!: (value: unknown) => void
    sendingBatchSummaryMock
      .mockImplementationOnce(() => new Promise(resolve => { resolveStalePoll = resolve }))
      .mockResolvedValueOnce({
        total: 2, pending: 0, running: 0, sent: 2, failed: 0, closed: 0, needs_review: 0, paused: 0, cancelled: 0, interrupted: 0,
      })

    const ctrl = createBoardBatchController({
      onMaterialComplete: vi.fn(),
      onSendCountIncrease: vi.fn(),
    })

    const finish = ctrl.startSending('batch-race', 2)
    // Start in-flight poll
    await vi.advanceTimersByTimeAsync(1500)
    // Batch finishes before stale poll resolves
    await finish()
    expect(ctrl.progress.value?.status).toBe('completed')
    expect(ctrl.progress.value?.success).toBe(2)

    // Late stale poll resolves with running state — must NOT clobber completed state
    resolveStalePoll({
      total: 2, pending: 1, running: 1, sent: 0, failed: 0, closed: 0, needs_review: 0, paused: 0, cancelled: 0, interrupted: 0,
    })
    await Promise.resolve()
    await Promise.resolve()
    expect(ctrl.progress.value?.status).toBe('completed')
    expect(ctrl.progress.value?.success).toBe(2)
    ctrl.dispose()
  })

  it('clears stale restored material batch and terminates partially missing material batch after 3 missing ticks', async () => {
    vi.useFakeTimers()
    const store = new Map<string, string>()
    vi.stubGlobal('window', {
      sessionStorage: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => { store.set(key, value) },
      },
    })
    try {
      // Case 1: All persisted request IDs 404 after DB reset -> clears progress & sessionStorage after 3 ticks
      store.set(BOARD_MATERIAL_BATCH_KEY, JSON.stringify({
        title: '生成招呼语',
        requestIds: ['gone-1', 'gone-2'],
        jobIds: [1, 2],
      }))
      recentSendingMock.mockResolvedValueOnce([])
      materialRequestMock.mockRejectedValue(new Error('404 not found'))

      const ctrl1 = createBoardBatchController({
        onMaterialComplete: vi.fn(),
        onSendCountIncrease: vi.fn(),
      })
      await ctrl1.restoreActive()
      await vi.advanceTimersByTimeAsync(0)
      expect(ctrl1.progress.value?.status).toBe('running')
      await vi.advanceTimersByTimeAsync(3000)
      expect(ctrl1.progress.value).toBeNull()
      expect(JSON.parse(store.get(BOARD_MATERIAL_BATCH_KEY) || 'null')).toBeNull()
      ctrl1.dispose()

      // Case 2: 1 completed + 1 persistently missing -> exits running into dismissible partial after 3 ticks
      materialRequestMock.mockReset()
      materialRequestMock.mockImplementation((id: string) => (
        id === 'ok-1' ? Promise.resolve({ id: 'ok-1', status: 'completed' }) : Promise.reject(new Error('404'))
      ))
      const onMaterialComplete = vi.fn()
      const ctrl2 = createBoardBatchController({
        onMaterialComplete,
        onSendCountIncrease: vi.fn(),
      })
      ctrl2.trackMaterials('生成招呼语', ['ok-1', 'gone-2'], [10, 20])
      await vi.advanceTimersByTimeAsync(0)
      expect(ctrl2.progress.value?.status).toBe('running')
      await vi.advanceTimersByTimeAsync(3000)
      expect(ctrl2.progress.value?.status).toBe('partial')
      expect(ctrl2.progress.value?.success).toBe(1)
      expect(ctrl2.progress.value?.failed).toBe(1)
      expect(onMaterialComplete).toHaveBeenCalledWith([10, 20])
      expect(JSON.parse(store.get(BOARD_MATERIAL_BATCH_KEY) || 'null')).toBeNull()
      ctrl2.dispose()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('splits closed jobs out of actionable failures in SendQueue batch summary line', async () => {
    recentSendingMock.mockResolvedValueOnce([
      { id: 't-closed', batch_id: 'b-mixed', job_id: 1, status: 'failed', error_code: 'JOB_CLOSED', approved_at: '2026-12-15T08:00:00Z', steps: [], snapshot: { send_images: false } },
      { id: 't-fail', batch_id: 'b-mixed', job_id: 2, status: 'failed', error_code: 'CHAT_TARGET_MISMATCH', company: '虚构公司', title: '后端工程师', approved_at: '2026-12-15T08:00:00Z', steps: [], snapshot: { send_images: false } },
    ])
    sendingBatchSummaryMock.mockResolvedValueOnce({
      total: 6, pending: 0, running: 0, sent: 4, failed: 2, closed: 1, paused: 0, needs_review: 0, cancelled: 0, interrupted: 0,
    })

    const comp = clientComponent(SendQueue, sendQueueSource, 'SendQueue.vue')
    const mounted = mountComp(h(comp))
    const collectText = (node: TestNode): string => (node.text ?? '') + node.children.map(collectText).join('')
    await vi.waitFor(() => {
      expect(sendingBatchSummaryMock).toHaveBeenCalledWith('b-mixed')
      expect(collectText(mounted.root)).toContain('关闭/停招 1')
    })
    const text = collectText(mounted.root)
    expect(text).toContain('总数 6')
    expect(text).toContain('成功 4')
    expect(text).toContain('关闭/停招 1')
    expect(text).toContain('失败 1')
    expect(text).not.toContain('失败 2')
    mounted.unmount()
  })

  it('terminates resumed sending poll cleanly after idle-tick cutoff when send window closes mid-batch', async () => {
    vi.useFakeTimers()
    sendingBatchSummaryMock.mockResolvedValue({
      total: 3, pending: 2, running: 0, sent: 1, failed: 0, closed: 0, paused: 0, needs_review: 0, cancelled: 0, interrupted: 0,
    })
    const onSendingComplete = vi.fn()
    const ctrl = createBoardBatchController({
      onMaterialComplete: vi.fn(),
      onSendCountIncrease: vi.fn(),
      onSendingComplete,
    })

    ctrl.resumeSending('b-window-closed')
    await vi.advanceTimersByTimeAsync(0)
    expect(ctrl.progress.value?.status).toBe('running')

    // Advance 85 idle ticks (85 * 1500ms = 127.5s) -> terminates to partial
    await vi.advanceTimersByTimeAsync(85 * 1500)
    expect(ctrl.progress.value?.status).toBe('partial')
    expect(onSendingComplete).toHaveBeenCalledTimes(1)
    ctrl.dispose()
  })

  it('recovers running guard cleanly in useVisibilityPoll even if callback throws synchronously', async () => {
    vi.useFakeTimers()
    let calls = 0
    const TestHost = {
      setup() {
        useVisibilityPoll(() => {
          calls++
          if (calls === 1) throw new Error('sync boom')
        }, 1000)
        return () => h('div')
      },
    }
    const mounted = mountComp(h(TestHost))
    try {
      await vi.advanceTimersByTimeAsync(1000)
      expect(calls).toBe(1)
      await vi.advanceTimersByTimeAsync(1000)
      expect(calls).toBe(2)
    } finally {
      mounted.unmount()
    }
  })
})
