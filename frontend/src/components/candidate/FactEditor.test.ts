import { describe, it, expect, vi } from 'vitest'
import { transpileModule, ScriptTarget } from 'typescript'
import source from './FactEditor.vue?raw'
import workEditor from './WorkExperienceEditor.vue?raw'
import guideBanner from './MasterGuideBanner.vue?raw'
import view from '../../views/CandidateProfileView.vue?raw'
import {
  emptyFacts,
  emptyPreferences,
  emptySelection,
  candidateSelectionForFacts,
} from '../../types/candidate'
import { saveFacts } from '../../api/candidates'
import { addTextItem, addWorkSubproject, effectiveSectionOrder, moveSectionOrder, orderGroups, removeGroupPreserveContent } from './factEditorModel'
import {
  loadProfileAction,
  publishFactsAction,
  publishSelectionAction,
  type LoadProfileContext,
  type PublishFactsContext,
  type PublishSelectionContext,
} from './profileSaveModel'

vi.mock('../../api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/client')>(),
  api: vi.fn(async () => ({})),
}))
import { api, ApiError } from '../../api/client'

describe('PDF content editor', () => {
  it('keeps selection reference errors beside save and preserves the current draft', async () => {
    const draft = {
      ...emptySelection(),
      projects: [{ id: 'TEST_ONLY', candidate_content_ids: ['TEST_ONLY_CHILD'], fixed_content_ids: [], fixed: false }],
    }
    const issues = [
      {
        path: ['selection', 'projects', 0, 'content'],
        location: '简历选择 / 项目经历 / 第1项 / 正文',
        message: '所选正文不属于本条项目，请重新选择。',
      },
    ]
    const ctx: PublishSelectionContext = {
      factId: { value: 'f' },
      selectionId: { value: 's' },
      selection: { value: draft },
      selectionSaveError: { value: '' },
      selectionSaveIssues: { value: [] },
      saveSelection: vi.fn().mockRejectedValue(new ApiError('VALIDATION_ERROR', '资料或选择未保存', 422, issues)),
      notifyWarning: vi.fn(),
      notifySuccess: vi.fn(),
      notifyError: vi.fn(),
    }
    await publishSelectionAction(ctx)
    expect(ctx.selection.value).toBe(draft)
    expect(ctx.selectionId.value).toBe('s')
    expect(ctx.selectionSaveIssues.value).toEqual(issues)
    expect(ctx.selectionSaveError.value).toBe('资料或选择未保存')
    expect(view).toContain('class="fact-save-errors"')
    expect(view).toContain('v-if="selectionSaveError"')
  })

  const photoActions = (facts: { value: ReturnType<typeof emptyFacts> }, read: () => Promise<unknown>) => {
    const code = source.slice(source.indexOf('const photoLoading ='), source.indexOf('const selectedHeaderExtras ='))
    const js = transpileModule(code, { compilerOptions: { target: ScriptTarget.ES2022 } }).outputText
    const messages = { warning: vi.fn(), error: vi.fn() }
    const emit = vi.fn()
    const actions = new Function(
      'ref',
      'facts',
      'readResumePhoto',
      'lowResolution',
      'ElMessage',
      'emit',
      js + ';return {onPhotoUpload,removePhoto,cancelPhoto,photoLoading}',
    )((value: unknown) => ({ value }), facts, read, () => true, messages, emit)
    return { ...actions, messages, emit }
  }

  const createPublishContext = (
    overrides: Partial<PublishFactsContext> = {},
  ): PublishFactsContext => ({
    saving: { value: false },
    photoReading: { value: false },
    pendingPreview: { value: null },
    reviewConfirmed: { value: false },
    unresolvedCount: { value: 0 },
    facts: { value: emptyFacts() },
    factId: { value: 'old' },
    selectionId: { value: 'selection_old' },
    selection: { value: emptySelection() },
    handledSources: { value: [] },
    resolutions: { value: [] },
    factSaveError: { value: '' },
    factSaveIssues: { value: [] },
    saveFacts: vi.fn(),
    notifyWarning: vi.fn(),
    notifySuccess: vi.fn(),
    notifyError: vi.fn(),
    ...overrides,
  })

  const createLoadContext = (
    overrides: Partial<LoadProfileContext> = {},
  ): LoadProfileContext => ({
    tracker: { current: 0 },
    saving: { value: false },
    photoReading: { value: false },
    loading: { value: false },
    pendingPreview: { value: null },
    factSaveError: { value: '' },
    factSaveIssues: { value: [] },
    reviewConfirmed: { value: false },
    handledSources: { value: [] },
    resolutions: { value: [] },
    facts: { value: emptyFacts() },
    preferences: { value: emptyPreferences() },
    selection: { value: emptySelection() },
    factId: { value: null },
    preferenceId: { value: null },
    selectionId: { value: null },
    getCurrentProfile: vi.fn(),
    notifyError: vi.fn(),
    ...overrides,
  })

  it('keeps the existing draft photo when decoding fails and retains the original save flow', async () => {
    const facts = { value: emptyFacts() }
    const photo = { media_type: 'image/png' as const, data_base64: 'TEST', width: 20, height: 30, sha256: 'a'.repeat(64) }
    facts.value.photo = photo
    const actions = photoActions(facts, async () => { throw new Error('decode failed') })
    await actions.onPhotoUpload({ raw: {} })
    expect(facts.value.photo).toBe(photo)
    expect(actions.messages.error).toHaveBeenCalledOnce()
    expect(actions.emit.mock.calls).toEqual([['photoReading', true], ['photoReading', false]])
    expect(source).toContain('<el-upload')
    expect(source).toContain(':on-change="onPhotoUpload"')
    expect(source).not.toContain('type="file"')
    expect(source).toContain('aria-label="上传证件照"')
    expect(source).toContain('accept="image/jpeg,image/png"')
    expect(view).toContain('统一审核并保存事实')
  })

  it('does not restore a removed photo or attach a late decode to a different import draft', async () => {
    const facts = { value: emptyFacts() }
    let resolve!: (value: unknown) => void
    const actions = photoActions(facts, () => new Promise(done => { resolve = done }))
    const pending = actions.onPhotoUpload({ raw: {} })
    expect(actions.photoLoading.value).toBe(true)
    expect(actions.emit).toHaveBeenLastCalledWith('photoReading', true)
    actions.removePhoto()
    resolve({ width: 100, height: 140 })
    await pending
    expect(facts.value.photo).toBeUndefined()
    expect(actions.emit).toHaveBeenLastCalledWith('photoReading', false)
    const next = actions.onPhotoUpload({ raw: {} })
    facts.value = emptyFacts()
    resolve({ width: 100, height: 140 })
    await next
    expect(facts.value.photo).toBeUndefined()
  })

  it('inserts new ungrouped project and work body before existing groups and appends ordinary lists', () => {
    const warning = vi.fn()
    for (const prefix of ['project_item', 'work_item']) {
      const head = { id: 'old_ungrouped', text: 'TEST ONLY original', source: { kind: 'md' as const, locator: 'line:1' } }
      const responsibility = { id: 'responsibility', text: 'TEST ONLY duty', group_id: 'duty', source: { kind: 'md' as const, locator: 'line:2' } }
      const achievement = { id: 'achievement', text: 'TEST ONLY result', group_id: 'result', source: { kind: 'md' as const, locator: 'line:3' } }
      const list = [head, responsibility, achievement]
      expect(addTextItem(list, prefix, 6, undefined, p => p + '_new').ok).toBe(true)
      expect(list.map(item => item.id)).toEqual(['old_ungrouped', prefix + '_new', 'responsibility', 'achievement'])
      expect(list[1]).toEqual({ id: prefix + '_new', text: '', source: { kind: 'manual', locator: 'manual-editor' } })
      expect(list[2]).toBe(responsibility)
      expect(list[3]).toBe(achievement)
    }
    const plain = [{ id: 'old', text: 'TEST ONLY', source: { kind: 'manual' as const, locator: 'manual-editor' } }]
    expect(addTextItem(plain, 'skill', 2, undefined, p => p + '_new').ok).toBe(true)
    expect(plain.map(item => item.id)).toEqual(['old', 'skill_new'])
    const over = addTextItem(plain, 'skill', 2, undefined, p => p + '_new')
    expect(over.ok).toBe(false)
    if (!over.ok && over.message) warning(over.message)
    expect(plain).toHaveLength(2)
    expect(warning).toHaveBeenCalledOnce()
  })

  it('guards the real parent publication during photo decoding and restores on success or cancel', async () => {
    const save = vi.fn()
    const ctx = createPublishContext({ photoReading: { value: true }, saveFacts: save })
    await publishFactsAction(ctx)
    expect(save).not.toHaveBeenCalled()
    expect(view).toContain('@photo-reading="photoReading=$event"')
    expect(view).toContain('@click="publishFacts"')
    const facts = { value: emptyFacts() }
    const next = { media_type: 'image/png', data_base64: 'TEST', width: 100, height: 140, sha256: 'a'.repeat(64) }
    const actions = photoActions(facts, async () => next)
    await actions.onPhotoUpload({ raw: {} })
    expect(facts.value.photo).toEqual(next)
    expect(actions.photoLoading.value).toBe(false)
    expect(actions.emit.mock.calls).toEqual([['photoReading', true], ['photoReading', false]])
    actions.cancelPhoto()
    expect(actions.emit).toHaveBeenLastCalledWith('photoReading', false)
    expect(facts.value.photo).toEqual(next)
  })

  it('exposes summary independently and work/project item editing and additions', () => {
    expect(source).toContain("key: 'summary' as const, title: '个人总结'")
    expect(source).toContain('project.content.splice(project.content.indexOf(item), 1)')
    expect(workEditor).toContain('work.content.splice(idx, 1)')
    expect(source).toContain('type="textarea"')
    expect(workEditor).toContain('<BoldableTextarea')
    expect(view).toContain('<FactEditor')
    expect(view).toContain('v-model="facts"')
    expect(view).not.toContain('修改原文请重新导入')
    // Tip #3 documents keyword bolding and placeholder copy-prompt button is removed
    expect(guideBanner).not.toContain('一键复制打磨提示词')
    expect(guideBanner).not.toContain('clipboard')
    expect(guideBanner).toContain('3. 关键词加粗（突出重点与数据）')
    expect(guideBanner).toContain('加粗选中')
  })

  it('saves a complete user draft with exact previous content reference and expected version', async () => {
    const facts = emptyFacts()
    facts.summary = [{ id: 'summary1', text: 'TEST ONLY 中文 123', source: { kind: 'pdf', locator: 'block:summary1' } }]
    await saveFacts('fact_previous', facts, candidateSelectionForFacts(facts), null)
    const body = JSON.parse((vi.mocked(api).mock.calls.at(-1)![1] as RequestInit).body as string)
    expect(body.payload).toEqual(facts)
    expect(body.expected_current_fact_version_id).toBe('fact_previous')
  })

  it('guards overlapping saves and keeps drafts after error', () => {
    expect(view).toContain('publishFactsAction')
    expect(view).not.toContain('PdfDocumentPreview')
  })

  it('retains draft and saved IDs on a rejected save and blocks overlapping publication', async () => {
    const draft = emptyFacts()
    draft.summary = [{ id: 's', text: 'unsaved draft', source: { kind: 'manual', locator: 'manual-editor' } }]
    let reject!: (error: Error) => void
    const save = vi.fn(() => new Promise<never>((_, fail) => { reject = fail }))
    const ctx = createPublishContext({
      facts: { value: draft },
      saveFacts: save,
    })
    const first = publishFactsAction(ctx)
    await publishFactsAction(ctx)
    expect(save).toHaveBeenCalledTimes(1)
    reject(new Error('conflict'))
    await first
    expect(ctx.facts.value).toBe(draft)
    expect(ctx.factId.value).toBe('old')
    expect(ctx.selectionId.value).toBe('selection_old')
    expect(ctx.notifySuccess).not.toHaveBeenCalled()
    expect(ctx.saving.value).toBe(false)
  })

  it('keeps all fact validation locations beside save and retains draft until corrected save succeeds', async () => {
    const draft = emptyFacts()
    const issues = [
      { path: ['payload', 'projects', 0, 'name'], location: '事实资料 / 项目经历 / 第1项 / 项目名称', message: '此字段不能为空。' },
      { path: ['payload', 'skills', 0, 'text'], location: '事实资料 / 技能 / 第1项 / 文字', message: '文字最多允许4000个字符。' },
    ]
    const save = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('VALIDATION_ERROR', '事实资料未保存', 422, issues))
      .mockResolvedValueOnce({
        facts: { id: 'new', seq: 2, schema_version: 1, payload_sha256: 'x', created_at: 'now', payload: emptyFacts() },
        selection: { id: 'selection_new', seq: 2, schema_version: 1, payload_sha256: 'y', created_at: 'now', payload: emptySelection() },
      })
    const ctx = createPublishContext({
      facts: { value: draft },
      saveFacts: save,
    })
    await publishFactsAction(ctx)
    expect(ctx.facts.value).toBe(draft)
    expect(ctx.factId.value).toBe('old')
    expect(ctx.selectionId.value).toBe('selection_old')
    expect(ctx.factSaveError.value).toBe('事实资料未保存')
    expect(ctx.factSaveIssues.value).toEqual(issues)
    expect(view).toContain('v-if="factSaveError"')
    expect(view).toContain('class="fact-save-errors"')
    expect(view).toContain('{{issue.location}}：{{issue.message}}')
    expect(view.indexOf('class="fact-save-errors"')).toBeLessThan(view.indexOf('@click="publishFacts"'))
    await publishFactsAction(ctx)
    expect(ctx.factSaveError.value).toBe('')
    expect(ctx.factSaveIssues.value).toEqual([])
    expect(ctx.factId.value).toBe('new')
  })

  it('ignores an older current-profile response after a newer refresh', async () => {
    let resolveOld!: (x: unknown) => void
    let resolveNew!: (x: unknown) => void
    const get = vi
      .fn()
      .mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
      .mockImplementationOnce(() => new Promise(resolve => { resolveNew = resolve }))
    const ctx = createLoadContext({ getCurrentProfile: get as LoadProfileContext['getCurrentProfile'] })
    const old = loadProfileAction(ctx)
    const current = loadProfileAction(ctx)
    const newer = {
      facts: { id: 'new', payload: { ...emptyFacts(), basic_info: [{ id: 'n', label: 'name', text: 'latest', source: { kind: 'manual', locator: 'manual-editor' } }] } },
      preferences: null,
      selection: null,
    }
    resolveNew(newer)
    await current
    resolveOld({ facts: { ...newer.facts, id: 'old' }, preferences: null, selection: null })
    await old
    expect(ctx.factId.value).toBe('new')
    expect(ctx.loading.value).toBe(false)
  })

  it('blocks refresh while reading a photo without unmounting the child and recovers afterward', async () => {
    const get = vi.fn()
    const ctx = createLoadContext({
      photoReading: { value: true },
      getCurrentProfile: get,
    })
    await loadProfileAction(ctx)
    expect(get).not.toHaveBeenCalled()
    expect(ctx.loading.value).toBe(false)
    expect(view).toContain(':disabled="photoReading || saving" @click="load"')
    const facts = { value: emptyFacts() }
    const decode = photoActions(facts, async () => { throw new Error('decode') })
    await decode.onPhotoUpload({ raw: {} })
    expect(decode.emit).toHaveBeenLastCalledWith('photoReading', false)
  })

  it('requires separate explicit master review before publication', async () => {
    const save = vi.fn()
    const notifyWarning = vi.fn()
    const ctx = createPublishContext({
      pendingPreview: { value: { preview_id: 'p', filename: 'r.md', facts: emptyFacts(), unclassified: [], warnings: [], classification: 'model-direct-v2' } },
      reviewConfirmed: { value: false },
      notifyWarning,
      saveFacts: save,
    })
    await publishFactsAction(ctx)
    expect(save).not.toHaveBeenCalled()
    expect(notifyWarning).toHaveBeenCalledOnce()
    expect(view).toContain('确认已审核可编辑母版')
    expect(source).not.toContain('添加项目分组')
    expect(source).not.toContain('无组正文')
    expect(workEditor).toContain('删除分组（保留正文）')
    expect(source).toContain('模块上移')
    expect(source).toContain('模块下移')
  })

  it('group changes keep existing IDs and deletion preserves bodies as ungrouped', () => {
    const parent = {
      id: 'w',
      company: 'C',
      position: '',
      time: '',
      groups: [{ id: 'g', title: '职责', source: { kind: 'md' as const, locator: 'file:sha256:test' } }],
      content: [
        { id: 'a', text: '原文A', group_id: 'g', source: { kind: 'md' as const, locator: 'file:sha256:test' } },
        { id: 'b', text: '原文B', source: { kind: 'md' as const, locator: 'file:sha256:test' } },
      ],
      source: { kind: 'md' as const, locator: 'file:sha256:test' },
    }
    orderGroups(parent)
    expect(parent.content.map(item => item.id)).toEqual(['b', 'a'])
    addWorkSubproject(parent, 'structural', () => 'new_group')
    expect(parent.groups.at(-1)?.id).toBe('new_group')
    removeGroupPreserveContent(parent, 'g')
    expect(parent.content.map(item => item.id)).toEqual(['b', 'a'])
    expect(parent.content.every(item => !item.group_id)).toBe(true)
  })

  it('work title kind survives the save request and project groups stay untyped', async () => {
    const facts = emptyFacts()
    const origin = { kind: 'manual' as const, locator: 'test-only' }
    facts.work_experiences = [
      {
        id: 'w',
        company: 'TEST ONLY',
        position: '',
        time: '',
        source: origin,
        content: [{ id: 'b', text: 'TEST ONLY body', source: origin, group_id: 'g' }],
        groups: [{ id: 'g', title: 'TEST ONLY business', source: origin }],
      },
    ]
    const group = facts.work_experiences[0].groups![0]
    expect(group.title_kind).toBeUndefined()
    expect(workEditor).toContain('v-model="group.title_kind" aria-label="工作分组标题类型"')
    expect(workEditor).toContain('<option :value="undefined">待确认（暂不在简历展示）</option>')
    expect(workEditor).toContain('<option value="structural">分类标签（仅归类，简历中隐藏）</option>')
    expect(workEditor).toContain('<option value="content">子项目标题（作为小标题印在简历中）</option>')
    expect(workEditor).toContain('class="group-kind-tip"')
    expect(workEditor).toContain('多仓发货工作台')
    for (const kind of ['content', 'structural', undefined] as const) {
      group.title_kind = kind
      orderGroups(facts.work_experiences[0])
      await saveFacts('previous', facts, candidateSelectionForFacts(facts), 'preview', [], [], true)
      const body = JSON.parse((vi.mocked(api).mock.calls.at(-1)![1] as RequestInit).body as string)
      const expected = JSON.parse(JSON.stringify(facts))
      expect(body.payload).toEqual(expected)
      expect(body.payload.work_experiences[0].groups[0].title_kind).toBe(kind)
      expect(body.review_confirmed).toBe(true)
      expect(body.expected_current_fact_version_id).toBe('previous')
      expect(body.payload.work_experiences[0].content[0]).toEqual(facts.work_experiences[0].content[0])
    }
    expect(source).not.toContain('group.title_kind')
  })

  it('moves top-level resume section order cleanly and omits section_order when restored to default', () => {
    const facts = emptyFacts()
    expect(effectiveSectionOrder(facts)).toEqual([
      'summary', 'skills', 'work_experiences', 'projects', 'education', 'certificates',
    ])
    expect(moveSectionOrder(facts, 0, -1)).toBe(false)
    expect(moveSectionOrder(facts, 3, -1)).toBe(true)
    expect(facts.section_order).toEqual([
      'summary', 'skills', 'projects', 'work_experiences', 'education', 'certificates',
    ])
    expect(moveSectionOrder(facts, 2, 1)).toBe(true)
    expect(facts.section_order).toBeUndefined()
  })

  it('shows tab save status and lightweight selection notice without jump button on CandidateProfileView', () => {
    expect(view).toContain(':label="`事实资料（${factId ? \'已保存\' : \'待保存\'}）`"')
    expect(view).toContain(':label="`求职偏好（${preferenceId ? \'已保存\' : \'待保存\'}）`"')
    expect(view).toContain(':label="`简历选择（${selectionReady ? \'已保存\' : \'待保存\'}）`"')
    expect(view).toContain('v-if="factId && !selectionReady"')
    expect(view).toContain('已完成事实资料，还需在「简历选择」页签确认显示数量并保存，才能在岗位看板生成定制简历。')
    expect(view).not.toContain('前往简历选择')
    expect(view).not.toContain("active = 'selection'")
  })
})
