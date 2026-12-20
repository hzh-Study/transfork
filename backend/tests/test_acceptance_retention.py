"""验收：ticket04 第10条 —— 失败/取消/超时任务快照自终态起最多保留 7 天、可提前删除。

覆盖：
- purge_expired_tasks() + OFFRESUME_RETENTION_DAYS 触发：过期终态行被清、未过期保留、
  succeeded 与进行中任务不被清（SQL 级断言）；
- 提前删除：终态任务 DELETE /api/generation-tasks/{id} 可用，created/running 被 409 挡住，
  删除后 GET 404；
- 成功优化记录独立保存，purge 与提前删除都不影响当前简历与成功记录。
"""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.main import (
    GenerationTaskRow,
    SessionFactory,
    purge_expired_tasks,
)
from mock_openai_server import MockOpenAIServer

RAW_RESUME = """## 工作经历

星河科技｜工程师
- 负责服务开发
"""


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


def iso_days_ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


async def insert_task(task_id: str, status: str, *, terminal_at: str | None = None) -> None:
    async with SessionFactory() as session:
        session.add(
            GenerationTaskRow(
                id=task_id,
                task_type="entry_optimization",
                status=status,
                raw_revision=1,
                config_id=1,
                config_revision=1,
                input_snapshot=json.dumps({"scope": task_id}, ensure_ascii=False),
                operation_params="{}",
                terminal_at=terminal_at,
            )
        )
        await session.commit()


async def existing_task_ids() -> set[str]:
    async with SessionFactory() as session:
        rows = (await session.execute(select(GenerationTaskRow.id))).scalars().all()
        return set(rows)


async def seed_resume(client) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": "验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "验收-保留期配置",
            "base_url": base_url,
            "model_name": "retention-model",
            "api_key": "sk-retention",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def run_successful_optimization(client, mock_openai) -> tuple[dict, dict]:
    """跑一条真实成功的优化任务，返回 (resume, record_body)。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    resp = await client.post(
        "/api/model-configs/{config_id}/confirm-resume-outbound".format(config_id=config["id"]),
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "work_experience",
            "entry_index": 0,
            "entry_text": "星河科技｜工程师\n- 负责服务开发",
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    resp = await client.post(f"/api/optimization-tasks/{task_id}/start")
    assert resp.status_code == 200, resp.text
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        body = (await client.get(f"/api/optimization-tasks/{task_id}")).json()
        if body["status"] in {"succeeded", "failed", "cancelled", "timeout"}:
            break
        await asyncio_sleep()
    assert body["status"] == "succeeded", body
    return resume, body


async def asyncio_sleep(seconds: float = 0.1) -> None:
    import asyncio

    await asyncio.sleep(seconds)


async def test_purge_env_trigger_clears_expired_and_keeps_rest(client, monkeypatch):
    """OFFRESUME_RETENTION_DAYS 触发：过期终态行被清、未过期保留、succeeded 不被清。"""
    await insert_task("expired-failed", "failed", terminal_at=iso_days_ago(8))
    await insert_task("fresh-failed", "failed", terminal_at=iso_days_ago(1))
    await insert_task("expired-cancelled", "cancelled", terminal_at=iso_days_ago(30))
    await insert_task("expired-timeout", "timeout", terminal_at=iso_days_ago(9))
    await insert_task("expired-succeeded", "succeeded", terminal_at=iso_days_ago(30))
    await insert_task("running-task", "running")

    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "7")
    deleted = await purge_expired_tasks()
    assert deleted == 3
    assert await existing_task_ids() == {"fresh-failed", "expired-succeeded", "running-task"}


async def test_real_cancelled_task_purged_when_retention_zero(client, monkeypatch):
    """真实取消产生的终态行（带 terminal_at）在保留期为 0 时被清理。"""
    await insert_task("cancel-me", "created")
    resp = await client.post("/api/diagnosis-tasks/cancel-me/cancel")
    assert resp.status_code == 200
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, "cancel-me")
        assert task.status == "cancelled"
        assert task.terminal_at is not None

    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "0")
    deleted = await purge_expired_tasks()
    assert deleted == 1
    assert "cancel-me" not in await existing_task_ids()


async def test_early_delete_of_terminal_task_and_guard_for_running(client, mock_openai):
    """提前删除：终态任务可删且删后 404；created/running 返回 409。"""
    # 终态（failed）任务
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "work_experience",
            "entry_index": 0,
            "entry_text": "星河科技｜工程师\n- 负责服务开发",
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    failed_id = resp.json()["task_id"]
    await client.post(f"/api/optimization-tasks/{failed_id}/start")
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        body = (await client.get(f"/api/optimization-tasks/{failed_id}")).json()
        if body["status"] in {"succeeded", "failed", "cancelled", "timeout"}:
            break
        await asyncio_sleep()
    assert body["status"] == "failed", body

    resp = await client.delete(f"/api/generation-tasks/{failed_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] is True
    resp = await client.get(f"/api/optimization-tasks/{failed_id}")
    assert resp.status_code == 404
    resp = await client.delete(f"/api/generation-tasks/{failed_id}")
    assert resp.status_code == 404

    # running 任务不可删
    mock_openai.set_mode("slow", delay=4.0)
    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "work_experience",
            "entry_index": 0,
            "entry_text": "星河科技｜工程师\n- 负责服务开发",
            "config_id": config["id"],
        },
    )
    running_id = resp.json()["task_id"]
    await client.post(f"/api/optimization-tasks/{running_id}/start")
    resp = await client.delete(f"/api/generation-tasks/{running_id}")
    assert resp.status_code == 409, resp.text

    # 收尾：取消运行中的任务，保持后台任务退出
    resp = await client.post(f"/api/optimization-tasks/{running_id}/cancel")
    assert resp.status_code == 200
    await asyncio_sleep(4.5)


async def test_succeeded_record_and_resume_survive_purge_and_delete(client, mock_openai, monkeypatch):
    """成功优化记录独立保存：purge 与提前删除均不影响成功记录与当前简历。"""
    resume, body = await run_successful_optimization(client, mock_openai)
    records = (await client.get("/api/optimization-records")).json()["records"]
    assert len(records) == 1
    record_id = records[0]["id"]

    # 保留期 0 的强清理也不会动 succeeded 任务与记录
    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "0")
    deleted = await purge_expired_tasks()
    assert deleted == 0

    # 提前删除该 succeeded 生成任务行
    resp = await client.delete(f"/api/generation-tasks/{body['task_id']}")
    assert resp.status_code == 200, resp.text

    # 记录仍在
    records_after = (await client.get("/api/optimization-records")).json()["records"]
    assert len(records_after) == 1
    assert records_after[0]["id"] == record_id

    # 当前简历未被覆盖
    current = (await client.get("/api/resume/current")).json()["resume"]
    assert current["rawText"] == RAW_RESUME
    assert current["rawRevision"] == resume["rawRevision"]
