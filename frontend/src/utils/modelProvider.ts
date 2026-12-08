import type { ModelProviderPreset, ModelProviderSavePayload } from '../api/settings'

export const DEFAULT_MODEL_PRESETS: readonly ModelProviderPreset[] = [
  {
    id: 'deepseek',
    label: 'DeepSeek（默认）',
    base_url: 'https://api.deepseek.com',
    default_model: 'deepseek-flash',
    models: ['deepseek-flash', 'deepseek-chat', 'deepseek-reasoner'],
    supports_deepseek_thinking: true,
  },
  {
    id: 'openai',
    label: 'OpenAI',
    base_url: 'https://api.openai.com/v1',
    default_model: 'gpt-4.1-mini',
    models: ['gpt-4.1-mini', 'gpt-4.1', 'gpt-4o-mini', 'gpt-4o'],
    supports_deepseek_thinking: false,
  },
  {
    id: 'qwen',
    label: '通义千问（百炼）',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    default_model: 'qwen-plus',
    models: ['qwen-plus', 'qwen-max', 'qwen-turbo', 'qwen3-max'],
    supports_deepseek_thinking: false,
  },
  {
    id: 'zhipu',
    label: '智谱 GLM',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    default_model: 'glm-4.5',
    models: ['glm-4.5', 'glm-4.5-air', 'glm-4-plus'],
    supports_deepseek_thinking: false,
  },
  {
    id: 'kimi',
    label: 'Kimi（月之暗面）',
    base_url: 'https://api.moonshot.cn/v1',
    default_model: 'kimi-k2-turbo-preview',
    models: ['kimi-k2-turbo-preview', 'moonshot-v1-32k', 'moonshot-v1-8k'],
    supports_deepseek_thinking: false,
  },
  {
    id: 'openrouter',
    label: 'OpenRouter',
    base_url: 'https://openrouter.ai/api/v1',
    default_model: 'deepseek/deepseek-chat',
    models: ['deepseek/deepseek-chat', 'openai/gpt-4.1-mini', 'anthropic/claude-sonnet-4'],
    supports_deepseek_thinking: false,
  },
  {
    id: 'custom',
    label: '自定义 OpenAI 兼容接口',
    base_url: '',
    default_model: '',
    models: [],
    supports_deepseek_thinking: false,
  },
]

export function cloneDefaultPresets(): ModelProviderPreset[] {
  return DEFAULT_MODEL_PRESETS.map(preset => ({
    ...preset,
    models: [...preset.models],
  }))
}

export function normalizeBaseUrlForCompare(raw: string): string {
  const trimmed = (raw ?? '').trim().replace(/\/+$/, '')
  if (/\/chat\/completions$/i.test(trimmed)) {
    return trimmed.slice(0, -'/chat/completions'.length).replace(/\/+$/, '').toLowerCase()
  }
  return trimmed.toLowerCase()
}

export function endpointSignature(providerId: string, baseUrl: string): string {
  return `${(providerId ?? '').trim().toLowerCase()}|${normalizeBaseUrlForCompare(baseUrl)}`
}

export function applyPresetSelection(
  current: ModelProviderSavePayload,
  nextProviderId: string,
  presets: readonly ModelProviderPreset[],
): ModelProviderSavePayload {
  const preset = presets.find(item => item.id === nextProviderId)
  if (!preset || preset.id === 'custom') {
    return {
      provider_id: nextProviderId,
      base_url: current.base_url,
      model: current.model,
    }
  }
  return {
    provider_id: preset.id,
    base_url: preset.base_url,
    model: preset.default_model,
  }
}

export function mergeModelOptions(
  presetModels: readonly string[],
  fetchedModels: readonly string[],
  currentModel: string,
): string[] {
  const dedupe = (items: readonly string[]) => {
    const seen = new Set<string>()
    const list: string[] = []
    for (const item of items) {
      const clean = (item ?? '').trim()
      if (!clean || seen.has(clean)) continue
      seen.add(clean)
      list.push(clean)
    }
    return list
  }
  const fetched = dedupe(fetchedModels)
  if (fetched.length > 0) {
    return fetched
  }
  return dedupe([...presetModels, currentModel])
}

export function shouldShowKeyMismatchWarning(params: {
  keyConfigured: boolean
  formProviderId: string
  formBaseUrl: string
  savedProviderId: string
  savedBaseUrl: string
  keyRequiresReverify: boolean
  verifiedEndpointSignature: string | null
}): boolean {
  if (!params.keyConfigured) return false
  const currentSig = endpointSignature(params.formProviderId, params.formBaseUrl)
  if (params.verifiedEndpointSignature !== null && params.verifiedEndpointSignature === currentSig) {
    return false
  }
  const savedSig = endpointSignature(params.savedProviderId, params.savedBaseUrl)
  const hasUnsavedEndpointChange = currentSig !== savedSig
  return hasUnsavedEndpointChange || params.keyRequiresReverify
}
