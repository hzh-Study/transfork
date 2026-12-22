# -*- coding: utf-8 -*-
"""工单 05：PDF/.docx 导入 API 验收（issue 05 各条的后端可观察行为）。

切口是 HTTP 契约：multipart 导入 → 仅成功后创建并选中新版本；
失败路径 422 且不建版本、不改已有数据；保留源文件的查看/下载/单独删除
与版本删除、清空数据的级联。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest_asyncio.fixture
async def client():
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in (
            "instance_lock",
            "generation_tasks",
            "optimization_records",
            "diagnosis_records",
            "model_configs",
            "current_resume",
            "resume_versions",
            "resume_source_files",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


async def import_file(
    client: AsyncClient,
    filename: str,
    data: bytes,
    *,
    keep_source: bool = False,
    version_name: str | None = None,
) -> dict:
    form: dict[str, str] = {"keep_source": "true" if keep_source else "false"}
    if version_name is not None:
        form["version_name"] = version_name
    return await client.post(
        "/api/resume-versions/import",
        files={"file": (filename, data, "application/octet-stream")},
        data=form,
    )


async def create_version(client: AsyncClient, name: str) -> dict:
    resp = await client.post("/api/resume-versions", json={"name": name})
    assert resp.status_code == 200, resp.text
    return resp.json()["version"]


async def save_first_resume(client: AsyncClient, raw_text: str, version_name: str) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


class TestImportSuccess:
    async def test_import_pdf_creates_parsed_selected_version(self, client: AsyncClient) -> None:
        resp = await import_file(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        version = body["version"]
        resume = body["resume"]
        # 默认版本名取文件名（去扩展名），创建后自动选中
        assert version["name"] == "resume_text"
        assert version["is_selected"] is True
        assert version["is_blank"] is False
        assert resume["parseStatus"] == "parsed"
        assert "John Doe - Software Engineer" in resume["rawText"]
        sections = resume["sections"]
        assert isinstance(sections, list) and sections
        versions = (await client.get("/api/resume-versions")).json()
        assert versions["selected_id"] == version["id"]
        assert len(versions["versions"]) == 1

    async def test_import_docx_parses_markdown_sections(self, client: AsyncClient) -> None:
        resp = await import_file(client, "resume_text.docx", fixture_bytes("resume_text.docx"))
        assert resp.status_code == 200, resp.text
        resume = resp.json()["resume"]
        titles = [section["title"] for section in resume["sections"]]
        assert "个人基础信息" in titles
        assert "工作经历" in titles
        work = next(section for section in resume["sections"] if section["type"] == "work_experience")
        assert any("星河科技" in entry for entry in work["entries"])

    async def test_version_name_override(self, client: AsyncClient) -> None:
        resp = await import_file(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"), version_name="前端投递版")
        assert resp.status_code == 200, resp.text
        assert resp.json()["version"]["name"] == "前端投递版"

    async def test_import_does_not_touch_existing_version(self, client: AsyncClient) -> None:
        existing = await save_first_resume(client, "## 技能清单\n\n原有内容", "原有版本")
        resp = await import_file(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"))
        assert resp.status_code == 200, resp.text
        # 新版本被选中；旧版本原文与结构不变（切回旧版本读取验证）
        versions = (await client.get("/api/resume-versions")).json()
        assert len(versions["versions"]) == 2
        old = next(v for v in versions["versions"] if v["name"] == "原有版本")
        assert old["is_stale"] is False
        current = (await client.get("/api/resume/current")).json()["resume"]
        assert current["rawText"].startswith("John Doe - Software Engineer")
        switched = await client.post(f"/api/resume-versions/{old['id']}/select")
        assert switched.status_code == 200
        restored = (await client.get("/api/resume/current")).json()["resume"]
        assert restored["rawText"] == existing["rawText"]
        assert restored["parseStatus"] == existing["parseStatus"]


class TestRejections:
    @pytest.mark.parametrize(
        ("filename", "fixture", "fragment"),
        [
            ("resume_old.doc", "resume_old.doc", ".doc"),
            ("notes.txt", None, "PDF"),
            ("locked.pdf", "encrypted.pdf", None),
            ("scanned.pdf", "scanned_image.pdf", "扫描"),
            ("empty.docx", "empty.docx", None),
        ],
    )
    async def test_rejected_files_return_422_without_creating_version(
        self, client: AsyncClient, filename: str, fixture: str | None, fragment: str | None
    ) -> None:
        await create_version(client, "既有版本")
        data = fixture_bytes(fixture) if fixture else b"plain text notes"
        resp = await import_file(client, filename, data)
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert detail
        if fragment:
            assert fragment in detail
        versions = (await client.get("/api/resume-versions")).json()
        assert [v["name"] for v in versions["versions"]] == ["既有版本"]
        assert versions["selected_id"] == versions["versions"][0]["id"]

    async def test_oversize_file_rejected(self, client: AsyncClient) -> None:
        from app.file_import import MAX_IMPORT_BYTES

        resp = await import_file(client, "huge.pdf", b"%PDF-1.4\n" + b"0" * (MAX_IMPORT_BYTES + 1))
        assert resp.status_code == 422, resp.text
        assert "20 MB" in resp.json()["detail"]
        versions = (await client.get("/api/resume-versions")).json()
        assert versions["versions"] == []


class TestKeepSource:
    async def test_keep_source_persisted_and_downloadable(self, client: AsyncClient) -> None:
        data = fixture_bytes("resume_text.pdf")
        resp = await import_file(client, "resume_text.pdf", data, keep_source=True)
        assert resp.status_code == 200, resp.text
        version_id = resp.json()["version"]["id"]

        info = await client.get(f"/api/resume-versions/{version_id}/source-file")
        assert info.status_code == 200, info.text
        source = info.json()["source_file"]
        assert source["filename"] == "resume_text.pdf"
        assert source["size"] == len(data)

        content = await client.get(f"/api/resume-versions/{version_id}/source-file/content")
        assert content.status_code == 200
        assert content.content == data
        assert "resume_text.pdf" in content.headers.get("content-disposition", "")

    async def test_source_file_not_persisted_by_default(self, client: AsyncClient) -> None:
        resp = await import_file(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"))
        version_id = resp.json()["version"]["id"]
        info = await client.get(f"/api/resume-versions/{version_id}/source-file")
        assert info.status_code == 404

    async def test_source_file_deleted_individually(self, client: AsyncClient) -> None:
        resp = await import_file(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"), keep_source=True)
        version_id = resp.json()["version"]["id"]
        deleted = await client.delete(f"/api/resume-versions/{version_id}/source-file")
        assert deleted.status_code == 200, deleted.text
        assert (await client.get(f"/api/resume-versions/{version_id}/source-file")).status_code == 404
        # 单独删除源文件不影响版本本身
        versions = (await client.get("/api/resume-versions")).json()
        assert len(versions["versions"]) == 1

    async def test_version_deletion_cascades_source_file(self, client: AsyncClient) -> None:
        await create_version(client, "锚点版本")
        resp = await import_file(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"), keep_source=True)
        version_id = resp.json()["version"]["id"]
        impact = (await client.get(f"/api/resume-versions/{version_id}/deletion-impact")).json()
        assert impact["source_file"] is True
        deleted = await client.delete(f"/api/resume-versions/{version_id}")
        assert deleted.status_code == 200, deleted.text
        info = await client.get(f"/api/resume-versions/{version_id}/source-file")
        assert info.status_code == 404

    async def test_clear_all_removes_source_files(self, client: AsyncClient) -> None:
        resp = await import_file(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"), keep_source=True)
        version_id = resp.json()["version"]["id"]
        cleared = await client.delete("/api/clear-all")
        assert cleared.status_code == 200, cleared.text
        assert (await client.get(f"/api/resume-versions/{version_id}/source-file")).status_code == 404
