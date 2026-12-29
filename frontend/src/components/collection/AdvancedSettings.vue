<script setup lang="ts">
import { computed } from 'vue'
import { ElCollapse, ElCollapseItem, ElForm, ElFormItem, ElInputNumber, ElInput, ElSelect, ElOption, ElSwitch } from 'element-plus'
import type { CollectionSettings, PlatformSettingsLimits, SearchSnapshot } from '../../types/collection'
const props = defineProps<{
  platform?: string
  limits?: PlatformSettingsLimits
}>()
const model = defineModel<CollectionSettings>({ required: true })
const search = defineModel<SearchSnapshot>('search', { required: true })

const isBoss = computed(() => (props.platform ?? 'boss') === 'boss')
const maxBatchesMin = computed(() => props.limits?.max_batches_per_combo?.min ?? 1)
const maxBatchesMax = computed(() => props.limits?.max_batches_per_combo?.max ?? 10)
const delayMin = computed(() => props.limits?.delay_multiplier?.min ?? 1)
const delayMax = computed(() => props.limits?.delay_multiplier?.max ?? 5)
const dailyListMin = computed(() => props.limits?.daily_list_limit?.min ?? 1)
const dailyListMax = computed(() => props.limits?.daily_list_limit?.max ?? 150)
const dailyDetailMin = computed(() => props.limits?.daily_detail_limit?.min ?? 1)
const dailyDetailMax = computed(() => props.limits?.daily_detail_limit?.max ?? 2000)
const refreshMin = computed(() => props.limits?.refresh_encounter_interval?.min ?? 3)
const refreshMax = computed(() => props.limits?.refresh_encounter_interval?.max ?? 20)

function updateRefreshInterval(value: number | null | undefined) {
  if (typeof value === 'number' && Number.isInteger(value) && value >= refreshMin.value && value <= refreshMax.value) {
    model.value.refresh_encounter_interval = value
  }
}
</script>
<template>
  <el-collapse id="advanced"><el-collapse-item title="高级设置（任务创建后冻结快照）" name="advanced">
    <el-form class="advanced-grid" label-position="top">
      <el-form-item label="每组合批次数"><el-input-number v-model="model.max_batches_per_combo" :min="maxBatchesMin" :max="maxBatchesMax" aria-label="每组合批次数"/></el-form-item>
      <el-form-item label="等待倍率"><el-input-number v-model="model.delay_multiplier" :min="delayMin" :max="delayMax" :step="0.5" aria-label="等待倍率"/></el-form-item>
      <el-form-item label="每日列表额度"><el-input-number v-model="model.daily_list_limit" :min="dailyListMin" :max="dailyListMax" aria-label="每日列表额度"/></el-form-item>
      <el-form-item label="每日详情额度"><el-input-number v-model="model.daily_detail_limit" :min="dailyDetailMin" :max="dailyDetailMax" aria-label="每日详情额度"/></el-form-item>
      <el-form-item label="更新已入库岗位"><el-switch v-model="model.refresh_existing_jobs" aria-label="更新已入库岗位"/></el-form-item>
      <el-form-item label="遇见更新间隔">
        <el-input-number
          :model-value="model.refresh_encounter_interval"
          :min="refreshMin" :max="refreshMax" :step="1"
          :disabled="!model.refresh_existing_jobs"
          aria-label="遇见更新间隔"
          @update:model-value="updateRefreshInterval"
        />
      </el-form-item>
      <el-form-item label="跳过猎头/代招岗位"><el-switch v-model="model.skip_headhunter" aria-label="跳过猎头/代招岗位"/></el-form-item>
      <el-form-item label="跳过日结/时薪岗位"><el-switch v-model="model.skip_daily_or_hourly" aria-label="跳过日结/时薪岗位"/></el-form-item>
      <el-form-item v-if="isBoss" label="跳过长期不活跃岗位"><el-switch v-model="model.skip_inactive_hr" aria-label="跳过长期不活跃岗位"/></el-form-item>
      <el-form-item label="连接方式"><el-select v-model="search.connector_mode"><el-option label="本地 Chrome（显式 CDP）" value="chrome"/></el-select></el-form-item>
      <el-form-item v-if="search.connector_mode==='chrome'" label="本地 CDP 地址"><el-input v-model="search.cdp_url" placeholder="http://127.0.0.1:9223" /></el-form-item>
    </el-form>
    <div class="advanced-notes">
      <p><b>更新已入库岗位</b>：关闭时默认只采集新岗位，跳过已入库老岗位；开启后会定期重抓老岗位详情以同步变动。</p>
      <p><b>遇见更新间隔（{{ refreshMin }}–{{ refreshMax }} 次，默认 5）</b>：仅开启「更新已入库岗位」时生效，同一老岗位每累计再遇见 N 次才重抓一次详情（如设为 5，则在首次入库后第 6、11、16 次刷到时更新）。</p>
      <p v-if="isBoss"><b>跳过长期不活跃岗位</b>：默认关闭；开启后在抓取岗位详情时自动跳过 HR 标示为超过 1 个月未活跃（如 2 月内活跃、4 月内活跃、1 个月前活跃、半年前活跃等）的僵尸岗，不影响在线或 1 个月内活跃岗位。</p>
      <p>默认值用于本地验证，不代表招聘平台的安全保证。</p>
    </div>
  </el-collapse-item></el-collapse>
</template>
<style scoped>.advanced-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}.el-input-number{width:100%}.advanced-notes{margin-top:8px;display:grid;gap:6px}.advanced-notes p{margin:0;color:#697890;font-size:13px;line-height:1.6}.advanced-notes b{color:#3d4b60}</style>

