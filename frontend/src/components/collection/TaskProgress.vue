<script setup lang="ts">
import { computed } from 'vue'
import { ElCard, ElProgress, ElTag } from 'element-plus'
import type {
  CollectionTask,
  Job51Filters,
  LiepinFilters,
  PlatformCollectionConfig,
  SearchOptions,
  ZhilianFilters,
} from '../../types/collection'
import { collectionStatusLabel, collectionStopReasonLabel, platformLabel } from '../../utils/labels'

const props = defineProps<{
  task: CollectionTask
  options: SearchOptions
  platformConfig?: PlatformCollectionConfig | null
}>()

const isBoss = computed(() => props.task.platform === 'boss')
const isLiepin = computed(() => props.task.platform === 'liepin')
const is51job = computed(() => props.task.platform === '51job')
const isZhilian = computed(() => props.task.platform === 'zhilian')
const stopReason = computed(() => collectionStopReasonLabel(props.task.stop_reason, props.task.platform))
const selection = (field: keyof SearchOptions) => {
  const value = props.task.search[field]
  const values = Array.isArray(value) ? value : value ? [value] : []
  return values.map(v => props.options[field].find(o => o.value === v)?.label || v).join('、') || '搜索不限'
}

const DEFAULT_LIEPIN_FILTER_LABELS: Record<keyof LiepinFilters, Record<string, string>> = {
  salaryCode: { '': '不限', '1': '10万以下', '2': '10-15万', '3': '16-20万' },
  workYearCode: { '': '不限', '0$1': '1年以内', '1$3': '1-3年', '3$5': '3-5年' },
  eduLevel: { '': '不限', '050': '大专', '040': '本科' },
  sortType: { '': '默认排序', '2': '最新' },
}

const JOB51_FILTER_TITLES: Array<[keyof Job51Filters, string]> = [
  ['salary', '月薪'],
  ['workYear', '工作年限'],
  ['degree', '学历'],
  ['jobType', '工作类型'],
  ['companyType', '公司性质'],
  ['companySize', '公司规模'],
]

const DEFAULT_JOB51_FILTER_LABELS: Record<keyof Job51Filters, Record<string, string>> = {
  salary: {
    '': '不限', '201': '8千以下',
    '01': '2千以下', '02': '2-3千', '03': '3-4.5千', '04': '4.5-6千', '05': '6-8千',
    '06': '0.8-1万', '07': '1-1.5万', '08': '1.5-2万',
    '09': '2-3万', '10': '3-4万', '11': '4-5万', '12': '5万以上',
  },
  workYear: {
    '01': '在校生/应届生', '02': '1-3年', '03': '3-5年', '04': '5-10年', '05': '10年以上', '06': '无需经验',
  },
  degree: {
    '01': '初中及以下', '02': '高中/中技/中专', '03': '大专', '04': '本科', '05': '硕士', '06': '博士', '07': '无学历要求',
  },
  jobType: { '01': '全职', '02': '兼职', '03': '实习' },
  companyType: {
    '04': '国企', '01': '外资（欧美）', '02': '外资（非欧美）', '10': '已上市', '03': '合资', '05': '民营',
    '06': '外企代表处', '07': '政府机关', '08': '事业单位', '09': '非营利组织', '11': '创业公司',
  },
  companySize: {
    '01': '少于50人', '02': '50-150人', '03': '150-500人', '04': '500-1000人',
    '05': '1000-5000人', '06': '5000-10000人', '07': '10000人以上',
  },
}

const ZHILIAN_FILTER_TITLES: Array<[keyof ZhilianFilters, string]> = [
  ['sl', '薪资'],
  ['el', '学历'],
  ['we', '经验'],
  ['ct', '公司性质'],
  ['fs', '融资阶段'],
  ['cs', '公司人数'],
  ['et', '工作性质'],
]

