# 7A 最终本地验收

任务：`job-workbench-stage7a-local-delivery-20261020`；日期：2026-10-20。生成者完成 A1–A8 的本地证据，最终接受仍由独立评估和规划者决定。没有修改产品业务、依赖或原环境清单。

## 当前结果与计数

- 后端原集合为 295 项：首轮 **252 passed / 42 failed / 1 skipped**；只复跑原 XML 中的 42 个失败 node_id 后 **42 passed**。最终覆盖 **294 passed / 1 skipped**，包含 Harness、阶段 1–6、completion 1–5 和 7 项新增迁移链用例；未将重跑次数累计为新用例。
- 前端 **26 passed / 10 个文件**，typecheck 与 build 均 exit 0。
- 新交付验收共 **9 个独立用例**：A4 浏览器 1、A5 实进程重启 3、A6 材料保护 5，最终均有通过证据。A6 复用首次通过，A5 复用 browserfix1 通过，A4 以 browserfix3 为最终证据。
- 唯一 skip 是既有 Ctrl+C 用例需要交互 Windows 控制台；本次为非交互执行。未把该项声明为当前通过。既有 `test_browser.py` 按执行卡整文件不收集，由新串行流程替代；阶段 1 实际渲染/菜单与 completion 2/5 局部本地 CDP 测试仍实际运行。

下表的日志和证据路径均相对于 [本任务目录](../work/job-workbench-stage7a-local-delivery-20261020/)。每条外部命令的 `.command.json` 保存精确参数、工作目录、时长、退出码及 stdout/stderr 路径。

| 要求 | 实现/检查位置 | 当前证据与结果 | 验证边界 |
| --- | --- | --- | --- |
| A1 离线独立重建 | `scripts/verify_stage7a.ps1`；`rebuild/` | `logs/offline-uv-sync.*`、`logs/offline-npm-ci.*` 均 exit 0；npm 离线安装 94 包；`logs/rebuilt-environment-resume-testfix1.*` exit 0；`evidence/rebuilt-launcher.json` | 工具从原受控目录复制，依赖从本地缓存按原锁重建；未重新下载或独立验证上游发行包。 |
| A2 当前回归 | 六份旧测试仅修路由/schema 终点和隔离路径；聚合入口 | `evidence/pytest.xml`、`evidence/pytest-testfix1.xml` 与对应 `logs/full-pytest*`；`logs/frontend-{test,typecheck,build}-testfix1.*`，结果见上方计数 | 复用未变输入的 252 个首轮通过项；不是一次全绿的全量首跑。构建保留已有大 chunk 提示，未扩围优化。 |
| A3 schema 1–7 | `tests/stage7a/test_migrations.py` 与原各阶段迁移失败用例 | 全量日志中 7 个起始 schema 参数均通过；逐阶段备份可读、旧三表行保留、20 张业务表、外键拒删/检查通过；原注入失败回滚用例通过 | 全部合成 SQLite；没有读取或升级正式数据库。 |
| A4 串行端到端 | `tests/stage7a/test_delivery_workflow.py::test_serial_browser_delivery` | `logs/delivery-pytest-browserfix3.*`：1 passed，39.56s，exit 0；`evidence/delivery-browserfix3.xml`；`evidence/browserfix3/delivery-browser.json` 及导入/审批/跟进截图 | 实际 UI 双确认导入、设置虚构 Key 后删除、精筛、材料页图、审批编辑和图文模拟发送、七状态与隐藏恢复、两次剪贴板精确比较。完整合成事实/偏好及 fixture 采集通过页面 loopback API 准备；没有用 API 替代状态下拉操作。 |
| A5 重启安全 | 同文件 3 个 restart 参数 | `logs/delivery-pytest-browserfix1.*` 中 3 passed；`evidence/browserfix1/restart-{pending,running,critical}.json` 及各次 start/stop stdout、exit JSON | 先停止归属进程，再在合成库种入遗留状态并实际启动。材料 pending/running 转 interrupted；普通发送转 interrupted，critical 转 needs_review；尝试数与材料版本数不增。不是强杀真实发送中进程的验证。 |
| A6 历史/失败/清理 | 同文件 5 个 retention 参数；原 completion3、stage5、stage6b 用例 | `logs/delivery-pytest-testfix1.*` 中 5 passed；原历史预览、清理失败重试、实际 Windows junction、部分成功用例最终通过 | sent/pending/running/interrupted/needs_review 引用保留，最新版及失败后的旧成功保留，未引用旧文件删除；定向保护用合成产物，真实渲染另由 A2/A4 覆盖。 |
| A7 生命周期 | `tests/stage1/test_lifecycle.py`、菜单测试、原 stage2 runtime 测试及统一启停入口 | 正常启动/健康/实例标识、重复停止、自有占用端口保留、BackendExit/FrontendExit/HealthTimeout 回收均通过；`logs/final-stop-browserfix3.*` exit 0；`evidence/final-input-audit.json` 无 8000/5173 监听 | 仅归属实例/测试自建 listener；交互 Ctrl+C 当前未验证。各次启动/重启实例标识留在对应 stdout。 |
| A8 输入与交付记录 | 本报告、源/环境快照和命令结果 | `evidence/final-input-audit.json`：18 个保护输入摘要前后相同，204 个复制源码摘要匹配，副本清单仅 launcher hash 不同；原 Python/npm 前后闭包均 exit 0 | 不声称给整个原 node_modules 做逐文件哈希；以工具/锁/安装记录摘要、目录元数据、只读安装闭包及操作范围证明原环境未改。 |

