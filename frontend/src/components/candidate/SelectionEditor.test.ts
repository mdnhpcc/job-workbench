import { describe, expect, it, vi } from 'vitest'
import { createRenderer, createSSRApp, defineComponent, h, nextTick, ssrContextKey, type Ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import source from './SelectionEditor.vue?raw'
import profileViewSource from '../../views/CandidateProfileView.vue?raw'
import { candidateSelectionForFacts, emptyFacts, emptySelection, type ResumeSelection } from '../../types/candidate'
import { toggleContent } from './selectionEditorModel'

const apiMocks = vi.hoisted(() => ({
  getCurrentProfile: vi.fn(),
  saveFacts: vi.fn(),
  savePreferences: vi.fn(),
  saveSelection: vi.fn(),
  previewMasterFacts: vi.fn(),
  importModelConfig: vi.fn(async () => ({ mode: 'disabled' })),
}))

vi.mock('../../api/candidates', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api/candidates')>(),
  ...apiMocks,
}))

vi.mock('element-plus', async (importOriginal) => {
  const original = await importOriginal<typeof import('element-plus')>()
  const { defineComponent, h } = await import('vue')
  const ElAlert = defineComponent({
    props: { type: String, closable: Boolean, title: String },
    setup(props, { slots }) {
      return () => h('div', { class: 'el-alert-mock', 'data-title': props.title }, slots.default?.())
    },
  })
  const ElTabPane = defineComponent({
    props: { label: String, name: String },
    setup(props, { slots }) {
      return () => h('div', { class: 'el-tab-pane-mock', 'data-label': props.label, 'data-name': props.name }, slots.default?.())
    },
  })
  return {
    ...original,
    ElAlert,
    ElTabPane,
    ElMessage: { info: vi.fn(), warning: vi.fn(), success: vi.fn(), error: vi.fn() },
  }
})

import { ID_INJECTION_KEY } from 'element-plus'
import CandidateProfileView from '../../views/CandidateProfileView.vue'

interface TestNode {
  kind: 'element' | 'text' | 'comment'
  tag?: string
  props: Record<string, unknown>
  children: TestNode[]
  parent: TestNode | null
  text: string
}

type ProfileSetupState = {
  loading: Ref<boolean>
  factId: Ref<string | null>
  preferenceId: Ref<string | null>
  selectionId: Ref<string | null>
  selection: Ref<ResumeSelection>
  selectionSavedConfirmed: Ref<boolean>
  selectionReady: Ref<boolean>
  selectionSaveError: Ref<string>
  publishFacts: () => Promise<void>
  publishSelection: () => Promise<void>
}

