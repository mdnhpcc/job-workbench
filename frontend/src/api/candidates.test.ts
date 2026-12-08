import { describe, it, expect, vi } from 'vitest'
import { saveFacts } from './candidates'
import { api } from './client'
import { candidateSelectionForFacts, type CandidateFacts } from '../types/candidate'
import serialized from '../../../tests/fixtures/resume_import/fact-delete-save.json'
vi.mock('./client', () => ({ api: vi.fn(async () => ({})) }))
const fixture = (): CandidateFacts => structuredClone(serialized.original) as CandidateFacts

describe('fact save serialization after deletion', () => {
  it.each(['project', 'work', 'body', 'basic', 'summary', 'education', 'certificate', 'skill'])('removes only deleted %s text bindings at the shared save boundary', async kind => {
    const facts = fixture()
    const original = structuredClone(facts)
    let removed: string
    switch (kind) {
      case 'project': facts.projects.splice(0, 1); removed = 'p1_body'; break
      case 'work': facts.work_experiences.splice(0, 1); removed = 'w_body'; break
      case 'body': facts.projects[0].content.splice(0, 1); removed = 'p1_body'; break
      case 'basic': facts.basic_info.splice(0, 1); removed = 'basic'; break
      case 'summary': facts.summary!.splice(0, 1); removed = 'summary'; break
      case 'education': facts.education.splice(0, 1); removed = 'education'; break
      case 'certificate': facts.certificates.splice(0, 1); removed = 'certificate'; break
      default: facts.skills.splice(0, 1); removed = 'skill'
    }
    const draft = structuredClone(facts)
    await saveFacts(null, facts, null, 'preview_synthetic_pdf', [], [], true)
    const request = JSON.parse(vi.mocked(api).mock.calls.at(-1)![1]!.body as string)
    const expectedStyles = { ...original.presentation }; delete expectedStyles[removed]
    expect(request.payload).toEqual({ ...draft, presentation: expectedStyles })
    expect(facts).toEqual(draft)
    expect(request.review_confirmed).toBe(true)
    expect(request.import_preview_id).toBe('preview_synthetic_pdf')
    expect(request.selection).toBeNull()
    if (kind === 'project') {
      // Both test suites consume the same synthetic save request.
      const { paragraph_replacements: _legacy, ...expectedRequest } = serialized.request as Record<string, unknown>
      expect(draft).toEqual(serialized.draft)
      expect(request).toEqual(expectedRequest)
    }
  })
  it('preserves no-style payloads and changed-text bindings for backend hash validation', async () => {
    const facts = fixture()
    facts.skills[0].text = 'TEST ONLY edited text'
    await saveFacts('old', facts, candidateSelectionForFacts(facts), null)
    const request = JSON.parse(vi.mocked(api).mock.calls.at(-1)![1]!.body as string)
    expect(request.payload).toEqual(facts)
    delete facts.presentation
    await saveFacts('old', facts, null, null)
    expect(JSON.parse(vi.mocked(api).mock.calls.at(-1)![1]!.body as string).payload).toEqual(facts)
  })
})
