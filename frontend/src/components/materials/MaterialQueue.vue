<script setup lang="ts">
import { ElTag } from 'element-plus'
import type { MaterialRequest } from '../../types/materials'
import { formatDateTime, materialErrorLabel, materialRequestKindLabel, materialStatusLabel } from '../../utils/labels'
defineProps<{ items: MaterialRequest[] }>()
</script>
<template>
  <section v-if="items.length">
    <h4>生成队列与历史</h4>
    <ol>
      <li v-for="(item, index) in items" :key="item.id">
        <span class="queue-seq">第 {{ items.length - index }} 次 · {{ formatDateTime(item.created_at) }}</span>
        <el-tag size="small">{{ materialRequestKindLabel(item.request_kind) }}</el-tag>
        <el-tag>{{ materialStatusLabel(item.status) }}</el-tag>
        简历：{{ materialStatusLabel(item.resume_status) }} / 招呼语：{{ materialStatusLabel(item.greeting_status) }}
        <span v-if="item.material_update_available">· 材料可更新（{{ item.version_changes.join('、') }}）</span>
        <span
          v-for="cleanup in (item.artifact_cleanup ?? []).filter(value => value.status === 'cleanup_failed')"
          :key="cleanup.resume_version_id"
        >
          · 文件清理失败：{{ materialErrorLabel(cleanup.error) }}
        </span>
        <span v-if="item.error_code">· {{ materialErrorLabel(item.error_code) }}</span>
      </li>
    </ol>
  </section>
</template>
<style scoped>ol{padding-left:20px}li{margin:5px 0;color:#475569;display:flex;flex-wrap:wrap;gap:6px;align-items:center}.queue-seq{font-weight:500;color:#334155}</style>
