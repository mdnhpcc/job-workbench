import { describe, expect, it } from 'vitest'
import overviewSource from '../OverviewView.vue?raw'
import appSource from '../../App.vue?raw'
import settingsSource from '../SettingsView.vue?raw'

describe('overview and app sandbox integration', () => {
  it('hides onboarding card inside sandbox and exposes one-click sandbox CTA outside sandbox', () => {
    expect(overviewSource).toContain('s.readiness.sandbox_active === true')
    expect(overviewSource).toContain('不想先配 Key？先体验完整示例')
    expect(overviewSource).toContain('一键进入「林清远」体验沙盒（0 成本 · 独立隔离）')
    expect(overviewSource).toContain('正在准备「林清远」沙盒（约 10–20 秒）…')
    expect(overviewSource).toContain('enterSandbox()')
  })

  it('mounts SandboxBanner and remounts router-view/BossActivityBar on sandbox state changes', () => {
    expect(appSource).toContain('SandboxBanner')
    expect(appSource).toContain('SANDBOX_STATE_EVENT')
    expect(appSource).toContain('getSandboxStatus')
    expect(appSource).toContain('<router-view :key="sandboxViewKey" />')
    expect(appSource).toContain(':key="sandboxViewKey"')
  })

  it('mounts SandboxEntryCard in Settings connect tab', () => {
    expect(settingsSource).toContain('SandboxEntryCard')
    expect(settingsSource).toContain('<SandboxEntryCard />')
  })
})
