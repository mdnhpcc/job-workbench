import { describe, expect, it } from 'vitest'
import editorSource from './PreferenceEditor.vue?raw'
import profileViewSource from '../../views/CandidateProfileView.vue?raw'
import { emptyPreferences } from '../../types/candidate'

describe('PreferenceEditor salary dropdowns & CandidateProfileView validation', () => {
  it('renders 3K-50K dropdowns plus 不限 without explanation copy beside salary controls and explains AI assist', () => {
    const salaryBlock = editorSource.slice(
      editorSource.indexOf('<div class="salary-field'),
      editorSource.indexOf('<div><b>常见硬性底线'),
    )
    expect(editorSource).toContain('期望月薪')
    expect(editorSource).toContain('aria-label="最低月薪"')
    expect(editorSource).toContain('aria-label="最高月薪"')
    expect(editorSource).toContain('label="不限"')
    expect(editorSource).toContain(':value="UNBOUNDED_SALARY"')
    expect(editorSource).toContain('length: 48')
    expect(editorSource).toContain('index + 3')
    expect(salaryBlock).not.toContain('例如')
    expect(salaryBlock).not.toContain('通俗示例')
    expect(editorSource).not.toContain('el-input v-model="preferences.salary_range"')
    expect(editorSource).toContain('启用 AI 辅助（默认开启）')
    expect(editorSource).toContain('class="ai-assist-explain"')
    expect(editorSource).toContain('借助 AI 工具快速补齐非核心短板')
    expect(editorSource).toContain('关闭则严格按现有经历打分')
  })

  it('initializes null salary bounds safely and validates inverted range before submit', () => {
    const prefs = emptyPreferences()
    expect(prefs.salary_min_k).toBeNull()
    expect(prefs.salary_max_k).toBeNull()
    expect(prefs.target_core_work).toBe('')
    expect(prefs.excluded_work).toBe('')
    expect(prefs.greeting_preference).toBe('')
    expect('acceptable_adjacent_directions' in prefs).toBe(false)
    expect('cities' in prefs).toBe(false)
    expect('short_term_learning_enabled' in prefs).toBe(false)
    expect(editorSource).not.toContain('short_term_learning_enabled')
    expect(editorSource).not.toContain('城市（每行一项）')
    expect(editorSource).not.toContain('可接受的相邻方向')
    expect(editorSource).toContain('示例：电商运营')
    expect(editorSource).toContain('targetsDraft')
    expect(editorSource).toContain('hardDraft')
    expect(editorSource).toContain('priorityDraft')
    expect(editorSource).toContain('加分偏好')
    expect(editorSource).toContain('期望的核心工作内容')
    expect(editorSource).toContain('明确排除的工作内容')
    expect(editorSource).toContain('招呼语偏好')
    expect(profileViewSource).toContain('最低月薪不能高于最高月薪')
  })
})
