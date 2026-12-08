import { describe, it, expect, vi } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ID_INJECTION_KEY } from 'element-plus'
import source from './MaterialPanel.vue?raw'
import workspaceSource from './ResumeWorkspaceDialog.vue?raw'
import previewSource from './ResumePreview.vue?raw'
import editor from './GreetingEditor.vue?raw'
import ResumeWorkspaceDialog from './ResumeWorkspaceDialog.vue'
import { materialConfig, downloadResume, downloadResumePng, reorderSource, reflowResume } from '../../api/materials'
import {
  DEFAULT_LAYOUT,
  isLayoutPresetActive,
  isLocalReflowActive,
  LAYOUT_PRESETS,
  latestReflowFailureMessage,
  resolveModelAvailable,
  resolveModeMessage,
  selectedOrder,
} from './materialPanelModel'
import type { MaterialRequest, ResumeVersion } from '../../types/materials'

vi.mock('../../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/client')>()
  return { ...actual, api: vi.fn(async () => ({})) }
})
vi.mock('element-plus', async (importOriginal) => {
  const original = await importOriginal<typeof import('element-plus')>()
  const { defineComponent, h } = await import('vue')
  const ElDialog = defineComponent({
    props: { modelValue: Boolean, title: String, width: String, top: String },
    setup(props, { slots }) {
      return () => (props.modelValue
        ? h('div', { class: 'el-dialog-mock' }, [
          slots.header?.({ titleId: 'dialog-title', titleClass: 'el-dialog__title' }),
          slots.default?.(),
        ])
        : null)
    },
  })
  return { ...original, ElDialog }
})
import { api } from '../../api/client'

function makeResume(pageCount: number): ResumeVersion {
  return {
    id: 'resume_v1',
    request_id: 'req_1',
    parent_version_id: null,
    content: {
      template_flow: 'general-v1',
      projects: [],
      work_experiences: [],
      skills: [],
    },
    artifact: {
      html: { bytes: 100, sha256: 'a' },
      pdf: { bytes: 200, sha256: 'b', page_count: pageCount, a4_points: [595.28, 841.89] },
      pages: Array.from({ length: pageCount }, (_, i) => ({ page: i + 1, bytes: 50, sha256: `p${i + 1}` })),
      page_fit: {
        status: 'ok',
        target_pages: 'auto',
        actual_pages: pageCount,
        last_page_fill_ratio: 0.7,
        auto_tightened: false,
        applied_layout: { font_size_px: 12.6, line_height: 1.42, page_margin_mm: 11 },
        message: '版面正常',
      },
    },
    created_at: '2026-12-02',
  }
}

