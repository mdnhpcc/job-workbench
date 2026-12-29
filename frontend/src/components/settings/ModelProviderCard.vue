<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  ElAlert,
  ElButton,
  ElCard,
  ElInput,
  ElMessage,
  ElOption,
  ElPopconfirm,
  ElSelect,
} from 'element-plus'
import {
  deleteKey,
  getKeyStatus,
  getModelProviderConfig,
  resetModelProviderConfig,
  saveKey,
  saveModelProviderConfig,
  testApiKey,
  type ApiKeyTestResult,
  type KeyStatus,
  type ModelProviderConfig,
  type ModelProviderPreset,
  type ModelProviderSavePayload,
} from '../../api/settings'
import {
  applyPresetSelection,
  cloneDefaultPresets,
  endpointSignature,
  mergeModelOptions,
  shouldShowKeyMismatchWarning,
} from '../../utils/modelProvider'

const key = ref('')
const status = ref<KeyStatus>({ configured: false, last_four: null, status: 'not_configured' })
const loading = ref(false)
const keyTesting = ref(false)
const keyTestResult = ref<ApiKeyTestResult | null>(null)
const modelPresets = ref<ModelProviderPreset[]>(cloneDefaultPresets())
const savedModelConfig = ref<ModelProviderConfig>({
  provider_id: 'deepseek',
  base_url: 'https://api.deepseek.com',
  model: 'deepseek-flash',
  is_deepseek_official: true,
  source: 'default',
  updated_at: null,
  presets: cloneDefaultPresets(),
})
const modelForm = ref<ModelProviderSavePayload>({
  provider_id: 'deepseek',
  base_url: 'https://api.deepseek.com',
  model: 'deepseek-flash',
})
const modelConfigLoading = ref(false)
const modelConfigError = ref('')
const fetchedModels = ref<string[]>([])
const keyRequiresReverify = ref(false)
const verifiedEndpointSignature = ref<string | null>(null)

const keyVerificationLabel = computed(() => {
  if (!keyTestResult.value) return '已保存，未验证'
  if (keyTestResult.value.ok) {
    return keyTestResult.value.status === 'fixture_skipped' ? '本地模拟可用' : '已验证连通'
  }
  return keyTestResult.value.status === 'mode_disabled' ? '已保存，当前模式未外网校验' : '验证失败'
})

const keyTestAlertType = computed<'success' | 'warning' | 'error'>(() => {
  const result = keyTestResult.value
  if (!result) return 'warning'
  if (result.ok) {
    return result.status === 'fixture_skipped' ? 'warning' : 'success'
  }
  return result.status === 'mode_disabled' ? 'warning' : 'error'
})

const modelSourceLabel = computed(() =>
  savedModelConfig.value.source === 'saved' ? '已保存设置' : '默认配置',
)

const selectedModelPreset = computed(
  () => modelPresets.value.find(preset => preset.id === modelForm.value.provider_id) ?? null,
)

const modelSelectOptions = computed(() =>
  mergeModelOptions(
    selectedModelPreset.value?.models ?? [],
    fetchedModels.value,
    modelForm.value.model,
  ),
)

const showKeyMismatchWarning = computed(() =>
  shouldShowKeyMismatchWarning({
    keyConfigured: status.value.configured,
    formProviderId: modelForm.value.provider_id,
    formBaseUrl: modelForm.value.base_url,
    savedProviderId: savedModelConfig.value.provider_id,
    savedBaseUrl: savedModelConfig.value.base_url,
    keyRequiresReverify: keyRequiresReverify.value,
    verifiedEndpointSignature: verifiedEndpointSignature.value,
  }),
)

async function refreshKeyStatus() {
  try {
    status.value = await getKeyStatus()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '状态读取失败')
  }
}

