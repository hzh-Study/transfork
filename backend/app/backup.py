"""加密全量备份与原子恢复（V2 工单 12）。

职责切分：
- 本模块：备份范围注册表、清单统计、备份文件格式（信封）、口令/完整性/
  格式/空间/关联完整性验证、受保护临时空间迁移、原子替换编排的纯逻辑。
- main.py：HTTP 路由编排（实例锁闸门由中间件统一处理）。

格式与分层（规格「加密、备份与恢复」+ 工单 12 验收）：
- 文件 = 明文信封（magic、format_version、created_at、内容范围清单、KDF 盐、
  载荷 SHA-256）+ 备份口令派生密钥加密的载荷（Fernet，自带 HMAC 完整性）。
- 载荷内：普通业务行（明文，恢复时用目标实例密码重新加密）、每条模型配置的
  API Key 密文（额外一层封装，密钥材料可由源实例密码推出——备份口令单独
  不能恢复模型密钥）、实例材料盐（password_salt，供恢复侧推导封装密钥）。
- 格式版本：当前 CURRENT_FORMAT_VERSION；更旧版本在临时空间迁移后可恢复，
  更新版本直接拒绝并提示升级。

口令派生（源实例密码 → API Key 封装密钥）：
- 与实例登录同源：scrypt(password, salt) 的 32 字节输出即 password_hash 原始
  字节；备份创建时从库内 password_hash 直接推出（创建侧不需要口令明文），
  恢复侧用户提供源实例密码后用文件内的 password_salt 重算推出。
- 再经 HMAC-SHA256 做域分离（info=offresume-backup-apikey-v1）后作 Fernet 密钥，
  避免与登录校验、KEK 派生共用同一密钥材料。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("offresume.backup")

MAGIC = "offresume-backup"
CURRENT_FORMAT_VERSION = 1
# 支持恢复的最旧格式版本（更旧的先迁移）；比当前更新的直接拒绝
MIN_MIGRATABLE_FORMAT_VERSION = 0

BACKUP_PASSPHRASE_MIN_LENGTH = 8

# 备份范围（全量，不支持选择性排除）：可迁移业务数据。
# 运行时状态（generation_tasks）与实例密码材料（instance_lock）永不入包。
# 后续工单新增业务表时在此追加（表, 分类）。
SCOPE_TABLES: tuple[tuple[str, str], ...] = (
    ("resume_versions", "简历"),
    ("current_resume", "简历"),
    ("resume_edit_history", "历史"),
    ("resume_source_files", "附件"),
    ("job_targets", "岗位目标"),
    ("model_configs", "模型配置"),
    ("optimization_records", "记录"),
    ("diagnosis_records", "记录"),
    ("matching_records", "记录"),
    ("ats_records", "记录"),
    ("risk_records", "记录"),
    ("career_entries", "职业档案"),
    ("career_entry_history", "职业档案"),
    ("career_entry_sources", "职业档案"),
    ("career_entry_references", "职业档案"),
    ("career_extract_candidates", "职业档案"),
    ("identity_fields", "身份资料"),
    ("custom_templates", "模板"),
    ("interview_records", "面试准备"),
    ("interview_questions", "面试准备"),
    ("interview_question_versions", "面试准备"),
    ("interview_edit_history", "面试准备"),
    ("job_documents", "求职文档"),
    ("job_document_history", "求职文档"),
)

# 载荷中 API Key 额外封装的域分离信息
_API_KEY_WRAP_INFO = b"offresume-backup-apikey-v1"


class BackupError(Exception):
    """备份/恢复管线的可观察错误：固定 error 码 + 中文文案，不携带业务内容。"""

    def __init__(self, error: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.error = error
        self.message = message
        self.status_code = status_code


# ---------------------------------------------------------------------------
# 口令与强度
# ---------------------------------------------------------------------------


def validate_backup_passphrase(passphrase: str, confirmation: str) -> None:
    """备份口令：两次一致 + 最低强度；口令永不入库、不写入备份文件。"""
    if passphrase != confirmation:
        raise BackupError(
            "backup_passphrase_mismatch",
            "两次输入的备份口令不一致。",
        )
    if len(passphrase) < BACKUP_PASSPHRASE_MIN_LENGTH:
        raise BackupError(
            "backup_passphrase_too_weak",
            f"备份口令至少 {BACKUP_PASSPHRASE_MIN_LENGTH} 个字符。",
        )


def derive_payload_key(passphrase: str, salt: str) -> bytes:
    """备份口令 + 盐 → Fernet 形态载荷密钥（与实例 KEK 域分离）。"""
    raw = hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=f"{salt}|offresume-backup-payload-v1".encode("ascii"),
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return base64.urlsafe_b64encode(raw)


def derive_api_key_wrap_key(password_hash_hex: str) -> bytes:
    """源实例密码材料（password_hash 原始字节）→ API Key 封装密钥（域分离）。"""
    raw = hmac.new(
        bytes.fromhex(password_hash_hex),
        _API_KEY_WRAP_INFO,
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(raw)


def derive_api_key_wrap_key_from_password(password: str, salt: str) -> bytes:
    """恢复侧：源实例密码 + 盐 → 与创建侧同源的 API Key 封装密钥。"""
    password_hash = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("ascii"),
        n=2**14,
        r=8,
        p=1,
    ).hex()
    return derive_api_key_wrap_key(password_hash)


# ---------------------------------------------------------------------------
# 备份范围清单（AC1）
# ---------------------------------------------------------------------------


async def build_inventory(session: AsyncSession) -> dict[str, Any]:
    """全量范围清单：每表行数 + 分类汇总；不含任何业务正文。"""
    from app.main import Base

    items: list[dict[str, Any]] = []
    category_totals: dict[str, int] = {}
    total = 0
    for table_name, category in SCOPE_TABLES:
        table = Base.metadata.tables[table_name]
        count = int((await session.execute(select(func.count()).select_from(table))).scalar_one())
        items.append({"table": table_name, "category": category, "count": count})
        category_totals[category] = category_totals.get(category, 0) + count
        total += count
    categories = [{"category": name, "count": count} for name, count in category_totals.items()]
    return {"scope": items, "categories": categories, "total_rows": total}


async def build_replacement_scope(session: AsyncSession) -> dict[str, Any]:
    """恢复前“将被替换的数据范围”（AC6）：备份范围 + 将被清空的运行时任务。

    实例密码材料（instance_lock）不属于替换范围：目标实例保留自身访问密码。
    """
    from app.main import GenerationTaskRow

    inventory = await build_inventory(session)
    task_count = int((await session.execute(select(func.count()).select_from(GenerationTaskRow))).scalar_one())
    scope = list(inventory["scope"]) + [{"table": "generation_tasks", "category": "运行时", "count": task_count}]
    total = inventory["total_rows"] + task_count
    return {"scope": scope, "total_rows": total}


# ---------------------------------------------------------------------------
# 数据导出 / 导入（经 ORM TypeDecorator 自动加解密）
# ---------------------------------------------------------------------------


async def export_rows(session: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    """导出全部范围表的行为明文字典（EncryptedText 列读出即明文）。

    model_configs.api_key_ciphertext 是部署密钥层，不进普通行——由调用方
    单独做额外封装后放入载荷 api_keys。
    """
    from app.main import Base

    rows: dict[str, list[dict[str, Any]]] = {}
    for table_name, _ in SCOPE_TABLES:
        table = Base.metadata.tables[table_name]
        result = await session.execute(select(table))
        table_rows: list[dict[str, Any]] = []
        for row in result.mappings():
            data = dict(row)
            if table_name == "model_configs":
                data.pop("api_key_ciphertext", None)
            table_rows.append(_json_safe(data))
        rows[table_name] = table_rows
    return rows


def _json_safe(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _json_unsafe(value: Any) -> Any:
    if isinstance(value, dict) and "__bytes__" in value:
        return base64.b64decode(value["__bytes__"])
    return value


def restore_rows_json(payload_rows: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """把载荷里的 JSON 安全行还原为可绑定 ORM 的行（bytes 还原）。"""
    return {
        table: [{k: _json_unsafe(v) for k, v in row.items()} for row in rows] for table, rows in payload_rows.items()
    }


# ---------------------------------------------------------------------------
# 备份文件格式
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_backup_file(
    *,
    passphrase: str,
    rows: dict[str, list[dict[str, Any]]],
    api_keys: dict[str, str],
    inventory: dict[str, Any],
    instance_material: dict[str, str],
    created_at: str | None = None,
    format_version: int = CURRENT_FORMAT_VERSION,
) -> bytes:
    """构造完整备份文件字节（信封 + 加密载荷）。

    - api_keys: config_id(str) → 额外封装后的 API Key 密文（Fernet(wrap_key)）。
    - instance_material: {"password_salt": ...}，恢复侧推导 wrap_key 用。
    - 载荷含 created_at/format_version/内容范围清单（AC2）。
    """
    salt = base64.urlsafe_b64encode(os.urandom(16)).decode("ascii")
    payload = {
        "created_at": created_at or _now_iso(),
        "format_version": format_version,
        "scope": inventory["scope"],
        "categories": inventory["categories"],
        "total_rows": inventory["total_rows"],
        "rows": rows,
        "api_keys": api_keys,
        "instance_material": instance_material,
    }
    payload_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    token = Fernet(derive_payload_key(passphrase, salt)).encrypt(payload_bytes)
    envelope = {
        "magic": MAGIC,
        "format_version": format_version,
        "created_at": payload["created_at"],
        "scope": inventory["scope"],
        "categories": inventory["categories"],
        "total_rows": inventory["total_rows"],
        "kdf_salt": salt,
        "payload_sha256": hashlib.sha256(token).hexdigest(),
        "payload": base64.b64encode(token).decode("ascii"),
    }
    return json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def read_envelope(data: bytes) -> dict[str, Any]:
    """读明文信封；结构损坏/魔法不对 → backup_file_invalid。"""
    try:
        envelope = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BackupError("backup_file_invalid", "备份文件已损坏或不是有效备份。") from error
    if not isinstance(envelope, dict) or envelope.get("magic") != MAGIC:
        raise BackupError("backup_file_invalid", "备份文件已损坏或不是有效备份。")
    for key in ("format_version", "kdf_salt", "payload_sha256", "payload"):
        if key not in envelope:
            raise BackupError("backup_file_invalid", "备份文件已损坏或不是有效备份。")
    return envelope


def check_format_compatibility(envelope: dict[str, Any]) -> None:
    """较新格式拒绝恢复并提示升级（AC8）；更旧的放行去迁移。"""
    version = int(envelope["format_version"])
    if version > CURRENT_FORMAT_VERSION:
        raise BackupError(
            "backup_format_too_new",
            f"该备份由更新版本的应用创建（格式 v{version}），请升级应用后再恢复。",
        )
    if version < MIN_MIGRATABLE_FORMAT_VERSION:
        raise BackupError(
            "backup_format_unsupported",
            f"该备份格式过旧（v{version}），无法迁移恢复。",
        )


def decrypt_payload(envelope: dict[str, Any], passphrase: str) -> dict[str, Any]:
    """完整性（SHA-256）→ 口令解密；区分损坏与口令错误（AC5/AC12）。"""
    token = base64.b64decode(envelope["payload"], validate=True)
    digest = hashlib.sha256(token).hexdigest()
    if not hmac.compare_digest(digest, str(envelope["payload_sha256"])):
        raise BackupError("backup_file_invalid", "备份文件已损坏或被篡改。")
    try:
        payload_bytes = Fernet(derive_payload_key(passphrase, envelope["kdf_salt"])).decrypt(token)
    except InvalidToken as error:
        raise BackupError("backup_passphrase_invalid", "备份口令不正确。") from error
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BackupError("backup_file_invalid", "备份文件已损坏或被篡改。") from error
    if not isinstance(payload, dict) or "rows" not in payload:
        raise BackupError("backup_file_invalid", "备份文件已损坏或被篡改。")
    return payload


def migrate_payload(payload: dict[str, Any], envelope: dict[str, Any]) -> dict[str, Any]:
    """旧格式载荷迁移到当前格式（解密后进行；调用方在临时空间落盘验证）。

    v0（最旧）：载荷只有 rows/api_keys/instance_material，缺少 created_at 与
    内容范围清单；迁移时从信封补齐元数据，范围清单按实际行数重新计算，
    format_version 重写为当前版本。
    """
    version = int(payload.get("format_version", envelope.get("format_version", CURRENT_FORMAT_VERSION)))
    if version == CURRENT_FORMAT_VERSION:
        return payload
    migrated = dict(payload)
    migrated.setdefault("created_at", envelope.get("created_at") or _now_iso())
    rows = migrated.get("rows") or {}
    # 范围清单缺失 → 按实际行数计算（v0 没有 manifest）
    scope = [
        {"table": table_name, "category": category, "count": len(rows.get(table_name, []))}
        for table_name, category in SCOPE_TABLES
    ]
    migrated["scope"] = scope
    category_totals: dict[str, int] = {}
    for item in scope:
        category_totals[item["category"]] = category_totals.get(item["category"], 0) + item["count"]
    migrated["categories"] = [{"category": name, "count": count} for name, count in category_totals.items()]
    migrated["total_rows"] = sum(item["count"] for item in scope)
    migrated.setdefault("api_keys", {})
    migrated.setdefault("instance_material", {})
    migrated["format_version"] = CURRENT_FORMAT_VERSION
    return migrated


# ---------------------------------------------------------------------------
# 关联完整性（AC5）：载荷内引用必须自洽，恢复前验证
# ---------------------------------------------------------------------------

# (子表, 引用列, 父表)；NULL 引用放行；父表在载荷中必须存在对应 id
_RELATIONS: tuple[tuple[str, str, str], ...] = (
    ("job_targets", "resume_id", "resume_versions"),
    ("resume_edit_history", "resume_id", "resume_versions"),
    ("resume_source_files", "resume_id", "resume_versions"),
    ("ats_records", "resume_id", "resume_versions"),
    ("optimization_records", "resume_id", "resume_versions"),
    ("diagnosis_records", "resume_id", "resume_versions"),
    ("matching_records", "resume_id", "resume_versions"),
    ("matching_records", "job_target_id", "job_targets"),
    ("optimization_records", "job_target_id", "job_targets"),
    # V2 兄弟工单表（03/04/05/07/08/09/10）的引用关系
    ("risk_records", "resume_id", "resume_versions"),
    ("career_extract_candidates", "resume_id", "resume_versions"),
    ("career_entry_history", "entry_id", "career_entries"),
    ("career_entry_sources", "entry_id", "career_entries"),
    ("career_entry_sources", "resume_id", "resume_versions"),
    ("career_entry_references", "entry_id", "career_entries"),
    ("career_entry_references", "ref_id", "career_entries"),
    ("interview_records", "resume_id", "resume_versions"),
    ("interview_questions", "record_id", "interview_records"),
    ("interview_question_versions", "question_id", "interview_questions"),
    ("interview_edit_history", "record_id", "interview_records"),
    ("interview_edit_history", "question_id", "interview_questions"),
    ("job_documents", "resume_id", "resume_versions"),
    ("job_document_history", "document_id", "job_documents"),
)


def validate_relational_integrity(payload: dict[str, Any]) -> None:
    rows = payload.get("rows", {})
    if not isinstance(rows, dict):
        raise BackupError("backup_payload_invalid", "备份内容不完整，恢复已中止。")
    # 范围表必须齐全（全量备份语义）
    for table_name, _ in SCOPE_TABLES:
        if table_name not in rows:
            raise BackupError("backup_payload_invalid", "备份内容不完整，恢复已中止。")
    # manifest 计数与实际行数一致（防篡改/截断）
    for item in payload.get("scope", []):
        table_name = item.get("table")
        if table_name in rows and int(item.get("count", -1)) != len(rows[table_name]):
            raise BackupError("backup_payload_invalid", "备份内容不完整，恢复已中止。")
    for child, column, parent in _RELATIONS:
        parent_ids = {row.get("id") for row in rows.get(parent, [])}
        for row in rows.get(child, []):
            ref = row.get(column)
            if ref is None:
                continue
            if ref not in parent_ids:
                raise BackupError(
                    "backup_relational_integrity_failed",
                    "备份内数据关联不完整，恢复已中止；目标实例数据未改动。",
                )


# ---------------------------------------------------------------------------
# 空间检查（AC5/AC12）
# ---------------------------------------------------------------------------


def check_free_space(path: str, required_bytes: int) -> None:
    """目标/临时目录可用空间不足 → backup_space_insufficient。"""
    target = Path(path)
    check_dir = target if target.is_dir() else target.parent
    try:
        free = shutil.disk_usage(check_dir).free
    except OSError as error:
        raise BackupError("backup_path_invalid", "备份路径不可用。") from error
    if free < required_bytes:
        raise BackupError(
            "backup_space_insufficient",
            "磁盘可用空间不足，操作已中止；现有数据未改动。",
        )


def estimate_required_bytes(payload: dict[str, Any]) -> int:
    """载荷明文体积 + 余量，作为临时空间/目标空间的最低需求估算。"""
    size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    return size + size // 4 + 64 * 1024


# ---------------------------------------------------------------------------
# 受保护临时空间（AC7）
# ---------------------------------------------------------------------------


def make_protected_temp_dir() -> str:
    """创建仅当前用户可访问的临时工作目录（迁移在其中进行）。"""
    path = tempfile.mkdtemp(prefix="offresume-restore-")
    try:
        os.chmod(path, 0o700)
    except OSError:  # 平台不支持时尽力而为，不阻断
        pass
    return path


def write_migrated_payload(temp_dir: str, payload: dict[str, Any]) -> str:
    """把迁移后的载荷写入临时空间（恢复读取的唯一明文落盘点）。"""
    file_path = os.path.join(temp_dir, "migrated-payload.json")
    fd = os.open(file_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return file_path


def cleanup_temp_dir(temp_dir: str) -> str | None:
    """清理临时目录；失败返回 None 并由调用方记录位置（AC12：显示状态与位置）。

    返回 None 表示清理成功；返回目录路径表示清理失败（保留位置信息）。
    """
    try:
        shutil.rmtree(temp_dir, ignore_errors=False)
        return None
    except OSError:
        logger.warning("恢复临时目录清理失败，位置：%s", temp_dir)
        return temp_dir


def retry_leftover_cleanup() -> None:
    """启动时重试清理上次残留的恢复临时目录（AC12/规格：下次启动重试）。

    只处理本模块约定前缀的目录；单个失败只记录位置，不阻断启动。
    """
    root = Path(tempfile.gettempdir())
    try:
        candidates = sorted(root.glob("offresume-restore-*"))
    except OSError:
        return
    for path in candidates:
        if not path.is_dir():
            continue
        try:
            shutil.rmtree(path)
            logger.info("已清理残留恢复临时目录：%s", path.name)
        except OSError:
            logger.warning("启动重试清理恢复临时目录失败，位置：%s", path)


def check_insertable(rows: dict[str, list[dict[str, Any]]]) -> None:
    """替换前校验载荷行与表结构对齐：缺非空列/未知列 → 拒绝（目标不动）。

    未知列可能是篡改或格式漂移；缺非空且无默认的列会在 INSERT 时报错，
    提前给出可观察的 backup_payload_invalid 而不是 500。
    """
    from app.main import Base

    for table_name, table_rows in rows.items():
        table = Base.metadata.tables.get(table_name)
        if table is None:
            raise BackupError("backup_payload_invalid", "备份内容不完整，恢复已中止。")
        columns = table.columns
        for row in table_rows:
            for key in row:
                if key not in columns:
                    raise BackupError("backup_payload_invalid", "备份内容不完整，恢复已中止。")
            for column in columns:
                if column.name in row:
                    continue
                if column.nullable or column.default is not None or column.primary_key:
                    continue
                raise BackupError("backup_payload_invalid", "备份内容不完整，恢复已中止。")
