export type SourceKind = 'manual' | 'md' | 'docx' | 'pdf'
export interface SourceRef { kind: SourceKind; locator: string }
export interface TextFact { id: string; text: string; source: SourceRef; group_id?:string }
export interface ContentGroup { id:string; title:string; source:SourceRef }
export interface WorkGroup extends ContentGroup { title_kind?:'structural'|'content'; time?:string; tech_stack?:string }
export interface NamedFact extends TextFact { label: string; show_in_header?: boolean }
export interface ProjectFact { id: string; name: string; role: string; time: string; tech_stack?: string; source: SourceRef; content: TextFact[]; groups?:ContentGroup[] }
export interface WorkFact { id: string; company: string; position: string; time: string; source: SourceRef; content: TextFact[]; groups?:WorkGroup[] }
export type WorkSectionTitle = '工作经历' | '实习经历' | '工作与实习经历'
export const WORK_SECTION_TITLES: WorkSectionTitle[] = ['工作经历', '实习经历', '工作与实习经历']
export const DEFAULT_SECTION_ORDER = [
  'summary',
  'skills',
  'work_experiences',
  'projects',
  'education',
  'certificates',
] as const
export type ResumeSectionKey = (typeof DEFAULT_SECTION_ORDER)[number]
export const SECTION_LABELS: Record<ResumeSectionKey, string> = {
  summary: '个人总结',
  skills: '专业技能',
  work_experiences: '工作经历',
  projects: '项目经历',
  education: '教育经历',
  certificates: '技能证书',
}
export const FACT_LIMITS = {
  basicInfo: 30,
  headerExtra: 4,
  summary: 20,
  education: 20,
  certificates: 20,
  skills: 15,
  projects: 8,
  projectItems: 10,
  projectGroups: 8,
  workExperiences: 8,
  workGroups: 8,
  manualWorkItems: 20,
} as const
export type PresentationFont = 'MicrosoftYaHei' | 'MicrosoftYaHei-Bold' | 'ArialMT' | 'Arial-Black' | 'Arial-BoldItalicMT' | 'Arial-ItalicMT'
export type PresentationColor = '#222222' | '#000000' | '#555555' | '#888888' | '#1f4e79'
export interface PresentationRun { start: number; end: number; font: PresentationFont; color: PresentationColor }
export interface BoundPresentation { text_sha256: string; runs: PresentationRun[] }

export interface CandidateFacts {
  basic_info: NamedFact[]; summary?: TextFact[]; education: TextFact[]; certificates: TextFact[]
  projects: ProjectFact[]; work_experiences: WorkFact[]; skills: TextFact[]
  work_section_title?: WorkSectionTitle
  section_order?: ResumeSectionKey[]
  photo?: ResumePhoto
  presentation?: Record<string, BoundPresentation>
}
export interface ResumePhoto {media_type:'image/jpeg'|'image/png';data_base64:string;width:number;height:number;sha256:string}
export interface JobPreferences {
  target_directions: string[]
  target_core_work: string
  excluded_work: string
  salary_range: string
  salary_min_k?: number | null
  salary_max_k?: number | null
  hard_limits: string[]
  priorities: string[]
  greeting_preference: string
  ai_assist_enabled: boolean
}
export type TargetPages = 'auto' | '1' | '2'
export type WorkSubprojectOrderMode = 'chronological' | 'relevance'
export interface GroupSelection { id: string; enabled?: boolean; fixed: boolean; item_display_count?: number }
export interface ParentSelection {
  id: string
  enabled?: boolean
  fixed: boolean
  candidate_content_ids: string[]
  fixed_content_ids: string[]
  item_display_count?: number
  group_selections?: GroupSelection[]
}
export interface ResumeSelection {
  projects: ParentSelection[]
  fixed_skill_ids: string[]
  candidate_skill_ids: string[]
  work_experiences: ParentSelection[]
  project_display_count: number
  project_item_display_count: number
  skill_display_count: number
  work_item_display_count: number
  display_counts_confirmed: boolean
  target_pages?: TargetPages
  work_subproject_order_mode?: WorkSubprojectOrderMode
  fixed_min_items?: number
}
export const SELECTION_LIMITS = {
  projects: 8,
  projectItems: 10,
  skills: 15,
  workItems: 20,
} as const
export interface Versioned<T> { id: string; seq: number; schema_version: number; payload_sha256: string; created_at: string; payload: T; fact_version_id?: string }
export interface CurrentProfile { facts: Versioned<CandidateFacts> | null; preferences: Versioned<JobPreferences> | null; selection: Versioned<ResumeSelection> | null }
export interface UnclassifiedText { text: string; source: string }
export interface ImportResolution {source:string;action:'mapped'|'exclude';target_id?:string;reason?:string}
export interface ImportPreview { preview_id: string; filename: string; facts: CandidateFacts; unclassified: UnclassifiedText[]; warnings: string[]; classification?:string; validation_error?:string|null }

