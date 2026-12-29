import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it, vi } from 'vitest'
import { ID_INJECTION_KEY } from 'element-plus'
import {
  INSURANCE_LABELS,
  MATERIAL_ERROR_LABELS,
  PREFILTER_REASON_LABELS,
  SCORE_MAX_VALUES,
  SEND_ERROR_LABELS,
  autoGreetingStatusLabel,
  batchStatusLabel,
  bottomLineStatusLabel,
  collectionStatusLabel,
  collectionStopReasonLabel,
  earlyExitTypeLabel,
  formatBenefitText,
  formatBottomLineRule,
  formatDateTime,
  formatUnifiedBenefits,
  isBottomLineTriggered,
  jobAvailabilityLabel,
  jobUnavailableReasonLabel,
  materialErrorLabel,
  materialRequestKindLabel,
  materialStatusLabel,
  prefilterReasonLabel,
  resolveMaterialApiError,
  reviewItemStatusLabel,
  riskCooldownModuleLabel,
  riskCooldownReasonLabel,
  scoreLabel,
  scoreMax,
  sendErrorLabel,
} from './labels'
import { ApiError } from '../api/client'
import ReviewProgress from '../components/reviews/ReviewProgress.vue'
import ReviewResult from '../components/reviews/ReviewResult.vue'
import ReviewDetailDrawer from '../components/reviews/ReviewDetailDrawer.vue'
import MaterialQueue from '../components/materials/MaterialQueue.vue'
import ApprovalPanel from '../components/sending/ApprovalPanel.vue'
import approvalSource from '../components/sending/ApprovalPanel.vue?raw'
import boardSource from '../views/JobBoardView.vue?raw'
import boardToolbarSource from '../components/board/BoardToolbar.vue?raw'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import boardHelpersSource from '../components/board/boardHelpers.ts?raw'
import screeningSource from '../views/ScreeningView.vue?raw'
import drawerSource from '../components/reviews/ReviewDetailDrawer.vue?raw'
import type { MaterialRequest } from '../types/materials'
import type { ReviewBatch, ReviewItemDetail, ReviewRecordPage } from '../types/reviews'

vi.mock('element-plus', async (importOriginal) => {
  const original = await importOriginal<typeof import('element-plus')>()
  const { defineComponent, h } = await import('vue')
  type CellSlot = (scope: { row: Record<string, unknown>; $index: number }) => import('vue').VNodeChild
  const passThrough = defineComponent({ setup: (_, { slots }) => () => slots.default?.() })
  const tableCol = defineComponent({
    props: { prop: String, label: String, width: [String, Number] },
    setup: () => () => null,
  })
  const table = defineComponent({
    props: { data: { type: Array as () => Record<string, unknown>[], default: () => [] } },
    setup(props, { slots }) {
      return () => {
        const cols = (slots.default?.() ?? []).filter((vnode) => vnode && typeof vnode.type !== 'symbol')
        return h('table', [
          h('thead', h('tr', cols.map((col) => h('th', String(col.props?.label ?? ''))))),
          h('tbody', props.data.map((row, $index) =>
            h('tr', cols.map((col) => {
              const colSlots = col.children as { default?: CellSlot } | null
              return h('td', {}, colSlots?.default ? [colSlots.default({ row, $index })] : String(row[String(col.props?.prop ?? '')] ?? ''))
            })),
          )),
        ])
      }
    },
  })
  const drawer = defineComponent({
    props: { modelValue: Boolean, title: String, size: String },
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-drawer-mock', 'data-title': props.title }, slots.default?.()) : null)
    },
  })
  return { ...original, ElDrawer: drawer, ElProgress: passThrough, ElTable: table, ElTableColumn: tableCol }
})

