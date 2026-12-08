import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it } from 'vitest'
import { ID_INJECTION_KEY } from 'element-plus'
import SettingsView from './SettingsView.vue'
import blacklistCardSource from '../components/settings/CompanyBlacklistCard.vue?raw'
import boardSource from './JobBoardView.vue?raw'
import boardJobCardSource from '../components/board/BoardJobCard.vue?raw'
import noteDialogSource from '../components/board/JobNoteDialog.vue?raw'
import drawerSource from '../components/board/JobWorkspaceDrawer.vue?raw'
import settingsApiSource from '../api/settings.ts?raw'
import taskProgressSource from '../components/collection/TaskProgress.vue?raw'
import { PREFILTER_REASON_LABELS, prefilterReasonLabel } from '../utils/labels'

describe('Stage 4B Company Blacklist and Per-Job Lightweight Notes', () => {
  it('renders Company Blacklist card in Settings 评分与看板 tab with batch paste input and explicit button', async () => {
    expect(blacklistCardSource).toContain('class="blacklist-card"')
    expect(blacklistCardSource).toContain('公司黑名单')
    expect(blacklistCardSource).toContain('加入黑名单')
    expect(blacklistCardSource).toContain('移出')
    expect(blacklistCardSource).toContain('支持换行或逗号批量粘贴')
    expect(blacklistCardSource).toContain('getCompanyBlacklist')
    expect(blacklistCardSource).toContain('addCompanyBlacklist')
    expect(blacklistCardSource).toContain('removeCompanyBlacklist')

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/settings', component: SettingsView },
        { path: '/jobs', component: { template: '<div />' } },
      ],
    })
    await router.push('/settings?tab=board')
    await router.isReady()

    const app = createSSRApp(SettingsView)
    app.use(router)
    app.provide(ID_INJECTION_KEY, { prefix: 500, current: 0 })
    const html = await renderToString(app)
    expect(html).toContain('公司黑名单')
    expect(html).toContain('加入黑名单')
    expect(html).toContain('当前暂无黑名单公司')
    expect(html).not.toContain('运行模式：')
    expect(html).not.toContain('已阅')
  })

  it('wires Board card one-click blacklist popconfirm, conditional note strip, note dialog, and drawer note sync', () => {
    expect(boardSource).toContain('addCompanyBlacklist')
    expect(boardSource).toContain('saveJobNote')
    expect(boardJobCardSource).toContain('拉黑该公司')
    expect(boardJobCardSource).toContain('confirm-button-text="确认拉黑"')
    expect(boardJobCardSource).toContain('v-if="item.note?.content"')
    expect(boardJobCardSource).toContain('class="job-note-strip"')
    expect(boardJobCardSource).toContain("item.note?.content ? '编辑备注' : '备注'")
    expect(noteDialogSource).toContain('title="岗位备注"')
    expect(noteDialogSource).toContain('清空备注')
    expect(noteDialogSource).toContain('保存备注')
    expect(boardSource).toContain('@note-updated="handleNoteUpdated"')
    expect(boardSource).not.toContain('已阅')
    expect(boardJobCardSource).not.toContain('已阅')

    // Both early_exit and regular card sections support blacklist + notes
    const earlyExitSection = boardJobCardSource.slice(
      boardJobCardSource.indexOf('<template v-if="item.review.decision_type === \'early_exit\'">'),
      boardJobCardSource.indexOf('<template v-else>'),
    )
    expect(earlyExitSection).toContain('拉黑该公司')
    expect(earlyExitSection).toContain("emit('open-note', item)")
    expect(earlyExitSection).not.toContain('class="followup"')

    const regularSection = boardJobCardSource.slice(
      boardJobCardSource.indexOf('<template v-else>'),
      boardJobCardSource.indexOf('</article>'),
    )
    expect(regularSection).toContain('拉黑该公司')
    expect(regularSection).toContain("emit('open-note', item)")
    expect(regularSection).toContain('class="job-note-strip"')

    // JobWorkspaceDrawer displays compact note bar synced via note-updated emit
    expect(drawerSource).toContain('class="drawer-note-bar"')
    expect(drawerSource).toContain('岗位备注')
    expect(drawerSource).toContain('暂无备注')
    expect(drawerSource).toContain("job.note?.content ? '编辑备注' : '添加备注'")
    expect(drawerSource).toContain('saveJobNote')
    expect(drawerSource).toContain("'note-updated'")
    expect(drawerSource).toContain('定制简历与招呼语')
    expect(drawerSource).toContain('审核并确认发送')
    expect(drawerSource).toContain('模拟面试')
    expect(drawerSource).not.toContain('已阅')
  })

  it('uses JSON body on DELETE endpoints and localizes company_blacklisted prefilter reason & count', () => {
    expect(settingsApiSource).toContain("'/api/settings/company-blacklist'")
    expect(settingsApiSource).toContain("'/api/settings/job-notes'")
    expect(settingsApiSource).toContain("{ method: 'DELETE', body: '{}' }")
    expect(PREFILTER_REASON_LABELS.company_blacklisted).toBe('公司黑名单')
    expect(prefilterReasonLabel('company_blacklisted')).toBe('公司黑名单')
    expect(taskProgressSource).toContain("blacklist_filtered:'黑名单跳过'")
  })
})
