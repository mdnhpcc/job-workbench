<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { ElAlert, ElButton, ElCard, ElMessage } from 'element-plus'
import SearchForm from '../components/collection/SearchForm.vue'
import AdvancedSettings from '../components/collection/AdvancedSettings.vue'
import TaskProgress from '../components/collection/TaskProgress.vue'
import CollectionResults from '../components/collection/CollectionResults.vue'
import JobDetailDialog from '../components/collection/JobDetailDialog.vue'
import {
  collectionJobDetail,
  collectionResultSummaries,
  collectionTask,
  continueCollectionTask,
  createCollectionTask,
  currentCollectionTask,
  getCollectionConfig,
  pauseCollectionTask,
  runCollectionTask,
} from '../api/collection'
import {
  BOSS_ACTIVITY_EVENT,
  WORKSPACE_MODE_EVENT,
  clearRiskCooldown,
  getChromeCdpConfig,
  getRiskCooldown,
  getWorkspaceMode,
  notifyActivityPlatformChanged,
  notifyBossActivityChanged,
  type RiskCooldownStatus,
} from '../api/settings'
import { openManualPasteDialog } from '../utils/manualPasteEvents'
import { createLatestRequestGate } from '../api/reviews'
import type {
  CollectionJobDetail,
  CollectionResultSummary,
  CollectionSettings,
  CollectionTask,
  Job51Filters,
  LiepinFilters,
  LocalSalaryFilter,
  PlatformCollectionConfig,
  SearchOptions,
  SearchSnapshot,
  ZhilianFilters,
} from '../types/collection'
import { ApiError, type ValidationIssue } from '../api/client'
import {
  collectionStatusLabel,
  collectionStopReasonLabel,
  platformLabel,
  riskCooldownModuleLabel,
  riskCooldownReasonLabel,
} from '../utils/labels'

const EMPTY_LIEPIN_FILTERS: LiepinFilters = {
  salaryCode: null,
  workYearCode: null,
  eduLevel: null,
  sortType: null,
}

const EMPTY_JOB51_FILTERS: Job51Filters = {
  salary: [],
  workYear: [],
  degree: [],
  jobType: [],
  companyType: [],
  companySize: [],
}

const LEGACY_JOB51_LOW_SALARY_CODES = new Set(['01', '02', '03', '04', '05'])

const normalizeJob51Salary = (raw: unknown): string[] => {
  const items = Array.isArray(raw)
    ? raw.map(v => String(v ?? '').trim())
    : typeof raw === 'string' && raw.trim()
      ? raw.split(',').map(v => v.trim())
      : []
  const out: string[] = []
  const seen = new Set<string>()
  for (const item of items) {
    if (!item) continue
    const mapped = LEGACY_JOB51_LOW_SALARY_CODES.has(item) ? '201' : item
    if (!seen.has(mapped)) {
      seen.add(mapped)
      out.push(mapped)
    }
  }
  return out
}

const EMPTY_ZHILIAN_FILTERS: ZhilianFilters = {
  sl: null,
  el: [],
  we: [],
  ct: [],
  fs: [],
  cs: [],
  et: [],
}

const cloneJob51Filters = (source?: Job51Filters | null): Job51Filters => ({
  salary: normalizeJob51Salary(source?.salary),
  workYear: [...(source?.workYear ?? [])],
  degree: [...(source?.degree ?? [])],
  jobType: [...(source?.jobType ?? [])],
  companyType: [...(source?.companyType ?? [])],
  companySize: [...(source?.companySize ?? [])],
})

const cloneZhilianFilters = (source?: ZhilianFilters | null): ZhilianFilters => ({
  sl: source?.sl || null,
  el: [...(source?.el ?? [])],
  we: [...(source?.we ?? [])],
  ct: [...(source?.ct ?? [])],
  fs: [...(source?.fs ?? [])],
  cs: [...(source?.cs ?? [])],
  et: [...(source?.et ?? [])],
})

const createDefaultSearch = (platform: string, cdpUrl?: string): SearchSnapshot => {
  const base: SearchSnapshot = {
    filter_version: 2,
    keywords: [],
    cities: [],
    salary_band: null,
    accepted_types: [],
    experience: [],
    education: [],
    company_size: [],
    connector_mode: 'chrome',
    cdp_url: 'http://127.0.0.1:9223',
  }
  if (cdpUrl) base.cdp_url = cdpUrl
  if (platform === 'liepin') {
    base.liepin_filters = { ...EMPTY_LIEPIN_FILTERS }
  } else if (platform === '51job') {
    base.job51_filters = cloneJob51Filters(EMPTY_JOB51_FILTERS)
  } else if (platform === 'zhilian') {
    base.zhilian_filters = cloneZhilianFilters(EMPTY_ZHILIAN_FILTERS)
  }
  return base
}

const cloneSearch = (source: SearchSnapshot): SearchSnapshot => ({
  ...source,
  keywords: [...source.keywords],
  cities: [...source.cities],
  accepted_types: [...source.accepted_types],
  experience: [...source.experience],
  education: [...source.education],
  company_size: [...source.company_size],
  ...(source.liepin_filters ? { liepin_filters: { ...source.liepin_filters } } : {}),
  ...(source.job51_filters ? { job51_filters: cloneJob51Filters(source.job51_filters) } : {}),
  ...(source.zhilian_filters ? { zhilian_filters: cloneZhilianFilters(source.zhilian_filters) } : {}),
})