const DEFAULT_ZHILIAN_FILTER_LABELS: Record<keyof ZhilianFilters, Record<string, string>> = {
  sl: {
    '': '不限', '0000,4000': '4K以下', '4001,6000': '4K-6K', '6001,8000': '6K-8K',
    '8001,10000': '8K-10K', '10001,15000': '10K-15K', '15001,25000': '15K-25K',
    '25001,35000': '25K-35K', '35001,50000': '35K-50K', '50001,9999999': '50K以上',
  },
  el: {
    '9': '初中及以下', '7': '高中', '12': '中专/中技', '5': '大专', '4': '本科', '3': '硕士', '10': 'MBA/EMBA', '1': '博士',
  },
  we: {
    '-1': '经验不限', '0001': '1年以下', '0103': '1-3年', '0305': '3-5年', '0510': '5-10年', '1099': '10年以上',
  },
  ct: {
    '1': '国企', '2': '外企', '4': '中外合资', '16': '港澳台企业', '5': '民营', '6;10': '机关/事业单位', '7;14;15': '其他',
  },
  fs: {
    '7': '已上市', '2;3;4;5;6': '有融资', '8': '不需要融资', '1': '未融资',
  },
  cs: {
    '1': '20人以下', '2': '20-99人', '3': '100-299人', '8': '300-499人',
    '4': '500-999人', '5': '1000-9999人', '6': '10000人以上',
  },
  et: {
    '2': '全职', '1': '兼职/临时', '4': '实习', '5': '校园',
  },
}

const resolveFilterOptionLabel = (
  key: string,
  value: string,
  fallbackMap: Record<string, string>,
): string => {
  const configured = props.platformConfig?.filters
    ?.find(f => f.key === key)
    ?.options?.find(o => o.value === value)?.label
  if (configured) return configured
  return fallbackMap[value] || value
}

const liepinFilterLabel = (key: keyof LiepinFilters): string => {
  const raw = props.task.search.liepin_filters?.[key] ?? ''
  const value = raw || ''
  const configured = props.platformConfig?.filters?.find(f => f.key === key)?.options?.find(o => o.value === value)?.label
  if (configured) return configured
  const fallback = DEFAULT_LIEPIN_FILTER_LABELS[key][value]
  if (fallback) return fallback
  return value || (key === 'sortType' ? '默认排序' : '不限')
}

const liepinSummaryText = computed(() => {
  return [
    props.task.search.keywords.join(''),
    props.task.search.cities.join(''),
    `页面年薪：${liepinFilterLabel('salaryCode')}`,
    `经验：${liepinFilterLabel('workYearCode')}`,
    `学历：${liepinFilterLabel('eduLevel')}`,
    `排序：${liepinFilterLabel('sortType')}`,
  ].join(' · ')
})

const job51SummaryText = computed(() => {
  const parts = [props.task.search.keywords.join(''), props.task.search.cities.join('')]
  const filters = props.task.search.job51_filters
  if (filters) {
    for (const [key, title] of JOB51_FILTER_TITLES) {
      const raw = filters[key] as unknown
      const values = Array.isArray(raw)
        ? raw.map(v => String(v ?? '').trim()).filter(Boolean)
        : typeof raw === 'string' && raw.trim()
          ? raw.split(',').map(v => v.trim()).filter(Boolean)
          : []
      if (values.length) {
        const text = values.map(v => resolveFilterOptionLabel(key, v, DEFAULT_JOB51_FILTER_LABELS[key])).join('、')
        parts.push(`${title}：${text}`)
      }
    }
  }
  return parts.join(' · ')
})

const zhilianSummaryText = computed(() => {
  const parts = [props.task.search.keywords.join(''), props.task.search.cities.join('')]
  const filters = props.task.search.zhilian_filters
  if (filters) {
    for (const [key, title] of ZHILIAN_FILTER_TITLES) {
      const raw = filters[key]
      const values = Array.isArray(raw) ? raw.filter(Boolean) : raw ? [raw] : []
      if (values.length) {
        const text = values.map(v => resolveFilterOptionLabel(key, v, DEFAULT_ZHILIAN_FILTER_LABELS[key])).join('、')
        parts.push(`${title}：${text}`)
      }
    }
  }
  return parts.join(' · ')
})