describe('Chinese UI label helpers and review/board rendering', () => {
  it('formats unified benefits as pure conclusions without basis or parens', () => {
    expect(INSURANCE_LABELS).toEqual({
      full: '五险一金',
      social_insurance_only: '仅五险',
      conditional: '有条件缴纳',
      absent: '无五险一金',
      unknown: '未说明',
    })
    expect(
      formatUnifiedBenefits({
        work_schedule: { category: 'double_day_off' },
        social_insurance_housing_fund: { category: 'full' },
      }),
    ).toBe('双休 · 五险一金')
    expect(
      formatUnifiedBenefits({
        work_schedule: { category: 'single_day_off' },
        social_insurance_housing_fund: { category: 'unknown' },
      }),
    ).toBe('单休')
    expect(
      formatUnifiedBenefits({
        work_schedule: { category: 'unknown' },
        social_insurance_housing_fund: { category: 'social_insurance_only' },
      }),
    ).toBe('仅五险')
    expect(
      formatUnifiedBenefits({
        work_schedule: { category: 'unknown' },
        social_insurance_housing_fund: { category: 'unknown' },
      }),
    ).toBe('未说明')
    expect(formatUnifiedBenefits(null)).toBe('未说明')
    expect(formatBenefitText('social_insurance_housing_fund', 'full', '全额缴纳')).toBe('五险一金（全额缴纳）')
    expect(formatBenefitText('work_schedule', 'double_day_off', '')).toBe('双休')
  })

  it('detects triggered bottom-line statuses cleanly', () => {
    expect(isBottomLineTriggered('hit')).toBe(true)
    expect(isBottomLineTriggered('violated')).toBe(true)
    expect(isBottomLineTriggered('clear')).toBe(false)
    expect(isBottomLineTriggered('unknown')).toBe(false)
  })

  it('maps dimensions, statuses, and bottom-line rules cleanly to Chinese', () => {
    expect(scoreLabel('core_responsibility_match')).toBe('核心职责匹配')
    expect(SCORE_MAX_VALUES).toEqual({
      core_responsibility_match: 45,
      transferable_capability: 25,
      hard_requirements_match: 15,
      tools_industry_match: 15,
    })
    expect(scoreMax('core_responsibility_match')).toBe(45)
    expect(scoreMax('transferable_capability')).toBe(25)
    expect(scoreMax('hard_requirements_match')).toBe(15)
    expect(scoreMax('tools_industry_match')).toBe(15)
    expect(scoreMax('unknown_dim')).toBeNull()
    expect(scoreMax('toString')).toBeNull()
    expect(bottomLineStatusLabel('clear')).toBe('通过')
    expect(bottomLineStatusLabel('violated')).toBe('触发底线')
    expect(bottomLineStatusLabel('hit')).toBe('触发底线')
    expect(bottomLineStatusLabel('unknown')).toBe('未说明')
    expect(jobAvailabilityLabel('active')).toBe('在招')
    expect(batchStatusLabel('completed')).toBe('已完成')
    expect(collectionStatusLabel('running')).toBe('采集中')
    expect(formatBottomLineRule({ id: 'bottom-line:1', rule: '不接受单休' }, 0)).toBe('不接受单休')
    expect(formatBottomLineRule({ id: 'bottom-line:2' }, 1)).toBe('底线规则 #2')
  })

  it('renders sequential batch number and Chinese status in ReviewProgress', async () => {
    const batch: ReviewBatch = {
      id: 'review-78a096603ec94ebfa694ba67b5489061',
      batch_seq: 2,
      mode: 'fake',
      status: 'completed',
      stop_reason: '',
      concurrency_limit: 5,
      selection: [],
      counts: { pending: 0, running: 0, success: 2, early_exit: 0, failed: 0 },
      items: [
        {
          id: 1,
          job_id: 1,
          stable_job_id: 'hash-1',
          title: '后端开发',
          company: '测试公司',
          status: 'success',
          error_code: '',
          invocation_count: 1,
          correction_count: 0,
          base_score: 80,
          primary_reason: '匹配',
          finished_at: '2026-11-27',
        },
      ],
      created_at: '2026-11-27',
      started_at: '2026-11-27',
      finished_at: '2026-11-27',
    }
    const html = await renderToString(h(ReviewProgress, { batch }))
    expect(html).toContain('批次 #2')
    expect(html).toContain('已完成')
    expect(html).not.toContain('review-78a096603ec94ebfa694ba67b5489061')
    expect(html).not.toContain('>completed<')
  })

  it('renders integer job_id instead of raw stable_job_id in ReviewResult', async () => {
    const records: ReviewRecordPage = {
      items: [
        {
          id: 10,
          batch_id: 'review-abc',
          batch_seq: 1,
          job_id: 7,
          status: 'success',
          error_code: '',
          base_score: 82,
          primary_reason: '职责高度一致',
          finished_at: '2026-11-27',
          stable_job_id: 'long-hash-xyz-007',
          title: 'Python 工程师',
          company: '测试公司',
        },
      ],
      page: 1,
      page_size: 10,
      total: 1,
    }
    const app = createSSRApp(ReviewResult, { records })
    app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('>7<')
    expect(html).toContain('82 分')
    expect(html).toContain('精筛详情')
    expect(html).not.toContain('查看冻结详情')
    expect(html).toContain('el-tag--success')
    expect(html).not.toContain('long-hash-xyz-007')

    const badgeRecords: ReviewRecordPage = {
      items: [
        { id: 11, batch_id: 'b1', job_id: 21, status: 'success', error_code: '', base_score: 68, primary_reason: '中分', finished_at: null, stable_job_id: 's2', title: '中分岗', company: 'B' },
        { id: 12, batch_id: 'b1', job_id: 22, status: 'success', error_code: '', base_score: 45, primary_reason: '低分', finished_at: null, stable_job_id: 's3', title: '低分岗', company: 'C' },
        { id: 13, batch_id: 'b1', job_id: 23, status: 'early_exit', error_code: '', base_score: null, primary_reason: null, early_exit_reason: '非目标', finished_at: null, stable_job_id: 's4', title: '预筛淘汰岗', company: 'D' },
      ],
      page: 1,
      page_size: 10,
      total: 3,
    }
    const badgeApp = createSSRApp(ReviewResult, { records: badgeRecords })
    badgeApp.provide(ID_INJECTION_KEY, { prefix: 101, current: 0 })
    const badgeHtml = await renderToString(badgeApp)
    expect(badgeHtml).toContain('68 分')
    expect(badgeHtml).toContain('45 分')
    expect(badgeHtml).toContain('el-tag--primary')
    expect(badgeHtml).toContain('el-tag--warning')
  })

  it('uses localized helpers and integer job_id on JobBoardView and PolicySettings', () => {
    const boardBundleSource = [boardSource, boardToolbarSource, boardJobCardSource, boardHelpersSource].join('\n')
    expect(boardJobCardSource).toContain('岗位 #{{ item.job_id }}')
    expect(boardJobCardSource).toContain('formatDateTime(')
    expect(boardSource).toContain('<ReviewDetailDrawer')
    expect(boardBundleSource).not.toContain('el-tooltip')
    expect(boardBundleSource).not.toContain('formatBenefitText')
    expect(boardJobCardSource).toContain('base_score')
    expect(boardJobCardSource).toContain('early_exit')
    expect(boardBundleSource).not.toContain('{{ check.id }}')
    expect(boardBundleSource).not.toContain('item.job_ref')
    expect(drawerSource).toContain('scoreLabel(')
    expect(drawerSource).toContain('check.rule')
    expect(drawerSource).toContain('bottomLineStatusLabel(check.status)')
    expect(boardToolbarSource).toContain("emit('batch', 'greeting')")
    expect(boardToolbarSource).toContain("emit('batch', 'resume')")
    expect(boardToolbarSource).toContain("emit('batch', 'both')")
    expect(boardToolbarSource).toContain('批量生成招呼语')
    expect(boardToolbarSource).toContain('批量生成定制简历')
    expect(boardToolbarSource).toContain('一键批量定制')
    expect(screeningSource).toContain('autoGenerateGreetings: true')
    expect(screeningSource).toContain('<ReviewDetailDrawer')
    expect(drawerSource).toContain('formatUnifiedBenefits(detail.review.benefits)')
    expect(drawerSource).toContain('isBottomLineTriggered(check.status)')
    expect(drawerSource).toContain('命中加分偏好：')
    expect(drawerSource).toContain('formatDateTime(detail.finished_at || detail.created_at)')
    expect(drawerSource).toContain('scoreMax(')
    expect(drawerSource).not.toContain('formatBenefitText')
    expect(drawerSource).not.toContain('bonusStatusLabel')
  })

  it('formats ISO timestamps to YYYY-MM-DD HH:mm:ss cleanly and guards invalid or empty inputs', () => {
    expect(formatDateTime('')).toBe('')
    expect(formatDateTime('   ')).toBe('')
    expect(formatDateTime(null)).toBe('')
    expect(formatDateTime(undefined)).toBe('')
    expect(formatDateTime('not-a-date')).toBe('not-a-date')
    expect(formatDateTime('  not-a-date  ')).toBe('not-a-date')
    expect(formatDateTime('bad-ts')).not.toBe('Invalid Date')

    const iso = '2026-12-02T12:46:18.598711+08:00'
    const d = new Date(iso)
    const pad = (n: number) => String(n).padStart(2, '0')
    const expectedLocal = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
    expect(formatDateTime(iso)).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
    expect(formatDateTime(iso)).toBe(expectedLocal)
  })

  it('guides missing selection error codes to 候选人资料 → 简历选择 and renders shared ReviewDetailDrawer', async () => {
    expect(MATERIAL_ERROR_LABELS.DISPLAY_COUNTS_NOT_CONFIRMED).toContain('候选人资料 → 简历选择')
    expect(MATERIAL_ERROR_LABELS.TECH_STACK_SELECTION_REQUIRED).toContain('候选人资料 → 简历选择')
    expect(MATERIAL_ERROR_LABELS.MATERIAL_INPUT_INCOMPLETE).toContain('候选人资料 → 简历选择')

    const loadingApp = createSSRApp(ReviewDetailDrawer, {
      modelValue: true,
      loading: true,
      error: '',
      detail: null,
    })
    loadingApp.provide(ID_INJECTION_KEY, { prefix: 300, current: 0 })
    const loadingHtml = await renderToString(loadingApp)
    expect(loadingHtml).toContain('data-title="精筛详情"')
    expect(loadingHtml).toContain('正在读取精筛详情…')

    const detail: ReviewItemDetail = {
      id: 1,
      status: 'success',
      created_at: '2026-12-02T12:46:18.598711+08:00',
      finished_at: '2026-12-02T12:47:00.000000+08:00',
      input_summary: {
        job: {
          title: '后端开发工程师',
          company: '测试科技有限公司',
          city: '深圳',
          salary: '15-22K',
          employment_type: 'full_time',
          jd_text: '负责后端服务开发',
        },
        candidate_facts: [],
        preferences: {
          priorities: ['双休'],
          bottom_lines: ['不接受单休'],
        },
        switches: { consider_ai_assistance: true },
      },
      review: {
        decision_type: 'full',
        role_summary: '负责业务系统后端开发',
        scores: {
          core_responsibility_match: 40,
          transferable_capability: 20,
          hard_requirements_match: 12,
          tools_industry_match: 11,
        },
        base_score: 83,
        primary_reason: '职责与技能匹配度高',
        bottom_line_checks: [{ rule: '不接受单休', status: 'clear', basis: '' }],
        bonus_checks: [{ rule: '双休', status: 'match', basis: '' }],
        benefits: {
          work_schedule: { category: 'double_day_off', basis: '' },
          social_insurance_housing_fund: { category: 'full', basis: '' },
        },
      },
      historical_projection: {
        decision_type: 'full',
        base_score: 83,
        benefit_adjustment: 8,
        bonus_adjustment: 5,
        total_adjustment: 13,
        final_score: 96,
        excluded_by_bottom_line: false,
        eligible: true,
        threshold: 70,
      },
      completion_policy: {
        threshold: 70,
        single_day_off_adjustment: -20,
        double_day_off_adjustment: 8,
        alternate_weekends_adjustment: 0,
        full_insurance_housing_fund_adjustment: 0,
        bonus_preference_points: 5,
        bonus_preference_cap: 10,
      },
    }
    const detailApp = createSSRApp(ReviewDetailDrawer, {
      modelValue: true,
      loading: false,
      error: '',
      detail,
    })
    detailApp.provide(ID_INJECTION_KEY, { prefix: 301, current: 0 })
    const detailHtml = await renderToString(detailApp)
    expect(detailHtml).toContain('detail-hero')
    expect(detailHtml).toContain('score-banner')
    expect(detailHtml).toContain('总分 96')
    expect(detailHtml).toContain('匹配分 83 / 100')
    expect(detailHtml).toContain('福利调整 8')
    expect(detailHtml).toContain('加分偏好 5')
    expect(detailHtml).toContain('门槛 70')
    expect(detailHtml).toContain('达到本次门槛')
    expect(detailHtml).toContain('底线排除：否')
    expect(detailHtml).toContain('核心职责匹配')
    expect(detailHtml).toContain('40 / 45')
    expect(detailHtml).toContain('可迁移能力')
    expect(detailHtml).toContain('20 / 25')
    expect(detailHtml).toContain('硬性资格匹配')
    expect(detailHtml).toContain('12 / 15')
    expect(detailHtml).toContain('工具与行业匹配')
    expect(detailHtml).toContain('11 / 15')
    expect(detailHtml).toContain('岗位核心主责')
    expect(detailHtml).toContain('主要理由')
    expect(detailHtml).toContain('底线、加分与福利核查')
    expect(detailHtml).toContain('命中加分偏好：')
    expect(detailHtml).toContain('岗位正文')
    expect(detailHtml).not.toContain('岗位正文（冻结快照）')
    expect(detailHtml).not.toContain('冻结资料')
    expect(detailHtml).not.toContain('冻结时间')
    expect(detailHtml).toContain('精筛时间：')
    expect(detailHtml).toContain('负责后端服务开发')
    expect(detailHtml).toContain(formatDateTime(detail.finished_at))
    expect(detailHtml).not.toContain('12:46:18.598711')
    expect(detailHtml).not.toContain('用工：')
    expect(detailHtml).not.toContain('本次采用的偏好')
    expect(detailHtml).not.toContain('完成时配置')

    const earlyExitDetail: ReviewItemDetail = {
      ...detail,
      id: 2,
      status: 'early_exit',
      review: {
        decision_type: 'early_exit',
        early_exit_type: 'non_target_direction',
        early_exit_reason: '岗位方向为纯电话销售',
        base_score: null,
      },
      historical_projection: undefined,
      completion_policy: undefined,
    }
    const earlyExitApp = createSSRApp(ReviewDetailDrawer, {
      modelValue: true,
      loading: false,
      error: '',
      detail: earlyExitDetail,
    })
    earlyExitApp.provide(ID_INJECTION_KEY, { prefix: 302, current: 0 })
    const earlyExitHtml = await renderToString(earlyExitApp)
    expect(earlyExitHtml).toContain('early-exit-card')
    expect(earlyExitHtml).toContain('预筛淘汰判定结果')
    expect(earlyExitHtml).toContain('淘汰原因：')
    expect(earlyExitHtml).toContain('非目标岗位方向')
    expect(earlyExitHtml).toContain('岗位方向为纯电话销售')
    expect(reviewItemStatusLabel('early_exit')).toBe('预筛淘汰')
    expect(earlyExitTypeLabel('unknown')).toBe('预筛淘汰')
    expect(earlyExitHtml).not.toContain('score-banner')
    expect(earlyExitHtml).not.toContain('dim-grid')
  })

  it('localizes material statuses, kinds, errors, Phase 2 greeting summary, and text-only ApprovalPanel cleanly', async () => {
    expect(materialStatusLabel('skipped')).toBe('无需生成')
    expect(materialStatusLabel('partial')).toBe('部分完成')
    expect(materialRequestKindLabel('greeting')).toBe('仅招呼语')
    expect(materialRequestKindLabel('resume')).toBe('仅定制简历')
    expect(autoGreetingStatusLabel('completed')).toBe('已完成')
    expect(materialErrorLabel('GREETING_URL_FORBIDDEN')).toContain('网址')
    expect(materialErrorLabel('GREETING_SENTENCE_LIMIT')).toContain('4 句')
    expect(materialErrorLabel('GREETING_LENGTH_INVALID')).toContain('180 字')
    expect(materialErrorLabel('GREETING_EVIDENCE_TEXT_MISSING')).toContain('真实内容')
    expect(materialErrorLabel('GREETING_EXPLICIT_CONTRADICTION')).toContain('精通')
    expect(materialErrorLabel('GREETING_SCHEMA_INVALID')).toContain('格式不符合')
    expect(materialErrorLabel('RESUME_SCHEMA_INVALID')).toBe('简历选材输出格式不符合契约，请重试。')
    expect(materialErrorLabel('MODEL_TIMEOUT,RESUME_OUTPUT_INVALID')).toBe(
      '模型调用超时，请稍后重试。；简历选材输出格式不符合契约，请重试。',
    )
    expect(materialErrorLabel('MODEL_TIMEOUT,MODEL_TIMEOUT')).toBe('模型调用超时，请稍后重试。')
    expect(materialErrorLabel(' MODEL_TIMEOUT , , CUSTOM_ERR , MODEL_TIMEOUT ')).toBe(
      '模型调用超时，请稍后重试。；CUSTOM_ERR',
    )
    expect(materialErrorLabel('JOB_MATERIAL_REQUEST_ACTIVE')).toContain('正在进行的生成或重排任务')
    expect(materialErrorLabel('PAGE_LIMIT_EXCEEDED')).toContain('两页上限')
    expect(materialErrorLabel('RESUME_VERSION_CONFLICT')).toContain('更新版本')
    expect(materialErrorLabel('MATERIAL_CONTRACT_VERSION_DRIFT')).toContain('契约版本已更新')
    expect(resolveMaterialApiError(new ApiError('JOB_MATERIAL_REQUEST_ACTIVE', '版本或活动请求发生冲突，请刷新后重试。', 409), '失败')).toContain('正在进行的生成或重排任务')
    expect(resolveMaterialApiError(new ApiError('RESUME_VERSION_CONFLICT', '冲突', 409), '失败')).toContain('更新版本')
    expect(resolveMaterialApiError(new ApiError('DETAIL_SOURCE_DRIFT', '该岗位的职位详情已变化', 409), '失败')).toBe('该岗位的职位详情已变化')

    const progressApp = createSSRApp(ReviewProgress, {
      batch: {
        id: 'review-phase2',
        batch_seq: 3,
        mode: 'fake',
        status: 'completed',
        stop_reason: '',
        concurrency_limit: 2,
        selection: [],
        counts: { pending: 0, running: 0, success: 2, early_exit: 0, failed: 0 },
        items: [],
        created_at: '2026-11-29',
        started_at: '2026-11-29',
        finished_at: '2026-11-29',
        auto_generate_greetings: true,
        auto_greeting_summary: {
          enabled: true,
          status: 'completed',
          eligible_count: 2,
          skipped_existing_count: 1,
          skipped_unavailable_count: 0,
          triggered_count: 1,
          success_count: 1,
          failed_count: 0,
          stop_reason: '',
        },
      } satisfies ReviewBatch,
    })
    progressApp.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    const progressHtml = await renderToString(progressApp)
    expect(progressHtml).toContain('阶段二自动生成招呼语')
    expect(progressHtml).toContain('跳过已有 1')

    const queueItems: MaterialRequest[] = [
      {
        id: 'mat-greeting-only-1',
        job_id: 7,
        job_ref: 'fixture-7',
        title: 'AI 应用工程师',
        company: '虚构智能',
        mode: 'fake',
        request_kind: 'greeting',
        status: 'completed',
        resume_status: 'skipped',
        greeting_status: 'success',
        error_code: '',
        correction_count: 0,
        resume_versions: [],
        greeting_versions: [],
        artifact_cleanup: [],
        version_changes: [],
        material_update_available: false,
        created_at: '2026-11-29',
        finished_at: '2026-11-29',
      },
    ]
    const queueApp = createSSRApp(MaterialQueue, { items: queueItems })
    queueApp.provide(ID_INJECTION_KEY, { prefix: 200, current: 0 })
    const queueHtml = await renderToString(queueApp)
    expect(queueHtml).toContain('仅招呼语')
    expect(queueHtml).toContain('无需生成')
    expect(queueHtml).not.toContain('>skipped<')

    expect(approvalSource).toContain('当前无定制简历，仅发送招呼语')
    expect(approvalSource).toContain(':disabled="!ready.resume"')
    expect(ApprovalPanel.__name).toBe('ApprovalPanel')
  })

  it('localizes Stage 2 send error codes cleanly', () => {
    expect(SEND_ERROR_LABELS.JOB_CLOSED).toBe('岗位已停招/下架，已自动关闭')
    expect(sendErrorLabel('JOB_CLOSED')).toBe('岗位已停招/下架，已自动关闭')
    expect(SEND_ERROR_LABELS.HR_ALREADY_CONTACTED_OTHER_JOB).toBe(
      '已与该 HR 沟通其他岗位，切换职位会通知对方，为避免重复打扰已自动跳过（如需沟通此新岗位，请前往 BOSS 手动确认）',
    )
    expect(sendErrorLabel('HR_ALREADY_CONTACTED_OTHER_JOB')).toContain('切换职位会通知对方')
    expect(sendErrorLabel('PRESET_GREETING_POPUP_BLOCKED')).toContain('自动/预设打招呼')
    expect(sendErrorLabel('OUTSIDE_SEND_WINDOW')).toContain('允许发送时段')
    expect(sendErrorLabel('DAILY_SEND_LIMIT_REACHED')).toContain('今日发送上限')
    expect(sendErrorLabel('SEND_NOT_STABLE')).toContain('状态未稳定')
    expect(sendErrorLabel('captcha')).toContain('验证码')
    expect(sendErrorLabel('RISK_COOLDOWN_ACTIVE')).toContain('风控冷却')
    expect(SEND_ERROR_LABELS.PLATFORM_SEND_UNSUPPORTED).toContain('连接器发送')
    expect(MATERIAL_ERROR_LABELS.PLATFORM_SEND_UNSUPPORTED).toContain('连接器发送')
    expect(sendErrorLabel('PLATFORM_SEND_UNSUPPORTED')).toContain('人工投递')
    expect(materialErrorLabel('PLATFORM_SEND_UNSUPPORTED')).toContain('人工投递')
    expect(
      resolveMaterialApiError(new ApiError('PLATFORM_SEND_UNSUPPORTED', 'fallback', 409), '失败'),
    ).toContain('连接器发送')
    expect(sendErrorLabel('UNKNOWN_CUSTOM_CODE')).toBe('UNKNOWN_CUSTOM_CODE')
    expect(sendErrorLabel('')).toBe('')
  })

  it('localizes stage2 collection, prefilter, and risk cooldown labels cleanly', () => {
    expect(PREFILTER_REASON_LABELS.inactive_hr_rejected).toBe('长期不活跃（僵尸岗）')
    expect(prefilterReasonLabel('inactive_hr_rejected')).toBe('长期不活跃（僵尸岗）')
    expect(collectionStopReasonLabel('detail_runtime_exception')).toContain('脚本读取异常')
    expect(collectionStopReasonLabel('consecutive_detail_runtime_errors')).toContain('连续 3 个岗位详情页脚本异常')
    expect(collectionStopReasonLabel('boss_search_empty_shell')).toContain('空壳页面')
    expect(collectionStopReasonLabel('RISK_COOLDOWN_ACTIVE')).toContain('风控冷却')
    expect(riskCooldownModuleLabel('collection')).toBe('岗位采集')
    expect(riskCooldownModuleLabel('sending')).toBe('投递发送')
    expect(riskCooldownModuleLabel('monitoring')).toBe('回复监测')
    expect(riskCooldownReasonLabel('safety_captcha')).toBe('验证码/安全验证')
    expect(riskCooldownReasonLabel('rate_limit')).toBe('频率限制')
  })

  it('localizes liepin collection, prefilter, unavailable, and cooldown labels while preserving BOSS defaults', () => {
    expect(PREFILTER_REASON_LABELS.unavailable_previously).toBe('历史已标记不可用（停招/登录墙/越界）')
    expect(prefilterReasonLabel('unavailable_previously')).toBe('历史已标记不可用（停招/登录墙/越界）')
    expect(collectionStopReasonLabel('liepin_login_wall_consecutive')).toContain('连续 5 个猎聘岗位触发登录墙')
    expect(collectionStopReasonLabel('safety_login_required')).toBe('BOSS 直聘登录状态已失效，请重新登录后再采集')
    expect(collectionStopReasonLabel('safety_login_required', 'boss')).toBe('BOSS 直聘登录状态已失效，请重新登录后再采集')
    expect(collectionStopReasonLabel('safety_login_required', 'liepin')).toBe('猎聘登录状态已失效，请重新登录后再采集')
    expect(collectionStopReasonLabel('job_unavailable:liepin_login_wall')).toContain('登录墙')
    expect(jobUnavailableReasonLabel('job_unavailable:job_closed')).toContain('停招')
    expect(jobUnavailableReasonLabel('job_unavailable:empty_jd')).toContain('详情内容为空')
    expect(jobUnavailableReasonLabel('job_unavailable:cleaned_jd_insufficient')).toContain('正文不足')
    expect(riskCooldownReasonLabel('liepin_login_wall_consecutive')).toBe('连续触发登录墙')
    expect(riskCooldownReasonLabel('safety_login_required', 'liepin')).toBe('猎聘登录失效')
    expect(riskCooldownReasonLabel('safety_login_required')).toBe('登录失效')
  })

  it('localizes 51job and zhilian prefilter, stop, prefix, and cooldown reason codes cleanly', () => {
    expect(PREFILTER_REASON_LABELS.irrelevant_title_rejected).toBe('标题与关键词不相关')
    expect(PREFILTER_REASON_LABELS.detail_filtered).toBe('详情二次过滤跳过')
    expect(prefilterReasonLabel('irrelevant_title_rejected')).toBe('标题与关键词不相关')
    expect(collectionStopReasonLabel('job51_transient_timeout')).toContain('前程无忧请求临时超时')
    expect(collectionStopReasonLabel('job51_fetch_aborted_timeout')).toContain('前程无忧页内请求等待超时')
    expect(collectionStopReasonLabel('job51_empty_evaluate')).toContain('前程无忧页内请求未返回结果')
    expect(collectionStopReasonLabel('job51_transient_fetch_error')).toContain('前程无忧页内请求发生临时异常')
    expect(collectionStopReasonLabel('job51_ui_filter_failed')).toContain('前程无忧页面官方筛选项未能生效')
    expect(collectionStopReasonLabel('job51_ui_filter_failed')).toContain('继续原任务')
    expect(collectionStopReasonLabel('JOB51_RESPONSE_INVALID_JSON')).toContain('合法 JSON')
    expect(collectionStopReasonLabel('JOB51_RESPONSE_INVALID_STRUCTURE')).toContain('数据结构异常')
    expect(collectionStopReasonLabel('ZHILIAN_SEARCH_NOT_CONFIRMED')).toContain('智联招聘搜索结果')
    expect(collectionStopReasonLabel('ZHILIAN_SEARCH_CONTROLS_MISSING')).toContain('搜索框或搜索按钮')
    expect(collectionStopReasonLabel('ZHILIAN_SEARCH_SUBMIT_FAILED')).toBe('智联招聘搜索提交失败，已安全停止')
    expect(collectionStopReasonLabel('ZHILIAN_SEARCH_SUBMIT_FAILED:button_missing')).toBe('智联招聘搜索提交失败，已安全停止')
    expect(collectionStopReasonLabel('zhilian_split_click_miss')).toContain('未能点中目标岗位卡片')
    expect(collectionStopReasonLabel('zhilian_split_detail_timeout')).toContain('双栏右侧详情加载超时')
    expect(collectionStopReasonLabel('detail_filtered:irrelevant_title_rejected')).toBe('详情二次过滤（标题与关键词不相关）')
    expect(collectionStopReasonLabel('detail_filtered:unknown_sub')).toBe('详情二次过滤跳过')
    expect(collectionStopReasonLabel('safety_login_required', '51job')).toBe('前程无忧登录状态已失效，请重新登录后再采集')
    expect(collectionStopReasonLabel('safety_login_required', 'zhilian')).toBe('智联招聘登录状态已失效，请重新登录后再采集')
    expect(riskCooldownReasonLabel('login_required', '51job')).toBe('前程无忧登录失效')
    expect(riskCooldownReasonLabel('safety_login_required', '51job')).toBe('前程无忧登录失效')
    expect(riskCooldownReasonLabel('login_required', 'zhilian')).toBe('智联招聘登录失效')
    expect(riskCooldownReasonLabel('safety_login_required', 'zhilian')).toBe('智联招聘登录失效')
    expect(riskCooldownReasonLabel('login_required', 'boss')).toBe('登录失效')
  })

  it('localizes connector_terminal CDP endpoint and address errors to Chinese guidance without hardcoded ports', () => {
    const endpointErrors = [
      'connector_terminal:CDP_ENDPOINT_ERROR:init:2026-12-28T02:05:33.856+00:00',
      'connector_terminal:CDP_ENDPOINT_TIMEOUT:init:2026-12-28T02:05:33.856+00:00',
      'connector_terminal:CDP_ENDPOINT_STATUS:init:2026-12-28T02:05:33.856+00:00',
      'connector_terminal:CDP_WS_TIMEOUT:init:2026-12-28T02:05:33.856+00:00',
    ]
    for (const raw of endpointErrors) {
      const label = collectionStopReasonLabel(raw)
      expect(label).toContain('设置 → 连接与模型')
      expect(label).toContain('专用 Chrome')
      expect(label).not.toContain('connector_terminal')
      expect(label).not.toContain('9222')
      expect(label).not.toContain('9223')
    }

    const addressErrors = [
      'connector_terminal:LOOPBACK_CDP_REQUIRED:init:2026-12-28T02:05:33.856+00:00',
      'connector_terminal:INVALID_WS_ADDRESS:init:2026-12-28T02:05:33.856+00:00',
    ]
    for (const raw of addressErrors) {
      const label = collectionStopReasonLabel(raw)
      expect(label).toContain('设置 → 连接与模型')
      expect(label).toContain('调试地址')
      expect(label).not.toContain('connector_terminal')
      expect(label).not.toContain('9222')
      expect(label).not.toContain('9223')
    }
  })
})
