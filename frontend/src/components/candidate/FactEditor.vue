<script setup lang="ts">
import { ElButton, ElCard, ElInput, ElMessage, ElUpload, type UploadFile } from 'element-plus'
import { computed, ref, watchEffect } from 'vue'
import type { CandidateFacts, ProjectFact, ResumeSectionKey, TextFact } from '../../types/candidate'
import { FACT_LIMITS, manualSource, newId } from '../../types/candidate'
import { lowResolution, readResumePhoto } from './resumePhoto'
import BoldableTextarea from './BoldableTextarea.vue'
import { prunePresentation } from './keywordBoldModel'
import MasterGuideBanner from './MasterGuideBanner.vue'
import WorkExperienceEditor from './WorkExperienceEditor.vue'
import {
  addProject,
  addTextItem,
  convertProjectToWorkSubproject,
  effectiveSectionOrder,
  headerExtraCount,
  isDefaultHeaderField,
  moveArrayItem,
  moveContentWithinGroup,
  moveSectionOrder,
  onBasicLabelChange,
  toggleHeaderField,
} from './factEditorModel'

const facts = defineModel<CandidateFacts>({ required: true })
const emit = defineEmits<{ photoReading: [busy: boolean] }>()

watchEffect(() => {
  facts.value.summary ??= []
})

const photoLoading = ref(false)
let photoTicket = 0
const cancelPhoto = () => {
  ++photoTicket
  photoLoading.value = false
  emit('photoReading', false)
}

const processPhotoFile = async (file: File | undefined) => {
  if (!file) {
    cancelPhoto()
    return
  }
  const ticket = ++photoTicket
  const target = facts.value
  photoLoading.value = true
  emit('photoReading', true)
  try {
    const photo = await readResumePhoto(file)
    if (ticket !== photoTicket || facts.value !== target) return
    facts.value.photo = photo
    if (lowResolution(photo)) {
      ElMessage.warning('照片清晰度偏低，建议使用更清晰原图；现有长方形比例保持。')
    }
  } catch (error) {
    if (ticket === photoTicket) {
      ElMessage.error(error instanceof Error ? error.message : '照片读取失败，原照片已保留。')
    }
  } finally {
    if (ticket === photoTicket) {
      photoLoading.value = false
      emit('photoReading', false)
    }
  }
}

const onPhotoUpload = (uploadFile: UploadFile) => processPhotoFile(uploadFile.raw)

const removePhoto = () => {
  cancelPhoto()
  delete facts.value.photo
}

const selectedHeaderExtras = computed(() => headerExtraCount(facts.value))
const moveTargets = ref<Record<string, number>>({})

const onToggleHeader = (id: string, event: Event) => {
  const input = event.target as HTMLInputElement
  const res = toggleHeaderField(facts.value, id, input.checked)
  if (!res.ok) {
    input.checked = false
    if (res.message) ElMessage.warning(res.message)
  }
}

const onAddBasicField = () => {
  if (facts.value.basic_info.length >= FACT_LIMITS.basicInfo) {
    ElMessage.warning(`基本信息最多 ${FACT_LIMITS.basicInfo} 项`)
    return
  }
  facts.value.basic_info.push({ id: newId('basic'), label: '', text: '', source: manualSource() })
}

const onAddSectionText = (key: 'summary' | 'education' | 'certificates' | 'skills', limit: number) => {
  const list = facts.value[key] ?? []
  facts.value[key] = list
  const res = addTextItem(list, key, limit)
  if (!res.ok && res.message) ElMessage.warning(res.message)
}

const onAddProject = () => {
  const res = addProject(facts.value)
  if (!res.ok && res.message) ElMessage.warning(res.message)
}

const onAddProjectBody = (project: ProjectFact) => {
  const res = addTextItem(project.content, 'project_item', FACT_LIMITS.projectItems)
  if (!res.ok && res.message) ElMessage.warning(res.message)
}

const onConvertProjectToWork = (pIndex: number, projectId: string) => {
  if (!facts.value.work_experiences.length) return
  const targetIndex = moveTargets.value[projectId] ?? 0
  const res = convertProjectToWorkSubproject(facts.value, pIndex, targetIndex)
  if (!res.ok) ElMessage.warning(res.message ?? '移入失败')
  else ElMessage.success(res.message!)
}

