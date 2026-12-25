"""验收：ticket04/05/06 未勾选项 —— 优化、润色、诊断任务的真实后端生命周期。

驱动方式：可控 OpenAI 兼容 mock 服务（backend/tests/mock_openai_server.py），
覆盖正常完成、截断（无 [DONE] / 非法 JSON）、HTTP 500、慢响应四种模式下的
创建 → start → SSE/events → 终态 → 记录保存/清除全链路，以及断线恢复、
取消、配置竞态与失败重试端点契约。

对应验收条：
- ticket04 第7条：只有完成信号+内容完整+输入版本可关联才保存优化记录；
  失败/取消/超时清除部分输出（含 httpx 读超时 → failed 与 SSE 轮询窗口超时 → timeout 两条路径，
  超时秒数由 OFFRESUME_TASK_TIMEOUT_SECONDS 配置，测试钉为 2s）。
- ticket04 第9条：失败任务重试端到端契约（失败→重试→成功）。
- ticket05 第5条：润色任务断线恢复、取消、失败清除、配置竞态、重试；完整成功才保存。
- ticket06 第6条：诊断任务流式输出、断线恢复、取消、失败清除、配置竞态、重试；
  完整成功保存独立诊断记录。
"""

import asyncio
import json
import time

import pytest
from app.main import (
    DiagnosisRecordRow,
    GenerationTaskRow,
    OptimizationRecordRow,
    SessionFactory,
)
from mock_openai_server import OPTIMIZATION_OK_CONTENT, MockOpenAIServer

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}

RAW_RESUME = """## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python、FastAPI
"""


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


async def seed_resume(client) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": "验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "验收-任务生命周期配置",
            "base_url": base_url,
            "model_name": "acceptance-model",
            "api_key": "sk-acceptance-lifecycle",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def create_optimization_task(client, resume: dict, config: dict) -> dict:
    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "work_experience",
            "entry_index": 0,
            "entry_text": "星河科技｜工程师\n- 负责服务开发",
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def create_polish_task(client, resume: dict, config: dict) -> dict:
    resp = await client.post(
        "/api/resume-polish-tasks",
        json={"raw_revision": resume["rawRevision"], "config_id": config["id"]},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def create_diagnosis_task(client, resume: dict, config: dict) -> dict:
    resp = await client.post(
        "/api/diagnosis-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def get_task(task_id: str) -> GenerationTaskRow:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        assert task is not None, f"任务 {task_id} 不存在"
        return task


async def wait_terminal(client, path: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = await client.get(path)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if body["status"] in TERMINAL:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"任务未在 {timeout}s 内进入终态: {path}")


async def read_events_until_terminal(client, url: str, timeout: float = 40.0) -> list[tuple[str, dict]]:
    """消费 SSE/events 直到终态帧，返回 (event, payload) 列表。"""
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


async def count_optimization_records() -> int:
    from sqlalchemy import select

    async with SessionFactory() as session:
        rows = (await session.execute(select(OptimizationRecordRow))).scalars().all()
        return len(rows)


async def count_diagnosis_records() -> int:
    from sqlalchemy import select

    async with SessionFactory() as session:
        rows = (await session.execute(select(DiagnosisRecordRow))).scalars().all()
        return len(rows)


# ---------------------------------------------------------------------------
# ticket04 第7条：单条优化任务的保存条件与失败/取消/超时清除
# ---------------------------------------------------------------------------


async def test_optimization_success_saves_record_with_linked_input_version(client, mock_openai):
    """正常完成：收到完整响应 → succeeded，保存独立优化记录并关联输入版本。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)

    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert resp.status_code == 200, resp.text

    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    assert body["output"], "成功任务应通过 API 暴露完整输出"
    assert body["record"] is not None

    task = await get_task(created["task_id"])
    assert task.output_text == OPTIMIZATION_OK_CONTENT
    assert task.terminal_at is None  # succeeded 不进入可清理终态
    assert task.error_category is None

    records_resp = await client.get("/api/optimization-records")
    records = records_resp.json()["records"]
    assert len(records) == 1
    record = records[0]
    assert record["output"] == OPTIMIZATION_OK_CONTENT
    assert record["raw_revision"] == resume["rawRevision"]  # 输入版本可关联
    assert record["task_id"] == created["task_id"]
    assert record["type"] == "entry_optimization"
    # 实际发送内容来自服务端快照
    assert mock_openai.request_count == 1
    sent = json.dumps(mock_openai.requests[0], ensure_ascii=False)
    assert "负责服务开发" in sent


async def test_optimization_http500_fails_without_saving_record(client, mock_openai):
    """模型服务 HTTP 500 → failed，清除输出，不保存可用结果。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["error_category"] == "模型服务错误"
    assert body["output"] is None
    assert body["record"] is None

    task = await get_task(created["task_id"])
    assert task.output_text is None
    assert task.record_json is None
    assert task.terminal_at is not None
    assert await count_optimization_records() == 0


async def test_optimization_truncated_response_fails_and_clears_output(client, mock_openai):
    """响应体被截断（无完整内容）→ failed，输出清除，不保存记录。"""
    mock_openai.set_mode("truncated")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    # 截断体触发 JSON 解析错误，按 US67 透传脱敏的解析详情（不再是笼统的通用文案）
    assert body["error_category"], "失败必须携带可诊断的错误类别"
    assert "模型服务未返回完整结果" not in body["error_category"]
    assert body["output"] is None

    task = await get_task(created["task_id"])
    assert task.output_text is None
    assert await count_optimization_records() == 0


@pytest.mark.slow
async def test_optimization_slow_response_httpx_timeout_becomes_failed(client, mock_openai, monkeypatch):
    """无 SSE 客户端时的慢响应：httpx 读超时（测试钉 2s）→ failed，类别明确为超时。"""
    monkeypatch.setenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "2")
    mock_openai.set_mode("slow", delay=2.5)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}", timeout=15.0)
    assert body["status"] == "failed", f"httpx 超时应落成 failed，实际 {body}"
    assert body["error_category"] == "模型响应超时；可调大 OFFRESUME_TASK_TIMEOUT_SECONDS 后重试"
    assert body["output"] is None

    task = await get_task(created["task_id"])
    assert task.status == "failed"
    assert task.output_text is None
    assert await count_optimization_records() == 0


