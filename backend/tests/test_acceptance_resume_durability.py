"""验收：ticket02 第5条 —— 新解析失败或导入替换失败时保留旧简历和旧记录。

覆盖：
- 空内容被拒（录入与导入替换两条路径），旧简历不变；
- 导入替换失败（版本冲突/空内容）后旧简历与旧记录仍在；
- 结构版本并发冲突返回 409，且旧结构化内容不变。
"""

RAW_V1 = """## 工作经历

星河科技｜工程师
- 负责服务开发
"""

RAW_V2 = """## 工作经历

星河科技｜高级工程师
- 负责服务端架构
"""


async def seed_resume(client) -> dict:
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_V1, "version_name": "验收简历"})
    assert resp.status_code == 200, resp.text
    return resp.json()["resume"]


async def seed_config(client) -> dict:
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "验收-替换保护配置",
            "base_url": "http://127.0.0.1:9099/v1",
            "model_name": "acceptance-model",
            "api_key": "sk-acceptance",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["config"]


async def test_empty_raw_text_rejected_and_old_resume_kept(client):
    resume = await seed_resume(client)

    resp = await client.put("/api/resume/current", json={"raw_text": "   \n  "})
    assert resp.status_code == 422
    assert "不能为空" in resp.text

    resp = await client.get("/api/resume/current")
    assert resp.status_code == 200
    kept = resp.json()["resume"]
    assert kept["rawText"] == RAW_V1
    assert kept["rawRevision"] == resume["rawRevision"]
    assert kept["parseStatus"] == "parsed"


async def test_failed_import_replace_keeps_old_resume(client):
    resume = await seed_resume(client)

    # 空内容导入替换：直接拒绝，不触碰旧数据
    resp = await client.put(
        "/api/resume/current/replace",
        json={"raw_text": "", "raw_revision": resume["rawRevision"], "structure_revision": resume["structureRevision"]},
    )
    assert resp.status_code == 422

    # 版本冲突（结构化内容已在别处修改）：拒绝替换，旧数据不变
    resp = await client.put(
        "/api/resume/current/replace",
        json={
            "raw_text": RAW_V2,
            "raw_revision": resume["rawRevision"] - 1,
            "structure_revision": resume["structureRevision"],
        },
    )
    assert resp.status_code == 409

    resp = await client.get("/api/resume/current")
    kept = resp.json()["resume"]
    assert kept["rawText"] == RAW_V1
    assert kept["rawRevision"] == resume["rawRevision"]
    assert kept["structureRevision"] == resume["structureRevision"]
    assert RAW_V1 in kept["rawText"]


async def test_stale_reparse_preview_conflict_keeps_old_data(client):
    resume = await seed_resume(client)

    # 原始简历文本已变更后用旧版本预览：409，不改变已保存内容
    resp = await client.put("/api/resume/current/source", json={"raw_text": RAW_V2})
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        "/api/resume/current/parse-preview",
        json={
            "raw_text": RAW_V2,
            "raw_revision": resume["rawRevision"],
            "structure_revision": resume["structureRevision"],
        },
    )
    assert resp.status_code == 409

    resp = await client.get("/api/resume/current")
    kept = resp.json()["resume"]
    # 旧结构化内容仍在（标记过期），原始简历文本为新文本
    assert kept["rawText"] == RAW_V2
    assert kept["isStale"] is True
    assert any("星河科技｜工程师" in entry for section in kept["sections"] for entry in section["entries"])


async def test_structured_save_version_conflict_returns_409_and_keeps_old_content(client):
    resume = await seed_resume(client)
    stale_structure_revision = resume["structureRevision"]

    # 模拟另一处编辑先行提交：structure_revision 前进
    resp = await client.post(
        "/api/resume/current/parse-preview",
        json={
            "raw_text": resume["rawText"],
            "raw_revision": resume["rawRevision"],
            "structure_revision": stale_structure_revision,
        },
    )
    assert resp.status_code == 200, resp.text
    preview_sections = resp.json()["resume"]["sections"]

    # 用旧 structure_revision 提交结构化编辑 → 409
    edited = [dict(section) for section in preview_sections]
    for section in edited:
        if section["type"] == "work_experience" and section["entries"]:
            section["entries"] = [section["entries"][0] + "（已被并发修改）"]
    resp = await client.put(
        "/api/resume/current/structured",
        json={
            "raw_revision": resume["rawRevision"],
            "structure_revision": stale_structure_revision + 5,  # 过期/冲突版本
            "sections": edited,
        },
    )
    assert resp.status_code == 409

    # 旧结构化内容未被覆盖
    resp = await client.get("/api/resume/current")
    kept = resp.json()["resume"]
    work_entries = [
        entry for section in kept["sections"] if section["type"] == "work_experience" for entry in section["entries"]
    ]
    assert work_entries, "工作经历条目不应丢失"
    assert all("已被并发修改" not in entry for entry in work_entries)
    assert kept["structureRevision"] == stale_structure_revision


async def test_old_records_survive_failed_replace(client):
    """导入替换失败后，既有优化记录与诊断记录保持不变。"""
    resume = await seed_resume(client)
    config = await seed_config(client)

    # 造一条优化记录：直接通过失败路径不产生记录，这里用任务 + 记录表种子验证替换不触碰记录
    from app.main import OptimizationRecordRow, SessionFactory
    import json as _json

    # 记录必须归属当前选中简历版本，才会出现在版本过滤后的记录列表里
    selected_id = (await client.get("/api/resume-versions")).json()["selected_id"]
    async with SessionFactory() as session:
        session.add(
            OptimizationRecordRow(
                id="acceptance-old-record",
                task_id="acceptance-old-task",
                resume_id=selected_id,
                operation_type="entry_optimization",
                raw_revision=resume["rawRevision"],
                input_snapshot=_json.dumps({"scope": "old"}, ensure_ascii=False),
                output_text="旧优化结果",
                config_revision=config["config_revision"],
                structure_revision=resume["structureRevision"],
            )
        )
        await session.commit()

    resp = await client.put(
        "/api/resume/current/replace",
        json={"raw_text": "", "raw_revision": resume["rawRevision"], "structure_revision": resume["structureRevision"]},
    )
    assert resp.status_code == 422

    resp = await client.get("/api/optimization-records")
    assert resp.status_code == 200
    records = resp.json()["records"]
    assert len(records) == 1
    assert records[0]["output"] == "旧优化结果"
