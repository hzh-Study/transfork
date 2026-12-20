"""工单 02：比较简历版本 API 验收（issue 02 的后端可观察行为）。

切口是 HTTP 契约：`GET /api/resume-versions/{other_id}/compare` ——
当前选中版本（base）对照另一明确选择的版本（other），返回模块/条目差异
与原始文本差异；只读，不产生任何写入。
"""

from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from mock_openai_server import MockOpenAIServer

RAW_BASE = """## 工作经历

星河科技｜工程师
- 负责服务开发

旧公司｜实习生
- 维护旧系统

第一大学｜志愿者
- 组织校园活动

## 技能清单

Python
"""

RAW_OTHER = """## 工作经历

星河科技｜工程师
- 负责服务开发

旧公司｜实习生
- 负责核心系统维护

某某协会｜部长
- 策划招新工作

## 技能清单

Python、FastAPI
"""


@pytest_asyncio.fixture
async def client():
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in (
            "generation_tasks",
            "optimization_records",
            "diagnosis_records",
            "model_configs",
            "current_resume",
            "resume_versions",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def create_version(client: AsyncClient, name: str, raw_text: str | None = None) -> dict:
    """创建版本；带原文时经当前选中版本写入（创建后自动选中）。"""
    if raw_text is None:
        resp = await client.post("/api/resume-versions", json={"name": name})
    else:
        resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": name})
    assert resp.status_code == 200, resp.text
    if "resume" in resp.json():
        versions = (await client.get("/api/resume-versions")).json()
        selected_id = versions["selected_id"]
        return next(v for v in versions["versions"] if v["id"] == selected_id)
    return resp.json()["version"]


async def seed_two_versions(client: AsyncClient) -> tuple[dict, dict]:
    """建立两个有内容的版本，返回（当前选中 base，对照 other）。"""
    base = await create_version(client, "当前版本", RAW_BASE)
    # 新建的空白版本自动选中，再把对照内容写进它
    other = await create_version(client, "对照版本")
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_OTHER})
    assert resp.status_code == 200, resp.text
    # 把选中切回 base
    resp = await client.post(f"/api/resume-versions/{base['id']}/select")
    assert resp.status_code == 200, resp.text
    return base, other


async def test_compare_endpoint_guards(client: AsyncClient):
    """无版本 404、对照版本不存在 404、与自身比较 422（第 1 条）。"""
    resp = await client.get("/api/resume-versions/1/compare")
    assert resp.status_code == 404, resp.text

    base = await create_version(client, "唯一版本", RAW_BASE)
    resp = await client.get(f"/api/resume-versions/{base['id'] + 99}/compare")
    assert resp.status_code == 404, resp.text

    # 不能选择同一版本比较自身
    resp = await client.get(f"/api/resume-versions/{base['id']}/compare")
    assert resp.status_code == 422, resp.text
    assert "比较自身" in resp.json()["detail"]


async def test_compare_reports_module_and_entry_differences(client: AsyncClient):
    """模块/条目差异含新增、删除、修改与无变化，方向为对照版本相对当前版本（第 2 条）。"""
    base, other = await seed_two_versions(client)

    resp = await client.get(f"/api/resume-versions/{other['id']}/compare")
    assert resp.status_code == 200, resp.text
    payload = resp.json()

    # 比较双方摘要与固定顶层结构（无 AI 评分字段）
    assert set(payload) == {"base", "other", "modules", "raw_text"}
    assert payload["base"]["id"] == base["id"]
    assert payload["base"]["name"] == "当前版本"
    assert payload["other"]["id"] == other["id"]
    assert payload["other"]["name"] == "对照版本"
    assert payload["base"]["is_stale"] is False
    assert payload["other"]["is_stale"] is False

    modules = {module["type"]: module for module in payload["modules"]}
    work = modules["work_experience"]
    assert work["title"] == "工作经历"
    assert work["status"] == "modified"

    # 条目级：unchanged / modified / removed / added 各就各位
    by_status: dict[str, list[dict]] = {}
    for row in work["entries"]:
        by_status.setdefault(row["status"], []).append(row)

    unchanged = by_status["unchanged"]
    assert len(unchanged) == 1
    assert "星河科技｜工程师" in unchanged[0]["base_text"]
    assert unchanged[0]["base_text"] == unchanged[0]["other_text"]

    modified = by_status["modified"]
    assert len(modified) == 1
    assert "维护旧系统" in modified[0]["base_text"]
    assert "负责核心系统维护" in modified[0]["other_text"]

    removed = by_status["removed"]
    assert len(removed) == 1
    assert "第一大学｜志愿者" in removed[0]["base_text"]
    assert removed[0]["other_text"] is None

    added = by_status["added"]
    assert len(added) == 1
    assert added[0]["base_text"] is None
    assert "某某协会｜部长" in added[0]["other_text"]

    # 技能清单：条目修改 → 模块修改
    skills = modules["skills"]
    assert skills["status"] == "modified"
    assert skills["entries"][0]["status"] == "modified"
    assert skills["entries"][0]["base_text"] == "Python"
    assert skills["entries"][0]["other_text"] == "Python、FastAPI"

    # 两侧都为空的标准模块 → 无变化
    assert modules["education"]["status"] == "unchanged"
    assert modules["education"]["entries"] == []


