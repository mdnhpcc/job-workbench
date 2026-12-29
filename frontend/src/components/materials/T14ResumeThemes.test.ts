import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'
import ResumeWorkspaceDialog from './ResumeWorkspaceDialog.vue'
import resumeWorkspaceSource from './ResumeWorkspaceDialog.vue?raw'
import { saveResumeDefaults } from '../../api/settings'
import { ElMessage } from 'element-plus'
import type { MaterialLayout, MaterialRequest, ResumeThemeId, ResumeVersion } from '../../types/materials'

vi.mock('../../api/settings', () => ({
  saveResumeDefaults: vi.fn(async (payload: any) => ({ ...payload, source: 'saved', updated_at: '2026-12-25T10:00:00+08:00' })),
}))

vi.mock('element-plus', () => {
  const passthrough = (tag = 'div', className?: string) =>
    defineComponent({
      props: {
        modelValue: [Boolean, Array, Number, String],
        title: String,
        type: String,
        size: String,
      },
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: className, ...attrs }, [
            props.title ? h('span', props.title) : null,
            slots.default?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, disabled: Boolean, loading: Boolean, href: String, tag: String },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          props.tag === 'a' ? 'a' : 'button',
          {
            ...attrs,
            type: props.tag === 'a' ? undefined : 'button',
            disabled: props.disabled,
            href: props.href,
            onClick: () => {
              if (!props.disabled) emit('click')
            },
          },
          slots.default?.(),
        )
    },
  })
  const ElInputNumber = defineComponent({
    props: { modelValue: Number, disabled: Boolean },
    emits: ['update:modelValue'],
    setup() {
      return () => h('input', { type: 'number' })
    },
  })
  return {
    ElAlert: passthrough('div', 'el-alert-stub'),
    ElButton,
    ElDialog: defineComponent({
      props: { modelValue: Boolean, title: String },
      emits: ['update:modelValue'],
      setup(props, { slots, attrs }) {
        return () =>
          props.modelValue
            ? h('div', { class: 'el-dialog-stub', ...attrs }, [
                slots.header?.({ titleId: 'dlg-title', titleClass: 'dlg-title' }),
                slots.default?.(),
              ])
            : null
      },
    }),
    ElInputNumber,
    ElMessage: { success: vi.fn(), error: vi.fn() },
    ElTag: passthrough('span', 'el-tag-stub'),
  }
})

vi.mock('./ResumePreview.vue', () => ({
  default: defineComponent({
    props: { resume: Object },
    setup() {
      return () => h('div', { class: 'resume-preview-stub' })
    },
  }),
}))

async function clientTsComponent(component: Component, source: string, filename: string) {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] },
  })
  expect(errors).toEqual([])
  const stripped = await transformWithEsbuild(code, `${filename}.ts`, { loader: 'ts' })
  return { ...(component as Record<string, unknown>), render: new Function('Vue', stripped.code)(Vue) } as Component
}

interface TestNode {
  tag?: string
  text?: string
  props: Record<string, any>
  parent?: TestNode
  children: TestNode[]
}

function node(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, children: [] }
}

function remove(child: TestNode) {
  const parent = child.parent
  if (!parent) return
  parent.children.splice(parent.children.indexOf(child), 1)
  child.parent = undefined
}

function mount(vnode: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => node(tag),
    createText: text => node(undefined, text),
    createComment: () => node(),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.children = []; target.text = text },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _prev, value) => { target.props[key] = value },
    insert(child, parent, anchor) {
      remove(child)
      parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
      child.parent = parent
    },
    remove,
  })
  const root = node('root')
  const app = renderer.createApp({ render: () => vnode })
  app.provide(ssrContextKey, { modules: new Set() })
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

function findNodes(root: TestNode, predicate: (n: TestNode) => boolean, out: TestNode[] = []): TestNode[] {
  if (predicate(root)) out.push(root)
  for (const child of root.children) findNodes(child, predicate, out)
  return out
}