export const newId = (prefix: string) => `${prefix}_${crypto.randomUUID().replaceAll('-', '')}`
export const manualSource = (): SourceRef => ({ kind: 'manual', locator: 'manual-editor' })
export const emptyFacts = (): CandidateFacts => ({ basic_info: [], summary: [], education: [], certificates: [], projects: [], work_experiences: [], skills: [] })
export const emptyPreferences = (): JobPreferences => ({
  target_directions: [],
  target_core_work: '',
  excluded_work: '',
  salary_range: '',
  salary_min_k: null,
  salary_max_k: null,
  hard_limits: [],
  priorities: [],
  greeting_preference: '',
  ai_assist_enabled: true,
})
export const emptySelection = (): ResumeSelection => ({ projects: [], fixed_skill_ids: [], candidate_skill_ids: [], work_experiences: [], project_display_count: 0, project_item_display_count: 0, skill_display_count: 0, work_item_display_count: 0, display_counts_confirmed: false, target_pages: '2', work_subproject_order_mode: 'chronological', fixed_min_items: 3 })
const defaultWorkBucketMax = (facts: CandidateFacts): number => {
  let largest = 0
  for (const work of facts.work_experiences) {
    const contentIds = new Set((work.groups ?? []).filter(g => g.title_kind === 'content').map(g => g.id))
    if (!contentIds.size) {
      largest = Math.max(largest, work.content.length)
      continue
    }
    largest = Math.max(largest, work.content.filter(item => !item.group_id || !contentIds.has(item.group_id)).length)
    for (const gid of contentIds) {
      largest = Math.max(largest, work.content.filter(item => item.group_id === gid).length)
    }
  }
  return largest
}
export const candidateSelectionForFacts = (facts: CandidateFacts): ResumeSelection => ({
  ...emptySelection(),
  projects: facts.projects.map((item) => ({
    id: item.id,
    fixed: false,
    candidate_content_ids: item.content.map((child) => child.id),
    fixed_content_ids: [],
    item_display_count: Math.min(item.content.length, SELECTION_LIMITS.projectItems),
  })),
  candidate_skill_ids: facts.skills.map((item) => item.id),
  work_experiences: facts.work_experiences.map((item) => {
    const contentGroups = (item.groups ?? []).filter(g => g.title_kind === 'content')
    const contentIds = new Set(contentGroups.map(g => g.id))
    if (contentGroups.length) {
      const overviewCount = item.content.filter(c => !c.group_id || !contentIds.has(c.group_id)).length
      return {
        id: item.id,
        fixed: false,
        candidate_content_ids: item.content.map((child) => child.id),
        fixed_content_ids: [],
        item_display_count: Math.min(overviewCount, SELECTION_LIMITS.workItems),
        group_selections: contentGroups.map(g => ({
          id: g.id,
          fixed: false,
          item_display_count: Math.min(
            item.content.filter(c => c.group_id === g.id).length,
            SELECTION_LIMITS.workItems,
          ),
        })),
      }
    }
    return {
      id: item.id,
      fixed: false,
      candidate_content_ids: item.content.map((child) => child.id),
      fixed_content_ids: [],
      item_display_count: Math.min(item.content.length, SELECTION_LIMITS.workItems),
    }
  }),
  project_display_count: Math.min(facts.projects.length, SELECTION_LIMITS.projects),
  project_item_display_count: Math.min(Math.max(0, ...facts.projects.map(p => p.content.length)), SELECTION_LIMITS.projectItems),
  skill_display_count: Math.min(facts.skills.length, SELECTION_LIMITS.skills),
  work_item_display_count: Math.min(defaultWorkBucketMax(facts), SELECTION_LIMITS.workItems),
  display_counts_confirmed: false,
  target_pages: '2',
  work_subproject_order_mode: 'chronological',
})
