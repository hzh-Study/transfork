"""工单 01：简历版本管理 API 验收（issue 01 第 13–21、24 条的后端可观察行为）。

切口是 HTTP 契约：版本列表/新建/复制/切换/编辑/删除、影响预览、
结果按当前选中版本过滤并带版本名、跨版本在途任务可见。
"""

from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from mock_openai_server import MockOpenAIServer

RAW_A = """## 教育经历

星河大学｜计算机科学与技术

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python
"""

RAW_B = """## 工作经历

另一家公司｜工程师
- 负责别的方向
"""


@pytest_asyncio.fixture
async def client():
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in (
            "instance_lock",
            "generation_tasks",
            "optimization_records",
            "diagnosis_records",
            "model_configs",
            "current_resume",
            "resume_versions",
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


async def create_version(client: AsyncClient, name: str, **extra) -> dict:
    resp = await client.post("/api/resume-versions", json={"name": name, **extra})
    assert resp.status_code == 200, resp.text
    return resp.json()["version"]


async def save_first_resume(client: AsyncClient, raw_text: str, version_name: str) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client: AsyncClient, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "版本验收配置",
            "base_url": base_url,
            "model_name": "version-model",
            "api_key": "sk-version-acceptance",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def run_optimization_to_success(client: AsyncClient, resume: dict, config: dict) -> dict:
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
    task_id = resp.json()["task_id"]
    resp = await client.post(f"/api/optimization-tasks/{task_id}/start")
    assert resp.status_code == 200, resp.text
    for _ in range(80):
        task = (await client.get(f"/api/optimization-tasks/{task_id}")).json()
        if task["status"] in {"succeeded", "failed", "cancelled", "timeout"}:
            break
        await asyncio.sleep(0.1)
    assert task["status"] == "succeeded", task
    return task


async def test_create_version_requires_non_empty_name_and_auto_selects(client: AsyncClient):
    """名称必非空；创建成功自动成为当前选中；重复名称允许（第 13、15 条）。"""
    resp = await client.post("/api/resume-versions", json={"name": "   "})
    assert resp.status_code == 422, resp.text

    first = await create_version(client, "投递-字节")
    assert first["is_selected"] is True
    assert first["is_blank"] is True

    second = await create_version(client, "投递-字节")  # 重复名称
    assert second["is_selected"] is True

    payload = (await client.get("/api/resume-versions")).json()
    assert payload["selected_id"] == second["id"]
    assert [v["name"] for v in payload["versions"]] == ["投递-字节", "投递-字节"]
    assert sum(1 for v in payload["versions"] if v["is_selected"]) == 1


async def test_edit_version_metadata_autosaves_and_validates(client: AsyncClient):
    """编辑名称/岗位类别/目标岗位/行业/投递公司；元数据可留空；名称非空；类别限七类+通用（第 14 条）。"""
    version = await create_version(client, "原始名称")

    resp = await client.put(
        f"/api/resume-versions/{version['id']}",
        json={"job_category": "前端开发", "target_role": "前端工程师", "industry": "互联网", "company": "字节跳动"},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["version"]
    assert updated["name"] == "原始名称"
    assert updated["job_category"] == "前端开发"
    assert updated["target_role"] == "前端工程师"
    assert updated["industry"] == "互联网"
    assert updated["company"] == "字节跳动"

    # 元数据可清空
    resp = await client.put(
        f"/api/resume-versions/{version['id']}",
        json={"target_role": None, "industry": None, "company": None},
    )
    assert resp.status_code == 200, resp.text
    cleared = resp.json()["version"]
    assert cleared["target_role"] is None and cleared["industry"] is None and cleared["company"] is None
    assert cleared["job_category"] == "前端开发"  # 未提交字段不被清掉

    # 名称必非空
    resp = await client.put(f"/api/resume-versions/{version['id']}", json={"name": " "})
    assert resp.status_code == 422, resp.text

    # 岗位类别只能是七类或通用
    resp = await client.put(f"/api/resume-versions/{version['id']}", json={"job_category": "销售"})
    assert resp.status_code == 422, resp.text
    resp = await client.put(f"/api/resume-versions/{version['id']}", json={"job_category": "人事行政"})
    assert resp.status_code == 200, resp.text

    # 改名生效
    resp = await client.put(f"/api/resume-versions/{version['id']}", json={"name": "新名称"})
    assert resp.json()["version"]["name"] == "新名称"


async def test_list_sorted_by_updated_desc_with_blank_and_stale_flags(client: AsyncClient):
    """列表按最近更新倒序，带空白/过期状态与元数据（第 15 条）。"""
    await save_first_resume(client, RAW_A, "版本甲")
    await create_version(client, "版本乙")  # 空白版本，创建更晚 → 应排前

    payload = (await client.get("/api/resume-versions")).json()
    versions = payload["versions"]
    assert [v["name"] for v in versions] == ["版本乙", "版本甲"]
    assert versions[0]["is_blank"] is True
    assert versions[1]["is_blank"] is False
    assert versions[1]["is_stale"] is False

    # 编辑较早版本的元数据 → 更新时间变新 → 排序翻转
    await client.put(f"/api/resume-versions/{versions[1]['id']}", json={"target_role": "后端"})
    payload = (await client.get("/api/resume-versions")).json()
    assert [v["name"] for v in payload["versions"]] == ["版本甲", "版本乙"]
    assert payload["versions"][0]["target_role"] == "后端"


async def test_switch_selection_persists_and_scopes_current_resume(client: AsyncClient):
    """切换选中只影响后续读取；选择状态持久化在服务端（第 17 条）。"""
    await save_first_resume(client, RAW_A, "版本甲")
    second = await create_version(client, "版本乙")
    resp = await client.post(f"/api/resume-versions/{second['id']}/select")
    assert resp.status_code == 200, resp.text

    payload = (await client.get("/api/resume-versions")).json()
    assert payload["selected_id"] == second["id"]

    resume = (await client.get("/api/resume/current")).json()["resume"]
    assert resume is None  # 版本乙是空白版本

    # 切回版本甲
    first_id = next(v["id"] for v in payload["versions"] if v["name"] == "版本甲")
    await client.post(f"/api/resume-versions/{first_id}/select")
    resume = (await client.get("/api/resume/current")).json()["resume"]
    assert resume["rawText"] == RAW_A


async def test_duplicate_inherits_content_but_not_records(client: AsyncClient, mock_openai: MockOpenAIServer):
    """副本继承原文/结构/解析状态/元数据，名称加“副本”，自动选中；不继承记录与任务（第 18、19 条）。"""
    source_resume = await save_first_resume(client, RAW_A, "源版本")
    await client.put(
        "/api/resume-versions/" + str((await client.get("/api/resume-versions")).json()["selected_id"]),
        json={"job_category": "后端开发", "target_role": "后端", "company": "示例公司"},
    )
    config = await seed_config(client, mock_openai.base_url)
    await run_optimization_to_success(client, source_resume, config)

    source = (await client.get("/api/resume-versions")).json()["versions"][0]
    assert len((await client.get("/api/results")).json()["records"]) == 1

    resp = await client.post(f"/api/resume-versions/{source['id']}/duplicate")
    assert resp.status_code == 200, resp.text
    copy = resp.json()["version"]
    assert copy["name"] == "源版本 副本"
    assert copy["is_selected"] is True
    assert copy["job_category"] == "后端开发"
    assert copy["target_role"] == "后端"
    assert copy["company"] == "示例公司"

    # 副本内容与解析状态完整继承
    resume = (await client.get("/api/resume/current")).json()["resume"]
    assert resume["rawText"] == RAW_A
    assert resume["parseStatus"] == "parsed"
    assert resume["rawRevision"] == source_resume["rawRevision"]

    # 副本不继承优化记录：当前选中（副本）的结果为空
    assert (await client.get("/api/results")).json()["records"] == []

    # 切回源版本：记录仍在且归属源版本
    await client.post(f"/api/resume-versions/{source['id']}/select")
    records = (await client.get("/api/results")).json()["records"]
    assert len(records) == 1
    assert records[0]["resume_name"] == "源版本"
    assert records[0]["resume_id"] == source["id"]


async def test_results_filtered_by_selected_version(client: AsyncClient, mock_openai: MockOpenAIServer):
    """结果只显示当前选中版本的数据并带版本名（第 17、24 条）。"""
    resume = await save_first_resume(client, RAW_A, "甲版本")
    config = await seed_config(client, mock_openai.base_url)
    await run_optimization_to_success(client, resume, config)

    other = await create_version(client, "乙版本")

    # 选中乙（无记录）→ 结果为空
    await client.post(f"/api/resume-versions/{other['id']}/select")
    payload = (await client.get("/api/results")).json()
    assert payload["records"] == []
    assert payload["resume_name"] == "乙版本"

    # 切回甲 → 记录出现并带版本名
    first_id = next(
        v["id"] for v in (await client.get("/api/resume-versions")).json()["versions"] if v["name"] == "甲版本"
    )
    await client.post(f"/api/resume-versions/{first_id}/select")
    payload = (await client.get("/api/results")).json()
    assert len(payload["records"]) == 1
    assert payload["records"][0]["resume_name"] == "甲版本"
    assert payload["resume_name"] == "甲版本"

    # 记录列表端点同样过滤
    assert len((await client.get("/api/optimization-records")).json()["records"]) == 1


async def test_delete_impact_preview_and_cascade(client: AsyncClient, mock_openai: MockOpenAIServer):
    """删除前显示影响（记录/任务/快照/在途计数）；确认删除级联清理且不影响其他版本（第 19、20 条）。"""
    resume = await save_first_resume(client, RAW_A, "将被删除")
    config = await seed_config(client, mock_openai.base_url)
    # 一个已成功任务（记录+快照）+ 一个 created 在途任务
    await run_optimization_to_success(client, resume, config)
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

    survivor = await create_version(client, "幸存版本")
    target_id = (await client.get("/api/resume-versions")).json()["selected_id"]  # 当前选中=将被删除
    # 上面 create_version 自动选中了幸存版本；把选中切回将被删除的版本
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    target_id = next(v["id"] for v in versions if v["name"] == "将被删除")
    await client.post(f"/api/resume-versions/{target_id}/select")

    # 影响预览
    impact = (await client.get(f"/api/resume-versions/{target_id}/deletion-impact")).json()
    assert impact["version"]["name"] == "将被删除"
    assert impact["optimization_records"] == 1
    assert impact["tasks"] == 2
    assert impact["input_snapshots"] == 2
    assert impact["running_tasks"] == 1
    assert impact["is_last"] is False

    resp = await client.delete(f"/api/resume-versions/{target_id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deleted"] is True
    assert body["cancelled_running_tasks"] == 1
    assert body["selected_id"] == survivor["id"]

    # 版本、记录、任务全部消失；幸存版本成为选中且其读取正常
    payload = (await client.get("/api/resume-versions")).json()
    assert [v["name"] for v in payload["versions"]] == ["幸存版本"]
    assert payload["selected_id"] == survivor["id"]
    assert (await client.get("/api/results")).json()["records"] == []
    # 在途任务行也被删除（全局在途清单为空）
    assert (await client.get("/api/running-tasks")).json()["tasks"] == []


async def test_delete_last_version_is_blocked(client: AsyncClient):
    """普通删除不允许删除最后一份简历版本（第 21 条）。"""
    await save_first_resume(client, RAW_A, "唯一版本")
    payload = (await client.get("/api/resume-versions")).json()
    only_id = payload["versions"][0]["id"]

    impact = (await client.get(f"/api/resume-versions/{only_id}/deletion-impact")).json()
    assert impact["is_last"] is True

    resp = await client.delete(f"/api/resume-versions/{only_id}")
    assert resp.status_code == 409, resp.text
    assert (await client.get("/api/resume-versions")).json()["versions"]

    # DELETE /api/resume/current 同受保护
    resp = await client.delete("/api/resume/current")
    assert resp.status_code == 409, resp.text

    # 清空全部数据仍可进入空状态
    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text
    assert (await client.get("/api/resume-versions")).json()["versions"] == []
    assert (await client.get("/api/resume/current")).json()["resume"] is None


async def test_running_tasks_visible_across_versions(client: AsyncClient):
    """跨版本在途任务通过全局清单可发现，带所属版本名（第 18 条）。"""
    resume = await save_first_resume(client, RAW_A, "任务版本")
    # 不需要真实模型响应：created 状态任务即可出现在在途清单；
    # 仅造一个配置以满足任务创建校验
    from mock_openai_server import MockOpenAIServer

    server = MockOpenAIServer()
    try:
        config = await seed_config(client, server.base_url)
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
        task_id = resp.json()["task_id"]

        other = await create_version(client, "切换后的版本")
        assert other["is_selected"] is True

        payload = (await client.get("/api/running-tasks")).json()
        assert payload["count"] == 1
        assert payload["tasks"][0]["task_id"] == task_id
        assert payload["tasks"][0]["status"] == "created"
        assert payload["tasks"][0]["resume_name"] == "任务版本"
    finally:
        server.close()


async def test_empty_state_first_save_requires_version_name(client: AsyncClient):
    """清空后首次保存：必须先有非空版本名；失败不留下半成品（第 21、22 条）。"""
    # 无版本时未带名称 → 422 且不创建版本
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_A})
    assert resp.status_code == 422, resp.text
    assert (await client.get("/api/resume-versions")).json()["versions"] == []

    # 空白内容 → 422 且不创建版本
    resp = await client.put("/api/resume/current", json={"raw_text": "   ", "version_name": "新版本"})
    assert resp.status_code == 422, resp.text
    assert (await client.get("/api/resume-versions")).json()["versions"] == []

    # 带名称保存成功 → 版本创建且选中
    resume = await save_first_resume(client, RAW_A, "重新开始")
    assert resume["parseStatus"] == "parsed"
    payload = (await client.get("/api/resume-versions")).json()
    assert len(payload["versions"]) == 1
    assert payload["versions"][0]["name"] == "重新开始"
    assert payload["selected_id"] == payload["versions"][0]["id"]


