# 补齐任务五：正式适配器

运行器仍要求项目内 `JOB_WORKBENCH_TASK_ROOT` 和 `JOB_WORKBENCH_RUNTIME_ROOT`。适配器模式由进程启动时的 `JOB_WORKBENCH_ADAPTER_MODE` 选择，取值仅为 `disabled`、`fixture`、`production`，缺省为 `disabled`。无效值使启动失败。`fixture` 执行虚构模型和聊天页面，供离线验证；`production` 使精筛、材料调用固定 DeepSeek JSON 接口，发送连接显式设置的 `JOB_WORKBENCH_BOSS_CDP_URL` 本地 Chrome。Key 缺失或 CDP 地址缺失时，相关操作明确失败，不回退夹具。

Key 通过本地设置保存为私有文件；状态接口只显示末四位与“已保存，未验证”。保存和状态读取均不调用模型。模型适配器只在用户发起精筛、材料生成或招呼语重生成时从 KeyStore 进程内读取 Key。请求固定使用 `https://api.deepseek.com/chat/completions`、`deepseek-flash`、JSON 输出、thinking enabled、reasoning effort low、`max_tokens=24000`、120 秒超时、零自动重试。review 与 material 沿用各自冻结的 prompt、校验与一次纠错流程。连接、超时、HTTP 鉴权、余额、限流、非 `stop`、空结果和坏 JSON 均返回稳定错误码；不会把响应体或完整 Key 放入 API 错误。

正式发送仍通过现有审核入口冻结岗位、简历版本、招呼语和页图；用户明确确认后才执行逐步发送。BOSS 连接器只接受 loopback HTTP CDP，打开并关闭自己创建的页面；保留原浏览器与原有页面。目标不匹配、输入回读失败和按钮不可用时在发送前失败。点击或上传后若无法核实结果，进入任务四的 `needs_review`；验证码、登录、频控、账号异常进入安全暂停，不绕过验证。逐页 PNG 和文字沿用原发送步骤与人工续发。`production` 需要已配置 Key 与 CDP 地址，但配置存在不等于真实平台验证已通过。

schema 7 只重建 `review_batches`、`material_requests`、`greeting_versions` 的 CHECK，分别允许 `production`、`production`、`model`；最终表集合与 schema 6 相同。迁移前保留 schema 6 备份，在事务内复制全部行、恢复索引、检查外键，失败回滚。已存在的本地正式数据库未在本任务中读取或迁移；验证仅使用任务隔离的虚构数据库。

本任务未访问真实 BOSS、真实模型或账号，也未发送消息。BOSS 页面结构的真实适配性仍需用户后续单独授权后验证。
