import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, ssrContextKey } from 'vue'
import type { Component, VNode } from 'vue'
import { compileScript, compileTemplate, parse } from 'vue/compiler-sfc'
import DiagnosticsView from './DiagnosticsView.vue'
import diagnosticsSource from './DiagnosticsView.vue?raw'
import appSource from '../App.vue?raw'
import routerSource from '../router/index.ts?raw'
import type { OverviewDiagnostics } from '../api/overview'

const routerPushMock = vi.fn()

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPushMock }),
  RouterLink: defineComponent({
    props: { to: [String, Object] },
    setup(props, { slots }) {
      return () => h('a', { href: typeof props.to === 'string' ? props.to : '' }, slots.default?.())
    },
  }),
}))

vi.mock('element-plus', () => {
  const passthrough = (tag = 'div') =>
    defineComponent({
      props: { title: String, description: String, type: String, size: String, effect: String },
      setup(props, { slots, attrs }) {
        return () =>
          h(tag, attrs, [
            props.title ? h('span', props.title) : null,
            props.description ? h('span', props.description) : null,
            slots.title?.(),
            slots.header?.(),
            slots.default?.(),
          ])
      },
    })
  const ElButton = defineComponent({
    props: { size: String, type: String, plain: Boolean, disabled: Boolean, loading: Boolean },
    emits: ['click'],
    setup(_props, { slots, emit, attrs }) {
      return () => h('button', { ...attrs, type: 'button', onClick: () => emit('click') }, slots.default?.())
    },
  })
  const ElPagination = defineComponent({
    props: {
      total: Number,
      pageSize: Number,
      currentPage: Number,
      pageSizes: Array,
      layout: String,
    },
    emits: ['current-change', 'size-change'],
    setup(props, { emit, attrs }) {
      return () =>
        h('div', {
          ...attrs,
          class: ['el-pagination-stub', attrs.class],
          'data-total': String(props.total ?? 0),
          'data-page-size': String(props.pageSize ?? 10),
          'data-current-page': String(props.currentPage ?? 1),
          onCurrentChange: (next: number) => emit('current-change', next),
          onSizeChange: (next: number) => emit('size-change', next),
        })
    },
  })
  return {
    ElAlert: passthrough('div'),
    ElButton,
    ElCard: passthrough('div'),
    ElEmpty: passthrough('div'),
    ElPagination,
    ElSkeleton: passthrough('div'),
    ElTag: passthrough('span'),
  }
})

function clientComponent(component: Component, source: string, filename: string) {
  const { descriptor } = parse(source, { filename })
  const bindings = compileScript(descriptor, { id: filename }).bindings
  const { code, errors } = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: filename,
    compilerOptions: { mode: 'function', bindingMetadata: bindings },
  })
  expect(errors).toEqual([])
  return { ...component, render: new Function('Vue', code)(Vue) }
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

function mount(component: VNode) {
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: tag => node(tag),
    createText: text => node(undefined, text),
    createComment: () => node(),
    setText: (target, text) => { target.text = text },
    setElementText: (target, text) => { target.text = text },
    parentNode: target => target.parent ?? null,
    nextSibling: target => target.parent?.children[target.parent.children.indexOf(target) + 1] ?? null,
    patchProp: (target, key, _, value) => { target.props[key] = value },
    insert(child, parent, anchor) {
      remove(child)
      parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
      child.parent = parent
    },
    remove,
  })
  const root = node()
  const app = renderer.createApp({ render: () => component })
  app.provide(ssrContextKey, {})
  app.mount(root)
  return { root, unmount: () => app.unmount() }
}

function findByTag(root: TestNode, tag: string): TestNode[] {
  return [...(root.tag === tag ? [root] : []), ...root.children.flatMap(child => findByTag(child, tag))]
}

function collectText(root: TestNode): string {
  return (root.text ?? '') + root.children.map(collectText).join('')
}

