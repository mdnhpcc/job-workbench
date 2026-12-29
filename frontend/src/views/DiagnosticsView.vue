<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { ElAlert, ElButton, ElCard, ElEmpty, ElPagination, ElSkeleton, ElTag } from 'element-plus'
import {
  getOverviewDiagnostics,
  type DiagnosticsGapScope,
  type HighScoreRejectionItem,
  type OverviewDiagnostics,
} from '../api/overview'
import { BOARD_STATUS_LABELS } from '../components/board/boardHelpers'
import { platformLabel, scoreLabel } from '../utils/labels'

const MIN_SCORE_OPTIONS = [80, 75, 70] as const
const STALE_DAY_OPTIONS = [3, 5, 7] as const
const GAP_SCOPE_OPTIONS: ReadonlyArray<{ value: DiagnosticsGapScope; label: string }> = [
  { value: 'all_screened', label: '全部已精筛' },
  { value: 'high_score_rejected', label: '高分被拒与未回' },
  { value: 'passed', label: '精筛通过岗' },
]

const SCORE_ORDER = [
  'core_responsibility_match',
  'transferable_capability',
  'hard_requirements_match',
  'tools_industry_match',
] as const

const router = useRouter()
const diagnostics = ref<OverviewDiagnostics | null>(null)
const loading = ref(true)
const error = ref('')

const minScore = ref<number>(80)
const staleDays = ref<number>(5)
const gapScope = ref<DiagnosticsGapScope>('all_screened')
const expandedGapKey = ref<string | null>(null)
const rejectionPage = ref<number>(1)
const rejectionPageSize = ref<number>(10)

const rejectionItems = computed(() => diagnostics.value?.high_score_rejections.items ?? [])
const pagedRejectionItems = computed(() => {
  const start = (rejectionPage.value - 1) * rejectionPageSize.value
  return rejectionItems.value.slice(start, start + rejectionPageSize.value)
})

function changeRejectionPage(next: number) {
  rejectionPage.value = next
}

function changeRejectionPageSize(next: number) {
  rejectionPageSize.value = next
  rejectionPage.value = 1
}

let requestGeneration = 0
let disposed = false

async function fetchDiagnostics() {
  const mine = ++requestGeneration
  loading.value = true
  error.value = ''
  try {
    const data = await getOverviewDiagnostics({
      min_score: minScore.value,
      stale_days: staleDays.value,
      gap_scope: gapScope.value,
    })
    if (disposed || mine !== requestGeneration) return
    diagnostics.value = data
    const maxPage = Math.max(1, Math.ceil(data.high_score_rejections.items.length / rejectionPageSize.value))
    if (rejectionPage.value > maxPage) rejectionPage.value = maxPage
    if (
      expandedGapKey.value !== null &&
      !data.hard_gap_diagnostics.items.some(item => item.gap_key === expandedGapKey.value)
    ) {
      expandedGapKey.value = null
    }
  } catch (err) {
    if (disposed || mine !== requestGeneration) return
    error.value = err instanceof Error ? err.message : '复盘诊断数据读取失败'
  } finally {
    if (!disposed && mine === requestGeneration) {
      loading.value = false
    }
  }
}

function selectMinScore(value: number) {
  if (minScore.value === value) return
  minScore.value = value
  rejectionPage.value = 1
  void fetchDiagnostics()
}

function selectStaleDays(value: number) {
  if (staleDays.value === value) return
  staleDays.value = value
  rejectionPage.value = 1
  void fetchDiagnostics()
}

function selectGapScope(value: DiagnosticsGapScope) {
  if (gapScope.value === value) return
  gapScope.value = value
  void fetchDiagnostics()
}

function toggleGap(gapKey: string) {
  expandedGapKey.value = expandedGapKey.value === gapKey ? null : gapKey
}

function goToBoard(boardStatus: string, jobId: number) {
  void router.push(`/board?status=${boardStatus}&focus=${jobId}`)
}

function clampPercent(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(100, value))
}

function formatRate(rate: number): string {
  const safe = Number.isFinite(rate) ? Math.max(0, Math.min(1, rate)) : 0
  return `${(safe * 100).toFixed(1)}%`
}

