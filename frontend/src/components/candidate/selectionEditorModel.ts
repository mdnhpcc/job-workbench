import {
  SELECTION_LIMITS,
  type CandidateFacts,
  type GroupSelection,
  type ParentSelection,
  type ProjectFact,
  type ResumeSelection,
  type TextFact,
  type WorkFact,
  type WorkGroup,
} from '../../types/candidate'

export interface WorkSubprojectBucket {
  group: WorkGroup
  items: TextFact[]
}

export interface PageEstimateSummary {
  minPages: number
  maxPages: number
  minExactPages: number
  maxExactPages: number
  fixedExceedsTarget: boolean
  maxExceedsTarget: boolean
  label: string
  warning: string
}

const LINES_PER_PAGE = 52
const CHARS_PER_LINE = 45
const BULLET_GAP = 0.17
const SECTION_HEADING_LINES = 2.2
const CJK_SOFT_WRAP_RE = /(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\r?\n(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffefA-Za-z0-9])/g

export const splitWorkContent = (
  work: WorkFact,
): { overviewItems: TextFact[]; subprojects: WorkSubprojectBucket[] } => {
  const contentGroups = (work.groups ?? []).filter(group => group.title_kind === 'content')
  const contentGroupIds = new Set(contentGroups.map(group => group.id))
  const overviewItems = work.content.filter(item => !item.group_id || !contentGroupIds.has(item.group_id))
  const subprojects = contentGroups.map(group => ({
    group,
    items: work.content.filter(item => item.group_id === group.id),
  }))
  return { overviewItems, subprojects }
}

export const findParentSelection = (list: ParentSelection[], id: string): ParentSelection | undefined =>
  list.find(item => item.id === id)

export const ensureSelectionDefaults = (facts: CandidateFacts, selection: ResumeSelection): void => {
  selection.target_pages ??= '2'
  selection.work_subproject_order_mode ??= 'chronological'
  selection.fixed_min_items ??= 3
  for (const work of facts.work_experiences) {
    const workSel = findParentSelection(selection.work_experiences, work.id)
    if (!workSel) continue
    const { overviewItems, subprojects } = splitWorkContent(work)
    if (!subprojects.length) continue
    workSel.group_selections ??= []
    for (const bucket of subprojects) {
      let gs = workSel.group_selections.find(item => item.id === bucket.group.id)
      if (!gs) {
        gs = {
          id: bucket.group.id,
          fixed: false,
          item_display_count: Math.min(bucket.items.length, SELECTION_LIMITS.workItems),
        }
        workSel.group_selections.push(gs)
      } else if (gs.item_display_count === undefined) {
        gs.item_display_count = Math.min(bucket.items.length, SELECTION_LIMITS.workItems)
      }
    }
    workSel.group_selections = workSel.group_selections.filter(item =>
      subprojects.some(bucket => bucket.group.id === item.id),
    )
    if (workSel.item_display_count === undefined) {
      workSel.item_display_count = Math.min(overviewItems.length, SELECTION_LIMITS.workItems)
    }
  }
}

export const effectiveProjectItemLimit = (
  selection: ResumeSelection,
  projectSel?: ParentSelection,
): number => projectSel?.item_display_count ?? selection.project_item_display_count

export const effectiveWorkOverviewLimit = (
  selection: ResumeSelection,
  workSel?: ParentSelection,
): number => workSel?.item_display_count ?? selection.work_item_display_count

export const effectiveWorkSubprojectLimit = (
  selection: ResumeSelection,
  workSel: ParentSelection | undefined,
  groupId: string,
): number => {
  const gs = workSel?.group_selections?.find(item => item.id === groupId)
  return gs?.item_display_count ?? selection.work_item_display_count
}

export const findGroupSelection = (
  workSel: ParentSelection | undefined,
  groupId: string,
): GroupSelection | undefined => workSel?.group_selections?.find(item => item.id === groupId)

export const isParentEnabled = (sel?: ParentSelection): boolean => !!sel && sel.enabled !== false

export const isGroupEnabled = (gs?: GroupSelection): boolean => !gs || gs.enabled !== false

export const isWorkSubprojectIncluded = (
  workSel: ParentSelection | undefined,
  work: WorkFact,
  groupId: string,
): boolean => {
  if (!isParentEnabled(workSel)) return false
  const gs = findGroupSelection(workSel, groupId)
  if (gs && gs.enabled === false) return false
  const groupItems = work.content.filter(item => item.group_id === groupId)
  if (!groupItems.length) {
    return !!gs && gs.item_display_count !== 0
  }
  const selectedIds = new Set([...workSel!.fixed_content_ids, ...workSel!.candidate_content_ids])
  return groupItems.some(item => selectedIds.has(item.id))
}