function applyModelProviderConfig(cfg: ModelProviderConfig) {
  savedModelConfig.value = cfg
  if (Array.isArray(cfg.presets) && cfg.presets.length > 0) {
    modelPresets.value = cfg.presets
  }
  modelForm.value = {
    provider_id: cfg.provider_id,
    base_url: cfg.base_url,
    model: cfg.model,
  }
  modelConfigError.value = ''
}

async function refreshModelProvider() {
  try {
    const cfg = await getModelProviderConfig()
    applyModelProviderConfig(cfg)
  } catch {
    /* keep default DeepSeek fallback when model-provider endpoint is unavailable */
  }
}

function handleProviderChange(nextProviderId: string) {
  const prevSig = endpointSignature(modelForm.value.provider_id, modelForm.value.base_url)
  modelForm.value = applyPresetSelection(modelForm.value, nextProviderId, modelPresets.value)
  const nextSig = endpointSignature(modelForm.value.provider_id, modelForm.value.base_url)
  modelConfigError.value = ''
  if (prevSig !== nextSig) {
    fetchedModels.value = []
    keyTestResult.value = null
  }
}

function handleBaseUrlInput() {
  modelConfigError.value = ''
  fetchedModels.value = []
  keyTestResult.value = null
}

async function saveModelConfig() {
  const trimmedBaseUrl = modelForm.value.base_url.trim()
  const trimmedModel = modelForm.value.model.trim()
  if (!trimmedBaseUrl) {
    modelConfigError.value = '请输入模型接口地址（Base URL）。'
    ElMessage.error(modelConfigError.value)
    return
  }
  if (!trimmedModel) {
    modelConfigError.value = '请输入或选择模型名称（Model ID）。'
    ElMessage.error(modelConfigError.value)
    return
  }
  const prevSavedSig = endpointSignature(
    savedModelConfig.value.provider_id,
    savedModelConfig.value.base_url,
  )
  modelConfigError.value = ''
  modelConfigLoading.value = true
  try {
    const saved = await saveModelProviderConfig({
      provider_id: modelForm.value.provider_id,
      base_url: trimmedBaseUrl,
      model: trimmedModel,
    })
    applyModelProviderConfig(saved)
    const nextSavedSig = endpointSignature(saved.provider_id, saved.base_url)
    if (
      status.value.configured &&
      prevSavedSig !== nextSavedSig &&
      verifiedEndpointSignature.value !== nextSavedSig
    ) {
      keyRequiresReverify.value = true
      keyTestResult.value = null
    }
    ElMessage.success('模型服务商配置已保存')
  } catch (e) {
    const message = e instanceof Error ? e.message : '模型配置保存失败'
    modelConfigError.value = message
    ElMessage.error(message)
  } finally {
    modelConfigLoading.value = false
  }
}

async function resetModelConfig() {
  const prevSavedSig = endpointSignature(
    savedModelConfig.value.provider_id,
    savedModelConfig.value.base_url,
  )
  modelConfigError.value = ''
  modelConfigLoading.value = true
  try {
    const reset = await resetModelProviderConfig()
    applyModelProviderConfig(reset)
    fetchedModels.value = []
    const nextSavedSig = endpointSignature(reset.provider_id, reset.base_url)
    if (
      status.value.configured &&
      prevSavedSig !== nextSavedSig &&
      verifiedEndpointSignature.value !== nextSavedSig
    ) {
      keyRequiresReverify.value = true
      keyTestResult.value = null
    }
    ElMessage.success('已恢复默认 DeepSeek 模型配置')
  } catch (e) {
    const message = e instanceof Error ? e.message : '恢复默认模型配置失败'
    modelConfigError.value = message
    ElMessage.error(message)
  } finally {
    modelConfigLoading.value = false
  }
}

async function save() {
  if (!key.value) {
    ElMessage.info('空输入不会更改已保存的 Key')
    return
  }
  if (!key.value.trim()) {
    ElMessage.error('API Key 不能为空白字符，请输入有效的密钥')
    return
  }
  loading.value = true
  try {
    status.value = await saveKey(key.value)
    key.value = ''
    keyTestResult.value = null
    keyRequiresReverify.value = false
    verifiedEndpointSignature.value = endpointSignature(
      modelForm.value.provider_id,
      modelForm.value.base_url,
    )
    ElMessage.success('已保存，未验证')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    loading.value = false
  }
}

