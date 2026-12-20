"""工单 04：确认 AI 优化建议（逐条确认）的后端可观察行为。

切口是 HTTP 契约：
- GET  /api/suggestions/pending        当前选中版本的待确认建议面（含绑定与冲突）
- POST /api/suggestions/apply          逐条接受/拒绝/编辑、合并与批量的统一写入口
以及：建议派生自不可变的优化记录、处理状态独立保存、冲突阻断、
一次批量写入恰好生成一条修改历史（record_edit_history 接缝只调用一次）。
"""

from __future__ import annotations

import asyncio
import time

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from mock_openai_server import MockOpenAIServer

RAW_RESUME = """## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python、FastAPI
"""

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}


@pytest.fixture
def mock_openai():
    server = MockOpenAIServer()
    yield server
    server.close()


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
            "resume_edit_history",
            "job_targets",
            "resume_source_files",
        ):
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def seed_resume(client: AsyncClient, raw_text: str = RAW_RESUME, version_name: str = "建议确认验收") -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": raw_text, "version_name": version_name})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client: AsyncClient, base_url: str) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={"name": "工单04配置", "base_url": base_url, "model_name": "review-model", "api_key": "sk-review"},
    )
    assert resp.status_code == 200, resp.text
    config = resp.json()["config"]
    resp = await client.post(f"/api/model-configs/{config['id']}/select")
    assert resp.status_code == 200, resp.text
    resp = await client.post(f"/api/model-configs/{config['id']}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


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


async def run_entry_optimization(
    client: AsyncClient,
    resume: dict,
    config: dict,
    *,
    section_type: str = "work_experience",
    entry_index: int = 0,
    entry_text: str = "星河科技｜工程师\n- 负责服务开发",
) -> dict:
    """发起并完成一次单条优化，返回成功记录（output 为 mock 固定内容）。"""
    created = await client.post(
        "/api/optimization-tasks",
        json={
            "raw_revision": resume["rawRevision"],
            "section_type": section_type,
            "entry_index": entry_index,
            "entry_text": entry_text,
            "config_id": config["id"],
        },
    )
    assert created.status_code == 200, created.text
    task_id = created.json()["task_id"]
    start = await client.post(f"/api/optimization-tasks/{task_id}/start")
    assert start.status_code == 200, start.text
    body = await wait_terminal(client, f"/api/optimization-tasks/{task_id}")
    assert body["status"] == "succeeded", body
    return body["record"]


async def run_full_polish(client: AsyncClient, resume: dict, config: dict) -> dict:
    created = await client.post(
        "/api/resume-polish-tasks",
        json={"raw_revision": resume["rawRevision"], "config_id": config["id"]},
    )
    assert created.status_code == 200, created.text
    task_id = created.json()["task_id"]
    start = await client.post(f"/api/optimization-tasks/{task_id}/start")
    assert start.status_code == 200, start.text
    body = await wait_terminal(client, f"/api/optimization-tasks/{task_id}")
    assert body["status"] == "succeeded", body
    return body["record"]


async def get_pending(client: AsyncClient) -> dict:
    resp = await client.get("/api/suggestions/pending")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def apply_actions(client: AsyncClient, actions: list[dict]):
    return await client.post("/api/suggestions/apply", json={"actions": actions})


async def list_history(client: AsyncClient) -> list[dict]:
    resp = await client.get("/api/resume/current/history")
    assert resp.status_code == 200, resp.text
    return resp.json()["history"]


# ---------------------------------------------------------------------------
# 1. 建议派生与绑定：单条优化记录 → 一条绑定版本/结构/条目的建议
# ---------------------------------------------------------------------------


async def test_entry_record_yields_bound_suggestion(client, mock_openai):
    """工单 04 第 1 条：建议显示原文与建议文本，绑定创建时版本、结构与条目。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)
    assert record is not None

    pending = await get_pending(client)
    suggestions = pending["suggestions"]
    assert len(suggestions) == 1, suggestions
    suggestion = suggestions[0]
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert suggestion["record_id"] == record["id"]
    assert suggestion["section_type"] == "work_experience"
    assert suggestion["entry_index"] == 0
    assert suggestion["original_text"] == "星河科技｜工程师\n• 负责服务开发"
    assert suggestion["proposed_text"]  # 建议文本非空
    assert suggestion["state"] == "pending"
    assert suggestion["resume_id"] == versions[0]["id"]
    assert suggestion["structure_revision"] == resume["structureRevision"]
    assert suggestion["conflict"]["blocked"] is False
    assert suggestion["section_title"]


# ---------------------------------------------------------------------------
# 2. 全文润色建议派生：按条目对齐、未识别内容非写回目标、结果不可变
# ---------------------------------------------------------------------------

RAW_WITH_UNRECOGNIZED = """张三的个人简历

## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜工程师
- 负责服务开发

## 技能清单

Python、FastAPI
"""

POLISH_OUTPUT_TWO_CHANGES = """张三的个人简历

## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜资深工程师
- 负责服务开发

## 技能清单

Python、FastAPI、Docker
"""


async def run_polish_with_output(client, resume, config, monkeypatch, output: str) -> dict:
    import mock_openai_server

    monkeypatch.setattr(mock_openai_server, "OPTIMIZATION_OK_CONTENT", output)
    return await run_full_polish(client, resume, config)


async def test_polish_yields_entry_suggestions_not_unrecognized(client, mock_openai, monkeypatch):
    """工单 04 第 1/7 条：润色建议按已识别条目派生；未识别内容不成为写回单元。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, RAW_WITH_UNRECOGNIZED)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_polish_with_output(client, resume, config, monkeypatch, POLISH_OUTPUT_TWO_CHANGES)

    pending = await get_pending(client)
    suggestions = pending["suggestions"]
    assert len(suggestions) == 2, [(s["section_type"], s["entry_index"]) for s in suggestions]
    units = {(s["section_type"], s["entry_index"]) for s in suggestions}
    assert units == {("work_experience", 0), ("skills", 0)}
    work = next(s for s in suggestions if s["section_type"] == "work_experience")
    assert work["original_text"] == "星河科技｜工程师\n• 负责服务开发"
    assert work["proposed_text"] == "星河科技｜资深工程师\n• 负责服务开发"
    # 未识别内容（“张三的个人简历”）不在建议列表中
    assert all("张三的个人简历" not in s["original_text"] for s in suggestions)

    # 记录原始内容不可变
    detail = (await client.get(f"/api/optimization-records/{record['id']}")).json()["record"]
    assert detail["output"] == POLISH_OUTPUT_TWO_CHANGES


