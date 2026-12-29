import { describe, expect, it } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ID_INJECTION_KEY } from 'element-plus'
import SandboxBanner from '../SandboxBanner.vue'
import SandboxEntryCard from '../settings/SandboxEntryCard.vue'
import sandboxApiSource from '../../api/sandbox.ts?raw'
import bannerSource from '../SandboxBanner.vue?raw'
import entryCardSource from '../settings/SandboxEntryCard.vue?raw'
import type { SandboxStatus } from '../../api/sandbox'

const ACTIVE_STATUS: SandboxStatus = {
  active: true,
  persona_name: '林清远',
  entered_at: '2026-12-28T13:00:00+08:00',
  sandbox_dir_exists: true,
  capabilities: {
    external_collection: false,
    external_sending: false,
    chat_scan: false,
    real_api_key_mutation: false,
    local_ai_fixture: true,
    manual_paste_jd: true,
    resume_reflow_export: true,
    interview_prep_and_records: true,
  },
}

describe('sandbox components', () => {
  it('defines sandbox API event and dispatches both sandbox and workspace mode events', () => {
    expect(sandboxApiSource).toContain("export const SANDBOX_STATE_EVENT = 'jw:sandbox-state-changed'")
    expect(sandboxApiSource).toContain('notifyWorkspaceModeChanged()')
    expect(sandboxApiSource).toContain('/api/sandbox/status')
    expect(sandboxApiSource).toContain('/api/sandbox/enter')
    expect(sandboxApiSource).toContain('/api/sandbox/reset')
    expect(sandboxApiSource).toContain('/api/sandbox/exit')
  })

  it('renders SandboxBanner only when active and shows reset/exit controls', async () => {
    const inactiveApp = createSSRApp(SandboxBanner, { status: { ...ACTIVE_STATUS, active: false } })
    inactiveApp.provide(ID_INJECTION_KEY, { prefix: 500, current: 0 })
    const inactiveHtml = await renderToString(inactiveApp)
    expect(inactiveHtml).not.toContain('示例沙盒')
    expect(inactiveHtml).not.toContain('退出并清空沙盒')

    const activeApp = createSSRApp(SandboxBanner, { status: ACTIVE_STATUS })
    activeApp.provide(ID_INJECTION_KEY, { prefix: 501, current: 0 })
    const activeHtml = await renderToString(activeApp)
    expect(activeHtml).toContain('示例沙盒')
    expect(activeHtml).toContain('林清远')
    expect(activeHtml).toContain('重置示例数据')
    expect(activeHtml).toContain('退出并清空沙盒')
    expect(bannerSource).toContain('正在重置示例数据（约 10–20 秒）…')
    expect(bannerSource).toContain('已退出并清空体验沙盒，已切回真实工作区')
  })

  it('renders SandboxEntryCard with entry action and handles sandbox events', async () => {
    const app = createSSRApp(SandboxEntryCard)
    app.provide(ID_INJECTION_KEY, { prefix: 502, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('体验沙盒（林清远示例）')
    expect(html).toContain('进入「林清远」体验沙盒')
    expect(entryCardSource).toContain('SANDBOX_STATE_EVENT')
    expect(entryCardSource).toContain('只读保护状态')
    expect(entryCardSource).toContain('resetSandbox')
    expect(entryCardSource).toContain('正在准备「林清远」沙盒（约 10–20 秒）…')
    expect(entryCardSource).toContain('正在重置示例数据（约 10–20 秒）…')
    expect(entryCardSource).toContain('exitSandbox')
  })
})
