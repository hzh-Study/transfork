"""工单 01：实例访问密码与锁定生命周期（后端契约）。

切口：HTTP API（ASGI client）。断言用户可观察行为——状态、设置/确认密码、
解锁、手动锁定、闲置锁定、重启后重新解锁、锁定拦截敏感操作、错误密码限制、
销毁并重置的破坏性确认。不锁定内部加密实现或表结构。
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# 首次初始化：设置并确认实例密码
# ---------------------------------------------------------------------------


async def test_status_reports_uninitialized_before_password_setup(client):
    resp = await client.get("/api/instance/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["initialized"] is False
    assert body["locked"] is False


async def test_password_setup_requires_confirmation_match(client):
    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-2"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "password_confirmation_mismatch"


async def test_password_setup_requires_minimum_strength(client):
    resp = await client.post(
        "/api/instance/password",
        json={"password": "short", "confirmation": "short"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "password_too_weak"


async def test_password_setup_initializes_and_unlocks_instance(client):
    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200

    status = (await client.get("/api/instance/status")).json()
    assert status["initialized"] is True
    assert status["locked"] is False

    # 初始化后受保护业务读取直接可用（刚设置密码即处于解锁状态）
    resume = await client.get("/api/resume/current")
    assert resume.status_code == 200


async def test_password_setup_rejected_when_already_initialized(client):
    await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    await client.post("/api/instance/lock")
    resp = await client.post(
        "/api/instance/password",
        json={"password": "another-pass-2", "confirmation": "another-pass-2"},
    )
    assert resp.status_code == 409
    assert resp.json()["error"] == "password_already_set"


# ---------------------------------------------------------------------------
# 手动锁定：拦截敏感操作，状态与健康检查仍可见
# ---------------------------------------------------------------------------


async def _setup_password(client) -> None:
    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200


async def test_lock_blocks_sensitive_reads_and_keeps_status_visible(client):
    await _setup_password(client)
    lock = await client.post("/api/instance/lock")
    assert lock.status_code == 200

    status = await client.get("/api/instance/status")
    assert status.status_code == 200
    assert status.json()["locked"] is True

    health = await client.get("/api/health")
    assert health.status_code == 200

    for path in ("/api/resume/current", "/api/resume-versions", "/api/results"):
        resp = await client.get(path)
        assert resp.status_code == 423, path
        assert resp.json()["error"] == "instance_locked", path


async def test_lock_blocks_edits_exports_model_requests_and_imports(client):
    await _setup_password(client)
    await client.post("/api/instance/lock")

    edit = await client.put("/api/resume/current", json={"resume": None})
    assert edit.status_code == 423

    export = await client.post("/api/exports/resume-document", json={})
    assert export.status_code == 423

    model = await client.post(
        "/api/model-configs",
        json={"name": "cfg", "base_url": "http://127.0.0.1:9/v1", "api_key": "k", "model_name": "m"},
    )
    assert model.status_code == 423

    imp = await client.post("/api/resume-versions/import", files={"file": ("a.md", b"# hi", "text/markdown")})
    assert imp.status_code == 423

    task = await client.post("/api/optimization-tasks", json={})
    assert task.status_code == 423


async def test_operations_allowed_again_after_unlock(client):
    await _setup_password(client)
    await client.post("/api/instance/lock")
    assert (await client.get("/api/resume/current")).status_code == 423

    unlock = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert unlock.status_code == 200

    resp = await client.get("/api/resume/current")
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 错误密码：只拒绝并暂时限制，不删除或改写数据
# ---------------------------------------------------------------------------


async def test_wrong_password_rejected_and_data_intact(client):
    await _setup_password(client)
    created = await client.post("/api/resume-versions", json={"name": "投递版本 A"})
    assert created.status_code == 200

    await client.post("/api/instance/lock")
    wrong = await client.post("/api/instance/unlock", json={"password": "not-the-password"})
    assert wrong.status_code == 401
    assert wrong.json()["error"] == "invalid_password"

    status = (await client.get("/api/instance/status")).json()
    assert status["locked"] is True

    ok = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert ok.status_code == 200

    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert [v["name"] for v in versions] == ["投递版本 A"]


async def test_repeated_wrong_passwords_temporarily_restrict_unlock(client, monkeypatch):
    import app.main as main_module

    await _setup_password(client)
    await client.post("/api/instance/lock")

    for _ in range(5):
        resp = await client.post("/api/instance/unlock", json={"password": "wrong-password"})
        assert resp.status_code == 401

    # 限制期内即使密码正确也拒绝，并给出重试等待时间
    during = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert during.status_code == 429
    body = during.json()
    assert body["error"] == "password_attempts_restricted"
    assert body["retry_after_seconds"] >= 1

    # 限制期结束后正确密码可解锁（推进实例时钟而非真实等待）
    from datetime import timedelta

    real_now = main_module._now
    monkeypatch.setattr(
        main_module,
        "_now",
        lambda: real_now() + timedelta(seconds=main_module.LOCK_RESTRICT_SECONDS + 5),
    )
    after = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert after.status_code == 200


# ---------------------------------------------------------------------------
# 进程重启：解锁材料只在内存，重启后所有会话重新要求解锁
# ---------------------------------------------------------------------------


async def test_restart_requires_reunlock_and_preserves_data():
    """模拟进程重启：完整经历两轮 lifespan，密码保留、解锁状态清空。"""
    from httpx import ASGITransport, AsyncClient

    from conftest import TABLES

    from app.main import app, engine

    # 本用例不走 client 夹具（要自管两轮 lifespan），先自清库
    async with engine.begin() as conn:
        for table in TABLES:
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            await _setup_password(c)
            await c.post("/api/resume-versions", json={"name": "重启前版本"})
            assert (await c.get("/api/resume/current")).status_code == 200

    # —— 重启：lifespan 退出再进入，等价于服务进程重启 ——
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            status = (await c.get("/api/instance/status")).json()
            assert status["initialized"] is True
            assert status["locked"] is True

            blocked = await c.get("/api/resume/current")
            assert blocked.status_code == 423

            unlock = await c.post("/api/instance/unlock", json={"password": "correct-horse-1"})
            assert unlock.status_code == 200

            versions = (await c.get("/api/resume-versions")).json()["versions"]
            assert [v["name"] for v in versions] == ["重启前版本"]


# ---------------------------------------------------------------------------
# 闲置锁定：时长由实例设置决定，活动重置共享计时
# ---------------------------------------------------------------------------


async def test_idle_timeout_setting_roundtrip_and_validation(client):
    await _setup_password(client)

    status = (await client.get("/api/instance/status")).json()
    assert status["idle_timeout_minutes"] == 15

    put = await client.put("/api/instance/settings", json={"idle_timeout_minutes": 30})
    assert put.status_code == 200
    assert put.json()["idle_timeout_minutes"] == 30
    status = (await client.get("/api/instance/status")).json()
    assert status["idle_timeout_minutes"] == 30

    too_small = await client.put("/api/instance/settings", json={"idle_timeout_minutes": 0})
    assert too_small.status_code == 422
    assert too_small.json()["error"] == "idle_timeout_out_of_range"

    too_big = await client.put("/api/instance/settings", json={"idle_timeout_minutes": 100000})
    assert too_big.status_code == 422

    await client.post("/api/instance/lock")
    locked = await client.put("/api/instance/settings", json={"idle_timeout_minutes": 30})
    assert locked.status_code == 423


async def test_idle_expiry_auto_locks_and_user_activity_resets_timer(client, monkeypatch):
    from datetime import timedelta

    import app.main as main_module

    real_now = main_module._now
    clock = {"t": real_now()}
    monkeypatch.setattr(main_module, "_now", lambda: clock["t"])

    await _setup_password(client)
    put = await client.put("/api/instance/settings", json={"idle_timeout_minutes": 15})
    assert put.status_code == 200

    # 超过闲置时长：新的敏感读取被拒绝，状态显示已锁定
    clock["t"] = clock["t"] + timedelta(minutes=16)
    blocked = await client.get("/api/resume/current")
    assert blocked.status_code == 423
    assert (await client.get("/api/instance/status")).json()["locked"] is True

    # 重新解锁后，受保护操作的活动重置共享闲置计时
    await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    first = await client.get("/api/resume/current")
    assert first.status_code == 200

    clock["t"] = clock["t"] + timedelta(minutes=10)  # 距上次活动 10 分钟 < 15
    again = await client.get("/api/resume/current")
    assert again.status_code == 200

    clock["t"] = clock["t"] + timedelta(minutes=16)  # 距上次活动（again）16 分钟 > 15
    final = await client.get("/api/resume/current")
    assert final.status_code == 423


async def test_status_polling_does_not_reset_idle_timer(client, monkeypatch):
    from datetime import timedelta

    import app.main as main_module

    real_now = main_module._now
    clock = {"t": real_now()}
    monkeypatch.setattr(main_module, "_now", lambda: clock["t"])

    await _setup_password(client)

    clock["t"] = clock["t"] + timedelta(minutes=16)
    status = await client.get("/api/instance/status")
    assert status.status_code == 200
    # 状态轮询本身不是使用者活动：轮询不阻止闲置锁定
    assert status.json()["locked"] is True


# ---------------------------------------------------------------------------
# 忘记密码：没有找回/绕过路径，只有明确破坏性确认的销毁并重置
# ---------------------------------------------------------------------------


async def test_destroy_requires_exact_confirmation_and_resets_instance(client):
    await _setup_password(client)
    await client.post("/api/resume-versions", json={"name": "待销毁版本"})

    wrong = await client.post("/api/instance/destroy", json={"confirmation": "清空"})
    assert wrong.status_code == 400
    assert wrong.json()["error"] == "destroy_confirmation_mismatch"

    # 确认错误时不销毁：密码还在，数据还在
    status = (await client.get("/api/instance/status")).json()
    assert status["initialized"] is True
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert [v["name"] for v in versions] == ["待销毁版本"]

    ok = await client.post("/api/instance/destroy", json={"confirmation": "销毁并重置"})
    assert ok.status_code == 200

    status = (await client.get("/api/instance/status")).json()
    assert status["initialized"] is False
    assert status["locked"] is False

    # 业务数据已清空，且未初始化时闸门不拦截（回到可重新初始化的状态）
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert versions == []

    again = await client.post(
        "/api/instance/password",
        json={"password": "fresh-password-1", "confirmation": "fresh-password-1"},
    )
    assert again.status_code == 200


async def test_destroy_works_while_locked_without_password(client):
    await _setup_password(client)
    await client.post("/api/resume-versions", json={"name": "锁定中的数据"})
    await client.post("/api/instance/lock")
    assert (await client.get("/api/resume/current")).status_code == 423

    resp = await client.post("/api/instance/destroy", json={"confirmation": "销毁并重置"})
    assert resp.status_code == 200
    assert (await client.get("/api/instance/status")).json()["initialized"] is False


# ---------------------------------------------------------------------------
# 更换密码：必须先解锁，二次确认并满足最低强度
# ---------------------------------------------------------------------------


async def test_password_change_requires_unlock(client):
    await _setup_password(client)
    await client.post("/api/instance/lock")
    resp = await client.put(
        "/api/instance/password",
        json={
            "current_password": "correct-horse-1",
            "new_password": "another-pass-2",
            "confirmation": "another-pass-2",
        },
    )
    assert resp.status_code == 423


async def test_password_change_validates_inputs_and_current_password(client):
    await _setup_password(client)

    mismatch = await client.put(
        "/api/instance/password",
        json={
            "current_password": "correct-horse-1",
            "new_password": "another-pass-2",
            "confirmation": "different-pass",
        },
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["error"] == "password_confirmation_mismatch"

    weak = await client.put(
        "/api/instance/password",
        json={"current_password": "correct-horse-1", "new_password": "short", "confirmation": "short"},
    )
    assert weak.status_code == 400
    assert weak.json()["error"] == "password_too_weak"

    wrong_current = await client.put(
        "/api/instance/password",
        json={
            "current_password": "not-the-password",
            "new_password": "another-pass-2",
            "confirmation": "another-pass-2",
        },
    )
    assert wrong_current.status_code == 401
    assert wrong_current.json()["error"] == "invalid_password"


async def test_password_change_replaces_old_password(client):
    await _setup_password(client)
    resp = await client.put(
        "/api/instance/password",
        json={
            "current_password": "correct-horse-1",
            "new_password": "another-pass-2",
            "confirmation": "another-pass-2",
        },
    )
    assert resp.status_code == 200

    await client.post("/api/instance/lock")
    old = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert old.status_code == 401

    new = await client.post("/api/instance/unlock", json={"password": "another-pass-2"})
    assert new.status_code == 200


async def test_rejected_password_change_keeps_old_password_and_data_usable(client):
    """更换被拒（错当前密码/不一致/过弱）后：旧密码仍可解锁，数据保持可读。"""
    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": "更换失败前的简历正文。", "version_name": "换密失败前"},
    )
    assert resp.status_code == 200, resp.text
    await _setup_password(client)

    wrong = await client.put(
        "/api/instance/password",
        json={
            "current_password": "not-the-password",
            "new_password": "another-pass-2",
            "confirmation": "another-pass-2",
        },
    )
    assert wrong.status_code == 401

    mismatch = await client.put(
        "/api/instance/password",
        json={
            "current_password": "correct-horse-1",
            "new_password": "another-pass-2",
            "confirmation": "different-pass",
        },
    )
    assert mismatch.status_code == 400

    weak = await client.put(
        "/api/instance/password",
        json={"current_password": "correct-horse-1", "new_password": "short", "confirmation": "short"},
    )
    assert weak.status_code == 400

    # 被拒的更换不得改动密码材料：旧密码仍可锁定/解锁，数据可读
    await client.post("/api/instance/lock")
    old = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert old.status_code == 200, "失败的更换后旧密码必须仍可解锁"
    current = await client.get("/api/resume/current")
    assert current.status_code == 200
    assert "更换失败前的简历正文" in current.json()["resume"]["rawText"]

    # 新密码未生效
    await client.post("/api/instance/lock")
    new = await client.post("/api/instance/unlock", json={"password": "another-pass-2"})
    assert new.status_code == 401, "被拒的更换不得启用新密码"


# ---------------------------------------------------------------------------
# 锁定结束进行中操作：按安全取消规则丢弃部分输出
# ---------------------------------------------------------------------------


async def test_lock_cancels_running_tasks_and_discards_partial_output(client):
    await _setup_password(client)

    from app.main import GenerationTaskRow, SessionFactory

    async with SessionFactory() as session:
        session.add(
            GenerationTaskRow(
                id="task-will-be-locked",
                task_type="entry_optimization",
                status="running",
                raw_revision=1,
                config_id=1,
                config_revision=1,
                input_snapshot='{"sealed": true}',
                operation_params="{}",
                output_text="部分输出-应被丢弃",
            )
        )
        await session.commit()

    lock = await client.post("/api/instance/lock")
    assert lock.status_code == 200
    assert lock.json()["cancelled_running_tasks"] == 1

    await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})

    # 在途清单不再包含该任务
    running = (await client.get("/api/running-tasks")).json()
    assert running["count"] == 0

    # 任务进入取消终态且部分输出已丢弃
    detail = (await client.get("/api/optimization-tasks/task-will-be-locked")).json()
    assert detail["status"] == "cancelled"
    assert detail["output"] is None
    assert detail["record"] is None