export const toggleParent = (
  list: ParentSelection[],
  parent: ProjectFact | WorkFact,
  included: boolean,
  selection?: ResumeSelection,
): void => {
  const idx = list.findIndex(item => item.id === parent.id)
  if (!included) {
    if (idx >= 0) list[idx].enabled = false
    return
  }
  if (idx >= 0) {
    list[idx].enabled = true
    return
  }
  if ('company' in parent) {
    const { overviewItems, subprojects } = splitWorkContent(parent)
    const entry: ParentSelection = {
      id: parent.id,
      fixed: false,
      candidate_content_ids: parent.content.map(child => child.id),
      fixed_content_ids: [],
    }
    if (subprojects.length) {
      entry.item_display_count = Math.min(overviewItems.length, SELECTION_LIMITS.workItems)
      entry.group_selections = subprojects.map(bucket => ({
        id: bucket.group.id,
        fixed: false,
        item_display_count: Math.min(bucket.items.length, SELECTION_LIMITS.workItems),
      }))
    } else if (selection) {
      entry.item_display_count = Math.min(parent.content.length, SELECTION_LIMITS.workItems)
    }
    list.push(entry)
  } else {
    list.push({
      id: parent.id,
      fixed: false,
      candidate_content_ids: parent.content.map(child => child.id),
      fixed_content_ids: [],
      item_display_count: Math.min(parent.content.length, SELECTION_LIMITS.projectItems),
    })
  }
}

export const toggleWorkSubproject = (
  selection: ResumeSelection,
  work: WorkFact,
  groupId: string,
  included: boolean,
): void => {
  if (included) {
    toggleParent(selection.work_experiences, work, true, selection)
  }
  const workSel = findParentSelection(selection.work_experiences, work.id)
  if (!workSel) return
  workSel.group_selections ??= []
  let gs = findGroupSelection(workSel, groupId)
  const groupItemIds = work.content.filter(item => item.group_id === groupId).map(item => item.id)
  if (!gs) {
    gs = { id: groupId, fixed: false, item_display_count: Math.min(groupItemIds.length, SELECTION_LIMITS.workItems) }
    workSel.group_selections.push(gs)
  }
  if (included) {
    gs.enabled = true
    const existing = new Set([...workSel.fixed_content_ids, ...workSel.candidate_content_ids])
    const hasRemembered = groupItemIds.some(id => existing.has(id))
    if (!hasRemembered) {
      for (const id of groupItemIds) {
        workSel.candidate_content_ids.push(id)
      }
      if ((gs.item_display_count ?? 0) === 0 && groupItemIds.length > 0) {
        gs.item_display_count = Math.min(groupItemIds.length, SELECTION_LIMITS.workItems)
      }
    }
  } else {
    gs.enabled = false
  }
}

export const toggleWorkSubprojectFixed = (
  selection: ResumeSelection,
  work: WorkFact,
  groupId: string,
  fixed: boolean,
): void => {
  if (fixed && !isWorkSubprojectIncluded(findParentSelection(selection.work_experiences, work.id), work, groupId)) {
    toggleWorkSubproject(selection, work, groupId, true)
  }
  const workSel = findParentSelection(selection.work_experiences, work.id)
  if (!workSel) return
  workSel.group_selections ??= []
  let gs = findGroupSelection(workSel, groupId)
  const groupItems = work.content.filter(item => item.group_id === groupId)
  if (!gs) {
    gs = { id: groupId, fixed, item_display_count: Math.min(groupItems.length, SELECTION_LIMITS.workItems) }
    workSel.group_selections.push(gs)
  } else {
    if (fixed) gs.enabled = true
    gs.fixed = fixed
  }
  if (fixed && (gs.item_display_count ?? 0) < 1 && groupItems.length > 0) {
    gs.item_display_count = 1
  }
}

export const toggleContent = (
  parent: ParentSelection,
  id: string,
  mode: 'candidate' | 'fixed',
  value: boolean,
): void => {
  const own = mode === 'fixed' ? parent.fixed_content_ids : parent.candidate_content_ids
  const other = mode === 'fixed' ? parent.candidate_content_ids : parent.fixed_content_ids
  const index = own.indexOf(id)
  if (value && index < 0) own.push(id)
  if (!value && index >= 0) own.splice(index, 1)
  if (value) {
    const otherIndex = other.indexOf(id)
    if (otherIndex >= 0) other.splice(otherIndex, 1)
  }
}

