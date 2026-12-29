<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCard, ElInput, ElMessage } from 'element-plus'
import {
  getChromeCdpConfig,
  saveChromeCdpConfig,
  testChromeCdp,
  type ChromeCdpConfig,
  type ChromeCdpTestResult,
} from '../../api/settings'

const cdpConfig = ref<ChromeCdpConfig | null>(null)
const cdpUrlInput = ref('http://127.0.0.1:9223')
const cdpLoading = ref(false)
const cdpTesting = ref(false)
const cdpTestResult = ref<ChromeCdpTestResult | null>(null)
const cdpValidationError = ref('')

const cdpSourceLabel = computed(() => {
  const source = cdpConfig.value?.source ?? 'default'
  if (source === 'saved') return '已保存设置'
  if (source === 'env') return '环境变量'
  return '默认值'
})

function validateLoopbackCdpInput(
  raw: string,
): { ok: true; url: string; port: number } | { ok: false; message: string } {
  const trimmed = raw.trim()
  if (!trimmed) {
    return { ok: false, message: '请输入本机回环调试地址（例如 http://127.0.0.1:9223）。' }
  }
  try {
    const parsed = new URL(trimmed)
    const port = parsed.port ? Number(parsed.port) : NaN
    if (
      parsed.protocol !== 'http:' ||
      (parsed.hostname !== '127.0.0.1' && parsed.hostname !== 'localhost') ||
      !Number.isInteger(port) ||
      port < 1 ||
      port > 65535 ||
      parsed.username ||
      parsed.password ||
      (parsed.pathname !== '' && parsed.pathname !== '/') ||
      parsed.search ||
      parsed.hash
    ) {
      return {
        ok: false,
        message: '仅支持本机回环地址 http://127.0.0.1:<端口> 或 http://localhost:<端口>。',
      }
    }
    return { ok: true, url: `http://${parsed.hostname}:${port}`, port }
  } catch {
    return { ok: false, message: '地址格式不正确，请输入例如 http://127.0.0.1:9223。' }
  }
}

const liveCdpPort = computed(() => {
  const validated = validateLoopbackCdpInput(cdpUrlInput.value)
  if (validated.ok) return validated.port
  const match = cdpUrlInput.value.trim().match(/:(\d{1,5})(?:\/|$)/)
  if (match) {
    const candidate = Number(match[1])
    if (Number.isInteger(candidate) && candidate >= 1 && candidate <= 65535) {
      return candidate
    }
  }
  return cdpConfig.value?.port ?? 9223
})

const osFamily = computed(() => cdpConfig.value?.os_family ?? 'windows')

const shellLabel = computed(() => {
  const provided = cdpConfig.value?.shell_label?.trim()
  if (provided) return provided
  if (osFamily.value === 'darwin') return '终端（Terminal）'
  if (osFamily.value === 'linux') return '终端（Shell）'
  return 'Windows PowerShell'
})

const launchCommandTitle = computed(() => {
  if (osFamily.value === 'windows' && !cdpConfig.value?.shell_label?.includes('终端')) {
    return 'PowerShell 专用 Chrome 启动命令'
  }
  return '终端专用 Chrome 启动命令'
})

const liveLaunchCommand = computed(() => {
  const port = liveCdpPort.value
  const template = cdpConfig.value?.launch_command
  if (template && /--remote-debugging-port=\d+/.test(template)) {
    return template.replace(/--remote-debugging-port=\d+/, `--remote-debugging-port=${port}`)
  }
  if (osFamily.value === 'darwin') {
    return `'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' --remote-debugging-port=${port} --user-data-dir=work/chrome-cdp-profile`
  }
  if (osFamily.value === 'linux') {
    return `google-chrome --remote-debugging-port=${port} --user-data-dir=work/chrome-cdp-profile`
  }
  return `Start-Process chrome -ArgumentList '--remote-debugging-port=${port}', '--user-data-dir="work\\chrome-cdp-profile"'`
})

const cdpTestAlertTitle = computed(() => {
  const result = cdpTestResult.value
  if (!result) return ''
  if (result.browser && !result.message.includes(result.browser)) {
    return `${result.message}（${result.browser}）`
  }
  return result.message
})

async function refreshChromeCdp() {
  try {
    const cfg = await getChromeCdpConfig()
    cdpConfig.value = cfg
    cdpUrlInput.value = cfg.cdp_url
    cdpValidationError.value = ''
  } catch {
    /* keep default fallback input when CDP config endpoint is unavailable */
  }
}

async function saveCdp() {
  const check = validateLoopbackCdpInput(cdpUrlInput.value)
  if (!check.ok) {
    cdpValidationError.value = check.message
    ElMessage.error(check.message)
    return
  }
  cdpValidationError.value = ''
  cdpLoading.value = true
  try {
    const saved = await saveChromeCdpConfig(check.url)
    cdpConfig.value = saved
    cdpUrlInput.value = saved.cdp_url
    cdpTestResult.value = null
    ElMessage.success('Chrome CDP 地址已保存')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : 'Chrome CDP 地址保存失败')
  } finally {
    cdpLoading.value = false
  }
}

