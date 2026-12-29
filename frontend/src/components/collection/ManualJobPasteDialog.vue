<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElAlert, ElButton, ElDialog, ElInput, ElMessage, ElTag } from 'element-plus'
import { createManualJob } from '../../api/collection'
import { createReviewBatch, reviewConfig, runReviewBatch } from '../../api/reviews'
import type {
  ManualConflictAction,
  ManualJobIngestPayload,
  ManualJobIngestResponse,
  ManualJobSummary,
} from '../../types/collection'
import {
  formatDateTime,
  inferPlatformFromUrl,
  platformLabel,
  resolveManualIngestError,
} from '../../utils/labels'
import {
  notifyManualJobIngested,
  type ManualJobIngestedEventDetail,
} from '../../utils/manualPasteEvents'
import { readScreeningPrefs } from '../../utils/screeningPrefs'

type SubmitIntent = 'save_only' | 'save_and_screen'

interface ConflictState {
  matchType: 'exact_url' | 'jd_fingerprint'
  duplicates: ManualJobSummary[]
  selectedJobId: number
  intent: SubmitIntent
}

const props = defineProps<{
  modelValue: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  ingested: [detail: ManualJobIngestedEventDetail]
}>()

const router = useRouter()

const jdText = ref('')
const sourceUrl = ref('')
const metaExpanded = ref(false)
const company = ref('')
const title = ref('')
const city = ref('')
const salary = ref('')

const submitting = ref(false)
const error = ref('')
const successNotice = ref('')
const modelWarning = ref('')
const conflict = ref<ConflictState | null>(null)

const trimmedJdLength = computed(() => jdText.value.trim().length)
const trimmedUrl = computed(() => sourceUrl.value.trim())

const urlValidationError = computed(() => {
  const raw = trimmedUrl.value
  if (!raw) return ''
  if (raw.length > 2000) return '原帖链接长度不能超过 2000 个字符。'
  try {
    const parsed = new URL(raw)
    const protocol = parsed.protocol.toLowerCase()
    if ((protocol !== 'http:' && protocol !== 'https:') || !parsed.hostname) {
      return '原帖链接必须为有效的 http:// 或 https:// 网址。'
    }
    return ''
  } catch {
    return '原帖链接格式无效，请输入有效的 http:// 或 https:// 网址。'
  }
})

const inferredPlatform = computed(() => {
  if (!trimmedUrl.value || urlValidationError.value) return ''
  return inferPlatformFromUrl(trimmedUrl.value)
})

const inferredPlatformLabel = computed(() =>
  inferredPlatform.value ? platformLabel(inferredPlatform.value) : '',
)

function clearForm() {
  jdText.value = ''
  sourceUrl.value = ''
  company.value = ''
  title.value = ''
  city.value = ''
  salary.value = ''
  conflict.value = null
}

function resetMessages() {
  error.value = ''
  successNotice.value = ''
  modelWarning.value = ''
}

watch(
  () => props.modelValue,
  open => {
    if (open) {
      error.value = ''
      modelWarning.value = ''
      successNotice.value = ''
      conflict.value = null
    }
  },
)

function validateInputs(): boolean {
  const len = trimmedJdLength.value
  if (len < 20) {
    error.value = `岗位 JD 正文至少需要 20 个字（当前 ${len} 字），请补充完整职责或要求。`
    return false
  }
  if (len > 50000) {
    error.value = `岗位 JD 正文不能超过 50000 字（当前 ${len} 字），请精简后重试。`
    return false
  }
  if (urlValidationError.value) {
    error.value = urlValidationError.value
    return false
  }
  return true
}

function buildPayload(
  action: ManualConflictAction,
  targetJobId?: number,
): ManualJobIngestPayload {
  const payload: ManualJobIngestPayload = {
    jd_text: jdText.value.trim(),
    conflict_action: action,
  }
  if (trimmedUrl.value) {
    payload.source_url = trimmedUrl.value
    if (inferredPlatform.value) payload.platform = inferredPlatform.value
  }
  if (title.value.trim()) payload.title = title.value.trim()
  if (company.value.trim()) payload.company = company.value.trim()
  if (city.value.trim()) payload.city = city.value.trim()
  if (salary.value.trim()) payload.salary = salary.value.trim()
  if (typeof targetJobId === 'number' && targetJobId > 0) {
    payload.target_job_id = targetJobId
  }
  return payload
}

