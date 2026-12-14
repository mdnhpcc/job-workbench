<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  BOSS_ACTIVITY_EVENT,
  getBossDailyActivity,
  type BossDailyActivity,
} from '../api/settings'
import { useVisibilityPoll } from '../utils/visibilityPoll'

const route = useRoute()
const data = ref<BossDailyActivity | null>(null)
const loading = ref(false)
const loadFailed = ref(false)
let requestSeq = 0
let disposed = false

async function load(silent = false) {
  const seq = ++requestSeq
  if (!silent) loading.value = true
  try {
    const next = await getBossDailyActivity()
    if (!disposed && seq === requestSeq) {
      data.value = next
      loadFailed.value = false
    }
  } catch {
    if (!disposed && seq === requestSeq && (!silent || data.value === null)) {
      loadFailed.value = true
    }
  } finally {
    if (!disposed && seq === requestSeq) {
      loading.value = false
    }
  }
}

const handleActivityEvent = () => {
  void load(true)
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
  }
  void load()
})

onBeforeUnmount(() => {
  disposed = true
  if (typeof window !== 'undefined') {
    window.removeEventListener(BOSS_ACTIVITY_EVENT, handleActivityEvent)
  }
})
</script>

<template>
  <div class="boss-activity-bar" aria-label="今日 BOSS 交互">
    <span class="activity-label">今日 BOSS 交互</span>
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
      <span class="activity-chip" :class="`level-${data.sent_level}`">
        已发送 {{ data.sent_today }}/{{ data.sent_limit }}
      </span>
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
</style>
