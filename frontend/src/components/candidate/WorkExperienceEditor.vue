<script setup lang="ts">
import { ElButton, ElCard, ElInput, ElMessage, ElOption, ElSelect } from 'element-plus'
import { computed } from 'vue'
import type { CandidateFacts, TextFact, WorkFact, WorkGroup } from '../../types/candidate'
import { FACT_LIMITS, WORK_SECTION_TITLES } from '../../types/candidate'
import BoldableTextarea from './BoldableTextarea.vue'
import { prunePresentation } from './keywordBoldModel'
import {
  addTextItem,
  addWork,
  addWorkSubproject,
  convertWorkSubprojectToProject,
  moveArrayItem,
  moveContentWithinGroup,
  moveWorkSubproject,
  removeGroupPreserveContent,
  workBodyLimit,
} from './factEditorModel'

const props = withDefaults(defineProps<{ canMoveUp?: boolean; canMoveDown?: boolean }>(), {
  canMoveUp: false,
  canMoveDown: false,
})
const emit = defineEmits<{ moveUp: []; moveDown: [] }>()
const facts = defineModel<CandidateFacts>({ required: true })
const limit = computed(() => workBodyLimit())
const sectionTitle = computed({
  get: () => facts.value.work_section_title ?? '工作经历',
  set: (value) => {
    if (value === '工作经历') delete facts.value.work_section_title
    else facts.value.work_section_title = value
  },
})

const ungroupedItems = (work: WorkFact): TextFact[] => work.content.filter(item => !item.group_id)
const groupItems = (work: WorkFact, groupId: string): TextFact[] => work.content.filter(item => item.group_id === groupId)

const onAddWork = () => {
  const res = addWork(facts.value)
  if (!res.ok && res.message) ElMessage.warning(res.message)
}

const onAddSubproject = (work: WorkFact) => {
  const res = addWorkSubproject(work, 'content')
  if (!res.ok && res.message) ElMessage.warning(res.message)
}

const onAddBody = (work: WorkFact, groupId?: string) => {
  const res = addTextItem(work.content, 'work_item', limit.value, groupId)
  if (!res.ok && res.message) ElMessage.warning(res.message)
}

const removeBodyById = (work: WorkFact, id: string) => {
  const idx = work.content.findIndex(item => item.id === id)
  if (idx >= 0) {
    work.content.splice(idx, 1)
    prunePresentation(facts.value)
  }
}

const onConvertToProject = (workIndex: number, group: WorkGroup) => {
  const res = convertWorkSubprojectToProject(facts.value, workIndex, group.id)
  if (!res.ok) {
    ElMessage.warning(res.message ?? '转换失败')
    return
  }
  if (res.emptyWorkWarning) ElMessage.warning(res.message!)
  else ElMessage.success(res.message!)
}
</script>

