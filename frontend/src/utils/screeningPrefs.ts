import { readSessionState, writeSessionState } from './viewState'

export interface ScreeningViewState {
  mode: 'checked' | 'quantity'
  quantity: number
  reasoningEffort: 'low' | 'high'
  autoGenerateGreetings: boolean
  hideOutOfSalaryRange: boolean
  recordsPage: number
  recordsPageSize: number
}

export interface ScreeningPrefs {
  reasoningEffort: 'low' | 'high'
  autoGenerateGreetings: boolean
}

export const SCREENING_STATE_KEY = 'jw:view:screening'
export const VALID_RECORDS_PAGE_SIZES = new Set([10, 20, 50])

export const DEFAULT_SCREENING_STATE: ScreeningViewState = {
  mode: 'quantity',
  quantity: 2,
  reasoningEffort: 'high',
  autoGenerateGreetings: true,
  hideOutOfSalaryRange: true,
  recordsPage: 1,
  recordsPageSize: 10,
}

export function normalizeScreeningViewState(
  saved?: Partial<ScreeningViewState> | null,
  defaults: ScreeningViewState = DEFAULT_SCREENING_STATE,
): ScreeningViewState {
  const rawQty = Number(saved?.quantity)
  const validQty = Number.isInteger(rawQty) && rawQty >= 1 && rawQty <= 50 ? rawQty : defaults.quantity
  const rawPage = Number(saved?.recordsPage)
  const validPage = Number.isInteger(rawPage) && rawPage >= 1 ? rawPage : defaults.recordsPage
  const rawPageSize = Number(saved?.recordsPageSize)
  const validPageSize = VALID_RECORDS_PAGE_SIZES.has(rawPageSize) ? rawPageSize : defaults.recordsPageSize
  return {
    mode: saved?.mode === 'checked' || saved?.mode === 'quantity' ? saved.mode : defaults.mode,
    quantity: validQty,
    reasoningEffort:
      saved?.reasoningEffort === 'low' || saved?.reasoningEffort === 'high'
        ? saved.reasoningEffort
        : defaults.reasoningEffort,
    autoGenerateGreetings:
      typeof saved?.autoGenerateGreetings === 'boolean'
        ? saved.autoGenerateGreetings
        : defaults.autoGenerateGreetings,
    hideOutOfSalaryRange:
      typeof saved?.hideOutOfSalaryRange === 'boolean'
        ? saved.hideOutOfSalaryRange
        : defaults.hideOutOfSalaryRange,
    recordsPage: validPage,
    recordsPageSize: validPageSize,
  }
}

export function loadScreeningViewState(
  key = SCREENING_STATE_KEY,
  defaults: ScreeningViewState = DEFAULT_SCREENING_STATE,
): ScreeningViewState {
  const saved = readSessionState<Partial<ScreeningViewState>>(key, defaults)
  return normalizeScreeningViewState(saved, defaults)
}

export function saveScreeningViewState(
  next: Partial<ScreeningViewState>,
  key = SCREENING_STATE_KEY,
): ScreeningViewState {
  const normalized = normalizeScreeningViewState(next, DEFAULT_SCREENING_STATE)
  writeSessionState<ScreeningViewState>(key, normalized)
  return normalized
}

export function readScreeningPrefs(): ScreeningPrefs {
  const state = loadScreeningViewState(SCREENING_STATE_KEY, DEFAULT_SCREENING_STATE)
  return {
    reasoningEffort: state.reasoningEffort,
    autoGenerateGreetings: state.autoGenerateGreetings,
  }
}
