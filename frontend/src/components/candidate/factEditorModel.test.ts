import { describe, expect, it } from 'vitest'
import { emptyFacts, FACT_LIMITS } from '../../types/candidate'
import {
  addProject,
  addTextItem,
  addWork,
  addWorkSubproject,
  convertProjectToWorkSubproject,
  convertWorkSubprojectToProject,
  detectResumeMode,
  isDefaultHeaderField,
  moveArrayItem,
  moveContentWithinGroup,
  moveWorkSubproject,
  onBasicLabelChange,
  toggleHeaderField,
} from './factEditorModel'

const src = { kind: 'manual' as const, locator: 'manual-editor' }

describe('factEditorModel pure operations', () => {
  it('enforces unified capacity limits on additions', () => {
    const facts = emptyFacts()
    for (let i = 0; i < FACT_LIMITS.projects; i++) expect(addProject(facts, p => `${p}_${i}`).ok).toBe(true)
    expect(addProject(facts).ok).toBe(false)

    for (let i = 0; i < FACT_LIMITS.workExperiences; i++) expect(addWork(facts, p => `${p}_${i}`).ok).toBe(true)
    expect(addWork(facts).ok).toBe(false)

    for (let i = 0; i < FACT_LIMITS.workGroups; i++) expect(addWorkSubproject(facts.work_experiences[0], 'content', p => `${p}_${i}`).ok).toBe(true)
    expect(addWorkSubproject(facts.work_experiences[0]).ok).toBe(false)

    for (let i = 0; i < FACT_LIMITS.manualWorkItems; i++) {
      expect(addTextItem(facts.work_experiences[0].content, 'wi', FACT_LIMITS.manualWorkItems, undefined, p => `${p}_${i}`).ok).toBe(true)
    }
    expect(addTextItem(facts.work_experiences[0].content, 'wi', FACT_LIMITS.manualWorkItems).ok).toBe(false)
  })

  it('caps extra header fields at 4 while identifying default contact fields', () => {
    const facts = emptyFacts()
    facts.basic_info = [
      { id: 'n', label: '姓名', text: '测试人', source: src },
      { id: 'p', label: '手机', text: '13800000000', source: src },
      ...Array.from({ length: 5 }, (_, i) => ({ id: `x${i}`, label: `扩展${i}`, text: `值${i}`, source: src })),
    ]
    expect(isDefaultHeaderField(facts.basic_info[0], 0)).toBe(true)
    expect(isDefaultHeaderField(facts.basic_info[2], 2)).toBe(false)
    for (let i = 0; i < 4; i++) expect(toggleHeaderField(facts, `x${i}`, true).ok).toBe(true)
    const fifth = toggleHeaderField(facts, 'x4', true)
    expect(fifth.ok).toBe(false)
    expect(fifth.message).toContain('4')
    expect(toggleHeaderField(facts, 'x0', false).ok).toBe(true)
    expect(toggleHeaderField(facts, 'x4', true).ok).toBe(true)
    facts.basic_info[2].label = '手机'
    onBasicLabelChange(facts, 2)
    expect(facts.basic_info[2].show_in_header).toBeUndefined()
  })

  it('detects all 4 resume modes and empty state cleanly', () => {
    const facts = emptyFacts()
    expect(detectResumeMode(facts).code).toBe('empty')
    facts.projects.push({ id: 'p1', name: 'A', role: '', time: '', source: src, content: [] })
    expect(detectResumeMode(facts).code).toBe('project_only')
    facts.projects = []
    facts.work_experiences.push({ id: 'w1', company: 'C', position: '', time: '', source: src, content: [] })
    expect(detectResumeMode(facts).code).toBe('pure_work')
    facts.projects.push({ id: 'p1', name: 'A', role: '', time: '', source: src, content: [] })
    expect(detectResumeMode(facts).code).toBe('separated')
    facts.work_experiences[0].groups = [{ id: 'g1', title: '子项目', title_kind: 'content', source: src }]
    expect(detectResumeMode(facts).code).toBe('nested')
  })

  it('converts work subproject <-> independent project preserving ids, stack, time, presentation, and warns when work becomes empty', () => {
    const facts = emptyFacts()
    facts.work_experiences = [{
      id: 'w1',
      company: '测试研究院',
      position: '开发工程师',
      time: '2025.03 - 2026.07',
      source: src,
      groups: [{ id: 'g1', title: '子项目甲', title_kind: 'content', time: '2025.04 - 2025.08', tech_stack: 'Python、FastAPI', source: src }],
      content: [{ id: 'c1', text: '重点成果', group_id: 'g1', source: src }],
    }]
    const bound = { text_sha256: 'a'.repeat(64), runs: [{ start: 0, end: 4, font: 'MicrosoftYaHei-Bold' as const, color: '#222222' as const }] }
    facts.presentation = { c1: bound }

    const toProj = convertWorkSubprojectToProject(facts, 0, 'g1', p => `${p}_new`)
    expect(toProj.ok).toBe(true)
    expect(toProj.emptyWorkWarning).toBe(true)
    expect(facts.work_experiences[0].content).toHaveLength(0)
    expect(facts.projects[0]).toMatchObject({
      id: 'project_new',
      name: '子项目甲',
      role: '开发工程师',
      time: '2025.04 - 2025.08',
      tech_stack: 'Python、FastAPI',
    })
    expect(facts.projects[0].content[0]).toEqual({ id: 'c1', text: '重点成果', source: src })
    expect(facts.presentation?.c1).toEqual(bound)

    const backToWork = convertProjectToWorkSubproject(facts, 0, 0, p => `${p}_back`)
    expect(backToWork.ok).toBe(true)
    expect(facts.projects).toHaveLength(0)
    expect(facts.work_experiences[0].groups?.[0]).toMatchObject({
      id: 'group_back',
      title: '子项目甲',
      title_kind: 'content',
      time: '2025.04 - 2025.08',
      tech_stack: 'Python、FastAPI',
    })
    expect(facts.work_experiences[0].content[0]).toEqual({ id: 'c1', text: '重点成果', group_id: 'group_back', source: src })
    expect(facts.presentation?.c1).toEqual(bound)
  })

  it('reorders items strictly within groups and preserves group order when moving subprojects', () => {
    const facts = emptyFacts()
    facts.work_experiences = [{
      id: 'w1',
      company: 'C',
      position: '',
      time: '',
      source: src,
      groups: [
        { id: 'g1', title: '子一', title_kind: 'content', source: src },
        { id: 'g2', title: '子二', title_kind: 'content', source: src },
      ],
      content: [
        { id: 'u1', text: '无组1', source: src },
        { id: 'a1', text: '甲1', group_id: 'g1', source: src },
        { id: 'a2', text: '甲2', group_id: 'g1', source: src },
        { id: 'b1', text: '乙1', group_id: 'g2', source: src },
      ],
    }]
    const work = facts.work_experiences[0]
    expect(moveContentWithinGroup(work, 'a1', -1)).toBe(false)
    expect(moveContentWithinGroup(work, 'a1', 1)).toBe(true)
    expect(work.content.map(x => x.id)).toEqual(['u1', 'a2', 'a1', 'b1'])
    expect(moveWorkSubproject(work, 0, 1)).toBe(true)
    expect(work.groups?.map(g => g.id)).toEqual(['g2', 'g1'])
    expect(work.content.map(x => x.id)).toEqual(['u1', 'b1', 'a2', 'a1'])
    expect(moveArrayItem(work.groups!, 0, -1)).toBe(false)
  })
})
