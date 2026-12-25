"""工单 03：职业档案管理 API 契约（issue 03 的后端可观察行为）。

切口是 HTTP 契约：
- 六种主类型条目的增删改查、可选字段与状态机（草稿/待确认/已核实）；
- 类型/标签/时间/组织/状态筛选与本地全文搜索，已核实才可被下游选择；
- 来源关系（来源简历删除后条目保留并标记来源已删除）；
- 条目修改历史查看与恢复；
- 删除影响预览与删除后引用成品快照标记来源已删除；
- 编辑已引用条目标记来源已修改（不自动同步）；
- 疑似重复仅提示、用户选择内容与来源的合并；批量操作逐项影响且不改写正文；
- 实例锁定时 423、清空数据级联。
"""

from __future__ import annotations

import pytest_asyncio
from httpx import ASGITransport, AsyncClient


@pytest_asyncio.fixture
async def client():
    from conftest import TABLES

    from app.main import app, engine

    async with engine.begin() as conn:
        for table in TABLES:
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


WORK_ENTRY = {
    "entry_type": "work_experience",
    "title": "高级工程师",
    "body": "负责服务端开发与架构设计",
    "time_start": "2021-03",
    "time_end": "2024-06",
    "org": "星河科技",
    "tags": ["后端", "架构"],
    "source_note": "来自我的简历",
    "evidence": "晋升邮件与绩效面谈记录",
}


async def create_entry(client: AsyncClient, payload: dict | None = None) -> dict:
    resp = await client.post("/api/career-profile/entries", json=payload or WORK_ENTRY)
    assert resp.status_code == 200, resp.text
    return resp.json()["entry"]


async def test_create_entry_defaults_to_draft_and_returns_contract(client: AsyncClient):
    """新建条目默认草稿状态，返回字段齐全（工单 03 第 1、4 条）。"""
    entry = await create_entry(client)
    assert entry["id"] > 0
    assert entry["entry_type"] == "work_experience"
    assert entry["status"] == "draft"
    assert entry["title"] == "高级工程师"
    assert entry["body"] == "负责服务端开发与架构设计"
    assert entry["time_start"] == "2021-03"
    assert entry["time_end"] == "2024-06"
    assert entry["org"] == "星河科技"
    assert entry["tags"] == ["后端", "架构"]
    assert entry["source_note"] == "来自我的简历"
    assert entry["evidence"] == "晋升邮件与绩效面谈记录"
    assert entry["created_at"]
    assert entry["updated_at"]

    detail = await client.get(f"/api/career-profile/entries/{entry['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["entry"]["title"] == "高级工程师"

    listed = await client.get("/api/career-profile/entries")
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["entries"]] == [entry["id"]]


