import type { SourceOrder } from '../../api/materials'
import type { CandidateFacts, ResumeSectionKey, WorkSubprojectOrderMode } from '../../types/candidate'
import { DEFAULT_SECTION_ORDER } from '../../types/candidate'
import type { MaterialConfig, MaterialLayout, MaterialRequest, ResumeVersion } from '../../types/materials'
import { materialErrorLabel } from '../../utils/labels'

export interface LayoutPreset {
  name: string
  layout: MaterialLayout
}

export const DEFAULT_LAYOUT: MaterialLayout = {
  font_size_px: 12.0,
  line_height: 1.42,
  page_margin_mm: 11,
}

export const LAYOUT_PRESETS: LayoutPreset[] = [
  { name: '标准', layout: { font_size_px: 12.0, line_height: 1.42, page_margin_mm: 11 } },
  { name: '紧凑', layout: { font_size_px: 12.0, line_height: 1.32, page_margin_mm: 11 } },
  { name: '舒展', layout: { font_size_px: 13.4, line_height: 1.52, page_margin_mm: 16 } },
]

export interface WorkDisplayBlock {
  type: 'overview' | 'subproject'
  groupId: string | null
  title: string
  time: string
  items: Array<{ id: string; index: number }>
}

export const activeLayoutForResume = (
  resume: ResumeVersion | null,
  material: MaterialRequest | null,
): MaterialLayout => {
  const applied = resume?.artifact?.page_fit?.applied_layout
  if (applied) return { ...applied }
  const req = material?.layout
  if (req && req.font_size_px != null && req.line_height != null && req.page_margin_mm != null) {
    return {
      font_size_px: req.font_size_px,
      line_height: req.line_height,
      page_margin_mm: req.page_margin_mm,
    }
  }
  return { ...DEFAULT_LAYOUT }
}

export const workSubprojectOrderMode = (material: MaterialRequest | null): WorkSubprojectOrderMode =>
  material?.frozen_input?.resume_selection?.work_subproject_order_mode ?? 'chronological'

const isValidSectionOrder = (value: unknown): value is ResumeSectionKey[] =>
  Array.isArray(value)
  && value.length === DEFAULT_SECTION_ORDER.length
  && new Set(value).size === DEFAULT_SECTION_ORDER.length
  && value.every(item => typeof item === 'string' && (DEFAULT_SECTION_ORDER as readonly string[]).includes(item))

export const selectedOrder = (
  content: Record<string, unknown>,
  fallbackSectionOrder?: ResumeSectionKey[],
): SourceOrder | null => {
  if (content.template_flow !== 'general-v1') return null
  const projects = content.projects as { id: string; content: { id: string }[] }[]
  const works = content.work_experiences as { id: string; content: { id: string }[] }[]
  const skills = content.skills as { id: string }[]
  const order: SourceOrder = {
    project_ids: projects.map(x => x.id),
    project_content_ids: Object.fromEntries(projects.map(x => [x.id, x.content.map(y => y.id)])),
    skill_ids: skills.map(x => x.id),
    work_content_ids: Object.fromEntries(works.map(x => [x.id, x.content.map(y => y.id)])),
  }
  if (isValidSectionOrder(content.section_order)) {
    order.section_order = [...content.section_order]
  } else if (fallbackSectionOrder && isValidSectionOrder(fallbackSectionOrder)) {
    order.section_order = [...fallbackSectionOrder]
  }
  return order
}

export const sameGroup = (
  facts: CandidateFacts | undefined,
  section: 'projects' | 'work_experiences',
  parentId: string,
  leftId: string | undefined,
  rightId: string | undefined,
): boolean => {
  const source = facts?.[section].find(value => value.id === parentId)
  if (!source?.groups?.length) return true
  const leftGroup = source.content.find(value => value.id === leftId)?.group_id
  const rightGroup = source.content.find(value => value.id === rightId)?.group_id
  return leftGroup === rightGroup
}

export const moveArrayItem = (values: string[], index: number, delta: number): boolean => {
  const target = index + delta
  if (index < 0 || index >= values.length || target < 0 || target >= values.length) return false
  const [moved] = values.splice(index, 1)
  if (moved !== undefined) values.splice(target, 0, moved)
  return true
}