async def test_polish_output_missing_unrecognized_not_required(client, mock_openai, monkeypatch):
    """未识别内容被模型输出省略时也不产生写回建议（记录结果原样保留）。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, RAW_WITH_UNRECOGNIZED)
    config = await seed_config(client, mock_openai.base_url)
    output_without = POLISH_OUTPUT_TWO_CHANGES.replace("张三的个人简历\n\n", "")
    await run_polish_with_output(client, resume, config, monkeypatch, output_without)

    pending = await get_pending(client)
    # 仍只针对有差异的已识别条目；未识别内容缺失不形成“删除未识别内容”的建议
    assert all(s["section_type"] != "unrecognized" for s in pending["suggestions"])
    assert {s["section_type"] for s in pending["suggestions"]} <= {
        "personal_info",
        "education",
        "work_experience",
        "project_experience",
        "skills",
        "self_evaluation",
    }


# ---------------------------------------------------------------------------
# 3. 逐条接受 / 拒绝 / 编辑
# ---------------------------------------------------------------------------


async def test_accept_writes_entry_and_single_history(client, mock_openai):
    """工单 04 第 2 条：接受写入当前版本，生成一条修改历史，状态独立保存。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)
    history_before = await list_history(client)

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["wrote"] is True
    assert body["states"][record["id"]]["work_experience#0"] == "accepted"

    updated = (await client.get("/api/resume/current")).json()["resume"]
    work = next(s for s in updated["sections"] if s["type"] == "work_experience")
    from mock_openai_server import OPTIMIZATION_OK_CONTENT

    assert work["entries"][0] == OPTIMIZATION_OK_CONTENT
    assert updated["structureRevision"] == resume["structureRevision"] + 1

    history_after = await list_history(client)
    assert len(history_after) == len(history_before) + 1
    assert "建议" in history_after[0]["summary"]
    assert history_after[0]["structure_revision"] == updated["structureRevision"]

    # 处理状态保存在记录上；原始建议与结果不可变
    detail = (await client.get(f"/api/optimization-records/{record['id']}")).json()["record"]
    assert detail["suggestion_states"]["work_experience#0"]["state"] == "accepted"
    assert detail["output"]  # 原始结果仍在
    assert detail["input_snapshot"]["entry_text"] == "星河科技｜工程师\n• 负责服务开发"


