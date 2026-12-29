import { expect, it, vi } from 'vitest'
import { createRenderer, h, nextTick } from 'vue'
import { renderToString } from 'vue/server-renderer'
import AdvancedSettings from './AdvancedSettings.vue'
import CollectionView from '../../views/CollectionView.vue'
import type { CollectionSettings, SearchSnapshot } from '../../types/collection'

const handles = vi.hoisted(() => ({
  fields: new Map<string, { props: Record<string, unknown>; update: (value: unknown) => void }>(),
  createButton: () => {},
  createTask: vi.fn(),
  currentTask: vi.fn(),
  getConfig: vi.fn(),
  results: vi.fn(),
}))

vi.mock('../../api/collection', () => ({
  createCollectionTask: handles.createTask,
  currentCollectionTask: handles.currentTask,
  getCollectionConfig: handles.getConfig,
  collectionResults: handles.results,
  collectionResultSummaries: handles.results,
  collectionJobDetail: vi.fn(),
}))
vi.mock('../../api/settings', () => ({
  BOSS_ACTIVITY_EVENT: 'job-workbench:boss-activity-changed',
  ACTIVITY_PLATFORM_CHANGE_EVENT: 'job-workbench:activity-platform-changed',
  WORKSPACE_MODE_EVENT: 'job-workbench:workspace-mode-changed',
  getChromeCdpConfig: vi.fn(async () => null),
  getRiskCooldown: vi.fn(async () => null),
  clearRiskCooldown: vi.fn(async () => ({ active: false, remaining_seconds: 0, remaining_minutes: 0, module: '', reason_code: '', triggered_at: '', expires_at: '', message: '' })),
  getWorkspaceMode: vi.fn(async () => ({ boss_connector_enabled: true, source: 'auto_detected', updated_at: '' })),
  notifyActivityPlatformChanged: vi.fn(),
  notifyBossActivityChanged: vi.fn(),
}))
vi.mock('./SearchForm.vue', () => ({ default: { render: () => null } }))
vi.mock('./TaskProgress.vue', () => ({ default: { render: () => null } }))
vi.mock('./CollectionResults.vue', () => ({ default: { render: () => null } }))
vi.mock('./JobDetailDialog.vue', () => ({ default: { render: () => null } }))
vi.mock('element-plus', async () => {
  const { defineComponent, h } = await import('vue')
  const wrapper = defineComponent({
    setup(_props, { slots }) { return () => h('wrapper', slots.default?.()) },
  })
  const control = defineComponent({
    props: { modelValue: {}, disabled: Boolean, min: Number, max: Number, step: Number },
    emits: ['update:modelValue'],
    setup(props, { attrs, emit }) {
      const label = attrs['aria-label']
      if (typeof label === 'string') {
        handles.fields.set(label, { props, update: value => emit('update:modelValue', value) })
      }
      return () => h('control')
    },
  })
  const button = defineComponent({
    emits: ['click'],
    setup(_props, { slots, emit }) {
      return () => {
        const children = slots.default?.()
        if (children?.[0].children === '创建本地任务') handles.createButton = () => emit('click')
        return h('button', children)
      }
    },
  })
  return {
    ElCollapse: wrapper, ElCollapseItem: wrapper, ElForm: wrapper, ElFormItem: wrapper,
    ElInputNumber: control, ElInput: control, ElSwitch: control, ElSelect: wrapper, ElOption: wrapper,
    ElAlert: wrapper, ElCard: wrapper, ElButton: button, ElMessage: { success: vi.fn(), error: vi.fn() },
  }
})

type TestNode = { children: TestNode[]; parent?: TestNode }

