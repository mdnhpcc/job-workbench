import { expect, it, vi } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ID_INJECTION_KEY } from 'element-plus'
import CollectionResults from '../components/collection/CollectionResults.vue'
import type { CollectionResultSummary } from '../types/collection'

vi.mock('element-plus', async (importOriginal) => {
  const original = await importOriginal<typeof import('element-plus')>()
  const { defineComponent, h } = await import('vue')
  type CellSlot = (scope: { row: Record<string, unknown>; $index: number }) => import('vue').VNodeChild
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
  return { ...original, ElTable: table, ElTableColumn: tableCol }
})

it('shows the collected salary or its missing-value label in each result row', async () => {
  const salaries = ['', '12–20K·13薪', '¥25–35元/小时', '面议']
  const results: CollectionResultSummary[] = salaries.map((salary, index) => ({
    id: index + 1,
    stable_job_id: 'hash-' + index,
    title: '虚构岗位 ' + index,
    company: '虚构公司',
    city: '广州',
    salary,
    availability: 'active',
  }))
  const app = createSSRApp(CollectionResults, { results })
  app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
  const html = await renderToString(app)
  expect(html).toContain('城市')
  expect(html).toContain('广州')
  for (const salary of ['薪资待核实', ...salaries.slice(1)]) {
    expect(html).toContain(salary)
  }
})
