<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElAlert, ElButton, ElInputNumber, ElMessage } from 'element-plus'
import { savePolicy } from '../../api/reviews'
import type { PolicyState } from '../../types/reviews'

const props = defineProps<{ state: PolicyState | null }>()
const emit = defineEmits<{ (e: 'saved', value: PolicyState): void }>()

const form = ref({
  threshold: 75,
  single_day_off_adjustment: -20,
  double_day_off_adjustment: 0,
  alternate_weekends_adjustment: 0,
  full_insurance_housing_fund_adjustment: 0,
  bonus_preference_points: 0,
  bonus_preference_cap: 10,
})
const loading = ref(false)

watch(
  () => props.state?.policy,
  value => {
    if (!value) return
    form.value = {
      threshold: value.threshold,
      single_day_off_adjustment: value.single_day_off_adjustment,
      double_day_off_adjustment: value.double_day_off_adjustment,
      alternate_weekends_adjustment: value.alternate_weekends_adjustment,
      full_insurance_housing_fund_adjustment: value.full_insurance_housing_fund_adjustment,
      bonus_preference_points: value.bonus_preference_points ?? 0,
      bonus_preference_cap: value.bonus_preference_cap ?? 10,
    }
  },
  { immediate: true },
)

async function save() {
  if (!props.state) return
  loading.value = true
  try {
    const value = await savePolicy({
      expected_policy_id: props.state.policy.id,
      ...form.value,
    })
    emit('saved', value)
    ElMessage.success('评分政策已追加保存；未调用 reviewer')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '政策保存失败')
  } finally {
    loading.value = false
  }
}
</script>
<template>
  <section class="policy">
    <el-alert
      v-for="warning in state?.warnings ?? []"
      :key="warning"
      type="warning"
      :closable="false"
      :title="warning"
    />
    <el-alert
      type="info"
      :closable="false"
      title="评分结构：推荐门槛按「模型匹配分（满分 100）」判定是否进入待沟通及触发自动生成招呼语；总分 = 模型匹配分 + 福利调整分 + 加分偏好得分（不截断在 100），用于看板综合排序。"
    />
    <div class="grid">
      <label>
        模型匹配分门槛
        <el-input-number v-model="form.threshold" :min="0" :max="100" />
      </label>
      <label>
        单休
        <el-input-number v-model="form.single_day_off_adjustment" :min="-20" :max="0" />
      </label>
      <label>
        双休
        <el-input-number v-model="form.double_day_off_adjustment" :min="-10" :max="10" />
      </label>
      <label>
        大小周
        <el-input-number v-model="form.alternate_weekends_adjustment" :min="-10" :max="10" />
      </label>
      <label>
        五险一金
        <el-input-number
          v-model="form.full_insurance_housing_fund_adjustment"
          :min="-10"
          :max="10"
        />
      </label>
      <label>
        加分偏好单条分值
        <el-input-number v-model="form.bonus_preference_points" :min="0" :max="10" />
      </label>
      <label>
        加分偏好总上限
        <el-input-number v-model="form.bonus_preference_cap" :min="0" :max="20" />
      </label>
    </div>
    <p>保存后 0 Token 实时重算只读看板，不调用模型、不改精筛历史。</p>
    <el-button type="primary" :loading="loading" :disabled="!state" @click="save">
      保存评分政策
    </el-button>
  </section>
</template>
<style scoped>
.policy {
  display: grid;
  gap: 14px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}

.grid label {
  display: grid;
  gap: 7px;
  color: #4e6079;
}

.policy p {
  margin: 0;
  color: #687991;
}
</style>
