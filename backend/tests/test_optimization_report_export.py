"""工单 13：导出完整优化报告（PDF）的后端可观察行为。

切口是 HTTP 契约 + 文件契约：
- POST /api/exports/optimization-report  绑定一条全文优化记录（可选同版本诊断）→ PDF 字节
- 报告章节对照 spec 切片 6：来源标识（不附完整模型输入快照）、完整优化结果、
  诊断评分/问题/建议、建议处理状态、实际写入修改（或「暂无已写入修改」）、
  版本名、岗位类别与优化强度（旧记录回退显示）；
- 范围排除：不出现 ATS 记录、匹配记录、其他优化记录、岗位目标内容；
- 单条经历优化记录不能作为报告来源；诊断必须属于同一简历版本。
"""

from __future__ import annotations

import io
import json
import re

from pypdf import PdfReader

RAW_RESUME = """## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python、FastAPI
"""

VERSION_NAME = "报告验收版本"

# 全文润色输出（markdown 风格）：与输入快照有可派生建议的差异
POLISH_OUTPUT = """## 教育经历

星河大学｜计算机科学（辅修数学）｜2018-2022

## 工作经历

星河科技｜资深工程师
- 负责服务开发与架构设计
"""

# 仅存在于输入快照的标记：报告不得附带完整模型输入快照
SNAPSHOT_ONLY_MARKER = "仅存在于输入快照的条目-不得出现在报告"

# 范围排除标记：其他记录/岗位目标内容不得进入报告
ATS_MARKER = "ATS检测记录标记-不得出现在报告"
MATCHING_MARKER = "匹配记录标记-不得出现在报告"
OTHER_RECORD_MARKER = "另一条全文优化记录输出-不得出现在报告"
JOB_TARGET_MARKER = "目标岗位标记-后端急招岗位"


def snapshot_sections() -> list[dict]:
    return [
        {"type": "education", "title": "教育经历", "order": 0, "entries": ["星河大学｜计算机科学与技术｜2018-2022"]},
        {
            "type": "work_experience",
            "title": "工作经历",
            "order": 1,
            "entries": ["星河科技｜工程师\n- 负责服务开发"],
        },
        # 有条目但输出为空模块 → 不派生建议，且标记只在快照里
        {"type": "skills", "title": "技能清单", "order": 2, "entries": [SNAPSHOT_ONLY_MARKER]},
    ]


def full_snapshot() -> dict:
    return {
        "scope": "full_current_resume",
        "sections": snapshot_sections(),
        "unrecognized_segments": [],
        "allow_identity_info": False,
        "snapshot_only_note": SNAPSHOT_ONLY_MARKER,
    }


