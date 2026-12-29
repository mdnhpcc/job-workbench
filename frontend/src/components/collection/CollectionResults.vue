<script setup lang="ts">
import { ElButton, ElEmpty, ElTable, ElTableColumn } from 'element-plus'
import type { CollectionResultSummary } from '../../types/collection'

defineProps<{ results: CollectionResultSummary[] }>()

const emit = defineEmits<{
  (e: 'detail', jobId: number): void
}>()
</script>

<template>
  <section>
    <h2>本次自动采集结果</h2>
    <el-empty v-if="!results.length" description="本次自动采集尚无新增岗位（手动粘贴的岗位请前往「模型筛选」或「岗位看板」查看）" />
    <el-table v-else :data="results">
      <el-table-column prop="id" label="岗位编号" width="95" />
      <el-table-column prop="title" label="岗位" />
      <el-table-column prop="company" label="公司" />
      <el-table-column label="城市" width="100">
        <template #default="scope">{{ scope.row.city || '城市未知' }}</template>
      </el-table-column>
      <el-table-column label="薪资" width="130">
        <template #default="scope">{{ scope.row.salary || '薪资待核实' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="90">
        <template #default="scope">
          <el-button link type="primary" @click="emit('detail', scope.row.id)">详情</el-button>
        </template>
      </el-table-column>
    </el-table>
  </section>
</template>

<style scoped>
h2 {
  font-size: 18px;
}
</style>

