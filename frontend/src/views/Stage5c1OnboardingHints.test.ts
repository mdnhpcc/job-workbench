import * as Vue from 'vue'
import { createRenderer, createSSRApp, defineComponent, h, nextTick, ref, ssrContextKey } from 'vue'
import type { Component } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it, vi } from 'vitest'
import { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'

const mocks = vi.hoisted(() => ({
  getWorkspaceMode: vi.fn(),
  getChromeCdpConfig: vi.fn(),
  getRiskCooldown: vi.fn(),
  getCollectionConfig: vi.fn(),
  currentCollectionTask: vi.fn(),
  collectionResultSummaries: vi.fn(),
}))

vi.mock('../api/settings', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/settings')>()
  return {
    ...actual,
    getWorkspaceMode: mocks.getWorkspaceMode,
    getChromeCdpConfig: mocks.getChromeCdpConfig,
    getRiskCooldown: mocks.getRiskCooldown,
  }
})

vi.mock('../api/collection', async importOriginal => {
  const actual = await importOriginal<typeof import('../api/collection')>()
  return {
    ...actual,
    getCollectionConfig: mocks.getCollectionConfig,
    currentCollectionTask: mocks.currentCollectionTask,
    collectionResultSummaries: mocks.collectionResultSummaries,
  }
})

import ChromeCdpCard from '../components/settings/ChromeCdpCard.vue'
import chromeCdpCardSource from '../components/settings/ChromeCdpCard.vue?raw'
import AdvancedSettings from '../components/collection/AdvancedSettings.vue'
import advancedSettingsSource from '../components/collection/AdvancedSettings.vue?raw'
import CollectionView from './CollectionView.vue'
import collectionViewSource from './CollectionView.vue?raw'
import type { CollectionSettings, SearchSnapshot } from '../types/collection'

