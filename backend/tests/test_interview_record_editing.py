"""工单 08：面试记录编辑与版本化（AC6/AC7/AC8）。

切口是 HTTP 契约：
- 整份重新生成创建新记录（不覆盖旧记录）；
- 单题重生成保留旧题版本，产生不覆盖用户编辑的新候选，用户显式选择当前版本；
- 用户编辑/删除/恢复/选择版本/改状态/改建议全部走独立历史，原始模型结果与
  输入快照不可被改写；恢复历史可整体回放。
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from httpx import AsyncClient

from mock_openai_server import INTERVIEW_OK, MockOpenAIServer

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}

RAW = """## 教育经历

星河大学｜计算机科学与技术

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python
"""


@pytest.fixture
def mock():
    server = MockOpenAIServer()
    yield server
    server.close()


async def seed_resume_revisions(client: AsyncClient) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW, "version_name": "面试编辑验收简历"})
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
            # 名称唯一：同测试内多次整份生成会重复调用本助手
            "name": f"面试编辑验收配置-{uuid.uuid4().hex[:8]}",
            "base_url": base_url,
            "model_name": "interview-edit-model",
            "api_key": "sk-interview-edit",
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


async def full_generate(client: AsyncClient, mock: MockOpenAIServer) -> dict:
    """跑一次完整生成，返回面试记录详情。"""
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
    created = (await client.post("/api/interview-tasks", json=payload)).json()
    await client.post(f"/api/interview-tasks/{created['task_id']}/start")
    body = await wait_terminal(client, f"/api/interview-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    record_id = body["record"]["id"]
    resp = await client.get(f"/api/interview-records/{record_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()["record"]


async def get_record(client: AsyncClient, record_id: str) -> dict:
    resp = await client.get(f"/api/interview-records/{record_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()["record"]


async def get_history(client: AsyncClient, record_id: str) -> list[dict]:
    resp = await client.get(f"/api/interview-records/{record_id}/history")
    assert resp.status_code == 200, resp.text
    return resp.json()["history"]


class TestInterviewQuestionVersioning:
    async def test_single_question_regenerate_keeps_user_edit_as_current(
        self, client: AsyncClient, mock: MockOpenAIServer
    ) -> None:
        """AC6：单题重生成保留旧题版本，新候选不覆盖用户编辑；用户可选择当前版本。"""
        record = await full_generate(client, mock)
        question = record["questions"][0]
        model_version = question["current_version"]
        assert model_version["source"] == "model"

        # 用户先编辑该题 → 产生 user_edit 版本并成为当前
        resp = await client.post(
            f"/api/interview-records/{record['id']}/questions/{question['id']}/edit",
            json={"reference_answer": "我按自己的表达方式重写了参考回答。"},
        )
        assert resp.status_code == 200, resp.text
        record = await get_record(client, record["id"])
        question = record["questions"][0]
        assert question["current_version"]["source"] == "user_edit"
        user_version_id = question["current_version"]["id"]

        # 单题重生成 → 新 model 候选，不改当前版本（不覆盖用户编辑）
        mock.set_mode("interview_ok")
        resp = await client.post(f"/api/interview-records/{record['id']}/questions/{question['id']}/regenerate")
        assert resp.status_code == 200, resp.text
        task = resp.json()
        assert task["question_id"] == question["id"]
        await client.post(f"/api/interview-tasks/{task['task_id']}/start")
        body = await wait_terminal(client, f"/api/interview-tasks/{task['task_id']}")
        assert body["status"] == "succeeded", body

        record = await get_record(client, record["id"])
        question = record["questions"][0]
        versions = question["versions"]
        assert len(versions) == 3, "旧模型版本、用户编辑版本都必须保留"
        assert [v["source"] for v in versions] == ["model", "user_edit", "model"]
        assert question["current_version"]["id"] == user_version_id, "新候选不得覆盖用户编辑"
        candidates = [v for v in versions if v["source"] == "model" and v["id"] != model_version["id"]]
        assert len(candidates) == 1 and candidates[0]["is_current"] is False
        # 旧模型版本内容原样保留（用户编辑不改写原始模型结果）
        original = next(v for v in versions if v["id"] == model_version["id"])
        assert original["content"] == model_version["content"]

        # 用户显式选择新候选为当前版本
        resp = await client.post(
            f"/api/interview-records/{record['id']}/questions/{question['id']}/versions/{candidates[0]['id']}/select"
        )
        assert resp.status_code == 200, resp.text
        record = await get_record(client, record["id"])
        question = record["questions"][0]
        assert question["current_version"]["id"] == candidates[0]["id"]
        assert question["current_version"]["source"] == "model"
        assert question["current_version"]["is_current"] is True

    async def test_whole_regenerate_creates_new_record(self, client: AsyncClient, mock: MockOpenAIServer) -> None:
        """AC6：整份重新生成创建新记录，旧记录保留。"""
        first = await full_generate(client, mock)
        second = await full_generate(client, mock)
        assert first["id"] != second["id"]
        resp = await client.get("/api/interview-records")
        records = resp.json()["records"]
        assert len(records) == 2
        assert {r["id"] for r in records} == {first["id"], second["id"]}

    async def test_user_edit_preserves_model_output_and_writes_history(
        self, client: AsyncClient, mock: MockOpenAIServer
    ) -> None:
        """AC7/AC8：编辑手册产生独立历史；原始模型结果与输入快照不被改写。"""
        record = await full_generate(client, mock)
        question = record["questions"][0]
        model_content = question["current_version"]["content"]
        snapshot_before = record["input_snapshot"]

        resp = await client.post(
            f"/api/interview-records/{record['id']}/questions/{question['id']}/edit",
            json={"question": "改写后的题干？", "star_points": ["我的情境", "我的行动"]},
        )
        assert resp.status_code == 200, resp.text

        record = await get_record(client, record["id"])
        question = record["questions"][0]
        # 模型原始版本内容不变
        model_version = next(v for v in question["versions"] if v["source"] == "model")
        assert model_version["content"] == model_content
        # 输入快照不被编辑改写
        assert record["input_snapshot"] == snapshot_before
        # 当前版本是用户编辑
        current = question["current_version"]
        assert current["source"] == "user_edit"
        assert current["content"]["question"] == "改写后的题干？"
        assert current["content"]["star_points"] == ["我的情境", "我的行动"]
        # 参考回答沿用未提供的字段（部分编辑合并自当前版本）
        assert current["content"]["reference_answer"] == model_content["reference_answer"]

        history = await get_history(client, record["id"])
        edit_entries = [h for h in history if h["action"] == "edit_question"]
        assert len(edit_entries) == 1
        assert question["id"] in (edit_entries[0]["question_id"],)

    async def test_delete_question_and_restore_via_history(self, client: AsyncClient, mock: MockOpenAIServer) -> None:
        """AC7：删除题目后可通过记录历史恢复。"""
        record = await full_generate(client, mock)
        question = record["questions"][1]

        resp = await client.post(f"/api/interview-records/{record['id']}/questions/{question['id']}/delete")
        assert resp.status_code == 200, resp.text
        record = await get_record(client, record["id"])
        deleted = next(q for q in record["questions"] if q["id"] == question["id"])
        assert deleted["deleted"] is True

        history = await get_history(client, record["id"])
        delete_entry = next(h for h in history if h["action"] == "delete_question")
        resp = await client.post(f"/api/interview-records/{record['id']}/history/{delete_entry['id']}/restore")
        assert resp.status_code == 200, resp.text
        record = await get_record(client, record["id"])
        restored = next(q for q in record["questions"] if q["id"] == question["id"])
        assert restored["deleted"] is False
        assert restored["current_version"]["id"] == question["current_version"]["id"]

        # 恢复动作本身也留痕，可再回放（撤销恢复）
        history = await get_history(client, record["id"])
        assert any(h["action"] == "restore" for h in history)

    async def test_restore_previous_version_from_history(self, client: AsyncClient, mock: MockOpenAIServer) -> None:
        """AC7：查看/恢复编辑历史——恢复到编辑前的版本。"""
        record = await full_generate(client, mock)
        question = record["questions"][0]
        original_version_id = question["current_version"]["id"]

        await client.post(
            f"/api/interview-records/{record['id']}/questions/{question['id']}/edit",
            json={"reference_answer": "编辑后的回答。"},
        )
        record = await get_record(client, record["id"])
        question = record["questions"][0]
        assert question["current_version"]["source"] == "user_edit"

        history = await get_history(client, record["id"])
        edit_entry = next(h for h in history if h["action"] == "edit_question")
        resp = await client.post(f"/api/interview-records/{record['id']}/history/{edit_entry['id']}/restore")
        assert resp.status_code == 200, resp.text
        record = await get_record(client, record["id"])
        question = record["questions"][0]
        assert question["current_version"]["id"] == original_version_id
        assert question["current_version"]["source"] == "model"
        # 用户编辑版本仍保留在版本列表中（恢复不删除任何版本）
        assert len(question["versions"]) == 2

    async def test_record_status_and_advice_edit(self, client: AsyncClient, mock: MockOpenAIServer) -> None:
        """AC7：设置生成中/待整理/已准备状态；AC8：编辑建议不改写原始模型建议。"""
        record = await full_generate(client, mock)
        assert record["status"] == "organizing"

        for status, label in (("generating", "生成中"), ("ready", "已准备"), ("organizing", "待整理")):
            resp = await client.patch(f"/api/interview-records/{record['id']}", json={"status": status})
            assert resp.status_code == 200, resp.text
            body = resp.json()["record"]
            assert body["status"] == status
            assert body["status_label"] == label

        resp = await client.patch(f"/api/interview-records/{record['id']}", json={"status": "archived"})
        assert resp.status_code == 422, resp.text

        # 编辑准备建议：原始建议不可变，历史可恢复
        resp = await client.post(
            f"/api/interview-records/{record['id']}/advice",
            json={"advice": "我补充了自己的准备计划。"},
        )
        assert resp.status_code == 200, resp.text
        record = await get_record(client, record["id"])
        assert record["advice_original"] == INTERVIEW_OK["advice"]
        assert record["advice_current"] == "我补充了自己的准备计划。"

        history = await get_history(client, record["id"])
        advice_entry = next(h for h in history if h["action"] == "edit_advice")
        resp = await client.post(f"/api/interview-records/{record['id']}/history/{advice_entry['id']}/restore")
        assert resp.status_code == 200, resp.text
        record = await get_record(client, record["id"])
        assert record["advice_current"] == INTERVIEW_OK["advice"]
        assert record["advice_original"] == INTERVIEW_OK["advice"]
