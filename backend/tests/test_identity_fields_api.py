# -*- coding: utf-8 -*-
"""工单 04：身份资料 API 契约（手动 CRUD、校验、不自动提取、清空/锁定生命周期）。

切口是 HTTP 契约：
- `/api/identity-fields` 的列表/创建/编辑/删除——身份资料只由可信使用者
  手动维护（工单 04 AC1/AC2 的 API 侧）；
- 预览端点按次放行并报告实际外发字段（AC4/AC5）；
- 应用级加密、清空与实例锁定遵守数据生命周期（AC6）。
"""

from __future__ import annotations

import os

import pymysql
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import make_url

PASSWORD = "correct-horse-battery-1"


@pytest_asyncio.fixture
async def client():
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in (
            "instance_lock",
            "generation_tasks",
            "optimization_records",
            "diagnosis_records",
            "matching_records",
            "ats_records",
            "model_configs",
            "current_resume",
            "resume_versions",
            "job_targets",
            "resume_edit_history",
            "resume_source_files",
            "identity_fields",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _direct_db():
    """模拟直连数据库通道（不经应用解密流程）。"""
    url = make_url(os.environ["DATABASE_URL"])
    return pymysql.connect(
        host=url.host or "127.0.0.1",
        port=url.port or 3306,
        user=url.username,
        password=url.password,
        database=url.database,
        charset="utf8mb4",
    )


async def _create(client: AsyncClient, kind: str, value: str, label: str | None = None) -> dict:
    payload: dict = {"kind": kind, "value": value}
    if label is not None:
        payload["label"] = label
    resp = await client.post("/api/identity-fields", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["field"]


class TestCrud:
    async def test_create_and_list_returns_fields_with_labels(self, client: AsyncClient) -> None:
        await _create(client, "name", "张三")
        await _create(client, "phone", "13800000000")
        resp = await client.get("/api/identity-fields")
        assert resp.status_code == 200
        fields = resp.json()["fields"]
        assert [f["kind"] for f in fields] == ["name", "phone"]
        assert [f["label"] for f in fields] == ["姓名", "电话"]
        assert fields[0]["value"] == "张三"
        assert fields[0]["id"] > 0

    async def test_update_value_roundtrip(self, client: AsyncClient) -> None:
        field = await _create(client, "email", "old@example.com")
        resp = await client.put(f"/api/identity-fields/{field['id']}", json={"value": "new@example.com"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["field"]["value"] == "new@example.com"
        listed = (await client.get("/api/identity-fields")).json()["fields"]
        assert listed[0]["value"] == "new@example.com"

    async def test_delete_removes_field(self, client: AsyncClient) -> None:
        field = await _create(client, "address", "北京市海淀区")
        resp = await client.delete(f"/api/identity-fields/{field['id']}")
        assert resp.status_code in (200, 204), resp.text
        assert (await client.get("/api/identity-fields")).json()["fields"] == []

    async def test_delete_missing_field_404(self, client: AsyncClient) -> None:
        resp = await client.delete("/api/identity-fields/9999")
        assert resp.status_code == 404

    async def test_update_missing_field_404(self, client: AsyncClient) -> None:
        resp = await client.put("/api/identity-fields/9999", json={"value": "x"})
        assert resp.status_code == 404

    async def test_multiple_fields_same_kind_allowed(self, client: AsyncClient) -> None:
        await _create(client, "phone", "13800000000")
        await _create(client, "phone", "010-12345678")
        fields = (await client.get("/api/identity-fields")).json()["fields"]
        assert len(fields) == 2


class TestValidation:
    async def test_invalid_kind_rejected(self, client: AsyncClient) -> None:
        resp = await client.post("/api/identity-fields", json={"kind": "salary", "value": "100万"})
        assert resp.status_code == 422, resp.text

    async def test_empty_value_rejected(self, client: AsyncClient) -> None:
        resp = await client.post("/api/identity-fields", json={"kind": "name", "value": "   "})
        assert resp.status_code in (400, 422), resp.text

    async def test_other_kind_requires_label(self, client: AsyncClient) -> None:
        resp = await client.post("/api/identity-fields", json={"kind": "other", "value": "WX"})
        assert resp.status_code in (400, 422), resp.text

    async def test_other_kind_uses_custom_label(self, client: AsyncClient) -> None:
        field = await _create(client, "other", "wx_zhangsan", label="微信")
        assert field["label"] == "微信"
        fields = (await client.get("/api/identity-fields")).json()["fields"]
        assert fields[0]["label"] == "微信"


class TestNoAutoExtraction:
    async def test_resume_save_and_parse_creates_no_identity_fields(self, client: AsyncClient) -> None:
        """简历保存/解析绝不自动写入身份资料（工单 04 AC2）。"""
        resp = await client.put(
            "/api/resume/current",
            json={
                "raw_text": ("张三\n电话：13800000000\n邮箱：zhangsan@example.com\n住址：北京市海淀区\n后端开发工程师"),
                "version_name": "投递简历",
            },
        )
        assert resp.status_code == 200, resp.text
        resp = await client.post("/api/resume/current/parse", json={})
        assert resp.status_code == 200, resp.text
        fields = (await client.get("/api/identity-fields")).json()["fields"]
        assert fields == [], "简历解析不得自动创建身份资料字段"


class TestPreviewRelease:
    async def test_preview_defaults_to_filtering_everything(self, client: AsyncClient) -> None:
        await _create(client, "name", "张三")
        await _create(client, "phone", "13800000000")
        resp = await client.post("/api/identity-fields/preview", json={"allowed_ids": []})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["released"] == []
        assert set(body["filtered"]) == set(f["id"] for f in body["fields"])
        assert "张三" not in body["text"]
        assert "13800000000" not in body["text"]
        assert all(not f["released"] for f in body["fields"])

    async def test_preview_per_field_allowlist_reports_released(self, client: AsyncClient) -> None:
        name = await _create(client, "name", "张三")
        phone = await _create(client, "phone", "13800000000")
        resp = await client.post("/api/identity-fields/preview", json={"allowed_ids": [phone["id"]]})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["released"] == [phone["id"]]
        assert body["filtered"] == [name["id"]]
        assert "13800000000" in body["text"]
        assert "张三" not in body["text"]
        by_id = {f["id"]: f for f in body["fields"]}
        assert by_id[phone["id"]]["released"] is True
        assert by_id[name["id"]]["released"] is False

    async def test_preview_unknown_allowed_ids_are_ignored(self, client: AsyncClient) -> None:
        await _create(client, "email", "zhangsan@example.com")
        resp = await client.post("/api/identity-fields/preview", json={"allowed_ids": [424242]})
        assert resp.status_code == 200, resp.text
        assert resp.json()["released"] == []


class TestLifecycle:
    async def test_identity_value_encrypted_at_rest_after_password(self, client: AsyncClient) -> None:
        """设置实例密码后，身份资料值直连数据库不可读（AC6 应用级加密）。"""
        sentinel = "ZQ_SENTINEL_身份值_9f3c"
        resp = await client.post("/api/instance/password", json={"password": PASSWORD, "confirmation": PASSWORD})
        assert resp.status_code == 200, resp.text
        await _create(client, "name", sentinel)

        conn = _direct_db()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT value FROM identity_fields")
                rows = cur.fetchall()
        finally:
            conn.close()
        assert rows, "应存在身份资料行"
        for (raw_value,) in rows:
            assert sentinel not in (raw_value or ""), "直连数据库读到了身份资料值"
            assert (raw_value or "").startswith("ENC1$"), "值应为字段密文"

        listed = (await client.get("/api/identity-fields")).json()["fields"]
        assert listed[0]["value"] == sentinel, "应用层解密读回应保持原文"

    async def test_locked_instance_rejects_identity_routes(self, client: AsyncClient) -> None:
        await _create(client, "name", "张三")
        resp = await client.post("/api/instance/password", json={"password": PASSWORD, "confirmation": PASSWORD})
        assert resp.status_code == 200, resp.text
        resp = await client.post("/api/instance/lock")
        assert resp.status_code == 200, resp.text
        assert (await client.get("/api/identity-fields")).status_code == 423
        assert (await client.post("/api/identity-fields", json={"kind": "name", "value": "李四"})).status_code == 423

    async def test_clear_all_removes_identity_fields(self, client: AsyncClient) -> None:
        await _create(client, "name", "张三")
        await _create(client, "phone", "13800000000")
        resp = await client.delete("/api/clear-all")
        assert resp.status_code == 200, resp.text
        assert (await client.get("/api/identity-fields")).json()["fields"] == []
