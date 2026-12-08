# 求职工作台（Job Workbench）

面向单用户、本地优先（Local-First）与人机协同（Human-in-the-Loop）的 AI 求职全流程工作台。

项目围绕 **账号安全 > 平台规则 > 求职效果 > 自动化效率** 的核心原则设计，覆盖 **候选人事实母版管理 → BOSS 直聘岗位采集与规则预筛 → 多维度 AI 精筛评分 → 事实可溯源定制简历与招呼语生成 → 人工显式审批发送与 HR 回复监测 → 模拟面试准备** 全链路，所有业务数据、SQLite 数据库与模型凭据均保存在用户本机。

---

## 核心特性

- **账号安全与防封控优先**：内置单日采集/详情/发送/回复监测额度门禁与发送时间窗；遇到验证码、滑块或风控提示立即停止，绝不自动绕过或静默群发。
- **人机协同防发错**：所有对外招呼语与定制简历均须经人工勾选或逐岗审批后才会触发发送；投递执行前校验目标岗位与会话上下文，未知结果转入人工核对（`needs_review`），绝不盲目重试。
- **真实经历防幻觉与 0-Token 排版微调**：简历内容严格从候选人事实母版逐条组装并绑定证据 ID，拒绝凭空捏造项目或年限；生成 A4 PDF 后基于 `pdfinfo` / `pdftoppm` 进行 0-Token 字号与行距自适应排版微调。
- **单端口开箱即用**：Windows 11 用户解压 Release 包后双击 `启动工作台.bat` 即可启动单端口服务并自动打开浏览器，默认端口 `8000` 冲突时自动顺延。

---

## 界面预览

| 工作台总览（漏斗、安全配额与 HR 回复动态） | 岗位看板（批量定制与批量招呼发送列表） |
| --- | --- |
| ![工作台总览](docs/screenshots/01-overview.png) | ![岗位看板批量招呼](docs/screenshots/02-board-batch-greeting.png) |

| 岗位协同抽屉（定制简历预览、招呼语编辑与模拟面试） | 连接与模型设置（多厂商配置与专用 Chrome 3 步引导） |
| --- | --- |
| ![岗位协同抽屉](docs/screenshots/03-job-workspace-drawer.png) | ![连接与模型设置](docs/screenshots/04-settings-chrome-guide.png) |

---

## 系统架构与核心工程亮点

```mermaid
flowchart LR
    UI["Vue 3 + TypeScript + Element Plus<br/>单端口控制台 (/overview /board /settings)"]
    API["FastAPI 本地服务 (127.0.0.1:8000+)<br/>LocalSecurityMiddleware + 会话 Token 校验"]
    DB[("SQLite v11 状态机<br/>不可变版本 / 断点续跑")]
    AI["多厂商 LLM 适配层<br/>规则预筛 + Schema 校验 + 纠错熔断"]
    PDF["排版与导出引擎<br/>Chromium PrintToPDF + Poppler 逐页预览"]
    CDP["Node 24 原生 WebSocket CDP 运行时<br/>静默文件拦截 + 状态机防重发"]
    CHROME["本地专用 Chrome 调试口<br/>(--remote-debugging-port=9223)"]

    UI <-->|"HTTP / 回环校验"| API
    API <--> DB
    API <-->|"本地 Key 隔离读取"| AI
    API --> PDF
    API -->|"显式人工审批后触发"| CDP
    CDP <-->|"原生 WebSocket"| CHROME
```

1. **自研 Node 24 原生 WebSocket CDP 运行时**
   - 规避 Playwright 附加外部浏览器在断开时意外关闭用户 Chrome 进程的问题，并原生静默拦截文件选择器完成图片简历发送；
   - 配合后端双步状态机（`send_tasks` / `send_steps`）与页面岗位核验守卫，杜绝串岗发错 HR 或重复投递。
2. **多阶段 AI 成本与真实性防幻觉治理**
   - 采集入库阶段先执行确定性规则预筛与黑名单过滤，过滤无效/空壳 JD 后再送入模型精筛；
   - 支持 DeepSeek、OpenAI 兼容等多厂商模型预设与熔断重试；模型输出全部经过严格 JSON Schema 校验、原文引用核对（`_basis_valid`）及证据 ID 绑定，配合 0-Token PDF 页数自适应排版算法稳定输出 1-2 页简历。
3. **本地安全边界与全链路自动化门禁**
   - 后端仅监听 `127.0.0.1` 回环地址，强制 `Host` / `Origin` / `X-Session-Token` 校验；本地 API Key 文件通过 Windows `icacls` 隔离为仅当前用户可读；
   - 全仓库沉淀 1000+ 后端 `pytest` 用例与前端 `ESLint` / `vue-tsc` / `Vitest` / `Vite` 构建检查，并接入 GitHub Actions CI。

