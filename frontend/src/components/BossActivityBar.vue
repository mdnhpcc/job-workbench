<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElOption, ElSelect } from 'element-plus'
import {
  ACTIVITY_PLATFORM_CHANGE_EVENT,
  BOSS_ACTIVITY_EVENT,
  clearRiskCooldown,
  getBossDailyActivity,
  notifyBossActivityChanged,
  type ActivityPlatformSummary,
  type BossDailyActivity,
  type RiskCooldownStatus,
} from '../api/settings'
import { platformLabel, riskCooldownModuleLabel, riskCooldownReasonLabel } from '../utils/labels'
import { useVisibilityPoll } from '../utils/visibilityPoll'

const DEFAULT_PLATFORM_OPTIONS: ActivityPlatformSummary[] = [
  { platform: 'boss', display_name: 'BOSS直聘', supports_sending: true, cooldown_active: false },
  { platform: 'liepin', display_name: '猎聘', supports_sending: false, cooldown_active: false },
  { platform: '51job', display_name: '前程无忧', supports_sending: false, cooldown_active: false },
  { platform: 'zhilian', display_name: '智联招聘', supports_sending: false, cooldown_active: false },
]

const route = useRoute()
const selectedPlatform = ref('boss')
const lastPlatforms = ref<ActivityPlatformSummary[]>([])
const data = ref<BossDailyActivity | null>(null)
const loading = ref(false)
const clearingCooldown = ref(false)
const loadFailed = ref(false)
let requestSeq = 0
let disposed = false

const platformOptions = computed<ActivityPlatformSummary[]>(() => {
  if (data.value?.platforms?.length) return data.value.platforms
  if (lastPlatforms.value.length) return lastPlatforms.value
  return DEFAULT_PLATFORM_OPTIONS
})

const activePlatformLabel = computed(() => {
  const matched = platformOptions.value.find(item => item.platform === selectedPlatform.value)
  if (matched) return matched.display_name
  if (data.value?.display_name) return data.value.display_name
  return platformLabel(selectedPlatform.value)
})

const otherCooldownPlatforms = computed(() =>
  platformOptions.value.filter(
    item => item.platform !== selectedPlatform.value && item.cooldown_active,
  ),
)

const otherCooldownTooltip = computed(() => {
  if (!otherCooldownPlatforms.value.length) return ''
  const names = otherCooldownPlatforms.value.map(item => item.display_name).join('、')
  return `${names}正处于风控冷却中，可切换查看或解除`
})

function formatOptionLabel(item: ActivityPlatformSummary): string {
  return `今日 ${item.display_name} 交互${item.cooldown_active ? '（冷却中）' : ''}`
}

function formatCooldownText(cooldown: RiskCooldownStatus): string {
  const source = riskCooldownModuleLabel(cooldown.module)
  const reason = riskCooldownReasonLabel(cooldown.reason_code, selectedPlatform.value)
  const mins = Math.max(1, Number(cooldown.remaining_minutes || 0))
  return `风控冷却中（${source} · ${reason}，剩 ${mins} 分钟）`
}

async function handleClearCooldown() {
  if (clearingCooldown.value) return
  const targetPlatform = selectedPlatform.value
  clearingCooldown.value = true
  try {
    const nextCooldown = await clearRiskCooldown(targetPlatform)
    if (!disposed && selectedPlatform.value === targetPlatform && data.value) {
      data.value = { ...data.value, risk_cooldown: nextCooldown }
    }
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
      notifyBossActivityChanged()
    } else {
      await load(true)
    }
  } catch (err) {
    if (!disposed) {
      ElMessage.error(
        err instanceof Error && err.message ? err.message : '解除冷却失败，请稍后重试',
      )
    }
  } finally {
    if (!disposed) {
      clearingCooldown.value = false
    }
  }
}

async function load(silent = false) {
  const seq = ++requestSeq
  const targetPlatform = selectedPlatform.value
  if (!silent) loading.value = true
  try {
    const next = await getBossDailyActivity(targetPlatform)
    if (!disposed && seq === requestSeq && targetPlatform === selectedPlatform.value) {
      data.value = next
      if (next.platforms?.length) {
        lastPlatforms.value = next.platforms
      }
      loadFailed.value = false
    }
  } catch {
    if (!disposed && seq === requestSeq && targetPlatform === selectedPlatform.value && (!silent || data.value === null)) {
      loadFailed.value = true
    }
  } finally {
    if (!disposed && seq === requestSeq) {
      loading.value = false
    }
  }
}

function switchPlatform(nextPlatform: string) {
  const clean = (nextPlatform || '').trim().toLowerCase()
  if (!clean || clean === selectedPlatform.value) return
  if (!platformOptions.value.some(item => item.platform === clean)) return
  selectedPlatform.value = clean
  data.value = null
  loadFailed.value = false
  void load(false)
}

function onPlatformSelectChange(nextValue: string | number) {
  switchPlatform(String(nextValue))
}

const handleActivityEvent = () => {
  void load(true)
}

const handleActivityPlatformEvent = (event: Event) => {
  const nextPlatform = (event as CustomEvent<{ platform?: string }>).detail?.platform
  if (typeof nextPlatform === 'string') {
    switchPlatform(nextPlatform)
  }
}

useVisibilityPoll(() => load(true), 30_000)

watch(
  () => route.fullPath,
  () => {
    void load()
  },
)

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener(BOSS_ACTIVITY_EVENT, handleActivityEvent)
    window.addEventListener(ACTIVITY_PLATFORM_CHANGE_EVENT, handleActivityPlatformEvent)
  }
  void load()
})

