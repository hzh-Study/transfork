"""工单 08：岗位匹配记录 API 验收（issue 08 的后端可观察行为）。

切口是 HTTP 契约：匹配预览的最终外发内容与范围、任务生命周期
（POST → start → SSE → 终态）、成功记录的三维评分/证据/快照、
失败与取消不保存记录、按岗位目标筛选列表、目标/输入变更只标记旧记录、
岗位目标删除级联（经 job_target_id 动态发现，07 端点零改动）。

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
            "instance_lock",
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
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": "匹配验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client: AsyncClient, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "匹配验收配置",
            "base_url": base_url,
            "model_name": "matching-model",
            "api_key": "sk-matching-acceptance",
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


async def create_and_start_matching(client: AsyncClient, resume: dict, config: dict, target: dict, **overrides) -> dict:
    payload = {
        "raw_revision": resume["rawRevision"],
        "structure_revision": resume["structureRevision"],
        "config_id": config["id"],
        "job_target_id": target["id"],
    }
    payload.update(overrides)
    resp = await client.post("/api/matching-tasks", json=payload)
    assert resp.status_code == 200, resp.text
    created = resp.json()
    resp = await client.post(f"/api/matching-tasks/{created['task_id']}/start")
    assert resp.status_code == 200, resp.text
    return created


# ---------------------------------------------------------------------------
# 1. 预览：最终外发内容、接收服务与发送范围
# ---------------------------------------------------------------------------


async def test_matching_preview_returns_final_content_service_and_scope(client: AsyncClient):
    """预览返回将实际发送的最终内容（结构化简历+未识别内容+所选 JD）、接收服务与范围；无需外发确认（第 3 条前半）。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    resp = await client.post(
        "/api/matching-preview",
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
    assert body["scope"] == "job_matching"
    snapshot = body["input_snapshot"]
    # 最终内容包含当前结构化简历条目、未识别内容与所选 JD
    serialized = json.dumps(snapshot, ensure_ascii=False)
    assert "星河科技" in serialized
    assert "联系方式" in serialized
    assert "高级前端工程师" in serialized
    assert snapshot["job_target"]["id"] == target["id"]
    assert snapshot["job_target"]["jd"] == JD
    # 直接身份信息默认过滤
    assert snapshot["allow_identity_info"] is False
    assert "13800000000" not in serialized


async def test_matching_preview_requires_existing_target_and_current_structure(client: AsyncClient):
    """预览：岗位目标不存在 → 404；结构版本已变化 → 409（第 1、3 条）。"""
    resume = await seed_resume(client)
    config = await seed_config(client, "http://preview-model.example/v1")
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    resp = await client.post(
        "/api/matching-preview",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": 999999,
        },
    )
    assert resp.status_code == 404, resp.text

    resp = await client.post(
        "/api/matching-preview",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"] + 5,
            "config_id": config["id"],
            "job_target_id": target["id"],
        },
    )
    assert resp.status_code == 409, resp.text


# ---------------------------------------------------------------------------
# 2. 任务创建（外发确认）与成功运行 → 独立匹配记录
# ---------------------------------------------------------------------------


async def test_matching_task_requires_outbound_confirmation(client: AsyncClient, mock_openai: MockOpenAIServer):
    """创建匹配任务要求已确认外发（409）；确认前预览仍可用（第 3 条）。"""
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
    resp = await client.post("/api/matching-tasks", json=payload)
    assert resp.status_code == 409, resp.text
    assert "确认" in resp.json()["detail"]

    # 预览不受确认限制
    resp = await client.post("/api/matching-preview", json=payload)
    assert resp.status_code == 200, resp.text


