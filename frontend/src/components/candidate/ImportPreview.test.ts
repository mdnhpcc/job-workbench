import { describe, it, expect, vi } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ID_INJECTION_KEY } from 'element-plus'
import ImportPreviewComponent from './ImportPreview.vue'
import view from '../../views/CandidateProfileView.vue?raw'
import preview from './ImportPreview.vue?raw'
import saveModelSource from './profileSaveModel.ts?raw'
import { emptyFacts, type ImportPreview, type ImportResolution } from '../../types/candidate'
import { saveFacts, classifyImport } from '../../api/candidates'
import { resolveUnclassifiedAction } from './profileSaveModel'

vi.mock('../../api/client', () => ({ api: vi.fn(async () => ({})) }))
import { api } from '../../api/client'

describe('explicit source dispositions and model consent', () => {
  it('maps only the chosen occurrence into an explicitly selected target and records its id', () => {
    const one = { text: 'TEST ONLY first', source: 'pdf:page:1:line:3' }
    const two = { text: 'TEST ONLY first', source: 'pdf:page:1:line:4' }
    const ctx = {
      facts: { value: emptyFacts() },
      handledSources: { value: [] as string[] },
      resolutions: { value: [] as ImportResolution[] },
      pendingPreview: {
        value: {
          preview_id: 'p',
          filename: 'r.md',
          facts: emptyFacts(),
          unclassified: [one, two],
          warnings: [],
        } as ImportPreview,
      },
      newId: () => 'reviewed_entry',
      notifyWarning: vi.fn(),
    }
    resolveUnclassifiedAction(ctx, one, 'map', 'summary', '')
    expect(ctx.handledSources.value).toEqual([one.source])
    expect(ctx.resolutions.value).toEqual([
      { source: one.source, action: 'mapped', target_id: 'reviewed_entry' },
    ])
    expect(ctx.facts.value.summary).toEqual([
      { id: 'reviewed_entry', text: one.text, source: { kind: 'pdf', locator: 'page:1:line:3' } },
    ])
    resolveUnclassifiedAction(ctx, one, 'map', 'summary', '')
    expect(ctx.facts.value.summary).toHaveLength(1)
    resolveUnclassifiedAction(ctx, two, 'exclude', '', '')
    expect(ctx.handledSources.value).toHaveLength(1)
    resolveUnclassifiedAction(ctx, two, 'exclude', '', '明确不纳入测试重复备注')
    expect(ctx.handledSources.value).toEqual([one.source, two.source])
  })

  it('does not mark capacity-blocked mapping handled', () => {
    const facts = { value: emptyFacts() }
    const handledSources = { value: [] as string[] }
    const notifyWarning = vi.fn()
    const resolutions = { value: [] as ImportResolution[] }
    facts.value.summary = Array.from({ length: 20 }, (_, index) => ({
      id: 's' + index,
      text: 'TEST',
      source: { kind: 'manual' as const, locator: 'manual-editor' },
    }))
    resolveUnclassifiedAction(
      {
        facts,
        handledSources,
        resolutions,
        pendingPreview: {
          value: { preview_id: 'p', filename: 'r.md', facts: emptyFacts(), unclassified: [], warnings: [] },
        },
        newId: vi.fn(),
        notifyWarning,
      },
      { text: 'extra', source: 'pdf:page:1:line:3' },
      'map',
      'summary',
      '',
    )
    expect(notifyWarning).toHaveBeenCalledOnce()
    expect(handledSources.value).toEqual([])
  })

  it('sends explicit resolutions and separate model external-send confirmation', async () => {
    const resolutions = [{ source: 'pdf:page:1:line:3', action: 'exclude' as const, reason: '测试排除' }]
    await saveFacts(null, emptyFacts(), null, 'preview_x', [], resolutions, true)
    expect(
      JSON.parse((vi.mocked(api).mock.calls.at(-1)![1] as RequestInit).body as string).unclassified_resolutions,
    ).toEqual(resolutions)
    expect(
      JSON.parse((vi.mocked(api).mock.calls.at(-1)![1] as RequestInit).body as string).review_confirmed,
    ).toBe(true)
    await classifyImport('preview_x', true)
    expect(JSON.parse((vi.mocked(api).mock.calls.at(-1)![1] as RequestInit).body as string)).toEqual({
      preview_id: 'preview_x',
      send_resume_text_confirmed: true,
    })
    expect(preview).toContain('文件读取确认不代表同意外发')
    expect(preview).toContain('!consent || !available || attempted')
    expect(preview).not.toContain('已手工归类或明确不纳入')
  })

  it('keeps pending content and review controls without raw extraction or model details', () => {
    expect(preview).not.toContain('<details')
    for (const removed of ['preview.raw_text', 'preview.model_response', 'preview.source?', 'raw-text']) {
      expect(preview).not.toContain(removed)
    }
    expect(preview).toContain('集中待确认内容')
    expect(preview).toContain("preview.classification === 'model-direct-v2' && preview.unclassified.length")
    expect(preview).toContain('v-for="item in preview.unclassified"')
    expect(preview).toContain('{{ item.text }}')
    expect(view).toContain('我已对照原文审核并修订全部母版')
    expect(preview).toContain('确认导入并解析')
    expect(preview).not.toContain('第一次确认：仅创建意向，不读取文件')
    expect(preview).not.toContain('第二次确认：读取并解析')
    expect(saveModelSource).toContain("preview.classification !== 'model-direct-v2'")
    expect(saveModelSource).toContain("preview?.classification === 'model-direct-v2' && !ctx.reviewConfirmed.value")
    expect(view).toContain('facts.value = cloneProfileValue(preview.facts)')
    expect(view).toContain('待确认内容已整理或明确不纳入')
  })

  it('uses Element Plus el-upload and 3-step el-steps while keeping readCount at 0 until confirmAndParse', async () => {
    expect(preview).toContain('<el-steps :active="importStep"')
    expect(preview).toContain('1. 选择简历文件')
    expect(preview).toContain('2. 解析简历内容')
    expect(preview).toContain('3. 审核并 AI 归类')
    expect(preview).toContain('<el-upload')
    expect(preview).toContain(':on-change="onUploadChange"')
    expect(preview).not.toContain('<input aria-label="选择候选资料文件" type="file"')

    const confirmAndParseBody = preview.slice(preview.indexOf('async function confirmAndParse'), preview.indexOf('async function classify'))
    expect(confirmAndParseBody).toContain('readCount.value++')
    const onUploadChangeBody = preview.slice(preview.indexOf('function onUploadChange'), preview.indexOf('async function confirmAndParse'))
    expect(onUploadChangeBody).not.toContain('readCount')

    const app = createSSRApp(ImportPreviewComponent)
    app.provide(ID_INJECTION_KEY, { prefix: 150, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('data-file-read-count="0"')
    expect(html).toContain('1. 选择简历文件')
    expect(html).toContain('2. 解析简历内容')
    expect(html).toContain('3. 审核并 AI 归类')
    expect(html).toContain('选择简历文件（.md / .docx / .pdf）')
    expect(html).toContain('确认导入并解析')
  })
})
