"""工单 08：面试准备任务生命周期验收（AC5/AC11 + 快照固定 + SSE）。

切口是 HTTP 契约 + mock 服务实际收到的请求体：
- 完整成功 → 保存独立面试准备记录（题目/建议/状态）且外发文本与预览一致；
- 失败/取消 → 不保存任何记录、部分输出丢弃、不自动重发（连接未知同理）；
- 用户主动重试 → 固定输入快照与参数原样重放；
- 创建后来源简历变化 → 任务仍按旧快照完成，记录读取时标记基于旧内容。
"""

from __future__ import annotations

import asyncio
import json
import time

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
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


async def seed_resume_revisions(client: AsyncClient) -> dict:
    """保存并解析简历，返回含 id / rawRevision / structureRevision 的版本信息。"""
    resp = await client.put("/api/resume/current", json={"raw_text": RAW, "version_name": "面试任务验收简历"})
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


async def seed_config(client: AsyncClient, mock: MockOpenAIServer) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "面试任务验收配置",
            "base_url": mock.base_url,
            "model_name": "interview-lifecycle-model",
            "api_key": "sk-interview-lifecycle",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    # 工单 11 AC5：新 AI 任务要求连通性测试成功；须在设置失败模式之前调用
    resp = await client.post(f"/api/model-configs/{config['id']}/test-connection")
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True, resp.text
    mock.reset()  # 探测请求不计入业务外发断言
    return config


def interview_payload(resume: dict, config: dict, **overrides) -> dict:
    payload = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "categories": ["resume_followup", "behavioral", "professional", "general"],
        "question_count": 6,
    }
    payload.update(overrides)
    return payload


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


async def read_events_until_terminal(client: AsyncClient, url: str, timeout: float = 40.0) -> list[tuple[str, dict]]:
    frames: list[tuple[str, dict]] = []
    deadline = time.monotonic() + timeout
    current_event = None
    async with client.stream("GET", url) as resp:
        assert resp.status_code == 200, resp.status_code
        async for line in resp.aiter_lines():
            if time.monotonic() > deadline:
                raise AssertionError("读取 events 超时")
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
                frames.append((current_event or "", data))
                if current_event == "status" and data.get("status") in TERMINAL:
                    return frames
    return frames


async def list_interview_records(client: AsyncClient) -> list[dict]:
    resp = await client.get("/api/interview-records")
    assert resp.status_code == 200, resp.text
    return resp.json()["records"]