def normalized_pdf_text(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    raw = "\n".join(page.extract_text() or "" for page in reader.pages)
    return re.sub(r"\s+", "", raw)


async def seed_resume(client) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": VERSION_NAME})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def selected_version_id(client) -> int:
    resp = await client.get("/api/resume-versions")
    assert resp.status_code == 200, resp.text
    return resp.json()["selected_id"]


async def seed_full_record(
    client,
    *,
    record_id: str = "report-full-1",
    output_text: str = POLISH_OUTPUT,
    suggestion_states: dict | None = None,
    operation_params: dict | None = None,
    snapshot: dict | None = None,
) -> str:
    """直接播种一条全文优化记录 + 对应生成任务（含 operation_params）。"""
    from app.main import GenerationTaskRow, OptimizationRecordRow, SessionFactory

    resume_id = await selected_version_id(client)
    params = {
        "operation": "full_resume_polish",
        "structure_revision": 1,
        "job_category": "后端开发",
        "strength": "深度",
    }
    if operation_params is not None:
        params = operation_params
    async with SessionFactory() as session:
        session.add(
            GenerationTaskRow(
                id=f"{record_id}-task",
                task_type="full_resume_polish",
                resume_id=resume_id,
                status="succeeded",
                raw_revision=1,
                config_id=1,
                config_revision=1,
                input_snapshot=json.dumps(snapshot or full_snapshot(), ensure_ascii=False),
                operation_params=json.dumps(params, ensure_ascii=False),
                output_text=output_text,
            )
        )
        session.add(
            OptimizationRecordRow(
                id=record_id,
                task_id=f"{record_id}-task",
                resume_id=resume_id,
                operation_type="full_resume_polish",
                raw_revision=1,
                input_snapshot=json.dumps(snapshot or full_snapshot(), ensure_ascii=False),
                output_text=output_text,
                config_revision=1,
                structure_revision=1,
                suggestion_states=(
                    json.dumps(suggestion_states, ensure_ascii=False) if suggestion_states is not None else None
                ),
                created_at="2026-06-01T10:00:00+00:00",
            )
        )
        await session.commit()
    return record_id


async def seed_entry_record(client) -> str:
    from app.main import OptimizationRecordRow, SessionFactory

    resume_id = await selected_version_id(client)
    async with SessionFactory() as session:
        session.add(
            OptimizationRecordRow(
                id="report-entry-1",
                task_id="report-entry-1-task",
                resume_id=resume_id,
                operation_type="entry_optimization",
                raw_revision=1,
                input_snapshot=json.dumps(
                    {"section_type": "work_experience", "entry_index": 0, "entry_text": "星河科技｜工程师"},
                    ensure_ascii=False,
                ),
                output_text="星河科技｜资深工程师",
                config_revision=1,
                structure_revision=1,
                created_at="2026-06-01T11:00:00+00:00",
            )
        )
        await session.commit()
    return "report-entry-1"


async def seed_diagnosis(client, *, record_id: str = "report-diag-1", resume_id: int | None = None) -> str:
    from app.main import DiagnosisRecordRow, SessionFactory

    if resume_id is None:
        resume_id = await selected_version_id(client)
    diagnosis = {
        "dimensions": [
            {
                "key": "structure_completeness",
                "name": "结构完整性",
                "score": 70,
                "evidence": ["教育与经历模块齐全"],
                "basis": "依据可识别模块",
            },
            {
                "key": "quantified_content",
                "name": "内容量化程度",
                "score": None,
                "evidence": ["缺少可核对数字"],
                "basis": "依据数量比例",
            },
        ],
        "overall_score": 70.0,
        "issues": [
            {
                "priority": "high",
                "location": "工作经历",
                "problem": "缺少量化成果",
                "reason": "无法核对规模",
                "suggestion": "补充真实数字",
            }
        ],
        "disclaimer": "辅助判断，不是招聘结果预测。",
    }
    async with SessionFactory() as session:
        session.add(
            DiagnosisRecordRow(
                id=record_id,
                task_id=f"{record_id}-task",
                resume_id=resume_id,
                raw_revision=1,
                structure_revision=1,
                input_snapshot=json.dumps({"scope": "full_current_resume"}, ensure_ascii=False),
                diagnosis_json=json.dumps(diagnosis, ensure_ascii=False),
                config_revision=1,
                created_at="2026-06-01T12:00:00+00:00",
            )
        )
        await session.commit()
    return record_id


async def seed_out_of_scope_records(client) -> None:
    """播种范围排除对照物：ATS 记录、匹配记录、另一条优化记录、岗位目标。"""
    from app.main import (
        AtsRecordRow,
        GenerationTaskRow,
        MatchingRecordRow,
        OptimizationRecordRow,
        SessionFactory,
    )

    resume_id = await selected_version_id(client)
    async with SessionFactory() as session:
        session.add(
            AtsRecordRow(
                id="report-ats-1",
                resume_id=resume_id,
                raw_revision=1,
                structure_revision=1,
                input_snapshot=json.dumps({"sections": []}, ensure_ascii=False),
                analysis_json=json.dumps(
                    {"marker": ATS_MARKER, "composite": {"score": 88}, "dimensions": [], "remediations": []},
                    ensure_ascii=False,
                ),
                created_at="2026-06-01T09:00:00+00:00",
            )
        )
        session.add(
            GenerationTaskRow(
                id="report-other-task",
                task_type="full_resume_polish",
                resume_id=resume_id,
                status="succeeded",
                raw_revision=1,
                config_id=1,
                config_revision=1,
                input_snapshot=json.dumps({"scope": "full_current_resume"}, ensure_ascii=False),
                operation_params=json.dumps({"structure_revision": 1}, ensure_ascii=False),
                output_text=OTHER_RECORD_MARKER,
            )
        )
        session.add(
            OptimizationRecordRow(
                id="report-other-full",
                task_id="report-other-task",
                resume_id=resume_id,
                operation_type="full_resume_polish",
                raw_revision=1,
                input_snapshot=json.dumps({"scope": "full_current_resume"}, ensure_ascii=False),
                output_text=OTHER_RECORD_MARKER,
                config_revision=1,
                structure_revision=1,
                created_at="2026-06-02T10:00:00+00:00",
            )
        )
        session.add(
            GenerationTaskRow(
                id="report-matching-task",
                task_type="resume_matching",
                resume_id=resume_id,
                status="succeeded",
                raw_revision=1,
                config_id=1,
                config_revision=1,
                input_snapshot=json.dumps({"scope": "matching"}, ensure_ascii=False),
                operation_params=json.dumps({}, ensure_ascii=False),
                output_text=MATCHING_MARKER,
            )
        )
        session.add(
            MatchingRecordRow(
                id="report-matching-1",
                task_id="report-matching-task",
                resume_id=resume_id,
                job_target_id=1,
                raw_revision=1,
                structure_revision=1,
                input_snapshot=json.dumps({"scope": "matching"}, ensure_ascii=False),
                target_snapshot=json.dumps({"marker": MATCHING_MARKER}, ensure_ascii=False),
                matching_json=json.dumps({"marker": MATCHING_MARKER}, ensure_ascii=False),
                config_revision=1,
                created_at="2026-06-01T13:00:00+00:00",
            )
        )
        await session.commit()

    resp = await client.post(
        f"/api/resume-versions/{resume_id}/job-targets",
        json={"position_name": JOB_TARGET_MARKER, "jd": "熟悉 FastAPI 与 MySQL"},
    )
    assert resp.status_code == 200, resp.text


async def export_report(client, payload: dict):
    return await client.post("/api/exports/optimization-report", json=payload)


async def test_report_pdf_contract_sections_and_exclusions(client):
    """完整报告：必需章节全部出现，范围外内容与输入快照不出现，PDF 可打开。"""
    await seed_resume(client)
    await seed_out_of_scope_records(client)
    diagnosis_id = await seed_diagnosis(client)
    states = {
        "work_experience#0": {
            "state": "accepted",
            "decided_at": "2026-06-01T10:30:00+00:00",
            "final_text": "星河科技｜资深工程师\n- 负责服务开发与架构设计",
        },
        "education#0": {"state": "rejected", "decided_at": "2026-06-01T10:31:00+00:00"},
    }
    record_id = await seed_full_record(
        client,
        suggestion_states=states,
        operation_params={
            "operation": "full_resume_polish",
            "structure_revision": 1,
            "job_category": "后端开发",
            "strength": "深度",
            "target_position": "后端开发工程师（急招）",
        },
    )

    resp = await export_report(client, {"record_id": record_id, "diagnosis_record_id": diagnosis_id})
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/pdf")
    data = resp.content
    assert data[:5] == b"%PDF-", "输出必须是可打开的标准 PDF"

    text = normalized_pdf_text(data)
    required = [
        "来源：完整优化报告",
        f"简历版本：{VERSION_NAME}",
        "来源标识",
        "操作范围：当前结构化简历全文",
        "操作时间：2026-06-01T10:00:00+00:00",
        "输入版本：原始文本版本1·结构版本1",
        "目标岗位：后端开发工程师（急招）",
        "岗位类别：后端开发",
        "优化强度：深度",
        "优化结果",
        "星河科技｜资深工程师",
        "负责服务开发与架构设计",
        "建议处理状态",
        "〈工作经历〉条目1：已接受",
        "〈教育经历〉条目1：已拒绝",
        "实际写入修改",
        "星河科技｜资深工程师",
        "关联诊断",
        "综合分：70.0",
        "结构完整性：70",
        "内容量化程度：信息不足",
        "缺少量化成果",
        "补充真实数字",
    ]
    for needle in required:
        compact = re.sub(r"\s+", "", needle)
        assert compact in text, f"报告缺少必需内容: {needle!r}"

    forbidden = [
        SNAPSHOT_ONLY_MARKER,
        "allow_identity_info",
        "full_current_resume",  # 输入快照 JSON 不得原样出现
        ATS_MARKER,
        MATCHING_MARKER,
        OTHER_RECORD_MARKER,
        JOB_TARGET_MARKER,  # 岗位目标名称不进报告（目标岗位来自任务参数，非目标列表）
        "ATS 检测记录",
        "匹配记录",
        "技能清单",  # 输出无该模块；快照独有模块不出现
    ]
    for needle in forbidden:
        compact = re.sub(r"\s+", "", needle)
        assert compact not in text, f"报告出现范围外内容: {needle!r}"


async def test_report_without_diagnosis_states_explicitly(client):
    """未选择诊断时仍可导出，并明确说明没有相关诊断。"""
    await seed_resume(client)
    record_id = await seed_full_record(client, suggestion_states={})

    resp = await export_report(client, {"record_id": record_id})
    assert resp.status_code == 200, resp.text
    text = normalized_pdf_text(resp.content)
    assert "没有相关诊断" in text
    assert "综合分" not in text


async def test_report_without_written_modifications(client):
    """没有已写入修改时显示「暂无已写入修改」，仍包含建议处理状态。"""
    await seed_resume(client)
    states = {
        "work_experience#0": {"state": "rejected", "decided_at": "2026-06-01T10:30:00+00:00"},
        "education#0": {"state": "pending"},
    }
    record_id = await seed_full_record(client, suggestion_states=states)

    resp = await export_report(client, {"record_id": record_id})
    assert resp.status_code == 200, resp.text
    text = normalized_pdf_text(resp.content)
    assert "暂无已写入修改" in text
    assert "〈工作经历〉条目1：已拒绝" in text
    assert "〈教育经历〉条目1：待处理" in text


async def test_report_old_record_falls_back_to_default_category_and_strength(client):
    """旧记录 operation_params 缺岗位类别/强度时按通用/中度回退显示。"""
    await seed_resume(client)
    record_id = await seed_full_record(
        client,
        suggestion_states={},
        operation_params={"operation": "full_resume_polish", "structure_revision": 1},
    )

    resp = await export_report(client, {"record_id": record_id})
    assert resp.status_code == 200, resp.text
    text = normalized_pdf_text(resp.content)
    assert "岗位类别：通用" in text
    assert "优化强度：中度" in text


async def test_single_entry_record_cannot_export_report(client):
    """单条经历优化记录不作为完整报告来源。"""
    await seed_resume(client)
    record_id = await seed_entry_record(client)

    resp = await export_report(client, {"record_id": record_id})
    assert resp.status_code == 409, resp.text
    assert "全文" in resp.json()["detail"]


async def test_diagnosis_must_belong_to_same_version(client):
    """诊断记录必须属于同一简历版本。"""
    await seed_resume(client)
    record_id = await seed_full_record(client, suggestion_states={})
    other_diag = await seed_diagnosis(client, record_id="report-diag-other", resume_id=99999)

    resp = await export_report(client, {"record_id": record_id, "diagnosis_record_id": other_diag})
    assert resp.status_code == 409, resp.text


async def test_missing_record_and_diagnosis_404(client):
    await seed_resume(client)
    resp = await export_report(client, {"record_id": "does-not-exist"})
    assert resp.status_code == 404, resp.text

    record_id = await seed_full_record(client, suggestion_states={})
    resp = await export_report(client, {"record_id": record_id, "diagnosis_record_id": "no-diag"})
    assert resp.status_code == 404, resp.text


async def test_edited_suggestion_final_text_lands_in_written_modifications(client):
    """经 /api/suggestions/apply 编辑写入后，报告的实际写入修改含编辑后文本。"""
    await seed_resume(client)
    record_id = await seed_full_record(client, suggestion_states={})

    resp = await client.post(
        "/api/suggestions/apply",
        json={
            "actions": [
                {
                    "record_id": record_id,
                    "suggestion_id": "work_experience#0",
                    "action": "edit",
                    "text": "星河科技｜技术专家\n- 编辑后写入的最终文本",
                }
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["wrote"] is True

    resp = await export_report(client, {"record_id": record_id})
    assert resp.status_code == 200, resp.text
    text = normalized_pdf_text(resp.content)
    assert "编辑后写入的最终文本" in text
    assert "〈工作经历〉条目1：已编辑" in text
