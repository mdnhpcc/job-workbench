<script setup lang="ts">
import { computed, defineComponent, h, nextTick, onMounted, ref, watch } from 'vue'
import {
  ElAlert,
  ElButton,
  ElCheckbox,
  ElCollapse,
  ElCollapseItem,
  ElInput,
  ElOption,
  ElSelect,
} from 'element-plus'
import { interviewResumes, prepareInterview } from '../../api/materials'
import { formatDateTime, resolveMaterialApiError } from '../../utils/labels'
import type {
  InterviewDuration,
  InterviewFollowup,
  InterviewMode,
  InterviewOptions,
  InterviewResult,
  InterviewResumeOption,
  InterviewRound,
} from '../../types/materials'

const CollapseWrapper = defineComponent({
  props: {
    embedded: Boolean,
    title: { type: String, required: true },
  },
  setup(wrapperProps, { slots }) {
    return () =>
      wrapperProps.embedded
        ? slots.default?.()
        : h(ElCollapse, null, () => h(ElCollapseItem, { title: wrapperProps.title }, () => slots.default?.()))
  },
})

const props = defineProps<{ jobId: number; embedded?: boolean; open?: boolean; refreshKey?: number }>()

const options = ref<InterviewOptions | null>(null)
const resumeId = ref('')
const round = ref<InterviewRound>('round1')
const mode = ref<InterviewMode>('simulation')
const followup = ref<InterviewFollowup>('intensive')
const duration = ref<InterviewDuration>(30)
const extraContext = ref('')
const includeJobNote = ref(false)
const includeJdHardGaps = ref(false)
const includePastExposedGaps = ref(false)
const result = ref<InterviewResult | null>(null)
const previewExpanded = ref<string[]>([])
const error = ref('')
const copyMessage = ref('')
const busy = ref(false)
let generation = 0

const factsFallbackId = computed(() => options.value?.facts_fallback_id || '__facts_master__')
const interviewCharCount = computed(
  () => result.value?.interview_char_count ?? result.value?.interview_text.length ?? 0,
)
const debriefCharCount = computed(
  () => result.value?.debrief_char_count ?? result.value?.debrief_text.length ?? 0,
)
const canSelectResume = computed(() =>
  Boolean(options.value?.resumes.length || options.value?.facts_fallback_available),
)
const jdHardGapPreview = computed(() => {
  const gaps = options.value?.jd_hard_gaps ?? []
  if (!gaps.length) return ''
  const joined = gaps.join('；')
  const truncated = joined.length > 100 ? `${joined.slice(0, 100)}…` : joined
  return `（共 ${gaps.length} 项：${truncated}）`
})
const pastExposedGapPreview = computed(() => {
  const gaps = options.value?.past_exposed_gaps ?? []
  if (!gaps.length) return ''
  const joined = gaps.join('；')
  const truncated = joined.length > 100 ? `${joined.slice(0, 100)}…` : joined
  return `（${truncated}）`
})
const isFactsMasterSelected = computed(() =>
  Boolean(options.value?.facts_fallback_available && resumeId.value === factsFallbackId.value),
)
const selectedResumeSendNote = computed(() => {
  if (!resumeId.value) return ''
  if (isFactsMasterSelected.value) {
    return '当前使用候选人真实事实母版（未经过定制简历筛选与排版）。'
  }
  const matched = options.value?.resumes.find(item => item.resume_version_id === resumeId.value)
  if (!matched) return ''
  if (matched.send_note) return matched.send_note
  if (matched.has_manual_apply_record) return '已标记手动投递（绑定此定制简历版本）'
  return ''
})

function formatResumeOptionLabel(item: InterviewResumeOption, index: number): string {
  const total = options.value?.resumes.length ?? 0
  const versionTag = index === 0 ? '定制简历（最新）' : `历史定制简历 #${Math.max(1, total - index)}`
  const timeText = formatDateTime(item.created_at)
  const noteText = item.send_note || (item.has_manual_apply_record ? '已标记手动投递' : '')
  return [versionTag, timeText, noteText].filter(Boolean).join(' · ')
}

function invalidate() {
  generation++
  result.value = null
  previewExpanded.value = []
  copyMessage.value = ''
  error.value = ''
  busy.value = false
}

