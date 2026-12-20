"""工单 11：ATS 文本检测的后端可观察行为（HTTP 契约）。

切口是 HTTP 契约：
- POST /api/ats/checks            用户主动发起的本地检测（不建任务、零外发）
- GET  /api/ats/records           当前版本记录列表（时间倒序 + 读取时旧内容标记）
- GET  /api/ats/records/{id}      单条记录（四维评分/依据/覆盖/整改建议）
- DELETE /api/ats/records/{id}    单条删除（不可恢复）
- POST /api/ats/suggestions/apply 文本整改逐条接受/拒绝/编辑（镜像工单 04 的
                                  事务模式：一次批量写入恰好一条修改历史）
- POST /api/exports/ats-record    单条记录 PDF 导出（复用工单 06 生成器）
以及：检测输入只含结构化简历与未识别内容、无外发 HTTP、记录不进 /api/results、
版本删除与清空全部数据级联删除 ATS 记录。
"""

from __future__ import annotations

import json

import pytest

from app.ats_rules import analyze_text_ats

RAW_MARKER = "RAW_ONLY_MARKER_XYZ"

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

# 与 RAW_MESSY 等价但原文不同：仅改原文（未重新解析）用于验证原文不是检测来源
RAW_EDITED_SOURCE = RAW_MESSY + "\n\n" + RAW_MARKER + "\n"


async def seed_resume(client, raw_text: str = RAW_MESSY, version_name: str = "ATS 检测验收") -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def run_check(client) -> dict:
    resp = await client.post("/api/ats/checks")
    assert resp.status_code == 200, resp.text
    return resp.json()["record"]


async def get_history(client) -> list[dict]:
    resp = await client.get("/api/resume/current/history")
    assert resp.status_code == 200, resp.text
    return resp.json()["history"]


async def apply_actions(client, actions: list[dict]):
    return await client.post("/api/ats/suggestions/apply", json={"actions": actions})


# ---------------------------------------------------------------------------
# 检测发起：本地、主动、零外发
# ---------------------------------------------------------------------------


async def test_detection_is_explicit_local_and_never_sends_anything(client, monkeypatch):
    """检测完全本地：任何外发 HTTP 都让断言失败；不建 AI 任务、不读模型配置。"""
    import urllib.request

    import httpx

    async def boom(self, *args, **kwargs):
        raise AssertionError("ATS 检测期间不允许任何外发 HTTP 请求")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("ATS 检测期间不允许任何外发 HTTP 请求")
        ),
    )

    await seed_resume(client, version_name="本地检测")
    record = await run_check(client)

    assert record["type"] == "ats_check"
    assert record["source"] == {"kind": "text_only", "label": "当前结构化简历 + 未识别内容"}
    # 检测输入只有结构化简历与未识别内容——原始文本不是来源
    assert set(record["input_snapshot"]) == {"sections", "unrecognizedSegments"}
    assert "rawText" not in json.dumps(record["analysis"], ensure_ascii=False)

    # 不创建生成任务，也不出现在结果列表（不进入任何报告）
    results = await client.get("/api/results")
    assert results.status_code == 200, results.text
    assert record["id"] not in results.text
    assert "ats_check" not in results.text


# ---------------------------------------------------------------------------
# 四维评分契约（固定输入 → 精确分数/依据/覆盖/无法检测分类）
# ---------------------------------------------------------------------------


