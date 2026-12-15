import { describe, expect, it } from 'vitest'
import { collectionStopReasonLabel, sendErrorLabel } from '../labels'

describe('Node.js runtime error labels', () => {
  it('maps Node.js fallback and integrity error codes to clear Chinese messages', () => {
    for (const code of [
      'NODE_ENVIRONMENT_INVALID',
      'NODE_VERSION_UNSUPPORTED',
      'NODE_HASH_MISMATCH',
      'NODE_MANIFEST_INVALID',
    ]) {
      const collectionLabel = collectionStopReasonLabel(code)
      const sendingLabel = sendErrorLabel(code)
      expect(collectionLabel).not.toBe(code)
      expect(sendingLabel).not.toBe(code)
      expect(collectionLabel).toContain('Node.js')
      expect(sendingLabel).toContain('Node.js')
    }

    expect(collectionStopReasonLabel('NODE_ENVIRONMENT_INVALID')).toContain('22')
    expect(collectionStopReasonLabel('NODE_VERSION_UNSUPPORTED')).toContain('22')
    expect(sendErrorLabel('NODE_ENVIRONMENT_INVALID')).toContain('22')
    expect(sendErrorLabel('NODE_VERSION_UNSUPPORTED')).toContain('22')
  })
})
