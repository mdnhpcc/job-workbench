import { ApiError, type ValidationIssue } from '../../api/client'
import {
  type CandidateFacts,
  type CurrentProfile,
  type ImportPreview,
  type ImportResolution,
  type JobPreferences,
  type ResumeSelection,
  type Versioned,
  emptyFacts,
  emptyPreferences,
  emptySelection,
} from '../../types/candidate'
import { prunePresentation } from './keywordBoldModel'

export interface RefBox<T> {
  value: T
}

export interface RequestTracker {
  current: number
}

export const cloneProfileValue = <T>(value: T): T =>
  JSON.parse(JSON.stringify(value)) as T

export interface LoadProfileContext {
  tracker: RequestTracker
  saving: RefBox<boolean>
  photoReading: RefBox<boolean>
  loading: RefBox<boolean>
  pendingPreview: RefBox<ImportPreview | null>
  factSaveError: RefBox<string>
  factSaveIssues: RefBox<ValidationIssue[]>
  reviewConfirmed: RefBox<boolean>
  handledSources: RefBox<string[]>
  resolutions: RefBox<ImportResolution[]>
  facts: RefBox<CandidateFacts>
  preferences: RefBox<JobPreferences>
  selection: RefBox<ResumeSelection>
  factId: RefBox<string | null>
  preferenceId: RefBox<string | null>
  selectionId: RefBox<string | null>
  getCurrentProfile: () => Promise<CurrentProfile>
  notifyError: (message: string) => void
}

export async function loadProfileAction(ctx: LoadProfileContext): Promise<void> {
  if (ctx.saving.value || ctx.photoReading.value) return
  const ticket = ++ctx.tracker.current
  ctx.loading.value = true
  try {
    const current = await ctx.getCurrentProfile()
    if (ticket !== ctx.tracker.current) return
    ctx.pendingPreview.value = null
    ctx.factSaveError.value = ''
    ctx.factSaveIssues.value = []
    ctx.reviewConfirmed.value = false
    ctx.handledSources.value = []
    ctx.resolutions.value = []
    ctx.facts.value = current.facts
      ? cloneProfileValue(current.facts.payload)
      : emptyFacts()
    ctx.preferences.value = current.preferences
      ? { ...emptyPreferences(), ...cloneProfileValue(current.preferences.payload) }
      : emptyPreferences()
    ctx.selection.value = current.selection
      ? cloneProfileValue(current.selection.payload)
      : emptySelection()
    ctx.factId.value = current.facts?.id ?? null
    ctx.preferenceId.value = current.preferences?.id ?? null
    ctx.selectionId.value = current.selection?.id ?? null
  } catch (e) {
    if (ticket === ctx.tracker.current) {
      ctx.notifyError(e instanceof Error ? e.message : '资料读取失败')
    }
  } finally {
    if (ticket === ctx.tracker.current) {
      ctx.loading.value = false
    }
  }
}

export interface PublishFactsContext {
  saving: RefBox<boolean>
  photoReading: RefBox<boolean>
  pendingPreview: RefBox<ImportPreview | null>
  reviewConfirmed: RefBox<boolean>
  unresolvedCount: RefBox<number>
  facts: RefBox<CandidateFacts>
  factId: RefBox<string | null>
  selectionId: RefBox<string | null>
  selection: RefBox<ResumeSelection>
  handledSources: RefBox<string[]>
  resolutions: RefBox<ImportResolution[]>
  factSaveError: RefBox<string>
  factSaveIssues: RefBox<ValidationIssue[]>
  saveFacts: (
    expected: string | null,
    payload: CandidateFacts,
    selection: ResumeSelection | null,
    preview: string | null,
    handledUnclassifiedSources: string[],
    unclassifiedResolutions: ImportResolution[],
    reviewConfirmed: boolean,
  ) => Promise<{ facts: Versioned<CandidateFacts>; selection: Versioned<ResumeSelection> }>
  notifyWarning: (message: string) => void
  notifySuccess: (message: string) => void
  notifyError: (message: string) => void
}

export async function publishFactsAction(ctx: PublishFactsContext): Promise<void> {
  if (ctx.saving.value || ctx.photoReading.value) return
  const preview = ctx.pendingPreview.value
  if (preview?.classification && preview.classification !== 'model-direct-v2') {
    ctx.notifyWarning('请先完成有效的全文模型提取，失败或未调用的预览不能发布')
    return
  }
  if (preview?.classification === 'model-direct-v2' && !ctx.reviewConfirmed.value) {
    ctx.notifyWarning('请对照原文审核母版，并明确勾选确认后保存')
    return
  }
  if (ctx.unresolvedCount.value > 0) {
    ctx.notifyWarning('仍有未分类文字，请明确处理后再保存。')
    return
  }
  prunePresentation(ctx.facts.value)
  ctx.factSaveError.value = ''
  ctx.factSaveIssues.value = []
  ctx.saving.value = true
  try {
    const saved = await ctx.saveFacts(
      ctx.factId.value,
      cloneProfileValue(ctx.facts.value),
      preview || !ctx.factId.value ? null : ctx.selection.value,
      preview?.preview_id ?? null,
      ctx.handledSources.value,
      ctx.resolutions.value,
      ctx.reviewConfirmed.value,
    )
    ctx.facts.value = cloneProfileValue(saved.facts.payload)
    ctx.factId.value = saved.facts.id
    ctx.selectionId.value = saved.selection.id
    ctx.selection.value = cloneProfileValue(saved.selection.payload)
    ctx.pendingPreview.value = null
    ctx.notifySuccess('事实资料与关联选择已原子保存')
  } catch (e) {
    ctx.factSaveError.value = e instanceof Error ? e.message : '保存失败'
    ctx.factSaveIssues.value = e instanceof ApiError ? e.issues : []
    ctx.notifyError(ctx.factSaveError.value)
  } finally {
    ctx.saving.value = false
  }
}

