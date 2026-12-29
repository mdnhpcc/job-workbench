# 求职工作台（Job Workbench）

[![CI](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/mdnhpcc/job-workbench/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/mdnhpcc/job-workbench?display_name=tag)](https://github.com/mdnhpcc/job-workbench/releases)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Vue 3 + TypeScript](https://img.shields.io/badge/Frontend-Vue%203%20%2B%20TypeScript-42b883?logo=vuedotjs&logoColor=white)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

**v1.0.0 正式版｜拒绝 AI 瞎编简历、拒绝静默海投：100% 本地运行的防幻觉 AI 求职工作台（单次精筛/定制实测约 ¥0.01，0-Token（纯本地计算 / 0 模型费用）换肤控页、复盘诊断与面试档案袋全闭环）。**

> **个人求职 100% 免费开源、代码完全透明**：内置「林清远」一键体验沙盒（0 配置、0 API Key、独立数据库隔离，支持一键重置/退出）；所有真实简历、岗位库、SQLite 数据库与模型 API Key 仅保存在你的电脑本机，不经过任何第三方中转服务器；采用 **PolyForm Noncommercial 1.0.0** 仅用于防止无良二贩子拿去套壳售卖、收割求职者。
>
> 👉 **Windows 10/11（免装绿包首选）与 macOS 开箱即用**：[前往 GitHub Releases 下载对应平台压缩包 →](https://github.com/mdnhpcc/job-workbench/releases)

---

## 界面预览（10 秒看懂 `v1.0.0` 全链路闭环）

![核心演示：纯净模式总览、四维精筛、1 页防幻觉溯源简历、复盘诊断与面试档案袋](docs/screenshots/demo-workflow.gif)

| 定制简历预览（1 页 A4 + 4 套离线 ATS 皮肤 + 防幻觉原文溯源） | AI 四维精筛详情（客观匹配分 + 额外加分 + JD 硬缺口清单） |
| --- | --- |
| ![定制简历与版面微调](docs/screenshots/03-resume-workspace.png) | ![AI四维精筛详情](docs/screenshots/04-review-detail.png) |

| 工作台总览（纯净模式：漏斗转化 + 用量与缓存节省全貌） | 复盘诊断中心（0-Token 渠道/分数漏斗与高频盲区体检） |
| --- | --- |
| ![工作台总览](docs/screenshots/01-overview.png) | ![复盘诊断中心](docs/screenshots/07-diagnostics.png) |

<details>
<summary>查看更多界面截图（面试档案袋、候选人事实母版、模拟面试准备 & 人工核验投递看板）</summary>

| 面试档案袋（多轮时间线、0-Token 短板提取与 Offer 流转） | 候选人事实母版与选材控制（固定必选 / 候选上限 / 0-Token 篇幅估算） |
| --- | --- |
| ![面试档案袋](docs/screenshots/08-interview-records.png) | ![候选人事实母版与选材控制](docs/screenshots/05-candidate-facts.png) |

| 模拟面试准备（绑定实发简历 + JD 硬缺口与过往短板定向追问） | 岗位看板与人工核验投递（人工逐条核对与弹窗确认，绝不静默海投） |
| --- | --- |
| ![模拟面试准备](docs/screenshots/06-mock-interview.png) | ![岗位看板与人工核验投递](docs/screenshots/02-board-batch-greeting.png) |

</details>

---

## 3 步快速上手（Windows 10/11 & macOS）

### 三种发行包怎么选

| 压缩包 | 适用平台与人群 | 压缩包体积 | 环境要求 |
| --- | --- | --- | --- |
| **`job-workbench-win64-portable.zip`**（**首选推荐**） | Windows 10/11 普通求职者 | 约 75.2 MB | **无需安装 Python / Node.js / `uv`**，内置裁剪运行时，导出简历直接复用系统自带 Edge 或 Chrome |
| **`job-workbench-win64-release.zip`** | Windows 10/11 已有开发环境的用户 | 约 4.2 MB | 需本机安装 Python 3.11–3.14 或 `uv`、Node.js 22+ |
| **`job-workbench-macos-release.zip`** | macOS 用户（Apple Silicon / Intel） | 约 4.2 MB | 需本机安装 Python 3.11–3.14 或 `uv`、Node.js 22+ |

### Windows 10/11（首选：轻量免装绿包 `job-workbench-win64-portable.zip`）

**开箱即用，零开发环境门槛**：绿包内置独立裁剪后的 Python 3.13 与 Node.js 24 运行时；简历 PDF/PNG 导出直接复用系统自带 **Microsoft Edge** 或 **Google Chrome**（不含 Poppler 外部二进制）。可选连接器模式需本机安装 **Google Chrome**。

1. 从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载 **`job-workbench-win64-portable.zip`**，解压到任意本地目录（支持中文路径，建议路径简洁如 `C:\job-workbench`）。
2. 双击根目录 **`启动工作台.bat`** 立即启动（自动兼容 PowerShell 7 / 5.1；若 Windows 首次弹出 SmartScreen 保护提示，请右键压缩包打开「属性 → 解除锁定」后再解压，或在提示窗口点击「更多信息 → 仍要运行」）。
3. 服务就绪后自动打开 `http://127.0.0.1:8000`（端口占用会自动顺延）。想先零成本看效果，点击总览页 **「进入示例沙盒体验」** 即可体验完整「林清远」演示工作台；开始真实使用后按 **3 步快速开始引导** 导入简历并配置模型 Key 即可。

<details>
<summary>Windows 源码精简包（<code>job-workbench-win64-release.zip</code>）</summary>

首次需本机具备 **Python 3.11–3.14 或 `uv`**（二选一）、**Node.js 22+** 与 **Google Chrome / Microsoft Edge**。缺少 `uv` 或 Node.js 可在 PowerShell 执行：

```powershell
winget install astral-sh.uv OpenJS.NodeJS.LTS
```

也可手动下载：[uv](https://docs.astral.sh/uv/getting-started/installation/) / [Python (3.11–3.14)](https://www.python.org/downloads/windows/)、[Node.js (22+ LTS)](https://nodejs.org/)、[Google Chrome](https://www.google.com/chrome/)。解压 **`job-workbench-win64-release.zip`** 后同样双击根目录 **`启动工作台.bat`**（首次启动会自动在项目内创建独立 `.venv` 并安装依赖，后续双击秒开）。

</details>

### macOS（使用 `job-workbench-macos-release.zip`）

首次需本机具备 **Python 3.11–3.14 或 `uv`**（二选一）、**Node.js 22+** 与 **Google Chrome**（若仅导出简历 PDF/PNG，Microsoft Edge 也可支持）。推荐通过 Homebrew 一键安装：

```bash
brew install uv node
# 若偏好系统 Python 也可执行：brew install python@3.13
```

1. 从 [GitHub Releases](https://github.com/mdnhpcc/job-workbench/releases) 下载 **`job-workbench-macos-release.zip`**，解压到本地目录（例如 `~/job-workbench`）。
2. 双击根目录 **`启动工作台.command`** 启动（首次若提示无法验证开发者，右键 →「打开」确认一次；也可在终端执行 `bash scripts/launch_workbench.sh`）。首次启动会自动创建项目独立 `.venv` 并安装依赖（官方源受阻时自动切换清华镜像源），后续双击秒开。
3. 服务就绪后自动打开 `http://127.0.0.1:8000`（端口占用自动顺延），可先一键进入「林清远」示例沙盒，或按总览页 **3 步快速开始引导** 导入简历并配置模型 Key。

<details>
<summary>已有旧版 ZIP（如 <code>v0.1.6</code>）无损更新 / 从源码运行 / 首次连接模型与专用 Chrome</summary>

### 已有旧版 ZIP 无损更新（保留全部数据与环境）

1. 先关闭正在运行的**工作台终端窗口**与**专用 Chrome 窗口**。
2. 下载对应平台的新版 Release 压缩包，**解压到临时文件夹**，全选复制覆盖原安装目录（重名选「替换」）。
3. Windows 重新双击 **`启动工作台.bat`**（浏览器 `Ctrl + F5` 强刷），macOS 重新双击 **`启动工作台.command`**（浏览器 `Cmd + Shift + R` 强刷）。

> 所有 3 件发行压缩包均**不包含 `work/`**（源码包也不包含 `.venv/`），覆盖更新不会触碰你的本地数据库、API Key、简历记录与 Chrome 登录态，**切勿删除原有 `work/` 目录**。新版启动时会自动、原子、无损升级 SQLite 结构（如 `v12 → v14`），更新前也可顺手备份 `work/local-workbench/runtime/db`。

### 从源码运行（开发者）

**Windows（PowerShell）**：

```powershell
./scripts/verify_environment.ps1
./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build
./scripts/launch_workbench.ps1
```

**macOS（终端 Terminal）**：

```bash
uv sync --frozen
(cd frontend && npm ci && npm run build)
bash scripts/launch_workbench.sh
```

开发双端口热更新模式与环境明细见 [环境说明](docs/environment.md)。

### 首次连接模型与（可选）专用 Chrome

1. **配置模型与 API Key**：进入 **设置 → 连接与模型**，选择模型服务商预设（如 DeepSeek、通义千问、智谱 GLM、Kimi 或自定义 OpenAI 兼容接口）并保存本地 API Key，点击「测试连接」确认连通。
2. **（仅可选连接器模式需要）启动专用 Chrome 窗口**：在 **本地 Chrome 连接** 卡片点击 **复制命令**，粘贴到终端运行（使用独立隔离的 `work/chrome-cdp-profile` 目录并开启 `9223` 调试口）。
3. **登录并连通**：在弹出的专用 Chrome 中登录对应招聘平台网页版并保持窗口开启，回到设置页点击 **测试连接** 即可使用只读采集（人工核验投递与回复监测仅限 BOSS直聘）。

> 若仅使用 **纯净通用模式 + 万能 JD 粘贴盒**，完成第 1 步即可开用，无需开启浏览器调试口。双击 `启动工作台.bat` / `启动工作台.command` 默认以 **正式模式（`production`）** 启动。

</details>

---

## 核心特性

1. **纯净通用模式 + 「林清远」一键体验沙盒（0 门槛上手）**
   - 默认以 **纯净通用模式（0 账号风险）** 运行：直接通过 **万能 JD 粘贴盒** 录入任意平台岗位即可跑通精筛、定制、复盘与面试闭环；
   - 内置 **「林清远」一键体验沙盒**：0 配置、0 API Key、独立数据库隔离，预置多平台仿真数据（含高分落选、多轮面试与已拿 Offer），支持一键重置或退出清空。
2. **「只选排、不改写」防幻觉定制简历 + 4 套离线 ATS（招聘系统友好）皮肤**
   - 本地维护结构化「候选人事实母版」（支持 `.md` / `.docx` / `.pdf` 导入核对），大模型**只挑选候选项并调整排序**，后端按母版逐条原文组装并做证据校验，右侧实时提供 **防幻觉母版原文溯源高亮**，绝不篡改或虚构经历；
   - 内置 4 套 0-Token（纯本地计算 / 0 模型费用）离线 ATS 单栏皮肤（`classic-blue` / `ink-compact` / `modern-slate` / `executive-pine`），支持字号/行距/页边距微调、拖拽调序与温和阶梯控页防溢出，一键导出 A4 PDF / 逐页高清 PNG。
3. **双层可控评分、JD 硬缺口清单与约 ¥0.01 极低成本**
   - 大模型输出四维客观匹配分（0–100）、福利/底线原文依据与 **JD 硬缺口清单**；额外加分项与推荐门槛由你在本地随时调整，0-Token 即时重算排序；
   - 精筛与材料生成采用 **5 层静态→动态前缀缓存排序**，总览页内置 **模型用量与前缀缓存节省卡片**，接入 DeepSeek 官方接口实测单次调用平均约 **¥0.01**。
4. **0-Token 复盘诊断中心 + 多轮面试档案袋闭环**
   - 0-Token 统计各渠道与分数段漏斗，定位高分落选岗位并对比 JD 硬缺口，汇总跨岗位高频盲区支持反筛直达；
   - **面试档案袋** 记录多轮时间线与外部复盘报告、0-Token 提取暴露短板标签，打通 `沟通中 → 可面试 → 已拿 Offer`；**模拟面试准备** 锁定实发简历与原岗位 JD，按需勾选注入缺口与短板生成双份练习指令。
5. **账号安全优先：4 平台可选只读采集与人工核验投递**
   - 可选连接器模式支持 **BOSS直聘 / 猎聘 / 前程无忧（51job）/ 智联招聘** 只读采集，分平台执行独立每日配额、异常自动暂停与低频配额保护（遇验证码或异常立即停机）；
   - **仅 BOSS直聘保留** 人工核验投递（逐条勾选与弹窗确认，发送前核对职位与 HR 防串岗，遇同 HR 已聊其他岗位零点击跳过）与只读回复监测；**猎聘 / 前程无忧 / 智联招聘严格保持只读采集**，人工投递后在看板点击「标记已投递」接回跟进闭环。

<details>
<summary>展开查看：与常见工具的对比 & 7 大模块人机分工</summary>

| 对比维度 | 常见全自动海投 / AI 改写工具 | 求职工作台（Job Workbench `v1.0.0`） |
| --- | --- | --- |
| **简历真实性** | AI 自由润色扩写，容易虚构成果或夸大细节 | **候选人事实母版 + 只选排不改写**，逐条溯源高亮不编造 |
| **评分与诊断** | 黑盒综合打分，投完石沉大海无从复盘 | **客观匹配分 + 用户自主加分 + 0-Token 漏斗与高频盲区诊断** |
| **平台与安全** | 脚本后台静默群发、易发错或触发异常 | **默认纯净模式 0 风险**；可选 4 平台只读采集，仅 BOSS 支持**人工核验投递** |
| **面试进化闭环** | 投完即结束，缺乏版本锁定与短板跟进 | **多轮面试档案袋 + 实发简历绑定 + 过往短板定向追问指令** |
| **数据与成本** | 账号/简历需上传第三方服务端或按月订阅收费 | 数据与 Key **100% 留存本机**，自带模型 Key **单次调用约 ¥0.01** |

| 阶段模块 | 系统负责做什么 | 用户掌控什么 |
| --- | --- | --- |
| **1. 体验沙盒与候选人资料** | 提供隔离沙盒一键体验；解析导入简历、生成事实母版并 0-Token 估算 1–2 页篇幅 | 随时重置/退出沙盒；核对事实正文、设定固定/条件固定/三层停用记忆与全局默认皮肤 |
| **2. 岗位录入与采集** | 提供万能 JD 粘贴盒；可选连接器模式下执行分平台配额只读采集与预筛 | 决定运行模式、填写关键词与城市、随时暂停/继续与控额 |
| **3. 模型筛选与用量观测** | 输出四维客观评分、预筛淘汰分流、福利/底线原文依据与 JD 硬缺口清单；累计模型用量与缓存节省 | 勾选待筛岗位、自主设置推荐门槛与额外加分分值、0-Token 随时重算 |
| **4. 岗位看板与定制简历** | 生成防幻觉可溯源定制简历与自然口吻招呼语、4 套离线 ATS 皮肤与阶梯控页、BOSS 防错配核对 | 审阅/修改招呼语、切换皮肤或拖拽微调版面、**人工核验投递（非 BOSS 手工投递后标记已投递）** |
| **5. HR 回复监测（仅 BOSS）** | 按设定间隔只读扫描新回复、自动推进「沟通中」与高置信度明确拒信标记 | 决定是否开启自动监测、误标一键撤回、亲自与 HR 沟通约面 |
| **6. 复盘诊断中心** | 0-Token 聚合渠道/分数段转化漏斗、高分落选对比与高频 JD 硬缺口体检 | 识别简历定位盲区、调整投递策略或补强短板技能 |
| **7. 面试档案袋与模拟面试** | 沉淀多轮面试时间线并 0-Token 提取短板；锁定已投递版本简历与 JD 生成双份练习指令 | 录入笔记与复盘报告、推进 `可面试 → 已拿 Offer`、自由选择外部模型开展练习 |

</details>

---

## 工程架构、可验证指标与核心源码导览

| 工程维度 | 当前 `v1.0.0` 可验证状态 |
| --- | --- |
| **离线测试规模** | `1,000+` 项后端/前端离线单元测试（覆盖安全边界、迁移回滚、防幻觉校验、导出打包与脱敏门禁） |
| **跨平台 CI 矩阵** | GitHub Actions 覆盖 `Windows / macOS / Ubuntu` 三平台自动构建与检查 |
| **数据与状态机** | SQLite Schema **`v14`** 原子无损迁移（多平台字段、用量账本、JD 硬缺口、面试档案袋与不可变版本） |
| **浏览器连接运行时** | 自研 **Node 22+ 原生 WebSocket CDP 运行时**（断开不误关 Chrome，按平台严格隔离只读/发送权限） |
| **本地安全边界** | 仅监听 `127.0.0.1`，强制 `Host` / `Origin` / `X-Session-Token` 校验；API Key 在 Windows 通过 `icacls`、在 POSIX 通过 `0700`/`0600` 权限隔离为仅当前用户可读 |

**核心源码导览（可在仓库内按以下路径查阅审计）**：

- **防幻觉简历与离线控页导出**：`backend/materials/contract.py`（只选排不改写与母版证据校验）、`backend/materials/page_fit.py`（0-Token 温和阶梯控页防溢出）、`backend/materials/renderer.py`（4 套离线 ATS 主题渲染与 A4 PDF/PNG 导出）。
- **本地安全与密钥隔离**：`backend/local_security.py`（回环地址、`Host`/`Origin`/`X-Session-Token` 中间件）、`backend/settings/key_store.py`（本地 API Key 读取与跨平台权限封装）、`scripts/set_private_acl.ps1`（Windows `icacls` 私有 ACL 收紧）。
- **数据库状态机与隔离沙盒**：`backend/db.py`（SQLite Schema `v14` 建表与原子迁移）、`backend/sandbox/manager.py`（「林清远」独立体验沙盒生命周期管理）。
- **原生 WebSocket CDP 与权限隔离**：`backend/collection/connectors/native_cdp_runtime.mjs`（4 平台只读采集运行时）、`backend/sending/native_boss_cdp_runtime.mjs`（仅 BOSS 人工核验投递运行时）。
- **CI、发行打包与脱敏门禁**：`.github/workflows/ci.yml`（三平台 CI 流水线）、`scripts/build_release_zip.ps1`（三件套 ZIP 构建与校验）、`config/public_export_rules.json`（公开发布过滤与脱敏规则）。

<details>
<summary>展开查看：系统架构流程图与深层设计说明</summary>

```mermaid
flowchart LR
    UI["Vue 3 + TypeScript + Element Plus<br/>单端口控制台 (/overview /board /diagnostics /candidates /settings)"]
    API["FastAPI 本地服务 (127.0.0.1:8000+)<br/>LocalSecurityMiddleware + 会话 Token 校验"]
    DB[("SQLite v14 状态机<br/>多平台字段 / 用量账本 / 面试档案袋 / 不可变版本")]
    SBX[("隔离体验沙盒 DB<br/>「林清远」一键重置与清空")]
    AI["多厂商 LLM 适配层<br/>规则预筛 + 前缀缓存 + Schema 校验"]
    PDF["4 套离线 ATS 主题导出引擎<br/>Chrome/Edge PrintToPDF + pypdfium2 逐页预览"]
    COL["多平台只读采集适配层<br/>BOSS / 猎聘 / 51job / 智联（独立配额与暂停保护）"]
    SEND["人工核验投递与只读回复监测<br/>（仅限 BOSS直聘）"]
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

- **5 层静态→动态前缀缓存排序**：将固定规则与候选人母版置于提示词前缀，岗位 JD 与动态参数置于末尾，显著提升前缀缓存命中率并在总览页实时核算参考节省。
- **沙盒严格双库隔离**：进入「林清远」沙盒后所有读写切换至独立沙盒数据库，不触碰真实求职库、真实 API Key 或浏览器登录态；退出时一键清空临时沙盒数据。
- **零商业字体分发与无 Poppler 绿包**：`templates/resume_visual_master_v2.html` 仅按需调用系统本机字体；Windows 轻量免装绿包使用 `pypdfium2` 与系统自带 Edge/Chrome 完成 PDF/PNG 渲染，不含 GPL-2.0 Poppler 二进制。

</details>

---

## 安全红线、免责声明与开源许可

- **安全与合规红线**：优先级固定为 `账号安全 > 平台规则 > 求职效果 > 操作效率`，**同时坚守履历 100% 真实不编造**。本工具**不提供**自动绕过验证码/滑块、突破平台频率限制、自动无确认群发或伪造个人履历的功能。使用者应遵守目标招聘平台服务条款及相关法律法规，对账号操作与投递内容自行承担全部责任。
- **开源许可**：基于 [`LICENSE`](LICENSE) 中的 **PolyForm Noncommercial License 1.0.0** 开源——通俗来说：**个人求职完全免费、可自行查看和修改源码，非商业限制仅用于防止商业倒卖与套壳收费**。
- **字体与第三方声明**：仓库与 Release 包**不分发任何商业字体文件**，Windows 绿包不含 Poppler 二进制。详见：[环境说明](docs/environment.md) · [第三方声明](docs/third-party-notices.md)。

---

## 常见问题（FAQ）

<details>
<summary>1. Windows 用户一定要装 Python / Node.js / uv 吗？</summary>

不需要。首选下载 **`job-workbench-win64-portable.zip`** 轻量免装绿包，解压后直接双击 `启动工作台.bat` 即可运行，导出 PDF/PNG 直接复用系统自带 Microsoft Edge 或 Google Chrome。仅在使用源码精简包或 macOS 发行包时需要安装对应运行时。
</details>

<details>
<summary>2. 双击 <code>启动工作台.bat</code> 或 <code>启动工作台.command</code> 后提示缺少 <code>frontend/dist/index.html</code> 怎么办？</summary>

说明当前为未构建前端的纯源码目录。请先在源码目录构建前端产物（Windows 执行 `./scripts/run_project_node.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/runtime -Tool npm run build`，macOS/通用环境进入 `frontend/` 执行 `npm ci && npm run build`），或直接使用已包含 `frontend/dist` 的 Release 压缩包。
</details>

<details>
<summary>3. 本地 8000 端口被其他软件占用了怎么办？</summary>

无需手动改配置。`backend/server.py` 会自动从 `8000` 起依次探测可用回环端口（默认最多尝试 20 个端口），并在终端打印实际访问地址（例如 `http://127.0.0.1:8001`）同时自动打开浏览器。
</details>

<details>
<summary>4. 为什么只有 BOSS直聘支持人工核验投递和聊天监测？</summary>

出于账号安全与系统稳定性考量，**猎聘 / 前程无忧（51job）/ 智联招聘**严格保持**只读采集**定位，不接入发送与聊天监听状态机。在这些平台采集或通过万能 JD 粘贴盒录入的岗位，请复制定制材料后前往原平台人工投递，并在看板点击「标记已投递」接回跟进、诊断与面试档案闭环。
</details>

---

如果这个项目帮你省下了刷职位、改简历和防误投的精力，欢迎点一个 **Star** 支持迭代；遇到问题或有实用建议，欢迎提交 [Issue](https://github.com/mdnhpcc/job-workbench/issues) 反馈！