async def test_detection_analysis_contract_via_api(client):
    await seed_resume(client, version_name="评分契约")
    record = await run_check(client)
    analysis = record["analysis"]

    # 顶层字段固定：没有通过线、等级之类的字段
    assert set(analysis) == {
        "source",
        "dimensions",
        "composite",
        "coverage",
        "remediations",
        "unrecognized_offenses",
    }
    assert analysis["composite"] == {
        "score": 33.3,
        "basis": "detectable_dimensions_mean",
        "detectable_dimensions": 3,
        "total_dimensions": 4,
    }
    assert analysis["coverage"] == {
        "dimensions_detectable": 3,
        "dimensions_total": 4,
        "items_detectable": 6,
        "items_total": 12,
    }

    dims = {d["key"]: d for d in analysis["dimensions"]}
    assert set(dims) == {"format_standards", "section_headings", "font_layout", "special_elements"}

    # 字体与布局整体无法检测（不计零分、不视为通过）
    font = dims["font_layout"]
    assert font["status"] == "undetectable"
    assert font["score"] is None
    assert all(i["score"] is None and i["status"] == "undetectable" for i in font["items"])
    assert all(i["guidance"] for i in font["items"])

    # 逐项依据（精确）
    items = {i["key"]: i for i in dims["format_standards"]["items"]}
    assert items["time_format"]["evidence"] == [
        "〈教育经历〉条目 1：2018年9月",
        "〈教育经历〉条目 1：2022年6月",
        "〈工作经历〉条目 1：2020/3",
        "〈工作经历〉条目 1：2021/5",
    ]
    assert items["contact_format"]["evidence"] == ["〈个人基础信息〉条目 1：138-0000-0000"]
    assert items["plain_markup"]["evidence"] == ["〈技能清单〉条目 1：**"]
    assert dims["section_headings"]["score"] == 100.0
    assert dims["special_elements"]["score"] == 0.0
    assert items["contact_format"]["score"] == 0

    # 整改建议：与纯规则模块完全一致，逐单元一条
    assert [r["id"] for r in analysis["remediations"]] == [
        "rm:personal_info:entry:0",
        "rm:education:entry:0",
        "rm:work_experience:entry:0",
        "rm:skills:entry:0",
    ]
    by_id = {r["id"]: r for r in analysis["remediations"]}
    assert by_id["rm:personal_info:entry:0"]["proposed_text"] == "联系电话：13800000000"
    assert by_id["rm:education:entry:0"]["proposed_text"] == "星河大学｜2018.09-2022.06"
    assert by_id["rm:work_experience:entry:0"]["proposed_text"] == (
        "星河科技｜资深工程师\n• 于2020.03-2021.05带队"
    )
    assert by_id["rm:skills:entry:0"]["proposed_text"] == "Python、FastAPI"

    # 与纯规则模块逐字一致（HTTP 层没有另起一套逻辑）
    resume = (await client.get("/api/resume/current")).json()["resume"]
    expected = analyze_text_ats(
        {"sections": resume["sections"], "unrecognizedSegments": resume["unrecognizedSegments"]}
    )
    assert analysis == expected


# ---------------------------------------------------------------------------
# 记录生命周期：每次主动检测一条、多条、时间倒序、单条删除
# ---------------------------------------------------------------------------


