import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ID_INJECTION_KEY } from 'element-plus'
import MasterGuideBanner from '../components/candidate/MasterGuideBanner.vue'
import ModelProviderCard from '../components/settings/ModelProviderCard.vue'
import ResumeWorkspaceDialog from '../components/materials/ResumeWorkspaceDialog.vue'
import SettingsView from './SettingsView.vue'
import JobBoardView from './JobBoardView.vue'
import ScreeningView from './ScreeningView.vue'
import CandidateProfileView from './CandidateProfileView.vue'
import boardSource from './JobBoardView.vue?raw'
import screeningSource from './ScreeningView.vue?raw'
import candidateProfileSource from './CandidateProfileView.vue?raw'
import settingsSource from './SettingsView.vue?raw'
import overviewSource from './OverviewView.vue?raw'
import blacklistSource from '../components/settings/CompanyBlacklistCard.vue?raw'
import boardHelpersSource from '../components/board/boardHelpers.ts?raw'
import { emptyFacts } from '../types/candidate'
import type { ResumeVersion } from '../types/materials'
import { readSessionState, writeSessionState } from '../utils/viewState'

vi.mock('element-plus', async importOriginal => {
  const original = await importOriginal<typeof import('element-plus')>()
  const { defineComponent, h: renderH } = await import('vue')
  const ElDialog = defineComponent({
    props: { modelValue: Boolean, title: String, width: String, top: String },
    setup(props, { slots }) {
      return () =>
        props.modelValue
          ? renderH('div', { class: 'el-dialog-mock' }, [
              slots.header?.({ titleId: 'dialog-title', titleClass: 'el-dialog__title' }),
              slots.default?.(),
            ])
          : null
    },
  })
  return { ...original, ElDialog }
})

function createMemoryStorage(initial: Record<string, string> = {}) {
  const map = new Map<string, string>(Object.entries(initial))
  return {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => {
      map.set(key, value)
    },
    removeItem: (key: string) => {
      map.delete(key)
    },
    clear: () => {
      map.clear()
    },
    get length() {
      return map.size
    },
    key: (index: number) => Array.from(map.keys())[index] ?? null,
  }
}