const createDefaultSettings = (): CollectionSettings => ({
  max_batches_per_combo: 5,
  delay_multiplier: 1.5,
  daily_list_limit: 60,
  daily_detail_limit: 150,
  refresh_existing_jobs: false,
  refresh_encounter_interval: 5,
  skip_headhunter: false,
  skip_daily_or_hourly: false,
  skip_inactive_hr: false,
})

const defaultCdpUrl = ref('http://127.0.0.1:9223')
const shellLabel = ref('Windows PowerShell')
const activePlatform = ref('boss')
const platformConfigs = ref<Record<string, PlatformCollectionConfig>>({})
const draftSearchByPlatform = ref<Record<string, SearchSnapshot>>({})
const draftSettingsByPlatform = ref<Record<string, CollectionSettings>>({})
const tasksByPlatform = ref<Record<string, CollectionTask | null>>({})
const resultsByPlatform = ref<Record<string, CollectionResultSummary[]>>({})
const hydratedPlatforms = new Set<string>()

const search = ref<SearchSnapshot>(createDefaultSearch('boss', defaultCdpUrl.value))
const settings = ref<CollectionSettings>(createDefaultSettings())
const options = ref<SearchOptions>({
  accepted_types: [],
  salary_band: [],
  experience: [],
  education: [],
  company_size: [],
})
const localSalaryFilter = ref<LocalSalaryFilter>({ min_k: null, max_k: null })
const bossCities = ref<string[]>([])
const task = ref<CollectionTask | null>(null)
const results = ref<CollectionResultSummary[]>([])
const loading = ref(false)
const bossConnectorEnabled = ref(true)
const bossSectionExpanded = ref(true)
const workspaceModeReady = ref(false)
const platformCooldown = ref<RiskCooldownStatus | null>(null)
const clearingCooldown = ref(false)

const availablePlatforms = computed<PlatformCollectionConfig[]>(() => {
  const list = Object.values(platformConfigs.value)
  if (list.length) return list
  return [
    {
      platform: 'boss',
      display_name: 'BOSS直聘',
      pagination_mode: 'scroll_load',
      capabilities: {
        can_open_source_url: true,
        can_send_via_connector: true,
        can_monitor_chat: true,
      },
      cities: {},
      filters: [],
      defaults: createDefaultSettings(),
      limits: { max_batches_per_combo: { min: 1, max: 10 } },
      delay_profile: { list_seconds: [2, 5], detail_seconds: [4, 10] },
    },
  ]
})

const activePlatformConfig = computed<PlatformCollectionConfig | null>(
  () => platformConfigs.value[activePlatform.value] ?? null,
)
const activePlatformLabel = computed(
  () => activePlatformConfig.value?.display_name || platformLabel(activePlatform.value),
)
const isReadOnlyPlatform = computed(() =>
  activePlatformConfig.value
    ? !activePlatformConfig.value.capabilities.can_send_via_connector
    : activePlatform.value !== 'boss',
)
const activeCities = computed<string[]>(() => {
  if (activePlatformConfig.value) return Object.keys(activePlatformConfig.value.cities)
  return bossCities.value
})
const activeFilters = computed(() => activePlatformConfig.value?.filters ?? [])
const activeLimits = computed(() => activePlatformConfig.value?.limits)
const maxBatchesMin = computed(() => activeLimits.value?.max_batches_per_combo?.min ?? 1)
const maxBatchesMax = computed(() => activeLimits.value?.max_batches_per_combo?.max ?? 10)
const maxBatchesDefault = computed(() => activePlatformConfig.value?.defaults?.max_batches_per_combo ?? 3)

const formatSalaryFilter = (value?: LocalSalaryFilter) => {
  if (!value || (value.min_k == null && value.max_k == null)) return '不限'
  if (value.min_k != null && value.max_k != null) return `${value.min_k}K – ${value.max_k}K`
  if (value.min_k != null) return `${value.min_k}K 及以上`
  return `${value.max_k}K 及以下`
}

const cdpGuideTitle = computed(() => {
  if (activePlatform.value === 'liepin') {
    return `请先在「设置 → 连接与模型」复制命令，在 ${shellLabel.value} 中启动同一专用 Chrome，并登录猎聘网页版（https://www.liepin.com）；采集期间请保持该 Chrome 窗口开启。`
  }
  if (activePlatform.value === '51job') {
    return `请先在「设置 → 连接与模型」复制命令，在 ${shellLabel.value} 中启动同一专用 Chrome，并登录前程无忧网页版（https://we.51job.com）；采集期间会按需在专用 Chrome 中打开前台标签页，结束后自动关闭，不影响原有标签页，请保持该 Chrome 窗口开启。`
  }
  if (activePlatform.value === 'zhilian') {
    return `请先在「设置 → 连接与模型」复制命令，在 ${shellLabel.value} 中启动同一专用 Chrome，并登录智联招聘网页版（https://www.zhaopin.com）；采集期间请保持该 Chrome 窗口开启。`
  }
  return `请先在「设置 → 连接与模型」复制命令，在 ${shellLabel.value} 中启动专用 Chrome，并登录 BOSS 直聘网页版（https://www.zhipin.com）；采集期间请保持该 Chrome 窗口开启。`
})

