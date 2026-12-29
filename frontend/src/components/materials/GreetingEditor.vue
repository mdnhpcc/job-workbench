<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElAlert, ElButton, ElInput, ElMessage } from 'element-plus'
import { editGreeting, materialConfig, regenerateGreeting } from '../../api/materials'
import type { GreetingVersion, ResumeVersion } from '../../types/materials'
import { materialErrorLabel } from '../../utils/labels'

const props = defineProps<{
  jobId?: number
  requestId: string | null
  resume?: ResumeVersion | null
  greeting: GreetingVersion | null
  modelAvailable?: boolean
}>()
const emit = defineEmits<{ saved: [] }>()
const text = ref('')
const busy = ref(false)
const error = ref('')
const copyMessage = ref('')

watch(
  () => props.greeting,
  (value, prev) => {
    text.value = value?.text ?? ''
    if (value?.id !== prev?.id) {
      error.value = ''
      copyMessage.value = ''
    }
  },
  { immediate: true },
)

watch(
  [() => props.jobId, () => props.requestId],
  () => {
    error.value = ''
    copyMessage.value = ''
  },
)

const fallbackModelAvailable = ref(false)
const canRegenerate = computed(() => props.modelAvailable ?? fallbackModelAvailable.value)

async function loadModelConfig() {
  if (props.modelAvailable !== undefined) return
  try {
    const value = await materialConfig()
    fallbackModelAvailable.value =
      value.mode === 'fixture' || (value.mode === 'production' && value.real_model_authorized === true)
  } catch {
    fallbackModelAvailable.value = false
  }
}

onMounted(loadModelConfig)

async function save() {
  if (busy.value || !props.requestId || !props.greeting) return
  busy.value = true
  error.value = ''
  try {
    await editGreeting({
      request_id: props.requestId,
      resume_version_id: props.greeting.resume_version_id ?? null,
      expected_current_greeting_id: props.greeting.id,
      text: text.value,
      evidence_ids: props.greeting.evidence_ids,
    })
    emit('saved')
  } catch (e) {
    error.value = e instanceof Error ? materialErrorLabel(e.message) : '保存失败'
  } finally {
    busy.value = false
  }
}

async function copyGreeting() {
  if (!text.value.trim()) return
  try {
    await navigator.clipboard.writeText(text.value)
    copyMessage.value = '已复制招呼语'
    ElMessage.success('已复制招呼语')
  } catch {
    copyMessage.value = '复制失败，请手动选中复制'
    ElMessage.error('复制失败，请手动选中复制')
  }
}

async function regenerate() {
  if (!canRegenerate.value || busy.value || !props.requestId) return
  busy.value = true
  error.value = ''
  try {
    await regenerateGreeting({
      request_id: props.requestId,
      resume_version_id: props.greeting?.resume_version_id ?? null,
      expected_current_greeting_id: props.greeting?.id ?? null,
    })
    emit('saved')
  } catch (e) {
    error.value = e instanceof Error ? materialErrorLabel(e.message) : '重生失败'
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <section>
    <h4>招呼语（建议 55～120 字，最多 4 句短句）</h4>
    <el-alert v-if="error" type="error" :closable="false" :title="error" />
    <el-alert
      v-if="greeting?.review_status === 'needs_edit'"
      type="warning"
      :closable="false"
      title="内容需人工修改后使用；系统不会发送。"
    />
    <el-input
      v-model="text"
      type="textarea"
      :rows="4"
      maxlength="1000"
      show-word-limit
      placeholder="生成成功后可编辑"
    />
    <div class="actions">
      <el-button :loading="busy" :disabled="!requestId || !greeting || !text.trim()" @click="save">
        保存新版本
      </el-button>
      <el-button :disabled="!text.trim()" @click="copyGreeting">
        一键复制招呼语
      </el-button>
      <el-button :loading="busy" :disabled="!canRegenerate || !requestId" @click="regenerate">
        单独重生招呼语
      </el-button>
    </div>
    <p v-if="copyMessage" class="copy-status" role="status">{{ copyMessage }}</p>
  </section>
</template>
<style scoped>
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.copy-status {
  margin: 6px 0 0;
  font-size: 12px;
  color: #475569;
}
</style>
