<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElAlert, ElButton, ElMessage, ElSkeleton, ElTabPane, ElTabs } from 'element-plus'
import FactEditor from '../components/candidate/FactEditor.vue'
import ImportPreviewEditor from '../components/candidate/ImportPreview.vue'
import PreferenceEditor from '../components/candidate/PreferenceEditor.vue'
import SelectionEditor from '../components/candidate/SelectionEditor.vue'
import MasterPreviewDialog from '../components/candidate/MasterPreviewDialog.vue'
import {
  getCurrentProfile,
  previewMasterFacts,
  saveFacts,
  savePreferences,
  saveSelection,
} from '../api/candidates'
import { prunePresentation } from '../components/candidate/keywordBoldModel'
import {
  cloneProfileValue,
  loadProfileAction,
  publishFactsAction,
  publishSelectionAction,
  resolveUnclassifiedAction,
  type RequestTracker,
} from '../components/candidate/profileSaveModel'
import type { ValidationIssue } from '../api/client'
import type {
  ImportPreview,
  ImportResolution,
  UnclassifiedText,
} from '../types/candidate'
import type { ResumeThemeId } from '../types/materials'
import {
  candidateSelectionForFacts,
  emptyFacts,
  emptyPreferences,
  emptySelection,
  newId,
} from '../types/candidate'
import { readSessionState, writeSessionState } from '../utils/viewState'

const CANDIDATES_TAB_KEY = 'jw:view:candidates-tab'
const VALID_CANDIDATE_TABS = new Set(['facts', 'selection', 'preferences'])

function loadInitialCandidateTab(): string {
  const saved = readSessionState<string>(CANDIDATES_TAB_KEY, 'facts')
  return typeof saved === 'string' && VALID_CANDIDATE_TABS.has(saved) ? saved : 'facts'
}

const loading = ref(true)
const active = ref(loadInitialCandidateTab())

watch(active, value => {
  if (VALID_CANDIDATE_TABS.has(value)) {
    writeSessionState(CANDIDATES_TAB_KEY, value)
  }
})
const facts = ref(emptyFacts())
const preferences = ref(emptyPreferences())
const selection = ref(emptySelection())
const factId = ref<string | null>(null)
const preferenceId = ref<string | null>(null)
const selectionId = ref<string | null>(null)
const selectionSavedConfirmed = ref(false)
const selectionReady = computed(() => Boolean(selectionId.value && selectionSavedConfirmed.value))
const pendingPreview = ref<ImportPreview | null>(null)
const saving = ref(false)
const preferencesSaving = ref(false)
const reviewConfirmed = ref(false)
const photoReading = ref(false)
const masterPreviewOpen = ref(false)
const masterPreviewLoading = ref(false)
const masterPreviewHtml = ref('')
const masterPreviewError = ref('')
const masterPreviewTheme = ref<ResumeThemeId>('classic-blue')
const factSaveError = ref('')
const factSaveIssues = ref<ValidationIssue[]>([])
const selectionSaveError = ref('')
const selectionSaveIssues = ref<ValidationIssue[]>([])
const handledSources = ref<string[]>([])
const resolutions = ref<ImportResolution[]>([])
const requestTracker: RequestTracker = { current: 0 }

const unresolved = computed(() => {
  if (pendingPreview.value?.classification) return []
  return (
    pendingPreview.value?.unclassified.filter(
      item => !handledSources.value.includes(item.source),
    ) ?? []
  )
})

const unresolvedCount = computed(() => unresolved.value.length)

function resolveUnclassified(
  item: UnclassifiedText,
  action: 'map' | 'exclude',
  target: string,
  reason: string,
) {
  resolveUnclassifiedAction(
    {
      pendingPreview,
      handledSources,
      resolutions,
      facts,
      newId,
      notifyWarning: message => {
        ElMessage.warning(message)
      },
    },
    item,
    action,
    target,
    reason,
  )
}

function syncSelectionSavedConfirmed() {
  selectionSavedConfirmed.value = Boolean(
    selectionId.value && selection.value.display_counts_confirmed,
  )
}

