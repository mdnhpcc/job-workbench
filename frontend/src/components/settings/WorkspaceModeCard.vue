<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElAlert, ElCard, ElMessage, ElSwitch, ElTag } from 'element-plus'
import {
  WORKSPACE_MODE_EVENT,
  getWorkspaceMode,
  notifyWorkspaceModeChanged,
  saveWorkspaceMode,
  type WorkspaceModeSource,
} from '../../api/settings'

const emit = defineEmits<{
  changed: [enabled: boolean]
}>()

const enabled = ref(true)
const source = ref<WorkspaceModeSource>('default_pure')
const loading = ref(true)
const saving = ref(false)
const error = ref('')

const modeTitle = computed(() =>
  enabled.value ? '已开启四平台浏览器连接器' : '纯净通用模式',
)

const modeDescription = computed(() =>
  enabled.value
    ? '已开启浏览器连接器：支持 BOSS 直聘自动采集、浏览器发送与回复监测，以及猎聘 / 前程无忧 / 智联招聘只读自动采集；同时完全支持粘贴任意招聘平台 JD。'
    : '隐藏四平台自动采集与 Chrome 调试口配置，聚焦通用「粘贴 JD → 精筛 → 定制简历/招呼语 → 人工投递 → 模拟面试」闭环。',
)

const sourceLabel = computed(() => {
  if (source.value === 'default_pure') return '新环境默认纯净模式'
  if (source.value === 'auto_detected') return '检测到既有 BOSS 记录已自动兼容开启'
  return '手动配置'
})

const sourceTagType = computed<'info' | 'warning' | 'success'>(() => {
  if (source.value === 'default_pure') return 'success'
  if (source.value === 'auto_detected') return 'warning'
  return 'info'
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    const state = await getWorkspaceMode()
    enabled.value = Boolean(state.boss_connector_enabled)
    source.value = state.source
  } catch (err) {
    error.value = err instanceof Error ? err.message : '工作台模式读取失败'
  } finally {
    loading.value = false
  }
}

async function onToggle(value: string | number | boolean) {
  const next = Boolean(value)
  const prev = !next
  if (saving.value) return
  saving.value = true
  error.value = ''
  enabled.value = next
  try {
    const res = await saveWorkspaceMode(next)
    enabled.value = Boolean(res.boss_connector_enabled)
    source.value = res.source
    notifyWorkspaceModeChanged(enabled.value)
    emit('changed', enabled.value)
    ElMessage.success(
      enabled.value
        ? '已开启四平台浏览器连接器（已同步显示相关入口）'
        : '已切换为纯净通用模式（已收起浏览器连接器相关入口）',
    )
  } catch (err) {
    enabled.value = prev
    const message = err instanceof Error ? err.message : '切换工作台模式失败'
    error.value = message
    ElMessage.error(message)
  } finally {
    saving.value = false
  }
}

function handleExternalChange(event: Event) {
  const detail = (event as CustomEvent<{ boss_connector_enabled?: boolean }>).detail
  if (typeof detail?.boss_connector_enabled === 'boolean') {
    enabled.value = detail.boss_connector_enabled
    source.value = 'explicit'
  }
}

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener(WORKSPACE_MODE_EVENT, handleExternalChange)
  }
  void load()
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
    window.removeEventListener(WORKSPACE_MODE_EVENT, handleExternalChange)
  }
})
</script>

<template>
  <el-card shadow="never" class="workspace-mode-card">
    <template #header>
      <div class="card-head">
        <div class="head-title">
          <b>工作台运行模式</b>
          <el-tag size="small" :type="enabled ? 'primary' : 'success'">{{ modeTitle }}</el-tag>
          <el-tag size="small" :type="sourceTagType" effect="plain">{{ sourceLabel }}</el-tag>
        </div>
        <div class="switch-wrap">
          <span class="switch-label">开启四平台浏览器连接器</span>
          <el-switch
            :model-value="enabled"
            :disabled="loading || saving"
            :loading="saving"
            aria-label="开启四平台浏览器连接器"
            @change="onToggle"
          />
        </div>
      </div>
    </template>
    <p class="mode-desc">{{ modeDescription }}</p>
    <el-alert
      v-if="error"
      type="error"
      :closable="false"
      :title="error"
      class="mode-alert"
    />
  </el-card>
</template>

<style scoped>
.workspace-mode-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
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

.switch-wrap {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.switch-label {
  font-size: 13px;
  color: #334155;
  font-weight: 500;
}

.mode-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: #475569;
}

.mode-alert {
  margin-top: 12px;
}
</style>
