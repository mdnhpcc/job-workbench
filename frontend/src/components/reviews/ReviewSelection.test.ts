import { describe, expect, it, vi } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ID_INJECTION_KEY } from 'element-plus'
import ReviewSelection from './ReviewSelection.vue'
import selectionSource from './ReviewSelection.vue?raw'
import resultSource from './ReviewResult.vue?raw'
import viewSource from '../../views/ScreeningView.vue?raw'
import collectionViewSource from '../../views/CollectionView.vue?raw'
import taskProgressSource from '../collection/TaskProgress.vue?raw'

vi.mock('../../api/client', () => ({ api: vi.fn(async () => []) }))
import { api } from '../../api/client'
import { createReviewBatch, reviewCandidates } from '../../api/reviews'

describe('review launch mode', () => {
  it.each([
    ['production', '启动真实模型筛选', false],
    ['fixture', '启动本地模拟筛选', false],
    ['disabled', '模型筛选已禁用', true],
  ] as const)('renders %s with the right action and disabled gate', async (runtimeMode, label, disabled) => {
    const app = createSSRApp(ReviewSelection, {
      runtimeMode,
      jobs: [{ job_id: 1, job_ref: 'TEST ONLY', title: 'TEST ONLY', company: 'TEST ONLY', city: '深圳', salary: '10-15K', updated_at: '', screened: false }],
      selected: [1],
      mode: 'checked',
      quantity: 1,
      loading: false,
      hideOutOfSalaryRange: false,
      reasoningEffort: 'high',
      isDeepseekOfficial: true,
      error: '',
    })
    app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    const html = await renderToString(app)
    const button = html.match(/<button[^>]*class="[^"]*el-button--primary[^"]*launch-btn[^>]*>[\s\S]*?<\/button>/)?.[0]
    expect(button).toContain(label)
    expect(/<button\b[^>]*\sdisabled(?:[=>\s])/.test(button ?? '')).toBe(disabled)
    expect(html).toContain('隐藏不符合当前月薪范围的历史岗位')
    expect(html).not.toContain('包含已成功岗位，供显式重筛')
    expect(html).not.toContain('搜索岗位编号')
    expect(html).toContain('思考强度（仅 DeepSeek 官方接口生效）')
    expect(html).toContain('深度思考（默认精准）')
    expect(html).toContain('轻量思考（省钱极速）')
    expect(html).toContain('筛选后自动为通过岗位生成招呼语')
    expect(html).toContain('按入库时间从新到旧自动选取尚未筛选过的前 N 个岗位')
  })

  it('hides reasoning effort radio group and shows neutral note when provider is not DeepSeek official', async () => {
    const app = createSSRApp(ReviewSelection, {
      runtimeMode: 'production',
      jobs: [{ job_id: 1, job_ref: 'TEST ONLY', title: 'TEST ONLY', company: 'TEST ONLY', city: '深圳', salary: '10-15K', updated_at: '', screened: false }],
      selected: [1],
      mode: 'quantity',
      quantity: 2,
      loading: false,
      hideOutOfSalaryRange: false,
      reasoningEffort: 'high',
      isDeepseekOfficial: false,
      error: '',
    })
    app.provide(ID_INJECTION_KEY, { prefix: 101, current: 0 })
    const html = await renderToString(app)
    expect(html).not.toContain('深度思考（默认精准）')
    expect(html).not.toContain('轻量思考（省钱极速）')
    expect(html).toContain('当前非 DeepSeek 官方接口，模型将按服务商默认能力运行。')
    expect(html).toContain('筛选后自动为通过岗位生成招呼语')
  })
})

describe('ReviewSelection, ReviewResult, ScreeningView, and CollectionView UI & APIs', () => {
  it('removes search and includeScreened while keeping salary filter and adding colored score tags in ReviewResult', () => {
    expect(selectionSource).toContain('prop="job_id" label="岗位编号"')
    expect(selectionSource).toContain('prop="salary" label="薪资"')
    expect(selectionSource).toContain('label="操作"')
    expect(selectionSource).toContain('详情')
    expect(selectionSource).toContain('隐藏不符合当前月薪范围的历史岗位')
    expect(selectionSource).not.toContain('包含已成功岗位')
    expect(selectionSource).not.toContain('搜索岗位编号')
    expect(selectionSource).not.toContain('el-input ')
    expect(viewSource).toContain('hideOutOfSalaryRange')
    expect(viewSource).not.toContain('includeScreened')
    expect(viewSource).toContain('reviewCandidates(\'\', 50, false, hideOutOfSalaryRange.value)')
    expect(viewSource).toContain('recordsPageSize: 10')
    expect(viewSource).toContain('const recordsPageSize = ref(initialScreeningState.recordsPageSize)')
    expect(viewSource).toContain('changeRecordsPageSize(size: number)')
    expect(viewSource).toContain('@page-size="changeRecordsPageSize"')
    expect(resultSource).toContain('scoreTagType')
    expect(resultSource).toContain('el-tag')
    expect(resultSource).toContain('v-if="records && records.total > 0"')
    expect(resultSource).toContain('layout="total, sizes, prev, pager, next, jumper"')
    expect(resultSource).toContain(':page-sizes="[10, 20, 50]"')
    expect(resultSource).toContain("(e: 'page-size', value: number): void")
    expect(collectionViewSource).toContain('本地卡片薪资过滤（沿用求职偏好）')
    expect(taskProgressSource).toContain("salary_filtered:'薪资跳过'")
    expect(taskProgressSource).toContain('本地薪资过滤')
  })

  it('forwards filter_by_salary query and batch body parameters accurately', async () => {
    await reviewCandidates('Python', 25, false, true)
    expect(vi.mocked(api).mock.calls.at(-1)![0]).toBe(
      '/api/reviews/candidates?search=Python&limit=25&include_screened=false&filter_by_salary=true',
    )

    await createReviewBatch({ mode: 'fake', quantity: 5, search: '', filter_by_salary: true, reasoning_effort: 'low' })
    const call = vi.mocked(api).mock.calls.at(-1)!
    expect(call[0]).toBe('/api/reviews/batches')
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({
      mode: 'fake',
      job_ids: [],
      quantity: 5,
      search: '',
      filter_by_salary: true,
      reasoning_effort: 'low',
    })
  })
})
