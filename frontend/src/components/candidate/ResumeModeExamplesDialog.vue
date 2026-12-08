<script setup lang="ts">
import { ElButton, ElDialog } from 'element-plus'

const visible = defineModel<boolean>({ required: true })
</script>

<template>
  <el-dialog v-model="visible" title="三种常见简历模式示例（结构参考）" width="880px">
    <p class="intro">定制生成时无需手动切换模式：系统会根据你保存的母版结构，自动呈现对应的简历形态，空白板块会自动隐藏。</p>
    <div class="examples">
      <div class="example-card">
        <div class="badge">模式一：纯工作经历式</div>
        <p class="rule">母版里<b>只填工作经历、不填独立项目</b>，成品自动隐藏“项目经历”板块。</p>
        <div class="paper">
          <h5>工作经历</h5>
          <div class="head"><b>某某科技有限公司 · 后端工程师</b><span>2023.03 - 2025.06</span></div>
          <ul>
            <li>负责订单与库存核心服务稳定性治理，高峰期可用性提升至 99.95%。</li>
            <li>重构异步对账链路，将批处理耗时由 40 分钟压缩至 6 分钟。</li>
          </ul>
        </div>
      </div>

      <div class="example-card">
        <div class="badge">模式二：分离式</div>
        <p class="rule"><b>工作经历写公司职责总述</b>，<b>项目经历展开重点项目</b>，结构规整清晰。</p>
        <div class="paper">
          <h5>工作经历</h5>
          <div class="head"><b>某某云计算研究院 · 开发工程师</b><span>2024.02 - 2026.07</span></div>
          <ul><li>统筹供应链与产线质检系统全栈研发，主导 2 套线上核心系统交付。</li></ul>
          <h5>项目经历</h5>
          <div class="head"><b>多仓发货异常工作台</b><span>2025.04 - 2025.08</span></div>
          <p class="stack">技术栈：Python、FastAPI、MySQL、Vue</p>
          <ul><li>构建跨仓状态核对规则与工单防重机制，核查耗时由 4 分钟降至 30 秒。</li></ul>
        </div>
      </div>

      <div class="example-card">
        <div class="badge">模式三：嵌套式</div>
        <p class="rule"><b>工作经历下直接挂工作子项目</b>；独立项目板块留空或只放个人/开源项目。</p>
        <div class="paper">
          <h5>工作经历</h5>
          <div class="head"><b>某某云计算研究院 · 开发工程师</b><span>2024.02 - 2026.07</span></div>
          <div class="subhead"><b>子项目 A：多仓发货异常工作台</b><span>2025.04 - 2025.08</span></div>
          <p class="stack">技术栈：Python、FastAPI、MySQL</p>
          <ul><li>负责核心核对规则与防重机制设计……</li></ul>
          <div class="subhead"><b>子项目 B：陶瓷酒瓶品检机</b><span>2025.08 - 2026.07</span></div>
          <p class="stack">技术栈：Spring Boot、Socket、Vue</p>
          <ul><li>对接 14 个工位实时数据汇总与喷码控制……</li></ul>
        </div>
      </div>
    </div>
    <template #footer>
      <el-button type="primary" @click="visible = false">我知道了</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.intro{margin:0 0 14px;color:#51607a;font-size:13px}
.examples{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:14px}
.example-card{border:1px solid #dbe5f2;border-radius:8px;padding:12px;background:#fafcff;display:grid;gap:8px;align-content:start}
.badge{font-weight:700;color:#1f4e79;font-size:14px}
.rule{margin:0;color:#4e5c75;font-size:12px;line-height:1.5}
.paper{background:white;border:1px solid #e7edf5;border-radius:6px;padding:10px;font-size:12px;line-height:1.5;color:#2c3545}
.paper h5{margin:6px 0 4px;padding-bottom:2px;border-bottom:1px solid #1f4e79;color:#1f4e79;font-size:12px}
.paper h5:first-child{margin-top:0}
.head,.subhead{display:flex;justify-content:space-between;gap:8px;margin-top:4px;font-size:12px}
.subhead{color:#1f4e79}
.stack{margin:2px 0;color:#737d8c;font-style:italic;font-size:11px}
.paper ul{margin:3px 0 0;padding-left:16px}
.paper li{margin-bottom:2px}
</style>