async function remove() {
  loading.value = true
  try {
    status.value = await deleteKey()
    key.value = ''
    keyTestResult.value = null
    keyRequiresReverify.value = false
    verifiedEndpointSignature.value = null
    ElMessage.success('本地 Key 已删除')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '删除失败')
  } finally {
    loading.value = false
  }
}

async function testKey() {
  const trimmedBaseUrl = modelForm.value.base_url.trim()
  const targetSig = endpointSignature(modelForm.value.provider_id, trimmedBaseUrl)
  keyTesting.value = true
  try {
    const result = await testApiKey({
      provider_id: modelForm.value.provider_id,
      base_url: trimmedBaseUrl || undefined,
    })
    keyTestResult.value = result
    if (Array.isArray(result.available_models) && result.available_models.length > 0) {
      const cleanModels = result.available_models.map(item => item.trim()).filter(Boolean)
      if (cleanModels.length > 0) {
        fetchedModels.value = cleanModels
        if (!fetchedModels.value.includes(modelForm.value.model.trim())) {
          modelForm.value.model = fetchedModels.value[0]
        }
      }
    }
    if (result.ok) {
      keyRequiresReverify.value = false
      verifiedEndpointSignature.value = targetSig
    }
  } catch (e) {
    keyTestResult.value = {
      ok: false,
      status: 'request_failed',
      message: e instanceof Error ? e.message : '连接测试失败',
    }
  } finally {
    keyTesting.value = false
  }
}

onMounted(async () => {
  await Promise.all([refreshKeyStatus(), refreshModelProvider()])
})
</script>

