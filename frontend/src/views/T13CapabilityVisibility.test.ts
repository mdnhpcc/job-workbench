import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import { transformWithEsbuild } from 'vite'
import ReviewDetailDrawer from '../components/reviews/ReviewDetailDrawer.vue'
import reviewDetailSource from '../components/reviews/ReviewDetailDrawer.vue?raw'
import ResumeWorkspaceDialog from '../components/materials/ResumeWorkspaceDialog.vue'
import resumeWorkspaceSource from '../components/materials/ResumeWorkspaceDialog.vue?raw'
import OverviewView from './OverviewView.vue'
import overviewSource from './OverviewView.vue?raw'
import type { OverviewSummary } from '../api/overview'
import type { ReviewItemDetail } from '../types/reviews'
import { emptyFacts } from '../types/candidate'
import type { MaterialRequest, ResumeVersion } from '../types/materials'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('element-plus', () => {
  const passthrough = (tag = 'div', className?: string) =>
    defineComponent({
      props: {
        modelValue: [Boolean, Array, Number, String],
        title: String,
        description: String,
        type: String,
        size: String,
        percentage: Number,
        status: String,
        name: String,
      },
      emits: ['update:modelValue', 'click'],
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, { class: className, ...attrs }, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            slots.title?.(),
            slots.header?.({ titleId: 'dlg-title', titleClass: 'dlg-title' }),
            slots.default?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, disabled: Boolean, loading: Boolean, href: String, tag: String },
    emits: ['click'],
    setup(props, { slots, emit, attrs }) {
      return () =>
        h(
          props.tag === 'a' ? 'a' : 'button',
          {
            ...attrs,
            type: props.tag === 'a' ? undefined : 'button',
            disabled: props.disabled,
            href: props.href,
            onClick: () => {
              if (!props.disabled) emit('click')
            },
          },
          slots.default?.(),
        )
    },
  })
  const ElInputNumber = defineComponent({
    props: { modelValue: Number, disabled: Boolean },
    emits: ['update:modelValue'],
    setup() {
      return () => h('input', { type: 'number' })
    },
  })
  return {
    ElAlert: passthrough('div', 'el-alert-stub'),
    ElButton,
    ElCard: passthrough('div', 'el-card-stub'),
    ElCollapse: passthrough('div', 'el-collapse-stub'),
    ElCollapseItem: passthrough('div', 'el-collapse-item-stub'),
    ElDialog: defineComponent({
      props: { modelValue: Boolean, title: String },
      emits: ['update:modelValue'],
      setup(props, { slots, attrs }) {
        return () =>
          props.modelValue
            ? h('div', { class: 'el-dialog-stub', ...attrs }, [
                slots.header?.({ titleId: 'dlg-title', titleClass: 'dlg-title' }),
                slots.default?.(),
              ])
            : null
      },
    }),
    ElDrawer: defineComponent({
      props: { modelValue: Boolean, title: String },
      emits: ['update:modelValue'],
      setup(props, { slots, attrs }) {
        return () =>
          props.modelValue ? h('div', { class: 'el-drawer-stub', ...attrs }, slots.default?.()) : null
      },
    }),
    ElEmpty: passthrough('div', 'el-empty-stub'),
    ElInputNumber,
    ElMessage: { success: vi.fn(), error: vi.fn() },
    ElProgress: passthrough('div', 'el-progress-stub'),
    ElSkeleton: passthrough('div', 'el-skeleton-stub'),
    ElTag: passthrough('span', 'el-tag-stub'),
  }
})

vi.mock('../components/materials/ResumePreview.vue', () => ({
  default: defineComponent({
    props: { resume: Object },
    setup() {
      return () => h('div', { class: 'resume-preview-stub' })
    },
  }),
}))

function clientComponent(component: Component, source: string, filename: string) {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] },
  })
  expect(errors).toEqual([])
  return { ...(component as Record<string, unknown>), render: new Function('Vue', code)(Vue) } as Component
}

async function clientTsComponent(component: Component, source: string, filename: string) {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings, expressionPlugins: ['typescript'] },
  })
  expect(errors).toEqual([])
  const stripped = await transformWithEsbuild(code, `${filename}.ts`, { loader: 'ts' })
  return { ...(component as Record<string, unknown>), render: new Function('Vue', stripped.code)(Vue) } as Component
}