const cooldownBannerTitle = computed(() => {
  const c = platformCooldown.value
  if (!c?.active) return ''
  const name = activePlatformLabel.value
  const source = riskCooldownModuleLabel(c.module)
  const reason = riskCooldownReasonLabel(c.reason_code, activePlatform.value)
  const mins = Math.max(1, Number(c.remaining_minutes || 0))
  return `${name}账号风控冷却中（来源：${source} · ${reason}，剩余约 ${mins} 分钟）。请确认浏览器账号安全后再解除冷却。`
})

const handleWorkspaceModeEvent = (event: Event) => {
  const detail = (event as CustomEvent<{ boss_connector_enabled?: boolean }>).detail
  if (typeof detail?.boss_connector_enabled === 'boolean') {
    bossConnectorEnabled.value = detail.boss_connector_enabled
    if (!detail.boss_connector_enabled) {
      bossSectionExpanded.value = false
    } else {
      bossSectionExpanded.value = true
    }
  }
}

const refreshCooldown = async (targetPlatform: string, owner: number) => {
  try {
    const next = await getRiskCooldown(targetPlatform)
    if (owner === generation && activePlatform.value === targetPlatform) {
      platformCooldown.value = next
    }
  } catch {
    if (owner === generation && activePlatform.value === targetPlatform) {
      platformCooldown.value = null
    }
  }
}

const handleClearPlatformCooldown = async () => {
  if (clearingCooldown.value) return
  const targetPlatform = activePlatform.value
  const owner = generation
  clearingCooldown.value = true
  try {
    const next = await clearRiskCooldown(targetPlatform)
    if (owner === generation && activePlatform.value === targetPlatform) {
      platformCooldown.value = next
    }
    notifyBossActivityChanged()
    ElMessage.success(`已解除${platformLabel(targetPlatform)}风控冷却`)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '解除冷却失败')
  } finally {
    clearingCooldown.value = false
  }
}

const handleActivityEvent = () => {
  void refreshCooldown(activePlatform.value, generation)
}

const createIssues = ref<ValidationIssue[]>([])
const jobDetailVisible = ref(false)
const jobDetailLoading = ref(false)
const jobDetailError = ref('')
const jobDetail = ref<CollectionJobDetail | null>(null)

const jobDetailGate = createLatestRequestGate<CollectionJobDetail>({
  success(value) {
    if (jobDetailVisible.value) {
      jobDetail.value = value
      jobDetailError.value = ''
    }
  },
  error(err) {
    if (jobDetailVisible.value) {
      jobDetailError.value = err instanceof Error ? err.message : '岗位详情读取失败'
    }
  },
  settled() {
    jobDetailLoading.value = false
  },
})

const openJobDetail = (jobId: number) => {
  jobDetail.value = null
  jobDetailError.value = ''
  jobDetailVisible.value = true
  jobDetailLoading.value = true
  void jobDetailGate.run(() => collectionJobDetail(jobId))
}

const setJobDetailVisible = (value: boolean) => {
  jobDetailVisible.value = value
  if (!value) {
    jobDetailGate.invalidate()
    jobDetail.value = null
    jobDetailError.value = ''
    jobDetailLoading.value = false
  }
}

let generation = 0
let requestNumber = 0
let appliedNumber = 0
let pollBusy = false
let timer: ReturnType<typeof setInterval> | undefined
let activeExecution: Promise<CollectionTask> | undefined

const stopPolling = () => {
  if (timer) clearInterval(timer)
  timer = undefined
}

const loadResults = async (id: string, owner: number, targetPlatform: string) => {
  const next = await collectionResultSummaries(id)
  if (owner === generation && activePlatform.value === targetPlatform) {
    results.value = next
    resultsByPlatform.value = { ...resultsByPlatform.value, [targetPlatform]: next }
  }
}

const refresh = async (id: string, owner: number, force = false) => {
  if (pollBusy && !force) return
  if (!force) pollBusy = true
  const number = ++requestNumber
  const targetPlatform = activePlatform.value
  try {
    const next = await collectionTask(id)
    if (owner === generation && number >= appliedNumber && activePlatform.value === targetPlatform) {
      const prev = task.value
      const activityChanged =
        prev !== null &&
        (prev.progress?.list_used !== next.progress?.list_used ||
          prev.progress?.detail_used !== next.progress?.detail_used ||
          prev.counts?.qualified_new !== next.counts?.qualified_new ||
          prev.counts?.qualified_updated !== next.counts?.qualified_updated)
      task.value = next
      tasksByPlatform.value = { ...tasksByPlatform.value, [targetPlatform]: next }
      appliedNumber = number
      if (activityChanged) notifyBossActivityChanged()
      if (!activeExecution && prev?.status === 'running' && next.status !== 'running') {
        stopPolling()
        notifyBossActivityChanged()
        void loadResults(id, owner, targetPlatform)
        void refreshCooldown(targetPlatform, owner)
      }
    }
  } catch (e) {
    if (owner === generation) {
      ElMessage.error(e instanceof Error ? e.message : '进度读取失败')
    }
  } finally {
    if (!force) pollBusy = false
  }
}

