import { describe, expect, it } from 'vitest'
import { emptyFacts } from '../../types/candidate'
import type { MaterialRequest, ResumeVersion } from '../../types/materials'
import {
  activeLayoutForResume,
  canMoveProjectContent,
  canMoveWorkContent,
  cloneSourceOrder,
  countRemovedOrderItems,
  dragReorderItem,
  findOriginResumeVersion,
  findPreviousResumeVersion,
  hasSourceOrderChanges,
  LAYOUT_PRESETS,
  remainingFixedProjectCount,
  removeProject,
  removeProjectContentItem,
  removeSkillItem,
  removeWorkContentItem,
  removeWorkExperience,
  removeWorkSubproject,
  reorderSubprojectBlocks,
  sameGroup,
  workDisplayBlocks,
} from './materialPanelModel'

const src = { kind: 'manual' as const, locator: 'manual-editor' }

const sampleWorkFacts = () => {
  const facts = emptyFacts()
  facts.projects = [{
    id: 'p',
    name: '独立项目',
    role: '',
    time: '',
    source: src,
    groups: [{ id: 'resp', title: '职责', source: src }, { id: 'ach', title: '业绩', source: src }],
    content: [
      { id: 'tech', text: '技术栈：Python', source: src },
      { id: 'a', text: '职责1', group_id: 'resp', source: src },
      { id: 'b', text: '职责2', group_id: 'resp', source: src },
      { id: 'c', text: '业绩1', group_id: 'ach', source: src },
    ],
  }]
  facts.work_experiences = [{
    id: 'w1',
    company: '星辰研究院',
    position: '后端工程师',
    time: '2024 - 2026',
    source: src,
    groups: [
      { id: 'g1', title: '子项目甲', title_kind: 'content', time: '2025', source: src },
      { id: 'g2', title: '子项目乙', title_kind: 'content', time: '2024', source: src },
    ],
    content: [
      { id: 'ov', text: '整体负责', source: src },
      { id: 'a1', text: '甲一', group_id: 'g1', source: src },
      { id: 'a2', text: '甲二', group_id: 'g1', source: src },
      { id: 'b1', text: '乙一', group_id: 'g2', source: src },
    ],
  }]
  facts.skills = [
    { id: 's1', text: 'Python', source: src },
    { id: 's2', text: 'SQLite', source: src },
  ]
  return facts
}

