"""工单 05：从简历提取档案候选的后端可观察行为（HTTP 契约）。

切口是 HTTP 契约：
- POST /api/career-profile/extract          从当前有效结构化简历与未识别内容本地提取候选
- GET  /api/career-profile/candidates        当前未处理（active）候选批次
- PATCH /api/career-profile/candidates/{id}  编辑候选主类型与字段
- POST /api/career-profile/candidates/{id}/confirm   确认 → 落为档案条目（带来源）
- POST /api/career-profile/candidates/{id}/discard   放弃候选
以及：过期/未解析结构化内容不能发起提取（409）、未确认候选不落为可复用档案条目、
无法归类的未识别内容只作候选正文且确认后不自动标为已核实、提取完全本地
（任何外发 HTTP 都让断言失败）、实例锁定 423、清空全部数据级联删除候选。
"""

from __future__ import annotations

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

RAW_EXTRACT = """## 个人信息

张三｜13800000000｜zhangsan@example.com

## 教育经历

星河大学 计算机科学与技术 2018.09-2022.06

## 工作经历

星河科技｜后端工程师
- 2021.03-2023.06 负责服务开发

银河科技｜后端工程师
- 2023.09-2025.01 负责平台重构

## 项目经历

内部部署平台
- 2024.01-2024.06 主导迁移

## 技能清单

Python、SQL
Docker

## 自我评价

行业资深工程师

## 证书

PMP项目管理资格认证2023
"""

# 仅改原文（不重新解析）→ 结构化内容过期，不能发起提取
RAW_EDITED = RAW_EXTRACT + "\n\n追加一段未重新解析的说明\n"

SIX_TYPES = {"work_experience", "project_experience", "skill", "certificate", "award", "education"}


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
            "career_extract_candidates",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def seed_resume(client: AsyncClient, raw_text: str = RAW_EXTRACT, version_name: str = "提取验收") -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def extract(client: AsyncClient) -> dict:
    resp = await client.post("/api/career-profile/extract")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_extract_groups_candidates_locally_without_any_outbound_call(client: AsyncClient, monkeypatch):
    """提取完全本地：任何外发 HTTP 都让断言失败；候选按六类分组、未识别内容只作正文。"""
    import urllib.request

    import httpx

    async def boom(self, *args, **kwargs):
        raise AssertionError("提取期间不允许任何外发 HTTP 请求")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("提取期间不允许任何外发 HTTP 请求")),
    )

    await seed_resume(client, version_name="本地提取")
    payload = await extract(client)

    assert payload["resume_name"] == "本地提取"
    candidates = payload["candidates"]
    assert candidates, "当前有效结构化简历应产出候选"
    assert all(c["state"] == "active" for c in candidates)
    # 主类型只允许六类或未归类（null）；个人信息不进入候选
    assert all(c["entry_type"] is None or c["entry_type"] in SIX_TYPES for c in candidates)
    blob = str(payload)
    assert "13800000000" not in blob
    assert "zhangsan@example.com" not in blob

    by_type: dict[str, list[dict]] = {}
    for c in candidates:
        by_type.setdefault(c["entry_type"] or "unclassified", []).append(c)
    # 结构化六类中可提取的类型都有候选
    assert len(by_type["work_experience"]) == 2
    assert len(by_type["project_experience"]) == 1
    assert len(by_type["education"]) == 1
    assert len(by_type["skill"]) == 2
    # 无法归类：自我评价（结构化但无档案类型）与未识别内容（证书段落）只作候选正文
    unclassified = by_type["unclassified"]
    assert len(unclassified) == 2
    origins = {c["origin"] for c in unclassified}
    assert origins == {"structured", "unrecognized"}
    for c in unclassified:
        assert c["entry_type"] is None
        assert (c["body"] or "").strip(), "未归类候选必须携带候选正文"

    # 工作经历候选解析出标题/组织/时间范围（本地启发式，用户可再编辑）
    work = next(c for c in by_type["work_experience"] if c["org"] == "星河科技")
    assert work["title"] == "后端工程师"
    assert work["time_start"] == "2021-03"
    assert work["time_end"] == "2023-06"

    # 不创建生成任务（提取不是 AI 任务）
    running = await client.get("/api/running-tasks")
    assert running.status_code == 200, running.text
    assert running.json()["tasks"] == []

    # 未确认的候选不落为档案条目
    entries = await client.get("/api/career-profile/entries")
    assert entries.status_code == 200, entries.text
    assert entries.json()["entries"] == []