function formatAdjustment(adj: number): string {
  const n = Number.isFinite(adj) ? Math.trunc(adj) : 0
  return n >= 0 ? `+${n}` : `${n}`
}

function scoreEntries(item: HighScoreRejectionItem): Array<{ key: string; label: string; value: number }> {
  const entries: Array<{ key: string; label: string; value: number }> = []
  for (const key of SCORE_ORDER) {
    if (Object.prototype.hasOwnProperty.call(item.scores, key)) {
      entries.push({ key, label: scoreLabel(key), value: item.scores[key] })
    }
  }
  return entries
}

function boardStatusText(status: string): string {
  return BOARD_STATUS_LABELS[status as keyof typeof BOARD_STATUS_LABELS] ?? status
}

const isFunnelEmpty = computed(() => {
  const d = diagnostics.value
  return Boolean(d && d.funnel.screened_jobs === 0 && d.funnel.active_jobs === 0)
})

const funnelStages = computed(() => {
  const d = diagnostics.value
  if (!d) return []
  const f = d.funnel
  const base = Math.max(f.active_jobs, f.screened_jobs, 1)
  return [
    {
      key: 'active',
      label: '在招岗位',
      count: f.active_jobs,
      color: '#2563eb',
      width: clampPercent(Math.round((f.active_jobs / base) * 100)),
      conversionText: '',
    },
    {
      key: 'screened',
      label: '已精筛',
      count: f.screened_jobs,
      color: '#3b82f6',
      width: clampPercent(Math.round((f.screened_jobs / base) * 100)),
      conversionText: '',
    },
    {
      key: 'passed',
      label: '精筛通过',
      count: f.passed_jobs,
      color: '#0ea5e9',
      width: clampPercent(Math.round((f.passed_jobs / base) * 100)),
      conversionText: `精筛→通过 ${formatRate(f.screened_to_passed_rate)}`,
    },
    {
      key: 'contacted',
      label: '已联系',
      count: f.contacted_jobs,
      color: '#6366f1',
      width: clampPercent(Math.round((f.contacted_jobs / base) * 100)),
      conversionText: `通过→联系 ${formatRate(f.passed_to_contacted_rate)}`,
    },
    {
      key: 'replied',
      label: '已回复',
      count: f.replied_jobs,
      color: '#10b981',
      width: clampPercent(Math.round((f.replied_jobs / base) * 100)),
      conversionText: `联系→回复 ${formatRate(f.contacted_to_replied_rate)}`,
    },
    {
      key: 'interviewable',
      label: '可面试',
      count: f.interviewable_jobs,
      color: '#059669',
      width: clampPercent(Math.round((f.interviewable_jobs / base) * 100)),
      conversionText: `回复→可面 ${formatRate(f.replied_to_interviewable_rate)} · 联系→可面 ${formatRate(f.contacted_to_interviewable_rate)}`,
    },
    {
      key: 'offer',
      label: '已拿 Offer',
      count: f.offer_jobs ?? 0,
      color: '#d97706',
      width: clampPercent(Math.round(((f.offer_jobs ?? 0) / base) * 100)),
      conversionText:
        f.interviewable_jobs > 0
          ? `可面→Offer ${formatRate((f.offer_jobs ?? 0) / f.interviewable_jobs)}`
          : '',
    },
  ]
})

onMounted(() => {
  void fetchDiagnostics()
})

onBeforeUnmount(() => {
  disposed = true
  requestGeneration += 1
})
</script>

