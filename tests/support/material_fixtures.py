from __future__ import annotations

from pathlib import Path

from backend.db import initialize_database
from backend.materials.repository import MaterialRepository
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import ParentSelection, ResumeSelection
from tests.support.review_fixtures import add_job, facts, preferences


def stage5_database(tmp_path:Path,job_count:int=2)->tuple[Path,list[int]]:
    path=tmp_path/"db"/"stage5.sqlite3"
    initialize_database(path,tmp_path/"b1.sqlite3",tmp_path/"b2.sqlite3",schema3_backup_path=tmp_path/"b3.sqlite3")
    profile=ProfileRepository(path); fact=facts()
    selection=ResumeSelection(projects=[ParentSelection(id="project-v1",fixed=True,fixed_content_ids=["project-item-v1"])],fixed_skill_ids=["skill-v1"],work_experiences=[ParentSelection(id="work-v1",fixed_content_ids=["work-item-v1"])],project_display_count=1,project_item_display_count=1,skill_display_count=1,work_item_display_count=1,display_counts_confirmed=True)
    profile.publish_fact(fact,selection,{"kind":"manual"},None);profile.save_preference(preferences(),None)
    return path,[add_job(path,index) for index in range(job_count)]


def frozen_request(tmp_path:Path):
    path,jobs=stage5_database(tmp_path,1);repo=MaterialRepository(path);request=repo.create_request(jobs[0],None,"")
    return path,repo,request
