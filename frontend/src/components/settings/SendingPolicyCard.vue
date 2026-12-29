<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCard, ElInput, ElInputNumber, ElMessage, ElSwitch } from 'element-plus'
import {
  getSendingPolicy,
  notifyBossActivityChanged,
  resetSendingPolicy as resetSendingPolicyApi,
  saveSendingPolicy as saveSendingPolicyApi,
  type SendWindow,
  type SendingPolicy,
  type SendingPolicyResponse,
} from '../../api/settings'
import { useVisibilityPoll } from '../../utils/visibilityPoll'

const sendingPolicyForm = ref<SendingPolicy>({
  window_enabled: true,
  send_windows: [
    { start: '09:00', end: '12:00' },
    { start: '14:00', end: '18:00' },
  ],
  browse_min_seconds: 8,
  browse_max_seconds: 15,
  interval_min_seconds: 10,
  interval_mean_seconds: 18,
  interval_max_seconds: 25,
  daily_send_limit: 150,
})
const sendingPolicyState = ref<SendingPolicyResponse | null>(null)
const sendingPolicyLoading = ref(false)
const sendingPolicyError = ref('')

function applySendingPolicyResponse(resp: SendingPolicyResponse) {
  sendingPolicyState.value = resp
  sendingPolicyForm.value = {
    window_enabled: Boolean(resp.window_enabled),
    send_windows: Array.isArray(resp.send_windows)
      ? resp.send_windows.map(win => ({ start: win.start, end: win.end }))
      : [{ start: '09:00', end: '12:00' }],
    browse_min_seconds: resp.browse_min_seconds,
    browse_max_seconds: resp.browse_max_seconds,
    interval_min_seconds: resp.interval_min_seconds,
    interval_mean_seconds: resp.interval_mean_seconds,
    interval_max_seconds: resp.interval_max_seconds,
    daily_send_limit: resp.daily_send_limit,
  }
  sendingPolicyError.value = ''
}

async function refreshSendingPolicy() {
  try {
    const resp = await getSendingPolicy()
    applySendingPolicyResponse(resp)
  } catch {
    /* keep safe defaults if sending-policy endpoint is unavailable */
  }
}

async function refreshSendingPolicyStatusOnly() {
  try {
    sendingPolicyState.value = await getSendingPolicy()
  } catch {
    /* keep existing state on transient background poll failure */
  }
}

useVisibilityPoll(refreshSendingPolicyStatusOnly, 30_000)

function isValidHhmm(value: string): boolean {
  if (!/^\d{2}:\d{2}$/.test(value)) return false
  const hour = Number(value.slice(0, 2))
  const minute = Number(value.slice(3))
  return hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59
}

function validateSendingPolicyForm(form: SendingPolicy): string | null {
  if (!Array.isArray(form.send_windows) || form.send_windows.length < 1 || form.send_windows.length > 4) {
    return '允许发送时段必须设置 1 至 4 个。'
  }
  const normalized: SendWindow[] = []
  for (const win of form.send_windows) {
    const start = win.start.trim()
    const end = win.end.trim()
    if (!isValidHhmm(start) || !isValidHhmm(end)) {
      return '发送时段格式必须为 HH:MM（00:00 至 23:59）。'
    }
    if (start >= end) {
      return '每个发送时段的结束时间必须晚于开始时间。'
    }
    normalized.push({ start, end })
  }
  normalized.sort((a, b) => (a.start === b.start ? a.end.localeCompare(b.end) : a.start.localeCompare(b.start)))
  for (let i = 1; i < normalized.length; i++) {
    if (normalized[i - 1].end > normalized[i].start) {
      return '多个发送时段不能重叠。'
    }
  }
  const {
    browse_min_seconds: bMin,
    browse_max_seconds: bMax,
    interval_min_seconds: iMin,
    interval_mean_seconds: iMean,
    interval_max_seconds: iMax,
    daily_send_limit: dailyLimit,
  } = form
  if (!Number.isInteger(bMin) || bMin < 0 || bMin > 60 || !Number.isInteger(bMax) || bMax < 0 || bMax > 60) {
    return '发前浏览时长需为 0–60 的整数秒。'
  }
  if (bMin > bMax) {
    return '发前浏览最小秒数不能大于最大秒数。'
  }
  if (
    !Number.isInteger(iMin) || iMin < 5 || iMin > 120 ||
    !Number.isInteger(iMean) || iMean < 5 || iMean > 120 ||
    !Number.isInteger(iMax) || iMax < 5 || iMax > 120
  ) {
    return '批量发送间隔需为 5–120 的整数秒。'
  }
  if (!(iMin <= iMean && iMean <= iMax)) {
    return '批量发送间隔需满足：最小 ≤ 均值 ≤ 最大。'
  }
  if (!Number.isInteger(dailyLimit) || dailyLimit < 1 || dailyLimit > 200) {
    return '每日发送上限需为 1–200 的整数。'
  }
  return null
}

