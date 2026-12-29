<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { ElAlert, ElButton, ElCard, ElEmpty, ElMessage, ElProgress, ElSkeleton, ElTag } from 'element-plus'
import { getOverviewSummary, type OverviewModelUsageBucket, type OverviewSummary } from '../api/overview'
import { enterSandbox } from '../api/sandbox'
import { BOSS_ACTIVITY_EVENT, WORKSPACE_MODE_EVENT } from '../api/settings'
import { openBossChat } from '../components/board/boardHelpers'
import { formatDateTime } from '../utils/labels'
import { MANUAL_JOB_INGESTED_EVENT, openManualPasteDialog } from '../utils/manualPasteEvents'
import { useVisibilityPoll } from '../utils/visibilityPoll'

const router = useRouter()
const summary = ref<OverviewSummary | null>(null)
const loading = ref(true)
const error = ref('')

let disposed = false

async function load(silent = false) {
  if (!silent) {
    loading.value = summary.value === null
    error.value = ''
  }
  try {
    const data = await getOverviewSummary()
    if (!disposed) {
      summary.value = data
      error.value = ''
    }
  } catch (err) {
    if (!disposed && (!silent || summary.value === null)) {
      error.value = err instanceof Error ? err.message : '总览数据读取失败'
    }
  } finally {
    if (!disposed && !silent) {
      loading.value = false
    }
  }
}

const handleActivityRefresh = () => {
  void load(true)
}

const handleWorkspaceModeRefresh = (event: Event) => {
  const detail = (event as CustomEvent<{ boss_connector_enabled?: boolean }>).detail
  if (typeof detail?.boss_connector_enabled === 'boolean' && summary.value) {
    summary.value = {
      ...summary.value,
      readiness: {
        ...summary.value.readiness,
        boss_connector_enabled: detail.boss_connector_enabled,
      },
    }
  }
  void load(true)
}

useVisibilityPoll(() => load(true), 30_000)

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener(BOSS_ACTIVITY_EVENT, handleActivityRefresh)
    window.addEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeRefresh)
    window.addEventListener(MANUAL_JOB_INGESTED_EVENT, handleActivityRefresh)
  }
  void load()
})

onBeforeUnmount(() => {
  disposed = true
  if (typeof window !== 'undefined') {
    window.removeEventListener(BOSS_ACTIVITY_EVENT, handleActivityRefresh)
    window.removeEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeRefresh)
    window.removeEventListener(MANUAL_JOB_INGESTED_EVENT, handleActivityRefresh)
  }
})

const bossConnectorEnabled = computed(() => summary.value?.readiness.boss_connector_enabled !== false)

const onboardingDismissed = ref(false)
const showProviderGuide = ref(false)
const enteringSandbox = ref(false)
const sandboxError = ref('')
const usageRange = ref<'all_time' | 'last_7_days'>('all_time')

async function handleEnterSandbox() {
  if (enteringSandbox.value) return
  enteringSandbox.value = true
  sandboxError.value = ''
  try {
    await enterSandbox()
    ElMessage.success('已进入「林清远」隔离体验沙盒')
  } catch (err) {
    const message = err instanceof Error ? err.message : '进入体验沙盒失败'
    sandboxError.value = message
    ElMessage.error(message)
  } finally {
    enteringSandbox.value = false
  }
}

const DEFAULT_PRICING_NOTE =
  '按常见 DeepSeek 参考单价估算（缓存命中 ¥0.2/百万、未命中输入 ¥2/百万、输出 ¥3/百万），未计入空闲时段折扣及不同模型/服务商差价，实际费用请以所用模型服务商账单为准。'

const EMPTY_USAGE_BUCKET: OverviewModelUsageBucket = {
  call_count: 0,
  success_count: 0,
  failed_count: 0,
  prompt_tokens: 0,
  prompt_cache_hit_tokens: 0,
  prompt_cache_miss_tokens: 0,
  completion_tokens: 0,
  total_tokens: 0,
  reasoning_tokens: 0,
  by_stage: {},
  by_model: {},
  cache_hit_rate: 0,
  estimated_cost_cny: 0,
  estimated_saved_cny: 0,
}

const activeUsageBucket = computed<OverviewModelUsageBucket>(() => {
  const bucket = summary.value?.model_usage?.[usageRange.value]
  if (!bucket) return EMPTY_USAGE_BUCKET
  return {
    ...EMPTY_USAGE_BUCKET,
    ...bucket,
  }
})