it('uses safe defaults for a legacy snapshot and submits the actual switch and interval values', async () => {
  const legacySettings = {
    max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150,
  }
  const defaults: CollectionSettings = {
    ...legacySettings,
    refresh_existing_jobs: false,
    refresh_encounter_interval: 5,
    skip_headhunter: false,
    skip_daily_or_hourly: false,
    skip_inactive_hr: false,
  }
  const legacy = {
    id: 'legacy', status: 'completed', settings: legacySettings,
    search: {
      filter_version: 2, keywords: ['Python'], cities: ['广州'], salary_band: null, accepted_types: [],
      experience: [], education: [], company_size: [], connector_mode: 'fixture',
    },
  }
  handles.getConfig.mockResolvedValue({ cities: { 广州: '101280100' }, options: {}, defaults })
  handles.currentTask.mockResolvedValue(legacy)
  handles.results.mockResolvedValue([])
  handles.createTask.mockResolvedValue({ ...legacy, id: 'new', status: 'pending' })
  const node = (): TestNode => ({ children: [] })
  const renderer = createRenderer<TestNode, TestNode>({
    createElement: node, createText: node, createComment: node,
    setText: () => {}, setElementText: () => {}, patchProp: () => {},
    parentNode: child => child.parent ?? null, nextSibling: () => null,
    insert: (child, parent) => { parent.children.push(child); child.parent = parent },
    remove: () => {},
  })
  const root = node()
  renderer.render(h(CollectionView), root)
  try {
    await vi.waitFor(() => expect(handles.results).toHaveBeenCalledWith('legacy'))
    await nextTick()
    const refresh = handles.fields.get('更新已入库岗位')!
    const interval = handles.fields.get('遇见更新间隔')!
    const skipHeadhunter = handles.fields.get('跳过猎头/代招岗位')!
    const skipDailyHourly = handles.fields.get('跳过日结/时薪岗位')!
    const skipInactiveHr = handles.fields.get('跳过长期不活跃岗位')!
    expect(refresh.props.modelValue).toBe(false)
    expect(skipHeadhunter.props.modelValue).toBe(false)
    expect(skipDailyHourly.props.modelValue).toBe(false)
    expect(skipInactiveHr.props.modelValue).toBe(false)
    expect(interval.props).toMatchObject({ modelValue: 5, disabled: true, min: 3, max: 20, step: 1 })

    refresh.update(true)
    skipHeadhunter.update(true)
    skipDailyHourly.update(true)
    skipInactiveHr.update(true)
    await nextTick()
    expect(interval.props.disabled).toBe(false)
    interval.update(3)
    await nextTick()
    expect(interval.props.modelValue).toBe(3)
    for (const invalid of [0, 2, 21, 3.5, undefined]) {
      interval.update(invalid)
      await nextTick()
      expect(interval.props.modelValue).toBe(3)
    }
    interval.update(20)
    await nextTick()
    expect(interval.props.modelValue).toBe(20)
    refresh.update(false)
    await nextTick()
    expect(interval.props.disabled).toBe(true)
    refresh.update(true)
    await nextTick()

    handles.createButton()
    expect(handles.createTask).toHaveBeenCalledWith(
      expect.objectContaining({ keywords: ['Python'] }),
      { ...defaults, refresh_existing_jobs: true, refresh_encounter_interval: 20, skip_headhunter: true, skip_daily_or_hourly: true, skip_inactive_hr: true },
    )
    expect(legacy.settings).toEqual(legacySettings)
  } finally {
    renderer.render(null, root)
  }
})

it('hides filter_irrelevant_titles switch and explanation for all four platforms including 51job', async () => {
  const baseSearch: SearchSnapshot = {
    filter_version: 2,
    keywords: ['Python'],
    cities: ['广州'],
    salary_band: null,
    accepted_types: [],
    experience: [],
    education: [],
    company_size: [],
    connector_mode: 'chrome',
    cdp_url: 'http://127.0.0.1:9223',
  }
  const baseSettings: CollectionSettings = {
    max_batches_per_combo: 3,
    delay_multiplier: 1,
    daily_list_limit: 20,
    daily_detail_limit: 120,
    refresh_existing_jobs: false,
    refresh_encounter_interval: 5,
    skip_headhunter: false,
    skip_daily_or_hourly: false,
    skip_inactive_hr: false,
  }

  for (const platform of ['boss', 'liepin', '51job', 'zhilian'] as const) {
    handles.fields.clear()
    const html = await renderToString(h(AdvancedSettings, {
      platform,
      modelValue: { ...baseSettings },
      search: { ...baseSearch },
    }))
    expect(html).not.toContain('过滤标题不相关岗位')
    expect(html).not.toContain('51job 搜词容易混入其他行业岗位')
    expect(handles.fields.has('过滤标题不相关岗位')).toBe(false)
    if (platform === '51job') {
      expect(html).not.toContain('跳过长期不活跃岗位')
    }
  }
})
