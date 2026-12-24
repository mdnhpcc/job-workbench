<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { ElAlert, ElButton, ElCard, ElEmpty, ElProgress, ElSkeleton, ElTag } from 'element-plus'
import { getOverviewSummary, type OverviewSummary } from '../api/overview'
import { BOSS_ACTIVITY_EVENT } from '../api/settings'
import { openBossChat } from '../components/board/boardHelpers'
import { formatDateTime } from '../utils/labels'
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

useVisibilityPoll(() => load(true), 30_000)

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener(BOSS_ACTIVITY_EVENT, handleActivityRefresh)
  }
  void load()
})

onBeforeUnmount(() => {
  disposed = true
  if (typeof window !== 'undefined') {
    window.removeEventListener(BOSS_ACTIVITY_EVENT, handleActivityRefresh)
  }
})

const onboardingDismissed = ref(false)
const showProviderGuide = ref(false)

const needsReadinessAlert = computed(() => {
  const s = summary.value
  if (!s) return false
  return !s.readiness.profile_ready || !s.readiness.api_key_configured
})

const showOnboardingCard = computed(() => {
  const s = summary.value
  if (!s || onboardingDismissed.value) return false
  return !s.readiness.profile_ready || !s.readiness.api_key_configured || s.funnel.active_jobs === 0
})

const readinessNoticeText = computed(() => {
  const s = summary.value
  if (!s) return ''
  const missing: string[] = []
  if (!s.readiness.facts_saved) missing.push('候选人事实资料')
  if (!s.readiness.preferences_saved) missing.push('求职偏好')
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
            <span>1. 导入简历并保存候选人资料与偏好</span>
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
            <li><b>DeepSeek（官方推荐）</b>：① 登录开放平台申请 API Key → ② 前往「设置 · 连接与模型」选 DeepSeek 预设粘贴 Key → ③ 保存并点击测试连通。</li>
            <li><b>硅基流动（SiliconFlow）</b>：① 注册获取 API Key → ② 在预设中选择硅基流动或填写兼容地址与模型名 → ③ 保存并测试连通。</li>
            <li><b>火山方舟（字节跳动）</b>：① 创建推理接入点并获取 API Key → ② 填入自定义兼容地址、接入点模型名与 Key → ③ 保存并测试连通。</li>
          </ul>
        </div>
        <div class="onboarding-step">
          <div class="onboarding-step-main">
            <el-tag :type="summary.funnel.active_jobs > 0 ? 'success' : 'warning'" size="small">
              {{ summary.funnel.active_jobs > 0 ? '已完成' : '待完成' }}
            </el-tag>
            <span>3. 前往采集首批目标岗位</span>
          </div>
          <RouterLink to="/jobs" class="readiness-link">前往岗位采集</RouterLink>
        </div>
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
          <el-card shadow="never" class="overview-card">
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

          <el-card shadow="never" class="overview-card">
            <template #header>
              <div class="card-head">
                <b>求职漏斗转化一览</b>
                <span class="head-meta tabular-nums">
                  预筛淘汰 {{ summary.funnel.early_exit_jobs }} · 已隐藏 {{ summary.funnel.status_counts.hidden }} · 被拒绝 {{ summary.funnel.status_counts.rejected }}
                </span>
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
          <el-card shadow="never" class="overview-card">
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

          <el-card shadow="never" class="overview-card">
            <template #header>
              <div class="card-head">
                <b>常用快捷入口</b>
              </div>
            </template>
            <div class="quick-grid">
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
                <small>定制材料与发送</small>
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

@media (max-width: 1100px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .workplace-grid {
    grid-template-columns: 1fr;
  }
}
</style>
