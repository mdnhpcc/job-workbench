<script setup lang="ts">
import { ElAlert, ElButton, ElDialog, ElSkeleton } from 'element-plus'
import type { ResumeThemeId } from '../../types/materials'
import { DEFAULT_RESUME_THEME_ID, RESUME_THEMES } from '../materials/materialPanelModel'

withDefaults(defineProps<{
  loading: boolean
  html: string
  error: string
  themeId?: ResumeThemeId
}>(), {
  themeId: DEFAULT_RESUME_THEME_ID,
})
const emit = defineEmits<{
  'select-theme': [themeId: ResumeThemeId]
}>()
const visible = defineModel<boolean>({ required: true })
</script>

<template>
  <el-dialog v-model="visible" title="本地母版排版预览（不调用模型）" width="900px" top="4vh" class="master-preview-dialog">
    <p class="preview-note">此预览直接复用正式排版模板在本地生成，展示已勾选的抬头字段、工作板块标题、子项目层级与技术栈效果；空板块与未填字段自动隐藏。</p>
    <div class="theme-switch-bar" role="group" aria-label="切换母版预览模板">
      <el-button
        v-for="theme in RESUME_THEMES"
        :key="theme.id"
        size="small"
        :type="themeId === theme.id ? 'primary' : 'default'"
        :plain="themeId !== theme.id"
        :disabled="loading"
        :data-preview-theme="theme.id"
        :aria-pressed="themeId === theme.id"
        @click="emit('select-theme', theme.id)"
      >
        {{ theme.name }}
      </el-button>
    </div>
    <el-skeleton v-if="loading" :rows="10" animated />
    <el-alert v-else-if="error" type="error" :closable="false" :title="error" />
    <iframe v-else class="preview-frame" title="本地母版排版预览" sandbox="" :srcdoc="html" />
    <template #footer>
      <el-button @click="visible = false">关闭预览</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
:deep(.master-preview-dialog){max-height:92vh;display:flex;flex-direction:column}
:deep(.master-preview-dialog .el-dialog__body){flex:1;min-height:0;overflow-y:auto}
.preview-note{margin:0 0 12px;color:#52617c;font-size:13px}
.theme-switch-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 12px}
.theme-switch-bar :deep(.el-button + .el-button){margin-left:0}
.preview-frame{width:100%;height:min(58vh,500px);border:1px solid #d9e3f0;border-radius:6px;background:white}
</style>
