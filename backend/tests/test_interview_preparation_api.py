"""工单 08：面试准备 API 契约（issue 08 的后端可观察行为）。

切片一（预览）：AC1 生成前可选输入、AC2 未识别内容默认不发送、AC4 生成预览
展示实际资料 / 身份字段过滤结果 / 接收服务 / 最终文本。

后续切片（单题重生成版本化、级联删除、失败不落记录）在同文件追加。
"""

from __future__ import annotations

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

RAW = """## 教育经历

星河大学｜计算机科学与技术

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python

联系方式：13800000000

## 获奖荣誉

公司年度之星表彰
"""

JD = """高级前端工程师

负责团队核心页面开发。
"""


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
            "risk_records",
            "model_configs",
            "current_resume",
            "resume_versions",
            "job_targets",
            "resume_edit_history",
            "resume_source_files",
            "career_entries",
            "career_entry_history",
            "career_entry_sources",
            "career_entry_references",
            "identity_fields",
            "interview_records",
            "interview_questions",
            "interview_question_versions",
            "interview_edit_history",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def seed_resume(client: AsyncClient, raw_text: str = RAW) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": "面试准备验收简历"})
    assert resp.status_code == 200, resp.text
    resume = resp.json()["resume"]
    # serialize() 不含版本 id；从版本列表取当前选中版本的 id
    resp = await client.get("/api/resume-versions")
    assert resp.status_code == 200, resp.text
    selected = next(v for v in resp.json()["versions"] if v.get("is_selected"))
    return {**resume, "id": selected["id"]}


async def seed_config(client: AsyncClient, base_url: str = "http://127.0.0.1:9/v1") -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "面试准备验收配置",
            "base_url": base_url,
            "model_name": "interview-model",
            "api_key": "sk-interview-acceptance",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def seed_identity(client: AsyncClient, kind: str, value: str) -> dict:
    resp = await client.post("/api/identity-fields", json={"kind": kind, "value": value})
    assert resp.status_code == 200, resp.text
    return resp.json()["field"]