export const toggleSkill = (
  selection: ResumeSelection,
  id: string,
  mode: 'candidate' | 'fixed',
  value: boolean,
): void => {
  const own = mode === 'fixed' ? selection.fixed_skill_ids : selection.candidate_skill_ids
  const other = mode === 'fixed' ? selection.candidate_skill_ids : selection.fixed_skill_ids
  const ownIndex = own.indexOf(id)
  if (value && ownIndex < 0) own.push(id)
  if (!value && ownIndex >= 0) own.splice(ownIndex, 1)
  if (value) {
    const otherIndex = other.indexOf(id)
    if (otherIndex >= 0) other.splice(otherIndex, 1)
  }
}

export const estimateTextLines = (text: string, charsPerLine = CHARS_PER_LINE): number => {
  const clean = text.trim()
  if (!clean) return 0
  const normalized = clean.replace(CJK_SOFT_WRAP_RE, '')
  return normalized.split(/\r?\n/).reduce((sum, line) => {
    let visualWidth = 0
    for (let i = 0; i < line.length; i++) {
      visualWidth += line.charCodeAt(i) <= 0x7f ? 0.52 : 1.0
    }
    return sum + Math.max(1, Math.ceil(visualWidth / charsPerLine))
  }, 0)
}

const bulletLines = (text: string): number => estimateTextLines(text) + BULLET_GAP