const usagePricingNote = computed(
  () => summary.value?.model_usage?.pricing_reference?.note || DEFAULT_PRICING_NOTE,
)

function safeNumber(value: unknown): number {
  const num = Number(value)
  return Number.isFinite(num) && num > 0 ? num : 0
}

function formatInt(value: unknown): string {
  return Math.round(safeNumber(value)).toLocaleString('en-US')
}

function formatRatePercent(rate: unknown): string {
  return `${(safeNumber(rate) * 100).toFixed(1)}%`
}

function formatCny(value: unknown): string {
  return `¥${safeNumber(value).toFixed(4)}`
}

const needsReadinessAlert = computed(() => {
  const s = summary.value
  if (!s) return false
  return !s.readiness.profile_ready || !s.readiness.api_key_configured
})

const showOnboardingCard = computed(() => {
  const s = summary.value
  if (!s || onboardingDismissed.value || s.readiness.sandbox_active === true) return false
  return !s.readiness.profile_ready || !s.readiness.api_key_configured || s.funnel.active_jobs === 0
})

const readinessNoticeText = computed(() => {
  const s = summary.value
  if (!s) return ''
  const missing: string[] = []
  if (!s.readiness.facts_saved) missing.push('候选人事实资料')
  if (!s.readiness.preferences_saved) missing.push('求职偏好')
  if (s.readiness.selection_saved === false) missing.push('简历选择确认')
  if (!s.readiness.api_key_configured) missing.push('模型 API Key')
  return `开始前建议先补齐：${missing.join('、')}`
})

const passRateLabel = computed(() => {
  const s = summary.value
  if (!s || s.funnel.screened_jobs <= 0) return '0%'
  return `${Math.round(s.funnel.pass_rate * 100)}%`
})

const replyRateLabel = computed(() => {
  const s = summary.value
  if (!s || s.funnel.contacted_jobs <= 0) return '0%'
  return `${Math.round(s.funnel.reply_rate * 100)}%`
})

const funnelStages = computed(() => {
  const s = summary.value
  if (!s) return []
  const base = Math.max(s.funnel.active_jobs, s.funnel.screened_jobs, 1)
  const items = [
    { key: 'active', label: '在招岗位', count: s.funnel.active_jobs, color: '#2563eb' },
    { key: 'screened', label: '已精筛', count: s.funnel.screened_jobs, color: '#3b82f6' },
    { key: 'passed', label: '精筛通过', count: s.funnel.passed_jobs, color: '#0ea5e9' },
    { key: 'contacted', label: '已联系', count: s.funnel.contacted_jobs, color: '#6366f1' },
    { key: 'replied', label: '已回复', count: s.funnel.replied_jobs, color: '#10b981' },
    { key: 'interviewable', label: '可面试', count: s.funnel.status_counts.interviewable, color: '#059669' },
    { key: 'offer', label: '已拿 Offer', count: s.funnel.status_counts.offer ?? 0, color: '#d97706' },
  ]
  return items.map(item => ({
    ...item,
    percent: Math.min(100, Math.round((item.count / base) * 100)),
  }))
})

function progressPercent(used: number, limit: number): number {
  if (!limit || limit <= 0) return 0
  return Math.min(100, Math.round((used / limit) * 100))
}

function progressStatus(level: 'normal' | 'warning' | 'danger'): '' | 'warning' | 'exception' {
  if (level === 'danger') return 'exception'
  if (level === 'warning') return 'warning'
  return ''
}
</script>