describe('materialPanelModel layout sync and drag reorder', () => {
  it('enforces group boundaries and fixed tech-stack anchors on both button moves and mouse drag', () => {
    const facts = sampleWorkFacts()
    const order = {
      project_ids: ['p'],
      project_content_ids: { p: ['tech', 'a', 'b', 'c'] },
      skill_ids: ['s1', 's2'],
      work_content_ids: { w1: ['ov', 'a1', 'a2', 'b1'] },
    }
    const fixedTech = { p: ['tech'] }

    expect(sameGroup(facts, 'projects', 'p', 'a', 'b')).toBe(true)
    expect(sameGroup(facts, 'projects', 'p', 'b', 'c')).toBe(false)
    expect(canMoveProjectContent(facts, order, fixedTech, 'p', 0, 1)).toBe(false)
    expect(canMoveProjectContent(facts, order, fixedTech, 'p', 1, -1)).toBe(false)
    expect(canMoveProjectContent(facts, order, fixedTech, 'p', 2, 1)).toBe(false)

    // Dragging onto fixed stack or across groups must fail without mutation
    expect(dragReorderItem(facts, 'projects', 'p', order.project_content_ids.p, fixedTech, 1, 0)).toBe(false)
    expect(dragReorderItem(facts, 'projects', 'p', order.project_content_ids.p, fixedTech, 1, 3)).toBe(false)
    // Valid intra-group drag succeeds
    expect(dragReorderItem(facts, 'projects', 'p', order.project_content_ids.p, fixedTech, 2, 1)).toBe(true)
    expect(order.project_content_ids.p).toEqual(['tech', 'b', 'a', 'c'])

    // Skills drag succeeds cleanly
    expect(dragReorderItem(facts, 'skills', '', order.skill_ids, fixedTech, 0, 1)).toBe(true)
    expect(order.skill_ids).toEqual(['s2', 's1'])

    // Work intra-group check rejects cross-subproject
    expect(canMoveWorkContent(facts, order, 'w1', 1, 1)).toBe(true)
    expect(canMoveWorkContent(facts, order, 'w1', 2, 1)).toBe(false)
  })

  it('builds work display blocks and moves whole subproject blocks only in relevance mode', () => {
    const facts = sampleWorkFacts()
    const workContentIds = { w1: ['ov', 'a1', 'a2', 'b1'] }
    const blocks = workDisplayBlocks(facts, 'w1', workContentIds.w1)
    expect(blocks.map(b => [b.type, b.groupId, b.items.length])).toEqual([
      ['overview', null, 1],
      ['subproject', 'g1', 2],
      ['subproject', 'g2', 1],
    ])

    expect(reorderSubprojectBlocks(workContentIds, 'w1', blocks, 1, 2, 'chronological')).toBe(false)
    expect(reorderSubprojectBlocks(workContentIds, 'w1', blocks, 1, 0, 'relevance')).toBe(false)
    expect(reorderSubprojectBlocks(workContentIds, 'w1', blocks, 1, 2, 'relevance')).toBe(true)
    expect(workContentIds.w1).toEqual(['ov', 'b1', 'a1', 'a2'])
  })

  it('reads applied_layout from page_fit first so layout and reorder stay synchronized', () => {
    const compact = LAYOUT_PRESETS[1].layout
    const resume = {
      id: 'r1',
      request_id: 'req1',
      parent_version_id: null,
      content: {},
      artifact: {
        html: { bytes: 1, sha256: 'a' },
        pdf: { bytes: 1, sha256: 'b', page_count: 2, a4_points: [595, 842] },
        pages: [],
        page_fit: {
          status: 'auto_tightened',
          target_pages: '2',
          actual_pages: 2,
          last_page_fill_ratio: 0.72,
          auto_tightened: true,
          applied_layout: compact,
          message: '已自动轻度收紧',
        },
      },
      created_at: '',
    } satisfies ResumeVersion
    const material = { layout: { font_size_px: 12.6, line_height: 1.42, page_margin_mm: 14 } } as MaterialRequest
    expect(activeLayoutForResume(resume, material)).toEqual(compact)
  })

  it('supports manual per-item removal (auto-hiding empty project, keeping work header, adjusting fixed stack count) and change tracking', () => {
    const facts = sampleWorkFacts()
    const baseline = {
      project_ids: ['p'],
      project_content_ids: { p: ['tech', 'a', 'b'] },
      skill_ids: ['s1', 's2'],
      work_content_ids: { w1: ['ov', 'a1'] },
    }
    const order = {
      project_ids: [...baseline.project_ids],
      project_content_ids: { p: [...baseline.project_content_ids.p] },
      skill_ids: [...baseline.skill_ids],
      work_content_ids: { w1: [...baseline.work_content_ids.w1] },
    }
    const fixedTech = { p: ['tech'] }

    expect(hasSourceOrderChanges(baseline, order)).toBe(false)
    expect(countRemovedOrderItems(baseline, order)).toBe(0)

    // Remove fixed tech stack item -> remainingFixedProjectCount drops to 0 so 'a' & 'b' remain movable
    expect(removeProjectContentItem(order, 'p', 0)).toBe(true)
    expect(order.project_content_ids.p).toEqual(['a', 'b'])
    expect(remainingFixedProjectCount(order.project_content_ids.p, fixedTech.p)).toBe(0)
    expect(canMoveProjectContent(facts, order, fixedTech, 'p', 0, 1)).toBe(true)

    // Remove remaining project items -> project 'p' is auto-pruned from project_ids and project_content_ids
    expect(removeProjectContentItem(order, 'p', 0)).toBe(true)
    expect(removeProjectContentItem(order, 'p', 0)).toBe(true)
    expect(order.project_ids).toEqual([])
    expect(order.project_content_ids).toEqual({})

    // Remove all work bullets -> w1 key stays with [] so company header remains visible
    expect(removeWorkContentItem(order, 'w1', 0)).toBe(true)
    expect(removeWorkContentItem(order, 'w1', 0)).toBe(true)
    expect(order.work_content_ids).toEqual({ w1: [] })

    // Remove skill
    expect(removeSkillItem(order, 0)).toBe(true)
    expect(order.skill_ids).toEqual(['s2'])

    expect(hasSourceOrderChanges(baseline, order)).toBe(true)
    expect(countRemovedOrderItems(baseline, order)).toBe(6)
  })

  it('supports whole-block removal helpers and tracks empty work removal and lineage undo versions', () => {
    const facts = sampleWorkFacts()
    const base = {
      project_ids: ['p'],
      project_content_ids: { p: ['tech', 'a', 'b'] },
      skill_ids: ['s1', 's2'],
      work_content_ids: { w1: ['ov', 'a1', 'a2', 'b1'] },
    }
    const order = cloneSourceOrder(base)
    expect(order).not.toBe(base)
    expect(removeProject(order, 'p')).toBe(true)
    expect(order.project_ids).toEqual([])
    expect(order.project_content_ids).toEqual({})

    expect(removeWorkSubproject(order, facts, 'w1', 'g1')).toBe(true)
    expect(order.work_content_ids.w1).toEqual(['ov', 'b1'])
    expect(removeWorkSubproject(order, facts, 'w1', 'g1')).toBe(false)

    expect(removeWorkExperience(order, 'w1')).toBe(true)
    expect(order.work_content_ids).toEqual({})
    expect(hasSourceOrderChanges(base, order)).toBe(true)

    const emptyWorkBase = { project_ids: [], project_content_ids: {}, skill_ids: [], work_content_ids: { w1: [] } }
    const emptyWorkAfter = cloneSourceOrder(emptyWorkBase)
    expect(removeWorkExperience(emptyWorkAfter, 'w1')).toBe(true)
    expect(countRemovedOrderItems(emptyWorkBase, emptyWorkAfter)).toBe(1)
    expect(hasSourceOrderChanges(emptyWorkBase, emptyWorkAfter)).toBe(true)

    const mkRv = (id: string, parent: string | null) => ({
      id,
      request_id: `req_${id}`,
      parent_version_id: parent,
      content: {},
      artifact: {} as ResumeVersion['artifact'],
      created_at: '',
    })
    const v1 = mkRv('v1', null)
    const v2 = mkRv('v2', 'v1')
    const v3 = mkRv('v3', 'v2')
    const history = [
      { resume_versions: [v3] },
      { resume_versions: [v2] },
      { resume_versions: [v1] },
    ] as MaterialRequest[]
    expect(findPreviousResumeVersion(history, v3)?.id).toBe('v2')
    expect(findOriginResumeVersion(history, v3)?.id).toBe('v1')
    expect(findPreviousResumeVersion(history, v1)).toBeNull()
    expect(findOriginResumeVersion(history, v1)).toBeNull()

    // Cycle guard
    const c1 = mkRv('c1', 'c2')
    const c2 = mkRv('c2', 'c1')
    const cyclic = [{ resume_versions: [c1, c2] }] as MaterialRequest[]
    expect(findOriginResumeVersion(cyclic, c1)?.id).toBe('c2')
  })
})