function hasClass(el: TestNode, className: string): boolean {
  const cls = el.props.class
  if (typeof cls === 'string') return cls.split(/\s+/).includes(className)
  if (Array.isArray(cls)) return cls.some(c => typeof c === 'string' && c.split(/\s+/).includes(className))
  if (cls && typeof cls === 'object') return Boolean(cls[className])
  return false
}

function makeResume(themeId?: ResumeThemeId, layout = { font_size_px: 12.6, line_height: 1.48, page_margin_mm: 13 }): ResumeVersion {
  return {
    id: `rv-${themeId ?? 'classic-blue'}`,
    request_id: 'req-1',
    parent_version_id: null,
    content: {
      template_flow: 'general-v1',
      projects: [],
      work_experiences: [],
      skills: [],
    },
    artifact: {
      html: { bytes: 1, sha256: 'h' },
      pdf: { bytes: 1, sha256: 'p', page_count: 1, a4_points: [595.28, 841.89] },
      pages: [{ page: 1, bytes: 10, sha256: 'pg1' }],
      page_fit: {
        status: 'ok',
        target_pages: 'auto',
        actual_pages: 1,
        last_page_fill_ratio: 0.72,
        auto_tightened: false,
        applied_layout: themeId ? { ...layout, theme_id: themeId } : { ...layout },
        message: 'ok',
      },
    },
    created_at: '',
  }
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('T1-4 ResumeWorkspaceDialog theme selector', () => {
  it('renders 4 theme cards with classic-blue active by default, emits layout + theme_id, preserves theme on preset click, resets to classic-blue, locks while reflowing, and rolls back on syncTick', async () => {
    const DialogComp = await clientTsComponent(ResumeWorkspaceDialog, resumeWorkspaceSource, 'ResumeWorkspaceDialog.vue')
    const emitted: MaterialLayout[] = []
    const isReflowing = Vue.ref(false)
    const syncTick = Vue.ref(0)
    const resume = Vue.ref(makeResume(undefined))

    const Host = defineComponent({
      setup() {
        return () =>
          h(DialogComp, {
            modelValue: true,
            resume: resume.value,
            material: { id: 'req-1', layout: { font_size_px: 12.6, line_height: 1.48, page_margin_mm: 13 } } as MaterialRequest,
            busy: false,
            isReflowing: isReflowing.value,
            workspaceError: '',
            syncTick: syncTick.value,
            onApplyLayout: (layout: MaterialLayout) => emitted.push(layout),
          })
      },
    })

    const { root, unmount } = mount(h(Host))
    try {
      const cards = findNodes(root, n => hasClass(n, 'theme-card'))
      expect(cards).toHaveLength(4)
      expect(cards.map(card => card.props['data-theme-id'])).toEqual([
        'classic-blue',
        'ink-compact',
        'modern-slate',
        'executive-pine',
      ])
      expect(collectText(root)).toContain('经典商务蓝')
      expect(hasClass(cards[0], 'is-active')).toBe(true)
      expect(cards[0].props['aria-pressed']).toBe(true)

      // Click modern-slate -> emits current font/leading/margin + theme_id
      cards[2].props.onClick()
      await Vue.nextTick()
      expect(emitted.at(-1)).toEqual({
        font_size_px: 12.6,
        line_height: 1.48,
        page_margin_mm: 13,
        theme_id: 'modern-slate',
      })
      expect(hasClass(findNodes(root, n => n.props['data-theme-id'] === 'modern-slate')[0], 'is-active')).toBe(true)

      // Clicking a layout preset preserves selected theme_id
      const compactBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '紧凑')[0]
      expect(compactBtn).toBeDefined()
      compactBtn.props.onClick()
      await Vue.nextTick()
      expect(emitted.at(-1)).toEqual({
        font_size_px: 12.0,
        line_height: 1.32,
        page_margin_mm: 11,
        theme_id: 'modern-slate',
      })

      // Clicking classic-blue explicitly sends theme_id: 'classic-blue'
      findNodes(root, n => n.props['data-theme-id'] === 'classic-blue')[0].props.onClick()
      await Vue.nextTick()
      expect(emitted.at(-1)).toEqual({
        font_size_px: 12.0,
        line_height: 1.32,
        page_margin_mm: 11,
        theme_id: 'classic-blue',
      })

      // Select executive-pine, then simulate reflow failure via syncTick rollback
      findNodes(root, n => n.props['data-theme-id'] === 'executive-pine')[0].props.onClick()
      await Vue.nextTick()
      expect(hasClass(findNodes(root, n => n.props['data-theme-id'] === 'executive-pine')[0], 'is-active')).toBe(true)
      syncTick.value += 1
      await Vue.nextTick()
      expect(hasClass(findNodes(root, n => n.props['data-theme-id'] === 'classic-blue')[0], 'is-active')).toBe(true)

      // Reflowing locks all theme cards and ignores clicks
      const countBeforeLock = emitted.length
      isReflowing.value = true
      await Vue.nextTick()
      for (const card of findNodes(root, n => hasClass(n, 'theme-card'))) {
        expect(card.props.disabled).toBe(true)
      }
      findNodes(root, n => n.props['data-theme-id'] === 'ink-compact')[0].props.onClick()
      await Vue.nextTick()
      expect(emitted).toHaveLength(countBeforeLock)
    } finally {
      unmount()
    }
  })

  it('rolls back selectedTheme when isReflowing finishes with workspaceError and saves current defaults without reflow', async () => {
    const DialogComp = await clientTsComponent(ResumeWorkspaceDialog, resumeWorkspaceSource, 'ResumeWorkspaceDialog.vue')
    const emitted: MaterialLayout[] = []
    const isReflowing = Vue.ref(false)
    const workspaceError = Vue.ref('')

    const Host = defineComponent({
      setup() {
        return () =>
          h(DialogComp, {
            modelValue: true,
            resume: makeResume('modern-slate', { font_size_px: 12.8, line_height: 1.46, page_margin_mm: 13 }),
            material: { id: 'req-1', layout: { font_size_px: 12.8, line_height: 1.46, page_margin_mm: 13, theme_id: 'modern-slate' } } as MaterialRequest,
            busy: false,
            isReflowing: isReflowing.value,
            workspaceError: workspaceError.value,
            syncTick: 0,
            onApplyLayout: (layout: MaterialLayout) => emitted.push(layout),
          })
      },
    })

    const { root, unmount } = mount(h(Host))
    try {
      // Save current theme & layout as global default without emitting apply-layout
      const saveBtn = findNodes(root, n => n.tag === 'button' && collectText(n).trim() === '将当前模板与排版设为默认')[0]
      expect(saveBtn).toBeDefined()
      await saveBtn.props.onClick()
      await Vue.nextTick()
      expect(saveResumeDefaults).toHaveBeenCalledWith({
        theme_id: 'modern-slate',
        font_size_px: 12.8,
        line_height: 1.46,
        page_margin_mm: 13,
      })
      expect(ElMessage.success).toHaveBeenCalledWith('已将当前模板与排版设为全局默认')
      expect(emitted).toHaveLength(0)

      // Click executive-pine, simulate async reflow start -> fail (true -> false with workspaceError)
      findNodes(root, n => n.props['data-theme-id'] === 'executive-pine')[0].props.onClick()
      await Vue.nextTick()
      expect(hasClass(findNodes(root, n => n.props['data-theme-id'] === 'executive-pine')[0], 'is-active')).toBe(true)

      isReflowing.value = true
      await Vue.nextTick()
      workspaceError.value = '重排失败'
      isReflowing.value = false
      await Vue.nextTick()

      // Must roll back to modern-slate
      expect(hasClass(findNodes(root, n => n.props['data-theme-id'] === 'modern-slate')[0], 'is-active')).toBe(true)
      expect(hasClass(findNodes(root, n => n.props['data-theme-id'] === 'executive-pine')[0], 'is-active')).toBe(false)
    } finally {
      unmount()
    }
  })
})