<template>
  <section class="overview">
    <el-alert v-if="error" type="error" :closable="false" :title="error" />

    <el-card
      v-if="showOnboardingCard && summary"
      shadow="never"
      class="onboarding-card"
    >
      <template #header>
        <div class="onboarding-head">
          <div class="onboarding-title-group">
            <b>快速上手 3 步指南</b>
            <span v-if="needsReadinessAlert" class="onboarding-subtitle">{{ readinessNoticeText }}</span>
          </div>
          <el-button size="small" @click="onboardingDismissed = true">暂不提示</el-button>
        </div>
      </template>
      <div class="onboarding-steps">
        <div class="onboarding-step">
          <div class="onboarding-step-main">
            <el-tag :type="summary.readiness.profile_ready ? 'success' : 'warning'" size="small">
              {{ summary.readiness.profile_ready ? '已完成' : '待完成' }}
            </el-tag>
            <span>1. 导入简历并保存候选人资料与偏好（含简历选择确认）</span>
          </div>
          <RouterLink to="/candidates" class="readiness-link">完善候选人资料</RouterLink>
        </div>
        <div class="onboarding-step">
          <div class="onboarding-step-main">
            <el-tag :type="summary.readiness.api_key_configured ? 'success' : 'warning'" size="small">
              {{ summary.readiness.api_key_configured ? '已完成' : '待完成' }}
            </el-tag>
            <span>2. 配置模型 API Key（实测约 ¥0.01/次）</span>
          </div>
          <div class="onboarding-step-actions">
            <el-button size="small" @click="showProviderGuide = !showProviderGuide">
              {{ showProviderGuide ? '收起配置指引' : '查看国内主流模型 3 步配置指引' }}
            </el-button>
            <RouterLink to="/settings?tab=connect" class="readiness-link">配置 API Key</RouterLink>
          </div>
        </div>
        <div v-if="showProviderGuide" class="provider-guide-panel">
          <p class="provider-guide-intro">任选其一即可快速接入（所有密钥仅保存在你本机）：</p>
          <ul class="provider-guide-list">
            <li><b>DeepSeek（官方推荐，内置预设）</b>：① 登录开放平台申请 API Key → ② 前往「设置 · 连接与模型」选 DeepSeek 预设粘贴 Key → ③ 保存并点击测试连通。</li>
            <li><b>国内主流模型内置预设（通义千问 / 智谱 GLM / Kimi）</b>：① 在对应平台获取 API Key → ② 前往「设置 · 连接与模型」直接选择对应预设并粘贴 Key → ③ 保存并测试连通。</li>
            <li><b>其他兼容服务（自定义 OpenAI 兼容接口，如火山方舟、硅基流动等）</b>：① 获取服务商 API Key、接口地址与模型名 → ② 在预设中选择「自定义 OpenAI 兼容接口」填入以上信息 → ③ 保存并测试连通。</li>
          </ul>
        </div>
        <div class="onboarding-step">
          <div class="onboarding-step-main">
            <el-tag :type="summary.funnel.active_jobs > 0 ? 'success' : 'warning'" size="small">
              {{ summary.funnel.active_jobs > 0 ? '已完成' : '待完成' }}
            </el-tag>
            <span>{{ bossConnectorEnabled ? '3. 前往采集首批目标岗位' : '3. 粘贴任意平台岗位 JD 快速入库' }}</span>
          </div>
          <el-button
            v-if="!bossConnectorEnabled"
            size="small"
            type="primary"
            @click="openManualPasteDialog()"
          >
            粘贴岗位 JD
          </el-button>
          <RouterLink v-else to="/jobs" class="readiness-link">前往岗位采集</RouterLink>
        </div>
        <div v-if="!summary.readiness.sandbox_active" class="onboarding-sandbox-box">
          <div class="onboarding-sandbox-copy">
            <strong>不想先配 Key？先体验完整示例</strong>
            <span>一键加载「林清远」独立隔离示例数据（10 个跨平台岗位、定制简历 PDF、合规招呼语与复盘档案）</span>
          </div>
          <el-button
            type="warning"
            :loading="enteringSandbox"
            @click="handleEnterSandbox"
          >
            {{ enteringSandbox ? '正在准备「林清远」沙盒（约 10–20 秒）…' : '一键进入「林清远」体验沙盒（0 成本 · 独立隔离）' }}
          </el-button>
        </div>
        <el-alert
          v-if="sandboxError"
          type="error"
          :closable="false"
          :title="sandboxError"
        />
      </div>
    </el-card>

    <el-skeleton v-if="loading && !summary" :rows="6" animated />

    <template v-else-if="summary">
      <div class="kpi-grid">
        <button type="button" class="kpi-card" @click="router.push('/jobs')">
          <span class="kpi-label">在招岗位</span>
          <strong class="kpi-value tabular-nums">{{ summary.funnel.active_jobs }}</strong>
          <span class="kpi-sub">前往采集与岗位入库 →</span>
        </button>

        <button type="button" class="kpi-card" @click="router.push('/screening')">
          <span class="kpi-label">已精筛 / 通过</span>
          <strong class="kpi-value tabular-nums">
            {{ summary.funnel.screened_jobs }} / {{ summary.funnel.passed_jobs }}
          </strong>
          <span class="kpi-sub tabular-nums">通过率 {{ passRateLabel }}（门槛 {{ summary.funnel.threshold }}）</span>
        </button>

        <button type="button" class="kpi-card" @click="router.push('/board?status=pending_contact')">
          <span class="kpi-label">待沟通 / 等回复</span>
          <strong class="kpi-value tabular-nums">
            {{ summary.funnel.status_counts.pending_contact }} / {{ summary.funnel.status_counts.awaiting_reply }}
          </strong>
          <span class="kpi-sub">前往待沟通看板处理 →</span>
        </button>

        <button type="button" class="kpi-card" @click="router.push('/board?status=communicating')">
          <span class="kpi-label">沟通中 / 可面试</span>
          <strong class="kpi-value tabular-nums">
            {{ summary.funnel.status_counts.communicating }} / {{ summary.funnel.status_counts.interviewable }}
          </strong>
          <span class="kpi-sub tabular-nums">回复率 {{ replyRateLabel }} · 查看跟进 →</span>
        </button>
      </div>

      <div class="workplace-grid">
        <div class="workplace-col-left">
          <el-card v-if="bossConnectorEnabled" shadow="never" class="overview-card">
            <template #header>
              <div class="card-head">
                <b>最新 HR 回复动态</b>
                <span class="head-meta tabular-nums">
                  今日扫描 {{ summary.monitor_summary.scans_today }}/{{ summary.monitor_summary.daily_scan_limit }}
                </span>
              </div>
            </template>

            <el-alert
              v-if="summary.monitor_summary.safety_alert"
              type="error"
              :closable="false"
              :title="summary.monitor_summary.safety_alert"
              class="inner-alert"
            />

            <el-empty
              v-if="!summary.recent_hr_replies.length"
              description="暂无最新 HR 回复记录，可在岗位看板刷新回复或开启自动监测"
              :image-size="68"
            />

            <div v-else class="reply-list">
              <div
                v-for="item in summary.recent_hr_replies"
                :key="item.job_id"
                class="reply-item"
              >
                <div class="reply-top">
                  <div class="reply-title-group">
                    <el-tag v-if="item.unread_count > 0" type="danger" size="small" class="tabular-nums">
                      未读 {{ item.unread_count }}
                    </el-tag>
                    <strong class="reply-job">{{ item.company }} · {{ item.title }}</strong>
                  </div>
                  <span class="reply-meta tabular-nums">
                    {{ item.hr_name || 'HR' }} · {{ item.time_text || formatDateTime(item.detected_at) }}
                  </span>
                </div>
                <p class="reply-message">{{ item.latest_message }}</p>
                <div class="reply-actions">
                  <el-button
                    size="small"
                    type="primary"
                    plain
                    @click="openBossChat()"
                  >
                    打开 BOSS 聊天
                  </el-button>
                  <el-button
                    size="small"
                    @click="router.push(`/board?status=${item.board_status}&focus=${item.job_id}`)"
                  >
                    去看板处理
                  </el-button>
                </div>
              </div>
            </div>
          </el-card>
          <el-card v-else shadow="never" class="overview-card pure-mode-banner">
            <div class="pure-mode-row">
              <div class="pure-mode-copy">
                <b>纯净通用模式已启用</b>
                <span>支持直接粘贴任意平台岗位 JD 入库，精筛、定制简历、复制招呼语与模拟面试均可离线/独立使用。</span>
              </div>
              <div class="pure-mode-actions">
                <el-button type="primary" size="small" @click="openManualPasteDialog()">粘贴岗位 JD</el-button>
                <RouterLink to="/settings?tab=connect" class="card-link">连接器设置</RouterLink>
              </div>
            </div>
          </el-card>

          <el-card shadow="never" class="overview-card">
            <template #header>
              <div class="card-head">
                <b>求职漏斗转化一览</b>
                <span class="head-meta tabular-nums">
                  已拿 Offer {{ summary.funnel.status_counts.offer ?? 0 }} · 预筛淘汰 {{ summary.funnel.early_exit_jobs }} · 已隐藏 {{ summary.funnel.status_counts.hidden }} · 被拒绝 {{ summary.funnel.status_counts.rejected }}
                </span>
                <RouterLink to="/diagnostics" class="card-link">查看复盘诊断 →</RouterLink>
              </div>
            </template>
            <div class="funnel-bars">
              <div v-for="stage in funnelStages" :key="stage.key" class="funnel-row">
                <span class="funnel-label">{{ stage.label }}</span>
                <div class="funnel-track">
                  <div
                    class="funnel-fill"
                    :style="{ width: `${stage.percent}%`, backgroundColor: stage.color }"
                  />
                </div>
                <span class="funnel-count tabular-nums">{{ stage.count }}</span>
              </div>
            </div>
          </el-card>
        </div>

        <div class="workplace-col-right">
          <el-card v-if="bossConnectorEnabled" shadow="never" class="overview-card">
            <template #header>
              <div class="card-head">
                <b>今日 BOSS 交互与发送窗口</b>
                <RouterLink to="/settings?tab=safety" class="card-link">调整策略</RouterLink>
              </div>
            </template>

            <div class="window-badge-row">
              <el-tag :type="summary.sending_window.allowed ? 'success' : 'warning'">
                {{ summary.sending_window.allowed ? '当前可发送' : '当前非发送窗口' }}
              </el-tag>
              <span class="window-msg">{{ summary.sending_window.message }}</span>
            </div>

            <div class="quota-list">
              <div class="quota-item">
                <div class="quota-head">
                  <span>列表抓取</span>
                  <span class="tabular-nums">{{ summary.boss_activity.list_used }} / {{ summary.boss_activity.list_limit }}</span>
                </div>
                <el-progress
                  :percentage="progressPercent(summary.boss_activity.list_used, summary.boss_activity.list_limit)"
                  :status="progressStatus(summary.boss_activity.list_level)"
                  :show-text="false"
                  :stroke-width="8"
                />
              </div>
              <div class="quota-item">
                <div class="quota-head">
                  <span>详情查看</span>
                  <span class="tabular-nums">{{ summary.boss_activity.detail_used }} / {{ summary.boss_activity.detail_limit }}</span>
                </div>
                <el-progress
                  :percentage="progressPercent(summary.boss_activity.detail_used, summary.boss_activity.detail_limit)"
                  :status="progressStatus(summary.boss_activity.detail_level)"
                  :show-text="false"
                  :stroke-width="8"
                />
              </div>
              <div class="quota-item">
                <div class="quota-head">
                  <span>今日发送</span>
                  <span class="tabular-nums">{{ summary.boss_activity.sent_today }} / {{ summary.boss_activity.sent_limit }}</span>
                </div>
                <el-progress
                  :percentage="progressPercent(summary.boss_activity.sent_today, summary.boss_activity.sent_limit)"
                  :status="progressStatus(summary.boss_activity.sent_level)"
                  :show-text="false"
                  :stroke-width="8"
                />
              </div>
              <div class="quota-item">
                <div class="quota-head">
                  <span>回复扫描</span>
                  <span class="tabular-nums">{{ summary.monitor_summary.scans_today }} / {{ summary.monitor_summary.daily_scan_limit }}</span>
                </div>
                <el-progress
                  :percentage="progressPercent(summary.monitor_summary.scans_today, summary.monitor_summary.daily_scan_limit)"
                  :show-text="false"
                  :stroke-width="8"
                />
              </div>
            </div>
          </el-card>

          <el-card shadow="never" class="overview-card usage-card">
            <template #header>
              <div class="card-head">
                <b>模型用量与缓存节省</b>
                <div class="usage-range-toggle" role="group" aria-label="统计范围">
                  <el-button
                    size="small"
                    :type="usageRange === 'all_time' ? 'primary' : 'default'"
                    :plain="usageRange !== 'all_time'"
                    @click="usageRange = 'all_time'"
                  >
                    累计
                  </el-button>
                  <el-button
                    size="small"
                    :type="usageRange === 'last_7_days' ? 'primary' : 'default'"
                    :plain="usageRange !== 'last_7_days'"
                    @click="usageRange = 'last_7_days'"
                  >
                    近 7 天
                  </el-button>
                </div>
              </div>
            </template>

            <p v-if="safeNumber(activeUsageBucket.call_count) === 0" class="usage-empty">
              暂无模型调用记录，完成首次精筛或材料生成后自动统计。
            </p>
            <div v-else class="usage-body">
              <div class="usage-metrics-grid">
                <div class="usage-metric">
                  <span class="usage-metric-label">调用次数</span>
                  <strong class="usage-metric-value tabular-nums">{{ formatInt(activeUsageBucket.call_count) }}</strong>
                  <small class="usage-metric-sub tabular-nums">
                    成功 {{ formatInt(activeUsageBucket.success_count) }} / 失败 {{ formatInt(activeUsageBucket.failed_count) }}
                  </small>
                </div>
                <div class="usage-metric">
                  <span class="usage-metric-label">总 Token 消耗</span>
                  <strong class="usage-metric-value tabular-nums">{{ formatInt(activeUsageBucket.total_tokens) }}</strong>
                  <small class="usage-metric-sub tabular-nums">
                    输入 {{ formatInt(activeUsageBucket.prompt_tokens) }} / 输出 {{ formatInt(activeUsageBucket.completion_tokens) }}
                  </small>
                </div>
                <div class="usage-metric">
                  <span class="usage-metric-label">前缀缓存命中率</span>
                  <strong class="usage-metric-value tabular-nums">{{ formatRatePercent(activeUsageBucket.cache_hit_rate) }}</strong>
                  <small class="usage-metric-sub tabular-nums">
                    命中 {{ formatInt(activeUsageBucket.prompt_cache_hit_tokens) }} Token
                  </small>
                </div>
              </div>

              <div class="usage-cost-row">
                <span class="usage-cost-item tabular-nums">
                  估算参考费用 <strong>{{ formatCny(activeUsageBucket.estimated_cost_cny) }}</strong>
                </span>
                <span class="usage-cost-item is-saved tabular-nums">
                  缓存参考节省 <strong>{{ formatCny(activeUsageBucket.estimated_saved_cny) }}</strong>
                </span>
              </div>

              <p class="usage-note">{{ usagePricingNote }}</p>
            </div>
          </el-card>

          <el-card shadow="never" class="overview-card">
            <template #header>
              <div class="card-head">
                <b>常用快捷入口</b>
              </div>
            </template>
            <div class="quick-grid">
              <button type="button" class="quick-tile quick-tile-btn" @click="openManualPasteDialog()">
                <strong>粘贴岗位 JD</strong>
                <small>任意平台快速入库</small>
              </button>
              <RouterLink to="/jobs" class="quick-tile">
                <strong>岗位采集</strong>
                <small>搜索配置与入库</small>
              </RouterLink>
              <RouterLink to="/screening" class="quick-tile">
                <strong>模型筛选</strong>
                <small>四维评分与批次</small>
              </RouterLink>
              <RouterLink to="/board" class="quick-tile">
                <strong>岗位看板</strong>
                <small>定制材料与投递</small>
              </RouterLink>
              <RouterLink to="/diagnostics" class="quick-tile">
                <strong>复盘诊断</strong>
                <small>漏斗转化与缺口体检</small>
              </RouterLink>
              <RouterLink to="/settings" class="quick-tile">
                <strong>系统设置</strong>
                <small>连接与安全策略</small>
              </RouterLink>
            </div>
          </el-card>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.overview {
  max-width: 1220px;
  margin: 0 auto;
  display: grid;
  gap: 18px;
}

