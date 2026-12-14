import { describe, expect, it } from 'vitest'
import appSource from '../App.vue?raw'
import collectionViewSource from './CollectionView.vue?raw'
import searchFormSource from '../components/collection/SearchForm.vue?raw'
import policySettingsSource from '../components/reviews/PolicySettings.vue?raw'
import screeningViewSource from './ScreeningView.vue?raw'
import sendingPolicyCardSource from '../components/settings/SendingPolicyCard.vue?raw'
import workspaceDialogSource from '../components/materials/ResumeWorkspaceDialog.vue?raw'
import { DEFAULT_LAYOUT, LAYOUT_PRESETS } from '../components/materials/materialPanelModel'
import { DEFAULT_MODEL_PRESETS } from '../utils/modelProvider'

describe('Stage 5C-4 defaults, sidebar GitHub Star card, and DeepSeek presets', () => {
  it('sets default review policy form values to threshold 65 and bonus_preference_points 2', () => {
    expect(policySettingsSource).toContain('threshold: 65')
    expect(policySettingsSource).toContain('bonus_preference_points: 2')
    expect(policySettingsSource).toContain('value.bonus_preference_points ?? 2')
  })

  it('leaves CollectionView default search fields empty while keeping chrome CDP mode and clearable city placeholder', () => {
    expect(collectionViewSource).toContain('keywords: []')
    expect(collectionViewSource).toContain('cities: []')
    expect(collectionViewSource).toContain('accepted_types: []')
    expect(collectionViewSource).toContain("connector_mode: 'chrome'")
    expect(collectionViewSource).toContain("cdp_url: 'http://127.0.0.1:9223'")
    expect(searchFormSource).toContain('clearable')
    expect(searchFormSource).toContain('placeholder="输入或选择城市"')
    expect(searchFormSource).toContain('keywords:value?[value]:[]')
    expect(searchFormSource).toContain('cities:value?[value]:[]')
  })

  it('updates default resume layout and standard preset to 12.0px while distinguishing compact by line_height', () => {
    expect(DEFAULT_LAYOUT).toEqual({ font_size_px: 12.0, line_height: 1.42, page_margin_mm: 11 })
    expect(LAYOUT_PRESETS[0]).toEqual({
      name: '标准',
      layout: { font_size_px: 12.0, line_height: 1.42, page_margin_mm: 11 },
    })
    expect(LAYOUT_PRESETS[1]).toEqual({
      name: '紧凑',
      layout: { font_size_px: 12.0, line_height: 1.32, page_margin_mm: 11 },
    })
    expect(workspaceDialogSource).toContain('const font = ref(12.0)')
  })

  it('renders a bottom-pinned GitHub Star support card in the sidebar with safe external link attributes', () => {
    expect(appSource).toContain('class="github-star-card"')
    expect(appSource).toContain('href="https://github.com/mdnhpcc/job-workbench"')
    expect(appSource).toContain('target="_blank"')
    expect(appSource).toContain('rel="noopener noreferrer"')
    expect(appSource).toContain('Star')
  })

  it('updates DeepSeek model dropdown presets to deepseek-flash and deepseek-v4-pro', () => {
    const deepseek = DEFAULT_MODEL_PRESETS.find(item => item.id === 'deepseek')
    expect(deepseek).toBeDefined()
    expect(deepseek?.default_model).toBe('deepseek-flash')
    expect(deepseek?.models).toEqual(['deepseek-flash', 'deepseek-v4-pro'])
  })

  it('defaults ScreeningView salary filtering to checked and updates SendingPolicyCard defaults', () => {
    expect(screeningViewSource).toContain('hideOutOfSalaryRange: true')
    expect(sendingPolicyCardSource).toContain('browse_min_seconds: 8')
    expect(sendingPolicyCardSource).toContain('browse_max_seconds: 15')
    expect(sendingPolicyCardSource).toContain('interval_min_seconds: 10')
    expect(sendingPolicyCardSource).toContain('interval_mean_seconds: 18')
    expect(sendingPolicyCardSource).toContain('interval_max_seconds: 25')
    expect(sendingPolicyCardSource).toContain('daily_send_limit: 150')
  })
})