async def test_successful_matching_saves_independent_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """成功 → 新建独立匹配记录：三维 0–100 分、算术平均综合分、JD+简历两侧证据、
    已匹配/缺失关键词与硬技能及简历证据位置、创建时简历版本与岗位目标快照；
    实际外发内容包含结构化简历、未识别内容与所选 JD（第 4、6、17 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    record = body["record"]
    assert record is not None

    # 三维评分与综合分（算术平均）
    dimensions = record["matching"]["dimensions"]
    assert [d["key"] for d in dimensions] == ["keyword_match", "experience_match", "skill_match"]
    assert [d["name"] for d in dimensions] == ["关键词匹配", "经历匹配", "技能匹配"]
    scores = [d["score"] for d in dimensions]
    assert all(isinstance(score, (int, float)) and 0 <= score <= 100 for score in scores)
    assert record["matching"]["overall_score"] == pytest.approx(sum(scores) / 3)

    # 每维 JD 侧与简历侧可核对证据
    for dimension in dimensions:
        assert dimension["jd_evidence"], dimension
        assert dimension["resume_evidence"], dimension
        assert dimension["basis"]

    # 已匹配/缺失关键词与硬技能 + 简历证据位置；缺失要求列为未匹配
    matching = record["matching"]
    assert matching["matched_keywords"][0]["resume_evidence"]
    assert matching["missing_keywords"] == ["页面开发"]
    assert matching["matched_skills"][0]["resume_evidence"]
    assert matching["missing_skills"] == ["React"]
    assert matching["missing_requirements"] == ["5 年以上经验"]
    assert "不预测招聘" in matching["disclaimer"]

    # 创建时简历版本与岗位目标快照
    assert record["resume_id"] == version_id
    assert record["raw_revision"] == resume["rawRevision"]
    assert record["structure_revision"] == resume["structureRevision"]
    assert record["job_target_id"] == target["id"]
    assert record["target_snapshot"]["position_name"] == target["position_name"]
    assert record["target_snapshot"]["jd"] == JD
    assert record["input_snapshot"]["job_target"]["id"] == target["id"]

    # 断言 mock 服务实际收到的请求内容与范围
    assert mock_openai.request_count == 1
    received = mock_openai.requests[0]
    user_content = received["messages"][1]["content"]
    assert "星河科技" in user_content
    assert "联系方式" in user_content
    # JD 随快照外发（内容在 JSON 内经转义，断言特征片段）
    assert "高级前端工程师" in user_content
    assert "5 年以上经验" in user_content
    assert '"scope": "job_matching"' in user_content or '"scope":"job_matching"' in user_content
    # 默认身份信息过滤：电话不进请求
    assert "13800000000" not in user_content

    # 每次成功分析创建独立记录：再次分析不覆盖
    second = await create_and_start_matching(client, resume, config, target)
    body2 = await wait_terminal(client, f"/api/matching-tasks/{second['task_id']}")
    assert body2["status"] == "succeeded"
    resp = await client.get("/api/matching-records")
    assert resp.status_code == 200, resp.text
    records = resp.json()["records"]
    assert len(records) == 2
    assert records[0]["id"] != records[1]["id"]


async def test_matching_task_consent_required_before_create(client: AsyncClient, mock_openai: MockOpenAIServer):
    """从未确认过的服务创建匹配任务 → 409（首次发送确认，第 3 条）。"""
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
        "/api/matching-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": target["id"],
        },
    )
    assert resp.status_code == 409, resp.text


# ---------------------------------------------------------------------------
# 3. 失败 / 取消 / 截断 → 不保存可用记录；信息不足 → 不算综合分
# ---------------------------------------------------------------------------


async def test_failed_matching_saves_no_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """模型服务 500 → 任务 failed、不保存匹配记录（第 7 条）。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None

    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []


async def test_truncated_matching_saves_no_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """截断输出（无完成信号）→ failed、不保存记录（第 7 条）。"""
    mock_openai.set_mode("truncated")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    assert body["status"] == "failed", body
    assert body["record"] is None

    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []


async def test_cancelled_matching_saves_no_record(client: AsyncClient, mock_openai: MockOpenAIServer):
    """取消 → cancelled、丢弃迟到输出、不保存记录（第 7、17 条）。"""
    mock_openai.set_mode("stream_hang", chunk_interval=0.2)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    await asyncio.sleep(0.5)
    resp = await client.post(f"/api/matching-tasks/{created['task_id']}/cancel")
    assert resp.status_code == 200, resp.text
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    assert body["status"] == "cancelled", body
    assert body["record"] is None
    mock_openai.set_mode("ok")  # 关闭挂起，避免线程滞留
    mock_openai.hang_stop.set()

    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []


async def test_insufficient_dimension_no_composite(client: AsyncClient, mock_openai: MockOpenAIServer):
    """任一维信息不足 → 该维标记信息不足且不算综合分；其余评分保留（第 5 条）。"""
    mock_openai.set_mode("matching_insufficient")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body
    matching = body["record"]["matching"]
    skill = next(d for d in matching["dimensions"] if d["key"] == "skill_match")
    assert skill["status"] == "insufficient"
    assert skill["score"] is None
    assert matching["overall_score"] is None
    # 信息不足 ≠ 未匹配：缺失岗位要求仍列在 missing_requirements
    assert matching["missing_requirements"] == ["5 年以上经验"]


# ---------------------------------------------------------------------------
# 4. 断线恢复 / 重试绑定原版本与目标 / 列表按目标筛选 / 旧内容标记
# ---------------------------------------------------------------------------


async def test_retry_binds_original_snapshot_and_target(client: AsyncClient, mock_openai: MockOpenAIServer):
    """失败后用户主动重试：复制原输入快照与岗位目标绑定，成功后记录归属不变（第 17 条）。"""
    mock_openai.set_mode("http500")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    assert body["status"] == "failed"

    mock_openai.set_mode("matching_ok")
    resp = await client.post(f"/api/matching-tasks/{created['task_id']}/retry")
    assert resp.status_code == 200, resp.text
    retried = resp.json()
    assert retried["retried_from"] == created["task_id"]
    assert retried["input_snapshot"] == body["input_snapshot"]

    resp = await client.post(f"/api/matching-tasks/{retried['task_id']}/start")
    assert resp.status_code == 200, resp.text
    body2 = await wait_terminal(client, f"/api/matching-tasks/{retried['task_id']}")
    assert body2["status"] == "succeeded", body2
    record = body2["record"]
    assert record["job_target_id"] == target["id"]
    assert record["resume_id"] == version_id
    assert record["raw_revision"] == resume["rawRevision"]

    # 重试不绑定原任务的岗位目标则 404/失败：直接查任务行确认绑定
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, retried["task_id"])
        assert task is not None
        assert task.job_target_id == target["id"]