.readiness-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.readiness-links {
  display: inline-flex;
  gap: 12px;
}

.readiness-link {
  color: #2563eb;
  font-weight: 600;
  text-decoration: none;
}

.readiness-link:hover {
  text-decoration: underline;
}

.onboarding-card {
  border-radius: 12px;
  border-color: #dbeafe;
  background: #f8fbff;
}

.onboarding-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.onboarding-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.onboarding-subtitle {
  font-size: 13px;
  color: #b45309;
}

.onboarding-steps {
  display: grid;
  gap: 10px;
}

.onboarding-step {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 8px 12px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 8px;
}

.onboarding-step-main {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  color: #1e293b;
}

.onboarding-step-actions {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.provider-guide-panel {
  padding: 10px 14px;
  background: #ffffff;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  font-size: 13px;
  color: #334155;
  line-height: 1.65;
}

.provider-guide-intro {
  margin: 0 0 6px;
  font-weight: 600;
}

.provider-guide-list {
  margin: 0;
  padding-left: 18px;
}

.onboarding-sandbox-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 10px 14px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #fcd34d;
}

.onboarding-sandbox-copy {
  display: grid;
  gap: 2px;
  font-size: 13px;
  color: #78350f;
}

.onboarding-sandbox-copy span {
  font-size: 12px;
  color: #92400e;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
}