async function load() {
  invalidate()
  options.value = null
  resumeId.value = ''
  await nextTick()
  const mine = generation
  try {
    const value = await interviewResumes(props.jobId)
    if (mine !== generation) return
    options.value = value
    resumeId.value =
      value.preferred_resume_version_id ??
      (value.facts_fallback_available ? (value.facts_fallback_id || '__facts_master__') : '')
    if (!value.has_job_note) {
      includeJobNote.value = false
    }
    if (!value.has_jd_hard_gaps || !value.jd_hard_gaps?.length) {
      includeJdHardGaps.value = false
    }
    if (!value.has_past_exposed_gaps || !value.past_exposed_gaps?.length) {
      includePastExposedGaps.value = false
    } else {
      includePastExposedGaps.value = true
    }
  } catch (value) {
    if (mine === generation) {
      error.value = resolveMaterialApiError(value, '简历版本读取失败')
    }
  }
}

async function prepare() {
  invalidate()
  if (!resumeId.value) return
  const mine = generation
  busy.value = true
  try {
    const value = await prepareInterview(props.jobId, {
      resume_version_id: resumeId.value,
      interview_round: round.value,
      interview_mode: mode.value,
      followup_style: followup.value,
      duration_minutes: duration.value,
      extra_context: extraContext.value,
      include_job_note: includeJobNote.value,
      include_jd_hard_gaps: includeJdHardGaps.value,
      include_past_exposed_gaps: includePastExposedGaps.value,
    })
    if (mine === generation) {
      result.value = value
    }
  } catch (value) {
    if (mine === generation) {
      error.value = resolveMaterialApiError(value, '面试文本准备失败')
    }
  } finally {
    if (mine === generation) {
      busy.value = false
    }
  }
}

async function copy(kind: 'interview' | 'debrief') {
  const value = result.value
  if (!value) return
  const text = kind === 'interview' ? value.interview_text : value.debrief_text
  try {
    await navigator.clipboard.writeText(text)
    if (result.value === value) {
      copyMessage.value = kind === 'interview' ? '已复制面试文本' : '已复制复盘文本'
    }
  } catch {
    if (result.value === value) {
      copyMessage.value = '复制失败，请检查浏览器剪贴板权限后重试。'
    }
  }
}