interface TestNode {
  tag?: string
  text?: string
  props: Record<string, any>
  parent?: TestNode
  children: TestNode[]
}

function node(tag?: string, text?: string): TestNode {
  return { tag, text, props: {}, children: [] }
}

function remove(child: TestNode) {
  const parent = child.parent
  if (!parent) return
  parent.children.splice(parent.children.indexOf(child), 1)
  child.parent = undefined
}

function mount(vnode: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => node(tag),
    createText: text => node(undefined, text),
    createComment: () => node(),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.children = []; target.text = text },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _prev, value) => { target.props[key] = value },
    insert(child, parent, anchor) {
      remove(child)
      parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
      child.parent = parent
    },
    remove,
  })
  const root = node('root')
  const app = renderer.createApp({ render: () => vnode })
  app.provide(ssrContextKey, { modules: new Set() })
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

function findNodes(root: TestNode, predicate: (n: TestNode) => boolean, out: TestNode[] = []): TestNode[] {
  if (predicate(root)) out.push(root)
  for (const child of root.children) findNodes(child, predicate, out)
  return out
}

function hasClass(el: TestNode, className: string): boolean {
  const cls = el.props.class
  if (typeof cls === 'string') return cls.split(/\s+/).includes(className)
  if (Array.isArray(cls)) return cls.some(c => typeof c === 'string' && c.split(/\s+/).includes(className))
  if (cls && typeof cls === 'object') return Boolean(cls[className])
  return false
}

function makeReviewDetail(reviewOverrides: Partial<NonNullable<ReviewItemDetail['review']>> = {}): ReviewItemDetail {
  return {
    id: 1,
    status: 'success',
    created_at: '2026-12-25T10:00:00+08:00',
    finished_at: '2026-12-25T10:01:00+08:00',
    input_summary: {
      job: {
        title: '后端开发工程师',
        company: '星辰科技',
        city: '上海',
        salary: '25-40K',
        employment_type: '全职',
        jd_text: '负责高并发服务研发',
      },
      candidate_facts: [],
      preferences: { priorities: [], bottom_lines: [] },
      switches: {},
    },
    review: {
      decision_type: 'full',
      role_summary: '高并发后端研发',
      primary_reason: '核心能力匹配度高',
      base_score: 84,
      scores: { core_responsibility_match: 38 },
      bottom_line_checks: [],
      bonus_checks: [],
      ...reviewOverrides,
    },
  }
}

