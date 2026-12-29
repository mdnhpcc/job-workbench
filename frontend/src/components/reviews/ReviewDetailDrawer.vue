<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElCollapse, ElCollapseItem, ElDrawer, ElTag } from 'element-plus'
import type { ReviewItemDetail } from '../../types/reviews'
import {
  bottomLineStatusLabel,
  earlyExitTypeLabel,
  formatDateTime,
  formatUnifiedBenefits,
  isBottomLineTriggered,
  reviewItemStatusLabel,
  scoreLabel,
  scoreMax,
} from '../../utils/labels'

const props = defineProps<{
  modelValue: boolean
  loading: boolean
  error: string
  detail: ReviewItemDetail | null
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
}>()

const jdCollapse = ref<string[]>([])

const hardGaps = computed(() =>
  (props.detail?.review?.jd_hard_gaps ?? [])
    .map(item => String(item ?? '').trim())
    .filter(Boolean),
)

watch(
  () => [props.detail?.id, props.modelValue] as const,
  ([nextId, open], [prevId]) => {
    if (!open || nextId !== prevId) {
      jdCollapse.value = []
    }
  },
)

function statusTagType(status: string): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'success') return 'success'
  if (status === 'early_exit') return 'warning'
  if (status === 'failed') return 'danger'
  return 'info'
}

function bottomLineTagType(status: string): 'danger' | 'success' | 'info' {
  if (isBottomLineTriggered(status)) return 'danger'
  if (status === 'clear') return 'success'
  return 'info'
}

function scoreBarWidth(score: number, key: string): string {
  const max = scoreMax(key)
  if (!max || max <= 0) return '0%'
  const pct = Math.min(100, Math.max(0, Math.round((score / max) * 100)))
  return `${pct}%`
}
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    title="精筛详情"
    size="55%"
    @update:model-value="value => emit('update:modelValue', value)"
  >
    <p v-if="loading">正在读取精筛详情…</p>
    <p v-else-if="error" class="error">{{ error }}</p>
    <section v-else-if="detail" class="detail">
      <div class="detail-hero">
        <div class="hero-top">
          <h2>{{ detail.input_summary.job.title }}</h2>
          <el-tag :type="statusTagType(detail.status)">
            {{ reviewItemStatusLabel(detail.status) }}
          </el-tag>
        </div>
        <p class="hero-meta">
          {{ detail.input_summary.job.company }}
          · {{ detail.input_summary.job.city }}
          · {{ detail.input_summary.job.salary }}
        </p>
        <p class="hero-time">
          精筛时间：{{ formatDateTime(detail.finished_at || detail.created_at) }}
        </p>
      </div>

      <div v-if="detail.review && detail.review.decision_type === 'early_exit'" class="early-exit-card">
        <div class="card-head">
          <h3>预筛淘汰判定结果</h3>
          <el-tag type="warning">{{ earlyExitTypeLabel(detail.review.early_exit_type ?? '') }}</el-tag>
        </div>
        <p><b>淘汰原因：</b>{{ detail.review.early_exit_reason }}</p>
      </div>

      <template v-else-if="detail.review">
        <div v-if="detail.completion_policy && detail.historical_projection" class="score-banner">
          <div class="score-banner-top">
            <div class="total-score-box">
              <strong>总分 {{ detail.historical_projection.final_score }}</strong>
            </div>
            <div class="score-tags">
              <el-tag :type="detail.historical_projection.eligible ? 'success' : 'warning'">
                {{ detail.historical_projection.eligible ? '达到本次门槛' : '未达到本次门槛' }}
              </el-tag>
              <el-tag :type="detail.historical_projection.excluded_by_bottom_line ? 'danger' : 'info'">
                底线排除：{{ detail.historical_projection.excluded_by_bottom_line ? '是' : '否' }}
              </el-tag>
            </div>
          </div>
          <div class="metric-chips">
            <span class="metric-chip">匹配分 {{ detail.historical_projection.base_score }} / 100</span>
            <span class="metric-chip">福利调整 {{ detail.historical_projection.benefit_adjustment }}</span>
            <span class="metric-chip">加分偏好 {{ detail.historical_projection.bonus_adjustment }}</span>
            <span class="metric-chip">门槛 {{ detail.completion_policy.threshold }}</span>
          </div>
        </div>

        <div v-if="detail.review.scores && Object.keys(detail.review.scores).length" class="dim-grid">
          <div v-for="(score, key) in detail.review.scores" :key="key" class="dim-card">
            <div class="dim-head">
              <span class="dim-label">{{ scoreLabel(String(key)) }}</span>
              <strong class="dim-value">
                {{ score }}{{ scoreMax(String(key)) !== null ? ` / ${scoreMax(String(key))}` : '' }}
              </strong>
            </div>
            <div class="dim-bar-track">
              <div class="dim-bar-fill" :style="{ width: scoreBarWidth(Number(score), String(key)) }" />
            </div>
          </div>
        </div>

        <div class="reason-card">
          <div v-if="detail.review.role_summary" class="reason-block">
            <h4>岗位核心主责</h4>
            <p>{{ detail.review.role_summary }}</p>
          </div>
          <div v-if="detail.review.primary_reason" class="reason-block">
            <h4>主要理由</h4>
            <p>{{ detail.review.primary_reason }}</p>
          </div>
        </div>

        <div class="hard-gaps-card">
          <div class="card-head">
            <h3>JD 硬缺口清单</h3>
            <el-tag size="small" :type="hardGaps.length ? 'warning' : 'success'">
              {{ hardGaps.length ? `${hardGaps.length} 项` : '无明显硬缺口' }}
            </el-tag>
          </div>
          <p class="hard-gaps-note">
            仅列出 JD 明确要求但当前事实母版暂未覆盖的硬性项，供评估与面试准备参考。
          </p>
          <ul v-if="hardGaps.length" class="hard-gaps-list">
            <li v-for="(gap, index) in hardGaps" :key="index" class="hard-gap-item">
              {{ gap }}
            </li>
          </ul>
          <p v-else class="hard-gaps-empty">
            当前未识别到明显硬性缺口（或该历史精筛记录未提取此项）。
          </p>
        </div>

        <div class="checks-card">
          <h3>底线、加分与福利核查</h3>
          <ul v-if="(detail.review.bottom_line_checks ?? []).length" class="bottom-line-list">
            <li v-for="(check, index) in detail.review.bottom_line_checks ?? []" :key="index" class="bottom-line-item">
              <span class="bottom-line-rule">{{ check.rule }}</span>
              <el-tag size="small" :type="bottomLineTagType(check.status)">
                {{ bottomLineStatusLabel(check.status) }}
              </el-tag>
              <span v-if="isBottomLineTriggered(check.status) && check.basis" class="bottom-line-basis">
                {{ check.basis }}
              </span>
            </li>
          </ul>
          <div v-if="(detail.review.bonus_checks ?? []).some(b => b.status === 'match')" class="bonus-row">
            <span class="bonus-label">命中加分偏好：</span>
            <el-tag
              v-for="(bonus, index) in (detail.review.bonus_checks ?? []).filter(b => b.status === 'match')"
              :key="index"
              size="small"
              type="success"
            >
              {{ bonus.rule }}
            </el-tag>
          </div>
          <p v-if="detail.review.benefits" class="benefits-line">
            福利待遇：{{ formatUnifiedBenefits(detail.review.benefits) }}
          </p>
        </div>
      </template>

      <el-collapse v-model="jdCollapse" class="jd-collapse">
        <el-collapse-item name="jd" title="岗位正文">
          <p class="preserve-text">{{ detail.input_summary.job.jd_text || '本次未提供岗位正文' }}</p>
        </el-collapse-item>
      </el-collapse>
    </section>
  </el-drawer>
