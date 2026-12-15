# 第三方声明

本项目本身采用根目录 [`LICENSE`](../LICENSE) 中的 **PolyForm Noncommercial License 1.0.0** 许可协议（仅限非商业用途）。

本文件概述项目直接使用或随本地环境安装的主要第三方组件。完整解析版本与分发摘要以 `uv.lock`、`frontend/package-lock.json` 和 `config/environment-manifest.json` 为准；随包许可证文件保留在各自安装目录中。

| 组件 | 版本 | 许可证/声明 |
| --- | --- | --- |
| CPython | 3.13.15 | Python Software Foundation License |
| uv | 0.12.16 | Apache-2.0 OR MIT |
| FastAPI | 0.141.1 | MIT |
| Uvicorn | 0.53.0 | BSD-3-Clause |
| Playwright Python | 1.63.0 | Apache-2.0 |
| pdfminer.six | 20260107 | MIT |
| pypdfium2 | 5.15.2 | Apache-2.0 OR BSD-3-Clause（内含 PDFium BSD-3-Clause 二进制） |
| Pillow | 13.0.0 | MIT-CMU |
| pypdf | 7.3.0 | BSD-3-Clause（仅开发/测试依赖） |
| pytest | 9.1.1 | MIT |
| HTTPX | 0.28.1 | BSD-3-Clause |
| Node.js | 24.21.0 | MIT；发行包包含各依赖的第三方声明 |
| Vue | 3.5.43 | MIT |
| Vue Router | 4.6.4 | MIT |
| Element Plus | 2.14.5 | MIT |
| Vite | 7.3.6 | MIT |
| Vitest | 4.0.18 | MIT |
| TypeScript | 5.9.3 | Apache-2.0 |
| ESLint | 9.39.4 | MIT（仅开发与静态代码检查） |
| @eslint/js | 9.39.5 | MIT（仅开发与静态代码检查） |
| typescript-eslint | 8.74.0 | MIT（仅开发与静态代码检查） |
| eslint-plugin-vue | 10.13.0 | MIT（仅开发与静态代码检查） |
| globals | 17.15.0 | MIT（仅开发与静态代码检查） |
| Prettier | 3.10.2 | MIT（仅开发与格式检查） |
| eslint-config-prettier | 10.1.9 | MIT（仅开发与格式检查） |
| Chromium | 153.0.8010.12 / revision 1243 | BSD-style license；发行物包含第三方组件声明 |
| Poppler Windows build | 26.09.0 | Poppler 为 GPL-2.0-or-later；发行包内组件可能有各自许可证 |
| Noto Sans CJK SC | 2.004 | SIL Open Font License 1.1 |
| BossHunter（选择性参考） | commit `bdba43a879ff37e58075fa2767554a4a8529d007` | PolyForm Noncommercial License 1.0.0；仅本地非商业验证，本项目不就商业分发作许可保证 |

## 系统字体与便携运行时再分发说明

- **不分发商业字体**：[`templates/resume_visual_master_v2.html`](../templates/resume_visual_master_v2.html) 仅通过 CSS `local(...)` 按需调用用户 Windows 本机已安装的 `Microsoft YaHei` / `Arial` 系统字体，项目仓库与 Release 打包产物**不包含、也不再分发**任何商业 `.ttf` / `.ttc` 字体文件。
- **Noto Sans CJK SC（SIL Open Font License 1.1）**：若使用 `./scripts/build_release_zip.ps1 -IncludePortableRuntime` 打出含便携运行时的完整包，必须保留 `work/environment/fonts/LICENSE.txt`（SIL OFL 1.1 原文）及随附 `.otf` 字体文件，不得单独剥离版权声明。
- **Poppler Windows build（GPL-2.0-or-later）**：随便携运行时分发的 Poppler 二进制保留 `work/environment/poppler/poppler-26.09.0/share/poppler/` 下的 `COPYING` / `COPYING.GPL` / `README` 等全部许可证文件；对应上游源码仓库为 <https://poppler.freedesktop.org/> 与 Windows 构建发布源 <https://github.com/oschwartz10612/poppler-windows>。
- **Chromium（BSD-style）**：随便携运行时分发的 Chromium 二进制保留对应目录中的各第三方组件声明与许可证文件；默认轻量级源码 Release 包不包含 Chromium、Poppler 与字体二进制。

项目没有把这些名称或标志用于背书。再分发环境、浏览器、Poppler 或字体前，应同时保留对应发行物中的许可证和第三方声明。

BossHunter 的固定来源包括该 commit 的元数据、`LICENSE`、`pyproject.toml`、`src/bosshunter/collection/platforms/boss.py`，以及补齐任务二只读的 `src/bosshunter/collection/platforms/config.py` 中 20 项 `CITY_CODES` 直接依赖。已批准材料中没有实际 Required Notice 行；许可证正文里的 Yoyodyne 是格式示例。第三阶段选择性重写搜索参数归一化、列表/详情 DOM 抽取、安全信号和可中断等待；补齐任务二仅增补固定城市映射与本项目 Playwright CDP 适配，没有执行或分发上游代码，也没有带入 Patchright、Node 代理、发送能力、个人筛选规则或整套依赖。详情与 SHA-256 见 [第三阶段复用来源](stage3-reuse-provenance.md)。