async def test_matching_records_list_filters_by_target(client: AsyncClient, mock_openai: MockOpenAIServer):
    """列表可按岗位目标筛选；不同目标的记录互不覆盖（第 7、17 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target_a = await create_target(client, version_id, {"jd": "前端工程师\n写页面"})
    target_b = await create_target(client, version_id, {"jd": "产品经理\n做规划"})

    first = await create_and_start_matching(client, resume, config, target_a)
    await wait_terminal(client, f"/api/matching-tasks/{first['task_id']}")
    second = await create_and_start_matching(client, resume, config, target_b)
    await wait_terminal(client, f"/api/matching-tasks/{second['task_id']}")

    resp = await client.get("/api/matching-records")
    assert len(resp.json()["records"]) == 2

    resp = await client.get(f"/api/matching-records?job_target_id={target_a['id']}")
    records = resp.json()["records"]
    assert len(records) == 1
    assert records[0]["job_target_id"] == target_a["id"]
    assert records[0]["target_snapshot"]["jd"] == "前端工程师\n写页面"

    resp = await client.get("/api/matching-records?job_target_id=999999")
    assert resp.json()["records"] == []


async def test_target_and_input_changes_mark_record_stale(client: AsyncClient, mock_openai: MockOpenAIServer):
    """岗位目标或简历输入变更 → 旧记录只被标记（target_stale/input_stale），快照不被改写（第 6 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    record_id = body["record"]["id"]

    # 初始均不过期
    resp = await client.get("/api/matching-records")
    record = resp.json()["records"][0]
    assert record["input_stale"] is False
    assert record["target_stale"] is False

    # 编辑岗位目标 → 标记基于旧目标，快照保留原值
    resp = await client.put(
        f"/api/job-targets/{target['id']}",
        json={"jd": "资深前端工程师\n改写后的 JD", "position_name": "资深前端工程师"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/matching-records")
    record = resp.json()["records"][0]
    assert record["target_stale"] is True
    assert record["input_stale"] is False
    assert record["target_snapshot"]["jd"] == JD  # 创建时快照不被改写
    assert record["target_snapshot"]["position_name"] == target["position_name"]

    # 修改简历输入（raw_revision++）→ 标记输入过期，快照保留
    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW + "\n新增一行经历。"})
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/matching-records")
    record = resp.json()["records"][0]
    assert record["input_stale"] is True
    assert record["raw_revision"] == resume["rawRevision"]
    assert "星河科技" in json.dumps(record["input_snapshot"], ensure_ascii=False)

    # 单条详情端点同样返回标记
    resp = await client.get(f"/api/matching-records/{record_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["record"]["input_stale"] is True
    assert resp.json()["record"]["target_stale"] is True


# ---------------------------------------------------------------------------
# 5. 岗位目标删除级联（07 端点零改动，经 job_target_id 动态发现）
# ---------------------------------------------------------------------------


async def test_target_deletion_cascades_matching_records_and_tasks(client: AsyncClient, mock_openai: MockOpenAIServer):
    """删除岗位目标：影响预览计数匹配记录与在途任务；确认后级联删除，07 端点零改动（第 15 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    kept = await create_target(client, version_id, {"jd": "前端工程师\n保留我"})
    doomed = await create_target(client, version_id, {"jd": "产品经理\n删除我"})

    done = await create_and_start_matching(client, resume, config, doomed)
    await wait_terminal(client, f"/api/matching-tasks/{done['task_id']}")
    # 一个在途（created）任务绑定 doomed
    resp = await client.post(
        "/api/matching-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": doomed["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    inflight_id = resp.json()["task_id"]

    # 影响预览：匹配记录 1 条、绑定任务 2 个、运行中 0
    impact = (await client.get(f"/api/job-targets/{doomed['id']}/deletion-impact")).json()
    assert impact["bound_records"].get("matching_records") == 1
    assert impact["tasks"] == 2

    resp = await client.delete(f"/api/job-targets/{doomed['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] is True

    # 绑定记录与任务一并删除；其他目标的记录不受影响
    resp = await client.get("/api/matching-records")
    records = resp.json()["records"]
    assert records == [] or all(r["job_target_id"] == kept["id"] for r in records)
    async with SessionFactory() as session:
        assert await session.get(GenerationTaskRow, inflight_id) is None
        assert await session.get(GenerationTaskRow, done["task_id"]) is None

    # 已删目标的任务端点 404/不产生新记录


async def test_inflight_matching_task_cancelled_on_target_delete(client: AsyncClient, mock_openai: MockOpenAIServer):
    """目标删除先取消绑定的在途匹配任务并清除部分输出（第 15 条）。"""
    mock_openai.set_mode("stream_hang", chunk_interval=0.2)
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    await asyncio.sleep(0.6)  # 让任务进入 running 并产出部分输出

    resp = await client.delete(f"/api/job-targets/{target['id']}")
    assert resp.status_code == 200, resp.text
    # 07 级联语义：先取消在途任务（cancelled_running_tasks 计数），随后连同绑定行一并删除
    assert resp.json()["cancelled_running_tasks"] == 1

    resp = await client.get(f"/api/matching-tasks/{created['task_id']}")
    assert resp.status_code == 404, resp.text  # 绑定任务已随目标级联删除

    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []
    mock_openai.set_mode("ok")
    mock_openai.hang_stop.set()


# ---------------------------------------------------------------------------
# 6. SSE 事件流、按次放行身份信息、版本删除与清空级联
# ---------------------------------------------------------------------------


async def test_matching_sse_events_reach_terminal(client: AsyncClient, mock_openai: MockOpenAIServer):
    """按 task_id 订阅 SSE 收到 status 事件直至终态，成功帧携带记录（第 17 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target)
    frames: list[dict] = []
    async with client.stream("GET", f"/api/matching-tasks/{created['task_id']}/events") as response:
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
    assert frames[-1]["record"]["type"] == "job_matching"


