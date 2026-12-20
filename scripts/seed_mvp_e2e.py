"""为 V1 迁移旅程 E2E 搭一个 MVP 形态旧库（工单 01 验收用）。

用法：python scripts/seed_mvp_e2e.py <database_name>
连接沿用 offresume/offresume@127.0.0.1:3306。会清空目标库中已有的相关表，
写入单行 current_resume + 优化/诊断记录 + 已完成任务（均无 resume_id 列），
随后由被测应用启动时的幂等迁移把它们迁入「我的简历」简历版本。
"""

from __future__ import annotations

import json
import sys

import pymysql

SEED_RAW = """## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python、FastAPI
"""

MVP_DDL = [
    "DROP TABLE IF EXISTS generation_tasks",
    "DROP TABLE IF EXISTS optimization_records",
    "DROP TABLE IF EXISTS diagnosis_records",
    "DROP TABLE IF EXISTS current_resume",
    "DROP TABLE IF EXISTS resume_versions",
    "DROP TABLE IF EXISTS model_configs",
    "CREATE TABLE generation_tasks ("
    "id VARCHAR(64) NOT NULL PRIMARY KEY, task_type VARCHAR(64) NOT NULL, status VARCHAR(32) NOT NULL, "
    "raw_revision INT NOT NULL, config_id INT NOT NULL, config_revision INT NOT NULL, input_snapshot TEXT NOT NULL, "
    "operation_params TEXT NOT NULL, output_text TEXT NULL, error_category VARCHAR(128) NULL, record_json TEXT NULL, "
    "result_deleted_at VARCHAR(40) NULL)",
    "CREATE TABLE optimization_records ("
    "id VARCHAR(64) NOT NULL PRIMARY KEY, task_id VARCHAR(64) NOT NULL, operation_type VARCHAR(64) NOT NULL, "
    "raw_revision INT NOT NULL, input_snapshot TEXT NOT NULL, output_text TEXT NOT NULL, config_revision INT NOT NULL, "
    "structure_revision INT NOT NULL DEFAULT 1, created_at VARCHAR(40) NOT NULL DEFAULT '')",
    "CREATE TABLE diagnosis_records ("
    "id VARCHAR(64) NOT NULL PRIMARY KEY, task_id VARCHAR(64) NOT NULL, "
    "raw_revision INT NOT NULL, structure_revision INT NOT NULL, input_snapshot TEXT NOT NULL, "
    "diagnosis_json TEXT NOT NULL, config_revision INT NOT NULL, created_at VARCHAR(40) NOT NULL DEFAULT '')",
    "CREATE TABLE current_resume ("
    "id INT NOT NULL PRIMARY KEY, raw_text TEXT NOT NULL, parsed_json TEXT NULL, "
    "parse_status VARCHAR(24) NOT NULL, parse_error TEXT NULL, "
    "raw_revision INT NOT NULL DEFAULT 1, structure_revision INT NOT NULL DEFAULT 1, "
    "parsed_from_raw_revision INT NOT NULL DEFAULT 0)",
]


def parse_like_mvp(raw_text: str) -> str:
    """最小本地解析（与后端 parse_resume 同规则的简化版，仅用于 E2E 夹具内容）。"""
    sections: list[dict] = []
    active: dict | None = None
    aliases = {
        "教育经历": ("education", "教育经历"),
        "工作经历": ("work_experience", "工作经历"),
        "技能清单": ("skills", "技能清单"),
    }
    for line in raw_text.split("\n"):
        heading = line.strip().lstrip("#").strip().rstrip("#").strip() if line.strip().startswith("#") else None
        if heading and heading in aliases:
            section_type, title = aliases[heading]
            active = {"type": section_type, "title": title, "order": len(sections), "entries": []}
            sections.append(active)
        elif active is not None and line.strip():
            active["entries"].append(line.strip())
    for section_type, title in [("personal_info", "个人基础信息"), ("education", "教育经历"), ("work_experience", "工作经历"), ("project_experience", "项目经历"), ("skills", "技能清单"), ("self_evaluation", "自我评价")]:
        if not any(section["type"] == section_type for section in sections):
            sections.append({"type": section_type, "title": title, "order": len(sections), "entries": []})
    return json.dumps({"rawText": raw_text, "sections": sections, "unrecognizedSegments": []}, ensure_ascii=False)


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    database = sys.argv[1]
    connection = pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user="offresume",
        password="offresume",
        database=database,
        charset="utf8mb4",
    )
    try:
        with connection.cursor() as cursor:
            for statement in MVP_DDL:
                cursor.execute(statement)
            cursor.execute(
                "INSERT INTO current_resume "
                "(id, raw_text, parsed_json, parse_status, parse_error, raw_revision, structure_revision, "
                "parsed_from_raw_revision) VALUES (1, %s, %s, 'parsed', NULL, 2, 1, 2)",
                (SEED_RAW, parse_like_mvp(SEED_RAW)),
            )
            cursor.execute(
                "INSERT INTO optimization_records "
                "(id, task_id, operation_type, raw_revision, input_snapshot, output_text, config_revision, "
                "structure_revision, created_at) VALUES "
                "('e2e-opt-seed', 'e2e-task-opt', 'entry_optimization', 2, %s, '迁移后的优化结果', 1, 1, %s)",
                (json.dumps({"section_type": "work_experience", "entry_index": 0}), "2026-01-01T00:00:00+00:00"),
            )
            cursor.execute(
                "INSERT INTO diagnosis_records "
                "(id, task_id, raw_revision, structure_revision, input_snapshot, diagnosis_json, config_revision, "
                "created_at) VALUES ('e2e-dx-seed', 'e2e-task-dx', 2, 1, '{}', %s, 1, %s)",
                (json.dumps({"dimensions": [], "issues": []}, ensure_ascii=False), "2026-01-02T00:00:00+00:00"),
            )
            cursor.execute(
                "INSERT INTO generation_tasks "
                "(id, task_type, status, raw_revision, config_id, config_revision, input_snapshot, operation_params, "
                "output_text, record_json) VALUES "
                "('e2e-task-opt', 'entry_optimization', 'succeeded', 2, 1, 1, '{}', '{}', '迁移后的优化结果', '{}'), "
                "('e2e-task-dx', 'resume_diagnosis', 'succeeded', 2, 1, 1, '{}', '{}', NULL, '{}')"
            )
        connection.commit()
        print(f"seeded MVP-shape data into {database}")
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
