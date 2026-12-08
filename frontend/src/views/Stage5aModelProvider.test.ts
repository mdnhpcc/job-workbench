import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it } from 'vitest'
import { ID_INJECTION_KEY } from 'element-plus'
import SettingsView from './SettingsView.vue'
import modelProviderCardSource from '../components/settings/ModelProviderCard.vue?raw'
import settingsApiSource from '../api/settings.ts?raw'
import { MATERIAL_ERROR_LABELS, materialErrorLabel } from '../utils/labels'
import {
  DEFAULT_MODEL_PRESETS,
  applyPresetSelection,
  cloneDefaultPresets,
  endpointSignature,
  mergeModelOptions,
  shouldShowKeyMismatchWarning,
} from '../utils/modelProvider'

describe('Stage 5A Custom OpenAI-Compatible Model Provider', () => {
  it('defines all 7 ordered presets and renders unified 大模型服务商与 API Key card in 连接与模型 tab', async () => {
    expect(DEFAULT_MODEL_PRESETS.map(item => item.id)).toEqual([
      'deepseek',
      'openai',
      'qwen',
      'zhipu',
      'kimi',
      'openrouter',
      'custom',
    ])
    expect(DEFAULT_MODEL_PRESETS[0]).toMatchObject({
      id: 'deepseek',
      label: 'DeepSeek（默认）',
      base_url: 'https://api.deepseek.com',
      default_model: 'deepseek-flash',
      supports_deepseek_thinking: true,
    })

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
    app.provide(ID_INJECTION_KEY, { prefix: 600, current: 0 })
    const html = await renderToString(app)

    expect(html).toContain('大模型服务商与 API Key')
    expect(html).toContain('服务商预设')
    expect(html).toContain('接口地址（Base URL）')
    expect(html).toContain('模型名称（Model ID）')
    expect(html).toContain('保存模型配置')
    expect(html).toContain('恢复默认 DeepSeek')
    expect(html).toContain('测试连接')
    expect(html).not.toContain('运行模式：已禁用')
  })

  it('auto-fills base_url and default_model for non-custom presets and keeps custom editable', () => {
    const presets = cloneDefaultPresets()
    const initial = {
      provider_id: 'deepseek',
      base_url: 'https://api.deepseek.com',
      model: 'deepseek-flash',
    }

    const openai = applyPresetSelection(initial, 'openai', presets)
    expect(openai).toEqual({
      provider_id: 'openai',
      base_url: 'https://api.openai.com/v1',
      model: 'gpt-4.1-mini',
    })

    const qwen = applyPresetSelection(openai, 'qwen', presets)
    expect(qwen).toEqual({
      provider_id: 'qwen',
      base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      model: 'qwen-plus',
    })

    const custom = applyPresetSelection(qwen, 'custom', presets)
    expect(custom).toEqual({
      provider_id: 'custom',
      base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      model: 'qwen-plus',
    })
  })

  it('replaces dropdown strictly with deduplicated fetched models when /models returns results, and falls back to preset+current only when empty', () => {
    // When fetchedModels has entries, presetModels and stale currentModel are NOT mixed in
    expect(
      mergeModelOptions(
        ['deepseek-flash', 'deepseek-chat'],
        ['gpt-4.1', 'o4-mini', 'gpt-4.1', '  '],
        'deepseek-flash',
      ),
    ).toEqual(['gpt-4.1', 'o4-mini'])

    // Before connection test or when /models returns empty, preset + current fallback is preserved
    expect(
      mergeModelOptions(
        ['gpt-4.1-mini', 'gpt-4.1'],
        [],
        'my-custom-finetune',
      ),
    ).toEqual(['gpt-4.1-mini', 'gpt-4.1', 'my-custom-finetune'])
  })

  it('triggers and clears key-mismatch warning cleanly across unsaved switch, save, new key, and testApiKey pass', () => {
    // Hidden when no API key is configured.
    expect(
      shouldShowKeyMismatchWarning({
        keyConfigured: false,
        formProviderId: 'openai',
        formBaseUrl: 'https://api.openai.com/v1',
        savedProviderId: 'deepseek',
        savedBaseUrl: 'https://api.deepseek.com',
        keyRequiresReverify: false,
        verifiedEndpointSignature: null,
      }),
    ).toBe(false)

    // Hidden when configured and endpoint matches saved config.
    expect(
      shouldShowKeyMismatchWarning({
        keyConfigured: true,
        formProviderId: 'deepseek',
        formBaseUrl: 'https://api.deepseek.com/',
        savedProviderId: 'deepseek',
        savedBaseUrl: 'https://api.deepseek.com',
        keyRequiresReverify: false,
        verifiedEndpointSignature: null,
      }),
    ).toBe(false)

    // Triggered when switching provider/Base URL before saving.
    expect(
      shouldShowKeyMismatchWarning({
        keyConfigured: true,
        formProviderId: 'openai',
        formBaseUrl: 'https://api.openai.com/v1',
        savedProviderId: 'deepseek',
        savedBaseUrl: 'https://api.deepseek.com',
        keyRequiresReverify: false,
        verifiedEndpointSignature: null,
      }),
    ).toBe(true)

    // Still triggered immediately after saving new provider/Base URL without re-saving or testing key.
    expect(
      shouldShowKeyMismatchWarning({
        keyConfigured: true,
        formProviderId: 'openai',
        formBaseUrl: 'https://api.openai.com/v1',
        savedProviderId: 'openai',
        savedBaseUrl: 'https://api.openai.com/v1',
        keyRequiresReverify: true,
        verifiedEndpointSignature: null,
      }),
    ).toBe(true)

    // Cleared after saving new key or passing testApiKey for the active endpoint.
    expect(
      shouldShowKeyMismatchWarning({
        keyConfigured: true,
        formProviderId: 'openai',
        formBaseUrl: 'https://api.openai.com/v1',
        savedProviderId: 'openai',
        savedBaseUrl: 'https://api.openai.com/v1',
        keyRequiresReverify: false,
        verifiedEndpointSignature: endpointSignature('openai', 'https://api.openai.com/v1'),
      }),
    ).toBe(false)

    // Re-triggered if user later switches to another endpoint (e.g. Qwen).
    expect(
      shouldShowKeyMismatchWarning({
        keyConfigured: true,
        formProviderId: 'qwen',
        formBaseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        savedProviderId: 'openai',
        savedBaseUrl: 'https://api.openai.com/v1',
        keyRequiresReverify: false,
        verifiedEndpointSignature: endpointSignature('openai', 'https://api.openai.com/v1'),
      }),
    ).toBe(true)
  })

  it('wires SettingsView and settings API client for model-provider CRUD and 0-token testApiKey payload', () => {
    expect(settingsApiSource).toContain("'/api/settings/model-provider'")
    expect(settingsApiSource).toContain("'/api/settings/model-provider/reset'")
    expect(settingsApiSource).toContain('available_models?: string[]')
    expect(settingsApiSource).toContain('base_url?: string')
    expect(settingsApiSource).toContain('payload?: { provider_id?: string; base_url?: string }')

    expect(modelProviderCardSource).toContain('getModelProviderConfig')
    expect(modelProviderCardSource).toContain('saveModelProviderConfig')
    expect(modelProviderCardSource).toContain('resetModelProviderConfig')
    expect(modelProviderCardSource).toContain('allow-create')
    expect(modelProviderCardSource).toContain('key-mismatch-alert')
    expect(modelProviderCardSource).toContain('result.available_models')
    expect(modelProviderCardSource).toContain('modelForm.value.model = fetchedModels.value[0]')
    expect(modelProviderCardSource).toContain('配置步骤：1. 选择服务商 → 2. 保存 API Key 并点「测试连接」→ 3. 从拉取出的真实可用模型中选择并保存。')
    expect(modelProviderCardSource).toContain('已从接口获取 {{ fetchedModels.length }} 个真实可用模型，请直接点选后点击「保存模型配置」。')
    expect(modelProviderCardSource).toContain('思考强度仅在 DeepSeek 官方接口下生效')
    expect(modelProviderCardSource.indexOf('第 1 步')).toBeLessThan(modelProviderCardSource.indexOf('第 2 步'))
    expect(modelProviderCardSource.indexOf('第 2 步')).toBeLessThan(modelProviderCardSource.indexOf('第 3 步'))
    expect(modelProviderCardSource).toContain('provider_id: modelForm.value.provider_id')
    expect(modelProviderCardSource).toContain('base_url: trimmedBaseUrl || undefined')
  })

  it('localizes provider-neutral MODEL_KEY_UNAVAILABLE and all ModelProviderError & config validation codes', () => {
    expect(MATERIAL_ERROR_LABELS.MODEL_KEY_UNAVAILABLE).toBe('请先在本地保存模型 API Key。')
    expect(MATERIAL_ERROR_LABELS.MODEL_KEY_UNAVAILABLE).not.toContain('DeepSeek')

    const requiredCodes = [
      'MODEL_HTTP_FAILED',
      'MODEL_HTTP_ERROR',
      'MODEL_INVALID_REQUEST',
      'MODEL_CONNECTION_FAILED',
      'MODEL_BAD_JSON',
      'MODEL_EMPTY_RESULT',
      'MODEL_FINISH_LENGTH',
      'MODEL_FINISH_NOT_STOP',
      'MODEL_INSUFFICIENT_RESOURCE',
      'MODEL_UNKNOWN_ERROR',
      'MODEL_PROVIDER_INVALID',
      'MODEL_BASE_URL_REQUIRED',
      'MODEL_BASE_URL_TOO_LONG',
      'MODEL_BASE_URL_INVALID',
      'MODEL_BASE_URL_HTTPS_REQUIRED',
      'MODEL_BASE_URL_PRIVATE_HOST',
      'MODEL_NAME_REQUIRED',
      'MODEL_NAME_TOO_LONG',
      'MODEL_NAME_INVALID',
    ]
    for (const code of requiredCodes) {
      const mapped = materialErrorLabel(code)
      expect(mapped).not.toBe(code)
      expect(mapped.length).toBeGreaterThan(4)
    }
  })
})