class TestInterviewTaskLifecycle:
    async def test_full_generation_success_saves_record(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC5：完整成功 → 独立面试记录 + 输入快照 + 岗位目标快照 + 生成参数 + 来源状态。"""
        mock_openai.set_mode("interview_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai)
        created_resp = await client.post("/api/interview-tasks", json=interview_payload(resume, config))
        assert created_resp.status_code == 200, created_resp.text
        created = created_resp.json()
        assert created["status"] == "created"

        resp = await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        assert resp.status_code == 200, resp.text

        frames = await read_events_until_terminal(client, f"/api/interview-tasks/{created['task_id']}/events")
        terminal = frames[-1][1]
        assert terminal["status"] == "succeeded", terminal
        assert terminal.get("record"), "成功任务必须携带面试记录"

        records = await list_interview_records(client)
        assert len(records) == 1
        record = records[0]
        assert record["id"] == terminal["record"]["id"]
        assert record["status"] == "organizing"
        assert record["input_snapshot"]["final_text"] == created["final_text"]
        assert record["generation_params"]["categories"] == [
            "resume_followup",
            "behavioral",
            "professional",
            "general",
        ]
        assert record["advice_original"] == INTERVIEW_OK["advice"]
        assert record["advice_current"] == INTERVIEW_OK["advice"]
        assert record["input_stale"] is False

        detail_resp = await client.get(f"/api/interview-records/{record['id']}")
        assert detail_resp.status_code == 200, detail_resp.text
        detail = detail_resp.json()["record"]
        questions = detail["questions"]
        assert len(questions) == 4
        assert [q["category"] for q in questions] == [
            "resume_followup",
            "behavioral",
            "professional",
            "general",
        ]
        for question in questions:
            assert question["deleted"] is False
            version = question["current_version"]
            assert version["source"] == "model"
            content = version["content"]
            assert content["question"]
            assert isinstance(content["star_points"], list) and content["star_points"]
            assert content["reference_answer"]
        # AC3：资料不足的题目带待补充标记（模型不补造事实的可观察契约）
        assert questions[1]["current_version"]["content"]["needs_more_info"] is True
        assert questions[0]["current_version"]["content"]["needs_more_info"] is False

        # 实际外发：系统提示 + 与预览一致的最终文本
        assert mock_openai.request_count == 1
        request_body = mock_openai.requests[0]
        assert request_body["stream"] is True
        messages = request_body["messages"]
        assert "面试" in messages[0]["content"]
        assert messages[1]["content"] == created["final_text"]
        assert "星河科技" in messages[1]["content"]

    async def test_failure_saves_no_record_and_does_not_auto_resend(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC11：失败 → 丢弃部分输出、不保存记录、不自动重发。"""
        resume = await seed_resume_revisions(client)
        # 先测通连通性再切失败模式（AC5 门禁要求种子时 mock 可用）
        config = await seed_config(client, mock_openai)
        mock_openai.set_mode("http500")
        created = (await client.post("/api/interview-tasks", json=interview_payload(resume, config))).json()
        await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        body = await wait_terminal(client, f"/api/interview-tasks/{created['task_id']}")
        assert body["status"] == "failed", body
        assert body["record"] is None
        assert body["error_category"]

        records = await list_interview_records(client)
        assert records == []

        # 连接未知/失败后不自动重发：短暂等待请求数不变
        count_after_failure = mock_openai.request_count
        await asyncio.sleep(0.5)
        assert mock_openai.request_count == count_after_failure

        # 用户主动重试：固定快照与参数原样重放，重新预览服务与范围
        mock_openai.set_mode("interview_ok")
        retry_resp = await client.post(f"/api/interview-tasks/{created['task_id']}/retry")
        assert retry_resp.status_code == 200, retry_resp.text
        retry = retry_resp.json()
        assert retry["task_id"] != created["task_id"]
        assert retry["retried_from"] == created["task_id"]
        assert retry["input_snapshot"] == created["input_snapshot"]
        assert retry["service"] == created["service"]["base_url"]

        await client.post(f"/api/interview-tasks/{retry['task_id']}/start")
        body = await wait_terminal(client, f"/api/interview-tasks/{retry['task_id']}")
        assert body["status"] == "succeeded", body
        records = await list_interview_records(client)
        assert len(records) == 1
        assert mock_openai.request_count == 2
        # 两次外发的最终文本一致（固定快照重放）
        first_final = mock_openai.requests[0]["messages"][1]["content"]
        second_final = mock_openai.requests[1]["messages"][1]["content"]
        assert first_final == second_final

    async def test_cancel_discards_partial_output(self, client: AsyncClient, mock_openai: MockOpenAIServer) -> None:
        """AC11：取消 → 丢弃部分输出、不保存记录。"""
        mock_openai.set_mode("stream_slow", chunk_interval=0.3, chunk_count=40)
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai)
        created = (await client.post("/api/interview-tasks", json=interview_payload(resume, config))).json()
        await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        await asyncio.sleep(0.5)
        resp = await client.post(f"/api/interview-tasks/{created['task_id']}/cancel")
        assert resp.status_code == 200, resp.text
        body = await wait_terminal(client, f"/api/interview-tasks/{created['task_id']}")
        assert body["status"] == "cancelled", body
        assert body["record"] is None
        assert (await list_interview_records(client)) == []

        task_resp = await client.get(f"/api/interview-tasks/{created['task_id']}")
        assert task_resp.json()["input_snapshot"], "取消后固定快照仍保留供主动重试"

    async def test_source_change_keeps_old_snapshot_and_marks_stale(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC8/AC11：创建后简历变化 → 任务按旧快照完成，记录读取时标记基于旧内容。"""
        mock_openai.set_mode("interview_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai)
        created = (await client.post("/api/interview-tasks", json=interview_payload(resume, config))).json()

        # 任务创建后来源简历被修改（其他会话/操作）
        resp = await client.put(
            "/api/resume/current",
            json={
                "raw_text": RAW + "\n\n## 工作经历\n\n新公司｜新岗位\n- 新的工作内容\n",
                "raw_revision": resume["rawRevision"],
            },
        )
        assert resp.status_code == 200, resp.text

        await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        body = await wait_terminal(client, f"/api/interview-tasks/{created['task_id']}")
        assert body["status"] == "succeeded", body

        records = await list_interview_records(client)
        assert len(records) == 1
        record = records[0]
        assert record["input_snapshot"]["final_text"] == created["final_text"]
        assert record["input_stale"] is True, "来源简历变化后旧记录必须标记基于旧内容"