.kpi-card {
  display: grid;
  gap: 8px;
  padding: 20px 22px;
  text-align: left;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
  cursor: pointer;
  font-family: inherit;
  transition: transform 0.16s ease, box-shadow 0.16s ease, border-color 0.16s ease;
}

.kpi-card:hover {
  transform: translateY(-2px);
  border-color: #c7d9f8;
  box-shadow: 0 8px 22px rgb(37 99 235 / 8%);
}

.kpi-label {
  font-size: 13px;
  font-weight: 600;
  color: #64748b;
}

.kpi-value {
  font-size: 28px;
  line-height: 1.2;
  font-weight: 700;
  color: #17233d;
}

.kpi-sub {
  font-size: 12px;
  color: #2563eb;
  font-weight: 500;
}

.workplace-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.workplace-col-left,
.workplace-col-right {
  display: grid;
  gap: 18px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.head-meta {
  font-size: 12px;
  color: #64748b;
}

.card-link {
  font-size: 13px;
  font-weight: 600;
  color: #2563eb;
  text-decoration: none;
}

.card-link:hover {
  text-decoration: underline;
}

.inner-alert {
  margin-bottom: 12px;
}

.reply-list {
  display: grid;
  gap: 12px;
}

.reply-item {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  background: #f8fafd;
  border: 1px solid #e6ebf2;
  border-radius: 10px;
}

.reply-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.reply-title-group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.reply-job {
  font-size: 14px;
  color: #17233d;
}

.reply-meta {
  font-size: 12px;
  color: #64748b;
}

.reply-message {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: #334155;
}

.reply-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.funnel-bars {
  display: grid;
  gap: 12px;
}

.funnel-row {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr) 44px;
  align-items: center;
  gap: 12px;
}

