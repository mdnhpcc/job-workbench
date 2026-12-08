<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElCard, ElCheckbox, ElCheckboxGroup, ElInput, ElOption, ElSelect } from 'element-plus'
import type { JobPreferences } from '../../types/candidate'

const preferences = defineModel<JobPreferences>({ required: true })
const hardOptions = ['不接受单休', '不接受纯销售', '不接受长期出差', '需要五险一金']
const priorityOptions = ['双休优先', '通勤便利优先', '成长空间优先', '五险一金优先']
const UNBOUNDED_SALARY = 0
const salaryOptions = Array.from({ length: 48 }, (_, index) => {
  const k = index + 3
  return { value: k, label: `${k}K` }
})

const salaryMin = computed({
  get: () => preferences.value.salary_min_k ?? UNBOUNDED_SALARY,
  set: (value: number) => {
    preferences.value.salary_min_k = value === UNBOUNDED_SALARY ? null : value
  },
})

const salaryMax = computed({
  get: () => preferences.value.salary_max_k ?? UNBOUNDED_SALARY,
  set: (value: number) => {
    preferences.value.salary_max_k = value === UNBOUNDED_SALARY ? null : value
  },
})

const split = (value: string) => value.split('\n').map(item => item.trim()).filter(Boolean)
const unique = (values: string[]) => [...new Set(values)]
const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((v, idx) => v === b[idx])

const targetsDraft = ref(preferences.value.target_directions.join('\n'))
watch(
  () => preferences.value.target_directions,
  next => {
    if (!sameList(split(targetsDraft.value), next)) {
      targetsDraft.value = next.join('\n')
    }
  },
  { deep: true },
)

const onTargetsInput = (value: string) => {
  targetsDraft.value = value
  preferences.value.target_directions = split(value)
}

function optionsFor(key: 'hard_limits' | 'priorities') {
  return key === 'hard_limits' ? hardOptions : priorityOptions
}

const selected = (key: 'hard_limits' | 'priorities') =>
  computed({
    get: () => preferences.value[key].filter(value => optionsFor(key).includes(value)),
    set: (values: string[]) => {
      const free = preferences.value[key].filter(value => !optionsFor(key).includes(value))
      preferences.value[key] = unique([...free, ...values])
    },
  })

const freeItems = (key: 'hard_limits' | 'priorities') =>
  preferences.value[key].filter(value => !optionsFor(key).includes(value))

const hardDraft = ref(freeItems('hard_limits').join('\n'))
const priorityDraft = ref(freeItems('priorities').join('\n'))

watch(
  () => preferences.value.hard_limits,
  next => {
    const ext = next.filter(value => !hardOptions.includes(value))
    if (!sameList(unique(split(hardDraft.value)), ext)) {
      hardDraft.value = ext.join('\n')
    }
  },
  { deep: true },
)

watch(
  () => preferences.value.priorities,
  next => {
    const ext = next.filter(value => !priorityOptions.includes(value))
    if (!sameList(unique(split(priorityDraft.value)), ext)) {
      priorityDraft.value = ext.join('\n')
    }
  },
  { deep: true },
)

const onHardInput = (value: string) => {
  hardDraft.value = value
  const picked = preferences.value.hard_limits.filter(item => hardOptions.includes(item))
  preferences.value.hard_limits = unique([...split(value), ...picked])
}

const onPriorityInput = (value: string) => {
  priorityDraft.value = value
  const picked = preferences.value.priorities.filter(item => priorityOptions.includes(item))
  preferences.value.priorities = unique([...split(value), ...picked])
}

const hardSelected = selected('hard_limits')
const prioritySelected = selected('priorities')
</script>

