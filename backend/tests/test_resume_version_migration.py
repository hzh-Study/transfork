"""工单 01：MVP 单简历 → 简历版本迁移验收（spec Implementation Decisions 第 3 条）。

验收切口是 HTTP 可观察行为：版本列表、当前简历内容、结果记录归属；
不把数据库表结构当契约（表结构只在夹具里用于搭建 MVP 旧库形态）。
"""

from __future__ import annotations

import json

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

# MVP 旧库形态 DDL：与 main.py lifespan 中的 CREATE TABLE IF NOT EXISTS 一致——
# 任务/记录表没有 resume_id 列。由本夹具先建好并灌入数据，再让 lifespan 执行
# 其幂等 DDL（补列）与迁移，从而走真实升级路径。
MVP_DDL = (
    "CREATE TABLE IF NOT EXISTS generation_tasks ("
    "id VARCHAR(64) NOT NULL PRIMARY KEY, task_type VARCHAR(64) NOT NULL, status VARCHAR(32) NOT NULL, "
    "raw_revision INT NOT NULL, config_id INT NOT NULL, config_revision INT NOT NULL, input_snapshot TEXT NOT NULL, "
    "operation_params TEXT NOT NULL, output_text TEXT NULL, error_category VARCHAR(128) NULL, record_json TEXT NULL, "
    "result_deleted_at VARCHAR(40) NULL)",
    "CREATE TABLE IF NOT EXISTS optimization_records ("
    "id VARCHAR(64) NOT NULL PRIMARY KEY, task_id VARCHAR(64) NOT NULL, operation_type VARCHAR(64) NOT NULL, "
    "raw_revision INT NOT NULL, input_snapshot TEXT NOT NULL, output_text TEXT NOT NULL, config_revision INT NOT NULL, "
    "structure_revision INT NOT NULL DEFAULT 1, created_at VARCHAR(40) NOT NULL DEFAULT '' )",
    "CREATE TABLE IF NOT EXISTS diagnosis_records ("
    "id VARCHAR(64) NOT NULL PRIMARY KEY, task_id VARCHAR(64) NOT NULL, "
    "raw_revision INT NOT NULL, structure_revision INT NOT NULL, input_snapshot TEXT NOT NULL, "
    "diagnosis_json TEXT NOT NULL, config_revision INT NOT NULL, created_at VARCHAR(40) NOT NULL DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS current_resume ("
    "id INT NOT NULL PRIMARY KEY, raw_text TEXT NOT NULL, parsed_json TEXT NULL, "
    "parse_status VARCHAR(24) NOT NULL, parse_error TEXT NULL, "
    "raw_revision INT NOT NULL DEFAULT 1, structure_revision INT NOT NULL DEFAULT 1, "
    "parsed_from_raw_revision INT NOT NULL DEFAULT 0)",
)

ALL_TABLES = (
    "instance_lock",
    "generation_tasks",
    "optimization_records",
    "diagnosis_records",
    "model_configs",
    "current_resume",
    "resume_versions",
    "resume_source_files",
)

SEED_RAW = "# 教育经历\n\n- 某大学 计算机科学与技术\n\n# 技能清单\n\n- Python"
SEED_OPT_CREATED_AT = "2026-01-01T00:00:00+00:00"
SEED_DX_CREATED_AT = "2026-01-02T00:00:00+00:00"


async def _drop_all(engine) -> None:
    async with engine.begin() as conn:
        for table in ALL_TABLES:
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")


async def _seed_mvp_library(engine, parsed_json: str) -> None:
    """搭一个 MVP 形态旧库：单行 current_resume + 优化/诊断记录 + 已完成任务。"""
    async with engine.begin() as conn:
        for ddl in MVP_DDL:
            await conn.exec_driver_sql(ddl)
        await conn.execute(
            text(
                "INSERT INTO current_resume "
                "(id, raw_text, parsed_json, parse_status, parse_error, raw_revision, structure_revision, "
                "parsed_from_raw_revision) VALUES (1, :raw, :parsed, 'parsed', NULL, 3, 2, 3)"
            ),
            {"raw": SEED_RAW, "parsed": parsed_json},
        )
        await conn.execute(
            text(
                "INSERT INTO optimization_records "
                "(id, task_id, operation_type, raw_revision, input_snapshot, output_text, config_revision, "
                "structure_revision, created_at) VALUES "
                "('opt-seed', 'task-opt', 'entry_optimization', 3, :snap, '优化后的条目', 1, 2, :created)"
            ),
            {"snap": json.dumps({"section_type": "education", "entry_index": 0}), "created": SEED_OPT_CREATED_AT},
        )
        await conn.execute(
            text(
                "INSERT INTO diagnosis_records "
                "(id, task_id, raw_revision, structure_revision, input_snapshot, diagnosis_json, config_revision, "
                "created_at) VALUES ('dx-seed', 'task-dx', 3, 2, '{}', :diag, 1, :created)"
            ),
            {"diag": json.dumps({"dimensions": [], "issues": []}), "created": SEED_DX_CREATED_AT},
        )
        await conn.exec_driver_sql(
            "INSERT INTO generation_tasks "
            "(id, task_type, status, raw_revision, config_id, config_revision, input_snapshot, operation_params, "
            "output_text, record_json) VALUES "
            "('task-opt', 'entry_optimization', 'succeeded', 3, 1, 1, '{}', '{}', '优化后的条目', '{}'), "
            "('task-dx', 'resume_diagnosis', 'succeeded', 3, 1, 1, '{}', '{}', NULL, '{}')"
        )


