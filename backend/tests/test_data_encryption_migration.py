"""V2 工单 02：业务数据应用级加密与升级迁移（后端契约）。

验收切口（工单 02 验收清单）：
- 设置实例密码后，直接数据库连接读不到业务正文与 API Key；
- 迁移中断可安全重试、失败不丢数据且不开放混合状态写入；
- 锁定/重启清除派生密钥材料，重新解锁前不可读受保护正文；
- 应用日志与错误提示不含正文、模型输出、API Key 或完整敏感 URL。
"""

import os

import pymysql
from sqlalchemy.engine import make_url

PASSWORD = "correct-horse-battery-1"
SENTINEL_RESUME = "ZQ_SENTINEL_简历正文_9f3c"
SENTINEL_VERSION_NAME = "ZQ_SENTINEL_版本名_71ab"
SENTINEL_MODEL_NAME = "ZQ_SENTINEL_模型名_c4d2"
SENTINEL_API_KEY = "sk-zq-sentinel-api-key-88e1"


def _direct_db():
    """模拟攻击者的直连数据库通道（不经应用解密流程）。"""
    url = make_url(os.environ["DATABASE_URL"])
    return pymysql.connect(
        host=url.host or "127.0.0.1",
        port=url.port or 3306,
        user=url.username,
        password=url.password,
        database=url.database,
        charset="utf8mb4",
    )


async def test_password_setup_encrypts_existing_business_data(client):
    """设置密码触发迁移：既有简历正文在库内不可直读，应用层读回不变。"""
    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": f"你好，我是求职者。{SENTINEL_RESUME}", "version_name": SENTINEL_VERSION_NAME},
    )
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        "/api/instance/password",
        json={"password": PASSWORD, "confirmation": PASSWORD},
    )
    assert resp.status_code == 200, resp.text

    conn = _direct_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT raw_text, name FROM resume_versions")
            rows = cur.fetchall()
    finally:
        conn.close()
    assert rows, "迁移后应仍存在简历版本行"
    for raw_text, name in rows:
        assert SENTINEL_RESUME not in (raw_text or ""), "直连数据库读到了简历正文"
        assert SENTINEL_VERSION_NAME not in (name or ""), "直连数据库读到了版本名"

    resp = await client.get("/api/resume/current")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert SENTINEL_RESUME in body["resume"]["rawText"], "应用层解密读回应保持原文"


async def test_post_setup_writes_are_encrypted_at_rest(client):
    """设置密码后的新写入同样落库为密文，应用层读回不变（字段加密持续生效）。"""
    resp = await client.post(
        "/api/instance/password",
        json={"password": PASSWORD, "confirmation": PASSWORD},
    )
    assert resp.status_code == 200, resp.text

    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": f"设置密码后的新简历。{SENTINEL_RESUME}", "version_name": SENTINEL_VERSION_NAME},
    )
    assert resp.status_code == 200, resp.text

    conn = _direct_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT raw_text, name FROM resume_versions")
            rows = cur.fetchall()
    finally:
        conn.close()
    assert rows
    for raw_text, name in rows:
        assert SENTINEL_RESUME not in (raw_text or ""), "新写入的正文在库内必须是密文"
        assert SENTINEL_VERSION_NAME not in (name or ""), "新写入的版本名在库内必须是密文"

    current = (await client.get("/api/resume/current")).json()
    assert SENTINEL_RESUME in current["resume"]["rawText"]