<template>
  <section class="diagnostics">
    <div class="toolbar-card">
      <div class="toolbar-groups">
        <div class="filter-group" role="group" aria-label="高分阈值">
          <span class="filter-label">高分阈值</span>
          <el-button
            v-for="score in MIN_SCORE_OPTIONS"
            :key="score"
            size="small"
            :type="minScore === score ? 'primary' : 'default'"
            :plain="minScore !== score"
            @click="selectMinScore(score)"
          >
            {{ score }}
          </el-button>
        </div>

        <div class="filter-group" role="group" aria-label="超时未回">
          <span class="filter-label">超时未回</span>
          <el-button
            v-for="days in STALE_DAY_OPTIONS"
            :key="days"
            size="small"
            :type="staleDays === days ? 'primary' : 'default'"
            :plain="staleDays !== days"
            @click="selectStaleDays(days)"
          >
            {{ days }}天
          </el-button>
        </div>
      </div>

      <div class="toolbar-actions">
        <el-tag type="info" size="small">0 Token 本地聚合</el-tag>
        <el-button size="small" :loading="loading" @click="fetchDiagnostics">刷新诊断</el-button>
      </div>
    </div>

    <el-alert v-if="error" type="error" :closable="false" :title="error" />

    <el-skeleton v-if="loading && !diagnostics" :rows="8" animated />

    <template v-else-if="diagnostics">
      <el-card shadow="never" class="diag-card">
        <template #header>
          <div class="card-head">
            <b>投递漏斗与分平台转化</b>
            <span class="head-meta tabular-nums">
              精筛门槛 {{ diagnostics.funnel.threshold }} · 预筛淘汰 {{ diagnostics.funnel.early_exit_jobs }} · 待回复 {{ diagnostics.funnel.awaiting_reply_jobs }}（超时 {{ diagnostics.funnel.stale_awaiting_jobs }}）· 被拒绝 {{ diagnostics.funnel.rejected_jobs }}
            </span>
          </div>
        </template>

        <div v-if="isFunnelEmpty" class="empty-wrap">
          <el-empty description="暂无在招或已精筛岗位数据，先采集并完成精筛后即可生成漏斗诊断" :image-size="68" />
          <div class="empty-links">
            <RouterLink to="/jobs" class="card-link">前往岗位采集 →</RouterLink>
            <RouterLink to="/screening" class="card-link">前往模型筛选 →</RouterLink>
          </div>
        </div>

        <div v-else class="funnel-module">
          <div class="funnel-bars">
            <div v-for="stage in funnelStages" :key="stage.key" class="funnel-row">
              <span class="funnel-label">{{ stage.label }}</span>
              <div class="funnel-track">
                <div
                  class="funnel-fill"
                  :style="{ width: `${stage.width}%`, backgroundColor: stage.color }"
                />
              </div>
              <span class="funnel-count tabular-nums">{{ stage.count }}</span>
              <span class="funnel-rate tabular-nums">{{ stage.conversionText || '—' }}</span>
            </div>
          </div>

          <div class="summary-pills">
            <span class="pill tabular-nums">预筛淘汰 {{ diagnostics.funnel.early_exit_jobs }}</span>
            <span class="pill tabular-nums">
              待回复 {{ diagnostics.funnel.awaiting_reply_jobs }}（含超时 {{ diagnostics.funnel.stale_awaiting_jobs }}）
            </span>
            <span class="pill tabular-nums">被拒绝 {{ diagnostics.funnel.rejected_jobs }}</span>
            <span class="pill tabular-nums">精筛门槛 {{ diagnostics.funnel.threshold }}</span>
          </div>

          <div v-if="diagnostics.platform_breakdown.length" class="platform-table-wrap">
            <table class="platform-table">
              <thead>
                <tr>
                  <th>来源平台</th>
                  <th>在招</th>
                  <th>已精筛</th>
                  <th>通过</th>
                  <th>已联系</th>
                  <th>已回复</th>
                  <th>可面试</th>
                  <th>Offer</th>
                  <th>被拒绝</th>
                  <th>通过率</th>
                  <th>回复率</th>
                  <th>可面率</th>
                </tr>
              </thead>
              <tbody class="tabular-nums">
                <tr v-for="row in diagnostics.platform_breakdown" :key="row.platform">
                  <td class="platform-cell">{{ platformLabel(row.platform) }}</td>
                  <td>{{ row.active_jobs }}</td>
                  <td>{{ row.screened_jobs }}</td>
                  <td>{{ row.passed_jobs }}</td>
                  <td>{{ row.contacted_jobs }}</td>
                  <td>{{ row.replied_jobs }}</td>
                  <td>{{ row.interviewable_jobs }}</td>
                  <td>{{ row.offer_jobs ?? 0 }}</td>
                  <td>{{ row.rejected_jobs }}</td>
                  <td>{{ formatRate(row.pass_rate) }}</td>
                  <td>{{ formatRate(row.reply_rate) }}</td>
                  <td>{{ formatRate(row.interview_rate) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </el-card>

      <el-card shadow="never" class="diag-card">
        <template #header>
          <div class="card-head">
            <b>高分被拒与超时未回诊断</b>
            <span class="head-meta tabular-nums">
              命中 {{ diagnostics.high_score_rejections.total_count }} 岗（被拒绝 {{ diagnostics.high_score_rejections.rejected_count }} · 超时未回 {{ diagnostics.high_score_rejections.stale_no_reply_count }}）· 高分已联系 {{ diagnostics.high_score_rejections.high_score_contacted_total }} 岗
            </span>
          </div>
        </template>

        <el-empty
          v-if="!diagnostics.high_score_rejections.items.length"
          :description="`当前阈值（匹配分 ≥ ${diagnostics.high_score_rejections.min_score}，超时 ≥ ${diagnostics.high_score_rejections.stale_days} 天）下暂无被拒绝或超时未回岗位`"
          :image-size="68"
        />

        <div v-else class="rejection-list">
          <article
            v-for="item in pagedRejectionItems"
            :key="item.job_id"
            class="rejection-card"
          >
            <div class="rejection-top">
              <div class="rejection-title-group">
                <el-tag v-if="item.diagnosis_kind === 'rejected'" type="danger" size="small">被拒绝</el-tag>
                <el-tag v-else type="warning" size="small" class="tabular-nums">
                  已等 {{ item.days_waiting }} 天未回
                </el-tag>
                <el-tag v-if="item.bottom_line_triggered" type="danger" size="small" effect="plain">
                  触发底线
                </el-tag>
                <strong class="rejection-job">{{ item.company }} · {{ item.title }}</strong>
              </div>
              <div class="rejection-scores tabular-nums">
                <span class="score-chip is-base">匹配分 {{ item.base_score }}</span>
                <span class="score-chip is-final">
                  综合分 {{ item.final_score }}（{{ formatAdjustment(item.total_adjustment) }}）
                </span>
              </div>
            </div>

            <div class="rejection-meta">
              <span>{{ platformLabel(item.platform) }}</span>
              <span v-if="item.city">{{ item.city }}</span>
              <span v-if="item.salary">{{ item.salary }}</span>
              <span v-if="item.status_updated_at" class="tabular-nums">状态时间 {{ item.status_updated_at.slice(0, 10) }}</span>
            </div>

            <div class="dimension-row tabular-nums">
              <span v-for="entry in scoreEntries(item)" :key="entry.key" class="dimension-pill">
                {{ entry.label }} {{ entry.value }}
              </span>
            </div>

            <p v-if="item.primary_reason" class="rejection-reason">{{ item.primary_reason }}</p>

            <div v-if="item.jd_hard_gaps.length" class="gap-tags">
              <el-tag v-for="(gap, idx) in item.jd_hard_gaps" :key="`${item.job_id}-gap-${idx}`" type="info" size="small">
                {{ gap }}
              </el-tag>
            </div>

            <div class="rejection-actions">
              <el-button size="small" @click="goToBoard(item.board_status, item.job_id)">去看板查看</el-button>
            </div>
          </article>
        </div>

        <el-pagination
          v-if="rejectionItems.length > 0"
          class="diagnostics-pagination"
          layout="total, sizes, prev, pager, next, jumper"
          :total="rejectionItems.length"
          :page-sizes="[10, 20]"
          :page-size="rejectionPageSize"
          :current-page="rejectionPage"
          @current-change="changeRejectionPage"
          @size-change="changeRejectionPageSize"
        />
      </el-card>

      <el-card shadow="never" class="diag-card">
        <template #header>
          <div class="card-head head-wrap">
            <div class="head-left">
              <b>高频 JD 硬缺口跨岗体检</b>
              <span class="head-meta tabular-nums">
                样本 {{ diagnostics.hard_gap_diagnostics.sampled_jobs }} 岗 · 含缺口 {{ diagnostics.hard_gap_diagnostics.jobs_with_gaps }} 岗 · 去重 {{ diagnostics.hard_gap_diagnostics.unique_gap_count }} 类
                <template v-if="diagnostics.hard_gap_diagnostics.unique_gap_count > diagnostics.hard_gap_diagnostics.items.length">
                  （仅展示前 {{ diagnostics.hard_gap_diagnostics.items.length }} 类）
                </template>
              </span>
            </div>
            <div class="filter-group" role="group" aria-label="缺口样本范围">
              <el-button
                v-for="opt in GAP_SCOPE_OPTIONS"
                :key="opt.value"
                size="small"
                :type="gapScope === opt.value ? 'primary' : 'default'"
                :plain="gapScope !== opt.value"
                @click="selectGapScope(opt.value)"
              >
                {{ opt.label }}
              </el-button>
            </div>
          </div>
        </template>

        <el-empty
          v-if="!diagnostics.hard_gap_diagnostics.items.length"
          description="当前样本范围内暂无记录到的 JD 硬缺口"
          :image-size="68"
        />

        <div v-else class="gap-cluster-list">
          <div
            v-for="(cluster, idx) in diagnostics.hard_gap_diagnostics.items"
            :key="cluster.gap_key"
            class="gap-cluster-item"
          >
            <button
              type="button"
              class="gap-cluster-trigger"
              :aria-expanded="expandedGapKey === cluster.gap_key"
              @click="toggleGap(cluster.gap_key)"
            >
              <div class="gap-cluster-main">
                <span class="gap-rank tabular-nums">#{{ idx + 1 }}</span>
                <div class="gap-label-block">
                  <strong class="gap-label">{{ cluster.label }}</strong>
                  <small v-if="cluster.aliases.length" class="gap-aliases">
                    合并表述：{{ cluster.aliases.join(' / ') }}
                  </small>
                </div>
              </div>
              <div class="gap-cluster-stats tabular-nums">
                <span class="gap-stat-hit">命中 {{ cluster.job_count }} 岗（{{ formatRate(cluster.share) }}）</span>
                <span class="gap-stat-risk" :class="{ 'has-risk': cluster.rejected_or_stale_count > 0 }">
                  涉被拒/未回 {{ cluster.rejected_or_stale_count }} 岗
                </span>
                <span class="gap-expand-text">
                  {{ expandedGapKey === cluster.gap_key ? '收起' : '展开' }}
                </span>
              </div>
            </button>

            <div v-if="expandedGapKey === cluster.gap_key" class="gap-matched-jobs">
              <div
                v-for="job in cluster.jobs"
                :key="`${cluster.gap_key}-${job.job_id}`"
                class="gap-job-row"
              >
                <div class="gap-job-info">
                  <div class="gap-job-head">
                    <strong class="gap-job-title">{{ job.company }} · {{ job.title }}</strong>
                    <el-tag size="small" type="info">{{ platformLabel(job.platform) }}</el-tag>
                    <el-tag
                      size="small"
                      :type="job.diagnosis_kind === 'rejected' ? 'danger' : job.diagnosis_kind === 'stale_no_reply' ? 'warning' : 'info'"
                    >
                      {{ boardStatusText(job.board_status) }}
                    </el-tag>
                  </div>
                  <div class="gap-job-sub tabular-nums">
                    <span>匹配分 {{ job.base_score }} / 综合分 {{ job.final_score }}</span>
                    <span class="gap-matched-text">原文：{{ job.matched_gap_text }}</span>
                  </div>
                </div>
                <el-button size="small" @click="goToBoard(job.board_status, job.job_id)">去看板查看</el-button>
              </div>
            </div>
          </div>
        </div>
      </el-card>
    </template>
  </section>
</template>

<style scoped>
.diagnostics {
  max-width: 1220px;
  margin: 0 auto;
  display: grid;
  gap: 18px;
}

.toolbar-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 14px 18px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}

.toolbar-groups {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 18px;
}

.toolbar-actions {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.filter-group {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.filter-group :deep(.el-button + .el-button) {
  margin-left: 0;
}

.filter-label {
  font-size: 13px;
  font-weight: 600;
  color: #475569;
  margin-right: 4px;
}

.diag-card {
  border-radius: 12px;
  border-color: #e6ebf2;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.head-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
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

.empty-wrap {
  display: grid;
  justify-items: center;
  gap: 8px;
}

.empty-links {
  display: inline-flex;
  gap: 16px;
  padding-bottom: 8px;
}

.funnel-module {
  display: grid;
  gap: 18px;
}

.funnel-bars {
  display: grid;
  gap: 12px;
}

.funnel-row {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr) 44px minmax(140px, 240px);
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
  font-weight: 700;
  color: #17233d;
}

.funnel-rate {
  font-size: 12px;
  color: #64748b;
}

.summary-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.pill {
  padding: 4px 10px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #334155;
  font-size: 12px;
  font-weight: 500;
}

.platform-table-wrap {
  overflow-x: auto;
}

.platform-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.platform-table th,
.platform-table td {
  padding: 10px 12px;
  border-bottom: 1px solid #e6ebf2;
  text-align: right;
  white-space: nowrap;
}

.platform-table th:first-child,
.platform-table td:first-child {
  text-align: left;
}

.platform-table thead th {
  font-weight: 600;
  color: #64748b;
  background: #f8fafd;
}

.platform-cell {
  font-weight: 600;
  color: #17233d;
}

.rejection-list {
  display: grid;
  gap: 12px;
}

.diagnostics-pagination {
  justify-content: flex-end;
  margin-top: 14px;
}

.rejection-card {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  background: #f8fafd;
  border: 1px solid #e6ebf2;
  border-radius: 10px;
}

.rejection-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.rejection-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.rejection-job {
  font-size: 14px;
  color: #17233d;
}

.rejection-scores {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.score-chip {
  padding: 3px 9px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
}

.score-chip.is-base {
  background: #dbeafe;
  color: #1d4ed8;
}

.score-chip.is-final {
  background: #eef2f6;
  color: #17233d;
}

.rejection-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: #64748b;
}

.dimension-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.dimension-pill {
  font-size: 12px;
  color: #475569;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 6px;
  padding: 2px 8px;
}

.rejection-reason {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: #334155;
}

.gap-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.rejection-actions {
  display: flex;
  justify-content: flex-end;
}

.gap-cluster-list {
  display: grid;
  gap: 10px;
}

.gap-cluster-item {
  border: 1px solid #e6ebf2;
  border-radius: 10px;
  overflow: hidden;
  background: #ffffff;
}

.gap-cluster-trigger {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 16px;
  background: #f8fafd;
  border: 0;
  cursor: pointer;
  text-align: left;
  font-family: inherit;
  transition: background-color 0.15s ease;
}

.gap-cluster-trigger:hover {
  background: #f0f6ff;
}

.gap-cluster-main {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.gap-rank {
  font-size: 12px;
  font-weight: 700;
  color: #2563eb;
  min-width: 26px;
}

.gap-label-block {
  display: grid;
  gap: 2px;
}

.gap-label {
  font-size: 14px;
  color: #17233d;
}

.gap-aliases {
  font-size: 12px;
  color: #64748b;
}

.gap-cluster-stats {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
}

.gap-stat-hit {
  color: #17233d;
  font-weight: 600;
}

.gap-stat-risk {
  color: #64748b;
}

.gap-stat-risk.has-risk {
  color: #b45309;
  font-weight: 600;
}

.gap-expand-text {
  color: #2563eb;
  font-weight: 600;
}

.gap-matched-jobs {
  display: grid;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid #e6ebf2;
  background: #ffffff;
}

.gap-job-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 12px;
  background: #f8fafd;
  border: 1px solid #e6ebf2;
  border-radius: 8px;
}

.gap-job-info {
  display: grid;
  gap: 4px;
}

.gap-job-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.gap-job-title {
  font-size: 13px;
  color: #17233d;
}

.gap-job-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: #475569;
}

.gap-matched-text {
  color: #64748b;
}

@media (max-width: 900px) {
  .funnel-row {
    grid-template-columns: 72px minmax(0, 1fr) 40px;
  }
  .funnel-rate {
    grid-column: 1 / -1;
    padding-left: 84px;
  }
}
</style>
