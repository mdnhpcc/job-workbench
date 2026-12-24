<script setup lang="ts">
import { ElButton, ElPagination, ElTable, ElTableColumn, ElTag } from 'element-plus'
import type { ReviewRecordPage } from '../../types/reviews'
import { reviewItemStatusLabel } from '../../utils/labels'

defineProps<{ records: ReviewRecordPage | null }>()

const emit = defineEmits<{
  (e: 'page', value: number): void
  (e: 'page-size', value: number): void
  (e: 'detail', value: number): void
}>()

function scoreTagType(score: number): 'success' | 'primary' | 'warning' {
  if (score >= 80) return 'success'
  if (score >= 60) return 'primary'
  return 'warning'
}
</script>

<template>
  <section class="review-result">
    <el-table :data="records?.items ?? []" empty-text="尚无精筛记录" stripe>
      <el-table-column prop="job_id" label="岗位编号" width="95" />
      <el-table-column prop="title" label="岗位" />
      <el-table-column prop="company" label="公司" />
      <el-table-column label="状态" width="105">
        <template #default="scope">
          <el-tag
            :type="scope.row.status === 'success' ? 'success' : scope.row.status === 'early_exit' ? 'warning' : scope.row.status === 'failed' ? 'danger' : 'info'"
          >
            {{ reviewItemStatusLabel(scope.row.status) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="匹配分" width="110">
        <template #default="scope">
          <el-tag v-if="scope.row.status === 'early_exit'" type="warning" effect="plain">预筛淘汰</el-tag>
          <el-tag
            v-else-if="scope.row.base_score !== null && scope.row.base_score !== undefined"
            :type="scoreTagType(scope.row.base_score)"
            effect="light"
          >
            {{ scope.row.base_score }} 分
          </el-tag>
          <span v-else class="score-empty">—</span>
        </template>
      </el-table-column>
      <el-table-column label="结果">
        <template #default="scope">
          {{ scope.row.role_summary || scope.row.primary_reason || scope.row.early_exit_reason || scope.row.error_code || '—' }}
        </template>
      </el-table-column>
      <el-table-column label="历史" width="136">
        <template #default="scope">
          <el-button size="small" type="primary" plain @click="emit('detail', scope.row.id)">
            精筛详情
          </el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination
      v-if="records && records.total > 0"
      class="result-pagination"
      layout="total, sizes, prev, pager, next, jumper"
      :total="records.total"
      :page-sizes="[10, 20, 50]"
      :page-size="records.page_size"
      :current-page="records.page"
      @current-change="value => emit('page', value)"
      @size-change="value => emit('page-size', value)"
    />
  </section>
</template>

<style scoped>
.review-result {
  display: grid;
  gap: 14px;
}

.score-empty {
  color: #64748b;
}

.result-pagination {
  justify-content: flex-end;
}
</style>