function makeDiagnostics(overrides: Partial<OverviewDiagnostics> = {}): OverviewDiagnostics {
  return {
    generated_at: '2026-12-20T12:00:00+08:00',
    filters: {
      min_score: 80,
      stale_days: 5,
      gap_scope: 'all_screened',
    },
    funnel: {
      active_jobs: 12,
      screened_jobs: 10,
      passed_jobs: 6,
      early_exit_jobs: 2,
      contacted_jobs: 4,
      replied_jobs: 2,
      interviewable_jobs: 1,
      offer_jobs: 1,
      rejected_jobs: 1,
      awaiting_reply_jobs: 1,
      stale_awaiting_jobs: 1,
      threshold: 65,
      screened_to_passed_rate: 0.6,
      passed_to_contacted_rate: 0.6667,
      contacted_to_replied_rate: 0.5,
      replied_to_interviewable_rate: 0.5,
      contacted_to_interviewable_rate: 0.25,
    },
    platform_breakdown: [
      {
        platform: 'boss',
        active_jobs: 8,
        screened_jobs: 7,
        passed_jobs: 4,
        contacted_jobs: 3,
        replied_jobs: 2,
        interviewable_jobs: 1,
        offer_jobs: 1,
        rejected_jobs: 0,
        pass_rate: 0.5714,
        reply_rate: 0.6667,
        interview_rate: 0.3333,
      },
      {
        platform: 'liepin',
        active_jobs: 4,
        screened_jobs: 3,
        passed_jobs: 2,
        contacted_jobs: 1,
        replied_jobs: 0,
        interviewable_jobs: 0,
        offer_jobs: 0,
        rejected_jobs: 1,
        pass_rate: 0.6667,
        reply_rate: 0,
        interview_rate: 0,
      },
    ],
    high_score_rejections: {
      min_score: 80,
      stale_days: 5,
      total_count: 2,
      rejected_count: 1,
      stale_no_reply_count: 1,
      high_score_contacted_total: 4,
      items: [
        {
          job_id: 101,
          review_item_id: 1001,
          company: '虚构云智科技',
          title: '高级 Python 工程师',
          city: '广州',
          salary: '20-30K',
          platform: 'liepin',
          base_score: 88,
          final_score: 92,
          total_adjustment: 4,
          scores: {
            core_responsibility_match: 40,
            transferable_capability: 22,
            hard_requirements_match: 13,
            tools_industry_match: 13,
          },
          diagnosis_kind: 'rejected',
          followup_status: 'rejected',
          board_status: 'rejected',
          status_updated_at: '2026-12-18T10:00:00+08:00',
          days_waiting: 2,
          primary_reason: '经验高度匹配，可能受岗位编排缺口影响。',
          jd_hard_gaps: ['熟悉 K8s'],
          bottom_line_triggered: false,
        },
        {
          job_id: 102,
          review_item_id: 1002,
          company: '虚构星河数据',
          title: '后端架构师',
          city: '深圳',
          salary: '25-35K',
          platform: 'boss',
          base_score: 84,
          final_score: 82,
          total_adjustment: -2,
          scores: {
            core_responsibility_match: 38,
            transferable_capability: 20,
            hard_requirements_match: 13,
            tools_industry_match: 13,
          },
          diagnosis_kind: 'stale_no_reply',
          followup_status: 'awaiting_reply',
          board_status: 'awaiting_reply',
          status_updated_at: '2026-12-13T10:00:00+08:00',
          days_waiting: 7,
          primary_reason: '核心后端匹配良好。',
          jd_hard_gaps: ['Go 语言经验'],
          bottom_line_triggered: true,
        },
      ],
    },
    hard_gap_diagnostics: {
      scope: 'all_screened',
      sampled_jobs: 10,
      jobs_with_gaps: 4,
      unique_gap_count: 22,
      items: [
        {
          gap_key: '熟悉k8s',
          label: '熟悉 K8s',
          aliases: ['熟悉 kubernetes(k8s)'],
          job_count: 3,
          share: 0.3,
          rejected_or_stale_count: 2,
          jobs: [
            {
              job_id: 101,
              company: '虚构云智科技',
              title: '高级 Python 工程师',
              platform: 'liepin',
              base_score: 88,
              final_score: 92,
              followup_status: 'rejected',
              board_status: 'rejected',
              diagnosis_kind: 'rejected',
              matched_gap_text: '熟悉 K8s',
            },
          ],
        },
      ],
    },
    ...overrides,
  }
}

