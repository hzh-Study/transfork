"""7 日保留期清理（US78-80、US126）：过期终态任务的输入快照与状态。

被测接缝：
- `purge_expired_tasks()`：可直接调用的清理入口，读取 OFFRESUME_RETENTION_DAYS。
- 任务取消端点：终态写入点必须记录 terminal_at（保留期起算点）。
- lifespan 迁移：terminal_at 列的幂等添加。
"""

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.main import GenerationTaskRow, SessionFactory, purge_expired_tasks


def iso_days_ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def make_task(
    task_id: str,
    status: str,
    *,
    terminal_at: str | None = None,
    result_deleted_at: str | None = None,
) -> GenerationTaskRow:
    return GenerationTaskRow(
        id=task_id,
        task_type="entry_optimization",
        status=status,
        raw_revision=1,
        config_id=1,
        config_revision=1,
        input_snapshot=json.dumps({"scope": "test"}),
        operation_params="{}",
        terminal_at=terminal_at,
        result_deleted_at=result_deleted_at,
    )


async def insert_tasks(*tasks: GenerationTaskRow) -> None:
    async with SessionFactory() as session:
        session.add_all(tasks)
        await session.commit()


async def existing_ids() -> set[str]:
    async with SessionFactory() as session:
        rows = (await session.execute(select(GenerationTaskRow.id))).scalars().all()
        return set(rows)


async def test_purge_deletes_expired_terminal_tasks_and_keeps_the_rest(client, monkeypatch):
    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "7")
    await insert_tasks(
        make_task("failed-old", "failed", terminal_at=iso_days_ago(8)),
        make_task("failed-new", "failed", terminal_at=iso_days_ago(1)),
        make_task("cancelled-old", "cancelled", terminal_at=iso_days_ago(30)),
        make_task("timeout-old", "timeout", terminal_at=iso_days_ago(9)),
        make_task("succeeded-old", "succeeded", terminal_at=iso_days_ago(30)),
        make_task("running", "running"),
        make_task("created", "created"),
    )
    deleted = await purge_expired_tasks()
    assert deleted == 3
    assert await existing_ids() == {"failed-new", "succeeded-old", "running", "created"}


async def test_retention_over_seven_days_is_clamped_to_seven(client, monkeypatch):
    """规格上限 7 天：OFFRESUME_RETENTION_DAYS=30 的清理行为与 7 天一致。"""
    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "30")
    await insert_tasks(
        make_task("clamped-expired", "failed", terminal_at=iso_days_ago(8)),
        make_task("clamped-fresh", "failed", terminal_at=iso_days_ago(5)),
        make_task("clamped-succeeded", "succeeded", terminal_at=iso_days_ago(8)),
    )
    deleted = await purge_expired_tasks()
    # 未 clamp 时 8 天前的行在 30 天保留期下应存活；按 7 天处理则被清
    assert deleted == 1
    assert await existing_ids() == {"clamped-fresh", "clamped-succeeded"}


async def test_retention_zero_purges_terminal_rows_immediately(client, monkeypatch):
    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "0")
    now = datetime.now(timezone.utc).isoformat()
    await insert_tasks(
        make_task("failed-now", "failed", terminal_at=now),
        make_task("cancelled-now", "cancelled", terminal_at=now),
        make_task("succeeded-now", "succeeded", terminal_at=now),
        make_task("running-now", "running"),
        make_task("created-now", "created"),
    )
    deleted = await purge_expired_tasks()
    assert deleted == 2
    assert await existing_ids() == {"succeeded-now", "running-now", "created-now"}


async def test_result_deleted_tasks_are_judged_by_result_deleted_at(client, monkeypatch):
    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "7")
    await insert_tasks(
        make_task(
            "rd-old",
            "result_deleted",
            terminal_at=iso_days_ago(8),
            result_deleted_at=iso_days_ago(8),
        ),
        # 删除时间未过期：即使 terminal_at 已过期也保留
        make_task(
            "rd-new",
            "result_deleted",
            terminal_at=iso_days_ago(8),
            result_deleted_at=iso_days_ago(1),
        ),
        # 缺少判定字段的历史行：不清理
        make_task("rd-no-stamp", "result_deleted", terminal_at=iso_days_ago(8)),
    )
    deleted = await purge_expired_tasks()
    assert deleted == 1
    assert await existing_ids() == {"rd-new", "rd-no-stamp"}


async def test_legacy_rows_without_terminal_at_are_never_purged(client, monkeypatch):
    monkeypatch.setenv("OFFRESUME_RETENTION_DAYS", "0")
    await insert_tasks(
        make_task("legacy-failed", "failed"),
        make_task("legacy-cancelled", "cancelled"),
        make_task("legacy-timeout", "timeout"),
    )
    deleted = await purge_expired_tasks()
    assert deleted == 0
    assert await existing_ids() == {"legacy-failed", "legacy-cancelled", "legacy-timeout"}


async def test_cancel_endpoint_records_terminal_at(client):
    async with SessionFactory() as session:
        session.add(make_task("cancel-me", "created"))
        await session.commit()
    resp = await client.post("/api/diagnosis-tasks/cancel-me/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, "cancel-me")
        assert task is not None
        assert task.terminal_at is not None


async def test_lifespan_migration_is_idempotent(client):
    from app.main import app

    # client fixture 已经跑过一次 lifespan，再跑一次不应报错
    async with app.router.lifespan_context(app):
        pass
    from sqlalchemy import text

    async with SessionFactory() as session:
        columns = await session.execute(text("SHOW COLUMNS FROM generation_tasks LIKE 'terminal_at'"))
        assert columns.first() is not None