function statusActionText(status: ManualJobIngestResponse['status']): string {
  if (status === 'reused') return '已复用已有岗位'
  if (status === 'updated') return '已更新详情'
  return '已入库'
}

async function finishIngest(resp: ManualJobIngestResponse, intent: SubmitIntent) {
  const job = resp.job
  const ingestedStatus =
    resp.status === 'reused' || resp.status === 'updated' ? resp.status : 'created'
  const detail: ManualJobIngestedEventDetail = {
    job_id: job.job_id,
    status: ingestedStatus,
    platform: job.platform,
    title: job.title,
    company: job.company,
  }

  const actionText = statusActionText(resp.status)
  const platText = platformLabel(job.platform)

  if (intent === 'save_only') {
    emit('ingested', detail)
    notifyManualJobIngested(detail)
    clearForm()
    const msg = `${actionText}（岗位 #${job.job_id} · ${platText}），可继续粘贴下一个`
    successNotice.value = msg
    ElMessage.success(msg)
    return
  }

  // save_and_screen: notify after review batch is created so ScreeningView takes over the new batch immediately
  try {
    const cfg = await reviewConfig()
    if (cfg.mode === 'disabled') {
      emit('ingested', detail)
      notifyManualJobIngested(detail)
      clearForm()
      modelWarning.value = `${actionText}（岗位 #${job.job_id} · ${platText}），但模型尚未就绪，请前往「设置 → 连接与模型」配置 API Key 后再精筛。`
      ElMessage.warning(`岗位 #${job.job_id} 已保存入库，模型尚未就绪`)
      return
    }
    const prefs = readScreeningPrefs()
    const batchMode = cfg.mode === 'production' ? 'production' : 'fake'
    const batch = await createReviewBatch({
      mode: batchMode,
      job_ids: [job.job_id],
      reasoning_effort: prefs.reasoningEffort,
      auto_generate_greetings: prefs.autoGenerateGreetings,
    })
    void runReviewBatch(batch.id).catch(err => {
      ElMessage.warning(
        resolveManualIngestError(err, `岗位 #${job.job_id} 已入库，但精筛启动失败，请前往筛选页重试`),
      )
    })
    emit('ingested', detail)
    notifyManualJobIngested({ ...detail, batch })
    clearForm()
    ElMessage.success(`${actionText}（岗位 #${job.job_id} · ${platText}），已启动精筛`)
    emit('update:modelValue', false)
    void router.push('/screening')
  } catch (err) {
    emit('ingested', detail)
    notifyManualJobIngested(detail)
    clearForm()
    modelWarning.value = `${actionText}（岗位 #${job.job_id} · ${platText}），但未能自动启动精筛：${resolveManualIngestError(err, '请前往「模型筛选」手动发起')}`
    ElMessage.warning(`岗位 #${job.job_id} 已保存入库，暂未启动精筛`)
  }
}

async function submit(intent: SubmitIntent) {
  if (submitting.value) return
  resetMessages()
  if (!validateInputs()) return
  submitting.value = true
  try {
    const resp = await createManualJob(buildPayload('detect'))
    if (resp.status === 'duplicate') {
      const duplicates = resp.duplicates?.length ? resp.duplicates : [resp.job]
      conflict.value = {
        matchType: resp.match_type === 'exact_url' ? 'exact_url' : 'jd_fingerprint',
        duplicates,
        selectedJobId: duplicates[0]?.job_id ?? resp.job.job_id,
        intent,
      }
      return
    }
    await finishIngest(resp, intent)
  } catch (err) {
    error.value = resolveManualIngestError(err, '岗位保存失败，请检查内容后重试。')
  } finally {
    submitting.value = false
  }
}