async def test_stale_structured_content_cannot_start_extraction(client: AsyncClient):
    """过期结构化内容（原文已改、未重新解析）不能发起提取（工单 05 第 1、6 条）。"""
    await seed_resume(client, version_name="过期提取")
    ok = await client.post("/api/career-profile/extract")
    assert ok.status_code == 200, ok.text

    # 只改原始简历文本（不重新解析）→ 结构化内容过期
    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW_EDITED})
    assert resp.status_code == 200, resp.text
    resp = await client.post("/api/career-profile/extract")
    assert resp.status_code == 409, resp.text
    assert "重新解析" in resp.json()["detail"]


async def test_edit_confirm_discard_lifecycle(client: AsyncClient):
    """编辑候选字段 → 确认落为待确认条目（带来源）；放弃不产生条目。"""
    await seed_resume(client, version_name="生命周期")
    payload = await extract(client)
    candidates = payload["candidates"]
    work = next(c for c in candidates if c["entry_type"] == "work_experience")

    # 逐项编辑候选类型与字段
    resp = await client.patch(
        f"/api/career-profile/candidates/{work['id']}",
        json={"title": "资深后端工程师", "tags": ["后端", "架构"], "source_note": "核对过社保记录"},
    )
    assert resp.status_code == 200, resp.text
    edited = resp.json()["candidate"]
    assert edited["title"] == "资深后端工程师"
    assert edited["tags"] == ["后端", "架构"]
    assert edited["state"] == "active"

    # 确认 → 落为档案条目（结构化来源 = 待确认，不自动已核实）+ 来源简历关系
    resp = await client.post(f"/api/career-profile/candidates/{work['id']}/confirm")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["candidate"]["state"] == "confirmed"
    entry = body["entry"]
    assert entry["status"] == "pending"
    assert entry["selectable"] is False, "待确认条目不能被下游选择"
    assert entry["title"] == "资深后端工程师"
    assert entry["tags"] == ["后端", "架构"]
    detail = await client.get(f"/api/career-profile/entries/{entry['id']}")
    assert detail.status_code == 200, detail.text
    sources = detail.json()["entry"]["sources"]
    assert len(sources) == 1
    assert sources[0]["source_name"] == "生命周期"
    assert sources[0]["source_status"] == "active"

    # 放弃另一条候选：不产生档案条目
    skill = next(c for c in candidates if c["entry_type"] == "skill")
    resp = await client.post(f"/api/career-profile/candidates/{skill['id']}/discard")
    assert resp.status_code == 200, resp.text
    assert resp.json()["candidate"]["state"] == "discarded"

    # 已处理候选不再出现在 active 批次；档案里只有确认产生的那一条
    active = await client.get("/api/career-profile/candidates")
    assert active.status_code == 200, active.text
    active_ids = {c["id"] for c in active.json()["candidates"]}
    assert work["id"] not in active_ids
    assert skill["id"] not in active_ids
    entries = await client.get("/api/career-profile/entries")
    assert len(entries.json()["entries"]) == 1

    # 已处理的候选不能再编辑/确认/放弃（409）
    resp = await client.patch(f"/api/career-profile/candidates/{work['id']}", json={"title": "x"})
    assert resp.status_code == 409, resp.text
    resp = await client.post(f"/api/career-profile/candidates/{work['id']}/discard")
    assert resp.status_code == 409, resp.text


async def test_unrecognized_raw_candidate_lands_draft_and_never_verified(client: AsyncClient):
    """无法归类的未识别内容只作候选正文；确认后落为草稿，不自动标为已核实。"""
    await seed_resume(client, version_name="未识别候选")
    payload = await extract(client)
    raw = next(c for c in payload["candidates"] if c["origin"] == "unrecognized")
    assert raw["entry_type"] is None
    assert "PMP" in (raw["body"] or "")

    # 未确认候选不落为条目，也不可被下游选择
    entries = await client.get("/api/career-profile/entries")
    assert entries.json()["entries"] == []
    selectable = await client.get("/api/career-profile/entries", params={"selectable_only": "true"})
    assert selectable.json()["entries"] == []

    # 未指定主类型不能确认
    resp = await client.post(f"/api/career-profile/candidates/{raw['id']}/confirm")
    assert resp.status_code == 400, resp.text
    assert "主类型" in resp.json()["detail"]

    # 用户指定主类型后确认 → 草稿（03 状态机；不自动已核实）
    resp = await client.patch(f"/api/career-profile/candidates/{raw['id']}", json={"entry_type": "certificate"})
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/career-profile/candidates/{raw['id']}/confirm")
    assert resp.status_code == 200, resp.text
    entry = resp.json()["entry"]
    assert entry["entry_type"] == "certificate"
    assert entry["status"] == "draft"
    assert entry["selectable"] is False

    selectable = await client.get("/api/career-profile/entries", params={"selectable_only": "true"})
    assert selectable.json()["entries"] == [], "草稿条目不能被下游选择"


