import type {
  BoundPresentation,
  CandidateFacts,
  PresentationColor,
  PresentationFont,
  PresentationRun,
} from '../../types/candidate'

const DEFAULT_FONT: PresentationFont = 'MicrosoftYaHei'
const DEFAULT_COLOR: PresentationColor = '#222222'

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
])

const SHA256_INIT = [
  0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
  0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
]

const rotr = (value: number, bits: number): number => (value >>> bits) | (value << (32 - bits))

/** Synchronous FIPS 180-4 SHA-256 over UTF-8 bytes matching Python hashlib.sha256. */
export function sha256Hex(text: string): string {
  const src = new TextEncoder().encode(text)
  const bitLen = src.length * 8
  const paddedLen = Math.ceil((src.length + 9) / 64) * 64
  const buf = new Uint8Array(paddedLen)
  buf.set(src)
  buf[src.length] = 0x80
  const view = new DataView(buf.buffer)
  view.setUint32(paddedLen - 8, Math.floor(bitLen / 0x100000000), false)
  view.setUint32(paddedLen - 4, bitLen >>> 0, false)

  const hash = SHA256_INIT.slice()
  const w = new Uint32Array(64)
  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) {
      w[i] = view.getUint32(offset + i * 4, false)
    }
    for (let i = 16; i < 64; i += 1) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3)
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10)
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0
    }
    let [a, b, c, d, e, f, g, h] = hash
    for (let i = 0; i < 64; i += 1) {
      const s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
      const ch = (e & f) ^ (~e & g)
      const temp1 = (h + s1 + ch + SHA256_K[i] + w[i]) >>> 0
      const s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
      const maj = (a & b) ^ (a & c) ^ (b & c)
      const temp2 = (s0 + maj) >>> 0
      h = g
      g = f
      f = e
      e = (d + temp1) >>> 0
      d = c
      c = b
      b = a
      a = (temp1 + temp2) >>> 0
    }
    hash[0] = (hash[0] + a) >>> 0
    hash[1] = (hash[1] + b) >>> 0
    hash[2] = (hash[2] + c) >>> 0
    hash[3] = (hash[3] + d) >>> 0
    hash[4] = (hash[4] + e) >>> 0
    hash[5] = (hash[5] + f) >>> 0
    hash[6] = (hash[6] + g) >>> 0
    hash[7] = (hash[7] + h) >>> 0
  }
  return hash.map(word => word.toString(16).padStart(8, '0')).join('')
}

export function isBoldFont(font: PresentationFont): boolean {
  return font === 'MicrosoftYaHei-Bold' || font === 'Arial-Black' || font === 'Arial-BoldItalicMT'
}

export function toBoldFont(font: PresentationFont): PresentationFont {
  if (font === 'ArialMT') return 'Arial-Black'
  if (font === 'Arial-ItalicMT') return 'Arial-BoldItalicMT'
  if (isBoldFont(font)) return font
  return 'MicrosoftYaHei-Bold'
}

export function toRegularFont(font: PresentationFont): PresentationFont {
  if (font === 'Arial-Black') return 'ArialMT'
  if (font === 'Arial-BoldItalicMT') return 'Arial-ItalicMT'
  if (font === 'MicrosoftYaHei-Bold') return 'MicrosoftYaHei'
  return font
}

function validBoundRuns(bound: BoundPresentation | undefined, text: string): PresentationRun[] | null {
  if (!bound || !text.length) return null
  if (bound.text_sha256 !== sha256Hex(text)) return null
  let edge = 0
  for (const run of bound.runs) {
    if (run.start !== edge || run.end <= run.start || run.end > text.length) return null
    edge = run.end
  }
  if (edge !== text.length) return null
  return bound.runs
}

function mergeRuns(runs: PresentationRun[]): PresentationRun[] {
  const merged: PresentationRun[] = []
  for (const run of runs) {
    if (run.end <= run.start) continue
    const last = merged[merged.length - 1]
    if (last && last.end === run.start && last.font === run.font && last.color === run.color) {
      last.end = run.end
    } else {
      merged.push({ ...run })
    }
  }
  return merged
}

function commitRuns(facts: CandidateFacts, factId: string, text: string, rawRuns: PresentationRun[]): void {
  const runs = mergeRuns(rawRuns)
  const hasNonDefault = runs.some(run => run.font !== DEFAULT_FONT || run.color !== DEFAULT_COLOR)
  if (!hasNonDefault || !text.length) {
    clearBoldForFact(facts, factId)
    return
  }
  facts.presentation ??= {}
  facts.presentation[factId] = {
    text_sha256: sha256Hex(text),
    runs,
  }
}

export interface BoldSegment {
  start: number
  end: number
  text: string
}