const defaultSettingsFor = (platform: string): CollectionSettings => {
  const cfg = platformConfigs.value[platform]
  return cfg ? { ...cfg.defaults } : createDefaultSettings()
}

const persistCurrentDraft = () => {
  const cur = activePlatform.value
  draftSearchByPlatform.value = { ...draftSearchByPlatform.value, [cur]: cloneSearch(search.value) }
  draftSettingsByPlatform.value = { ...draftSettingsByPlatform.value, [cur]: { ...settings.value } }
  tasksByPlatform.value = { ...tasksByPlatform.value, [cur]: task.value }
  resultsByPlatform.value = { ...resultsByPlatform.value, [cur]: results.value }
}

const switchPlatform = async (nextPlatform: string) => {
  if (!nextPlatform || nextPlatform === activePlatform.value) return
  if (!platformConfigs.value[nextPlatform]) return
  persistCurrentDraft()
  stopPolling()
  createIssues.value = []
  const owner = ++generation
  activePlatform.value = nextPlatform
  loading.value = false

  const savedSearch = draftSearchByPlatform.value[nextPlatform]
  search.value = savedSearch ? cloneSearch(savedSearch) : createDefaultSearch(nextPlatform, defaultCdpUrl.value)
  const savedSettings = draftSettingsByPlatform.value[nextPlatform]
  const nextSettings = savedSettings ? { ...savedSettings } : defaultSettingsFor(nextPlatform)
  if (nextPlatform === '51job') {
    nextSettings.filter_irrelevant_titles = false
  }
  settings.value = nextSettings
  task.value = tasksByPlatform.value[nextPlatform] ?? null
  results.value = resultsByPlatform.value[nextPlatform] ?? []
  platformCooldown.value = null

  notifyActivityPlatformChanged(nextPlatform)

  try {
    const [fetchedTask, fetchedCooldown] = await Promise.all([
      currentCollectionTask(nextPlatform),
      getRiskCooldown(nextPlatform).catch(() => null),
    ])
    if (owner !== generation || activePlatform.value !== nextPlatform) return
    platformCooldown.value = fetchedCooldown
    task.value = fetchedTask
    tasksByPlatform.value = { ...tasksByPlatform.value, [nextPlatform]: fetchedTask }
    if (fetchedTask) {
      if (!hydratedPlatforms.has(nextPlatform) && !savedSearch) {
        if (fetchedTask.search.filter_version === 2) {
          const nextSearch = cloneSearch(fetchedTask.search)
          if (!nextSearch.cdp_url) nextSearch.cdp_url = defaultCdpUrl.value
          if (nextPlatform === 'liepin') {
            nextSearch.liepin_filters = { ...EMPTY_LIEPIN_FILTERS, ...(nextSearch.liepin_filters ?? {}) }
            delete nextSearch.job51_filters
            delete nextSearch.zhilian_filters
          } else if (nextPlatform === '51job') {
            nextSearch.job51_filters = cloneJob51Filters(nextSearch.job51_filters)
            delete nextSearch.liepin_filters
            delete nextSearch.zhilian_filters
          } else if (nextPlatform === 'zhilian') {
            nextSearch.zhilian_filters = cloneZhilianFilters(nextSearch.zhilian_filters)
            delete nextSearch.liepin_filters
            delete nextSearch.job51_filters
          } else {
            delete nextSearch.liepin_filters
            delete nextSearch.job51_filters
            delete nextSearch.zhilian_filters
          }
          search.value = nextSearch
          const hydratedSettings = { ...defaultSettingsFor(nextPlatform), ...fetchedTask.settings }
          if (nextPlatform === '51job') {
            hydratedSettings.filter_irrelevant_titles = false
          }
          settings.value = hydratedSettings
        }
        hydratedPlatforms.add(nextPlatform)
      }
      await loadResults(fetchedTask.id, owner, nextPlatform)
      if (owner === generation && fetchedTask.status === 'running') {
        const id = fetchedTask.id
        timer = setInterval(() => {
          void refresh(id, owner)
        }, 400)
      }
    } else {
      hydratedPlatforms.add(nextPlatform)
      results.value = []
      resultsByPlatform.value = { ...resultsByPlatform.value, [nextPlatform]: [] }
    }
  } catch (e) {
    if (owner === generation) {
      ElMessage.error(e instanceof Error ? e.message : '平台任务读取失败')
    }
  }
}

