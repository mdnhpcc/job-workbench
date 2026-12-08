import { afterEach, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, nextTick, ref, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import type { SearchOptions, SearchSnapshot } from '../../types/collection'
import SettingsView from '../../views/SettingsView.vue'
import settingsSource from '../../views/SettingsView.vue?raw'
import SearchForm from './SearchForm.vue'
import formSource from './SearchForm.vue?raw'

const messages = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('element-plus', async () => {
  const { defineComponent, h } = await import('vue')
  const container = defineComponent({ setup(_, { slots }) { return () => h('container', slots.default?.()) } })
  const ElSelect = defineComponent({
    props: { modelValue: [String, Array], filterable: Boolean, filterMethod: Function },
    emits: ['update:modelValue', 'visible-change'],
    setup(props, { emit, slots }) {
      return () => h('select-widget', {
        value: props.modelValue,
        search: props.filterMethod,
        choose: (value: string) => emit('update:modelValue', value),
        close: () => emit('visible-change', false),
      }, slots.default?.())
    },
  })
  const ElButton = defineComponent({
    props: { loading: Boolean },
    emits: ['click'],
    setup(props, { emit, slots }) {
      return () => h('button-widget', { loading: props.loading, click: () => emit('click') }, slots.default?.())
    },
  })
  const ElOption = defineComponent({
    props: { label: String, value: String },
    setup: props => () => h('option-widget', { label: props.label, value: props.value }),
  })
  return {
    ElAlert: container, ElButton, ElCard: container, ElForm: container, ElFormItem: container,
    ElInput: container, ElInputNumber: container, ElMessage: messages, ElOption, ElPopconfirm: container, ElSelect,
    ElSwitch: container, ElTabPane: container, ElTabs: container,
  }
})

vi.mock('../../components/reviews/PolicySettings.vue', () => ({ default: { render: () => null } }))
vi.mock('vue-router', () => ({
  RouterLink: { render: () => null },
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ replace: vi.fn() }),
}))

// The Node project imports Vue files with SSR templates. Compile the same
// template for the custom client renderer while keeping the real setup function.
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
    createElement: tag => node(tag), createText: text => node(undefined, text),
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

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

it('limits the empty city query, searches the entire list and retains the selected standard name', async () => {
  const model = ref<SearchSnapshot>({
    filter_version: 2, keywords: ['Python'], cities: ['深圳'], accepted_types: ['full_time'],
    salary_band: null, experience: [], education: [], company_size: [],
  })
  const options: SearchOptions = { accepted_types: [], salary_band: [], experience: [], education: [], company_size: [] }
  const popular = ['北京', '上海', '深圳', '广州', '杭州', '成都', '武汉', '南京']
  const cities = [...popular, '惠州', '温州新区', '温州'] // Include a synthetic partial match before the exact match.
  const form = clientComponent(SearchForm, formSource, 'SearchForm.vue')
  const App = defineComponent({
    setup: () => () => h(form, {
      modelValue: model.value,
      'onUpdate:modelValue': (value: SearchSnapshot) => { model.value = value },
      cities,
      options,
    }),
  })
  const { root, unmount } = mount(h(App))
  try {
    const city = findByTag(root, 'select-widget')[0]
    const labels = () => findByTag(city, 'option-widget').map(option => option.props.label)
    expect(labels()).toEqual(popular)
    expect(city.props.value).toBe('深圳')
    city.props.search('惠')
    await nextTick()
    expect(labels()).toEqual(['惠州'])
    city.props.search('温州')
    await nextTick()
    expect(labels()).toEqual(['温州', '温州新区'])
    city.props.search(' 温州市 ')
    await nextTick()
    expect(labels()).toEqual(['温州'])
    city.props.choose(findByTag(city, 'option-widget')[0].props.value)
    city.props.close()
    await nextTick()
    expect(labels()).toEqual(popular)
    expect(model.value.cities).toEqual(['温州'])
    expect(city.props.value).toBe('温州')
  } finally {
    unmount()
  }
})

it('removes the collection advanced settings card and city refresh button from SettingsView', async () => {
  const json = (value: unknown) => new Response(JSON.stringify(value))
  const fetchMock = vi.fn(async (url: string) => {
    if (url.endsWith('/api/session')) return json({ session_token: 'TEST ONLY' })
    if (url.endsWith('/api/settings/api-key')) return json({ configured: false, last_four: null, status: 'not_configured' })
    if (url.endsWith('/api/settings/chrome-cdp')) {
      return json({
        cdp_url: 'http://127.0.0.1:9223',
        source: 'default',
        saved_cdp_url: '',
        env_cdp_url: '',
        default_cdp_url: 'http://127.0.0.1:9223',
        port: 9223,
        launch_command: "Start-Process chrome -ArgumentList '--remote-debugging-port=9223', '--user-data-dir=\"work\\\\chrome-cdp-profile\"'",
      })
    }
    if (url.endsWith('/api/collection/config')) {
      return json({ defaults: { max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150 } })
    }
    if (url.endsWith('/api/settings/sending-policy')) {
      return json({
        window_enabled: true,
        send_windows: [
          { start: '09:00', end: '12:00' },
          { start: '14:00', end: '18:00' },
        ],
        browse_min_seconds: 15,
        browse_max_seconds: 30,
        interval_min_seconds: 15,
        interval_mean_seconds: 25,
        interval_max_seconds: 35,
        daily_send_limit: 100,
        window_status: {
          allowed: true,
          window_enabled: true,
          active_window: { start: '09:00', end: '12:00' },
          next_window_text: '',
          message: '当前位于允许发送时段（09:00–12:00）内。',
        },
        sent_today: 0,
        remaining_today: 100,
      })
    }
    if (url.endsWith('/api/monitoring/chat-policy')) {
      return json({
        auto_enabled: false,
        interval_minutes: 15,
        daily_scan_limit: 40,
        only_within_send_window: true,
        window_status: {
          allowed: true,
          window_enabled: true,
          active_window: { start: '09:00', end: '12:00' },
          next_window_text: '',
          message: '当前位于允许发送时段（09:00–12:00）内。',
        },
        scans_today: 0,
        last_scan_at: null,
        last_scan_status: 'never',
        last_scan_summary: null,
        safety_alert: '',
        last_error_code: '',
        last_error_message: '',
      })
    }
    if (url.endsWith('/api/settings/company-blacklist')) {
      return json({ items: [], count: 0 })
    }
    return json({ mode: 'disabled' })
  })
  vi.stubGlobal('fetch', fetchMock)
  const { root, unmount } = mount(h(clientComponent(SettingsView, settingsSource, 'SettingsView.vue')))
  try {
    await vi.waitFor(() => {
      expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/api/sending/config'))).toBe(true)
    })
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/boss-cities/refresh'))).toBe(false)
    const buttons = findByTag(root, 'button-widget').flatMap(button => button.children.map(child => child.text))
    expect(buttons).not.toContain('更新 BOSS 城市目录')
    expect(settingsSource).not.toContain('采集高级设置')
    expect(settingsSource).not.toContain('前往岗位采集页调整')
    expect(settingsSource).not.toContain('refreshBossCities')
    expect(settingsSource).not.toContain('RouterLink')
  } finally {
    unmount()
  }
})
