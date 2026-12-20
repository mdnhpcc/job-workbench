import { renderToString } from 'vue/server-renderer'
import { createSSRApp, h } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ID_INJECTION_KEY } from 'element-plus'
import type { CollectionJobDetail, CollectionResultSummary, CollectionSettings, SearchSnapshot } from '../../types/collection'
import AdvancedSettings from './AdvancedSettings.vue'
import CollectionResults from './CollectionResults.vue'
import JobDetailDialog from './JobDetailDialog.vue'

const inputProps = vi.hoisted(() => [] as { min: number; max: number; modelValue: number }[])

vi.mock('element-plus', async (importOriginal) => {
  const original = await importOriginal<typeof import('element-plus')>()
  const { defineComponent, h } = await import('vue')
  type CellSlot = (scope: { row: Record<string, unknown>; $index: number }) => import('vue').VNodeChild
  const wrapper = defineComponent({ setup: (_, { slots }) => () => slots.default?.() })
  const input = defineComponent({
    props: { min: { type: Number, required: true }, max: { type: Number, required: true }, modelValue: { type: Number, required: true } },
    setup({ min, max, modelValue }) {
      inputProps.push({ min, max, modelValue })
      return () => null
    },
  })
  const dialog = defineComponent({
    props: { modelValue: { type: Boolean, default: false } },
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-dialog-stub' }, slots.default?.()) : null)
    },
  })
  const tableCol = defineComponent({
    props: { prop: String, label: String, width: [String, Number] },
    setup: () => () => null,
  })
  const table = defineComponent({
    props: { data: { type: Array as () => Record<string, unknown>[], default: () => [] } },
    setup(props, { slots }) {
      return () => {
        const cols = (slots.default?.() ?? []).filter((vnode) => vnode && typeof vnode.type !== 'symbol')
        return h('table', [
          h('thead', h('tr', cols.map((col) => h('th', String(col.props?.label ?? ''))))),
          h('tbody', props.data.map((row, $index) =>
            h('tr', cols.map((col) => {
              const colSlots = col.children as { default?: CellSlot } | null
              return h('td', {}, colSlots?.default ? [colSlots.default({ row, $index })] : String(row[String(col.props?.prop ?? '')] ?? ''))
            })),
          )),
        ])
      }
    },
  })
  return {
    ...original,
    ElCollapse: wrapper,
    ElCollapseItem: wrapper,
    ElDialog: dialog,
    ElForm: wrapper,
    ElFormItem: wrapper,
    ElTable: table,
    ElTableColumn: tableCol,
    ElSelect: () => null,
    ElInputNumber: input,
  }
})

describe('collection result and quota controls', () => {
  it('renders a compact 6-column table without inline JD descriptions', async () => {
    const summary: CollectionResultSummary = {
      id: 3,
      stable_job_id: 'synthetic-hash-id',
      title: '合成岗位',
      company: '合成公司',
      city: '广州',
      salary: '8-15K',
      availability: 'active',
    }
    const app = createSSRApp(CollectionResults, { results: [summary] })
    app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    const html = await renderToString(app)

    expect(html).toContain('岗位编号')
    expect(html).toContain('岗位')
    expect(html).toContain('公司')
    expect(html).toContain('城市')
    expect(html).toContain('薪资')
    expect(html).toContain('操作')
    expect(html).toContain('详情')
    expect(html).toContain('>3<')
    expect(html).not.toContain('synthetic-hash-id')
    expect(html).not.toContain('岗位描述（已脱敏）')
  })

  it('renders saved description inside JobDetailDialog in source order as escaped text', async () => {
    const detail: CollectionJobDetail = {
      id: 1,
      stable_job_id: 'synthetic',
      title: '合成岗位',
      company: '合成公司',
      city: '广州',
      salary: '8-15K',
      availability: 'active',
      description: '核⼼职责\n  1. 第一段\n\n第二段 <img src=x onerror=alert(1)>\n邮箱：[已脱敏邮箱]',
    }
    const html = await renderToString(
      h(JobDetailDialog, { modelValue: true, loading: false, error: '', detail }),
    )

    expect(html).toContain('岗位描述（已脱敏）')
    expect(html).toContain('在招')
    expect(html).toMatch(/<p class="job-description"[^>]*>核⼼职责\n {2}1\. 第一段\n\n第二段 &lt;img src=x onerror=alert\(1\)&gt;\n邮箱：\[已脱敏邮箱\]<\/p>/)
    expect(html).not.toContain('<img')
  })

  it('renders friendly warning message in JobDetailDialog when error occurs', async () => {
    const html = await renderToString(
      h(JobDetailDialog, { modelValue: true, loading: false, error: '该岗位暂无可查看的岗位详情。', detail: null }),
    )
    expect(html).toContain('该岗位暂无可查看的岗位详情。')
  })

  it('renders the new input limits with the original default settings', async () => {
    const defaults: CollectionSettings = {
      max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150,
      refresh_existing_jobs: false, refresh_encounter_interval: 5,
      skip_headhunter: false, skip_daily_or_hourly: false, skip_inactive_hr: false,
    }
    const search: SearchSnapshot = {
      filter_version: 2, keywords: ['合成关键词'], cities: ['广州'], accepted_types: ['full_time'],
      salary_band: null, experience: [], education: [], company_size: [], connector_mode: 'fixture',
    }
    inputProps.length = 0
    const html = await renderToString(h(AdvancedSettings, { modelValue: defaults, search }))

    expect(inputProps).toEqual([
      { min: 1, max: 10, modelValue: 5 },
      { min: 1, max: 5, modelValue: 1.5 },
      { min: 1, max: 150, modelValue: 60 },
      { min: 1, max: 2000, modelValue: 150 },
      { min: 3, max: 20, modelValue: 5 },
    ])
    expect(html).toContain('class="advanced-notes"')
    expect(html).toContain('关闭时默认只采集新岗位，跳过已入库老岗位；开启后会定期重抓老岗位详情以同步变动。')
    expect(html).toContain('遇见更新间隔（3–20 次，默认 5）')
    expect(html).toContain('默认值用于本地验证，不代表招聘平台的安全保证。')
  })
})
