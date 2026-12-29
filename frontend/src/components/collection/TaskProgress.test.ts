import { renderToString } from 'vue/server-renderer'
import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import type { CollectionTask, SearchOptions } from '../../types/collection'
import TaskProgress from './TaskProgress.vue'
import taskProgressSource from './TaskProgress.vue?raw'
import collectionViewSource from '../../views/CollectionView.vue?raw'

const options: SearchOptions = {
  accepted_types: [], salary_band: [], experience: [], education: [], company_size: [],
}

async function renderStopReason(stopReason: string) {
  const task: CollectionTask = {
    id: 'test-only', platform: 'boss', fixture_id: 'local-basic', status: 'failed',
    search: {
      filter_version: 2, keywords: ['合成关键词'], cities: ['深圳'],
      accepted_types: [], salary_band: null, experience: [], education: [], company_size: [],
    },
    settings: { max_batches_per_combo: 1, delay_multiplier: 1, daily_list_limit: 1, daily_detail_limit: 1 },
    progress: { combinations: [], completed_batches: 0, total_batches: 1, quota_date: '', list_used: 0, detail_used: 0 },
    counts: {}, created_at: '', updated_at: '', stop_reason: stopReason,
  }
  return renderToString(h(TaskProgress, { task, options }))
}

describe('collection task stop reason', () => {
  it.each([
    ['BOSS_FILTER_UNVERIFIABLE:scale', '无法核实平台实际选中条件（公司规模），已安全停止'],
    ['BOSS_FILTER_MISMATCH:jobType', '平台实际选中条件与任务条件不一致（求职类型），已安全停止'],
    [
      'BOSS_FILTER_MISMATCH:keyword,city,salary|BOSS_FILTER_UNVERIFIABLE:experience,degree',
      '平台实际选中条件与任务条件不一致（关键词、城市、薪资待遇），无法核实平台实际选中条件（工作经验、学历要求），已安全停止',
    ],
    ['BOSS_FILTER_UNVERIFIABLE', '无法核实平台实际选中条件，已安全停止'],
    ['BOSS_FILTER_MISMATCH', '平台实际选中条件与任务条件不一致，已安全停止'],
    ['safety_captcha', '检测到明确安全验证，采集已停止；请在浏览器中人工处理'],
    ['safety_login_required', 'BOSS 直聘登录状态已失效，请重新登录后再采集'],
    ['safety_rate_limit', '触发平台访问频率提醒，已安全停止，请稍后再试'],
    ['consecutive_detail_timeouts', '连续 3 个岗位详情页加载超时，已安全中断（可点击「继续原任务」接着采集）'],
    ['process_restarted', '服务重启导致任务中断，可点击「继续原任务」接着采集'],
    ['connector_terminal:CDP_TIMEOUT:navigate:2026-12-15T10:00:33.076+00:00', '页面加载超时导致连接中断，可点击「继续原任务」接着采集'],
    ['connector_terminal:CDP_DISCONNECTED:navigate:2026-12-15T10:00:33.076+00:00', '浏览器调试连接已断开，请确认专用 Chrome 窗口仍在运行后重试或继续'],
    ['batch_limit_end_unknown', '已按本次设定的批次上限采集完成（平台列表可能仍有更多岗位）'],
    ['list_no_progress_end_unknown', '等待内未加载出更多新岗位，已暂停（可点击「继续原任务」重试）'],
    ['', '无'],
  ])('renders %s for the user', async (reason, message) => {
    const html = await renderStopReason(reason)
    expect(html).toContain(`停止原因：${message}`)
    expect(html).not.toContain('test-only')
    expect(html).not.toContain('task-id')
  })

  it('omits internal task-id from TaskProgress and shows salary-filter explanation in CollectionView', () => {
    expect(taskProgressSource).not.toContain('task-id')
    expect(taskProgressSource).not.toContain('{{task.id}}')
    expect(collectionViewSource).toContain('class="salary-filter-explain"')
    expect(collectionViewSource).toContain('列表卡片与详情明文薪资均会校验')
    expect(collectionViewSource).toContain('collectionStopReasonLabel')
    expect(collectionViewSource).toContain('起薪（下限）')
    expect(collectionViewSource).toContain('候选人资料 → 求职偏好')
  })

  it('renders skip_inactive_hr extra filter label, inactive_hr_filtered metric when active, and duplicates count', async () => {
    const task: CollectionTask = {
      id: 'test-only', platform: 'boss', fixture_id: 'local-basic', status: 'completed',
      search: {
        filter_version: 2, keywords: ['后端'], cities: ['深圳'],
        accepted_types: [], salary_band: null, experience: [], education: [], company_size: [],
      },
      settings: {
        max_batches_per_combo: 1, delay_multiplier: 1, daily_list_limit: 10, daily_detail_limit: 10,
        skip_headhunter: true, skip_inactive_hr: true,
      },
      progress: { combinations: [], completed_batches: 1, total_batches: 1, quota_date: '2026-12-20', list_used: 1, detail_used: 2 },
      counts: { batches: 1, scanned: 10, duplicates: 3, filtered: 4, inactive_hr_filtered: 2, detail_success: 3 },
      created_at: '', updated_at: '', stop_reason: 'confirmed_site_end',
    }
    const html = await renderToString(h(TaskProgress, { task, options }))
    expect(html).toContain('跳过猎头/代招、跳过长期不活跃岗位')
    expect(html).toContain('重复遇见')
    expect(html).toContain('>3<')
    expect(html).toContain('不活跃跳过')
    expect(html).toContain('>2<')

    // Legacy task without skip_inactive_hr or inactive_hr_filtered hides the extra metric card
    const legacyTask: CollectionTask = {
      ...task,
      settings: { max_batches_per_combo: 1, delay_multiplier: 1, daily_list_limit: 10, daily_detail_limit: 10 },
      counts: { batches: 1, scanned: 5, duplicates: 1, filtered: 1, detail_success: 3 },
    }
    const legacyHtml = await renderToString(h(TaskProgress, { task: legacyTask, options }))
    expect(legacyHtml).not.toContain('跳过长期不活跃岗位')
    expect(legacyHtml).not.toContain('不活跃跳过')
  })

  it('renders liepin platform badge, frozen single-select summary, unavailable metric label, and liepin stop reasons', async () => {
    const task: CollectionTask = {
      id: 'lp-test-only', platform: 'liepin', fixture_id: 'local-basic', status: 'paused',
      search: {
        filter_version: 2, keywords: ['后端'], cities: ['深圳'],
        accepted_types: [], salary_band: null, experience: [], education: [], company_size: [],
        liepin_filters: { salaryCode: '2', workYearCode: '1$3', eduLevel: null, sortType: '2' },
      },
      settings: {
        max_batches_per_combo: 2, delay_multiplier: 1, daily_list_limit: 15, daily_detail_limit: 40,
        skip_headhunter: true, skip_inactive_hr: true,
      },
      progress: { combinations: [], completed_batches: 1, total_batches: 2, quota_date: '2026-12-26', list_used: 1, detail_used: 3 },
      counts: { batches: 1, scanned: 8, duplicates: 1, filtered: 2, detail_unavailable: 5, detail_success: 1 },
      created_at: '', updated_at: '', stop_reason: 'liepin_login_wall_consecutive',
    }
    const html = await renderToString(h(TaskProgress, { task, options }))
    expect(html).toContain('猎聘')
    expect(html).toContain('页面年薪：10-15万')
    expect(html).toContain('经验：1-3年')
    expect(html).toContain('学历：不限')
    expect(html).toContain('排序：最新')
    expect(html).toContain('不可用跳过')
    expect(html).not.toContain('停招跳过')
    expect(html).not.toContain('跳过长期不活跃岗位')
    expect(html).not.toContain('不活跃跳过')
    expect(html).toContain('连续 5 个猎聘岗位触发登录墙')

    const loginTask: CollectionTask = { ...task, status: 'failed', stop_reason: 'safety_login_required' }
    const loginHtml = await renderToString(h(TaskProgress, { task: loginTask, options }))
    expect(loginHtml).toContain('猎聘登录状态已失效，请重新登录后再采集')
  })

  it('renders 51job and zhilian summaries cleanly without 搜索不限 or BOSS-only labels', async () => {
    const job51Task: CollectionTask = {
      id: 'j51-test-only', platform: '51job', fixture_id: 'local-basic', status: 'completed',
      search: {
        filter_version: 2, keywords: ['Python'], cities: ['广州'],
        accepted_types: [], salary_band: null, experience: [], education: [], company_size: [],
      },
      settings: {
        max_batches_per_combo: 3, delay_multiplier: 1, daily_list_limit: 20, daily_detail_limit: 120,
        skip_headhunter: true, skip_inactive_hr: true,
      },
      progress: { combinations: [], completed_batches: 1, total_batches: 3, quota_date: '2026-12-27', list_used: 1, detail_used: 2 },
      counts: { batches: 1, scanned: 4, filtered: 1, detail_unavailable: 1, detail_success: 2, qualified_new: 2 },
      created_at: '', updated_at: '', stop_reason: 'job51_transient_timeout',
    }
    const job51Html = await renderToString(h(TaskProgress, { task: job51Task, options }))
    expect(job51Html).toContain('前程无忧')
    expect(job51Html).toContain('Python · 广州 · 本地薪资过滤：不限')
    expect(job51Html).toContain('额外过滤：跳过猎头/代招')
    expect(job51Html).not.toContain('过滤标题不相关岗位')
    expect(job51Html).not.toContain('搜索不限')
    expect(job51Html).not.toContain('跳过长期不活跃岗位')
    expect(job51Html).not.toContain('不活跃跳过')
    expect(job51Html).toContain('不可用跳过')
    expect(job51Html).not.toContain('停招跳过')
    expect(job51Html).toContain('前程无忧请求临时超时')

    const job51OffHtml = await renderToString(h(TaskProgress, {
      task: { ...job51Task, settings: { ...job51Task.settings, filter_irrelevant_titles: false } },
      options,
    }))
    expect(job51OffHtml).not.toContain('过滤标题不相关岗位')

    const job51LegacyOnHtml = await renderToString(h(TaskProgress, {
      task: { ...job51Task, settings: { ...job51Task.settings, filter_irrelevant_titles: true } },
      options,
    }))
    expect(job51LegacyOnHtml).toContain('跳过猎头/代招、过滤标题不相关岗位')

    const zhilianTask: CollectionTask = {
      id: 'zl-test-only', platform: 'zhilian', fixture_id: 'local-basic', status: 'failed',
      search: {
        filter_version: 2, keywords: ['后端'], cities: ['北京'],
        accepted_types: [], salary_band: null, experience: [], education: [], company_size: [],
      },
      settings: {
        max_batches_per_combo: 3, delay_multiplier: 1, daily_list_limit: 20, daily_detail_limit: 100,
        skip_inactive_hr: true, filter_irrelevant_titles: true,
      },
      progress: { combinations: [], completed_batches: 1, total_batches: 3, quota_date: '2026-12-27', list_used: 1, detail_used: 2 },
      counts: { batches: 1, scanned: 3, detail_unavailable: 1, detail_success: 2, qualified_new: 2 },
      created_at: '', updated_at: '', stop_reason: 'ZHILIAN_SEARCH_SUBMIT_FAILED:button_missing',
    }
    const zhilianHtml = await renderToString(h(TaskProgress, { task: zhilianTask, options }))
    expect(zhilianHtml).toContain('智联招聘')
    expect(zhilianHtml).toContain('后端 · 北京 · 本地薪资过滤：不限 · 额外过滤：无')
    expect(zhilianHtml).not.toContain('搜索不限')
    expect(zhilianHtml).not.toContain('过滤标题不相关岗位')
    expect(zhilianHtml).not.toContain('跳过长期不活跃岗位')
    expect(zhilianHtml).toContain('不可用跳过')
    expect(zhilianHtml).toContain('智联招聘搜索提交失败，已安全停止')

    // With official multi-select filters selected, TaskProgress renders localized Chinese filter summaries
    const job51FilteredHtml = await renderToString(h(TaskProgress, {
      task: {
        ...job51Task,
        search: {
          ...job51Task.search,
          job51_filters: {
            salary: ['201', '06', '07'],
            workYear: ['02', '03'],
            degree: ['04'],
            jobType: ['01'],
            companyType: ['05'],
            companySize: ['03'],
          },
        },
      },
      options,
    }))
    expect(job51FilteredHtml).toContain('月薪：8千以下、0.8-1万、1-1.5万')
    expect(job51FilteredHtml).toContain('工作年限：1-3年、3-5年')
    expect(job51FilteredHtml).toContain('学历：本科')
    expect(job51FilteredHtml).toContain('工作类型：全职')
    expect(job51FilteredHtml).toContain('公司性质：民营')
    expect(job51FilteredHtml).toContain('公司规模：150-500人')

    // Backward compatibility: legacy string salary snapshots ("06", "03", "07,08", "") render safely
    const job51LegacySingleHtml = await renderToString(h(TaskProgress, {
      task: {
        ...job51Task,
        search: {
          ...job51Task.search,
          job51_filters: {
            salary: '03' as unknown as string[],
            workYear: [],
            degree: [],
            jobType: [],
            companyType: [],
            companySize: [],
          },
        },
      },
      options,
    }))
    expect(job51LegacySingleHtml).toContain('月薪：3-4.5千')

    const job51LegacyCommaHtml = await renderToString(h(TaskProgress, {
      task: {
        ...job51Task,
        search: {
          ...job51Task.search,
          job51_filters: {
            salary: '07,08' as unknown as string[],
            workYear: [],
            degree: [],
            jobType: [],
            companyType: [],
            companySize: [],
          },
        },
      },
      options,
    }))
    expect(job51LegacyCommaHtml).toContain('月薪：1-1.5万、1.5-2万')

    const zhilianFilteredHtml = await renderToString(h(TaskProgress, {
      task: {
        ...zhilianTask,
        search: {
          ...zhilianTask.search,
          zhilian_filters: {
            sl: '10001,15000',
            el: ['4', '3'],
            we: ['-1', '0103'],
            ct: ['5', '6;10'],
            fs: ['7'],
            cs: ['3'],
            et: ['2'],
          },
        },
      },
      options,
    }))
    expect(zhilianFilteredHtml).toContain('薪资：10K-15K')
    expect(zhilianFilteredHtml).toContain('学历：本科、硕士')
    expect(zhilianFilteredHtml).toContain('经验：经验不限、1-3年')
    expect(zhilianFilteredHtml).toContain('公司性质：民营、机关/事业单位')
    expect(zhilianFilteredHtml).toContain('融资阶段：已上市')
    expect(zhilianFilteredHtml).toContain('公司人数：100-299人')
    expect(zhilianFilteredHtml).toContain('工作性质：全职')
  })
})
