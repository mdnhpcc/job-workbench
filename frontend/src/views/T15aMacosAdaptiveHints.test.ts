import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, nextTick, ssrContextKey } from 'vue'
import type { Component } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'

const mocks = vi.hoisted(() => ({
  getChromeCdpConfig: vi.fn(),
  saveChromeCdpConfig: vi.fn(),
  testChromeCdp: vi.fn(),
  getWorkspaceMode: vi.fn(),
  getCollectionConfig: vi.fn(),
  currentCollectionTask: vi.fn(),
  collectionResultSummaries: vi.fn(),
  elSuccess: vi.fn(),
  elError: vi.fn(),
  elInfo: vi.fn(),
}))

vi.mock('vue-router', () => ({
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('../api/settings', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/settings')>()
  return {
    ...actual,
    getChromeCdpConfig: mocks.getChromeCdpConfig,
    saveChromeCdpConfig: mocks.saveChromeCdpConfig,
    testChromeCdp: mocks.testChromeCdp,
    getWorkspaceMode: mocks.getWorkspaceMode,
  }
})

vi.mock('../api/collection', () => ({
  getCollectionConfig: mocks.getCollectionConfig,
  currentCollectionTask: mocks.currentCollectionTask,
  collectionResultSummaries: mocks.collectionResultSummaries,
  collectionJobDetail: vi.fn(),
  collectionTask: vi.fn(),
  continueCollectionTask: vi.fn(),
  createCollectionTask: vi.fn(),
  pauseCollectionTask: vi.fn(),
  runCollectionTask: vi.fn(),
}))

vi.mock('../components/collection/SearchForm.vue', () => ({
  default: defineComponent({ name: 'SearchForm', setup: () => () => h('div', { class: 'search-form-stub' }) }),
}))
vi.mock('../components/collection/AdvancedSettings.vue', () => ({
  default: defineComponent({ name: 'AdvancedSettings', setup: () => () => h('div', { class: 'adv-settings-stub' }) }),
}))
vi.mock('../components/collection/TaskProgress.vue', () => ({
  default: defineComponent({ name: 'TaskProgress', setup: () => () => h('div', { class: 'task-progress-stub' }) }),
}))
vi.mock('../components/collection/CollectionResults.vue', () => ({
  default: defineComponent({ name: 'CollectionResults', setup: () => () => h('div', { class: 'results-stub' }) }),
}))
vi.mock('../components/collection/JobDetailDialog.vue', () => ({
  default: defineComponent({ name: 'JobDetailDialog', setup: () => () => h('div', { class: 'detail-dialog-stub' }) }),
}))

vi.mock('element-plus', () => {
  const ElCard = defineComponent({
    setup(_props, { slots, attrs }) {
      return () => h('div', { ...attrs, class: ['el-card-stub', attrs.class] }, [slots.header?.(), slots.default?.()])
    },
  })
  const ElAlert = defineComponent({
    props: { title: String, type: String, closable: Boolean },
    setup(props, { slots, attrs }) {
      return () =>
        h('div', { ...attrs, class: ['el-alert-stub', attrs.class], 'data-title': props.title ?? '' }, [
          props.title ? h('span', { class: 'alert-title' }, props.title) : null,
          slots.default?.(),
        ])
    },
  })
  const ElButton = defineComponent({
    props: { size: String, type: String, disabled: Boolean, loading: Boolean },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          'button',
          {
            ...attrs,
            disabled: props.disabled || props.loading,
            onClick: () => emit('click'),
          },
          slots.default?.(),
        )
    },
  })
  const ElInput = defineComponent({
    props: { modelValue: String, placeholder: String },
    emits: ['update:modelValue', 'input'],
    setup(props, { emit, attrs }) {
      return () =>
        h('input', {
          ...attrs,
          value: props.modelValue ?? '',
          onInput: (val: string) => {
            emit('update:modelValue', val)
            emit('input', val)
          },
        })
    },
  })
  return {
    ElAlert,
    ElButton,
    ElCard,
    ElInput,
    ElMessage: {
      success: mocks.elSuccess,
      error: mocks.elError,
      info: mocks.elInfo,
    },
  }
})

import ChromeCdpCard from '../components/settings/ChromeCdpCard.vue'
import chromeCdpCardSource from '../components/settings/ChromeCdpCard.vue?raw'
import CollectionView from './CollectionView.vue'
import collectionViewSource from './CollectionView.vue?raw'
import { materialErrorLabel } from '../utils/labels'

interface VNodeStub {
  kind: 'element' | 'text' | 'comment'
  tag?: string
  text?: string
  props: Record<string, unknown>
  children: VNodeStub[]
  parent: VNodeStub | null
}