async def seed_entry(client: AsyncClient, status: str, title: str) -> dict:
    resp = await client.post(
        "/api/career-profile/entries",
        json={"entry_type": "work_experience", "title": title, "body": "带领团队完成核心模块交付", "status": status},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["entry"]


async def seed_target(client: AsyncClient, version_id: int) -> dict:
    resp = await client.post(
        f"/api/resume-versions/{version_id}/job-targets",
        json={"jd": JD, "position_name": "高级前端工程师", "company": "示例科技"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["target"]


def preview_payload(resume: dict, config: dict, **overrides) -> dict:
    payload = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "categories": ["resume_followup", "behavioral"],
        "question_count": 6,
    }
    payload.update(overrides)
    return payload


class TestInterviewPreview:
    async def test_preview_returns_materials_service_and_final_text(self, client: AsyncClient) -> None:
        """AC1/AC4：预览返回所选资料、接收服务（名称/Base URL/模型）与最终文本。"""
        resume = await seed_resume(client)
        config = await seed_config(client, base_url="http://127.0.0.1:9/v1")
        entry = await seed_entry(client, "verified", "高级前端工作经历")
        target = await seed_target(client, resume["id"])

        resp = await client.post(
            "/api/interview-preview",
            json=preview_payload(
                resume,
                config,
                career_entry_ids=[entry["id"]],
                job_target_id=target["id"],
                supplementary_context="我准备申请跨境电商方向的岗位",
            ),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()

        service = body["service"]
        assert service["config_id"] == config["id"]
        assert service["name"] == "面试准备验收配置"
        assert service["base_url"] == "http://127.0.0.1:9/v1"
        assert service["model_name"] == "interview-model"

        snapshot = body["input_snapshot"]
        section_titles = [s.get("title") for s in snapshot.get("sections") or []]
        assert "工作经历" in section_titles
        entries = snapshot.get("career_entries") or []
        assert [e["title"] for e in entries] == ["高级前端工作经历"]
        assert snapshot["job_target"]["position_name"] == "高级前端工程师"
        assert snapshot["supplementary_context"] == "我准备申请跨境电商方向的岗位"

        final_text = body["final_text"]
        assert "星河科技" in final_text
        assert "高级前端工作经历" in final_text
        assert "跨境电商" in final_text
        assert "高级前端工程师" in final_text
        # 最终文本必须与快照内记录的实际发送文本一致
        assert snapshot["final_text"] == final_text

        assert body["raw_revision"] == resume["rawRevision"]
        assert body["structure_revision"] == resume["structureRevision"]

    async def test_preview_excludes_unrecognized_by_default(self, client: AsyncClient) -> None:
        """AC2：未识别内容默认不进入最终输入；主动勾选后才进入。"""
        resume = await seed_resume(client)
        config = await seed_config(client)

        resp = await client.post("/api/interview-preview", json=preview_payload(resume, config))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        snapshot = body["input_snapshot"]
        assert snapshot.get("unrecognized_segments") in (None, [])
        assert "公司年度之星" not in body["final_text"]

        resp = await client.post(
            "/api/interview-preview",
            json=preview_payload(resume, config, include_unrecognized=True),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        segments = body["input_snapshot"].get("unrecognized_segments") or []
        assert segments, "勾选后未识别内容必须进入输入快照"
        assert "公司年度之星" in body["final_text"]

    async def test_preview_identity_filtering_reports_released_and_filtered(self, client: AsyncClient) -> None:
        """AC4：身份信息默认过滤、按次逐字段放行，预览报告实际放行/过滤结果。"""
        resume = await seed_resume(client)
        config = await seed_config(client)
        name_field = await seed_identity(client, "name", "张三丰")
        phone_field = await seed_identity(client, "phone", "13900001111")
        # 把身份信息写进补充上下文，确保它们会出现在最终文本里
        resp = await client.post(
            "/api/interview-preview",
            json=preview_payload(
                resume,
                config,
                supplementary_context="联系我时可称呼张三丰，电话 13900001111",
            ),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        identity = body["identity"]
        assert name_field["id"] in identity["filtered"]
        assert phone_field["id"] in identity["filtered"]
        assert identity["released"] == []
        assert "张三丰" not in body["final_text"]
        assert "13900001111" not in body["final_text"]
        assert "[已过滤身份信息]" in body["final_text"]

        resp = await client.post(
            "/api/interview-preview",
            json=preview_payload(
                resume,
                config,
                supplementary_context="联系我时可称呼张三丰，电话 13900001111",
                allowed_identity_ids=[phone_field["id"]],
            ),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        identity = body["identity"]
        assert identity["released"] == [phone_field["id"]]
        assert name_field["id"] in identity["filtered"]
        assert "13900001111" in body["final_text"]
        assert "张三丰" not in body["final_text"]

    async def test_preview_rejects_unverified_career_entry(self, client: AsyncClient) -> None:
        """AC1：只有已核实档案条目可进入面试输入；待确认条目拒绝。"""
        resume = await seed_resume(client)
        config = await seed_config(client)
        pending = await seed_entry(client, "pending", "待确认的经历")
        verified = await seed_entry(client, "verified", "已核实的经历")

        resp = await client.post(
            "/api/interview-preview",
            json=preview_payload(resume, config, career_entry_ids=[pending["id"]]),
        )
        assert resp.status_code == 422, resp.text
        assert "已核实" in resp.json()["detail"]

        resp = await client.post(
            "/api/interview-preview",
            json=preview_payload(resume, config, career_entry_ids=[verified["id"]]),
        )
        assert resp.status_code == 200, resp.text

    async def test_preview_shows_new_service_but_create_requires_confirmation(self, client: AsyncClient) -> None:
        """Base URL 变化后预览仍可用（展示新接收端供重新确认），创建被拒绝（V1 出站确认语义）。"""
        resume = await seed_resume(client)
        config = await seed_config(client)
        # 撤销外发确认：改 base_url 使 consented 与当前不一致
        resp = await client.put(
            f"/api/model-configs/{config['id']}",
            json={"name": "面试准备验收配置", "model_name": "interview-model", "base_url": "http://127.0.0.1:9/v2"},
        )
        assert resp.status_code == 200, resp.text

        resp = await client.post("/api/interview-preview", json=preview_payload(resume, config))
        assert resp.status_code == 200, resp.text
        assert resp.json()["service"]["base_url"] == "http://127.0.0.1:9/v2"

        resp = await client.post("/api/interview-tasks", json=preview_payload(resume, config))
        assert resp.status_code == 409, resp.text
