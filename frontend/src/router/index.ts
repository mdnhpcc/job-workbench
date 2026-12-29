import { createMemoryHistory, createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import OverviewView from '../views/OverviewView.vue'
import CandidateProfileView from '../views/CandidateProfileView.vue'
import SettingsView from '../views/SettingsView.vue'
import CollectionView from '../views/CollectionView.vue'
import ScreeningView from '../views/ScreeningView.vue'
import JobBoardView from '../views/JobBoardView.vue'
import DiagnosticsView from '../views/DiagnosticsView.vue'

export const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/overview' },
  {
    path: '/overview',
    component: OverviewView,
    meta: { title: '工作台总览', subtitle: '求职漏斗、最新 HR 回复与今日安全节奏一览' },
  },
  {
    path: '/candidates',
    component: CandidateProfileView,
    meta: { title: '候选人资料', subtitle: '事实母版、求职偏好与简历选材配置' },
  },
  {
    path: '/jobs',
    component: CollectionView,
    meta: { title: '岗位采集', subtitle: '搜索条件配置、任务进度与岗位入库' },
  },
  {
    path: '/screening',
    component: ScreeningView,
    meta: { title: '模型筛选', subtitle: '四维评分筛选、批次进度与历史详情' },
  },
  {
    path: '/board',
    component: JobBoardView,
    meta: { title: '岗位看板', subtitle: '待沟通筛选、定制材料、人工确认发送与跟进' },
  },
  {
    path: '/diagnostics',
    component: DiagnosticsView,
    meta: { title: '复盘诊断', subtitle: '投递漏斗转化、高分被拒定位与高频 JD 硬缺口体检' },
  },
  {
    path: '/settings',
    component: SettingsView,
    meta: { title: '设置', subtitle: '连接配置、评分福利阈值与发送监测安全策略' },
  },
]

const history = typeof window === 'undefined' ? createMemoryHistory() : createWebHistory()

export default createRouter({
  history,
  routes,
  scrollBehavior: () => ({ top: 0 }),
})