<template>
  <el-card shadow="never">
    <div class="grid">
      <label class="full-span">
        目标方向（每行一项）
        <el-input
          :model-value="targetsDraft"
          type="textarea"
          :rows="3"
          placeholder="填写目标岗位名称，回车换行可填写下一个目标方向。示例：电商运营"
          @update:model-value="onTargetsInput"
        />
      </label>
      <label>
        期望的核心工作内容（选填）
        <el-input
          v-model="preferences.target_core_work"
          type="textarea"
          :rows="2"
          placeholder="填写希望主要负责的核心工作或产出，帮助筛掉偏题岗位。示例：负责店铺日常活动策划、商品优化与转化率复盘"
        />
      </label>
      <label>
        明确排除的工作内容 / 伪目标（选填）
        <el-input
          v-model="preferences.excluded_work"
          type="textarea"
          :rows="2"
          placeholder="填写明确不想做的工作内容或易混淆岗位，命中将直接过滤。示例：纯电话销售、纯客服接听、外包驻场"
        />
      </label>
      <div class="salary-field full-span">
        <span class="field-title">期望月薪</span>
        <div class="salary-row">
          <el-select v-model="salaryMin" aria-label="最低月薪" placeholder="最低月薪" style="width: 140px">
            <el-option label="不限" :value="UNBOUNDED_SALARY" />
            <el-option v-for="option in salaryOptions" :key="option.value" :label="option.label" :value="option.value" />
          </el-select>
          <span class="salary-sep">—</span>
          <el-select v-model="salaryMax" aria-label="最高月薪" placeholder="最高月薪" style="width: 140px">
            <el-option label="不限" :value="UNBOUNDED_SALARY" />
            <el-option v-for="option in salaryOptions" :key="option.value" :label="option.label" :value="option.value" />
          </el-select>
        </div>
      </div>
      <div><b>常见硬性底线（可选）</b>
        <el-checkbox-group v-model="hardSelected" class="choices">
          <el-checkbox v-for="option in hardOptions" :key="option" :value="option">{{ option }}</el-checkbox>
        </el-checkbox-group>
      </div>
      <label>
        其他硬性底线（每行一项）
        <el-input
          :model-value="hardDraft"
          type="textarea"
          :rows="3"
          placeholder="每行填写一项，回车换行可填写下一项"
          @update:model-value="onHardInput"
        />
      </label>
      <div><b>常见加分偏好（可选）</b>
        <el-checkbox-group v-model="prioritySelected" class="choices">
          <el-checkbox v-for="option in priorityOptions" :key="option" :value="option">{{ option }}</el-checkbox>
        </el-checkbox-group>
      </div>
      <label>
        其他加分偏好（每行一项）
        <el-input
          :model-value="priorityDraft"
          type="textarea"
          :rows="3"
          placeholder="每行填写一项，回车换行可填写下一项"
          @update:model-value="onPriorityInput"
        />
      </label>
      <label class="full-span">
        招呼语偏好（选填）
        <el-input
          v-model="preferences.greeting_preference"
          type="textarea"
          :rows="2"
          placeholder="可填写期望称呼、语气风格、固定收尾句或突出侧重点"
        />
      </label>
    </div>
    <div class="switches">
      <el-checkbox v-model="preferences.ai_assist_enabled">启用 AI 辅助（默认开启）</el-checkbox>
    </div>
    <p class="ai-assist-explain">
      开启后，精筛会认可你在主业对口的前提下，借助 AI 工具快速补齐非核心短板，避免好岗位被误判低分（例如：做运营/产品但不会写简单脚本，或主做后端但没用过某个前端框架，只要具备相近基础、能验收 AI 产出，就不会因此大幅扣分；但核心主责、学历、年限等硬门槛仍严格把关）。关闭则严格按现有经历打分。
    </p>
    <p class="hint">
      常见项默认不选；福利底线只保存为偏好，不改变评分政策。加分偏好只由模型做事实三态判定，具体加分分值在「设置 → 看板与福利调整」配置。
    </p>
  </el-card>
</template>

<style scoped>
.grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.grid > label {
  display: grid;
  gap: 7px;
  font-weight: 600;
}

.full-span {
  grid-column: 1 / -1;
}

.salary-field {
  display: grid;
  gap: 7px;
  align-content: start;
}

.field-title {
  font-weight: 600;
}

.salary-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.salary-sep {
  color: #6b7890;
}

.choices {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  margin-top: 8px;
}

.choices :deep(.el-checkbox) {
  margin-right: 0;
}

.switches {
  display: flex;
  gap: 24px;
  margin-top: 18px;
}

.ai-assist-explain {
  margin: 6px 0 8px;
  color: #5b6b82;
  font-size: 13px;
  line-height: 1.6;
}

.hint {
  color: #6b7890;
}
</style>
