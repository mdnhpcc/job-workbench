import { describe, expect, it } from 'vitest'
import { routes } from '../router'

describe('stage 4A routes', () => {
  it('redirects root to /overview and keeps all seven named routes reachable', () => {
    const rootRoute = routes.find(route => route.path === '/')
    expect(rootRoute?.redirect).toBe('/overview')

    const visible = routes.filter(route => route.meta?.title)
    expect(visible.map(route => route.path)).toEqual([
      '/overview',
      '/candidates',
      '/jobs',
      '/screening',
      '/board',
      '/diagnostics',
      '/settings',
    ])
    expect(visible.map(route => route.meta?.title)).toEqual([
      '工作台总览',
      '候选人资料',
      '岗位采集',
      '模型筛选',
      '岗位看板',
      '复盘诊断',
      '设置',
    ])
  })
})