.funnel-label {
  font-size: 13px;
  color: #475569;
  font-weight: 500;
}

.funnel-track {
  height: 10px;
  background: #edf2fa;
  border-radius: 999px;
  overflow: hidden;
}

.funnel-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.25s ease;
}

.funnel-count {
  text-align: right;
  font-size: 13px;
  font-weight: 600;
  color: #17233d;
}

.window-badge-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.window-msg {
  font-size: 13px;
  color: #475569;
  line-height: 1.5;
}

.quota-list {
  display: grid;
  gap: 14px;
}

.quota-item {
  display: grid;
  gap: 6px;
}

.quota-head {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
  color: #475569;
}

.quick-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.quick-tile {
  display: grid;
  gap: 4px;
  padding: 14px 16px;
  background: #f8fafd;
  border: 1px solid #e6ebf2;
  border-radius: 10px;
  text-decoration: none;
  color: #17233d;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.quick-tile:hover {
  background: #f0f6ff;
  border-color: #c7d9f8;
}

.quick-tile strong {
  font-size: 14px;
  font-weight: 600;
}

.quick-tile small {
  font-size: 12px;
  color: #64748b;
}

.quick-tile-btn {
  text-align: left;
  cursor: pointer;
  font-family: inherit;
}

.pure-mode-banner {
  border-color: #dbeafe;
  background: #f8fbff;
}

