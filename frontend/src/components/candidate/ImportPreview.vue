<script setup lang="ts">
import { computed, onMounted, ref, toRaw } from 'vue'
import { ElAlert, ElButton, ElMessage, ElStep, ElSteps, ElTag, ElUpload, type UploadFile } from 'element-plus'
import {
  classifyImport,
  createImportIntent,
  createImportPreview,
  importModelConfig,
} from '../../api/candidates'
import type { CandidateFacts, ImportPreview, UnclassifiedText } from '../../types/candidate'

const props = defineProps<{
  handledSources?: string[]
  facts?: CandidateFacts
  hasSavedFacts?: boolean
}>()

const emit = defineEmits<{
  loaded: [preview: ImportPreview]
  resolve: [item: UnclassifiedText, action: 'map' | 'exclude', target: string, reason: string]
}>()

const file = ref<File | null>(null)
const intent = ref('')
const preview = ref<ImportPreview | null>(null)
const readCount = ref(0)
const busy = ref(false)
const consent = ref(false)
const attempted = ref(false)
const modelMode = ref('disabled')
const targets = ref<Record<string, string>>({})
const reasons = ref<Record<string, string>>({})

const available = computed(() => ['fixture', 'production'].includes(modelMode.value))
const importStep = computed(() => (!file.value ? 0 : !preview.value ? 1 : 2))

const options = computed(() => {
  const result = [
    { id: 'summary', label: '个人总结（新增原文）' },
    { id: 'education', label: '教育经历（新增原文）' },
    { id: 'certificates', label: '证书（新增原文）' },
    { id: 'skills', label: '技能（新增原文）' },
  ]
  for (const parent of [
    ...(props.facts?.projects ?? []),
    ...(props.facts?.work_experiences ?? []),
  ]) {
    const name = 'name' in parent ? parent.name : parent.company
    result.push({ id: `parent|${parent.id}`, label: `${name} / 无组正文` })
    for (const group of parent.groups ?? []) {
      result.push({ id: `parent|${parent.id}|${group.id}`, label: `${name} / ${group.title}` })
    }
  }
  return result
})

onMounted(async () => {
  try {
    modelMode.value = (await importModelConfig()).mode
  } catch {
    modelMode.value = 'disabled'
  }
})

function onUploadChange(uploadFile: UploadFile) {
  file.value = uploadFile.raw ?? null
  intent.value = ''
  preview.value = null
  consent.value = false
  attempted.value = false
  targets.value = {}
  reasons.value = {}
}

async function firstConfirm() {
  if (!file.value) return
  busy.value = true
  try {
    intent.value = (await createImportIntent(file.value.name, file.value.size)).intent_token
    ElMessage.warning('尚未读取文件。请核对替换说明后再次确认。')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '无法创建导入意向')
  } finally {
    busy.value = false
  }
}

async function secondConfirm() {
  if (!file.value || !intent.value) return
  busy.value = true
  try {
    const bytes = new Uint8Array(await file.value.arrayBuffer())
    readCount.value++
    let binary = ''
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
    }
    preview.value = await createImportPreview(intent.value, file.value.name, btoa(binary), 'model')
    emit('loaded', structuredClone(toRaw(preview.value)))
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '导入解析失败')
  } finally {
    busy.value = false
  }
}