function addSendWindow() {
  if (sendingPolicyForm.value.send_windows.length >= 4) return
  sendingPolicyForm.value.send_windows.push({ start: '19:00', end: '21:00' })
  sendingPolicyError.value = ''
}

function removeSendWindow(index: number) {
  if (sendingPolicyForm.value.send_windows.length <= 1) return
  sendingPolicyForm.value.send_windows.splice(index, 1)
  sendingPolicyError.value = ''
}

async function saveSendingPolicy() {
  const err = validateSendingPolicyForm(sendingPolicyForm.value)
  if (err) {
    sendingPolicyError.value = err
    ElMessage.error(err)
    return
  }
  sendingPolicyError.value = ''
  sendingPolicyLoading.value = true
  try {
    const payload: SendingPolicy = {
      ...sendingPolicyForm.value,
      send_windows: sendingPolicyForm.value.send_windows.map(win => ({
        start: win.start.trim(),
        end: win.end.trim(),
      })),
    }
    const saved = await saveSendingPolicyApi(payload)
    applySendingPolicyResponse(saved)
    notifyBossActivityChanged()
    ElMessage.success('发送安全策略已保存')
  } catch (e) {
    const message = e instanceof Error ? e.message : '发送安全策略保存失败'
    sendingPolicyError.value = message
    ElMessage.error(message)
  } finally {
    sendingPolicyLoading.value = false
  }
}

async function resetSendingPolicy() {
  sendingPolicyError.value = ''
  sendingPolicyLoading.value = true
  try {
    const reset = await resetSendingPolicyApi()
    applySendingPolicyResponse(reset)
    notifyBossActivityChanged()
    ElMessage.success('已恢复默认发送安全策略')
  } catch (e) {
    const message = e instanceof Error ? e.message : '恢复默认发送安全策略失败'
    sendingPolicyError.value = message
    ElMessage.error(message)
  } finally {
    sendingPolicyLoading.value = false
  }
}

onMounted(() => {
  void refreshSendingPolicy()
})
</script>