async function resetCdp() {
  cdpValidationError.value = ''
  cdpLoading.value = true
  try {
    const saved = await saveChromeCdpConfig('')
    cdpConfig.value = saved
    cdpUrlInput.value = saved.cdp_url
    cdpTestResult.value = null
    ElMessage.success('已恢复默认 Chrome CDP 地址')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '恢复默认地址失败')
  } finally {
    cdpLoading.value = false
  }
}

async function testCdp() {
  const trimmed = cdpUrlInput.value.trim()
  let targetUrl: string | undefined
  if (trimmed) {
    const check = validateLoopbackCdpInput(trimmed)
    if (!check.ok) {
      cdpValidationError.value = check.message
      ElMessage.error(check.message)
      return
    }
    targetUrl = check.url
  }
  cdpValidationError.value = ''
  cdpTesting.value = true
  try {
    cdpTestResult.value = await testChromeCdp(targetUrl)
  } catch (e) {
    cdpTestResult.value = {
      ok: false,
      status: 'request_failed',
      cdp_url: targetUrl ?? cdpConfig.value?.cdp_url ?? 'http://127.0.0.1:9223',
      browser: '',
      boss_tab_open: false,
      boss_tab_count: 0,
      message: e instanceof Error ? e.message : 'Chrome 调试口连接测试失败',
    }
  } finally {
    cdpTesting.value = false
  }
}

async function copyLaunchCommand() {
  try {
    if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) {
      throw new Error('CLIPBOARD_UNAVAILABLE')
    }
    await navigator.clipboard.writeText(liveLaunchCommand.value)
    ElMessage.success('启动命令已复制')
  } catch {
    ElMessage.error('当前环境不支持自动复制，请手动复制上方命令')
  }
}

onMounted(() => {
  void refreshChromeCdp()
})
</script>

<template>
  <el-card shadow="never">
    <template #header>
      <div class="cdp-header">
        <b>本地 Chrome 连接</b>
        <span class="source-badge">当前来源：{{ cdpSourceLabel }}</span>
      </div>
    </template>
    <p class="note">仅连接本机回环 Chrome 调试口（默认 http://127.0.0.1:9223），用于采集与发送复核。</p>
    <el-input
      v-model="cdpUrlInput"
      placeholder="http://127.0.0.1:9223"
      @input="cdpValidationError = ''"
    />
    <div class="actions">
      <el-button type="primary" :loading="cdpLoading" @click="saveCdp">保存地址</el-button>
      <el-button :loading="cdpTesting" @click="testCdp">测试连接</el-button>
      <el-button :loading="cdpLoading" @click="resetCdp">恢复默认</el-button>
    </div>
    <el-alert
      v-if="cdpValidationError"
      class="card-alert"
      type="error"
      :closable="false"
      :title="cdpValidationError"
    />
    <el-alert
      v-if="cdpTestResult"
      class="card-alert"
      :type="cdpTestResult.ok ? 'success' : 'error'"
      :closable="false"
      :title="cdpTestAlertTitle"
    />
    <div class="launch-hint">
      <div class="launch-hint-head">
        <span>{{ launchCommandTitle }}（端口 {{ liveCdpPort }}）</span>
        <el-button size="small" @click="copyLaunchCommand">复制命令</el-button>
      </div>
      <code class="launch-code">{{ liveLaunchCommand }}</code>
      <ol class="launch-steps">
        <li>点击右侧「复制命令」，打开 {{ shellLabel }} 粘贴并回车，启动专用 Chrome 窗口；</li>
        <li>在弹出的专用 Chrome 中打开 BOSS 直聘网页版（https://www.zhipin.com）并完成登录，使用期间请保持该窗口开启，不要手动关闭；也可在同一窗口登录猎聘（https://www.liepin.com）、前程无忧（https://we.51job.com）、智联招聘（https://www.zhaopin.com）等平台；</li>
        <li>回到本页点击「测试连接」，显示连通后即可正常进行岗位采集、发送与回复监测。</li>
      </ol>
    </div>
  </el-card>
</template>

<style scoped>
.el-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}

.cdp-header {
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

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 16px;
}

.card-alert {
  margin-top: 14px;
}

.launch-hint {
  margin-top: 16px;
  padding: 12px 14px;
  background: #f6f9fd;
  border: 1px solid #dbe4f0;
  border-radius: 8px;
}

.launch-hint-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 600;
  color: #3d4b60;
}

.launch-code {
  display: block;
  padding: 8px 10px;
  font-family: Consolas, "Courier New", monospace;
  font-size: 12px;
  color: #17233d;
  background: #fff;
  border: 1px solid #e2e9f3;
  border-radius: 6px;
  word-break: break-all;
}

.launch-steps {
  margin: 10px 0 0;
  padding-left: 18px;
  display: grid;
  gap: 4px;
  font-size: 12.5px;
  line-height: 1.6;
  color: #475569;
}
</style>