async def test_records_multi_time_desc_and_single_delete(client):
    await seed_resume(client, version_name="记录生命周期")
    first = await run_check(client)
    second = await run_check(client)
    third = await run_check(client)
    assert len({first["id"], second["id"], third["id"]}) == 3

    listed = await client.get("/api/ats/records")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["resume_name"] == "记录生命周期"
    ids = [r["id"] for r in body["records"]]
    assert ids == [third["id"], second["id"], first["id"]]
    created = [r["created_at"] for r in body["records"]]
    assert created == sorted(created, reverse=True)

    # 单条删除：只删目标，其余保留
    deleted = await client.delete(f"/api/ats/records/{second['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True}

    listed = await client.get("/api/ats/records")
    remaining = [r["id"] for r in listed.json()["records"]]
    assert remaining == [third["id"], first["id"]]

    gone = await client.get(f"/api/ats/records/{second['id']}")
    assert gone.status_code == 404
    again = await client.delete(f"/api/ats/records/{second['id']}")
    assert again.status_code == 404

    # 单条详情可读
    detail = await client.get(f"/api/ats/records/{first['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["record"]["id"] == first["id"]
    assert detail.json()["record"]["analysis"]["composite"]["score"] == 33.3


# ---------------------------------------------------------------------------
# 内容变化 → 旧记录保留但标记基于旧内容
# ---------------------------------------------------------------------------


async def test_record_marked_stale_when_content_changes(client):
    await seed_resume(client, version_name="旧内容标记")
    record = await run_check(client)
    assert record["input_stale"] is False

    # 结构化编辑（内容变化）→ 旧记录标记旧内容，仍可完整查看
    resume = (await client.get("/api/resume/current")).json()["resume"]
    sections = [dict(s) for s in resume["sections"]]
    for section in sections:
        if section["type"] == "skills":
            section["entries"] = ["Python、FastAPI、MySQL"]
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
    assert detail.status_code == 200, detail.text
    stale = detail.json()["record"]
    assert stale["input_stale"] is True
    assert stale["analysis"]["composite"]["score"] == 33.3  # 快照原样保留

    listed = await client.get("/api/ats/records")
    assert listed.json()["records"][0]["input_stale"] is True

    # 原文变化（未重新解析）同样标记旧内容；再次检测需先重新解析
    source = await client.put(
        "/api/resume/current/source", json={"raw_text": RAW_EDITED_SOURCE}
    )
    assert source.status_code == 200, source.text
    detail = await client.get(f"/api/ats/records/{record['id']}")
    assert detail.json()["record"]["input_stale"] is True

    blocked = await client.post("/api/ats/checks")
    assert blocked.status_code == 409, blocked.text

    # 重新解析保存后可再次检测：旧记录仍标旧内容，新记录不是
    saved = await client.put("/api/resume/current", json={"raw_text": RAW_EDITED_SOURCE})
    assert saved.status_code == 200, saved.text
    fresh = await run_check(client)
    assert fresh["input_stale"] is False
    old = await client.get(f"/api/ats/records/{record['id']}")
    assert old.json()["record"]["input_stale"] is True


# ---------------------------------------------------------------------------
# 检测前置：需要已保存、已解析且不过期的结构化简历
# ---------------------------------------------------------------------------


async def test_detection_requires_saved_parsed_fresh_structure(client):
    # 没有任何简历版本
    resp = await client.post("/api/ats/checks")
    assert resp.status_code == 404, resp.text

    # 空白版本（未解析）
    created = await client.post("/api/resume-versions", json={"name": "空白版本"})
    assert created.status_code == 200, created.text
    resp = await client.post("/api/ats/checks")
    assert resp.status_code == 409, resp.text
    assert "解析" in resp.json()["detail"]

    # 原文被单独修改 → 结构过期，不能检测
    await seed_resume(client, version_name="过期拦截")
    blocked = await client.put("/api/resume/current/source", json={"raw_text": "只改了原文"})
    assert blocked.status_code == 200, blocked.text
    resp = await client.post("/api/ats/checks")
    assert resp.status_code == 409, resp.text
    assert "过期" in resp.json()["detail"] or "重新解析" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# 文本整改：逐条接受/拒绝/编辑 → 写回 + 恰好一条修改历史
# ---------------------------------------------------------------------------


async def test_remediation_batch_apply_writes_exactly_one_history(client):
    await seed_resume(client, version_name="整改写回")
    record = await run_check(client)
    history_before = await get_history(client)
    assert len(history_before) == 1  # 首次保存并解析

    resume_before = (await client.get("/api/resume/current")).json()["resume"]

    resp = await apply_actions(
        client,
        [
            {"record_id": record["id"], "suggestion_id": "rm:personal_info:entry:0", "action": "accept"},
            {
                "record_id": record["id"],
                "suggestion_id": "rm:education:entry:0",
                "action": "edit",
                "text": "星河大学｜2018.09-2022.06（已核对）",
            },
            {
                "record_id": record["id"],
                "suggestion_id": "rm:skills:entry:0",
                "action": "edit",
                "text": "Python、FastAPI、MySQL",
            },
        ],
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["wrote"] is True
    assert body["history_added"] == 1
    assert body["states"][record["id"]] == {
        "rm:personal_info:entry:0": "accepted",
        "rm:education:entry:0": "edited",
        "rm:skills:entry:0": "edited",
    }

    # 一次批量写入 = 恰好一条修改历史，摘要按请求顺序列出单元
    history_after = await get_history(client)
    assert len(history_after) == len(history_before) + 1
    assert history_after[0]["summary"] == (
        "接受 ATS 文本整改：〈个人基础信息〉条目 1、〈教育经历〉条目 1、〈技能清单〉条目 1"
    )

    # 写入目标与乐观锁
    resume_after = (await client.get("/api/resume/current")).json()["resume"]
    assert resume_after["structureRevision"] == resume_before["structureRevision"] + 1
    sections = {s["type"]: s for s in resume_after["sections"]}
    assert sections["personal_info"]["entries"] == ["联系电话：13800000000"]
    assert sections["education"]["entries"] == ["星河大学｜2018.09-2022.06（已核对）"]
    assert sections["skills"]["entries"] == ["Python、FastAPI、MySQL"]
    before_by_type = {s["type"]: s for s in resume_before["sections"]}
    assert sections["work_experience"]["entries"] == before_by_type["work_experience"]["entries"]

    # 记录读取：状态已落库；因自身写入而结构变化的记录不误标冲突（applied 结构版本放行）
    detail = (await client.get(f"/api/ats/records/{record['id']}")).json()["record"]
    states = detail["remediation_states"]
    assert states["rm:personal_info:entry:0"]["state"] == "accepted"
    pending = next(r for r in detail["remediations"] if r["id"] == "rm:work_experience:entry:0")
    assert pending["state"] == "pending"
    assert pending["conflict"]["blocked"] is False

    # 拒绝只翻状态：不写简历、不留历史
    resume_mid = (await client.get("/api/resume/current")).json()["resume"]
    history_mid = await get_history(client)
    rejected = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:work_experience:entry:0", "action": "reject"}],
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["wrote"] is False
    assert rejected.json()["history_added"] == 0
    resume_end = (await client.get("/api/resume/current")).json()["resume"]
    assert resume_end["structureRevision"] == resume_mid["structureRevision"]
    assert len(await get_history(client)) == len(history_mid)

    # 全部处理后不能再处理
    repeat = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:work_experience:entry:0", "action": "reject"}],
    )
    assert repeat.status_code == 409, repeat.text


async def test_remediation_blocked_after_external_structure_change(client):
    await seed_resume(client, version_name="整改冲突")
    record = await run_check(client)

    resume = (await client.get("/api/resume/current")).json()["resume"]
    sections = [dict(s) for s in resume["sections"]]
    for section in sections:
        if section["type"] == "skills":
            section["entries"] = ["外部编辑过的技能"]
    edited = await client.put(
        "/api/resume/current/structured",
        json={
            "sections": sections,
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
        },
    )
    assert edited.status_code == 200, edited.text

    history_before = await get_history(client)
    resp = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:skills:entry:0", "action": "accept"}],
    )
    assert resp.status_code == 409, resp.text
    assert "结构" in resp.json()["detail"]

    # 冲突整体阻止：状态保持 pending，不写历史
    detail = (await client.get(f"/api/ats/records/{record['id']}")).json()["record"]
    assert detail["remediation_states"] == {}
    assert len(await get_history(client)) == len(history_before)
    pending = next(r for r in detail["remediations"] if r["id"] == "rm:skills:entry:0")
    assert pending["conflict"]["blocked"] is True
    assert pending["conflict"]["reason"]


async def test_remediation_action_validation(client):
    await seed_resume(client, version_name="整改校验")
    record = await run_check(client)

    # 记录不存在
    resp = await apply_actions(
        client,
        [{"record_id": "missing", "suggestion_id": "rm:skills:entry:0", "action": "accept"}],
    )
    assert resp.status_code == 404, resp.text

    # 建议不存在（版式类问题没有结构化写回，不是可处理建议）
    resp = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:layout:fonts", "action": "accept"}],
    )
    assert resp.status_code == 404, resp.text

    # 编辑内容不能为空
    resp = await apply_actions(
        client,
        [
            {
                "record_id": record["id"],
                "suggestion_id": "rm:skills:entry:0",
                "action": "edit",
                "text": "   ",
            }
        ],
    )
    assert resp.status_code == 422, resp.text

    # 同一条建议在一次操作中重复出现
    resp = await apply_actions(
        client,
        [
            {"record_id": record["id"], "suggestion_id": "rm:skills:entry:0", "action": "reject"},
            {"record_id": record["id"], "suggestion_id": "rm:skills:entry:0", "action": "reject"},
        ],
    )
    assert resp.status_code == 422, resp.text

    # 拒绝后状态落库，重复处理被拦截
    resp = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:skills:entry:0", "action": "reject"}],
    )
    assert resp.status_code == 200, resp.text
    resp = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:skills:entry:0", "action": "reject"}],
    )
    assert resp.status_code == 409, resp.text


