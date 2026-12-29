<script setup lang="ts">
import { ElConfigProvider, ElMenu, ElMenuItem } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { routes } from './router'
import BossActivityBar from './components/BossActivityBar.vue'
import ManualJobPasteDialog from './components/collection/ManualJobPasteDialog.vue'
import SandboxBanner from './components/SandboxBanner.vue'
import { SANDBOX_STATE_EVENT, getSandboxStatus, type SandboxStatus } from './api/sandbox'
import { WORKSPACE_MODE_EVENT, getWorkspaceMode } from './api/settings'
import { OPEN_MANUAL_PASTE_EVENT } from './utils/manualPasteEvents'

const route = useRoute()
const router = useRouter()
const navigationRoutes = routes.filter(item => item.meta?.title)
const currentTitle = computed(() => String(route.meta.title ?? '求职工作台'))
const currentSubtitle = computed(() => String(route.meta.subtitle ?? ''))
const bossConnectorEnabled = ref(true)
const workspaceModeReady = ref(false)
const pasteDialogOpen = ref(false)
const sandboxStatus = ref<SandboxStatus | null>(null)
const sandboxViewKey = ref(0)

function handleWorkspaceModeChanged(event: Event) {
  const detail = (event as CustomEvent<{ boss_connector_enabled?: boolean }>).detail
  if (typeof detail?.boss_connector_enabled === 'boolean') {
    bossConnectorEnabled.value = detail.boss_connector_enabled
  }
}

async function handleSandboxStateChanged(event: Event) {
  const detail = (event as CustomEvent<SandboxStatus>).detail
  if (detail && typeof detail.active === 'boolean') {
    sandboxStatus.value = detail
  } else {
    sandboxStatus.value = await getSandboxStatus().catch(() => null)
  }
  const mode = await getWorkspaceMode().catch(() => null)
  if (mode && typeof mode.boss_connector_enabled === 'boolean') {
    bossConnectorEnabled.value = mode.boss_connector_enabled
  }
  sandboxViewKey.value += 1
}

function handleOpenManualPaste() {
  pasteDialogOpen.value = true
}

onMounted(async () => {
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeChanged)
    window.addEventListener(SANDBOX_STATE_EVENT, handleSandboxStateChanged)
    window.addEventListener(OPEN_MANUAL_PASTE_EVENT, handleOpenManualPaste)
  }
  const [mode, sbStatus] = await Promise.all([
    getWorkspaceMode().catch(() => null),
    getSandboxStatus().catch(() => null),
  ])
  if (mode && typeof mode.boss_connector_enabled === 'boolean') {
    bossConnectorEnabled.value = mode.boss_connector_enabled
  }
  if (sbStatus && typeof sbStatus.active === 'boolean') {
    sandboxStatus.value = sbStatus
  }
  workspaceModeReady.value = true
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
    window.removeEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeChanged)
    window.removeEventListener(SANDBOX_STATE_EVENT, handleSandboxStateChanged)
    window.removeEventListener(OPEN_MANUAL_PASTE_EVENT, handleOpenManualPaste)
  }
})
</script>

<template>
  <el-config-provider :locale="zhCn">
    <div class="app-shell">
      <aside class="sidebar">
        <div class="brand-block">
          <div class="brand-mark">职</div>
          <div>
            <strong>求职工作台</strong>
            <small>单用户通用版</small>
          </div>
        </div>
        <el-menu
          class="side-nav"
          :default-active="route.path"
          @select="(path: string) => router.push(path)"
        >
          <el-menu-item v-for="item in navigationRoutes" :key="item.path" :index="item.path">
            <svg
              v-if="item.path === '/overview'"
              class="nav-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <rect x="3" y="3" width="7" height="7" rx="1.5" />
              <rect x="14" y="3" width="7" height="7" rx="1.5" />
              <rect x="3" y="14" width="7" height="7" rx="1.5" />
              <rect x="14" y="14" width="7" height="7" rx="1.5" />
            </svg>
            <svg
              v-else-if="item.path === '/candidates'"
              class="nav-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <circle cx="12" cy="8" r="4" />
              <path d="M4 20c0-3.5 3.6-6 8-6s8 2.5 8 6" />
            </svg>
            <svg
              v-else-if="item.path === '/jobs'"
              class="nav-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <svg
              v-else-if="item.path === '/screening'"
              class="nav-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <path d="M4 5h16l-6 7v6l-4 2v-8L4 5Z" />
            </svg>
            <svg
              v-else-if="item.path === '/board'"
              class="nav-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <rect x="3" y="4" width="5" height="16" rx="1.5" />
              <rect x="10" y="4" width="5" height="11" rx="1.5" />
              <rect x="17" y="4" width="4" height="14" rx="1.5" />
            </svg>
            <svg
              v-else-if="item.path === '/diagnostics'"
              class="nav-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <polyline points="22 12 18 12 15 20 9 4 6 12 2 12" />
            </svg>
            <svg
              v-else
              class="nav-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 0 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 0 1-4 0v-.2a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 0 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 0 1 0-4h.2a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 0 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 0 1 4 0v.2a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 0 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 0 1 0 4h-.2a1.7 1.7 0 0 0-1.5 1Z" />
            </svg>
            <span>{{ item.meta?.title }}</span>
          </el-menu-item>
        </el-menu>
        <a
          class="github-star-card"
          href="https://github.com/mdnhpcc/job-workbench"
          target="_blank"
          rel="noopener noreferrer"
        >
          <div class="github-star-head">
            <span class="github-star-badge" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="currentColor" class="github-star-icon">
                <path
                  d="M12 2.5l2.92 5.91 6.53.95-4.72 4.6 1.11 6.5L12 17.39 6.16 20.46l1.11-6.5-4.72-4.6 6.53-.95L12 2.5Z"
                />
              </svg>
            </span>
            <strong class="github-star-title">觉得好用？点个 Star</strong>
          </div>
          <p class="github-star-desc">开源免费，欢迎在 GitHub 点亮支持项目持续迭代</p>
          <span class="github-star-cta">前往 GitHub 支持 →</span>
        </a>
      </aside>
      <section class="workspace-shell">
        <SandboxBanner :status="sandboxStatus" />
        <header class="statusbar">
          <div class="topbar-title-group">
            <strong>{{ currentTitle }}</strong>
            <small v-if="currentSubtitle" class="topbar-subtitle">{{ currentSubtitle }}</small>
          </div>
          <BossActivityBar v-if="workspaceModeReady && bossConnectorEnabled" :key="sandboxViewKey" />
        </header>
        <main class="main"><router-view :key="sandboxViewKey" /></main>
      </section>
    </div>
    <ManualJobPasteDialog v-model="pasteDialogOpen" />
  </el-config-provider>
</template>
