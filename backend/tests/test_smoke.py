"""Smoke tests proving the pytest infrastructure itself works."""

import asyncio


async def test_lifespan_cancels_registered_background_tasks():
    from app.main import _BACKGROUND_TASKS, app, spawn_background_task

    async with app.router.lifespan_context(app):
        task = spawn_background_task(asyncio.sleep(60))
        assert task in _BACKGROUND_TASKS

    assert task.cancelled()
    assert not _BACKGROUND_TASKS


async def test_health(client):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


async def test_resume_empty_by_default(client):
    resp = await client.get("/api/resume/current")
    assert resp.status_code == 200
    assert resp.json()["resume"] is None
