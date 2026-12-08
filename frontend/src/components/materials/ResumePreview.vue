<script setup lang="ts">
import { ElAlert } from 'element-plus'
import { previewPage } from '../../api/materials'
import type { ResumeVersion } from '../../types/materials'

defineProps<{ resume: ResumeVersion | null }>()

const alertType = (status: string) => {
  if (status === 'ok') return 'success'
  if (status === 'auto_tightened') return 'info'
  return 'warning'
}

const priorityLabel = (priority: string): string => {
  if (priority === 'low') return '低优先级'
  if (priority === 'medium') return '中优先级'
  if (priority === 'high') return '高优先级'
  return '候选项'
}
</script>

<template>
  <section class="preview">
    <el-alert v-if="!resume" type="info" :closable="false" title="简历尚未生成成功" />
    <template v-else>
      <h4>简历成品 · {{ resume.artifact.pdf.page_count }} 页</h4>
      <el-alert
        v-if="resume.artifact.page_fit"
        :type="alertType(resume.artifact.page_fit.status)"
        :closable="false"
        :title="resume.artifact.page_fit.message"
        class="page-fit-alert"
      />
      <div
        v-if="(resume.artifact.page_fit?.pruned_items?.length ?? 0) > 0"
        class="page-fit-pruned"
      >
        <strong>已自动裁减的非固定候选项（共 {{ resume.artifact.page_fit?.pruned_items?.length }} 条，固定必选项与原文均 100% 保留）：</strong>
        <ul>
          <li v-for="item in resume.artifact.page_fit?.pruned_items" :key="item.id">
            <span class="pruned-tag">[{{ item.short_id }} · {{ priorityLabel(item.priority) }}]</span>
            <span>{{ item.section }}<template v-if="item.parent_title"> / {{ item.parent_title }}</template>：{{ item.text }}</span>
          </li>
        </ul>
      </div>
      <div class="pages">
        <img
          v-for="page in resume.artifact.pages"
          :key="page.page"
          :src="previewPage(resume.id, page.page)"
          :alt="`简历第 ${page.page} 页`"
        />
      </div>
    </template>
  </section>
</template>

<style scoped>
.page-fit-alert { margin-bottom: 12px; }
.page-fit-pruned { margin-bottom: 12px; padding: 10px 12px; background: #fffbeb; border: 1px solid #f59e0b44; border-radius: 6px; font-size: 13px; line-height: 1.5; color: #78350f; }
.page-fit-pruned ul { margin: 6px 0 0; padding-left: 18px; }
.pruned-tag { font-weight: 600; margin-right: 6px; }
.pages { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
.pages img { width: 100%; border: 1px solid #cbd5e1; box-shadow: 0 3px 14px #1e293b22; }
.preview small { color: #64748b; }
</style>
