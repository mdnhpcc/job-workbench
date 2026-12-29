<script setup lang="ts">
import { ref } from 'vue'
import { ElButton, ElMessage, ElMessageBox } from 'element-plus'
import { exitSandbox, resetSandbox, type SandboxStatus } from '../api/sandbox'

const props = defineProps<{
  status: SandboxStatus | null
}>()

const resetting = ref(false)
const exiting = ref(false)

async function handleReset() {
  if (resetting.value || exiting.value) return
  try {
    await ElMessageBox.confirm(
      '将清空当前沙盒内的临时修改，并重新恢复「林清远」初始示例数据，是否继续？',
      '重置示例数据',
      {
        type: 'warning',
        confirmButtonText: '确认重置',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
  resetting.value = true
  try {
    await resetSandbox()
    ElMessage.success('已重置「林清远」示例数据')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '重置示例数据失败')
  } finally {
    resetting.value = false
  }
}

async function handleExit() {
  if (resetting.value || exiting.value) return
  exiting.value = true
  try {
    await exitSandbox()
    ElMessage.success('已退出并清空体验沙盒，已切回真实工作区')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '退出体验沙盒失败')
  } finally {
    exiting.value = false
  }
}
</script>

<template>
  <div v-if="props.status?.active" class="sandbox-banner" role="status" aria-live="polite">
    <div class="sandbox-banner-info">
      <span class="sandbox-badge">示例沙盒</span>
      <span class="sandbox-banner-text">
        当前正在体验「{{ props.status.persona_name || '林清远' }}」隔离示例沙盒（独立数据 · 0 成本 · 不触碰真实配置与招聘账号）
      </span>
    </div>
    <div class="sandbox-banner-actions">
      <el-button
        size="small"
        :loading="resetting"
        :disabled="exiting"
        @click="handleReset"
      >
        {{ resetting ? '正在重置示例数据（约 10–20 秒）…' : '重置示例数据' }}
      </el-button>
      <el-button
        size="small"
        type="warning"
        :loading="exiting"
        :disabled="resetting"
        @click="handleExit"
      >
        退出并清空沙盒
      </el-button>
    </div>
  </div>
</template>

<style scoped>
.sandbox-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 42px;
  padding: 6px 20px;
  background: #fffbeb;
  border-bottom: 1px solid #fcd34d;
  color: #78350f;
}

.sandbox-banner-info {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.sandbox-badge {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  background: #d97706;
  color: #ffffff;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
}

.sandbox-banner-text {
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sandbox-banner-actions {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
</style>