async def test_locked_instance_returns_423_for_extract_routes(client: AsyncClient):
    """实例锁定后提取/候选路由一律 423，解锁后恢复（工单 05 遵循实例锁）。"""
    await seed_resume(client, version_name="锁定提取")
    payload = await extract(client)
    candidate_id = payload["candidates"][0]["id"]

    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post("/api/instance/lock")
    assert resp.status_code == 200, resp.text

    resp = await client.post("/api/career-profile/extract")
    assert resp.status_code == 423, resp.text
    resp = await client.get("/api/career-profile/candidates")
    assert resp.status_code == 423, resp.text
    resp = await client.patch(f"/api/career-profile/candidates/{candidate_id}", json={"title": "锁定中"})
    assert resp.status_code == 423, resp.text
    resp = await client.post(f"/api/career-profile/candidates/{candidate_id}/confirm")
    assert resp.status_code == 423, resp.text
    resp = await client.post(f"/api/career-profile/candidates/{candidate_id}/discard")
    assert resp.status_code == 423, resp.text

    resp = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/career-profile/candidates")
    assert resp.status_code == 200, resp.text
    assert resp.json()["candidates"], "解锁后候选批次仍在（加密往返无损）"


async def test_candidates_encrypted_at_rest_and_cleared_with_clear_all(client: AsyncClient):
    """候选内容在库内是密文（ADR-0003），清空全部数据级联删除候选批次。"""
    import os

    import pymysql
    from sqlalchemy.engine import make_url

    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200, resp.text

    await seed_resume(client, version_name="加密提取")
    payload = await extract(client)
    work = next(c for c in payload["candidates"] if c["org"] == "星河科技")
    assert work["title"] == "后端工程师"

    url = make_url(os.environ["DATABASE_URL"])
    conn = pymysql.connect(
        host=url.host or "127.0.0.1",
        port=url.port or 3306,
        user=url.username,
        password=url.password,
        database=url.database,
        charset="utf8mb4",
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT title, body, source_text FROM career_extract_candidates")
            rows = cur.fetchall()
    finally:
        conn.close()
    assert rows, "提取后应有候选行"
    for title, body, source_text in rows:
        for value in (title, body, source_text):
            if value:
                assert "后端工程师" not in value, "候选内容在库内必须是密文"
                assert "星河科技" not in value, "候选来源片段在库内必须是密文"

    # 应用层读回不变（解密往返）
    resp = await client.get("/api/career-profile/candidates")
    assert resp.status_code == 200, resp.text
    active = resp.json()["candidates"]
    assert next(c for c in active if c["id"] == work["id"])["title"] == "后端工程师"

    # 清空全部数据 → 候选批次一并删除
    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/career-profile/candidates")
    assert resp.json()["candidates"] == []
    resp = await client.get("/api/career-profile/entries")
    assert resp.json()["entries"] == []


async def test_reextract_resets_candidate_batch(client: AsyncClient):
    """新一次提取重置候选批次：旧批次整体让位，不累积重复候选。"""
    await seed_resume(client, version_name="批次重置")
    first = await extract(client)
    second = await extract(client)
    assert len(second["candidates"]) == len(first["candidates"]) > 0

    resp = await client.get("/api/career-profile/candidates")
    active = resp.json()["candidates"]
    assert [c["id"] for c in active] == [c["id"] for c in second["candidates"]]
    assert {c["id"] for c in active}.isdisjoint({c["id"] for c in first["candidates"]})


async def test_resume_deletion_cascades_to_its_candidates(client: AsyncClient):
    """删除简历版本时，其未处理候选一并删除（暂存行不随简历残留）。"""
    await seed_resume(client, version_name="将删除的版本")
    await extract(client)

    resp = await client.post("/api/resume-versions", json={"name": "幸存版本"})
    assert resp.status_code == 200, resp.text
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    target = next(v for v in versions if v["name"] == "将删除的版本")
    resp = await client.delete(f"/api/resume-versions/{target['id']}")
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/career-profile/candidates")
    assert resp.json()["candidates"] == []
