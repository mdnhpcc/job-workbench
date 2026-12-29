<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElForm, ElFormItem, ElInput, ElSelect, ElOption } from 'element-plus'
import type {
  Job51Filters,
  LiepinFilters,
  PlatformFilterDefinition,
  SearchOptions,
  SearchSnapshot,
  ZhilianFilters,
} from '../../types/collection'

const props = defineProps<{
  cities: string[]
  options: SearchOptions
  platform?: string
  platformFilters?: PlatformFilterDefinition[]
}>()

const model = defineModel<SearchSnapshot>({ required: true })
const currentPlatform = computed(() => props.platform ?? 'boss')
const isBoss = computed(() => currentPlatform.value === 'boss')
const hasPlatformFilters = computed(
  () => !isBoss.value && (props.platformFilters?.length ?? 0) > 0,
)

const keyword = computed({get:()=>model.value.keywords[0]||'',set:(value:string)=>{model.value={...model.value,keywords:value?[value]:[]}}})
const city = computed({get:()=>model.value.cities[0]||'',set:(value:string)=>{model.value={...model.value,cities:value?[value]:[]}}})
const cityQuery = ref('')
const filterCities = (query: string) => {
  cityQuery.value = query.trim()
}
const onCitiesVisible = (visible: boolean) => {
  if (!visible) filterCities('')
}
const visibleCities = computed(() => {
  const query = cityQuery.value
  if (!query) return props.cities.slice(0, 8)
  const exact = props.cities.includes(query)
    ? query
    : props.cities.find(name => name.replace(/市$/, '') === query.replace(/市$/, ''))
  const matches = props.cities.filter(name => name !== exact && name.includes(query))
  return exact ? [exact, ...matches] : matches
})
const kind = computed({
  get: () => model.value.accepted_types[0] || '',
  set: (value: string) => {
    model.value = { ...model.value, accepted_types: value ? [value] : [] }
  },
})
const salary = computed({
  get: () => model.value.salary_band || '',
  set: (value: string) => {
    model.value = { ...model.value, salary_band: value || null }
  },
})

const EMPTY_LIEPIN_FILTERS: LiepinFilters = {
  salaryCode: null,
  workYearCode: null,
  eduLevel: null,
  sortType: null,
}

const createEmptyJob51Filters = (): Job51Filters => ({
  salary: [],
  workYear: [],
  degree: [],
  jobType: [],
  companyType: [],
  companySize: [],
})

const createEmptyZhilianFilters = (): ZhilianFilters => ({
  sl: null,
  el: [],
  we: [],
  ct: [],
  fs: [],
  cs: [],
  et: [],
})

const getSingleFilterValue = (key: string): string => {
  if (currentPlatform.value === 'liepin') {
    const raw = model.value.liepin_filters?.[key as keyof LiepinFilters]
    return raw ?? ''
  }
  if (currentPlatform.value === '51job') {
    const raw = model.value.job51_filters?.[key as keyof Job51Filters]
    if (Array.isArray(raw)) return raw[0] ?? ''
    return typeof raw === 'string' ? raw : ''
  }
  if (currentPlatform.value === 'zhilian') {
    const raw = model.value.zhilian_filters?.[key as keyof ZhilianFilters]
    return typeof raw === 'string' ? raw : ''
  }
  return ''
}

const setSingleFilterValue = (key: string, value: string | null | undefined) => {
  const normalized = typeof value === 'string' && value.trim() ? value.trim() : null
  if (currentPlatform.value === 'liepin') {
    const next: LiepinFilters = {
      ...EMPTY_LIEPIN_FILTERS,
      ...(model.value.liepin_filters ?? {}),
    }
    next[key as keyof LiepinFilters] = normalized
    model.value = { ...model.value, liepin_filters: next }
    return
  }
  if (currentPlatform.value === '51job') {
    const next: Job51Filters = {
      ...createEmptyJob51Filters(),
      ...(model.value.job51_filters ?? {}),
    }
    if (key === 'salary') next.salary = normalized ? [normalized] : []
    model.value = { ...model.value, job51_filters: next }
    return
  }
  if (currentPlatform.value === 'zhilian') {
    const next: ZhilianFilters = {
      ...createEmptyZhilianFilters(),
      ...(model.value.zhilian_filters ?? {}),
    }
    if (key === 'sl') next.sl = normalized
    model.value = { ...model.value, zhilian_filters: next }
  }
}

const getMultiFilterValue = (key: string): string[] => {
  if (currentPlatform.value === '51job') {
    const raw = model.value.job51_filters?.[key as keyof Job51Filters] as unknown
    if (Array.isArray(raw)) return raw
    if (typeof raw === 'string' && raw.trim()) {
      return Array.from(new Set(raw.split(',').map(v => v.trim()).filter(Boolean)))
    }
    return []
  }
  if (currentPlatform.value === 'zhilian') {
    const raw = model.value.zhilian_filters?.[key as keyof ZhilianFilters]
    return Array.isArray(raw) ? raw : []
  }
  return []
}