export const estimatePageRange = (
  facts: CandidateFacts,
  selection: ResumeSelection,
): PageEstimateSummary => {
  // Header + contact extras + photo fit cleanly into a ~5.5 line top band.
  let minLines = 5.5
  let maxLines = 5.5

  if ((facts.summary?.length ?? 0) > 0) {
    const summaryLines = SECTION_HEADING_LINES + facts.summary!.reduce((sum, item) => sum + estimateTextLines(item.text), 0)
    minLines += summaryLines
    maxLines += summaryLines
  }
  if (facts.education.length > 0) {
    const eduLines = SECTION_HEADING_LINES + facts.education.length * 1.3
    minLines += eduLines
    maxLines += eduLines
  }
  if (facts.certificates.length > 0) {
    minLines += SECTION_HEADING_LINES + Math.ceil(facts.certificates.length / 3) * 1.4
    maxLines += SECTION_HEADING_LINES + Math.ceil(facts.certificates.length / 3) * 1.4
  }

  // Skills
  const fixedSkills = selection.fixed_skill_ids.length
  const totalSelectedSkills = fixedSkills + selection.candidate_skill_ids.length
  const skillCap = selection.skill_display_count
  const minSkillCount = Math.min(fixedSkills, skillCap)
  const maxSkillCount = Math.min(totalSelectedSkills, skillCap)
  const skillById = new Map(facts.skills.map(s => [s.id, s]))
  if (minSkillCount > 0) {
    minLines += SECTION_HEADING_LINES + selection.fixed_skill_ids.slice(0, minSkillCount).reduce(
      (sum, id) => sum + Math.max(1, estimateTextLines(skillById.get(id)?.text ?? '')) + BULLET_GAP,
      0,
    )
  }
  if (maxSkillCount > 0) {
    const allSkillIds = [...selection.fixed_skill_ids, ...selection.candidate_skill_ids].slice(0, maxSkillCount)
    maxLines += SECTION_HEADING_LINES + allSkillIds.reduce(
      (sum, id) => sum + Math.max(1, estimateTextLines(skillById.get(id)?.text ?? '')) + BULLET_GAP,
      0,
    )
  }

  // Work experiences
  let minWorkLines = 0
  let maxWorkLines = 0
  for (const work of facts.work_experiences) {
    const workSel = findParentSelection(selection.work_experiences, work.id)
    if (!isParentEnabled(workSel)) continue
    const { overviewItems, subprojects } = splitWorkContent(work)
    const fixedSet = new Set(workSel!.fixed_content_ids)
    const candSet = new Set(workSel!.candidate_content_ids)
    const ovLimit = effectiveWorkOverviewLimit(selection, workSel)

    const ovFixed = overviewItems.filter(item => fixedSet.has(item.id)).slice(0, ovLimit)
    const ovAll = overviewItems.filter(item => fixedSet.has(item.id) || candSet.has(item.id)).slice(0, ovLimit)

    let workMin = 0
    let workMax = 0
    if (workSel!.fixed) {
      workMin += 1.8 + ovFixed.reduce((s, item) => s + bulletLines(item.text), 0)
    }

    let anyMaxInWork = workSel!.fixed || ovAll.length > 0
    workMax += ovAll.reduce((s, item) => s + bulletLines(item.text), 0)

    for (const sp of subprojects) {
      const gs = findGroupSelection(workSel, sp.group.id)
      if (!isGroupEnabled(gs)) continue
      const gLimit = effectiveWorkSubprojectLimit(selection, workSel, sp.group.id)
      const gFixed = sp.items.filter(item => fixedSet.has(item.id)).slice(0, gLimit)
      const gCand = sp.items.filter(item => candSet.has(item.id))
      const gAll = [...gFixed, ...gCand].slice(0, gLimit)
      const spHead = 1.4 + (sp.group.tech_stack ? 1.1 : 0)
      const spCostMin = workSel!.fixed && gs?.fixed
        ? spHead + Math.max(gFixed.reduce((s, x) => s + bulletLines(x.text), 0), gAll.length ? bulletLines(gAll[0].text) : 0)
        : 0
      workMin += spCostMin

      if (gAll.length > 0) {
        anyMaxInWork = true
        workMax += spHead + gAll.reduce((s, x) => s + bulletLines(x.text), 0)
      }
    }
    if (anyMaxInWork) workMax += 1.8
    minWorkLines += workMin
    maxWorkLines += workMax
  }
  if (minWorkLines > 0) minLines += SECTION_HEADING_LINES + minWorkLines
  if (maxWorkLines > 0) maxLines += SECTION_HEADING_LINES + maxWorkLines

  // Independent projects
  const projectCosts: Array<{ fixed: boolean; minCost: number; maxCost: number }> = []
  for (const project of facts.projects) {
    const projSel = findParentSelection(selection.projects, project.id)
    if (!isParentEnabled(projSel)) continue
    const limit = effectiveProjectItemLimit(selection, projSel)
    const fixedSet = new Set(projSel!.fixed_content_ids)
    const candSet = new Set(projSel!.candidate_content_ids)
    const pFixed = project.content.filter(item => fixedSet.has(item.id)).slice(0, limit)
    const pAll = [...pFixed, ...project.content.filter(item => candSet.has(item.id))].slice(0, limit)
    const headCost = 1.6 + (project.tech_stack ? 1.1 : 0)
    const minCost = projSel!.fixed ? headCost + pFixed.reduce((s, x) => s + bulletLines(x.text), 0) : 0
    const maxCost = headCost + pAll.reduce((s, x) => s + bulletLines(x.text), 0)
    projectCosts.push({ fixed: projSel!.fixed, minCost, maxCost })
  }
  const fixedProj = projectCosts.filter(p => p.fixed)
  const candProj = projectCosts.filter(p => !p.fixed).sort((a, b) => b.maxCost - a.maxCost)
  const maxProjCount = selection.project_display_count
  const pickedForMax = [...fixedProj, ...candProj].slice(0, maxProjCount)
  if (fixedProj.length > 0 && maxProjCount > 0) {
    minLines += SECTION_HEADING_LINES + fixedProj.slice(0, maxProjCount).reduce((s, p) => s + p.minCost, 0)
  }
  if (pickedForMax.length > 0) {
    maxLines += SECTION_HEADING_LINES + pickedForMax.reduce((s, p) => s + p.maxCost, 0)
  }

  const minRaw = minLines / LINES_PER_PAGE
  const maxRaw = Math.max(minRaw, maxLines / LINES_PER_PAGE)
  const minExactPages = Number(minRaw.toFixed(1))
  const maxExactPages = Number(maxRaw.toFixed(1))
  const minPages = Math.max(1, Math.ceil(minExactPages - 1e-6))
  const maxPages = Math.max(minPages, Math.ceil(maxExactPages - 1e-6))

  const target = selection.target_pages ?? '2'
  const targetNum = target === '1' ? 1 : target === '2' ? 2 : null
  const fixedExceedsTarget = targetNum !== null && minExactPages > targetNum + 0.05
  const maxExceedsTarget = targetNum !== null && maxExactPages > targetNum + 0.1

  const label =
    minExactPages === maxExactPages
      ? `预计约 ${minExactPages} 页（第 ${minPages} 页内，按本工作台默认版面估算）`
      : `仅固定公司/项目与固定要点约 ${minExactPages} 页（第 ${minPages} 页内） ~ 全部勾选满配约 ${maxExactPages} 页（预计 ${maxPages} 页，按本工作台默认版面估算）`
  let warning = ''
  if (fixedExceedsTarget) {
    warning = `仅固定/必选内容预计就需要约 ${minExactPages} 页，已超出当前目标（${targetNum} 页）；建议取消部分固定项或减少必选条数。`
  } else if (maxExceedsTarget) {
    warning = `若全部满配选中预计约 ${maxExactPages} 页，可能超出目标（${targetNum} 页）；生成时将优先精选最相关条目，并在需要时自动轻度收紧版面。`
  }

  return {
    minPages,
    maxPages,
    minExactPages,
    maxExactPages,
    fixedExceedsTarget,
    maxExceedsTarget,
    label,
    warning,
  }
}
