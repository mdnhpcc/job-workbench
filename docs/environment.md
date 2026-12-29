# 本地开发、构建与跨平台环境说明（`v1.0.0`）

本文档说明「求职工作台（Job Workbench `v1.0.0`）」的运行时要求、本地开发与离线测试命令、简历渲染链路、发行包构建方式以及本地安全边界。

---

## 1. 运行时与锁定输入

| 组件 | 版本要求 / 锁定文件 | 说明 |
| --- | --- | --- |
| **Python** | `3.11 – 3.14`（`pyproject.toml` 声明 `>=3.11,<3.15`） | 锁定依赖见 `uv.lock`；Windows 受控环境位于项目内 `work/environment/` |
| **uv** | 推荐（可选，无 `uv` 时启动器可回退系统 Python） | 依赖同步使用 `uv sync --frozen`，官方源受阻时启动器自动尝试清华镜像源 |
| **Node.js / npm** | **Node.js 22+** | 前端依赖锁定见 `frontend/package-lock.json`；浏览器连接采用自研 Node 22+ 原生 WebSocket CDP 运行时 |
| **SQLite** | 标准库 `sqlite3`（Schema **`v14`**） | 支持旧版数据库（如 `v12`）启动时自动、原子、无损升级 |
| **浏览器渲染** | 系统自带 **Microsoft Edge** 或 **Google Chrome** | 简历导出使用 Chrome/Edge PrintToPDF；可选连接器模式需本机安装 Google Chrome |
| **逐页预览** | `pypdfium2` | 直接在 Python 进程内将 PDF 渲染为高清逐页 PNG（Windows 轻量免装绿包不含 Poppler 二进制） |
| **字体策略** | 系统本机字体（如 Microsoft YaHei / PingFang SC） | 仓库与发行包**不分发任何商业字体文件**；详细第三方组件声明见 [第三方声明](third-party-notices.md) |

---

## 2. 受控环境核验（Windows 开发仓）

在开发仓库中，Python/Node 依赖与锁校验清单记录在 `config/environment-manifest.json`。运行器在启动前会核验锁文件与工具摘要；若发生缺失或漂移会立即失败退出，不会静默修改环境。

```powershell
# 核验项目内受控环境与锁摘要
./scripts/verify_environment.ps1
```

常见稳定错误码：`ENV_NOT_READY`、`LOCK_DRIFT`、`PATH_BOUNDARY`、`PORT_IN_USE`、`START_TIMEOUT`、`STOP_INCOMPLETE`。

---

## 3. 启动方式

### 单端口桌面模式（正式模式 `production`）

服务端默认监听 `127.0.0.1:8000`（被占用时自动顺延探测最多 20 个端口），同时托管 API 与构建后的前端静态产物 `frontend/dist/index.html`：

- **Windows**：双击根目录 `启动工作台.bat`，或执行 `./scripts/launch_workbench.ps1`（Windows PowerShell 5.1 / PowerShell 7 均兼容）。
- **macOS**：双击根目录 `启动工作台.command`，或执行 `bash scripts/launch_workbench.sh`（官方 PyPI 源受阻时自动切换清华镜像源）。

### 双端口开发热更新模式（前后端分离调试）

```powershell
# 启动后端（8000）与前端 Vite 开发服务器（5173）
./scripts/start_project.ps1 -TaskRoot ./work/local-workbench -RuntimeRoot ./work/local-workbench/tests/runtime

# 停止该实例并清理关联进程
./scripts/stop_project.ps1 -TaskRoot ./work/local-workbench
```

> 使用 `fixture` 离线夹具模式调试时，可在启动前设置 `$env:JOB_WORKBENCH_ADAPTER_MODE='fixture'`（不会连接真实招聘网站或真实模型接口）。

---

## 4. 离线测试与前端校验

在 Windows 受控开发环境中，统一通过项目运行器执行 Python 与 npm 命令（不要绕过运行器使用裸 `python`、`pytest` 或 `.venv`）：

```powershell
# 后端快速离线单元测试
./scripts/run_project_python.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -m pytest -m "not slow" -q tests

# 前端检查、单测与生产构建（生成 frontend/dist）
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run lint
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run typecheck
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run test
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run build
```

在 macOS / Linux 或通用开发环境下，可直接执行：

```bash
uv sync --frozen
uv run pytest -m "not slow" -q tests
(cd frontend && npm ci && npm run lint && npm run typecheck && npm run test && npm run build)
```

GitHub Actions 流水线（`.github/workflows/ci.yml`）覆盖 `windows-latest`、`macos-latest` 与 `ubuntu-latest` 三平台自动校验。

---

## 5. 三件套 Release 发行包构建

打包脚本 `scripts/build_release_zip.ps1` 会先执行脱敏规则校验（规则见 `config/public_export_rules.json`），剔除内部开发文件、`work/`、`.git/`、`outputs/` 与缓存产物，并清理 `README.md` 末尾的 `release-strip` 区块。构建前需确保已生成 `frontend/dist`。

```powershell
# 1. Windows 轻量免装绿包（内置裁剪 Python 3.13 + Node.js 24，不含 Poppler 二进制）
$env:JOB_WORKBENCH_OFFLINE_ONLY='1'
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build_release_zip.ps1 -TargetPlatform windows -IncludeLightweightPortable -OutputPath outputs/releases/job-workbench-win64-portable.zip

# 2. Windows 源码精简包（需本机 Python 3.11-3.14 / uv 与 Node.js 22+）
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build_release_zip.ps1 -TargetPlatform windows -OutputPath outputs/releases/job-workbench-win64-release.zip

# 3. macOS 发行包（需本机 Python 3.11-3.14 / uv 与 Node.js 22+）
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build_release_zip.ps1 -TargetPlatform macos -OutputPath outputs/releases/job-workbench-macos-release.zip
```

---

## 6. 简历导出与本地安全边界

- **简历 PDF/PNG 导出**：4 套离线 ATS 主题皮肤通过 HTML 模板与 CSS 渲染，调用本机 Edge/Chrome 的 PrintToPDF 生成 A4 PDF，并通过 `pypdfium2` 输出逐页预览 PNG；渲染过程中阻断外部请求，不依赖外网字体或商业字体文件。
- **回环访问控制**：`backend/local_security.py` 强制服务仅监听 `127.0.0.1`，并对 `Host`、`Origin` 及会话令牌 `X-Session-Token` 进行校验。
- **密钥权限隔离**：本地模型 API Key 仅保存在本机 `work/` 私有目录中；Windows 通过 `scripts/set_private_acl.ps1`（`icacls`）限制为仅当前用户访问，macOS/POSIX 通过目录 `0700` 与密钥文件 `0600` 权限隔离。
- **沙盒数据隔离**：「林清远」一键体验沙盒使用独立数据库文件，退出时一键清空，不触碰真实岗位库、API Key 或浏览器登录态。
- **时间与时区**：Windows 不强制依赖系统 IANA `tzdata`，业务自然日（上海时区）使用标准库固定 UTC+8 计算。
- **专用 Chrome CDP（可选连接器模式）**：仅允许连接 `http://127.0.0.1:<端口>` 或 `http://localhost:<端口>`，使用独立隔离的浏览器 profile 目录，断开连接时不会误关用户正在使用的 Chrome 窗口；仅 BOSS直聘支持人工核验投递与只读回复监测，猎聘 / 前程无忧（51job）/ 智联招聘严格保持只读采集。