const frozenSalaryLabel = computed(() => {
  const f = props.task.local_salary_filter
  if (!f || (f.min_k == null && f.max_k == null)) return '不限'
  if (f.min_k != null && f.max_k != null) return `${f.min_k}K – ${f.max_k}K`
  if (f.min_k != null) return `${f.min_k}K 及以上`
  return `${f.max_k}K 及以下`
})
const extraFilterLabel = computed(
  () =>
    [
      props.task.settings.skip_headhunter ? '跳过猎头/代招' : '',
      props.task.settings.skip_daily_or_hourly ? '跳过日结/时薪' : '',
      isBoss.value && props.task.settings.skip_inactive_hr ? '跳过长期不活跃岗位' : '',
      is51job.value && props.task.settings.filter_irrelevant_titles === true ? '过滤标题不相关岗位' : '',
    ]
      .filter(Boolean)
      .join('、') || '无',
)
const showInactiveHrMetric = computed(
  () => isBoss.value && Boolean(props.task.settings.skip_inactive_hr || (props.task.counts.inactive_hr_filtered || 0) > 0),
)
const labels=computed<Record<string,string>>(()=>{
  const base:Record<string,string>={batches:'批次',scanned:'扫描',duplicates:'重复遇见',filtered:'初筛跳过',salary_filtered:'薪资跳过',blacklist_filtered:'黑名单跳过'}
  if(showInactiveHrMetric.value)base.inactive_hr_filtered='不活跃跳过'
  return{...base,detail_success:'详情成功',detail_failed:'详情失败',detail_unavailable:isBoss.value?'停招跳过':'不可用跳过',qualified_new:'新增合格',qualified_updated:'更新合格'}
})
const percentage = computed(() =>
  Math.min(100, Math.round(((props.task.progress?.completed_batches || 0) / (props.task.progress?.total_batches || 1)) * 100)),
)
</script>
<template><el-card class="progress-card" shadow="never"><template #header><div class="task-head"><div class="task-head-left"><b>任务进度</b><el-tag type="info">{{platformLabel(task.platform)}}</el-tag></div><el-tag>{{collectionStatusLabel(task.status)}}</el-tag></div></template>
  <el-progress :percentage="percentage" :status="task.status==='completed'?'success':undefined"/>
  <p v-if="task.search.filter_version===2 && isLiepin">任务条件：{{liepinSummaryText}} · 本地薪资过滤：{{frozenSalaryLabel}} · 额外过滤：{{extraFilterLabel}}</p>
  <p v-else-if="task.search.filter_version===2 && is51job">任务条件：{{job51SummaryText}} · 本地薪资过滤：{{frozenSalaryLabel}} · 额外过滤：{{extraFilterLabel}}</p>
  <p v-else-if="task.search.filter_version===2 && isZhilian">任务条件：{{zhilianSummaryText}} · 本地薪资过滤：{{frozenSalaryLabel}} · 额外过滤：{{extraFilterLabel}}</p>
  <p v-else-if="task.search.filter_version===2 && isBoss">任务条件：{{task.search.keywords.join('')}} · {{task.search.cities.join('')}} · {{selection('accepted_types')}} · {{selection('salary_band')}} · {{selection('experience')}} · {{selection('education')}} · {{selection('company_size')}} · 本地薪资过滤：{{frozenSalaryLabel}} · 额外过滤：{{extraFilterLabel}}</p>
  <p v-else-if="task.search.filter_version===2">任务条件：{{task.search.keywords.join('')}} · {{task.search.cities.join('')}} · 本地薪资过滤：{{frozenSalaryLabel}} · 额外过滤：{{extraFilterLabel}}</p>
  <div class="metrics"><div v-for="(label,key) in labels" :key="key"><strong>{{task.counts[key]||0}}</strong><span>{{label}}</span></div></div>
  <p>完成 {{task.progress?.completed_batches||0}} / {{task.progress?.total_batches||0}} 批 · 上海日期 {{task.progress?.quota_date}} · 列表额度 {{task.progress?.list_used||0}} / {{task.settings.daily_list_limit}} · 详情额度 {{task.progress?.detail_used||0}} / {{task.settings.daily_detail_limit}}</p>
  <div v-for="combo in task.progress?.combinations||[]" :key="`${combo.city}:${combo.keyword}`" class="combo"><b>{{combo.city}} · {{combo.keyword}}</b><span>{{combo.completed_batches}} / {{combo.batches.length}} 批</span><span v-for="batch in combo.batches" :key="batch.page">第 {{batch.page}} 批：{{collectionStatusLabel(batch.status)}}（{{batch.attempts}} 次）</span></div>
  <p>停止原因：{{stopReason}}</p>
</el-card></template>
<style scoped>.task-head{display:flex;justify-content:space-between;align-items:center}.task-head-left{display:flex;align-items:center;gap:8px}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:8px;margin:18px 0}.metrics div{padding:10px;text-align:center;background:#f4f7fb;border-radius:8px}.metrics strong,.metrics span{display:block}.metrics strong{font-size:20px}.metrics span{margin-top:4px;color:#6c7890;font-size:12px}.combo{display:flex;flex-wrap:wrap;gap:8px;padding:9px;border-top:1px solid #e2e9f3}.combo span{font-size:12px;color:#65738c}</style>
