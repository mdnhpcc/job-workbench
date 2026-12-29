import { describe, it, expect } from 'vitest'
import appSource from '../App.vue?raw'
import settingsSource from './SettingsView.vue?raw'
import candidateProfileSource from './CandidateProfileView.vue?raw'
import importPreviewSource from '../components/candidate/ImportPreview.vue?raw'
import factEditorSource from '../components/candidate/FactEditor.vue?raw'
import collectionSource from './CollectionView.vue?raw'
import screeningSource from './ScreeningView.vue?raw'
import boardSource from './JobBoardView.vue?raw'
import boardToolbarSource from '../components/board/BoardToolbar.vue?raw'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import boardHelpersSource from '../components/board/boardHelpers.ts?raw'
import boardMonitorControllerSource from '../components/board/boardMonitorController.ts?raw'
import boardTopNDialogSource from '../components/board/BoardTopNConfirmDialog.vue?raw'
import {
  FOLLOWUP_ACTIONS_BY_STATUS,
  buildBatchGreetingApproval,
  followupActionLabel,
  resolveJobCapabilities,
  safeExternalJobUrl,
  syncApprovedWithBoard,
} from '../components/board/boardHelpers'
import policySettingsSource from '../components/reviews/PolicySettings.vue?raw'
import workspaceDrawerSource from '../components/board/JobWorkspaceDrawer.vue?raw'
import approvalSource from '../components/sending/ApprovalPanel.vue?raw'
import materialPanelSource from '../components/materials/MaterialPanel.vue?raw'
import resumePreviewSource from '../components/materials/ResumePreview.vue?raw'
import greetingEditorSource from '../components/materials/GreetingEditor.vue?raw'
import mockInterviewSource from '../components/materials/MockInterviewPanel.vue?raw'

