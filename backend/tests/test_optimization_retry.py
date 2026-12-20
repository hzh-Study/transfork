"""失败的优化/润色任务可由用户主动重试（issue 04 未勾选验收条）。"""

from app.main import GenerationTaskRow, SessionFactory

RAW_RESUME = """## 工作经历

星河科技｜工程师
- 负责服务开发
"""


async def seed_resume(client) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": "验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client, *, name: str = "重试测试配置", select: bool = True, consent: bool = True) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": name,
            "base_url": "http://127.0.0.1:9099/v1",
            "model_name": "retry-model",
            "api_key": "sk-retry-test",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    if select:
        resp = await client.post(f"/api/model-configs/{config['id']}/select")
        assert resp.status_code == 200, resp.text
        config = resp.json()["config"]
    if consent:
        resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
        assert resp.status_code == 200, resp.text
        config = resp.json()["config"]
    return config


async def seed_failed_task(client, *, task_type: str = "entry_optimization", status: str = "failed") -> dict:
    resume = await seed_resume(client)
    config = await seed_config(client)
    if task_type == "full_resume_polish":
        resp = await client.post(
            "/api/resume-polish-tasks",
            json={"raw_revision": resume["rawRevision"], "allow_identity_info": False, "config_id": config["id"]},
        )
    else:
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
    created = resp.json()
    if status != "created":
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, created["task_id"])
            task.status = status
            task.error_category = "模型服务错误"
            await session.commit()
        created["status"] = status
    created["input_snapshot_ref"] = created["input_snapshot"]
    created["config"] = config
    created["resume"] = resume
    return created


async def test_retry_creates_new_task_and_copies_snapshot(client):
    failed = await seed_failed_task(client)

    resp = await client.post(f"/api/optimization-tasks/{failed['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["task_id"] != failed["task_id"]
    assert body["status"] == "created"
    assert body["retried_from"] == failed["task_id"]
    assert body["input_snapshot"] == failed["input_snapshot_ref"]
    assert body["service"] == failed["config"]["base_url"]
    assert body["config_revision"] == failed["config"]["config_revision"]

    # 原任务保持失败终态，不被覆盖
    original = await client.get(f"/api/optimization-tasks/{failed['task_id']}")
    assert original.status_code == 200
    assert original.json()["status"] == "failed"

    # 新任务可被 start 端点接受
    started = await client.post(f"/api/optimization-tasks/{body['task_id']}/start")
    assert started.status_code == 200
    assert started.json()["status"] in {"running", "created", "failed"}


async def test_retry_full_resume_polish_task(client):
    failed = await seed_failed_task(client, task_type="full_resume_polish")

    resp = await client.post(f"/api/optimization-tasks/{failed['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "created"
    assert body["retried_from"] == failed["task_id"]
    assert body["input_snapshot"] == failed["input_snapshot_ref"]


async def test_retry_rejects_non_failed_status(client):
    created = await seed_failed_task(client, status="created")

    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/retry")
    assert resp.status_code == 409


async def test_retry_rejects_foreign_task_type(client):
    failed = await seed_failed_task(client)
    # 诊断任务不能走优化重试端点
    resume = failed["resume"]
    config = failed["config"]
    resp = await client.post(
        "/api/diagnosis-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    diagnosis_task_id = resp.json()["task_id"]

    resp = await client.post(f"/api/optimization-tasks/{diagnosis_task_id}/retry")
    assert resp.status_code == 404

    resp = await client.post("/api/optimization-tasks/does-not-exist/retry")
    assert resp.status_code == 404


async def test_retry_requires_selected_config(client):
    from sqlalchemy import update

    from app.main import ModelConfigRow

    failed = await seed_failed_task(client)
    async with SessionFactory() as session:
        await session.execute(update(ModelConfigRow).values(is_selected=False))
        await session.commit()

    resp = await client.post(f"/api/optimization-tasks/{failed['task_id']}/retry")
    assert resp.status_code == 409


async def test_retry_requires_api_key(client):
    failed = await seed_failed_task(client)
    config_id = failed["config"]["id"]
    resp = await client.delete(f"/api/model-configs/{config_id}/api-key")
    assert resp.status_code == 200, resp.text

    resp = await client.post(f"/api/optimization-tasks/{failed['task_id']}/retry")
    assert resp.status_code == 409


async def test_retry_requires_outbound_confirmation(client):
    failed = await seed_failed_task(client)
    config_id = failed["config"]["id"]
    # 修改 base_url 会自动使 consented_base_url 失效
    resp = await client.put(
        f"/api/model-configs/{config_id}",
        json={
            "name": failed["config"]["name"],
            "base_url": "http://127.0.0.1:9100/v1",
            "model_name": "retry-model",
        },
    )
    assert resp.status_code == 200, resp.text

    resp = await client.post(f"/api/optimization-tasks/{failed['task_id']}/retry")
    assert resp.status_code == 409