## 原始失败与修正

所有原失败均保留，没有删除旧运行库、日志或通过排除失败获得通过。

1. 初始完整环境逐文件摘要耗时过高，由规划者要求中断；`logs/initial-snapshot-interrupted.log` 记录阶段与归属会话。尚未复制/安装/启动服务。改用有界工具/锁摘要与安装闭包后继续。
2. 新 uv venv launcher 与原已装 launcher 的 SHA 不同，第一次 `rebuilt-environment` exit 2。核对复制的 base CPython、uv/Node/Chromium、四份锁、`pyvenv.cfg` 和离线 `uv --check` 后，仅登记副本清单的 `python.venv_executable_sha256`。原清单 SHA 为 `22d8a9bf5bb46100c3cc32beee9629d9fdbede4b2316964e15dfdd8ecafe32d9`，副本 launcher SHA 为 `6975311631e93d9e28c5c209b4869b66d9283853211fea5acc4eef2b8b018eb9`。最终入口已包含同一登记流程。
3. 后端首轮 42 失败：34 个材料/面试夹具受 Windows 嵌套路径长度影响，1 个旧 CDP 夹具缺父目录，7 个来自新路由枚举/任务路径错误。测试根缩短为 `rebuild/work/v`，预建副本夹具目录，路由从当前 OpenAPI 展开检查，runtime 归入 `tests/`。原 42 项精确复跑全通过；无业务代码修改。
4. `delivery.xml` 最初 4 failed / 5 passed：测试在异步刷新后过早编辑，保存了旧文字，且 A5 尚无发送夹具。去掉多余刷新并严格验证实际编辑 POST/返回版本。browserfix1 完成真实图文发送及 A5，但全局“沟通中”选项重复匹配；browserfix2 点击内部输入受 placeholder/固定栏遮挡。最终点击真实外层控件、滚动到中央，并用各自 `aria-controls` 限定选项后，browserfix3 完整通过。没有 force click、改 DOM 值或替代 UI 的状态写 API。
5. 最终复制摘要初次审计误纳入本来不复制的 23 个既有 `__pycache__` 文件；记录于 `evidence/final-audit-initial-note.txt`。按复制时相同排除规则核对后，204 个源码零差异；未改源码或重跑测试。

## 输入、产物及停止状态

输入版本：uv 0.12.16、CPython 3.13.15、Node/npm 24.21.0/11.19.0、Playwright 1.63.0 / Chromium 1243、Poppler 26.09.0、Noto CJK 2.004。原 `pyproject.toml`、`uv.lock`、前端两份 package 文件和 `.python-version` 未变。独立 venv/node_modules 从原缓存离线生成；原 venv/node_modules 未安装、重命名或删除。破坏性 npm 漂移测试只操作重建副本且已恢复。

所有新运行产物位于本任务根：`logs/`、`evidence/`、`temp/`、`node-runner/`、`rebuild/` 和最终 `results/`。`rebuild/` 内只复制源码/文档/模板及六类受控工具，没有复制 `.git`、历史 work、正式 runtime-data 或原 node_modules；其 `work/`、独立 venv、前端 node_modules/dist 均保留。没有清理原目录或历史证据。

最终浏览器记录 6714 次本地请求、0 个外部请求、0 个页面错误；实际页图和文字各成功一次。两份剪贴板文本逐字比较成功，摘要记录在最终 browser JSON。真实资料、Key、模型、账号、招聘平台、正式数据库、真实消息、外网下载/API 访问均为 0；正式适配器仅复用当前本地 Mock/CDP 测试。

最终归属服务已停止，8000/5173 无监听。Git 基线 `main/ad96752dc9edfd1c3e4e078c2c36e662c05daf2f`；本任务六份授权测试修改与五份新入口/测试/报告文件未提交，未执行 Git 写入。模式为 `ask_after_pass`，不开始 7B/7C。

最终入口 SHA-256：`2d31cc4034f6e3dcd7e140f515995583be0549d5ac860870dd918af0b50e7f50`。首次重建入口为 `./scripts/verify_stage7a.ps1`；已有证据时拒绝覆盖，续跑开关只对应本报告记录的精确阶段，不重建已通过的依赖。
