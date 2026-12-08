# 本地环境

第一阶段环境全部位于项目内 `work/environment/`，锁定输入为根目录 `pyproject.toml`、`uv.lock`、`.python-version` 以及 `frontend/package.json`、`frontend/package-lock.json`。`config/environment-manifest.json` 记录锁文件、解释器、浏览器、Poppler 和字体的 SHA-256。运行器发现文件缺失或摘要漂移时直接失败，不自动安装或修复。

## 固定版本

| 组件 | 版本 |
| --- | --- |
| uv | 0.12.16 |
| CPython | 3.13.15 |
| SQLite | 3.53.1 |
| Node.js / npm | 24.21.0 / 11.19.0 |
| Playwright / Chromium | 1.63.0 / revision 1243（153.0.8010.12） |
| Poppler | 26.09.0 |
| Noto Sans CJK SC | 2.004 |

CPython 的具体构建来自 `python-build-standalone` release `20260901`：`cpython-3.13.15+20260901-x86_64-pc-windows-msvc-install_only_stripped.tar.gz`，官方 release API 记录大小为 21,936,514 bytes、SHA-256 为 `63d263ab0162f34a241a56dc5b283c22d6e131f5516117e6a921350c69ba7d4f`。主环境和 `rebuild-001` 都已核对 `BUILD=20260901`，且 `python.exe`、`python3.dll`、`python313.dll` 的摘要逐项一致。

历史安装先由 uv 完成，精确资产元数据是在安装后才固定，uv 也未保留原始压缩包；因此不能把已装二进制一致性表述为“安装前已校验官方归档”。用户随后批准了这一个固定归档的只读下载与比对：本地文件为 21,936,514 bytes，实算 SHA-256 与固定值一致；3303 个成员经路径与链接检查后安全解包，归档中的 `python.exe`、`python3.dll`、`python313.dll` 与主环境、`rebuild-001` 逐字节一致。`install_only_stripped` 归档本身不含 `BUILD` 或 `PYTHON.json`，所以不能伪称直接比较了归档内的构建标记；两套已装环境的 `BUILD=20260901` 与固定 release 标签一致。本次只校验，没有安装或替换 Python。

## 安装与核验

安装脚本只接受项目内或显式传入的资产目录。npm 始终使用绝对 `frontend` 前缀、固定工作目录以及项目内空 user/global 配置；uv 禁用用户配置和自动 Python 下载。

```powershell
./scripts/bootstrap_environment.ps1 -AssetDirectory ./work/cache/uv/assets
./scripts/verify_environment.ps1
```

日常运行与验证使用：

```powershell
# 单端口桌面模式启动（或直接双击根目录 启动工作台.bat）
./scripts/launch_workbench.ps1

# 离线后端与前端测试（通过受控运行器）
./scripts/run_project_python.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -m pytest -m "not slow" -q tests
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run lint
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run typecheck
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run test
./scripts/run_project_node.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime -Tool npm run build

# 前后端双端口开发启动与停止
./scripts/start_project.ps1 -TaskRoot ./work/harness-ag -RuntimeRoot ./work/harness-ag/runtime/dev
./scripts/stop_project.ps1 -TaskRoot ./work/harness-ag
```

默认前台启动会处理真实 Windows `CTRL_C_EVENT`，随后通过既有停止入口清理本实例的后端和前端；其他控制事件不由该处理器吞掉。

Windows 受控 Python 不依赖 IANA `tzdata`，上海自然日由标准库固定 UTC+8 时区表示，并通过可注入时钟验证午夜切换。PDF 渲染使用锁定 Chromium，逐页 PNG 使用锁定 Poppler，正文与测算复用锁定 Noto Sans CJK SC；相关测试与静态检查不会安装依赖或访问外网。