onBeforeUnmount(() => {
  disposed = true
  if (typeof window !== 'undefined') {
    window.removeEventListener(BOSS_ACTIVITY_EVENT, handleActivityEvent)
    window.removeEventListener(ACTIVITY_PLATFORM_CHANGE_EVENT, handleActivityPlatformEvent)
  }
})
</script>

<template>
  <div
    class="boss-activity-bar"
    :data-platform="selectedPlatform"
    :aria-label="selectedPlatform === 'boss' ? '今日 BOSS 交互' : `今日 ${activePlatformLabel} 交互`"
  >
    <div class="platform-select-wrap">
      <el-select
        :model-value="selectedPlatform"
        size="small"
        class="platform-select"
        popper-class="activity-platform-popper"
        aria-label="切换今日交互平台"
        @update:model-value="onPlatformSelectChange"
      >
        <el-option
          v-for="item in platformOptions"
          :key="item.platform"
          :value="item.platform"
          :label="formatOptionLabel(item)"
        />
      </el-select>
      <span
        v-if="otherCooldownPlatforms.length"
        class="cross-platform-cooldown-dot"
        :title="otherCooldownTooltip"
        :aria-label="otherCooldownTooltip"
      />
    </div>
    <template v-if="data">
      <span class="activity-chip" :class="`level-${data.list_level}`">
        列表 {{ data.list_used }}/{{ data.list_limit }}
      </span>
      <span class="activity-chip" :class="`level-${data.detail_level}`">
        详情 {{ data.detail_used }}/{{ data.detail_limit }}
      </span>
      <span class="activity-chip level-normal">
        入库 {{ data.jobs_added_today }} 岗
      </span>
      <span
        v-if="data.supports_sending !== false"
        class="activity-chip"
        :class="`level-${data.sent_level}`"
      >
        已发送 {{ data.sent_today }}/{{ data.sent_limit }}
      </span>
      <span
        v-if="data.risk_cooldown?.active"
        class="activity-chip level-danger risk-cooldown-chip"
        :title="data.risk_cooldown.message"
      >
        {{ formatCooldownText(data.risk_cooldown) }}
      </span>
      <button
        v-if="data.risk_cooldown?.active"
        type="button"
        class="cooldown-clear-btn"
        :disabled="clearingCooldown"
        @click="handleClearCooldown"
      >
        {{ clearingCooldown ? '解除中…' : '解除冷却' }}
      </button>
    </template>
    <span v-else-if="loadFailed" class="activity-fallback">统计暂不可用</span>
    <span v-else class="activity-fallback">读取中…</span>
    <button
      type="button"
      class="activity-refresh"
      :disabled="loading"
      @click="() => load(false)"
    >
      刷新
    </button>
  </div>
</template>

<style scoped>
.boss-activity-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.platform-select-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.platform-select {
  width: 192px;
}

.platform-select :deep(.el-select__wrapper) {
  min-height: 28px;
  padding: 2px 10px 2px 12px;
  font-size: 12px;
  font-weight: 600;
  color: #334155;
  background: #ffffff;
  border-radius: 999px;
  box-shadow: 0 0 0 1px #d4e2f7 inset;
  transition: box-shadow 0.16s ease, background-color 0.16s ease;
}

.platform-select :deep(.el-select__wrapper:hover),
.platform-select :deep(.el-select__wrapper.is-focused) {
  box-shadow: 0 0 0 1px #93c5fd inset, 0 0 0 2px rgb(37 99 235 / 10%);
}

.platform-select :deep(.el-select__selected-item) {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
}

.platform-select :deep(.el-select__caret) {
  color: #64748b;
}

.cross-platform-cooldown-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #dc2626;
  box-shadow: 0 0 0 2px #fee2e2;
  cursor: help;
  flex-shrink: 0;
}

.activity-label {
  color: #64748b;
  font-size: 12px;
  font-weight: 600;
}

.activity-chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
  border-radius: 999px;
  border: 1px solid #dce6f5;
  background: #f4f7fc;
  color: #334155;
  font-variant-numeric: tabular-nums;
}

.activity-chip.level-warning {
  background: #fffbeb;
  border-color: #fde68a;
  color: #b45309;
}

.activity-chip.level-danger {
  background: #fef2f2;
  border-color: #fecaca;
  color: #b91c1c;
}

.activity-fallback {
  color: #64748b;
  font-size: 12px;
}

.activity-refresh {
  padding: 4px 11px;
  font-size: 12px;
  font-weight: 600;
  color: #2563eb;
  background: #ffffff;
  border: 1px solid #d4e2f7;
  border-radius: 999px;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease;
}

.activity-refresh:hover:not(:disabled) {
  background: #eff6ff;
  border-color: #bfdbfe;
}

.activity-refresh:disabled {
  opacity: 0.6;
  cursor: default;
}

.risk-cooldown-chip {
  font-weight: 700;
}

.cooldown-clear-btn {
  padding: 4px 11px;
  font-size: 12px;
  font-weight: 600;
  color: #b91c1c;
  background: #fff5f5;
  border: 1px solid #fca5a5;
  border-radius: 999px;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease;
}

.cooldown-clear-btn:hover:not(:disabled) {
  background: #fee2e2;
  border-color: #f87171;
}

.cooldown-clear-btn:disabled {
  opacity: 0.6;
  cursor: default;
}
</style>
