<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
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
import { getChromeCdpConfig, notifyBossActivityChanged } from '../api/settings'
import { createLatestRequestGate } from '../api/reviews'
import type {
  CollectionJobDetail,
  CollectionResultSummary,
  CollectionSettings,
  CollectionTask,
  LocalSalaryFilter,
  SearchOptions,
  SearchSnapshot,
} from '../types/collection'
import { ApiError, type ValidationIssue } from '../api/client'
import { collectionStatusLabel, collectionStopReasonLabel } from '../utils/labels'

const search = ref<SearchSnapshot>({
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
})
const settings = ref<CollectionSettings>({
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
const options = ref<SearchOptions>({
  accepted_types: [],
  salary_band: [],
  experience: [],
  education: [],
  company_size: [],
})
const localSalaryFilter = ref<LocalSalaryFilter>({ min_k: null, max_k: null })

const formatSalaryFilter = (value?: LocalSalaryFilter) => {
  if (!value || (value.min_k == null && value.max_k == null)) return '不限'
  if (value.min_k != null && value.max_k != null) return `${value.min_k}K – ${value.max_k}K`
  if (value.min_k != null) return `${value.min_k}K 及以上`
  return `${value.max_k}K 及以下`
}

const cities = ref<string[]>([])
const task = ref<CollectionTask | null>(null)
const results = ref<CollectionResultSummary[]>([])
const loading = ref(false)
const defaultCdpUrl = ref('http://127.0.0.1:9223')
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

const loadResults = async (id: string, owner: number) => {
  const next = await collectionResultSummaries(id)
  if (owner === generation) results.value = next
}

const refresh = async (id: string, owner: number, force = false) => {
  if (pollBusy && !force) return
  if (!force) pollBusy = true
  const number = ++requestNumber
  try {
    const next = await collectionTask(id)
    if (owner === generation && number >= appliedNumber) {
      const prev = task.value
      const activityChanged =
        prev !== null &&
        (prev.progress?.list_used !== next.progress?.list_used ||
          prev.progress?.detail_used !== next.progress?.detail_used ||
          prev.counts?.qualified_new !== next.counts?.qualified_new ||
          prev.counts?.qualified_updated !== next.counts?.qualified_updated)
      task.value = next
      appliedNumber = number
      if (activityChanged) notifyBossActivityChanged()
      if (!activeExecution && prev?.status === 'running' && next.status !== 'running') {
        stopPolling()
        notifyBossActivityChanged()
        void loadResults(id, owner)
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

const create = async () => {
  const owner = ++generation
  stopPolling()
  loading.value = true
  createIssues.value = []
  try {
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
    const next = await createCollectionTask(snapshot, { ...settings.value })
    if (owner === generation) {
      task.value = next
      results.value = []
      ElMessage.success('采集任务已创建，搜索条件已冻结')
    }
  } catch (e) {
    if (owner === generation) {
      createIssues.value = e instanceof ApiError ? e.issues : []
      ElMessage.error(e instanceof Error ? e.message : '操作失败')
    }
  } finally {
    if (owner === generation) loading.value = false
  }
}

const execute = async (continued: boolean) => {
  if (!task.value) return
  const id = task.value.id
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
    if (owner === generation) {
      await refresh(id, owner, true)
      await loadResults(id, owner)
      const reasonLabel = task.value?.stop_reason
        ? collectionStopReasonLabel(task.value.stop_reason)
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
  try {
    const [config, cdpConfig] = await Promise.all([
      getCollectionConfig(),
      getChromeCdpConfig().catch(() => null),
    ])
    if (cdpConfig?.cdp_url) defaultCdpUrl.value = cdpConfig.cdp_url
    cities.value = Object.keys(config.cities)
    options.value = config.options
    localSalaryFilter.value = config.local_salary_filter ?? { min_k: null, max_k: null }
    settings.value = { ...config.defaults }
    task.value = await currentCollectionTask()
    if (task.value) {
      if (task.value.search.filter_version === 2) {
        search.value = JSON.parse(JSON.stringify(task.value.search)) as SearchSnapshot
        if (!search.value.cdp_url) search.value.cdp_url = defaultCdpUrl.value
        settings.value = { ...config.defaults, ...task.value.settings }
      } else if (!search.value.cdp_url) {
        search.value.cdp_url = defaultCdpUrl.value
      }
      await loadResults(task.value.id, generation)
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
    <el-card shadow="never">
      <template #header><b>搜索条件</b></template>
      <SearchForm v-model="search" :cities="cities" :options="options" />
      <p>
        一个关键词和城市；经验、学历与公司规模可多选。清空表示搜索不限，“经验不限／学历不限”为平台具体类别，可与其他类别共选。缺失字段保留。每次任务最多 1–10 批，默认 5 批；达到上限不表示全部采集。
      </p>
      <p class="salary-filter-note">
        本地卡片薪资过滤（沿用求职偏好）：{{ formatSalaryFilter(localSalaryFilter) }}
      </p>
      <p class="salary-filter-explain">
        说明：按岗位标示月薪的<b>起薪（下限）</b>过滤（列表卡片与详情明文薪资均会校验），仅保留起薪落在期望区间内的岗位（如设为 7K–15K，则保留 7-12K、15-22K，跳过 6-10K、16-25K）；面议、非月薪或未标月薪的岗位默认保留。如需调整请前往「候选人资料 → 求职偏好」。
      </p>
      <AdvancedSettings v-model="settings" v-model:search="search" />
      <el-alert
        v-if="search.connector_mode === 'chrome'"
        class="cdp-guide-alert"
        type="info"
        :closable="false"
        title="请先在「设置 → 连接配置」复制命令，在 Windows PowerShell 中启动专用 Chrome，并登录 BOSS 直聘网页版（https://www.zhipin.com）；采集期间请保持该 Chrome 窗口开启。"
      />
      <div class="actions">
        <el-button
          type="primary"
          :loading="loading"
          :disabled="!!task && ['pending', 'running'].includes(task.status)"
          @click="create"
        >创建本地任务</el-button>
        <el-button :disabled="!task || task.status !== 'pending'" :loading="loading" @click="run">
          开始采集
        </el-button>
        <el-button :disabled="!task || !['pending', 'running'].includes(task.status)" @click="pause">
          停止
        </el-button>
        <el-button :disabled="!task || !['paused', 'interrupted'].includes(task.status)" :loading="loading" @click="resume">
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
    <TaskProgress v-if="task" :task="task" :options="options" />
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

.actions {
  display: flex;
  gap: 10px;
  margin-top: 18px;
}
</style>
