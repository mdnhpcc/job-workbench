<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCard, ElMessage, ElMessageBox, ElTag } from 'element-plus'
import {
  SANDBOX_STATE_EVENT,
  enterSandbox,
  exitSandbox,
  getSandboxStatus,
  resetSandbox,
  type SandboxStatus,
} from '../../api/sandbox'

const status = ref<SandboxStatus | null>(null)
const loading = ref(true)
const entering = ref(false)
const resetting = ref(false)
const exiting = ref(false)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    status.value = await getSandboxStatus()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '体验沙盒状态读取失败'
  } finally {
    loading.value = false
  }
}

async function handleEnter() {
  if (entering.value) return
  entering.value = true
  error.value = ''
  try {
    status.value = await enterSandbox()
    ElMessage.success('已进入「林清远」隔离体验沙盒')
  } catch (err) {
    const message = err instanceof Error ? err.message : '进入体验沙盒失败'
    error.value = message
    ElMessage.error(message)
  } finally {
    entering.value = false
  }
}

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
  error.value = ''
  try {
    status.value = await resetSandbox()
    ElMessage.success('已重置「林清远」示例数据')
  } catch (err) {
    const message = err instanceof Error ? err.message : '重置示例数据失败'
    error.value = message
    ElMessage.error(message)
  } finally {
    resetting.value = false
  }
}

async function handleExit() {
  if (resetting.value || exiting.value) return
  exiting.value = true
  error.value = ''
  try {
    status.value = await exitSandbox()
    ElMessage.success('已退出并清空体验沙盒，已切回真实工作区')
  } catch (err) {
    const message = err instanceof Error ? err.message : '退出体验沙盒失败'
    error.value = message
    ElMessage.error(message)
  } finally {
    exiting.value = false
  }
}

function handleSandboxEvent(event: Event) {
  const detail = (event as CustomEvent<SandboxStatus>).detail
  if (detail && typeof detail.active === 'boolean') {
    status.value = detail
  }
}

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener(SANDBOX_STATE_EVENT, handleSandboxEvent)
  }
  void load()
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
    window.removeEventListener(SANDBOX_STATE_EVENT, handleSandboxEvent)
  }
})
</script>

<template>
  <el-card shadow="never" class="sandbox-entry-card" :class="{ 'is-active': status?.active }">
    <template #header>
      <div class="card-head">
        <div class="head-title">
          <b>体验沙盒（林清远示例）</b>
          <el-tag size="small" :type="status?.active ? 'warning' : 'info'">
            {{ status?.active ? '体验中 · 独立隔离' : '未启用' }}
          </el-tag>
        </div>
        <div class="head-actions">
          <template v-if="status?.active">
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
          </template>
          <el-button
            v-else
            size="small"
            type="primary"
            :loading="entering"
            :disabled="loading"
            @click="handleEnter"
          >
            {{ entering ? '正在准备「林清远」沙盒（约 10–20 秒）…' : '进入「林清远」体验沙盒' }}
          </el-button>
        </div>
      </div>
    </template>

    <el-alert
      v-if="status?.active"
      type="warning"
      :closable="false"
      show-icon
      title="当前处于「林清远」体验沙盒，上方真实 API Key 与本地 Chrome 连接配置已处于只读保护状态；退出后将清空沙盒目录并切回真实工作区。"
    />
    <p v-else class="sandbox-desc">
      内置完整虚构候选人「林清远」示例数据（10 个跨平台岗位、精筛结论、定制简历 PDF、合规招呼语、HR 回复与面试复盘档案），运行在独立隔离目录中，0 成本且不触碰您的真实密钥、数据库与招聘账号。
    </p>
    <el-alert
      v-if="error"
      type="error"
      :closable="false"
      :title="error"
      class="sandbox-alert"
    />
  </el-card>
</template>

<style scoped>
.sandbox-entry-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}

.sandbox-entry-card.is-active {
  border-color: #fcd34d;
  background: #fffdf5;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.head-title {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.head-actions {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.sandbox-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: #475569;
}

.sandbox-alert {
  margin-top: 12px;
}
</style>
