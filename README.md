# 求职工作台（Job Workbench）

[![CI](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/mdnhpcc/job-workbench?display_name=tag)](https://github.com/mdnhpcc/job-workbench/releases)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Vue 3 + TypeScript](https://img.shields.io/badge/Frontend-Vue%203%20%2B%20TypeScript-42b883?logo=vuedotjs&logoColor=white)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

面向单用户、本地优先（Local-First）与人机协同（Human-in-the-Loop）的 AI 求职全流程工作台。

> **个人求职完全免费开源**（基于非商业许可），所有候选人资料、岗位数据、SQLite 数据库与模型 API Key **100% 保存在你自己的电脑本机**，不经任何第三方中转服务器。
> 👉 **Windows 用户开箱即用**：[前往 Releases 下载最新安装包 →](https://github.com/mdnhpcc/job-workbench/releases)

**适合谁用**：
- 不想把 BOSS 账号交给“全自动海投脚本”，看重 **账号安全与人工最后把关**；
- 反感 AI 瞎编经历或夸大年限，希望简历 **严格忠于真实事实、一岗一精准挑选排序**；
- 希望把精力集中在值得聊的岗位，同时用 **低成本模型调用（实测 DeepSeek 单次平均约 ¥0.01）** 完成精筛、定制、复盘与面试准备。

---

## 核心特性

1. **候选人事实母版 +「只选排、不改写」防幻觉机制**
   - 用户在本地一次性维护结构化的「候选人事实母版」（支持 `.md` / `.docx` / `.pdf` 简历导入与分类核对），并为每条经历标记 **固定必选 / 条件固定（入选该项时必带） / 候选 / 数量上限**；支持 **工作经历公司、工作子项目、独立项目三层停用记忆**（取消勾选保留全部内部设置，一键恢复）。
   - 一岗一定制时，采用 **4 档 JD 相关性准入** 与可配置的固定项保底条数（默认 3，可设为 `0` 不限），**大模型只负责挑选候选项与调整排序，后端按母版逐条原文组装并校验，绝不篡改原始措辞、绝不捏造项目、年限或业绩**。
2. **双层可控评分：客观匹配分 + 用户自主控制的个人主观额外加分**
   - 大模型只负责四维客观打分（核心职责 / 可迁移能力 / 硬性资格 / 工具行业）并识别福利与偏好条款，形成 **客观匹配分（0–100）**；
   - **双休、大小周、全额五险一金与个人加分偏好加多少分、匹配分推荐门槛设多少分，完全由用户在本地自主设定**，调整策略后 **0-Token 即时重算总分与看板排序**，无需重复调用模型。
3. **0-Token 本地排版微调、阶梯控页与整段移除**
   - 定制简历生成后，支持 **左右分栏实时对比预览**，可 **0-Token** 调整字号、行距、页边距、大模块与条目顺序（支持鼠标拖拽），并支持 **整段移除候选项目/子项目与 0-Token 一键撤销**；内置 3 档温和排版阶梯控页防溢出与 A4 PDF / 逐页高清 PNG 导出。
4. **极低模型调用成本（单次平均约 ¥0.01）**
   - 采集入库阶段先经过规则预筛（黑名单公司、本地月薪区间、跳过猎头/日结、可选跳过超过 1 个月不活跃岗位）过滤无效岗位，避免浪费 Token；
   - 精筛与材料生成提示词采用 **5 层静态→动态前缀缓存排序**，接入 DeepSeek 官方接口实测 **单次模型调用平均成本约 0.01 元人民币**。
5. **账号安全优先，绝非全自动海投**
   - 内置单日采集、详情、发送、聊天扫描配额、允许发送时间窗、发前模拟浏览停留与随机发送间隔；遇验证码、滑块或风控提示立即熔断停止，并触发 **跨模块共享风控冷却**（顶部状态栏实时提醒，人工确认解除）；
   - 发送前通过平台职位/HR 信息精准核对目标（支持匿名公司双重核对），遇“同 HR 已沟通过其他岗位”弹窗 **零点击安全跳过**；每条招呼语与简历必须经 **人工显式勾选/审批** 才会通过本地专用 Chrome 调试口发出；开启后台聊天回复监测时仅 **只读扫描 HR 回复（合并 DOM+Vue 突破虚拟滚动）** 并推进看板状态，支持 **高置信度明确拒信自动标记（默认开启、可关闭、可一键撤回）**，绝不代用户自动回复。
6. **与投递版本强绑定的模拟面试准备**
   - 收到 HR 约面后，直接绑定 **当初发给该公司的那一版定制简历正文 + 原岗位 JD + 岗位备注**，一键生成可直接复制使用的「面试主持指令」与「复盘与核查指令」。

---

## 6 大模块功能全景与人机分工

| 阶段模块 | 系统负责做什么 | 用户掌控什么 |
| --- | --- | --- |
| **1. 候选人资料** | 解析导入简历、生成结构化事实母版、本地实时估算 1–2 页篇幅 | 核对并修订事实正文、设定固定/条件固定/三层停用记忆与保底条数 |
| **2. 岗位采集** | 驱动本地专用 Chrome 采集岗位与详情、沉淀 HR 信息、按黑名单/月薪/不活跃规则预筛 | 填写关键词与城市、按需开启跳过超 1 个月不活跃岗位、随时暂停/继续与控额 |
| **3. 模型筛选** | 调用本地 Key 进行四维客观评分、早退分流与福利/底线核查（保留原文依据） | 勾选待筛岗位或数量、自主设置匹配门槛与额外加分分值、0-Token 随时重算 |
| **4. 岗位看板与定制** | 批量/单岗生成可溯源定制简历与自然口吻招呼语、阶梯控页、发送目标防错配核对与安全跳过同 HR 换岗弹窗 | 审阅/修改招呼语、整段移除/撤销或拖拽微调简历、**人工勾选才发送** |
| **5. HR 回复监测** | 按设定间隔只读扫描 BOSS 聊天新回复（防虚拟滚动漏检）、自动推进「沟通中」与高置信度明确拒信标记 | 决定是否开启自动监测与明确拒信自动标记、误标一键撤回、亲自与 HR 沟通约面 |
| **6. 模拟面试准备** | 锁定已投递版本定制简历与 JD，输出针对性面试追问与复盘核查提示词 | 选择面试轮次、追问强度、时长与补充重点，自由选择外部大模型开展练习 |

## 与常见“全自动海投/AI 改简历工具”的区别

| 对比维度 | 常见全自动海投 / AI 改写工具 | 求职工作台（Job Workbench） |
| --- | --- | --- |
| **简历真实性** | AI 自由润色扩写，容易虚构成果或夸大细节 | **候选人事实母版 + 只选排不改写**，逐条溯源不编造 |
| **评分与排序权** | 黑盒综合打分，偏重平台热度而非个人偏好 | **客观匹配分 + 用户自主额外加分**，调权重 0-Token 秒重排 |
| **发送控制权** | 脚本后台静默盲目群发、易发错或触发封控 | 每日配额 + 时间窗 + 随机间隔 + **人工勾选才发送** |
| **数据与成本** | 账号/简历需上传第三方服务端或按月订阅收费 | 数据与 Key **100% 留存本机**，自带模型 Key **单次调用约 ¥0.01** |

---

## 界面预览

| 工作台总览（漏斗转化、安全配额与 HR 回复动态） | 岗位看板（地点薪资、批量进度与自然招呼语勾选发送） |
| --- | --- |
| ![工作台总览](docs/screenshots/01-overview.png) | ![岗位看板批量招呼](docs/screenshots/02-board-batch-greeting.png) |

| 定制简历预览与 0-Token 排版工作台（左右分栏微调与控页） | AI 四维精筛详情（客观匹配分 + 自主额外加分 + 底线核查） |
| --- | --- |
| ![定制简历与版面微调](docs/screenshots/03-resume-workspace.png) | ![AI四维精筛详情](docs/screenshots/04-review-detail.png) |

<details>
<summary>查看更多界面截图（候选人事实母版选材控制 & 绑定投递版本的模拟面试）</summary>

| 候选人资料与简历选材控制（固定必选 / 候选上限 / 0-Token 篇幅估算） | 模拟面试准备（绑定当岗定制简历与双份可复制指令） |
| --- | --- |
| ![候选人事实母版与选材控制](docs/screenshots/05-candidate-facts.png) | ![模拟面试准备](docs/screenshots/06-mock-interview.png) |

</details>

---

## 系统架构与核心工程亮点

```mermaid
flowchart LR
    UI["Vue 3 + TypeScript + Element Plus<br/>单端口控制台 (/overview /board /settings)"]
    API["FastAPI 本地服务 (127.0.0.1:8000+)<br/>LocalSecurityMiddleware + 会话 Token 校验"]
    DB[("SQLite v12 状态机<br/>不可变版本 / 断点续跑")]
    AI["多厂商 LLM 适配层<br/>规则预筛 + Schema 校验 + 纠错熔断"]
    PDF["排版与导出引擎<br/>Chrome/Edge PrintToPDF + pypdfium2 逐页预览"]
    CDP["Node 22+ 原生 WebSocket CDP 运行时<br/>静默文件拦截 + 状态机防重发"]
    CHROME["本地专用 Chrome 调试口<br/>(--remote-debugging-port=9223)"]

    UI <-->|"HTTP / 回环校验"| API
    API <--> DB
    API <-->|"本地 Key 隔离读取"| AI
    API --> PDF
    API -->|"显式人工审批后触发"| CDP
    CDP <-->|"原生 WebSocket"| CHROME
```

1. **自研 Node 22+ 原生 WebSocket CDP 运行时**
   - 规避 Playwright 附加外部浏览器在断开时意外关闭用户 Chrome 进程的问题，并原生静默拦截文件选择器完成图片简历发送；
   - 配合后端双步状态机（`send_tasks` / `send_steps`）与页面岗位核验守卫，杜绝串岗发错 HR 或重复投递。
2. **多阶段 AI 成本与真实性防幻觉治理**
   - 采集入库阶段先执行确定性规则预筛与黑名单过滤，过滤无效/空壳 JD 后再送入模型精筛；
   - 支持 DeepSeek（默认 `deepseek-flash` / `deepseek-v4-pro`）、OpenAI 兼容等多厂商模型预设与代理热感知重试；模型输出全部经过严格 JSON Schema 校验、原文引用核对（`_basis_valid`）及证据 ID 绑定，配合 0-Token PDF 页数自适应排版算法稳定输出 1–2 页简历。
3. **本地安全边界与全链路自动化门禁**
   - 后端仅监听 `127.0.0.1` 回环地址，强制 `Host` / `Origin` / `X-Session-Token` 校验；本地 API Key 文件通过 Windows `icacls` 隔离为仅当前用户可读；
   - 全仓库沉淀 1,168+ 后端 `pytest` 用例与 230+ 前端 `Vitest` 单测，配套 `ESLint` / `vue-tsc` / `Vite` 构建检查，并接入 GitHub Actions CI。

---

## Windows 10/11 5 分钟快速上手

### 方式一：使用 Release ZIP（推荐普通用户）

#### 首次使用前准备（仅需一次，任选其一）

运行轻量级 Release 包只需本机具备以下 3 项常见环境（不再强制卡死小版本）：
- **Python 3.11–3.14** 或 **`uv`**（二选一；首次双击启动会自动在项目目录创建独立 `.venv` 并装齐依赖，后续双击秒开）
- **Node.js 22 及以上**（用于 BOSS 岗位采集、人工确认发送与 HR 回复监测）
- **Google Chrome**（用于连接专用调试口采集/发送；若仅使用简历导入与定制 PDF/图片导出，Windows 自带 Microsoft Edge 也可直接支持）

如果你电脑上还没装 `uv` 或 Node.js，可以在 Windows 10/11 终端（PowerShell）粘贴下面一行快捷命令自动安装（装完重开窗口即可）：

```powershell
winget install astral-sh.uv OpenJS.NodeJS.LTS
```

也可以前往官网手动下载安装包：[uv](https://docs.astral.sh/uv/getting-started/installation/) / [Python (3.11–3.14)](https://www.python.org/downloads/windows/)、[Node.js (22+ LTS)](https://nodejs.org/)、[Google Chrome](https://www.google.com/chrome/)。

#### 3 步启动

1. 从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载最新压缩包并解压至纯英文无空格目录（例如 `C:\job-workbench`）。
2. 双击根目录 **`启动工作台.bat`**（自动兼容 PowerShell 7 与系统自带 Windows PowerShell 5.1；首次启动若未建好 `.venv`，会自动通过 `uv` 或合规系统 Python 在项目内建好隔离环境并安装依赖）。
3. 服务就绪后会自动在默认浏览器打开 `http://127.0.0.1:8000`（若 `8000` 被占用会自动顺延尝试后续可用端口）。

#### 已有旧版 ZIP 如何更新（保留全部数据与环境）

1. 先关闭正在运行的**工作台命令行窗口**和**专用 Chrome 窗口**（避免文件被占用）。
2. 从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载新版压缩包并**先解压到一个临时文件夹**，打开解压后的文件夹，全选里面的全部文件和文件夹（`启动工作台.bat`、`backend`、`frontend` 等），**复制粘贴到原来的安装目录**（例如 `C:\job-workbench`），提示文件重名时选择 **「替换目标中的文件」**。
3. 双击原来的 **`启动工作台.bat`** 启动，浏览器打开后按 `Ctrl + F5` 强刷一次即可完成更新（确认正常后删掉刚才的临时文件夹）。

> **数据安全说明**：Release 压缩包内**不包含 `work/` 与 `.venv/` 目录**，覆盖替换只会更新程序代码，不会动到你的本地数据库、API Key、简历记录、专用 Chrome 登录态和已装好的运行环境；**新版启动时会自动、原子、无损升级本地数据库结构（如 `v11 → v12`），历史岗位、简历与投递记录零丢失，无需手动迁移**。如担心误操作，更新前可先顺手备份一份 `work/local-workbench/runtime/db` 文件夹。

### 方式二：从源码运行（开发者）

```powershell
# 1. 初始化与校验项目内受控环境（或使用 uv sync）
./scripts/verify_environment.ps1

# 2. 构建前端静态资源（生成 frontend/dist）
./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build

# 3. 启动单端口桌面工作台（默认使用 work/local-workbench，开箱默认正式模式）
./scripts/launch_workbench.ps1
```

如需以开发双端口热更新模式启动，可使用 `./scripts/start_project.ps1` 与 `./scripts/stop_project.ps1`，详见 [环境说明](docs/environment.md)。

### 首次使用必看（3 步连接模型与本地 Chrome）

1. **配置模型与 API Key**：进入工作台 **设置 → 连接与模型**，选择模型服务商预设并保存本地 API Key（仅存于本机隔离目录，支持一键「测试连接」）。
2. **启动专用 Chrome 窗口**：在 **本地 Chrome 连接** 卡片中点击 **复制命令**，打开 Windows PowerShell 粘贴并回车运行（将使用独立隔离的 `work/chrome-cdp-profile` 目录并开启 `9223` 调试口）。
3. **登录并连通**：在弹出的专用 Chrome 中打开 BOSS 直聘网页版并完成登录（使用期间请保持该窗口开启），回到设置页点击 **测试连接**，提示连通后即可在 **岗位采集** 与 **岗位看板** 中使用完整流程。

> **说明**：双击 `启动工作台.bat` 与运行 `./scripts/launch_workbench.ps1` 默认直接以 **正式模式（`production`）** 启动，开箱即可连接本地模型 Key 与专用 Chrome；仅在做离线只读演示或开发者调试时，才需要通过环境变量将 `JOB_WORKBENCH_ADAPTER_MODE` 覆写为 `disabled` 或 `fixture`。

---

## 安全红线、免责声明与开源许可

- **安全与合规红线**：本工具严格遵循本地个人辅助定位，**不提供**自动绕过验证码/滑块、突破平台频率限制、自动无确认群发或伪造个人履历的功能。使用者应严格遵守目标招聘平台的服务条款及相关法律法规，对账号操作与投递内容自行承担全部责任。
- **开源许可**：本项目基于根目录 [`LICENSE`](LICENSE) 中的 **PolyForm Noncommercial License 1.0.0** 协议开源（**仅限个人与非商业用途**）。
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
<summary>3. 为什么“测试连接”提示未检测到 BOSS 直聘标签页，或者无法采集/发送？</summary>

请确认两点：① 专用 Chrome 窗口是通过设置页复制的 `--remote-debugging-port=9223` 命令启动，且该窗口中已打开并登录 BOSS 直聘网页版；② 工作台处于正常的默认启动方式（未在命令行手动覆写 `JOB_WORKBENCH_ADAPTER_MODE=disabled`）。
</details>

---

如果这个项目帮你省下了刷职位、改简历和防封控的精力，欢迎在右上角点一个 **Star** 支持迭代；遇到问题或有实用建议，也欢迎提交 [Issue](https://github.com/mdnhpcc/job-workbench/issues) 反馈！
