from __future__ import annotations

from pathlib import Path

from backend.collection.repository import CollectionRepository
from backend.db import initialize_database


def repository(tmp_path: Path) -> CollectionRepository:
    path = tmp_path / "db" / "stage3.sqlite3"
    initialize_database(path, tmp_path / "backups" / "schema1.sqlite3")
    return CollectionRepository(path)


def card(job_id: str = "fixture-a", **changes) -> dict:
    value = {
        "stable_job_id": job_id,
        "url": f"https://www.zhipin.com/job_detail/{job_id}.html",
        "title": "Python 后端工程师", "company": "虚构星河科技有限公司", "city": "广州", "salary": "8-15K",
        "experience": "3-5年", "education": "本科", "employment_type": "full_time",
    }
    return {**value, **changes}


def search() -> dict:
    from backend.collection.schemas import SearchSnapshot
    return SearchSnapshot().model_dump(mode="json")


def settings(**changes) -> dict:
    return {"max_batches_per_combo": 5, "delay_multiplier": 1.5, "daily_list_limit": 60, "daily_detail_limit": 150, **changes}


def valid_detail(company: str = "虚构星河科技有限公司") -> str:
    return f"""职位描述
Python 后端工程师
城市：广州
薪资：8-15K
经验：3-5年
学历：本科
岗位职责
1. 负责本地求职工作台接口开发和数据一致性验证。
2. 编写自动化测试并维护可靠的离线流程。
岗位要求
1. 熟悉 Python、SQLite 与 Web API。
2. 能够清晰记录证据并处理失败回滚。
福利待遇
双休、培训与弹性安排。
公司：{company}
联系人：李经理 13800138000
邮箱：hr@example.test
地址：广州市天河区虚构路88号"""

