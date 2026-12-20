import { describe, expect, it } from 'vitest'
import { candidateSelectionForFacts, emptyFacts, emptySelection } from '../../types/candidate'
import {
  effectiveProjectItemLimit,
  effectiveWorkSubprojectLimit,
  ensureSelectionDefaults,
  estimatePageRange,
  estimateTextLines,
  findGroupSelection,
  isWorkSubprojectIncluded,
  splitWorkContent,
  toggleParent,
  toggleWorkSubproject,
  toggleWorkSubprojectFixed,
} from './selectionEditorModel'

const src = { kind: 'manual' as const, locator: 'manual-editor' }

const sampleMultiSubprojectFacts = () => {
  const facts = emptyFacts()
  facts.basic_info = [{ id: 'b1', label: '姓名', text: '测试人', source: src }]
  facts.work_experiences = [{
    id: 'w1',
    company: '星辰研究院',
    position: '资深后端工程师',
    time: '2024.01 - 2026.06',
    source: src,
    groups: [
      { id: 'g_struct', title: '岗位概述标签', title_kind: 'structural', source: src },
      { id: 'g1', title: '高并发撮合子系统', title_kind: 'content', time: '2025.01 - 2026.06', tech_stack: 'Go / Redis', source: src },
      { id: 'g2', title: '风控规则引擎升级', title_kind: 'content', time: '2024.02 - 2024.12', tech_stack: 'Python / PostgreSQL', source: src },
    ],
    content: [
      { id: 'w1_ov', text: '负责整体技术方案评审与架构治理', source: src },
      { id: 'w1_g1_1', text: '设计低延迟撮合链路', group_id: 'g1', source: src },
      { id: 'w1_g1_2', text: '将核心接口 P99 延迟从 80ms 降至 18ms', group_id: 'g1', source: src },
      { id: 'w1_g2_1', text: '重构规则引擎并上线灰度发布能力', group_id: 'g2', source: src },
    ],
  }]
  facts.projects = [{
    id: 'p1',
    name: '智能求职工作台',
    role: '独立开发者',
    time: '2025.08 - 至今',
    tech_stack: 'FastAPI / Vue3 / SQLite',
    source: src,
    content: [
      { id: 'p1_1', text: '实现离线简历排版与 A4 PDF 导出流水线', source: src },
      { id: 'p1_2', text: '实现基于事实证据约束的材料校验器', source: src },
    ],
  }]
  facts.skills = [{ id: 's1', text: 'Python / FastAPI', source: src }]
  return facts
}

