<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElForm, ElFormItem, ElInput, ElSelect, ElOption } from 'element-plus'
import type { SearchSnapshot, SearchOptions } from '../../types/collection'
const props = defineProps<{cities: string[]; options: SearchOptions}>()
const model = defineModel<SearchSnapshot>({ required: true })
const keyword = computed({get:()=>model.value.keywords[0]||'',set:(value:string)=>{model.value={...model.value,keywords:value?[value]:[]}}})
const city = computed({get:()=>model.value.cities[0]||'',set:(value:string)=>{model.value={...model.value,cities:value?[value]:[]}}})
const cityQuery = ref('')
const filterCities = (query: string) => { cityQuery.value = query.trim() }
const onCitiesVisible = (visible: boolean) => { if (!visible) filterCities('') }
const visibleCities = computed(() => {
  const query = cityQuery.value
  if (!query) return props.cities.slice(0, 8)
  const exact = props.cities.includes(query) ? query
    : props.cities.find(name => name.replace(/市$/, '') === query.replace(/市$/, ''))
  const matches = props.cities.filter(name => name !== exact && name.includes(query))
  return exact ? [exact, ...matches] : matches
})
const kind = computed({get:()=>model.value.accepted_types[0]||'',set:(value:string)=>{model.value={...model.value,accepted_types:value?[value]:[]}}})
const salary = computed({get:()=>model.value.salary_band||'',set:(value:string)=>{model.value={...model.value,salary_band:value||null}}})
</script>
<template>
  <el-form class="search-grid" label-position="top">
    <el-form-item label="关键词"><el-input v-model="keyword" placeholder="输入一个关键词，可包含空格" /></el-form-item>
    <el-form-item label="城市">
      <el-select v-model="city" filterable clearable placeholder="输入或选择城市" :filter-method="filterCities" @visible-change="onCitiesVisible">
        <el-option v-for="value in visibleCities" :key="value" :label="value" :value="value" />
      </el-select>
    </el-form-item>
    <el-form-item label="用工类型"><el-select v-model="kind" clearable placeholder="不限"><el-option label="不限" value=""/><el-option v-for="option in options.accepted_types" :key="option.value" v-bind="option" /></el-select></el-form-item>
    <el-form-item label="薪资范围"><el-select v-model="salary" clearable placeholder="不限"><el-option label="不限" value=""/><el-option v-for="option in options.salary_band" :key="option.value" v-bind="option" /></el-select></el-form-item>
    <el-form-item label="工作经验（多选）"><el-select v-model="model.experience" multiple clearable placeholder="不限"><el-option v-for="option in options.experience" :key="option.value" v-bind="option" /></el-select></el-form-item>
    <el-form-item label="学历（多选）"><el-select v-model="model.education" multiple clearable placeholder="不限"><el-option v-for="option in options.education" :key="option.value" v-bind="option" /></el-select></el-form-item>
    <el-form-item label="公司规模（多选）"><el-select v-model="model.company_size" multiple clearable placeholder="不限"><el-option v-for="option in options.company_size" :key="option.value" v-bind="option" /></el-select></el-form-item>
  </el-form>
</template>
<style scoped>.search-grid{display:grid;grid-template-columns:repeat(4,minmax(160px,1fr));gap:12px}.el-select{width:100%}</style>
