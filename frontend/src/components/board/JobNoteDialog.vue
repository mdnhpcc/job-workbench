<script setup lang="ts">
import { ElAlert, ElButton, ElDialog, ElInput } from 'element-plus'
import type { BoardItem } from '../../types/reviews'
import type { Followup } from '../../types/sending'

defineProps<{
  modelValue: boolean
  job: (BoardItem & { followup: Followup }) | null
  draft: string
  saving: boolean
  error: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'update:draft': [value: string]
  'clear-error': []
  save: [clear: boolean]
}>()

function onDraftInput(value: string) {
  emit('update:draft', value)
  emit('clear-error')
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="岗位备注"
    width="520px"
    @update:model-value="value => emit('update:modelValue', value)"
  >
    <div v-if="job" class="note-dialog-body">
      <p class="note-dialog-caption">
        {{ job.title }} · {{ job.company }} · 岗位 #{{ job.job_id }}
      </p>
      <el-input
        :model-value="draft"
        type="textarea"
        :rows="4"
        maxlength="2000"
        show-word-limit
        placeholder="记录面试进度、薪资沟通细节或关注点…"
        @update:model-value="onDraftInput"
      />
      <el-alert
        v-if="error"
        type="error"
        :closable="false"
        :title="error"
        class="note-dialog-error"
      />
    </div>
    <template #footer>
      <div class="note-dialog-footer">
        <el-button
          v-if="job?.note?.content"
          type="danger"
          plain
          :loading="saving"
          @click="emit('save', true)"
        >
          清空备注
        </el-button>
        <el-button :disabled="saving" @click="emit('update:modelValue', false)">取消</el-button>
        <el-button type="primary" :loading="saving" @click="emit('save', false)">
          保存备注
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.note-dialog-body {
  display: grid;
  gap: 10px;
}

.note-dialog-caption {
  margin: 0;
  font-size: 13px;
  color: #475569;
}

.note-dialog-error {
  margin-top: 2px;
}

.note-dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