export const remainingFixedProjectCount = (
  values: readonly string[] | undefined,
  fixedIds: readonly string[] | undefined,
): number => {
  if (!values?.length || !fixedIds?.length) return 0
  const fixedSet = new Set(fixedIds)
  return values.filter(id => fixedSet.has(id)).length
}

export const canMoveProjectContent = (
  facts: CandidateFacts | undefined,
  sourceOrder: SourceOrder | null,
  fixedProjectContentIds: Record<string, string[]>,
  parentId: string,
  index: number,
  delta: number,
): boolean => {
  const values = sourceOrder?.project_content_ids[parentId]
  const count = remainingFixedProjectCount(values, fixedProjectContentIds[parentId])
  return (
    !!values
    && index >= count
    && index + delta >= count
    && index + delta < values.length
    && sameGroup(facts, 'projects', parentId, values[index], values[index + delta])
  )
}

export const canMoveWorkContent = (
  facts: CandidateFacts | undefined,
  sourceOrder: SourceOrder | null,
  parentId: string,
  index: number,
  delta: number,
): boolean => {
  const values = sourceOrder?.work_content_ids[parentId]
  return (
    !!values
    && index + delta >= 0
    && index + delta < values.length
    && sameGroup(facts, 'work_experiences', parentId, values[index], values[index + delta])
  )
}

export const canDragItemTo = (
  facts: CandidateFacts | undefined,
  section: 'skills' | 'projects' | 'work_experiences',
  parentId: string,
  values: string[],
  fixedProjectContentIds: Record<string, string[]>,
  fromIndex: number,
  toIndex: number,
): boolean => {
  if (fromIndex === toIndex || fromIndex < 0 || toIndex < 0 || fromIndex >= values.length || toIndex >= values.length) {
    return false
  }
  if (section === 'skills') return true
  if (section === 'projects') {
    const fixedCount = remainingFixedProjectCount(values, fixedProjectContentIds[parentId])
    if (fromIndex < fixedCount || toIndex < fixedCount) return false
  }
  return sameGroup(facts, section, parentId, values[fromIndex], values[toIndex])
}

export const dragReorderItem = (
  facts: CandidateFacts | undefined,
  section: 'skills' | 'projects' | 'work_experiences',
  parentId: string,
  values: string[],
  fixedProjectContentIds: Record<string, string[]>,
  fromIndex: number,
  toIndex: number,
): boolean => {
  if (!canDragItemTo(facts, section, parentId, values, fixedProjectContentIds, fromIndex, toIndex)) {
    return false
  }
  const [moved] = values.splice(fromIndex, 1)
  if (moved !== undefined) values.splice(toIndex, 0, moved)
  return true
}

export const workDisplayBlocks = (
  facts: CandidateFacts | undefined,
  workId: string,
  selectedIds: string[],
): WorkDisplayBlock[] => {
  const work = facts?.work_experiences.find(item => item.id === workId)
  const contentGroups = new Map(
    (work?.groups ?? [])
      .filter(group => group.title_kind === 'content')
      .map(group => [group.id, group]),
  )
  const groupByChild = new Map(work?.content.map(item => [item.id, item.group_id]) ?? [])

  const blocks: WorkDisplayBlock[] = []
  selectedIds.forEach((id, index) => {
    const gid = groupByChild.get(id)
    const contentGroup = gid ? contentGroups.get(gid) : undefined
    const blockType: 'overview' | 'subproject' = contentGroup ? 'subproject' : 'overview'
    const blockGid = contentGroup ? contentGroup.id : null
    const prev = blocks.at(-1)
    if (prev && prev.type === blockType && prev.groupId === blockGid) {
      prev.items.push({ id, index })
    } else {
      blocks.push({
        type: blockType,
        groupId: blockGid,
        title: contentGroup ? contentGroup.title : '公司概览／职责要点',
        time: contentGroup?.time ?? '',
        items: [{ id, index }],
      })
    }
  })
  return blocks
}

export const canReorderSubprojectBlocks = (
  blocks: WorkDisplayBlock[],
  fromBlockIndex: number,
  toBlockIndex: number,
  mode: WorkSubprojectOrderMode,
): boolean => {
  if (mode !== 'relevance') return false
  if (fromBlockIndex === toBlockIndex) return false
  const fromBlock = blocks[fromBlockIndex]
  const toBlock = blocks[toBlockIndex]
  return !!fromBlock && !!toBlock && fromBlock.type === 'subproject' && toBlock.type === 'subproject'
}