async def test_model_config_and_history_migrated_to_ciphertext(client):
    """模型配置（名称/地址/模型名/API Key）与修改历史随迁移入密文保护。"""
    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": f"迁移对象简历。{SENTINEL_RESUME}", "version_name": "迁移对象"},
    )
    assert resp.status_code == 200, resp.text
    # 触发一次结构化保存以产生修改历史行（summary/state_json）
    current = (await client.get("/api/resume/current")).json()["resume"]
    resp = await client.put(
        "/api/resume/current/structured",
        json={
            "sections": [{"type": "skills", "entries": [f"技能：{SENTINEL_RESUME}"]}],
            "raw_revision": current["rawRevision"],
            "structure_revision": current["structureRevision"],
        },
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": SENTINEL_MODEL_NAME,
            "base_url": "http://127.0.0.1:9099/v1",
            "model_name": "migrate-model",
            "api_key": SENTINEL_API_KEY,
        },
    )
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        "/api/instance/password",
        json={"password": PASSWORD, "confirmation": PASSWORD},
    )
    assert resp.status_code == 200, resp.text

    conn = _direct_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT name, base_url, model_name, api_key_ciphertext FROM model_configs")
            configs = cur.fetchall()
            cur.execute("SELECT state_json FROM resume_edit_history")
            histories = cur.fetchall()
    finally:
        conn.close()
    assert configs
    for name, base_url, model_name, api_key_ciphertext in configs:
        assert SENTINEL_MODEL_NAME not in (name or "")
        assert "9099" not in (base_url or ""), "Base URL 在库内必须是密文"
        assert "migrate-model" not in (model_name or "")
        assert SENTINEL_API_KEY not in (api_key_ciphertext or ""), "API Key 明文不得出现在库内"
    assert histories
    for (state_json,) in histories:
        assert SENTINEL_RESUME not in (state_json or "")

    # 应用层读回：配置名解密正常，历史内容解密正常
    configs_api = (await client.get("/api/model-configs")).json()["configs"]
    assert [c["name"] for c in configs_api] == [SENTINEL_MODEL_NAME]
    history = (await client.get("/api/resume/current/history")).json()["history"]
    assert history, "结构化保存应产生修改历史"
    detail = (await client.get(f"/api/resume/current/history/{history[0]['id']}")).json()["entry"]
    assert SENTINEL_RESUME in str(detail["state"]), "历史状态应解密返回原文"


