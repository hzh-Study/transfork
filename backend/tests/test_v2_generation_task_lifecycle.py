"""工单 11：V2 生成任务生命周期与模板应用（统一 08/09 任务层）。

切口是 HTTP 契约 + mock 服务实际收到的请求体：
- 任务创建时钉住模板内容快照（最多一个模板），模板后续编辑/删除不改历史任务；
- 模板规则真实进入外发系统提示（模板影响表达，事实约束优先）；
- 发送前预览统一展示最终文本、接收服务（配置名称/Base URL/模型）、身份过滤结果、
  生成参数与事实约束摘要；Base URL 变更后需重新确认；
- 连通性测试成功后配置才可用于新 AI 任务，测试只发最小请求；
- 失败/取消/超时/格式错误不保存成功记录；断线不重复外发；主动重试重放
  固定快照与参数并重新预览；
- 来源变化标记基于旧内容，写回前校验版本；
- 离线/服务不可用不排队、不切换、不自动重试，本地功能可用；
- 锁定/重启/删除归属对象/清空取消在途任务并丢弃迟到结果。
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from httpx import AsyncClient

from mock_openai_server import MockOpenAIServer

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


RAW = """## 教育经历

星河大学｜计算机科学与技术

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python
"""


async def seed_resume_revisions(client: AsyncClient) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW, "version_name": "工单11验收简历"})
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


async def seed_config(client: AsyncClient, base_url: str, *, name: str = "工单11验收配置") -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": name,
            "base_url": base_url,
            "model_name": "v2-11-model",
            "api_key": "sk-v2-11-test",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    # AC5：新 AI 任务要求连通性测试成功——种子配置先测通（须在设置失败模式之前调用）
    resp = await client.post(f"/api/model-configs/{config['id']}/test-connection")
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True, resp.text
    return config


async def seed_template(client: AsyncClient, *, name: str = "简洁表达模板") -> dict:
    resp = await client.post(
        "/api/templates",
        json={
            "name": name,
            "optimization_rules": ["每段经历以结果开头"],
            "keyword_preferences": ["稳定性", "用户增长"],
            "expression_style": "克制、简洁",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["template"]


def interview_payload(resume: dict, config: dict, **overrides) -> dict:
    payload = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "categories": ["resume_followup", "behavioral", "professional", "general"],
        "question_count": 4,
    }
    payload.update(overrides)
    return payload


def job_document_payload(resume: dict, config: dict, **overrides) -> dict:
    payload = {
        "doc_type": "cover_letter",
        "title": "工单11求职信",
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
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


class TestInterviewTemplateSnapshot:
    async def test_interview_task_pins_and_applies_template_snapshot(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC2：任务创建时钉住模板内容快照，模板规则进入外发系统提示。"""
        mock_openai.set_mode("interview_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url)
        mock_openai.reset()  # 连通性探测不计入业务外发断言
        template = await seed_template(client)

        created_resp = await client.post(
            "/api/interview-tasks",
            json=interview_payload(resume, config, template_id=template["id"]),
        )
        assert created_resp.status_code == 200, created_resp.text
        created = created_resp.json()

        # 创建即钉住：预览/创建响应暴露参数，含模板内容快照
        snapshot = created["params"]["template_snapshot"]
        assert snapshot is not None
        assert snapshot["template_id"] == template["id"]
        assert snapshot["template_name"] == template["name"]
        assert snapshot["optimization_rules"] == ["每段经历以结果开头"]
        assert snapshot["keyword_preferences"] == ["稳定性", "用户增长"]
        assert snapshot["expression_style"] == "克制、简洁"
        assert snapshot["format_version"] == "1"
        assert "template_id" in snapshot and "snapshot_at" in snapshot

        # 模板真实应用于外发：系统提示携带模板规则与关键词偏好
        resp = await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        assert resp.status_code == 200, resp.text
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            body = (await client.get(f"/api/interview-tasks/{created['task_id']}")).json()
            if body["status"] in TERMINAL:
                break
            await asyncio.sleep(0.1)
        assert body["status"] == "succeeded", body

        assert mock_openai.request_count == 1
        system_prompt = mock_openai.requests[0]["messages"][0]["content"]
        assert "每段经历以结果开头" in system_prompt
        assert "用户增长" in system_prompt

        # 成功记录的生成参数保存同一份快照
        records = (await client.get("/api/interview-records")).json()["records"]
        assert len(records) == 1
        stored = records[0]["generation_params"]["template_snapshot"]
        assert stored["template_id"] == template["id"]
        assert stored["optimization_rules"] == ["每段经历以结果开头"]

    async def test_template_edit_and_delete_keep_task_snapshot_immutable(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC2 + 工单10：模板后续编辑、删除不改变已创建任务的快照；重试重放同一快照。"""
        resume = await seed_resume_revisions(client)
        # 先测通再切失败模式：连通性测试必须在 mock 可用时完成（AC5）
        config = await seed_config(client, mock_openai.base_url)
        mock_openai.set_mode("http500")
        template = await seed_template(client)

        created = (
            await client.post(
                "/api/interview-tasks",
                json=interview_payload(resume, config, template_id=template["id"]),
            )
        ).json()
        pinned = created["params"]["template_snapshot"]
        assert pinned["template_id"] == template["id"]

        # 模板被编辑（规则、关键词、风格全换）
        resp = await client.put(
            f"/api/templates/{template['id']}",
            json={
                "optimization_rules": ["完全不同的规则"],
                "keyword_preferences": ["新关键词"],
                "expression_style": "华丽",
            },
        )
        assert resp.status_code == 200, resp.text

        # 任务参数中的快照不随模板编辑变化
        body = (await client.get(f"/api/interview-tasks/{created['task_id']}")).json()
        assert body["params"]["template_snapshot"] == pinned

        # 任务失败后主动重试：重放固定快照与参数（含模板快照），并可重新预览
        await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        body = await wait_terminal(client, f"/api/interview-tasks/{created['task_id']}")
        assert body["status"] == "failed", body

        mock_openai.set_mode("interview_ok")
        retry_resp = await client.post(f"/api/interview-tasks/{created['task_id']}/retry")
        assert retry_resp.status_code == 200, retry_resp.text
        retry = retry_resp.json()
        assert retry["params"]["template_snapshot"] == pinned
        # 重新预览：服务信息（配置名称/Base URL/模型）与最终文本可再次展示
        assert retry["preview"]["service"]["name"]
        assert retry["preview"]["service"]["base_url"] == mock_openai.base_url
        assert retry["preview"]["service"]["model_name"]
        assert retry["preview"]["final_text"] == created["input_snapshot"]["final_text"]

        # 模板随后被删除：已在途/已建任务的快照与重试仍可用
        resp = await client.delete(f"/api/templates/{template['id']}")
        assert resp.status_code == 200, resp.text
        body = (await client.get(f"/api/interview-tasks/{created['task_id']}")).json()
        assert body["params"]["template_snapshot"] == pinned

    async def test_task_accepts_at_most_one_template(self, client: AsyncClient, mock_openai: MockOpenAIServer) -> None:
        """AC2：一次任务最多一个模板——标量字段结构上只允许一个，列表值 422。"""
        mock_openai.set_mode("interview_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url)
        template_a = await seed_template(client, name="模板甲")
        template_b = await seed_template(client, name="模板乙")

        resp = await client.post(
            "/api/interview-tasks",
            json=interview_payload(resume, config, template_id=[template_a["id"], template_b["id"]]),
        )
        assert resp.status_code == 422, resp.text

        # 不存在的模板拒绝创建
        resp = await client.post(
            "/api/interview-tasks",
            json=interview_payload(resume, config, template_id=999999),
        )
        assert resp.status_code == 404, resp.text

    async def test_disabled_template_cannot_be_attached(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """模板导入默认未启用；未启用模板不可被新任务选择。"""
        mock_openai.set_mode("interview_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url)
        template = await seed_template(client, name="待启用模板")
        resp = await client.post(f"/api/templates/{template['id']}/disable")
        assert resp.status_code == 200, resp.text

        resp = await client.post(
            "/api/interview-tasks",
            json=interview_payload(resume, config, template_id=template["id"]),
        )
        assert resp.status_code == 409, resp.text


class TestJobDocumentTemplateAndPreview:
    async def test_job_document_task_pins_and_applies_template_snapshot(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC2：求职文档任务创建时钉住模板内容快照，模板规则进入外发系统提示。"""
        mock_openai.set_mode("job_document_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11文档配置")
        mock_openai.reset()  # 连通性探测不计入业务外发断言
        template = await seed_template(client, name="求职信模板")

        created_resp = await client.post(
            "/api/job-documents/tasks",
            json=job_document_payload(resume, config, template_id=template["id"]),
        )
        assert created_resp.status_code == 200, created_resp.text
        created = created_resp.json()

        snapshot = created["params"]["template_snapshot"]
        assert snapshot is not None
        assert snapshot["template_id"] == template["id"]
        assert snapshot["template_name"] == template["name"]
        assert snapshot["optimization_rules"] == ["每段经历以结果开头"]

        resp = await client.post(f"/api/job-documents/tasks/{created['task_id']}/start")
        assert resp.status_code == 200, resp.text
        body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
        assert body["status"] == "succeeded", body

        # 模板真实应用于外发：系统提示携带模板规则
        assert mock_openai.request_count == 1
        system_prompt = mock_openai.requests[0]["messages"][0]["content"]
        assert "每段经历以结果开头" in system_prompt
        assert "用户增长" in system_prompt

        # 任务参数（含模板快照）可读回，成功记录保留参数
        task_body = (await client.get(f"/api/job-documents/tasks/{created['task_id']}")).json()
        assert task_body["params"]["template_snapshot"] == snapshot
        records = (await client.get("/api/job-documents")).json()["records"]
        assert len(records) == 1
        detail = (await client.get(f"/api/job-documents/{records[0]['id']}")).json()["record"]
        assert detail["operation_params"]["template_snapshot"]["template_id"] == template["id"]

    async def test_job_document_template_edit_delete_and_retry_keep_snapshot(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC2/AC7：模板编辑、删除不改历史任务；失败重试重放固定参数并重新预览。"""
        resume = await seed_resume_revisions(client)
        # 先测通再切失败模式：连通性测试必须在 mock 可用时完成（AC5）
        config = await seed_config(client, mock_openai.base_url, name="工单11文档重试配置")
        mock_openai.set_mode("http500")
        template = await seed_template(client, name="重试快照模板")

        created = (
            await client.post(
                "/api/job-documents/tasks",
                json=job_document_payload(resume, config, template_id=template["id"]),
            )
        ).json()
        pinned = created["params"]["template_snapshot"]

        resp = await client.put(
            f"/api/templates/{template['id']}",
            json={"optimization_rules": ["改掉的规则"], "keyword_preferences": ["换掉的词"]},
        )
        assert resp.status_code == 200, resp.text
        resp = await client.delete(f"/api/templates/{template['id']}")
        assert resp.status_code == 200, resp.text

        body = (await client.get(f"/api/job-documents/tasks/{created['task_id']}")).json()
        assert body["params"]["template_snapshot"] == pinned

        await client.post(f"/api/job-documents/tasks/{created['task_id']}/start")
        body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
        assert body["status"] == "failed", body

        mock_openai.set_mode("job_document_ok")
        retry_resp = await client.post(f"/api/job-documents/tasks/{created['task_id']}/retry")
        assert retry_resp.status_code == 200, retry_resp.text
        retry = retry_resp.json()
        assert retry["params"]["template_snapshot"] == pinned
        # 重新预览：服务信息与固定外发文本可再次展示
        assert retry["preview"]["service"]["name"]
        assert retry["preview"]["service"]["base_url"] == mock_openai.base_url
        assert retry["preview"]["service"]["model_name"]
        assert retry["preview"]["final_text"] == created["input_snapshot"]["outbound_text"]
        assert retry["preview"]["fact_constraints"]

    async def test_job_document_preview_unified_service_params_and_constraints(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC3/AC4：预览统一展示接收服务（名称/Base URL/模型）、生成参数、模板与事实约束摘要。"""
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11预览配置")
        template = await seed_template(client, name="预览模板")

        resp = await client.post(
            "/api/job-documents/preview",
            json=job_document_payload(resume, config, template_id=template["id"], user_context="请使用正式语气。"),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        service = body["service"]
        assert service["name"] == "工单11预览配置"
        assert service["base_url"] == mock_openai.base_url
        assert service["model_name"] == "v2-11-model"
        assert service["config_revision"] >= 1

        params = body["params"]
        assert params["doc_type"] == "cover_letter"
        assert params["title"] == "工单11求职信"
        assert params["user_context"] == "请使用正式语气。"
        assert params["template_snapshot"]["template_id"] == template["id"]
        assert body["template"]["template_id"] == template["id"]

        constraints = body["fact_constraints"]
        assert any("不补造事实" in line for line in constraints)
        assert any("身份信息默认过滤" in line for line in constraints)
        assert any("模板" in line for line in constraints)
        # 既有契约保留：外发文本与身份过滤结果
        assert "星河科技" in body["input_snapshot"]["outbound_text"]
        assert "identity_filter" in body["input_snapshot"]

        # Base URL 变更后重新确认（AC4）：预览仍显示新地址，创建被拒直到重新确认
        resp = await client.put(
            f"/api/model-configs/{config['id']}",
            json={"name": config["name"], "base_url": "http://127.0.0.1:9/v1", "model_name": config["model_name"]},
        )
        assert resp.status_code == 200, resp.text
        resp = await client.post(
            "/api/job-documents/preview",
            json=job_document_payload(resume, config, template_id=template["id"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["service"]["base_url"] == "http://127.0.0.1:9/v1"
        resp = await client.post(
            "/api/job-documents/tasks",
            json=job_document_payload(resume, config, template_id=template["id"]),
        )
        assert resp.status_code == 409, resp.text
        resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
        assert resp.status_code == 200, resp.text
        resp = await client.post(
            "/api/job-documents/tasks",
            json=job_document_payload(resume, config, template_id=template["id"]),
        )
        assert resp.status_code == 200, resp.text

    async def test_job_document_rejects_second_or_unknown_template(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC2：一次任务最多一个模板；不存在的模板 404。"""
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11模板限制配置")
        template = await seed_template(client, name="唯一模板")

        resp = await client.post(
            "/api/job-documents/tasks",
            json=job_document_payload(resume, config, template_id=[template["id"], template["id"] + 1]),
        )
        assert resp.status_code == 422, resp.text
        resp = await client.post(
            "/api/job-documents/tasks",
            json=job_document_payload(resume, config, template_id=999999),
        )
        assert resp.status_code == 404, resp.text


async def seed_untested_config(client: AsyncClient, base_url: str, *, name: str) -> dict:
    """建配置 + 选定 + 外发确认，但不做连通性测试（AC5 门禁保持关闭）。"""
    resp = await client.post(
        "/api/model-configs",
        json={"name": name, "base_url": base_url, "model_name": "v2-11-model", "api_key": "sk-v2-11-test"},
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


class TestConnectivityGate:
    async def test_new_tasks_require_successful_connectivity_test(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC5：连通性测试成功前不能创建新 AI 任务；测试只发最小请求，不带任何业务数据。"""
        mock_openai.set_mode("ok")
        resume = await seed_resume_revisions(client)
        # 身份资料与简历都在库中：用来证明最小请求不携带它们
        resp = await client.post("/api/identity-fields", json={"kind": "phone", "value": "13900001111"})
        assert resp.status_code == 200, resp.text
        config = await seed_untested_config(client, mock_openai.base_url, name="未测通配置")

        # 创建被拒：面试与求职文档同门禁
        resp = await client.post("/api/interview-tasks", json=interview_payload(resume, config))
        assert resp.status_code == 409, resp.text
        assert "连通性测试" in resp.json()["detail"]
        resp = await client.post("/api/job-documents/tasks", json=job_document_payload(resume, config))
        assert resp.status_code == 409, resp.text
        assert "连通性测试" in resp.json()["detail"]

        # 预览是本地组装、不外发：不受门禁限制（AC3 发送前预览仍可用）
        resp = await client.post("/api/interview-preview", json=interview_payload(resume, config))
        assert resp.status_code == 200, resp.text

        # 连通性测试：最小请求 + 只回状态与时间类字段
        mock_openai.reset()
        resp = await client.post(f"/api/model-configs/{config['id']}/test-connection")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["success"] is True, body
        assert set(body) == {"success", "category", "technical_detail"}
        assert mock_openai.request_count == 1
        sent = mock_openai.requests[0]
        assert sent["stream"] is False
        assert sent["max_tokens"] == 4
        assert sent["messages"] == [{"role": "user", "content": "Reply with exactly OK."}]
        serialized = json.dumps(sent, ensure_ascii=False)
        assert "星河" not in serialized, "连通性测试不得发送简历或档案内容"
        assert "13900001111" not in serialized, "连通性测试不得发送身份资料"
        assert "sk-v2-11-test" not in serialized, "连通性测试正文不得包含 API Key"
        assert "工单11" not in serialized and "教育经历" not in serialized

        # 测试成功后创建放行
        resp = await client.post("/api/interview-tasks", json=interview_payload(resume, config))
        assert resp.status_code == 200, resp.text
        resp = await client.post("/api/job-documents/tasks", json=job_document_payload(resume, config))
        assert resp.status_code == 200, resp.text

    async def test_failed_connectivity_keeps_gate_closed_until_success(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC5：测试失败只记失败状态，门禁保持关闭；再次测通后才放行。"""
        resume = await seed_resume_revisions(client)
        config = await seed_untested_config(client, mock_openai.base_url, name="测败配置")

        mock_openai.set_mode("http500")
        resp = await client.post(f"/api/model-configs/{config['id']}/test-connection")
        assert resp.status_code == 200, resp.text
        assert resp.json()["success"] is False

        resp = await client.post("/api/interview-tasks", json=interview_payload(resume, config))
        assert resp.status_code == 409, resp.text
        assert "连通性测试" in resp.json()["detail"]

        mock_openai.set_mode("ok")
        resp = await client.post(f"/api/model-configs/{config['id']}/test-connection")
        assert resp.json()["success"] is True, resp.text
        resp = await client.post("/api/interview-tasks", json=interview_payload(resume, config))
        assert resp.status_code == 200, resp.text


class TestSourceAssociationAndStale:
    async def test_job_document_midflight_source_change_completes_and_marks_stale(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC8/US225：任务运行中来源简历被修改 → 仍按旧快照完成，记录标记基于旧内容。"""
        mock_openai.set_mode("job_document_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11旧内容配置")

        created = (await client.post("/api/job-documents/tasks", json=job_document_payload(resume, config))).json()

        # 任务创建后、启动前，来源简历被其他会话修改（raw_revision 递增）
        resp = await client.put(
            "/api/resume/current",
            json={
                "raw_text": RAW + "\n\n## 工作经历\n\n新公司｜新岗位\n- 新的工作内容\n",
                "raw_revision": resume["rawRevision"],
            },
        )
        assert resp.status_code == 200, resp.text

        await client.post(f"/api/job-documents/tasks/{created['task_id']}/start")
        body = await wait_terminal(client, f"/api/job-documents/tasks/{created['task_id']}")
        assert body["status"] == "succeeded", body

        records = (await client.get("/api/job-documents")).json()["records"]
        assert len(records) == 1
        record = records[0]
        assert record["input_stale"] is True, "来源简历变化后旧记录必须标记基于旧内容"
        # 快照仍是创建时的外发文本（基于旧内容完成）
        detail = (await client.get(f"/api/job-documents/{record['id']}")).json()["record"]
        assert detail["input_snapshot"]["outbound_text"] == created["input_snapshot"]["outbound_text"]

    async def test_resume_version_delete_midflight_discards_late_result(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC6/AC10：删除归属简历版本 → 在途任务随级联消失，迟到结果无法写入。"""
        mock_openai.set_mode("interview_stream_slow", chunk_interval=0.3, chunk_count=40)
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11级联配置")

        # 复制出第二个版本，允许删除原版本（最后一份不可删）；
        # 复制会把选中切到副本，因此任务须显式绑定原版本
        resp = await client.post(f"/api/resume-versions/{resume['id']}/duplicate")
        assert resp.status_code == 200, resp.text

        created = (
            await client.post(
                "/api/interview-tasks",
                json=interview_payload(resume, config, resume_id=resume["id"]),
            )
        ).json()
        await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        await asyncio.sleep(0.5)  # 任务进入流式外发

        resp = await client.delete(f"/api/resume-versions/{resume['id']}")
        assert resp.status_code == 200, resp.text

        # 任务行随级联删除 → 迟到结果无处可写
        resp = await client.get(f"/api/interview-tasks/{created['task_id']}")
        assert resp.status_code == 404, resp.text
        await asyncio.sleep(1.5)  # 覆盖 worker 迟到写入窗口
        assert (await client.get("/api/interview-records")).json()["records"] == []
        running = (await client.get("/api/running-tasks")).json()["tasks"]
        assert running == []


class TestOfflineBehavior:
    async def test_unreachable_service_fails_fast_without_queue_or_auto_retry(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC9：服务不可用 → 任务立即失败、不排队、不自动重试、不切换服务；本地功能可用。"""
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11离线配置")
        template = await seed_template(client, name="离线本地模板")

        # 连通性测试成功后服务下线（完全离线）
        mock_openai.close()

        created = (
            await client.post(
                "/api/interview-tasks", json=interview_payload(resume, config, template_id=template["id"])
            )
        ).json()
        await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        body = await wait_terminal(client, f"/api/interview-tasks/{created['task_id']}")
        assert body["status"] == "failed", body
        assert body["record"] is None

        # 不排队：没有新的在途任务；不自动重试：状态保持 failed 不回流
        assert (await client.get("/api/running-tasks")).json()["tasks"] == []
        await asyncio.sleep(0.5)
        again = (await client.get(f"/api/interview-tasks/{created['task_id']}")).json()
        assert again["status"] == "failed"
        assert (await client.get("/api/interview-records")).json()["records"] == []
        # 不切换服务：仍是原配置（未产生指向其他配置的任务）
        assert again["input_snapshot"] is not None

        # 本地功能继续可用：模板 CRUD 与本地预览都不依赖模型服务
        resp = await client.get("/api/templates")
        assert resp.status_code == 200, resp.text
        assert any(t["id"] == template["id"] for t in resp.json()["templates"])
        resp = await client.post("/api/interview-preview", json=interview_payload(resume, config))
        assert resp.status_code == 200, resp.text
        resp = await client.post(
            "/api/templates",
            json={
                "name": "离线新建模板",
                "optimization_rules": ["离线规则"],
                "keyword_preferences": [],
                "expression_style": "",
            },
        )
        assert resp.status_code == 200, resp.text


class TestDisconnectAndReconnect:
    async def test_sse_disconnect_resumes_same_task_without_resend(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC7：页面断开 SSE 后重连继续观察同一任务，不重复外发。"""
        mock_openai.set_mode("interview_stream_slow", chunk_interval=0.3, chunk_count=30)
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11断线配置")
        mock_openai.reset()

        created = (await client.post("/api/interview-tasks", json=interview_payload(resume, config))).json()
        await client.post(f"/api/interview-tasks/{created['task_id']}/start")

        # 第一段 SSE：读到 running 状态后主动断开（模拟页面关闭/网络中断）
        url = f"/api/interview-tasks/{created['task_id']}/events"
        saw_running = False
        async with client.stream("GET", url) as resp:
            assert resp.status_code == 200
            async for line in resp.aiter_lines():
                if line.startswith("data:") and json.loads(line[5:].strip()).get("status") == "running":
                    saw_running = True
                    break
        assert saw_running, "断开前应观察到任务运行中"

        # 断开期间不产生任何新外发
        count_at_disconnect = mock_openai.request_count
        assert count_at_disconnect == 1

        # 重连同一任务 → 观察到终态；全程只有一次外发
        frames = await read_events_until_terminal(client, url)
        assert frames[-1][1]["status"] == "succeeded", frames[-1]
        assert mock_openai.request_count == 1, "断线恢复不得重复外发"
        assert (await client.get("/api/interview-records")).json()["records"]


class TestInterruptionSemantics:
    async def test_restart_marks_inflight_tasks_interrupted(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC10/US241：实例重启 → 未完成任务标为中断，不自动续传或继续外发。"""
        from app.main import app

        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11重启配置")
        created = (await client.post("/api/interview-tasks", json=interview_payload(resume, config))).json()
        assert created["status"] == "created"

        # 模拟实例重启：重新进入 lifespan（执行启动清扫）
        async with app.router.lifespan_context(app):
            pass

        body = (await client.get(f"/api/interview-tasks/{created['task_id']}")).json()
        assert body["status"] == "cancelled", body
        assert "中断" in (body["error_category"] or ""), body
        assert body["record"] is None
        # 不残留可外发的在途任务
        assert (await client.get("/api/running-tasks")).json()["tasks"] == []

        # 迟到 start 不会外发：任务已终态，start 返回当前状态且不启动 worker
        mock_openai.reset()
        resp = await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "cancelled"
        await asyncio.sleep(0.5)
        assert mock_openai.request_count == 0, "中断任务不得再外发"

    async def test_clear_all_midflight_discards_late_result(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC10：清空全部数据 → 取消在途任务，迟到结果写入失败（不产生新记录）。"""
        mock_openai.set_mode("stream_slow", chunk_interval=0.3, chunk_count=40)
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11清空配置")

        created = (await client.post("/api/job-documents/tasks", json=job_document_payload(resume, config))).json()
        await client.post(f"/api/job-documents/tasks/{created['task_id']}/start")
        await asyncio.sleep(0.5)

        resp = await client.delete("/api/clear-all")
        assert resp.status_code == 200, resp.text
        assert resp.json()["cancelled_running_tasks"] >= 1

        # 等待 worker 迟到写入窗口：清空后的表不得出现新记录
        await asyncio.sleep(1.5)
        assert (await client.get("/api/job-documents")).json()["records"] == []
        assert (await client.get("/api/running-tasks")).json()["tasks"] == []
        resp = await client.get(f"/api/job-documents/tasks/{created['task_id']}")
        assert resp.status_code == 404, resp.text

    async def test_lock_cancels_inflight_task_and_discards_late_result(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC10：实例锁定 → 取消在途任务并丢弃迟到结果；解锁后可见中断状态。"""
        # 先设密码（实例初始化），再播种业务数据
        resp = await client.post(
            "/api/instance/password",
            json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
        )
        assert resp.status_code == 200, resp.text

        mock_openai.set_mode("interview_stream_slow", chunk_interval=0.3, chunk_count=40)
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11锁定配置")

        created = (await client.post("/api/interview-tasks", json=interview_payload(resume, config))).json()
        await client.post(f"/api/interview-tasks/{created['task_id']}/start")
        await asyncio.sleep(0.5)

        resp = await client.post("/api/instance/lock")
        assert resp.status_code == 200, resp.text
        assert resp.json()["cancelled_running_tasks"] >= 1

        # 锁定期间任务读取被423 拦截；解锁后可见取消状态与丢弃的部分输出
        resp = await client.get(f"/api/interview-tasks/{created['task_id']}")
        assert resp.status_code == 423, resp.text
        resp = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
        assert resp.status_code == 200, resp.text

        body = (await client.get(f"/api/interview-tasks/{created['task_id']}")).json()
        assert body["status"] == "cancelled", body
        assert "锁定" in (body["error_category"] or ""), body
        assert body["record"] is None

        await asyncio.sleep(1.5)  # 覆盖 worker 迟到写入窗口
        assert (await client.get("/api/interview-records")).json()["records"] == []
