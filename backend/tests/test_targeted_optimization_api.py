"""工单 10：岗位定向优化 API 验收（issue 10 的后端可观察行为）。

切口是 HTTP 契约：定向优化预览的最终外发内容与范围（结构化简历 + 未识别
内容 + 所选 JD + 接收服务 + 发送范围）、任务参数固定（简历版本、目标快照、
岗位类别、优化强度；版本默认或本次覆盖）、POST/SSE 生命周期（断线恢复、
取消、用户主动重试保留绑定与参数）、成功记录（目标职位名称 + 输入快照 +
读取时 input_stale/target_stale）、失败/取消/截断不留记录、记录按目标筛选
且与匹配记录相互独立、缺失关键词只经建议确认流程写入。

请求内容断言一律读 mock 服务实际收到的请求体，不依赖真实模型输出。
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import GenerationTaskRow, SessionFactory
from mock_openai_server import MockOpenAIServer

RAW = """## 教育经历

星河大学｜计算机科学与技术

## 工作经历

星河科技｜工程师
- 负责服务开发

## 自我评价

认真负责的工程师。

## 技能清单

Python

联系方式：13800000000
"""

JD = """高级前端工程师

负责团队核心页面开发。

任职要求：
- 5 年以上经验
"""

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}


@pytest_asyncio.fixture
async def client():
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in (
            "generation_tasks",
            "optimization_records",
            "diagnosis_records",
            "matching_records",
            "model_configs",
            "current_resume",
            "resume_versions",
            "job_targets",
            "resume_edit_history",
            "resume_source_files",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


async def seed_resume(client: AsyncClient, raw_text: str = RAW) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": "定向优化验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client: AsyncClient, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "定向优化验收配置",
            "base_url": base_url,
            "model_name": "targeted-model",
            "api_key": "sk-targeted-acceptance",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def create_target(client: AsyncClient, version_id: int, payload: dict | None = None) -> dict:
    resp = await client.post(
        f"/api/resume-versions/{version_id}/job-targets",
        json=payload or {"jd": JD, "company": "示例科技"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["target"]


async def current_version_id(client: AsyncClient) -> int:
    resp = await client.get("/api/resume-versions")
    assert resp.status_code == 200, resp.text
    return resp.json()["selected_id"]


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


async def create_and_start_targeted(
    client: AsyncClient, resume: dict, config: dict, target: dict, **overrides
) -> dict:
    payload = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "job_target_id": target["id"],
    }
    payload.update(overrides)
    resp = await client.post("/api/targeted-optimization-tasks", json=payload)
    assert resp.status_code == 200, resp.text
    created = resp.json()
    resp = await client.post(f"/api/targeted-optimization-tasks/{created['task_id']}/start")
    assert resp.status_code == 200, resp.text
    return created


# ---------------------------------------------------------------------------
# 1. 预览：最终外发内容、接收服务与发送范围
# ---------------------------------------------------------------------------


async def test_targeted_preview_returns_final_content_service_and_scope(client: AsyncClient):
    """预览返回将实际发送的最终内容（结构化简历+未识别内容+所选 JD）、接收服务与范围；无需外发确认。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    resp = await client.post(
        "/api/targeted-optimization-preview",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": target["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["service"] == "http://preview-model.example/v1"
    assert body["scope"] == "targeted_optimization"
    snapshot = body["input_snapshot"]
    serialized = json.dumps(snapshot, ensure_ascii=False)
    assert "星河科技" in serialized
    assert "联系方式" in serialized
    assert "高级前端工程师" in serialized
    assert snapshot["job_target"]["id"] == target["id"]
    assert snapshot["job_target"]["jd"] == JD
    assert snapshot["allow_identity_info"] is False
    assert "13800000000" not in serialized


async def test_targeted_preview_requires_existing_target_and_current_structure(client: AsyncClient):
    """预览：岗位目标不存在 → 404；结构版本已变化 → 409；目标属于其他版本 → 409。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    resp = await client.post(
        "/api/targeted-optimization-preview",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": 999999,
        },
    )
    assert resp.status_code == 404, resp.text

    resp = await client.post(
        "/api/targeted-optimization-preview",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"] + 5,
            "config_id": config["id"],
            "job_target_id": target["id"],
        },
    )
    assert resp.status_code == 409, resp.text

    other = (await client.post("/api/resume-versions", json={"name": "其他版本"})).json()["version"]
    foreign = await create_target(client, other["id"])
    resp = await client.post(
        "/api/targeted-optimization-preview",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": foreign["id"],
        },
    )
    assert resp.status_code == 409, resp.text


# ---------------------------------------------------------------------------
# 2. 外发确认（首次 / 地址变更）与成功运行 → 独立定向优化记录
# ---------------------------------------------------------------------------


async def test_targeted_task_requires_outbound_confirmation(client: AsyncClient, mock_openai: MockOpenAIServer):
    """创建定向优化任务要求已确认外发（409）；确认前预览仍可用（首次确认 + 地址变更后再确认）。"""
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    # seed_config 已确认外发；先改地址使确认失效（服务地址变更后需重新确认）
    resp = await client.put(
        f"/api/model-configs/{config['id']}",
        json={"name": config["name"], "base_url": mock_openai.base_url + "/v2", "model_name": config["model_name"]},
    )
    assert resp.status_code == 200, resp.text
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    payload = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "job_target_id": target["id"],
    }
    resp = await client.post("/api/targeted-optimization-tasks", json=payload)
    assert resp.status_code == 409, resp.text
    assert "确认" in resp.json()["detail"]

    # 预览不受确认限制
    resp = await client.post("/api/targeted-optimization-preview", json=payload)
    assert resp.status_code == 200, resp.text


async def test_targeted_task_consent_required_before_create(client: AsyncClient, mock_openai: MockOpenAIServer):
    """从未确认过的服务创建定向优化任务 → 409（首次发送确认）。"""
    resume = await seed_resume(client)
    resp = await client.post(
        "/api/model-configs",
        json={"name": "未确认配置", "base_url": mock_openai.base_url, "model_name": "m", "api_key": "sk-x"},
    )
    config = resp.json()["config"]
    await client.post(f"/api/model-configs/{config['id']}/select")
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    resp = await client.post(
        "/api/targeted-optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": target["id"],
        },
    )
    assert resp.status_code == 409, resp.text


async def test_successful_targeted_saves_independent_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """成功 → 独立岗位定向优化记录：目标职位名称 + 输入快照 + 缺失关键词仅作建议；
    实际外发内容包含结构化简历、未识别内容与所选 JD，系统提示含岗位类别与优化强度规则（第 2、4、5 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target, job_category="前端开发", strength="深度")
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    record = body["record"]
    assert record is not None
    assert record["type"] == "targeted_optimization"
    # 目标职位名称与创建时目标快照
    assert record["target_snapshot"]["position_name"] == target["position_name"]
    assert record["target_snapshot"]["jd"] == JD
    assert record["job_target_id"] == target["id"]
    assert record["resume_id"] == version_id
    assert record["raw_revision"] == resume["rawRevision"]
    assert record["structure_revision"] == resume["structureRevision"]
    # 输入快照：结构化简历 + 未识别内容 + JD
    serialized = json.dumps(record["input_snapshot"], ensure_ascii=False)
    assert "星河科技" in serialized
    assert "联系方式" in serialized
    assert "高级前端工程师" in serialized
    # 结果：调整后的简历 + 缺失关键词/技能（只作建议，不直接写入）
    assert record["output"]["resume_text"]
    assert record["output"]["missing_keywords"] == ["页面开发"]
    assert record["output"]["missing_skills"] == ["React"]

    # 断言 mock 服务实际收到的请求内容与范围
    assert mock_openai.request_count == 1
    received = mock_openai.requests[0]
    system_content = received["messages"][0]["content"]
    user_content = received["messages"][1]["content"]
    assert '"scope": "targeted_optimization"' in user_content or '"scope":"targeted_optimization"' in user_content
    assert "高级前端工程师" in user_content
    assert "5 年以上经验" in user_content
    assert "星河科技" in user_content
    assert "13800000000" not in user_content  # 默认身份信息过滤
    # 岗位类别与优化强度规则进入系统提示（工单 09 接缝：本次覆盖值）
    assert "前端开发" in system_content
    assert "深度" in system_content
    assert "岗位定向优化" in system_content

    # 独立记录列表：按目标筛选、与匹配记录互不耦合
    resp = await client.get("/api/targeted-optimization-records")
    assert resp.status_code == 200, resp.text
    records = resp.json()["records"]
    assert len(records) == 1
    assert records[0]["type"] == "targeted_optimization"
    assert records[0]["target_snapshot"]["position_name"] == target["position_name"]
    resp = await client.get(f"/api/targeted-optimization-records?job_target_id={target['id']}")
    assert len(resp.json()["records"]) == 1
    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []  # 定向优化不产生匹配记录

    # 再次发起 → 第二条独立记录（不覆盖）
    second = await create_and_start_targeted(client, resume, config, target)
    body2 = await wait_terminal(client, f"/api/targeted-optimization-tasks/{second['task_id']}")
    assert body2["status"] == "succeeded"
    resp = await client.get("/api/targeted-optimization-records")
    assert len(resp.json()["records"]) == 2


