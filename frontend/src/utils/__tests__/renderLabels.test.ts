import { describe, expect, it } from 'vitest'
import { materialErrorLabel, resolveMaterialApiError } from '../labels'

describe('render error Chinese label mapping', () => {
  const renderCodes = [
    'RENDER_BROWSER_UNAVAILABLE',
    'VISUAL_MASTER_FONT_UNAVAILABLE',
    'TEMPLATE_PLACEHOLDER_INVALID',
    'TEMPLATE_RESOURCE_BLOCKED',
    'PDF_INSPECTION_FAILED',
    'PDF_NOT_A4',
    'PAGE_LIMIT_EXCEEDED',
    'PNG_RENDER_FAILED',
    'PNG_PAGE_COUNT_MISMATCH',
    'ARTIFACT_INTEGRITY_FAILED',
  ]

  it('maps every backend renderer error code to a clear Chinese message', () => {
    for (const code of renderCodes) {
      const label = materialErrorLabel(code)
      expect(label).not.toBe(code)
      expect(label.length).toBeGreaterThan(4)
    }
  })

  it('resolves RENDER_BROWSER_UNAVAILABLE from structured API error objects', () => {
    const resolved = resolveMaterialApiError(
      { code: 'RENDER_BROWSER_UNAVAILABLE' },
      '默认回退文案',
    )
    expect(resolved).toContain('Chrome')
    expect(resolved).toContain('Edge')
  })
})