function mountProfileSetup() {
  const viewDef = CandidateProfileView as unknown as {
    setup: (props: Record<string, unknown>, ctx: unknown) => ProfileSetupState
    ssrRender: unknown
  }
  let setupState!: ProfileSetupState
  const root: TestNode = { kind: 'element', tag: 'root', props: {}, children: [], parent: null, text: '' }
  const { createApp } = createRenderer<TestNode, TestNode>({
    createElement: tag => ({ kind: 'element', tag, props: {}, children: [], parent: null, text: '' }),
    createText: text => ({ kind: 'text', props: {}, children: [], parent: null, text }),
    createComment: text => ({ kind: 'comment', props: {}, children: [], parent: null, text }),
    setText: (node, text) => { node.text = text },
    setElementText: (node, text) => { node.children = []; node.text = text },
    patchProp: (node, key, _prev, next) => { node.props[key] = next },
    insert: (child, parent, anchor) => {
      if (child.parent) {
        const prevIdx = child.parent.children.indexOf(child)
        if (prevIdx >= 0) child.parent.children.splice(prevIdx, 1)
      }
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove: node => {
      if (!node.parent) return
      const idx = node.parent.children.indexOf(node)
      if (idx >= 0) node.parent.children.splice(idx, 1)
      node.parent = null
    },
    parentNode: node => node.parent,
    nextSibling: node => {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? node.parent.children[idx + 1] ?? null : null
    },
  })
  const Host = defineComponent({
    setup(props, ctx) {
      setupState = viewDef.setup(props, ctx)
      return setupState
    },
    render: () => null,
  })
  const app = createApp(defineComponent({ render: () => h(Host) }))
  app.provide(ssrContextKey, { modules: new Set() })
  app.mount(root)

  const renderHtml = () => {
    const Snapshot = defineComponent({
      setup: () => setupState,
      ssrRender: viewDef.ssrRender as never,
    })
    const ssrApp = createSSRApp(Snapshot)
    ssrApp.provide(ID_INJECTION_KEY, { prefix: 500, current: 0 })
    return renderToString(ssrApp)
  }

  return { getSetup: () => setupState, renderHtml, unmount: () => app.unmount() }
}

async function flushUi() {
  for (let i = 0; i < 6; i++) {
    await Promise.resolve()
    await nextTick()
  }
}

describe('confirmed candidate and fixed choices', () => {
  it('fills sensible box defaults while leaving imported quantities unconfirmed and candidates non-fixed', () => {
    const facts = emptyFacts()
    facts.projects = [{
      id: 'p',
      name: 'TEST',
      role: '',
      time: '',
      source: { kind: 'manual', locator: 'manual-editor' },
      content: [{ id: 'stack', text: '技术环境：TEST', source: { kind: 'manual', locator: 'manual-editor' } }],
    }]
    const selection = candidateSelectionForFacts(facts)
    expect(selection.display_counts_confirmed).toBe(false)
    expect(selection.project_display_count).toBe(1)
    expect(selection.project_item_display_count).toBe(1)
    expect(selection.target_pages).toBe('2')
    expect(selection.work_subproject_order_mode).toBe('chronological')
    expect(selection.projects[0]).toEqual({ id: 'p', fixed: false, candidate_content_ids: ['stack'], fixed_content_ids: [], item_display_count: 1 })
  })

  it('moves a body between candidate and fixed without duplication or changing the parent flag', () => {
    const parent = { id: 'p', fixed: false, candidate_content_ids: ['body'], fixed_content_ids: [] as string[] }
    toggleContent(parent, 'body', 'fixed', true)
    toggleContent(parent, 'body', 'fixed', true)
    expect(parent).toEqual({ id: 'p', fixed: false, candidate_content_ids: [], fixed_content_ids: ['body'] })
    toggleContent(parent, 'body', 'candidate', true)
    expect(parent.candidate_content_ids).toEqual(['body'])
    expect(parent.fixed_content_ids).toEqual([])
  })

  it('splits work experiences into subproject cards and wires dual order, page target, and 0-token estimate', () => {
    const workSection = source.slice(source.indexOf('<template #header><b>工作经历'))
    expect(workSection).toContain('subproject-card')
    expect(workSection).toContain('固定子项目')
    expect(workSection).toContain('子项目条数上限')
    expect(workSection).toContain('class="child-row"')
    expect(source).toContain('目标 2 页')
    expect(source).toContain('严格按时间倒序')
    expect(source).toContain('按岗位相关性重排')
    expect(source).toContain('本地预计篇幅')
    expect(source).toContain('固定项目/子项目保底条数')
    expect(source).toContain('fixed_min_items')
    expect(source).toContain('纳入候选')
    expect(source).toContain('已停用')
    expect(source).toContain('已暂停纳入简历，内部固定/候选勾选与条数上限已保留，重新勾选即可一键恢复')
    expect(source).toContain('保留的内部固定要点仅在本项入选时必带，不匹配或超页时整段不出现')
  })

  it('places display_counts_confirmed at the bottom of SelectionEditor directly above 保存简历选择', () => {
    const confirmIdx = source.indexOf('display_counts_confirmed')
    const skillsIdx = source.indexOf('<template #header><b>技能')
    expect(skillsIdx).toBeGreaterThan(-1)
    expect(confirmIdx).toBeGreaterThan(skillsIdx)
    expect(source.indexOf('display_counts_confirmed', confirmIdx + 1)).toBe(-1)

    const selectionTab = profileViewSource.slice(profileViewSource.indexOf('name="selection"'))
    expect(selectionTab.indexOf('<SelectionEditor')).toBeLessThan(selectionTab.indexOf('保存简历选择'))
  })

  it('tracks selectionSavedConfirmed separately from non-null selection.id in CandidateProfileView', async () => {
    const savedFacts = emptyFacts()
    const unconfirmedSelection = { ...emptySelection(), display_counts_confirmed: false }
    const confirmedSelection = { ...emptySelection(), display_counts_confirmed: true }

    apiMocks.getCurrentProfile.mockResolvedValueOnce({
      facts: { id: 'fact-1', seq: 1, schema_version: 1, payload_sha256: 'a', created_at: 'now', payload: savedFacts },
      preferences: null,
      selection: { id: 'sel-1', seq: 1, schema_version: 1, payload_sha256: 'b', created_at: 'now', payload: unconfirmedSelection },
    })

    const { getSetup, renderHtml, unmount } = mountProfileSetup()
    await flushUi()

    const vm = getSetup()
    expect(vm.selectionId.value).toBe('sel-1')
    expect(vm.selectionReady.value).toBe(false)

    // Backend already returned non-null selection.id ('sel-1'), but display_counts_confirmed is false
    let html = await renderHtml()
    expect(html).toContain('data-label="事实资料（已保存）"')
    expect(html).toContain('data-label="求职偏好（待保存）"')
    expect(html).toContain('data-label="简历选择（待保存）"')
    expect(html).toContain('已完成事实资料，还需在「简历选择」页签确认显示数量并保存，才能在岗位看板生成定制简历。')
    expect(html).not.toContain('前往简历选择')

    // Ticking the checkbox in UI before clicking Save must NOT flip status or hide the alert
    vm.selection.value.display_counts_confirmed = true
    await flushUi()
    expect(vm.selectionReady.value).toBe(false)
    html = await renderHtml()
    expect(html).toContain('data-label="简历选择（待保存）"')
    expect(html).toContain('已完成事实资料，还需在「简历选择」页签确认显示数量并保存，才能在岗位看板生成定制简历。')

    // Failed save must NOT flip status
    apiMocks.saveSelection.mockRejectedValueOnce(new Error('validation failed'))
    await vm.publishSelection()
    expect(vm.selectionSaveError.value).toBe('validation failed')
    expect(vm.selectionReady.value).toBe(false)
    html = await renderHtml()
    expect(html).toContain('data-label="简历选择（待保存）"')
    expect(html).toContain('已完成事实资料，还需在「简历选择」页签确认显示数量并保存，才能在岗位看板生成定制简历。')

    // Saving selection after confirmation flips tab to 已保存 and hides the guidance alert
    apiMocks.saveSelection.mockResolvedValueOnce({
      id: 'sel-2',
      seq: 2,
      schema_version: 1,
      payload_sha256: 'c',
      created_at: 'now',
      payload: confirmedSelection,
    })
    await vm.publishSelection()
    expect(vm.selectionReady.value).toBe(true)
    html = await renderHtml()
    expect(html).toContain('data-label="简历选择（已保存）"')
    expect(html).not.toContain('已完成事实资料，还需在「简历选择」页签确认显示数量并保存，才能在岗位看板生成定制简历。')

    // Re-saving facts returning an unconfirmed selection resets status back to 待保存 and shows the alert
    apiMocks.saveFacts.mockResolvedValueOnce({
      facts: { id: 'fact-2', seq: 2, schema_version: 1, payload_sha256: 'd', created_at: 'now', payload: savedFacts },
      selection: { id: 'sel-3', seq: 3, schema_version: 1, payload_sha256: 'e', created_at: 'now', payload: unconfirmedSelection },
    })
    await vm.publishFacts()
    expect(vm.selectionId.value).toBe('sel-3')
    expect(vm.selectionReady.value).toBe(false)
    html = await renderHtml()
    expect(html).toContain('data-label="事实资料（已保存）"')
    expect(html).toContain('data-label="简历选择（待保存）"')
    expect(html).toContain('已完成事实资料，还需在「简历选择」页签确认显示数量并保存，才能在岗位看板生成定制简历。')

    unmount()
  })
})
