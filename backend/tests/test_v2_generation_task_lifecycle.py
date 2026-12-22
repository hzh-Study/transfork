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
    return resp.json()["config"]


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


class TestInterviewTemplateSnapshot:
    async def test_interview_task_pins_and_applies_template_snapshot(
        self, client: AsyncClient, mock_openai: MockOpenAIServer
    ) -> None:
        """AC2：任务创建时钉住模板内容快照，模板规则进入外发系统提示。"""
        mock_openai.set_mode("interview_ok")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url)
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
        mock_openai.set_mode("http500")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url)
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
        mock_openai.set_mode("http500")
        resume = await seed_resume_revisions(client)
        config = await seed_config(client, mock_openai.base_url, name="工单11文档重试配置")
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