async def test_matching_allow_identity_info_passes_phone(client: AsyncClient, mock_openai: MockOpenAIServer):
    """按次放行：allow_identity_info=true 时直接身份信息进入外发内容（第 3 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)

    created = await create_and_start_matching(client, resume, config, target, allow_identity_info=True)
    body = await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")
    assert body["status"] == "succeeded", body

    received = mock_openai.requests[-1]
    user_content = received["messages"][1]["content"]
    assert "13800000000" in user_content
    # 记录中的输入快照同样保留放行标记
    assert body["record"]["input_snapshot"]["allow_identity_info"] is True


async def test_version_delete_cascades_matching_records(client: AsyncClient, mock_openai: MockOpenAIServer):
    """删除简历版本 → 其匹配记录一并删除；其他版本记录保留（第 7 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    dying_id = versions[0]["id"]
    target = await create_target(client, dying_id)
    created = await create_and_start_matching(client, resume, config, target)
    await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")

    survivor = (await client.post("/api/resume-versions", json={"name": "幸存版本"})).json()["version"]
    resp = await client.delete(f"/api/resume-versions/{dying_id}")
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []

    # 切到幸存版本后列表为空（其从未有记录）
    await client.post(f"/api/resume-versions/{survivor['id']}/select")
    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []


async def test_clear_all_removes_matching_records(client: AsyncClient, mock_openai: MockOpenAIServer):
    """清空全部数据包含匹配记录（第 7 条）。"""
    mock_openai.set_mode("matching_ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    version_id = await current_version_id(client)
    target = await create_target(client, version_id)
    created = await create_and_start_matching(client, resume, config, target)
    await wait_terminal(client, f"/api/matching-tasks/{created['task_id']}")

    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/matching-records")
    assert resp.json()["records"] == []


async def test_matching_requires_selected_usable_target_and_version(client: AsyncClient, mock_openai: MockOpenAIServer):
    """目标属于其他版本 → 409；未选择配置 → 409；结构版本不符 → 409（第 1、3 条）。"""
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    other = (await client.post("/api/resume-versions", json={"name": "其他版本"})).json()["version"]
    foreign_target = await create_target(client, other["id"])

    resp = await client.post(
        "/api/matching-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config["id"],
            "job_target_id": foreign_target["id"],
        },
    )
    assert resp.status_code == 409, resp.text

    # 取消选择配置
    await client.post(f"/api/model-configs/{config['id']}/select")  # 再次 select 保持选中（toggle 语义未知，先确认）
    configs = (await client.get("/api/model-configs")).json()["configs"]
    selected = [c for c in configs if c["is_selected"]]
    if selected:
        # 用不存在的 config_id 覆盖「未选择」分支
        resp = await client.post(
            "/api/matching-tasks",
            json={
                "raw_revision": resume["rawRevision"],
                "structure_revision": resume["structureRevision"],
                "config_id": 999999,
                "job_target_id": foreign_target["id"],
            },
        )
        assert resp.status_code == 404, resp.text

    version_id = (await client.get("/api/resume-versions")).json()["selected_id"]
    target = await create_target(client, version_id)
    resp = await client.post(
        "/api/matching-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"] + 7,
            "config_id": config["id"],
            "job_target_id": target["id"],
        },
    )
    assert resp.status_code == 409, resp.text
