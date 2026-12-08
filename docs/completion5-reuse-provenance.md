# 补齐任务五：复用来源与核对边界

任务包冻结的旧项目来源 SHA-256 如下；本轮没有重新读取旧项目，也没有复制旧项目文件：

| 文件 | 任务包固定 SHA-256 |
| --- | --- |
| `deepseek_model_reviewer.py` | `24f2ef5c53da5f17afed77d8cfb5fa95482fba9c460837f86cd158844dfbee6b` |
| `tailored_resume_queue.py` | `62186efef4160d330f02d0017a5d3a69d4bba70cda700c0ad8da12619b657373` |
| `formal_model_review.json` | `e0395366b468bc1c14dc38de94d1764efc4ebd693fffc9b6668153fb205756fc` |
| `formal_review_runtime_profiles.json` | `fefbd8524c2481dbe56ea224822a608de6ca0fcba97db8f774b4b9df62baa867` |

允许的一次只读 GET 指向 BossHunter 固定提交 `bdba43a879ff37e58075fa2767554a4a8529d007` 的 `src/bosshunter/executor/sender.py`；本机请求因认证失败，未得到源字节，因此无法核对任务包给出的 57337 bytes / SHA-256 `060db5e5dae1f9d0197542b21da57f38e0c2cd0b48a21bafe65564eb53ae4dce`。本轮没有重试或改用其他 URL，也没有将该来源代码纳入项目。

实现基于项目已有的 `backend/collection/connectors/chrome.py`、`backend/sending/connector.py` 与任务包冻结的行为边界重新编写。页面定位与回读通过项目内虚构页面测试；真实 BOSS 页面选择器和发送确认仍未核验。
