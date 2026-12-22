"""工单 07：本地风险检测的后端可观察行为（HTTP 契约）。

切口是 HTTP 契约：
- POST   /api/risk/checks                          用户主动发起的本地检测（不建任务、零外发）
- GET    /api/risk/records                          当前版本记录列表（时间倒序 + 旧内容标记）
- GET    /api/risk/records/{id}                     单条记录（规则版本/结果/处理状态/快照）
- PATCH  /api/risk/records/{id}/findings/{fid}      逐条设置处理状态与备注
- DELETE /api/risk/records/{id}                     单条删除（连同输入快照，不可恢复）
以及：过期结构化内容不能发起新检测、处理状态不代表系统确认、重新检测创建独立
记录不继承状态、输入快照只含结构化内容与未识别内容、版本删除与清空全部数据
级联删除风险记录、检测完全本地（任何外发 HTTP 都让断言失败）。
"""

from __future__ import annotations

import json

from app.risk_rules import RULE_VERSION

RAW_MARKER = "RAW_ONLY_MARKER_XYZ"

RAW_RISK = """## 个人信息

张三｜13800000000｜zhangsan@example.com｜已婚已育｜45岁

## 教育经历

星河大学 计算机科学与技术 2018.09-2022.06

## 工作经历

星河科技｜后端工程师
- 2022.07-2023.06 负责服务开发

银河科技｜后端工程师
- 2024.01-2025.03 负责平台重构

## 自我评价

行业顶级专家，带领团队实现业绩提升150%
"""

# 仅改原文（不重新解析）→ 结构化内容过期，不能发起新检测
RAW_EDITED_SOURCE = RAW_RISK + "\n\n" + RAW_MARKER + "\n"


async def seed_resume(client, raw_text: str = RAW_RISK, version_name: str = "风险检测验收") -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def run_check(client) -> dict:
    resp = await client.post("/api/risk/checks")
    assert resp.status_code == 200, resp.text
    return resp.json()["record"]


async def test_detection_is_explicit_local_and_never_sends_anything(client, monkeypatch):
    """检测完全本地：任何外发 HTTP 都让断言失败；不建 AI 任务。"""
    import urllib.request

    import httpx

    async def boom(self, *args, **kwargs):
        raise AssertionError("风险检测期间不允许任何外发 HTTP 请求")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", boom)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("风险检测期间不允许任何外发 HTTP 请求")),
    )

    await seed_resume(client, version_name="本地检测")
    record = await run_check(client)

    assert record["type"] == "risk_check"
    assert record["rule_version"] == RULE_VERSION
    # 检测输入只有当前有效结构化简历与未识别内容——原始文本不是来源
    assert set(record["input_snapshot"]) == {"sections", "unrecognizedSegments"}
    assert RAW_MARKER not in json.dumps(record, ensure_ascii=False)
    # 结果包含六类中的多类问题与规则版本
    findings = record["results"]["findings"]
    categories = {f["category"] for f in findings}
    assert {"时间断层", "疑似夸大", "敏感信息", "歧视性信息"} <= categories, categories
    assert all(f["rule_version"] == RULE_VERSION for f in findings)
    # 不创建生成任务
    running = await client.get("/api/running-tasks")
    assert running.status_code == 200, running.text
    assert running.json()["tasks"] == []


