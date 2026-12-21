"""工单 12：ATS 版式检测的后端可观察行为（HTTP 契约）。

切口是 HTTP 契约：
- POST /api/ats/checks              默认用保留源文件；source 显式三选一
- POST /api/ats/checks/temp-file    本次临时文件（读一次、不持久化、隐私说明）
- GET  /api/ats/records(+/{id})     记录显示来源类型与名称；源文件删除 → 旧记录标记
- POST /api/ats/suggestions/apply   版式问题无写回入口；文本整改沿用工单 11 流程
- POST /api/exports/ats-record      PDF 导出含来源
以及：版式检测零外发、不建任务、不进结果列表；无版式来源时版式项「无法检测」。
"""

from __future__ import annotations

import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"

RAW_MESSY = """## 个人信息

联系电话：138-0000-0000

## 教育经历

星河大学｜2018年9月-2022年6月

## 工作经历

星河科技｜资深工程师
- 于2020/3-2021/5带队🚀

## 技能清单

Python、**FastAPI**
"""


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


async def seed_resume(client, raw_text: str = RAW_MESSY, version_name: str = "版式检测验收") -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def import_file(client, filename: str, data: bytes, *, keep_source: bool, version_name: str) -> dict:
    form = {"keep_source": "true" if keep_source else "false", "version_name": version_name}
    resp = await client.post(
        "/api/resume-versions/import",
        files={"file": (filename, data, "application/octet-stream")},
        data=form,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["version"]


async def selected_version_id(client) -> int:
    resp = await client.get("/api/resume-versions")
    assert resp.status_code == 200, resp.text
    versions = resp.json()["versions"]
    return next(v["id"] for v in versions if v["is_selected"])


async def run_check(client, payload: dict | None = None) -> dict:
    resp = await client.post("/api/ats/checks", json=payload) if payload else await client.post("/api/ats/checks")
    assert resp.status_code == 200, resp.text
    return resp.json()["record"]


async def run_temp_check(client, filename: str, data: bytes) -> dict:
    resp = await client.post(
        "/api/ats/checks/temp-file",
        files={"file": (filename, data, "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["record"]


async def get_history(client) -> list[dict]:
    resp = await client.get("/api/resume/current/history")
    assert resp.status_code == 200, resp.text
    return resp.json()["history"]


def dimension(analysis: dict, key: str) -> dict:
    return next(d for d in analysis["dimensions"] if d["key"] == key)


def item(analysis: dict, dimension_key: str, item_key: str) -> dict:
    return next(i for i in dimension(analysis, dimension_key)["items"] if i["key"] == item_key)


# ---------------------------------------------------------------------------
# 来源选择：默认保留源文件 → 临时文件 → 纯文本回退
# ---------------------------------------------------------------------------


async def test_default_check_uses_retained_source_and_shows_it(client):
    await import_file(
        client,
        "layout_table.docx",
        fixture_bytes("layout_table.docx"),
        keep_source=True,
        version_name="保留源文件版式",
    )
    record = await run_check(client)

    assert record["source_kind"] == "retained"
    assert record["source_name"] == "layout_table.docx"
    assert record["source"] == {
        "kind": "retained",
        "label": "保留源文件：layout_table.docx",
        "name": "layout_table.docx",
    }
    assert record["source_stale"] is False
    assert record["input_stale"] is False

    # 版式项因保留源文件而可检测：表格有风险、字体/字号/分栏通过
    tables = item(record["analysis"], "special_elements", "tables")
    assert tables["status"] == "detectable"
    assert tables["score"] == 0
    assert tables["evidence"] == ["发现表格 1 个，ATS 难以解析表格内容"]
    font = dimension(record["analysis"], "font_layout")
    assert font["status"] == "detectable"
    assert font["score"] == 100.0

    # 记录列表显示来源类型与名称
    listed = await client.get("/api/ats/records")
    assert listed.status_code == 200, listed.text
    first = listed.json()["records"][0]
    assert first["source_kind"] == "retained"
    assert first["source_name"] == "layout_table.docx"
    assert "保留源文件" in first["source"]["label"]


async def test_explicit_source_selection_and_fallbacks(client):
    # 无保留源文件：auto → 纯文本；显式 retained → 409 明确原因
    await seed_resume(client, version_name="来源选择")
    record = await run_check(client)
    assert record["source"] == {"kind": "text_only", "label": "当前结构化简历 + 未识别内容"}
    assert record["source_kind"] == "text_only"
    assert record["source_name"] is None
    # 无可检测版式来源 → 版式项明确「无法检测」
    for dim_key, item_key in (
        ("font_layout", "font_family"),
        ("special_elements", "images"),
        ("special_elements", "tables"),
    ):
        entry = item(record["analysis"], dim_key, item_key)
        assert entry["status"] == "undetectable"
        assert entry["score"] is None
        assert entry["guidance"]

    resp = await client.post("/api/ats/checks", json={"source": "retained"})
    assert resp.status_code == 409, resp.text
    assert "未保留导入源文件" in resp.json()["detail"]

    # 显式纯文本：即使之后有了保留源文件也走纯文本
    await import_file(
        client,
        "layout_image.pdf",
        fixture_bytes("layout_image.pdf"),
        keep_source=True,
        version_name="有源文件的版本",
    )
    text_only = await run_check(client, {"source": "text_only"})
    assert text_only["source_kind"] == "text_only"
    assert text_only["analysis"]["source"] == {"kind": "text_only", "label": "当前结构化简历 + 未识别内容"}
    # 纯文本来源下图片项仍无法检测
    assert item(text_only["analysis"], "special_elements", "images")["status"] == "undetectable"

    explicit_retained = await run_check(client, {"source": "retained"})
    assert explicit_retained["source_kind"] == "retained"
    assert explicit_retained["source_name"] == "layout_image.pdf"
    assert item(explicit_retained["analysis"], "special_elements", "images")["score"] == 0


async def test_temp_file_check_reads_once_and_never_persists(client):
    await seed_resume(client, version_name="临时文件版式")
    version_id = await selected_version_id(client)

    record = await run_temp_check(client, "layout_image.pdf", fixture_bytes("layout_image.pdf"))
    assert record["source_kind"] == "temp"
    assert record["source_name"] == "layout_image.pdf"
    assert record["source"]["kind"] == "temp"
    assert "仅本次读取、不保存" in record["source"]["label"]
    assert record["source_name"] == "layout_image.pdf"
    assert item(record["analysis"], "special_elements", "images")["score"] == 0

    # 读一次、不持久化：版本没有获得保留源文件
    info = await client.get(f"/api/resume-versions/{version_id}/source-file")
    assert info.status_code == 404, info.text

    # 临时文件来源不参与源文件删除后的 stale 判定（它本就不保留）
    detail = await client.get(f"/api/ats/records/{record['id']}")
    assert detail.json()["record"]["source_stale"] is False


async def test_temp_file_mismatch_hint_is_non_blocking(client):
    await import_file(
        client,
        "resume_text.docx",
        fixture_bytes("resume_text.docx"),
        keep_source=False,
        version_name="内容比对",
    )
    # 内容一致的临时文件 → 无提示
    matching = await run_temp_check(client, "resume_text.docx", fixture_bytes("resume_text.docx"))
    assert "mismatch_hint" not in matching["source"]

    # 内容明显不同 → 提示核对但不阻断（仍产生完整记录）
    mismatched = await run_temp_check(client, "resume_text.pdf", fixture_bytes("resume_text.pdf"))
    hint = mismatched["source"].get("mismatch_hint")
    assert hint and "不一致" in hint
    assert mismatched["analysis"]["dimensions"]  # 检测完整执行
    listed = await client.get("/api/ats/records")
    assert len(listed.json()["records"]) == 2


async def test_temp_file_rejects_unsupported_format(client):
    await seed_resume(client, version_name="临时文件格式")
    resp = await client.post(
        "/api/ats/checks/temp-file",
        files={"file": ("resume_old.doc", fixture_bytes("resume_old.doc"), "application/octet-stream")},
    )
    assert resp.status_code == 422, resp.text
    assert ".doc" in resp.json()["detail"]

    listed = await client.get("/api/ats/records")
    assert listed.json()["records"] == []


# ---------------------------------------------------------------------------
# 零外发 + 不建任务（镜像工单 11 的护栏）
# ---------------------------------------------------------------------------


async def test_layout_detection_is_fully_local_never_egresses(client, monkeypatch):
    import urllib.request

    import httpx

    async def boom(self, *args, **kwargs):
        raise AssertionError("ATS 版式检测期间不允许任何外发 HTTP 请求")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("ATS 版式检测期间不允许任何外发 HTTP 请求")),
    )

    # 保留源文件路径 + 临时文件路径都完全本地
    await import_file(
        client,
        "layout_creative.docx",
        fixture_bytes("layout_creative.docx"),
        keep_source=True,
        version_name="零外发保留源",
    )
    retained = await run_check(client)
    assert retained["source_kind"] == "retained"

    await seed_resume(client, version_name="零外发临时")
    temp = await run_temp_check(client, "layout_image.pdf", fixture_bytes("layout_image.pdf"))
    assert temp["source_kind"] == "temp"

    # 不创建生成任务、不进结果列表
    results = await client.get("/api/results")
    assert results.status_code == 200, results.text
    assert retained["id"] not in results.text
    assert temp["id"] not in results.text
    assert "ats_check" not in results.text


# ---------------------------------------------------------------------------
# 版式整改只给定位与修正说明：无结构化写回入口
# ---------------------------------------------------------------------------


async def test_layout_issues_are_guidance_only_with_no_write_path(client):
    await seed_resume(client, version_name="版式只给说明")
    record = await run_temp_check(client, "layout_creative.docx", fixture_bytes("layout_creative.docx"))
    analysis = record["analysis"]

    font_family = item(analysis, "font_layout", "font_family")
    assert font_family["status"] == "detectable"
    assert font_family["score"] == 0
    assert font_family["guidance"]
    single_column = item(analysis, "font_layout", "single_column")
    assert single_column["score"] == 0 and single_column["guidance"]

    # 版式问题只在检测项里：不产生任何结构化整改建议
    text_kinds = {"section_naming", "time_format", "contact_format", "plain_markup", "special_symbols"}
    for remediation in analysis["remediations"]:
        assert set(remediation["kinds"]) <= text_kinds
        assert remediation["target"]["field"] in {"entry", "title"}

    # 版式类 suggestion id 没有写回入口（404），且不产生修改历史
    history_before = await get_history(client)
    resp = await client.post(
        "/api/ats/suggestions/apply",
        json={"actions": [{"record_id": record["id"], "suggestion_id": "rm:layout:images", "action": "accept"}]},
    )
    assert resp.status_code == 404, resp.text
    assert len(await get_history(client)) == len(history_before)


async def test_text_remediation_flow_intact_with_layout_source(client):
    """有版式来源时，文本整改继续复用工单 11 的确认写回流程。"""
    await seed_resume(client, version_name="版式来源文本整改")
    record = await run_temp_check(client, "layout_table.docx", fixture_bytes("layout_table.docx"))
    assert record["source_kind"] == "temp"
    text_targets = [r for r in record["remediations"] if "rm:personal_info:entry:0" == r["id"]]
    assert text_targets, "RAW_MESSY 应产生联系方式文本整改建议"

    history_before = await get_history(client)
    resp = await client.post(
        "/api/ats/suggestions/apply",
        json={
            "actions": [{"record_id": record["id"], "suggestion_id": "rm:personal_info:entry:0", "action": "accept"}]
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["wrote"] is True
    assert body["history_added"] == 1
    assert len(await get_history(client)) == len(history_before) + 1

    resume = (await client.get("/api/resume/current")).json()["resume"]
    sections = {s["type"]: s for s in resume["sections"]}
    assert sections["personal_info"]["entries"] == ["联系电话：13800000000"]


# ---------------------------------------------------------------------------
# 源文件变化 → 既有记录保留并标记基于旧内容
# ---------------------------------------------------------------------------


async def test_record_marked_stale_when_retained_source_deleted(client):
    await import_file(
        client,
        "layout_image.pdf",
        fixture_bytes("layout_image.pdf"),
        keep_source=True,
        version_name="源文件删除标记",
    )
    record = await run_check(client)
    assert record["source_stale"] is False

    version_id = await selected_version_id(client)
    deleted = await client.delete(f"/api/resume-versions/{version_id}/source-file")
    assert deleted.status_code == 200, deleted.text

    # 既有记录保留、完整可读，但标记基于旧内容（源文件已变化）
    detail = await client.get(f"/api/ats/records/{record['id']}")
    assert detail.status_code == 200, detail.text
    stale = detail.json()["record"]
    assert stale["source_stale"] is True
    assert stale["source_kind"] == "retained"
    assert stale["source_name"] == "layout_image.pdf"
    # 检测快照原样保留
    assert item(stale["analysis"], "special_elements", "images")["score"] == 0

    listed = await client.get("/api/ats/records")
    assert listed.json()["records"][0]["source_stale"] is True

    # 源文件已删除 → 下一次 auto 检测回退纯文本
    fresh = await run_check(client)
    assert fresh["source_kind"] == "text_only"


async def test_input_content_change_still_marks_stale_with_layout_source(client):
    await import_file(
        client,
        "layout_table.docx",
        fixture_bytes("layout_table.docx"),
        keep_source=True,
        version_name="内容变化标记",
    )
    record = await run_check(client)
    assert record["input_stale"] is False

    resume = (await client.get("/api/resume/current")).json()["resume"]
    sections = [dict(s) for s in resume["sections"]]
    for section in sections:
        if section["type"] == "skills":
            section["entries"] = ["Python、FastAPI、MySQL、Redis"]
    edited = await client.put(
        "/api/resume/current/structured",
        json={
            "sections": sections,
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
        },
    )
    assert edited.status_code == 200, edited.text

    detail = await client.get(f"/api/ats/records/{record['id']}")
    stale = detail.json()["record"]
    assert stale["input_stale"] is True
    assert stale["source_stale"] is False  # 源文件没变，只有内容变了


# ---------------------------------------------------------------------------
# PDF 导出：来源随记录导出
# ---------------------------------------------------------------------------


async def test_record_pdf_export_with_layout_source(client):
    await import_file(
        client,
        "layout_image.pdf",
        fixture_bytes("layout_image.pdf"),
        keep_source=True,
        version_name="版式导出",
    )
    record = await run_check(client)

    resp = await client.post("/api/exports/ats-record", json={"record_id": record["id"], "format": "pdf"})
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")


def test_export_blocks_include_source_type_and_name():
    """导出块序列：检测来源逐次显示类型与文件名（含临时文件隐私说明）。"""
    from app.ats_layout import analyze_with_layout
    from app.export_documents import ats_document_blocks

    retained = analyze_with_layout(
        {"sections": [], "unrecognizedSegments": []},
        "layout_image.pdf",
        fixture_bytes("layout_image.pdf"),
        kind="retained",
    )
    blocks = ats_document_blocks(
        version_name="导出契约",
        analysis=retained,
        created_at="2026-12-21T00:00:00+00:00",
        stale=False,
        remediations=[],
        states={},
    )
    text = "".join(piece for _, piece in blocks)
    assert "检测来源：保留源文件：layout_image.pdf" in text

    temp = analyze_with_layout(
        {"sections": [], "unrecognizedSegments": []},
        "layout_table.docx",
        fixture_bytes("layout_table.docx"),
        kind="temp",
        mismatch_hint="临时文件内容可能与当前版本不一致，请核对后再参考本次检测结果。",
    )
    temp_blocks = ats_document_blocks(
        version_name="导出契约",
        analysis=temp,
        created_at="2026-12-21T00:00:00+00:00",
        stale=True,
        remediations=[],
        states={},
    )
    temp_text = "".join(piece for _, piece in temp_blocks)
    assert "仅本次读取、不保存" in temp_text
    assert "不一致" in temp_text
    assert "基于旧内容" in temp_text


# ---------------------------------------------------------------------------
# 工单 11 行为回归护栏（文本检测在本工单改动后保持原契约）
# ---------------------------------------------------------------------------


async def test_text_only_check_analysis_still_equals_rule_module(client):
    from app.ats_rules import analyze_text_ats

    await seed_resume(client, version_name="文本回归")
    record = await run_check(client)
    resume = (await client.get("/api/resume/current")).json()["resume"]
    expected = analyze_text_ats(
        {"sections": resume["sections"], "unrecognizedSegments": resume["unrecognizedSegments"]}
    )
    assert record["analysis"] == expected
    assert json.dumps(record["analysis"], ensure_ascii=False)  # 可序列化
    assert record["source"] == {"kind": "text_only", "label": "当前结构化简历 + 未识别内容"}