async def test_reject_only_flips_state(client, mock_openai):
    """工单 04 第 4/5 条：全部拒绝/单条拒绝只改状态，不写简历也不留历史。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)
    history_before = await list_history(client)

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "reject"}]
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["wrote"] is False
    assert "resume" not in body
    assert body["states"][record["id"]]["work_experience#0"] == "rejected"

    after = (await client.get("/api/resume/current")).json()["resume"]
    assert after["structureRevision"] == resume["structureRevision"]
    assert len(await list_history(client)) == len(history_before)


async def test_edit_action_writes_custom_text(client, mock_openai):
    """工单 04 第 2 条：编辑后的确认内容才写入，状态记为 edited。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)

    resp = await apply_actions(
        client,
        [
            {
                "record_id": record["id"],
                "suggestion_id": "work_experience#0",
                "action": "edit",
                "text": "星河科技｜工程师（用户修订版）\n• 负责服务开发与线上保障",
            }
        ],
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["states"][record["id"]]["work_experience#0"] == "edited"

    after = (await client.get("/api/resume/current")).json()["resume"]
    work = next(s for s in after["sections"] if s["type"] == "work_experience")
    assert work["entries"][0] == "星河科技｜工程师（用户修订版）\n• 负责服务开发与线上保障"


# ---------------------------------------------------------------------------
# 4. 批量：全部接受一次写入一条历史；全部拒绝不写入
# ---------------------------------------------------------------------------


async def test_batch_accept_writes_once_one_history(client, mock_openai, monkeypatch):
    """工单 04 第 4 条：“全部接受”一次批量写入只生成一条修改历史。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, RAW_WITH_UNRECOGNIZED)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_polish_with_output(client, resume, config, monkeypatch, POLISH_OUTPUT_TWO_CHANGES)
    history_before = await list_history(client)
    pending = await get_pending(client)
    assert len(pending["suggestions"]) == 2

    actions = [
        {"record_id": record["id"], "suggestion_id": s["id"], "action": "accept"}
        for s in pending["suggestions"]
    ]
    resp = await apply_actions(client, actions)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["wrote"] is True

    history_after = await list_history(client)
    assert len(history_after) == len(history_before) + 1, "一次批量写入必须恰好一条修改历史"

    after = (await client.get("/api/resume/current")).json()["resume"]
    work = next(s for s in after["sections"] if s["type"] == "work_experience")
    skills = next(s for s in after["sections"] if s["type"] == "skills")
    assert work["entries"][0] == "星河科技｜资深工程师\n• 负责服务开发"
    assert skills["entries"][0] == "Python、FastAPI、Docker"
    # 未识别内容原样保留
    assert after["unrecognizedSegments"] == ["张三的个人简历"]


async def test_batch_reject_flips_states_without_write(client, mock_openai, monkeypatch):
    """工单 04 第 4 条：“全部拒绝”只翻状态，不改简历或修改历史。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, RAW_WITH_UNRECOGNIZED)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_polish_with_output(client, resume, config, monkeypatch, POLISH_OUTPUT_TWO_CHANGES)
    history_before = await list_history(client)
    pending = await get_pending(client)

    actions = [
        {"record_id": record["id"], "suggestion_id": s["id"], "action": "reject"}
        for s in pending["suggestions"]
    ]
    resp = await apply_actions(client, actions)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["wrote"] is False

    after = (await client.get("/api/resume/current")).json()["resume"]
    assert after["structureRevision"] == resume["structureRevision"]
    assert len(await list_history(client)) == len(history_before)
    for state in body["states"][record["id"]].values():
        assert state == "rejected"