async def test_migration_failure_blocks_access_and_unlock_retries(client, monkeypatch):
    """迁移中断：不开放混合状态读写、原数据保持可恢复，解锁可安全重试至完成。"""
    from cryptography.fernet import Fernet

    import app.main as app_main
    from app import data_crypto

    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": f"中断迁移简历甲。{SENTINEL_RESUME}", "version_name": "中断甲"},
    )
    assert resp.status_code == 200, resp.text
    version_id = (await client.get("/api/resume-versions")).json()["selected_id"]
    resp = await client.post(
        f"/api/resume-versions/{version_id}/job-targets",
        json={"jd": f"岗位描述乙。{SENTINEL_RESUME}", "position_name": "中断乙"},
    )
    assert resp.status_code == 200, resp.text

    calls = {"count": 0}

    async def flaky_migration():
        calls["count"] += 1
        if calls["count"] == 1:
            # 模拟中断：只加密一行就失败（单事务语义下其余行保持原样）
            key = data_crypto.get_data_key()
            assert key is not None, "迁移开始前必须已建立字段密钥"
            conn = _direct_db()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT id, raw_text FROM resume_versions")
                    row = cur.fetchone()
                    assert row is not None
                    protected = data_crypto.CIPHER_PREFIX + Fernet(key).encrypt(row[1].encode("utf-8")).decode("ascii")
                    cur.execute("UPDATE resume_versions SET raw_text = %s WHERE id = %s", (protected, row[0]))
                    conn.commit()
            finally:
                conn.close()
            raise RuntimeError("注入的迁移中断")
        await real_migration()

    real_migration = app_main._perform_data_migration
    monkeypatch.setattr(app_main, "_perform_data_migration", flaky_migration)

    resp = await client.post(
        "/api/instance/password",
        json={"password": PASSWORD, "confirmation": PASSWORD},
    )
    assert resp.status_code == 500, resp.text
    assert resp.json()["error"] == "encryption_migration_failed"

    status = (await client.get("/api/instance/status")).json()
    assert status["initialized"] is True
    assert status["data_migration"] == "migrating"

    # 迁移未完成：新写入与敏感读取一律拒绝（不开放混合状态）
    blocked_write = await client.put("/api/resume/current", json={"raw_text": "迁移窗口的新写入"})
    assert blocked_write.status_code == 423
    assert blocked_write.json()["error"] == "encryption_migration_in_progress"
    blocked_read = await client.get("/api/resume/current")
    assert blocked_read.status_code == 423
    assert blocked_read.json()["error"] == "encryption_migration_in_progress"

    # 原数据可恢复：未处理的岗位目标仍是明文原文，已处理的简历行是密文
    conn = _direct_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT raw_text FROM resume_versions")
            raw_texts = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT jd FROM job_targets")
            jds = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()
    assert all(SENTINEL_RESUME not in (value or "") for value in raw_texts)
    assert any(SENTINEL_RESUME in (value or "") for value in jds), "失败后未处理行必须保持原样"

    # 解锁触发重试 → 迁移完成，全部密文且应用层读回原文
    resp = await client.post("/api/instance/unlock", json={"password": PASSWORD})
    assert resp.status_code == 200, resp.text
    status = (await client.get("/api/instance/status")).json()
    assert status["data_migration"] == "done"
    assert calls["count"] == 2

    conn = _direct_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT raw_text FROM resume_versions")
            raw_texts = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT jd, position_name FROM job_targets")
            targets = cur.fetchall()
    finally:
        conn.close()
    assert all(SENTINEL_RESUME not in (value or "") for value in raw_texts)
    for jd, position_name in targets:
        assert SENTINEL_RESUME not in (jd or "")
        assert "中断乙" not in (position_name or "")

    current = (await client.get("/api/resume/current")).json()
    assert "中断迁移简历甲" in current["resume"]["rawText"]
    target_list = (await client.get(f"/api/resume-versions/{version_id}/job-targets")).json()
    # 列表可能是 dict 或 list，兼容两种形状
    targets_payload = target_list.get("targets", target_list if isinstance(target_list, list) else [])
    assert any(SENTINEL_RESUME in (t.get("jd") or "") for t in targets_payload)


async def test_lock_clears_key_material_and_blocks_protected_reads(client):
    """锁定即清除派生密钥；重新解锁前读不到受保护正文（验收 4）。"""
    from app import data_crypto

    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": f"锁定保护简历。{SENTINEL_RESUME}", "version_name": "锁定版本"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/instance/password",
        json={"password": PASSWORD, "confirmation": PASSWORD},
    )
    assert resp.status_code == 200, resp.text
    assert data_crypto.has_data_key(), "解锁状态应持有字段密钥"

    locked = await client.post("/api/instance/lock")
    assert locked.status_code == 200, locked.text
    assert not data_crypto.has_data_key(), "锁定必须清除字段密钥材料"

    blocked = await client.get("/api/resume/current")
    assert blocked.status_code == 423
    assert blocked.json()["error"] == "instance_locked"
    # 错误提示不夹带业务正文
    assert SENTINEL_RESUME not in blocked.text

    # 库内始终是密文（锁定不改变落库形态）
    conn = _direct_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT raw_text FROM resume_versions")
            rows = cur.fetchall()
    finally:
        conn.close()
    assert all(SENTINEL_RESUME not in (r[0] or "") for r in rows)

    resp = await client.post("/api/instance/unlock", json={"password": PASSWORD})
    assert resp.status_code == 200
    assert data_crypto.has_data_key(), "解锁应恢复字段密钥"
    current = (await client.get("/api/resume/current")).json()
    assert "锁定保护简历" in current["resume"]["rawText"]