<template>
  <el-card shadow="never" class="model-provider-card">
    <template #header>
      <div class="card-header">
        <b>大模型服务商与 API Key</b>
        <span class="source-badge">当前来源：{{ modelSourceLabel }}</span>
      </div>
    </template>
    <p class="note">
      简历导入、模型筛选与定制材料统一使用此处配置的服务商、模型与 API Key；思考强度仅在 DeepSeek 官方接口下生效，其他服务商按所选模型默认能力运行。
    </p>
    <p class="steps-guide">
      配置步骤：1. 选择服务商 → 2. 保存 API Key 并点「测试连接」→ 3. 从拉取出的真实可用模型中选择并保存。
    </p>

    <div class="step-block">
      <div class="step-title">第 1 步：选择服务商与接口地址</div>
      <div class="model-provider-grid">
        <label class="model-field">
          <span>服务商预设</span>
          <el-select
            v-model="modelForm.provider_id"
            class="model-select"
            aria-label="服务商预设"
            @change="handleProviderChange"
          >
            <el-option
              v-for="preset in modelPresets"
              :key="preset.id"
              :label="preset.label"
              :value="preset.id"
            />
          </el-select>
        </label>
        <label class="model-field">
          <span>接口地址（Base URL）</span>
          <el-input
            v-model="modelForm.base_url"
            placeholder="https://api.openai.com/v1 或 http://127.0.0.1:11434/v1"
            aria-label="接口地址（Base URL）"
            @input="handleBaseUrlInput"
          />
        </label>
      </div>
      <span class="field-hint">
        支持公网 HTTPS 地址或本机回环地址（如 http://127.0.0.1:11434/v1）；粘贴含 /chat/completions 的完整地址会自动规范化。
      </span>
    </div>

    <div class="model-divider" />

    <div class="step-block key-section">
      <div class="step-title">第 2 步：配置 API Key 并测试连接</div>
      <p v-if="status.configured" class="key-status-line">
        API Key 已配置：••••{{ status.last_four }} · <b>{{ keyVerificationLabel }}</b>
      </p>
      <p v-else class="key-status-line">API Key 尚未配置</p>
      <el-alert
        v-if="showKeyMismatchWarning"
        class="card-alert key-mismatch-alert"
        type="warning"
        show-icon
        :closable="false"
        title="服务商或接口地址已变更，请确认本地保存的 API Key 与新接口匹配，建议更换 API Key 或点击「测试连接」验证。"
      />
      <el-input
        v-model="key"
        type="password"
        show-password
        autocomplete="new-password"
        placeholder="输入新 API Key"
      />
      <div class="actions">
        <el-button type="primary" :loading="loading" @click="save">保存或更换</el-button>
        <el-button :disabled="!status.configured || loading" :loading="keyTesting" @click="testKey">
          测试连接
        </el-button>
        <el-popconfirm title="确定删除本地保存的 API Key？" @confirm="remove">
          <template #reference>
            <el-button :disabled="!status.configured" :loading="loading">删除 Key</el-button>
          </template>
        </el-popconfirm>
      </div>
      <el-alert
        v-if="keyTestResult"
        class="card-alert"
        :type="keyTestAlertType"
        :closable="false"
        :title="keyTestResult.message"
      />
    </div>

    <div class="model-divider" />

    <div class="step-block">
      <div class="step-title">第 3 步：选择模型并保存配置</div>
      <label class="model-field">
        <span>模型名称（Model ID）</span>
        <el-select
          v-model="modelForm.model"
          class="model-select"
          filterable
          allow-create
          default-first-option
          placeholder="选择预设模型或直接输入自定义 Model ID"
          aria-label="模型名称（Model ID）"
          @change="modelConfigError = ''"
        >
          <el-option
            v-for="item in modelSelectOptions"
            :key="item"
            :label="item"
            :value="item"
          />
        </el-select>
        <span v-if="fetchedModels.length" class="field-hint field-hint--ok">
          已从接口获取 {{ fetchedModels.length }} 个真实可用模型，请直接点选后点击「保存模型配置」。
        </span>
      </label>
      <div class="actions">
        <el-button type="primary" :loading="modelConfigLoading" @click="saveModelConfig">
          保存模型配置
        </el-button>
        <el-button :loading="modelConfigLoading" @click="resetModelConfig">
          恢复默认 DeepSeek
        </el-button>
      </div>
      <el-alert
        v-if="modelConfigError"
        class="card-alert"
        type="error"
        :closable="false"
        :title="modelConfigError"
      />
    </div>
  </el-card>
</template>

<style scoped>
.el-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.source-badge {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 600;
  color: #2f6fbe;
  background: #edf4ff;
  border: 1px solid #c9daf0;
  border-radius: 999px;
}

.note {
  color: #64748b;
}

.steps-guide {
  margin: 8px 0 14px;
  padding: 8px 12px;
  font-size: 13px;
  font-weight: 500;
  color: #1f4e79;
  background: #f4f8ff;
  border: 1px solid #cfe0f5;
  border-radius: 8px;
}

.step-block {
  display: grid;
  gap: 8px;
}

.step-title {
  font-size: 14px;
  font-weight: 600;
  color: #1e293b;
}

.model-provider-grid {
  margin-top: 12px;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 14px;
}

.model-field {
  display: grid;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: #3d4b60;
}

.model-field--full {
  margin-top: 12px;
}

.model-select {
  width: 100%;
}

.field-hint {
  font-size: 12px;
  font-weight: 400;
  color: #64748b;
  line-height: 1.5;
}

.field-hint--ok {
  color: #2f6fbe;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 16px;
}

.card-alert {
  margin-top: 14px;
}

.model-divider {
  margin: 18px 0 14px;
  border-top: 1px solid #e6ebf2;
}

.key-section {
  display: grid;
  gap: 10px;
}

.key-status-line {
  margin: 0;
  font-size: 14px;
  color: #1e293b;
}

.key-mismatch-alert {
  margin-top: 0;
}
</style>
