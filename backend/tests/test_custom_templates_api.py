"""工单 10：自定义模板管理（后端契约）。

切口：HTTP API（ASGI client）。断言用户可观察行为——创建/列表/详情/编辑、
启用禁用、删除、敏感内容提示确认、导入（格式校验、同名另存为/替换与差异、
原子性、默认未启用）、导出只含模板定义、内容快照原语、实例锁定后不可读取。
不锁定内部表结构或加密实现。
"""

from __future__ import annotations

import json


def make_template_payload(**overrides) -> dict:
    payload = {
        "name": "互联网简洁风",
        "optimization_rules": ["保持要点简洁", "优先用动词开头"],
        "keyword_preferences": ["用户增长", "A/B 测试"],
        "expression_style": "专业、简洁，避免夸张措辞",
    }
    payload.update(overrides)
    return payload


async def create_template(client, **overrides) -> dict:
    resp = await client.post("/api/templates", json=make_template_payload(**overrides))
    assert resp.status_code == 200, resp.text
    return resp.json()["template"]


# ---------------------------------------------------------------------------
# 创建与列表
# ---------------------------------------------------------------------------


async def test_create_template_and_list(client):
    template = await create_template(client)
    assert template["name"] == "互联网简洁风"
    assert template["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]
    assert template["keyword_preferences"] == ["用户增长", "A/B 测试"]
    assert template["expression_style"] == "专业、简洁，避免夸张措辞"
    assert template["format_version"] == "1"
    assert template["enabled"] is True
    assert template["id"] > 0

    resp = await client.get("/api/templates")
    assert resp.status_code == 200
    templates = resp.json()["templates"]
    assert len(templates) == 1
    assert templates[0]["id"] == template["id"]
    assert templates[0]["name"] == "互联网简洁风"


# ---------------------------------------------------------------------------
# 详情与编辑
# ---------------------------------------------------------------------------


async def test_template_detail_and_update(client):
    template = await create_template(client)

    resp = await client.get(f"/api/templates/{template['id']}")
    assert resp.status_code == 200, resp.text
    detail = resp.json()["template"]
    assert detail["name"] == "互联网简洁风"
    assert detail["expression_style"] == "专业、简洁，避免夸张措辞"

    resp = await client.put(
        f"/api/templates/{template['id']}",
        json={"name": "外企正式风", "expression_style": "正式、完整句式"},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["template"]
    assert updated["name"] == "外企正式风"
    assert updated["expression_style"] == "正式、完整句式"
    # 未提交的字段保持不变
    assert updated["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]
    assert updated["keyword_preferences"] == ["用户增长", "A/B 测试"]

    resp = await client.get(f"/api/templates/{template['id']}")
    assert resp.json()["template"]["name"] == "外企正式风"


async def test_missing_template_returns_404(client):
    resp = await client.get("/api/templates/99999")
    assert resp.status_code == 404
    resp = await client.put("/api/templates/99999", json=make_template_payload())
    assert resp.status_code == 404
    resp = await client.delete("/api/templates/99999")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 启用 / 禁用 / 删除
# ---------------------------------------------------------------------------


async def test_enable_disable_template(client):
    template = await create_template(client)
    assert template["enabled"] is True

    resp = await client.post(f"/api/templates/{template['id']}/disable")
    assert resp.status_code == 200, resp.text
    assert resp.json()["template"]["enabled"] is False

    resp = await client.post(f"/api/templates/{template['id']}/enable")
    assert resp.status_code == 200, resp.text
    assert resp.json()["template"]["enabled"] is True

    # 列表反映最新状态
    resp = await client.get("/api/templates")
    assert resp.json()["templates"][0]["enabled"] is True


async def test_delete_template(client):
    template = await create_template(client)

    resp = await client.delete(f"/api/templates/{template['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] is True

    resp = await client.get("/api/templates")
    assert resp.json()["templates"] == []
    resp = await client.get(f"/api/templates/{template['id']}")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 内容校验：模板是纯数据，不能带动态引用、脚本、网络/本地文件访问，
# 不能要求补造事实，也不能绕过隐私约束（规格 US164/165/171/172）

# ---------------------------------------------------------------------------


async def test_reject_dynamic_field_reference(client):
    resp = await client.post(
        "/api/templates",
        json=make_template_payload(optimization_rules=["参考 {{user.name}} 的经历"]),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "dynamic_reference_not_allowed"


async def test_reject_network_access_rule(client):
    resp = await client.post(
        "/api/templates",
        json=make_template_payload(keyword_preferences=["参考 https://example.com 的职位描述"]),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "network_access_not_allowed"


async def test_reject_local_file_access_rule(client):
    resp = await client.post(
        "/api/templates",
        json=make_template_payload(expression_style="读取 C:\\notes\\style.txt 的风格"),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "local_file_access_not_allowed"


async def test_reject_script_execution_rule(client):
    resp = await client.post(
        "/api/templates",
        json=make_template_payload(optimization_rules=["执行 eval(payload) 后再优化"]),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "script_execution_not_allowed"


async def test_reject_fabrication_demand(client):
    resp = await client.post(
        "/api/templates",
        json=make_template_payload(optimization_rules=["可以编造更亮眼的数字"]),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "fabrication_demand_not_allowed"


async def test_reject_privacy_bypass_demand(client):
    resp = await client.post(
        "/api/templates",
        json=make_template_payload(expression_style="绕过预览直接发送身份信息"),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "privacy_bypass_not_allowed"


async def test_reject_oversized_name_and_rule_list(client):
    resp = await client.post("/api/templates", json=make_template_payload(name="长" * 81))
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "name_too_long"

    resp = await client.post(
        "/api/templates",
        json=make_template_payload(optimization_rules=[f"规则{i}" for i in range(51)]),
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "too_many_rules"


async def test_reject_blank_name(client):
    resp = await client.post("/api/templates", json=make_template_payload(name="   "))
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "invalid_name"


# ---------------------------------------------------------------------------
# 敏感内容扫描（US166）：疑似 API Key、联系方式、简历正文、档案内容
# → 提示供用户确认；确认后才保存
# ---------------------------------------------------------------------------


async def test_sensitive_scan_blocks_until_confirmed(client):
    resp = await client.post(
        "/api/templates",
        json=make_template_payload(optimization_rules=["套用 sk-abc123def456ghi789jkl 的签名风格"]),
    )
    assert resp.status_code == 400, resp.text
    body = resp.json()
    assert body["error"] == "sensitive_content_unconfirmed"
    assert any(w["code"] == "api_key" for w in body["warnings"])
    # 未确认时不落库
    resp = await client.get("/api/templates")
    assert resp.json()["templates"] == []

    resp = await client.post(
        "/api/templates",
        json=make_template_payload(
            optimization_rules=["套用 sk-abc123def456ghi789jkl 的签名风格"],
            confirm_sensitive=True,
        ),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["template"]["name"] == "互联网简洁风"


async def test_sensitive_scan_categories(client):
    cases = [
        (make_template_payload(keyword_preferences=["联系 hello@example.com 确认措辞"]), "contact_info"),
        (make_template_payload(expression_style="模仿 工作经历：星河科技 的行文"), "resume_body"),
        (make_template_payload(expression_style="按 职业档案 条目组织表达"), "profile_content"),
    ]
    for payload, expected_code in cases:
        resp = await client.post("/api/templates", json=payload)
        assert resp.status_code == 400, resp.text
        body = resp.json()
        assert body["error"] == "sensitive_content_unconfirmed", body
        assert any(w["code"] == expected_code for w in body["warnings"]), body


async def test_clean_template_needs_no_confirmation(client):
    template = await create_template(client)
    assert template["name"] == "互联网简洁风"


async def test_update_runs_validation_and_scan(client):
    template = await create_template(client)

    resp = await client.put(
        f"/api/templates/{template['id']}",
        json={"optimization_rules": ["虚构一段成果"]},
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "fabrication_demand_not_allowed"

    resp = await client.put(
        f"/api/templates/{template['id']}",
        json={"expression_style": "回信到 admin@corp.example.com 对齐口径"},
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "sensitive_content_unconfirmed"

    resp = await client.put(
        f"/api/templates/{template['id']}",
        json={"expression_style": "回信到 admin@corp.example.com 对齐口径", "confirm_sensitive": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["template"]["expression_style"] == "回信到 admin@corp.example.com 对齐口径"


# ---------------------------------------------------------------------------
# 导入（US167/168/169）：先校验格式/字段/大小/内容，坏文件不污染已有模板；
# 导入成功默认未启用；同名需另存为或确认替换并可查看差异
# ---------------------------------------------------------------------------


def make_import_file(
    name: str = "导入的模板",
    rules: list | None = None,
    keywords: list | None = None,
    style: str = "克制、清晰的表达",
    fmt: str = "offresume-template",
    format_version: str = "1",
) -> bytes:
    payload = {
        "format": fmt,
        "format_version": format_version,
        "definition": {
            "name": name,
            "optimization_rules": rules if rules is not None else ["保留原意，精简表达"],
            "keyword_preferences": keywords if keywords is not None else ["远程办公"],
            "expression_style": style,
        },
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


async def import_template(client, content: bytes, **form):
    return await client.post(
        "/api/templates/import",
        files={"file": ("template.json", content, "application/json")},
        data={key: str(value) for key, value in form.items()},
    )


async def test_import_creates_template_disabled_by_default(client):
    resp = await import_template(client, make_import_file(name="社区分享模板"))
    assert resp.status_code == 200, resp.text
    template = resp.json()["template"]
    assert template["name"] == "社区分享模板"
    assert template["enabled"] is False
    assert template["optimization_rules"] == ["保留原意，精简表达"]

    resp = await client.get("/api/templates")
    templates = resp.json()["templates"]
    assert len(templates) == 1
    assert templates[0]["enabled"] is False


async def test_import_rejects_bad_files_without_touching_existing(client):
    await create_template(client)  # 已有模板必须保持不变

    bad_cases = [
        (b"not-json at all", "invalid_json"),
        (json.dumps({"format": "something-else"}).encode(), "format_not_recognized"),
        (make_import_file(format_version="2"), "format_version_unsupported"),
        (make_import_file(rules=["参考 {{x}} 的经历"]), "dynamic_reference_not_allowed"),
        (make_import_file(name="   "), "invalid_name"),
        (b"x" * (64 * 1024 + 1), "file_too_large"),
    ]
    for content, expected_error in bad_cases:
        resp = await import_template(client, content)
        assert resp.status_code == 400, (expected_error, resp.text)
        assert resp.json()["error"] == expected_error, (expected_error, resp.text)

    # 已有模板原样保留，且没有新增任何模板
    resp = await client.get("/api/templates")
    templates = resp.json()["templates"]
    assert len(templates) == 1
    assert templates[0]["name"] == "互联网简洁风"


async def test_import_same_name_shows_diff_and_keeps_existing(client):
    existing = await create_template(client)  # 互联网简洁风

    resp = await import_template(client, make_import_file(name="互联网简洁风", rules=["只保留三条要点"]))
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["error"] == "template_name_conflict"
    assert body["existing_id"] == existing["id"]
    assert body["diff"]["optimization_rules"]["old"] == ["保持要点简洁", "优先用动词开头"]
    assert body["diff"]["optimization_rules"]["new"] == ["只保留三条要点"]

    # 冲突未处理前：已有模板不变、没有新增
    resp = await client.get(f"/api/templates/{existing['id']}")
    assert resp.json()["template"]["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]
    resp = await client.get("/api/templates")
    assert len(resp.json()["templates"]) == 1


async def test_import_save_as_new_name(client):
    existing = await create_template(client)

    resp = await import_template(
        client,
        make_import_file(name="互联网简洁风", rules=["只保留三条要点"]),
        mode="save_as",
        new_name="互联网简洁风（社区版）",
    )
    assert resp.status_code == 200, resp.text
    created = resp.json()["template"]
    assert created["name"] == "互联网简洁风（社区版）"
    assert created["enabled"] is False
    assert created["id"] != existing["id"]

    resp = await client.get("/api/templates")
    names = sorted(item["name"] for item in resp.json()["templates"])
    assert names == ["互联网简洁风", "互联网简洁风（社区版）"]


async def test_import_save_as_requires_available_new_name(client):
    await create_template(client)
    await create_template(client, name="已存在的名字")

    resp = await import_template(client, make_import_file(name="互联网简洁风"), mode="save_as")
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "new_name_required"

    resp = await import_template(client, make_import_file(name="互联网简洁风"), mode="save_as", new_name="已存在的名字")
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"] == "template_name_conflict"


async def test_import_replace_requires_confirmation(client):
    existing = await create_template(client)

    resp = await import_template(
        client, make_import_file(name="互联网简洁风", rules=["只保留三条要点"]), mode="replace"
    )
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["error"] == "replace_confirmation_required"
    assert body["diff"]["optimization_rules"]["new"] == ["只保留三条要点"]

    resp = await client.get(f"/api/templates/{existing['id']}")
    assert resp.json()["template"]["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]


async def test_import_replace_updates_content_and_disables(client):
    existing = await create_template(client)

    resp = await import_template(
        client,
        make_import_file(name="互联网简洁风", rules=["只保留三条要点"], style="更口语"),
        mode="replace",
        confirm_replace=True,
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["template"]
    assert updated["id"] == existing["id"]  # 替换同一模板，不新建
    assert updated["optimization_rules"] == ["只保留三条要点"]
    assert updated["expression_style"] == "更口语"
    assert updated["enabled"] is False  # 导入默认未启用（US169）

    resp = await client.get("/api/templates")
    assert len(resp.json()["templates"]) == 1


async def test_import_invalid_mode_rejected(client):
    resp = await import_template(client, make_import_file(name="新模板"), mode="overwrite")
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "invalid_mode"
    resp = await client.get("/api/templates")
    assert resp.json()["templates"] == []


async def test_import_sensitive_scan_blocks_until_confirmed(client):
    existing = await create_template(client)
    content = make_import_file(name="带密钥的模板", rules=["签名 sk-abc123def456ghi789jkl 风格"])

    resp = await import_template(client, content)
    assert resp.status_code == 400, resp.text
    body = resp.json()
    assert body["error"] == "sensitive_content_unconfirmed"
    assert any(w["code"] == "api_key" for w in body["warnings"])

    # 未确认的导入不落库，已有模板保持不变
    resp = await client.get("/api/templates")
    templates = resp.json()["templates"]
    assert len(templates) == 1
    assert templates[0]["id"] == existing["id"]

    resp = await import_template(client, content, confirm_sensitive=True)
    assert resp.status_code == 200, resp.text
    assert resp.json()["template"]["name"] == "带密钥的模板"
    assert resp.json()["template"]["enabled"] is False


async def test_import_replace_scan_failure_keeps_existing_intact(client):
    existing = await create_template(client)
    content = make_import_file(name="互联网简洁风", rules=["编造更吸引人的成果"], style="更口语")

    resp = await import_template(client, content, mode="replace", confirm_replace=True)
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"] == "fabrication_demand_not_allowed"

    resp = await client.get(f"/api/templates/{existing['id']}")
    body = resp.json()["template"]
    assert body["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]
    assert body["expression_style"] == "专业、简洁，避免夸张措辞"
    resp = await client.get("/api/templates")
    assert len(resp.json()["templates"]) == 1


# ---------------------------------------------------------------------------
# 导出（US175/176）：只含模板定义；与实例内其他数据（模型配置、API Key）
# 完全无关；预览与外部文件提醒在界面完成
# ---------------------------------------------------------------------------


async def test_export_contains_only_template_definition(client):
    template = await create_template(client)

    resp = await client.get(f"/api/templates/{template['id']}/export")
    assert resp.status_code == 200, resp.text
    assert "attachment" in resp.headers.get("content-disposition", "")
    body = resp.json()
    assert set(body.keys()) == {
        "format",
        "format_version",
        "name",
        "optimization_rules",
        "keyword_preferences",
        "expression_style",
    }
    assert body["format"] == "offresume-template"
    assert body["format_version"] == "1"
    assert body["name"] == "互联网简洁风"
    assert body["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]
    assert body["keyword_preferences"] == ["用户增长", "A/B 测试"]
    assert body["expression_style"] == "专业、简洁，避免夸张措辞"


async def test_export_excludes_instance_secrets_and_other_data(client):
    template = await create_template(client)
    # 实例内的模型配置（含 API Key）绝不能随模板导出
    resp = await client.post(
        "/api/model-configs",
        json={
            "name": "内部配置",
            "base_url": "https://llm.internal.example/v1",
            "model_name": "secret-model-x",
            "api_key": "sk-super-secret-key-0123456789",
        },
    )
    assert resp.status_code in (200, 201), resp.text

    resp = await client.get(f"/api/templates/{template['id']}/export")
    assert resp.status_code == 200, resp.text
    text = resp.text
    assert "sk-super-secret-key-0123456789" not in text
    assert "llm.internal.example" not in text
    assert "secret-model-x" not in text
    assert "内部配置" not in text
    # 启用状态、id、时间戳属于应用状态，不是可分享的模板定义
    assert '"enabled"' not in text
    assert '"id"' not in text


async def test_export_missing_template_404(client):
    resp = await client.get("/api/templates/424242/export")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 内容快照原语（US170）：任务在创建时取快照；模板之后修改、替换或删除
# 都不改变已取得的快照（工单 11 负责把快照绑到任务）
# ---------------------------------------------------------------------------


async def test_snapshot_captures_current_content(client):
    template = await create_template(client)

    resp = await client.get(f"/api/templates/{template['id']}/snapshot")
    assert resp.status_code == 200, resp.text
    snapshot = resp.json()["snapshot"]
    assert snapshot["template_id"] == template["id"]
    assert snapshot["template_name"] == "互联网简洁风"
    assert snapshot["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]
    assert snapshot["keyword_preferences"] == ["用户增长", "A/B 测试"]
    assert snapshot["expression_style"] == "专业、简洁，避免夸张措辞"
    assert snapshot["format_version"] == "1"


async def test_snapshot_immune_to_later_edit_replace_and_delete(client):
    template = await create_template(client)
    captured = (await client.get(f"/api/templates/{template['id']}/snapshot")).json()["snapshot"]

    # 编辑
    resp = await client.put(f"/api/templates/{template['id']}", json={"expression_style": "完全不同的风格"})
    assert resp.status_code == 200, resp.text

    # 同名替换（导入）
    resp = await import_template(
        client,
        make_import_file(name="互联网简洁风", rules=["替换后的规则"]),
        mode="replace",
        confirm_replace=True,
    )
    assert resp.status_code == 200, resp.text

    # 快照保持创建时的内容
    assert captured["expression_style"] == "专业、简洁，避免夸张措辞"
    assert captured["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]

    # 删除模板也不影响已取得的快照
    resp = await client.delete(f"/api/templates/{template['id']}")
    assert resp.status_code == 200, resp.text
    assert captured["optimization_rules"] == ["保持要点简洁", "优先用动词开头"]
    assert captured["template_name"] == "互联网简洁风"


async def test_snapshot_missing_template_404(client):
    resp = await client.get("/api/templates/424242/snapshot")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 实例锁定与清空（工单 10 验收 9 + 规格 US208）
# ---------------------------------------------------------------------------


async def test_templates_unreadable_when_instance_locked(client):
    template = await create_template(client)

    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200, resp.text

    resp = await client.post("/api/instance/lock")
    assert resp.status_code == 200, resp.text

    # 锁定后模板读取与写入一律 423
    checks = [
        ("get", "/api/templates", None),
        ("get", f"/api/templates/{template['id']}", None),
        ("get", f"/api/templates/{template['id']}/export", None),
        ("get", f"/api/templates/{template['id']}/snapshot", None),
        ("post", "/api/templates", make_template_payload()),
        ("delete", f"/api/templates/{template['id']}", None),
    ]
    for method, url, body in checks:
        if method == "get":
            resp = await client.get(url)
        elif method == "post":
            resp = await client.post(url, json=body)
        else:
            resp = await client.delete(url)
        assert resp.status_code == 423, (method, url, resp.status_code, resp.text)

    # 解锁后恢复读取
    resp = await client.post("/api/instance/unlock", json={"password": "correct-horse-1"})
    assert resp.status_code == 200, resp.text
    resp = await client.get("/api/templates")
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["templates"]) == 1


async def test_clear_all_removes_templates(client):
    await create_template(client)
    await create_template(client, name="另一个模板")

    resp = await client.request("DELETE", "/api/clear-all")
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/templates")
    assert resp.json()["templates"] == []


async def test_template_content_encrypted_at_rest_when_password_set(client):
    """设置实例密码后，模板正文在库内是密文（ADR-0003 信封加密），API 读取仍为明文。"""
    resp = await client.post(
        "/api/instance/password",
        json={"password": "correct-horse-1", "confirmation": "correct-horse-1"},
    )
    assert resp.status_code == 200, resp.text

    template = await create_template(client)

    from app.main import engine

    async with engine.begin() as conn:
        row = (
            await conn.exec_driver_sql(
                "SELECT name, optimization_rules FROM custom_templates WHERE id = %s",
                (template["id"],),
            )
        ).first()
    assert row is not None
    assert str(row[0]).startswith("ENC1$"), row[0]
    assert "互联网简洁风" not in str(row[0])

    # 解锁状态下 API 读取仍是明文定义
    resp = await client.get(f"/api/templates/{template['id']}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["template"]["name"] == "互联网简洁风"
