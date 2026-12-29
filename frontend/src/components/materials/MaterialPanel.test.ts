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
    expect(workspaceSource).toContain("const LAYOUT_MODE_KEY = 'jw:resume-workspace:layout-mode'")
    expect(workspaceSource).toContain("typeof window !== 'undefined' && window.innerWidth >= 1100 ? 'side-by-side' : 'stacked'")
    expect(workspaceSource).toContain("const layoutMode = ref<'stacked' | 'side-by-side'>(resolveInitialLayoutMode())")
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
    expect(workspaceSource).toContain('移除整个项目')
    expect(workspaceSource).toContain('移除整个子项目')
    expect(workspaceSource).toContain('移除整段工作经历')
    expect(workspaceSource).toContain('撤销上一步')
    expect(workspaceSource).toContain('撤回至上一版（0 Token）')
    expect(workspaceSource).toContain('恢复初始版本（0 Token）')
    expect(previewSource).toContain('page_fit')
    expect(previewSource).toContain('pruned_items')
  })

  it('shows 移除整个子项目 in chronological mode and renders post-apply 0-Token undo/restore buttons when lineage differs', async () => {
    const facts = {
      basic_info: [],
      education: [],
      certificates: [],
      skills: [{ id: 's1', text: 'Python', source: { kind: 'manual' as const, locator: 't' } }],
      projects: [{ id: 'p1', name: '项目甲', role: '', time: '', source: { kind: 'manual' as const, locator: 't' }, content: [{ id: 'pc1', text: '要点1', source: { kind: 'manual' as const, locator: 't' } }] }],
      work_experiences: [{
        id: 'w1',
        company: '星辰科技',
        position: '后端',
        time: '2024',
        source: { kind: 'manual' as const, locator: 't' },
        groups: [{ id: 'g1', title: '子项目甲', title_kind: 'content' as const, source: { kind: 'manual' as const, locator: 't' } }],
        content: [{ id: 'wc1', text: '子项目要点', group_id: 'g1', source: { kind: 'manual' as const, locator: 't' } }],
      }],
    }
    const v1: ResumeVersion = {
      ...makeResume(1),
      id: 'rv_1',
      parent_version_id: null,
      content: {
        template_flow: 'general-v1',
        projects: [{ id: 'p1', content: [{ id: 'pc1' }] }],
        work_experiences: [{ id: 'w1', content: [{ id: 'wc1' }] }],
        skills: [{ id: 's1' }],
      },
    }
    const v2: ResumeVersion = {
      ...makeResume(1),
      id: 'rv_2',
      parent_version_id: 'rv_1',
      content: {
        template_flow: 'general-v1',
        projects: [],
        work_experiences: [{ id: 'w1', content: [{ id: 'wc1' }] }],
        skills: [{ id: 's1' }],
      },
    }
    const v3: ResumeVersion = {
      ...makeResume(1),
      id: 'rv_3',
      parent_version_id: 'rv_2',
      content: {
        template_flow: 'general-v1',
        projects: [],
        work_experiences: [{ id: 'w1', content: [] }],
        skills: [{ id: 's1' }],
      },
    }
    const mat = {
      frozen_input: {
        candidate_facts: facts,
        resume_selection: { work_subproject_order_mode: 'chronological' },
      },
    } as unknown as MaterialRequest

    const appChrono = createSSRApp(ResumeWorkspaceDialog, {
      modelValue: true,
      resume: v2,
      previousResume: v1,
      originResume: v1,
      material: mat,
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
    })
    appChrono.provide(ID_INJECTION_KEY, { prefix: 300, current: 0 })
    const htmlChrono = await renderToString(appChrono)
    expect(htmlChrono).toContain('移除整个子项目')
    expect(htmlChrono).toContain('移除整段工作经历')
    expect(htmlChrono).toContain('撤销上一步')
    expect(htmlChrono).toContain('撤回至上一版（0 Token）')
    expect(htmlChrono).not.toContain('恢复初始版本（0 Token）')

    const appChain = createSSRApp(ResumeWorkspaceDialog, {
      modelValue: true,
      resume: v3,
      previousResume: v2,
      originResume: v1,
      material: mat,
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
    })
    appChain.provide(ID_INJECTION_KEY, { prefix: 400, current: 0 })
    const htmlChain = await renderToString(appChain)
    expect(htmlChain).toContain('撤回至上一版（0 Token）')
    expect(htmlChain).toContain('恢复初始版本（0 Token）')
  })

  it('renders and emits normalized previous_resume_order / origin_resume_order when prior versions were cleaned', async () => {
    const { defineComponent, h } = await import('vue')
    const { createRenderer, ssrContextKey } = await import('vue')
    const v2: ResumeVersion = {
      ...makeResume(1),
      id: 'rv_2',
      parent_version_id: 'rv_1',
      content: {
        template_flow: 'general-v1',
        projects: [],
        work_experiences: [{ id: 'w1', content: [{ id: 'wc1' }] }],
        skills: [{ id: 's1' }],
      },
    }
    const prevOrder = {
      project_ids: ['p1'],
      project_content_ids: { p1: ['pc1'] },
      skill_ids: ['s1'],
      work_content_ids: { w1: ['wc1'] },
    }
    const mat = {
      frozen_input: {
        candidate_facts: {
          basic_info: [],
          education: [],
          certificates: [],
          skills: [{ id: 's1', text: 'Python', source: { kind: 'manual' as const, locator: 't' } }],
          projects: [{ id: 'p1', name: '项目甲', role: '', time: '', source: { kind: 'manual' as const, locator: 't' }, content: [{ id: 'pc1', text: '要点1', source: { kind: 'manual' as const, locator: 't' } }] }],
          work_experiences: [{ id: 'w1', company: '星辰科技', position: '后端', time: '2024', source: { kind: 'manual' as const, locator: 't' }, content: [{ id: 'wc1', text: '要点', source: { kind: 'manual' as const, locator: 't' } }] }],
        },
        resume_selection: { work_subproject_order_mode: 'chronological' },
      },
      previous_resume_order: prevOrder,
      origin_resume_order: prevOrder,
      resume_versions: [v2],
    } as unknown as MaterialRequest

    const app = createSSRApp(ResumeWorkspaceDialog, {
      modelValue: true,
      resume: v2,
      previousOrder: mat.previous_resume_order,
      originOrder: mat.origin_resume_order,
      previousResume: null,
      originResume: null,
      material: mat,
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
    })
    app.provide(ID_INJECTION_KEY, { prefix: 500, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('撤回至上一版（0 Token）')
    expect(html).not.toContain('恢复初始版本（0 Token）')

    // Verify clicking undoToPreviousVersion emits reorder with normalized section_order
    const emitted: unknown[] = []
    let setupState: { undoToPreviousVersion: () => void; previousOrder: { value: unknown } } | null = null
    const dialogDef = ResumeWorkspaceDialog as unknown as {
      setup: (props: Record<string, unknown>, ctx: { emit: (e: string, v: unknown) => void; expose?: () => void }) => {
        undoToPreviousVersion: () => void
        previousOrder: { value: unknown }
      }
    }
    const { createApp } = createRenderer<Record<string, unknown>, Record<string, unknown>>({
      createElement: tag => ({ tag }),
      createText: text => ({ text }),
      createComment: text => ({ text }),
      setText: () => {},
      setElementText: () => {},
      patchProp: () => {},
      insert: () => {},
      remove: () => {},
      parentNode: () => null,
      nextSibling: () => null,
    })
    const Host = defineComponent({
      setup() {
        setupState = dialogDef.setup(
          {
            modelValue: true,
            resume: v2,
            previousOrder: mat.previous_resume_order,
            originOrder: mat.origin_resume_order,
            previousResume: null,
            originResume: null,
            material: mat,
            busy: false,
            isReflowing: false,
            workspaceError: '',
            syncTick: 0,
          },
          { emit: (event: string, value: unknown) => emitted.push([event, value]), expose: () => {} },
        )
        return () => h('div')
      },
    })
    const mounted = createApp(Host)
    mounted.provide(ssrContextKey, { modules: new Set() })
    mounted.mount({})
    expect(setupState).not.toBeNull()
    expect((setupState!.previousOrder.value as { section_order?: string[] }).section_order).toEqual([
      'summary', 'skills', 'work_experiences', 'projects', 'education', 'certificates',
    ])
    setupState!.undoToPreviousVersion()
    expect(emitted).toHaveLength(1)
    expect(emitted[0]).toEqual([
      'reorder',
      {
        ...prevOrder,
        section_order: ['summary', 'skills', 'work_experiences', 'projects', 'education', 'certificates'],
      },
    ])
    mounted.unmount()
  })

  it('shows 撤回至上一版（0 Token） and restores DEFAULT_SECTION_ORDER on a module-order-only reorder even when v1 omitted section_order', async () => {
    const { defineComponent, h, createRenderer, ssrContextKey } = await import('vue')
    const defaultOrder = ['summary', 'skills', 'work_experiences', 'projects', 'education', 'certificates'] as const
    const mutatedOrder = ['projects', 'work_experiences', 'skills', 'summary', 'education', 'certificates'] as const
    const v2: ResumeVersion = {
      ...makeResume(1),
      id: 'rv_mod_2',
      parent_version_id: 'rv_mod_1',
      content: {
        template_flow: 'general-v1',
        section_order: [...mutatedOrder],
        projects: [{ id: 'p1', content: [{ id: 'pc1' }] }],
        work_experiences: [{ id: 'w1', content: [{ id: 'wc1' }] }],
        skills: [{ id: 's1' }],
      },
    }
    const prevOrderWithoutSections = {
      project_ids: ['p1'],
      project_content_ids: { p1: ['pc1'] },
      skill_ids: ['s1'],
      work_content_ids: { w1: ['wc1'] },
    }
    const mat = {
      frozen_input: {
        candidate_facts: {
          basic_info: [],
          education: [],
          certificates: [],
          section_order: [...mutatedOrder],
          skills: [{ id: 's1', text: 'Python', source: { kind: 'manual' as const, locator: 't' } }],
          projects: [{ id: 'p1', name: '项目甲', role: '', time: '', source: { kind: 'manual' as const, locator: 't' }, content: [{ id: 'pc1', text: '要点1', source: { kind: 'manual' as const, locator: 't' } }] }],
          work_experiences: [{ id: 'w1', company: '星辰科技', position: '后端', time: '2024', source: { kind: 'manual' as const, locator: 't' }, content: [{ id: 'wc1', text: '要点', source: { kind: 'manual' as const, locator: 't' } }] }],
        },
        resume_selection: { work_subproject_order_mode: 'chronological' },
      },
      previous_resume_order: prevOrderWithoutSections,
      origin_resume_order: prevOrderWithoutSections,
      resume_versions: [v2],
    } as unknown as MaterialRequest

    const app = createSSRApp(ResumeWorkspaceDialog, {
      modelValue: true,
      resume: v2,
      previousOrder: prevOrderWithoutSections,
      originOrder: prevOrderWithoutSections,
      previousResume: null,
      originResume: null,
      material: mat,
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
    })
    app.provide(ID_INJECTION_KEY, { prefix: 600, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('撤回至上一版（0 Token）')

    const emitted: unknown[] = []
    let setupState: { undoToPreviousVersion: () => void; previousOrder: { value: { section_order?: string[] } } } | null = null
    const dialogDef = ResumeWorkspaceDialog as unknown as {
      setup: (props: Record<string, unknown>, ctx: { emit: (e: string, v: unknown) => void; expose?: () => void }) => {
        undoToPreviousVersion: () => void
        previousOrder: { value: { section_order?: string[] } }
      }
    }
    const { createApp } = createRenderer<Record<string, unknown>, Record<string, unknown>>({
      createElement: tag => ({ tag }),
      createText: text => ({ text }),
      createComment: text => ({ text }),
      setText: () => {},
      setElementText: () => {},
      patchProp: () => {},
      insert: () => {},
      remove: () => {},
      parentNode: () => null,
      nextSibling: () => null,
    })
    const Host = defineComponent({
      setup() {
        setupState = dialogDef.setup(
          {
            modelValue: true,
            resume: v2,
            previousOrder: prevOrderWithoutSections,
            originOrder: prevOrderWithoutSections,
            previousResume: null,
            originResume: null,
            material: mat,
            busy: false,
            isReflowing: false,
            workspaceError: '',
            syncTick: 0,
          },
          { emit: (event: string, value: unknown) => emitted.push([event, value]), expose: () => {} },
        )
        return () => h('div')
      },
    })
    const mounted = createApp(Host)
    mounted.provide(ssrContextKey, { modules: new Set() })
    mounted.mount({})
    expect(setupState!.previousOrder.value.section_order).toEqual([...defaultOrder])
    setupState!.undoToPreviousVersion()
    expect(emitted).toEqual([
      [
        'reorder',
        {
          ...prevOrderWithoutSections,
          section_order: [...defaultOrder],
        },
      ],
    ])
    mounted.unmount()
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
    expect(DEFAULT_LAYOUT).toEqual({ font_size_px: 12.0, line_height: 1.42, page_margin_mm: 11 })
    expect(LAYOUT_PRESETS[0].layout).toEqual({ font_size_px: 12.0, line_height: 1.42, page_margin_mm: 11 })
    expect(LAYOUT_PRESETS[1].layout).toEqual({ font_size_px: 12.0, line_height: 1.32, page_margin_mm: 11 })
    expect(LAYOUT_PRESETS[2].layout).toEqual({ font_size_px: 13.4, line_height: 1.52, page_margin_mm: 16 })
    expect(isLayoutPresetActive(LAYOUT_PRESETS[0], { font_size_px: 12.0, line_height: 1.42, page_margin_mm: 11 })).toBe(true)
    expect(isLayoutPresetActive(LAYOUT_PRESETS[0], { font_size_px: 12.0, line_height: 1.42, page_margin_mm: 14 })).toBe(false)
    expect(isLayoutPresetActive(LAYOUT_PRESETS[1], { font_size_px: 12.0, line_height: 1.42, page_margin_mm: 11 })).toBe(false)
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

  it('shows distinct in-progress alerts for pending/running and fallback alert only for terminal non-resume requests', async () => {
    expect(source).toContain("latest && material && latest.id !== material.id && latest.status === 'pending'")
    expect(source).toContain('新版定制简历正在排队中，请稍候（当前暂显示最近一次可用简历）。')
    expect(source).toContain("latest && material && latest.id !== material.id && latest.status === 'running'")
    expect(source).toContain('正在生成新版定制简历，请稍候（当前暂显示最近一次可用简历）。')
    expect(source).toContain('最新请求未生成新简历，当前显示最近一次可用简历。')

    const { compileScript, compileTemplate, parse } = await import('vue/compiler-sfc')
    const Vue = await import('vue')
    const { createRenderer, h, nextTick, ssrContextKey } = Vue
    const MaterialPanel = (await import('./MaterialPanel.vue')).default
    const { descriptor } = parse(source, { filename: 'MaterialPanel.vue' })
    const bindings = compileScript(descriptor, { id: 'MaterialPanel.vue' }).bindings
    const { code, errors } = compileTemplate({
      source: descriptor.template!.content,
      filename: 'MaterialPanel.vue',
      id: 'MaterialPanel.vue',
      compilerOptions: { mode: 'function', bindingMetadata: bindings },
    })
    expect(errors).toEqual([])
    const ClientPanel = { ...MaterialPanel, render: new Function('Vue', code)(Vue) } as import('vue').Component

    interface Node { tag?: string; text?: string; props: Record<string, unknown>; style: Record<string, string>; children: Node[]; parent?: Node }
    const makeNode = (tag?: string, text?: string): Node => ({ tag, text, props: {}, style: {}, children: [] })
    const collectTitles = (n: Node): string[] => [
      ...(typeof n.props.title === 'string' ? [n.props.title] : []),
      ...(n.text ? [n.text] : []),
      ...n.children.flatMap(collectTitles),
    ]
    const makeReq = (id: string, status: string, withResume: boolean) => ({
      id,
      job_id: 1,
      job_ref: 'j1',
      title: '后端',
      company: '星辰',
      mode: 'fake',
      request_kind: 'both',
      status,
      resume_status: withResume ? 'success' : status,
      greeting_status: 'success',
      error_code: '',
      correction_count: 0,
      resume_versions: withResume ? [makeResume(1)] : [],
      greeting_versions: [],
      artifact_cleanup: [],
      version_changes: [],
      material_update_available: false,
      created_at: '2026-12-20',
      finished_at: withResume ? '2026-12-20' : null,
    })

    vi.stubGlobal('window', {
      setInterval: vi.fn(() => 1),
      clearInterval: vi.fn(),
    })
    try {
      for (const [status, expectedTitle] of [
        ['pending', '新版定制简历正在排队中，请稍候（当前暂显示最近一次可用简历）。'],
        ['running', '正在生成新版定制简历，请稍候（当前暂显示最近一次可用简历）。'],
        ['failed', '最新请求未生成新简历，当前显示最近一次可用简历。'],
      ] as const) {
        vi.mocked(api).mockImplementation(async (url: string) => {
          if (url === '/api/materials/config') {
            return { mode: 'fixture', real_model_authorized: false, message: '', batch_limit: 50 }
          }
          return [makeReq('req_new', status, false), makeReq('req_old', 'completed', true)]
        })
        const root = makeNode()
        const renderer = createRenderer<Node, Node>({
          createElement: tag => makeNode(tag),
          createText: text => makeNode(undefined, text),
          createComment: () => makeNode(),
          setText: (t, text) => { t.text = text },
          setElementText: (t, text) => { t.text = text },
          patchProp: (t, k, _, v) => { t.props[k] = v },
          parentNode: t => t.parent ?? null,
          nextSibling: () => null,
          insert: (c, p) => { p.children.push(c); c.parent = p },
          remove: () => {},
        })
        const app = renderer.createApp({
          render: () => h(ClientPanel, { jobId: 1, reviewItemId: 1, open: true }),
        })
        app.provide(ssrContextKey, {})
        app.provide(ID_INJECTION_KEY, { prefix: 900, current: 0 })
        app.mount(root)
        try {
          await vi.waitFor(() => {
            expect(collectTitles(root).join(' ')).toContain(expectedTitle)
          })
          await nextTick()
          const allText = collectTitles(root).join(' ')
          if (status === 'pending' || status === 'running') {
            expect(allText).not.toContain('最新请求未生成新简历，当前显示最近一次可用简历。')
          }
        } finally {
          app.unmount()
        }
      }
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
