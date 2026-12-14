import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it } from 'vitest'
import { ID_INJECTION_KEY } from 'element-plus'
import { parse } from '@vue/compiler-sfc'

import SendQueue from '../components/sending/SendQueue.vue'
import sendQueueSource from '../components/sending/SendQueue.vue?raw'
import approvalSource from '../components/sending/ApprovalPanel.vue?raw'
import mockInterviewSource from '../components/materials/MockInterviewPanel.vue?raw'
import MaterialQueue from '../components/materials/MaterialQueue.vue'
import materialQueueSource from '../components/materials/MaterialQueue.vue?raw'
import candidateProfileSource from '../views/CandidateProfileView.vue?raw'
import type { MaterialRequest } from '../types/materials'
import { SEND_ERROR_LABELS, formatDateTime, sendErrorLabel, sendStepStatusLabel } from '../utils/labels'

describe('Stage 5B-4C send recovery, collapsible SendQueue, zero long hashes, and localized labels', () => {
  it('translates CDP error codes and all send step statuses to Chinese', () => {
    expect(SEND_ERROR_LABELS.CHROME_CDP_UNREACHABLE).toContain('Chrome 调试口')
    expect(SEND_ERROR_LABELS.BOSS_PAGE_TIMEOUT).toContain('超时')
    expect(sendErrorLabel('CHROME_CDP_UNREACHABLE')).toContain('BOSS 直聘')
    expect(sendErrorLabel('BOSS_PAGE_TIMEOUT')).toContain('重试')

    expect(sendStepStatusLabel('pending')).toBe('待执行')
    expect(sendStepStatusLabel('running')).toBe('执行中')
    expect(sendStepStatusLabel('success')).toBe('已成功')
    expect(sendStepStatusLabel('sent')).toBe('已成功')
    expect(sendStepStatusLabel('completed')).toBe('已成功')
    expect(sendStepStatusLabel('failed')).toBe('已失败')
    expect(sendStepStatusLabel('needs_review')).toBe('待核对')
    expect(sendStepStatusLabel('critical')).toBe('需人工核对')
    expect(sendStepStatusLabel('cancelled')).toBe('已取消')
    expect(sendStepStatusLabel('skipped')).toBe('已跳过')
    expect(sendStepStatusLabel('paused')).toBe('已暂停')
    expect(sendStepStatusLabel('interrupted')).toBe('已中断')
    expect(sendStepStatusLabel('unknown_status')).toBe('未知状态')
    expect(sendStepStatusLabel(null)).toBe('未知状态')
    expect(sendStepStatusLabel(undefined)).toBe('未知状态')
  })

  it('hides SendQueue completely when no attention tasks exist and wires attention-only filtering, popconfirm abandon, formatted timestamps, and localized step statuses', async () => {
    const app = createSSRApp(SendQueue)
    app.provide(ID_INJECTION_KEY, { prefix: 600, current: 0 })
    const html = await renderToString(app)

    expect(html).not.toContain('send-queue')
    expect(html).not.toContain('发送记录与队列')
    expect(html).not.toContain('queue-body')

    const parsed = parse(sendQueueSource)
    const template = parsed.descriptor.template?.content ?? ''
    const script = parsed.descriptor.scriptSetup?.content ?? ''

    // Attention status set filters out sent/cancelled before fetching batch summaries
    expect(script).toContain("'running'")
    expect(script).toContain("'pending'")
    expect(script).toContain("'paused'")
    expect(script).toContain("'interrupted'")
    expect(script).toContain("'failed'")
    expect(script).toContain("'needs_review'")
    expect(script).toContain('ATTENTION_STATUSES.has(item.status)')
    expect(script).toContain('batchIds.length ? await Promise.all')
    expect(script).toContain('userToggled')
    expect(template).toContain('v-if="hasAttention || error"')
    expect(template).toContain('待处理发送任务')

    // Cancellable statuses allow pending/failed/interrupted/paused and strictly exclude sent/running/needs_review/cancelled
    const cancellableBlock = script.slice(
      script.indexOf('const CANCELLABLE_STATUSES'),
      script.indexOf('const emit'),
    )
    expect(cancellableBlock).toContain("'pending'")
    expect(cancellableBlock).toContain("'failed'")
    expect(cancellableBlock).toContain("'interrupted'")
    expect(cancellableBlock).toContain("'paused'")
    expect(cancellableBlock).not.toContain("'sent'")
    expect(cancellableBlock).not.toContain("'running'")
    expect(cancellableBlock).not.toContain("'needs_review'")
    expect(cancellableBlock).not.toContain("'cancelled'")

    // Zero raw approval UUID, formatted timestamps, Chinese step status, popconfirm abandon button
    expect(template).not.toContain('批次 {{ batchId }}')
    expect(template).not.toContain('{{ batch.batchId }}')
    expect(template).toContain('发送批次 · {{ formatDateTime(batch.createdAt)')
    expect(template).toContain('formatDateTime(item.approved_at)')
    expect(template).toContain('sendStepStatusLabel(step.status, item.status)')
    expect(template).not.toContain('{{ step.status }}')
    expect(template).toContain('<el-popconfirm')
    expect(template).toContain('确认放弃此发送任务？放弃后可重新核对并发送。')
    expect(template).toContain('放弃此任务')
    expect(template).toContain('cancelSending(item.id)')
    expect(template).toContain('手动继续未完成步骤')
    expect(template).toContain('已确认送达')
    expect(template).toContain('已确认未送达')
  })

  it('removes raw resume/greeting/SHA hashes from ApprovalPanel', () => {
    const template = parse(approvalSource).descriptor.template?.content ?? ''
    expect(template).toContain('定制简历已就绪（{{ ready.resume.artifact.pages.length }} 页）')
    expect(template).toContain('招呼语已就绪')
    expect(template).not.toContain('{{ ready.resume.id }}')
    expect(template).not.toContain('{{ ready.greeting.id }}')
    expect(template).not.toContain('SHA {{ page.sha256')
    expect(template).toContain('<figcaption>第 {{ page.page }} 页</figcaption>')
  })

  it('removes raw resume_xxx/fact_xxx/preparation_id from MockInterviewPanel', () => {
    const parsed = parse(mockInterviewSource)
    const template = parsed.descriptor.template?.content ?? ''
    const script = parsed.descriptor.scriptSetup?.content ?? ''

    expect(script).toContain('定制简历（最新）')
    expect(script).toContain('formatDateTime(item.created_at)')
    expect(template).toContain('formatResumeOptionLabel(item, index)')
    expect(template).not.toContain('`${item.resume_version_id}')
    expect(template).not.toContain('result.fact_version_id')
    expect(template).not.toContain('result.resume_version_id')
    expect(template).not.toContain('result.shared_jd_preparation_id')
    expect(template).toContain('准备完成：已绑定')
  })

  it('removes raw matreq_xxx from MaterialQueue and displays sequential index + formatted timestamp', async () => {
    const createdAt = '2026-12-06T20:39:40.019717+08:00'
    const items: MaterialRequest[] = [
      {
        id: 'matreq_0123456789abcdef0123456789abcdef',
        job_id: 7,
        job_ref: 'fixture-7',
        title: '后端开发',
        company: '虚构公司',
        mode: 'fake',
        request_kind: 'both',
        status: 'completed',
        resume_status: 'success',
        greeting_status: 'success',
        error_code: '',
        correction_count: 0,
        resume_versions: [],
        greeting_versions: [],
        artifact_cleanup: [],
        version_changes: [],
        material_update_available: false,
        created_at: createdAt,
        finished_at: createdAt,
      },
    ]
    const app = createSSRApp(MaterialQueue, { items })
    app.provide(ID_INJECTION_KEY, { prefix: 601, current: 0 })
    const html = await renderToString(app)

    expect(html).toContain(`第 1 次 · ${formatDateTime(createdAt)}`)
    expect(html).not.toContain('matreq_')
    expect(materialQueueSource).not.toContain('item.id.slice')
  })

  it('hides raw fact_xxx version hash in CandidateProfileView', () => {
    const template = parse(candidateProfileSource).descriptor.template?.content ?? ''
    expect(template).toContain("当前事实资料：{{ factId ? '已保存' : '尚未保存' }}")
    expect(template).not.toContain('当前事实版本：{{ factId')
  })
})