watch(
  () => props.jobId,
  () => {
    extraContext.value = ''
    includeJobNote.value = false
    includeJdHardGaps.value = false
    includePastExposedGaps.value = false
    load()
  },
  { flush: 'sync' },
)
watch(
  [resumeId, round, mode, followup, duration, extraContext, includeJobNote, includeJdHardGaps, includePastExposedGaps],
  invalidate,
  { flush: 'sync' },
)
watch(
  [() => props.open, () => props.refreshKey],
  ([open, key], [wasOpen, prevKey]) => {
    if ((open === true && wasOpen !== true) || (key !== prevKey && props.open !== false)) {
      load()
    }
  },
)
onMounted(() => {
  if (props.open !== false) {
    load()
  }
})
</script>
<template>
  <CollapseWrapper :embedded="embedded" title="模拟面试准备">
    <div class="interview-panel">
      <el-alert
        type="info"
        :closable="false"
        title="只生成两份可复制文本，不会调用模型、启动面试或发送任何消息。"
      />
      <el-alert
        v-if="options?.job_availability && options.job_availability !== 'active'"
        type="info"
        :closable="false"
        title="该岗位当前已暂停或关闭，因处于沟通中/可面试/已拿 Offer 状态，仍支持准备模拟面试。"
      />
      <el-alert v-if="error" type="error" :closable="false" :title="error" />
      <div class="panel-actions">
        <el-button @click="load">刷新简历版本</el-button>
      </div>
      <div class="settings">
        <label class="resume-select-label">
          简历来源 / 版本
          <el-select
            v-model="resumeId"
            placeholder="选择简历版本或事实母版"
            :disabled="!canSelectResume"
          >
            <el-option
              v-for="(item, index) in options?.resumes ?? []"
              :key="item.resume_version_id"
              :value="item.resume_version_id"
              :label="formatResumeOptionLabel(item, index)"
            />
            <el-option
              v-if="options?.facts_fallback_available"
              :value="factsFallbackId"
              label="候选人事实母版（未生成定制简历时兜底）"
            />
          </el-select>
        </label>
        <label>
          面试轮次
          <el-select v-model="round">
            <el-option label="业务/技术一面" value="round1" />
            <el-option label="技术二面/主管面" value="round2" />
            <el-option label="HR 面/综合面" value="hr" />
          </el-select>
        </label>
        <label>
          模式
          <el-select v-model="mode">
            <el-option label="模拟" value="simulation" />
            <el-option label="训练" value="training" />
          </el-select>
        </label>
        <label>
          追问
          <el-select v-model="followup">
            <el-option label="加强追问" value="intensive" />
            <el-option label="标准追问" value="standard" />
          </el-select>
        </label>
        <label>
          时长
          <el-select v-model="duration">
            <el-option label="15 分钟" :value="15" />
            <el-option label="30 分钟" :value="30" />
            <el-option label="45 分钟" :value="45" />
          </el-select>
        </label>
      </div>
      <p v-if="options && !options.resumes.length && !options.facts_fallback_available">
        本岗尚无成功简历版本，请先生成简历。
      </p>
      <p v-else-if="options && !options.resumes.length && options.facts_fallback_available">
        本岗尚无成功定制简历，已默认选用候选人事实母版兜底；也可先生成简历后再面试。
      </p>
      <p v-if="selectedResumeSendNote">{{ selectedResumeSendNote }}</p>
      <label class="extra-context-label">
        补充面试重点（选填）
        <el-input
          v-model="extraContext"
          type="textarea"
          :rows="2"
          maxlength="1000"
          show-word-limit
          placeholder="例如：本轮重点深挖 FastAPI 异步任务调度与 SQLite 并发事务取舍"
        />
      </label>
      <div v-if="options?.has_job_note" class="job-note-row">
        <el-checkbox v-model="includeJobNote">附带本岗备注</el-checkbox>
        <span v-if="options.job_note_preview" class="job-note-preview">
          （{{ options.job_note_preview }}）
        </span>
      </div>
      <div v-if="options?.has_jd_hard_gaps && options.jd_hard_gaps?.length" class="job-note-row">
        <el-checkbox v-model="includeJdHardGaps">附带精筛识别的 JD 硬缺口</el-checkbox>
        <span class="job-note-preview">{{ jdHardGapPreview }}</span>
      </div>
      <div v-if="options?.has_past_exposed_gaps && options.past_exposed_gaps?.length" class="job-note-row">
        <el-checkbox v-model="includePastExposedGaps">
          附带过往面试暴露短板（共 {{ options.past_exposed_gaps.length }} 项）
        </el-checkbox>
        <span class="job-note-preview">{{ pastExposedGapPreview }}</span>
      </div>
      <div>
        <el-button type="primary" :disabled="!resumeId" :loading="busy" @click="prepare">
          准备两份文本
        </el-button>
      </div>
      <template v-if="result">
        <p class="prepared-summary">
          准备完成：已绑定{{ result.resume_source === 'facts_master' ? '候选人事实母版' : '当前定制简历' }}与候选人资料（{{ result.send_note || '标准版' }}）
        </p>
        <p class="char-counts">
          面试文本约 {{ interviewCharCount }} 字
          · 复盘文本约 {{ debriefCharCount }} 字
        </p>
        <div class="copy-actions">
          <el-button @click="copy('interview')">复制面试文本</el-button>
          <el-button @click="copy('debrief')">复制复盘文本</el-button>
        </div>
        <p v-if="copyMessage" role="status">{{ copyMessage }}</p>
        <el-collapse v-model="previewExpanded" class="preview-collapse">
          <el-collapse-item name="preview" title="展开预览两份文本（可选）">
            <div class="preview-section">
              <div class="preview-block">
                <strong>面试主持指令</strong>
                <pre class="preview-body">{{ result.interview_text }}</pre>
              </div>
              <div class="preview-block">
                <strong>复盘与核查指令</strong>
                <pre class="preview-body">{{ result.debrief_text }}</pre>
              </div>
            </div>
          </el-collapse-item>
        </el-collapse>
      </template>
    </div>
  </CollapseWrapper>
</template>
<style scoped>
.interview-panel {
  display: grid;
  gap: 12px;
}

.panel-actions,
.copy-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.settings {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}

.settings label {
  display: grid;
  gap: 4px;
  min-width: 150px;
}

.settings label.resume-select-label {
  min-width: 330px;
}

.extra-context-label {
  display: grid;
  gap: 6px;
}

.job-note-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.job-note-preview {
  color: #65738c;
  font-size: 13px;
  overflow-wrap: anywhere;
}

.interview-panel p {
  margin: 0;
  color: #65738c;
  overflow-wrap: anywhere;
}

.preview-section {
  display: grid;
  gap: 12px;
}

.preview-block {
  display: grid;
  gap: 6px;
}

.preview-body {
  margin: 0;
  padding: 10px 12px;
  background: #f7f9fc;
  border: 1px solid #e4e9f2;
  border-radius: 6px;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.5;
  max-height: 280px;
  overflow-y: auto;
}
</style>