const create = async () => {
  const targetPlatform = activePlatform.value
  const owner = ++generation
  stopPolling()
  loading.value = true
  createIssues.value = []
  try {
    let next: CollectionTask
    const payloadSettings: CollectionSettings = { ...settings.value }
    if (targetPlatform === '51job') {
      payloadSettings.filter_irrelevant_titles = false
    } else {
      delete payloadSettings.filter_irrelevant_titles
    }
    if (targetPlatform === 'boss') {
      const snapshot: SearchSnapshot = {
        ...search.value,
        keywords: [...search.value.keywords],
        cities: [...search.value.cities],
        accepted_types: [...search.value.accepted_types],
        experience: [...search.value.experience],
        education: [...search.value.education],
        company_size: [...search.value.company_size],
        cdp_url: search.value.connector_mode === 'chrome' ? search.value.cdp_url : null,
      }
      delete snapshot.liepin_filters
      delete snapshot.job51_filters
      delete snapshot.zhilian_filters
      next = await createCollectionTask(snapshot, payloadSettings)
    } else if (targetPlatform === 'liepin') {
      const rawFilters = search.value.liepin_filters
      const snapshot: SearchSnapshot = {
        filter_version: 2,
        keywords: [...search.value.keywords],
        cities: [...search.value.cities],
        salary_band: null,
        accepted_types: [],
        experience: [],
        education: [],
        company_size: [],
        liepin_filters: {
          salaryCode: rawFilters?.salaryCode || '',
          workYearCode: rawFilters?.workYearCode || '',
          eduLevel: rawFilters?.eduLevel || '',
          sortType: rawFilters?.sortType || '',
        },
        connector_mode: search.value.connector_mode,
        cdp_url: search.value.connector_mode === 'chrome' ? search.value.cdp_url : null,
      }
      next = await createCollectionTask(snapshot, payloadSettings, 'local-basic', targetPlatform)
    } else if (targetPlatform === '51job') {
      const rawFilters = search.value.job51_filters
      const snapshot: SearchSnapshot = {
        filter_version: 2,
        keywords: [...search.value.keywords],
        cities: [...search.value.cities],
        salary_band: null,
        accepted_types: [],
        experience: [],
        education: [],
        company_size: [],
        job51_filters: {
          salary: normalizeJob51Salary(rawFilters?.salary),
          workYear: [...(rawFilters?.workYear ?? [])],
          degree: [...(rawFilters?.degree ?? [])],
          jobType: [...(rawFilters?.jobType ?? [])],
          companyType: [...(rawFilters?.companyType ?? [])],
          companySize: [...(rawFilters?.companySize ?? [])],
        },
        connector_mode: search.value.connector_mode,
        cdp_url: search.value.connector_mode === 'chrome' ? search.value.cdp_url : null,
      }
      next = await createCollectionTask(snapshot, payloadSettings, 'local-basic', targetPlatform)
    } else if (targetPlatform === 'zhilian') {
      const rawFilters = search.value.zhilian_filters
      const snapshot: SearchSnapshot = {
        filter_version: 2,
        keywords: [...search.value.keywords],
        cities: [...search.value.cities],
        salary_band: null,
        accepted_types: [],
        experience: [],
        education: [],
        company_size: [],
        zhilian_filters: {
          sl: rawFilters?.sl || '',
          el: [...(rawFilters?.el ?? [])],
          we: [...(rawFilters?.we ?? [])],
          ct: [...(rawFilters?.ct ?? [])],
          fs: [...(rawFilters?.fs ?? [])],
          cs: [...(rawFilters?.cs ?? [])],
          et: [...(rawFilters?.et ?? [])],
        },
        connector_mode: search.value.connector_mode,
        cdp_url: search.value.connector_mode === 'chrome' ? search.value.cdp_url : null,
      }
      next = await createCollectionTask(snapshot, payloadSettings, 'local-basic', targetPlatform)
    } else {
      const snapshot: SearchSnapshot = {
        filter_version: 2,
        keywords: [...search.value.keywords],
        cities: [...search.value.cities],
        salary_band: null,
        accepted_types: [],
        experience: [],
        education: [],
        company_size: [],
        connector_mode: search.value.connector_mode,
        cdp_url: search.value.connector_mode === 'chrome' ? search.value.cdp_url : null,
      }
      next = await createCollectionTask(snapshot, payloadSettings, 'local-basic', targetPlatform)
    }
    if (owner === generation && activePlatform.value === targetPlatform) {
      task.value = next
      results.value = []
      tasksByPlatform.value = { ...tasksByPlatform.value, [targetPlatform]: next }
      resultsByPlatform.value = { ...resultsByPlatform.value, [targetPlatform]: [] }
      hydratedPlatforms.add(targetPlatform)
      ElMessage.success('采集任务已创建，搜索条件已冻结')
    }
  } catch (e) {
    if (owner === generation) {
      createIssues.value = e instanceof ApiError ? e.issues : []
      ElMessage.error(e instanceof Error ? e.message : '操作失败')
      void refreshCooldown(targetPlatform, owner)
    }
  } finally {
    if (owner === generation) loading.value = false
  }
}

const execute = async (continued: boolean) => {
  if (!task.value) return
  const id = task.value.id
  const targetPlatform = task.value.platform || activePlatform.value
  const owner = ++generation
  loading.value = true
  stopPolling()
  timer = setInterval(() => {
    void refresh(id, owner)
  }, 400)
  try {
    const pending = continued ? continueCollectionTask(id) : runCollectionTask(id)
    activeExecution = pending
    await pending
    if (owner === generation && activePlatform.value === targetPlatform) {
      await refresh(id, owner, true)
      await loadResults(id, owner, targetPlatform)
      const reasonLabel = task.value?.stop_reason
        ? collectionStopReasonLabel(task.value.stop_reason, task.value.platform)
        : collectionStatusLabel(task.value?.status || '')
      if (task.value?.status === 'failed') {
        ElMessage.error(`采集停止：${reasonLabel}`)
      } else {
        ElMessage.info(`采集已停止：${reasonLabel}`)
      }
    }
  } catch (e) {
    if (owner === generation) {
      ElMessage.error(e instanceof Error ? e.message : '操作失败')
    }
  } finally {
    activeExecution = undefined
    notifyBossActivityChanged()
    void refreshCooldown(targetPlatform, owner)
    if (owner === generation) {
      stopPolling()
      loading.value = false
      await refresh(id, owner, true)
    }
  }
}