async def test_compare_raw_text_line_diff(client: AsyncClient):
    """双方原始简历文本按行给出差异；文本一致时标记无差异（第 3 条）。"""
    base, other = await seed_two_versions(client)

    resp = await client.get(f"/api/resume-versions/{other['id']}/compare")
    assert resp.status_code == 200, resp.text
    raw_text = resp.json()["raw_text"]
    assert raw_text["changed"] is True
    assert {op["op"] for op in raw_text["ops"]} <= {"equal", "delete", "insert"}
    assert all(isinstance(line, str) for op in raw_text["ops"] for line in op["lines"])

    deleted_lines = [line for op in raw_text["ops"] if op["op"] == "delete" for line in op["lines"]]
    inserted_lines = [line for op in raw_text["ops"] if op["op"] == "insert" for line in op["lines"]]
    assert "第一大学｜志愿者" in deleted_lines
    assert "某某协会｜部长" in inserted_lines

    # 内容完全一致的两份版本 → 无差异
    same = await create_version(client, "对照副本")
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_BASE})
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/resume-versions/{base['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.get(f"/api/resume-versions/{same['id']}/compare")
    assert resp.status_code == 200, resp.text
    identical = resp.json()["raw_text"]
    assert identical["changed"] is False
    assert all(op["op"] == "equal" for op in identical["ops"])


async def test_compare_includes_stale_structured_content_with_stale_flags(client: AsyncClient):
    """过期结构化内容参与只读比较，且比较双方各自带过期标记（第 4 条）。"""
    base, other = await seed_two_versions(client)

    # 双方先后修改原始文本 → 结构化内容过期（保留可比较）
    resp = await client.put(
        "/api/resume/current/source", json={"raw_text": RAW_BASE + "\n追加的原文行"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["resume"]["isStale"] is True

    resp = await client.post(f"/api/resume-versions/{other['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.put(
        "/api/resume/current/source", json={"raw_text": RAW_OTHER + "\n对照追加行"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["resume"]["isStale"] is True
    resp = await client.post(f"/api/resume-versions/{base['id']}/select")
    assert resp.status_code == 200, resp.text

    resp = await client.get(f"/api/resume-versions/{other['id']}/compare")
    assert resp.status_code == 200, resp.text
    payload = resp.json()

    # 比较双方显著标记过期
    assert payload["base"]["is_stale"] is True
    assert payload["other"]["is_stale"] is True

    # 过期结构化内容仍完整参与比较
    modules = {module["type"]: module for module in payload["modules"]}
    work = modules["work_experience"]
    assert work["status"] == "modified"
    statuses = {row["status"] for row in work["entries"]}
    assert statuses == {"unchanged", "modified", "removed", "added"}
    assert payload["raw_text"]["changed"] is True


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


async def seed_record(client: AsyncClient, base_url: str) -> None:
    """在当前选中版本上跑一条成功的优化任务，产生一条优化记录。"""
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "比较验收配置",
            "base_url": base_url,
            "model_name": "compare-model",
            "api_key": "sk-compare-acceptance",
        },
    )
    assert resp.status_code == 200, resp.text
    config_id = resp.json()["config"]["id"]
    assert (await client.post(f"/api/model-configs/{config_id}/select")).status_code == 200
    assert (
        await client.post(f"/api/model-configs/{config_id}/confirm-resume-outbound")
    ).status_code == 200

    resume = (await client.get("/api/resume/current")).json()["resume"]
    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "work_experience",
            "entry_index": 0,
            "entry_text": "星河科技｜工程师\n- 负责服务开发",
            "config_id": config_id,
        },
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    assert (await client.post(f"/api/optimization-tasks/{task_id}/start")).status_code == 200
    for _ in range(80):
        task = (await client.get(f"/api/optimization-tasks/{task_id}")).json()
        if task["status"] in {"succeeded", "failed", "cancelled", "timeout"}:
            break
        await asyncio.sleep(0.1)
    assert task["status"] == "succeeded", task


async def test_compare_is_strictly_read_only(client: AsyncClient, mock_openai: MockOpenAIServer):
    """比较不修改简历版本、优化记录或诊断记录；重复比较结果一致（第 5 条）。"""
    base, other = await seed_two_versions(client)
    await seed_record(client, mock_openai.base_url)

    async def snapshot() -> dict:
        versions = (await client.get("/api/resume-versions")).json()
        resume = (await client.get("/api/resume/current")).json()["resume"]
        results = (await client.get("/api/results")).json()
        return {
            "selected_id": versions["selected_id"],
            "versions": versions["versions"],
            "resume": resume,
            "record_ids": [record["id"] for record in results["records"]],
            "diagnosis_count": len((await client.get("/api/diagnosis-records")).json()["records"]),
            "running": (await client.get("/api/running-tasks")).json()["tasks"],
        }

    before = await snapshot()
    assert len(before["record_ids"]) == 1  # 前提：确有一条优化记录

    resp = await client.get(f"/api/resume-versions/{other['id']}/compare")
    assert resp.status_code == 200, resp.text
    first = resp.json()

    after = await snapshot()
    assert after == before, "比较产生了写入"

    # 重复比较结果一致（纯读取）
    resp = await client.get(f"/api/resume-versions/{other['id']}/compare")
    assert resp.status_code == 200, resp.text
    assert resp.json() == first