describe('stage5b4b UX polish, sessionStorage view state, and resume workspace pruning', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('handles readSessionState and writeSessionState safely across SSR, missing storage, corrupted JSON, and quota errors', () => {
    expect(readSessionState('jw:test', { a: 1 })).toEqual({ a: 1 })
    expect(() => writeSessionState('jw:test', { a: 2 })).not.toThrow()

    const storage = createMemoryStorage({ 'jw:bad': '{not-json' })
    vi.stubGlobal('window', { sessionStorage: storage })
    expect(readSessionState('jw:bad', { ok: true })).toEqual({ ok: true })
    writeSessionState('jw:good', { tab: 'safety' })
    expect(readSessionState('jw:good', { tab: 'connect' })).toEqual({ tab: 'safety' })

    vi.stubGlobal('window', {
      sessionStorage: {
        getItem: () => {
          throw new Error('blocked')
        },
        setItem: () => {
          throw new Error('quota exceeded')
        },
      },
    })
    expect(readSessionState('jw:good', { fallback: 42 })).toEqual({ fallback: 42 })
    expect(() => writeSessionState('jw:good', { fallback: 99 })).not.toThrow()
  })

  it('renders MasterGuideBanner tip #4 explaining facts order is default resume section order', async () => {
    const app = createSSRApp(MasterGuideBanner, { facts: emptyFacts() })
    app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('4. 事实模块顺序即默认简历模块顺序：')
    expect(html).toContain('模块上移 / 模块下移')
  })

  it('renames user-facing LLM 精筛 to 模型筛选 across Overview, Blacklist, Board helpers, and Screening', () => {
    expect(overviewSource).toContain('<strong>模型筛选</strong>')
    expect(overviewSource).not.toContain('LLM 精筛')
    expect(blacklistSource).toContain('模型筛选')
    expect(blacklistSource).not.toContain('LLM 精筛')
    expect(boardHelpersSource).toContain('模型筛选')
    expect(boardHelpersSource).not.toContain('LLM 精筛')
    expect(boardSource).toContain('前往模型筛选')
    expect(boardSource).not.toContain('LLM 精筛')
  })

  it('renders ModelProviderCard in 3-step order with provider select #0 and model select #1', async () => {
    const app = createSSRApp(ModelProviderCard)
    app.provide(ID_INJECTION_KEY, { prefix: 120, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('配置步骤：1. 选择服务商 → 2. 保存 API Key 并点「测试连接」→ 3. 从拉取出的真实可用模型中选择并保存。')
    expect(html).toContain('第 1 步：选择服务商与接口地址')
    expect(html).toContain('第 2 步：配置 API Key 并测试连接')
    expect(html).toContain('第 3 步：选择模型并保存配置')
    expect(html).toContain('思考强度仅在 DeepSeek 官方接口下生效')
    const selectCount = html.match(/class="[^"]*model-select/g)?.length ?? 0
    expect(selectCount).toBe(2)
  })

  it('wires sessionStorage pure UI state persistence into JobBoard, Screening, CandidateProfile, and Settings without caching drafts', async () => {
    expect(boardHelpersSource).toContain("export const BOARD_STATE_KEY = 'jw:view:board'")
    expect(boardSource).toContain('loadInitialBoardState')
    expect(boardSource).toContain('saveBoardViewState')
    expect(screeningSource).toContain("const SCREENING_STATE_KEY = 'jw:view:screening'")
    expect(screeningSource).toContain('getModelProviderConfig')
    expect(screeningSource).toContain(':is-deepseek-official="isDeepseekOfficial"')
    expect(candidateProfileSource).toContain("const CANDIDATES_TAB_KEY = 'jw:view:candidates-tab'")
    expect(candidateProfileSource).not.toContain("writeSessionState('jw:facts")
    expect(candidateProfileSource).not.toContain('JSON.stringify(facts')
    expect(settingsSource).toContain("const SETTINGS_TAB_KEY = 'jw:view:settings-tab'")

    // Verify SettingsView restores saved sessionStorage tab when navigated to /settings without ?tab=,
    // and prefers explicit ?tab= when provided.
    const storage = createMemoryStorage({
      'jw:view:settings-tab': JSON.stringify('safety'),
      'jw:view:board': JSON.stringify({ status: 'communicating', search: 'FastAPI', sort: 'recent', pageSize: 20 }),
      'jw:view:screening': JSON.stringify({ mode: 'checked', quantity: 999, reasoningEffort: 'low', autoGenerateGreetings: false, hideOutOfSalaryRange: true }),
      'jw:view:candidates-tab': JSON.stringify('selection'),
    })
    vi.stubGlobal('window', { sessionStorage: storage })

    const router1 = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/settings', component: SettingsView },
        { path: '/board', component: JobBoardView },
        { path: '/screening', component: ScreeningView },
        { path: '/candidates', component: CandidateProfileView },
      ],
    })
    await router1.push('/settings')
    await router1.isReady()
    const settingsApp1 = createSSRApp({ render: () => h(SettingsView) })
    settingsApp1.use(router1)
    settingsApp1.provide(ID_INJECTION_KEY, { prefix: 200, current: 0 })
    const settingsHtml1 = await renderToString(settingsApp1)
    // Restored 'safety' pane is active when ?tab= is omitted
    expect(settingsHtml1).toContain('id="pane-safety"')
    expect(settingsHtml1).toContain('aria-selected="true"')

    // Explicit ?tab=board overrides sessionStorage and updates it
    await router1.push('/settings?tab=board')
    const settingsApp2 = createSSRApp({ render: () => h(SettingsView) })
    settingsApp2.use(router1)
    settingsApp2.provide(ID_INJECTION_KEY, { prefix: 220, current: 0 })
    await renderToString(settingsApp2)
    expect(JSON.parse(storage.getItem('jw:view:settings-tab')!)).toBe('board')

    // CandidateProfileView restores 'selection' tab from sessionStorage
    await router1.push('/candidates')
    const profileApp = createSSRApp({ render: () => h(CandidateProfileView) })
    profileApp.use(router1)
    profileApp.provide(ID_INJECTION_KEY, { prefix: 240, current: 0 })
    await renderToString(profileApp)
    expect(JSON.parse(storage.getItem('jw:view:candidates-tab')!)).toBe('selection')
  })

  it('renders ResumeWorkspaceDialog per-item remove buttons, reset button, and empty-work-header hint', async () => {
    const resume: ResumeVersion = {
      id: 'res_1',
      request_id: 'req_1',
      parent_version_id: null,
      content: {
        template_flow: 'general-v1',
        projects: [{ id: 'p1', content: [{ id: 'pc1', text: '项目要点1' }] }],
        work_experiences: [{ id: 'w1', company: '星辰科技', position: '后端', time: '2024', content: [] }],
        skills: [{ id: 'sk1', text: 'Python' }],
      },
      artifact: {
        html: { bytes: 1, sha256: 'a' },
        pdf: { bytes: 1, sha256: 'b', page_count: 1, a4_points: [595.28, 841.89] },
        pages: [{ page: 1, bytes: 1, sha256: 'c' }],
      },
      created_at: '2026-12-06',
    }
    const app = createSSRApp(ResumeWorkspaceDialog, {
      modelValue: true,
      resume,
      material: null,
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
    })
    app.provide(ID_INJECTION_KEY, { prefix: 300, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('移除')
    expect(html).toContain('应用顺序与删减并导出新版本')
    expect(html).toContain('重置本版改动')
    expect(html).toContain('已移除全部正文，将仅保留公司/职位/时间')
  })
})