async def test_remediation_from_other_version_blocked(client):
    await seed_resume(client, version_name="版本一")
    record = await run_check(client)

    created = await client.post("/api/resume-versions", json={"name": "版本二"})
    assert created.status_code == 200, created.text  # 新建自动选中

    resp = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:skills:entry:0", "action": "accept"}],
    )
    assert resp.status_code == 409, resp.text
    assert "其他简历版本" in resp.json()["detail"]


async def test_layout_issues_are_guidance_only_not_writable(client):
    await seed_resume(client, version_name="版式只给说明")
    record = await run_check(client)
    analysis = record["analysis"]

    # 字体与布局 / 图片 / 表格 / 文本框：无法检测 + 修正说明，不产生写回建议
    font = next(d for d in analysis["dimensions"] if d["key"] == "font_layout")
    special = next(d for d in analysis["dimensions"] if d["key"] == "special_elements")
    for entry in font["items"] + [i for i in special["items"] if i["status"] == "undetectable"]:
        assert entry["guidance"]
        assert entry["score"] is None

    text_kinds = {"section_naming", "time_format", "contact_format", "plain_markup", "special_symbols"}
    assert analysis["remediations"], "文本问题应产生整改建议"
    for remediation in analysis["remediations"]:
        assert set(remediation["kinds"]) <= text_kinds
        assert remediation["target"]["field"] in {"entry", "title"}

    # 版式类问题没有可处理的 suggestion id
    resp = await apply_actions(
        client,
        [{"record_id": record["id"], "suggestion_id": "rm:font_layout:font_family", "action": "accept"}],
    )
    assert resp.status_code == 404, resp.text