async def test_targeted_version_default_category_and_strength(
    client: AsyncClient, mock_openai: MockOpenAIServer
):
    """未覆盖时用版本默认岗位类别与默认中度强度；覆盖值不写回版本默认（工单 09 接缝）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    # 设置版本默认类别
    resp = await client.put(
        f"/api/resume-versions/{version_id}",
        json={"job_category": "产品经理"},
    )
    assert resp.status_code == 200, resp.text
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target)
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    system_content = mock_openai.requests[-1]["messages"][0]["content"]
    assert "产品经理" in system_content
    assert "中度" in system_content

    # 任务参数定格：job_category=产品经理、strength=中度
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, created["task_id"])
        params = json.loads(task.operation_params)
        assert params["job_category"] == "产品经理"
        assert params["strength"] == "中度"
        assert params["job_target_id"] == target["id"]

    # 覆盖值只影响该任务，不写回版本默认类别
    resp = await client.get("/api/resume-versions")
    version = next(v for v in resp.json()["versions"] if v["id"] == version_id)
    assert version["job_category"] == "产品经理"
    created2 = await create_and_start_targeted(client, resume, config, target, job_category="运营")
    body2 = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created2['task_id']}")
    assert body2["status"] == "succeeded"
    async with SessionFactory() as session:
        task2 = await session.get(GenerationTaskRow, created2["task_id"])
        assert json.loads(task2.operation_params)["job_category"] == "运营"
    resp = await client.get("/api/resume-versions")
    version = next(v for v in resp.json()["versions"] if v["id"] == version_id)
    assert version["job_category"] == "产品经理"  # 未被覆盖值改写


# ---------------------------------------------------------------------------
# 3. 失败 / 取消 / 截断 → 不保存记录
# ---------------------------------------------------------------------------


async def test_failed_targeted_saves_no_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """模型服务 500 → 任务 failed、不保存定向优化记录（第 7 条）。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target)
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None

    resp = await client.get("/api/targeted-optimization-records")
    assert resp.json()["records"] == []