@pytest_asyncio.fixture
async def mvp_client():
    """MVP 旧库（已灌数）+ lifespan 启动后的客户端；退出时关闭 lifespan。"""
    from app.main import app, engine, parse_resume

    await _drop_all(engine)
    await _seed_mvp_library(engine, json.dumps(parse_resume(SEED_RAW), ensure_ascii=False))
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def _restart_lifespan(app):
    """重启 lifespan（等价于应用重启）：再次执行幂等 DDL + 迁移 + 清理循环。"""
    async with app.router.lifespan_context(app):
        yield


async def test_mvp_resume_migrates_to_single_selected_version(mvp_client: AsyncClient):
    """首次启动：旧简历迁移为“我的简历”并选中；旧记录/任务归属该版本且内容不变。"""
    versions = (await mvp_client.get("/api/resume-versions")).json()["versions"]
    assert len(versions) == 1
    version = versions[0]
    assert version["name"] == "我的简历"
    assert version["is_selected"] is True

    resume = (await mvp_client.get("/api/resume/current")).json()["resume"]
    assert resume is not None
    assert resume["rawText"] == SEED_RAW
    assert resume["parseStatus"] == "parsed"
    assert resume["rawRevision"] == 3

    results = (await mvp_client.get("/api/results")).json()["records"]
    assert len(results) == 2
    assert {item["type"] for item in results} == {"entry_optimization", "resume_diagnosis"}
    assert all(item["resume_name"] == "我的简历" for item in results)


async def test_migration_is_idempotent_across_restarts(mvp_client: AsyncClient):
    """重复启动不重复创建版本、不重复迁移、不丢记录。"""
    from app.main import app

    before_versions = (await mvp_client.get("/api/resume-versions")).json()["versions"]
    before_results = (await mvp_client.get("/api/results")).json()["records"]
    assert len(before_versions) == 1
    assert len(before_results) == 2

    async for _ in _restart_lifespan(app):
        pass

    after_versions = (await mvp_client.get("/api/resume-versions")).json()["versions"]
    after_results = (await mvp_client.get("/api/results")).json()["records"]
    assert len(after_versions) == 1
    assert after_versions[0]["name"] == "我的简历"
    assert len(after_results) == 2
    assert {item["id"] for item in after_results} == {item["id"] for item in before_results}


async def test_migration_failure_rolls_back_and_retries_next_start():
    """迁移失败整体回滚（旧数据可用、无半套版本），下次启动可重试成功。"""
    from app.main import Base, app, engine, parse_resume

    await _drop_all(engine)
    await _seed_mvp_library(engine, json.dumps(parse_resume(SEED_RAW), ensure_ascii=False))
    async with engine.begin() as conn:
        # 迁移目标表需先存在才能挂触发器；建表本身不产生数据
        await conn.run_sync(Base.metadata.create_all)
        # 让迁移中段（回填 diagnosis_records 归属，此前已写入版本与优化记录归属）失败，
        # 才能验证“已执行的步骤也被回滚”而不是只测第一步失败
        await conn.exec_driver_sql(
            "CREATE TRIGGER reject_version_link BEFORE UPDATE ON diagnosis_records "
            "FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'injected migration failure'"
        )

    with pytest.raises(Exception, match="injected migration failure"):
        async with app.router.lifespan_context(app):
            pass  # pragma: no cover - 启动必须失败

    # 启动失败不会执行 lifespan 关闭路径 → engine 池残留本测试 loop 的连接；
    # 不在此处 dispose，下一测试（新 loop）从池里取到旧 loop 连接会报
    # “Future attached to a different loop”（CI 时序下必现）。同 loop 内 dispose 是安全的。
    await engine.dispose()

    # 回滚后：旧数据原样可用，且没有产生半套版本
    async with engine.begin() as conn:
        old_resume = (await conn.exec_driver_sql("SELECT id, raw_text FROM current_resume")).fetchall()
        assert len(old_resume) == 1 and old_resume[0][1] == SEED_RAW
        unlinked = (
            await conn.exec_driver_sql("SELECT COUNT(*) FROM optimization_records WHERE resume_id IS NULL")
        ).scalar()
        assert unlinked == 1
        versions = (await conn.exec_driver_sql("SELECT COUNT(*) FROM resume_versions")).scalar()
        assert versions == 0
        await conn.exec_driver_sql("DROP TRIGGER reject_version_link")

    # 下次启动重试成功
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            versions = (await client.get("/api/resume-versions")).json()["versions"]
            assert len(versions) == 1 and versions[0]["name"] == "我的简历"
            results = (await client.get("/api/results")).json()["records"]
            assert len(results) == 2


async def test_empty_mvp_library_stays_empty():
    """旧库无简历则保持空状态：不创建版本。"""
    from app.main import app, engine

    await _drop_all(engine)
    async with engine.begin() as conn:
        for ddl in MVP_DDL:
            await conn.exec_driver_sql(ddl)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            payload = (await client.get("/api/resume-versions")).json()
            assert payload["versions"] == []
            assert (await client.get("/api/resume/current")).json()["resume"] is None