async function resolveConflict(action: 'reuse' | 'update_detail' | 'force_create') {
  const active = conflict.value
  if (!active || submitting.value) return
  if (action === 'force_create' && active.matchType === 'exact_url') {
    return
  }
  resetMessages()
  submitting.value = true
  try {
    const targetJobId = action === 'force_create' ? undefined : active.selectedJobId
    const resp = await createManualJob(buildPayload(action, targetJobId))
    if (resp.status === 'duplicate') {
      const duplicates = resp.duplicates?.length ? resp.duplicates : [resp.job]
      conflict.value = {
        ...active,
        matchType: resp.match_type === 'exact_url' ? 'exact_url' : 'jd_fingerprint',
        duplicates,
        selectedJobId: duplicates[0]?.job_id ?? resp.job.job_id,
      }
      return
    }
    const intent = active.intent
    conflict.value = null
    await finishIngest(resp, intent)
  } catch (err) {
    error.value = resolveManualIngestError(err, '冲突处理失败，请重试。')
  } finally {
    submitting.value = false
  }
}

function closeDialog() {
  emit('update:modelValue', false)
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="粘贴岗位 JD（任意平台通用入库）"
    width="min(720px, 94vw)"
    class="manual-paste-dialog"
    @update:model-value="value => emit('update:modelValue', Boolean(value))"
  >
    <div class="paste-body">
      <el-alert
        v-if="error"
        type="error"
        :closable="false"
        :title="error"
      />
      <el-alert
        v-if="successNotice"
        type="success"
        :closable="false"
        :title="successNotice"
      />
      <el-alert
        v-if="modelWarning"
        type="warning"
        :closable="false"
        :title="modelWarning"
      />

      <div v-if="conflict" class="conflict-panel" role="region" aria-label="重复岗位处理">
        <el-alert
          :type="conflict.matchType === 'exact_url' ? 'warning' : 'info'"
          :closable="false"
          :title="conflict.matchType === 'exact_url'
            ? '检测到相同原帖链接的已有岗位'
            : '检测到高度相似或疑似重复的岗位'"
        />
        <p class="conflict-hint">
          {{ conflict.matchType === 'exact_url'
            ? '相同原帖链接不允许重复新建，请选择复用已有岗位或用新内容更新详情（保留已有精筛/简历/备注）。'
            : '请确认下方命中岗位，可选择复用、更新详情或仍作为新岗位保存。' }}
        </p>
        <div class="duplicate-list">
          <label
            v-for="dup in conflict.duplicates"
            :key="dup.job_id"
            class="duplicate-item"
            :class="{ selected: conflict.selectedJobId === dup.job_id }"
          >
            <input
              type="radio"
              name="duplicate-target-job"
              :value="dup.job_id"
              :checked="conflict.selectedJobId === dup.job_id"
              @change="conflict && (conflict.selectedJobId = dup.job_id)"
            />
            <div class="duplicate-meta">
              <div class="duplicate-head">
                <strong>{{ dup.title }}</strong>
                <el-tag size="small" type="info">{{ platformLabel(dup.platform) }}</el-tag>
                <span class="dup-id tabular-nums">#{{ dup.job_id }}</span>
              </div>
              <p class="duplicate-sub">
                {{ dup.company }}
                <template v-if="dup.city"> · {{ dup.city }}</template>
                <template v-if="dup.salary"> · {{ dup.salary }}</template>
                <template v-if="dup.updated_at"> · 更新于 {{ formatDateTime(dup.updated_at) }}</template>
              </p>
            </div>
          </label>
        </div>
        <div class="conflict-actions">
          <el-button
            type="primary"
            :loading="submitting"
            @click="resolveConflict('reuse')"
          >
            复用已有岗位
          </el-button>
          <el-button
            type="primary"
            plain
            :loading="submitting"
            @click="resolveConflict('update_detail')"
          >
            用新内容更新详情（保留已有精筛/简历/备注）
          </el-button>
          <el-button
            v-if="conflict.matchType === 'jd_fingerprint'"
            :loading="submitting"
            @click="resolveConflict('force_create')"
          >
            仍作为新岗位保存
          </el-button>
          <el-button :disabled="submitting" @click="conflict = null">
            返回修改
          </el-button>
        </div>
      </div>

      <template v-else>
        <div class="field-group">
          <label class="field-label" for="manual-jd-textarea">
            <span>岗位 JD 正文 <em class="required-mark">*</em></span>
            <span class="char-counter tabular-nums">{{ trimmedJdLength }} / 50000 字</span>
          </label>
          <el-input
            id="manual-jd-textarea"
            v-model="jdText"
            type="textarea"
            :rows="9"
            maxlength="50000"
            placeholder="请直接粘贴完整岗位职责与任职要求（支持 BOSS、猎聘、智联、前程无忧、拉勾、脉脉、官网或微信内推）"
          />
        </div>

        <div class="field-group">
          <div class="field-label">
            <label for="manual-source-url">原帖链接（选填）</label>
            <el-tag
              v-if="inferredPlatformLabel"
              size="small"
              type="success"
              class="platform-tag"
            >
              自动识别：{{ inferredPlatformLabel }}
            </el-tag>
          </div>
          <el-input
            id="manual-source-url"
            v-model="sourceUrl"
            clearable
            placeholder="https://...（粘贴原帖 URL 可自动识别来源平台并做精确防重）"
          />
          <p v-if="urlValidationError" class="field-error">{{ urlValidationError }}</p>
        </div>

        <div class="optional-meta-section">
          <button
            type="button"
            class="collapse-toggle"
            :aria-expanded="metaExpanded"
            @click="metaExpanded = !metaExpanded"
          >
            {{ metaExpanded ? '▾ 收起手动填写公司与岗位名（选填）' : '▸ 手动填写公司与岗位名（选填）' }}
          </button>
          <div v-if="metaExpanded" class="meta-grid">
            <p class="meta-hint">不填时系统将在精筛时自动从 JD 文本识别并回填公司与岗位名称。</p>
            <div class="meta-fields">
              <label class="meta-field">
                <span>公司名</span>
                <el-input v-model="company" maxlength="200" placeholder="选填，例如：某科技有限公司" />
              </label>
              <label class="meta-field">
                <span>岗位名</span>
                <el-input v-model="title" maxlength="200" placeholder="选填，例如：Python 后端工程师" />
              </label>
              <label class="meta-field">
                <span>城市</span>
                <el-input v-model="city" maxlength="80" placeholder="选填，例如：杭州" />
              </label>
              <label class="meta-field">
                <span>薪资</span>
                <el-input v-model="salary" maxlength="80" placeholder="选填，例如：20-35K" />
              </label>
            </div>
          </div>
        </div>
      </template>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <el-button :disabled="submitting" @click="closeDialog">关闭</el-button>
        <template v-if="!conflict">
          <el-button
            :loading="submitting"
            @click="submit('save_only')"
          >
            先存待筛（继续贴下一个）
          </el-button>
          <el-button
            type="primary"
            :loading="submitting"
            @click="submit('save_and_screen')"
          >
            保存并立即精筛
          </el-button>
        </template>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.paste-body {
  display: grid;
  gap: 14px;
}

.field-group {
  display: grid;
  gap: 6px;
}

.field-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
}

