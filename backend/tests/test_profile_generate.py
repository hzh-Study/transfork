"""工单 06：从职业档案生成简历 —— HTTP 契约（issue 06 的可观察行为）。

切口是 HTTP 契约：
- 生成预览：仅已核实条目可选、身份字段按字段选择、固定主类型→模块映射、
  条目顺序、未识别内容与手动添加内容；预览只读草稿、不改写职业档案；
- 通用生成：空选拒绝且不落任何数据；新简历保存拼装原始简历文本、结构化
  简历与只读档案生成来源快照，并登记 CareerEntryReferenceRow 引用；
- 定向生成：岗位目标只随新简历成功创建而创建，失败不留任何一边；
- 零模型调用：生成流程绝不外发（断言 httpx 出站即失败）；
- 后续简历编辑只更新来源状态，不反向修改职业档案、不阻止简历功能。
"""

from __future__ import annotations

import json

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient


@pytest_asyncio.fixture
async def client():
    """conftest 的全表夹具足够；本文件不另建夹具，统一走根 client。"""
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in (
            "instance_lock",
            "custom_templates",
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
            "identity_fields",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def create_entry(client: AsyncClient, payload: dict, status: str | None = None) -> dict:
    resp = await client.post("/api/career-profile/entries", json=payload)
    assert resp.status_code == 200, resp.text
    entry = resp.json()["entry"]
    if status and status != "draft":
        resp = await client.post(
            f"/api/career-profile/entries/{entry['id']}/status",
            json={"status": status},
        )
        assert resp.status_code == 200, resp.text
        entry = resp.json()["entry"]
    return entry


async def create_identity(client: AsyncClient, kind: str, value: str, label: str | None = None) -> dict:
    payload: dict = {"kind": kind, "value": value}
    if label is not None:
        payload["label"] = label
    resp = await client.post("/api/identity-fields", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["field"]


WORK_ENTRY = {
    "entry_type": "work_experience",
    "title": "高级工程师",
    "body": "负责服务端开发与架构设计",
    "time_start": "2021-03",
    "time_end": "2024-06",
    "org": "星河科技",
    "tags": ["后端", "架构"],
}


# ---------------------------------------------------------------------------
# 预览：已核实门禁、模块映射、顺序、未识别内容、身份字段、手动添加
# ---------------------------------------------------------------------------


async def test_preview_requires_verified_entries_and_rejects_empty_selection(client: AsyncClient):
    """预览只接受已核实条目；空选与全未确认都拒绝（工单 06 第 1、6 条）。"""
    draft = await create_entry(client, {**WORK_ENTRY, "title": "草稿条目"})
    pending = await create_entry(client, {**WORK_ENTRY, "title": "待确认条目"}, status="pending")
    verified = await create_entry(client, {**WORK_ENTRY, "title": "已核实条目"}, status="verified")

    resp = await client.post("/api/career-profile/generate/preview", json={"entry_ids": []})
    assert resp.status_code == 400, resp.text
    assert "未选择" in resp.json()["detail"]

    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={"entry_ids": [draft["id"], pending["id"]]},
    )
    assert resp.status_code == 400, resp.text
    assert "已核实" in resp.json()["detail"]

    # 未知条目同样拒绝
    resp = await client.post("/api/career-profile/generate/preview", json={"entry_ids": [999999]})
    assert resp.status_code == 400, resp.text

    # 已核实条目可通过
    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={"entry_ids": [verified["id"]]},
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    assert preview["modules"], "预览必须包含至少一个模块"
    assert any(entry.get("entry_id") == verified["id"] for module in preview["modules"] for entry in module["entries"])


async def test_preview_maps_modules_orders_entries_and_collects_unrecognized(client: AsyncClient):
    """主类型→模块固定映射；模块内按 entry_ids 顺序；无模块内容进未识别（工单 06 第 5 条）。"""
    work = await create_entry(client, WORK_ENTRY, status="verified")
    skill = await create_entry(
        client,
        {"entry_type": "skill", "title": "Python", "body": "五年后端经验"},
        status="verified",
    )
    cert = await create_entry(
        client,
        {"entry_type": "certificate", "title": "PMP 认证", "org": "PMI"},
        status="verified",
    )
    award = await create_entry(
        client,
        {"entry_type": "award", "title": "年度之星"},
        status="verified",
    )
    # entry_ids 顺序即模块内顺序：skill 排前
    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={"entry_ids": [skill["id"], work["id"], cert["id"], award["id"]]},
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()

    module_types = [m["type"] for m in preview["modules"]]
    # 有内容的模块才出现，且按标准模块顺序
    assert module_types == ["work_experience", "skills"], module_types
    # 模块内顺序 = entry_ids 顺序（本用例两模块各一条，顺序体现在 mapping/order）
    assert preview["order"]["entries"]["work_experience"] == [work["id"]]
    assert preview["order"]["entries"]["skills"] == [skill["id"]]

    mapping = {m["entry_id"]: m for m in preview["mapping"]}
    assert mapping[work["id"]]["module"] == "work_experience"
    assert mapping[skill["id"]]["module"] == "skills"
    assert mapping[cert["id"]]["module"] is None
    assert mapping[award["id"]]["module"] is None

    # 无法映射的证书/奖项内容进入未识别内容，不丢资料
    unrec = "\n".join(preview["unrecognized"])
    assert "PMP 认证" in unrec
    assert "年度之星" in unrec
    # 未识别内容不得混进任何模块
    assert "PMP 认证" not in json_dumps_modules(preview["modules"])


async def test_preview_module_order_within_module_and_identity_and_manual(client: AsyncClient):
    """模块内条目顺序可指定；身份字段按字段选择；手动添加只进本次草稿（工单 06 第 1、4 条）。"""
    first = await create_entry(client, {**WORK_ENTRY, "title": "第一段经历"}, status="verified")
    second = await create_entry(client, {**WORK_ENTRY, "title": "第二段经历"}, status="verified")
    name_field = await create_identity(client, "name", "张三")
    phone_field = await create_identity(client, "phone", "13800000000")

    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={
            # 逆序选择：第二段在前
            "entry_ids": [second["id"], first["id"]],
            "identity_field_ids": [name_field["id"]],  # 只选姓名，电话不选
            "manual_additions": [
                {"module": "self_evaluation", "text": "十年分布式系统经验"},
                {"module": None, "text": "补充说明：可即时到岗"},
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()

    # 模块内顺序
    work_module = next(m for m in preview["modules"] if m["type"] == "work_experience")
    titles = [e["text"].split("｜")[0] for e in work_module["entries"]]
    assert titles == ["第二段经历", "第一段经历"]
    assert preview["order"]["entries"]["work_experience"] == [second["id"], first["id"]]

    # 身份字段：只出现选中的姓名
    assert [f["field_id"] for f in preview["identity_fields"]] == [name_field["id"]]
    personal = next(m for m in preview["modules"] if m["type"] == "personal_info")
    joined = "\n".join(e["text"] for e in personal["entries"])
    assert "张三" in joined
    assert "13800000000" not in json_dumps_modules(preview["modules"])
    assert all(f["value"] != "13800000000" for f in preview["identity_fields"])

    # 手动添加：带模块进对应模块，无模块进未识别
    eval_module = next(m for m in preview["modules"] if m["type"] == "self_evaluation")
    assert any("十年分布式系统经验" in e["text"] for e in eval_module["entries"])
    assert any("可即时到岗" in seg for seg in preview["unrecognized"])
    assert len(preview["manual_additions"]) == 2

    # 预览是只读草稿：职业档案与身份资料都未被改动
    entries = (await client.get("/api/career-profile/entries")).json()["entries"]
    by_id = {e["id"]: e for e in entries}
    assert by_id[first["id"]]["title"] == "第一段经历"
    fields = (await client.get("/api/identity-fields")).json()["fields"]
    assert {f["id"] for f in fields} == {name_field["id"], phone_field["id"]}


async def test_preview_module_override_redirects_unmapped_content(client: AsyncClient):
    """module_overrides 可把无默认模块的主类型并入指定模块（工单 06 第 1 条）。"""
    cert = await create_entry(
        client,
        {"entry_type": "certificate", "title": "PMP 认证"},
        status="verified",
    )
    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={
            "entry_ids": [cert["id"]],
            "module_overrides": {str(cert["id"]): "skills"},
        },
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    assert [m["type"] for m in preview["modules"]] == ["skills"]
    assert "PMP 认证" in preview["modules"][0]["entries"][0]["text"]
    assert preview["unrecognized"] == []
    assert preview["mapping"][0]["module"] == "skills"

    # 未知目标模块拒绝
    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={"entry_ids": [cert["id"]], "module_overrides": {str(cert["id"]): "hobbies"}},
    )
    assert resp.status_code == 400, resp.text


def json_dumps_modules(modules: list[dict]) -> str:
    import json as _json

    return _json.dumps(modules, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 生成：原始文本 + 结构化 + 来源快照 + 引用登记
# ---------------------------------------------------------------------------


async def test_generate_generic_creates_resume_with_snapshot_and_references(client: AsyncClient):
    """通用生成：新简历保存拼装原文、结构化内容与只读来源快照，并登记引用（工单 06 第 6、7、8 条）。"""
    work = await create_entry(client, WORK_ENTRY, status="verified")
    skill = await create_entry(
        client,
        {"entry_type": "skill", "title": "Python", "body": "五年后端经验"},
        status="verified",
    )
    cert = await create_entry(
        client,
        {"entry_type": "certificate", "title": "PMP 认证"},
        status="verified",
    )
    unselected = await create_entry(
        client,
        {**WORK_ENTRY, "title": "未选中的工作经历", "body": "绝不能出现的正文"},
        status="verified",
    )
    name_field = await create_identity(client, "name", "张三")
    await create_identity(client, "phone", "13800000000")

    resp = await client.post(
        "/api/career-profile/generate",
        json={
            "name": "档案生成简历",
            "entry_ids": [work["id"], skill["id"], cert["id"]],
            "identity_field_ids": [name_field["id"]],
            "manual_additions": [{"module": "self_evaluation", "text": "十年分布式系统经验"}],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    version = body["version"]
    resume = body["resume"]
    source = body["profile_source"]

    # 新简历成为当前选中版本，ADR-0002 版本戳与既有导入流一致
    assert version["is_selected"] is True
    assert version["is_blank"] is False
    assert resume["parseStatus"] == "parsed"
    assert resume["rawRevision"] == 1
    assert resume["structureRevision"] == 1
    assert resume["parsedFromRawRevision"] == 1
    assert resume["isStale"] is False

    # 原始简历文本：拼装内容齐全；未选条目与未选身份字段绝不出现
    raw_text = resume["rawText"]
    assert "高级工程师" in raw_text
    assert "Python" in raw_text
    assert "张三" in raw_text
    assert "十年分布式系统经验" in raw_text
    assert "未选中的工作经历" not in raw_text
    assert "绝不能出现的正文" not in raw_text
    assert "13800000000" not in raw_text

    # 结构化简历：只有有内容的模块；证书进未识别内容
    sections = resume["sections"]
    section_types = [s["type"] for s in sections]
    assert section_types == [
        "personal_info",
        "work_experience",
        "skills",
        "self_evaluation",
    ], section_types
    assert all(s["entries"] for s in sections), "空模块不得创建"
    assert any("PMP 认证" in seg for seg in resume["unrecognizedSegments"])
    work_section = next(s for s in sections if s["type"] == "work_experience")
    assert any("高级工程师" in entry for entry in work_section["entries"])

    # 只读来源快照：条目内容、字段、顺序、来源标识
    assert source["kind"] == "profile_generation"
    source_entry_ids = [e["entry_id"] for e in source["entries"]]
    assert source_entry_ids == [work["id"], skill["id"], cert["id"]]
    work_source = source["entries"][0]
    assert work_source["module"] == "work_experience"
    assert work_source["order"] == 0
    assert work_source["content"]["title"] == "高级工程师"
    assert work_source["content"]["body"] == "负责服务端开发与架构设计"
    assert work_source["content"]["tags"] == ["后端", "架构"]
    assert work_source["content"]["evidence"] == WORK_ENTRY.get("evidence")
    # 无默认模块的证书也记录在快照中（module 为 null，正文进未识别内容）
    assert source["entries"][2]["entry_id"] == cert["id"]
    assert source["entries"][2]["module"] is None
    assert [f["field_id"] for f in source["identity_fields"]] == [name_field["id"]]
    assert source["entry_order"] == {
        "work_experience": [work["id"]],
        "skills": [skill["id"]],
    }
    assert source["source"]["entry_ids"] == [work["id"], skill["id"], cert["id"]]
    assert source["source"]["identity_field_ids"] == [name_field["id"]]
    assert source["job_target"] is None
    assert len(source["manual_additions"]) == 1
    # 未选条目绝不进入快照
    assert unselected["id"] not in source["source"]["entry_ids"]
    assert all(e["entry_id"] != unselected["id"] for e in source["entries"])
    assert "未选中的工作经历" not in json.dumps(source, ensure_ascii=False)

    # 引用登记：03 的 CareerEntryReferenceRow，供删除影响/来源修改标记使用
    from app.main import CareerEntryReferenceRow, SessionFactory, select

    async with SessionFactory() as session:
        refs = (
            (
                await session.execute(
                    select(CareerEntryReferenceRow).where(
                        CareerEntryReferenceRow.ref_kind == "resume",
                        CareerEntryReferenceRow.ref_id == str(version["id"]),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert {r.entry_id for r in refs} == {work["id"], skill["id"], cert["id"]}
    assert all(r.ref_status == "active" for r in refs)
    assert all(r.ref_label == "档案生成简历" for r in refs)

    # 通用生成不绑定岗位目标；版本列表可读回快照
    targets = (await client.get(f"/api/resume-versions/{version['id']}/job-targets")).json()["targets"]
    assert targets == []
    listed = (await client.get("/api/resume-versions")).json()["versions"]
    mine = next(v for v in listed if v["id"] == version["id"])
    assert mine["profile_source"]["kind"] == "profile_generation"


async def test_generate_empty_selection_rejected_without_side_effects(client: AsyncClient):
    """没有职业条目/空选不创建职业简历，也不留任何数据（工单 06 第 6 条）。"""
    await create_entry(client, WORK_ENTRY, status="verified")  # 档案里有条目但一个都不选

    resp = await client.post(
        "/api/career-profile/generate",
        json={"name": "空选简历", "entry_ids": []},
    )
    assert resp.status_code == 400, resp.text
    assert "未选择" in resp.json()["detail"]

    # 全未确认同样拒绝
    draft = await create_entry(client, {**WORK_ENTRY, "title": "草稿"})
    resp = await client.post(
        "/api/career-profile/generate",
        json={"name": "未确认简历", "entry_ids": [draft["id"]]},
    )
    assert resp.status_code == 400, resp.text

    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert versions == []
    from app.main import CareerEntryReferenceRow, SessionFactory, select

    async with SessionFactory() as session:
        refs = (await session.execute(select(CareerEntryReferenceRow))).scalars().all()
    assert refs == []


# ---------------------------------------------------------------------------
# 定向生成：岗位目标只随新简历成功创建；失败不留任何一边
# ---------------------------------------------------------------------------


async def test_generate_targeted_creates_job_target_with_resume(client: AsyncClient):
    """定向生成成功：新简历与岗位目标同时存在，目标归属该版本（工单 06 第 2、3 条）。"""
    work = await create_entry(client, WORK_ENTRY, status="verified")
    resp = await client.post(
        "/api/career-profile/generate",
        json={
            "name": "定向简历",
            "entry_ids": [work["id"]],
            "job_target": {
                "position_name": "后端工程师",
                "jd": "负责服务端开发\n要求熟悉 Python",
                "company": "星河科技",
            },
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    version = body["version"]
    target = body["job_target"]
    assert target is not None
    assert target["resume_id"] == version["id"]
    assert target["position_name"] == "后端工程师"
    assert target["company"] == "星河科技"
    assert "负责服务端开发" in target["jd"]
    # 快照记录岗位目标
    assert body["profile_source"]["job_target"]["position_name"] == "后端工程师"

    targets = (await client.get(f"/api/resume-versions/{version['id']}/job-targets")).json()["targets"]
    assert len(targets) == 1
    assert targets[0]["id"] == target["id"]

    # 预览阶段的定向回显不落库
    versions_before = len((await client.get("/api/resume-versions")).json()["versions"])
    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={
            "entry_ids": [work["id"]],
            "job_target": {"position_name": "前端工程师", "jd": "前端岗位"},
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["job_target"]["position_name"] == "前端工程师"
    versions_after = (await client.get("/api/resume-versions")).json()["versions"]
    assert len(versions_after) == versions_before
    all_targets = [
        t
        for v in versions_after
        for t in (await client.get(f"/api/resume-versions/{v['id']}/job-targets")).json()["targets"]
    ]
    assert all(t["position_name"] != "前端工程师" for t in all_targets)


async def test_generate_targeted_failure_leaves_neither_resume_nor_job_target(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    """失败不留新简历也不留岗位目标：校验失败与事务中断都原子回滚（工单 06 第 3 条）。"""
    work = await create_entry(client, WORK_ENTRY, status="verified")

    # 1) JD 为空：校验失败，什么都不存在
    resp = await client.post(
        "/api/career-profile/generate",
        json={
            "name": "坏目标简历",
            "entry_ids": [work["id"]],
            "job_target": {"position_name": "后端", "jd": "   "},
        },
    )
    assert resp.status_code == 422, resp.text
    assert (await client.get("/api/resume-versions")).json()["versions"] == []

    # 2) 岗位目标已写入后、提交前注入故障：整体回滚，简历与目标都不留下
    import app.main as main_mod

    async def boom(*args, **kwargs):
        raise RuntimeError("注入的引用登记失败")

    monkeypatch.setattr(main_mod, "register_career_entry_reference", boom)
    with pytest.raises(RuntimeError, match="注入的引用登记失败"):
        await client.post(
            "/api/career-profile/generate",
            json={
                "name": "中断简历",
                "entry_ids": [work["id"]],
                "job_target": {"position_name": "后端", "jd": "岗位描述正文"},
            },
        )
    monkeypatch.undo()

    assert (await client.get("/api/resume-versions")).json()["versions"] == []
    from app.main import CareerEntryReferenceRow, JobTargetRow, SessionFactory, select

    async with SessionFactory() as session:
        assert (await session.execute(select(JobTargetRow))).scalars().all() == []
        assert (await session.execute(select(CareerEntryReferenceRow))).scalars().all() == []


# ---------------------------------------------------------------------------
# 确定性：生成流程零模型调用、零外发
# ---------------------------------------------------------------------------


async def test_generate_and_preview_never_call_external_services(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    """生成流程是确定性拼装：预览与生成都不得外发、不创建生成任务（工单 06 第 10 条）。"""
    import httpx

    work = await create_entry(client, WORK_ENTRY, status="verified")

    original_send = httpx.AsyncClient.send

    async def guarded_send(self, request, *args, **kwargs):
        # 测试客户端走 ASGITransport（本地），其余出站一律视为违规外发
        if not isinstance(self._transport, ASGITransport):
            raise AssertionError(f"生成流程禁止外发：{request.url}")
        return await original_send(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", guarded_send)

    resp = await client.post(
        "/api/career-profile/generate/preview",
        json={"entry_ids": [work["id"]]},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/career-profile/generate",
        json={"name": "本地生成简历", "entry_ids": [work["id"]]},
    )
    assert resp.status_code == 200, resp.text

    # 没有创建任何生成任务（模型任务族的可观察痕迹）
    from app.main import GenerationTaskRow, SessionFactory, select

    async with SessionFactory() as session:
        tasks = (await session.execute(select(GenerationTaskRow))).scalars().all()
    assert tasks == []


# ---------------------------------------------------------------------------
# 后续简历编辑：来源状态更新、不回写档案、不阻止简历功能（工单 06 第 8、9 条）
# ---------------------------------------------------------------------------


async def _current_resume(client: AsyncClient) -> dict:
    resp = await client.get("/api/resume/current")
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def _save_sections(client: AsyncClient, sections: list[dict], resume: dict) -> dict:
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


async def _profile_source(client: AsyncClient, version_id: int) -> dict:
    listed = (await client.get("/api/resume-versions")).json()["versions"]
    version = next(v for v in listed if v["id"] == version_id)
    return version["profile_source"]


async def test_resume_edits_update_source_status_without_write_back(client: AsyncClient):
    """改写/拆分/合并/删除更新来源状态；快照只读、职业档案不被回写（工单 06 第 8、9 条）。"""
    entry_a = await create_entry(
        client,
        {**WORK_ENTRY, "title": "第一段经历", "body": "第一段正文"},
        status="verified",
    )
    entry_b = await create_entry(
        client,
        {**WORK_ENTRY, "title": "第二段经历", "body": "第二段正文"},
        status="verified",
    )
    resp = await client.post(
        "/api/career-profile/generate",
        json={"name": "来源状态简历", "entry_ids": [entry_a["id"], entry_b["id"]]},
    )
    assert resp.status_code == 200, resp.text
    version_id = resp.json()["version"]["id"]
    resume = resp.json()["resume"]

    def statuses(source: dict) -> dict[int, str]:
        return {e["entry_id"]: e["status"] for e in source["entries"]}

    # 初始：全部 active，没有快照之外的内容
    source = await _profile_source(client, version_id)
    assert statuses(source) == {entry_a["id"]: "active", entry_b["id"]: "active"}
    assert source["content_outside_snapshot"] is False

    def section(type_: str, sections: list[dict]) -> dict:
        return next(s for s in sections if s["type"] == type_)

    # 1) 改写 A：状态变 modified，B 仍 active
    sections = resume["sections"]
    work = section("work_experience", sections)
    original_a_text = work["entries"][0]
    original_b_text = work["entries"][1]
    work["entries"] = ["改写后的第一段正文", original_b_text]
    resume = await _save_sections(client, sections, resume)
    source = await _profile_source(client, version_id)
    assert statuses(source)[entry_a["id"]] == "modified"
    assert statuses(source)[entry_b["id"]] == "active"
    assert source["content_outside_snapshot"] is True

    # 2) 拆分 B：B 的行分散到两个条目 → split
    sections = resume["sections"]
    work = section("work_experience", sections)
    b_lines = original_b_text.split("\n")
    work["entries"] = [work["entries"][0], b_lines[0], "\n".join(b_lines[1:])]
    resume = await _save_sections(client, sections, resume)
    source = await _profile_source(client, version_id)
    assert statuses(source)[entry_b["id"]] == "split"

    # 3) 合并 A+B 到一个条目 → 两者都 merged
    sections = resume["sections"]
    work = section("work_experience", sections)
    work["entries"] = [original_a_text + "\n" + original_b_text]
    resume = await _save_sections(client, sections, resume)
    source = await _profile_source(client, version_id)
    assert statuses(source)[entry_a["id"]] == "merged"
    assert statuses(source)[entry_b["id"]] == "merged"

    # 4) 删除模块全部条目 → deleted
    sections = resume["sections"]
    section("work_experience", sections)["entries"] = []
    resume = await _save_sections(client, sections, resume)
    source = await _profile_source(client, version_id)
    assert statuses(source) == {entry_a["id"]: "deleted", entry_b["id"]: "deleted"}

    # 快照本身始终是创建时原样（只读）：内容字段不被简历编辑改写
    assert source["entries"][0]["content"]["body"] == "第一段正文"
    assert source["entries"][0]["text"] == original_a_text
    assert source["kind"] == "profile_generation"

    # 职业档案不被反向修改
    detail = (await client.get(f"/api/career-profile/entries/{entry_a['id']}")).json()["entry"]
    assert detail["body"] == "第一段正文"
    assert detail["status"] == "verified"


async def test_manual_content_after_generation_flagged_outside_snapshot(client: AsyncClient):
    """生成后手动新增内容被标记为快照之外，既有条目状态不受影响（工单 06 第 9 条）。"""
    entry = await create_entry(client, WORK_ENTRY, status="verified")
    resp = await client.post(
        "/api/career-profile/generate",
        json={"name": "手动补充简历", "entry_ids": [entry["id"]]},
    )
    assert resp.status_code == 200, resp.text
    version_id = resp.json()["version"]["id"]
    resume = resp.json()["resume"]

    sections = resume["sections"]
    work = next(s for s in sections if s["type"] == "work_experience")
    work["entries"].append("手动新增的一段经历")
    resume = await _save_sections(client, sections, resume)

    source = await _profile_source(client, version_id)
    assert source["entries"][0]["status"] == "active"
    assert source["content_outside_snapshot"] is True


async def test_source_status_change_does_not_block_resume_features(client: AsyncClient):
    """来源状态变化后，编辑、AI、诊断、ATS、复制、导出全部可用（工单 06 第 9 条）。"""
    entry = await create_entry(client, WORK_ENTRY, status="verified")
    resp = await client.post(
        "/api/career-profile/generate",
        json={"name": "功能可用简历", "entry_ids": [entry["id"]]},
    )
    assert resp.status_code == 200, resp.text
    version_id = resp.json()["version"]["id"]
    resume = resp.json()["resume"]

    # 改写一次，让来源状态离开 active
    sections = resume["sections"]
    section = next(s for s in sections if s["type"] == "work_experience")
    section["entries"] = ["改写后的正文"]
    resume = await _save_sections(client, sections, resume)
    source = await _profile_source(client, version_id)
    assert source["entries"][0]["status"] == "modified"

    # 模型配置（本地预览/建任务不外发；连通性确认走既有语义）
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "来源状态回归配置",
            "base_url": "http://127.0.0.1:9099/v1",
            "model_name": "m",
            "api_key": "sk-test",
        },
    )
    assert resp.status_code == 200, resp.text
    config_id = resp.json()["config"]["id"]
    resp = await client.post(f"/api/model-configs/{config_id}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config_id}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text

    # AI：润色预览 + 任务创建
    resp = await client.post(
        "/api/resume-polish-preview",
        json={"raw_revision": resume["rawRevision"], "config_id": config_id},
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/resume-polish-tasks",
        json={"raw_revision": resume["rawRevision"], "config_id": config_id},
    )
    assert resp.status_code == 200, resp.text

    # 诊断：预览 + 任务创建
    resp = await client.post(
        "/api/diagnosis-preview",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config_id,
        },
    )
    assert resp.status_code == 200, resp.text
    resp = await client.post(
        "/api/diagnosis-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
            "config_id": config_id,
        },
    )
    assert resp.status_code == 200, resp.text

    # ATS 本地检测
    resp = await client.post("/api/ats/checks", json={"source": "text_only"})
    assert resp.status_code == 200, resp.text

    # 导出
    resp = await client.post(
        "/api/exports/resume-document",
        json={"format": "pdf", "source": "current_resume"},
    )
    assert resp.status_code == 200, resp.text
    assert len(resp.content) > 0

    # 复制
    resp = await client.post(f"/api/resume-versions/{version_id}/duplicate")
    assert resp.status_code == 200, resp.text

    # 全程来源状态仍是 modified（功能可用不改写状态）
    source = await _profile_source(client, version_id)
    assert source["entries"][0]["status"] == "modified"
