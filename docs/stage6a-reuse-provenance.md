# 第六阶段 6A 选择性复用来源

本阶段只读以下四个精确来源；源字节未复制进业务源码。

| 来源 | 固定 SHA-256 | 借鉴范围 |
| --- | --- | --- |
| 旧项目 `backend/tailored_resume_queue.py` | `62186efef4160d330f02d0017a5d3a69d4bba70cda700c0ad8da12619b657373` | 跟进状态与队列分页概念 |
| 旧项目 `frontend/src/views/JobBoardView.vue` | `85dce88008b538ca0556e860e960bff8c66ecc77e92ce28a826236e2c26d4885` | 看板状态入口 |
| 旧项目 `frontend/src/components/JobCard.vue` | `ec648b41f92729ae7abf6017c45c479f6493e5eb3312fa7765e299cc132e96ca` | 单岗操作布局 |
| BossHunter 固定 `bdba43a879ff37e58075fa2767554a4a8529d007` 的 `src/bosshunter/executor/sender.py` | `060db5e5dae1f9d0197542b21da57f38e0c2cd0b48a21bafe65564eb53ae4dce`，57337 bytes | 聊天目标、消息宽松匹配、延迟确认与会话列表兜底 |

BossHunter 许可为 PolyForm Noncommercial 1.0.0；固定 commit 与许可依据见 [第三阶段来源说明](stage3-reuse-provenance.md)。本项目实现独立的本地夹具连接器，没有复制其后台提交、平台预设招呼语自动确认、数据库或调度器。旧项目仅作为语义参考，没有执行或导入。

原始 BossHunter 单文件与哈希收据位于本任务忽略目录 `work/job-workbench-stage6a-send-followup-20260926/sources/`。首次沙箱 HTTPS 尝试 TLS 失败，随后同固定 URL 的审批式只读 GET 成功；未访问真实招聘平台。