export interface PublishSelectionContext {
  factId: RefBox<string | null>
  selectionId: RefBox<string | null>
  selection: RefBox<ResumeSelection>
  selectionSaveError: RefBox<string>
  selectionSaveIssues: RefBox<ValidationIssue[]>
  saveSelection: (
    factId: string,
    expected: string | null,
    payload: ResumeSelection,
  ) => Promise<Versioned<ResumeSelection>>
  notifyWarning: (message: string) => void
  notifySuccess: (message: string) => void
  notifyError: (message: string) => void
}

export async function publishSelectionAction(ctx: PublishSelectionContext): Promise<void> {
  if (!ctx.factId.value) {
    ctx.notifyWarning('请先保存事实资料')
    return
  }
  ctx.selectionSaveError.value = ''
  ctx.selectionSaveIssues.value = []
  try {
    const saved = await ctx.saveSelection(
      ctx.factId.value,
      ctx.selectionId.value,
      ctx.selection.value,
    )
    ctx.selectionId.value = saved.id
    ctx.notifySuccess('简历选择已保存')
  } catch (e) {
    ctx.selectionSaveError.value = e instanceof Error ? e.message : '保存失败'
    ctx.selectionSaveIssues.value = e instanceof ApiError ? e.issues : []
    ctx.notifyError(ctx.selectionSaveError.value)
  }
}


export interface ResolveUnclassifiedContext {
  pendingPreview: RefBox<ImportPreview | null>
  handledSources: RefBox<string[]>
  resolutions: RefBox<ImportResolution[]>
  facts: RefBox<CandidateFacts>
  newId: (prefix: string) => string
  notifyWarning: (message: string) => void
}

export function resolveUnclassifiedAction(
  ctx: ResolveUnclassifiedContext,
  item: { text: string; source: string },
  action: 'map' | 'exclude',
  target: string,
  reason: string,
): void {
  if (!ctx.pendingPreview.value || ctx.handledSources.value.includes(item.source)) return
  if (action === 'exclude') {
    if (!reason.trim()) return
    ctx.resolutions.value.push({ source: item.source, action: 'exclude', reason })
    ctx.handledSources.value.push(item.source)
    return
  }
  const [kind, ...locator] = item.source.split(':')
  const entry = {
    id: ctx.newId('reviewed'),
    text: item.text,
    source: { kind: kind as 'md' | 'docx' | 'pdf', locator: locator.join(':') },
  }
  const sections = ['summary', 'education', 'certificates', 'skills'] as const
  if (sections.includes(target as (typeof sections)[number])) {
    const key = target as (typeof sections)[number]
    ctx.facts.value[key] ??= []
    if (ctx.facts.value[key]!.length >= (key === 'skills' ? 15 : 20)) {
      ctx.notifyWarning('目标栏目已达容量上限')
      return
    }
    ctx.facts.value[key]!.push(entry)
  } else {
    const [, parentId, groupId] = target.split('|')
    const parent = [...ctx.facts.value.projects, ...ctx.facts.value.work_experiences].find(
      value => value.id === parentId,
    )
    if (
      !parent ||
      parent.content.length >= ('name' in parent ? 10 : 20) ||
      (groupId && !parent.groups?.some(value => value.id === groupId))
    ) {
      ctx.notifyWarning('请选择有效经历与分组，并核对容量')
      return
    }
    if (groupId) {
      Object.assign(entry, { group_id: groupId })
    }
    const last = groupId
      ? parent.content.map(value => value.group_id).lastIndexOf(groupId)
      : parent.content.map(value => value.group_id).lastIndexOf(undefined)
    const rank = parent.groups?.findIndex(value => value.id === groupId) ?? -1
    const firstLater = parent.content.findIndex(
      value => (parent.groups?.findIndex(group => group.id === value.group_id) ?? -1) > rank,
    )
    const insertAt = last >= 0 ? last + 1 : firstLater >= 0 ? firstLater : parent.content.length
    parent.content.splice(insertAt, 0, entry)
  }
  ctx.resolutions.value.push({ source: item.source, action: 'mapped', target_id: entry.id })
  ctx.handledSources.value.push(item.source)
}
