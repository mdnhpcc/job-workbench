<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElButton, ElTag } from 'element-plus'
import type { CandidateFacts } from '../../types/candidate'
import { detectResumeMode } from './factEditorModel'
import ResumeModeExamplesDialog from './ResumeModeExamplesDialog.vue'

const props = defineProps<{ facts: CandidateFacts }>()
const collapsed = ref(false)
const examplesOpen = ref(false)
const mode = computed(() => detectResumeMode(props.facts))
</script>

<template>
  <section class="guide-banner" aria-label="母版整理引导">
    <div class="guide-head">
      <div class="guide-title">
        <b>母版整理提示</b>
        <el-tag size="small" type="info">当前结构将生成：{{ mode.label }}</el-tag>
      </div>
      <div class="guide-actions">
        <el-button size="small" @click="examplesOpen = true">查看三种模式示例</el-button>
        <el-button size="small" text @click="collapsed = !collapsed">{{ collapsed ? '展开提示' : '收起提示' }}</el-button>
      </div>
    </div>
    <div v-show="!collapsed" class="guide-body">
      <p class="mode-desc">{{ mode.description }}</p>
      <div class="tip-row">
        <div>
          <b>1. 先用 AI 打磨真实经历，再沉淀为母版：</b>
          本工作台坚持真实性底线，生成定制简历时仅做岗位相关性重排、条目取舍与页数排版，不擅自改写或虚构你的经历。建议导入前先借助常用 AI 按“背景 → 做法 → 量化结果”打磨凝练并亲自核对后沉淀至此母版。
        </div>
      </div>
      <div class="tip-row">
        <div>
          <b>2. 母版结构决定简历形态（无需在定制时再切换）：</b>
          只填工作经历、不填独立项目 → <b>纯工作经历式</b>；工作经历写公司总述 + 项目经历写具体项目 → <b>分离式</b>；工作经历下挂子项目（独立项目留空或放个人项目）→ <b>嵌套式</b>。
        </div>
      </div>
      <div class="tip-row">
        <div>
          <b>3. 关键词加粗（突出重点与数据）：</b>在「专业技能」「工作经历」「项目经历」的要点输入框中，<b>用鼠标拖选想要强调的关键词或量化结果</b>，点击下方<b>「加粗选中」</b>即可生效（可随时点「取消选中加粗」或标签上的 × 移除）。加粗仅用于排版高亮，不改动原文内容，会在母版预览和导出简历中同步展示。
        </div>
      </div>
      <div class="tip-row">
        <div>
          <b>4. 事实模块顺序即默认简历模块顺序：</b>除固定置顶的基本信息外，下方事实资料的模块排列顺序就是母版预览与定制简历的默认模块顺序；可随时点击各卡片右上角「模块上移 / 模块下移」调整，生成定制简历后也支持在预览微调中单独调整。
        </div>
      </div>
    </div>
    <ResumeModeExamplesDialog v-model="examplesOpen" />
  </section>
</template>

<style scoped>
.guide-banner{min-width:0;max-width:100%;box-sizing:border-box;padding:14px 16px;border:1px solid #cfe0f5;border-radius:8px;background:#f4f8ff;display:grid;gap:10px}
.guide-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.guide-title{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.guide-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.guide-body{display:grid;min-width:0;gap:8px;font-size:13px;line-height:1.6;color:#3d4c66}
.mode-desc{margin:0;color:#1f4e79}
.tip-row{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
.tip-row div{flex:1;min-width:0}
</style>