<template>
  <el-card shadow="never" class="sending-policy-card">
    <template #header>
      <div class="card-header">
        <b>发送安全策略</b>
        <span v-if="sendingPolicyState" class="source-badge">
          今日已发送 {{ sendingPolicyState.sent_today }} / {{ sendingPolicyState.daily_send_limit }}
        </span>
      </div>
    </template>
    <p class="note">配置开启浏览器连接器后，BOSS 打招呼与发送的允许时段、模拟浏览停留、批量发送间隔及每日发送上限。</p>
    <el-alert
      v-if="sendingPolicyState"
      class="policy-status-alert"
      :type="sendingPolicyState.window_status.allowed ? 'success' : 'warning'"
      :closable="false"
      :title="sendingPolicyState.window_status.message"
    />
    <div class="policy-switch-row">
      <span>启用发送时间窗口（默认开启）</span>
      <el-switch
        v-model="sendingPolicyForm.window_enabled"
        aria-label="启用发送时间窗口（默认开启）"
        @change="sendingPolicyError = ''"
      />
    </div>
    <div class="windows-section">
      <div class="windows-head">
        <span>允许发送时段（1 至 4 个，格式 HH:MM）</span>
        <el-button
          size="small"
          :disabled="sendingPolicyForm.send_windows.length >= 4"
          @click="addSendWindow"
        >
          添加时段
        </el-button>
      </div>
      <div
        v-for="(win, index) in sendingPolicyForm.send_windows"
        :key="index"
        class="window-row"
      >
        <el-input
          v-model="win.start"
          class="window-input"
          placeholder="09:00"
          :aria-label="`时段 ${index + 1} 开始时间`"
          @input="sendingPolicyError = ''"
        />
        <span class="window-sep">至</span>
        <el-input
          v-model="win.end"
          class="window-input"
          placeholder="12:00"
          :aria-label="`时段 ${index + 1} 结束时间`"
          @input="sendingPolicyError = ''"
        />
        <el-button
          size="small"
          :disabled="sendingPolicyForm.send_windows.length <= 1"
          @click="removeSendWindow(index)"
        >
          删除
        </el-button>
      </div>
    </div>
    <div class="policy-number-grid">
      <label class="policy-field">
        <span>发前浏览最小秒数（0–60）</span>
        <el-input-number
          v-model="sendingPolicyForm.browse_min_seconds"
          :min="0"
          :max="60"
          :step="1"
          controls-position="right"
          @change="sendingPolicyError = ''"
        />
      </label>
      <label class="policy-field">
        <span>发前浏览最大秒数（0–60）</span>
        <el-input-number
          v-model="sendingPolicyForm.browse_max_seconds"
          :min="0"
          :max="60"
          :step="1"
          controls-position="right"
          @change="sendingPolicyError = ''"
        />
      </label>
      <label class="policy-field">
        <span>批量发送最小间隔（秒，5–120）</span>
        <el-input-number
          v-model="sendingPolicyForm.interval_min_seconds"
          :min="5"
          :max="120"
          :step="1"
          controls-position="right"
          @change="sendingPolicyError = ''"
        />
      </label>
      <label class="policy-field">
        <span>批量发送均值间隔（秒，5–120）</span>
        <el-input-number
          v-model="sendingPolicyForm.interval_mean_seconds"
          :min="5"
          :max="120"
          :step="1"
          controls-position="right"
          @change="sendingPolicyError = ''"
        />
      </label>
      <label class="policy-field">
        <span>批量发送最大间隔（秒，5–120）</span>
        <el-input-number
          v-model="sendingPolicyForm.interval_max_seconds"
          :min="5"
          :max="120"
          :step="1"
          controls-position="right"
          @change="sendingPolicyError = ''"
        />
      </label>
      <label class="policy-field">
        <span>每日发送上限（岗/天，1–200）</span>
        <el-input-number
          v-model="sendingPolicyForm.daily_send_limit"
          :min="1"
          :max="200"
          :step="1"
          controls-position="right"
          @change="sendingPolicyError = ''"
        />
      </label>
    </div>
    <div class="actions">
      <el-button type="primary" :loading="sendingPolicyLoading" @click="saveSendingPolicy">保存策略</el-button>
      <el-button :loading="sendingPolicyLoading" @click="resetSendingPolicy">恢复默认</el-button>
    </div>
    <el-alert
      v-if="sendingPolicyError"
      class="card-alert"
      type="error"
      :closable="false"
      :title="sendingPolicyError"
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

.windows-section {
  margin-top: 14px;
  display: grid;
  gap: 10px;
}

.windows-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  font-weight: 600;
  color: #3d4b60;
}

.window-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.window-input {
  width: 120px;
}

.window-sep {
  color: #65738c;
  font-size: 13px;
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
