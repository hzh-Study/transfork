"""工单 08：面试手册导出与数据生命周期（AC9/AC10 + 锁定 423）。

切口是 HTTP 契约与可观察数据：
- 导出只含选定面试内容与必要标识（txt/md/pdf/word，删除的题目不出现）；
- 删除记录级联删除题目版本、编辑历史与输入快照（含档案引用行）；
- 删除来源简历版本按级联规则清掉其面试记录；清空全部数据一并清理；
- 实例锁定后面试路由一律 423。
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import (
    InterviewEditHistoryRow,
    InterviewQuestionRow,
    InterviewQuestionVersionRow,
    InterviewRecordRow,
    SessionFactory,
)
from mock_openai_server import MockOpenAIServer

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}

RAW = """## 教育经历

星河大学｜计算机科学与技术

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python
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


@pytest.fixture
def mock():
    server = MockOpenAIServer()
    yield server
    server.close()


async def seed_resume_revisions(client: AsyncClient) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW, "version_name": "面试导出验收简历"})
    assert resp.status_code == 200, resp.text
    resume = resp.json()["resume"]
    resp = await client.get("/api/resume-versions")
    assert resp.status_code == 200, resp.text
    selected = next(v for v in resp.json()["versions"] if v.get("is_selected"))
    return {
        "id": selected["id"],
        "rawRevision": resume["rawRevision"],
        "structureRevision": resume["structureRevision"],
    }


