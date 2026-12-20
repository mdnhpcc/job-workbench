<script setup lang="ts">
import { computed } from 'vue'
import { ElCard, ElProgress, ElTag } from 'element-plus'
import type { CollectionTask, SearchOptions } from '../../types/collection'
import { collectionStatusLabel, collectionStopReasonLabel } from '../../utils/labels'
const props = defineProps<{task:CollectionTask;options:SearchOptions}>()
const stopReason = computed(() => collectionStopReasonLabel(props.task.stop_reason))
const selection=(field:keyof SearchOptions)=>{const value=props.task.search[field];const values=Array.isArray(value)?value:value?[value]:[];return values.map(v=>props.options[field].find(o=>o.value===v)?.label||v).join('、')||'搜索不限'}
const frozenSalaryLabel=computed(()=>{const f=props.task.local_salary_filter;if(!f||(f.min_k==null&&f.max_k==null))return '不限';if(f.min_k!=null&&f.max_k!=null)return `${f.min_k}K – ${f.max_k}K`;if(f.min_k!=null)return `${f.min_k}K 及以上`;return `${f.max_k}K 及以下`})
const extraFilterLabel=computed(()=>[props.task.settings.skip_headhunter?'跳过猎头/代招':'',props.task.settings.skip_daily_or_hourly?'跳过日结/时薪':'',props.task.settings.skip_inactive_hr?'跳过长期不活跃岗位':''].filter(Boolean).join('、')||'无')
const showInactiveHrMetric=computed(()=>Boolean(props.task.settings.skip_inactive_hr||(props.task.counts.inactive_hr_filtered||0)>0))
const labels=computed<Record<string,string>>(()=>{
  const base:Record<string,string>={batches:'批次',scanned:'扫描',duplicates:'重复遇见',filtered:'初筛跳过',salary_filtered:'薪资跳过',blacklist_filtered:'黑名单跳过'}
  if(showInactiveHrMetric.value)base.inactive_hr_filtered='不活跃跳过'
  return{...base,detail_success:'详情成功',detail_failed:'详情失败',detail_unavailable:'停招跳过',qualified_new:'新增合格',qualified_updated:'更新合格'}
})
const percentage=computed(()=>Math.min(100,Math.round((props.task.progress?.completed_batches||0)/(props.task.progress?.total_batches||1)*100)))
</script>
<template><el-card class="progress-card" shadow="never"><template #header><div class="task-head"><b>任务进度</b><el-tag>{{collectionStatusLabel(task.status)}}</el-tag></div></template>
  <el-progress :percentage="percentage" :status="task.status==='completed'?'success':undefined"/>
  <p v-if="task.search.filter_version===2">任务条件：{{task.search.keywords.join('')}} · {{task.search.cities.join('')}} · {{selection('accepted_types')}} · {{selection('salary_band')}} · {{selection('experience')}} · {{selection('education')}} · {{selection('company_size')}} · 本地薪资过滤：{{frozenSalaryLabel}} · 额外过滤：{{extraFilterLabel}}</p>
  <div class="metrics"><div v-for="(label,key) in labels" :key="key"><strong>{{task.counts[key]||0}}</strong><span>{{label}}</span></div></div>
  <p>完成 {{task.progress?.completed_batches||0}} / {{task.progress?.total_batches||0}} 批 · 上海日期 {{task.progress?.quota_date}} · 列表额度 {{task.progress?.list_used||0}} / {{task.settings.daily_list_limit}} · 详情额度 {{task.progress?.detail_used||0}} / {{task.settings.daily_detail_limit}}</p>
  <div v-for="combo in task.progress?.combinations||[]" :key="`${combo.city}:${combo.keyword}`" class="combo"><b>{{combo.city}} · {{combo.keyword}}</b><span>{{combo.completed_batches}} / {{combo.batches.length}} 批</span><span v-for="batch in combo.batches" :key="batch.page">第 {{batch.page}} 批：{{collectionStatusLabel(batch.status)}}（{{batch.attempts}} 次）</span></div>
  <p>停止原因：{{stopReason}}</p>
</el-card></template>
<style scoped>.task-head{display:flex;justify-content:space-between;align-items:center}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:8px;margin:18px 0}.metrics div{padding:10px;text-align:center;background:#f4f7fb;border-radius:8px}.metrics strong,.metrics span{display:block}.metrics strong{font-size:20px}.metrics span{margin-top:4px;color:#6c7890;font-size:12px}.combo{display:flex;flex-wrap:wrap;gap:8px;padding:9px;border-top:1px solid #e2e9f3}.combo span{font-size:12px;color:#65738c}</style>