环境核验会检查输入与工具摘要、Python/SQLite/Node/npm/Playwright 版本、uv 锁闭包和 npm 安装树。稳定错误类别为 `ENV_NOT_READY`、`LOCK_DRIFT`、`PATH_BOUNDARY`、`PORT_IN_USE`、`START_TIMEOUT` 和 `STOP_INCOMPLETE`。

下载资产及其实际 SHA-256 记录在环境清单中。当前资产来自 uv、Node.js、Playwright Chromium、oschwartz10612 Poppler Windows build 和 Noto CJK Fonts 的公开发布物；清单只声明已记录下载摘要，未声明验证了上游签名。

历史命令没有记录精确传输字节数。`work/job-workbench-stage1-foundation-20260919-resume3/evidence/r2/download-accounting.json` 使用两套完整 uv/npm 缓存占用、两次 Playwright 日志中的 311.6 MiB 浏览器链以及额外 512 MiB 未计量余量，得到先前保守上界 2,045,481,038 bytes。`evidence/r3/download-accounting.json` 再加入本次实际收到的 21,936,514-byte CPython 归档，累计保守上界为 2,067,417,552 bytes，仍低于 3 GiB 限额；这个数字是保守账，不是历史传输的精确计量。

本阶段只允许 loopback 服务和本地虚构 fixture。浏览器渲染会阻断外部请求与 Service Worker，不需要真实数据、账号或网络服务。第三阶段静态 BOSS DOM 使用 Playwright `route.fulfill` 提供受控响应；没有持久浏览器 profile、任意 CDP 或真实平台导航。

前六阶段补齐任务二新增显式本地 Chrome 连接选项。CDP 地址只接受 `http://127.0.0.1:<端口>` 或 `http://localhost:<端口>`；连接器复用 Playwright，在现有浏览器上下文创建自己的新标签页，关闭时仅关闭该页并断开连接。浏览器验证使用本项目 `work/` 内临时 profile 和本地页面，受控 Chromium 测试启动参数含 `--no-sandbox`，不代表日常 Chrome 的启动方式；本轮没有访问真实 BOSS、读取 profile 文件或导出 Cookie。夹具模式仍为默认，真实平台兼容性未验证。

第二阶段的文字型 PDF 导入使用清单中固定的 `pdftotext.exe`，其 SHA-256 为 `eedb0417a5a70eae7901151cb1a8902d7890187c4bd0535ca54e2c3924584db5`。扫描 PDF 不做 OCR，会明确提示改用文字型文件或手工编辑。

Python 和 Node 运行器接受显式 `TaskRoot` / `RuntimeRoot`，先验证路径位于项目与任务允许根且不存在重解析点，再创建临时文件。第二阶段验证数据只写入 `work/job-workbench-stage2-candidate-config-20260919/tests/`；正式数据库和 secrets 路径不会被验证命令静默使用。

第三阶段 SQLite schema 版本为 2：原三张资料版本表保持不变，只新增八张采集与准备表。测试中的 v1→v2 迁移先在第三阶段任务目录生成可读备份，再用短事务应用 DDL；注入失败会回滚原库。此离线测试不构成正式 `work/runtime-data` 升级授权。

第四阶段 SQLite schema 版本为 3：保留 schema 2 的十一张表与数据，只增加 `review_batches`、`review_items`、`scoring_policy_versions`。v2→v3 测试先在第四阶段任务目录创建可读 schema 2 备份，再以短事务迁移；注入失败保持原 v2 数据。fake reviewer 等待期间不持有 SQLite 写事务。本阶段没有网络模型传输、Key 读取或正式库迁移。

第五阶段 SQLite schema 版本为 4：保留 schema 3 的十四张表与数据，只增加 `material_requests`、`resume_versions`、`greeting_versions`。v3→v4 先创建可读 schema 3 备份；注入失败保持原库。模型模拟与渲染等待期间不持写事务，成功版本只在短事务中追加发布。超出两页的 PDF 保留为诊断产物但不会登记为有效简历。