.required-mark {
  color: #dc2626;
  font-style: normal;
}

.char-counter {
  font-size: 12px;
  font-weight: 400;
  color: #64748b;
}

.field-error {
  margin: 0;
  font-size: 12px;
  color: #dc2626;
}

.optional-meta-section {
  display: grid;
  gap: 10px;
}

.collapse-toggle {
  justify-self: start;
  padding: 4px 0;
  border: none;
  background: transparent;
  color: #2563eb;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.collapse-toggle:hover {
  text-decoration: underline;
}

.meta-grid {
  display: grid;
  gap: 10px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.meta-hint {
  margin: 0;
  font-size: 12px;
  color: #64748b;
}

.meta-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 12px;
}

.meta-field {
  display: grid;
  gap: 4px;
  font-size: 12px;
  color: #475569;
}

.conflict-panel {
  display: grid;
  gap: 12px;
}

.conflict-hint {
  margin: 0;
  font-size: 13px;
  color: #475569;
  line-height: 1.5;
}

.duplicate-list {
  display: grid;
  gap: 8px;
}

.duplicate-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
  cursor: pointer;
}

.duplicate-item.selected {
  border-color: #2563eb;
  background: #f0f6ff;
}

.duplicate-meta {
  display: grid;
  gap: 4px;
  flex: 1;
  min-width: 0;
}

.duplicate-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 14px;
  color: #0f172a;
}

.dup-id {
  font-size: 12px;
  color: #64748b;
}

.duplicate-sub {
  margin: 0;
  font-size: 12px;
  color: #64748b;
}

.conflict-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.conflict-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.dialog-footer {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 10px;
}

.dialog-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}
</style>