async def test_sequential_accepts_from_same_record(client, mock_openai, monkeypatch):
    """同一记录的多条建议可逐条接受：本记录写入后的结构版本不阻断自身后续接受。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client, RAW_WITH_UNRECOGNIZED)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_polish_with_output(client, resume, config, monkeypatch, POLISH_OUTPUT_TWO_CHANGES)
    pending = await get_pending(client)
    first, second = pending["suggestions"][0], pending["suggestions"][1]

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": first["id"], "action": "accept"}]
    )
    assert resp.status_code == 200, resp.text

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": second["id"], "action": "accept"}]
    )
    assert resp.status_code == 200, resp.text

    after = (await client.get("/api/resume/current")).json()["resume"]
    work = next(s for s in after["sections"] if s["type"] == "work_experience")
    skills = next(s for s in after["sections"] if s["type"] == "skills")
    assert work["entries"][0] == "星河科技｜资深工程师\n• 负责服务开发"
    assert skills["entries"][0] == "Python、FastAPI、Docker"
    assert after["structureRevision"] == resume["structureRevision"] + 2


# ---------------------------------------------------------------------------
# 5. 冲突阻断：条目被编辑/删除、重解析、回退、版本不匹配、结构过期
# ---------------------------------------------------------------------------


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


async def test_conflict_after_entry_edit_blocks_accept(client, mock_openai):
    """工单 04 第 6 条：条目在生成后被编辑 → 建议不能覆盖新内容，状态保持未完成。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)

    edited = await edit_section(client, resume, "work_experience", ["星河科技｜工程师（已手动编辑）\n• 负责别的事"])
    # 手动编辑本身生成一条历史；被阻止的接受不得再新增
    history_before = await list_history(client)

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert resp.status_code == 409, resp.text
    assert "结构已变化" in resp.json()["detail"]

    after = (await client.get("/api/resume/current")).json()["resume"]
    work = next(s for s in after["sections"] if s["type"] == "work_experience")
    assert work["entries"][0] == edited["sections"][0]["entries"][0] or "已手动编辑" in work["entries"][0]
    assert len(await list_history(client)) == len(history_before)

    detail = (await client.get(f"/api/optimization-records/{record['id']}")).json()["record"]
    assert detail["suggestion_states"].get("work_experience#0", {}).get("state") in (None, "pending")

    pending = await get_pending(client)
    assert pending["suggestions"][0]["conflict"]["blocked"] is True
    assert pending["suggestions"][0]["conflict"]["reason"]


async def test_conflict_after_entry_delete_blocks_accept(client, mock_openai):
    """工单 04 第 6 条：条目被删除 → 不能接受写入。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)

    await edit_section(client, resume, "work_experience", [])

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert resp.status_code == 409, resp.text


async def test_conflict_after_reparse_blocks_accept(client, mock_openai):
    """工单 04 第 6 条：确认重解析替换结构化内容 → 旧建议不能覆盖新内容。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)

    new_raw = RAW_RESUME.replace("星河科技｜工程师", "星河科技｜技术专家")
    replace = await client.put(
        "/api/resume/current/replace",
        json={
            "raw_text": new_raw,
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
        },
    )
    assert replace.status_code == 200, replace.text

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert resp.status_code == 409, resp.text
    assert "结构已变化" in resp.json()["detail"]


async def test_conflict_after_history_restore_blocks_accept(client, mock_openai):
    """工单 04 第 6 条：回退修改历史后，旧建议不能覆盖恢复后的内容。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)
    baseline = (await list_history(client))[0]

    accepted = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert accepted.status_code == 200, accepted.text
    current = (await client.get("/api/resume/current")).json()["resume"]

    restore = await client.post(
        f"/api/resume/current/history/{baseline['id']}/restore",
        json={"raw_revision": current["rawRevision"], "structure_revision": current["structureRevision"]},
    )
    assert restore.status_code == 200, restore.text

    # 已处理的建议不能再处理；结构也已因回退变化
    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert resp.status_code == 409, resp.text


async def test_conflict_version_mismatch_blocks_accept(client, mock_openai):
    """工单 04 第 6 条：简历版本不匹配时阻止写入。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)

    created = await client.post("/api/resume-versions", json={"name": "另一版本"})
    assert created.status_code == 200, created.text

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert resp.status_code == 409, resp.text
    assert "其他简历版本" in resp.json()["detail"]