async def test_empty_state_replace_requires_version_name(client: AsyncClient):
    """空状态导入替换（/replace）同样要求版本名，解析失败不创建版本（第 22 条）。"""
    resp = await client.put(
        "/api/resume/current/replace",
        json={"raw_text": RAW_A, "raw_revision": 0, "structure_revision": 0},
    )
    assert resp.status_code == 422, resp.text
    assert (await client.get("/api/resume-versions")).json()["versions"] == []

    resp = await client.put(
        "/api/resume/current/replace",
        json={"raw_text": RAW_A, "raw_revision": 0, "structure_revision": 0, "version_name": "导入版本"},
    )
    assert resp.status_code == 200, resp.text
    payload = (await client.get("/api/resume-versions")).json()
    assert len(payload["versions"]) == 1
    assert payload["versions"][0]["name"] == "导入版本"


async def test_inflight_task_binds_original_version_after_switch(client: AsyncClient, mock_openai: MockOpenAIServer):
    """已发起任务固定绑定创建时的版本：切换后完成的记录仍归属原版本，不写入新选中版本（第 17、18 条）。"""
    resume = await save_first_resume(client, RAW_A, "原版本")
    config = await seed_config(client, mock_openai.base_url)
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
    task_id = resp.json()["task_id"]

    # 任务创建后切换到新版本，再启动并运行到成功
    other = await create_version(client, "新版本")
    assert other["is_selected"] is True
    resp = await client.post(f"/api/optimization-tasks/{task_id}/start")
    assert resp.status_code == 200, resp.text
    for _ in range(80):
        task = (await client.get(f"/api/optimization-tasks/{task_id}")).json()
        if task["status"] in {"succeeded", "failed", "cancelled", "timeout"}:
            break
        await asyncio.sleep(0.1)
    assert task["status"] == "succeeded", task

    # 新选中版本看不到该记录
    assert (await client.get("/api/results")).json()["records"] == []
    # 在途清单也不再包含已终态任务
    assert (await client.get("/api/running-tasks")).json()["tasks"] == []

    # 切回原版本：记录归属原版本
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    original_id = next(v["id"] for v in versions if v["name"] == "原版本")
    await client.post(f"/api/resume-versions/{original_id}/select")
    records = (await client.get("/api/results")).json()["records"]
    assert len(records) == 1
    assert records[0]["task_id"] == task_id
    assert records[0]["resume_name"] == "原版本"


async def test_retry_binds_new_task_to_original_version(client: AsyncClient, mock_openai: MockOpenAIServer):
    """失败任务重试后的新任务仍绑定原简历版本，即使当前已切换到其他版本（第 18 条）。"""
    resume = await save_first_resume(client, RAW_A, "重试原版本")
    config = await seed_config(client, mock_openai.base_url)
    mock_openai.set_mode("http500")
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
    task_id = resp.json()["task_id"]
    await client.post(f"/api/optimization-tasks/{task_id}/start")
    for _ in range(80):
        task = (await client.get(f"/api/optimization-tasks/{task_id}")).json()
        if task["status"] in {"succeeded", "failed", "cancelled", "timeout"}:
            break
        await asyncio.sleep(0.1)
    assert task["status"] == "failed", task

    # 切换到新版本后再重试
    await create_version(client, "切换后版本")
    resp = await client.post(f"/api/optimization-tasks/{task_id}/retry")
    assert resp.status_code == 200, resp.text
    retried_id = resp.json()["task_id"]

    running = (await client.get("/api/running-tasks")).json()["tasks"]
    assert len(running) == 1
    assert running[0]["task_id"] == retried_id
    assert running[0]["resume_name"] == "重试原版本"
