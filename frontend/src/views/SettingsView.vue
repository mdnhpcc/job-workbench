<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElAlert, ElCard, ElMessage, ElTabPane, ElTabs } from 'element-plus'
import WorkspaceModeCard from '../components/settings/WorkspaceModeCard.vue'
import SandboxEntryCard from '../components/settings/SandboxEntryCard.vue'
import ModelProviderCard from '../components/settings/ModelProviderCard.vue'
import ChromeCdpCard from '../components/settings/ChromeCdpCard.vue'
import CompanyBlacklistCard from '../components/settings/CompanyBlacklistCard.vue'
import ResumeDefaultsCard from '../components/settings/ResumeDefaultsCard.vue'
import SendingPolicyCard from '../components/settings/SendingPolicyCard.vue'
import ChatMonitorPolicyCard from '../components/settings/ChatMonitorPolicyCard.vue'
import PolicySettings from '../components/reviews/PolicySettings.vue'
import { policyState, reviewConfig } from '../api/reviews'
import { materialConfig } from '../api/materials'
import { sendingConfig } from '../api/sending'
import { WORKSPACE_MODE_EVENT, getWorkspaceMode } from '../api/settings'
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
const bossConnectorEnabled = ref(true)
const workspaceModeReady = ref(false)

function handleWorkspaceModeChanged(enabled: boolean) {
  bossConnectorEnabled.value = enabled
}

function handleWorkspaceModeEvent(event: Event) {
  const detail = (event as CustomEvent<{ boss_connector_enabled?: boolean }>).detail
  if (typeof detail?.boss_connector_enabled === 'boolean') {
    bossConnectorEnabled.value = detail.boss_connector_enabled
  }
}

onMounted(async () => {
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeEvent)
  }
  const modeState = await getWorkspaceMode().catch(() => null)
  if (modeState && typeof modeState.boss_connector_enabled === 'boolean') {
    bossConnectorEnabled.value = modeState.boss_connector_enabled
  }
  workspaceModeReady.value = true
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

onBeforeUnmount(() => {
  if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
    window.removeEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeEvent)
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
          <SandboxEntryCard />
          <WorkspaceModeCard @changed="handleWorkspaceModeChanged" />
          <ModelProviderCard />
          <ChromeCdpCard v-if="workspaceModeReady && bossConnectorEnabled" />
          <el-alert
            v-else-if="workspaceModeReady"
            type="info"
            :closable="false"
            title="纯净通用模式下无需配置 Chrome 调试口；如需使用四平台自动采集或 BOSS 浏览器发送，请在上方开启「四平台浏览器连接器」。"
          />
        </div>
      </el-tab-pane>
      <el-tab-pane label="评分、看板与简历" name="board">
        <div class="tab-stack">
          <el-card shadow="never">
            <template #header><b>看板与福利调整</b></template>
            <PolicySettings :state="policy" @saved="value => policy = value" />
          </el-card>
          <ResumeDefaultsCard />
          <CompanyBlacklistCard />
        </div>
      </el-tab-pane>
      <el-tab-pane label="发送与监测安全" name="safety" lazy>
        <div class="tab-stack">
          <el-alert
            v-if="workspaceModeReady && !bossConnectorEnabled"
            type="info"
            :closable="false"
            title="当前为纯净通用模式，以下 BOSS 发送与回复监测策略仅在开启浏览器连接器后生效；您仍可预先浏览或调整配置。"
          />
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
