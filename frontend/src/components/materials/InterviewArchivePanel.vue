<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  ElAlert,
  ElButton,
  ElEmpty,
  ElInput,
  ElMessage,
  ElOption,
  ElPopconfirm,
  ElSelect,
  ElTag,
} from 'element-plus'
import {
  createInterviewRecord,
  deleteInterviewRecord,
  extractInterviewGaps,
  interviewRecords,
  interviewResumes,
  updateInterviewRecord,
} from '../../api/materials'
import { formatDateTime, resolveMaterialApiError } from '../../utils/labels'
import type { InterviewOptions, InterviewRecord, InterviewResumeOption } from '../../types/materials'

const ROUND_PRESETS = ['技术一面', '技术二面', 'HR面', '终面'] as const

const props = defineProps<{
  jobId: number
  open?: boolean
  refreshKey?: number
}>()

const emit = defineEmits<{
  updated: []
  'go-mock-interview': []
}>()

const loading = ref(false)
const saving = ref(false)
const extracting = ref(false)
const deletingId = ref<number | null>(null)
const error = ref('')
const extractFeedback = ref('')
const extractFeedbackType = ref<'success' | 'info' | 'warning'>('info')

const records = ref<InterviewRecord[]>([])
const aggregatedGaps = ref<string[]>([])
const resumeOptions = ref<InterviewOptions | null>(null)
const expandedRecordIds = ref<number[]>([])

const formOpen = ref(false)
const editingId = ref<number | null>(null)
const manualGapInput = ref('')

const form = reactive({
  round_name: '',
  interview_at: '',
  resume_version_id: '',
  notes_text: '',
  external_debrief_text: '',
  exposed_gaps: [] as string[],
})

let generation = 0

