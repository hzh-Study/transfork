"""岗位规则与优化强度（issue 09）：任务参数、规则提示注入与作用边界。

验收切口：
- HTTP 创建任务端点（单条经历 / 全文润色）→ generation_tasks.operation_params
  中保存实际使用的岗位类别与优化强度（版本默认 vs 单任务覆盖、重试沿用）。
- 可控 mock 模型服务收到的实际请求体（system 消息）→ 类别/强度规则差异、
  事实边界固定文案、诊断与匹配请求不受类别/强度影响。
"""

import asyncio
import json
import time

import pytest

from app.main import (
    GenerationTaskRow,
    SessionFactory,
    diagnosis_system_prompt,
    matching_system_prompt,
)
from mock_openai_server import MockOpenAIServer

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}

RAW_RESUME = """## 工作经历

星河科技｜工程师
- 负责服务开发
"""


async def seed_resume(client, *, job_category: str | None = None) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": "规则强度简历"})
    assert resp.status_code == 200, resp.text
    resume = resp.json()["resume"]
    if job_category is not None:
        versions = await client.get("/api/resume-versions")
        assert versions.status_code == 200, versions.text
        version_id = versions.json()["selected_id"]
        resp = await client.put(f"/api/resume-versions/{version_id}", json={"job_category": job_category})
        assert resp.status_code == 200, resp.text
    return resume


async def seed_config(client, *, base_url: str = "http://127.0.0.1:9099/v1") -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={"name": "规则强度配置", "base_url": base_url, "model_name": "rules-model", "api_key": "sk-rules-test"},
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def read_operation_params(task_id: str) -> dict:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        assert task is not None, f"任务 {task_id} 不存在"
        return json.loads(task.operation_params or "{}")


async def create_entry_task(client, resume: dict, config: dict, **overrides) -> dict:
    payload = {
        "raw_revision": resume["rawRevision"],
        "section_type": "work_experience",
        "entry_index": 0,
        "entry_text": "星河科技｜工程师\n- 负责服务开发",
        "config_id": config["id"],
    }
    payload.update(overrides)
    resp = await client.post("/api/optimization-tasks", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def create_polish_task(client, resume: dict, config: dict, **overrides) -> dict:
    payload = {"raw_revision": resume["rawRevision"], "config_id": config["id"]}
    payload.update(overrides)
    resp = await client.post("/api/resume-polish-tasks", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_entry_task_stores_version_default_category_and_default_strength(client):
    """未覆盖时任务记录实际类别 = 版本默认类别；强度默认中度（工单 09 第 3、5 条）。"""
    resume = await seed_resume(client, job_category="前端开发")
    config = await seed_config(client)
    created = await create_entry_task(client, resume, config)

    params = await read_operation_params(created["task_id"])
    assert params["job_category"] == "前端开发"
    assert params["strength"] == "中度"


async def test_entry_task_override_does_not_change_version_default(client):
    """单任务覆盖类别/强度写进任务参数，版本默认类别保持不变（工单 09 第 1、3 条）。"""
    resume = await seed_resume(client, job_category="前端开发")
    config = await seed_config(client)
    created = await create_entry_task(client, resume, config, job_category="运营", strength="深度")

    params = await read_operation_params(created["task_id"])
    assert params["job_category"] == "运营"
    assert params["strength"] == "深度"

    versions = await client.get("/api/resume-versions")
    assert versions.status_code == 200, versions.text
    selected = next(v for v in versions.json()["versions"] if v["is_selected"])
    assert selected["job_category"] == "前端开发"  # 覆盖不写回版本默认值


async def test_invalid_category_or_strength_rejected(client):
    """规则包只读：非法类别 422；强度只允许轻/中/深（工单 09 第 2、5 条）。"""
    resume = await seed_resume(client)
    config = await seed_config(client)

    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "work_experience",
            "entry_index": 0,
            "entry_text": "星河科技｜工程师\n- 负责服务开发",
            "config_id": config["id"],
            "job_category": "销售",
        },
    )
    assert resp.status_code == 422, resp.text

    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "work_experience",
            "entry_index": 0,
            "entry_text": "星河科技｜工程师\n- 负责服务开发",
            "config_id": config["id"],
            "strength": "狂暴",
        },
    )
    assert resp.status_code == 422, resp.text

    resp = await client.post(
        "/api/resume-polish-tasks",
        json={"raw_revision": resume["rawRevision"], "config_id": config["id"], "strength": "超深度"},
    )
    assert resp.status_code == 422, resp.text