describe('stage 4A Option A compact board cards, workspace drawer, and net-screen cleanup', () => {
  it('places 精筛详情 and safe external original page buttons inside .job-top-right below .score and moves panels to JobWorkspaceDrawer', () => {
    expect(boardJobCardSource).toContain('精筛详情')
    expect(boardJobCardSource).toContain('原岗位页面')
    expect(boardSource).toContain('ReviewDetailDrawer')
    expect(boardSource).toContain('JobWorkspaceDrawer')
    expect(boardSource).toContain('reviewItem')
    expect(boardSource).not.toContain('岗位详情')
    expect(boardSource).not.toContain('JobDetailDialog')
    expect(boardSource).not.toContain('collectionJobDetail')
    expect(boardHelpersSource).toContain("'noopener,noreferrer'")
    expect(boardHelpersSource).toContain("parsed.protocol === 'http:' || parsed.protocol === 'https:'")

    const jobTopSection = boardJobCardSource.slice(
      boardJobCardSource.indexOf('<div class="job-top">'),
      boardJobCardSource.indexOf('<template v-if="item.review.decision_type === \'early_exit\'">'),
    )
    expect(jobTopSection).toContain('class="job-top-right"')
    expect(jobTopSection).toContain('class="card-side-actions"')
    expect(jobTopSection).toContain('role="group"')
    expect(jobTopSection).toContain('aria-label="岗位快捷入口"')
    expect(jobTopSection).toContain("emit('open-review-detail', item.review_item_id)")
    expect(jobTopSection).toContain('openExternalJob(item.detail_url)')

    expect(boardSource).not.toContain('<MaterialPanel')
    expect(boardSource).not.toContain('<MockInterviewPanel')
    expect(boardSource).not.toContain('<ApprovalPanel')
    expect(boardSource).not.toContain('<el-collapse>')
    expect(boardJobCardSource).toContain('已加入批量发送')
    expect(boardJobCardSource).toContain("emit('open-workspace', item, 'materials')")
    expect(boardJobCardSource).toContain("emit('open-workspace', item, 'approval')")
    expect(boardJobCardSource).toContain("emit('open-workspace', item, 'interview')")
    expect(boardJobCardSource).toContain('定制简历与招呼语')
    expect(boardJobCardSource).toContain('审核并确认发送')
    expect(boardJobCardSource).toContain('模拟面试')
    expect(boardJobCardSource).toContain('is-focused')
    expect(boardSource).toContain('getOverviewSummary')
    expect(boardToolbarSource).toContain('statusCounts?.[value] ?? 0')
    expect(boardSource).not.toContain('状态历史')
    expect(boardSource).not.toContain('followupHistory')
    expect(boardSource).toContain('const pageSize = ref(initialBoardState.pageSize)')
    expect(boardSource).toContain('function changePageSize(value: number)')
    expect(boardSource).toContain('v-if="data && data.total > 0"')
    expect(boardSource).toContain('layout="total, sizes, prev, pager, next, jumper"')
    expect(boardSource).toContain(':page-sizes="[10, 20]"')
    expect(boardSource).toContain('@size-change="changePageSize"')

    const earlyExitSection = boardJobCardSource.slice(
      boardJobCardSource.indexOf('<template v-if="item.review.decision_type === \'early_exit\'">'),
      boardJobCardSource.indexOf('<template v-else>'),
    )
    expect(earlyExitSection).not.toContain('class="followup"')
    expect(earlyExitSection).not.toContain('精筛详情')
    expect(earlyExitSection).not.toContain('原岗位页面')

    expect(workspaceDrawerSource).toContain('<el-drawer')
    expect(workspaceDrawerSource).toContain('<el-tabs')
    expect(workspaceDrawerSource).toContain('<MaterialPanel')
    expect(workspaceDrawerSource).toContain('<ApprovalPanel')
    expect(workspaceDrawerSource).toContain('embedded')
    expect(workspaceDrawerSource).toContain(':initial-selected="Boolean(approvedItem)"')
    expect(workspaceDrawerSource).toContain('<MockInterviewPanel')

    expect(approvalSource).toContain('embedded?: boolean')
    expect(approvalSource).toContain('initialSelected?: boolean')
    expect(approvalSource).toContain("v-if=\"runtimeMode === 'disabled'\"")
    expect(mockInterviewSource).toContain('embedded?: boolean')

    expect(safeExternalJobUrl('https://www.zhipin.com/job_detail/abc.html')).toBe('https://www.zhipin.com/job_detail/abc.html')
    expect(safeExternalJobUrl('  http://fixture.invalid/job/1  ')).toBe('http://fixture.invalid/job/1')
    expect(safeExternalJobUrl('javascript:alert(1)')).toBeNull()
    expect(safeExternalJobUrl('data:text/html,<script>alert(1)</script>')).toBeNull()
    expect(safeExternalJobUrl('file:///C:/secret.txt')).toBeNull()
    expect(safeExternalJobUrl('')).toBeNull()
    expect(safeExternalJobUrl('   ')).toBeNull()
    expect(safeExternalJobUrl('not-a-url')).toBeNull()
    expect(safeExternalJobUrl(undefined)).toBeNull()
  })

  it('removes stage headers and normal-mode alert banners while preserving disabled, error, and safety alerts', () => {
    expect(appSource).not.toContain('安全边界')
    expect(appSource).not.toContain('本地工作台')
    expect(appSource).toContain('ElConfigProvider')
    expect(appSource).toContain('element-plus/es/locale/lang/zh-cn')
    expect(appSource).toContain('<el-config-provider :locale="zhCn">')

    expect(settingsSource).not.toContain('<header>')
    expect(settingsSource).not.toContain('Key 不会进入 SQLite')
    expect(settingsSource).toContain("v-if=\"adapterMode === 'disabled'\"")

    expect(candidateProfileSource).not.toContain('第二阶段 · 本地候选资料')
    expect(candidateProfileSource).not.toContain('<h1>候选人资料</h1>')
    expect(candidateProfileSource).toContain('factSaveError')

    expect(importPreviewSource).not.toContain('安心提示')
    expect(importPreviewSource).toContain('重新导入会替换')
    expect(importPreviewSource).toContain('模型归类会将提取的简历全文')

    expect(factEditorSource).not.toContain('一寸或二寸仅作参考')
    expect(factEditorSource).toContain('const photoLoading =')
    expect(factEditorSource).toContain('const selectedHeaderExtras =')

    expect(collectionSource).not.toContain('第三阶段 · 采集准备')
    expect(collectionSource).not.toContain('<h1>岗位采集</h1>')
    expect(collectionSource).not.toContain('真实 BOSS 验证未授权')
    expect(collectionSource).not.toContain('Chrome 模式开始后会通过所填 CDP 会话')
    expect(collectionSource).toContain('task && task.search.filter_version !== 2')

    expect(screeningSource).not.toContain('第四阶段 · 精筛契约')
    expect(screeningSource).not.toContain('<h1>LLM 精筛</h1>')
    expect(screeningSource).toContain("v-if=\"runtimeMode === 'disabled'\"")

    expect(boardSource).not.toContain('<header>')
    expect(boardSource).not.toContain('第六阶段')
    expect(boardJobCardSource).not.toContain('<header>')
    expect(boardJobCardSource).not.toContain('第六阶段')
    expect(boardToolbarSource).toContain("v-if=\"sendMode === 'disabled'\"")

    expect(materialPanelSource).not.toContain('resolveModeMessage')
    expect(resumePreviewSource).not.toContain('成品完整性会在预览前复核')
    expect(greetingEditorSource).not.toContain('发送仍需你自行确认')
    expect(greetingEditorSource).toContain('内容需人工修改后使用')
    expect(mockInterviewSource).not.toContain('请在相应对话中粘贴复制的文本')
    expect(mockInterviewSource).toContain('只生成两份可复制文本')
  })

  it('displays compact send-window status strip and settings?tab=safety links beside confirmBatch and monitor refresh', () => {
    expect(boardSource).toContain('createBoardMonitorController')
    expect(boardMonitorControllerSource).toContain('getSendingPolicy')
    expect(boardToolbarSource).toContain('send-window-strip')
    expect(boardToolbarSource).toContain('sendWindowStatusText')
    expect(boardToolbarSource).toContain('<RouterLink to="/settings?tab=safety" class="policy-adjust-link">调整策略</RouterLink>')
    expect(boardHelpersSource).toContain('当前不在发送窗口，下一时段：')

    expect(boardMonitorControllerSource).toContain('getChatReplies')
    expect(boardMonitorControllerSource).toContain('scanChatReplies')
    expect(boardToolbarSource).toContain('刷新 HR 回复')
    expect(boardToolbarSource).toContain('<RouterLink to="/settings?tab=safety" class="policy-adjust-link">调整监测</RouterLink>')
    expect(boardJobCardSource).toContain('hr-reply-strip')
    expect(boardJobCardSource).toContain('打开 BOSS 聊天')
    expect(boardSource).toContain('monitor.monitorState.value?.safety_alert')
    expect(boardSource).not.toContain('已阅')
    expect(boardJobCardSource).not.toContain('已阅')
    expect(boardToolbarSource).not.toContain('已阅')
  })

  it('uses model-match threshold copy, direct awaiting_reply->interviewable, undo/restore labels, and production temp-window notice', () => {
    expect(boardToolbarSource).toContain('门槛 {{ data.policy.threshold }} · 共 {{ data.total }} 岗')
    expect(policySettingsSource).toContain('模型匹配分门槛')
    expect(policySettingsSource).toContain(':min="0" :max="100"')
    expect(policySettingsSource).toContain('推荐门槛按「模型匹配分（满分 100）」判定')
    expect(boardJobCardSource).toContain('item.projection.base_score !== null && item.projection.base_score < threshold')
    expect(boardJobCardSource).toContain('当前模型匹配分 ${item.projection.base_score} 低于门槛 ${threshold}')
    expect(boardJobCardSource).toContain('followupActionLabel(item.followup.status, action)')

    expect(FOLLOWUP_ACTIONS_BY_STATUS.awaiting_reply).toEqual([
      'communicating',
      'interviewable',
      'rejected',
      'restore',
      'hidden',
    ])
    expect(FOLLOWUP_ACTIONS_BY_STATUS.communicating).toContain('restore')
    expect(FOLLOWUP_ACTIONS_BY_STATUS.communicating).not.toContain('offer')
    expect(FOLLOWUP_ACTIONS_BY_STATUS.interviewable).toEqual(['offer', 'rejected', 'restore', 'hidden'])
    expect(FOLLOWUP_ACTIONS_BY_STATUS.offer).toEqual(['rejected', 'restore', 'hidden'])
    expect(FOLLOWUP_ACTIONS_BY_STATUS.rejected).toContain('restore')
    expect(FOLLOWUP_ACTIONS_BY_STATUS.hidden).toEqual(['restore'])

    expect(followupActionLabel('hidden', 'restore')).toBe('恢复')
    expect(followupActionLabel('awaiting_reply', 'restore')).toBe('撤回上一步')
    expect(followupActionLabel('communicating', 'restore')).toBe('撤回上一步')
    expect(followupActionLabel('interviewable', 'restore')).toBe('撤回上一步')
    expect(followupActionLabel('interviewable', 'offer')).toBe('标记已拿 Offer')
    expect(followupActionLabel('offer', 'restore')).toBe('撤回上一步')
    expect(followupActionLabel('rejected', 'restore')).toBe('撤回上一步')
    expect(followupActionLabel('awaiting_reply', 'interviewable')).toBe('标记可面试')
    expect(boardJobCardSource).toContain('interview_record_count')
    expect(boardJobCardSource).toContain("emit('open-workspace', item, 'interview_archive')")

    expect(approvalSource).toContain("v-if=\"runtimeMode === 'production'\"")
    expect(approvalSource).toContain('发送时将在专用 Chrome 中自动打开后台标签页完成发送并安全关闭')
    expect(approvalSource).toContain('受 BOSS 单会话机制影响原聊天页可能短暂提示重连')
  })

  it('drives board card, workspace drawer, and Top-N skip summaries strictly from job capabilities with legacy fixture fallback', () => {
    // Explicit capabilities respected
    expect(
      resolveJobCapabilities({
        detail_url: 'https://www.liepin.com/job/1.shtml',
        capabilities: {
          can_open_source_url: true,
          can_send_via_connector: false,
          can_monitor_chat: false,
        },
      }),
    ).toEqual({
      can_open_source_url: true,
      can_send_via_connector: false,
      can_monitor_chat: false,
    })

    // Legacy fixtures without capabilities default safely
    expect(
      resolveJobCapabilities({ detail_url: 'https://www.zhipin.com/job_detail/1.html' }),
    ).toEqual({
      can_open_source_url: true,
      can_send_via_connector: true,
      can_monitor_chat: true,
    })
    expect(resolveJobCapabilities({ detail_url: '' })).toEqual({
      can_open_source_url: false,
      can_send_via_connector: true,
      can_monitor_chat: true,
    })

    // Batch approval builder blocks unsupported jobs and accepts legacy fixtures
    const unsupportedApproval = buildBatchGreetingApproval({
      job_id: 9,
      detail_url: 'https://www.liepin.com/job/9.shtml',
      capabilities: {
        can_open_source_url: true,
        can_send_via_connector: false,
        can_monitor_chat: false,
      },
      latest_greeting: { id: 'g9', text: '您好，期待沟通', review_status: 'ready' },
      latest_resume_id: 'r9',
    })
    expect(unsupportedApproval).toBeNull()

    const legacyApproval = buildBatchGreetingApproval({
      job_id: 10,
      detail_url: 'https://www.zhipin.com/job_detail/10.html',
      latest_greeting: { id: 'g10', text: '您好，期待沟通', review_status: 'ready' },
      latest_resume_id: 'r10',
    })
    expect(legacyApproval).toEqual({
      job_id: 10,
      resume_version_id: 'r10',
      greeting_version_id: 'g10',
      send_images: false,
    })

    // syncApprovedWithBoard removes jobs that no longer support connector sending
    const synced = syncApprovedWithBoard(
      {
        9: { job_id: 9, resume_version_id: 'r9', greeting_version_id: 'g9', send_images: false },
      },
      {
        page: 1,
        page_size: 10,
        total: 1,
        policy: {
          id: 'p1',
          threshold: 65,
          single_day_off_adjustment: -20,
          double_day_off_adjustment: 0,
          alternate_weekends_adjustment: 0,
          full_insurance_housing_fund_adjustment: 0,
          bonus_preference_points: 2,
          bonus_preference_cap: 10,
          aggregation_version: 'deterministic-sum-v2',
          created_at: '2026-12-25',
        },
        items: [
          {
            review_item_id: 1,
            job_id: 9,
            job_ref: 'lp-9',
            platform: 'liepin',
            ingest_mode: 'manual',
            capabilities: {
              can_open_source_url: true,
              can_send_via_connector: false,
              can_monitor_chat: false,
            },
            title: '猎聘后端',
            company: '测试公司',
            availability: 'active',
            detail_url: 'https://www.liepin.com/job/9.shtml',
            reviewed_at: '2026-12-25',
            review: { decision_type: 'full', base_score: 80, primary_reason: '匹配' },
            projection: {
              base_score: 80,
              benefit_adjustment: 0,
              bonus_adjustment: 0,
              total_adjustment: 0,
              final_score: 80,
              excluded_by_bottom_line: false,
              eligible: true,
              threshold: 65,
            },
            latest_failure: null,
            has_updates: false,
            send_type: null,
            latest_greeting: { id: 'g9', text: '您好，期待沟通', review_status: 'ready' },
            latest_resume_id: 'r9',
            followup: { status: 'pending_contact', version_seq: 0, status_updated_at: null },
          },
        ],
      },
    )
    expect(synced).toEqual({})

    expect(boardJobCardSource).toContain('resolveJobCapabilities(props.item)')
    expect(boardJobCardSource).toContain(':disabled="!canOpenSourceUrl"')
    expect(boardJobCardSource).toContain(':disabled="!canSendViaConnector"')
    expect(boardJobCardSource).toContain('v-if="canMonitorChat"')
    expect(workspaceDrawerSource).toContain(':can-send-via-connector="resolveJobCapabilities(job).can_send_via_connector"')
    expect(boardTopNDialogSource).toContain('skippedUnsupportedCount')
  })
})
