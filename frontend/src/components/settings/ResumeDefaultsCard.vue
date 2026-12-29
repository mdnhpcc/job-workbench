<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCard, ElInputNumber, ElMessage, ElTag } from 'element-plus'
import {
  getResumeDefaults,
  resetResumeDefaults,
  saveResumeDefaults,
} from '../../api/settings'
import type { ResumeThemeId } from '../../types/materials'
import { resolveMaterialApiError } from '../../utils/labels'
import {
  DEFAULT_LAYOUT,
  DEFAULT_RESUME_THEME_ID,
  isLayoutPresetActive,
  LAYOUT_PRESETS,
  normalizeResumeThemeId,
  RESUME_THEMES,
} from '../materials/materialPanelModel'

const themeId = ref<ResumeThemeId>(DEFAULT_RESUME_THEME_ID)
const fontSizePx = ref<number>(DEFAULT_LAYOUT.font_size_px)
const lineHeight = ref<number>(DEFAULT_LAYOUT.line_height)
const pageMarginMm = ref<number>(DEFAULT_LAYOUT.page_margin_mm)
const source = ref<'default' | 'saved'>('default')
const loading = ref(false)
const saving = ref(false)
const resetting = ref(false)
const error = ref('')

const isBusy = () => loading.value || saving.value || resetting.value

function applyState(state: {
  theme_id: ResumeThemeId
  font_size_px: number
  line_height: number
  page_margin_mm: number
  source: 'default' | 'saved'
}) {
  themeId.value = normalizeResumeThemeId(state.theme_id)
  fontSizePx.value = state.font_size_px
  lineHeight.value = state.line_height
  pageMarginMm.value = state.page_margin_mm
  source.value = state.source
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const state = await getResumeDefaults()
    applyState(state)
  } catch (err) {
    error.value = resolveMaterialApiError(err, '默认简历配置读取失败')
  } finally {
    loading.value = false
  }
}

function selectPreset(layout: { font_size_px: number; line_height: number; page_margin_mm: number }) {
  if (isBusy()) return
  fontSizePx.value = layout.font_size_px
  lineHeight.value = layout.line_height
  pageMarginMm.value = layout.page_margin_mm
}

async function handleSave() {
  if (isBusy()) return
  if (
    !Number.isFinite(fontSizePx.value)
    || !Number.isFinite(lineHeight.value)
    || !Number.isInteger(pageMarginMm.value)
    || pageMarginMm.value < 8
    || pageMarginMm.value > 22
  ) {
    const message = '页边距必须为 8–22 之间的整数，且字号与行距需为有效数字'
    error.value = message
    ElMessage.error(message)
    return
  }
  saving.value = true
  error.value = ''
  try {
    const saved = await saveResumeDefaults({
      theme_id: themeId.value,
      font_size_px: fontSizePx.value,
      line_height: lineHeight.value,
      page_margin_mm: pageMarginMm.value,
    })
    applyState(saved)
    ElMessage.success('已保存默认简历起手配置')
  } catch (err) {
    const message = resolveMaterialApiError(err, '默认简历配置保存失败')
    error.value = message
    ElMessage.error(message)
  } finally {
    saving.value = false
  }
}

