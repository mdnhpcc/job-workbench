import { describe, expect, it } from 'vitest'
import { emptyFacts, emptyPreferences, emptySelection, newId } from '../types/candidate'

describe('candidate editor contract', () => {
  it('starts with separated fact, preference and selection state', () => {
    expect(emptyFacts()).toEqual({ basic_info: [], summary: [], education: [], certificates: [], projects: [], work_experiences: [], skills: [] })
    expect(emptyPreferences().ai_assist_enabled).toBe(true)
    expect(emptySelection().display_counts_confirmed).toBe(false)
  })
  it('creates stable prefixed item ids', () => expect(newId('skill')).toMatch(/^skill_[a-f0-9]{32}$/))
})

