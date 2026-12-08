import {
  DEFAULT_SECTION_ORDER,
  FACT_LIMITS,
  manualSource,
  newId,
  type CandidateFacts,
  type NamedFact,
  type ProjectFact,
  type ResumeSectionKey,
  type TextFact,
  type WorkFact,
  type WorkGroup,
} from '../../types/candidate'

export interface ActionOutcome {
  ok: boolean
  message?: string
  emptyWorkWarning?: boolean
}

export interface ResumeModeSummary {
  code: 'empty' | 'project_only' | 'pure_work' | 'nested' | 'separated'
  label: string
  description: string
}

const DEFAULT_CONTACT_LABELS = new Set([
  '姓名', '名字', 'name',
  '手机', '电话', '联系电话', 'phone',
  '邮箱', '电子邮箱', 'email',
  '微信', '微信号', 'wechat',
])

export const isDefaultHeaderField = (item: NamedFact, index: number): boolean => {
  const normalized = item.label.normalize('NFKC').trim().toLowerCase()
  if (DEFAULT_CONTACT_LABELS.has(normalized)) return true
  if (index === 0 && ['信息', '基本信息', '个人信息'].includes(normalized)) {
    return /^[^:@|\n\r]{1,40}$/.test(item.text.trim())
  }
  return false
}

export const headerExtraCount = (facts: CandidateFacts): number =>
  facts.basic_info.filter(item => item.show_in_header).length

export const toggleHeaderField = (facts: CandidateFacts, id: string, checked: boolean): ActionOutcome => {
  const target = facts.basic_info.find(item => item.id === id)
  if (!target) return { ok: false, message: '未找到对应字段' }
  if (checked && !target.show_in_header && headerExtraCount(facts) >= FACT_LIMITS.headerExtra) {
    return { ok: false, message: `基本信息中最多勾选 ${FACT_LIMITS.headerExtra} 项附加字段展示到简历抬头` }
  }
  if (checked) target.show_in_header = true
  else delete target.show_in_header
  return { ok: true }
}

export const onBasicLabelChange = (facts: CandidateFacts, index: number): void => {
  const item = facts.basic_info[index]
  if (item && isDefaultHeaderField(item, index)) {
    delete item.show_in_header
  }
}

export const detectResumeMode = (facts: CandidateFacts): ResumeModeSummary => {
  const hasWorks = facts.work_experiences.length > 0
  const hasProjects = facts.projects.length > 0
  if (!hasWorks && !hasProjects) {
    return {
      code: 'empty',
      label: '待补充经历',
      description: '尚未填写工作经历或项目经历；空白板块在预览与生成时会自动隐藏。',
    }
  }
  if (!hasWorks) {
    return {
      code: 'project_only',
      label: '纯项目经历（零工作）',
      description: '当前无工作经历，成品将自动隐藏工作板块，突出教育背景与项目实践。',
    }
  }
  if (!hasProjects) {
    return {
      code: 'pure_work',
      label: '纯工作经历式',
      description: '当前只维护工作经历、无独立项目经历，成品将自动隐藏“项目经历”板块。',
    }
  }
  const hasNestedSubprojects = facts.work_experiences.some(work =>
    (work.groups ?? []).some(group => group.title_kind === 'content' || !!group.tech_stack || !!group.time)
  )
  if (hasNestedSubprojects) {
    return {
      code: 'nested',
      label: '嵌套式',
      description: '工作经历下挂工作子项目，独立项目板块展示个人/开源/作品项目。',
    }
  }
  return {
    code: 'separated',
    label: '分离式',
    description: '工作经历概述任职与业绩，项目经历展开重点项目。',
  }
}

export const workBodyLimit = (): number => FACT_LIMITS.manualWorkItems

export const orderGroups = (parent: ProjectFact | WorkFact): void => {
  const rank = (id?: string) => (id ? (parent.groups ?? []).findIndex(group => group.id === id) + 1 : 0)
  parent.content.sort((a, b) => rank(a.group_id) - rank(b.group_id))
}

