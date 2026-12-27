"""JSON 输出路径格式校验失败自动重试一次（prompt-optimization AC-03）。

观察 seam：任务终态（HTTP 任务接口）+ mock 模型服务收到的请求序列。
契约：格式类错误携带反馈重试恰好一次；重试成功 → succeeded，仍失败 → failed。

AC-03 的端到端用例直测诊断路径；匹配/定向优化/面试/求职文档 4 条 JSON 路径
与诊断共享同一实现 ``stream_and_extract_json``（main.py），机制等价——
共享实现即被测契约，其余路径的接入由各自生命周期测试保证。
"""

import asyncio

import pytest
from mock_openai_server import UNRECOGNIZED_TITLE, MockOpenAIServer

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}

# 未识别片段标题以 mock 服务的常量为单一事实源（mock 的润色响应也用它构造）
RAW_RESUME = f"""{UNRECOGNIZED_TITLE}

## 工作经历

星河科技｜工程师
- 负责服务开发
"""


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


async def seed_resume(client) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": "格式重试简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "格式重试配置",
            "base_url": base_url,
            "model_name": "retry-model",
            "api_key": "sk-retry-test",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def wait_task_terminal(client, path: str, timeout: float = 20.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(path)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if body["status"] in TERMINAL:
            return body
        await asyncio.sleep(0.05)
    raise AssertionError(f"任务未在 {timeout}s 内到达终态: {path}")


async def run_diagnosis_task(client, mock_openai: MockOpenAIServer) -> tuple[dict, str]:
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    resp = await client.post(
        "/api/diagnosis-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    resp = await client.post(f"/api/diagnosis-tasks/{task_id}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_task_terminal(client, f"/api/diagnosis-tasks/{task_id}")
    return body, task_id


async def test_format_error_retries_once_then_succeeds(client, mock_openai):
    """AC-03：首答格式非法 → 携带错误反馈重试一次 → 第二答合法 → 任务成功。"""
    mock_openai.set_mode("diagnosis_invalid_then_ok")

    body, _task_id = await run_diagnosis_task(client, mock_openai)

    assert body["status"] == "succeeded", body
    assert mock_openai.request_count == 2, "格式错误必须恰好重试一次"
    retry_messages = mock_openai.requests[1]["messages"]
    assert retry_messages[-2]["role"] == "assistant"  # 携带首次输出供模型对照
    assert retry_messages[-1]["role"] == "user"
    feedback = retry_messages[-1]["content"]
    assert "未通过格式校验" in feedback, feedback


async def test_format_error_fails_after_exactly_one_retry(client, mock_openai):
    """AC-03：重试后仍格式非法 → 任务失败，且总请求数恰为 2（不无限重试）。"""
    mock_openai.set_mode("diagnosis_invalid_always")

    body, _task_id = await run_diagnosis_task(client, mock_openai)

    assert body["status"] == "failed", body
    assert mock_openai.request_count == 2, "重试上限为一次，不得继续请求模型"


async def run_polish_task(client, mock_openai: MockOpenAIServer) -> dict:
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    resp = await client.post(
        "/api/resume-polish-tasks",
        json={"raw_revision": resume["rawRevision"], "config_id": config["id"]},
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    resp = await client.post(f"/api/optimization-tasks/{task_id}/start")
    assert resp.status_code == 200, resp.text
    return await wait_task_terminal(client, f"/api/optimization-tasks/{task_id}")


async def test_missing_unrecognized_segment_retries_then_succeeds(client, mock_openai):
    """AC-04：润色输出丢失未识别片段 → 携带反馈重试一次 → 补回后任务成功。"""
    mock_openai.set_mode("polish_missing_then_ok")

    body = await run_polish_task(client, mock_openai)

    assert body["status"] == "succeeded", body
    assert mock_openai.request_count == 2, "片段缺失必须恰好重试一次"
    retry_messages = mock_openai.requests[1]["messages"]
    assert retry_messages[-2]["role"] == "assistant"
    feedback = retry_messages[-1]["content"]
    assert "未识别内容片段" in feedback, feedback
    assert UNRECOGNIZED_TITLE in feedback, "反馈应点名缺失的片段"


async def test_missing_unrecognized_segment_fails_after_one_retry(client, mock_openai):
    """AC-04：重试后仍丢失片段 → 任务失败，总请求数恰为 2。"""
    mock_openai.set_mode("polish_missing_always")

    body = await run_polish_task(client, mock_openai)

    assert body["status"] == "failed", body
    assert mock_openai.request_count == 2, "重试上限为一次，不得继续请求模型"
    # 失败文案为固定脱敏文本，不携带简历片段正文
    assert UNRECOGNIZED_TITLE not in (body.get("error_category") or "")