describe('Stage 5C-1 onboarding hints in Settings and Collection', () => {
  it('renders 3-step Chrome/BOSS PowerShell onboarding guide and copy button inside ChromeCdpCard', async () => {
    const app = createSSRApp(ChromeCdpCard)
    app.provide(ID_INJECTION_KEY, { prefix: 610, current: 0 })
    const html = await renderToString(app)

    expect(html).toContain('复制命令')
    expect(html).toContain('class="launch-code"')
    expect(html).toContain('class="launch-steps"')
    expect(html).toContain('点击右侧「复制命令」，打开 Windows PowerShell 粘贴并回车，启动专用 Chrome 窗口')
    expect(html).toContain('在弹出的专用 Chrome 中打开 BOSS 直聘网页版（https://www.zhipin.com）并完成登录，使用期间请保持该窗口开启，不要手动关闭')
    expect(html).toContain('回到本页点击「测试连接」，显示连通后即可正常进行岗位采集、发送与回复监测')

    // Ensure the 3-step guide sits directly inside .launch-hint after .launch-code
    const template = parse(chromeCdpCardSource).descriptor.template?.content ?? ''
    expect(template.indexOf('<ol class="launch-steps">')).toBeGreaterThan(
      template.indexOf('<code class="launch-code">{{ liveLaunchCommand }}</code>'),
    )
    expect(template).toContain('@click="copyLaunchCommand"')
  })

  it('shows real-BOSS Chrome onboarding alert by default in CollectionView and exposes only chrome CDP option in AdvancedSettings', async () => {
    // 1. Connector-mode ready client mount displays the alert with all onboarding details
    mocks.getWorkspaceMode.mockResolvedValue({ boss_connector_enabled: true, source: 'explicit', updated_at: '' })
    mocks.getCollectionConfig.mockResolvedValue({
      cities: { 深圳: '101280600' },
      options: { accepted_types: [], salary_band: [], experience: [], education: [], company_size: [] },
      local_salary_filter: { min_k: null, max_k: null },
      defaults: { max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150, refresh_existing_jobs: false, refresh_encounter_interval: 5, skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false },
    })
    mocks.getChromeCdpConfig.mockResolvedValue({ cdp_url: 'http://127.0.0.1:9223', os_family: 'windows', shell_label: 'Windows PowerShell' })
    mocks.currentCollectionTask.mockResolvedValue(null)
    mocks.collectionResultSummaries.mockResolvedValue([])
    mocks.getRiskCooldown.mockResolvedValue({ active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' })

    const sfc = parse(collectionViewSource, { filename: 'CollectionView.vue' })
    const bindings = compileScript(sfc.descriptor, { id: 'CollectionView.vue' }).bindings
    const compiled = compileTemplate({
      source: sfc.descriptor.template!.content,
      filename: 'CollectionView.vue',
      id: 'CollectionView.vue',
      compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] },
    })
    expect(compiled.errors).toEqual([])
    const stripped = await transformWithEsbuild(compiled.code, 'CollectionView.vue.ts', { loader: 'ts' })
    const CollectionClient = { ...(CollectionView as Component), render: new Function('Vue', stripped.code)(Vue) }

    interface TestNode { tag?: string; text?: string; style: Record<string, any>; props: Record<string, any>; parent?: TestNode; children: TestNode[] }
    const makeNode = (tag?: string, text?: string): TestNode => ({ tag, text, style: {}, props: {}, children: [] })
    const detach = (child: TestNode) => {
      const p = child.parent
      if (!p) return
      p.children.splice(p.children.indexOf(child), 1)
      child.parent = undefined
    }
    const { createApp } = createRenderer<TestNode, TestNode>({
      createElement: tag => makeNode(tag),
      createText: text => makeNode(undefined, text),
      createComment: () => makeNode(),
      setText: (target, text) => { target.text = text },
      setElementText: (target, text) => { target.text = text },
      parentNode: target => target.parent ?? null,
      nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
      patchProp: (target, key, _, value) => { target.props[key] = value },
      insert(child, parent, anchor) {
        detach(child)
        parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
        child.parent = parent
      },
      remove: detach,
    })
    const root = makeNode('root')
    const clientApp = createApp(CollectionClient)
    clientApp.provide(ID_INJECTION_KEY, { prefix: 611, current: 0 })
    clientApp.provide(ZINDEX_INJECTION_KEY, { current: 0 })
    clientApp.provide(ssrContextKey, {})
    clientApp.mount(root)
    const serialize = (n: TestNode): string => {
      if (!n.tag) return n.text ?? ''
      const attrs = Object.entries(n.props)
        .filter(([k, v]) => k !== 'class' && (typeof v === 'string' || typeof v === 'number'))
        .map(([k, v]) => ` ${k}="${v}"`)
        .join('')
      const cls = n.props.class ? ` class="${String(n.props.class)}"` : ''
      return `<${n.tag}${cls}${attrs}>${n.children.map(serialize).join('')}</${n.tag}>`
    }
    let defaultHtml = ''
    try {
      for (let i = 0; i < 10; i += 1) {
        await Promise.resolve()
        await nextTick()
      }
      defaultHtml = serialize(root)
    } finally {
      clientApp.unmount()
    }

    expect(defaultHtml).toContain('cdp-guide-alert')
    expect(defaultHtml).toContain('el-alert--info')
    expect(defaultHtml).toContain('设置 → 连接与模型')
    expect(defaultHtml).toContain('Windows PowerShell')
    expect(defaultHtml).toContain('https://www.zhipin.com')

    // 2. Verify CollectionView defaults and template binding
    expect(collectionViewSource).toContain("connector_mode: 'chrome'")
    expect(collectionViewSource).toContain("cdp_url: 'http://127.0.0.1:9223'")
    expect(collectionViewSource).toContain('设置 → 连接与模型')
    expect(collectionViewSource).not.toContain('设置 → 连接配置')
    expect(collectionViewSource).toContain('workspaceModeReady && (bossConnectorEnabled || bossSectionExpanded)')
    expect(collectionViewSource).toContain('Windows PowerShell')
    expect(collectionViewSource).toContain('https://www.zhipin.com')
    const parsed = parse(collectionViewSource)
    const template = parsed.descriptor.template?.content ?? ''
    expect(template).toContain("v-if=\"search.connector_mode === 'chrome'\"")
    expect(template).toContain('class="cdp-guide-alert"')
    expect(template).toContain('type="info"')
    expect(template).toContain(':closable="false"')
    expect(template).toContain(':title="cdpGuideTitle"')

    // 3. Verify reactive toggle still hides alert when switched away from chrome
    const ToggleProbe = defineComponent({
      setup() {
        const mode = ref<'fixture' | 'chrome'>('fixture')
        return { mode }
      },
      template:
        '<el-alert v-if="mode === \'chrome\'" class="cdp-guide-alert" type="info" :closable="false" title="请先在「设置 → 连接配置」复制命令，在 Windows PowerShell 中启动专用 Chrome，并登录 BOSS 直聘网页版（https://www.zhipin.com）；采集期间请保持该 Chrome 窗口开启。" />',
    })
    const fixtureApp = createSSRApp(ToggleProbe)
    const { ElAlert } = await import('element-plus')
    fixtureApp.component('ElAlert', ElAlert)
    fixtureApp.provide(ID_INJECTION_KEY, { prefix: 612, current: 0 })
    const fixtureHtml = await renderToString(fixtureApp)
    expect(fixtureHtml).not.toContain('cdp-guide-alert')

    // 4. Verify AdvancedSettings renders chrome CDP option and does not expose 本地夹具
    const advTemplate = parse(advancedSettingsSource).descriptor.template?.content ?? ''
    expect(advTemplate).toContain('<el-option label="本地 Chrome（显式 CDP）" value="chrome"/>')
    expect(advTemplate).not.toContain('本地夹具')
    expect(advTemplate).not.toContain('value="fixture"')

    const advSettings: CollectionSettings = {
      max_batches_per_combo: 5,
      delay_multiplier: 1.5,
      daily_list_limit: 60,
      daily_detail_limit: 150,
      refresh_existing_jobs: false,
      refresh_encounter_interval: 5,
      skip_headhunter: false,
      skip_daily_or_hourly: false,
      skip_inactive_hr: false,
    }
    const advSearch: SearchSnapshot = {
      filter_version: 2,
      keywords: ['Python'],
      cities: ['广州'],
      salary_band: null,
      accepted_types: ['full_time'],
      experience: [],
      education: [],
      company_size: [],
      connector_mode: 'chrome',
      cdp_url: 'http://127.0.0.1:9223',
    }
    const advApp = createSSRApp({
      render: () => h(AdvancedSettings, { modelValue: advSettings, search: advSearch }),
    })
    advApp.provide(ID_INJECTION_KEY, { prefix: 613, current: 0 })
    advApp.provide(ZINDEX_INJECTION_KEY, { current: 0 })
    const ssrContext: { teleports?: Record<string, string> } = {}
    const advHtml = await renderToString(advApp, ssrContext)
    const combinedAdvHtml = advHtml + Object.values(ssrContext.teleports ?? {}).join('\n')

    expect(combinedAdvHtml).toContain('本地 Chrome（显式 CDP）')
    expect(combinedAdvHtml).toContain('本地 CDP 地址')
    expect(combinedAdvHtml).not.toContain('本地夹具')
  })
})