async function load() {
  let hadError = false
  await loadProfileAction({
    tracker: requestTracker,
    saving,
    photoReading,
    loading,
    pendingPreview,
    factSaveError,
    factSaveIssues,
    reviewConfirmed,
    handledSources,
    resolutions,
    facts,
    preferences,
    selection,
    factId,
    preferenceId,
    selectionId,
    getCurrentProfile,
    notifyError: message => {
      hadError = true
      ElMessage.error(message)
    },
  })
  if (!hadError && !saving.value && !photoReading.value) {
    syncSelectionSavedConfirmed()
  }
}

function imported(preview: ImportPreview) {
  if (saving.value) return
  ++requestTracker.current
  pendingPreview.value = cloneProfileValue(preview)
  factSaveError.value = ''
  factSaveIssues.value = []
  reviewConfirmed.value = false
  handledSources.value = []
  resolutions.value = []
  facts.value = cloneProfileValue(preview.facts)
  selection.value = candidateSelectionForFacts(facts.value)
  active.value = 'facts'
  ElMessage.info('已载入可编辑预览；请处理未分类文字并统一审核保存。')
}

async function publishFacts() {
  let savedOk = false
  await publishFactsAction({
    saving,
    photoReading,
    pendingPreview,
    reviewConfirmed,
    unresolvedCount,
    facts,
    factId,
    selectionId,
    selection,
    handledSources,
    resolutions,
    factSaveError,
    factSaveIssues,
    saveFacts,
    notifyWarning: message => {
      ElMessage.warning(message)
    },
    notifySuccess: message => {
      savedOk = true
      ElMessage.success(message)
    },
    notifyError: message => {
      ElMessage.error(message)
    },
  })
  if (savedOk && factSaveError.value === '') {
    syncSelectionSavedConfirmed()
  }
}

async function publishPreferences() {
  if (preferencesSaving.value) return
  const minK = preferences.value.salary_min_k ?? null
  const maxK = preferences.value.salary_max_k ?? null
  if (minK !== null && maxK !== null && minK > maxK) {
    ElMessage.error('最低月薪不能高于最高月薪')
    return
  }
  preferencesSaving.value = true
  try {
    const saved = await savePreferences(preferenceId.value, {
      ...cloneProfileValue(preferences.value),
      salary_min_k: minK,
      salary_max_k: maxK,
    })
    preferenceId.value = saved.id
    preferences.value = { ...emptyPreferences(), ...cloneProfileValue(saved.payload) }
    ElMessage.success('求职偏好已独立保存')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    preferencesSaving.value = false
  }
}

async function publishSelection() {
  let savedOk = false
  await publishSelectionAction({
    factId,
    selectionId,
    selection,
    selectionSaveError,
    selectionSaveIssues,
    saveSelection,
    notifyWarning: message => {
      ElMessage.warning(message)
    },
    notifySuccess: message => {
      savedOk = true
      ElMessage.success(message)
    },
    notifyError: message => {
      ElMessage.error(message)
    },
  })
  if (savedOk && selectionSaveError.value === '') {
    syncSelectionSavedConfirmed()
  }
}

async function loadMasterPreview(themeId?: ResumeThemeId) {
  prunePresentation(facts.value)
  masterPreviewLoading.value = true
  masterPreviewError.value = ''
  try {
    const res = await previewMasterFacts(cloneProfileValue(facts.value), themeId)
    masterPreviewHtml.value = res.html
    if (res.theme_id) {
      masterPreviewTheme.value = res.theme_id
    } else if (themeId) {
      masterPreviewTheme.value = themeId
    }
  } catch (e) {
    masterPreviewError.value = e instanceof Error ? e.message : '本地母版预览生成失败'
  } finally {
    masterPreviewLoading.value = false
  }
}

async function openMasterPreview() {
  masterPreviewOpen.value = true
  await loadMasterPreview()
}

async function switchMasterPreviewTheme(themeId: ResumeThemeId) {
  if (masterPreviewLoading.value) return
  masterPreviewTheme.value = themeId
  await loadMasterPreview(themeId)
}