const setMultiFilterValue = (key: string, value: unknown) => {
  const normalized = Array.isArray(value)
    ? Array.from(new Set(value.map(v => String(v ?? '').trim()).filter(Boolean)))
    : []
  if (currentPlatform.value === '51job') {
    const prev = model.value.job51_filters
    const prevSalaryRaw = prev?.salary as unknown
    const prevSalary = Array.isArray(prevSalaryRaw)
      ? [...prevSalaryRaw]
      : typeof prevSalaryRaw === 'string' && prevSalaryRaw.trim()
        ? prevSalaryRaw.split(',').map(v => v.trim()).filter(Boolean)
        : []
    const next: Job51Filters = {
      salary: prevSalary,
      workYear: [...(prev?.workYear ?? [])],
      degree: [...(prev?.degree ?? [])],
      jobType: [...(prev?.jobType ?? [])],
      companyType: [...(prev?.companyType ?? [])],
      companySize: [...(prev?.companySize ?? [])],
    }
    if (key === 'salary' || key === 'workYear' || key === 'degree' || key === 'jobType' || key === 'companyType' || key === 'companySize') {
      next[key] = normalized
    }
    model.value = { ...model.value, job51_filters: next }
    return
  }
  if (currentPlatform.value === 'zhilian') {
    const prev = model.value.zhilian_filters
    const next: ZhilianFilters = {
      sl: prev?.sl ?? null,
      el: [...(prev?.el ?? [])],
      we: [...(prev?.we ?? [])],
      ct: [...(prev?.ct ?? [])],
      fs: [...(prev?.fs ?? [])],
      cs: [...(prev?.cs ?? [])],
      et: [...(prev?.et ?? [])],
    }
    if (key === 'el' || key === 'we' || key === 'ct' || key === 'fs' || key === 'cs' || key === 'et') {
      next[key] = normalized
    }
    model.value = { ...model.value, zhilian_filters: next }
  }
}

const formatFilterLabel = (filter: PlatformFilterDefinition): string => {
  if (filter.key === 'salaryCode' && !filter.label.includes('互不冲突')) {
    return '页面年薪档位（与本地月薪硬筛互不冲突）'
  }
  return filter.label
}
</script>
<template>
  <el-form class="search-grid" label-position="top">
    <el-form-item label="关键词"><el-input v-model="keyword" placeholder="输入一个关键词，可包含空格" /></el-form-item>
    <el-form-item label="城市">
      <el-select v-model="city" filterable clearable placeholder="输入或选择城市" :filter-method="filterCities" @visible-change="onCitiesVisible">
        <el-option v-for="value in visibleCities" :key="value" :label="value" :value="value" />
      </el-select>
    </el-form-item>
    <template v-if="isBoss">
      <el-form-item label="用工类型"><el-select v-model="kind" clearable placeholder="不限"><el-option label="不限" value=""/><el-option v-for="option in options.accepted_types" :key="option.value" v-bind="option" /></el-select></el-form-item>
      <el-form-item label="薪资范围"><el-select v-model="salary" clearable placeholder="不限"><el-option label="不限" value=""/><el-option v-for="option in options.salary_band" :key="option.value" v-bind="option" /></el-select></el-form-item>
      <el-form-item label="工作经验（多选）"><el-select v-model="model.experience" multiple clearable placeholder="不限"><el-option v-for="option in options.experience" :key="option.value" v-bind="option" /></el-select></el-form-item>
      <el-form-item label="学历（多选）"><el-select v-model="model.education" multiple clearable placeholder="不限"><el-option v-for="option in options.education" :key="option.value" v-bind="option" /></el-select></el-form-item>
      <el-form-item label="公司规模（多选）"><el-select v-model="model.company_size" multiple clearable placeholder="不限"><el-option v-for="option in options.company_size" :key="option.value" v-bind="option" /></el-select></el-form-item>
    </template>
    <template v-else-if="hasPlatformFilters">
      <el-form-item
        v-for="filter in platformFilters || []"
        :key="`${currentPlatform}:${filter.key}`"
        :label="formatFilterLabel(filter)"
      >
        <el-select
          v-if="filter.multi"
          :model-value="getMultiFilterValue(filter.key)"
          multiple
          collapse-tags
          collapse-tags-tooltip
          clearable
          placeholder="不限"
          :aria-label="filter.label"
          @update:model-value="val => setMultiFilterValue(filter.key, val)"
        >
          <el-option
            v-for="option in filter.options"
            :key="`${filter.key}:${option.value}`"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
        <el-select
          v-else
          :model-value="getSingleFilterValue(filter.key)"
          clearable
          :placeholder="filter.key === 'sortType' ? '默认排序' : '不限'"
          :aria-label="filter.label"
          @update:model-value="val => setSingleFilterValue(filter.key, val)"
        >
          <el-option
            v-for="option in filter.options"
            :key="`${filter.key}:${option.value}`"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
      </el-form-item>
    </template>
  </el-form>
</template>
<style scoped>.search-grid{display:grid;grid-template-columns:repeat(4,minmax(160px,1fr));gap:12px;align-items:end}.el-select{width:100%}</style>