async function handleReset() {
  if (isBusy()) return
  resetting.value = true
  error.value = ''
  try {
    const defaults = await resetResumeDefaults()
    applyState(defaults)
    ElMessage.success('已恢复系统默认简历配置')
  } catch (err) {
    const message = resolveMaterialApiError(err, '恢复系统默认配置失败')
    error.value = message
    ElMessage.error(message)
  } finally {
    resetting.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <el-card shadow="never" class="resume-defaults-card">
    <template #header>
      <div class="card-head">
        <div class="head-title">
          <b>默认简历起手配置</b>
          <el-tag size="small" :type="source === 'saved' ? 'primary' : 'info'" effect="plain">
            {{ source === 'saved' ? '已自定义' : '系统默认' }}
          </el-tag>
        </div>
        <div class="preset-group" role="group" aria-label="快捷填入排版预设">
          <el-button
            v-for="preset in LAYOUT_PRESETS"
            :key="preset.name"
            size="small"
            :type="
              isLayoutPresetActive(preset, {
                font_size_px: fontSizePx,
                line_height: lineHeight,
                page_margin_mm: pageMarginMm,
              })
                ? 'primary'
                : 'default'
            "
            :disabled="isBusy()"
            @click="selectPreset(preset.layout)"
          >
            {{ preset.name }}
          </el-button>
        </div>
      </div>
    </template>

    <div class="defaults-body">
      <p class="defaults-note">
        仅对后续新生成的定制简历与候选人母版预览生效；单岗开启严格 1 页/2 页自动控页时仍会在需要时自动微调；不影响历史已生成版本。
      </p>

      <el-alert
        v-if="error"
        type="error"
        :closable="false"
        :title="error"
      />

      <div class="theme-grid" role="group" aria-label="默认简历风格模板">
        <button
          v-for="theme in RESUME_THEMES"
          :key="theme.id"
          type="button"
          class="theme-card"
          :class="{ 'is-active': themeId === theme.id }"
          :data-theme-id="theme.id"
          :aria-pressed="themeId === theme.id"
          :disabled="isBusy()"
          @click="themeId = theme.id"
        >
          <span class="theme-swatch" :style="{ background: theme.surface, borderColor: theme.rule }" aria-hidden="true">
            <span class="theme-swatch-bar" :style="{ background: theme.accent }" />
            <span class="theme-swatch-line" :style="{ background: theme.rule }" />
            <span class="theme-swatch-line short" :style="{ background: theme.rule }" />
          </span>
          <span class="theme-meta">
            <span class="theme-title-row">
              <span class="theme-name">{{ theme.name }}</span>
              <span
                class="theme-badge"
                :style="{ color: theme.accent, background: theme.surface, borderColor: theme.rule }"
              >
                {{ theme.badge }}
              </span>
            </span>
            <span class="theme-desc">{{ theme.description }}</span>
          </span>
        </button>
      </div>

      <div class="layout-inputs">
        <label>
          <span>字号 (px)</span>
          <el-input-number
            v-model="fontSizePx"
            :min="11.0"
            :max="15.0"
            :step="0.2"
            size="small"
            :disabled="isBusy()"
          />
        </label>
        <label>
          <span>行距</span>
          <el-input-number
            v-model="lineHeight"
            :min="1.22"
            :max="1.65"
            :step="0.02"
            size="small"
            :disabled="isBusy()"
          />
        </label>
        <label>
          <span>页边距 (mm)</span>
          <el-input-number
            v-model="pageMarginMm"
            :min="8"
            :max="22"
            :step="1"
            :precision="0"
            :step-strictly="true"
            size="small"
            :disabled="isBusy()"
          />
        </label>
      </div>

      <div class="action-row">
        <el-button
          type="primary"
          :loading="saving"
          :disabled="isBusy()"
          @click="handleSave"
        >
          保存默认配置
        </el-button>
        <el-button
          :loading="resetting"
          :disabled="isBusy()"
          @click="handleReset"
        >
          恢复系统默认
        </el-button>
      </div>
    </div>
  </el-card>
</template>

<style scoped>
.resume-defaults-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.head-title {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.preset-group {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.preset-group :deep(.el-button + .el-button) {
  margin-left: 0;
}

.defaults-body {
  display: grid;
  gap: 14px;
}

.defaults-note {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: #475569;
}

.theme-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 10px;
}

.theme-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  background: #ffffff;
  text-align: left;
  cursor: pointer;
  font-family: inherit;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;
}

.theme-card:hover:not(:disabled) {
  border-color: #64748b;
  background: #f8fafc;
}

.theme-card.is-active {
  border-color: #1d4ed8;
  background: #eff6ff;
  box-shadow: 0 0 0 1px #1d4ed8;
}

.theme-card:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.theme-card:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 2px;
}

.theme-swatch {
  flex: 0 0 auto;
  width: 34px;
  height: 44px;
  padding: 6px 5px;
  border: 1px solid transparent;
  border-radius: 4px;
  display: grid;
  align-content: start;
  gap: 4px;
}

.theme-swatch-bar {
  display: block;
  width: 100%;
  height: 6px;
  border-radius: 2px;
}

.theme-swatch-line {
  display: block;
  width: 100%;
  height: 3px;
  border-radius: 1px;
  opacity: 0.85;
}

.theme-swatch-line.short {
  width: 68%;
}

.theme-meta {
  display: grid;
  gap: 3px;
  min-width: 0;
  flex: 1;
}

.theme-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.theme-name {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
}

.theme-badge {
  font-size: 11px;
  line-height: 1.3;
  padding: 1px 5px;
  border-radius: 999px;
  border: 1px solid transparent;
}

.theme-desc {
  font-size: 12px;
  line-height: 1.4;
  color: #475569;
}

.layout-inputs {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

.layout-inputs label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #334155;
}

.action-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.action-row :deep(.el-button + .el-button) {
  margin-left: 0;
}
</style>