const run = () => execute(false)
const resume = () => execute(true)

const pause = async () => {
  if (!task.value) return
  const id = task.value.id
  const owner = ++generation
  const exiting = activeExecution
  stopPolling()
  loading.value = true
  try {
    await pauseCollectionTask(id)
    if (owner === generation) {
      await refresh(id, owner, true)
      ElMessage.success('已在安全边界暂停')
    }
    if (exiting) await exiting.catch(() => undefined)
  } catch (e) {
    if (owner === generation) {
      ElMessage.error(e instanceof Error ? e.message : '操作失败')
    }
  } finally {
    notifyBossActivityChanged()
    if (owner === generation) loading.value = false
  }
}

onMounted(async () => {
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeEvent)
    window.addEventListener(BOSS_ACTIVITY_EVENT, handleActivityEvent)
  }
  const modeState = await getWorkspaceMode().catch(() => null)
  if (modeState && typeof modeState.boss_connector_enabled === 'boolean') {
    bossConnectorEnabled.value = modeState.boss_connector_enabled
    bossSectionExpanded.value = modeState.boss_connector_enabled
  }
  workspaceModeReady.value = true
  try {
    const [config, cdpConfig] = await Promise.all([
      getCollectionConfig(),
      bossConnectorEnabled.value ? getChromeCdpConfig().catch(() => null) : Promise.resolve(null),
    ])
    if (cdpConfig?.cdp_url) defaultCdpUrl.value = cdpConfig.cdp_url
    if (cdpConfig?.shell_label?.trim()) {
      shellLabel.value = cdpConfig.shell_label.trim()
    } else if (cdpConfig?.os_family === 'darwin') {
      shellLabel.value = '终端（Terminal）'
    } else if (cdpConfig?.os_family === 'linux') {
      shellLabel.value = '终端（Shell）'
    }
    bossCities.value = Object.keys(config.cities)
    options.value = config.options
    localSalaryFilter.value = config.local_salary_filter ?? { min_k: null, max_k: null }

    const synthesizedBoss: PlatformCollectionConfig = {
      platform: 'boss',
      display_name: 'BOSS直聘',
      pagination_mode: 'scroll_load',
      capabilities: {
        can_open_source_url: true,
        can_send_via_connector: true,
        can_monitor_chat: true,
      },
      cities: config.cities,
      filters: [],
      defaults: config.defaults,
      limits: config.limits ?? { max_batches_per_combo: { min: 1, max: 10 } },
      delay_profile: { list_seconds: [2, 5], detail_seconds: [4, 10] },
    }
    platformConfigs.value = config.platforms && Object.keys(config.platforms).length
      ? { ...config.platforms }
      : { boss: synthesizedBoss }

    settings.value = { ...defaultSettingsFor('boss') }
    const [initialTask, initialCooldown] = await Promise.all([
      currentCollectionTask('boss'),
      bossConnectorEnabled.value ? getRiskCooldown('boss').catch(() => null) : Promise.resolve(null),
    ])
    if (bossConnectorEnabled.value) {
      notifyActivityPlatformChanged(activePlatform.value)
    }
    platformCooldown.value = initialCooldown
    task.value = initialTask
    tasksByPlatform.value = { boss: initialTask }
    hydratedPlatforms.add('boss')
    if (task.value) {
      if (task.value.search.filter_version === 2) {
        search.value = cloneSearch(task.value.search)
        if (!search.value.cdp_url) search.value.cdp_url = defaultCdpUrl.value
        settings.value = { ...config.defaults, ...task.value.settings }
      } else if (!search.value.cdp_url) {
        search.value.cdp_url = defaultCdpUrl.value
      }
      await loadResults(task.value.id, generation, 'boss')
      if (task.value.status === 'running') {
        const id = task.value.id
        const owner = generation
        timer = setInterval(() => {
          void refresh(id, owner)
        }, 400)
      }
    } else {
      search.value.cdp_url = defaultCdpUrl.value
    }
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '任务读取失败')
  }
})

onUnmounted(() => {
  generation++
  jobDetailGate.invalidate()
  stopPolling()
  if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
    window.removeEventListener(WORKSPACE_MODE_EVENT, handleWorkspaceModeEvent)
    window.removeEventListener(BOSS_ACTIVITY_EVENT, handleActivityEvent)
  }
})
</script>

