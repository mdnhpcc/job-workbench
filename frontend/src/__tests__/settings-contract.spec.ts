import { describe, expect, it } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ID_INJECTION_KEY } from 'element-plus'
import { ApiError } from '../api/client'
import SettingsView from '../views/SettingsView.vue'
import settingsSource from '../views/SettingsView.vue?raw'
import modelProviderSource from '../components/settings/ModelProviderCard.vue?raw'
import chromeCdpSource from '../components/settings/ChromeCdpCard.vue?raw'
import blacklistSource from '../components/settings/CompanyBlacklistCard.vue?raw'
import sendingPolicySource from '../components/settings/SendingPolicyCard.vue?raw'
import monitorPolicySource from '../components/settings/ChatMonitorPolicyCard.vue?raw'

describe('settings contract', () => {
  it('keeps stable error codes for actionable UI messages', () => {
    const error = new ApiError('KEY_ACL_FAILED', '无法建立私有 ACL', 500)
    expect(error.code).toBe('KEY_ACL_FAILED')
    expect(error.message).not.toContain('secret-value')
  })

  it('groups settings into 3 tabs and hides runtime mode alert unless adapterMode is disabled', async () => {
    expect(settingsSource).toContain('runtimeModeLabel')
    expect(settingsSource).toContain("runtimeModeLabel('disabled')")
    expect(settingsSource).toContain('runtimeModeLabel(adapterMode.value)')
    expect(settingsSource).not.toContain('运行模式：disabled')
    expect(settingsSource).toContain("v-if=\"adapterMode === 'disabled'\"")
    expect(settingsSource).toContain('连接与模型')
    expect(settingsSource).toContain('评分与看板')
    expect(settingsSource).toContain('发送与监测安全')
    expect(settingsSource).toContain('route.query.tab')

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/settings', component: SettingsView },
        { path: '/jobs', component: { template: '<div />' } },
      ],
    })
    await router.push('/settings')
    await router.isReady()

    const app = createSSRApp(SettingsView)
    app.use(router)
    app.provide(ID_INJECTION_KEY, { prefix: 400, current: 0 })
    const html = await renderToString(app)
    expect(html).not.toContain('运行模式：已禁用')
    expect(html).not.toContain('运行模式：disabled')
    expect(html).toContain('连接与模型')
    expect(html).toContain('评分与看板')
    expect(html).toContain('发送与监测安全')
    expect(html).toContain('看板与福利调整')
  })

  it('includes API Key test button and Chrome CDP config, test, and launch command copy helpers', async () => {
    expect(modelProviderSource).toContain('testApiKey')
    expect(modelProviderSource).toContain('测试连接')
    expect(chromeCdpSource).toContain('本地 Chrome 连接')
    expect(chromeCdpSource).toContain('getChromeCdpConfig')
    expect(chromeCdpSource).toContain('saveChromeCdpConfig')
    expect(chromeCdpSource).toContain('testChromeCdp')
    expect(chromeCdpSource).toContain('validateLoopbackCdpInput')
    expect(chromeCdpSource).toContain('copyLaunchCommand')
    expect(chromeCdpSource).toContain('启动命令已复制')
    expect(chromeCdpSource).toContain('--remote-debugging-port=')
    expect(chromeCdpSource).toContain('保存地址')
    expect(chromeCdpSource).toContain('恢复默认')

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/settings', component: SettingsView },
        { path: '/jobs', component: { template: '<div />' } },
      ],
    })
    await router.push('/settings?tab=connect')
    await router.isReady()

    const app = createSSRApp(SettingsView)
    app.use(router)
    app.provide(ID_INJECTION_KEY, { prefix: 400, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('本地 Chrome 连接')
    expect(html).toContain('测试连接')
    expect(html).toContain('保存地址')
    expect(html).toContain('恢复默认')
    expect(html).toContain('复制命令')
    expect(html).toContain('--remote-debugging-port=9223')
  })

  it('includes Sending Safety Policy card with defaults, validation, and activity sync', async () => {
    expect(sendingPolicySource).toContain('发送安全策略')
    expect(sendingPolicySource).toContain('getSendingPolicy')
    expect(sendingPolicySource).toContain('saveSendingPolicy')
    expect(sendingPolicySource).toContain('resetSendingPolicy')
    expect(sendingPolicySource).toContain('notifyBossActivityChanged')
    expect(sendingPolicySource).toContain('validateSendingPolicyForm')
    expect(sendingPolicySource).toContain('保存策略')

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/settings', component: SettingsView },
        { path: '/jobs', component: { template: '<div />' } },
      ],
    })
    await router.push('/settings?tab=safety')
    await router.isReady()

    const app = createSSRApp(SettingsView)
    app.use(router)
    app.provide(ID_INJECTION_KEY, { prefix: 400, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('发送安全策略')
    expect(html).toContain('启用发送时间窗口（默认开启）')
    expect(html).toContain('添加时段')
    expect(html).toContain('发前浏览最小秒数')
    expect(html).toContain('每日发送上限')
    expect(html).toContain('保存策略')
  })

  it('includes Chat Reply Monitor card with defaults, validation, and safety alert support', async () => {
    expect(monitorPolicySource).toContain('聊天回复监测')
    expect(monitorPolicySource).toContain('getChatMonitorPolicy')
    expect(monitorPolicySource).toContain('saveChatMonitorPolicy')
    expect(monitorPolicySource).toContain('resetChatMonitorPolicy')
    expect(monitorPolicySource).toContain('validateMonitorPolicyForm')
    expect(monitorPolicySource).toContain('auto_reject_enabled')
    expect(monitorPolicySource).toContain('aria-label="自动标记明确拒信"')
    expect(monitorPolicySource).toContain('保存监测策略')

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/settings', component: SettingsView },
        { path: '/jobs', component: { template: '<div />' } },
      ],
    })
    await router.push('/settings?tab=safety')
    await router.isReady()

    const app = createSSRApp(SettingsView)
    app.use(router)
    app.provide(ID_INJECTION_KEY, { prefix: 400, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('聊天回复监测')
    expect(html).toContain('启用后台自动监测（默认关闭）')
    expect(html).toContain('自动监测间隔（分钟，5–60）')
    expect(html).toContain('每日扫描上限（次/天，1–200）')
    expect(html).toContain('仅在发送时间窗口内自动监测')
    expect(html).toContain('自动标记明确拒信（高置信度，默认开启，看板可撤回）')
    expect(html).toContain('保存监测策略')
  })

  it('includes Company Blacklist card inside 评分与看板 tab without runtime mode banner', async () => {
    expect(blacklistSource).toContain('公司黑名单')
    expect(blacklistSource).toContain('getCompanyBlacklist')
    expect(blacklistSource).toContain('addCompanyBlacklist')
    expect(blacklistSource).toContain('removeCompanyBlacklist')
    expect(blacklistSource).toContain('加入黑名单')
    expect(blacklistSource).toContain('移出')

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/settings', component: SettingsView },
        { path: '/jobs', component: { template: '<div />' } },
      ],
    })
    await router.push('/settings?tab=board')
    await router.isReady()

    const app = createSSRApp(SettingsView)
    app.use(router)
    app.provide(ID_INJECTION_KEY, { prefix: 400, current: 0 })
    const html = await renderToString(app)
    expect(html).not.toContain('运行模式：已禁用')
    expect(html).toContain('公司黑名单')
    expect(html).toContain('已拉黑 0 家')
    expect(html).toContain('加入黑名单')
    expect(html).toContain('当前暂无黑名单公司')
    expect(html).toContain('支持换行或逗号批量粘贴')
  })
})