async def test_polish_task_stores_category_and_strength(client):
    """全文润色任务同样记录实际类别与强度（工单 09 第 3、5 条）。"""
    resume = await seed_resume(client, job_category="后端开发")
    config = await seed_config(client)

    created = await create_polish_task(client, resume, config)  # 未覆盖 → 版本默认 + 中度
    params = await read_operation_params(created["task_id"])
    assert params["job_category"] == "后端开发"
    assert params["strength"] == "中度"

    created = await create_polish_task(client, resume, config, job_category="通用", strength="轻度")
    params = await read_operation_params(created["task_id"])
    assert params["job_category"] == "通用"
    assert params["strength"] == "轻度"


async def test_version_without_default_uses_general_category(client):
    """版本未设置默认类别时任务实际类别回退通用（工单 09 第 1、3 条）。"""
    resume = await seed_resume(client)  # 不设置 job_category
    config = await seed_config(client)
    created = await create_entry_task(client, resume, config)

    params = await read_operation_params(created["task_id"])
    assert params["job_category"] == "通用"
    assert params["strength"] == "中度"


async def test_retry_preserves_actual_category_and_strength(client):
    """失败重试复制原任务参数：实际类别与强度沿用原值（工单 09 第 3、5 条）。"""
    resume = await seed_resume(client, job_category="前端开发")
    config = await seed_config(client)
    created = await create_entry_task(client, resume, config, job_category="设计", strength="深度")

    # 置为失败后重试
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, created["task_id"])
        task.status = "failed"
        task.error_category = "模型服务错误"
        await session.commit()

    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    retried_id = resp.json()["task_id"]

    original_params = await read_operation_params(created["task_id"])
    retried_params = await read_operation_params(retried_id)
    assert retried_params["job_category"] == "设计"
    assert retried_params["strength"] == "深度"
    assert retried_params == original_params

    # 重试期间版本默认类别仍未被改动
    versions = await client.get("/api/resume-versions")
    selected = next(v for v in versions.json()["versions"] if v["is_selected"])
    assert selected["job_category"] == "前端开发"


# ---------------------------------------------------------------------------
# 可控模型服务：断言实际收到的请求内容（工单 09 第 4、6、7 条）
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


async def wait_task_terminal(client, path: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = await client.get(path)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if body["status"] in TERMINAL:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"任务未在 {timeout}s 内进入终态: {path}")


async def run_entry_task_and_capture_system(
    client, resume: dict, config: dict, **overrides
) -> str:
    """创建并运行单条优化任务，返回 mock 服务实际收到的 system 消息内容。"""
    created = await create_entry_task(client, resume, config, **overrides)
    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_task_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    return created["task_id"]


def last_system_message(server: MockOpenAIServer) -> str:
    assert server.request_count >= 1, "mock 服务未收到请求"
    messages = server.requests[-1]["messages"]
    assert messages[0]["role"] == "system"
    return messages[0]["content"]