<template>
  <section class="collection">
    <el-alert
      v-if="task && task.search.filter_version !== 2"
      type="warning"
      :closable="false"
      title="这是旧版搜索快照；请创建新任务使用七项筛选，旧快照不会自动转换。"
    />
    <el-card shadow="never" class="manual-paste-hero-card" :class="{ 'is-compact': bossConnectorEnabled }">
      <div class="manual-paste-hero">
        <div class="manual-paste-copy">
          <b>粘贴任意平台岗位 JD（通用入库）</b>
          <p>{{ bossConnectorEnabled ? '支持任意招聘平台或内推 JD，自动识别平台并防重。' : '支持 BOSS直聘、猎聘、智联招聘、前程无忧、拉勾、脉脉、公司官网或内推 JD，自动识别链接平台并执行两层防重。' }}</p>
        </div>
        <el-button type="primary" :size="bossConnectorEnabled ? 'small' : 'default'" @click="openManualPasteDialog()">粘贴岗位 JD</el-button>
      </div>
    </el-card>
    <div v-if="workspaceModeReady && !bossConnectorEnabled && !bossSectionExpanded" class="boss-collapsed-bar">
      <span>当前为纯净通用模式，自动采集（BOSS 直聘 / 猎聘 / 前程无忧 / 智联招聘）已默认折叠。如需启用连接器可前往 <RouterLink to="/settings?tab=connect" class="inline-link">设置 → 连接与模型</RouterLink> 开启。</span>
      <el-button size="small" @click="bossSectionExpanded = true">展开自动采集</el-button>
    </div>
    <el-card v-if="workspaceModeReady && (bossConnectorEnabled || bossSectionExpanded)" shadow="never">
      <template #header>
        <div class="section-head-row">
          <div class="section-head-left">
            <b>搜索条件（{{ activePlatformLabel }}{{ isReadOnlyPlatform ? '只读' : '' }}自动采集）</b>
            <div v-if="availablePlatforms.length > 1" class="platform-tabs" role="tablist" aria-label="选择自动采集平台">
              <button
                v-for="item in availablePlatforms"
                :key="item.platform"
                type="button"
                role="tab"
                :aria-selected="activePlatform === item.platform"
                class="platform-tab"
                :class="{ active: activePlatform === item.platform }"
                @click="switchPlatform(item.platform)"
              >
                {{ item.platform === 'boss' ? 'BOSS直聘' : `${item.display_name}（只读）` }}
              </button>
            </div>
          </div>
          <el-button v-if="!bossConnectorEnabled" size="small" @click="bossSectionExpanded = false">
            收起自动采集
          </el-button>
        </div>
      </template>
      <el-alert
        v-if="!bossConnectorEnabled"
        type="warning"
        :closable="false"
        class="pure-mode-connector-alert"
      >
        <div class="pure-mode-connector-body">
          <span>当前处于纯净通用模式，设置页的 Chrome 调试口配置已隐藏。如需执行自动采集，请先前往「设置 → 连接与模型」开启「四平台浏览器连接器」，再复制专用 Chrome 启动命令并登录对应平台。</span>
          <RouterLink to="/settings?tab=connect" class="inline-link">前往开启连接器 →</RouterLink>
        </div>
      </el-alert>
      <div v-if="platformCooldown?.active" class="card-cooldown-banner">
        <el-alert
          class="card-cooldown-alert"
          type="error"
          :closable="false"
          :title="cooldownBannerTitle"
        />
        <el-button
          size="small"
          type="danger"
          plain
          :loading="clearingCooldown"
          @click="handleClearPlatformCooldown"
        >
          {{ clearingCooldown ? '解除中…' : '解除冷却' }}
        </el-button>
      </div>
      <el-alert
        v-if="isReadOnlyPlatform"
        class="readonly-guide-alert"
        type="warning"
        :closable="false"
        :title="`${activePlatformLabel}为只读采集：入库后支持 AI 精筛、定制简历、模拟面试与跟进看板；投递需点击原帖链接前往${activePlatformLabel}人工操作。`"
      />
      <SearchForm
        v-model="search"
        :cities="activeCities"
        :options="options"
        :platform="activePlatform"
        :platform-filters="activeFilters"
      />
      <p v-if="activePlatform === 'boss'">
        一个关键词和城市；经验、学历与公司规模可多选。清空表示搜索不限，“经验不限／学历不限”为平台具体类别，可与其他类别共选。缺失字段保留。每次任务最多 1–10 批，默认 5 批；达到上限不表示全部采集。
      </p>
      <p v-else-if="activePlatform === 'liepin'">
        一个关键词和猎聘城市（内置 {{ activeCities.length }} 城）；支持 4 组单选官网筛选条件，清空表示不限或默认排序。每次任务最多 {{ maxBatchesMin }}–{{ maxBatchesMax }} 批，默认 {{ maxBatchesDefault }} 批；采用保守节奏与分页直达，达到上限不表示全部采集。
      </p>
      <p v-else-if="activePlatform === '51job'">
        一个关键词和前程无忧城市（内置 {{ activeCities.length }} 城）；支持 6 项官网筛选条件（全部支持多选），清空表示不限；采用页面筛选分页与保守分簇限速。每次任务最多 {{ maxBatchesMin }}–{{ maxBatchesMax }} 批，默认 {{ maxBatchesDefault }} 批；达到上限不表示全部采集。
      </p>
      <p v-else-if="activePlatform === 'zhilian'">
        一个关键词和智联招聘城市（内置 {{ activeCities.length }} 城，不支持「全国」）；支持 7 项官网筛选条件（薪资范围单选、其余 6 项多选），清空表示不限；采用新版双栏只读采集与滚底加载。每次任务最多 {{ maxBatchesMin }}–{{ maxBatchesMax }} 批，默认 {{ maxBatchesDefault }} 批；达到上限不表示全部采集。
      </p>
      <p class="salary-filter-note">
        本地卡片薪资过滤（沿用求职偏好）：{{ formatSalaryFilter(localSalaryFilter) }}
      </p>
      <p class="salary-filter-explain">
        说明：按岗位标示月薪的<b>起薪（下限）</b>过滤（列表卡片与详情明文薪资均会校验），仅保留起薪落在期望区间内的岗位（如设为 7K–15K，则保留 7-12K、15-22K，跳过 6-10K、16-25K）；面议、非月薪或未标月薪的岗位默认保留。如需调整请前往「候选人资料 → 求职偏好」。
      </p>
      <AdvancedSettings
        v-model="settings"
        v-model:search="search"
        :platform="activePlatform"
        :limits="activeLimits"
      />
      <el-alert
        v-if="search.connector_mode === 'chrome'"
        class="cdp-guide-alert"
        type="info"
        :closable="false"
        :title="cdpGuideTitle"
      />
      <div class="actions">
        <el-button
          type="primary"
          :loading="loading"
          :disabled="(!!task && ['pending', 'running'].includes(task.status)) || Boolean(platformCooldown?.active)"
          @click="create"
        >创建本地任务</el-button>
        <el-button :disabled="!task || task.status !== 'pending' || Boolean(platformCooldown?.active)" :loading="loading" @click="run">
          开始采集
        </el-button>
        <el-button :disabled="!task || !['pending', 'running'].includes(task.status)" @click="pause">
          停止
        </el-button>
        <el-button :disabled="!task || !['paused', 'interrupted'].includes(task.status) || Boolean(platformCooldown?.active)" :loading="loading" @click="resume">
          继续原任务
        </el-button>
      </div>
      <el-alert
        v-if="createIssues.length"
        type="error"
        :closable="false"
        title="请检查以下搜索条件或采集设置："
      >
        <ul>
          <li v-for="(issue, index) in createIssues" :key="index">
            {{ issue.location }}：{{ issue.message }}
          </li>
        </ul>
      </el-alert>
    </el-card>
    <TaskProgress v-if="task" :task="task" :options="options" :platform-config="activePlatformConfig" />
    <CollectionResults :results="results" @detail="openJobDetail" />
    <JobDetailDialog
      :model-value="jobDetailVisible"
      :loading="jobDetailLoading"
      :error="jobDetailError"
      :detail="jobDetail"
      @update:model-value="setJobDetailVisible"
    />
  </section>
