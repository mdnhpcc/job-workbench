<script setup lang="ts">
import { ElAlert, ElButton, ElDialog, ElSkeleton } from 'element-plus'

defineProps<{
  loading: boolean
  html: string
  error: string
}>()
const visible = defineModel<boolean>({ required: true })
</script>

<template>
  <el-dialog v-model="visible" title="本地母版排版预览（不调用模型）" width="900px">
    <p class="preview-note">此预览直接复用正式排版模板在本地生成，展示已勾选的抬头字段、工作板块标题、子项目层级与技术栈效果；空板块与未填字段自动隐藏。</p>
    <el-skeleton v-if="loading" :rows="10" animated />
    <el-alert v-else-if="error" type="error" :closable="false" :title="error" />
    <iframe v-else class="preview-frame" title="本地母版排版预览" sandbox="" :srcdoc="html" />
    <template #footer>
      <el-button @click="visible = false">关闭预览</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.preview-note{margin:0 0 12px;color:#52617c;font-size:13px}
.preview-frame{width:100%;height:70vh;border:1px solid #d9e3f0;border-radius:6px;background:white}
</style>
