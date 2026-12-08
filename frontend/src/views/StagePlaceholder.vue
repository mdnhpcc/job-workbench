<script setup lang="ts">
import { ElEmpty } from 'element-plus'
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const title = computed(() => String(route.meta.title ?? '求职工作台'))
const description = computed(() => String(route.meta.description ?? '本页尚未实现'))
</script>

<template>
  <section class="panel" :aria-labelledby="`heading-${String(route.name ?? route.path)}`">
    <p class="eyebrow">第一阶段工程骨架</p>
    <h1 :id="`heading-${String(route.name ?? route.path)}`">{{ title }}</h1>
    <el-empty :description="description" :image-size="112" />
  </section>
</template>