async def test_six_main_types_accepted_and_unknown_type_rejected(client: AsyncClient):
    """六种主类型固定；未知类型拒绝（工单 03 第 1 条）。"""
    six = ["work_experience", "project_experience", "skill", "certificate", "award", "education"]
    for entry_type in six:
        resp = await client.post(
            "/api/career-profile/entries",
            json={"entry_type": entry_type, "title": f"条目-{entry_type}"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["entry"]["entry_type"] == entry_type

    bad = await client.post("/api/career-profile/entries", json={"entry_type": "identity"})
    assert bad.status_code == 400, bad.text


async def test_status_transitions_and_verified_edit_returns_to_pending(client: AsyncClient):
    """草稿→待确认→已核实；编辑已核实条目回到待确认（工单 03 第 2 条）。"""
    entry = await create_entry(client)
    assert entry["status"] == "draft"
    assert entry["selectable"] is False

    resp = await client.post(f"/api/career-profile/entries/{entry['id']}/status", json={"status": "pending"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["entry"]["status"] == "pending"

    resp = await client.post(f"/api/career-profile/entries/{entry['id']}/status", json={"status": "verified"})
    assert resp.status_code == 200, resp.text
    verified = resp.json()["entry"]
    assert verified["status"] == "verified"
    assert verified["selectable"] is True

    # 编辑已核实条目 → 自动回到待确认
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "body": "负责服务开发与带团队"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["entry"]["status"] == "pending"
    assert body["entry"]["selectable"] is False
    assert body["entry"]["body"] == "负责服务开发与带团队"

    # 未知状态拒绝
    resp = await client.post(f"/api/career-profile/entries/{entry['id']}/status", json={"status": "archived"})
    assert resp.status_code == 400, resp.text


async def test_only_verified_entries_are_selectable(client: AsyncClient):
    """只有已核实条目标记 selectable（工单 03 第 3 条，下游选择闸门）。"""
    draft = await create_entry(client, {**WORK_ENTRY, "title": "草稿条目"})
    pending = await create_entry(client, {**WORK_ENTRY, "title": "待确认条目"})
    await client.post(f"/api/career-profile/entries/{pending['id']}/status", json={"status": "pending"})
    verified = await create_entry(client, {**WORK_ENTRY, "title": "已核实条目"})
    await client.post(f"/api/career-profile/entries/{verified['id']}/status", json={"status": "verified"})

    resp = await client.get("/api/career-profile/entries", params={"selectable_only": True})
    assert resp.status_code == 200, resp.text
    entries = resp.json()["entries"]
    assert [row["id"] for row in entries] == [verified["id"]]
    assert all(row["selectable"] for row in entries)

    for row in (draft, pending):
        detail = (await client.get(f"/api/career-profile/entries/{row['id']}")).json()["entry"]
        assert detail["selectable"] is False


async def test_filter_by_type_tags_org_status_and_time(client: AsyncClient):
    """按类型/标签/组织/状态/时间区间筛选（工单 03 第 4 条）。"""
    a = await create_entry(client, {**WORK_ENTRY, "title": "A"})
    b = await create_entry(
        client,
        {
            "entry_type": "education",
            "title": "B",
            "org": "星河大学",
            "tags": ["硕士"],
            "time_start": "2015-09",
            "time_end": "2018-06",
        },
    )
    await client.post(f"/api/career-profile/entries/{b['id']}/status", json={"status": "verified"})

    resp = await client.get("/api/career-profile/entries", params={"entry_type": "education"})
    assert [row["id"] for row in resp.json()["entries"]] == [b["id"]]

    resp = await client.get("/api/career-profile/entries", params={"tags": "后端"})
    assert [row["id"] for row in resp.json()["entries"]] == [a["id"]]

    # 多标签 AND
    resp = await client.get("/api/career-profile/entries", params={"tags": "后端,架构"})
    assert [row["id"] for row in resp.json()["entries"]] == [a["id"]]
    resp = await client.get("/api/career-profile/entries", params={"tags": "后端,硕士"})
    assert resp.json()["entries"] == []

    resp = await client.get("/api/career-profile/entries", params={"org": "星河"})
    assert {row["id"] for row in resp.json()["entries"]} == {a["id"], b["id"]}

    resp = await client.get("/api/career-profile/entries", params={"status": "verified"})
    assert [row["id"] for row in resp.json()["entries"]] == [b["id"]]

    # 时间重叠：筛选 2016 只命中教育经历；筛选 2022 只命中工作经历
    resp = await client.get("/api/career-profile/entries", params={"time_from": "2016-01", "time_to": "2016-12"})
    assert [row["id"] for row in resp.json()["entries"]] == [b["id"]]
    resp = await client.get("/api/career-profile/entries", params={"time_from": "2022-01", "time_to": "2022-12"})
    assert [row["id"] for row in resp.json()["entries"]] == [a["id"]]
    # 时间筛选不命中无时间条目
    c = await create_entry(client, {"entry_type": "skill", "title": "无时间技能"})
    resp = await client.get("/api/career-profile/entries", params={"time_from": "2000-01"})
    assert c["id"] not in [row["id"] for row in resp.json()["entries"]]


async def test_local_full_text_search(client: AsyncClient):
    """本地全文搜索命中标题/正文/组织/标签/来源说明/文字证据（工单 03 第 4 条）。"""
    hit = await create_entry(
        client,
        {**WORK_ENTRY, "title": "平台重构", "body": "主导订单中台迁移", "evidence": "QPS 提升 10 倍"},
    )
    await create_entry(client, {"entry_type": "skill", "title": "摄影", "body": "人像与风光"})

    for needle, expect_hit in [
        ("中台", True),
        ("平台重构", True),
        ("星河科技", True),
        ("架构", True),
        ("QPS", True),
        ("摄影", False),
    ]:
        resp = await client.get("/api/career-profile/entries", params={"q": needle})
        assert resp.status_code == 200, resp.text
        ids = [row["id"] for row in resp.json()["entries"]]
        assert (hit["id"] in ids) is expect_hit, f"q={needle!r} ids={ids}"


async def _create_resume(client: AsyncClient, name: str = "来源简历") -> dict:
    resp = await client.post("/api/resume-versions", json={"name": name})
    assert resp.status_code == 200, resp.text
    return resp.json()["version"]


async def test_source_relation_survives_resume_deletion(client: AsyncClient):
    """来源简历删除后条目保留、来源标记已删除（工单 03 第 5 条）。"""
    await _create_resume(client, "保留的简历")  # 版本删除要求至少留一份
    resume = await _create_resume(client, "我的投递简历")
    entry = await create_entry(client)

    resp = await client.post(
        f"/api/career-profile/entries/{entry['id']}/sources",
        json={"resume_id": resume["id"], "note": "从这份简历提取"},
    )
    assert resp.status_code == 200, resp.text
    sources = resp.json()["entry"]["sources"]
    assert len(sources) == 1
    assert sources[0]["resume_id"] == resume["id"]
    assert sources[0]["source_name"] == "我的投递简历"
    assert sources[0]["source_status"] == "active"
    assert sources[0]["note"] == "从这份简历提取"

    # 第二份简历删除不影响第一份来源
    other = await _create_resume(client, "另一份简历")
    resp = await client.post(
        f"/api/career-profile/entries/{entry['id']}/sources",
        json={"resume_id": other["id"]},
    )
    assert resp.status_code == 200, resp.text

    resp = await client.delete(f"/api/resume-versions/{other['id']}")
    assert resp.status_code == 200, resp.text

    detail = (await client.get(f"/api/career-profile/entries/{entry['id']}")).json()["entry"]
    assert len(detail["sources"]) == 2
    by_resume = {src["resume_id"]: src for src in detail["sources"]}
    assert by_resume[other["id"]]["source_status"] == "deleted"
    assert by_resume[resume["id"]]["source_status"] == "active"
    # 条目本体不受影响
    assert detail["title"] == WORK_ENTRY["title"]

    # 删除来源简历时来源名称快照仍可展示
    resp = await client.delete(f"/api/resume-versions/{resume['id']}")
    assert resp.status_code == 200, resp.text
    detail = (await client.get(f"/api/career-profile/entries/{entry['id']}")).json()["entry"]
    by_resume = {src["resume_id"]: src for src in detail["sources"]}
    assert by_resume[resume["id"]]["source_status"] == "deleted"
    assert by_resume[resume["id"]]["source_name"] == "我的投递简历"

    # 来源简历不存在时拒绝登记
    resp = await client.post(f"/api/career-profile/entries/{entry['id']}/sources", json={"resume_id": 999999})
    assert resp.status_code == 404, resp.text


async def test_entry_edit_history_view_and_restore(client: AsyncClient):
    """条目修改历史：每次实际写入一条，可查看完整状态并恢复（工单 03 第 6 条）。"""
    entry = await create_entry(client)
    resp = await client.get(f"/api/career-profile/entries/{entry['id']}/history")
    assert resp.status_code == 200, resp.text
    history = resp.json()["history"]
    assert len(history) == 1
    assert history[0]["summary"] == "创建条目"

    # 编辑 → 新历史
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "body": "第二版正文"},
    )
    assert resp.status_code == 200, resp.text
    # 状态变更 → 新历史
    await client.post(f"/api/career-profile/entries/{entry['id']}/status", json={"status": "pending"})

    history = (await client.get(f"/api/career-profile/entries/{entry['id']}/history")).json()["history"]
    assert len(history) == 3
    assert "状态" in history[0]["summary"]
    assert "正文" in history[1]["summary"]

    # 查看单条历史的完整状态
    create_snap = history[-1]
    detail = (await client.get(f"/api/career-profile/entries/{entry['id']}/history/{create_snap['id']}")).json()[
        "entry"
    ]
    assert detail["state"]["body"] == WORK_ENTRY["body"]
    assert detail["state"]["status"] == "draft"

    # 恢复到创建时状态：正文与状态回滚，且恢复本身生成新历史
    resp = await client.post(f"/api/career-profile/entries/{entry['id']}/history/{create_snap['id']}/restore")
    assert resp.status_code == 200, resp.text
    restored = resp.json()["entry"]
    assert restored["body"] == WORK_ENTRY["body"]
    assert restored["status"] == "draft"

    history = (await client.get(f"/api/career-profile/entries/{entry['id']}/history")).json()["history"]
    assert len(history) == 4
    assert "恢复历史状态" in history[0]["summary"]

    # 不存在的历史 / 错配条目 → 404
    resp = await client.get(f"/api/career-profile/entries/{entry['id']}/history/999999")
    assert resp.status_code == 404
    other = await create_entry(client, {"entry_type": "skill", "title": "另一条"})
    resp = await client.post(f"/api/career-profile/entries/{other['id']}/history/{create_snap['id']}/restore")
    assert resp.status_code == 404


async def _seed_reference(entry_id: int, ref_kind: str, ref_id: int | str, label: str) -> None:
    """种入引用关系（登记入口供档案生成等后续工单使用）；断言仍全走 HTTP。"""
    from app.main import SessionFactory, register_career_entry_reference

    async with SessionFactory() as session:
        await register_career_entry_reference(session, entry_id, ref_kind, ref_id, label)
        await session.commit()


async def test_delete_impact_preview_and_delete_marks_references_source_deleted(client: AsyncClient):
    """删除前展示引用它的简历与生成记录；删除后引用成品保留并标记来源已删除（工单 03 第 7 条）。"""
    await _create_resume(client, "保留的简历")
    resume = await _create_resume(client, "引用方简历")
    entry = await create_entry(client)
    await _seed_reference(entry["id"], "resume", resume["id"], "引用方简历")
    await _seed_reference(entry["id"], "generation_record", "task-abc-123", "面试准备记录")

    # 删除影响预览
    resp = await client.get(f"/api/career-profile/entries/{entry['id']}/delete-impact")
    assert resp.status_code == 200, resp.text
    impact = resp.json()
    refs = {(r["ref_kind"], r["ref_id"]): r for r in impact["references"]}
    assert ("resume", str(resume["id"])) in refs
    assert refs[("resume", str(resume["id"]))]["ref_label"] == "引用方简历"
    assert ("generation_record", "task-abc-123") in refs
    assert all(r["ref_status"] == "active" for r in impact["references"])
    assert impact["history_count"] >= 1

    # 删除条目
    resp = await client.delete(f"/api/career-profile/entries/{entry['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["marked_references"] == 2

    # 条目与其历史、来源关系消失
    resp = await client.get(f"/api/career-profile/entries/{entry['id']}")
    assert resp.status_code == 404
    resp = await client.get(f"/api/career-profile/entries/{entry['id']}/history")
    assert resp.status_code == 404

    # 引用成品快照保留并标记来源已删除（通过预览接口无法再查——条目已删，
    # 直接从数据库确认标记，HTTP 侧行为已由 marked_references 断言）
    from app.main import CareerEntryReferenceRow, SessionFactory, select

    async with SessionFactory() as session:
        rows = (
            (
                await session.execute(
                    select(CareerEntryReferenceRow).where(CareerEntryReferenceRow.entry_id == entry["id"])
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        assert all(r.ref_status == "source_deleted" for r in rows)
        assert {r.ref_label for r in rows} == {"引用方简历", "面试准备记录"}


async def test_editing_referenced_entry_marks_references_source_modified(client: AsyncClient):
    """编辑已引用条目标记来源已修改，不自动同步内容（工单 03 第 8 条）。"""
    resume = await _create_resume(client, "引用方简历")
    entry = await create_entry(client)
    await _seed_reference(entry["id"], "resume", resume["id"], "引用方简历")

    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "body": "修订后的正文"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["marked_references"] == 1

    # 引用行状态变为 source_modified
    from app.main import CareerEntryReferenceRow, SessionFactory, select

    async with SessionFactory() as session:
        rows = (
            (
                await session.execute(
                    select(CareerEntryReferenceRow).where(CareerEntryReferenceRow.entry_id == entry["id"])
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].ref_status == "source_modified"

    # 内容未变化的 PUT 不重复标记
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "body": "修订后的正文"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["marked_references"] == 0
    assert resp.json()["changed"] == []

    # 再次编辑仍只标记 active 行（已是 source_modified 不重复计）
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "title": "新标题"},
    )
    assert resp.json()["marked_references"] == 0


async def test_merge_both_deduplicates_shared_sources_without_orphans(client: AsyncClient):
    resume = await _create_resume(client, "共享来源简历")
    target = await create_entry(client, {**WORK_ENTRY, "title": "目标条目"})
    other = await create_entry(client, {**WORK_ENTRY, "title": "待合并条目"})
    for entry_id in (target["id"], other["id"]):
        response = await client.post(
            f"/api/career-profile/entries/{entry_id}/sources",
            json={"resume_id": resume["id"], "note": "同一来源"},
        )
        assert response.status_code == 200, response.text

    response = await client.post(
        f"/api/career-profile/entries/{target['id']}/merge",
        json={"other_id": other["id"], "sources": "both"},
    )
    assert response.status_code == 200, response.text

    from app.main import CareerEntrySourceRow, SessionFactory, select

    async with SessionFactory() as session:
        sources = (await session.execute(select(CareerEntrySourceRow))).scalars().all()
        assert len(sources) == 1
        assert sources[0].entry_id == target["id"]


async def test_verified_entry_batch_tag_change_requires_reconfirmation(client: AsyncClient):
    entry = await create_entry(client, {**WORK_ENTRY, "status": "verified"})

    response = await client.post(
        "/api/career-profile/entries/batch",
        json={"action": "add_tags", "ids": [entry["id"]], "tags": ["重点"]},
    )
    assert response.status_code == 200, response.text

    updated = (await client.get(f"/api/career-profile/entries/{entry['id']}")).json()["entry"]
    assert updated["status"] == "pending"
    assert updated["tags"] == ["后端", "架构", "重点"]


async def test_duplicate_hints_only_and_user_driven_merge(client: AsyncClient):
    """疑似重复只提示；合并由用户逐字段选择内容与来源（工单 03 第 9 条）。"""
    first = await create_entry(client, {**WORK_ENTRY, "title": "高级工程师"})
    # 同类型同标题 → 提示；但条目照常创建，绝不自动合并
    second = await create_entry(client, {**WORK_ENTRY, "title": "高级工程师", "body": "另一段描述"})
    assert second["id"] != first["id"]
    hints = (
        await client.post(
            "/api/career-profile/entries",
            json={**WORK_ENTRY, "title": "高级工程师"},
        )
    ).json()["duplicate_hints"]
    assert any(h["id"] == first["id"] for h in hints)
    assert any(h["id"] == second["id"] for h in hints)

    # 不同类型不同标题不提示
    resp = await client.post(
        "/api/career-profile/entries",
        json={"entry_type": "certificate", "title": "PMP 认证"},
    )
    assert resp.json()["duplicate_hints"] == []

    # 用户选择：正文取 other、标题保留 target；来源 both
    await client.post(
        f"/api/career-profile/entries/{second['id']}/sources",
        json={"resume_id": (await _create_resume(client, "简历A"))["id"]},
    )
    resp = await client.post(
        f"/api/career-profile/entries/{first['id']}/merge",
        json={"other_id": second["id"], "content": {"body": "other"}, "sources": "both"},
    )
    assert resp.status_code == 200, resp.text
    merged = resp.json()["entry"]
    assert merged["id"] == first["id"]
    assert merged["title"] == "高级工程师"  # target 保留
    assert merged["body"] == "另一段描述"  # other 的正文被选中

    # other 已消失，历史并入 target（创建 + 合并 + 之前的状态）
    assert (await client.get(f"/api/career-profile/entries/{second['id']}")).status_code == 404
    history = (await client.get(f"/api/career-profile/entries/{first['id']}/history")).json()["history"]
    assert any("合并条目" in h["summary"] for h in history)

    # 非法保留方拒绝；跨类型合并拒绝
    third = await create_entry(client, {**WORK_ENTRY, "title": "高级工程师"})
    resp = await client.post(
        f"/api/career-profile/entries/{first['id']}/merge",
        json={"other_id": third["id"], "content": {"body": "sideways"}},
    )
    assert resp.status_code == 400
    skill = await create_entry(client, {"entry_type": "skill", "title": "高级工程师"})
    resp = await client.post(f"/api/career-profile/entries/{first['id']}/merge", json={"other_id": skill["id"]})
    assert resp.status_code == 400


async def test_batch_status_tags_delete_with_per_item_impact(client: AsyncClient):
    """批量状态/标签/删除逐项展示影响，不改写正文（工单 03 第 10 条）。"""
    a = await create_entry(client, {**WORK_ENTRY, "title": "批量A"})
    b = await create_entry(client, {**WORK_ENTRY, "title": "批量B"})
    c = await create_entry(client, {"entry_type": "skill", "title": "批量C", "body": "技能正文"})
    await _seed_reference(a["id"], "resume", 1, "引用简历")
    ids = [a["id"], b["id"], c["id"]]

    # 批量状态：逐项 before/after，正文不动
    resp = await client.post(
        "/api/career-profile/entries/batch",
        json={"action": "status", "ids": ids, "status": "pending"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["executed"] is True
    assert len(body["items"]) == 3
    assert all(item["ok"] and item["before"] == "draft" and item["after"] == "pending" for item in body["items"])
    for entry_id in ids:
        entry = (await client.get(f"/api/career-profile/entries/{entry_id}")).json()["entry"]
        assert entry["body"] in (WORK_ENTRY["body"], "技能正文")

    # 批量加标签/减标签
    resp = await client.post(
        "/api/career-profile/entries/batch",
        json={"action": "add_tags", "ids": [a["id"], b["id"]], "tags": ["复用", "核心"]},
    )
    assert resp.status_code == 200, resp.text
    a_entry = (await client.get(f"/api/career-profile/entries/{a['id']}")).json()["entry"]
    assert a_entry["tags"] == ["后端", "架构", "复用", "核心"]
    resp = await client.post(
        "/api/career-profile/entries/batch",
        json={"action": "remove_tags", "ids": [a["id"]], "tags": ["架构"]},
    )
    a_entry = (await client.get(f"/api/career-profile/entries/{a['id']}")).json()["entry"]
    assert a_entry["tags"] == ["后端", "复用", "核心"]

    # 批量删除两段式：先预览逐项影响（不删），再 confirm 执行
    resp = await client.post("/api/career-profile/entries/batch", json={"action": "delete", "ids": ids})
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    assert preview["executed"] is False
    item_a = next(item for item in preview["items"] if item["id"] == a["id"])
    assert item_a["preview"]["active_references"] == 1
    assert item_a["preview"]["history_count"] >= 1
    # 预览段不删除任何数据
    assert (await client.get(f"/api/career-profile/entries/{a['id']}")).status_code == 200

    resp = await client.post(
        "/api/career-profile/entries/batch",
        json={"action": "delete", "ids": ids, "confirm": True},
    )
    assert resp.status_code == 200, resp.text
    executed = resp.json()
    assert executed["executed"] is True
    assert all(item["ok"] for item in executed["items"])
    item_a = next(item for item in executed["items"] if item["id"] == a["id"])
    assert item_a["marked_references"] == 1
    for entry_id in ids:
        assert (await client.get(f"/api/career-profile/entries/{entry_id}")).status_code == 404

    # 引用行保留并标记来源已删除
    from app.main import CareerEntryReferenceRow, SessionFactory, select

    async with SessionFactory() as session:
        rows = (await session.execute(select(CareerEntryReferenceRow))).scalars().all()
        assert len(rows) == 1
        assert rows[0].ref_status == "source_deleted"

    # 不存在的 id 逐项报错；未知动作 400
    resp = await client.post(
        "/api/career-profile/entries/batch",
        json={"action": "status", "ids": [999999], "status": "pending"},
    )
    assert resp.status_code == 200
    assert resp.json()["items"][0]["ok"] is False
    resp = await client.post("/api/career-profile/entries/batch", json={"action": "explode", "ids": [1]})
    assert resp.status_code == 400


async def test_update_optimistic_revision_conflict(client: AsyncClient):
    """并发编辑版本校验：expected_revision 不匹配 409（spec 并发编辑决策）。"""
    entry = await create_entry(client)
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "title": "第一稿", "expected_revision": entry["revision"]},
    )
    assert resp.status_code == 200, resp.text
    # 携带过期版本 → 409
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "title": "冲突稿", "expected_revision": entry["revision"]},
    )
    assert resp.status_code == 409, resp.text
    # 不携带版本 → 正常写入
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "title": "第二稿"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["entry"]["title"] == "第二稿"


async def test_locked_instance_returns_423_for_career_routes(client: AsyncClient):
    """实例锁定后职业档案路由一律 423（工单 03 第 11 条：锁定遵循 V2 规则）。"""
    entry = await create_entry(client)
    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post("/api/instance/lock")
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/career-profile/entries")
    assert resp.status_code == 423, resp.text
    resp = await client.post("/api/career-profile/entries", json=WORK_ENTRY)
    assert resp.status_code == 423, resp.text
    resp = await client.put(
        f"/api/career-profile/entries/{entry['id']}",
        json={"entry_type": "work_experience", "title": "锁定中修改"},
    )
    assert resp.status_code == 423, resp.text
    resp = await client.delete(f"/api/career-profile/entries/{entry['id']}")
    assert resp.status_code == 423, resp.text

    # 解锁后恢复
    resp = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/career-profile/entries")
    assert resp.status_code == 200, resp.text


async def test_clear_all_removes_career_profile_data(client: AsyncClient):
    """清空全部数据级联删除职业档案条目、历史、来源与引用（工单 03 第 11 条）。"""
    entry = await create_entry(client)
    await client.post(f"/api/career-profile/entries/{entry['id']}/status", json={"status": "verified"})
    await _seed_reference(entry["id"], "generation_record", "task-1", "记录")

    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/career-profile/entries")
    assert resp.json()["entries"] == []
    resp = await client.get(f"/api/career-profile/entries/{entry['id']}/history")
    assert resp.status_code == 404

    from app.main import (
        CareerEntryHistoryRow,
        CareerEntryReferenceRow,
        CareerEntryRow,
        CareerEntrySourceRow,
        SessionFactory,
        select,
    )

    async with SessionFactory() as session:
        for model in (CareerEntryRow, CareerEntryHistoryRow, CareerEntrySourceRow, CareerEntryReferenceRow):
            rows = (await session.execute(select(model))).scalars().all()
            assert rows == [], model.__tablename__


async def test_career_content_encrypted_at_database_level(client: AsyncClient):
    """设置实例密码后直连数据库读不到条目正文（工单 03 第 11 条：实例加密）。"""
    import os

    import pymysql
    from sqlalchemy.engine import make_url

    entry = await create_entry(client, {**WORK_ENTRY, "title": "ZQ哨兵_档案标题_7a2f"})
    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200, resp.text

    url = make_url(os.environ["DATABASE_URL"])
    conn = pymysql.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database=url.database,
        charset="utf8mb4",
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT title, body, org, tags FROM career_entries WHERE id = %s", (entry["id"],))
            title, body, org, tags = cur.fetchone()
            for value in (title, body, org, tags):
                assert "ZQ哨兵" not in str(value)
                assert "星河科技" not in str(value)
            cur.execute("SELECT summary, state_json FROM career_entry_history WHERE entry_id = %s", (entry["id"],))
            for row in cur.fetchall():
                for value in row:
                    assert "ZQ哨兵" not in str(value)
    finally:
        conn.close()

    # 应用侧读取正常
    detail = (await client.get(f"/api/career-profile/entries/{entry['id']}")).json()["entry"]
    assert detail["title"] == "ZQ哨兵_档案标题_7a2f"
