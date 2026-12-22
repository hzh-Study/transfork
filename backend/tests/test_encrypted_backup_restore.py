"""工单 12：加密全量备份与原子恢复（后端契约）。

切口：HTTP API（ASGI client）+ 备份文件本身。断言用户可观察行为——
备份前清单与数量、文件头（创建时间/格式版本/内容范围）、备份口令校验、
分层 API Key 恢复、恢复前验证（口令/完整性/格式/空间/关联）、原子替换
失败保持目标数据、较新格式拒绝、旧格式迁移、恢复后会话失效与重新解锁、
日志脱敏。不锁定内部加密实现或表结构。
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

# 备份文件只写到仓库外的临时目录（测试隔离要求），用完整可移植路径。
BACKUP_DIR = Path(tempfile.gettempdir()) / "offresume-v2-12-backups"


@pytest.fixture(autouse=True)
def _backup_dir():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    yield BACKUP_DIR
    # 每个用例后清空，防止用例间通过残留文件互相影响
    shutil.rmtree(BACKUP_DIR, ignore_errors=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


async def _setup_instance(client, password: str = "correct-horse-1") -> None:
    resp = await client.post(
        "/api/instance/password",
        json={"password": password, "confirmation": password},
    )
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# AC1：备份前全量内容清单与各类数量（不含业务正文）
# ---------------------------------------------------------------------------


async def test_inventory_lists_scope_counts_without_business_content(client):
    await _setup_instance(client)

    # 造一点可观察数据：一个简历版本 + 一个模型配置
    version = await client.post("/api/resume-versions", json={"name": "清单简历- sentinel-resume-name"})
    assert version.status_code == 200, version.text
    config = await client.post(
        "/api/model-configs",
        json={
            "name": "清单配置",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": "sk-inventory-sentinel-key-0001",
            "model_name": "test-model",
        },
    )
    assert config.status_code == 200, config.text

    resp = await client.get("/api/backup/inventory")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    scope = {item["table"]: item for item in body["scope"]}
    # 全量范围：可迁移业务表逐一列出（含数量为 0 的表），不支持选择性排除
    assert "resume_versions" in scope
    assert "model_configs" in scope
    assert scope["resume_versions"]["count"] == 1
    assert scope["model_configs"]["count"] == 1
    # 运行时/密码材料表不属备份范围
    assert "instance_lock" not in scope
    assert "generation_tasks" not in scope
    # 每项带分类标签（各类数量按分类汇总的依据）
    assert all(item["category"] for item in body["scope"])
    assert body["total_rows"] >= 2

    # 清单不暴露业务正文
    text = resp.text
    assert "sentinel-resume-name" not in text
    assert "sk-inventory-sentinel-key-0001" not in text


async def test_inventory_requires_unlocked_instance(client):
    await _setup_instance(client)
    await client.post("/api/instance/lock")
    resp = await client.get("/api/backup/inventory")
    assert resp.status_code == 423
    assert resp.json()["error"] == "instance_locked"


# ---------------------------------------------------------------------------
# AC2/AC3：用户选择路径与名称；文件含创建时间、格式版本、内容范围；
# 备份口令两次输入 + 最低强度；口令不写入数据库或备份文件
# ---------------------------------------------------------------------------


async def test_create_backup_requires_passphrase_confirmation_and_strength(client):
    await _setup_instance(client)
    target = BACKUP_DIR / "a.offresume-backup"

    weak = await client.post(
        "/api/backup/create",
        json={"path": str(target), "passphrase": "short", "confirmation": "short"},
    )
    assert weak.status_code == 400
    assert weak.json()["error"] == "backup_passphrase_too_weak"

    mismatch = await client.post(
        "/api/backup/create",
        json={"path": str(target), "passphrase": "long-enough-pass", "confirmation": "different-pass"},
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["error"] == "backup_passphrase_mismatch"
    assert not target.exists(), "校验失败不得落盘"


async def test_create_backup_writes_header_and_never_stores_passphrase(client):
    await _setup_instance(client)
    version = await client.post("/api/resume-versions", json={"name": "备份简历"})
    assert version.status_code == 200
    config = await client.post(
        "/api/model-configs",
        json={
            "name": "备份配置",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": "sk-backup-sentinel-key-9080",
            "model_name": "test-model",
        },
    )
    assert config.status_code == 200

    target = BACKUP_DIR / "full.offresume-backup"
    passphrase = "backup-pass-sentinel-1"
    resp = await client.post(
        "/api/backup/create",
        json={"path": str(target), "passphrase": passphrase, "confirmation": passphrase},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["path"] == str(target)
    assert body["format_version"] >= 1
    assert body["created_at"]
    assert body["total_rows"] >= 2
    assert target.exists()

    raw = target.read_bytes()
    # 口令与业务正文、API Key 明文都不得出现在文件里（整体由口令加密）
    assert passphrase.encode() not in raw
    assert "备份简历".encode("utf-8") not in raw
    assert b"sk-backup-sentinel-key-9080" not in raw

    # 文件信封含创建时间、格式版本、内容范围（明文可见的元数据）
    envelope = json.loads(raw.decode("utf-8"))
    assert envelope["magic"] == "offresume-backup"
    assert envelope["format_version"] >= 1
    assert envelope["created_at"]
    assert isinstance(envelope["scope"], list) and envelope["scope"]
    assert any(item["table"] == "resume_versions" for item in envelope["scope"])

    # 口令不写入数据库：instance_lock 及业务表均无该口令
    import sqlalchemy as sa

    from app.main import engine

    async with engine.connect() as conn:
        result = await conn.execute(
            sa.text("SELECT COUNT(*) FROM instance_lock WHERE password_hash LIKE :p OR password_salt LIKE :p"),
            {"p": f"%{passphrase}%"},
        )
        assert int(result.scalar_one()) == 0


async def test_create_backup_requires_unlocked_instance(client):
    await _setup_instance(client)
    await client.post("/api/instance/lock")
    resp = await client.post(
        "/api/backup/create",
        json={
            "path": str(BACKUP_DIR / "locked.offresume-backup"),
            "passphrase": "long-enough-pass",
            "confirmation": "long-enough-pass",
        },
    )
    assert resp.status_code == 423
    assert resp.json()["error"] == "instance_locked"


async def test_create_backup_rejects_overwrite_of_existing_file(client):
    await _setup_instance(client)
    target = BACKUP_DIR / "exists.offresume-backup"
    target.write_bytes(b"pre-existing user file")
    resp = await client.post(
        "/api/backup/create",
        json={"path": str(target), "passphrase": "long-enough-pass", "confirmation": "long-enough-pass"},
    )
    assert resp.status_code == 409
    assert resp.json()["error"] == "backup_file_exists"
    assert target.read_bytes() == b"pre-existing user file", "不得覆盖既有文件"


# ---------------------------------------------------------------------------
# AC5：恢复前验证口令、完整性、格式兼容性、空间、关联完整性；
# 预览清单不暴露业务正文
# ---------------------------------------------------------------------------


async def _create_backup(client, name: str, passphrase: str = "preview-pass-123") -> Path:
    target = BACKUP_DIR / name
    resp = await client.post(
        "/api/backup/create",
        json={"path": str(target), "passphrase": passphrase, "confirmation": passphrase},
    )
    assert resp.status_code == 200, resp.text
    return target


async def test_preview_validates_passphrase_and_reports_metadata(client):
    await _setup_instance(client)
    version = await client.post("/api/resume-versions", json={"name": "预览简历- secret-preview-name"})
    assert version.status_code == 200
    backup_path = await _create_backup(client, "preview.offresume-backup")

    wrong = await client.post(
        "/api/backup/preview",
        json={"path": str(backup_path), "passphrase": "totally-wrong-pass"},
    )
    assert wrong.status_code == 400
    assert wrong.json()["error"] == "backup_passphrase_invalid"

    ok = await client.post(
        "/api/backup/preview",
        json={"path": str(backup_path), "passphrase": "preview-pass-123"},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["format_version"] >= 1
    assert body["created_at"]
    # 备份侧范围（将被恢复的内容）
    assert any(item["table"] == "resume_versions" and item["count"] == 1 for item in body["backup_scope"])
    # 当前实例将被替换的范围（AC6）
    assert "replacement_scope" in body
    assert any(item["table"] == "resume_versions" for item in body["replacement_scope"])
    # 替换范围包含将被清空的运行时任务（不在备份内，但属于被替换影响面）
    assert any(item["table"] == "generation_tasks" for item in body["replacement_scope"])
    # 预览不暴露业务正文
    assert "secret-preview-name" not in ok.text


async def test_preview_rejects_missing_and_corrupt_files(client):
    await _setup_instance(client)

    missing = await client.post(
        "/api/backup/preview",
        json={"path": str(BACKUP_DIR / "nope.offresume-backup"), "passphrase": "preview-pass-123"},
    )
    assert missing.status_code == 400
    assert missing.json()["error"] == "backup_file_invalid"

    corrupt = BACKUP_DIR / "corrupt.offresume-backup"
    corrupt.write_bytes(b"this is not a backup file at all")
    resp = await client.post(
        "/api/backup/preview",
        json={"path": str(corrupt), "passphrase": "preview-pass-123"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "backup_file_invalid"


async def test_preview_rejects_tampered_payload_and_newer_format(client):
    await _setup_instance(client)
    backup_path = await _create_backup(client, "tamper.offresume-backup")

    # 篡改载荷字节 → SHA-256 不匹配 → 损坏
    envelope = json.loads(backup_path.read_bytes().decode("utf-8"))
    payload_b64 = envelope["payload"]
    raw = bytearray(__import__("base64").b64decode(payload_b64))
    raw[10] ^= 0xFF
    envelope["payload"] = __import__("base64").b64encode(bytes(raw)).decode("ascii")
    tampered = BACKUP_DIR / "tampered.offresume-backup"
    tampered.write_bytes(json.dumps(envelope).encode("utf-8"))
    resp = await client.post(
        "/api/backup/preview",
        json={"path": str(tampered), "passphrase": "preview-pass-123"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "backup_file_invalid"

    # 较新格式 → 拒绝并提示升级（AC8 后半）
    envelope = json.loads(backup_path.read_bytes().decode("utf-8"))
    envelope["format_version"] = 99
    newer = BACKUP_DIR / "newer.offresume-backup"
    newer.write_bytes(json.dumps(envelope).encode("utf-8"))
    resp = await client.post(
        "/api/backup/preview",
        json={"path": str(newer), "passphrase": "preview-pass-123"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "backup_format_too_new"
    assert "升级" in resp.json()["message"]


async def test_preview_rejects_broken_relational_integrity(client):
    await _setup_instance(client)
    backup_path = await _create_backup(client, "relational.offresume-backup")

    # 用错误口令之外的方式构造关联破损：直接改载荷再重算 SHA 与重新加密太重，
    # 这里走单元级接缝：篡改解密后的 rows 后用同口令重新封装文件。
    from app import backup as backup_module
    from cryptography.fernet import Fernet

    envelope = backup_module.read_envelope(backup_path.read_bytes())
    payload = backup_module.decrypt_payload(envelope, "preview-pass-123")
    # 让 job_targets 引用不存在的简历版本
    payload["rows"].setdefault("job_targets", []).append(
        {
            "id": 999001,
            "resume_id": 424242,
            "position_name": "x",
            "jd": "y",
            "company": None,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
    )
    # 同步 manifest 计数，避免先被“不完整”拦截，确保走到关联检查
    for item in payload["scope"]:
        if item["table"] == "job_targets":
            item["count"] = len(payload["rows"]["job_targets"])
    for item in envelope["scope"]:
        if item["table"] == "job_targets":
            item["count"] = len(payload["rows"]["job_targets"])

    import base64 as b64mod
    import hashlib

    token = Fernet(backup_module.derive_payload_key("preview-pass-123", envelope["kdf_salt"])).encrypt(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    envelope["payload"] = b64mod.b64encode(token).decode("ascii")
    envelope["payload_sha256"] = hashlib.sha256(token).hexdigest()
    broken = BACKUP_DIR / "relational-broken.offresume-backup"
    broken.write_bytes(json.dumps(envelope).encode("utf-8"))

    resp = await client.post(
        "/api/backup/preview",
        json={"path": str(broken), "passphrase": "preview-pass-123"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "backup_relational_integrity_failed"

    # 目标实例数据未被预览触碰
    versions = await client.get("/api/resume-versions")
    assert versions.status_code == 200


async def test_preview_requires_unlocked_instance(client):
    await _setup_instance(client)
    backup_path = await _create_backup(client, "locked-preview.offresume-backup")
    await client.post("/api/instance/lock")
    resp = await client.post(
        "/api/backup/preview",
        json={"path": str(backup_path), "passphrase": "preview-pass-123"},
    )
    assert resp.status_code == 423
    assert resp.json()["error"] == "instance_locked"


# ---------------------------------------------------------------------------
# AC7/AC9/AC10/AC11/AC12：原子恢复、目标密码重加密、API Key 分层恢复、
# 不自动外发、恢复后会话失效需重新解锁
# ---------------------------------------------------------------------------


async def test_restore_roundtrip_replaces_data_and_invalidates_session(client):
    """恢复往返：备份 → 改动数据 → 恢复 → 数据回到备份时点 → 需重新解锁。"""
    await _setup_instance(client, password="target-pass-1")
    version = await client.post("/api/resume-versions", json={"name": "原始简历版本"})
    assert version.status_code == 200
    backup_path = await _create_backup(client, "roundtrip.offresume-backup", passphrase="roundtrip-pass-1")

    # 备份后改动：新增一个版本（恢复后应消失）
    extra = await client.post("/api/resume-versions", json={"name": "备份后新增"})
    assert extra.status_code == 200
    versions_before = (await client.get("/api/resume-versions")).json()["versions"]
    assert len(versions_before) == 2

    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(backup_path), "passphrase": "roundtrip-pass-1"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["restored"] is True
    assert body["sessions_invalidated"] is True
    assert "cleanup" in body

    # 会话失效：受保护读取一律 423（AC12）
    after = await client.get("/api/resume-versions")
    assert after.status_code == 423
    assert after.json()["error"] == "instance_locked"

    # 目标实例用自身密码重新解锁（AC12）
    unlock = await client.post("/api/instance/unlock", json={"password": "target-pass-1"})
    assert unlock.status_code == 200

    # 数据回到备份时点：只有原始版本（AC7 语义 + AC9 明文可读）
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert [v["name"] for v in versions] == ["原始简历版本"]


async def test_restore_without_source_password_keeps_config_and_marks_reconfigure(client):
    """无源实例密码：非敏感配置保留，API Key 标为需重新配置（AC10 后半）。"""
    await _setup_instance(client, password="target-pass-2")
    config = await client.post(
        "/api/model-configs",
        json={
            "name": "可迁移配置",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": "sk-restore-layer-key-5566",
            "model_name": "gpt-x",
        },
    )
    assert config.status_code == 200
    backup_path = await _create_backup(client, "no-src-pw.offresume-backup", passphrase="layer-pass-2211")

    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(backup_path), "passphrase": "layer-pass-2211"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["api_keys_recovered"] == 0
    assert resp.json()["api_keys_reconfigure_required"] >= 1

    unlock = await client.post("/api/instance/unlock", json={"password": "target-pass-2"})
    assert unlock.status_code == 200

    configs = (await client.get("/api/model-configs")).json()["configs"]
    assert len(configs) == 1
    restored = configs[0]
    # 非敏感配置保留（AC10）
    assert restored["name"] == "可迁移配置"
    assert restored["base_url"] == "http://127.0.0.1:9/v1"
    assert restored["model_name"] == "gpt-x"
    # API Key 不可恢复 → 标为需重新配置，且无密钥（AC10 + US199 禁止发起任务）
    assert restored["has_api_key"] is False
    assert restored["needs_api_key_reconfigure"] is True

    # 恢复不继承外发确认（US201）：需重新确认后才可外发
    assert restored.get("outbound_confirmed") is False


async def test_restore_with_source_password_recovers_api_key(client):
    """提供源实例密码：API Key 恢复（AC10 前半），且普通数据不依赖它（AC9）。"""
    await _setup_instance(client, password="target-pass-3")
    config = await client.post(
        "/api/model-configs",
        json={
            "name": "恢复配置",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": "sk-restore-with-src-pw-7788",
            "model_name": "gpt-y",
        },
    )
    assert config.status_code == 200
    version = await client.post("/api/resume-versions", json={"name": "源密码简历"})
    assert version.status_code == 200
    backup_path = await _create_backup(client, "with-src-pw.offresume-backup", passphrase="layer-pass-3322")

    # 先用错误源密码 → 恢复前验证拒绝，目标数据不动（AC5/AC10）
    wrong = await client.post(
        "/api/backup/restore",
        json={
            "path": str(backup_path),
            "passphrase": "layer-pass-3322",
            "source_instance_password": "not-the-source-pw",
        },
    )
    assert wrong.status_code == 400
    assert wrong.json()["error"] == "backup_source_password_invalid"
    # 未被锁定破坏：仍处解锁态且数据未变
    versions = await client.get("/api/resume-versions")
    assert versions.status_code == 200
    assert len(versions.json()["versions"]) == 1

    resp = await client.post(
        "/api/backup/restore",
        json={
            "path": str(backup_path),
            "passphrase": "layer-pass-3322",
            "source_instance_password": "target-pass-3",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["api_keys_recovered"] == 1
    assert resp.json()["api_keys_reconfigure_required"] == 0

    unlock = await client.post("/api/instance/unlock", json={"password": "target-pass-3"})
    assert unlock.status_code == 200

    configs = (await client.get("/api/model-configs")).json()["configs"]
    assert configs[0]["has_api_key"] is True
    assert configs[0]["needs_api_key_reconfigure"] is False
    # 普通数据用目标密码重新加密后可读（AC9）
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert [v["name"] for v in versions] == ["源密码简历"]


async def test_restore_does_not_send_external_requests(client, monkeypatch):
    """恢复不自动测试模型、不发送外部请求（AC11）。"""
    await _setup_instance(client, password="target-pass-4")
    await client.post(
        "/api/model-configs",
        json={
            "name": "静默配置",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": "sk-silent-restore-key-9911",
            "model_name": "gpt-z",
        },
    )
    backup_path = await _create_backup(client, "silent.offresume-backup", passphrase="silent-pass-4433")

    import httpx

    original_init = httpx.AsyncClient.__init__

    def guard(self, *args, **kwargs):
        raise AssertionError("恢复过程不得创建 HTTP 客户端（禁止外发）")

    monkeypatch.setattr(httpx.AsyncClient, "__init__", guard)
    try:
        resp = await client.post(
            "/api/backup/restore",
            json={"path": str(backup_path), "passphrase": "silent-pass-4433"},
        )
    finally:
        monkeypatch.setattr(httpx.AsyncClient, "__init__", original_init)
    assert resp.status_code == 200, resp.text
    assert resp.json()["restored"] is True


async def test_restore_atomic_failure_leaves_target_untouched(client, monkeypatch):
    """替换阶段失败 → 目标数据逐字不变（AC7/AC13）。"""
    await _setup_instance(client, password="target-pass-5")
    version = await client.post("/api/resume-versions", json={"name": "失败前数据"})
    assert version.status_code == 200
    backup_path = await _create_backup(client, "atomic.offresume-backup", passphrase="atomic-pass-5544")

    # 有备份后的额外数据
    await client.post("/api/resume-versions", json={"name": "失败应保留的数据"})

    from app import backup as backup_module

    original_write = backup_module.write_migrated_payload

    def boom(temp_dir, payload):
        raise OSError("模拟临时空间写入失败")

    monkeypatch.setattr(backup_module, "write_migrated_payload", boom)
    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(backup_path), "passphrase": "atomic-pass-5544"},
    )
    monkeypatch.setattr(backup_module, "write_migrated_payload", original_write)

    assert resp.status_code == 500
    assert resp.json()["error"] == "backup_restore_failed"
    assert resp.json()["restored"] is False

    # 目标数据逐字不变：仍是改动后的两个版本（列表按更新时间倒序）
    versions = await client.get("/api/resume-versions")
    assert versions.status_code == 200, "失败后实例仍可用（未被锁死）"
    names = [v["name"] for v in versions.json()["versions"]]
    assert names == ["失败应保留的数据", "失败前数据"]


async def test_restore_space_insufficient_leaves_target_untouched(client, monkeypatch):
    """空间不足 → 恢复中止，目标数据不变（AC5/AC13）。"""
    await _setup_instance(client, password="target-pass-6")
    await client.post("/api/resume-versions", json={"name": "空间失败前数据"})
    backup_path = await _create_backup(client, "space.offresume-backup", passphrase="space-pass-6655")

    from app import backup as backup_module

    def no_space(path, required):
        raise backup_module.BackupError(
            "backup_space_insufficient",
            "磁盘可用空间不足，操作已中止；现有数据未改动。",
        )

    monkeypatch.setattr(backup_module, "check_free_space", no_space)
    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(backup_path), "passphrase": "space-pass-6655"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "backup_space_insufficient"
    assert resp.json().get("restored") is False

    versions = await client.get("/api/resume-versions")
    assert versions.status_code == 200
    assert [v["name"] for v in versions.json()["versions"]] == ["空间失败前数据"]


async def test_restore_wrong_passphrase_leaves_target_untouched(client):
    """口令错误 → 恢复前验证拒绝，目标数据不变（AC5/AC13）。"""
    await _setup_instance(client, password="target-pass-7")
    await client.post("/api/resume-versions", json={"name": "口令失败前数据"})
    backup_path = await _create_backup(client, "pw.offresume-backup", passphrase="pw-pass-7766")

    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(backup_path), "passphrase": "wrong-pass-entirely"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "backup_passphrase_invalid"

    versions = await client.get("/api/resume-versions")
    assert versions.status_code == 200
    assert [v["name"] for v in versions.json()["versions"]] == ["口令失败前数据"]


async def test_restore_requires_unlocked_instance(client):
    await _setup_instance(client, password="target-pass-8")
    backup_path = await _create_backup(client, "locked-restore.offresume-backup", passphrase="locked-pass-8877")
    await client.post("/api/instance/lock")
    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(backup_path), "passphrase": "locked-pass-8877"},
    )
    assert resp.status_code == 423
    assert resp.json()["error"] == "instance_locked"


# ---------------------------------------------------------------------------
# AC8 前半：旧格式备份成功迁移后可恢复
# ---------------------------------------------------------------------------


async def test_restore_migrates_old_format_and_recovers_data(client):
    """v0（无 manifest 元数据）备份：迁移补齐范围清单后成功恢复。"""
    await _setup_instance(client, password="target-pass-9")
    await client.post("/api/resume-versions", json={"name": "旧格式简历"})
    backup_path = await _create_backup(client, "v1-format.offresume-backup", passphrase="old-pass-9988")

    # 手工构造 v0 载荷：只有 rows/api_keys/instance_material，无 created_at/scope
    from app import backup as backup_module
    from cryptography.fernet import Fernet

    envelope = backup_module.read_envelope(backup_path.read_bytes())
    payload = backup_module.decrypt_payload(envelope, "old-pass-9988")
    v0_payload = {
        "format_version": 0,
        "rows": payload["rows"],
        "api_keys": payload.get("api_keys", {}),
        "instance_material": payload.get("instance_material", {}),
    }
    import base64 as b64mod
    import hashlib

    token = Fernet(backup_module.derive_payload_key("old-pass-9988", envelope["kdf_salt"])).encrypt(
        json.dumps(v0_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    envelope["format_version"] = 0
    envelope["payload"] = b64mod.b64encode(token).decode("ascii")
    envelope["payload_sha256"] = hashlib.sha256(token).hexdigest()
    # v0 信封也没有范围清单
    envelope.pop("scope", None)
    envelope.pop("categories", None)
    envelope.pop("total_rows", None)
    old_file = BACKUP_DIR / "v0-format.offresume-backup"
    old_file.write_bytes(json.dumps(envelope).encode("utf-8"))

    # 预览：迁移报告 migrated_from=0
    preview = await client.post(
        "/api/backup/preview",
        json={"path": str(old_file), "passphrase": "old-pass-9988"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["migrated_from"] == 0

    # 恢复成功且数据落地
    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(old_file), "passphrase": "old-pass-9988"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["restored"] is True
    assert body["migrated_from"] == 0

    unlock = await client.post("/api/instance/unlock", json={"password": "target-pass-9"})
    assert unlock.status_code == 200
    versions = (await client.get("/api/resume-versions")).json()["versions"]
    assert [v["name"] for v in versions] == ["旧格式简历"]


# ---------------------------------------------------------------------------
# AC6 后半：可选在用户路径创建加密的替换前备份
# ---------------------------------------------------------------------------


async def test_restore_with_pre_replace_backup(client):
    await _setup_instance(client, password="target-pass-10")
    await client.post("/api/resume-versions", json={"name": "替换前版本"})
    backup_path = await _create_backup(client, "prereplace-src.offresume-backup", passphrase="pre-pass-1010")

    # 备份后新增数据（将被恢复覆盖）
    await client.post("/api/resume-versions", json={"name": "将被覆盖的版本"})

    pre_path = BACKUP_DIR / "pre-replace.offresume-backup"
    resp = await client.post(
        "/api/backup/restore",
        json={
            "path": str(backup_path),
            "passphrase": "pre-pass-1010",
            "pre_replace_backup_path": str(pre_path),
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["restored"] is True
    assert body["pre_replace_backup_path"] == str(pre_path)
    # 替换前备份已按同一口令加密落盘
    assert pre_path.exists()

    # 恢复后会话失效（AC12）：重新解锁再验证替换前备份内容
    unlock = await client.post("/api/instance/unlock", json={"password": "target-pass-10"})
    assert unlock.status_code == 200

    # 替换前备份里是“将被覆盖”时点的数据（两个版本）
    preview = await client.post(
        "/api/backup/preview",
        json={"path": str(pre_path), "passphrase": "pre-pass-1010"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["backup_total_rows"] == 2

    # 替换前备份路径已存在 → 拒绝且不动目标数据
    resp2 = await client.post(
        "/api/backup/restore",
        json={
            "path": str(backup_path),
            "passphrase": "pre-pass-1010",
            "pre_replace_backup_path": str(pre_path),
        },
    )
    assert resp2.status_code == 409
    assert resp2.json()["error"] == "backup_file_exists"


# ---------------------------------------------------------------------------
# AC12/AC13：清理失败显示状态与位置；启动时重试清理
# ---------------------------------------------------------------------------


async def test_restore_cleanup_failure_reports_status_and_location(client, monkeypatch):
    await _setup_instance(client, password="target-pass-11")
    await client.post("/api/resume-versions", json={"name": "清理测试版本"})
    backup_path = await _create_backup(client, "cleanup.offresume-backup", passphrase="clean-pass-1111")

    from app import backup as backup_module

    def fail_cleanup(temp_dir):
        return temp_dir  # 模拟清理失败：返回残留位置

    monkeypatch.setattr(backup_module, "cleanup_temp_dir", fail_cleanup)
    resp = await client.post(
        "/api/backup/restore",
        json={"path": str(backup_path), "passphrase": "clean-pass-1111"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 数据已恢复，但清理失败必须准确显示状态与位置，不能报告为完整成功
    assert body["restored"] is True
    assert body["cleanup"]["status"] == "failed"
    assert "offresume-restore-" in body["cleanup"]["location"]

    # 启动时重试清理：残留目录被扫掉
    leftover = Path(body["cleanup"]["location"])
    leftover.mkdir(parents=True, exist_ok=True)
    (leftover / "migrated-payload.json").write_text("{}", encoding="utf-8")
    backup_module.retry_leftover_cleanup()
    assert not leftover.exists()


async def test_startup_cleanup_ignores_unrelated_dirs(tmp_path):
    """启动重试只清理本模块前缀的目录，不碰无关目录。"""
    from app import backup as backup_module

    unrelated = Path(tempfile.gettempdir()) / "not-offresume-restore"
    unrelated.mkdir(parents=True, exist_ok=True)
    (unrelated / "keep.txt").write_text("x", encoding="utf-8")
    try:
        backup_module.retry_leftover_cleanup()
        assert unrelated.exists(), "无关目录不得被启动清理删除"
    finally:
        shutil.rmtree(unrelated, ignore_errors=True)


# ---------------------------------------------------------------------------
# 日志脱敏：备份/恢复全程不落口令、API Key、业务正文
# ---------------------------------------------------------------------------


async def test_backup_restore_logs_contain_no_secrets(client, caplog):
    import logging

    await _setup_instance(client, password="target-pass-12")
    await client.post(
        "/api/model-configs",
        json={
            "name": "日志测试配置",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": "sk-log-sentinel-key-4455",
            "model_name": "log-model",
        },
    )
    passphrase = "log-sentinel-passphrase-1"
    backup_path = BACKUP_DIR / "log.offresume-backup"

    with caplog.at_level(logging.DEBUG):
        resp = await client.post(
            "/api/backup/create",
            json={"path": str(backup_path), "passphrase": passphrase, "confirmation": passphrase},
        )
        assert resp.status_code == 200, resp.text
        preview = await client.post(
            "/api/backup/preview",
            json={"path": str(backup_path), "passphrase": passphrase},
        )
        assert preview.status_code == 200
        restore = await client.post(
            "/api/backup/restore",
            json={"path": str(backup_path), "passphrase": passphrase},
        )
        assert restore.status_code == 200, restore.text

    text = caplog.text
    assert passphrase not in text, "备份口令不得出现在日志"
    assert "sk-log-sentinel-key-4455" not in text, "API Key 不得出现在日志"
    assert "日志测试配置" not in text, "业务正文不得出现在日志"
