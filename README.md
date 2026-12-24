# 求职工作台（Job Workbench）

[![CI](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/mdnhpcc/job-workbench?display_name=tag)](https://github.com/mdnhpcc/job-workbench/releases)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Vue 3 + TypeScript](https://img.shields.io/badge/Frontend-Vue%203%20%2B%20TypeScript-42b883?logo=vuedotjs&logoColor=white)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

**拒绝 AI 瞎编简历、拒绝海投封号：100% 本地运行的防幻觉 AI 求职工作台（单次精筛/定制实测约 ¥0.01，0-Token 实时控页）。**

> **个人求职 100% 免费开源、代码完全透明**：所有候选人资料、岗位库、SQLite 数据库与模型 API Key 仅保存在你自己的电脑本机，不经过任何第三方中转服务器；采用 **PolyForm Noncommercial 1.0.0** 仅用于防止无良二贩子拿去套壳售卖、收割求职者。
>
> 👉 **Windows 10/11 开箱即用**：[前往 GitHub Releases 下载最新安装包 →](https://github.com/mdnhpcc/job-workbench/releases)

---

## 界面预览（10 秒看懂能帮你做什么）

![核心演示：0-Token 版面微调与 AI 四维精筛](docs/screenshots/demo-workflow.gif)

| 定制简历预览与 0-Token 实时控页（拖拽调序 + 压进 1–2 页） | AI 四维精筛详情（客观匹配分 + 自主额外加分 + 底线核查） |
| --- | --- |
| ![定制简历与版面微调](docs/screenshots/03-resume-workspace.png) | ![AI四维精筛详情](docs/screenshots/04-review-detail.png) |

| 工作台总览（漏斗转化、安全配额与 HR 回复动态） | 岗位看板（地点薪资、批量定制与人工勾选发送） |
| --- | --- |
| ![工作台总览](docs/screenshots/01-overview.png) | ![岗位看板批量招呼](docs/screenshots/02-board-batch-greeting.png) |

<details>
<summary>查看更多界面截图（候选人事实母版选材控制 & 绑定投递版本的模拟面试）</summary>

| 候选人资料与简历选材控制（固定必选 / 候选上限 / 0-Token 篇幅估算） | 模拟面试准备（绑定当岗定制简历与双份可复制指令） |
| --- | --- |
| ![候选人事实母版与选材控制](docs/screenshots/05-candidate-facts.png) | ![模拟面试准备](docs/screenshots/06-mock-interview.png) |

</details>

---

## 核心特性

1. **「只选排、不改写」防幻觉定制简历**
   - 本地一次性维护结构化「候选人事实母版」（支持 `.md` / `.docx` / `.pdf` 简历导入核对），可设置固定必选、条件固定、三层停用记忆与保底条数；
   - 一岗一定制时，大模型**只挑选候选项并调整排序**，后端按母版逐条原文组装并做证据校验，**绝不篡改原始措辞，绝不捏造项目、年限或业绩**。
2. **0-Token 本地版面微调与阶梯控页**
   - 左右分栏实时预览，**0-Token** 调整字号、行距、页边距、大模块与条目顺序（支持拖拽），支持整段移除候选项目与一键撤销；内置 3 档温和阶梯控页防溢出，一键导出 A4 PDF / 逐页高清 PNG。
3. **双层可控评分：客观匹配分 + 个人偏好自主加分**
   - 大模型只输出四维客观匹配分（0–100）并标注福利/底线原文依据；双休、大小周、全额五险一金等加分项与推荐门槛由你在本地随时调整，**0-Token 即时重算总分与看板排序**。
4. **单次调用实测约 ¥0.01，极低成本跑完全流程**
   - 采集入库先过本地确定性规则预筛（黑名单公司、月薪区间、跳过猎头/日结、可选跳过超 1 个月不活跃岗位）过滤无效岗位；
   - 精筛与材料生成采用 **5 层静态→动态前缀缓存排序**，接入 DeepSeek 官方接口实测单次调用平均约 **¥0.01**。
5. **账号安全第一，绝非全自动海投脚本**
   - 严格执行单日采集/详情/发送/扫描配额、发送时间窗、随机间隔与共享风控冷却（遇验证码或风控立即停机）；
   - 发送前核对职位与 HR 防串岗（遇同 HR 已聊其他岗位零点击安全跳过），**每条招呼语与简历必须人工勾选确认后才发送**；开启聊天监测时仅只读扫描 HR 回复（支持高置信度明确拒信自动标记与一键撤回），**绝不代回 HR**。
6. **绑定投递版本的模拟面试准备**
   - 约面后直接锁定**当初发给该公司的那一版定制简历正文 + 原岗位 JD + 备注**，一键生成可直接复制使用的「面试主持指令」与「复盘与核查指令」。

<details>
<summary>展开查看：与全自动海投 / AI 改简历工具的对比 & 6 大模块人机分工</summary>

### 与常见“全自动海投 / AI 改简历工具”的区别

| 对比维度 | 常见全自动海投 / AI 改写工具 | 求职工作台（Job Workbench） |
| --- | --- | --- |
| **简历真实性** | AI 自由润色扩写，容易虚构成果或夸大细节 | **候选人事实母版 + 只选排不改写**，逐条溯源不编造 |
| **评分与排序权** | 黑盒综合打分，偏重平台热度而非个人偏好 | **客观匹配分 + 用户自主额外加分**，调权重 0-Token 秒重排 |
| **发送控制权** | 脚本后台静默盲目群发、易发错或触发封控 | 每日配额 + 时间窗 + 随机间隔 + **人工勾选才发送** |
| **数据与成本** | 账号/简历需上传第三方服务端或按月订阅收费 | 数据与 Key **100% 留存本机**，自带模型 Key **单次调用约 ¥0.01** |

### 6 大模块人机分工

| 阶段模块 | 系统负责做什么 | 用户掌控什么 |
| --- | --- | --- |
| **1. 候选人资料** | 解析导入简历、生成结构化事实母版、本地实时估算 1–2 页篇幅 | 核对并修订事实正文、设定固定/条件固定/三层停用记忆与保底条数 |
| **2. 岗位采集** | 驱动本地专用 Chrome 采集岗位与详情、沉淀 HR 信息、按黑名单/月薪/不活跃规则预筛 | 填写关键词与城市、按需开启跳过超 1 个月不活跃岗位、随时暂停/继续与控额 |
| **3. 模型筛选** | 调用本地 Key 进行四维客观评分、预筛淘汰分流与福利/底线核查（保留原文依据） | 勾选待筛岗位或数量、自主设置匹配门槛与额外加分分值、0-Token 随时重算 |
| **4. 岗位看板与定制** | 批量/单岗生成可溯源定制简历与自然口吻招呼语、阶梯控页、发送目标防错配核对与安全跳过同 HR 换岗弹窗 | 审阅/修改招呼语、整段移除/撤销或拖拽微调简历、**人工勾选才发送** |
| **5. HR 回复监测** | 按设定间隔只读扫描 BOSS 聊天新回复（防虚拟滚动漏检）、自动推进「沟通中」与高置信度明确拒信标记 | 决定是否开启自动监测与明确拒信自动标记、误标一键撤回、亲自与 HR 沟通约面 |
| **6. 模拟面试准备** | 锁定已投递版本定制简历与 JD，输出针对性面试追问与复盘核查提示词 | 选择面试轮次、追问强度、时长与补充重点，自由选择外部大模型开展练习 |

</details>

---

## Windows 10/11 3 步快速上手

### 方式一：使用 Release ZIP（推荐）

**首次准备（仅需一次）**：本机具备 **Python 3.11–3.14 或 `uv`**（二选一）、**Node.js 22+**（用于 BOSS 采集/发送/回复监测）与 **Google Chrome**（若仅导出简历 PDF/PNG，系统自带 Microsoft Edge 也可直接支持）。缺少 `uv` 或 Node.js 可在 PowerShell 粘贴一键安装：

```powershell
winget install astral-sh.uv OpenJS.NodeJS.LTS
```

也可手动下载：[uv](https://docs.astral.sh/uv/getting-started/installation/) / [Python (3.11–3.14)](https://www.python.org/downloads/windows/)、[Node.js (22+ LTS)](https://nodejs.org/)、[Google Chrome](https://www.google.com/chrome/)。

**3 步启动**：
1. 从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载最新压缩包，解压到纯英文无空格目录（如 `C:\job-workbench`）。
2. 双击根目录 **`启动工作台.bat`**（自动兼容 PowerShell 7 / 5.1；首次启动会自动在项目内创建独立 `.venv` 并安装依赖，后续双击秒开）。
3. 服务就绪后自动打开 `http://127.0.0.1:8000`（若 `8000` 被占用会自动顺延尝试后续可用端口），按总览页顶部的 **3 步快速开始引导** 导入简历、配置模型 Key 并连接专用 Chrome 即可。

<details>
<summary>已有旧版 ZIP 如何无损更新 / 从源码运行（开发者）</summary>

### 已有旧版 ZIP 无损更新（保留全部数据与环境）

1. 先关闭正在运行的**工作台命令行窗口**与**专用 Chrome 窗口**。
2. 下载新版 Release 压缩包并**解压到临时文件夹**，全选解压后的文件和文件夹，复制粘贴覆盖原安装目录（重名选「替换目标中的文件」）。
3. 重新双击 **`启动工作台.bat`** 并在浏览器按 `Ctrl + F5` 强刷即可。

> Release 压缩包**不包含 `work/` 与 `.venv/`**，覆盖更新不会触碰你的本地数据库、API Key、简历记录与 Chrome 登录态；新版启动时会自动、原子、无损升级 SQLite 结构（如 `v11 → v12`）。更新前也可先顺手备份 `work/local-workbench/runtime/db`。

### 从源码运行（开发者）

```powershell
# 1. 初始化与校验项目内受控环境（或使用 uv sync）
./scripts/verify_environment.ps1

# 2. 构建前端静态资源（生成 frontend/dist）
./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build

# 3. 启动单端口桌面工作台（默认正式模式 production）
./scripts/launch_workbench.ps1
```

开发双端口热更新模式与环境明细见 [环境说明](docs/environment.md)。

</details>

<details>
<summary>首次连接模型与专用 Chrome 步骤（3 步）</summary>

1. **配置模型与 API Key**：进入 **设置 → 连接与模型**，选择模型服务商预设（如 DeepSeek 或其他 OpenAI 兼容接口）并保存本地 API Key，点击「测试连接」确认连通。
2. **启动专用 Chrome 窗口**：在 **本地 Chrome 连接** 卡片点击 **复制命令**，粘贴到 PowerShell 运行（使用独立隔离的 `work/chrome-cdp-profile` 目录并开启 `9223` 调试口）。
3. **登录并连通**：在弹出的专用 Chrome 中登录 BOSS 直聘网页版并保持窗口开启，回到设置页点击 **测试连接** 即可使用完整采集与人工确认发送流程。

> 双击 `启动工作台.bat` 与 `./scripts/launch_workbench.ps1` 默认以 **正式模式（`production`）** 启动；仅在离线演示或调试时才需通过环境变量将 `JOB_WORKBENCH_ADAPTER_MODE` 覆写为 `disabled` 或 `fixture`。

</details>

---

## 系统架构与工程亮点

<details>
<summary>展开查看：架构图、安全边界与测试规模</summary>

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

- **自研 Node 22+ 原生 WebSocket CDP 运行时**：规避附加外部浏览器断开时误关 Chrome 的问题，原生静默拦截文件选择器发送图片简历，并配合双步发送状态机与目标核验杜绝串岗与重发。
- **本地安全隔离**：仅监听 `127.0.0.1`，强制 `Host` / `Origin` / `X-Session-Token` 校验；本地 API Key 通过 Windows `icacls` 隔离为仅当前用户可读。
- **自动化验证与 CI**：后端沉淀上千条 `pytest` 用例、前端沉淀 240+ `Vitest` 用例，配套 `ESLint` / `vue-tsc` / `Vite` 构建与 GitHub Actions CI。

</details>

---

## 安全红线、免责声明与开源许可

- **安全与合规红线**：本工具严格遵循本地个人辅助定位，**不提供**自动绕过验证码/滑块、突破平台频率限制、自动无确认群发或伪造个人履历的功能。使用者应遵守目标招聘平台服务条款及相关法律法规，对账号操作与投递内容自行承担全部责任。
- **开源许可**：基于 [`LICENSE`](LICENSE) 中的 **PolyForm Noncommercial License 1.0.0** 开源——**个人求职 100% 免费、可审计、可自用改代码，非商业限制仅用于防止商业倒卖与套壳收费**。
- **字体与第三方声明**：仓库与 Release 包**不分发任何商业字体文件**（[`templates/resume_visual_master_v2.html`](templates/resume_visual_master_v2.html) 仅按需调用系统本机字体）。详见：
  - [环境说明](docs/environment.md)
  - [第三方声明](docs/third-party-notices.md)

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

如果这个项目帮你省下了刷职位、改简历和防封控的精力，欢迎点一个 **Star** 支持迭代；遇到问题或有实用建议，欢迎提交 [Issue](https://github.com/mdnhpcc/job-workbench/issues) 反馈！
