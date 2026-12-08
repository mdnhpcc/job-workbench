import { describe, expect, it } from 'vitest'
import type { CandidateFacts } from '../../types/candidate'
import { emptyFacts } from '../../types/candidate'
import {
  applyBoldSelection,
  clearBoldForFact,
  getBoldSegments,
  prunePresentation,
  sha256Hex,
  syncPresentationOnTextEdit,
} from './keywordBoldModel'

describe('keywordBoldModel', () => {
  it('computes standard UTF-8 SHA-256 hex matching Python hashlib.sha256', () => {
    expect(sha256Hex('')).toBe('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855')
    expect(sha256Hex('abc')).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
    expect(sha256Hex('熟练使用 Python 与 FastAPI')).toHaveLength(64)
  })

  it('supports multiple bold segments, duplicate bold idempotency, unbolding, and clearing', () => {
    const facts: CandidateFacts = {
      ...emptyFacts(),
      skills: [{ id: 'skill_1', text: '熟练使用 Python 与 FastAPI 开发后端服务', source: { kind: 'manual', locator: 'manual-editor' } }],
    }
    const text = facts.skills[0].text
    const pyStart = text.indexOf('Python')
    const faStart = text.indexOf('FastAPI')

    expect(applyBoldSelection(facts, 'skill_1', text, 0, 0, true).ok).toBe(false)
    expect(applyBoldSelection(facts, 'skill_1', text, 4, 5, true).ok).toBe(false) // whitespace only

    expect(applyBoldSelection(facts, 'skill_1', text, pyStart, pyStart + 'Python'.length, true).ok).toBe(true)
    expect(applyBoldSelection(facts, 'skill_1', text, pyStart, pyStart + 'Python'.length, true).ok).toBe(true)
    expect(applyBoldSelection(facts, 'skill_1', text, faStart, faStart + 'FastAPI'.length, true).ok).toBe(true)

    expect(getBoldSegments(facts, 'skill_1', text).map(s => s.text)).toEqual(['Python', 'FastAPI'])

    expect(applyBoldSelection(facts, 'skill_1', text, pyStart, pyStart + 'Python'.length, false).ok).toBe(true)
    expect(getBoldSegments(facts, 'skill_1', text).map(s => s.text)).toEqual(['FastAPI'])

    clearBoldForFact(facts, 'skill_1')
    expect(getBoldSegments(facts, 'skill_1', text)).toEqual([])
    expect(facts.presentation).toBeUndefined()
  })

  it('prevents bold shift on text edit while preserving PDF-inherited styles', () => {
    const text = '负责核心服务与工作流编排优化'
    const facts: CandidateFacts = {
      ...emptyFacts(),
      work_experiences: [{
        id: 'work_1',
        company: '虚构公司',
        position: '工程师',
        time: '2025-2026',
        source: { kind: 'pdf', locator: 'page:1' },
        content: [{ id: 'w_item_1', text, source: { kind: 'pdf', locator: 'page:1' } }],
      }],
      presentation: {
        w_item_1: {
          text_sha256: sha256Hex(text),
          runs: [
            { start: 0, end: 2, font: 'MicrosoftYaHei', color: '#222222' },
            { start: 2, end: 6, font: 'MicrosoftYaHei-Bold', color: '#1f4e79' },
            { start: 6, end: 7, font: 'MicrosoftYaHei', color: '#222222' },
            { start: 7, end: 12, font: 'Arial-Black', color: '#222222' },
            { start: 12, end: text.length, font: 'MicrosoftYaHei', color: '#222222' },
          ],
        },
      },
    }

    expect(getBoldSegments(facts, 'w_item_1', text).map(s => s.text)).toEqual(['核心服务', '工作流编排'])

    // Edit touching the first bold span drops that edited span's bolding while shifting suffix cleanly.
    const nextText = '负责基础服务与工作流编排优化'
    facts.work_experiences[0].content[0].text = nextText
    syncPresentationOnTextEdit(facts, 'w_item_1', text, nextText)

    expect(getBoldSegments(facts, 'w_item_1', nextText).map(s => s.text)).toEqual(['工作流编排'])
    expect(facts.presentation?.w_item_1.text_sha256).toBe(sha256Hex(nextText))

    // Deleting the work item prunes dangling presentation entries.
    facts.work_experiences = []
    prunePresentation(facts)
    expect(facts.presentation).toBeUndefined()
  })
})