export const addTextItem = (
  list: TextFact[],
  prefix: string,
  limit: number,
  groupId?: string,
  idGen: (p: string) => string = newId,
): ActionOutcome => {
  if (list.length >= limit) {
    return { ok: false, message: `最多允许 ${limit} 条` }
  }
  const entry: TextFact = { id: idGen(prefix), text: '', source: manualSource() }
  if (groupId) {
    entry.group_id = groupId
    let insertAt = -1
    for (let i = 0; i < list.length; i++) {
      if (list[i].group_id === groupId) insertAt = i + 1
    }
    list.splice(insertAt >= 0 ? insertAt : list.length, 0, entry)
    return { ok: true }
  }
  const firstGroup = list.findIndex(item => item.group_id != null)
  list.splice(firstGroup < 0 ? list.length : firstGroup, 0, entry)
  return { ok: true }
}

export const addProject = (facts: CandidateFacts, idGen: (p: string) => string = newId): ActionOutcome => {
  if (facts.projects.length >= FACT_LIMITS.projects) {
    return { ok: false, message: `最多允许 ${FACT_LIMITS.projects} 个项目` }
  }
  facts.projects.push({
    id: idGen('project'),
    name: '',
    role: '',
    time: '',
    tech_stack: '',
    source: manualSource(),
    content: [],
  })
  return { ok: true }
}

export const addWork = (facts: CandidateFacts, idGen: (p: string) => string = newId): ActionOutcome => {
  if (facts.work_experiences.length >= FACT_LIMITS.workExperiences) {
    return { ok: false, message: `最多允许 ${FACT_LIMITS.workExperiences} 段工作经历` }
  }
  facts.work_experiences.push({
    id: idGen('work'),
    company: '',
    position: '',
    time: '',
    source: manualSource(),
    content: [],
  })
  return { ok: true }
}

export const addWorkSubproject = (
  work: WorkFact,
  titleKind: 'content' | 'structural' = 'content',
  idGen: (p: string) => string = newId,
): ActionOutcome => {
  work.groups ??= []
  if (work.groups.length >= FACT_LIMITS.workGroups) {
    return { ok: false, message: `每段工作经历最多允许 ${FACT_LIMITS.workGroups} 个子项目/分组` }
  }
  work.groups.push({
    id: idGen('group'),
    title: '',
    title_kind: titleKind,
    time: '',
    tech_stack: '',
    source: manualSource(),
  })
  return { ok: true }
}

export const removeGroupPreserveContent = (parent: ProjectFact | WorkFact, groupId: string): void => {
  parent.groups = parent.groups?.filter(group => group.id !== groupId)
  for (const item of parent.content) {
    if (item.group_id === groupId) delete item.group_id
  }
  orderGroups(parent)
}

export const moveArrayItem = <T>(list: T[], index: number, delta: -1 | 1): boolean => {
  const target = index + delta
  if (index < 0 || index >= list.length || target < 0 || target >= list.length) return false
  const [moved] = list.splice(index, 1)
  list.splice(target, 0, moved)
  return true
}

export const effectiveSectionOrder = (facts: CandidateFacts): ResumeSectionKey[] => {
  const raw = facts.section_order
  if (
    Array.isArray(raw)
    && raw.length === DEFAULT_SECTION_ORDER.length
    && new Set(raw).size === DEFAULT_SECTION_ORDER.length
    && raw.every(key => (DEFAULT_SECTION_ORDER as readonly string[]).includes(key))
  ) {
    return [...raw]
  }
  return [...DEFAULT_SECTION_ORDER]
}

export const moveSectionOrder = (
  facts: CandidateFacts,
  index: number,
  delta: -1 | 1,
): boolean => {
  const order = effectiveSectionOrder(facts)
  if (!moveArrayItem(order, index, delta)) return false
  const isDefault = order.length === DEFAULT_SECTION_ORDER.length
    && order.every((key, idx) => key === DEFAULT_SECTION_ORDER[idx])
  if (isDefault) delete facts.section_order
  else facts.section_order = order
  return true
}

export const moveWorkSubproject = (work: WorkFact, groupIndex: number, delta: -1 | 1): boolean => {
  if (!work.groups || !moveArrayItem(work.groups, groupIndex, delta)) return false
  orderGroups(work)
  return true
}

