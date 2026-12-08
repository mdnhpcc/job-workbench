<script setup lang="ts">
import { ElAlert, ElDialog, ElTag } from 'element-plus'
import type { CollectionJobDetail } from '../../types/collection'
import { jobAvailabilityLabel } from '../../utils/labels'

defineProps<{
  modelValue: boolean
  loading: boolean
  error: string
  detail: CollectionJobDetail | null
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
}>()
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="岗位详情"
    width="680px"
    destroy-on-close
    @update:model-value="value => emit('update:modelValue', Boolean(value))"
  >
    <p v-if="loading">正在读取岗位详情…</p>
    <el-alert v-else-if="error" type="warning" :closable="false" :title="error" />
    <section v-else-if="detail" class="job-detail">
      <header class="detail-head">
        <div>
          <h3>{{ detail.title }}</h3>
          <p>
            岗位 #{{ detail.id }} · {{ detail.company }} · {{ detail.city || '城市未知' }} ·
            {{ detail.salary || '薪资待核实' }}
          </p>
        </div>
        <el-tag :type="detail.availability === 'active' ? 'success' : 'info'">
          {{ jobAvailabilityLabel(detail.availability) }}
        </el-tag>
      </header>
      <p><b>岗位描述（已脱敏）</b></p>
      <p class="job-description">{{ detail.description || '该岗位暂无已脱敏岗位描述。' }}</p>
    </section>
  </el-dialog>
</template>

<style scoped>
.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
}

.detail-head h3 {
  margin: 0 0 6px;
}

.detail-head p {
  margin: 0;
  color: #627089;
}

.job-description {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  padding: 14px;
  background: #f6f8fb;
  border: 1px solid #dfe6f0;
  border-radius: 8px;
  margin: 8px 0 0;
}
</style>
