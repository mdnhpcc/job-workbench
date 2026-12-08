# 第五阶段复用来源

本阶段直接复用当前项目的资料事实/偏好/选择版本、岗位详情与共享准备、精筛只读上下文、本地安全中间件、运行根防护、锁定 Chromium/Poppler/Noto 和统一启动停止脚本。未新增依赖、模型 transport、持久化框架或第二套渲染环境。

用户批准的旧源码只按 `work/job-workbench-stage5-materials-20260919/sources/reuse-summary.md` 与 `source-hashes.json` 中的摘要核对指定函数。新实现借鉴了文本转义、安全文件名、A4/PDF/PNG 检查、FIFO 认领、重启中断和失败保留的行为边界。旧实现的主动删除 PNG、独立队列表、旧 profile SQL、个人 catalog、照片和正文均未迁入，也未执行旧代码。

材料表和版本语义按本项目 schema4 重写；产物使用请求/版本独立目录和只追加登记。默认正文 12.6px，比摘要中的旧 10.5px 最小检查更保守，不以自动缩字换取页数通过。