async def test_optimization_cancel_discards_late_response(client, mock_openai):
    """取消先被系统接受时丢弃迟到响应：终态保持 cancelled，不保存记录。"""
    mock_openai.set_mode("slow", delay=3.0)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    assert await asyncio.to_thread(mock_openai.wait_for_request, 5.0), "模型服务未收到任务请求，取消时序无法验证"

    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"

    assert await asyncio.to_thread(mock_openai.wait_for_response, 5.0), (
        "模型服务迟到响应未完成，无法验证取消后的落库保护"
    )
    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}", timeout=5.0)
    assert body["status"] == "cancelled", body
    assert body["output"] is None
    task = await get_task(created["task_id"])
    assert task.output_text is None
    assert task.error_category == "用户已取消"
    assert task.terminal_at is not None
    assert await count_optimization_records() == 0


async def test_optimization_sse_reconnect_recovers_without_duplicate_model_request(client, mock_openai):
    """SSE 断线后可恢复同一任务；不静默重试，不重复创建模型请求。"""
    mock_openai.set_mode("slow", delay=2.0)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    url = f"/api/optimization-tasks/{created['task_id']}/events"
    # 第一段连接：读到 running 帧后主动断开
    first_frames = []
    async with client.stream("GET", url) as resp:
        async for line in resp.aiter_lines():
            if line.startswith("data:"):
                first_frames.append(json.loads(line[5:].strip()))
                if len(first_frames) >= 1:
                    break
    assert first_frames and first_frames[0]["status"] in {"created", "running", "succeeded"}

    # 断线期间任务状态可经 GET 恢复
    resp = await client.get(f"/api/optimization-tasks/{created['task_id']}")
    assert resp.status_code == 200

    # 第二段连接：恢复读取直到终态
    frames = await read_events_until_terminal(client, url, timeout=20.0)
    assert frames, "恢复连接后应收到终态帧"
    final = frames[-1][1]
    assert final["status"] == "succeeded", final

    assert mock_openai.request_count == 1, "断线恢复不得重复发起模型请求"
    assert await count_optimization_records() == 1