describe('selectionEditorModel pure logic', () => {
  it('splits work content into overview bullets and content subproject cards cleanly', () => {
    const facts = sampleMultiSubprojectFacts()
    const { overviewItems, subprojects } = splitWorkContent(facts.work_experiences[0])
    expect(overviewItems.map(x => x.id)).toEqual(['w1_ov'])
    expect(subprojects.map(x => x.group.id)).toEqual(['g1', 'g2'])
    expect(subprojects[0].items.map(x => x.id)).toEqual(['w1_g1_1', 'w1_g1_2'])
  })

  it('initializes per-subproject limits and handles subproject include and fixed toggles cleanly', () => {
    const facts = sampleMultiSubprojectFacts()
    const selection = emptySelection()
    selection.work_experiences = [{
      id: 'w1',
      fixed: true,
      candidate_content_ids: ['w1_ov', 'w1_g1_1', 'w1_g1_2', 'w1_g2_1'],
      fixed_content_ids: [],
    }]
    selection.projects = [{
      id: 'p1',
      fixed: false,
      candidate_content_ids: ['p1_1', 'p1_2'],
      fixed_content_ids: [],
      item_display_count: 2,
    }]

    ensureSelectionDefaults(facts, selection)
    expect(selection.target_pages).toBe('2')
    expect(selection.work_subproject_order_mode).toBe('chronological')
    expect(effectiveWorkSubprojectLimit(selection, selection.work_experiences[0], 'g1')).toBe(2)
    expect(effectiveProjectItemLimit(selection, selection.projects[0])).toBe(2)

    // Exclude g2 -> disables g2 while preserving g2 bullets, fixed state, and limit
    toggleWorkSubproject(selection, facts.work_experiences[0], 'g2', false)
    expect(isWorkSubprojectIncluded(selection.work_experiences[0], facts.work_experiences[0], 'g2')).toBe(false)
    expect(findGroupSelection(selection.work_experiences[0], 'g2')?.enabled).toBe(false)
    expect(selection.work_experiences[0].candidate_content_ids).toEqual(['w1_ov', 'w1_g1_1', 'w1_g1_2', 'w1_g2_1'])

    // Fix g2 -> re-enables g2 and sets group_selection.fixed = true
    toggleWorkSubprojectFixed(selection, facts.work_experiences[0], 'g2', true)
    expect(isWorkSubprojectIncluded(selection.work_experiences[0], facts.work_experiences[0], 'g2')).toBe(true)
    expect(findGroupSelection(selection.work_experiences[0], 'g2')?.enabled).toBe(true)
    expect(findGroupSelection(selection.work_experiences[0], 'g2')?.fixed).toBe(true)
  })

  it('computes 0-token page range estimates and flags when fixed items exceed 1-page target', () => {
    const facts = sampleMultiSubprojectFacts()
    // Add long fixed bullets to push fixed estimate past 1 page under calibrated 52 lines/page
    for (let i = 0; i < 8; i++) {
      facts.projects[0].content.push({
        id: `p1_extra_${i}`,
        text: '长期负责大规模微服务集群架构设计、高可用容灾演练与核心性能优化落地，'.repeat(4),
        source: src,
      })
    }
    const selection = emptySelection()
    selection.target_pages = '1'
    selection.project_display_count = 1
    selection.project_item_display_count = 10
    selection.projects = [{
      id: 'p1',
      fixed: true,
      candidate_content_ids: [],
      fixed_content_ids: facts.projects[0].content.map(c => c.id),
      item_display_count: 10,
    }]
    selection.work_experiences = [{
      id: 'w1',
      fixed: true,
      candidate_content_ids: [],
      fixed_content_ids: facts.work_experiences[0].content.map(c => c.id),
      item_display_count: 4,
      group_selections: [
        { id: 'g1', fixed: true, item_display_count: 4 },
        { id: 'g2', fixed: true, item_display_count: 4 },
      ],
    }]

    const estimate = estimatePageRange(facts, selection)
    expect(estimate.minExactPages).toBeGreaterThan(1.0)
    expect(estimate.fixedExceedsTarget).toBe(true)
    expect(estimate.warning).toContain('超出当前目标')
  })

  it('strips CJK soft-wrap newlines and weighs ASCII at 0.52 visual width', () => {
    // 24 CJK chars wrapped across 3 lines by PDF extraction -> merges into 1 line under 45 chars/line
    expect(estimateTextLines('负责高并发\n微服务架构设计\n与核心链路压测落地')).toBe(1)
    // 50 ASCII chars * 0.52 = 26.0 <= 45 -> 1 line (not 2!)
    expect(estimateTextLines('Python / FastAPI / PostgreSQL / Docker / AsyncIO!!')).toBe(1)
    // 80 mixed ASCII/CJK exceeding 45 visual units wraps to 2 lines
    expect(
      estimateTextLines('构建高并发 Python/FastAPI 微服务网关，实现分布式限流熔断与全链路异步日志采集平台，支撑核心业务平稳运行。'),
    ).toBe(2)
  })

  it('matches default display counts to actual fact counts instead of fixed 3/4/7 caps', () => {
    const facts = emptyFacts()
    facts.skills = Array.from({ length: 10 }, (_, idx) => ({ id: `s_${idx}`, text: `技能 ${idx}`, source: src }))
    facts.projects = Array.from({ length: 5 }, (_, pIdx) => ({
      id: `p_${pIdx}`,
      name: `项目 ${pIdx}`,
      role: '',
      time: '',
      source: src,
      content: Array.from({ length: 6 }, (_, cIdx) => ({ id: `p_${pIdx}_${cIdx}`, text: `要点 ${cIdx}`, source: src })),
    }))
    facts.work_experiences = [{
      id: 'w_1',
      company: '公司A',
      position: '开发',
      time: '',
      source: src,
      groups: [{ id: 'g_1', title: '子项目A', title_kind: 'content', source: src }],
      content: [
        ...Array.from({ length: 5 }, (_, i) => ({ id: `ov_${i}`, text: `概览 ${i}`, source: src })),
        ...Array.from({ length: 7 }, (_, i) => ({ id: `g1_${i}`, text: `子项目要点 ${i}`, group_id: 'g_1', source: src })),
      ],
    }]

    const sel = candidateSelectionForFacts(facts)
    expect(sel.project_display_count).toBe(5)
    expect(sel.project_item_display_count).toBe(6)
    expect(sel.skill_display_count).toBe(10)
    expect(sel.work_item_display_count).toBe(7)
    expect(sel.projects[0].item_display_count).toBe(6)
    expect(sel.work_experiences[0].item_display_count).toBe(5)
    expect(sel.work_experiences[0].group_selections?.[0].item_display_count).toBe(7)

    const toggled = emptySelection()
    toggleParent(toggled.projects, facts.projects[0], true, toggled)
    toggleParent(toggled.work_experiences, facts.work_experiences[0], true, toggled)
    expect(toggled.projects[0].item_display_count).toBe(6)
    expect(toggled.work_experiences[0].item_display_count).toBe(5)
    expect(toggled.work_experiences[0].group_selections?.[0].item_display_count).toBe(7)
  })

  it('uses rounded exact pages for ceiling tolerance (2.02 -> 2 pages) and clarifies fixed vs full wording', () => {
    // 5.5 (header) + 2.2+1.3 (1 edu) + 2.2+1 (1 summary) + 2.2 (skills head) + 42 * 2.17 = 105.54 lines
    // 105.54 / 52 = 2.0296... -> maxExactPages = 2.0 -> maxPages MUST be 2 (not 3)!
    const facts = emptyFacts()
    facts.basic_info = [{ id: 'b1', label: '姓名', text: '测试人', source: src }]
    facts.summary = [{ id: 'sum_1', text: '专注后端研发', source: src }]
    facts.education = [{ id: 'e1', text: '本科', source: src }]
    facts.skills = Array.from({ length: 42 }, (_, i) => ({
      id: `s_${i}`,
      text: '负责高并发分布式后端服务架构设计、核心链路稳定性保障及数据库调优工作落地，持续提升系统吞吐能力',
      source: src,
    }))
    const selection = emptySelection()
    selection.target_pages = '2'
    selection.skill_display_count = 42
    selection.fixed_skill_ids = ['s_0']
    selection.candidate_skill_ids = facts.skills.slice(1).map(s => s.id)

    const estimate = estimatePageRange(facts, selection)
    expect(estimate.maxExactPages).toBe(2)
    expect(estimate.maxPages).toBe(2)
    expect(estimate.label).toContain('仅固定公司/项目与固定要点约')
    expect(estimate.label).toContain('全部勾选满配约 2 页（预计 2 页，按本工作台默认版面估算）')

    // Equal min & max uses single concise label
    selection.fixed_skill_ids = facts.skills.map(s => s.id)
    selection.candidate_skill_ids = []
    const fixedOnly = estimatePageRange(facts, selection)
    expect(fixedOnly.minExactPages).toBe(fixedOnly.maxExactPages)
    expect(fixedOnly.label).toBe('预计约 2 页（第 2 页内，按本工作台默认版面估算）')
  })

  it('defaults fixed_min_items to 3, preserves explicit 0, and excludes conditional-fixed bullets from minExactPages', () => {
    const facts = sampleMultiSubprojectFacts()
    const selection = emptySelection()
    expect(selection.fixed_min_items).toBe(3)

    selection.fixed_min_items = undefined
    ensureSelectionDefaults(facts, selection)
    expect(selection.fixed_min_items).toBe(3)

    selection.fixed_min_items = 0
    ensureSelectionDefaults(facts, selection)
    expect(selection.fixed_min_items).toBe(0)

    // Candidate work with fixed_content_ids contributes 0 to minExactPages
    selection.work_experiences = [{
      id: 'w1',
      fixed: false,
      candidate_content_ids: ['w1_g2_1'],
      fixed_content_ids: ['w1_ov', 'w1_g1_1', 'w1_g1_2'],
      item_display_count: 1,
      group_selections: [
        { id: 'g1', fixed: false, item_display_count: 2 },
        { id: 'g2', fixed: false, item_display_count: 1 },
      ],
    }]
    const withCondWork = estimatePageRange(facts, selection)
    selection.work_experiences[0].fixed_content_ids = []
    const withoutCondWork = estimatePageRange(facts, selection)
    expect(withCondWork.minExactPages).toBe(withoutCondWork.minExactPages)

    // Fixed company + candidate subproject with fixed_content_ids also contributes 0 for that subproject
    selection.work_experiences[0].fixed = true
    selection.work_experiences[0].fixed_content_ids = ['w1_ov', 'w1_g1_1', 'w1_g1_2']
    const fixedCoWithCondSub = estimatePageRange(facts, selection)
    selection.work_experiences[0].fixed_content_ids = ['w1_ov']
    const fixedCoClean = estimatePageRange(facts, selection)
    expect(fixedCoWithCondSub.minExactPages).toBe(fixedCoClean.minExactPages)
  })

  it('preserves fixed/candidate selections and limits on 3-level disable, restores on re-enable, and excludes disabled from page estimates', () => {
    const facts = sampleMultiSubprojectFacts()
    // Make subproject g1 text long enough that removing it clearly drops rounded exact pages by >= 0.1
    facts.work_experiences[0].content[1].text = '负责大规模分布式高并发撮合交易链路核心设计与性能优化，支撑日均千万级请求稳定运行。'.repeat(3)
    const selection = emptySelection()
    selection.target_pages = '1'
    selection.project_display_count = 1
    selection.projects = [{
      id: 'p1',
      fixed: true,
      candidate_content_ids: ['p1_2'],
      fixed_content_ids: ['p1_1'],
      item_display_count: 1,
    }]
    selection.work_experiences = [{
      id: 'w1',
      fixed: true,
      candidate_content_ids: ['w1_g1_2', 'w1_g2_1'],
      fixed_content_ids: ['w1_ov', 'w1_g1_1'],
      item_display_count: 1,
      group_selections: [
        { id: 'g1', fixed: true, item_display_count: 1 },
        { id: 'g2', fixed: false, item_display_count: 1 },
      ],
    }]
    const baseline = estimatePageRange(facts, selection)

    // 1. Disable independent project p1 -> keeps inner settings intact & drops project lines from estimate
    toggleParent(selection.projects, facts.projects[0], false, selection)
    expect(selection.projects[0]).toEqual({
      id: 'p1',
      enabled: false,
      fixed: true,
      candidate_content_ids: ['p1_2'],
      fixed_content_ids: ['p1_1'],
      item_display_count: 1,
    })
    const withoutProj = estimatePageRange(facts, selection)
    expect(withoutProj.minExactPages).toBeLessThan(baseline.minExactPages)
    expect(withoutProj.maxExactPages).toBeLessThan(baseline.maxExactPages)

    // 2. Disable work subproject g1 -> keeps fixed/limit/items intact & drops g1 from estimate
    toggleWorkSubproject(selection, facts.work_experiences[0], 'g1', false)
    expect(findGroupSelection(selection.work_experiences[0], 'g1')).toEqual({
      id: 'g1',
      enabled: false,
      fixed: true,
      item_display_count: 1,
    })
    expect(selection.work_experiences[0].fixed_content_ids).toContain('w1_g1_1')
    expect(selection.work_experiences[0].candidate_content_ids).toContain('w1_g1_2')
    const withoutSub = estimatePageRange(facts, selection)
    expect(withoutSub.maxExactPages).toBeLessThan(withoutProj.maxExactPages)

    // 3. Disable work company w1 -> keeps everything intact & drops w1 from estimate
    toggleParent(selection.work_experiences, facts.work_experiences[0], false, selection)
    expect(selection.work_experiences[0].enabled).toBe(false)
    expect(selection.work_experiences[0].fixed).toBe(true)
    const withoutWork = estimatePageRange(facts, selection)
    expect(withoutWork.maxExactPages).toBeLessThanOrEqual(withoutSub.maxExactPages)

    // 4. Re-enable all 3 levels -> restores exact remembered settings and baseline page estimate
    toggleParent(selection.projects, facts.projects[0], true, selection)
    toggleParent(selection.work_experiences, facts.work_experiences[0], true, selection)
    toggleWorkSubproject(selection, facts.work_experiences[0], 'g1', true)
    expect(selection.projects[0].fixed).toBe(true)
    expect(selection.projects[0].fixed_content_ids).toEqual(['p1_1'])
    expect(selection.projects[0].candidate_content_ids).toEqual(['p1_2'])
    expect(findGroupSelection(selection.work_experiences[0], 'g1')?.fixed).toBe(true)
    expect(findGroupSelection(selection.work_experiences[0], 'g1')?.item_display_count).toBe(1)
    expect(selection.work_experiences[0].fixed_content_ids).toEqual(['w1_ov', 'w1_g1_1'])
    expect(estimatePageRange(facts, selection)).toEqual(baseline)
  })
})
