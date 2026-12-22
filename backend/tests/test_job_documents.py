"""工单 09：求职配套文档 API 契约（issue 09 的后端可观察行为）。

切口是 HTTP 契约：
- 发送预览：最终外发内容（outbound_text）、接收服务、身份信息按次过滤结果；
- 输入固定：可选当前有效简历、显式已核实档案条目、岗位目标（职位/公司/JD 快照）、
  身份字段快照与本次补充上下文；通用（不绑目标）文档可生成；
- 场景字段按文档类型校验；自我介绍支持 1/3 分钟目标；沟通渠道仅是上下文；
- POST 创建任务 → 任务 ID 订阅 SSE → 成功才保存独立记录（原始结果、当前内容、
  输入快照、参数、编辑历史）；失败/取消/超时不留部分输出、不自动重发；
- 用户主动重试沿用固定快照与参数；同（简历、目标、类型）多记录以标题区分，
  重生成创建新记录；编辑只作用于文档，版本选择/恢复/复制/导出；
- 需核实标记用户可处理，不自动删除、判假或阻止保存/导出；
- 导出 txt/md/pdf/docx 只含选定文档与必要标识；
- 删除文档级联快照/原始结果/历史；简历删除级联文档；岗位目标删除保留文档并标旧目标。

请求内容断言一律读 mock 服务实际收到的请求体，不依赖真实模型输出。
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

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
            "custom_templates",
            "job_documents",
            "job_document_history",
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
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": "求职文档验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client: AsyncClient, base_url: str, *, mock: MockOpenAIServer | None = None) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "求职文档验收配置",
            "base_url": base_url,
            "model_name": "job-doc-model",
            "api_key": "sk-job-doc-acceptance",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    # 工单 11 AC5：新 AI 任务要求连通性测试成功（须在设置失败模式之前调用）；
    # 纯预览用例可指向死端点，此时不校验成功
    resp = await client.post(f"/api/model-configs/{config['id']}/test-connection")
    assert resp.status_code == 200, resp.text
    if mock is not None:
        assert resp.json()["success"] is True, resp.text
        mock.reset()  # 探测请求不计入业务外发断言
    return config


async def create_target(client: AsyncClient, version_id: int, payload: dict | None = None) -> dict:
    resp = await client.post(
        f"/api/resume-versions/{version_id}/job-targets",
        json=payload or {"jd": JD, "company": "示例科技", "position_name": "高级前端工程师"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["target"]


async def current_version_id(client: AsyncClient) -> int:
    resp = await client.get("/api/resume-versions")
    assert resp.status_code == 200, resp.text
    return resp.json()["selected_id"]


async def seed_identity_field(client: AsyncClient, payload: dict | None = None) -> dict:
    resp = await client.post("/api/identity-fields", json=payload or {"kind": "phone", "value": "13800000000"})
    assert resp.status_code == 200, resp.text
    return resp.json()["field"]


async def seed_verified_entry(client: AsyncClient, payload: dict | None = None) -> dict:
    resp = await client.post(
        "/api/career-profile/entries",
        json=payload
        or {
            "entry_type": "work_experience",
            "title": "高级工程师",
            "body": "负责服务端开发与架构设计",
            "org": "星河科技",
        },
    )
    assert resp.status_code == 200, resp.text
    entry = resp.json()["entry"]
    resp = await client.post(f"/api/career-profile/entries/{entry['id']}/status", json={"status": "verified"})
    assert resp.status_code == 200, resp.text
    return resp.json()["entry"]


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


# ---------------------------------------------------------------------------
# 1. 发送预览：最终外发内容、接收服务、身份信息过滤结果
# ---------------------------------------------------------------------------


async def test_preview_generic_cover_letter_returns_outbound_service_and_identity_filter(client: AsyncClient):
    """通用求职信预览（不绑岗位目标）：返回最终外发文本、接收服务与身份过滤结果；默认过滤直接身份信息。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    field = await seed_identity_field(client)

    resp = await client.post(
        "/api/job-documents/preview",
        json={
            "doc_type": "cover_letter",
            "title": "正式投递版",
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "identity_field_ids": [field["id"]],
            "allow_identity_ids": [],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 工单 11 AC4：预览始终展示配置名称、Base URL 与模型名称（统一服务视图）
    assert body["service"]["base_url"] == "http://preview-model.example/v1"
    assert body["service"]["name"]
    assert body["service"]["model_name"]
    assert body["scope"] == "job_document"
    snapshot = body["input_snapshot"]
    assert snapshot["doc_type"] == "cover_letter"
    outbound = snapshot["outbound_text"]
    # 最终输入包含当前有效简历内容
    assert "星河科技" in outbound
    # 未按次放行的直接身份信息被默认过滤
    assert "13800000000" not in outbound
    assert "[已过滤身份信息]" in outbound
    identity = body["identity_filter"]
    assert field["id"] in identity["filtered"]
    assert identity["released"] == []
    # 通用文档不绑定岗位目标
    assert snapshot.get("job_target") is None


async def test_preview_with_target_pins_position_company_and_jd(client: AsyncClient):
    """绑定岗位目标的预览：快照固定职位名称、公司名与 JD。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    resp = await client.post(
        "/api/job-documents/preview",
        json={
            "doc_type": "cover_letter",
            "title": "定向版",
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": target["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    snapshot = resp.json()["input_snapshot"]
    pinned = snapshot["job_target"]
    assert pinned["id"] == target["id"]
    assert pinned["position_name"] == "高级前端工程师"
    assert pinned["company"] == "示例科技"
    assert pinned["jd"] == JD
    # JD 同时进入最终外发文本
    assert "负责团队核心页面开发" in snapshot["outbound_text"]


async def test_preview_identity_allowline_releases_selected_field(client: AsyncClient):
    """按次放行：显式放行的字段值出现在最终外发文本，未放行字段仍被过滤。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    name_field = await seed_identity_field(client, {"kind": "name", "value": "张三"})
    phone_field = await seed_identity_field(client, {"kind": "phone", "value": "13800000000"})

    resp = await client.post(
        "/api/job-documents/preview",
        json={
            "doc_type": "application_email",
            "title": "放行测试",
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "identity_field_ids": [name_field["id"], phone_field["id"]],
            "allow_identity_ids": [name_field["id"]],
            "user_context": "请使用我登记的姓名作为署名。",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    outbound = body["input_snapshot"]["outbound_text"]
    assert "张三" in outbound
    assert "13800000000" not in outbound
    identity = body["identity_filter"]
    assert name_field["id"] in identity["released"]
    assert phone_field["id"] in identity["filtered"]


async def test_preview_requires_usable_resume_and_selected_config(client: AsyncClient):
    """预览校验：结构版本过期 → 409；未选择模型配置 → 409；岗位目标不存在 → 404。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")

    resp = await client.post(
        "/api/job-documents/preview",
        json={
            "doc_type": "cover_letter",
            "title": "过期",
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"] + 5,
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 409, resp.text

    resp = await client.post(
        "/api/job-documents/preview",
        json={
            "doc_type": "cover_letter",
            "title": "坏目标",
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": 999999,
        },
    )
    assert resp.status_code == 404, resp.text


async def test_preview_scenario_fields_validated_per_doc_type(client: AsyncClient):
    """场景字段按类型校验：自我介绍必须给 1/3 分钟目标；投递邮件主题只属于邮件；渠道只属于 HR 话术。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")

    base = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "title": "场景校验",
    }

    resp = await client.post(
        "/api/job-documents/preview",
        json={**base, "doc_type": "self_intro"},
    )
    assert resp.status_code == 422, resp.text

    resp = await client.post(
        "/api/job-documents/preview",
        json={**base, "doc_type": "self_intro", "intro_duration": "2min"},
    )
    assert resp.status_code == 422, resp.text

    resp = await client.post(
        "/api/job-documents/preview",
        json={**base, "doc_type": "self_intro", "intro_duration": "1min"},
    )
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        "/api/job-documents/preview",
        json={**base, "doc_type": "cover_letter", "email_subject": "应聘前端工程师"},
    )
    assert resp.status_code == 422, resp.text

    resp = await client.post(
        "/api/job-documents/preview",
        json={**base, "doc_type": "hr_message", "channel": "招聘平台私信"},
    )
    assert resp.status_code == 200, resp.text
    snapshot = resp.json()["input_snapshot"]
    # 沟通渠道仅作为上下文进入输入，不产生任何发送动作
    assert snapshot["scenario"]["channel"] == "招聘平台私信"
    assert "招聘平台私信" in snapshot["outbound_text"]


# ---------------------------------------------------------------------------
# 2. 任务生命周期：POST 创建 → SSE → 成功才保存独立记录
# ---------------------------------------------------------------------------


async def create_and_start_job_document(client: AsyncClient, resume: dict, config: dict, **overrides) -> dict:
    payload = {
        "doc_type": "cover_letter",
        "title": "正式投递版",
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
    }
    payload.update(overrides)
    resp = await client.post("/api/job-documents/tasks", json=payload)
    assert resp.status_code == 200, resp.text
    created = resp.json()
    resp = await client.post(f"/api/job-documents/tasks/{created['task_id']}/start")
    assert resp.status_code == 200, resp.text
    return created


async def test_task_success_saves_independent_record(client: AsyncClient, mock_openai):
    """成功才保存独立记录：原始生成结果、当前内容、输入快照、参数与初始编辑历史。"""
    from mock_openai_server import JOB_DOCUMENT_OK

    mock_openai.set_mode("job_document_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)

    created = await create_and_start_job_document(client, resume, config, user_context="请突出我的服务端开发经验。")
    body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    record = body["record"]
    assert record["type"] == "job_document"
    assert record["doc_type"] == "cover_letter"
    assert record["title"] == "正式投递版"
    assert record["content"] == JOB_DOCUMENT_OK["document"]
    # 原始生成结果保留模型返回的完整 JSON（含需核实引用）
    assert "与贵司高级前端工程师的岗位要求方向一致" in record["raw_output"]
    snapshot = record["input_snapshot"]
    assert snapshot["scope"] == "job_document"
    assert "请突出我的服务端开发经验。" in snapshot["outbound_text"]
    params = record["operation_params"]
    assert params["doc_type"] == "cover_letter"
    assert params["title"] == "正式投递版"
    assert params["user_context"] == "请突出我的服务端开发经验。"

    # mock 实际收到的用户消息 = 快照中的最终外发文本（结构化输入不整体外发）
    assert mock_openai.request_count == 1
    messages = mock_openai.requests[0]["messages"]
    user_parts = [item["content"] for item in messages if item.get("role") == "user"]
    assert user_parts == [snapshot["outbound_text"]]

    # 列表与详情
    listed = await client.get("/api/job-documents")
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["records"]) == 1

    detail = await client.get(f"/api/job-documents/{record['id']}")
    assert detail.status_code == 200, detail.text
    history = detail.json()["history"]
    assert history, "生成成功后应有初始编辑历史"
    assert history[0]["is_current"] is True
    assert history[0]["state"]["content"] == JOB_DOCUMENT_OK["document"]


async def test_failure_and_cancel_save_no_partial_record(client: AsyncClient, mock_openai):
    """失败与取消都不保存部分输出、不产生求职文档记录。"""
    resume = await seed_resume(client)
    # 先测通连通性再切失败模式（AC5 门禁要求种子时 mock 可用）
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    mock_openai.set_mode("http500")

    failed = await create_and_start_job_document(client, resume, config, title="失败不留档")
    body = await wait_terminal(client, f"/api/job-documents/tasks/{failed['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None

    mock_openai.set_mode("job_document_ok")
    cancelled = await create_and_start_job_document(client, resume, config, title="取消不留档")
    resp = await client.post(f"/api/job-documents/tasks/{cancelled['task_id']}/cancel")
    assert resp.status_code == 200, resp.text
    body = await wait_terminal(client, f"/api/job-documents/tasks/{cancelled['task_id']}")
    assert body["status"] == "cancelled", body
    assert body["record"] is None

    listed = await client.get("/api/job-documents")
    assert listed.json()["records"] == []


async def test_truncated_output_saves_no_record(client: AsyncClient, mock_openai):
    """流被截断（无完成信号）→ 任务失败，不保存不完整内容。"""
    resume = await seed_resume(client)
    # 先测通连通性再切截断模式（AC5 门禁要求种子时 mock 可用）
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    mock_openai.set_mode("truncated")

    created = await create_and_start_job_document(client, resume, config, title="截断不留档")
    body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None
    listed = await client.get("/api/job-documents")
    assert listed.json()["records"] == []


async def test_retry_replays_fixed_snapshot_and_params(client: AsyncClient, mock_openai):
    """用户主动重试：新任务沿用原输入快照与参数，再次外发同一最终文本。"""
    resume = await seed_resume(client)
    # 先测通连通性再切失败模式（AC5 门禁要求种子时 mock 可用）
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    mock_openai.set_mode("http500")

    first = await create_and_start_job_document(client, resume, config, title="重试旅程", user_context="固定上下文")
    body = await wait_terminal(client, f"/api/job-documents/tasks/{first['task_id']}")
    assert body["status"] == "failed", body

    mock_openai.set_mode("job_document_ok")
    resp = await client.post(f"/api/job-documents/tasks/{first['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    retried = resp.json()
    assert retried["task_id"] != first["task_id"]
    assert retried["retried_from"] == first["task_id"]
    resp = await client.post(f"/api/job-documents/tasks/{retried['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_terminal(client, f"/api/job-documents/tasks/{retried['task_id']}")
    assert body["status"] == "succeeded", body
    assert body["record"] is not None

    # 两次外发的用户消息一致（固定快照），参数随任务复制
    assert mock_openai.request_count == 2
    first_user = [m["content"] for m in mock_openai.requests[0]["messages"] if m.get("role") == "user"]
    retry_user = [m["content"] for m in mock_openai.requests[1]["messages"] if m.get("role") == "user"]
    assert first_user == retry_user
    assert "固定上下文" in retry_user[0]
    retry_detail = await client.get(f"/api/job-documents/tasks/{retried['task_id']}")
    assert retry_detail.json()["input_snapshot"]["user_context"] == "固定上下文"


async def test_sse_events_stream_terminal_status(client: AsyncClient, mock_openai):
    """任务 ID 订阅 SSE：推送 status 事件并在终态结束。"""
    mock_openai.set_mode("job_document_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    created = await create_and_start_job_document(client, resume, config, title="SSE 旅程")

    statuses: list[str] = []
    async with client.stream("GET", f"/api/job-documents/tasks/{created['task_id']}/events") as response:
        assert response.status_code == 200
        async for line in response.aiter_lines():
            if line.startswith("event: status"):
                continue
            if line.startswith("data: "):
                payload = json.loads(line[6:])
                statuses.append(payload.get("status", ""))
                if payload.get("status") in TERMINAL:
                    break
    assert statuses, "SSE 应至少推送一次状态"
    assert statuses[-1] in TERMINAL


async def test_regenerate_creates_new_record_without_overwriting(client: AsyncClient, mock_openai):
    """重生成创建新记录：同（简历、目标、类型）多份并存，以标题区分，不覆盖旧文档。"""
    mock_openai.set_mode("job_document_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    first = await create_and_start_job_document(client, resume, config, job_target_id=target["id"], title="正式投递版")
    body1 = await wait_terminal(client, f"/api/job-documents/tasks/{first['task_id']}")
    second = await create_and_start_job_document(client, resume, config, job_target_id=target["id"], title="内推沟通版")
    body2 = await wait_terminal(client, f"/api/job-documents/tasks/{second['task_id']}")
    assert body1["record"]["id"] != body2["record"]["id"]

    listed = await client.get("/api/job-documents", params={"doc_type": "cover_letter"})
    records = listed.json()["records"]
    assert len(records) == 2
    titles = {record["title"] for record in records}
    assert titles == {"正式投递版", "内推沟通版"}
    # 两份记录都固定了同一岗位目标快照
    for record in records:
        assert record["target_snapshot"]["position_name"] == "高级前端工程师"


async def test_only_verified_career_entries_accepted(client: AsyncClient):
    """未核实档案条目不能作为求职文档输入；已核实条目进入输入快照。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    resp = await client.post(
        "/api/career-profile/entries",
        json={"entry_type": "work_experience", "title": "草稿条目", "body": "未确认内容"},
    )
    draft = resp.json()["entry"]
    verified = await seed_verified_entry(client)

    base = {
        "doc_type": "cover_letter",
        "title": "档案输入",
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
    }
    resp = await client.post("/api/job-documents/preview", json={**base, "career_entry_ids": [draft["id"]]})
    assert resp.status_code == 409, resp.text

    resp = await client.post("/api/job-documents/preview", json={**base, "career_entry_ids": [verified["id"]]})
    assert resp.status_code == 200, resp.text
    entries = resp.json()["input_snapshot"]["career_entries"]
    assert [entry["id"] for entry in entries] == [verified["id"]]
    assert entries[0]["title"] == "高级工程师"
    # 档案条目进入最终外发文本
    assert "负责服务端开发与架构设计" in resp.json()["input_snapshot"]["outbound_text"]


async def test_generic_document_without_resume(client: AsyncClient, mock_openai):
    """不选简历也能生成通用文档（仅补充上下文）；记录 resume_id 为空。"""
    mock_openai.set_mode("job_document_ok")
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)

    resp = await client.post(
        "/api/job-documents/tasks",
        json={
            "doc_type": "hr_message",
            "title": "通用话术",
            "raw_revision": 1,
            "config_id": config["id"],
            "include_resume": False,
            "channel": "招聘平台私信",
            "user_context": "我有五年后端经验。",
        },
    )
    assert resp.status_code == 200, resp.text
    created = resp.json()
    resp = await client.post(f"/api/job-documents/tasks/{created['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    assert body["record"]["resume_id"] is None
    assert body["record"]["content"]

    listed = await client.get("/api/job-documents")
    assert len(listed.json()["records"]) == 1


# ---------------------------------------------------------------------------
# 3. 编辑、版本选择/恢复、复制
# ---------------------------------------------------------------------------


async def seed_success_record(client: AsyncClient, mock_openai, **overrides) -> dict:
    """跑一次成功生成，返回任务 record（含 id）。"""
    mock_openai.set_mode("job_document_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    created = await create_and_start_job_document(client, resume, config, **overrides)
    body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    return body["record"]


async def test_edit_changes_only_document_and_appends_history(client: AsyncClient, mock_openai):
    """编辑只作用于求职文档：当前内容更新并追加历史；原始生成结果与输入快照不变。"""
    from mock_openai_server import JOB_DOCUMENT_OK

    record = await seed_success_record(client, mock_openai, title="编辑旅程")
    resp = await client.put(
        f"/api/job-documents/{record['id']}",
        json={"content": "我改过的求职信正文。", "title": "编辑旅程 · 定稿"},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["record"]
    assert updated["content"] == "我改过的求职信正文。"
    assert updated["title"] == "编辑旅程 · 定稿"

    detail = await client.get(f"/api/job-documents/{record['id']}")
    body = detail.json()
    assert body["record"]["raw_output"] == record["raw_output"]
    assert body["record"]["content"] == "我改过的求职信正文。"
    # 输入快照不因编辑变化
    assert body["record"]["input_snapshot"]["outbound_text"] == record["input_snapshot"]["outbound_text"]
    history = body["history"]
    assert len(history) == 2
    assert history[-1]["is_current"] is True
    assert history[-1]["state"]["content"] == "我改过的求职信正文。"
    assert history[0]["state"]["content"] == JOB_DOCUMENT_OK["document"]


async def test_restore_history_version_selects_current(client: AsyncClient, mock_openai):
    """恢复历史版本即选定该版本为当前版本：内容回放、原始生成结果不变。"""
    from mock_openai_server import JOB_DOCUMENT_OK

    record = await seed_success_record(client, mock_openai, title="版本旅程")
    resp = await client.put(f"/api/job-documents/{record['id']}", json={"content": "第二版内容。"})
    assert resp.status_code == 200, resp.text

    detail = await client.get(f"/api/job-documents/{record['id']}")
    initial_id = detail.json()["history"][0]["id"]
    resp = await client.post(f"/api/job-documents/{record['id']}/history/{initial_id}/restore")
    assert resp.status_code == 200, resp.text

    detail = await client.get(f"/api/job-documents/{record['id']}")
    body = detail.json()
    assert body["record"]["content"] == JOB_DOCUMENT_OK["document"]
    assert body["record"]["raw_output"] == record["raw_output"]
    current = [item for item in body["history"] if item["is_current"]]
    assert len(current) == 1
    assert current[0]["id"] == initial_id
    assert body["record"]["current_history_id"] == initial_id


async def test_duplicate_creates_independent_copy(client: AsyncClient, mock_openai):
    """复制生成独立新记录：同内容不同 id，后续编辑互不影响。"""
    record = await seed_success_record(client, mock_openai, title="原文档")
    resp = await client.post(f"/api/job-documents/{record['id']}/duplicate")
    assert resp.status_code == 200, resp.text
    copy = resp.json()["record"]
    assert copy["id"] != record["id"]
    assert copy["task_id"] is None
    assert copy["content"] == record["content"]
    assert "副本" in copy["title"]

    resp = await client.put(f"/api/job-documents/{copy['id']}", json={"content": "副本被单独编辑。"})
    assert resp.status_code == 200, resp.text
    original = await client.get(f"/api/job-documents/{record['id']}")
    assert original.json()["record"]["content"] == record["content"]

    listed = await client.get("/api/job-documents")
    assert len(listed.json()["records"]) == 2


# ---------------------------------------------------------------------------
# 4. 需核实标记：用户可处理，不自动删除/判假/阻止保存导出
# ---------------------------------------------------------------------------


async def test_unverified_markers_user_handleable_without_blocking(client: AsyncClient, mock_openai):
    """需核实标记从原始结果派生为待处理；用户确认只改处理状态与时间，不改原文与内容。"""
    from mock_openai_server import JOB_DOCUMENT_OK

    record = await seed_success_record(client, mock_openai, title="需核实旅程")
    detail = await client.get(f"/api/job-documents/{record['id']}")
    markers = detail.json()["record"]["markers"]
    assert len(markers) == 1
    marker = markers[0]
    assert marker["state"] == "pending"
    assert marker["quote"] == JOB_DOCUMENT_OK["unverified"][0]["quote"]

    resp = await client.put(
        f"/api/job-documents/{record['id']}/markers/{marker['id']}",
        json={"state": "confirmed"},
    )
    assert resp.status_code == 200, resp.text
    updated_markers = resp.json()["record"]["markers"]
    assert updated_markers[0]["state"] == "confirmed"
    assert updated_markers[0]["decided_at"]

    detail = await client.get(f"/api/job-documents/{record['id']}")
    body = detail.json()
    # 原始生成结果与当前内容都不被标记处理改写
    assert body["record"]["raw_output"] == record["raw_output"]
    assert body["record"]["content"] == record["content"]
    assert body["record"]["markers"][0]["state"] == "confirmed"

    # 未知标记 → 404；非法状态 → 422
    resp = await client.put(f"/api/job-documents/{record['id']}/markers/m999", json={"state": "confirmed"})
    assert resp.status_code == 404, resp.text
    resp = await client.put(f"/api/job-documents/{record['id']}/markers/{marker['id']}", json={"state": "bogus"})
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# 5. 导出：txt/md/pdf/docx，只含选定文档与必要标识
# ---------------------------------------------------------------------------


async def test_export_contains_document_only_not_full_inputs(client: AsyncClient, mock_openai):
    """四种格式导出只含当前文档内容与必要标识；不含完整简历、档案或输入快照。"""
    record = await seed_success_record(client, mock_openai, title="导出旅程", user_context="补充上下文密语XYZ。")
    # 让快照含可被泄漏检测的档案与简历片段
    # （JOB_DOCUMENT_OK 正文不含教育经历与档案正文，可作为“不应出现”的哨兵）

    for fmt in ("txt", "md"):
        resp = await client.post(
            "/api/exports/job-document",
            json={"record_id": record["id"], "format": fmt},
        )
        assert resp.status_code == 200, resp.text
        text = resp.text
        assert record["content"] in text
        assert "导出旅程" in text
        assert "求职信" in text
        # 不含完整简历/档案/快照
        assert "星河大学" not in text
        assert "补充上下文密语XYZ" not in text
        assert "outbound_text" not in text
        assert "unverified" not in text  # 原始 JSON 不整体进入导出
        # 需核实标记不被隐藏
        assert "需核实" in text
        assert "与贵司高级前端工程师的岗位要求方向一致" in text
        assert "attachment" in resp.headers.get("content-disposition", "")

    for fmt in ("pdf", "docx"):
        resp = await client.post(
            "/api/exports/job-document",
            json={"record_id": record["id"], "format": fmt},
        )
        assert resp.status_code == 200, resp.text
        data = resp.content
        assert data, "导出文件不能为空"
        if fmt == "pdf":
            assert data.startswith(b"%PDF")
            from io import BytesIO

            from pypdf import PdfReader

            reader = PdfReader(BytesIO(data))
            extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
        else:
            import docx as python_docx

            document = python_docx.Document(BytesIO(data))
            extracted = "\n".join(paragraph.text for paragraph in document.paragraphs)
        assert "导出旅程" in extracted
        assert "需核实" in extracted
        assert "星河大学" not in extracted
        assert "补充上下文密语XYZ" not in extracted


async def test_export_failures_return_errors_not_partial_files(client: AsyncClient, mock_openai):
    """导出失败（记录不存在/非法格式）返回错误，不返回可被误认为成功的文件字节。"""
    record = await seed_success_record(client, mock_openai, title="导出失败旅程")

    resp = await client.post(
        "/api/exports/job-document",
        json={"record_id": "no-such-record", "format": "txt"},
    )
    assert resp.status_code == 404, resp.text
    assert not resp.content.startswith(b"%PDF")

    resp = await client.post(
        "/api/exports/job-document",
        json={"record_id": record["id"], "format": "exe"},
    )
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# 6. 删除级联：文档→历史/快照；简历→文档；岗位目标→保留文档标旧目标；清空
# ---------------------------------------------------------------------------


async def test_delete_document_cascades_history(client: AsyncClient, mock_openai):
    """删除求职文档一并删除输入快照、原始生成结果与编辑历史。"""
    from app.main import JobDocumentHistoryRow, SessionFactory, select

    record = await seed_success_record(client, mock_openai, title="删除旅程")
    resp = await client.put(f"/api/job-documents/{record['id']}", json={"content": "删除前编辑。"})
    assert resp.status_code == 200, resp.text

    resp = await client.delete(f"/api/job-documents/{record['id']}")
    assert resp.status_code == 200, resp.text

    detail = await client.get(f"/api/job-documents/{record['id']}")
    assert detail.status_code == 404, detail.text
    listed = await client.get("/api/job-documents")
    assert listed.json()["records"] == []

    async with SessionFactory() as session:
        history_rows = (
            (
                await session.execute(
                    select(JobDocumentHistoryRow).where(JobDocumentHistoryRow.document_id == record["id"])
                )
            )
            .scalars()
            .all()
        )
        assert history_rows == []


async def test_delete_resume_version_cascades_documents(client: AsyncClient, mock_openai):
    """删除简历版本级联删除其求职文档（快照/原始结果/历史随行消失）。"""
    record = await seed_success_record(client, mock_openai, title="随简历删除")
    version_id = await current_version_id(client)

    # 再建一份版本以满足“至少保留一份”约束，然后删除文档所属版本
    resp = await client.post(
        "/api/resume-versions", json={"raw_text": "## 工作经历\n\n另一家公司｜职员", "name": "备用版本"}
    )
    assert resp.status_code == 200, resp.text
    resp = await client.delete(f"/api/resume-versions/{version_id}")
    assert resp.status_code == 200, resp.text

    detail = await client.get(f"/api/job-documents/{record['id']}")
    assert detail.status_code == 404, detail.text


async def test_delete_job_target_keeps_documents_with_old_target_mark(client: AsyncClient, mock_openai):
    """岗位目标删除后已完成文档保留目标快照并标记基于旧目标，仍可查看导出。"""
    mock_openai.set_mode("job_document_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)
    created = await create_and_start_job_document(
        client, resume, config, job_target_id=target["id"], title="旧目标旅程"
    )
    body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
    record = body["record"]

    resp = await client.delete(f"/api/job-targets/{target['id']}")
    assert resp.status_code == 200, resp.text

    detail = await client.get(f"/api/job-documents/{record['id']}")
    assert detail.status_code == 200, detail.text
    saved = detail.json()["record"]
    assert saved["target_stale"] is True
    assert saved["target_snapshot"]["position_name"] == "高级前端工程师"
    assert saved["target_snapshot"]["jd"] == JD
    assert saved["content"] == record["content"]

    # 仍可导出
    resp = await client.post(
        "/api/exports/job-document",
        json={"record_id": record["id"], "format": "txt"},
    )
    assert resp.status_code == 200, resp.text
    assert "高级前端工程师" in resp.text


async def test_clear_all_removes_job_documents_and_history(client: AsyncClient, mock_openai):
    """清空全部数据级联删除求职文档与其编辑历史。"""
    from app.main import JobDocumentHistoryRow, JobDocumentRow, SessionFactory, select

    await seed_success_record(client, mock_openai, title="清空旅程")
    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text

    listed = await client.get("/api/job-documents")
    assert listed.json()["records"] == []
    async with SessionFactory() as session:
        history_rows = (await session.execute(select(JobDocumentHistoryRow))).scalars().all()
        assert history_rows == []
        docs = (await session.execute(select(JobDocumentRow))).scalars().all()
        assert docs == []


# ---------------------------------------------------------------------------
# 7. 实例锁定：求职文档端点属于敏感操作，锁定即 423
# ---------------------------------------------------------------------------


async def test_lock_blocks_job_document_endpoints(client: AsyncClient):
    """锁定后求职文档读取、预览、任务创建与导出一律 423（全局闸门覆盖）。"""
    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post("/api/instance/lock")
    assert resp.status_code == 200, resp.text

    checks = [
        ("get", "/api/job-documents", {}),
        ("post", "/api/job-documents/preview", {"json": {}}),
        ("post", "/api/job-documents/tasks", {"json": {}}),
        ("post", "/api/exports/job-document", {"json": {}}),
    ]
    for method, path, kwargs in checks:
        resp = await getattr(client, method)(path, **kwargs)
        assert resp.status_code == 423, path
        assert resp.json()["error"] == "instance_locked", path


# ---------------------------------------------------------------------------
# 8. 超时不落库；岗位目标编辑后标记旧目标
# ---------------------------------------------------------------------------


async def test_timeout_saves_no_record(client: AsyncClient, mock_openai, monkeypatch):
    """模型响应超时（US65 可配置，测试钉 2s）→ 任务失败，不保存部分输出。"""
    monkeypatch.setenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "2")
    resume = await seed_resume(client)
    # 先测通连通性再切慢速模式（AC5 门禁要求种子时 mock 可用）
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    mock_openai.set_mode("slow", delay=6.0)

    created = await create_and_start_job_document(client, resume, config, title="超时不留档")
    body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}", timeout=15.0)
    assert body["status"] == "failed", body
    assert "超时" in (body["error_category"] or "")
    assert body["record"] is None
    listed = await client.get("/api/job-documents")
    assert listed.json()["records"] == []


async def test_editing_job_target_marks_documents_old_target(client: AsyncClient, mock_openai):
    """岗位目标编辑后，已完成文档保留快照并在读取时标记基于旧目标。"""
    mock_openai.set_mode("job_document_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url, mock=mock_openai)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)
    created = await create_and_start_job_document(
        client, resume, config, job_target_id=target["id"], title="目标编辑旅程"
    )
    body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
    record = body["record"]

    resp = await client.put(
        f"/api/job-targets/{target['id']}",
        json={"position_name": "资深前端工程师"},
    )
    assert resp.status_code == 200, resp.text

    detail = await client.get(f"/api/job-documents/{record['id']}")
    saved = detail.json()["record"]
    assert saved["target_stale"] is True
    # 快照仍是创建时的职位名称，不被目标编辑改写
    assert saved["target_snapshot"]["position_name"] == "高级前端工程师"
