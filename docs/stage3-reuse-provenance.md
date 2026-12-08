# 第三阶段复用来源

第三阶段只在本地虚构页面验证采集准备，不访问真实招聘平台。上游与旧源码均为选择性语义参考，不导入或执行原模块。

## BossHunter 固定上游

- 仓库：`shengjidaguai-china/BossHunter`
- 固定 commit：`bdba43a879ff37e58075fa2767554a4a8529d007`
- 许可：[PolyForm Noncommercial License 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0/)
- `LICENSE`：4563 bytes，SHA-256 `ffcca38841adb694b6f380647e15f17c446a4d1656fed51a1e2041d064c94cc8`
- `pyproject.toml`：1305 bytes，SHA-256 `7fd2275ed2c77a962ef2dbcfe02c9a9f3736f6063063a3cdeaec2f6a0b7189dd`
- `src/bosshunter/collection/platforms/boss.py`：28123 bytes，SHA-256 `0ae155a1c47947600bab0aaa7ae57983ea79a61994fd312769a905f0cc560d86`

实际 HTTP 200 收据和原始字节保存在第三阶段任务的 `sources/`。第三阶段适配搜索标签/参数归一化、只读列表与详情 DOM 抽取、安全信号识别、可中断等待；目标文件为 `backend/collection/connectors/boss.py`。

前六阶段补齐任务二仅额外只读同一固定提交 `src/bosshunter/collection/platforms/config.py` 中的 `CITY_CODES` 直接依赖，得到 20 项城市与代码映射；该响应未保存源码文件，未重新下载 `boss.py` 或遍历上游仓库。本项目将固定映射写入既有连接器，并新增用户显式选择的 loopback CDP 适配器。适配器只创建自己的标签页，不读取 profile 文件、导出 Cookie 或访问无关页面正文；本轮仅用本地页面和临时受控 Chromium 验证，未访问真实 BOSS。

许可材料中的 Yoyodyne 是 Required Notice 格式示例，不是真实版权人。已批准的四份材料中没有实际 Required Notice 行；本项目没有声称检查整个上游仓库，也不作商业分发许可保证。

## 七份旧源码的选择性语义

旧项目只读范围和读取前 SHA-256 记录在本任务 `sources/old-source-hashes.json`。复用关系如下：

| 旧源码 | 本项目实现 | 保留语义 |
| --- | --- | --- |
| `job_identity.py` | `backend/collection/identity.py` | BOSS 岗位 URL 规范化与稳定身份 |
| `salary_parser.py` | `backend/collection/filters.py` | 薪资区间、面议和解析失败保留 |
| `collection_staging.py` | `backend/collection/repository.py`、`service.py` | 同批幂等、1/6/11 节点、坏新详情不覆盖旧好详情 |
| `job_detail_extractor.py`、`formal_review_preparation.py` | `backend/preparation/extractor.py` | 去噪、分段、证据顺序与完整性状态 |
| `shared_jd_preparation.py` | `backend/preparation/repository.py`、`service.py` | 来源、metadata、四版本、schema 与 payload hash 校验 |
| `real_desktop_model_review_export.py` 的 `_Redactor` 与保留校验 | `backend/preparation/redaction.py` | 联系方式、公司和详细地址脱敏及 fail-closed 保留阈值 |

没有复用旧数据库、SQL、评分、个人方向/阈值/关键词、RuntimeClient、真实资料、Key、环境、Node 代理、Patchright、发送能力或整套 runtime。共享 payload 不含评分语义，不产生模型请求。
