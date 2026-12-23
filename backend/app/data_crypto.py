"""应用级字段加密与升级迁移（V2 工单 02）。

设计（ADR-0003 信封加密）：
- 字段数据密钥（DEK）随机生成，由实例密码派生的密钥加密密钥（KEK）封装后
  存入 instance_lock.data_key_wrapped；没有实例密码无法从库内材料恢复 DEK。
- 业务正文列经 EncryptedText / EncryptedBytes TypeDecorator 在 ORM 绑定/结果
  两侧自动加解密，路由与 worker 无需逐点插层。
- 进程内只暂存 DEK：锁定、自动锁定、销毁、进程重启（lifespan 进出）都会清空；
  KEK 只在解锁/设置密码的调用栈内短暂存在，不落内存全局。
- 未设置实例密码的 V1 实例保持明文直写（plaintext mode）；设置密码即关门，
  由迁移把存量业务列单事务加密，失败整体回滚、可重试，期间闸门拒绝读写。
"""

from __future__ import annotations

import base64
import hashlib
import logging
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import LargeBinary, Text
from sqlalchemy.engine import Connection
from sqlalchemy.types import TypeDecorator

from app.file_import import MAX_IMPORT_BYTES

logger = logging.getLogger("offresume.encryption")

# 密文标记：区分“已加密”与“V1 明文”，迁移据此跳过已处理行，解密据此识别密文。
CIPHER_PREFIX = "ENC1$"
CIPHER_PREFIX_BYTES = b"ENC1$"

# KEK 派生盐与密码校验 scrypt 的盐做域分离：同一密码派生出不同用途的密钥。
_KEK_SALT_INFO = "offresume-data-key-v1"

_data_key: bytes | None = None
_fernet: Fernet | None = None
_plaintext_mode = True  # V1（未设置实例密码）语义：业务列明文直写直读


class DataKeyUnavailableError(RuntimeError):
    """密钥材料不可用时的统一错误：消息固定文案，不携带任何业务内容。"""


def set_data_key(dek: bytes) -> None:
    global _data_key, _fernet
    _data_key = dek
    _fernet = Fernet(dek)


def clear_data_key() -> None:
    """清除进程内密钥材料（锁定/重启/销毁共用）。"""
    global _data_key, _fernet
    _data_key = None
    _fernet = None


def get_data_key() -> bytes | None:
    return _data_key


def has_data_key() -> bool:
    return _data_key is not None


def set_plaintext_mode(enabled: bool) -> None:
    global _plaintext_mode
    _plaintext_mode = enabled