async def test_stale_structured_content_cannot_start_new_detection(client):
    """过期结构化内容（原文已改、未重新解析）不能创建新的风险记录。"""
    await seed_resume(client, version_name="过期拦截")
    first = await run_check(client)
    assert first["input_stale"] is False

    # 只改原始文本（不重新解析）→ 结构化内容过期
    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW_EDITED_SOURCE})
    assert resp.status_code == 200, resp.text

    resp = await client.post("/api/risk/checks")
    assert resp.status_code == 409, resp.text
    assert "过期" in resp.json()["detail"] or "重新解析" in resp.json()["detail"]

    # 过期后仍可查看旧记录，并被标记为基于旧内容
    detail = await client.get(f"/api/risk/records/{first['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["record"]["input_stale"] is True


async def test_user_finding_states_are_user_decisions_not_system_confirmation(client):
    """逐条设置已核实/计划修改/忽略 + 备注；状态只改处理层，不改写原始结果。"""
    await seed_resume(client, version_name="处理状态")
    record = await run_check(client)
    findings = record["results"]["findings"]
    target = findings[0]
    evidence_before = target["evidence"]
    level_before = target["level"]

    resp = await client.patch(
        f"/api/risk/records/{record['id']}/findings/{target['id']}",
        json={"state": "已核实", "note": "与 HR 确认过时间段"},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["record"]
    merged = next(f for f in updated["results"]["findings"] if f["id"] == target["id"])
    assert merged["state"] == "已核实"
    assert merged["note"] == "与 HR 确认过时间段"
    assert merged["decided_at"]
    # 原始检测结果不被状态改写：证据与等级原样保留
    assert merged["evidence"] == evidence_before
    assert merged["level"] == level_before

    # 第二条用「忽略」，第三条清除状态
    second = findings[1]
    resp = await client.patch(
        f"/api/risk/records/{record['id']}/findings/{second['id']}",
        json={"state": "忽略", "note": None},
    )
    assert resp.status_code == 200, resp.text
    merged2 = next(f for f in resp.json()["record"]["results"]["findings"] if f["id"] == second["id"])
    assert merged2["state"] == "忽略"

    resp = await client.patch(
        f"/api/risk/records/{record['id']}/findings/{target['id']}",
        json={"state": None},
    )
    assert resp.status_code == 200, resp.text
    cleared = next(f for f in resp.json()["record"]["results"]["findings"] if f["id"] == target["id"])
    assert cleared["state"] is None
    assert cleared["decided_at"] is None

    # 非法状态值与不存在的问题 → 422 / 404
    resp = await client.patch(
        f"/api/risk/records/{record['id']}/findings/{second['id']}",
        json={"state": "系统已确认"},
    )
    assert resp.status_code == 422, resp.text
    resp = await client.patch(
        f"/api/risk/records/{record['id']}/findings/f-not-exist",
        json={"state": "已核实"},
    )
    assert resp.status_code == 404, resp.text


async def test_rerun_creates_independent_record_without_inheriting_states(client):
    """重新检测创建新记录：不继承旧状态；旧记录的规则版本与结果原样保留。"""
    await seed_resume(client, version_name="重复检测")
    first = await run_check(client)
    target = first["results"]["findings"][0]
    resp = await client.patch(
        f"/api/risk/records/{first['id']}/findings/{target['id']}",
        json={"state": "计划修改", "note": "下次改"},
    )
    assert resp.status_code == 200, resp.text

    second = await run_check(client)
    assert second["id"] != first["id"]
    assert second["rule_version"] == first["rule_version"] == RULE_VERSION
    assert all(f["state"] is None for f in second["results"]["findings"])
    assert second["finding_states"] == {}

    # 旧记录不受影响：状态还在，规则版本与结果不变
    old = (await client.get(f"/api/risk/records/{first['id']}")).json()["record"]
    merged = next(f for f in old["results"]["findings"] if f["id"] == target["id"])
    assert merged["state"] == "计划修改"
    assert merged["evidence"] == target["evidence"]
    assert old["rule_version"] == RULE_VERSION

    # 列表：当前版本两条记录，新检测在前
    listed = await client.get("/api/risk/records")
    assert listed.status_code == 200, listed.text
    records = listed.json()["records"]
    assert [r["id"] for r in records] == [second["id"], first["id"]]
    assert all(r["type"] == "risk_check" for r in records)


async def test_delete_record_removes_snapshot_and_cascades_with_version_and_clear(client):
    """单删记录连同快照；删除简历版本与清空全部数据按生命周期级联清理。"""
    await seed_resume(client, version_name="删除级联")
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    version_a = next(v for v in versions if v["is_selected"])
    first = await run_check(client)

    # 单独删除：记录与输入快照一并消失
    resp = await client.delete(f"/api/risk/records/{first['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": True}
    assert (await client.get(f"/api/risk/records/{first['id']}")).status_code == 404
    listed = await client.get("/api/risk/records")
    assert listed.json()["records"] == []

    # 版本级联：先在原版本上产生记录，再建第二版本（自动选中），删除原版本
    resp = await client.post("/api/risk/checks")
    assert resp.status_code == 200, resp.text
    owned = resp.json()["record"]
    created_b = await client.post("/api/resume-versions", json={"name": "空白版本 B"})
    assert created_b.status_code == 200, created_b.text
    resp = await client.delete(f"/api/resume-versions/{version_a['id']}")
    assert resp.status_code == 200, resp.text
    assert (await client.get(f"/api/risk/records/{owned['id']}")).status_code == 404

    # 清空全部数据：新版本上产生的记录一并清理
    await seed_resume(client, raw_text=RAW_RISK, version_name="清空后不再需要")
    resp = await client.post("/api/risk/checks")
    assert resp.status_code == 200, resp.text
    to_purge = resp.json()["record"]
    resp = await client.delete("/api/clear-all")
    assert resp.status_code == 200, resp.text
    assert (await client.get(f"/api/risk/records/{to_purge['id']}")).status_code == 404
    listed = await client.get("/api/risk/records")
    assert listed.json()["records"] == []