async function classify() {
  if (!preview.value || !consent.value || !available.value || attempted.value) return
  busy.value = true
  attempted.value = true
  try {
    preview.value = await classifyImport(preview.value.preview_id, true)
    emit('loaded', structuredClone(toRaw(preview.value)))
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '归类失败，未保存且不会自动重试')
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <section class="import-box" :data-file-read-count="readCount">
    <h2>导入并审核</h2>
    <el-steps :active="importStep" simple finish-status="success" class="import-steps">
      <el-step title="1. 选择简历文件" />
      <el-step title="2. 二次确认读取" />
      <el-step title="3. 审核并 AI 归类" />
    </el-steps>
    <el-alert
      type="warning"
      :closable="false"
      title="重新导入会替换当前事实、清除当前手工补充，并把简历选择重置为候选；求职偏好保持不变。"
    />
    <div class="upload-row">
      <el-upload
        :auto-upload="false"
        :show-file-list="false"
        accept=".md,.docx,.pdf"
        :on-change="onUploadChange"
      >
        <el-button aria-label="选择候选资料文件">选择简历文件（.md / .docx / .pdf）</el-button>
      </el-upload>
      <el-tag v-if="file" type="info" class="selected-file-tag">已选择：{{ file.name }}</el-tag>
      <span v-else class="upload-hint">未选择文件</span>
    </div>
    <div class="actions">
      <el-button :disabled="!file || !!intent" :loading="busy" @click="firstConfirm">
        第一次确认：仅创建意向，不读取文件
      </el-button>
      <el-button type="primary" :disabled="!intent || !!preview" :loading="busy" @click="secondConfirm">
        第二次确认：读取并解析
      </el-button>
    </div>
    <div v-if="preview" class="preview">
      <div v-if="preview.classification === 'awaiting-model-consent'">
        <el-alert
          type="warning"
          :closable="false"
          :title="modelMode === 'fixture'
            ? '本地虚构夹具模式，只接受 TEST ONLY 虚构简历。'
            : available
              ? '模型归类会将提取的简历全文发送给已配置的 DeepSeek 模型；可能含姓名和联系方式。文件读取确认不代表同意外发。'
              : '导入归类模型已禁用，不能外发。'"
        />
        <label>
          <input
            v-model="consent"
            aria-label="同意简历文字模型外发"
            type="checkbox"
            :disabled="!available || attempted"
          />
          我已核对模型模式并同意本次归类处理简历文字
        </label>
        <el-button
          :disabled="!consent || !available || attempted"
          :loading="busy"
          @click="classify"
        >
          确认模型归类（仅本次）
        </el-button>
      </div>
      <el-alert
        v-for="warning in preview.warnings"
        :key="warning"
        type="warning"
        :closable="false"
        :title="warning"
      />
      <div v-if="preview.classification === 'model-direct-v2' && preview.unclassified.length">
        <h3>集中待确认内容</h3>
        <p>请整理到下方母版；其余内容在整体审核确认时明确不纳入。</p>
        <pre v-for="item in preview.unclassified" :key="item.source">{{ item.text }}</pre>
      </div>
      <template v-if="!preview.classification">
        <div v-for="item in preview.unclassified" :key="item.source" class="unclassified">
          <pre>{{ item.text }}</pre>
          <small>{{ item.source }}</small>
          <span v-if="props.handledSources?.includes(item.source)">已明确处理</span>
          <template v-else>
            <select v-model="targets[item.source]" :aria-label="'归类目标 ' + item.source">
              <option value="">请选择明确目标</option>
              <option v-for="option in options" :key="option.id" :value="option.id">
                {{ option.label }}
              </option>
            </select>
            <el-button
              :disabled="!targets[item.source]"
              @click="emit('resolve', item, 'map', targets[item.source] ?? '', '')"
            >
              归入所选目标
            </el-button>
            <input
              v-model="reasons[item.source]"
              :aria-label="'排除原因 ' + item.source"
              placeholder="明确不纳入的原因"
            />
            <el-button
              :disabled="!reasons[item.source]?.trim()"
              @click="emit('resolve', item, 'exclude', '', reasons[item.source] ?? '')"
            >
              明确排除原文
            </el-button>
          </template>
        </div>
      </template>
    </div>
  </section>
</template>
<style scoped>
.import-box {
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
  padding: 18px;
  border: 1px solid #dce6f3;
  border-radius: 10px;
  background: #f8fbff;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin: 14px 0;
}

.import-steps {
  margin: 12px 0;
}

.upload-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
}

.upload-hint {
  font-size: 13px;
  color: #65738c;
}

.preview {
  display: grid;
  min-width: 0;
  gap: 10px;
}

.unclassified {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.unclassified pre {
  flex: 1;
  min-width: 0;
}

pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

select,
input {
  max-width: 100%;
}
</style>
