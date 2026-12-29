import { afterEach, describe, expect, it, vi } from 'vitest'
import { createCollectionTask, getCollectionConfig } from '../api/collection'
import { routes } from '../router'

const response = (payload: unknown) => ({ ok: true, status: 200, json: async () => payload }) as Response

describe('stage three collection contract', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('replaces only the jobs placeholder and keeps all seven navigation routes', () => {
    expect(routes.filter((route) => route.meta?.title).map((route) => route.path)).toEqual([
      '/overview', '/candidates', '/jobs', '/screening', '/board', '/diagnostics', '/settings',
    ])
    const jobs = routes.find((route) => route.path === '/jobs')
    expect(String((jobs?.component as {__name?:string})?.__name)).toBe('CollectionView')
  })

  it('uses the local API contract and sends the frozen defaults on creation', async () => {
    const defaults = {
      max_batches_per_combo: 5, delay_multiplier: 1.5, daily_list_limit: 60, daily_detail_limit: 150,
      refresh_existing_jobs: false, refresh_encounter_interval: 5,
      skip_headhunter: false, skip_daily_or_hourly: false,
    }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(response({ mode:'explicit_local_chrome', real_boss_authorized:false, cities:{广州:'101280100',深圳:'101280600'}, defaults }))
      .mockResolvedValueOnce(response({ session_token:'fixture-session' }))
      .mockResolvedValueOnce(response({ id:'task-1', platform:'boss', fixture_id:'local-basic', status:'pending', stop_reason:'', search:{}, settings:{}, counts:{}, created_at:'', updated_at:'' }))
    vi.stubGlobal('fetch', fetchMock)
    const config = await getCollectionConfig()
    expect(config.real_boss_authorized).toBe(false)
    expect(config.cities).toEqual({广州:'101280100',深圳:'101280600'})
    await createCollectionTask({filter_version:2,keywords:['Python Java'],cities:['深圳'],salary_band:'10_20k',accepted_types:['full_time'],experience:['under_1','1_3'],education:['college','bachelor'],company_size:['20_99','100_499'],connector_mode:'fixture',cdp_url:null}, config.defaults)
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:8000/api/collection/config')
    expect(fetchMock.mock.calls[2][0]).toBe('http://127.0.0.1:8000/api/collection/tasks')
    const init = fetchMock.mock.calls[2][1] as RequestInit
    expect(JSON.parse(String(init.body))).toMatchObject({fixture_id:'local-basic',settings:defaults})
    expect(JSON.parse(String(init.body)).search).toMatchObject({filter_version:2,keywords:['Python Java'],cities:['深圳'],accepted_types:['full_time'],salary_band:'10_20k',experience:['under_1','1_3'],education:['college','bachelor'],company_size:['20_99','100_499'],connector_mode:'fixture',cdp_url:null})
    expect(new Headers(init.headers).get('X-Session-Token')).toBe('fixture-session')
  })
})