afterEach(() => {
  routerPushMock.mockReset()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('DiagnosticsView & navigation wiring', () => {
  it('registers 7 navigation routes with /diagnostics between /board and /settings and has sidebar icon', () => {
    const titleMatches = routerSource.match(/meta:\s*\{\s*title:/g) ?? []
    expect(titleMatches.length).toBe(7)
    const boardIdx = routerSource.indexOf("path: '/board'")
    const diagIdx = routerSource.indexOf("path: '/diagnostics'")
    const settingsIdx = routerSource.indexOf("path: '/settings'")
    expect(boardIdx).toBeGreaterThan(-1)
    expect(diagIdx).toBeGreaterThan(boardIdx)
    expect(settingsIdx).toBeGreaterThan(diagIdx)
    expect(appSource).toContain("item.path === '/diagnostics'")
  })

  it('loads default filters, renders funnel/platforms/rejections/gaps, refetches on toggle, expands gap in-place, and navigates to board focus', async () => {
    const requestedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        requestedUrls.push(String(input))
        return new Response(JSON.stringify(makeDiagnostics()), { status: 200 })
      }),
    )

    const comp = clientComponent(DiagnosticsView, diagnosticsSource, 'DiagnosticsView.vue')
    const { root, unmount } = mount(h(comp))

    try {
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('投递漏斗与分平台转化')
      })
      expect(requestedUrls[0]).toBe(
        'http://127.0.0.1:8000/api/overview/diagnostics?min_score=80&stale_days=5&gap_scope=all_screened',
      )

      const text = collectText(root)
      expect(text).toContain('精筛→通过 60.0%')
      expect(text).toContain('联系→回复 50.0%')
      expect(text).toContain('已拿 Offer')
      expect(text).toContain('Offer')
      expect(text).toContain('BOSS直聘')
      expect(text).toContain('猎聘')
      expect(text).toContain('匹配分 88')
      expect(text).toContain('综合分 92')
      expect(text).toContain('被拒绝')
      expect(text).toContain('已等 7 天未回')
      expect(text).toContain('触发底线')
      expect(text).toContain('仅展示前 1 类')
      expect(text).toContain('熟悉 K8s')
      expect(text).toContain('合并表述：熟悉 kubernetes(k8s)')

      const findBtn = (label: string) =>
        findByTag(root, 'button').find(b => collectText(b).trim() === label)

      findBtn('75')!.props.onClick()
      await vi.waitFor(() => {
        expect(requestedUrls).toContain(
          'http://127.0.0.1:8000/api/overview/diagnostics?min_score=75&stale_days=5&gap_scope=all_screened',
        )
      })

      findBtn('3天')!.props.onClick()
      await vi.waitFor(() => {
        expect(requestedUrls).toContain(
          'http://127.0.0.1:8000/api/overview/diagnostics?min_score=75&stale_days=3&gap_scope=all_screened',
        )
      })

      findBtn('高分被拒与未回')!.props.onClick()
      await vi.waitFor(() => {
        expect(requestedUrls).toContain(
          'http://127.0.0.1:8000/api/overview/diagnostics?min_score=75&stale_days=3&gap_scope=high_score_rejected',
        )
      })

      // Expand gap cluster row in-place
      const gapTrigger = findByTag(root, 'button').find(b => collectText(b).includes('命中 3 岗'))
      expect(gapTrigger).toBeTruthy()
      gapTrigger!.props.onClick()
      await vi.waitFor(() => {
        expect(collectText(root)).toContain('原文：熟悉 K8s')
      })
      const expandedText = collectText(root)
      expect(expandedText).toContain('虚构云智科技 · 高级 Python 工程师')
      expect(expandedText).toContain('匹配分 88 / 综合分 92')

      // Click 去看板查看 inside the expanded gap row (last such button)
      const goBoardBtns = findByTag(root, 'button').filter(b => collectText(b).trim() === '去看板查看')
      expect(goBoardBtns.length).toBe(3)
      goBoardBtns[goBoardBtns.length - 1].props.onClick()
      expect(routerPushMock).toHaveBeenCalledWith('/board?status=rejected&focus=101')
    } finally {
      unmount()
    }
  })

  it('renders empty state and error alert cleanly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify(
            makeDiagnostics({
              funnel: {
                active_jobs: 0,
                screened_jobs: 0,
                passed_jobs: 0,
                early_exit_jobs: 0,
                contacted_jobs: 0,
                replied_jobs: 0,
                interviewable_jobs: 0,
                rejected_jobs: 0,
                awaiting_reply_jobs: 0,
                stale_awaiting_jobs: 0,
                threshold: 65,
                screened_to_passed_rate: 0,
                passed_to_contacted_rate: 0,
                contacted_to_replied_rate: 0,
                replied_to_interviewable_rate: 0,
                contacted_to_interviewable_rate: 0,
              },
              platform_breakdown: [],
              high_score_rejections: {
                min_score: 80,
                stale_days: 5,
                total_count: 0,
                rejected_count: 0,
                stale_no_reply_count: 0,
                high_score_contacted_total: 0,
                items: [],
              },
              hard_gap_diagnostics: {
                scope: 'all_screened',
                sampled_jobs: 0,
                jobs_with_gaps: 0,
                unique_gap_count: 0,
                items: [],
              },
            }),
          ),
          { status: 200 },
        ),
      ),
    )

    const comp = clientComponent(DiagnosticsView, diagnosticsSource, 'DiagnosticsView.vue')
    const emptyMounted = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(emptyMounted.root)).toContain('暂无在招或已精筛岗位数据')
      })
      expect(findByTag(emptyMounted.root, 'a').map(a => a.props.href)).toEqual(['/jobs', '/screening'])
    } finally {
      emptyMounted.unmount()
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({ error: { code: 'DIAG_FAILED', message: '诊断接口暂时不可用' } }),
            { status: 500 },
          ),
      ),
    )
    const errMounted = mount(h(comp))
    try {
      await vi.waitFor(() => {
        expect(collectText(errMounted.root)).toContain('诊断接口暂时不可用')
      })
    } finally {
      errMounted.unmount()
    }
  })

  it('paginates high_score_rejections with page size 10/20 and resets page to 1 when filters change', async () => {
    const items = Array.from({ length: 15 }, (_, idx) => {
      const no = idx + 1
      return {
        job_id: 200 + no,
        review_item_id: 2000 + no,
        company: `虚构分页公司${String(no).padStart(2, '0')}`,
        title: `分页岗位${String(no).padStart(2, '0')}`,
        city: '深圳',
        salary: '20-30K',
        platform: 'boss',
        base_score: 85,
        final_score: 85,
        total_adjustment: 0,
        scores: {
          core_responsibility_match: 40,
          transferable_capability: 20,
          hard_requirements_match: 13,
          tools_industry_match: 12,
        },
        diagnosis_kind: 'rejected' as const,
        followup_status: 'rejected',
        board_status: 'rejected' as const,
        status_updated_at: '2026-12-18T10:00:00+08:00',
        days_waiting: 2,
        primary_reason: `原因${no}`,
        jd_hard_gaps: [],
        bottom_line_triggered: false,
      }
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify(
            makeDiagnostics({
              high_score_rejections: {
                min_score: 80,
                stale_days: 5,
                total_count: 15,
                rejected_count: 15,
                stale_no_reply_count: 0,
                high_score_contacted_total: 15,
                items,
              },
            }),
          ),
          { status: 200 },
        ),
      ),
    )

    const comp = clientComponent(DiagnosticsView, diagnosticsSource, 'DiagnosticsView.vue')
    const { root, unmount } = mount(h(comp))
    const findPagination = () =>
      findByTag(root, 'div').find(d => {
        const cls = d.props.class
        return Array.isArray(cls) ? cls.includes('el-pagination-stub') : String(cls ?? '').includes('el-pagination-stub')
      })

    try {
      await vi.waitFor(() => {
        expect(findPagination()).toBeDefined()
      })
      const p1 = findPagination()!
      expect(p1.props['data-total']).toBe('15')
      expect(p1.props['data-page-size']).toBe('10')
      expect(p1.props['data-current-page']).toBe('1')
      const page1Text = collectText(root)
      expect(page1Text).toContain('分页岗位01')
      expect(page1Text).toContain('分页岗位10')
      expect(page1Text).not.toContain('分页岗位11')

      // Page 2 shows items 11~15
      p1.props.onCurrentChange(2)
      await vi.waitFor(() => {
        expect(findPagination()?.props['data-current-page']).toBe('2')
      })
      const page2Text = collectText(root)
      expect(page2Text).toContain('分页岗位11')
      expect(page2Text).toContain('分页岗位15')
      expect(page2Text).not.toContain('分页岗位01')

      // Change size to 20 resets to page 1 and shows all 15 items
      findPagination()!.props.onSizeChange(20)
      await vi.waitFor(() => {
        expect(findPagination()?.props['data-page-size']).toBe('20')
        expect(findPagination()?.props['data-current-page']).toBe('1')
      })
      const allText = collectText(root)
      expect(allText).toContain('分页岗位01')
      expect(allText).toContain('分页岗位15')

      // Back to page size 10 and page 2, then toggle min_score -> resets to page 1
      findPagination()!.props.onSizeChange(10)
      await vi.waitFor(() => {
        expect(findPagination()?.props['data-page-size']).toBe('10')
      })
      findPagination()!.props.onCurrentChange(2)
      await vi.waitFor(() => {
        expect(findPagination()?.props['data-current-page']).toBe('2')
      })

      const findBtn = (label: string) =>
        findByTag(root, 'button').find(b => collectText(b).trim() === label)
      findBtn('75')!.props.onClick()
      await vi.waitFor(() => {
        expect(findPagination()?.props['data-current-page']).toBe('1')
      })

      // Switch to page 2 again, then toggle stale_days -> resets to page 1
      findPagination()!.props.onCurrentChange(2)
      await vi.waitFor(() => {
        expect(findPagination()?.props['data-current-page']).toBe('2')
      })
      findBtn('3天')!.props.onClick()
      await vi.waitFor(() => {
        expect(findPagination()?.props['data-current-page']).toBe('1')
      })
    } finally {
      unmount()
    }
  })
})
