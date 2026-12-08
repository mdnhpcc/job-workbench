<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElAlert, ElCard, ElMessage, ElTabPane, ElTabs } from 'element-plus'
import ModelProviderCard from '../components/settings/ModelProviderCard.vue'
import ChromeCdpCard from '../components/settings/ChromeCdpCard.vue'
import CompanyBlacklistCard from '../components/settings/CompanyBlacklistCard.vue'
import SendingPolicyCard from '../components/settings/SendingPolicyCard.vue'
import ChatMonitorPolicyCard from '../components/settings/ChatMonitorPolicyCard.vue'
import PolicySettings from '../components/reviews/PolicySettings.vue'
import { policyState, reviewConfig } from '../api/reviews'
import { materialConfig } from '../api/materials'
import { sendingConfig } from '../api/sending'
import type { PolicyState } from '../types/reviews'
import { runtimeModeLabel } from '../utils/labels'
import { readSessionState, writeSessionState } from '../utils/viewState'

type SettingsTab = 'connect' | 'board' | 'safety'
const SETTINGS_TAB_KEY = 'jw:view:settings-tab'
const VALID_SETTINGS_TABS = new Set<SettingsTab>(['connect', 'board', 'safety'])

function parseExplicitSettingsTab(raw: unknown): SettingsTab | null {
  const value = typeof raw === 'string' ? raw : ''
  return VALID_SETTINGS_TABS.has(value as SettingsTab) ? (value as SettingsTab) : null
}

function resolveInitialSettingsTab(raw: unknown): SettingsTab {
  const explicit = parseExplicitSettingsTab(raw)
  if (explicit) {
    writeSessionState(SETTINGS_TAB_KEY, explicit)
    return explicit
  }
  const saved = readSessionState<string>(SETTINGS_TAB_KEY, 'connect')
  return parseExplicitSettingsTab(saved) ?? 'connect'
}

const route = useRoute()
const router = useRouter()
const activeTab = ref<SettingsTab>(resolveInitialSettingsTab(route.query.tab))

watch(
  () => route.query.tab,
  value => {
    const explicit = parseExplicitSettingsTab(value)
    if (explicit) {
      activeTab.value = explicit
      writeSessionState(SETTINGS_TAB_KEY, explicit)
      return
    }
    const saved = readSessionState<string>(SETTINGS_TAB_KEY, 'connect')
    activeTab.value = parseExplicitSettingsTab(saved) ?? 'connect'
  },
)

function handleTabChange(name: string | number) {
  const next = parseExplicitSettingsTab(name) ?? 'connect'
  activeTab.value = next
  writeSessionState(SETTINGS_TAB_KEY, next)
  if (route.query.tab !== next) {
    void router.replace({ query: { ...route.query, tab: next } })
  }
}

const policy = ref<PolicyState | null>(null)
const adapterMode = ref<'production' | 'fixture' | 'disabled' | null>(null)
const modeMessage = ref(`运行模式：${runtimeModeLabel('disabled')}。模型和发送适配器已禁用。`)

onMounted(async () => {
  try {
    const [policyValue, reviews, materials, sending] = await Promise.all([
      policyState(),
      reviewConfig(),
      materialConfig(),
      sendingConfig(),
    ])
    policy.value = policyValue
    adapterMode.value = reviews.mode as 'production' | 'fixture' | 'disabled'
    const modeDetail =
      adapterMode.value === 'production'
        ? '模型调用使用本地 Key；发送连接本地 Chrome，并保留人工确认。'
        : adapterMode.value === 'fixture'
          ? '只使用离线虚构夹具。'
          : '模型和发送适配器已禁用。'
    modeMessage.value = `运行模式：${runtimeModeLabel(adapterMode.value)}。${modeDetail}`
    if (materials.mode !== reviews.mode || sending.mode !== reviews.mode) {
      ElMessage.error('运行模式配置不一致')
    }
  } catch {
    /* owning page reports actionable errors */
  }
})
</script>

<template>
  <section class="settings">
    <el-alert
      v-if="adapterMode === 'disabled'"
      type="warning"
      :closable="false"
      :title="modeMessage"
    />
    <el-tabs v-model="activeTab" class="settings-tabs" @tab-change="handleTabChange">
      <el-tab-pane label="连接与模型" name="connect">
        <div class="tab-stack">
          <ModelProviderCard />
          <ChromeCdpCard />
        </div>
      </el-tab-pane>
      <el-tab-pane label="评分与看板" name="board">
        <div class="tab-stack">
          <el-card shadow="never">
            <template #header><b>看板与福利调整</b></template>
            <PolicySettings :state="policy" @saved="value => policy = value" />
          </el-card>
          <CompanyBlacklistCard />
        </div>
      </el-tab-pane>
      <el-tab-pane label="发送与监测安全" name="safety">
        <div class="tab-stack">
          <SendingPolicyCard />
          <ChatMonitorPolicyCard />
        </div>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<style scoped>
.settings {
  max-width: 960px;
  margin: 0 auto;
  display: grid;
  gap: 16px;
}

.settings-tabs {
  padding: 18px 22px 22px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
}

.tab-stack {
  display: grid;
  gap: 18px;
  padding-top: 6px;
}

.el-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}
</style>