async def test_conflict_stale_structure_blocks_accept(client, mock_openai):
    """工单 04 第 6 条：原始文本已修改（结构过期）时阻止接受并提示重新解析。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)

    source = await client.put("/api/resume/current/source", json={"raw_text": RAW_RESUME + "\n新行"})
    assert source.status_code == 200, source.text

    resp = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert resp.status_code == 409, resp.text
    assert "重新解析" in resp.json()["detail"]


async def test_apply_requires_pending_state(client, mock_openai):
    """已处理的建议不能重复处理（状态独立且不可被二次覆盖）。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record = await run_entry_optimization(client, resume, config)

    first = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "reject"}]
    )
    assert first.status_code == 200, first.text
    second = await apply_actions(
        client, [{"record_id": record["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert second.status_code == 409, second.text
    assert "已处理" in second.json()["detail"]


# ---------------------------------------------------------------------------
# 6. 同条目合并：多条建议合成一次最终编辑，不跨条目/模块
# ---------------------------------------------------------------------------


async def run_entry_optimization_with_output(client, resume, config, monkeypatch, output: str) -> dict:
    import mock_openai_server

    monkeypatch.setattr(mock_openai_server, "OPTIMIZATION_OK_CONTENT", output)
    return await run_entry_optimization(client, resume, config)


async def test_same_entry_pending_forces_merge_then_single_write(client, mock_openai, monkeypatch):
    """工单 04 第 3 条：同一条目多条建议必须合并为一次最终编辑，一次写入一条历史。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record_a = await run_entry_optimization_with_output(
        client, resume, config, monkeypatch, "建议文本 A：负责服务开发与稳定性建设"
    )
    record_b = await run_entry_optimization_with_output(
        client, resume, config, monkeypatch, "建议文本 B：主导服务架构与容量规划"
    )
    history_before = await list_history(client)

    # 单独接受其中一条被阻止：同条目还有其他待处理建议
    alone = await apply_actions(
        client, [{"record_id": record_a["id"], "suggestion_id": "work_experience#0", "action": "accept"}]
    )
    assert alone.status_code == 409, alone.text
    assert "合并" in alone.json()["detail"]

    # 合并：两条建议携带同一最终文本 → 一次写入，两个记录状态各自保存
    final_text = "星河科技｜工程师\n• 负责服务开发与架构设计"
    merged = await apply_actions(
        client,
        [
            {"record_id": record_a["id"], "suggestion_id": "work_experience#0", "action": "accept", "text": final_text},
            {"record_id": record_b["id"], "suggestion_id": "work_experience#0", "action": "accept", "text": final_text},
        ],
    )
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["wrote"] is True
    assert body["states"][record_a["id"]]["work_experience#0"] == "edited"
    assert body["states"][record_b["id"]]["work_experience#0"] == "edited"

    after = (await client.get("/api/resume/current")).json()["resume"]
    work = next(s for s in after["sections"] if s["type"] == "work_experience")
    assert work["entries"][0] == final_text
    history_after = await list_history(client)
    assert len(history_after) == len(history_before) + 1
    assert "合并" in history_after[0]["summary"]


async def test_merge_with_conflicting_texts_rejected(client, mock_openai, monkeypatch):
    """工单 04 第 3 条：同条目不同建议文本不能静默覆盖，须由用户给出最终编辑。"""
    mock_openai.set_mode("ok")
    resume = await seed_resume(client)
    config = await seed_config(client, mock_openai.base_url)
    record_a = await run_entry_optimization_with_output(client, resume, config, monkeypatch, "版本甲的建议文本")
    record_b = await run_entry_optimization_with_output(client, resume, config, monkeypatch, "版本乙的建议文本")

    resp = await apply_actions(
        client,
        [
            {"record_id": record_a["id"], "suggestion_id": "work_experience#0", "action": "accept"},
            {"record_id": record_b["id"], "suggestion_id": "work_experience#0", "action": "accept"},
        ],
    )
    assert resp.status_code == 422, resp.text
    assert "合并" in resp.json()["detail"]