const sectionOrder = computed(() => effectiveSectionOrder(facts.value))

const simpleSections = {
  summary: { key: 'summary' as const, title: '个人总结', limit: FACT_LIMITS.summary, hint: '' },
  education: { key: 'education' as const, title: '教育经历', limit: FACT_LIMITS.education, hint: '支持多段（如本硕）；建议写学校、专业、学历与时间即可。' },
  certificates: { key: 'certificates' as const, title: '证书', limit: FACT_LIMITS.certificates, hint: '' },
  skills: { key: 'skills' as const, title: '技能', limit: FACT_LIMITS.skills, hint: `最多 ${FACT_LIMITS.skills} 条` },
} satisfies Record<'summary' | 'education' | 'certificates' | 'skills', { key: 'summary' | 'education' | 'certificates' | 'skills'; title: string; limit: number; hint: string }>

const simpleSectionFor = (key: ResumeSectionKey) =>
  key === 'summary' || key === 'education' || key === 'certificates' || key === 'skills'
    ? simpleSections[key]
    : null
</script>

<template>
  <div class="editor-stack">
    <MasterGuideBanner :facts="facts" />

    <el-card shadow="never">
      <template #header>
        <div class="card-title">
          <b>基本信息</b>
          <span class="sub-hint">姓名、手机、邮箱、微信默认展示；附加字段可选展示到简历抬头（已选 {{ selectedHeaderExtras }}/{{ FACT_LIMITS.headerExtra }} 项）</span>
        </div>
      </template>
      <div class="photo-editor">
        <span>证件照</span>
        <el-upload
          :auto-upload="false"
          :show-file-list="false"
          accept="image/jpeg,image/png"
          :disabled="photoLoading"
          :on-change="onPhotoUpload"
        >
          <el-button size="small" :disabled="photoLoading" aria-label="上传证件照">
            {{ facts.photo ? '更换证件照' : '上传证件照' }}
          </el-button>
        </el-upload>
        <template v-if="facts.photo">
          <img :src="`data:${facts.photo.media_type};base64,${facts.photo.data_base64}`" alt="证件照草稿" />
          <span>{{ facts.photo.width }} × {{ facts.photo.height }}</span>
          <span v-if="lowResolution(facts.photo)">清晰度偏低，建议使用更清晰原图</span>
          <el-button @click="removePhoto">移除照片</el-button>
        </template>
        <span v-if="photoLoading">正在读取照片…</span>
      </div>

      <div v-for="(item, index) in facts.basic_info" :key="item.id" class="basic-row">
        <el-input v-model="item.label" placeholder="字段，如姓名 / 现居城市 / GitHub" @update:model-value="onBasicLabelChange(facts, index)" />
        <el-input v-model="item.text" placeholder="完整内容" />
        <label v-if="!isDefaultHeaderField(item, index)" class="header-toggle">
          <input type="checkbox" :checked="!!item.show_in_header" @change="e => onToggleHeader(item.id, e)" />
          <span>展示到简历抬头</span>
        </label>
        <span v-else class="default-badge">默认抬头字段</span>
        <div class="btn-group">
          <el-button size="small" :disabled="index === 0" @click="moveArrayItem(facts.basic_info, index, -1)">上移</el-button>
          <el-button size="small" :disabled="index === facts.basic_info.length - 1" @click="moveArrayItem(facts.basic_info, index, 1)">下移</el-button>
          <el-button size="small" @click="facts.basic_info.splice(index, 1)">删除</el-button>
        </div>
      </div>
      <el-button :disabled="facts.basic_info.length >= FACT_LIMITS.basicInfo" @click="onAddBasicField">
        添加字段（{{ facts.basic_info.length }}/{{ FACT_LIMITS.basicInfo }}）
      </el-button>
    </el-card>

    <template v-for="(sectionKey, sIndex) in sectionOrder" :key="sectionKey">
      <el-card v-if="simpleSectionFor(sectionKey)" shadow="never">
        <template #header>
          <div class="card-title">
            <div class="title-left">
              <b>{{ simpleSectionFor(sectionKey)!.title }}</b>
              <span v-if="simpleSectionFor(sectionKey)!.hint" class="sub-hint">{{ simpleSectionFor(sectionKey)!.hint }}</span>
            </div>
            <div class="btn-group">
              <el-button size="small" :disabled="sIndex === 0" @click="moveSectionOrder(facts, sIndex, -1)">模块上移</el-button>
              <el-button size="small" :disabled="sIndex === sectionOrder.length - 1" @click="moveSectionOrder(facts, sIndex, 1)">模块下移</el-button>
            </div>
          </div>
        </template>
        <div
          v-for="(item, index) in (facts[simpleSectionFor(sectionKey)!.key] as TextFact[])"
          :key="item.id"
          :data-fact-id="item.id"
          class="row single"
        >
          <BoldableTextarea v-if="simpleSectionFor(sectionKey)!.key === 'skills'" v-model="item.text" :facts="facts" :fact-id="item.id" />
          <el-input v-else v-model="item.text" type="textarea" :rows="2" />
          <div class="btn-group">
            <el-button size="small" :disabled="index === 0" @click="moveArrayItem(facts[simpleSectionFor(sectionKey)!.key]!, index, -1)">上移</el-button>
            <el-button size="small" :disabled="index === facts[simpleSectionFor(sectionKey)!.key]!.length - 1" @click="moveArrayItem(facts[simpleSectionFor(sectionKey)!.key]!, index, 1)">下移</el-button>
            <el-button size="small" @click="facts[simpleSectionFor(sectionKey)!.key]!.splice(index, 1); prunePresentation(facts)">删除</el-button>
          </div>
        </div>
        <el-button @click="onAddSectionText(simpleSectionFor(sectionKey)!.key, simpleSectionFor(sectionKey)!.limit)">
          添加（{{ facts[simpleSectionFor(sectionKey)!.key]?.length ?? 0 }}/{{ simpleSectionFor(sectionKey)!.limit }}）
        </el-button>
      </el-card>

      <WorkExperienceEditor
        v-else-if="sectionKey === 'work_experiences'"
        v-model="facts"
        :can-move-up="sIndex > 0"
        :can-move-down="sIndex < sectionOrder.length - 1"
        @move-up="moveSectionOrder(facts, sIndex, -1)"
        @move-down="moveSectionOrder(facts, sIndex, 1)"
      />

      <el-card v-else shadow="never">
        <template #header>
          <div class="card-title">
            <b>项目经历（最多 {{ FACT_LIMITS.projects }} 个）</b>
            <div class="btn-group">
              <el-button size="small" :disabled="sIndex === 0" @click="moveSectionOrder(facts, sIndex, -1)">模块上移</el-button>
              <el-button size="small" :disabled="sIndex === sectionOrder.length - 1" @click="moveSectionOrder(facts, sIndex, 1)">模块下移</el-button>
              <el-button @click="onAddProject">添加项目（{{ facts.projects.length }}/{{ FACT_LIMITS.projects }}）</el-button>
            </div>
          </div>
        </template>
        <div v-if="!facts.projects.length" class="empty-hint">
          暂无独立项目经历（若所有项目已写在上方工作经历里，此处留空即可自然呈现“纯工作经历式”或“嵌套式”）。
        </div>
        <div v-for="(project, pIndex) in facts.projects" :key="project.id" class="group">
          <div class="project-head-row">
            <el-input v-model="project.name" placeholder="项目名称" />
            <el-input v-model="project.role" placeholder="角色（可选）" />
            <el-input v-model="project.time" placeholder="时间（可选）" />
            <div class="btn-group">
              <el-button size="small" :disabled="pIndex === 0" @click="moveArrayItem(facts.projects, pIndex, -1)">上移</el-button>
              <el-button size="small" :disabled="pIndex === facts.projects.length - 1" @click="moveArrayItem(facts.projects, pIndex, 1)">下移</el-button>
              <el-button size="small" type="danger" plain @click="facts.projects.splice(pIndex, 1); prunePresentation(facts)">删除项目</el-button>
            </div>
          </div>
          <div class="project-meta-row">
            <el-input v-model="project.tech_stack" placeholder="技术栈（可选，不计入正文条数，如：Python、Vue、MySQL）" />
            <div v-if="facts.work_experiences.length" class="convert-box">
              <select
                v-if="facts.work_experiences.length > 1"
                :value="moveTargets[project.id] ?? 0"
                aria-label="选择移入的工作经历"
                @change="e => { moveTargets[project.id] = Number((e.target as HTMLSelectElement).value) }"
              >
                <option v-for="(w, wi) in facts.work_experiences" :key="w.id" :value="wi">
                  {{ w.company || `工作经历 ${wi + 1}` }}
                </option>
              </select>
              <el-button size="small" @click="onConvertProjectToWork(pIndex, project.id)">移入工作经历</el-button>
            </div>
          </div>

          <div v-for="(item, itemIdx) in project.content" :key="item.id" :data-fact-id="item.id" class="row single">
            <BoldableTextarea v-model="item.text" :facts="facts" :fact-id="item.id" placeholder="项目内容条目" />
            <div class="btn-group">
              <el-button
                size="small"
                :disabled="!project.groups?.length && itemIdx === 0"
                @click="project.groups?.length ? moveContentWithinGroup(project, item.id, -1) : moveArrayItem(project.content, itemIdx, -1)"
              >
                上移
              </el-button>
              <el-button
                size="small"
                :disabled="!project.groups?.length && itemIdx === project.content.length - 1"
                @click="project.groups?.length ? moveContentWithinGroup(project, item.id, 1) : moveArrayItem(project.content, itemIdx, 1)"
              >
                下移
              </el-button>
              <el-button size="small" @click="project.content.splice(project.content.indexOf(item), 1); prunePresentation(facts)">删除</el-button>
            </div>
          </div>
          <el-button size="small" @click="onAddProjectBody(project)">添加内容（{{ project.content.length }}/{{ FACT_LIMITS.projectItems }}）</el-button>
        </div>
      </el-card>
    </template>
  </div>
