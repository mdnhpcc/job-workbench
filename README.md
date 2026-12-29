# 求职工作台（Job Workbench）

[![CI](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/mdnhpcc/job-workbench?display_name=tag)](https://github.com/mdnhpcc/job-workbench/releases)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Vue 3 + TypeScript](https://img.shields.io/badge/Frontend-Vue%203%20%2B%20TypeScript-42b883?logo=vuedotjs&logoColor=white)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

**v1.0.0 正式版｜拒绝 AI 瞎编简历、拒绝海投封号：100% 本地运行的防幻觉 AI 求职工作台（单次精筛/定制实测约 ¥0.01，0-Token 换肤控页、复盘诊断与面试档案袋全闭环）。**

> **个人求职 100% 免费开源、代码完全透明**：内置「林清远」一键体验沙盒（0 配置、0 API Key、独立数据库隔离，支持一键重置/退出）；所有真实简历、岗位库、SQLite 数据库与模型 API Key 仅保存在你的电脑本机，不经过任何第三方中转服务器；采用 **PolyForm Noncommercial 1.0.0** 仅用于防止无良二贩子拿去套壳售卖、收割求职者。
>
> 👉 **Windows 10/11（免装绿包首选）与 macOS 开箱即用**：[前往 GitHub Releases 下载对应平台压缩包 →](https://github.com/mdnhpcc/job-workbench/releases)

---

## 界面预览（10 秒看懂 `v1.0.0` 全链路闭环）

![核心演示：总览、四维精筛、4 套离线简历换肤控页、复盘诊断与面试档案袋](docs/screenshots/demo-workflow.gif)

| 定制简历预览（4 套离线 ATS 皮肤 + 防幻觉溯源高亮 + 0-Token 控页） | AI 四维精筛详情（客观匹配分 + 额外加分 + JD 硬缺口清单） |
| --- | --- |
| ![定制简历与版面微调](docs/screenshots/03-resume-workspace.png) | ![AI四维精筛详情](docs/screenshots/04-review-detail.png) |

| 工作台总览（漏斗转化、用量与缓存节省、沙盒体验入口与配额） | 岗位看板（多平台与手动粘贴标识、状态流转与人工勾选发送） |
| --- | --- |
| ![工作台总览](docs/screenshots/01-overview.png) | ![岗位看板批量招呼](docs/screenshots/02-board-batch-greeting.png) |

| 复盘诊断中心（0-Token 渠道/分数漏斗、高分落选对比与高频盲区体检） | 面试档案袋（多轮时间线、0-Token 短板提取与 Offer 流转） |
| --- | --- |
| ![复盘诊断中心](docs/screenshots/07-diagnostics.png) | ![面试档案袋](docs/screenshots/08-interview-records.png) |

<details>
<summary>查看更多界面截图（候选人事实母版选材控制 & 绑定投递版本的模拟面试）</summary>

| 候选人资料与简历选材控制（固定必选 / 候选上限 / 0-Token 篇幅估算） | 模拟面试准备（绑定实发简历 + JD 硬缺口与过往短板定向追问） |
| --- | --- |
| ![候选人事实母版与选材控制](docs/screenshots/05-candidate-facts.png) | ![模拟面试准备](docs/screenshots/06-mock-interview.png) |

</details>

---

## 核心特性

1. **纯净通用模式 + 「林清远」一键体验沙盒（0 门槛上手）**
   - 默认以 **纯净通用模式（0 账号风险）** 运行：无需配置浏览器调试口，直接通过 **万能 JD 粘贴盒** 录入任意招聘平台岗位即可跑通精筛、定制、复盘与面试全流程；
   - 内置 **「林清远」一键体验沙盒**：0 配置、0 API Key、独立隔离数据库，预置覆盖 BOSS直聘、猎聘、前程无忧、智联招聘与手动录入的多平台仿真数据（含高分落选、多轮面试与已拿 Offer），支持一键重置或退出清空，绝不污染真实求职数据。
2. **「只选排、不改写」防幻觉定制简历 + 4 套离线 ATS 皮肤**
   - 本地一次性维护结构化「候选人事实母版」（支持 `.md` / `.docx` / `.pdf` 简历导入核对），可设置固定必选、条件固定、三层停用记忆与保底条数；
   - 一岗一定制时，大模型**只挑选候选项并调整排序**，后端按母版逐条原文组装并做证据校验，右侧实时提供 **防幻觉溯源高亮**，**绝不篡改原始措辞，绝不捏造项目、年限或业绩**；
   - 内置 4 套 0-Token 离线 ATS 单栏主题皮肤（`classic-blue` / `ink-compact` / `modern-slate` / `executive-pine`），支持全局默认简历配置、字号/行距/页边距微调、拖拽调序与温和阶梯控页防溢出，一键导出 A4 PDF / 逐页高清 PNG。
3. **双层可控评分、JD 硬缺口显性化与约 ¥0.01 极低成本**
   - 大模型只输出四维客观匹配分（0–100）、福利/底线原文依据与 **JD 硬缺口清单**；双休、大小周、五险一金等额外加分项与推荐门槛由你在本地随时调整，**0-Token 即时重算总分与排序**；
   - 精筛与材料生成采用 **5 层静态→动态前缀缓存排序**，总览页内置 **模型用量与前缀缓存节省卡片**，接入 DeepSeek 官方接口实测单次调用平均约 **¥0.01**。
4. **0-Token 复盘诊断中心 + 多轮面试档案袋闭环**
   - **复盘诊断中心**：纯 0-Token 统计各渠道与分数段转化漏斗，定位 AI 高分落选岗位并对比 JD 硬缺口，汇总跨岗位高频盲区体检结果支持反筛直达；
   - **面试档案袋与 Offer 流转**：记录多轮面试时间线与外部复盘报告，0-Token 提取暴露短板标签，支持 `沟通中 → 可面试 → 已拿 Offer` 流转；
   - **绑定实发版本的模拟面试**：锁定当初发给该公司的定制简历正文与原岗位 JD，按需勾选注入 **JD 硬缺口** 与 **过往轮次暴露短板**，一键生成可直接复制的「面试主持指令」与「复盘与核查指令」。
5. **账号安全第一：4 平台可选只读连接器与严格权限边界**
   - 在可选连接器模式下，支持 **BOSS直聘 / 猎聘 / 前程无忧（51job）/ 智联招聘** 4 平台只读采集，按平台独立执行每日配额与风控冷却（遇验证码或风控立即停机）；
   - **仅 BOSS直聘保留** 人工确认后的打招呼/发简历与只读 HR 回复监测（发送前核对职位与 HR 防串岗，遇同 HR 已聊其他岗位零点击安全跳过，绝不代回 HR）；
   - **猎聘 / 前程无忧 / 智联招聘严格保持只读采集**，不接入发送与聊天监听，人工复制材料前往原平台投递后在看板点击「标记已投递」即可无缝接回跟进闭环。

<details>
<summary>展开查看：与全自动海投 / AI 改简历工具的对比 & 7 大模块人机分工</summary>

### 与常见“全自动海投 / AI 改简历工具”的区别

| 对比维度 | 常见全自动海投 / AI 改写工具 | 求职工作台（Job Workbench `v1.0.0`） |
| --- | --- | --- |
| **简历真实性** | AI 自由润色扩写，容易虚构成果或夸大细节 | **候选人事实母版 + 只选排不改写**，逐条溯源高亮不编造 |
| **评分与诊断** | 黑盒综合打分，投完石沉大海无从复盘 | **客观匹配分 + 用户自主加分 + 0-Token 漏斗与高频盲区诊断** |
| **平台与安全** | 脚本后台静默盲目群发、易发错或触发封控 | **默认纯净模式 0 风险**；可选 4 平台只读采集，仅 BOSS 支持**人工勾选确认后发送** |
| **面试进化闭环** | 投完即结束，缺乏版本锁定与短板跟进 | **多轮面试档案袋 + 实发简历绑定 + 过往短板定向追问指令** |
| **数据与成本** | 账号/简历需上传第三方服务端或按月订阅收费 | 数据与 Key **100% 留存本机**，自带模型 Key **单次调用约 ¥0.01** |

### 7 大模块人机分工

| 阶段模块 | 系统负责做什么 | 用户掌控什么 |
| --- | --- | --- |
| **1. 体验沙盒与候选人资料** | 提供隔离沙盒一键体验；解析导入简历、生成事实母版并 0-Token 估算 1–2 页篇幅 | 随时重置/退出沙盒；核对事实正文、设定固定/条件固定/三层停用记忆与全局默认皮肤 |
| **2. 岗位录入与采集** | 提供万能 JD 粘贴盒（纯净模式 0 风险）；可选连接器模式下驱动本地专用 Chrome 对 BOSS / 猎聘 / 51job / 智联执行分平台配额只读采集与预筛 | 决定使用纯净模式还是连接器模式、填写关键词与城市、随时暂停/继续与控额 |
| **3. 模型筛选与用量观测** | 输出四维客观评分、预筛淘汰分流、福利/底线原文依据与 JD 硬缺口清单；累计模型用量与前缀缓存节省 | 勾选待筛岗位、自主设置推荐门槛与额外加分分值、0-Token 随时重算 |
| **4. 岗位看板与定制简历** | 生成防幻觉可溯源定制简历与自然口吻招呼语、支持 4 套离线 ATS 皮肤与阶梯控页、BOSS 防错配发送核对 | 审阅/修改招呼语、切换皮肤或拖拽微调版面、**人工勾选才发送（非 BOSS 手工投递后标记已投递）** |
| **5. HR 回复监测（仅 BOSS）** | 按设定间隔只读扫描 BOSS 聊天新回复、自动推进「沟通中」与高置信度明确拒信标记 | 决定是否开启自动监测与明确拒信自动标记、误标一键撤回、亲自与 HR 沟通约面 |
| **6. 复盘诊断中心** | 0-Token 聚合渠道/分数段转化漏斗、高分落选岗位对比与跨岗位高频 JD 硬缺口体检 | 识别简历定位盲区、调整投递策略或补强短板技能 |
| **7. 面试档案袋与模拟面试** | 沉淀多轮面试时间线并 0-Token 提取暴露短板；锁定已投递版本简历与 JD，按需注入缺口/短板生成双份练习指令 | 录入面试笔记与复盘报告、推进 `可面试 → 已拿 Offer`、自由选择外部大模型开展练习 |

</details>

---

## 3 步快速上手（Windows 10/11 & macOS）

### 三种发行包怎么选

| 压缩包 | 适用平台与人群 | 环境要求 |
| --- | --- | --- |
| **`job-workbench-win64-portable.zip`**（**首选推荐**） | Windows 10/11 普通求职者 | **无需安装 Python / Node.js / `uv`**，内置裁剪运行时，导出简历直接复用系统自带 Edge 或 Chrome |
| **`job-workbench-win64-release.zip`** | Windows 10/11 已有开发环境的用户 | 需本机安装 Python 3.11–3.14 或 `uv`、Node.js 22+ |
| **`job-workbench-macos-release.zip`** | macOS 用户（Apple Silicon / Intel） | 需本机安装 Python 3.11–3.14 或 `uv`、Node.js 22+ |

### Windows 10/11（首选：轻量免装绿包 `job-workbench-win64-portable.zip`）

**开箱即用，零开发环境门槛**：绿包内置独立裁剪后的 Python 3.13 与 Node.js 24 运行时；简历 PDF/PNG 导出直接复用系统自带 **Microsoft Edge** 或 **Google Chrome**（不含 Poppler 外部二进制）。可选连接器模式需本机安装 **Google Chrome**。

**3 步启动**：
1. 从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载 **`job-workbench-win64-portable.zip`**，解压到任意本地目录（支持中文路径，建议路径简洁如 `C:\job-workbench`）。
2. 双击根目录 **`启动工作台.bat`** 立即启动（自动兼容 PowerShell 7 / 5.1；若 Windows 首次弹出 SmartScreen 保护提示，请右键压缩包打开「属性 → 解除锁定」后再解压，或在提示窗口点击「更多信息 → 仍要运行」）。
3. 服务就绪后自动打开 `http://127.0.0.1:8000`（端口占用会自动顺延尝试后续可用端口）。想先零成本看效果，点击总览页 **「进入示例沙盒体验」** 即可体验完整 «林清远» 演示工作台；开始真实使用后按 **3 步快速开始引导** 导入简历并配置模型 Key 即可。

<details>
<summary>Windows 源码精简包（<code>job-workbench-win64-release.zip</code>）</summary>

**首次准备（仅需一次）**：本机具备 **Python 3.11–3.14 或 `uv`**（二选一）、**Node.js 22+** 与 **Google Chrome / Microsoft Edge**。缺少 `uv` 或 Node.js 可在 PowerShell 粘贴一键安装：

```powershell
winget install astral-sh.uv OpenJS.NodeJS.LTS
```

也可手动下载：[uv](https://docs.astral.sh/uv/getting-started/installation/) / [Python (3.11–3.14)](https://www.python.org/downloads/windows/)、[Node.js (22+ LTS)](https://nodejs.org/)、[Google Chrome](https://www.google.com/chrome/)。

从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载 **`job-workbench-win64-release.zip`** 解压后，同样双击根目录 **`启动工作台.bat`**（首次启动会自动在项目内创建独立 `.venv` 并安装依赖，后续双击秒开）。

</details>

### macOS（使用 `job-workbench-macos-release.zip`）

**首次准备（仅需一次）**：本机具备 **Python 3.11–3.14 或 `uv`**（二选一）、**Node.js 22+** 与 **Google Chrome**（若仅导出简历 PDF/PNG，Microsoft Edge 也可支持）。推荐通过 Homebrew 一键安装：

```bash
brew install uv node
# 若偏好系统 Python 也可执行：brew install python@3.13
```

**3 步启动**：
1. 从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载 **`job-workbench-macos-release.zip`**，解压到本地目录（例如 `~/job-workbench`）。
2. 双击根目录 **`启动工作台.command`** 启动（macOS 首次打开第三方脚本若提示“无法验证开发者”，请右键点击 `启动工作台.command` → 选择「打开」确认一次；也可在终端进入解压目录执行 `bash scripts/launch_workbench.sh`）。首次启动会自动创建项目独立 `.venv` 并安装依赖（官方源受阻时自动切换清华镜像源），后续双击秒开。
3. 服务就绪后自动打开 `http://127.0.0.1:8000`（端口占用自动顺延），可先一键进入示例沙盒体验，或按总览页 **3 步快速开始引导** 导入简历并配置模型 Key。

<details>
<summary>已有旧版 ZIP（如 <code>v0.1.6</code>）如何无损更新 / 从源码运行（开发者）</summary>

### 已有旧版 ZIP 无损更新（保留全部数据与环境）

1. 先关闭正在运行的**工作台终端窗口**与**专用 Chrome 窗口**。
2. 下载对应平台的新版 Release 压缩包（`job-workbench-win64-portable.zip`、`job-workbench-win64-release.zip` 或 `job-workbench-macos-release.zip`）并**解压到临时文件夹**，全选解压后的文件和文件夹，复制粘贴覆盖原安装目录（重名选「替换」）。
3. Windows 重新双击 **`启动工作台.bat`**（浏览器 `Ctrl + F5` 强刷），macOS 重新双击 **`启动工作台.command`**（浏览器 `Cmd + Shift + R` 强刷）即可。

> 所有 3 件发行压缩包均**不包含 `work/`**（源码包也不包含 `.venv/`），覆盖更新不会触碰你的本地数据库、API Key、简历记录与 Chrome 登录态，**切勿删除原有 `work/` 目录**。新版启动时会自动、原子、无损升级 SQLite 结构（如 `v12 → v14`，预留多平台字段、用量账本、JD 硬缺口与面试档案表），更新前也可先顺手备份 `work/local-workbench/runtime/db`。

### 从源码运行（开发者）

**Windows（PowerShell）**：

```powershell
# 1. 初始化与校验项目内受控环境（或使用 uv sync）
./scripts/verify_environment.ps1

# 2. 构建前端静态资源（生成 frontend/dist）
./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build

# 3. 启动单端口桌面工作台（默认正式模式 production）
./scripts/launch_workbench.ps1
```

**macOS（终端 Terminal）**：

```bash
# 1. 同步 Python 依赖并构建前端静态资源
uv sync --frozen
(cd frontend && npm ci && npm run build)

# 2. 启动单端口桌面工作台（默认正式模式 production）
bash scripts/launch_workbench.sh
```

开发双端口热更新模式与环境明细见 [环境说明](docs/environment.md)。

</details>

<details>
<summary>首次连接模型与（可选）专用 Chrome 步骤</summary>

1. **配置模型与 API Key**：进入 **设置 → 连接与模型**，选择模型服务商预设（如 DeepSeek 或其他 OpenAI 兼容接口）并保存本地 API Key，点击「测试连接」确认连通。
2. **（仅可选连接器模式需要）启动专用 Chrome 窗口**：在 **本地 Chrome 连接** 卡片点击 **复制命令**，粘贴到 Windows PowerShell 或 macOS 终端（Terminal）运行（使用独立隔离的 `work/chrome-cdp-profile` 目录并开启 `9223` 调试口）。
3. **登录并连通**：在弹出的专用 Chrome 中登录对应招聘平台网页版（BOSS直聘 / 猎聘 / 前程无忧 / 智联招聘）并保持窗口开启，回到设置页点击 **测试连接** 即可使用只读采集（人工确认发送与聊天监测仅限 BOSS直聘）。

> 若仅使用 **纯净通用模式 + 万能 JD 粘贴盒**，完成第 1 步即可开用，无需开启浏览器调试口。双击 `启动工作台.bat` / `启动工作台.command` 默认以 **正式模式（`production`）** 启动。

</details>

---

## 系统架构与工程亮点

<details>
<summary>展开查看：架构图、安全边界与测试规模</summary>

```mermaid
flowchart LR
    UI["Vue 3 + TypeScript + Element Plus<br/>单端口控制台 (/overview /board /diagnostics /candidates /settings)"]
    API["FastAPI 本地服务 (127.0.0.1:8000+)<br/>LocalSecurityMiddleware + 会话 Token 校验"]
    DB[("SQLite v14 状态机<br/>多平台字段 / 用量账本 / 面试档案袋 / 不可变版本")]
    SBX[("隔离体验沙盒 DB<br/>«林清远» 一键重置与清空")]
    AI["多厂商 LLM 适配层<br/>规则预筛 + 前缀缓存 + Schema 校验"]
    PDF["4 套离线 ATS 主题导出引擎<br/>Chrome/Edge PrintToPDF + pypdfium2 逐页预览"]
    COL["多平台只读采集适配层<br/>BOSS / 猎聘 / 51job / 智联（独立配额与冷却）"]
    SEND["人工审批发送与只读回复监测<br/>（仅限 BOSS直聘）"]
    CHROME["本地专用 Chrome 调试口<br/>(--remote-debugging-port=9223)"]

    UI <-->|"HTTP / 回环校验"| API
    API <--> DB
    API -.->|"沙盒切换严格隔离"| SBX
    API <-->|"本地 Key 隔离读取"| AI
    API --> PDF
    API -->|"可选连接器模式"| COL
    API -->|"显式人工勾选后触发"| SEND
    COL <-->|"Node 22+ 原生 WebSocket CDP"| CHROME
    SEND <-->|"Node 22+ 原生 WebSocket CDP"| CHROME
```

- **自研 Node 22+ 原生 WebSocket CDP 运行时**：支持多站点策略隔离（BOSS / 猎聘 / 51job / 智联），规避断开时误关 Chrome 的问题；仅 BOSS直聘挂载人工确认发送状态机与静默图片简历拦截。
- **本地安全隔离**：仅监听 `127.0.0.1`，强制 `Host` / `Origin` / `X-Session-Token` 校验；本地 API Key 在 Windows 通过 `icacls`、在 macOS/POSIX 通过目录 `0700` 与密钥文件 `0600` 权限隔离为仅当前用户可读。
- **自动化验证与跨平台 CI**：后端配套全量 `pytest` 用例、前端配套 `Vitest` / `ESLint` / `vue-tsc` / `Vite` 构建，GitHub Actions 覆盖 `windows-latest`、`macos-latest` 与 `ubuntu-latest` 三平台检查。

</details>

---

## 安全红线、免责声明与开源许可

- **安全与合规红线**：本工具严格遵循本地个人辅助定位，**不提供**自动绕过验证码/滑块、突破平台频率限制、自动无确认群发或伪造个人履历的功能。使用者应遵守目标招聘平台服务条款及相关法律法规，对账号操作与投递内容自行承担全部责任。
- **开源许可**：基于 [`LICENSE`](LICENSE) 中的 **PolyForm Noncommercial License 1.0.0** 开源——**个人求职 100% 免费、可审计、可自用改代码，非商业限制仅用于防止商业倒卖与套壳收费**。
- **字体与第三方声明**：仓库与 Release 包**不分发任何商业字体文件**（[`templates/resume_visual_master_v2.html`](templates/resume_visual_master_v2.html) 仅按需调用系统本机字体），Windows 绿包不含 Poppler 二进制。详见：
  - [环境说明](docs/environment.md)
  - [第三方声明](docs/third-party-notices.md)

---

## 常见问题（FAQ）

<details>
<summary>1. Windows 用户一定要装 Python / Node.js / uv 吗？</summary>

不需要。首选下载 **`job-workbench-win64-portable.zip`** 轻量免装绿包，解压后直接双击 `启动工作台.bat` 即可运行，导出 PDF/PNG 直接复用系统自带 Microsoft Edge 或 Google Chrome。仅在使用源码精简包或 macOS 发行包时需要安装对应运行时。
</details>

<details>
<summary>2. 双击 <code>启动工作台.bat</code> 或 <code>启动工作台.command</code> 后提示缺少 <code>frontend/dist/index.html</code> 怎么办？</summary>

说明当前为未构建前端的纯源码目录。请先在源码目录构建前端产物（Windows 可执行 `./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build`，macOS/通用环境可进入 `frontend/` 执行 `npm ci && npm run build`），或直接使用已包含 `frontend/dist` 的 Release 压缩包。
</details>

<details>
<summary>3. 本地 8000 端口被其他软件占用了怎么办？</summary>

无需手动改配置。`backend/server.py` 会自动从 `8000` 起依次探测可用回环端口（默认最多尝试 20 个端口），并在终端打印实际访问地址（例如 `http://127.0.0.1:8001`）同时自动打开浏览器。
</details>

<details>
<summary>4. 为什么只有 BOSS直聘支持人工确认发送和聊天监测？</summary>

出于账号安全与系统稳定性考量，**猎聘 / 前程无忧（51job）/ 智联招聘**严格保持**只读采集**定位，不复制脆弱的发送与聊天监听状态机。在这些平台采集或通过万能 JD 粘贴盒录入的岗位，请复制定制材料后前往原平台人工投递，并在看板点击「标记已投递」接回跟进、诊断与面试档案闭环。
</details>

---

如果这个项目帮你省下了刷职位、改简历和防封控的精力，欢迎点一个 **Star** 支持迭代；遇到问题或有实用建议，欢迎提交 [Issue](https://github.com/mdnhpcc/job-workbench/issues) 反馈！