function createHostRenderer() {
  const { createApp } = createRenderer<VNodeStub, VNodeStub>({
    patchProp(el, key, _prev, next) {
      el.props[key] = next
    },
    insert(child, parent, anchor) {
      if (child.parent) {
        const oldIdx = child.parent.children.indexOf(child)
        if (oldIdx >= 0) child.parent.children.splice(oldIdx, 1)
      }
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove(child) {
      if (!child.parent) return
      const idx = child.parent.children.indexOf(child)
      if (idx >= 0) child.parent.children.splice(idx, 1)
      child.parent = null
    },
    createElement(tag) {
      return { kind: 'element', tag, props: {}, children: [], parent: null }
    },
    createText(text) {
      return { kind: 'text', text, props: {}, children: [], parent: null }
    },
    createComment(text) {
      return { kind: 'comment', text, props: {}, children: [], parent: null }
    },
    setText(node, text) {
      node.text = text
    },
    setElementText(node, text) {
      node.children = [{ kind: 'text', text, props: {}, children: [], parent: node }]
    },
    parentNode(node) {
      return node.parent
    },
    nextSibling(node) {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? (node.parent.children[idx + 1] ?? null) : null
    },
  })
  return createApp
}

async function clientTsComponent(component: Component, source: string, filename: string): Promise<Component> {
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
  return { ...component, render: new Function('Vue', stripped.code)(Vue) }
}

function collectText(node: VNodeStub): string {
  if (node.kind === 'text') return node.text ?? ''
  if (node.kind === 'comment') return ''
  return node.children.map(collectText).join('')
}

function findFirst(node: VNodeStub, predicate: (n: VNodeStub) => boolean): VNodeStub | null {
  if (predicate(node)) return node
  for (const child of node.children) {
    const found = findFirst(child, predicate)
    if (found) return found
  }
  return null
}

async function flush() {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve()
    await nextTick()
  }
}

const activeUnmounts: Array<() => void> = []

function mountStub(component: Component) {
  const createApp = createHostRenderer()
  const root: VNodeStub = { kind: 'element', tag: 'root', props: {}, children: [], parent: null }
  const app = createApp(component)
  app.provide(ssrContextKey, {})
  app.mount(root)
  activeUnmounts.push(() => app.unmount())
  return root
}

afterEach(() => {
  while (activeUnmounts.length) {
    activeUnmounts.pop()?.()
  }
  vi.clearAllMocks()
})