function normalizeGapKey(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[\s,.;:!?()（）【】[\]/／\-—–_、，。；：！？'"`“”‘’]+/g, '')
}

function formatResumeLabel(item: InterviewResumeOption, index: number): string {
  const total = resumeOptions.value?.resumes.length ?? 0
  const versionTag = index === 0 ? '定制简历（最新）' : `历史定制简历 #${Math.max(1, total - index)}`
  const timeText = formatDateTime(item.created_at)
  const noteText = item.send_note || (item.has_manual_apply_record ? '已标记手动投递' : '')
  return [versionTag, timeText, noteText].filter(Boolean).join(' · ')
}

const resumeLabelMap = computed(() => {
  const map = new Map<string, string>()
  const list = resumeOptions.value?.resumes ?? []
  list.forEach((item, index) => {
    map.set(item.resume_version_id, formatResumeLabel(item, index))
  })
  return map
})

const hasOrphanSelectedResume = computed(() => {
  const current = form.resume_version_id.trim()
  return Boolean(current && !resumeLabelMap.value.has(current))
})

function recordResumeLabel(resumeVersionId: string | null): string {
  if (!resumeVersionId) return '未指定 / 事实母版'
  return resumeLabelMap.value.get(resumeVersionId) ?? `历史简历版本（${resumeVersionId.slice(0, 12)}）`
}

function isExpanded(recordId: number): boolean {
  return expandedRecordIds.value.includes(recordId)
}

function toggleExpanded(recordId: number) {
  if (isExpanded(recordId)) {
    expandedRecordIds.value = expandedRecordIds.value.filter(id => id !== recordId)
  } else {
    expandedRecordIds.value = [...expandedRecordIds.value, recordId]
  }
}

function resetForm() {
  editingId.value = null
  form.round_name = ''
  form.interview_at = ''
  form.resume_version_id = ''
  form.notes_text = ''
  form.external_debrief_text = ''
  form.exposed_gaps = []
  manualGapInput.value = ''
  extractFeedback.value = ''
  error.value = ''
}

function openCreateForm() {
  resetForm()
  const preferred = resumeOptions.value?.preferred_resume_version_id
  if (preferred && preferred !== '__facts_master__') {
    form.resume_version_id = preferred
  }
  formOpen.value = true
}

function openEditForm(record: InterviewRecord) {
  resetForm()
  editingId.value = record.id
  form.round_name = record.round_name
  form.interview_at = record.interview_at ?? ''
  form.resume_version_id = record.resume_version_id ?? ''
  form.notes_text = record.notes_text
  form.external_debrief_text = record.external_debrief_text
  form.exposed_gaps = [...record.exposed_gaps]
  formOpen.value = true
}

function cancelForm() {
  formOpen.value = false
  resetForm()
}

function mergeGaps(incoming: string[]): { total: number; added: number } {
  const existingKeys = new Set(form.exposed_gaps.map(normalizeGapKey).filter(Boolean))
  let added = 0
  for (const raw of incoming) {
    const cleaned = raw.trim()
    if (!cleaned) continue
    const key = normalizeGapKey(cleaned)
    if (!key || existingKeys.has(key)) continue
    existingKeys.add(key)
    form.exposed_gaps.push(cleaned)
    added += 1
  }
  return { total: incoming.length, added }
}

function addManualGap() {
  const cleaned = manualGapInput.value.trim()
  if (!cleaned) return
  const { added } = mergeGaps([cleaned])
  if (added === 0) {
    ElMessage.info('该短板已在列表中，无需重复添加')
  }
  manualGapInput.value = ''
}

function removeGap(index: number) {
  form.exposed_gaps.splice(index, 1)
}

async function handleExtractGaps() {
  if (extracting.value) return
  const text = form.external_debrief_text.trim()
  if (!text) {
    extractFeedbackType.value = 'warning'
    extractFeedback.value = '请先粘贴外置 AI 复盘全文，再点击一键提取短板。'
    return
  }
  const mine = generation
  const targetJobId = props.jobId
  extracting.value = true
  error.value = ''
  extractFeedback.value = ''
  try {
    const resp = await extractInterviewGaps(targetJobId, text)
    if (mine !== generation || props.jobId !== targetJobId) return
    const extracted = resp.exposed_gaps ?? []
    if (!extracted.length) {
      extractFeedbackType.value = 'info'
      extractFeedback.value = '未从复盘文本中识别到明显短板条目，你也可以在下方手动补充。'
      return
    }
    const { added } = mergeGaps(extracted)
    extractFeedbackType.value = 'success'
    extractFeedback.value =
      added > 0
        ? `已提取 ${extracted.length} 条短板，其中新增 ${added} 条合并到下方列表（未清空你已添加的条目）。`
        : `已提取 ${extracted.length} 条短板，均已在下方列表中，未重复添加。`
  } catch (err) {
    if (mine !== generation || props.jobId !== targetJobId) return
    error.value = resolveMaterialApiError(err, '提取暴露短板失败')
  } finally {
    if (mine === generation && props.jobId === targetJobId) {
      extracting.value = false
    }
  }
}

async function load() {
  const mine = ++generation
  loading.value = true
  error.value = ''
  try {
    const [listResp, resumesResp] = await Promise.all([
      interviewRecords(props.jobId),
      interviewResumes(props.jobId).catch(() => null),
    ])
    if (mine !== generation) return
    records.value = listResp.items ?? []
    aggregatedGaps.value = listResp.aggregated_exposed_gaps ?? []
    resumeOptions.value = resumesResp
  } catch (err) {
    if (mine === generation) {
      error.value = resolveMaterialApiError(err, '面试档案读取失败')
    }
  } finally {
    if (mine === generation) {
      loading.value = false
    }
  }
}

async function submitForm() {
  if (saving.value) return
  const roundName = form.round_name.trim()
  if (!roundName) {
    error.value = '请填写面试轮次名称（如技术一面、HR面）。'
    return
  }
  saving.value = true
  error.value = ''
  const payload = {
    round_name: roundName,
    interview_at: form.interview_at.trim() || null,
    resume_version_id: form.resume_version_id.trim() || null,
    notes_text: form.notes_text,
    external_debrief_text: form.external_debrief_text,
    exposed_gaps: [...form.exposed_gaps],
  }
  try {
    if (editingId.value !== null) {
      await updateInterviewRecord(props.jobId, editingId.value, payload)
      ElMessage.success('面试记录已更新')
    } else {
      await createInterviewRecord(props.jobId, payload)
      ElMessage.success('面试记录已保存')
    }
    formOpen.value = false
    resetForm()
    await load()
    emit('updated')
  } catch (err) {
    error.value = resolveMaterialApiError(err, '面试记录保存失败')
  } finally {
    saving.value = false
  }
}

async function handleDelete(recordId: number) {
  if (deletingId.value !== null) return
  deletingId.value = recordId
  error.value = ''
  try {
    await deleteInterviewRecord(props.jobId, recordId)
    if (editingId.value === recordId) {
      cancelForm()
    }
    ElMessage.success('面试记录已删除')
    await load()
    emit('updated')
  } catch (err) {
    error.value = resolveMaterialApiError(err, '面试记录删除失败')
  } finally {
    deletingId.value = null
  }
}

watch(
  () => props.jobId,
  () => {
    generation += 1
    extracting.value = false
    formOpen.value = false
    resetForm()
    expandedRecordIds.value = []
    if (props.open !== false) {
      void load()
    }
  },
)

onBeforeUnmount(() => {
  generation += 1
})

watch(
  [() => props.open, () => props.refreshKey],
  ([open, key], [wasOpen, prevKey]) => {
    if ((open === true && wasOpen !== true) || (key !== prevKey && props.open !== false)) {
      void load()
    }
  },
)

onMounted(() => {
  if (props.open !== false) {
    void load()
  }
})
</script>

<template>
  <div class="archive-panel">
    <div class="archive-head">
      <div class="archive-head-title">
        <strong>面试档案（共 {{ records.length }} 轮）</strong>
        <span class="archive-head-sub">留存各轮问答要点、外置 AI 复盘与暴露短板，供下一轮模拟面试按需定向追问。</span>
      </div>
      <div class="archive-head-actions">
        <el-button size="small" :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" size="small" @click="openCreateForm">新增面试轮次</el-button>
      </div>
    </div>

    <el-alert v-if="error" type="error" :closable="false" :title="error" />

    <div v-if="aggregatedGaps.length" class="aggregated-gaps-bar">
      <div class="aggregated-gaps-head">
        <strong>本岗累计暴露短板（共 {{ aggregatedGaps.length }} 项）</strong>
        <el-button size="small" type="primary" plain @click="emit('go-mock-interview')">
          去模拟面试定向练习 →
        </el-button>
      </div>
      <span class="aggregated-gaps-hint">切回「模拟面试」页签已默认勾选附带本清单进行定向追问</span>
      <div class="gap-tag-list">
        <el-tag
          v-for="(gap, idx) in aggregatedGaps"
          :key="`agg-gap-${idx}`"
          type="warning"
          effect="light"
          size="small"
        >
          {{ gap }}
        </el-tag>
      </div>
    </div>

    <div v-if="formOpen" class="archive-form-card">
      <div class="form-header">
        <strong>{{ editingId !== null ? '编辑面试记录' : '新增面试轮次' }}</strong>
        <div class="round-presets">
          <span class="preset-label">快捷填入：</span>
          <el-button
            v-for="preset in ROUND_PRESETS"
            :key="preset"
            size="small"
            plain
            @click="form.round_name = preset"
          >
            {{ preset }}
          </el-button>
        </div>
      </div>

      <div class="form-row-two">
        <label class="field-group">
          <span>轮次名称 <em>*</em></span>
          <el-input
            v-model="form.round_name"
            maxlength="100"
            placeholder="例如：技术一面 / 业务主管面 / HR面"
          />
        </label>
        <label class="field-group">
          <span>面试时间（选填）</span>
          <el-input
            v-model="form.interview_at"
            maxlength="64"
            placeholder="例如：2026-12-26 14:30"
          />
        </label>
      </div>

      <label class="field-group">
        <span>对应简历版本（选填）</span>
        <el-select v-model="form.resume_version_id" placeholder="未指定 / 事实母版">
          <el-option value="" label="未指定 / 事实母版" />
          <el-option
            v-for="(item, index) in resumeOptions?.resumes ?? []"
            :key="item.resume_version_id"
            :value="item.resume_version_id"
            :label="formatResumeLabel(item, index)"
          />
          <el-option
            v-if="hasOrphanSelectedResume"
            :value="form.resume_version_id"
            :label="recordResumeLabel(form.resume_version_id)"
          />
        </el-select>
      </label>

      <label class="field-group">
        <span>面试记录 / 问答要点</span>
        <el-input
          v-model="form.notes_text"
          type="textarea"
          :rows="4"
          maxlength="20000"
          placeholder="记录本轮面试官问到的核心问题、卡壳处、业务背景或你的复盘笔记…"
        />
      </label>

      <div class="field-group">
        <div class="debrief-label-row">
          <span>外置 AI 复盘全文</span>
          <el-button
            size="small"
            type="primary"
            plain
            :loading="extracting"
            @click="handleExtractGaps"
          >
            一键提取短板
          </el-button>
        </div>
        <el-input
          v-model="form.external_debrief_text"
          type="textarea"
          :rows="5"
          maxlength="50000"
          placeholder="把外部 AI 输出的面试复盘粘贴到这里，点击「一键提取短板」可本地 0 Token 提取短板清单…"
        />
        <el-alert
          v-if="extractFeedback"
          :type="extractFeedbackType"
          :closable="false"
          :title="extractFeedback"
        />
      </div>

      <div class="field-group">
        <span>本轮暴露短板（{{ form.exposed_gaps.length }} 项）</span>
        <div v-if="form.exposed_gaps.length" class="gap-tag-list">
          <el-tag
            v-for="(gap, index) in form.exposed_gaps"
            :key="`edit-gap-${index}-${gap}`"
            closable
            type="warning"
            @close="removeGap(index)"
          >
            {{ gap }}
          </el-tag>
        </div>
        <p v-else class="empty-gaps-hint">暂无短板标签，可从上方复盘一键提取，或在下方手动添加。</p>
        <div class="manual-gap-row">
          <el-input
            v-model="manualGapInput"
            maxlength="200"
            placeholder="输入单条短板，例如：高并发场景下的缓存穿透方案回答不够具体"
            @keyup.enter="addManualGap"
          />
          <el-button size="small" @click="addManualGap">添加短板</el-button>
        </div>
      </div>

      <div class="form-footer">
        <el-button size="small" :disabled="saving" @click="cancelForm">取消</el-button>
        <el-button size="small" type="primary" :loading="saving" @click="submitForm">
          {{ editingId !== null ? '保存修改' : '保存记录' }}
        </el-button>
      </div>
    </div>

    <el-empty
      v-if="!loading && !records.length && !formOpen"
      description="暂无面试记录，点击「新增面试轮次」留存面经与外置 AI 复盘"
      :image-size="64"
    />

    <div v-else-if="records.length" class="record-list">
      <article v-for="record in records" :key="record.id" class="record-card">
        <div class="record-top">
          <div class="record-title-group">
            <strong class="record-round">{{ record.round_name }}</strong>
            <el-tag v-if="record.interview_at" size="small" type="info" effect="plain">
              面试时间：{{ record.interview_at }}
            </el-tag>
            <el-tag size="small" effect="plain">
              {{ recordResumeLabel(record.resume_version_id) }}
            </el-tag>
          </div>
          <div class="record-actions">
            <el-button size="small" @click="openEditForm(record)">编辑</el-button>
            <el-popconfirm
              confirm-button-text="确认删除"
              cancel-button-text="取消"
              title="确定删除这条面试记录？删除后不可恢复。"
              @confirm="handleDelete(record.id)"
            >
              <template #reference>
                <el-button
                  size="small"
                  type="danger"
                  plain
                  :loading="deletingId === record.id"
                >
                  删除
                </el-button>
              </template>
            </el-popconfirm>
          </div>
        </div>

        <div v-if="record.exposed_gaps.length" class="record-gaps">
          <span class="record-section-label">暴露短板：</span>
          <div class="gap-tag-list">
            <el-tag
              v-for="(gap, idx) in record.exposed_gaps"
              :key="`rec-${record.id}-gap-${idx}`"
              size="small"
              type="warning"
              effect="light"
            >
              {{ gap }}
            </el-tag>
          </div>
        </div>

        <div v-if="record.notes_text" class="record-text-block">
          <span class="record-section-label">面试记录</span>
          <p class="record-text" :class="{ clamped: !isExpanded(record.id) }">{{ record.notes_text }}</p>
        </div>

        <div v-if="record.external_debrief_text" class="record-text-block">
          <span class="record-section-label">外置 AI 复盘</span>
          <p class="record-text" :class="{ clamped: !isExpanded(record.id) }">{{ record.external_debrief_text }}</p>
        </div>

        <div class="record-meta-row">
          <span class="record-time tabular-nums">记录于 {{ formatDateTime(record.updated_at || record.created_at) }}</span>
          <el-button
            v-if="record.notes_text.length > 140 || record.external_debrief_text.length > 140"
            size="small"
            link
            type="primary"
            @click="toggleExpanded(record.id)"
          >
            {{ isExpanded(record.id) ? '收起全文' : '展开全文' }}
          </el-button>
        </div>
      </article>
    </div>
  </div>
</template>

<style scoped>
.archive-panel {
  display: grid;
  gap: 14px;
}

.archive-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.archive-head-title {
  display: grid;
  gap: 4px;
}

.archive-head-title strong {
  font-size: 15px;
  color: #17233d;
}

.archive-head-sub {
  font-size: 12px;
  color: #64748b;
}

.archive-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.aggregated-gaps-bar {
  display: grid;
  gap: 8px;
  padding: 12px 14px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 8px;
}

.aggregated-gaps-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.aggregated-gaps-head strong {
  font-size: 13px;
  color: #92400e;
}

.aggregated-gaps-hint {
  font-size: 12px;
  color: #b45309;
}

.archive-form-card {
  display: grid;
  gap: 12px;
  padding: 14px 16px;
  background: #f8fafd;
  border: 1px solid #dbe7fb;
  border-radius: 10px;
}

.form-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.round-presets {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.round-presets :deep(.el-button + .el-button) {
  margin-left: 0;
}

.preset-label {
  font-size: 12px;
  color: #64748b;
}

.form-row-two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.field-group {
  display: grid;
  gap: 6px;
  font-size: 13px;
  color: #334155;
}

.field-group em {
  color: #dc2626;
  font-style: normal;
}

.debrief-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.gap-tag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.empty-gaps-hint {
  margin: 0;
  font-size: 12px;
  color: #64748b;
}

.manual-gap-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.form-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.record-list {
  display: grid;
  gap: 12px;
}

.record-card {
  display: grid;
  gap: 10px;
  padding: 14px 16px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 10px;
}

.record-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.record-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.record-round {
  font-size: 15px;
  color: #17233d;
}

.record-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.record-gaps,
.record-text-block {
  display: grid;
  gap: 4px;
}

.record-section-label {
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.record-text {
  margin: 0;
  padding: 8px 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.55;
  color: #334155;
  white-space: pre-wrap;
  word-break: break-word;
}

.record-text.clamped {
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.record-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.record-time {
  font-size: 12px;
  color: #64748b;
}

@media (max-width: 640px) {
  .form-row-two {
    grid-template-columns: 1fr;
  }
}
</style>