---

## Windows 11 5 分钟快速上手

### 方式一：使用 Release ZIP（推荐普通用户）

1. 从 Release 下载压缩包并解压至纯英文无空格目录（例如 `C:\job-workbench`）。
2. 双击根目录 **`启动工作台.bat`**（自动检测 `pwsh.exe` 或系统内置 Windows PowerShell 5.1，若缺失运行环境会给出清晰中文提示）。
3. 服务就绪后会自动在默认浏览器打开 `http://127.0.0.1:8000`（若 `8000` 被占用会自动顺延尝试后续可用端口）。

> **说明**：轻量级源码 Release 包需本机已安装 Python 3.13（或 `uv`）；若下载包含便携运行时的完整版，则可直接双击运行。

### 方式二：从源码运行（开发者）

```powershell
# 1. 初始化与校验项目内受控环境（或使用 uv sync）
./scripts/verify_environment.ps1

# 2. 构建前端静态资源（生成 frontend/dist）
./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build

# 3. 启动单端口桌面工作台（默认使用 work/local-workbench）
./scripts/launch_workbench.ps1
```

如需以开发双端口热更新模式启动，可使用 `./scripts/start_project.ps1` 与 `./scripts/stop_project.ps1`，详见 [环境说明](docs/environment.md)。

### 首次使用必看（3 步连接模型与本地 Chrome）

1. **配置模型与 API Key**：进入工作台 **设置 → 连接与模型**，选择模型服务商预设并保存本地 API Key（仅存于本机隔离目录，默认状态为“已保存，未验证”）。
2. **启动专用 Chrome 窗口**：在 **本地 Chrome 连接** 卡片中点击 **复制命令**，打开 Windows PowerShell 粘贴并回车运行（将使用独立隔离的 `work/chrome-cdp-profile` 目录并开启 `9223` 调试口）。
3. **登录并连通**：在弹出的专用 Chrome 中打开 BOSS 直聘网页版并完成登录（使用期间请保持该窗口开启），回到设置页点击 **测试连接**，提示连通后即可在 **岗位采集** 与 **岗位看板** 中使用完整流程。

> 注：通过源码默认脚本启动时，`JOB_WORKBENCH_ADAPTER_MODE` 默认为安全的 `disabled`（只读查看与离线管理）；如需连接真实模型或本地 Chrome，请在启动前设置环境变量 `JOB_WORKBENCH_ADAPTER_MODE=production`（或在测试时设为 `fixture`）。

---

## 安全红线、免责声明与开源许可

- **安全与合规红线**：本工具严格遵循本地个人辅助定位，**不提供**自动绕过验证码/滑块、突破平台频率限制、自动无确认群发或伪造个人履历的功能。使用者应严格遵守目标招聘平台的服务条款及相关法律法规，对账号操作与投递内容自行承担全部责任。
- **开源许可**：本项目基于根目录 [`LICENSE`](LICENSE) 中的 **PolyForm Noncommercial License 1.0.0** 协议开源（**仅限非商业用途**）。
- **字体与第三方声明**：项目仓库与 Release 打包产物**不分发任何商业字体文件**（[`templates/resume_visual_master_v2.html`](templates/resume_visual_master_v2.html) 仅按需调用用户系统本机已安装的 `Microsoft YaHei` / `Arial`）。完整依赖、Font / Poppler / Chromium 许可证与规范说明见：
  - [环境说明](docs/environment.md)
  - [第三方声明](docs/third-party-notices.md)
  - [第五阶段材料契约](docs/stage5-material-contract.md)

---

## 常见问题（FAQ）

<details>
<summary>1. 双击 <code>启动工作台.bat</code> 后提示缺少 <code>frontend/dist/index.html</code> 怎么办？</summary>

说明当前为未构建前端的纯源码目录。请先在源码目录执行 `./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build`（或进入 `frontend/` 执行 `npm ci && npm run build`），或直接使用已包含 `frontend/dist` 的 Release 压缩包。
</details>

<details>
<summary>2. 本地 8000 端口被其他软件占用了怎么办？</summary>

无需手动改配置。`backend/server.py` 会自动从 `8000` 起依次探测可用回环端口（默认最多尝试 20 个端口），并在终端打印实际访问地址（例如 `http://127.0.0.1:8001`）同时自动打开浏览器。
</details>

<details>
<summary>3. 为什么“测试连接”提示未检测到 BOSS 直聘标签页，或者发送功能不可用？</summary>

请确认两点：① 专用 Chrome 窗口是通过设置页复制的 `--remote-debugging-port=9223` 命令启动，且该窗口中已打开并登录 BOSS 直聘网页版；② 如需启用真实模型与 Chrome 协同，请以 `JOB_WORKBENCH_ADAPTER_MODE=production` 启动工作台。
</details>
