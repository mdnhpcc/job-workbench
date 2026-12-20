<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCard, ElInputNumber, ElMessage, ElSwitch } from 'element-plus'
import {
  getChatMonitorPolicy,
  resetChatMonitorPolicy as resetChatMonitorPolicyApi,
  saveChatMonitorPolicy as saveChatMonitorPolicyApi,
  type ChatMonitorPolicy,
  type ChatMonitorPolicyResponse,
} from '../../api/monitoring'
import { useVisibilityPoll } from '../../utils/visibilityPoll'

const monitorPolicyForm = ref<ChatMonitorPolicy>({
  auto_enabled: false,
  interval_minutes: 15,
  daily_scan_limit: 40,
  only_within_send_window: true,
  auto_reject_enabled: true,
})
const monitorPolicy = ref<ChatMonitorPolicyResponse | null>(null)
const monitorPolicyLoading = ref(false)
const monitorPolicyError = ref('')

function applyMonitorPolicyResponse(resp: ChatMonitorPolicyResponse) {
  monitorPolicy.value = resp
  monitorPolicyForm.value = {
    auto_enabled: Boolean(resp.auto_enabled),
    interval_minutes: resp.interval_minutes,
    daily_scan_limit: resp.daily_scan_limit,
    only_within_send_window: Boolean(resp.only_within_send_window),
    auto_reject_enabled: resp.auto_reject_enabled ?? true,
  }
  monitorPolicyError.value = ''
}

async function refreshMonitorPolicy() {
  try {
    const resp = await getChatMonitorPolicy()
    applyMonitorPolicyResponse(resp)
  } catch {
    /* keep safe defaults if monitoring endpoint is unavailable */
  }
}

async function refreshMonitorPolicyStatusOnly() {
  try {
    monitorPolicy.value = await getChatMonitorPolicy()
  } catch {
    /* keep existing state on transient background poll failure */
  }
}

useVisibilityPoll(refreshMonitorPolicyStatusOnly, 30_000)

function validateMonitorPolicyForm(form: ChatMonitorPolicy): string | null {
  if (!Number.isInteger(form.interval_minutes) || form.interval_minutes < 5 || form.interval_minutes > 60) {
    return '自动监测间隔需为 5–60 的整数分钟。'
  }
  if (!Number.isInteger(form.daily_scan_limit) || form.daily_scan_limit < 1 || form.daily_scan_limit > 200) {
    return '每日扫描上限需为 1–200 的整数次。'
  }
  return null
}

async function saveMonitorPolicy() {
  const err = validateMonitorPolicyForm(monitorPolicyForm.value)
  if (err) {
    monitorPolicyError.value = err
    ElMessage.error(err)
    return
  }
  monitorPolicyError.value = ''
  monitorPolicyLoading.value = true
  try {
    const saved = await saveChatMonitorPolicyApi({ ...monitorPolicyForm.value })
    applyMonitorPolicyResponse(saved)
    ElMessage.success('聊天回复监测策略已保存')
  } catch (e) {
    const message = e instanceof Error ? e.message : '聊天回复监测策略保存失败'
    monitorPolicyError.value = message
    ElMessage.error(message)
  } finally {
    monitorPolicyLoading.value = false
  }
}

async function resetMonitorPolicy() {
  monitorPolicyError.value = ''
  monitorPolicyLoading.value = true
  try {
    const reset = await resetChatMonitorPolicyApi()
    applyMonitorPolicyResponse(reset)
    ElMessage.success('已恢复默认聊天回复监测策略')
  } catch (e) {
    const message = e instanceof Error ? e.message : '恢复默认聊天回复监测策略失败'
    monitorPolicyError.value = message
    ElMessage.error(message)
  } finally {
    monitorPolicyLoading.value = false
  }
}

onMounted(() => {
  void refreshMonitorPolicy()
})
</script>

<template>
  <el-card shadow="never" class="monitor-policy-card">
    <template #header>
      <div class="card-header">
        <b>聊天回复监测</b>
        <span v-if="monitorPolicy" class="source-badge">
          今日已扫描 {{ monitorPolicy.scans_today }} / {{ monitorPolicy.daily_scan_limit }}
        </span>
      </div>
    </template>
    <p class="note">只读读取 BOSS 聊天列表，识别 HR 最新回复并自动将唯一匹配的「已联系，待回复」岗位推进到「沟通中」，绝不自动回复。</p>
    <el-alert
      v-if="monitorPolicy?.safety_alert"
      class="policy-status-alert"
      type="error"
      :closable="false"
      :title="monitorPolicy.safety_alert"
    />
    <div class="policy-switch-row">
      <span>启用后台自动监测（默认关闭）</span>
      <el-switch
        v-model="monitorPolicyForm.auto_enabled"
        aria-label="启用后台自动监测（默认关闭）"
        @change="monitorPolicyError = ''"
      />
    </div>
    <div class="policy-number-grid">
      <label class="policy-field">
        <span>自动监测间隔（分钟，5–60）</span>
        <el-input-number
          v-model="monitorPolicyForm.interval_minutes"
          :min="5"
          :max="60"
          :step="1"
          controls-position="right"
          @change="monitorPolicyError = ''"
        />
      </label>
      <label class="policy-field">
        <span>每日扫描上限（次/天，1–200）</span>
        <el-input-number
          v-model="monitorPolicyForm.daily_scan_limit"
          :min="1"
          :max="200"
          :step="1"
          controls-position="right"
          @change="monitorPolicyError = ''"
        />
      </label>
    </div>
    <div class="policy-switch-row monitor-window-switch">
      <span>仅在发送时间窗口内自动监测</span>
      <el-switch
        v-model="monitorPolicyForm.only_within_send_window"
        aria-label="仅在发送时间窗口内自动监测"
        @change="monitorPolicyError = ''"
      />
    </div>
    <div class="policy-switch-row monitor-window-switch">
      <span>自动标记明确拒信（高置信度，默认开启，看板可撤回）</span>
      <el-switch
        v-model="monitorPolicyForm.auto_reject_enabled"
        aria-label="自动标记明确拒信"
        @change="monitorPolicyError = ''"
      />
    </div>
    <div class="actions">
      <el-button type="primary" :loading="monitorPolicyLoading" @click="saveMonitorPolicy">保存监测策略</el-button>
      <el-button :loading="monitorPolicyLoading" @click="resetMonitorPolicy">恢复默认</el-button>
    </div>
    <el-alert
      v-if="monitorPolicyError"
      class="card-alert"
      type="error"
      :closable="false"
      :title="monitorPolicyError"
    />
  </el-card>
</template>

<style scoped>
.el-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.source-badge {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 600;
  color: #2f6fbe;
  background: #edf4ff;
  border: 1px solid #c9daf0;
  border-radius: 999px;
}

.note {
  color: #64748b;
}

.policy-status-alert {
  margin-bottom: 14px;
}

.policy-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  background: #f6f9fd;
  border: 1px solid #dbe4f0;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 500;
  color: #2c3e50;
}

.policy-number-grid {
  margin-top: 16px;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 14px;
}

.policy-field {
  display: grid;
  gap: 6px;
  font-size: 13px;
  color: #3d4b60;
}

.monitor-window-switch {
  margin-top: 14px;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 16px;
}

.card-alert {
  margin-top: 14px;
}
</style>