describe('material model configuration, workspace dialog, reflow controls, and PNG downloads', () => {
  it('declutters MaterialPanel and moves preview, exports, layout, and ordering into ResumeWorkspaceDialog', () => {
    expect(source).toContain('class="material-panel"')
    expect(source).not.toContain('<section class="panel"')
    expect(source).toContain('v-if="resume"')
    expect(source).toContain('预览与微调简历')
    expect(source).toContain('ResumeWorkspaceDialog')
    expect(source).toContain('GreetingEditor')
    expect(source).not.toContain('材料生成历史')
    expect(source).not.toContain('MaterialQueue')
    expect(source).not.toContain('historyCollapse')
    expect(source).toContain('materialHistory')
    expect(source).toContain('600')
    expect(source).not.toContain('<ResumePreview')
    expect(source).not.toContain('class="layout"')
    expect(source).not.toContain('class="source-order"')

    expect(workspaceSource).toContain('width="min(1280px, 95vw)"')
    expect(workspaceSource).toContain("const margin = ref(11)")
    expect(workspaceSource).toContain("layoutMode = ref<'stacked' | 'side-by-side'>('stacked')")
    expect(workspaceSource).toContain('切换为左右分栏')
    expect(workspaceSource).toContain('切换为上下排布')
    expect(workspaceSource).toContain('导出 PDF')
    expect(workspaceSource).toContain('导出可编辑 HTML')
    expect(workspaceSource).toContain('导出 PNG')
    expect(workspaceSource).toContain('downloadResumePng')
    expect(workspaceSource).toContain('简历大模块顺序')
    expect(workspaceSource).toContain('模块上移')
    expect(workspaceSource).toContain('模块下移')
    expect(workspaceSource).toContain('应用顺序与删减并导出新版本')
    expect(workspaceSource).toContain('重置本版改动')
    expect(workspaceSource).toContain('已移除全部正文，将仅保留公司/职位/时间')
    expect(workspaceSource).toContain('removeProjectItem')
    expect(workspaceSource).toContain('removeWorkItem')
    expect(workspaceSource).toContain('removeSkill')
    expect(previewSource).toContain('page_fit')
    expect(previewSource).toContain('pruned_items')
  })

  it('reads config API cleanly and distinguishes disabled, fixture, and authorized production', async () => {
    await materialConfig()
    expect(vi.mocked(api).mock.calls.at(-1)![0]).toBe('/api/materials/config')
    for (const [mode, authorized, enabled, label] of [
      ['disabled', false, false, '已禁用'],
      ['fixture', false, true, '虚构夹具'],
      ['production', true, true, '正式模型模式'],
      ['production', false, false, '尚未授权'],
    ] as const) {
      const cfg = { mode, real_model_authorized: authorized, message: '', batch_limit: 50 }
      expect(resolveModelAvailable(cfg)).toBe(enabled)
      expect(resolveModeMessage(cfg, '')).toContain(label)
    }
    expect(resolveModelAvailable(null)).toBe(false)
    expect(resolveModeMessage(null, 'config failed')).toBe('config failed')
  })

  it('constructs exact API calls for reorder, reflow, and PDF/HTML/PNG downloads', async () => {
    const order = { project_ids: ['p'], project_content_ids: { p: [] }, skill_ids: ['s'], work_content_ids: { w: [] } }
    await reorderSource('v', order)
    const reorderCall = vi.mocked(api).mock.calls.at(-1)!
    expect(JSON.parse((reorderCall[1] as RequestInit).body as string)).toEqual({
      resume_version_id: 'v',
      expected_current_resume_id: 'v',
      ...order,
    })

    await reflowResume({
      resume_version_id: 'v',
      expected_current_resume_id: 'v',
      font_size_px: 12.0,
      line_height: 1.32,
      page_margin_mm: 11,
    })
    const reflowCall = vi.mocked(api).mock.calls.at(-1)!
    expect(JSON.parse((reflowCall[1] as RequestInit).body as string)).toEqual({
      resume_version_id: 'v',
      expected_current_resume_id: 'v',
      font_size_px: 12.0,
      line_height: 1.32,
      page_margin_mm: 11,
    })

    expect(downloadResume('v', 'pdf')).toContain('/v/download/pdf')
    expect(downloadResume('v', 'html')).toContain('/v/download/html')
    expect(downloadResumePng('v', 1)).toContain('/v/download/png/1')
    expect(downloadResumePng('v', 2)).toContain('/v/download/png/2')
    expect(editor).toContain(':disabled="!canRegenerate || !requestId"')
    expect(source).toContain("generate('greeting')")
    expect(source).toContain("generate('resume')")
    expect(source).toContain("generate('both')")
    expect(source).toContain('greetingRequest')
    expect(editor).toContain('greeting.resume_version_id ?? null')
  })

  it('detects active presets, active local reflow requests, and latest reflow failures accurately', () => {
    expect(DEFAULT_LAYOUT).toEqual({ font_size_px: 12.6, line_height: 1.42, page_margin_mm: 11 })
    expect(LAYOUT_PRESETS[0].layout).toEqual({ font_size_px: 12.6, line_height: 1.42, page_margin_mm: 11 })
    expect(LAYOUT_PRESETS[1].layout).toEqual({ font_size_px: 12.0, line_height: 1.32, page_margin_mm: 11 })
    expect(LAYOUT_PRESETS[2].layout).toEqual({ font_size_px: 13.4, line_height: 1.52, page_margin_mm: 16 })
    expect(isLayoutPresetActive(LAYOUT_PRESETS[0], { font_size_px: 12.6, line_height: 1.42, page_margin_mm: 11 })).toBe(true)
    expect(isLayoutPresetActive(LAYOUT_PRESETS[0], { font_size_px: 12.6, line_height: 1.42, page_margin_mm: 14 })).toBe(false)
    expect(isLayoutPresetActive(LAYOUT_PRESETS[1], { font_size_px: 12.6, line_height: 1.42, page_margin_mm: 11 })).toBe(false)
    expect(isLayoutPresetActive(LAYOUT_PRESETS[1], { font_size_px: 12.0, line_height: 1.32, page_margin_mm: 11 })).toBe(true)

    const activeReflow = [{ mode: 'local_reflow', status: 'running', error_code: '' } as unknown as MaterialRequest]
    expect(isLocalReflowActive(activeReflow)).toBe(true)
    expect(latestReflowFailureMessage(activeReflow)).toBe('')

    const failedReflow = [{ mode: 'local_reflow', status: 'failed', error_code: 'PAGE_LIMIT_EXCEEDED' } as unknown as MaterialRequest]
    expect(isLocalReflowActive(failedReflow)).toBe(false)
    expect(latestReflowFailureMessage(failedReflow)).toContain('两页上限')
  })

  it('renders single-page vs multi-page PNG export buttons, active preset highlight, loading, and inline errors in ResumeWorkspaceDialog', async () => {
    const app1 = createSSRApp(ResumeWorkspaceDialog, {
      modelValue: true,
      resume: makeResume(1),
      material: null,
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
    })
    app1.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    const html1 = await renderToString(app1)
    expect(html1).toContain('workspace-grid stacked')
    expect(html1).toContain('切换为左右分栏')
    expect(html1).toContain('导出 PDF')
    expect(html1).toContain('导出可编辑 HTML')
    expect(html1).toContain('导出 PNG')
    expect(html1).not.toContain('导出 PNG（第 1 页）')
    expect(html1).toContain('/download/png/1')

    const app2 = createSSRApp(ResumeWorkspaceDialog, {
      modelValue: true,
      resume: makeResume(2),
      material: null,
      busy: false,
      isReflowing: true,
      workspaceError: '当前版面设置超出两页上限，请调小字号、行距或页边距后重试。',
      syncTick: 0,
    })
    app2.provide(ID_INJECTION_KEY, { prefix: 200, current: 0 })
    const html2 = await renderToString(app2)
    expect(html2).toContain('导出 PNG（第 1 页）')
    expect(html2).toContain('导出 PNG（第 2 页）')
    expect(html2).toContain('/download/png/2')
    expect(html2).toContain('正在执行 0 Token 本地重排')
    expect(html2).toContain('当前版面设置超出两页上限')
  })

  it('extracts general-v1 selected order cleanly', () => {
    const out = selectedOrder({
      template_flow: 'general-v1',
      projects: [{ id: 'p1', content: [{ id: 't1' }, { id: 'b1' }] }],
      work_experiences: [{ id: 'w1', content: [{ id: 'wb1' }] }],
      skills: [{ id: 's1' }],
    })
    expect(out).toEqual({
      project_ids: ['p1'],
      project_content_ids: { p1: ['t1', 'b1'] },
      work_content_ids: { w1: ['wb1'] },
      skill_ids: ['s1'],
    })

    const withSections = selectedOrder({
      template_flow: 'general-v1',
      section_order: ['projects', 'work_experiences', 'skills', 'summary', 'education', 'certificates'],
      projects: [{ id: 'p1', content: [{ id: 't1' }] }],
      work_experiences: [{ id: 'w1', content: [{ id: 'wb1' }] }],
      skills: [{ id: 's1' }],
    })
    expect(withSections?.section_order).toEqual([
      'projects', 'work_experiences', 'skills', 'summary', 'education', 'certificates',
    ])
  })
})