describe('T1-5A platform-adaptive hints for Windows and macOS', () => {
  it('renders Windows PowerShell hints by default in ChromeCdpCard and updates port live', async () => {
    mocks.getChromeCdpConfig.mockResolvedValue({
      cdp_url: 'http://127.0.0.1:9223',
      source: 'default',
      saved_cdp_url: '',
      env_cdp_url: '',
      default_cdp_url: 'http://127.0.0.1:9223',
      port: 9223,
      launch_command:
        "Start-Process 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' -ArgumentList '--remote-debugging-port=9223', '--user-data-dir=\"C:\\proj\\work\\chrome-cdp-profile\"'",
      os_family: 'windows',
      shell_label: 'Windows PowerShell',
    })

    const Card = await clientTsComponent(ChromeCdpCard, chromeCdpCardSource, 'ChromeCdpCard.vue')
    const root = mountStub(Card)
    await flush()

    const text = collectText(root)
    expect(text).toContain('PowerShell 专用 Chrome 启动命令（端口 9223）')
    expect(text).toContain('点击右侧「复制命令」，打开 Windows PowerShell 粘贴并回车，启动专用 Chrome 窗口')
    expect(text).toContain("Start-Process 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'")
    expect(text).toContain('--remote-debugging-port=9223')

    const input = findFirst(root, n => n.kind === 'element' && n.tag === 'input')
    expect(input).not.toBeNull()
    ;(input?.props.onInput as (val: string) => void)('http://127.0.0.1:9228')
    await flush()

    const updated = collectText(root)
    expect(updated).toContain('PowerShell 专用 Chrome 启动命令（端口 9228）')
    expect(updated).toContain('--remote-debugging-port=9228')
  })

  it('adapts ChromeCdpCard hints and live port replacement for macOS Terminal', async () => {
    mocks.getChromeCdpConfig.mockResolvedValue({
      cdp_url: 'http://127.0.0.1:9223',
      source: 'default',
      saved_cdp_url: '',
      env_cdp_url: '',
      default_cdp_url: 'http://127.0.0.1:9223',
      port: 9223,
      launch_command:
        "'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' --remote-debugging-port=9223 '--user-data-dir=/opt/My Projects/work/chrome-cdp-profile'",
      os_family: 'darwin',
      shell_label: '终端（Terminal）',
    })

    const Card = await clientTsComponent(ChromeCdpCard, chromeCdpCardSource, 'ChromeCdpCard.vue')
    const root = mountStub(Card)
    await flush()

    const text = collectText(root)
    expect(text).toContain('终端专用 Chrome 启动命令（端口 9223）')
    expect(text).toContain('点击右侧「复制命令」，打开 终端（Terminal） 粘贴并回车，启动专用 Chrome 窗口')
    expect(text).not.toContain('Windows PowerShell')
    expect(text).toContain("'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'")
    expect(text).toContain('--remote-debugging-port=9223')

    const input = findFirst(root, n => n.kind === 'element' && n.tag === 'input')
    expect(input).not.toBeNull()
    ;(input?.props.onInput as (val: string) => void)('http://127.0.0.1:9331')
    await flush()

    const updated = collectText(root)
    expect(updated).toContain('终端专用 Chrome 启动命令（端口 9331）')
    expect(updated).toContain(
      "'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' --remote-debugging-port=9331 '--user-data-dir=/opt/My Projects/work/chrome-cdp-profile'",
    )
  })

  it('adapts CollectionView CDP guide alert between Windows PowerShell and macOS Terminal', async () => {
    mocks.getWorkspaceMode.mockResolvedValue({
      boss_connector_enabled: true,
      source: 'explicit',
      updated_at: '2026-12-25T00:00:00Z',
    })
    mocks.getCollectionConfig.mockResolvedValue({
      cities: { 深圳: '101280600' },
      options: {
        accepted_types: [],
        salary_band: [],
        experience: [],
        education: [],
        company_size: [],
      },
      local_salary_filter: { min_k: null, max_k: null },
      defaults: {
        max_batches_per_combo: 5,
        delay_multiplier: 1.5,
        daily_list_limit: 60,
        daily_detail_limit: 150,
        refresh_existing_jobs: false,
        refresh_encounter_interval: 5,
        skip_headhunter: false,
        skip_daily_or_hourly: false,
        skip_inactive_hr: false,
      },
    })
    mocks.currentCollectionTask.mockResolvedValue(null)
    mocks.collectionResultSummaries.mockResolvedValue([])

    const View = await clientTsComponent(CollectionView, collectionViewSource, 'CollectionView.vue')

    // 1. Windows default
    mocks.getChromeCdpConfig.mockResolvedValueOnce({
      cdp_url: 'http://127.0.0.1:9223',
      source: 'default',
      saved_cdp_url: '',
      env_cdp_url: '',
      default_cdp_url: 'http://127.0.0.1:9223',
      port: 9223,
      launch_command: "Start-Process chrome -ArgumentList '--remote-debugging-port=9223'",
      os_family: 'windows',
      shell_label: 'Windows PowerShell',
    })
    const winRoot = mountStub(View)
    await flush()
    const winAlert = findFirst(
      winRoot,
      n => n.kind === 'element' && String(n.props.class ?? '').includes('cdp-guide-alert'),
    )
    expect(winAlert).not.toBeNull()
    expect(winAlert?.props['data-title']).toContain('Windows PowerShell')
    expect(winAlert?.props['data-title']).toContain('https://www.zhipin.com')

    // 2. macOS adaptive
    mocks.getChromeCdpConfig.mockResolvedValueOnce({
      cdp_url: 'http://127.0.0.1:9223',
      source: 'default',
      saved_cdp_url: '',
      env_cdp_url: '',
      default_cdp_url: 'http://127.0.0.1:9223',
      port: 9223,
      launch_command: "'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' --remote-debugging-port=9223",
      os_family: 'darwin',
      shell_label: '终端（Terminal）',
    })
    const macRoot = mountStub(View)
    await flush()
    const macAlert = findFirst(
      macRoot,
      n => n.kind === 'element' && String(n.props.class ?? '').includes('cdp-guide-alert'),
    )
    expect(macAlert).not.toBeNull()
    expect(macAlert?.props['data-title']).toContain('终端（Terminal）')
    expect(macAlert?.props['data-title']).not.toContain('Windows PowerShell')
    expect(macAlert?.props['data-title']).toContain('https://www.zhipin.com')
  })

  it('uses platform-neutral Chinese label for VISUAL_MASTER_FONT_UNAVAILABLE', () => {
    const label = materialErrorLabel('VISUAL_MASTER_FONT_UNAVAILABLE')
    expect(label).toBe('未检测到系统所需中文字体，请确认系统字体可用或切换其他简历模板后重试。')
    expect(label).not.toContain('微软雅黑')
  })
})
