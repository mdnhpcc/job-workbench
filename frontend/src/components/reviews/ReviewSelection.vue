<script setup lang="ts">
import { ElButton, ElCheckbox, ElInputNumber, ElRadio, ElRadioGroup, ElTable, ElTableColumn, ElTag } from 'element-plus'
import type { ReviewCandidate } from '../../types/reviews'

const props = withDefaults(
  defineProps<{
    runtimeMode: 'disabled' | 'fixture' | 'production'
    jobs: ReviewCandidate[]
    selected: number[]
    mode: 'checked' | 'quantity'
    quantity: number
    reasoningEffort: 'low' | 'high'
    isDeepseekOfficial?: boolean
    autoGenerateGreetings?: boolean
    loading: boolean
    hideOutOfSalaryRange: boolean
    error: string
  }>(),
  { isDeepseekOfficial: true, autoGenerateGreetings: true },
)

const emit = defineEmits<{
  (e: 'update:selected', value: number[]): void
  (e: 'update:mode', value: 'checked' | 'quantity'): void
  (e: 'update:quantity', value: number): void
  (e: 'update:reasoningEffort', value: 'low' | 'high'): void
  (e: 'update:autoGenerateGreetings', value: boolean): void
  (e: 'update:hideOutOfSalaryRange', value: boolean): void
  (e: 'detail', jobId: number): void
  (e: 'start'): void
}>()

const toggle = (id: number, checked: boolean) =>
  emit(
    'update:selected',
    checked ? [...new Set([...props.selected, id])] : props.selected.filter(value => value !== id),
  )
</script>

<template>
  <section class="review-selection">
    <div class="selection-options">
      <el-radio-group :model-value="mode" @update:model-value="value => emit('update:mode', value as 'checked' | 'quantity')">
        <el-radio value="checked">勾选名单</el-radio>
        <el-radio value="quantity">按最新未筛数量</el-radio>
      </el-radio-group>
      <div class="filter-checks">
        <el-checkbox :model-value="hideOutOfSalaryRange" @change="value => emit('update:hideOutOfSalaryRange', Boolean(value))">
          隐藏不符合当前月薪范围的历史岗位
        </el-checkbox>
      </div>
    </div>
    <p class="mode-help">
      按入库时间从新到旧自动选取尚未筛选过的前 N 个岗位（已筛过的不会重复入选；如需重筛旧岗位，请切换为「勾选名单」手动勾选）。
    </p>

    <div class="tier-row">
      <template v-if="isDeepseekOfficial">
        <span>思考强度（仅 DeepSeek 官方接口生效）：</span>
        <el-radio-group
          :model-value="reasoningEffort"
          @update:model-value="value => emit('update:reasoningEffort', value as 'low' | 'high')"
        >
          <el-radio value="high">深度思考（默认精准）</el-radio>
          <el-radio value="low">轻量思考（省钱极速）</el-radio>
        </el-radio-group>
      </template>
      <span v-else class="provider-effort-note">
        当前非 DeepSeek 官方接口，模型将按服务商默认能力运行。
      </span>
      <el-checkbox
        :model-value="autoGenerateGreetings"
        @change="value => emit('update:autoGenerateGreetings', Boolean(value))"
      >
        筛选后自动为通过岗位生成招呼语
      </el-checkbox>
    </div>

    <p v-if="error" class="error">{{ error }}</p>

    <div v-if="mode === 'quantity'" class="quantity">
      <span>本次自动筛选数量（取最新未筛前 N 岗，不足按实际执行）：</span>
      <el-input-number
        aria-label="本次自动筛选数量"
        :model-value="quantity"
        :min="1"
        :max="50"
        @update:model-value="value => emit('update:quantity', Number(value || 1))"
      />
    </div>

    <el-table :data="jobs" empty-text="当前筛选没有可选岗位" stripe>
      <el-table-column width="56">
        <template #default="scope">
          <el-checkbox
            :model-value="selected.includes(scope.row.job_id)"
            :disabled="mode !== 'checked'"
            @change="value => toggle(scope.row.job_id, Boolean(value))"
          />
        </template>
      </el-table-column>
      <el-table-column prop="job_id" label="岗位编号" width="95" />
      <el-table-column prop="title" label="岗位">
        <template #default="scope">
          {{ scope.row.title }}
          <el-tag v-if="scope.row.screened" size="small" type="warning">已有结果，可重筛</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="company" label="公司" />
      <el-table-column prop="city" label="城市" width="100" />
      <el-table-column prop="salary" label="薪资" width="130" />
      <el-table-column label="操作" width="96">
        <template #default="scope">
          <el-button size="small" type="primary" plain @click="emit('detail', scope.row.job_id)">详情</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="selection-foot">
      <span v-if="mode === 'checked'">已明确选择 {{ selected.length }} 个岗位</span>
      <span v-else>将取当前筛选下最新未筛的前 {{ quantity }} 个，并由后端冻结实际名单</span>
      <el-button
        type="primary"
        size="large"
        class="launch-btn"
        :loading="loading"
        :disabled="runtimeMode === 'disabled' || loading || (mode === 'checked' && !selected.length) || !jobs.length"
        @click="emit('start')"
      >
        {{ runtimeMode === 'production' ? '启动真实模型筛选' : runtimeMode === 'fixture' ? '启动本地模拟筛选' : '模型筛选已禁用' }}
      </el-button>
    </div>
  </section>
</template>

<style scoped>
.review-selection {
  display: grid;
  gap: 18px;
}

.selection-options,
.tier-row {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
}

.tier-row {
  justify-content: flex-start;
  color: #4e6079;
}

.mode-help {
  margin: -8px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: #64748b;
}

.provider-effort-note {
  font-size: 13px;
  color: #64748b;
}

.filter-checks {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  align-items: center;
}

.quantity,
.selection-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.selection-foot {
  padding-top: 8px;
  border-top: 1px solid #eef2f7;
  color: #5c6d86;
}

.launch-btn {
  min-width: 176px;
}

.error {
  margin: 0;
  color: #b42318;
}
</style>