function makeSummary(overrides: Partial<OverviewSummary> = {}): OverviewSummary {
  return {
    readiness: {
      facts_saved: true,
      preferences_saved: true,
      profile_ready: true,
      api_key_configured: true,
      chrome_cdp_url: 'http://127.0.0.1:9223',
      adapter_mode: 'disabled',
      boss_connector_enabled: false,
      workspace_mode_source: 'default_pure',
    },
    funnel: {
      active_jobs: 5,
      screened_jobs: 3,
      passed_jobs: 2,
      early_exit_jobs: 1,
      contacted_jobs: 0,
      replied_jobs: 0,
      pass_rate: 0.6667,
      reply_rate: 0,
      threshold: 70,
      status_counts: {
        pending_contact: 2,
        awaiting_reply: 0,
        communicating: 0,
        interviewable: 0,
        offer: 0,
        rejected: 0,
        hidden: 0,
        early_exit: 1,
      },
    },
    boss_activity: {
      date: '2026-12-25',
      list_used: 0,
      list_limit: 50,
      list_level: 'normal',
      detail_used: 0,
      detail_limit: 100,
      detail_level: 'normal',
      jobs_added_today: 0,
      sent_today: 0,
      sent_limit: 30,
      sent_level: 'normal',
    },
    sending_window: {
      window_enabled: true,
      allowed: true,
      message: '允许发送',
      next_window_text: '',
      send_windows: [],
    },
    recent_hr_replies: [],
    monitor_summary: {
      auto_enabled: false,
      interval_minutes: 15,
      scans_today: 0,
      daily_scan_limit: 40,
      last_scan_at: null,
      safety_alert: '',
    },
    ...overrides,
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('T1-3 frontend core capability visibility', () => {
  it('renders JD hard gaps list cleanly, handles empty/legacy and early_exit, and forbids greeting-avoidance or 早退 copy', () => {
    expect(reviewDetailSource).not.toContain('避坑')
    expect(reviewDetailSource).not.toContain('扬长避短')
    expect(reviewDetailSource).not.toContain('早退')

    const DrawerComp = clientComponent(ReviewDetailDrawer, reviewDetailSource, 'ReviewDetailDrawer.vue')

    // Populated hard gaps (with whitespace item filtered out)
    const populated = mount(h(DrawerComp, {
      modelValue: true,
      loading: false,
      error: '',
      detail: makeReviewDetail({ jd_hard_gaps: ['缺少 Kubernetes 生产运维经验', '   ', '需英语流利沟通'] }),
    }))
    try {
      const text = collectText(populated.root)
      expect(text).toContain('JD 硬缺口清单')
      expect(text).toContain('2 项')
      expect(text).toContain('缺少 Kubernetes 生产运维经验')
      expect(text).toContain('需英语流利沟通')
      expect(text).toContain('仅列出 JD 明确要求但当前事实母版暂未覆盖的硬性项，供评估与面试准备参考。')
      expect(text).not.toContain('避坑')
      expect(text).not.toContain('扬长避短')
    } finally {
      populated.unmount()
    }

    // Legacy / missing jd_hard_gaps
    const legacy = mount(h(DrawerComp, {
      modelValue: true,
      loading: false,
      error: '',
      detail: makeReviewDetail({ jd_hard_gaps: undefined }),
    }))
    try {
      const text = collectText(legacy.root)
      expect(text).toContain('JD 硬缺口清单')
      expect(text).toContain('无明显硬缺口')
      expect(text).toContain('当前未识别到明显硬性缺口（或该历史精筛记录未提取此项）。')
    } finally {
      legacy.unmount()
    }

    // Early exit branch must not render hard gaps card
    const earlyExit = mount(h(DrawerComp, {
      modelValue: true,
      loading: false,
      error: '',
      detail: {
        ...makeReviewDetail({
          decision_type: 'early_exit',
          early_exit_type: 'non_target_direction',
          early_exit_reason: '方向不符',
          jd_hard_gaps: ['不应显示'],
        }),
        status: 'early_exit',
      },
    }))
    try {
      const text = collectText(earlyExit.root)
      expect(text).toContain('预筛淘汰判定结果')
      expect(text).not.toContain('JD 硬缺口清单')
      expect(text).not.toContain('不应显示')
    } finally {
      earlyExit.unmount()
    }
  })

  it('supports click-to-highlight anti-hallucination provenance in ResumeWorkspaceDialog without breaking move/remove', async () => {
    const src = { kind: 'manual' as const, locator: 'manual-editor' }
    const facts = emptyFacts()
    facts.projects = [{
      id: 'p1',
      name: '核心搜索平台',
      role: '后端负责人',
      time: '2025',
      source: src,
      content: [
        { id: 'pc1', text: '主导检索引擎重构，P99 延迟下降 40%', source: src },
        { id: 'pc2', text: '建设离线评测流水线', source: src },
      ],
    }]
    facts.work_experiences = [{
      id: 'w1',
      company: '远航科技',
      position: '高级工程师',
      time: '2023 - 2025',
      source: src,
      groups: [{ id: 'g1', title: '调度子系统', title_kind: 'content', time: '2024', source: src }],
      content: [{ id: 'wc1', text: '实现分布式任务调度框架', group_id: 'g1', source: src }],
    }]
    facts.skills = [{ id: 'sk1', text: 'Python / FastAPI', source: src }]

    const resume: ResumeVersion = {
      id: 'rv-1',
      request_id: 'req-1',
      parent_version_id: null,
      content: {
        template_flow: 'general-v1',
        projects: [{
          id: 'p1',
          content: [
            { id: 'pc1', text: '主导检索引擎重构，P99 延迟下降 40%' },
            { id: 'pc2', text: '建设离线评测流水线' },
            { id: 'ghost-1', text: '不在母版中的条目' },
          ],
        }],
        work_experiences: [{
          id: 'w1',
          content: [{ id: 'wc1', text: '实现分布式任务调度框架' }],
        }],
        skills: [{ id: 'sk1', text: 'Python / FastAPI' }],
      },
      artifact: {
        html: { bytes: 1, sha256: 'h' },
        pdf: { bytes: 1, sha256: 'p', page_count: 1, a4_points: [595, 842] },
        pages: [],
      },
      created_at: '',
    }

    const material = {
      id: 'req-1',
      frozen_input: {
        candidate_facts: facts,
        resume_selection: { work_subproject_order_mode: 'chronological' },
      },
      source_fixed_project_content_ids: {},
    } as unknown as MaterialRequest

    const DialogComp = await clientTsComponent(ResumeWorkspaceDialog, resumeWorkspaceSource, 'ResumeWorkspaceDialog.vue')
    const { root, unmount } = mount(h(DialogComp, {
      modelValue: true,
      resume,
      material,
      busy: false,
      isReflowing: false,
      workspaceError: '',
      syncTick: 0,
    }))

    try {
      expect(collectText(root)).toContain('点击下方任意项目正文、工作正文或技能条目，可核对母版来源与原始全文')

      // Click exact-match project item
      const pc1Text = findNodes(root, n => hasClass(n, 'row-text') && collectText(n).includes('主导检索引擎重构'))[0]
      expect(pc1Text).toBeDefined()
      pc1Text.props.onClick()
      await Vue.nextTick()

      let cardText = collectText(findNodes(root, n => hasClass(n, 'provenance-card'))[0])
      expect(cardText).toContain('编号 #pc1')
      expect(cardText).toContain('100% 原文一致 · 未改写')
      expect(cardText).toContain('项目经历 · 核心搜索平台')
      expect(cardText).toContain('主导检索引擎重构，P99 延迟下降 40%')

      const pc1Pill = findNodes(root, n => hasClass(n, 'provenance-pill') && n.props['data-fact-id'] === 'pc1')[0]
      expect(pc1Pill).toBeDefined()
      expect(collectText(pc1Pill).trim()).toBe('已选中溯源')

      // Verify move button still moves pc1 down without clearing or crashing
      const pc1Row = findNodes(root, n => hasClass(n, 'order-row') && collectText(n).includes('主导检索引擎重构'))[0]
      expect(hasClass(pc1Row, 'is-provenance-active')).toBe(true)
      const moveDownBtn = findNodes(pc1Row, n => n.tag === 'button' && collectText(n).trim() === '条目下移')[0]
      moveDownBtn.props.onClick()
      await Vue.nextTick()

      // Click missing-master item -> honest warning, never fake 100% match
      const ghostPill = findNodes(root, n => hasClass(n, 'provenance-pill') && n.props['data-fact-id'] === 'ghost-1')[0]
      expect(ghostPill).toBeDefined()
      expect(collectText(ghostPill).trim()).toBe('溯源核对')
      ghostPill.props.onClick({ stopPropagation: vi.fn() })
      await Vue.nextTick()

      cardText = collectText(findNodes(root, n => hasClass(n, 'provenance-card'))[0])
      expect(cardText).toContain('未定位到母版来源')
      expect(cardText).toContain('编号 #ghost-1')
      expect(cardText).toContain('未在当前冻结母版定位到原句')
      expect(cardText).not.toContain('100% 原文一致')
      expect(cardText).toContain('不在母版中的条目')
      expect(collectText(ghostPill).trim()).toBe('已选中溯源')
      expect(collectText(pc1Pill).trim()).toBe('溯源核对')

      // Click work subproject item -> shows subproject parent title
      const wc1Row = findNodes(root, n => hasClass(n, 'row-text') && collectText(n).includes('实现分布式任务调度框架'))[0]
      wc1Row.props.onClick()
      await Vue.nextTick()
      cardText = collectText(findNodes(root, n => hasClass(n, 'provenance-card'))[0])
      expect(cardText).toContain('工作经历 · 远航科技 · 高级工程师 / 调度子系统')
      expect(cardText).toContain('编号 #wc1')
      expect(cardText).toContain('100% 原文一致 · 未改写')

      // Remove currently selected item -> provenance clears cleanly
      const wc1Container = findNodes(root, n => hasClass(n, 'order-row') && collectText(n).includes('实现分布式任务调度框架'))[0]
      const removeBtn = findNodes(wc1Container, n => n.tag === 'button' && collectText(n).trim() === '移除')[0]
      removeBtn.props.onClick()
      await Vue.nextTick()
      expect(collectText(findNodes(root, n => hasClass(n, 'provenance-card'))[0])).toContain('点击下方任意项目正文')
    } finally {
      unmount()
    }
  })

  it('renders model usage card in pure mode, toggles 累计 vs 近 7 天, and safely falls back when omitted or empty', async () => {
    expect(overviewSource).not.toContain('早退')
    expect(overviewSource).not.toContain('已阅')
    expect(overviewSource).not.toContain('示例沙盒')

    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      open: vi.fn(),
    })

    const populatedSummary = makeSummary({
      model_usage: {
        all_time: {
          call_count: 10,
          success_count: 9,
          failed_count: 1,
          prompt_tokens: 350_000,
          prompt_cache_hit_tokens: 180_000,
          prompt_cache_miss_tokens: 170_000,
          completion_tokens: 35_000,
          total_tokens: 385_000,
          reasoning_tokens: 2_000,
          by_stage: {},
          by_model: {},
          cache_hit_rate: 0.5143,
          estimated_cost_cny: 0.481,
          estimated_saved_cny: 0.324,
        },
        last_7_days: {
          call_count: 4,
          success_count: 4,
          failed_count: 0,
          prompt_tokens: 150_000,
          prompt_cache_hit_tokens: 80_000,
          prompt_cache_miss_tokens: 70_000,
          completion_tokens: 15_000,
          total_tokens: 165_000,
          reasoning_tokens: 0,
          by_stage: {},
          by_model: {},
          cache_hit_rate: 0.5333,
          estimated_cost_cny: 0.201,
          estimated_saved_cny: 0.144,
        },
        pricing_reference: {
          currency: 'CNY',
          input_cache_hit_per_million: 0.2,
          input_cache_miss_per_million: 2.0,
          output_per_million: 3.0,
          note: '按常见 DeepSeek 参考单价估算（缓存命中 ¥0.2/百万、未命中输入 ¥2/百万、输出 ¥3/百万），未计入空闲时段折扣及不同模型/服务商差价，实际费用请以所用模型服务商账单为准。',
        },
      },
    })

    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(populatedSummary), { status: 200 })))
    const OverviewComp = clientComponent(OverviewView, overviewSource, 'OverviewView.vue')
    const mounted = mount(h(OverviewComp))
    try {
      await vi.waitFor(() => {
        expect(collectText(mounted.root)).toContain('模型用量与缓存节省')
      })
      // Visible even in pure mode (boss_connector_enabled: false)
      let text = collectText(mounted.root)
      expect(text).toContain('纯净通用模式已启用')
      expect(text).toContain('385,000')
      expect(text).toContain('51.4%')
      expect(text).toContain('¥0.4810')
      expect(text).toContain('¥0.3240')
      expect(text).toContain('未计入空闲时段折扣及不同模型/服务商差价')
      expect(text).toContain('实际费用请以所用模型服务商账单为准')
      expect(text).not.toContain('NaN')

      const sevenDayBtn = findNodes(mounted.root, n => n.tag === 'button' && collectText(n).trim() === '近 7 天')[0]
      sevenDayBtn.props.onClick()
      await Vue.nextTick()
      text = collectText(mounted.root)
      expect(text).toContain('165,000')
      expect(text).toContain('53.3%')
      expect(text).toContain('¥0.2010')
      expect(text).toContain('¥0.1440')
    } finally {
      mounted.unmount()
    }

    // Omitted model_usage (legacy fixture fallback) must not crash or render NaN
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(makeSummary({ model_usage: undefined })), { status: 200 })))
    const fallbackMounted = mount(h(OverviewComp))
    try {
      await vi.waitFor(() => {
        expect(collectText(fallbackMounted.root)).toContain('暂无模型调用记录，完成首次精筛或材料生成后自动统计。')
      })
      expect(collectText(fallbackMounted.root)).not.toContain('NaN')
    } finally {
      fallbackMounted.unmount()
    }
  })
})