async def test_prompt_differs_by_job_category(client, mock_openai):
    """类别规则进入实际外发提示：不同类别 system 内容不同，且含各自规则标记（第 4 条）。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, job_category="前端开发")
    config = await seed_config(client, base_url=mock_openai.base_url)

    await run_entry_task_and_capture_system(client, resume, config)  # 版本默认 → 前端开发
    frontend_system = last_system_message(mock_openai)
    assert "岗位类别规则（前端开发）" in frontend_system
    assert "界面实现、交互体验" in frontend_system  # 前端规则包标记
    assert "服务端职责、系统稳定性" not in frontend_system  # 不含其他类别规则
    # 事实边界固定文案（第 4 条）
    assert "不得增加输入没有依据的事实、数字、时间、技能或成果" in frontend_system

    mock_openai.reset()
    await run_entry_task_and_capture_system(client, resume, config, job_category="后端开发")
    backend_system = last_system_message(mock_openai)
    assert "岗位类别规则（后端开发）" in backend_system
    assert "服务端职责、系统稳定性" in backend_system
    assert "界面实现、交互体验" not in backend_system
    assert "不得增加输入没有依据的事实、数字、时间、技能或成果" in backend_system


async def test_prompt_strength_controls_restructuring_latitude(client, mock_openai):
    """强度只改变结构自由度文案，三档均带同一事实边界（第 6 条）。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, job_category="通用")
    config = await seed_config(client, base_url=mock_openai.base_url)

    await run_entry_task_and_capture_system(client, resume, config, strength="轻度")
    light_system = last_system_message(mock_openai)
    assert "只润色措辞，保持段落顺序与要点顺序不变" in light_system
    assert "可重组段落" not in light_system

    mock_openai.reset()
    await run_entry_task_and_capture_system(client, resume, config, strength="深度")
    deep_system = last_system_message(mock_openai)
    assert "可重组段落并改写表达" in deep_system
    assert "保持段落顺序与要点顺序不变" not in deep_system

    # 三档共用同一事实边界
    for system in (light_system, deep_system):
        assert "不得增加输入没有依据的事实、数字、时间、技能或成果" in system


async def test_full_polish_prompt_carries_category_and_strength(client, mock_openai):
    """全文润色的实际请求同样注入类别与强度规则（第 4、6 条）。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, job_category="运营")
    config = await seed_config(client, base_url=mock_openai.base_url)

    created = await create_polish_task(client, resume, config, strength="中度")
    resp = await client.post(f"/api/optimization-tasks/{created['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_task_terminal(client, f"/api/optimization-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body

    system = last_system_message(mock_openai)
    assert "岗位类别规则（运营）" in system
    assert "渠道、转化、留存" in system
    assert "优化强度为中度" in system
    assert "不添加输入没有依据的事实、数字、时间、技能或成果" in system
    assert "未识别内容片段" in system  # 润色的未识别内容保留约束仍在


async def test_diagnosis_prompt_unchanged_by_category_and_strength(client, mock_openai):
    """诊断请求不受版本类别/任务强度影响：system 与基线完全一致（第 7 条）。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, job_category="前端开发")
    config = await seed_config(client, base_url=mock_openai.base_url)

    resp = await client.post(
        "/api/diagnosis-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            # 诊断输入不接受类别/强度；即便客户端多传也不得改变提示
            "job_category": "后端开发",
            "strength": "深度",
        },
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    resp = await client.post(f"/api/diagnosis-tasks/{task_id}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_task_terminal(client, f"/api/diagnosis-tasks/{task_id}")
    assert body["status"] == "succeeded", body

    system = last_system_message(mock_openai)
    assert system == diagnosis_system_prompt()
    assert "岗位类别规则" not in system
    assert "优化强度" not in system


async def test_matching_prompt_unchanged_by_category(client, mock_openai):
    """匹配请求不受版本类别影响：system 与基线完全一致（第 7 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client, job_category="前端开发")
    config = await seed_config(client, base_url=mock_openai.base_url)

    versions = await client.get("/api/resume-versions")
    version_id = versions.json()["selected_id"]
    resp = await client.post(
        f"/api/resume-versions/{version_id}/job-targets",
        json={"jd": "高级前端工程师\n\n负责团队核心页面开发。", "position_name": "前端工程师"},
    )
    assert resp.status_code == 200, resp.text
    target_id = resp.json()["target"]["id"]

    resp = await client.post(
        "/api/matching-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": target_id,
        },
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    resp = await client.post(f"/api/matching-tasks/{task_id}/start")
    assert resp.status_code == 200, resp.text
    body = await wait_task_terminal(client, f"/api/matching-tasks/{task_id}")
    assert body["status"] == "succeeded", body

    system = last_system_message(mock_openai)
    assert system == matching_system_prompt()
    assert "岗位类别规则" not in system
    assert "优化强度" not in system
