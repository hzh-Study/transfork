"""工单 03：结构化简历修改历史 API 验收（issue 03 的后端可观察行为）。

切口是 HTTP 契约：
- GET  /api/resume/current/history            列表（时间 + 变更摘要）
- GET  /api/resume/current/history/{id}       单条完整结构化状态
- POST /api/resume/current/history/{id}/restore 恢复并新增历史
以及写入路径是否生成/不生成历史（手动编辑、重解析替换、原文编辑、
管理元数据、恢复自身），保留与级联删除规则。
"""

from __future__ import annotations

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

RAW_V1 = """## 教育经历

星河大学｜计算机科学与技术

## 工作经历

星河科技｜工程师
- 负责服务开发
"""

RAW_V2 = """## 工作经历

星河科技｜高级工程师
- 负责服务开发
- 负责架构设计

## 技能清单

Python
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
            "resume_edit_history",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def save_first_resume(client: AsyncClient, raw_text: str = RAW_V1, version_name: str = "历史验收") -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def edit_section(client: AsyncClient, resume: dict, section_type: str, entries: list[str]) -> dict:
    sections = [dict(section) for section in resume["sections"]]
    for section in sections:
        if section["type"] == section_type:
            section["entries"] = entries
    resp = await client.put(
        "/api/resume/current/structured",
        json={
            "sections": sections,
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def list_history(client: AsyncClient) -> list[dict]:
    resp = await client.get("/api/resume/current/history")
    assert resp.status_code == 200, resp.text
    return resp.json()["history"]


async def test_manual_structured_edit_records_history(client: AsyncClient):
    """工单 03 第 1 条：手动结构化编辑自动保存，每次实际写入生成一条历史。"""
    resume = await save_first_resume(client)
    history_before = await list_history(client)
    # 首次保存解析成功即写入基线历史（实际写入结构化内容）
    assert len(history_before) == 1
    assert history_before[0]["summary"]

    updated = await edit_section(client, resume, "skills", ["Python", "SQL"])

    history = await list_history(client)
    assert len(history) == len(history_before) + 1
    entry = history[0]
    assert entry["summary"], "变更摘要不能为空"
    assert entry["created_at"], "历史条目必须带保存时间"
    assert entry["structure_revision"] == updated["structureRevision"]

    detail_resp = await client.get(f"/api/resume/current/history/{entry['id']}")
    assert detail_resp.status_code == 200, detail_resp.text
    state = detail_resp.json()["entry"]["state"]
    skills = next(section for section in state["sections"] if section["type"] == "skills")
    assert skills["entries"] == ["Python", "SQL"]
    # 完整状态包含全部模块与未识别内容，而非仅改动片段
    assert {section["type"] for section in state["sections"]} >= {
        "personal_info",
        "education",
        "work_experience",
        "project_experience",
        "skills",
        "self_evaluation",
    }
    assert "unrecognizedSegments" in state


async def test_raw_text_only_edit_records_no_history(client: AsyncClient):
    """工单 03 第 2 条：原始文本单独编辑只令结构化内容过期，不生成修改历史。"""
    await save_first_resume(client)
    before = await list_history(client)

    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW_V2})
    assert resp.status_code == 200, resp.text

    after = await list_history(client)
    assert len(after) == len(before)
    assert resp.json()["resume"]["isStale"] is True


async def test_version_metadata_edit_records_no_history(client: AsyncClient):
    """工单 03 第 2 条：版本名称、岗位类别、行业、投递公司不进入修改历史。"""
    await save_first_resume(client)
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    version_id = versions[0]["id"]
    before = await list_history(client)

    resp = await client.put(
        f"/api/resume-versions/{version_id}",
        json={"name": "改名后的版本", "industry": "互联网", "company": "星河科技"},
    )
    assert resp.status_code == 200, resp.text

    after = await list_history(client)
    assert len(after) == len(before)


async def test_confirmed_reparse_replace_records_history(client: AsyncClient):
    """工单 03 第 3 条：确认重解析替换生成一条历史，三版本字段各自独立。"""
    resume = await save_first_resume(client, RAW_V1)
    before = await list_history(client)

    resp = await client.put(
        "/api/resume/current/replace",
        json={
            "raw_text": RAW_V2,
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
        },
    )
    assert resp.status_code == 200, resp.text
    replaced = resp.json()["resume"]
    # ADR-0002：原文版本、结构版本、解析来源版本各自递增/同步
    assert replaced["rawRevision"] == resume["rawRevision"] + 1
    assert replaced["structureRevision"] == resume["structureRevision"] + 1
    assert replaced["parsedFromRawRevision"] == replaced["rawRevision"]
    assert replaced["isStale"] is False

    after = await list_history(client)
    assert len(after) == len(before) + 1
    assert after[0]["summary"]
    assert after[0]["structure_revision"] == replaced["structureRevision"]

    detail = (await client.get(f"/api/resume/current/history/{after[0]['id']}")).json()["entry"]
    skills = next(section for section in detail["state"]["sections"] if section["type"] == "skills")
    assert skills["entries"] == ["Python"]


async def test_restore_history_state(client: AsyncClient):
    """工单 03 第 4 条：恢复选定历史状态，不动原文/解析来源，并新增一条历史。"""
    resume = await save_first_resume(client, RAW_V1)
    baseline = (await list_history(client))[0]
    edited = await edit_section(client, resume, "skills", ["Python", "SQL"])
    assert edited["structureRevision"] == resume["structureRevision"] + 1

    restore_resp = await client.post(
        f"/api/resume/current/history/{baseline['id']}/restore",
        json={"raw_revision": edited["rawRevision"], "structure_revision": edited["structureRevision"]},
    )
    assert restore_resp.status_code == 200, restore_resp.text
    restored = restore_resp.json()["resume"]

    # 结构化内容回到基线状态（RAW_V1 无技能清单，基线条目为空）
    skills = next(section for section in restored["sections"] if section["type"] == "skills")
    assert skills["entries"] == []
    work = next(section for section in restored["sections"] if section["type"] == "work_experience")
    assert work["entries"] == ["星河科技｜工程师\n• 负责服务开发"]
    # 原文与解析来源版本不被伪造
    assert restored["rawText"] == RAW_V1
    assert restored["rawRevision"] == edited["rawRevision"]
    assert restored["parsedFromRawRevision"] == edited["parsedFromRawRevision"]
    # 结构版本递增
    assert restored["structureRevision"] == edited["structureRevision"] + 1

    history = await list_history(client)
    # 恢复本身生成一条新历史（可再次恢复）
    assert len(history) == 3  # 首次保存 + 手动编辑 + 恢复
    assert history[0]["id"] != baseline["id"]
    assert "恢复历史状态" in history[0]["summary"]


async def test_restore_requires_optimistic_lock(client: AsyncClient):
    """工单 03 第 4 条：恢复遵守 ADR-0002 乐观锁；版本冲突不写入也不留历史。"""
    resume = await save_first_resume(client, RAW_V1)
    baseline = (await list_history(client))[0]
    edited = await edit_section(client, resume, "skills", ["Python", "SQL"])
    before = await list_history(client)

    conflict = await client.post(
        f"/api/resume/current/history/{baseline['id']}/restore",
        json={"raw_revision": edited["rawRevision"], "structure_revision": edited["structureRevision"] - 1},
    )
    assert conflict.status_code == 409, conflict.text

    after = await list_history(client)
    assert len(after) == len(before)


async def test_restore_blocked_when_structure_stale(client: AsyncClient):
    """工单 03 第 4 条：原文已改（结构过期）时不能恢复，与结构化编辑同规则。"""
    await save_first_resume(client, RAW_V1)
    baseline = (await list_history(client))[0]
    source_resp = await client.put("/api/resume/current/source", json={"raw_text": RAW_V2})
    assert source_resp.status_code == 200, source_resp.text
    stale_resume = source_resp.json()["resume"]
    before = await list_history(client)

    resp = await client.post(
        f"/api/resume/current/history/{baseline['id']}/restore",
        json={"raw_revision": stale_resume["rawRevision"], "structure_revision": stale_resume["structureRevision"]},
    )
    assert resp.status_code == 409, resp.text
    after = await list_history(client)
    assert len(after) == len(before)


async def test_history_entry_scoped_to_selected_version(client: AsyncClient):
    """工单 03：历史属于简历版本；切换版本后看不到别版本的历史，跨版本恢复 404。"""
    resume = await save_first_resume(client, RAW_V1, version_name="版本甲")
    baseline = (await list_history(client))[0]

    create = await client.post("/api/resume-versions", json={"name": "版本乙"})
    assert create.status_code == 200, create.text

    # 当前选中为版本乙：历史列表为空
    history = await list_history(client)
    assert history == []
    resp = await client.get(f"/api/resume/current/history/{baseline['id']}")
    assert resp.status_code == 404, resp.text
    restore = await client.post(
        f"/api/resume/current/history/{baseline['id']}/restore",
        json={"raw_revision": resume["rawRevision"], "structure_revision": resume["structureRevision"]},
    )
    assert restore.status_code == 404, restore.text


async def test_history_has_no_count_limit(client: AsyncClient):
    """工单 03 第 5 条：修改历史不设数量上限，全部保留可回退。"""
    resume = await save_first_resume(client, RAW_V1)
    for index in range(15):
        updated = await edit_section(client, resume, "skills", [f"技能-{index}"])
        resume = updated

    history = await list_history(client)
    assert len(history) == 16  # 首次保存 + 15 次编辑
    # 最新在前，全部可查看完整状态
    newest = (await client.get(f"/api/resume/current/history/{history[0]['id']}")).json()["entry"]
    skills = next(section for section in newest["state"]["sections"] if section["type"] == "skills")
    assert skills["entries"] == ["技能-14"]


async def test_history_deleted_with_version(client: AsyncClient):
    """工单 03 第 5 条：删除所属简历版本时级联删除其修改历史。"""
    await save_first_resume(client, RAW_V1, version_name="待删版本")
    create = await client.post("/api/resume-versions", json={"name": "另一版本"})
    assert create.status_code == 200, create.text
    other_id = create.json()["version"]["id"]

    versions = (await client.get("/api/resume-versions")).json()["versions"]
    target_id = next(v["id"] for v in versions if v["name"] == "待删版本")
    impact = (await client.get(f"/api/resume-versions/{target_id}/deletion-impact")).json()
    assert impact["edit_history"] >= 1

    resp = await client.delete(f"/api/resume-versions/{target_id}")
    assert resp.status_code == 200, resp.text

    # 历史随版本删除；其余版本不受影响
    remaining = (await client.get(f"/api/resume-versions/{other_id}/deletion-impact")).json()
    assert remaining["edit_history"] == 0


async def test_history_deleted_by_clear_all(client: AsyncClient):
    """工单 03 第 5 条：清空全部数据时删除全部修改历史。"""
    await save_first_resume(client, RAW_V1)
    assert len(await list_history(client)) >= 1

    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text

    versions = (await client.get("/api/resume-versions")).json()
    assert versions["versions"] == []
    # 清空后没有选中版本，历史入口返回 404（无数据可查）
    history_resp = await client.get("/api/resume/current/history")
    assert history_resp.status_code == 404, history_resp.text


async def test_duplicated_version_has_no_history(client: AsyncClient):
    """规格 149：复制版本不带修改历史。"""
    await save_first_resume(client, RAW_V1, version_name="源版本")
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    source_id = versions[0]["id"]
    assert len(await list_history(client)) >= 1

    dup = await client.post(f"/api/resume-versions/{source_id}/duplicate")
    assert dup.status_code == 200, dup.text

    # 当前选中切到副本：历史为空
    assert await list_history(client) == []