def derive_kek(password: str, salt: str) -> bytes:
    """从实例密码派生 Fernet 形态的 KEK（与密码校验哈希域分离）。"""
    raw = hashlib.scrypt(
        password.encode("utf-8"),
        salt=f"{salt}|{_KEK_SALT_INFO}".encode("ascii"),
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return base64.urlsafe_b64encode(raw)


def _instance() -> Fernet:
    if _fernet is None:
        raise DataKeyUnavailableError("数据加密密钥不可用（实例未解锁）。")
    return _fernet


def protect_text(value: str | None, key: bytes | None = None) -> str | None:
    """明文 → 密文（已带前缀的值原样保留，避免双重加密）。"""
    if value is None:
        return None
    if value.startswith(CIPHER_PREFIX):
        return value
    if key is not None:
        return CIPHER_PREFIX + Fernet(key).encrypt(value.encode("utf-8")).decode("ascii")
    if _data_key is not None:
        return CIPHER_PREFIX + _instance().encrypt(value.encode("utf-8")).decode("ascii")
    if _plaintext_mode:
        return value
    raise DataKeyUnavailableError("数据加密密钥不可用（实例未解锁）。")


def reveal_text(value: str | None) -> str | None:
    """密文 → 明文；密钥缺失时原样返回密文（绝不回明文，读取被闸门拦截）。"""
    if value is None or not value.startswith(CIPHER_PREFIX):
        return value
    if _data_key is None:
        return value
    try:
        return _instance().decrypt(value[len(CIPHER_PREFIX) :].encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError) as error:
        raise DataKeyUnavailableError("存储的加密数据无法解密。") from error


def protect_bytes(value: bytes | bytearray | None, key: bytes | None = None) -> bytes | None:
    if value is None:
        return None
    raw = bytes(value)
    if raw.startswith(CIPHER_PREFIX_BYTES):
        return raw
    if key is not None:
        return CIPHER_PREFIX_BYTES + Fernet(key).encrypt(raw)
    if _data_key is not None:
        return CIPHER_PREFIX_BYTES + _instance().encrypt(raw)
    if _plaintext_mode:
        return raw
    raise DataKeyUnavailableError("数据加密密钥不可用（实例未解锁）。")


def reveal_bytes(value: bytes | bytearray | None) -> bytes | None:
    if value is None:
        return None
    raw = bytes(value)
    if not raw.startswith(CIPHER_PREFIX_BYTES):
        return raw
    if _data_key is None:
        return raw
    try:
        return _instance().decrypt(raw[len(CIPHER_PREFIX_BYTES) :])
    except (InvalidToken, UnicodeError) as error:
        raise DataKeyUnavailableError("存储的加密数据无法解密。") from error


class EncryptedText(TypeDecorator):
    """文本列 ORM 侧透明加解密：绑定时加密（V1 明文模式直写），读取时解密。"""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return protect_text(value)

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        return reveal_text(value)


class EncryptedBytes(TypeDecorator):
    """二进制列（导入源文件字节）ORM 侧透明加解密。"""

    impl = LargeBinary(MAX_IMPORT_BYTES)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return protect_bytes(value)

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        return reveal_bytes(value)


# 加密迁移清单：全部业务正文列（工单 02 验收 1/5 的覆盖面）。
# 仅列“从不参与 SQL 过滤/排序/唯一约束”的内容列；标签枚举列（job_category、
# parse_status、error_category、source_kind 等）与数值/时间戳列保持明文。
ENC_TEXT_TARGETS: tuple[tuple[str, str], ...] = (
    ("model_configs", "name"),
    ("model_configs", "base_url"),
    ("model_configs", "model_name"),
    ("model_configs", "consented_base_url"),
    ("diagnosis_records", "input_snapshot"),
    ("diagnosis_records", "diagnosis_json"),
    ("matching_records", "input_snapshot"),
    ("matching_records", "target_snapshot"),
    ("matching_records", "matching_json"),
    ("optimization_records", "input_snapshot"),
    ("optimization_records", "output_text"),
    ("optimization_records", "suggestion_states"),
    ("optimization_records", "target_snapshot"),
    ("generation_tasks", "input_snapshot"),
    ("generation_tasks", "operation_params"),
    ("generation_tasks", "output_text"),
    ("generation_tasks", "record_json"),
    ("current_resume", "raw_text"),
    ("current_resume", "parsed_json"),
    ("current_resume", "parse_error"),
    ("resume_versions", "name"),
    ("resume_versions", "target_role"),
    ("resume_versions", "industry"),
    ("resume_versions", "company"),
    ("resume_versions", "raw_text"),
    ("resume_versions", "parsed_json"),
    ("resume_versions", "parse_error"),
    ("resume_versions", "profile_source_snapshot"),
    ("resume_edit_history", "summary"),
    ("resume_edit_history", "state_json"),
    ("resume_source_files", "filename"),
    ("job_targets", "position_name"),
    ("job_targets", "jd"),
    ("job_targets", "company"),
    ("ats_records", "input_snapshot"),
    ("ats_records", "analysis_json"),
    ("ats_records", "source_name"),
    ("ats_records", "remediation_states"),
    ("career_entries", "title"),
    ("career_entries", "body"),
    ("career_entries", "time_start"),
    ("career_entries", "time_end"),
    ("career_entries", "org"),
    ("career_entries", "tags"),
    ("career_entries", "source_note"),
    ("career_entries", "evidence"),
    ("career_entry_history", "summary"),
    ("career_entry_history", "state_json"),
    ("career_entry_sources", "source_name"),
    ("career_entry_sources", "note"),
    ("career_entry_references", "ref_label"),
    ("interview_records", "input_snapshot"),
    ("interview_records", "target_snapshot"),
    ("interview_records", "generation_params"),
    ("interview_records", "advice_original"),
    ("interview_records", "advice_current"),
    ("interview_question_versions", "content"),
    ("interview_edit_history", "summary"),
    ("interview_edit_history", "restore_state"),
    ("career_extract_candidates", "title"),
    ("career_extract_candidates", "body"),
    ("career_extract_candidates", "time_start"),
    ("career_extract_candidates", "time_end"),
    ("career_extract_candidates", "org"),
    ("career_extract_candidates", "tags"),
    ("career_extract_candidates", "source_note"),
    ("career_extract_candidates", "source_text"),
    ("job_documents", "title"),
    ("job_documents", "purpose"),
    ("job_documents", "input_snapshot"),
    ("job_documents", "raw_output"),
    ("job_documents", "content"),
    ("job_documents", "operation_params"),
    ("job_documents", "target_snapshot"),
    ("job_documents", "verify_states"),
    ("job_document_history", "summary"),
    ("job_document_history", "state_json"),
)
ENC_BYTES_TARGETS: tuple[tuple[str, str], ...] = (("resume_source_files", "content"),)

# 现存库中仍是 VARCHAR 的密文目标列：迁移前统一放宽到 TEXT（密文比明文长）。
WIDEN_TEXT_TARGETS: tuple[tuple[str, str], ...] = (
    ("model_configs", "name"),
    ("model_configs", "base_url"),
    ("model_configs", "model_name"),
    ("model_configs", "consented_base_url"),
    ("resume_versions", "name"),
    ("resume_versions", "target_role"),
    ("resume_versions", "industry"),
    ("resume_versions", "company"),
    ("resume_edit_history", "summary"),
    ("resume_source_files", "filename"),
    ("job_targets", "position_name"),
    ("job_targets", "company"),
    ("ats_records", "source_name"),
)

_PLAINTEXT_TYPES = frozenset({"text", "mediumtext", "longtext"})


async def widen_encrypted_columns(conn: Connection) -> None:
    """把仍为 VARCHAR 的密文目标列放宽到 TEXT；删掉 name 的旧唯一索引。

    明文唯一性改由应用层在解密后比对（密文带随机 IV，库内唯一约束不再等价）。
    幂等：列已是 TEXT、索引不存在时跳过。
    """
    index_row = (
        await conn.exec_driver_sql(
            "SELECT COUNT(*) FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND table_name = 'model_configs' AND index_name = 'name'"
        )
    ).first()
    if index_row is not None and int(index_row[0]) > 0:
        await conn.exec_driver_sql("ALTER TABLE model_configs DROP INDEX name")
    for table, column in WIDEN_TEXT_TARGETS:
        col_row = (
            await conn.exec_driver_sql(
                "SELECT DATA_TYPE, IS_NULLABLE FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s",
                (table, column),
            )
        ).first()
        if col_row is None:
            continue
        data_type, is_nullable = str(col_row[0]).lower(), str(col_row[1])
        if data_type in _PLAINTEXT_TYPES:
            continue
        nullability = "NULL" if is_nullable == "YES" else "NOT NULL"
        await conn.exec_driver_sql(f"ALTER TABLE {table} MODIFY {column} TEXT {nullability}")


async def encrypt_rows(conn: Connection) -> int:
    """单事务内把清单中所有明文行就地加密；已带前缀的行跳过（幂等）。

    行级幂等 + 单事务：中断即整体回滚（库内不出现混合状态），重试从头再跑。
    返回本次实际加密的单元格数。
    """
    if _data_key is None:
        raise DataKeyUnavailableError("数据加密密钥不可用（实例未解锁）。")
    key = _data_key
    changed = 0
    for table, column in ENC_TEXT_TARGETS:
        rows = (await conn.exec_driver_sql(f"SELECT id, {column} FROM {table}")).fetchall()
        for row_id, value in rows:
            if value is None or str(value).startswith(CIPHER_PREFIX):
                continue
            protected = CIPHER_PREFIX + Fernet(key).encrypt(str(value).encode("utf-8")).decode("ascii")
            await conn.exec_driver_sql(
                f"UPDATE {table} SET {column} = %s WHERE id = %s",
                (protected, row_id),
            )
            changed += 1
    for table, column in ENC_BYTES_TARGETS:
        rows = (await conn.exec_driver_sql(f"SELECT id, {column} FROM {table}")).fetchall()
        for row_id, value in rows:
            if value is None:
                continue
            raw = bytes(value)
            if raw.startswith(CIPHER_PREFIX_BYTES):
                continue
            protected = CIPHER_PREFIX_BYTES + Fernet(key).encrypt(raw)
            await conn.exec_driver_sql(
                f"UPDATE {table} SET {column} = %s WHERE id = %s",
                (protected, row_id),
            )
            changed += 1
    return changed