onMounted(load)
</script>
<template>
  <section class="workspace" :inert="saving || undefined">
    <div class="toolbar-row">
      <el-button :disabled="photoReading || saving" @click="load">刷新当前版本</el-button>
    </div>
    <el-skeleton v-if="loading" :rows="8" animated />
    <template v-else>
      <ImportPreviewEditor
        :facts="facts"
        :handled-sources="handledSources"
        :has-saved-facts="!!factId"
        @loaded="imported"
        @resolve="resolveUnclassified"
      />
      <el-alert
        v-if="pendingPreview"
        type="warning"
        :closable="false"
        :title="`正在审核 ${pendingPreview.filename}；未分类文字 ${unresolved.length} 条。`"
      />
      <div v-if="factId && !selectionReady" class="selection-ready-banner">
        <el-alert
          type="info"
          :closable="false"
          title="已完成事实资料，还需在「简历选择」页签确认显示数量并保存，才能在岗位看板生成定制简历。"
        />
        <el-button
          v-if="active !== 'selection'"
          size="small"
          type="primary"
          plain
          @click="active = 'selection'"
        >
          立即前往简历选择 →
        </el-button>
      </div>
      <el-tabs v-model="active" class="tabs">
        <el-tab-pane :label="`事实资料（${factId ? '已保存' : '待保存'}）`" name="facts">
          <FactEditor
            v-model="facts"
            @photo-reading="photoReading=$event"
          />
          <label v-if="pendingPreview?.classification === 'model-direct-v2'">
            <input v-model="reviewConfirmed" aria-label="确认已审核可编辑母版" type="checkbox" />
            我已对照原文审核并修订全部母版；待确认内容已整理或明确不纳入，确认以此母版发布。
          </label>
          <div
            v-if="factSaveError"
            class="fact-save-errors"
            role="alert"
            aria-live="polite"
          >
            <p>{{ factSaveError }}</p>
            <ul v-if="factSaveIssues.length">
              <li v-for="(issue, index) in factSaveIssues" :key="index">
                {{issue.location}}：{{issue.message}}
              </li>
            </ul>
          </div>
          <div class="save">
            <el-button :disabled="photoReading || saving" @click="openMasterPreview">
              本地预览母版
            </el-button>
            <el-button
              type="primary"
              :disabled="photoReading || saving"
              @click="publishFacts"
            >
              统一审核并保存事实
            </el-button>
            <span>当前事实资料：{{ factId ? '已保存' : '尚未保存' }}</span>
          </div>
          <MasterPreviewDialog
            v-model="masterPreviewOpen"
            :loading="masterPreviewLoading"
            :html="masterPreviewHtml"
            :error="masterPreviewError"
            :theme-id="masterPreviewTheme"
            @select-theme="switchMasterPreviewTheme"
          />
        </el-tab-pane>
        <el-tab-pane :label="`求职偏好（${preferenceId ? '已保存' : '待保存'}）`" name="preferences">
          <PreferenceEditor v-model="preferences" />
          <div class="save">
            <el-button type="primary" :loading="preferencesSaving" :disabled="preferencesSaving" @click="publishPreferences">保存求职偏好</el-button>
          </div>
        </el-tab-pane>
        <el-tab-pane :label="`简历选择（${selectionReady ? '已保存' : '待保存'}）`" name="selection">
          <SelectionEditor v-model="selection" :facts="facts" />
          <div
            v-if="selectionSaveError"
            class="fact-save-errors"
            role="alert"
            aria-live="polite"
          >
            <p>{{ selectionSaveError }}</p>
            <ul v-if="selectionSaveIssues.length">
              <li v-for="(issue, index) in selectionSaveIssues" :key="index">
                {{issue.location}}：{{issue.message}}
              </li>
            </ul>
          </div>
          <div class="save">
            <el-button type="primary" @click="publishSelection">保存简历选择</el-button>
          </div>
        </el-tab-pane>
      </el-tabs>
    </template>
  </section>
</template>
<style scoped>
.workspace {
  width: 100%;
  max-width: 1180px;
  min-width: 0;
  box-sizing: border-box;
  margin: 0 auto;
  display: grid;
  gap: 18px;
}

.workspace > * {
  min-width: 0;
}

.toolbar-row {
  display: flex;
  justify-content: flex-end;
  align-items: center;
}

.selection-ready-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.selection-ready-banner :deep(.el-alert) {
  flex: 1;
  min-width: 260px;
}

.tabs {
  min-width: 0;
  padding: 22px 28px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
}

.fact-save-errors {
  margin-top: 16px;
  padding: 12px 16px;
  border: 1px solid #f4b8b8;
  border-radius: 6px;
  background: #fff4f4;
  color: #9f2626;
}

.fact-save-errors p {
  margin: 0;
}

.fact-save-errors ul {
  margin: 8px 0 0;
  padding-left: 22px;
}

.save {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 20px;
  color: #64728b;
}
</style>
