"""导出端点 HTTP 契约测试（工单 06）：POST /api/exports/resume-document。

覆盖：当前结构化简历与全文优化记录 → PDF/DOCX 文件响应；
过期结构化内容、单条优化记录、诊断记录、缺失记录与非法格式的拒绝行为。
"""

from __future__ import annotations

import io
import json

import docx as python_docx
from pypdf import PdfReader

RAW_RESUME = """## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜工程师
- 负责服务开发
"""


async def seed_resume(client) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": "导出验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def selected_version_id(client) -> int:
    resp = await client.get("/api/resume-versions")
    assert resp.status_code == 200, resp.text
    return resp.json()["selected_id"]


async def seed_optimization_record(client, operation_type: str, output_text: str) -> str:
    """直接播种优化记录（arrangement），归属当前选中简历版本。"""
    from app.main import OptimizationRecordRow, SessionFactory

    resume_id = await selected_version_id(client)
    async with SessionFactory() as session:
        row = OptimizationRecordRow(
            id=f"export-seed-{operation_type}",
            task_id=f"export-seed-task-{operation_type}",
            resume_id=resume_id,
            operation_type=operation_type,
            raw_revision=1,
            input_snapshot=json.dumps({"scope": "seed"}, ensure_ascii=False),
            output_text=output_text,
            config_revision=1,
            structure_revision=1,
        )
        session.add(row)
        await session.commit()
        return row.id


async def export_document(client, payload: dict):
    return await client.post("/api/exports/resume-document", json=payload)


async def test_current_resume_exports_pdf_and_docx(client):
    resume = await seed_resume(client)

    resp = await export_document(client, {"format": "pdf", "source": "current_resume"})
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/pdf")
    assert resp.content[:5] == b"%PDF-"
    assert "attachment" in resp.headers.get("content-disposition", "")

    resp = await export_document(client, {"format": "docx", "source": "current_resume"})
    assert resp.status_code == 200, resp.text
    assert resp.content[:2] == b"PK"
    document = python_docx.Document(io.BytesIO(resp.content))
    assert document.tables == []
    texts = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert "当前结构化简历" in texts
    assert "导出验收简历" in texts
    assert "教育经历" in texts
    assert "星河大学｜计算机科学与技术｜2018-2022" in texts
    assert "负责服务开发" in texts
    assert resume["parseStatus"] == "parsed"


async def test_stale_structured_content_cannot_be_exported(client):
    await seed_resume(client)
    # 修改原文 → 结构化内容过期
    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW_RESUME + "\n\n新编辑的原文行"})
    assert resp.status_code == 200, resp.text

    resp = await export_document(client, {"format": "pdf", "source": "current_resume"})
    assert resp.status_code == 409, resp.text
    resp = await export_document(client, {"format": "docx", "source": "current_resume"})
    assert resp.status_code == 409, resp.text


async def test_changed_raw_text_makes_structure_unparsed_and_unexportable(client):
    await seed_resume(client)
    # 修改原文 → 结构化内容过期且未重新解析
    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW_RESUME + "\n\n新编辑的原文行"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["resume"]["parseStatus"] == "not_parsed"

    resp = await export_document(client, {"format": "docx", "source": "current_resume"})
    assert resp.status_code == 409, resp.text


async def test_full_optimization_record_exports_and_entry_record_is_rejected(client):
    await seed_resume(client)
    full_id = await seed_optimization_record(
        client, "full_resume_polish", "## 工作经历\n\n星河科技｜工程师\n- 全文润色后的结果"
    )
    entry_id = await seed_optimization_record(client, "entry_optimization", "单条优化结果文本")

    resp = await export_document(client, {"format": "docx", "source": "full_optimization", "record_id": full_id})
    assert resp.status_code == 200, resp.text
    document = python_docx.Document(io.BytesIO(resp.content))
    texts = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert "全文润色后的结果" in texts
    assert "导出验收简历" in texts

    resp = await export_document(client, {"format": "pdf", "source": "full_optimization", "record_id": full_id})
    assert resp.status_code == 200, resp.text
    reader = PdfReader(io.BytesIO(resp.content))
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "导出验收简历" in extracted.replace(" ", "")

    # 单条优化记录不提供 PDF/DOCX，避免被误认为完整简历
    resp = await export_document(client, {"format": "pdf", "source": "full_optimization", "record_id": entry_id})
    assert resp.status_code == 409, resp.text
    resp = await export_document(client, {"format": "docx", "source": "full_optimization", "record_id": entry_id})
    assert resp.status_code == 409, resp.text


async def test_diagnosis_record_id_is_not_exportable(client):
    await seed_resume(client)
    resp = await export_document(
        client, {"format": "pdf", "source": "full_optimization", "record_id": "diagnosis-record-x"}
    )
    assert resp.status_code == 404, resp.text


async def test_invalid_format_or_source_rejected(client):
    await seed_resume(client)
    resp = await export_document(client, {"format": "txt", "source": "current_resume"})
    assert resp.status_code == 422, resp.text
    resp = await export_document(client, {"format": "pdf", "source": "single_optimization"})
    assert resp.status_code == 422, resp.text
    resp = await export_document(client, {"format": "pdf", "source": "current_resume", "record_id": "whatever"})
    # current_resume 忽略 record_id，格式合法即可导出
    assert resp.status_code == 200, resp.text


async def test_export_without_any_version_is_404(client):
    resp = await export_document(client, {"format": "pdf", "source": "current_resume"})
    assert resp.status_code == 404, resp.text