</template>

<style scoped>
.error {
  color: #b42318;
}

.detail {
  display: grid;
  gap: 14px;
}

.detail p,
.detail h2,
.detail h3,
.detail h4 {
  margin: 0;
}

.detail-hero,
.early-exit-card,
.score-banner,
.reason-card,
.hard-gaps-card,
.checks-card {
  padding: 16px;
  border-radius: 10px;
  border: 1px solid #e2e9f3;
  background: #fff;
  display: grid;
  gap: 8px;
}

.detail-hero {
  background: #f8fbff;
}

.hero-top,
.card-head,
.score-banner-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.hero-top h2 {
  font-size: 18px;
  color: #1f2d3d;
}

.hero-meta {
  font-size: 14px;
  color: #344357;
}

.hero-time {
  font-size: 12px;
  color: #65738c;
}

.early-exit-card {
  background: #fdf6ec;
  border-color: #f3d9b1;
}

.early-exit-card h3 {
  font-size: 15px;
  color: #8a5a14;
}

.score-banner {
  background: #f4f8ff;
  border-color: #d6e4f7;
  gap: 12px;
}

.total-score-box {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.total-score-box strong {
  font-size: 22px;
  color: #1e5ca6;
}

.score-tags,
.metric-chips,
.bonus-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.metric-chip {
  padding: 4px 10px;
  border-radius: 6px;
  background: #fff;
  border: 1px solid #dce6f3;
  font-size: 13px;
  color: #344357;
}

.dim-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.dim-card {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #e2e9f3;
  background: #f9fbfd;
  display: grid;
  gap: 8px;
}

.dim-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}

.dim-label {
  color: #5b6b82;
}

.dim-value {
  color: #1f2d3d;
}

.dim-bar-track {
  height: 6px;
  border-radius: 999px;
  background: #e5ecf5;
  overflow: hidden;
}

.dim-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: #2f6fbe;
}

.reason-card {
  border-left: 4px solid #2f6fbe;
  gap: 12px;
}

.reason-block {
  display: grid;
  gap: 4px;
}

.reason-block h4 {
  font-size: 13px;
  color: #5b6b82;
}

.reason-block p {
  font-size: 14px;
  line-height: 1.6;
  color: #1f2d3d;
}

.hard-gaps-card {
  gap: 10px;
}

.hard-gaps-card h3 {
  font-size: 15px;
  color: #1f2d3d;
}

.hard-gaps-note {
  font-size: 12px;
  color: #65738c;
  line-height: 1.5;
}

.hard-gaps-list {
  margin: 0;
  padding-left: 18px;
  display: grid;
  gap: 6px;
  font-size: 13px;
  line-height: 1.55;
  color: #1f2d3d;
}

.hard-gaps-empty {
  font-size: 13px;
  color: #5b6b82;
}

.checks-card h3 {
  font-size: 15px;
  color: #1f2d3d;
}

.bottom-line-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 8px;
}

.bottom-line-item {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13px;
  color: #344357;
}

.bottom-line-basis {
  color: #65738c;
}

.bonus-label,
.benefits-line {
  font-size: 13px;
  color: #344357;
}

.jd-collapse {
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid #e2e9f3;
}

.jd-collapse :deep(.el-collapse-item__header) {
  padding: 0 16px;
  font-weight: 600;
}

.jd-collapse :deep(.el-collapse-item__content) {
  padding: 12px 16px 16px;
}

.preserve-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  padding: 14px;
  background: #f6f8fb;
  border: 1px solid #dfe6f0;
  border-radius: 8px;
}
</style>
