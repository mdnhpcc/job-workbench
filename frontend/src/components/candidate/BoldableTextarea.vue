<script setup lang="ts">
import { ElButton, ElInput, ElMessage, ElTag } from 'element-plus'
import { computed, ref } from 'vue'
import type { CandidateFacts } from '../../types/candidate'
import {
  applyBoldSelection,
  clearBoldForFact,
  getBoldSegments,
  syncPresentationOnTextEdit,
  type BoldSegment,
} from './keywordBoldModel'

const props = withDefaults(
  defineProps<{
    facts: CandidateFacts
    factId: string
    modelValue: string
    placeholder?: string
    rows?: number
  }>(),
  { placeholder: '', rows: 2 },
)

const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const rootRef = ref<HTMLElement | null>(null)
const inputRef = ref<{ textarea?: HTMLTextAreaElement } | null>(null)

const segments = computed(() => getBoldSegments(props.facts, props.factId, props.modelValue))

const getTextarea = (): HTMLTextAreaElement | null => {
  return inputRef.value?.textarea ?? rootRef.value?.querySelector('textarea') ?? null
}

const onTextUpdate = (nextValue: string) => {
  const prevValue = props.modelValue
  emit('update:modelValue', nextValue)
  syncPresentationOnTextEdit(props.facts, props.factId, prevValue, nextValue)
}

const toggleBold = (bold: boolean) => {
  const textarea = getTextarea()
  const start = textarea?.selectionStart ?? 0
  const end = textarea?.selectionEnd ?? 0
  const res = applyBoldSelection(props.facts, props.factId, props.modelValue, start, end, bold)
  if (!res.ok && res.message) {
    ElMessage.warning(res.message)
  }
}

const unboldSegment = (seg: BoldSegment) => {
  applyBoldSelection(props.facts, props.factId, props.modelValue, seg.start, seg.end, false)
}

const onClear = () => {
  clearBoldForFact(props.facts, props.factId)
}
</script>

<template>
  <div ref="rootRef" class="boldable-wrap">
    <el-input
      ref="inputRef"
      :model-value="modelValue"
      type="textarea"
      :rows="rows"
      :placeholder="placeholder"
      @update:model-value="onTextUpdate"
    />
    <div class="bold-bar">
      <div class="bold-actions">
        <el-button size="small" @mousedown.prevent @click="toggleBold(true)">加粗选中</el-button>
        <el-button size="small" @mousedown.prevent @click="toggleBold(false)">取消选中加粗</el-button>
        <el-button size="small" :disabled="!segments.length" @click="onClear">清除加粗</el-button>
      </div>
      <div v-if="segments.length" class="bold-tags">
        <span class="bold-label">已加粗：</span>
        <el-tag
          v-for="seg in segments"
          :key="`${seg.start}-${seg.end}`"
          size="small"
          closable
          @close="unboldSegment(seg)"
        >
          {{ seg.text }}
        </el-tag>
      </div>
    </div>
  </div>
</template>

<style scoped>
.boldable-wrap{display:grid;gap:6px;min-width:0;width:100%}
.bold-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.bold-actions{display:flex;flex-wrap:wrap;gap:6px}
.bold-tags{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.bold-label{font-size:12px;color:#5c6d86}
</style>
