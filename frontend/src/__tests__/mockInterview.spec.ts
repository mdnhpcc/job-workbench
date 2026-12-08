import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ID_INJECTION_KEY } from 'element-plus'
import { parse } from '@vue/compiler-sfc'
import { interviewResumes, prepareInterview } from '../api/materials'
import MockInterviewPanel from '../components/materials/MockInterviewPanel.vue'
import panelSource from '../components/materials/MockInterviewPanel.vue?raw'
import JobBoardView from '../views/JobBoardView.vue'

const response = (payload: unknown) => ({ ok: true, status: 200, json: async () => payload }) as Response

describe('stage 5B-3 & 6B interview entry', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('requests fresh resume choices and submits explicit settings', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response({ resumes: [], preferred_resume_version_id: null }))
      .mockResolvedValueOnce(response({ session_token: 'fixture' }))
      .mockResolvedValue(response({}))
    vi.stubGlobal('fetch', fetchMock)
    await interviewResumes(7)
    expect(fetchMock.mock.calls[0][0]).toContain('/api/materials/jobs/7/interview/resumes')
    expect((fetchMock.mock.calls[0][1] as RequestInit).cache).toBe('no-store')
    await prepareInterview(7, {
      resume_version_id: 'resume-7',
      interview_round: 'round2',
      interview_mode: 'training',
      followup_style: 'standard',
      duration_minutes: 45,
      extra_context: '重点追问架构取舍',
      include_job_note: true,
    })
    expect(JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body))).toEqual({
      resume_version_id: 'resume-7',
      interview_round: 'round2',
      interview_mode: 'training',
      followup_style: 'standard',
      duration_minutes: 45,
      extra_context: '重点追问架构取舍',
      include_job_note: true,
    })
    expect((fetchMock.mock.calls[2][1] as RequestInit).cache).toBe('no-store')
  })

  it('registers the board panel for the two text outputs', () => {
    expect(MockInterviewPanel.__name).toBe('MockInterviewPanel')
    expect(JobBoardView.__name).toBe('JobBoardView')
  })

  it('keeps long prepared bodies inside a collapsed el-collapse and not open by default', () => {
    const parsed = parse(panelSource)
    const template = parsed.descriptor.template?.content ?? ''
    const script = parsed.descriptor.scriptSetup?.content ?? ''

    expect(template).toContain('复制面试文本')
    expect(template).toContain('复制复盘文本')
    expect(template).toContain('请先生成简历')
    expect(template).toContain('面试轮次')
    expect(template).toContain('业务/技术一面')
    expect(template).toContain('技术二面/主管面')
    expect(template).toContain('HR 面/综合面')
    expect(template).toContain('补充面试重点（选填）')
    expect(template).toContain('附带本岗备注')
    expect(template).toContain('候选人事实母版（未生成定制简历时兜底）')
    expect(template).toContain('展开预览两份文本（可选）')
    expect(template).toContain('<el-collapse v-model="previewExpanded"')
    expect(template).not.toContain('<textarea')
    expect(script).toContain('const previewExpanded = ref<string[]>([])')
    expect(panelSource).toContain('interview_char_count')
    expect(panelSource).toContain('debrief_char_count')
    expect(panelSource).toContain('job_availability')

    // Preview must live inside el-collapse-item, not directly outside it
    const collapseStart = template.indexOf('<el-collapse v-model="previewExpanded"')
    const collapseEnd = template.indexOf('</el-collapse>', collapseStart)
    const outsideTemplate = template.slice(0, collapseStart) + template.slice(collapseEnd)
    expect(outsideTemplate).not.toContain('result.interview_text')
    expect(outsideTemplate).not.toContain('result.debrief_text')
    const insideCollapse = template.slice(collapseStart, collapseEnd)
    expect(insideCollapse).toContain('result.interview_text')
    expect(insideCollapse).toContain('result.debrief_text')
  })

  it('renders panel controls, extra context input, and keeps preview hidden before prepare in SSR', async () => {
    const app = createSSRApp(MockInterviewPanel, { jobId: 12, embedded: true })
    app.provide(ID_INJECTION_KEY, { prefix: 500, current: 0 })
    const html = await renderToString(app)

    expect(html).toContain('只生成两份可复制文本')
    expect(html).toContain('简历来源 / 版本')
    expect(html).toContain('面试轮次')
    expect(html).toContain('补充面试重点（选填）')
    expect(html).toContain('maxlength="1000"')
    expect(html).toContain('准备两份文本')
    expect(html).not.toContain('展开预览两份文本（可选）')
  })
})