<template>
  <el-card shadow="never">
    <template #header>
      <div class="card-title">
        <div class="title-left">
          <b>工作经历（最多 {{ FACT_LIMITS.workExperiences }} 段）</b>
          <label class="title-select">
            <span>板块展示标题</span>
            <el-select v-model="sectionTitle" size="small" style="width: 150px" aria-label="工作板块展示标题">
              <el-option v-for="title in WORK_SECTION_TITLES" :key="title" :label="title" :value="title" />
            </el-select>
          </label>
        </div>
        <div class="btn-group">
          <el-button size="small" :disabled="!props.canMoveUp" @click="emit('moveUp')">模块上移</el-button>
          <el-button size="small" :disabled="!props.canMoveDown" @click="emit('moveDown')">模块下移</el-button>
          <el-button @click="onAddWork">添加经历</el-button>
        </div>
      </div>
    </template>

    <div v-if="!facts.work_experiences.length" class="empty-hint">
      暂无工作经历（如果你是在校生或暂无全职工作，可直接留空，成品简历将自动隐藏工作板块）。
    </div>

    <div v-for="(work, wIndex) in facts.work_experiences" :key="work.id" class="work-block">
      <div class="work-head-row">
        <el-input v-model="work.company" placeholder="公司名称" />
        <el-input v-model="work.position" placeholder="职位 / 角色（可选）" />
        <el-input v-model="work.time" placeholder="时间，如 2024.03 - 2026.07（可选）" />
        <div class="btn-group">
          <el-button size="small" :disabled="wIndex === 0" @click="moveArrayItem(facts.work_experiences, wIndex, -1)">上移</el-button>
          <el-button size="small" :disabled="wIndex === facts.work_experiences.length - 1" @click="moveArrayItem(facts.work_experiences, wIndex, 1)">下移</el-button>
          <el-button size="small" type="danger" plain @click="facts.work_experiences.splice(wIndex, 1); prunePresentation(facts)">删除经历</el-button>
        </div>
      </div>

      <p v-if="!work.content.length && !(work.groups?.length)" class="gentle-notice">
        提示：当前公司暂无正文（可在下方添加公司总体要点或工作子项目；若只想保留公司履历以防时间线断层，也可暂留空）。
      </p>

      <div class="sub-area">
        <div class="sub-area-head">
          <span>公司总体职责 / 业绩（可选，无子项目归属的要点）</span>
          <el-button size="small" @click="onAddBody(work)">添加总体要点（{{ work.content.length }}/{{ limit }}）</el-button>
        </div>
        <div v-for="(item, uIdx) in ungroupedItems(work)" :key="item.id" :data-fact-id="item.id" class="bullet-row">
          <BoldableTextarea v-model="item.text" :facts="facts" :fact-id="item.id" placeholder="公司总体职责或核心业绩" />
          <div class="btn-group">
            <el-button size="small" :disabled="uIdx === 0" @click="moveContentWithinGroup(work, item.id, -1)">上移</el-button>
            <el-button size="small" :disabled="uIdx === ungroupedItems(work).length - 1" @click="moveContentWithinGroup(work, item.id, 1)">下移</el-button>
            <el-button size="small" @click="removeBodyById(work, item.id)">删除</el-button>
          </div>
        </div>
      </div>

      <div v-for="(group, gIndex) in work.groups ?? []" :key="group.id" class="subproject-card">
        <div class="subproject-head">
          <el-input v-model="group.title" placeholder="子项目或工作阶段名称" />
          <el-input v-model="group.time" placeholder="子项目时间（可选）" />
          <label class="kind-label">
            <span>类型</span>
            <select v-model="group.title_kind" aria-label="工作分组标题类型">
              <option :value="undefined">待确认（暂不在简历展示）</option>
              <option value="structural">分类标签（仅归类，简历中隐藏）</option>
              <option value="content">子项目标题（作为小标题印在简历中）</option>
            </select>
          </label>
        </div>
        <p class="group-kind-tip">说明：填具体子项目名（如「多仓发货工作台」）请选「子项目标题」，会印在简历中并支持转为独立项目；若只是归类词（如「工作内容」「核心职责」）请选「分类标签」，简历中只显示下方要点、不印该标题。</p>

        <div class="subproject-meta-row">
          <el-input
            v-model="group.tech_stack"
            placeholder="子项目技术栈（可选，不计入正文条数，如：Python、FastAPI、MySQL）"
          />
          <div class="btn-group">
            <el-button size="small" :disabled="gIndex === 0" @click="moveWorkSubproject(work, gIndex, -1)">上移</el-button>
            <el-button size="small" :disabled="gIndex === (work.groups?.length ?? 0) - 1" @click="moveWorkSubproject(work, gIndex, 1)">下移</el-button>
            <el-button size="small" :disabled="group.title_kind === 'structural'" @click="onConvertToProject(wIndex, group)">转为独立项目</el-button>
            <el-button size="small" @click="removeGroupPreserveContent(work, group.id)">删除分组（保留正文）</el-button>
          </div>
        </div>

        <div v-for="(item, gItemIdx) in groupItems(work, group.id)" :key="item.id" :data-fact-id="item.id" class="bullet-row">
          <BoldableTextarea v-model="item.text" :facts="facts" :fact-id="item.id" placeholder="该子项目下的具体要点" />
          <div class="btn-group">
            <el-button size="small" :disabled="gItemIdx === 0" @click="moveContentWithinGroup(work, item.id, -1)">上移</el-button>
            <el-button size="small" :disabled="gItemIdx === groupItems(work, group.id).length - 1" @click="moveContentWithinGroup(work, item.id, 1)">下移</el-button>
            <el-button size="small" @click="removeBodyById(work, item.id)">删除</el-button>
          </div>
        </div>

        <div class="subproject-foot">
          <el-button size="small" @click="onAddBody(work, group.id)">在此子项目下添加要点（总正文 {{ work.content.length }}/{{ limit }}）</el-button>
        </div>
      </div>

      <div class="work-foot">
        <el-button size="small" plain @click="onAddSubproject(work)">添加工作子项目 / 分组（{{ work.groups?.length ?? 0 }}/{{ FACT_LIMITS.workGroups }}）</el-button>
        <span class="count-hint">当前工作正文总计：{{ work.content.length }} / {{ limit }} 条（子项目标题与技术栈不计条数）</span>
      </div>
    </div>
  </el-card>
</template>

<style scoped>
.card-title{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.title-left{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.title-select{display:flex;align-items:center;gap:8px;font-size:13px;color:#52617c;font-weight:400}
.empty-hint{color:#66748d;font-size:13px}
.work-block{padding:16px 0;border-bottom:1px solid #e2e9f3;display:grid;min-width:0;gap:12px}
.work-block>*{min-width:0}
.work-block:last-child{border-bottom:none;padding-bottom:0}
.work-head-row{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1.2fr) minmax(0,1.1fr) auto;gap:10px;align-items:center}
.gentle-notice{margin:0;padding:8px 12px;border-radius:6px;background:#fff9ec;border:1px solid #f2dca8;color:#7d5a16;font-size:12px}
.sub-area{display:grid;min-width:0;gap:8px;padding:10px 12px;border-radius:6px;background:#fafcff;border:1px dashed #d7e2f1}
.sub-area-head{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:13px;color:#465672;flex-wrap:wrap}
.subproject-card{padding:12px;border:1px solid #d5e1f2;border-radius:8px;background:#f8fbff;display:grid;min-width:0;gap:10px}
.subproject-card>*{min-width:0}
.subproject-head{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr) auto;gap:10px;align-items:center}
.kind-label{display:flex;align-items:center;gap:6px;font-size:12px;color:#52617c}
.kind-label select{height:32px;max-width:100%;border:1px solid #dcdfe6;border-radius:4px;padding:0 8px;background:white}
.group-kind-tip{margin:0;font-size:12px;line-height:1.5;color:#52617c}
.subproject-meta-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px;align-items:center}
.bullet-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px;align-items:start}
.work-head-row>*,.subproject-head>*,.subproject-meta-row>*,.bullet-row>*{min-width:0}
.btn-group{display:flex;gap:6px;flex-wrap:wrap}
.subproject-foot,.work-foot{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.count-hint{font-size:12px;color:#66748d}
@media (max-width:1180px){
  .work-head-row,.subproject-head,.subproject-meta-row,.bullet-row{grid-template-columns:1fr}
}
</style>