export function getBoldSegments(facts: CandidateFacts, factId: string, text: string): BoldSegment[] {
  const runs = validBoundRuns(facts.presentation?.[factId], text)
  if (!runs) return []
  return runs
    .filter(run => isBoldFont(run.font))
    .map(run => ({ start: run.start, end: run.end, text: text.slice(run.start, run.end) }))
}

export function clearBoldForFact(facts: CandidateFacts, factId: string): void {
  if (!facts.presentation || !(factId in facts.presentation)) return
  delete facts.presentation[factId]
  if (Object.keys(facts.presentation).length === 0) {
    delete facts.presentation
  }
}

export function applyBoldSelection(
  facts: CandidateFacts,
  factId: string,
  text: string,
  start: number,
  end: number,
  bold: boolean,
): { ok: boolean; message?: string } {
  if (!text.length || start < 0 || end > text.length || start >= end || !text.slice(start, end).trim()) {
    return { ok: false, message: '请先在输入框中选中需要操作的文字' }
  }
  const base: PresentationRun[] = validBoundRuns(facts.presentation?.[factId], text) ?? [
    { start: 0, end: text.length, font: DEFAULT_FONT, color: DEFAULT_COLOR },
  ]
  const next: PresentationRun[] = []
  for (const run of base) {
    if (run.end <= start || run.start >= end) {
      next.push({ ...run })
      continue
    }
    if (run.start < start) {
      next.push({ start: run.start, end: start, font: run.font, color: run.color })
    }
    const midStart = Math.max(run.start, start)
    const midEnd = Math.min(run.end, end)
    next.push({
      start: midStart,
      end: midEnd,
      font: bold ? toBoldFont(run.font) : toRegularFont(run.font),
      color: run.color,
    })
    if (run.end > end) {
      next.push({ start: end, end: run.end, font: run.font, color: run.color })
    }
  }
  commitRuns(facts, factId, text, next)
  return { ok: true }
}

/**
 * Re-align unchanged prefix/suffix presentation runs when text is edited;
 * any emphasis overlapping the edited span is dropped rather than shifted onto wrong words.
 */
export function syncPresentationOnTextEdit(
  facts: CandidateFacts,
  factId: string,
  oldText: string,
  newText: string,
): void {
  if (oldText === newText) return
  const bound = facts.presentation?.[factId]
  if (!bound) return
  const oldRuns = validBoundRuns(bound, oldText)
  if (!oldRuns || !newText.length) {
    clearBoldForFact(facts, factId)
    return
  }

  let prefix = 0
  const maxPrefix = Math.min(oldText.length, newText.length)
  while (prefix < maxPrefix && oldText[prefix] === newText[prefix]) {
    prefix += 1
  }
  let suffix = 0
  while (
    suffix < maxPrefix - prefix &&
    oldText[oldText.length - 1 - suffix] === newText[newText.length - 1 - suffix]
  ) {
    suffix += 1
  }
  const oldEditEnd = oldText.length - suffix
  const newEditEnd = newText.length - suffix
  const delta = newText.length - oldText.length

  const isInsertion = prefix === oldEditEnd
  const next: PresentationRun[] = []
  for (const run of oldRuns) {
    const overlaps = isInsertion
      ? (run.start < prefix && prefix < run.end)
      : (run.start < oldEditEnd && run.end > prefix)
    const effFont = overlaps ? toRegularFont(run.font) : run.font
    if (run.start < prefix) {
      next.push({
        start: run.start,
        end: Math.min(run.end, prefix),
        font: effFont,
        color: run.color,
      })
    }
    if (run.end > oldEditEnd) {
      next.push({
        start: Math.max(run.start, oldEditEnd) + delta,
        end: run.end + delta,
        font: effFont,
        color: run.color,
      })
    }
  }
  if (newEditEnd > prefix) {
    next.push({ start: prefix, end: newEditEnd, font: DEFAULT_FONT, color: DEFAULT_COLOR })
  }
  next.sort((a, b) => a.start - b.start)
  commitRuns(facts, factId, newText, next)
}

export function prunePresentation(facts: CandidateFacts): void {
  if (!facts.presentation) return
  const textById = new Map<string, string>()
  for (const section of [facts.basic_info, facts.summary ?? [], facts.education, facts.certificates, facts.skills]) {
    for (const item of section) {
      textById.set(item.id, item.text)
    }
  }
  for (const parent of [...facts.projects, ...facts.work_experiences]) {
    for (const child of parent.content) {
      textById.set(child.id, child.text)
    }
  }
  for (const id of Object.keys(facts.presentation)) {
    const text = textById.get(id)
    if (text === undefined || !validBoundRuns(facts.presentation[id], text)) {
      delete facts.presentation[id]
    }
  }
  if (Object.keys(facts.presentation).length === 0) {
    delete facts.presentation
  }
}