async def seed_config(client: AsyncClient, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": f"面试导出验收配置-{uuid.uuid4().hex[:8]}",
            "base_url": base_url,
            "model_name": "interview-export-model",
            "api_key": "sk-interview-export",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    # 工单 11 AC5：新 AI 任务要求连通性测试成功
    resp = await client.post(f"/api/model-configs/{config['id']}/test-connection")
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True, resp.text
    return config


async def wait_terminal(client: AsyncClient, path: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = await client.get(path)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if body["status"] in TERMINAL:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"任务未在 {timeout}s 内进入终态: {path}")


async def full_generate(client: AsyncClient, mock: MockOpenAIServer, **overrides) -> dict:
    mock.set_mode("interview_ok")
    resume = await seed_resume_revisions(client)
    config = await seed_config(client, mock.base_url)
    payload = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "categories": ["resume_followup", "behavioral", "professional", "general"],
        "question_count": 6,
    }
    payload.update(overrides)
    created = (await client.post("/api/interview-tasks", json=payload)).json()
    await client.post(f"/api/interview-tasks/{created['task_id']}/start")
    body = await wait_terminal(client, f"/api/interview-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    resp = await client.get(f"/api/interview-records/{body['record']['id']}")
    assert resp.status_code == 200, resp.text
    return resp.json()["record"]


async def db_counts() -> dict[str, int]:
    async with SessionFactory() as session:
        counts: dict[str, int] = {}
        for key, model in (
            ("records", InterviewRecordRow),
            ("questions", InterviewQuestionRow),
            ("versions", InterviewQuestionVersionRow),
            ("history", InterviewEditHistoryRow),
        ):
            rows = (await session.execute(select(model.id))).scalars().all()
            counts[key] = len(rows)
        return counts


class TestInterviewExport:
    async def test_export_md_contains_only_selected_questions_and_identifiers(
        self, client: AsyncClient, mock: MockOpenAIServer
    ) -> None:
        """AC9：Markdown 导出只含选定题目与必要标识；四种格式均可导出。"""
        record = await full_generate(client, mock)
        questions = record["questions"]
        selected = questions[0]
        excluded = questions[1]

        resp = await client.post(
            "/api/exports/interview-handbook",
            json={"record_id": record["id"], "format": "md", "question_ids": [selected["id"]]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/markdown")
        text = resp.content.decode("utf-8")
        assert selected["current_version"]["content"]["question"] in text
        assert selected["current_version"]["content"]["reference_answer"] in text
        assert excluded["current_version"]["content"]["question"] not in text, "未选题目不得出现在导出中"
        # 必要标识：来源、简历版本、状态
        assert "面试准备" in text
        assert "面试导出验收简历" in text
        assert "待整理" in text

        # 纯文本
        resp = await client.post(
            "/api/exports/interview-handbook",
            json={"record_id": record["id"], "format": "txt", "question_ids": [selected["id"]]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/plain")
        txt = resp.content.decode("utf-8")
        assert selected["current_version"]["content"]["question"] in txt
        assert excluded["current_version"]["content"]["question"] not in txt

        # PDF 与 Word 字节可生成
        resp = await client.post(
            "/api/exports/interview-handbook",
            json={"record_id": record["id"], "format": "pdf", "question_ids": [selected["id"]]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.content[:4] == b"%PDF"
        resp = await client.post(
            "/api/exports/interview-handbook",
            json={"record_id": record["id"], "format": "docx", "question_ids": [selected["id"]]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.content[:2] == b"PK"

    async def test_export_excludes_deleted_questions(self, client: AsyncClient, mock: MockOpenAIServer) -> None:
        """AC9：删除的题目不出现在导出中。"""
        record = await full_generate(client, mock)
        deleted_question = record["questions"][3]
        resp = await client.post(f"/api/interview-records/{record['id']}/questions/{deleted_question['id']}/delete")
        assert resp.status_code == 200, resp.text

        resp = await client.post(
            "/api/exports/interview-handbook",
            json={"record_id": record["id"], "format": "md"},
        )
        assert resp.status_code == 200, resp.text
        text = resp.content.decode("utf-8")
        assert deleted_question["current_version"]["content"]["question"] not in text
        assert record["questions"][0]["current_version"]["content"]["question"] in text

    async def test_export_unknown_record_404(self, client: AsyncClient) -> None:
        resp = await client.post(
            "/api/exports/interview-handbook",
            json={"record_id": "does-not-exist", "format": "md"},
        )
        assert resp.status_code == 404, resp.text


class TestInterviewCascade:
    async def test_delete_record_cascades_versions_history_snapshot_and_refs(
        self, client: AsyncClient, mock: MockOpenAIServer
    ) -> None:
        """AC10：删除记录 → 题目版本、编辑历史、输入快照与档案引用一并删除。"""
        # 先建已核实档案条目并纳入生成输入（产生引用行）
        resp = await client.post(
            "/api/career-profile/entries",
            json={
                "entry_type": "work_experience",
                "title": "导出用已核实经历",
                "body": "负责服务开发",
                "status": "verified",
            },
        )
        assert resp.status_code == 200, resp.text
        entry_id = resp.json()["entry"]["id"]

        record = await full_generate(client, mock, career_entry_ids=[entry_id])
        assert (await db_counts()) == {"records": 1, "questions": 4, "versions": 4, "history": 0}

        # 档案删除影响预览展示面试记录引用
        resp = await client.get(f"/api/career-profile/entries/{entry_id}/delete-impact")
        assert resp.status_code == 200, resp.text
        refs = resp.json()["references"]
        assert any(r["ref_kind"] == "generation_record" and r["ref_id"] == record["id"] for r in refs)

        # 产生一条编辑历史后再删（历史也必须级联消失）
        question = record["questions"][0]
        resp = await client.post(
            f"/api/interview-records/{record['id']}/questions/{question['id']}/edit",
            json={"reference_answer": "级联测试编辑。"},
        )
        assert resp.status_code == 200, resp.text
        assert (await db_counts())["history"] == 1

        resp = await client.delete(f"/api/interview-records/{record['id']}")
        assert resp.status_code == 200, resp.text
        assert await db_counts() == {"records": 0, "questions": 0, "versions": 0, "history": 0}

        resp = await client.get(f"/api/interview-records/{record['id']}")
        assert resp.status_code == 404, resp.text

        # 档案引用行随记录删除
        resp = await client.get(f"/api/career-profile/entries/{entry_id}/delete-impact")
        refs = resp.json()["references"]
        assert not any(r["ref_kind"] == "generation_record" and r["ref_id"] == record["id"] for r in refs)

    async def test_delete_source_resume_cascades_interview_records(
        self, client: AsyncClient, mock: MockOpenAIServer
    ) -> None:
        """AC10：删除来源简历时按级联规则删除其面试记录（含题目版本与历史）。"""
        record = await full_generate(client, mock)
        # 再建一份版本，满足「至少保留一份」后删除来源版本
        resp = await client.post("/api/resume-versions", json={"name": "第二版本"})
        assert resp.status_code == 200, resp.text

        resp = await client.delete(f"/api/resume-versions/{record['resume_id']}")
        assert resp.status_code == 200, resp.text
        assert await db_counts() == {"records": 0, "questions": 0, "versions": 0, "history": 0}

    async def test_clear_all_removes_interview_data(self, client: AsyncClient, mock: MockOpenAIServer) -> None:
        """AC10：清空全部数据一并清理面试记录与题目版本。"""
        await full_generate(client, mock)
        assert (await db_counts())["records"] == 1

        resp = await client.delete("/api/clear-all")
        assert resp.status_code == 200, resp.text
        assert await db_counts() == {"records": 0, "questions": 0, "versions": 0, "history": 0}

        resp = await client.get("/api/interview-records")
        assert resp.json()["records"] == []


class TestInterviewLock:
    async def test_locked_instance_returns_423_for_interview_routes(self, client: AsyncClient, mock) -> None:
        """实例锁定后面试路由一律 423；解锁后恢复（V2 锁定规则）。"""
        record = await full_generate(client, mock)
        resp = await client.post(
            "/api/instance/password",
            json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
        )
        assert resp.status_code == 200, resp.text
        resp = await client.post("/api/instance/lock")
        assert resp.status_code == 200, resp.text

        resp = await client.get("/api/interview-records")
        assert resp.status_code == 423, resp.text
        resp = await client.post(
            "/api/interview-preview",
            json={
                "raw_revision": 1,
                "structure_revision": 1,
                "config_id": 1,
                "categories": ["general"],
                "question_count": 3,
            },
        )
        assert resp.status_code == 423, resp.text
        resp = await client.patch(f"/api/interview-records/{record['id']}", json={"status": "ready"})
        assert resp.status_code == 423, resp.text
        resp = await client.delete(f"/api/interview-records/{record['id']}")
        assert resp.status_code == 423, resp.text

        resp = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
        assert resp.status_code == 200, resp.text
        resp = await client.get("/api/interview-records")
        assert resp.status_code == 200, resp.text
        assert len(resp.json()["records"]) == 1