# ---------------------------------------------------------------------------
# PDF 导出（复用工单 06 生成器）
# ---------------------------------------------------------------------------


async def test_record_pdf_export(client):
    await seed_resume(client, version_name="PDF 导出")
    record = await run_check(client)

    resp = await client.post(
        "/api/exports/ats-record", json={"record_id": record["id"], "format": "pdf"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert "offresume-ats-check.pdf" in resp.headers.get("content-disposition", "")
    assert resp.content.startswith(b"%PDF")

    # 不存在的记录
    missing = await client.post(
        "/api/exports/ats-record", json={"record_id": "missing", "format": "pdf"}
    )
    assert missing.status_code == 404, missing.text


def test_ats_export_blocks_contract():
    """导出块序列：来源逐次显示、含四维与依据、不出现通过线/等级表述。"""
    from app.export_documents import ats_document_blocks, build_document

    analysis = analyze_text_ats(
        {
            "sections": [
                {"type": "education", "title": "教育背景", "entries": ["星河大学｜2018年9月-2022年6月"]},
                {"type": "work_experience", "title": "工作经历", "entries": ["星河科技｜工程师"]},
                {"type": "skills", "title": "技能清单", "entries": ["Python"]},
                {"type": "personal_info", "title": "个人基础信息", "entries": []},
                {"type": "project_experience", "title": "项目经历", "entries": []},
                {"type": "self_evaluation", "title": "自我评价", "entries": []},
            ],
            "unrecognizedSegments": [],
        }
    )
    blocks = ats_document_blocks(
        version_name="导出契约",
        analysis=analysis,
        created_at="2026-12-21T00:00:00+00:00",
        stale=True,
        remediations=analysis["remediations"],
        states={},
    )
    text = "".join(piece for _, piece in blocks)
    assert "检测来源：当前结构化简历 + 未识别内容" in text
    assert "简历版本：导出契约" in text
    assert "基于旧内容" in text
    assert "格式规范" in text and "章节标题" in text
    assert "字体与布局" in text and "特殊元素" in text
    assert "无法检测" in text
    assert "总分：" in text
    assert "不设通过线" in text  # 明确不设通过线/等级，而不是给出判定
    pdf = build_document("pdf", blocks)
    assert pdf.startswith(b"%PDF")


# ---------------------------------------------------------------------------
# 记录归属与级联清理
# ---------------------------------------------------------------------------


async def test_version_delete_cascades_ats_records(client):
    await seed_resume(client, version_name="将被删除")
    record = await run_check(client)

    created = await client.post("/api/resume-versions", json={"name": "保留版本"})
    assert created.status_code == 200, created.text

    impact = await client.get("/api/resume-versions/1/deletion-impact")
    assert impact.status_code == 200, impact.text
    assert impact.json()["ats_records"] == 1

    deleted = await client.delete("/api/resume-versions/1")
    assert deleted.status_code == 200, deleted.text

    gone = await client.get(f"/api/ats/records/{record['id']}")
    assert gone.status_code == 404
    listed = await client.get("/api/ats/records")
    assert listed.json()["records"] == []


async def test_clear_all_removes_ats_records(client):
    await seed_resume(client, version_name="清空")
    record = await run_check(client)

    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text

    gone = await client.get(f"/api/ats/records/{record['id']}")
    assert gone.status_code == 404
    listed = await client.get("/api/ats/records")
    assert listed.status_code == 200
    assert listed.json()["records"] == []


@pytest.mark.parametrize("action", ["accept", "edit"])
async def test_apply_without_version_is_rejected(client, action):
    """没有简历版本时整改写入必须被拒绝（与工单 04 同一保护）。"""
    # 先造出记录再清掉版本不可行（级联会删记录）；直接验证空库行为
    resp = await apply_actions(
        client,
        [{"record_id": "any", "suggestion_id": "rm:skills:entry:0", "action": action, "text": "x"}],
    )
    assert resp.status_code in {404, 409}