async def test_optimization_config_race_at_save_fails_without_record(client, mock_openai):
    """配置竞态：任务创建后、请求发出前配置修订变化 → 不保存结果，任务失败。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)

    resp = await client.put(
        f"/api/model-configs/{config['id']}",
        json={
            "name": config["name"],
            "base_url": config["base_url"],
            "model_name": "acceptance-model-changed",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["config"]["config_revision"] > config["config_revision"]

    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["error_category"] == "模型配置已变更，请重新发起任务"
    assert body["record"] is None

    task = await get_task(created["task_id"])
    assert task.output_text is None
    assert await count_optimization_records() == 0


# ---------------------------------------------------------------------------
# ticket04 第9条 + ticket05 第5条：优化/润色失败重试端到端契约
# ---------------------------------------------------------------------------


async def test_optimization_failure_then_retry_succeeds_e2e(client, mock_openai):
    """失败 → 重试 → 成功：重试创建新任务，使用原输入与当前配置，成功后保存记录。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_optimization_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    failed = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert failed["status"] == "failed"

    mock_openai.set_mode("ok")
    mock_openai.reset()
    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    retry = resp.json()
    assert retry["task_id"] != created["task_id"]
    assert retry["status"] == "created"
    assert retry["retried_from"] == created["task_id"]
    assert retry["input_snapshot"] == created["input_snapshot"]
    assert retry["service"] == mock_openai.base_url
    assert retry["config_revision"] == config["config_revision"]

    resp = await client.post(f"/api/optimization-tasks/{retry['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_terminal(client, f"/api/optimization-tasks/{retry['task_id']}")
    assert body["status"] == "succeeded", body

    # 原失败任务保持不变
    original = await client.get(f"/api/optimization-tasks/{created['task_id']}")
    assert original.json()["status"] == "failed"
    # 只有重试成功产生记录
    assert await count_optimization_records() == 1
    records = (await client.get("/api/optimization-records")).json()["records"]
    assert records[0]["task_id"] == retry["task_id"]


async def test_polish_success_saves_record(client, mock_openai):
    """全文润色完整成功 → 保存独立优化记录（operation_type=full_resume_polish）。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_polish_task(client, resume, config)

    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    assert body["record"] is not None

    records = (await client.get("/api/optimization-records")).json()["records"]
    assert len(records) == 1
    assert records[0]["type"] == "full_resume_polish"
    assert records[0]["output"] == OPTIMIZATION_OK_CONTENT
    assert records[0]["raw_revision"] == resume["rawRevision"]


async def test_polish_sse_reconnect_recovers_without_duplicate_model_request(client, mock_openai):
    """润色断线恢复：刷新后重新接 events 可读到终态，且只发起一次模型请求。"""
    mock_openai.set_mode("slow", delay=2.0)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_polish_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    url = f"/api/optimization-tasks/{created['task_id']}/events"
    async with client.stream("GET", url) as resp:
        async for line in resp.aiter_lines():
            if line.startswith("data:"):
                break  # 读到第一帧即断开（模拟刷新/断线）

    frames = await read_events_until_terminal(client, url, timeout=20.0)
    assert frames[-1][1]["status"] == "succeeded"
    assert mock_openai.request_count == 1
    assert await count_optimization_records() == 1


async def test_polish_cancel_clears_state_and_saves_nothing(client, mock_openai):
    """润色取消：进入 cancelled 终态、清除输出、不保存可用结果。"""
    mock_openai.set_mode("slow", delay=3.0)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_polish_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    assert await asyncio.to_thread(mock_openai.wait_for_request, 5.0), "模型服务未收到任务请求，取消时序无法验证"

    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"

    assert await asyncio.to_thread(mock_openai.wait_for_response, 5.0), (
        "润色模型服务迟到响应未完成，无法验证取消后的落库保护"
    )
    task = await get_task(created["task_id"])
    assert task.status == "cancelled"
    assert task.output_text is None
    assert task.terminal_at is not None
    assert await count_optimization_records() == 0


async def test_polish_failure_clears_output_then_retry_succeeds(client, mock_openai):
    """润色失败清除部分输出 → 重试 → 完整成功才保存。"""
    mock_openai.set_mode("truncated")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_polish_task(client, resume, config)
    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    failed = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert failed["status"] == "failed"
    task = await get_task(created["task_id"])
    assert task.output_text is None, "失败必须清除部分输出"
    assert task.record_json is None
    assert await count_optimization_records() == 0

    mock_openai.set_mode("ok")
    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    retry = resp.json()
    assert retry["retried_from"] == created["task_id"]
    assert retry["input_snapshot"] == created["input_snapshot"]

    await client.post(f"/api/optimization-tasks/{retry['task_id']}/start")
    body = await wait_terminal(client, f"/api/optimization-tasks/{retry['task_id']}")
    assert body["status"] == "succeeded", body
    assert await count_optimization_records() == 1


async def test_polish_config_race_fails_without_record(client, mock_openai):
    """润色配置竞态：保存结果前配置修订已变 → failed，不保存记录。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_polish_task(client, resume, config)

    resp = await client.put(
        f"/api/model-configs/{config['id']}",
        json={"name": config["name"], "base_url": config["base_url"], "model_name": "polish-changed"},
    )
    assert resp.status_code == 200, resp.text

    start_resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    body = await wait_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["error_category"] == "模型配置已变更，请重新发起任务"
    assert await count_optimization_records() == 0
    task = await get_task(created["task_id"])
    assert task.output_text is None


# ---------------------------------------------------------------------------
# ticket06 第6条：诊断任务流式全生命周期
# ---------------------------------------------------------------------------


async def test_diagnosis_success_saves_independent_record(client, mock_openai):
    """诊断完整成功（含 [DONE] 与合法 JSON）→ 保存独立诊断记录，output 清空。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)

    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    frames = await read_events_until_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}/events")
    assert frames[-1][1]["status"] == "succeeded", frames[-1]

    task = await get_task(created["task_id"])
    assert task.status == "succeeded"
    assert task.output_text is None, "成功后应清空流式输出"
    assert task.record_json is not None
    assert task.terminal_at is None

    assert await count_diagnosis_records() == 1
    records = (await client.get("/api/diagnosis-records")).json()["records"]
    assert len(records) == 1
    record = records[0]
    assert record["task_id"] == created["task_id"]
    assert record["raw_revision"] == resume["rawRevision"]

    diagnosis = record["diagnosis"]
    assert {d["key"] for d in diagnosis["dimensions"]} == {
        "structure_completeness",
        "quantified_content",
        "professional_language",
    }
    assert diagnosis["overall_score"] == 80.0
    # 实际发送内容包含结构化快照
    sent = json.dumps(mock_openai.requests[0], ensure_ascii=False)
    assert "星河科技" in sent


async def test_diagnosis_streaming_disconnect_reconnect_single_request(client, mock_openai):
    """诊断流式输出 + 断线恢复：重连读到终态，模型请求只发起一次。"""
    mock_openai.set_mode("stream_slow", chunk_interval=0.3, chunk_count=14)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    url = f"/api/diagnosis-tasks/{created['task_id']}/events"
    # 第一段：观察到 running 且带流式输出
    saw_running_with_output = False
    async with client.stream("GET", url) as resp:
        async for line in resp.aiter_lines():
            if line.startswith("data:"):
                frame = json.loads(line[5:].strip())
                if frame.get("status") == "running" and frame.get("output"):
                    saw_running_with_output = True
                    break
                if frame.get("status") in TERMINAL:
                    break
    assert saw_running_with_output, "流式过程中 events 应携带增量输出"

    # 断线恢复
    frames = await read_events_until_terminal(client, url, timeout=30.0)
    assert frames[-1][1]["status"] == "succeeded", f"final={frames[-1][1]} all={[f[1].get('status') for f in frames]}"
    assert mock_openai.request_count == 1, "断线恢复不得重复创建模型请求"
    assert await count_diagnosis_records() == 1


async def test_diagnosis_cancel_mid_stream_clears_partial_output(client, mock_openai):
    """诊断取消：取消先被接受 → 清除部分输出与 record，迟到 chunk 不回写。"""
    mock_openai.set_mode("stream_slow", chunk_interval=0.4, chunk_count=60)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    assert await asyncio.to_thread(mock_openai.wait_for_request, 5.0), "诊断模型服务未收到请求"

    # 等到出现部分输出
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        task = await get_task(created["task_id"])
        if task.status == "running" and task.output_text:
            break
        await asyncio.sleep(0.1)
    else:
        raise AssertionError("未观察到 running 且带部分输出的中间状态")

    resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"

    assert await asyncio.to_thread(mock_openai.wait_for_response, 10.0), (
        "诊断迟到流响应未完成，无法验证取消后的落库保护"
    )
    task = await get_task(created["task_id"])
    assert task.status == "cancelled"
    assert task.output_text is None, "取消必须清除部分输出"
    assert task.record_json is None
    assert task.error_category == "用户已取消"
    assert task.terminal_at is not None
    assert await count_diagnosis_records() == 0


async def test_diagnosis_truncated_stream_fails_and_clears_output(client, mock_openai):
    """诊断流被截断（无 [DONE]）→ failed，清除部分输出，不保存记录。"""
    mock_openai.set_mode("truncated")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    body = await wait_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None

    task = await get_task(created["task_id"])
    assert task.output_text is None, "失败必须清除部分输出"
    assert task.record_json is None
    assert task.terminal_at is not None
    assert await count_diagnosis_records() == 0


async def test_diagnosis_http500_fails_without_record(client, mock_openai):
    """诊断模型服务 HTTP 500 → failed，无记录、输出清空。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    body = await wait_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None
    task = await get_task(created["task_id"])
    assert task.output_text is None
    assert task.record_json is None
    assert await count_diagnosis_records() == 0


async def test_diagnosis_config_race_before_request_cancels_without_model_call(client, mock_openai):
    """诊断配置竞态（请求发出前）→ 取消任务且不发起模型请求。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)

    resp = await client.put(
        f"/api/model-configs/{config['id']}",
        json={"name": config["name"], "base_url": config["base_url"], "model_name": "diagnosis-changed"},
    )
    assert resp.status_code == 200, resp.text

    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    body = await wait_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}")
    assert body["status"] == "cancelled", body
    assert "配置在请求发出前已变更" in (body["error_category"] or "")
    assert mock_openai.request_count == 0, "配置竞态下不得向模型服务发出请求"
    assert await count_diagnosis_records() == 0


async def test_diagnosis_failure_then_retry_succeeds_e2e(client, mock_openai):
    """诊断失败 → 重试端点 → 成功保存独立记录，原任务保持失败。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text
    failed = await wait_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}")
    assert failed["status"] == "failed"

    mock_openai.set_mode("ok")
    mock_openai.reset()
    resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    retry = resp.json()
    assert retry["task_id"] != created["task_id"]
    assert retry["status"] == "created"
    assert retry["retried_from"] == created["task_id"]
    assert retry["input_snapshot"] == created["input_snapshot"]
    assert retry["config_revision"] == config["config_revision"]

    resp = await client.post(f"/api/diagnosis-tasks/{retry['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_terminal(client, f"/api/diagnosis-tasks/{retry['task_id']}")
    assert body["status"] == "succeeded", body

    original = await client.get(f"/api/diagnosis-tasks/{created['task_id']}")
    assert original.json()["status"] == "failed"
    assert await count_diagnosis_records() == 1
    records = (await client.get("/api/diagnosis-records")).json()["records"]
    assert records[0]["task_id"] == retry["task_id"]


@pytest.mark.slow
async def test_diagnosis_save_time_config_race_fails_and_clears_partial_output(client, mock_openai):
    """诊断配置竞态（请求已发出、保存结果前）→ failed 且必须清除部分输出、不保存记录。"""
    mock_openai.set_mode("stream_slow", chunk_interval=0.3, chunk_count=40)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    # 等到 running 且已写入部分输出（请求已发出）
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        task = await get_task(created["task_id"])
        if task.status == "running" and task.output_text:
            break
        await asyncio.sleep(0.1)
    else:
        raise AssertionError("未观察到 running 且带部分输出的中间状态")

    resp = await client.put(
        f"/api/model-configs/{config['id']}",
        json={"name": config["name"], "base_url": config["base_url"], "model_name": "diagnosis-race-mid-stream"},
    )
    assert resp.status_code == 200, resp.text

    body = await wait_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}", timeout=30.0)
    assert body["status"] == "failed", body
    task = await get_task(created["task_id"])
    assert task.output_text is None, f"失败必须清除部分输出，实际残留 {len(task.output_text or '')} 字符"
    assert task.record_json is None
    assert await count_diagnosis_records() == 0