async def test_truncated_targeted_saves_no_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """截断输出（无完成信号）→ failed、不保存记录（第 7 条）。"""
    mock_openai.set_mode("truncated")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target)
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None

    resp = await client.get("/api/targeted-optimization-records")
    assert resp.json()["records"] == []


async def test_cancelled_targeted_saves_no_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """取消 → cancelled、丢弃迟到输出、不保存记录（第 7 条）。"""
    mock_openai.set_mode("stream_hang", chunk_interval=0.2)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target)
    await asyncio.sleep(0.5)
    resp = await client.post(f"/api/targeted-optimization-tasks/{created['task_id']}/cancel")
    assert resp.status_code == 200, resp.text
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "cancelled", body
    assert body["record"] is None
    mock_openai.set_mode("ok")
    mock_openai.hang_stop.set()

    resp = await client.get("/api/targeted-optimization-records")
    assert resp.json()["records"] == []


# ---------------------------------------------------------------------------
# 4. SSE、断线恢复、按次放行、重试保留绑定与参数
# ---------------------------------------------------------------------------


async def test_targeted_sse_events_reach_terminal(client: AsyncClient, mock_openai: MockOpenAIServer):
    """按 task_id 订阅 SSE 收到 status 事件直至终态，成功帧携带记录（第 7 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target)
    frames: list[dict] = []
    async with client.stream("GET", f"/api/targeted-optimization-tasks/{created['task_id']}/events") as response:
        assert response.status_code == 200
        current_event = None
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                current_event = line[6:].strip()
            elif line.startswith("data:") and current_event == "status":
                frames.append(json.loads(line[5:].strip()))
                if frames[-1]["status"] in TERMINAL:
                    break
    assert frames, "未收到任何 status 事件"
    assert frames[-1]["status"] == "succeeded"
    assert frames[-1]["record"] is not None
    assert frames[-1]["record"]["type"] == "targeted_optimization"


async def test_retry_binds_original_snapshot_target_and_params(client: AsyncClient, mock_openai: MockOpenAIServer):
    """失败后用户主动重试：复制原输入快照、岗位目标绑定与类别/强度参数，成功后记录归属不变（第 3、7 条）。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(
        client, resume, config, target, job_category="后端开发", strength="轻度"
    )
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "failed"

    mock_openai.set_mode("targeted_optimization_ok")
    resp = await client.post(f"/api/targeted-optimization-tasks/{created['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    retried = resp.json()
    assert retried["retried_from"] == created["task_id"]
    assert retried["input_snapshot"] == body["input_snapshot"]

    resp = await client.post(f"/api/targeted-optimization-tasks/{retried['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body2 = await wait_terminal(client, f"/api/targeted-optimization-tasks/{retried['task_id']}")
    assert body2["status"] == "succeeded", body2
    record = body2["record"]
    assert record["job_target_id"] == target["id"]
    assert record["resume_id"] == version_id
    assert record["raw_revision"] == resume["rawRevision"]

    # 重试任务行保留原绑定与参数（job_target_id + operation_params 原样复制）
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, retried["task_id"])
        assert task is not None
        assert task.job_target_id == target["id"]
        params = json.loads(task.operation_params)
        assert params["job_category"] == "后端开发"
        assert params["strength"] == "轻度"

    # 重试沿用原类别/强度参数发送
    system_content = mock_openai.requests[-1]["messages"][0]["content"]
    assert "后端开发" in system_content
    assert "轻度" in system_content


async def test_targeted_allow_identity_info_passes_phone(client: AsyncClient, mock_openai: MockOpenAIServer):
    """按次放行：allow_identity_info=true 时直接身份信息进入外发内容（第 2 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target, allow_identity_info=True)
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body

    received = mock_openai.requests[-1]
    user_content = received["messages"][1]["content"]
    assert "13800000000" in user_content
    assert body["record"]["input_snapshot"]["allow_identity_info"] is True


# ---------------------------------------------------------------------------
# 5. 记录列表按目标筛选、读取时旧内容标记、与匹配记录独立
# ---------------------------------------------------------------------------


async def test_targeted_records_list_filters_by_target(client: AsyncClient, mock_openai: MockOpenAIServer):
    """列表可按岗位目标筛选；不同目标的记录互不覆盖且与匹配记录独立（第 7 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target_a = await create_target(client, version_id, {"jd": "前端工程师\n写页面"})
    target_b = await create_target(client, version_id, {"jd": "产品经理\n做规划"})

    first = await create_and_start_targeted(client, resume, config, target_a)
    await wait_terminal(client, f"/api/targeted-optimization-tasks/{first['task_id']}")
    second = await create_and_start_targeted(client, resume, config, target_b)
    await wait_terminal(client, f"/api/targeted-optimization-tasks/{second['task_id']}")

    resp = await client.get("/api/targeted-optimization-records")
    assert len(resp.json()["records"]) == 2

    resp = await client.get(f"/api/targeted-optimization-records?job_target_id={target_a['id']}")
    records = resp.json()["records"]
    assert len(records) == 1
    assert records[0]["job_target_id"] == target_a["id"]
    assert records[0]["target_snapshot"]["jd"] == "前端工程师\n写页面"

    resp = await client.get("/api/targeted-optimization-records?job_target_id=999999")
    assert resp.json()["records"] == []

    # 匹配记录列表为空：两类记录相互独立
    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []

    # 通用优化记录列表不混入定向优化记录（独立列表）
    resp = await client.get("/api/optimization-records")
    assert resp.json()["records"] == []


async def test_targeted_and_input_changes_mark_record_stale(client: AsyncClient, mock_openai: MockOpenAIServer):
    """岗位目标或简历输入变更 → 旧记录只被标记（target_stale/input_stale），快照不被改写（第 4 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target)
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    record_id = body["record"]["id"]

    # 初始均不过期
    resp = await client.get("/api/targeted-optimization-records")
    record = resp.json()["records"][0]
    assert record["input_stale"] is False
    assert record["target_stale"] is False

    # 编辑岗位目标 → 标记基于旧目标，快照保留原值
    resp = await client.put(
        f"/api/job-targets/{target['id']}",
        json={"jd": "资深前端工程师\n改写后的 JD", "position_name": "资深前端工程师"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/targeted-optimization-records")
    record = resp.json()["records"][0]
    assert record["target_stale"] is True
    assert record["input_stale"] is False
    assert record["target_snapshot"]["jd"] == JD
    assert record["target_snapshot"]["position_name"] == target["position_name"]

    # 修改简历输入（raw_revision++）→ 标记输入过期，快照保留
    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW + "\n新增一行经历。"})
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/targeted-optimization-records")
    record = resp.json()["records"][0]
    assert record["input_stale"] is True
    assert record["raw_revision"] == resume["rawRevision"]
    assert "星河科技" in json.dumps(record["input_snapshot"], ensure_ascii=False)

    # 单条详情端点同样返回标记
    resp = await client.get(f"/api/targeted-optimization-records/{record_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["record"]["input_stale"] is True
    assert resp.json()["record"]["target_stale"] is True


# ---------------------------------------------------------------------------
# 6. 建议接缝（工单 04）：缺失关键词只作建议，接受/编辑才写入并生成修改历史
# ---------------------------------------------------------------------------


async def test_targeted_suggestions_flow_through_review(client: AsyncClient, mock_openai: MockOpenAIServer):
    """定向优化结果经 04 的建议面派生逐条建议；接受 → 写入 + 一条修改历史；
    拒绝 → 只翻状态不写入；缺失关键词不产生直接写入单元（第 5、6 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_targeted(client, resume, config, target)
    body = await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    record_id = body["record"]["id"]

    # 建议面：定向优化记录派生的建议带目标职位标题
    resp = await client.get("/api/suggestions/pending")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    targeted = [s for s in payload["suggestions"] if s["record_id"] == record_id]
    assert targeted, payload
    assert all(s["record_type"] == "targeted_optimization" for s in targeted)
    assert all(s["record_title"].startswith("岗位定向优化 · ") for s in targeted)
    assert all(s["state"] == "pending" for s in targeted)
    # 只有已识别条目成为写回单元；缺失关键词/技能不直接产生写入建议
    assert all(s["section_type"] and s["entry_index"] is not None for s in targeted)
    for suggestion in targeted:
        assert suggestion["id"] == f"{suggestion['section_type']}#{suggestion['entry_index']}"

    # 拒绝一条：只翻状态，不写简历、不留历史
    rejected = targeted[0]
    structure_before = (await client.get("/api/resume/current")).json()["resume"]["structureRevision"]
    history_before = len((await client.get("/api/resume/current/history")).json()["history"])
    resp = await client.post(
        "/api/suggestions/apply",
        json={
            "actions": [
                {"record_id": record_id, "suggestion_id": rejected["id"], "action": "reject"}
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["wrote"] is False
    assert result["history_added"] == 0
    assert result["states"][record_id][rejected["id"]] == "rejected"
    structure_after = (await client.get("/api/resume/current")).json()["resume"]["structureRevision"]
    assert structure_after == structure_before
    history_after_reject = len((await client.get("/api/resume/current/history")).json()["history"])
    assert history_after_reject == history_before

    # 接受另一条：写入关联简历版本 + 一次批量写入恰好一条修改历史
    accepted = next(s for s in targeted if s["id"] != rejected["id"])
    resp = await client.post(
        "/api/suggestions/apply",
        json={
            "actions": [
                {"record_id": record_id, "suggestion_id": accepted["id"], "action": "accept"}
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["wrote"] is True
    assert result["history_added"] == 1
    assert result["states"][record_id][accepted["id"]] == "accepted"

    # 写入内容 = 建议文本；修改历史生成（恰好新增一条）
    resume_now = (await client.get("/api/resume/current")).json()["resume"]
    assert resume_now["structureRevision"] > structure_before
    history = (await client.get("/api/resume/current/history")).json()["history"]
    assert len(history) == history_before + 1
    assert "接受 AI 建议" in history[0]["summary"]

    # 已处理状态持久化在记录上；记录原始建议与结果不可变
    resp = await client.get(f"/api/targeted-optimization-records/{record_id}")
    record = resp.json()["record"]
    assert record["suggestion_states"][rejected["id"]]["state"] == "rejected"
    assert record["suggestion_states"][accepted["id"]]["state"] == "accepted"
    assert record["output"]["missing_keywords"] == ["页面开发"]


# ---------------------------------------------------------------------------
# 7. 岗位目标删除级联（07 端点零改动，经 job_target_id 动态发现）
# ---------------------------------------------------------------------------


async def test_target_deletion_cascades_targeted_records_and_tasks(
    client: AsyncClient, mock_openai: MockOpenAIServer
):
    """删除岗位目标：影响预览计数定向优化记录与在途任务；确认后级联删除，07 端点零改动（第 7 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    kept = await create_target(client, version_id, {"jd": "前端工程师\n保留我"})
    doomed = await create_target(client, version_id, {"jd": "产品经理\n删除我"})

    done = await create_and_start_targeted(client, resume, config, doomed)
    await wait_terminal(client, f"/api/targeted-optimization-tasks/{done['task_id']}")
    # 一个在途（created）任务绑定 doomed
    resp = await client.post(
        "/api/targeted-optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": doomed["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    inflight_id = resp.json()["task_id"]

    # 影响预览：定向优化记录 1 条（optimization_records 绑定列自动发现）、绑定任务 2 个
    impact = (await client.get(f"/api/job-targets/{doomed['id']}/deletion-impact")).json()
    assert impact["bound_records"].get("optimization_records") == 1
    assert impact["tasks"] == 2

    resp = await client.delete(f"/api/job-targets/{doomed['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] is True

    # 绑定记录与任务一并删除；其他目标的记录不受影响
    resp = await client.get("/api/targeted-optimization-records")
    records = resp.json()["records"]
    assert records == [] or all(r["job_target_id"] == kept["id"] for r in records)
    async with SessionFactory() as session:
        assert await session.get(GenerationTaskRow, inflight_id) is None
        assert await session.get(GenerationTaskRow, done["task_id"]) is None


async def test_version_delete_and_clear_all_remove_targeted_records(
    client: AsyncClient, mock_openai: MockOpenAIServer
):
    """删除简历版本与清空全部数据都包含定向优化记录（第 7 条）。"""
    mock_openai.set_mode("targeted_optimization_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    dying_id = versions[0]["id"]
    target = await create_target(client, dying_id)
    created = await create_and_start_targeted(client, resume, config, target)
    await wait_terminal(client, f"/api/targeted-optimization-tasks/{created['task_id']}")

    survivor = (await client.post("/api/resume-versions", json={"name": "幸存版本"})).json()["version"]
    resp = await client.delete(f"/api/resume-versions/{dying_id}")
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/targeted-optimization-records")
    assert resp.json()["records"] == []

    await client.post(f"/api/resume-versions/{survivor['id']}/select")
    target2 = await create_target(client, survivor["id"])
    resume2 = await seed_resume(client, RAW + "\n第二版本内容。")
    created2 = await create_and_start_targeted(client, resume2, config, target2)
    await wait_terminal(client, f"/api/targeted-optimization-tasks/{created2['task_id']}")
    resp = await client.get("/api/targeted-optimization-records")
    assert len(resp.json()["records"]) == 1

    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/targeted-optimization-records")
    assert resp.json()["records"] == []
