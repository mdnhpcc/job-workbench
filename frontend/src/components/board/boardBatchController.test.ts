import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'

const materialRequestMock = vi.fn()
const sendingBatchSummaryMock = vi.fn()
const recentSendingMock = vi.fn()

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

import { createBoardBatchController } from './boardBatchController'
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

  it('prevents SendQueue from leaking 1s polling timers on unmount race and skips summary calls for sent/cancelled batches', async () => {
    // Part 1: sent/cancelled-only tasks incur zero sendingBatchSummary calls
    recentSendingMock.mockResolvedValueOnce([
      { id: 't1', batch_id: 'b-done', job_id: 1, status: 'sent', approved_at: '2026-12-14T08:00:00Z', steps: [], snapshot: { send_images: false } },
      { id: 't2', batch_id: 'b-cancel', job_id: 2, status: 'cancelled', approved_at: '2026-12-14T08:01:00Z', steps: [], snapshot: { send_images: false } },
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