</template>

<style scoped>
.collection {
  max-width: 1180px;
  margin: 0 auto;
  display: grid;
  gap: 16px;
}

.el-card {
  padding: 22px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgb(15 23 42 / 4%);
}

.salary-filter-explain {
  color: #64748b;
  font-size: 13px;
  line-height: 1.6;
  margin: 4px 0 12px;
}

.cdp-guide-alert {
  margin-top: 12px;
}

.readonly-guide-alert {
  margin-bottom: 14px;
}

.card-cooldown-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
}

.card-cooldown-alert {
  flex: 1;
}

.actions {
  display: flex;
  gap: 10px;
  margin-top: 18px;
}

.manual-paste-hero-card {
  border-color: #dbeafe;
  background: #f8fbff;
}

.manual-paste-hero-card.is-compact {
  padding: 10px 16px;
}

.manual-paste-hero-card.is-compact :deep(.el-card__body) {
  padding: 0;
}

.manual-paste-hero-card.is-compact .manual-paste-hero {
  gap: 10px;
}

.manual-paste-hero-card.is-compact .manual-paste-copy {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.manual-paste-hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 14px;
}

.pure-mode-connector-alert {
  margin-bottom: 14px;
}

.pure-mode-connector-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 13px;
  line-height: 1.5;
}

.manual-paste-copy {
  display: grid;
  gap: 4px;
}

.manual-paste-copy p {
  margin: 0;
  font-size: 13px;
  color: #475569;
}

.boss-collapsed-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 16px;
  font-size: 13px;
  color: #475569;
  background: #ffffff;
  border: 1px dashed #cbd5e1;
  border-radius: 10px;
}

.section-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.section-head-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.platform-tabs {
  display: inline-flex;
  align-items: center;
  padding: 3px;
  gap: 2px;
  background: #f1f5f9;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.platform-tab {
  padding: 4px 12px;
  font-size: 12px;
  font-weight: 600;
  color: #475569;
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  transition: background-color 0.16s ease, color 0.16s ease, box-shadow 0.16s ease;
}

.platform-tab:hover:not(.active) {
  color: #1e293b;
}

.platform-tab.active {
  background: #ffffff;
  color: #1d4ed8;
  box-shadow: 0 1px 2px rgb(15 23 42 / 8%);
}

.inline-link {
  color: #2563eb;
  font-weight: 600;
  text-decoration: none;
}

.inline-link:hover {
  text-decoration: underline;
}
</style>
