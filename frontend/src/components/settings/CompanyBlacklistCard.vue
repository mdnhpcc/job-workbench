<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElAlert, ElButton, ElCard, ElInput, ElMessage } from 'element-plus'
import {
  addCompanyBlacklist,
  getCompanyBlacklist,
  removeCompanyBlacklist,
  type CompanyBlacklistItem,
} from '../../api/settings'
import { formatDateTime } from '../../utils/labels'

const blacklistItems = ref<CompanyBlacklistItem[]>([])
const blacklistInput = ref('')
const blacklistReason = ref('')
const blacklistLoading = ref(false)
const blacklistError = ref('')
const removingCompany = ref('')

async function refreshBlacklist() {
  try {
    const resp = await getCompanyBlacklist()
    blacklistItems.value = Array.isArray(resp.items) ? resp.items : []
    blacklistError.value = ''
  } catch {
    /* keep empty fallback list when blacklist endpoint is unavailable */
  }
}

async function addBlacklist() {
  if (!blacklistInput.value.trim()) {
    blacklistError.value = '请至少输入一个有效的公司名称或关键词。'
    return
  }
  blacklistError.value = ''
  blacklistLoading.value = true
  try {
    const resp = await addCompanyBlacklist({
      companies_text: blacklistInput.value,
      reason: blacklistReason.value.trim(),
    })
    blacklistItems.value = resp.items
    blacklistInput.value = ''
    blacklistReason.value = ''
    if (resp.added_count > 0 && resp.skipped_count > 0) {
      ElMessage.success(`已新增 ${resp.added_count} 家，跳过重复 ${resp.skipped_count} 家`)
    } else if (resp.added_count > 0) {
      ElMessage.success(`已加入公司黑名单（新增 ${resp.added_count} 家）`)
    } else {
      ElMessage.info('所填公司已在黑名单中')
    }
  } catch (e) {
    const message = e instanceof Error ? e.message : '加入黑名单失败'
    blacklistError.value = message
    ElMessage.error(message)
  } finally {
    blacklistLoading.value = false
  }
}

async function removeBlacklist(company: string) {
  if (removingCompany.value) return
  const snapshot = [...blacklistItems.value]
  removingCompany.value = company
  blacklistError.value = ''
  blacklistItems.value = blacklistItems.value.filter(item => item.company !== company)
  try {
    const resp = await removeCompanyBlacklist(company)
    blacklistItems.value = resp.items
    ElMessage.success(`已将「${company}」移出黑名单，历史数据已恢复`)
  } catch (e) {
    blacklistItems.value = snapshot
    const message = e instanceof Error ? e.message : '移出黑名单失败'
    blacklistError.value = message
    ElMessage.error(message)
  } finally {
    removingCompany.value = ''
  }
}

onMounted(() => {
  void refreshBlacklist()
})
</script>

<template>
  <el-card shadow="never" class="blacklist-card">
    <template #header>
      <div class="card-header">
        <b>公司黑名单</b>
        <span class="source-badge">已拉黑 {{ blacklistItems.length }} 家</span>
      </div>
    </template>
    <p class="note">
      支持公司名称或关键词（忽略大小写包含匹配），命中后在岗位采集、模型筛选、看板全部状态与总览中自动跳过或隐藏；移出后原历史数据完整恢复。
    </p>
    <div class="blacklist-form">
      <el-input
        v-model="blacklistInput"
        type="textarea"
        :rows="2"
        placeholder="输入公司名称或关键词，支持换行或逗号批量粘贴（例如：XX外包、YY人力）"
        @input="blacklistError = ''"
      />
      <div class="blacklist-form-row">
        <el-input
          v-model="blacklistReason"
          placeholder="拉黑原因（选填，例如：外包驻场、面试体验差）"
          maxlength="200"
          @input="blacklistError = ''"
        />
        <el-button type="primary" :loading="blacklistLoading" @click="addBlacklist">
          加入黑名单
        </el-button>
      </div>
    </div>
    <el-alert
      v-if="blacklistError"
      class="card-alert"
      type="error"
      :closable="false"
      :title="blacklistError"
    />
    <div v-if="blacklistItems.length" class="blacklist-list">
      <div v-for="item in blacklistItems" :key="item.company" class="blacklist-row">
        <div class="blacklist-row-main">
          <span class="blacklist-company">{{ item.company }}</span>
          <span v-if="item.reason" class="blacklist-reason-tag">{{ item.reason }}</span>
          <span v-if="item.created_at" class="blacklist-time tabular-nums">
            {{ formatDateTime(item.created_at) }}
          </span>
        </div>
        <el-button
          size="small"
          plain
          type="danger"
          :loading="removingCompany === item.company"
          @click="removeBlacklist(item.company)"
        >
          移出
        </el-button>
      </div>
    </div>
    <p v-else class="blacklist-empty">当前暂无黑名单公司</p>
  </el-card>
</template>

<style scoped>
.el-card {
  padding: 20px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 12px;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.source-badge {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 600;
  color: #2f6fbe;
  background: #edf4ff;
  border: 1px solid #c9daf0;
  border-radius: 999px;
}

.note {
  color: #64748b;
}

.card-alert {
  margin-top: 14px;
}

.blacklist-form {
  display: grid;
  gap: 10px;
  margin-top: 12px;
}

.blacklist-form-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.blacklist-form-row :deep(.el-input) {
  flex: 1;
  min-width: 220px;
}

.blacklist-list {
  margin-top: 16px;
  display: grid;
  gap: 8px;
}

.blacklist-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.blacklist-row-main {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.blacklist-company {
  font-weight: 600;
  color: #17233d;
  word-break: break-all;
}

.blacklist-reason-tag {
  padding: 2px 8px;
  font-size: 12px;
  color: #b45309;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 999px;
}

.blacklist-time {
  font-size: 12px;
  color: #64748b;
}

.blacklist-empty {
  margin: 14px 0 0;
  font-size: 13px;
  color: #64748b;
}
</style>