async def test_restart_clears_key_material_and_requires_reunlock():
    """模拟进程重启：两轮 lifespan，密钥材料清空、须重新解锁才能读正文（验收 4）。"""
    from httpx import ASGITransport, AsyncClient

    from conftest import TABLES

    from app import data_crypto
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in TABLES:
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.put(
                "/api/resume/current",
                json={"raw_text": f"重启保护简历。{SENTINEL_RESUME}", "version_name": "重启版本"},
            )
            assert resp.status_code == 200, resp.text
            resp = await c.post(
                "/api/instance/password",
                json={"password": PASSWORD, "confirmation": PASSWORD},
            )
            assert resp.status_code == 200, resp.text
            assert data_crypto.has_data_key()

    # lifespan 退出 = 进程关停：密钥材料必须清空
    assert not data_crypto.has_data_key(), "进程退出必须清除字段密钥"

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            assert not data_crypto.has_data_key(), "重启后不得残留字段密钥"
            status = (await c.get("/api/instance/status")).json()
            assert status["initialized"] is True
            assert status["locked"] is True
            assert status["data_migration"] == "done"

            blocked = await c.get("/api/resume/current")
            assert blocked.status_code == 423

            # 库内仍为密文
            conn_db = _direct_db()
            try:
                with conn_db.cursor() as cur:
                    cur.execute("SELECT raw_text FROM resume_versions")
                    rows = cur.fetchall()
            finally:
                conn_db.close()
            assert all(SENTINEL_RESUME not in (r[0] or "") for r in rows)

            resp = await c.post("/api/instance/unlock", json={"password": PASSWORD})
            assert resp.status_code == 200
            assert data_crypto.has_data_key()
            current = (await c.get("/api/resume/current")).json()
            assert "重启保护简历" in current["resume"]["rawText"]


# ---------------------------------------------------------------------------
# 日志与错误提示脱敏（验收 6）
# ---------------------------------------------------------------------------


def test_scrub_text_redacts_keys_urls_and_ciphertext():
    """脱敏规则：密文、API Key 形态串、URL 查询串不得出现在日志文本里。"""
    from app.log_scrub import scrub_text

    scrubbed = scrub_text(
        "request failed key=sk-zq-sentinel-api-key-88e1 "
        "url=http://127.0.0.1:9099/v1/chat/completions?token=secret123 "
        "stored=ENC1$gAAAAABlZzZz " + SENTINEL_RESUME
    )
    assert "sk-zq-sentinel-api-key-88e1" not in scrubbed
    assert "token=secret123" not in scrubbed
    assert "ENC1$gAAAAABlZzZz" not in scrubbed
    assert "<redacted-key>" in scrubbed
    assert "?<redacted>" in scrubbed


def test_log_record_factory_scrubs_sensitive_patterns(caplog):
    """工厂级脱敏对任意日志器生效（含 uvicorn/httpx），测试与生产同路径。"""
    import logging

    with caplog.at_level(logging.DEBUG):
        logging.getLogger("some.component").info(
            "Bearer sk-zq-sentinel-api-key-88e1 to http://127.0.0.1:9099/v1?api_key=xyz123456"
        )
    text = caplog.text
    assert "sk-zq-sentinel-api-key-88e1" not in text
    assert "api_key=xyz123456" not in text


async def test_journey_logs_and_error_bodies_leak_no_content(client, caplog):
    """完整旅程中日志与错误响应不夹带简历正文、模型配置名、API Key（验收 6）。"""
    import logging

    with caplog.at_level(logging.DEBUG):
        resp = await client.put(
            "/api/resume/current",
            json={"raw_text": f"日志旅程简历。{SENTINEL_RESUME}", "version_name": "日志版本"},
        )
        assert resp.status_code == 200, resp.text
        resp = await client.post(
            "/api/model-configs",
            json={
                "name": SENTINEL_MODEL_NAME,
                "base_url": "http://127.0.0.1:9099/v1",
                "model_name": "log-model",
                "api_key": SENTINEL_API_KEY,
            },
        )
        assert resp.status_code == 200, resp.text
        resp = await client.post(
            "/api/instance/password",
            json={"password": PASSWORD, "confirmation": PASSWORD},
        )
        assert resp.status_code == 200, resp.text
        await client.post("/api/instance/lock")
        # 锁定后的错误响应：只有固定文案，无业务内容
        blocked = await client.get("/api/resume/current")
        assert blocked.status_code == 423
        wrong = await client.post("/api/instance/unlock", json={"password": "wrong-password-x"})
        assert wrong.status_code == 401

    for sentinel in (SENTINEL_RESUME, SENTINEL_MODEL_NAME, SENTINEL_API_KEY):
        assert sentinel not in caplog.text, f"日志中出现了敏感内容：{sentinel}"
        assert sentinel not in blocked.text
        assert sentinel not in wrong.text