async def test_diagnosis_retry_requires_failed_status(client, mock_openai):
    """重试端点契约：非 failed 状态返回 409。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)

    resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/retry")
    assert resp.status_code == 409


@pytest.mark.slow
async def test_diagnosis_sse_timeout_path_writes_timeout_status(client, mock_openai, monkeypatch):
    """SSE 客户端在线时的超时路径：轮询窗口（US65 可配置，测试钉 2s）写入 timeout 状态并清除输出；
    后台迟到结果不得覆盖该终态。约 4s。

    与 httpx 读超时 → failed 的路径（见 optimization slow 用例）相互区分。
    """
    monkeypatch.setenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "2")
    # chunk_interval < 超时：后台流保持存活（不触发 httpx 超时），只由 SSE 窗口判定 timeout
    mock_openai.set_mode("stream_hang", chunk_interval=0.5, chunk_count=40)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    frames = await read_events_until_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}/events", timeout=15.0)
    final = frames[-1][1]
    assert final["status"] == "timeout", f"SSE 超时路径应写入 timeout，实际 {final}"
    assert final.get("error_category") == "生成任务超时"

    task = await get_task(created["task_id"])
    assert task.status == "timeout"
    assert task.output_text is None
    assert task.record_json is None
    assert task.terminal_at is not None
    assert await count_diagnosis_records() == 0

    # 清理：结束挂起的模型流；timeout 为终态，后台结果一律丢弃，状态保持 timeout
    mock_openai.hang_stop.set()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        task = await get_task(created["task_id"])
        assert task.status == "timeout", f"迟到结果不应覆盖 timeout 终态，实际 {task.status}"
        await asyncio.sleep(0.2)
    assert await count_diagnosis_records() == 0


async def test_diagnosis_drifted_model_output_still_succeeds(client, mock_openai):
    """真实模型字段漂移（name 当 key、severity、综合分舍入、围栏）经完整任务链仍成功并归一化。"""
    mock_openai.set_mode("diagnosis_drifted")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    created = await create_diagnosis_task(client, resume, config)
    start_resp = await client.post(f"/api/diagnosis-tasks/{created['task_id']}/start")
    assert start_resp.status_code == 200, start_resp.text

    body = await wait_terminal(client, f"/api/diagnosis-tasks/{created['task_id']}", timeout=30.0)
    assert body["status"] == "succeeded", body
    record = body["record"]
    assert record is not None, "漂移输出也必须保存记录"
    diagnosis = record["diagnosis"]
    keys = {d["key"] for d in diagnosis["dimensions"]}
    assert keys == {"structure_completeness", "quantified_content", "professional_language"}
    names = {d["name"] for d in diagnosis["dimensions"]}
    assert names == {"结构完整性", "内容量化程度", "语言专业性"}, "标识符形态的 name 应换回中文展示名"
    scores = [d["score"] for d in diagnosis["dimensions"]]
    assert scores == [80, 71, 90]
    # 模型写 80.33（两位小数舍入），存回精确算术平均
    assert abs(diagnosis["overall_score"] - sum(scores) / 3) < 1e-9
    assert diagnosis["issues"][0]["priority"] == "high", "severity 应映射为 priority"
    assert await count_diagnosis_records() == 1
