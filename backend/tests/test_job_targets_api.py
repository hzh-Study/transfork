"""工单 07：岗位目标管理 API 验收（issue 07 的后端可观察行为）。

切口是 HTTP 契约：按简历版本的岗位目标 CRUD、JD 首行默认名、
删除影响预览与级联、版本删除/清空一并清理、自我评价优化目标岗位字段。
"""

from __future__ import annotations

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
"""

JD = """高级前端工程师

负责团队核心页面开发。

任职要求：
- 5 年以上经验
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
            "matching_records",
            "model_configs",
            "current_resume",
            "resume_versions",
            "job_targets",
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


async def create_version(client: AsyncClient, name: str) -> dict:
    resp = await client.post("/api/resume-versions", json={"name": name})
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
            "name": "岗位目标验收配置",
            "base_url": base_url,
            "model_name": "job-target-model",
            "api_key": "sk-job-target-acceptance",
        },
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def create_target(client: AsyncClient, version_id: int, payload: dict) -> dict:
    resp = await client.post(f"/api/resume-versions/{version_id}/job-targets", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["target"]


async def test_create_target_defaults_name_from_first_nonempty_jd_line(client: AsyncClient):
    """新建：JD 必填；职位名称默认取 JD 第一行非空内容；公司可选（第 9、10 条）。"""
    version = await create_version(client, "目标版本")

    # JD 首行（含前导空行）作为默认名称
    target = await create_target(client, version["id"], {"jd": f"\n\n{JD}", "company": "示例科技"})
    assert target["position_name"] == "高级前端工程师"
    assert target["company"] == "示例科技"
    assert target["jd"].strip().startswith("高级前端工程师")
    assert target["resume_id"] == version["id"]

    # 显式名称优先于默认
    explicit = await create_target(client, version["id"], {"jd": JD, "position_name": "前端专家"})
    assert explicit["position_name"] == "前端专家"

    # 空名称 → 回落到 JD 首行
    blank_name = await create_target(client, version["id"], {"jd": JD, "position_name": "   "})
    assert blank_name["position_name"] == "高级前端工程师"

    # 公司可选
    no_company = await create_target(client, version["id"], {"jd": "运营专员\n负责社群"})
    assert no_company["company"] is None
    assert no_company["position_name"] == "运营专员"


async def test_create_target_requires_nonempty_jd(client: AsyncClient):
    """JD 必填且非空；缺 JD 或全空白 JD → 422 且不落库（第 9 条）。"""
    version = await create_version(client, "校验版本")

    resp = await client.post(f"/api/resume-versions/{version['id']}/job-targets", json={})
    assert resp.status_code == 422, resp.text

    resp = await client.post(f"/api/resume-versions/{version['id']}/job-targets", json={"jd": "   \n  "})
    assert resp.status_code == 422, resp.text

    payload = (await client.get(f"/api/resume-versions/{version['id']}/job-targets")).json()
    assert payload["targets"] == []

    # 版本不存在 → 404
    resp = await client.post("/api/resume-versions/999999/job-targets", json={"jd": JD})
    assert resp.status_code == 404, resp.text


async def test_multiple_targets_per_version_and_list(client: AsyncClient):
    """同一简历版本可保存多个岗位目标；列表按最近更新倒序（第 9 条）。"""
    version = await create_version(client, "多目标版本")
    first = await create_target(client, version["id"], {"jd": "前端工程师\n写页面"})
    second = await create_target(client, version["id"], {"jd": "产品经理\n做规划", "company": "甲公司"})

    payload = (await client.get(f"/api/resume-versions/{version['id']}/job-targets")).json()
    names = [t["position_name"] for t in payload["targets"]]
    assert set(names) == {"前端工程师", "产品经理"}
    assert len(payload["targets"]) == 2

    # 编辑较早目标 → 更新时间变新 → 排序翻转
    resp = await client.put(f"/api/job-targets/{first['id']}", json={"company": "乙公司"})
    assert resp.status_code == 200, resp.text
    payload = (await client.get(f"/api/resume-versions/{version['id']}/job-targets")).json()
    assert payload["targets"][0]["id"] == first["id"]
    assert payload["targets"][0]["company"] == "乙公司"
    assert payload["targets"][1]["id"] == second["id"]

    # 另一版本的目标互不可见
    other = await create_version(client, "另一版本")
    await create_target(client, other["id"], {"jd": "数据工程师\n分析数据"})
    payload = (await client.get(f"/api/resume-versions/{version['id']}/job-targets")).json()
    assert len(payload["targets"]) == 2
    other_payload = (await client.get(f"/api/resume-versions/{other['id']}/job-targets")).json()
    assert [t["position_name"] for t in other_payload["targets"]] == ["数据工程师"]


async def test_edit_target_fields_autosave_partial(client: AsyncClient):
    """编辑职位名称/JD/公司为部分更新：未提交字段不动；名称清空回落 JD 首行；公司可清空（第 10、13 条）。"""
    version = await create_version(client, "编辑版本")
    target = await create_target(client, version["id"], {"jd": JD, "company": "示例科技"})

    # 只改名称
    resp = await client.put(f"/api/job-targets/{target['id']}", json={"position_name": "资深前端"})
    assert resp.status_code == 200, resp.text
    updated = resp.json()["target"]
    assert updated["position_name"] == "资深前端"
    assert updated["jd"] == target["jd"]  # 未提交 JD 不动
    assert updated["company"] == "示例科技"  # 未提交公司不动

    # 只改 JD → 名称未提交则保持用户值
    new_jd = "后端工程师\n负责接口"
    resp = await client.put(f"/api/job-targets/{target['id']}", json={"jd": new_jd})
    updated = resp.json()["target"]
    assert updated["jd"] == new_jd
    assert updated["position_name"] == "资深前端"

    # 名称清空 → 回落当前 JD 首行（必填约束）
    resp = await client.put(f"/api/job-targets/{target['id']}", json={"position_name": " "})
    updated = resp.json()["target"]
    assert updated["position_name"] == "后端工程师"

    # 公司可清空；JD 清空 → 422
    resp = await client.put(f"/api/job-targets/{target['id']}", json={"company": None})
    assert resp.json()["target"]["company"] is None
    resp = await client.put(f"/api/job-targets/{target['id']}", json={"jd": "  "})
    assert resp.status_code == 422, resp.text

    # 不存在 → 404
    resp = await client.put("/api/job-targets/999999", json={"position_name": "x"})
    assert resp.status_code == 404, resp.text


async def test_delete_impact_preview_and_cascade(client: AsyncClient, mock_openai: MockOpenAIServer):
    """删除前展示将清除的关联数据并要求确认；确认后删除目标且不影响其他目标与简历内容（第 14、15 条）。"""
    resume = await save_first_resume(client, RAW, "删除影响版本")
    config = await seed_config(client, mock_openai.base_url)

    version_id = (await client.get("/api/resume-versions")).json()["selected_id"]
    kept = await create_target(client, version_id, {"jd": "前端工程师\n保留我"})
    doomed = await create_target(client, version_id, {"jd": "产品经理\n删除我", "company": "将消失公司"})

    # 一个版本在途任务（created）：目标删除路径需先取消绑定该目标的在途任务
    # （08/10 补 job_target_id 绑定列后生效；当前任务只绑版本，随目标删除保持不动）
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

    impact = (await client.get(f"/api/job-targets/{doomed['id']}/deletion-impact")).json()
    assert impact["target"]["position_name"] == "产品经理"
    assert impact["tasks"] == 0  # 无任务绑定该目标
    assert impact["running_tasks"] == 0
    # 工单 08 起 matching_records 有 job_target_id 绑定列，动态发现后恒出现（此处为 0 条）
    assert all(count == 0 for count in impact["bound_records"].values())

    resp = await client.delete(f"/api/job-targets/{doomed['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] is True
    assert resp.json()["cancelled_running_tasks"] == 0

    payload = (await client.get(f"/api/resume-versions/{version_id}/job-targets")).json()
    assert [t["position_name"] for t in payload["targets"]] == ["前端工程师"]
    assert payload["targets"][0]["id"] == kept["id"]

    # 简历内容与版本不受影响
    current = (await client.get("/api/resume/current")).json()["resume"]
    assert current["rawText"] == RAW
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert len(versions) == 1

    # 已删除目标 → 404
    resp = await client.delete(f"/api/job-targets/{doomed['id']}")
    assert resp.status_code == 404, resp.text

    # 影响预览对不存在目标 → 404
    resp = await client.get("/api/job-targets/999999/deletion-impact")
    assert resp.status_code == 404, resp.text


async def test_delete_version_cascades_job_targets(client: AsyncClient):
    """删除简历版本时其岗位目标一并删除；其他版本目标保留（第 15 条）。"""
    await save_first_resume(client, RAW, "将删除的版本")
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    dying_id = versions[0]["id"]
    await create_target(client, dying_id, {"jd": "前端工程师\n随版本删除"})

    survivor = await create_version(client, "幸存版本")
    await create_target(client, survivor["id"], {"jd": "后端工程师\n保留"})

    resp = await client.delete(f"/api/resume-versions/{dying_id}")
    assert resp.status_code == 200, resp.text

    payload = (await client.get(f"/api/resume-versions/{survivor['id']}/job-targets")).json()
    assert [t["position_name"] for t in payload["targets"]] == ["后端工程师"]

    # 404：已删版本的目标列表
    resp = await client.get(f"/api/resume-versions/{dying_id}/job-targets")
    assert resp.status_code == 404, resp.text


async def test_clear_all_removes_job_targets(client: AsyncClient):
    """清空全部数据包含岗位目标表（第 15 条）。"""
    version = await create_version(client, "清空前版本")
    await create_target(client, version["id"], {"jd": "运营专员\n清空我"})

    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text

    resp = await client.get(f"/api/resume-versions/{version['id']}/job-targets")
    assert resp.status_code == 404, resp.text  # 版本已删


async def test_self_eval_optimization_carries_target_position(client: AsyncClient, mock_openai: MockOpenAIServer):
    """自我评价优化可携带目标岗位：提供时进输入快照，清空（未提供）则不带目标走通用表达（第 12 条后端部分）。"""
    resume = await save_first_resume(client, RAW, "自我评价版本")
    config = await seed_config(client, mock_openai.base_url)

    # 带目标岗位
    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "self_evaluation",
            "entry_index": 0,
            "entry_text": "认真负责的工程师。",
            "target_position": "高级前端工程师",
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["task_id"]
    task = (await client.get(f"/api/optimization-tasks/{task_id}")).json()
    assert task["input_snapshot"]["target_position"] == "高级前端工程师"

    # 清空 → 快照不含目标岗位（通用表达）
    resp = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": "self_evaluation",
            "entry_index": 0,
            "entry_text": "认真负责的工程师。",
            "config_id": config["id"],
        },
    )
    assert resp.status_code == 200, resp.text
    task = (await client.get(f"/api/optimization-tasks/{resp.json()['task_id']}")).json()
    assert "target_position" not in task["input_snapshot"]
