import { describe, expect, it } from 'vitest'
import { parse } from '@vue/compiler-sfc'

import approvalSource from '../components/sending/ApprovalPanel.vue?raw'
import sendQueueSource from '../components/sending/SendQueue.vue?raw'
import {
  SEND_ERROR_LABELS,
  SEND_NOTICE_LABELS,
  isSendNoticeCode,
  sendNoticeLabel,
  sendStepStatusLabel,
} from '../utils/labels'

describe('Stage 5B-4D sending notices, default text-only ApprovalPanel, and SendQueue critical label', () => {
  it('exports CHROME_CDP_DISCONNECTED error label and all 4 approved Chinese send notices', () => {
    expect(SEND_ERROR_LABELS.CHROME_CDP_DISCONNECTED).toContain('断开')

    const expectedCodes = [
      'PRESET_GREETING_USED',
      'PRESET_GREETING_WITH_IMAGE_SKIPPED',
      'IMAGE_FALLBACK_NO_UPLOAD',
      'IMAGE_FALLBACK_FIRST_CONTACT_POPUP',
    ] as const

    for (const code of expectedCodes) {
      expect(isSendNoticeCode(code)).toBe(true)
      expect(sendNoticeLabel(code)).toBe(SEND_NOTICE_LABELS[code])
      expect(sendNoticeLabel(code).length).toBeGreaterThan(20)
    }

    expect(SEND_NOTICE_LABELS.PRESET_GREETING_USED).toContain('自动打招呼')
    expect(SEND_NOTICE_LABELS.PRESET_GREETING_WITH_IMAGE_SKIPPED).toContain('跳过了简历页图')
    expect(SEND_NOTICE_LABELS.IMAGE_FALLBACK_NO_UPLOAD).toContain('未开放图片上传入口')
    expect(SEND_NOTICE_LABELS.IMAGE_FALLBACK_FIRST_CONTACT_POPUP).toContain('首聊弹窗直接发图')

    expect(isSendNoticeCode('JOB_CLOSED')).toBe(false)
    expect(isSendNoticeCode('')).toBe(false)
    expect(isSendNoticeCode(null)).toBe(false)
    expect(sendNoticeLabel('JOB_CLOSED')).toBe('')
  })

  it('maps critical step status to 执行中 while task is running and 需人工核对 otherwise', () => {
    expect(sendStepStatusLabel('critical', 'running')).toBe('执行中')
    expect(sendStepStatusLabel('critical', 'needs_review')).toBe('需人工核对')
    expect(sendStepStatusLabel('critical', 'failed')).toBe('需人工核对')
    expect(sendStepStatusLabel('critical')).toBe('需人工核对')
    expect(sendStepStatusLabel('success', 'running')).toBe('已成功')
  })

  it('defaults sendImages to false and renders warning notice alert in ApprovalPanel', () => {
    const parsed = parse(approvalSource)
    const script = parsed.descriptor.scriptSetup?.content ?? ''
    const template = parsed.descriptor.template?.content ?? ''

    expect(script).toContain('const sendImages = ref(false)')
    expect(script).toContain('const executed = await runSendingBatch(tasks[0].batch_id)')
    expect(script).toContain('isSendNoticeCode(task.error_code)')
    expect(script).toContain('sendNoticeLabel(noticedTask.error_code)')
    expect(template).toContain('<el-alert v-if="notice" type="warning"')
  })

  it('passes parent task status to sendStepStatusLabel and renders warning alert for sent notices in SendQueue', () => {
    const parsed = parse(sendQueueSource)
    const template = parsed.descriptor.template?.content ?? ''

    expect(template).toContain('sendStepStatusLabel(step.status, item.status)')
    expect(template).toContain("item.status === 'sent' && isSendNoticeCode(item.error_code)")
    expect(template).toContain('type="warning"')
    expect(template).toContain(':title="sendNoticeLabel(item.error_code)"')
    expect(template).toContain('<p v-else-if="item.error_code" class="task-error">')
  })
})