# ---------------------------------------------------------------------------
# 密码更换：信封重封装，数据保持可读（工单 02 与规格 US13/14 衔接）
# ---------------------------------------------------------------------------


async def test_password_change_rewraps_key_and_data_stays_readable(client):
    """更换密码只重封装字段密钥：新密码可解锁读回原文，旧密码失效。"""
    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": f"换密简历。{SENTINEL_RESUME}", "version_name": "换密版本"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/instance/password",
        json={"password": PASSWORD, "confirmation": PASSWORD},
    )
    assert resp.status_code == 200, resp.text

    new_password = "another-strong-pass-2"
    resp = await client.put(
        "/api/instance/password",
        json={"current_password": PASSWORD, "new_password": new_password, "confirmation": new_password},
    )
    assert resp.status_code == 200, resp.text

    await client.post("/api/instance/lock")
    old = await client.post("/api/instance/unlock", json={"password": PASSWORD})
    assert old.status_code == 401, "旧密码不得再解锁"
    fresh = await client.post("/api/instance/unlock", json={"password": new_password})
    assert fresh.status_code == 200, fresh.text

    current = (await client.get("/api/resume/current")).json()
    assert "换密简历" in current["resume"]["rawText"]

    # 库内仍是密文（换密不落明文）
    conn = _direct_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT raw_text FROM resume_versions")
            rows = cur.fetchall()
    finally:
        conn.close()
    assert all(SENTINEL_RESUME not in (r[0] or "") for r in rows)


async def test_password_change_rewrap_failure_preserves_old_state(client, monkeypatch):
    """重封装中途失败（注入异常）：单行事务回滚，旧密码与数据保持完全可用。"""
    from fastapi import HTTPException

    from app import data_crypto

    resp = await client.put(
        "/api/resume/current",
        json={"raw_text": f"换密中断简历。{SENTINEL_RESUME}", "version_name": "换密中断"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/instance/password",
        json={"password": PASSWORD, "confirmation": PASSWORD},
    )
    assert resp.status_code == 200, resp.text

    # 注入点：信封重封装读取字段密钥时失败（密码材料已暂存、尚未提交）
    real_get_key = data_crypto.get_data_key

    def boom() -> bytes:
        raise HTTPException(status_code=500, detail="注入的重封装失败")

    monkeypatch.setattr(data_crypto, "get_data_key", boom)
    resp = await client.put(
        "/api/instance/password",
        json={
            "current_password": PASSWORD,
            "new_password": "another-strong-pass-7",
            "confirmation": "another-strong-pass-7",
        },
    )
    monkeypatch.setattr(data_crypto, "get_data_key", real_get_key)
    assert resp.status_code == 500, resp.text
    assert "注入的重封装失败" in resp.text

    # 旧状态完整：旧密码可解锁、数据可读
    await client.post("/api/instance/lock")
    old = await client.post("/api/instance/unlock", json={"password": PASSWORD})
    assert old.status_code == 200, "重封装失败后旧密码必须仍可解锁"
    fresh = await client.get("/api/resume/current")
    assert fresh.status_code == 200
    assert "换密中断简历" in fresh.json()["resume"]["rawText"]

    # 新密码未生效
    await client.post("/api/instance/lock")
    new = await client.post("/api/instance/unlock", json={"password": "another-strong-pass-7"})
    assert new.status_code == 401, "失败的更换不得启用新密码"