</template>

<style scoped>
.editor-stack{display:grid;min-width:0;max-width:100%;gap:16px}
.editor-stack>*{min-width:0}
.row{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr) auto;gap:10px;margin:10px 0}
.row.single{grid-template-columns:minmax(0,1fr) auto;align-items:start}
.basic-row{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.6fr) auto auto;gap:10px;margin-bottom:10px;align-items:center}
.project-head-row{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr) minmax(0,1fr) auto;gap:10px;margin-bottom:10px;align-items:center}
.project-meta-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px;margin-bottom:10px;align-items:center}
.row>*,.basic-row>*,.project-head-row>*,.project-meta-row>*{min-width:0}
.convert-box{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.convert-box select{height:28px;max-width:100%;border:1px solid #dcdfe6;border-radius:4px;padding:0 6px}
.item-ops{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.item-ops select{height:28px;max-width:100%;border:1px solid #dcdfe6;border-radius:4px;padding:0 6px}
.header-toggle{display:flex;align-items:center;gap:6px;font-size:12px;color:#3d4c66;white-space:nowrap}
.default-badge{font-size:12px;color:#7a869a;white-space:nowrap}
.sub-hint,.empty-hint{font-size:12px;color:#66748d;font-weight:400}
.btn-group{display:flex;gap:6px;flex-wrap:wrap}
.group{padding:14px 0;border-bottom:1px solid #e7edf5;min-width:0}
.group:last-child{border-bottom:none;padding-bottom:0}
.card-title{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.title-left{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.photo-editor{display:flex;flex-wrap:wrap;align-items:center;gap:12px;margin-bottom:16px}
.photo-editor p{flex-basis:100%;color:#66748d;font-size:13px}
.photo-editor img{width:84px;height:118px;object-fit:contain;border:1px solid #e2e9f3;image-orientation:from-image}
@media (max-width:1180px){
  .basic-row,.project-head-row,.project-meta-row,.row,.row.single{grid-template-columns:1fr}
}
</style>