.pure-mode-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.pure-mode-copy {
  display: grid;
  gap: 4px;
  font-size: 13px;
  color: #334155;
}

.pure-mode-copy b {
  font-size: 14px;
  color: #0f172a;
}

.pure-mode-actions {
  display: inline-flex;
  align-items: center;
  gap: 12px;
}

.usage-range-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.usage-range-toggle :deep(.el-button + .el-button) {
  margin-left: 0;
}

.usage-empty {
  margin: 0;
  font-size: 13px;
  color: #64748b;
  line-height: 1.6;
}

.usage-body {
  display: grid;
  gap: 12px;
}

.usage-metrics-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.usage-metric {
  display: grid;
  gap: 4px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #e6ebf2;
  background: #f8fafd;
}

.usage-metric-label {
  font-size: 12px;
  color: #64748b;
}

.usage-metric-value {
  font-size: 18px;
  color: #17233d;
}

.usage-metric-sub {
  font-size: 11px;
  color: #64748b;
}

.usage-cost-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  font-size: 12px;
  color: #334155;
}

.usage-cost-item strong {
  color: #0f172a;
}

.usage-cost-item.is-saved strong {
  color: #047857;
}

.usage-note {
  margin: 0;
  font-size: 11px;
  color: #64748b;
  line-height: 1.5;
}

@media (max-width: 1100px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .workplace-grid {
    grid-template-columns: 1fr;
  }
  .usage-metrics-grid {
    grid-template-columns: 1fr;
  }
}
</style>
