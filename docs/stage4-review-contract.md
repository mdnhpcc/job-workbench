# 第四阶段精筛与只读看板契约

第四阶段仅验证虚构 fixture 岗位的程序契约。前端、配置接口和批次接口都明确显示“本地模拟精筛／真实模型未验证”。即使本地已经保存 API Key，真实 reviewer 也不会被注册；非 `fixture-` 稳定编号或公司未标明“虚构”的岗位会在冻结批次前拒绝。

## 冻结输入与提示词

- system prompt 完整保存在 `backend/reviews/prompts.py`，版本为 `job-fit-review-system-v1`，不读取或移植旧项目 prompt。
- 输入版本为 `job-fit-review-input-v1`。程序先构造完整对象，再用标准 JSON 序列化器一次序列化并放入固定 `<review_input>` 标签；JD、事实中的标签、引号、换行和伪 system 文本始终是 JSON 数据。
- 项目和工作经历的父项、上下文与所有子项都进入精筛输入；不读取简历选材来删减事实。
- 底线 ID 为 `bottom-line:<冻结偏好版本>:<三位序号>`，只来自冻结 `hard_limits` 的顺序，不按关键词推断底线。
- `review_items` 冻结 job、detail、preparation、fact、preference、起始 policy、prompt/schema/validator 版本、规范输入和 SHA-256。每次 reviewer 调用前逐字段校验 reviewer contract、prompt SHA-256、输入/输出 schema、validator 版本以及冻结版本与缓存；任一漂移都在 reviewer 调用次数为 0 时失败，当前资料后来改变不会替换历史输入。
- 唯一一次纠错把稳定错误码与旧响应组成对象并再次只做一次 JSON 序列化。连接、超时、认证、余额、限流、安全停止以及首次空白响应不进入格式纠错；纠错响应为空白时明确失败并停止。

## 输出、聚合与政策

输出版本固定为 `job-fit-review-v1`。五维上限依次为 40、25、15、10、10；Python `bool` 不作为整数，明确十进制整数字符串可规范化。程序只在五维均合法后求基础分，忽略模型附加总分。底线输入 ID 必须恰好各出现一次，状态只能是 `hit`、`clear`、`unknown`，`unknown` 是合法结果。

福利证据只读取冻结 JD，不读取候选事实。福利整体或子项缺失、枚举无效、依据明确写明“未说明／无法确定”、JD 同时包含明确冲突、明确否定被当作正向支持，或“非单休”被用来支持双休时，该项降为 `unknown` 且调整为 0，不消耗纠错机会。“不提供五险一金”也不能反推仅五险或无社保；明确的双重否定不会因简单子串匹配被误杀。底线 `hit`/`clear` 与明确未知依据构成输出契约矛盾，进入唯一一次纠错。校验仅覆盖这些明确字面矛盾和声称引用的短句是否存在，不做宽泛关键词语义评分。

默认政策为门槛 75、单休 -20、双休 0、大小周 0、五险一金 0。政策保存使用 expected-version 冲突检查并追加不可变版本。最终分等于基础分加福利调整，不截断；任一底线 `hit` 优先排除。历史详情按成功完成时冻结的 policy 复现，当前看板按最新 policy 纯本地重算，不新建 review 行，也不调用 reviewer。

## 批次、历史与看板

批次最多 50 个岗位，并发为 `min(实际数, 5)`。单例 service 负责后台线程和受控线程池；页面关闭不停止。worker 在原并发槽内完成首次调用和最多一次纠错，fake 等待时不持有 SQLite 写事务。确定性停止类错误被观察后立即发布批次停止信号，不再补派；已经完成的成功保留。进程重启把遗留 running 批次标记为 interrupted，不自动恢复。

失败行和成功行追加共存。失败重筛不覆盖旧成功。精筛页默认仍只列最新未筛岗位；用户可显式勾选“包含已成功岗位”后选择旧成功岗位重筛。候选搜索的结果、错误、loading 与 selection 裁剪只由最新请求更新。历史记录服务端分页，并可打开单条冻结输入、完成时政策与历史投影详情；历史分页与详情分别使用独立请求代次，旧 success/error/finally 不覆盖最新选择，关闭详情会立即作废尚未返回的请求。

只读看板仅包含 active 岗位、最新成功有效 review、无底线 `hit`、按当前政策达到门槛的岗位；最近失败在旧成功旁显示。默认按最终分降序并以最近精筛时间打破同分，另支持最近精筛排序、岗位编号／公司／标题搜索和服务端分页。第四阶段没有隐藏、恢复、跟进、批量定制或发送按钮。

## 数据与外部边界

schema 3 从 schema 2 只增加 `review_batches`、`review_items`、`scoring_policy_versions`。迁移先创建 schema 2 可读备份，再以短事务提交；失败回滚原库。测试只创建第四阶段任务根内的虚构 SQLite。

旧 `backend/deepseek_model_reviewer.py` 的限定只读摘要记录在本任务 `sources/legacy-reviewer-summary.json`。旧类把 model 作为必传参数；实际部署模型名没有被核实。旧构造器的 `https://api.deepseek.com`、120 秒、thinking enabled、reasoning high、12000 tokens 只是类默认值，不构成本项目部署配置。本阶段网络读写、真实模型请求、真实平台请求、Key 读取和发送均为 0。