export const reorderSubprojectBlocks = (
  workContentIds: Record<string, string[]>,
  workId: string,
  blocks: WorkDisplayBlock[],
  fromBlockIndex: number,
  toBlockIndex: number,
  mode: WorkSubprojectOrderMode,
): boolean => {
  if (!canReorderSubprojectBlocks(blocks, fromBlockIndex, toBlockIndex, mode)) return false
  const nextBlocks = [...blocks]
  const [moved] = nextBlocks.splice(fromBlockIndex, 1)
  if (!moved) return false
  nextBlocks.splice(toBlockIndex, 0, moved)
  workContentIds[workId] = nextBlocks.flatMap(block => block.items.map(item => item.id))
  return true
}

export const resolveFactLabel = (facts: CandidateFacts | undefined, id: string): string => {
  if (!facts) return id
  for (const item of facts.skills) if (item.id === id) return item.text
  for (const project of facts.projects) {
    if (project.id === id) return project.name
    for (const item of project.content) if (item.id === id) return item.text
  }
  for (const work of facts.work_experiences) {
    if (work.id === id) return `${work.company} · ${work.position}`
    for (const item of work.content) if (item.id === id) return item.text
  }
  return id
}

export const resolveModelAvailable = (config: MaterialConfig | null): boolean =>
  config?.mode === 'fixture' || (config?.mode === 'production' && config.real_model_authorized === true)

export const resolveModeMessage = (config: MaterialConfig | null, configError: string): string => {
  if (config?.mode === 'fixture') return '本地虚构夹具模式，仅用于离线验证。系统不会发送或投递。'
  if (config?.mode === 'production') {
    return config.real_model_authorized
      ? '正式模型模式：按岗位与偏好生成材料；原稿简历仅排序，正文由程序保留。系统不会发送或投递。'
      : '正式模型尚未授权，暂不能调用。'
  }
  if (config?.mode === 'disabled') return '材料模型已禁用；已有材料仍可查看、人工编辑和本地排序。'
  return configError || '正在读取材料模型配置，暂不能调用。'
}

export const isLayoutPresetActive = (preset: LayoutPreset, layout: MaterialLayout): boolean =>
  Math.abs(preset.layout.font_size_px - layout.font_size_px) < 0.01
  && Math.abs(preset.layout.line_height - layout.line_height) < 0.005
  && preset.layout.page_margin_mm === layout.page_margin_mm

export const isLocalReflowActive = (requests: MaterialRequest[]): boolean => {
  const latest = requests[0]
  return !!latest && latest.mode === 'local_reflow' && ['pending', 'running'].includes(latest.status)
}

export const latestReflowFailureMessage = (requests: MaterialRequest[]): string => {
  const latest = requests[0]
  if (!latest || latest.mode !== 'local_reflow' || latest.status !== 'failed') return ''
  return materialErrorLabel(latest.error_code || 'LOCAL_REFLOW_FAILED')
}

export const cloneSourceOrder = (order: SourceOrder): SourceOrder => ({
  project_ids: [...order.project_ids],
  project_content_ids: Object.fromEntries(
    Object.entries(order.project_content_ids).map(([key, ids]) => [key, [...ids]]),
  ),
  skill_ids: [...order.skill_ids],
  work_content_ids: Object.fromEntries(
    Object.entries(order.work_content_ids).map(([key, ids]) => [key, [...ids]]),
  ),
  ...(order.section_order ? { section_order: [...order.section_order] } : {}),
})

export const removeProjectContentItem = (
  order: SourceOrder,
  projectId: string,
  index: number,
): boolean => {
  const items = order.project_content_ids[projectId]
  if (!items || index < 0 || index >= items.length) return false
  items.splice(index, 1)
  if (items.length === 0) {
    order.project_ids = order.project_ids.filter(id => id !== projectId)
    delete order.project_content_ids[projectId]
  }
  return true
}

export const removeProject = (order: SourceOrder, projectId: string): boolean => {
  const hadId = order.project_ids.includes(projectId)
  const hadContent = Object.prototype.hasOwnProperty.call(order.project_content_ids, projectId)
  if (!hadId && !hadContent) return false
  order.project_ids = order.project_ids.filter(id => id !== projectId)
  delete order.project_content_ids[projectId]
  return true
}