export const moveContentWithinGroup = (
  parent: ProjectFact | WorkFact,
  itemId: string,
  delta: -1 | 1,
): boolean => {
  const index = parent.content.findIndex(item => item.id === itemId)
  if (index < 0) return false
  const groupId = parent.content[index].group_id
  const siblingIndexes = parent.content
    .map((item, idx) => (item.group_id === groupId ? idx : -1))
    .filter(idx => idx >= 0)
  const pos = siblingIndexes.indexOf(index)
  const targetPos = pos + delta
  if (targetPos < 0 || targetPos >= siblingIndexes.length) return false
  const targetIndex = siblingIndexes[targetPos]
  const tmp = parent.content[index]
  parent.content[index] = parent.content[targetIndex]
  parent.content[targetIndex] = tmp
  return true
}

export const convertWorkSubprojectToProject = (
  facts: CandidateFacts,
  workIndex: number,
  groupId: string,
  idGen: (p: string) => string = newId,
): ActionOutcome => {
  const work = facts.work_experiences[workIndex]
  const group = work?.groups?.find(item => item.id === groupId)
  if (!work || !group) return { ok: false, message: '未找到对应工作子项目' }
  if (facts.projects.length >= FACT_LIMITS.projects) {
    return { ok: false, message: `独立项目已达 ${FACT_LIMITS.projects} 个上限，请精简后再转出` }
  }
  const items = work.content.filter(item => item.group_id === groupId)
  if (items.length > FACT_LIMITS.projectItems) {
    return { ok: false, message: `该子项目包含 ${items.length} 条正文，超过独立项目 ${FACT_LIMITS.projectItems} 条上限` }
  }
  const movedContent: TextFact[] = items.map(item => {
    const copy: TextFact = { id: item.id, text: item.text, source: { ...item.source } }
    return copy
  })
  const project: ProjectFact = {
    id: idGen('project'),
    name: group.title,
    role: work.position || '',
    time: group.time ?? '',
    tech_stack: group.tech_stack ?? '',
    source: { ...group.source },
    content: movedContent,
  }
  facts.projects.push(project)
  work.content = work.content.filter(item => item.group_id !== groupId)
  work.groups = work.groups?.filter(item => item.id !== groupId)
  orderGroups(work)
  const emptyWorkWarning = work.content.length === 0 && (work.groups?.length ?? 0) === 0
  return {
    ok: true,
    emptyWorkWarning,
    message: emptyWorkWarning
      ? '已转为独立项目；当前公司正文已为空，如需展示公司职责可顺手补充 1-2 条概述。'
      : '已转为独立项目，原文字与排版样式已完整保留。',
  }
}

export const convertProjectToWorkSubproject = (
  facts: CandidateFacts,
  projectIndex: number,
  targetWorkIndex: number,
  idGen: (p: string) => string = newId,
): ActionOutcome => {
  const project = facts.projects[projectIndex]
  const targetWork = facts.work_experiences[targetWorkIndex]
  if (!project || !targetWork) return { ok: false, message: '请选择有效的目标工作经历' }
  if ((project.groups?.length ?? 0) > 0) {
    return { ok: false, message: '包含多级子分组的独立项目暂不支持直接合并，请先整理子分组' }
  }
  targetWork.groups ??= []
  if (targetWork.groups.length >= FACT_LIMITS.workGroups) {
    return { ok: false, message: `目标工作经历子项目已达 ${FACT_LIMITS.workGroups} 个上限` }
  }
  const maxWorkItems = workBodyLimit()
  if (targetWork.content.length + project.content.length > maxWorkItems) {
    return { ok: false, message: `目标工作经历正文将达到 ${targetWork.content.length + project.content.length} 条，超过 ${maxWorkItems} 条上限` }
  }
  const group: WorkGroup = {
    id: idGen('group'),
    title: project.name || '未命名工作项目',
    title_kind: 'content',
    time: project.time || '',
    tech_stack: project.tech_stack || '',
    source: { ...project.source },
  }
  targetWork.groups.push(group)
  for (const item of project.content) {
    targetWork.content.push({
      id: item.id,
      text: item.text,
      source: { ...item.source },
      group_id: group.id,
    })
  }
  orderGroups(targetWork)
  facts.projects.splice(projectIndex, 1)
  return { ok: true, message: `已移入“${targetWork.company || '工作经历'}”，原文字与排版样式已保留。` }
}
