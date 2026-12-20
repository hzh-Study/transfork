"""全文润色预览与创建的回归测试：快照必须来自解析后的结构化内容（ResumeRow 不能直接传入）。"""

RAW_RESUME = """## 工作经历

星河科技｜工程师
- 负责服务开发
"""


async def test_polish_preview_and_create_use_parsed_snapshot(client):
    resp = await client.put("/api/resume/current", json={"raw_text": RAW_RESUME, "version_name": "验收简历"})
    assert resp.status_code == 200, resp.text
    resume = resp.json()["resume"]

    resp = await client.post(
        "/api/model-configs",
        json={"name": "润色回归配置", "base_url": "http://127.0.0.1:9099/v1", "model_name": "m", "api_key": "sk-test"},
    )
    assert resp.status_code == 200, resp.text
    config_id = resp.json()["config"]["id"]
    resp = await client.post(f"/api/model-configs/{config_id}/confirm-resume-outbound")
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        "/api/resume-polish-preview",
        json={"raw_revision": resume["rawRevision"], "config_id": config_id},
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    assert "星河科技｜工程师" in preview["final_text"]

    resp = await client.post(
        "/api/resume-polish-tasks",
        json={"raw_revision": resume["rawRevision"], "config_id": config_id},
    )
    assert resp.status_code == 200, resp.text
    snapshot = resp.json()["input_snapshot"]
    assert any("星河科技｜工程师" in entry for section in snapshot["sections"] for entry in section["entries"])