export const removeWorkContentItem = (
  order: SourceOrder,
  workId: string,
  index: number,
): boolean => {
  const items = order.work_content_ids[workId]
  if (!items || index < 0 || index >= items.length) return false
  items.splice(index, 1)
  return true
}

export const removeWorkSubproject = (
  order: SourceOrder,
  facts: CandidateFacts | undefined,
  workId: string,
  groupId: string,
): boolean => {
  const items = order.work_content_ids[workId]
  if (!items) return false
  const work = facts?.work_experiences.find(w => w.id === workId)
  const groupItemIds = new Set(
    (work?.content ?? []).filter(c => c.group_id === groupId).map(c => c.id),
  )
  if (!groupItemIds.size) return false
  const next = items.filter(id => !groupItemIds.has(id))
  if (next.length === items.length) return false
  order.work_content_ids[workId] = next
  return true
}

export const removeWorkExperience = (order: SourceOrder, workId: string): boolean => {
  if (!Object.prototype.hasOwnProperty.call(order.work_content_ids, workId)) return false
  delete order.work_content_ids[workId]
  return true
}

export const removeSkillItem = (order: SourceOrder, index: number): boolean => {
  if (index < 0 || index >= order.skill_ids.length) return false
  order.skill_ids.splice(index, 1)
  return true
}

const totalOrderItems = (order: SourceOrder): number => {
  const projItems = Object.values(order.project_content_ids).reduce((sum, items) => sum + items.length, 0)
  const workItems = Object.values(order.work_content_ids).reduce((sum, items) => sum + items.length, 0)
  return projItems + workItems + order.skill_ids.length
}

export const countRemovedOrderItems = (
  baseline: SourceOrder | null,
  current: SourceOrder | null,
): number => {
  if (!baseline || !current) return 0
  let removedEmptyWorks = 0
  for (const [wid, items] of Object.entries(baseline.work_content_ids)) {
    if (items.length === 0 && !Object.prototype.hasOwnProperty.call(current.work_content_ids, wid)) {
      removedEmptyWorks += 1
    }
  }
  return Math.max(0, totalOrderItems(baseline) - totalOrderItems(current)) + removedEmptyWorks
}

const buildResumeIndex = (history: MaterialRequest[]): Map<string, ResumeVersion> => {
  const map = new Map<string, ResumeVersion>()
  for (const req of history) {
    for (const rv of req.resume_versions ?? []) {
      map.set(rv.id, rv)
    }
  }
  return map
}

export const findPreviousResumeVersion = (
  history: MaterialRequest[],
  currentResume: ResumeVersion | null,
): ResumeVersion | null => {
  if (!currentResume?.parent_version_id) return null
  return buildResumeIndex(history).get(currentResume.parent_version_id) ?? null
}

export const findOriginResumeVersion = (
  history: MaterialRequest[],
  currentResume: ResumeVersion | null,
): ResumeVersion | null => {
  if (!currentResume) return null
  const index = buildResumeIndex(history)
  const visited = new Set<string>([currentResume.id])
  let origin: ResumeVersion | null = null
  let parentId = currentResume.parent_version_id
  while (parentId && !visited.has(parentId)) {
    visited.add(parentId)
    const parent = index.get(parentId)
    if (!parent) break
    origin = parent
    parentId = parent.parent_version_id
  }
  return origin
}

const arraysEqual = (a: readonly string[] | undefined, b: readonly string[] | undefined): boolean => {
  if (!a && !b) return true
  if (!a || !b || a.length !== b.length) return false
  return a.every((val, idx) => val === b[idx])
}

const recordArraysEqual = (
  a: Record<string, string[]>,
  b: Record<string, string[]>,
): boolean => {
  const aKeys = Object.keys(a)
  const bKeys = Object.keys(b)
  if (aKeys.length !== bKeys.length) return false
  return aKeys.every(key => Object.prototype.hasOwnProperty.call(b, key) && arraysEqual(a[key], b[key]))
}

export const hasSourceOrderChanges = (
  baseline: SourceOrder | null,
  current: SourceOrder | null,
): boolean => {
  if (!baseline || !current) return false
  return !(
    arraysEqual(baseline.section_order, current.section_order)
    && arraysEqual(baseline.project_ids, current.project_ids)
    && arraysEqual(baseline.skill_ids, current.skill_ids)
    && recordArraysEqual(baseline.project_content_ids, current.project_content_ids)
    && recordArraysEqual(baseline.work_content_ids, current.work_content_ids)
  )
}
