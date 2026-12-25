from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Literal, NamedTuple
from urllib.parse import quote

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, String, Text, delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app import backup as backup_module
from app import data_crypto, log_scrub, profile_generate
from app.ats_layout import analyze_with_layout, source_mismatch_hint
from app.ats_rules import analyze_text_ats
from app.career_extract import extract_profile_candidates
from app.data_crypto import EncryptedBytes, EncryptedText
from app.export_documents import (
    ats_document_blocks,
    blocks_from_text,
    blocks_to_markdown,
    blocks_to_text,
    build_document,
    document_blocks,
    interview_handbook_blocks,
    meta_blocks,
    optimization_report_blocks,
)
from app.file_import import MAX_IMPORT_BYTES, ImportFileError, extract_resume_text
from app.identity import (
    IDENTITY_FIELD_KINDS,
    IdentityField,
    build_identity_snapshot,
    kind_label,
    mask_direct_identity_patterns,
    release_identity_fields,
)
from app.job_documents import (
    DOC_TYPE_LABELS,
    DOC_TYPES,
    DocScenarioError,
    build_job_document_snapshot,
    extract_job_document,
    job_document_export_blocks,
    job_document_system_instruction,
    render_job_document_export_text,
    validate_scenario,
)
from app.risk_rules import analyze_risks
from app.template_rules import (
    TemplateRuleError,
    build_export_definition,
    parse_import_file,
    scan_sensitive_content,
    template_diff,
    validate_template_definition,
)

log_scrub.install()  # 工单 02：日志脱敏工厂，进程内先于任何日志记录安装

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume?charset=utf8mb4",
)
engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)

_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def spawn_background_task(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


async def stop_background_tasks() -> None:
    tasks = tuple(_BACKGROUND_TASKS)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def encryption_fernet() -> Fernet:
    material = os.getenv("OFFRESUME_ENCRYPTION_KEY")
    if not material:
        raise RuntimeError(
            "OFFRESUME_ENCRYPTION_KEY is required to decrypt model credentials; "
            'create one with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
        )
    try:
        return Fernet(material.encode("ascii"))
    except (ValueError, UnicodeError) as error:
        raise RuntimeError(
            "OFFRESUME_ENCRYPTION_KEY is invalid; regenerate or restore the deployment key material."
        ) from error


def encrypt_api_key(api_key: str) -> str:
    return encryption_fernet().encrypt(api_key.encode("utf-8")).decode("ascii")


def decrypt_api_key(ciphertext: str) -> str:
    try:
        return encryption_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError) as error:
        raise RuntimeError(
            "Stored model credential cannot be decrypted; restore the original local encryption key or replace the API Key."
        ) from error


def task_timeout_seconds() -> float:
    """任务级模型响应超时（秒）。规格 US65：超时由部署环境配置。默认 120。"""
    raw = os.getenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "120")
    try:
        value = float(raw)
    except ValueError:
        return 120.0
    return value if value > 0 else 120.0


def sse_poll_iterations() -> int:
    """SSE 轮询窗口与 task_timeout_seconds 对齐（每拍 0.25 秒）。"""
    return max(1, int(task_timeout_seconds() / 0.25))


class Base(DeclarativeBase):
    pass


class ModelConfigRow(Base):
    __tablename__ = "model_configs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # 名称/地址/模型名属业务配置内容（工单 02）：库内密文，明文唯一性由应用层
    # 解密后比对（密文带随机 IV，库内唯一约束对明文不再等价）。
    name: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    base_url: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # API Key 继续走部署密钥 Fernet（ADR-0003：与字段密文不同层，见工单 12 备份语义）
    api_key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    model_name: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    is_selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    config_revision: Mapped[int] = mapped_column(nullable=False, default=1)
    consented_base_url: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 工单 11 AC5/US233：连通性测试只保存成功/失败状态与时间，不保存响应正文或 API Key
    connectivity_tested_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    connectivity_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # 工单 12：恢复时 API Key 不可恢复 → 标为需重新配置（US199：保留非敏感配置但禁发任务）
    api_key_reconfigure_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ModelConfigInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    base_url: str = Field(min_length=1, max_length=2048)
    model_name: str = Field(min_length=1, max_length=256)
    api_key: str | None = Field(default=None, max_length=4096)


class EntryOptimizationInput(BaseModel):
    resume_id: int | None = None
    raw_revision: int
    section_type: str
    entry_index: int
    entry_text: str = Field(min_length=1, max_length=50_000)
    additional_request: str = Field(default="", max_length=10_000)
    # 自我评价优化的目标岗位（工单 07 第 12 条）：预填岗位目标职位名称；
    # 用户可编辑或清空，清空（不提供）时快照不带目标、走通用表达
    target_position: str | None = Field(default=None, max_length=200)
    # 岗位类别覆盖 + 优化强度（工单 09）：不提供时分别取版本默认类别与中度
    job_category: str | None = Field(default=None, max_length=40)
    strength: str | None = Field(default=None, max_length=10)
    allow_identity_info: bool = False
    config_id: int


class FullResumePolishInput(BaseModel):
    resume_id: int | None = None
    raw_revision: int
    allow_identity_info: bool = False
    job_category: str | None = Field(default=None, max_length=40)
    strength: str | None = Field(default=None, max_length=10)
    config_id: int


class FullResumePreviewInput(BaseModel):
    resume_id: int | None = None
    raw_revision: int
    allow_identity_info: bool = False
    config_id: int


class DiagnosisRecordRow(Base):
    __tablename__ = "diagnosis_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resume_id: Mapped[int | None] = mapped_column(nullable=True)
    raw_revision: Mapped[int] = mapped_column(nullable=False)
    structure_revision: Mapped[int] = mapped_column(nullable=False)
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    diagnosis_json: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    config_revision: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class DiagnosisInput(BaseModel):
    resume_id: int | None = None
    raw_revision: int
    config_id: int
    structure_revision: int = 1
    allow_identity_info: bool = False


class DiagnosisPreviewInput(DiagnosisInput):
    pass


class MatchingRecordRow(Base):
    """匹配记录（GLOSSARY「匹配记录」）：一次成功匹配分析的独立记录。

    保存创建时的简历版本（resume_id + raw/structure revision）、岗位目标快照
    （target_snapshot）与外发输入快照；job_target_id 绑定列供工单 07 的
    动态级联（删除影响计数、取消在途任务、级联删除）自动发现，无需改其端点。
    后续简历输入或岗位目标变更只在读取时标记旧内容，不改写快照。
    """

    __tablename__ = "matching_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resume_id: Mapped[int | None] = mapped_column(nullable=True)
    job_target_id: Mapped[int] = mapped_column(nullable=False)
    raw_revision: Mapped[int] = mapped_column(nullable=False)
    structure_revision: Mapped[int] = mapped_column(nullable=False)
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    target_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    matching_json: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    config_revision: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class MatchingInput(BaseModel):
    """岗位匹配任务输入（工单 08）：显式选择一个已保存岗位目标，不设全局当前目标。"""

    resume_id: int | None = None
    raw_revision: int
    config_id: int
    structure_revision: int = 1
    allow_identity_info: bool = False
    job_target_id: int


class MatchingPreviewInput(MatchingInput):
    pass


class TargetedOptimizationInput(MatchingInput):
    """岗位定向优化任务输入（工单 10）：显式选择已保存岗位目标（不要求先有匹配记录）。

    岗位类别与优化强度：缺省用简历版本默认（强度缺省中度），本次可覆盖；
    覆盖只固化进任务参数，不写回版本默认（工单 09 的接缝）。
    """

    job_category: str | None = None
    strength: str | None = None


class TargetedOptimizationPreviewInput(TargetedOptimizationInput):
    pass


class OptimizationRecordRow(Base):
    __tablename__ = "optimization_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resume_id: Mapped[int | None] = mapped_column(nullable=True)
    operation_type: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_revision: Mapped[int] = mapped_column(nullable=False)
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    output_text: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    config_revision: Mapped[int] = mapped_column(nullable=False)
    structure_revision: Mapped[int] = mapped_column(nullable=False, default=1)
    # 工单 04：建议处理状态独立保存在记录上（JSON：suggestion_id → {state, decided_at}）；
    # input_snapshot / output_text 等原始内容保持不可变。
    suggestion_states: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 本记录最近一次写入后的结构版本（ADR-0002 structure_revision）；
    # 用于区分“结构变化仅来自本记录的接受写入”与“外部编辑/重解析/回退”。
    applied_structure_revision: Mapped[int | None] = mapped_column(nullable=True)
    # 工单 10：岗位定向优化记录（operation_type="targeted_optimization"）绑定岗位目标
    # 与创建时目标快照；job_target_id 绑定列供 07 的动态级联（删除影响计数、
    # 取消在途任务、级联删除）自动发现，无需改其端点。其余优化记录两列为 NULL。
    job_target_id: Mapped[int | None] = mapped_column(nullable=True)
    target_snapshot: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class GenerationTaskRow(Base):
    __tablename__ = "generation_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resume_id: Mapped[int | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="created")
    raw_revision: Mapped[int] = mapped_column(nullable=False)
    config_id: Mapped[int] = mapped_column(nullable=False)
    config_revision: Mapped[int] = mapped_column(nullable=False)
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    operation_params: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    output_text: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(128), nullable=True)
    record_json: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    result_deleted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    terminal_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # 匹配任务绑定岗位目标（工单 08）：07 的动态级联按此列发现并取消/删除在途任务
    job_target_id: Mapped[int | None] = mapped_column(nullable=True)


# 可被 7 日保留期清理的终态（succeeded / created / running 永不清理，见 purge_expired_tasks）
PURGEABLE_TERMINAL_STATUSES = ("failed", "cancelled", "timeout")


def set_task_status(task: GenerationTaskRow, status: str) -> None:
    """统一写入 generation_tasks.status；进入可清理终态时记录保留期起算点。

    所有终态写入点（failed 各分支、cancelled、timeout、result_deleted）都必须
    经过本函数，避免漏写 terminal_at 导致任务永远无法被清理。
    """
    task.status = status
    if status in PURGEABLE_TERMINAL_STATUSES:
        task.terminal_at = datetime.now(timezone.utc).isoformat()
    elif status == "result_deleted":
        now = datetime.now(timezone.utc).isoformat()
        task.terminal_at = now
        # 删除结果的时间戳独立维护：清理判定以 result_deleted_at 为准
        task.result_deleted_at = task.result_deleted_at or now


class ResumeRow(Base):
    """MVP 单简历遗留表：仅在 V1 启动迁移中读取；迁移成功后行被移走，不再写入。"""

    __tablename__ = "current_resume"

    id: Mapped[int] = mapped_column(primary_key=True)
    raw_text: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    parsed_json: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    parse_status: Mapped[str] = mapped_column(String(24), nullable=False, default="not_parsed")
    parse_error: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    raw_revision: Mapped[int] = mapped_column(default=1, nullable=False)
    structure_revision: Mapped[int] = mapped_column(default=1, nullable=False)
    parsed_from_raw_revision: Mapped[int] = mapped_column(default=0, nullable=False)


# 岗位类别：V1 固定七类 + 通用（GLOSSARY「岗位类别」；规则内容属切片 4）
JOB_CATEGORIES = ("前端开发", "后端开发", "产品经理", "运营", "设计", "市场", "人事行政", "通用")

# 优化强度：轻度/中度/深度，默认中度（GLOSSARY「优化强度」；工单 09）
OPTIMIZATION_STRENGTHS = ("轻度", "中度", "深度")
DEFAULT_OPTIMIZATION_STRENGTH = "中度"

# 内置只读规则包（工单 09 第 2 条）：V1 固定集合，不推断类别、不支持自定义/组合。
# 只调整关注重点、专业词汇与表达逻辑；事实边界由优化提示的基础文案固定约束，
# 规则本身不得引入输入中没有依据的事实、数字、时间、技能或成果。
JOB_RULE_PACKS: dict[str, str] = {
    "通用": (
        "关注经历的完整性与「动作-任务-结果」结构；使用通用职场词汇；"
        "沿用输入原有的表达逻辑组织内容，不偏向特定岗位术语。"
    ),
    "前端开发": (
        "关注界面实现、交互体验、前端性能与工程质量相关描述；"
        "优先采用前端领域常见表述（如组件、渲染、响应式、浏览器兼容、构建等，仅围绕输入已出现的内容使用）；"
        "表达以技术实现与用户可见效果为主线。"
    ),
    "后端开发": (
        "关注服务端职责、系统稳定性、数据与接口相关描述；"
        "优先采用后端领域常见表述（如接口、数据存储、并发、性能优化、可观测性等，仅围绕输入已出现的内容使用）；"
        "表达以架构职责与交付结果为主线。"
    ),
    "产品经理": (
        "关注需求分析、方案权衡与推动落地相关描述；"
        "优先采用产品领域常见表述（如需求、方案、优先级、复盘等，仅围绕输入已出现的内容使用）；"
        "表达以问题-方案-结果为主线。"
    ),
    "运营": (
        "关注用户增长、活动执行与数据反馈相关描述；"
        "优先采用运营领域常见表述（如渠道、转化、留存、活动等，仅围绕输入已出现的内容使用）；"
        "表达以动作-规模-结果为主线。"
    ),
    "设计": (
        "关注设计过程、用户研究与交付物相关描述；"
        "优先采用设计领域常见表述（如原型、视觉、可用性、设计系统等，仅围绕输入已出现的内容使用）；"
        "表达以问题-设计决策-成果为主线。"
    ),
    "市场": (
        "关注品牌传播、市场活动与效果评估相关描述；"
        "优先采用市场领域常见表述（如传播、投放、声量、转化等，仅围绕输入已出现的内容使用）；"
        "表达以目标-执行-效果为主线。"
    ),
    "人事行政": (
        "关注招聘、员工关系与行政事务相关描述；"
        "优先采用人事行政领域常见表述（如招聘、入职、考勤、制度等，仅围绕输入已出现的内容使用）；"
        "表达以事务-流程-结果为主线。"
    ),
}

# 三档改写幅度（工单 09 第 6 条）：档位只改变结构自由度，事实边界三档一致
STRENGTH_RULES: dict[str, str] = {
    "轻度": "优化强度为轻度：只润色措辞，保持段落顺序与要点顺序不变。",
    "中度": "优化强度为中度：可调整句式与要点顺序，但不重组段落结构。",
    "深度": "优化强度为深度：可重组段落并改写表达，按岗位规则重新组织结构。",
}


class ResumeVersionRow(Base):
    """简历版本：独立拥有原文、结构化解析状态与版本元数据（ADR-0002 三版本字段随行）。"""

    __tablename__ = "resume_versions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    job_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    target_role: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    industry: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    company: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    is_selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raw_text: Mapped[str] = mapped_column(EncryptedText, nullable=False, default="")
    parsed_json: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    parse_status: Mapped[str] = mapped_column(String(24), nullable=False, default="not_parsed")
    parse_error: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    raw_revision: Mapped[int] = mapped_column(default=1, nullable=False)
    structure_revision: Mapped[int] = mapped_column(default=1, nullable=False)
    parsed_from_raw_revision: Mapped[int] = mapped_column(default=0, nullable=False)
    # 档案生成来源快照（工单 06，GLOSSARY「档案生成来源快照」）：创建时只读固化，
    # 字段级加密（ADR-0003）；非档案生成的版本为 NULL
    profile_source_snapshot: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class ResumeHistoryRow(Base):
    """修改历史（GLOSSARY「修改历史」）：同一简历版本内每次结构化实际写入后的完整状态快照。

    不设数量/时间上限，随所属简历版本删除或清空全部数据时级联删除。
    """

    __tablename__ = "resume_edit_history"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    resume_id: Mapped[int] = mapped_column(nullable=False, index=True)
    # 写入后的结构版本（ADR-0002 structure_revision），用于对照与展示
    structure_revision: Mapped[int] = mapped_column(nullable=False)
    summary: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 完整结构化状态：{"sections": [...], "unrecognizedSegments": [...]}（不含原文）
    state_json: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class ResumeSourceFileRow(Base):
    """导入源文件（工单 05）：仅用户明确选择保留时持久化，随所属版本级联删除。"""

    __tablename__ = "resume_source_files"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    resume_id: Mapped[int] = mapped_column(nullable=False, unique=True)
    filename: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False, default="application/octet-stream")
    size: Mapped[int] = mapped_column(nullable=False)
    # 20 MB 上限 → LONGBLOB（EncryptedBytes 的 impl 长度超过 MEDIUMBLOB 上限时 MySQL 落 LONGBLOB）
    content: Mapped[bytes] = mapped_column(EncryptedBytes, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class ResumeVersionCreateInput(BaseModel):
    name: str = Field(max_length=200)
    job_category: str | None = Field(default=None, max_length=40)
    target_role: str | None = Field(default=None, max_length=200)
    industry: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)


class ResumeVersionUpdateInput(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    job_category: str | None = Field(default=None, max_length=40)
    target_role: str | None = Field(default=None, max_length=200)
    industry: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)


class JobTargetRow(Base):
    """岗位目标：简历版本的子概念，含职位名称、JD 与可选招聘公司（GLOSSARY「岗位目标」）。

    不设全局当前岗位目标（is_selected 之类列一律不加）：每次匹配/定向优化
    显式选一个已保存目标。记录侧的目标快照与 job_target_id 绑定列由 08/10 补充。
    """

    __tablename__ = "job_targets"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    resume_id: Mapped[int] = mapped_column(nullable=False)
    position_name: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    jd: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    company: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class JobTargetCreateInput(BaseModel):
    jd: str = Field(min_length=1, max_length=50_000)
    position_name: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)


class JobTargetUpdateInput(BaseModel):
    position_name: str | None = Field(default=None, max_length=200)
    jd: str | None = Field(default=None, max_length=50_000)
    company: str | None = Field(default=None, max_length=200)


class RawResumeInput(BaseModel):
    raw_text: str = Field(max_length=100_000)
    raw_revision: int | None = None
    structure_revision: int | None = None
    staged_import: bool = False
    # 空状态（尚无任何简历版本）首次保存/替换时由前端携带用户填写的版本名称
    version_name: str | None = Field(default=None, max_length=200)


class StructuredResumeInput(BaseModel):
    sections: list[dict[str, Any]]
    raw_revision: int
    structure_revision: int


class AtsRecordRow(Base):
    """ATS 检测记录（GLOSSARY「ATS 检测记录」）：用户主动发起的一次本地检测结果。

    检测输入为当前结构化简历与未识别内容（不含原始简历文本）；版式来源为该
    版本保留源文件或用户本次临时选择的文件（工单 12），来源类型/名称/指纹随
    记录保存。四维评分、逐项依据、覆盖与整改建议保存在 analysis_json，整改
    处理状态独立保存在 remediation_states（原始检测内容不可变）。内容或源
    文件变化后旧记录保留可查看，读取时按 raw/structure 版本与源文件指纹标记
    基于旧内容；可单独导出 PDF。
    """

    __tablename__ = "ats_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    resume_id: Mapped[int] = mapped_column(nullable=False, index=True)
    raw_revision: Mapped[int] = mapped_column(nullable=False)
    structure_revision: Mapped[int] = mapped_column(nullable=False)
    # 检测输入快照：{"sections": [...], "unrecognizedSegments": [...]}（无原文）
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    analysis_json: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 版式来源（工单 12）：text_only | retained | temp；名称与指纹用于读取时的旧内容标记
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="text_only")
    source_name: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    source_fingerprint: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # 整改处理状态（JSON：remediation_id → {state, decided_at}）
    remediation_states: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 本记录最近一次整改写入后的结构版本（同工单 04 applied_structure_revision）
    applied_structure_revision: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class RiskRecordRow(Base):
    """风险检测记录（GLOSSARY「风险检测记录」）：用户主动发起的一次本地风险检测结果。

    检测输入为当前有效结构化简历与未识别内容（不含原始简历文本）；六类规则
    结果与等级合计保存在 results_json，规则版本随记录保存（规则升级不改写
    旧记录，重新检测创建新记录）。用户处理状态（已核实/计划修改/忽略 + 备注）
    独立保存在 finding_states，原始检测结果不可变，状态不代表系统确认事实。
    内容变化后旧记录保留可查看，读取时按 raw/structure 版本标记基于旧内容；
    可单独删除（连同输入快照），随简历版本删除与清空全部数据级联清理。
    """

    __tablename__ = "risk_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    resume_id: Mapped[int] = mapped_column(nullable=False, index=True)
    raw_revision: Mapped[int] = mapped_column(nullable=False)
    structure_revision: Mapped[int] = mapped_column(nullable=False)
    # 检测输入快照：{"sections": [...], "unrecognizedSegments": [...]}（无原文）
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(40), nullable=False)
    results_json: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 用户处理状态（JSON：finding_id → {state, note, decided_at}）
    finding_states: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


# ---------------------------------------------------------------------------
# 职业档案（V2 工单 03）
# ---------------------------------------------------------------------------

CAREER_ENTRY_TYPES = ("work_experience", "project_experience", "skill", "certificate", "award", "education")
CAREER_ENTRY_STATUSES = ("draft", "pending", "verified")
# 内容字段清单：合并/快照/批量操作共用（不含 id、类型、状态与时间戳）
CAREER_CONTENT_FIELDS = ("title", "body", "time_start", "time_end", "org", "tags", "source_note", "evidence")


class CareerEntryRow(Base):
    """职业档案条目：独立于简历版本长期维护的职业事实（六种主类型固定）。

    状态为草稿/待确认/已核实；只有已核实条目可供后续生成类任务选择。
    编辑已核实条目使其回到待确认。内容列全部字段级加密（ADR-0003），
    筛选与搜索在解密后于应用层完成。
    """

    __tablename__ = "career_entries"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    entry_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", index=True)
    # 并发编辑版本校验（spec「并发编辑使用版本校验」）：每次实际写入 +1
    revision: Mapped[int] = mapped_column(nullable=False, default=1)
    title: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    body: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    time_start: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    time_end: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    org: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # JSON 字符串数组（如 ["后端","架构"]）
    tags: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    source_note: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 指标口径、成果依据、链接或材料位置（文字证据；V2 不存附件）
    evidence: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class CareerEntryHistoryRow(Base):
    """条目修改历史：每次实际写入保存一份完整状态快照，可查看与恢复。"""

    __tablename__ = "career_entry_history"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    entry_id: Mapped[int] = mapped_column(nullable=False, index=True)
    summary: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 条目完整状态快照（内容字段 + 状态），恢复即整体回放
    state_json: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class CareerEntrySourceRow(Base):
    """条目来源关系：条目取自哪份简历（及用户补充说明）。

    来源简历删除后条目保留，本行标记 source_status='deleted'（快照名称保留）。
    """

    __tablename__ = "career_entry_sources"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    entry_id: Mapped[int] = mapped_column(nullable=False, index=True)
    resume_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    # 来源简历版本名称快照（简历删除后仍可展示出处）
    source_name: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    note: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    source_status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class CareerEntryReferenceRow(Base):
    """引用关系：简历版本/生成记录引用了哪条档案条目（下游使用方向）。

    条目编辑后引用行标记 source_modified；条目删除后引用行保留并标记
    source_deleted（成品快照不丢，只标记来历状态）。反向清理：引用方
    （简历版本）被删除时本行随之删除。
    """

    __tablename__ = "career_entry_references"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    entry_id: Mapped[int] = mapped_column(nullable=False, index=True)
    # resume | generation_record；id 统一存字符串（记录侧 id 为字符串）
    ref_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    ref_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # 被引用方名称快照（条目删除后仍能展示“被哪份简历引用过”）
    ref_label: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    ref_status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class IdentityFieldRow(Base):
    """身份资料字段（工单 04）：姓名、电话、邮箱、住址等直接身份信息。

    只由可信使用者手动创建/编辑/删除，不从简历、职业档案或导入文件自动
    提取；不提供历史版本——每份简历/面试记录/求职文档在生成时保存所选
    字段快照（app.identity.build_identity_snapshot）。value 是直接身份
    信息，经 EncryptedText 应用级加密落库（ADR-0003）。
    """

    __tablename__ = "identity_fields"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # kind=other 时的自定义名称；其余类别展示名由 KIND_LABELS 推导
    label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    value: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class CareerExtractCandidateRow(Base):
    """简历提取候选（工单 05）：从当前有效结构化简历与未识别内容本地提取的暂存行。

    未确认（active）候选不是职业档案条目、不参与下游选择；确认后落为档案条目
    并标记 confirmed，放弃标记 discarded。origin=unrecognized 的候选只携带候选
    正文，确认时落为草稿；结构化来源确认落为待确认——均不自动标为已核实。
    内容列字段级加密（ADR-0003）；新一次提取重置整个候选批次；随清空全部
    数据与来源简历删除一并清理。
    """

    __tablename__ = "career_extract_candidates"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    resume_id: Mapped[int] = mapped_column(nullable=False, index=True)
    # structured | unrecognized
    origin: Mapped[str] = mapped_column(String(20), nullable=False)
    # 六种档案主类型之一；未归类候选为 None（确认前须由用户指定）
    entry_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # active | confirmed | discarded
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="active", index=True)
    title: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    body: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    time_start: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    time_end: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    org: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # JSON 字符串数组（如 ["后端","架构"]）
    tags: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    source_note: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 提取时的来源片段快照（与可编辑正文分离，编辑不改写来源）
    source_text: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class CustomTemplateRow(Base):
    """自定义模板（GLOSSARY「自定义模板」）：纯数据的生成偏好定义。

    只保存名称、优化规则、关键词偏好、表达风格和格式版本（工单 10）；不含
    动态字段引用、脚本、任务历史或个人资料。正文列走 EncryptedText（ADR-0003
    信封加密），format_version 是兼容性枚举保持明文。enabled 控制模板可否被
    任务选择；导入默认未启用（规格 US169）。
    """

    __tablename__ = "custom_templates"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # JSON 数组字符串：["规则", ...]
    optimization_rules: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    keyword_preferences: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    expression_style: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    format_version: Mapped[str] = mapped_column(String(16), nullable=False, default="1")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default=lambda: datetime.now(timezone.utc).isoformat(),
        onupdate=lambda: datetime.now(timezone.utc).isoformat(),
    )


class CustomTemplateInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    optimization_rules: list[str] = Field(default_factory=list)
    keyword_preferences: list[str] = Field(default_factory=list)
    expression_style: str = ""
    confirm_sensitive: bool = False


def normalize_heading(line: str) -> str | None:
    value = line.strip()
    if not value.startswith("#"):
        return None
    heading = value.lstrip("#")
    if heading == value:
        return None
    return heading.strip().rstrip("#").strip().rstrip("：:").strip().lower()


ALIASES: dict[str, tuple[str, ...]] = {
    "personal_info": ("个人信息", "个人基本信息", "基本信息", "个人资料", "个人简历"),
    "education": ("教育经历", "教育背景", "教育"),
    "work_experience": ("工作经历", "工作经验", "职业经历", "工作经验及职责"),
    "project_experience": ("项目经历", "项目经验", "项目"),
    "skills": ("技能清单", "专业技能", "技能", "核心技能"),
    "self_evaluation": ("自我评价", "个人评价", "个人总结", "自我介绍", "个人优势"),
}
LABELS = {
    "personal_info": "个人基础信息",
    "education": "教育经历",
    "work_experience": "工作经历",
    "project_experience": "项目经历",
    "skills": "技能清单",
    "self_evaluation": "自我评价",
}


def split_entries(section_type: str, lines: list[str]) -> list[str]:
    if section_type not in {"work_experience", "project_experience"}:
        joined = "\n".join(lines).strip()
        return [joined] if joined else []

    entries: list[str] = []
    current: list[str] = []

    def flush() -> None:
        nonlocal current
        value = "\n".join(current).strip()
        if value:
            entries.append(value)
        current = []

    for line in lines:
        value = line.strip()
        if not value:
            flush()
        elif value.startswith(("- ", "* ", "+ ")):
            current.append("• " + value[2:])
        else:
            if current:
                flush()
            current.append(value)
    flush()
    return entries


def parse_resume(raw_text: str) -> dict[str, Any]:
    if not raw_text.strip():
        raise ValueError("简历内容不能为空")

    sections: list[dict[str, Any]] = []
    seen_section_types: set[str] = set()
    unrecognized: list[str] = []
    pending_unrecognized: list[str] = []
    active: dict[str, Any] | None = None
    alias_lookup = {alias.lower(): key for key, aliases in ALIASES.items() for alias in aliases}

    def flush_unrecognized() -> None:
        nonlocal pending_unrecognized
        value = "\n".join(pending_unrecognized).strip()
        if value:
            unrecognized.append(value)
        pending_unrecognized = []

    for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        heading = normalize_heading(line)
        section_type = alias_lookup.get(heading) if heading is not None else None
        if section_type:
            flush_unrecognized()
            seen_section_types.add(section_type)
            active = {"type": section_type, "title": LABELS[section_type], "order": len(sections), "entries": []}
            sections.append(active)
        elif line.lstrip().startswith("#"):
            flush_unrecognized()
            active = None
            pending_unrecognized.append(line)
        elif active is None:
            pending_unrecognized.append(line)
        else:
            active["entries"].append(line)

    flush_unrecognized()
    for section in sections:
        section["entries"] = split_entries(section["type"], section["entries"])
    for section_type, title in LABELS.items():
        if section_type not in seen_section_types:
            sections.append({"type": section_type, "title": title, "order": len(sections), "entries": []})
    return {"rawText": raw_text, "sections": sections, "unrecognizedSegments": unrecognized}


def serialize(row: ResumeRow | ResumeVersionRow) -> dict[str, Any]:
    parsed = (
        json.loads(row.parsed_json)
        if row.parsed_json
        else {
            "rawText": row.raw_text,
            "sections": [],
            "unrecognizedSegments": [row.raw_text.strip()] if row.raw_text.strip() else [],
        }
    )
    return {
        **parsed,
        "rawText": row.raw_text,
        "parseStatus": row.parse_status,
        "parseError": row.parse_error,
        "rawRevision": row.raw_revision,
        "structureRevision": row.structure_revision,
        "parsedFromRawRevision": row.parsed_from_raw_revision,
        "isStale": row.parsed_from_raw_revision != row.raw_revision,
    }


retention_logger = logging.getLogger("offresume.retention")


def retention_days() -> int:
    """保留天数；执行时读取环境变量，便于测试 monkeypatch。

    规格上限为 7 天：配置大于 7 时按 7 天处理（0 及更小值仍允许，用于提前清理）。
    """
    raw = os.getenv("OFFRESUME_RETENTION_DAYS", "7")
    try:
        days = max(0, int(raw))
    except ValueError:
        retention_logger.warning("OFFRESUME_RETENTION_DAYS=%r 不是整数，回退默认 7 天", raw)
        return 7
    if days > 7:
        retention_logger.warning("OFFRESUME_RETENTION_DAYS=%d 超过规格上限 7 天，按 7 天处理", days)
        return 7
    return days


def purge_interval_minutes() -> int:
    """清理循环间隔（分钟）；执行时读取环境变量。"""
    raw = os.getenv("OFFRESUME_PURGE_INTERVAL_MINUTES", "60")
    try:
        return max(1, int(raw))
    except ValueError:
        retention_logger.warning("OFFRESUME_PURGE_INTERVAL_MINUTES=%r 不是整数，回退默认 60 分钟", raw)
        return 60


async def purge_expired_tasks() -> int:
    """删除超过保留期的终态任务行（含输入快照与状态），返回删除条数。

    判定策略：
    - failed / cancelled / timeout 用 terminal_at（进入终态的时间）；
    - result_deleted 用 result_deleted_at（删除结果的时间）；
    - terminal_at / result_deleted_at 为 NULL 的历史行（迁移前存量）不清理，
      避免在没有起算点的情况下误删旧行；
    - succeeded / created / running 永不清理。
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days())).isoformat()
    async with SessionFactory() as session:
        failed_rows = await session.execute(
            delete(GenerationTaskRow).where(
                GenerationTaskRow.status.in_(PURGEABLE_TERMINAL_STATUSES),
                GenerationTaskRow.terminal_at.is_not(None),
                GenerationTaskRow.terminal_at < cutoff,
            )
        )
        deleted_rows = await session.execute(
            delete(GenerationTaskRow).where(
                GenerationTaskRow.status == "result_deleted",
                GenerationTaskRow.result_deleted_at.is_not(None),
                GenerationTaskRow.result_deleted_at < cutoff,
            )
        )
        await session.commit()
        return (failed_rows.rowcount or 0) + (deleted_rows.rowcount or 0)


async def interrupt_inflight_tasks_on_restart() -> int:
    """实例启动清扫（工单 11 AC10 / US241）：未完成任务标为中断，返回处理条数。

    重启后不自动续传、不重试、不继续外发——所有后续动作由用户主动选择。
    取消同时丢弃部分输出（output_text/record_json 置空）；worker 的终态守卫
    会丢弃迟到结果（行已取消或已删除时写入直接失败）。
    """
    async with SessionFactory() as session:
        rows = (
            (
                await session.execute(
                    select(GenerationTaskRow).where(GenerationTaskRow.status.in_(("created", "running")))
                )
            )
            .scalars()
            .all()
        )
        for task in rows:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = "实例重启，任务已中断"
        await session.commit()
        return len(rows)


async def purge_loop() -> None:
    """周期清理：每轮重新读取间隔配置，单轮失败不影响下一轮。"""
    while True:
        await asyncio.sleep(purge_interval_minutes() * 60)
        try:
            purged = await purge_expired_tasks()
            if purged:
                retention_logger.info("已清理 %s 个超过保留期的生成任务", purged)
        except Exception:  # noqa: BLE001 - 清理失败不能中断循环
            retention_logger.exception("生成任务保留期清理失败")


async def migrate_mvp_single_resume() -> None:
    """V1 启动迁移：把 MVP 单简历及全部记录/任务原子迁入名为“我的简历”的简历版本。

    - 幂等：成功后旧 current_resume 行在同事务内移走，重复启动无旧行可迁；
      已存在任何简历版本时同样跳过（防御双重迁移）。
    - 原子：创建版本、回填 resume_id、移走旧行在单事务内完成；任一步失败整体回滚，
      旧数据保持原样，异常向上传播使本次启动失败，下次启动重试。
    - 清空全部数据后旧行不存在，不会再迁移（清空后重启不复活 MVP 数据）。
    """
    async with SessionFactory() as session:
        old_rows = (await session.execute(select(ResumeRow))).scalars().all()
        if not old_rows:
            return
        existing = (await session.execute(select(ResumeVersionRow.id).limit(1))).first()
        if existing is not None:
            return
        now = datetime.now(timezone.utc).isoformat()
        # MVP 不变量是单行（id 恒为 1）；防御性按 id 最小行迁移
        old = sorted(old_rows, key=lambda row: row.id)[0]
        version = ResumeVersionRow(
            name="我的简历",
            is_selected=True,
            raw_text=old.raw_text,
            parsed_json=old.parsed_json,
            parse_status=old.parse_status,
            parse_error=old.parse_error,
            raw_revision=old.raw_revision,
            structure_revision=old.structure_revision,
            parsed_from_raw_revision=old.parsed_from_raw_revision,
            created_at=now,
            updated_at=now,
        )
        session.add(version)
        await session.flush()
        for model in (OptimizationRecordRow, DiagnosisRecordRow, GenerationTaskRow):
            await session.execute(update(model).where(model.resume_id.is_(None)).values(resume_id=version.id))
        await session.execute(delete(ResumeRow))
        await session.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 进程启动语义：先回到“未初始化、无密钥、明文模式”再跑启动迁移——
    # 同进程复用（测试夹具多次进出 lifespan）不得残留上一轮的解锁材料。
    global _instance_initialized, _idle_timeout_minutes, _data_migration_done
    _instance_initialized = False
    _data_migration_done = False
    data_crypto.set_plaintext_mode(True)
    reset_instance_runtime_state()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS generation_tasks ("
            "id VARCHAR(64) NOT NULL PRIMARY KEY, task_type VARCHAR(64) NOT NULL, status VARCHAR(32) NOT NULL, "
            "raw_revision INT NOT NULL, config_id INT NOT NULL, config_revision INT NOT NULL, input_snapshot TEXT NOT NULL, "
            "operation_params TEXT NOT NULL, output_text TEXT NULL, error_category VARCHAR(128) NULL, record_json TEXT NULL, result_deleted_at VARCHAR(40) NULL)"
        )
        result_col = await connection.exec_driver_sql("SHOW COLUMNS FROM generation_tasks LIKE 'result_deleted_at'")
        if result_col.first() is None:
            await connection.exec_driver_sql(
                "ALTER TABLE generation_tasks ADD COLUMN result_deleted_at VARCHAR(40) NULL"
            )
        terminal_col = await connection.exec_driver_sql("SHOW COLUMNS FROM generation_tasks LIKE 'terminal_at'")
        if terminal_col.first() is None:
            await connection.exec_driver_sql("ALTER TABLE generation_tasks ADD COLUMN terminal_at VARCHAR(40) NULL")
        # 工单 08：匹配任务绑定岗位目标，07 的动态级联按此列发现在途任务
        job_target_col = await connection.exec_driver_sql("SHOW COLUMNS FROM generation_tasks LIKE 'job_target_id'")
        if job_target_col.first() is None:
            await connection.exec_driver_sql("ALTER TABLE generation_tasks ADD COLUMN job_target_id INT NULL")
        await connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS optimization_records ("
            "id VARCHAR(64) NOT NULL PRIMARY KEY, task_id VARCHAR(64) NOT NULL, operation_type VARCHAR(64) NOT NULL, "
            "raw_revision INT NOT NULL, input_snapshot TEXT NOT NULL, output_text TEXT NOT NULL, config_revision INT NOT NULL, "
            "structure_revision INT NOT NULL DEFAULT 1, created_at VARCHAR(40) NOT NULL DEFAULT '' )"
        )
        await connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS diagnosis_records ("
            "id VARCHAR(64) NOT NULL PRIMARY KEY, task_id VARCHAR(64) NOT NULL, "
            "raw_revision INT NOT NULL, structure_revision INT NOT NULL, input_snapshot TEXT NOT NULL, "
            "diagnosis_json TEXT NOT NULL, config_revision INT NOT NULL, created_at VARCHAR(40) NOT NULL DEFAULT '')"
        )
        diagnosis_columns = await connection.exec_driver_sql("SHOW COLUMNS FROM diagnosis_records")
        diagnosis_names = {row[0] for row in diagnosis_columns.fetchall()}
        if "created_at" not in diagnosis_names:
            await connection.exec_driver_sql(
                "ALTER TABLE diagnosis_records ADD COLUMN created_at VARCHAR(40) NOT NULL DEFAULT ''"
            )
        optimization_columns = await connection.exec_driver_sql("SHOW COLUMNS FROM optimization_records")
        optimization_names = {row[0] for row in optimization_columns.fetchall()}
        if "structure_revision" not in optimization_names:
            await connection.exec_driver_sql(
                "ALTER TABLE optimization_records ADD COLUMN structure_revision INT NOT NULL DEFAULT 1"
            )
        if "created_at" not in optimization_names:
            await connection.exec_driver_sql(
                "ALTER TABLE optimization_records ADD COLUMN created_at VARCHAR(40) NOT NULL DEFAULT ''"
            )
        # 工单 04：建议处理状态与本记录最近写入后的结构版本
        if "suggestion_states" not in optimization_names:
            await connection.exec_driver_sql("ALTER TABLE optimization_records ADD COLUMN suggestion_states TEXT NULL")
        if "applied_structure_revision" not in optimization_names:
            await connection.exec_driver_sql(
                "ALTER TABLE optimization_records ADD COLUMN applied_structure_revision INT NULL"
            )
        # 工单 10：岗位定向优化记录绑定岗位目标与目标快照（07 动态级联按 job_target_id 列发现）
        if "job_target_id" not in optimization_names:
            await connection.exec_driver_sql("ALTER TABLE optimization_records ADD COLUMN job_target_id INT NULL")
        if "target_snapshot" not in optimization_names:
            await connection.exec_driver_sql("ALTER TABLE optimization_records ADD COLUMN target_snapshot TEXT NULL")
        await connection.exec_driver_sql(
            "UPDATE optimization_records SET created_at = CONCAT('legacy-', id) WHERE created_at = ''"
        )
        await connection.exec_driver_sql(
            "UPDATE diagnosis_records SET created_at = CONCAT('legacy-', id) WHERE created_at = ''"
        )
        await connection.exec_driver_sql(
            "UPDATE optimization_records SET structure_revision = 1 WHERE structure_revision = 0"
        )
        task_columns = await connection.exec_driver_sql("SHOW COLUMNS FROM generation_tasks")
        task_column_names = {row[0] for row in task_columns.fetchall()}
        if "record_json" not in task_column_names:
            await connection.exec_driver_sql("ALTER TABLE generation_tasks ADD COLUMN record_json TEXT NULL")
        # V1：任务/记录归属简历版本（旧库行补列后为 NULL，由启动迁移回填）
        for table in ("generation_tasks", "optimization_records", "diagnosis_records"):
            resume_id_col = await connection.exec_driver_sql(f"SHOW COLUMNS FROM {table} LIKE 'resume_id'")
            if resume_id_col.first() is None:
                await connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN resume_id INT NULL")
        await connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS model_configs ("
            "id INT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
            "name VARCHAR(160) NOT NULL UNIQUE, "
            "base_url VARCHAR(2048) NOT NULL, "
            "api_key_ciphertext TEXT NOT NULL, "
            "model_name VARCHAR(256) NOT NULL, "
            "is_selected BOOLEAN NOT NULL DEFAULT FALSE, "
            "config_revision INT NOT NULL DEFAULT 1, "
            "consented_base_url VARCHAR(2048) NULL, "
            "api_key_reconfigure_required BOOLEAN NOT NULL DEFAULT FALSE)"
        )
        model_config_columns = await connection.exec_driver_sql("SHOW COLUMNS FROM model_configs")
        model_config_column_names = {row[0] for row in model_config_columns.fetchall()}
        if "consented_base_url" not in model_config_column_names:
            await connection.exec_driver_sql(
                "ALTER TABLE model_configs ADD COLUMN consented_base_url VARCHAR(2048) NULL"
            )
        # 工单 11 AC5：连通性测试状态与时间（US233：不存响应正文/API Key）
        if "connectivity_tested_at" not in model_config_column_names:
            await connection.exec_driver_sql(
                "ALTER TABLE model_configs ADD COLUMN connectivity_tested_at VARCHAR(40) NULL"
            )
        if "connectivity_ok" not in model_config_column_names:
            await connection.exec_driver_sql("ALTER TABLE model_configs ADD COLUMN connectivity_ok BOOLEAN NULL")
        # 工单 12：恢复时 API Key 不可恢复 → 标为需重新配置（旧库补列）
        if "api_key_reconfigure_required" not in model_config_column_names:
            await connection.exec_driver_sql(
                "ALTER TABLE model_configs ADD COLUMN api_key_reconfigure_required BOOLEAN NOT NULL DEFAULT FALSE"
            )
        # 工单 12：ATS 检测记录的版式来源列（旧库行补列，默认纯文本来源）
        ats_columns = await connection.exec_driver_sql("SHOW COLUMNS FROM ats_records")
        ats_column_names = {row[0] for row in ats_columns.fetchall()}
        if "source_kind" not in ats_column_names:
            await connection.exec_driver_sql(
                "ALTER TABLE ats_records ADD COLUMN source_kind VARCHAR(20) NOT NULL DEFAULT 'text_only'"
            )
        if "source_name" not in ats_column_names:
            await connection.exec_driver_sql("ALTER TABLE ats_records ADD COLUMN source_name VARCHAR(255) NULL")
        if "source_fingerprint" not in ats_column_names:
            await connection.exec_driver_sql("ALTER TABLE ats_records ADD COLUMN source_fingerprint VARCHAR(200) NULL")
        # 工单 06：简历版本的档案生成来源快照列（旧库补列；新行经 EncryptedText 加密）
        version_columns = await connection.exec_driver_sql("SHOW COLUMNS FROM resume_versions")
        version_column_names = {row[0] for row in version_columns.fetchall()}
        if "profile_source_snapshot" not in version_column_names:
            await connection.exec_driver_sql("ALTER TABLE resume_versions ADD COLUMN profile_source_snapshot TEXT NULL")
        table_check = await connection.exec_driver_sql("SHOW TABLES LIKE 'current_resume'")
        if table_check.first() is not None:
            columns = await connection.exec_driver_sql("SHOW COLUMNS FROM current_resume")
            existing_columns = {row[0] for row in columns.fetchall()}
        else:
            existing_columns = set()
        defaults = {"raw_revision": 1, "structure_revision": 0, "parsed_from_raw_revision": 0}
        for name, default in defaults.items():
            if name not in existing_columns:
                await connection.exec_driver_sql(
                    f"ALTER TABLE current_resume ADD COLUMN {name} INT NOT NULL DEFAULT {default}"
                )
        if existing_columns:
            await connection.exec_driver_sql(
                "UPDATE current_resume SET parsed_from_raw_revision = raw_revision "
                "WHERE parse_status = 'parsed' AND parsed_json IS NOT NULL"
            )
            await connection.exec_driver_sql(
                "UPDATE current_resume SET structure_revision = 0, parsed_from_raw_revision = 0 "
                "WHERE parse_status != 'parsed' AND parsed_json IS NULL"
            )
        # 工单 02：instance_lock 增补列（封装数据密钥 + 迁移状态）、密文目标列放宽、
        # 删 model_configs.name 旧唯一索引（明文唯一性改由应用层解密后比对）。
        for lock_column, lock_ddl in (
            ("data_key_wrapped", "TEXT NULL"),
            ("data_migration_status", "VARCHAR(16) NOT NULL DEFAULT 'migrating'"),
        ):
            lock_col = await connection.exec_driver_sql(f"SHOW COLUMNS FROM instance_lock LIKE '{lock_column}'")
            if lock_col.first() is None:
                await connection.exec_driver_sql(f"ALTER TABLE instance_lock ADD COLUMN {lock_column} {lock_ddl}")
        await data_crypto.widen_encrypted_columns(connection)
    # schema 就绪后：执行 MVP→简历版本幂等迁移，再启动即清理一次过期终态任务
    await migrate_mvp_single_resume()
    await purge_expired_tasks()
    # 工单 11 AC10：重启中断未完成任务（不自动续传/重试/继续外发）
    await interrupt_inflight_tasks_on_restart()
    # 工单 01/02：密码与迁移状态持久在库，解锁材料只在内存——重启后必须重新解锁
    async with SessionFactory() as session:
        instance_row = await session.execute(select(InstanceLockRow).where(InstanceLockRow.id == 1))
        instance_row_value = instance_row.scalar_one_or_none()
        _instance_initialized = instance_row_value is not None
        if instance_row_value is not None:
            _idle_timeout_minutes = instance_row_value.idle_timeout_minutes
            _data_migration_done = instance_row_value.data_migration_status == "done"
    data_crypto.set_plaintext_mode(not _instance_initialized)
    # 工单 12 AC12：上次恢复清理失败的临时材料在启动时重试清理
    backup_module.retry_leftover_cleanup()
    purge_task = asyncio.create_task(purge_loop())
    yield
    purge_task.cancel()
    try:
        await purge_task
    except asyncio.CancelledError:
        pass
    await stop_background_tasks()
    # 关停即清密钥材料：无论同进程复用还是新进程重启，都必须重新解锁
    reset_instance_runtime_state()
    await engine.dispose()


app = FastAPI(title="OffResume API", lifespan=lifespan)


# ---------------------------------------------------------------------------
# 实例访问密码与锁定生命周期（工单 01）
#
# 锁是整个共享实例的单一状态（ADR 0001：无个人身份、无会话级隔离）：
# 解锁对所有可信使用者生效，手动/闲置/重启锁定后所有会话都必须重新解锁。
# 进程内状态只在内存中，重启即清空——解锁密钥不因重启留在应用中。
# ---------------------------------------------------------------------------

INSTANCE_PASSWORD_MIN_LENGTH = 8
DEFAULT_IDLE_TIMEOUT_MINUTES = 15
IDLE_TIMEOUT_MIN_MINUTES = 1
IDLE_TIMEOUT_MAX_MINUTES = 1440
LOCK_MAX_FAILURES = 5
LOCK_RESTRICT_SECONDS = 60
DESTROY_CONFIRMATION_PHRASE = "销毁并重置"

_instance_initialized = False
_instance_unlocked = False
_last_activity_at: datetime | None = None
_failed_attempts = 0
_restricted_until: datetime | None = None
_idle_timeout_minutes = DEFAULT_IDLE_TIMEOUT_MINUTES
# 存量加密迁移的进程内镜像（真值在 instance_lock.data_migration_status）：
# False 时闸门只放行状态/解锁等少数端点，拒绝新写入与敏感读取（工单 02 验收 2/3）。
_data_migration_done = False

# 锁定/未初始化时仍可访问的端点（按 方法+路径 白名单：POST 是设置密码的
# 初始化入口，PUT 同路径的更换密码必须仍被闸门拦截）。状态与健康检查供
# 界面展示，解锁是锁定后的入口，销毁并重置是忘记密码时的破坏性出口，
# 锁定本身幂等。
INSTANCE_PUBLIC_ENDPOINTS = frozenset(
    {
        ("GET", "/api/health"),
        ("GET", "/api/instance/status"),
        ("POST", "/api/instance/password"),
        ("POST", "/api/instance/unlock"),
        ("POST", "/api/instance/destroy"),
        ("POST", "/api/instance/lock"),
    }
)


class InstanceLockRow(Base):
    """实例密码校验材料与实例设置的单行表（id 固定为 1）。

    工单 02 增补：data_key_wrapped 是由实例密码派生 KEK 封装的字段数据密钥
    （信封加密，ADR-0003）；data_migration_status 记录存量业务列加密迁移进度，
    'migrating' 表示未完成（可能中断待重试），'done' 后才开放读写。
    """

    __tablename__ = "instance_lock"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    password_salt: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    idle_timeout_minutes: Mapped[int] = mapped_column(nullable=False, default=DEFAULT_IDLE_TIMEOUT_MINUTES)
    data_key_wrapped: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_migration_status: Mapped[str] = mapped_column(String(16), nullable=False, default="migrating")


class InstancePasswordInput(BaseModel):
    password: str = Field(min_length=1)
    confirmation: str = Field(min_length=1)


class InstancePasswordChangeInput(BaseModel):
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=1)
    confirmation: str = Field(min_length=1)


class InstanceUnlockInput(BaseModel):
    password: str = Field(min_length=1)


class InstanceSettingsInput(BaseModel):
    idle_timeout_minutes: int


class InstanceDestroyInput(BaseModel):
    confirmation: str = Field(min_length=1)


def _now() -> datetime:
    """实例时钟单一来源；测试可推进它来验证闲置锁定而不真实等待。"""
    return datetime.now(timezone.utc)


def reset_instance_runtime_state() -> None:
    """进程启动/锁定/销毁时清空解锁材料与失败计数：派生密钥一并清除。

    字段数据密钥（DEK）只在内存，这里 clear 后重新解锁前读不到受保护正文。
    """
    global _instance_unlocked, _last_activity_at, _failed_attempts, _restricted_until
    _instance_unlocked = False
    _last_activity_at = None
    _failed_attempts = 0
    _restricted_until = None
    data_crypto.clear_data_key()


def _hash_instance_password(password: str, salt: str) -> str:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("ascii"),
        n=2**14,
        r=8,
        p=1,
    ).hex()


def _verify_instance_password(password: str, salt: str, expected_hash: str) -> bool:
    return hmac.compare_digest(_hash_instance_password(password, salt), expected_hash)


async def _load_instance_lock(session: AsyncSession) -> InstanceLockRow | None:
    result = await session.execute(select(InstanceLockRow).where(InstanceLockRow.id == 1))
    return result.scalar_one_or_none()


def _instance_locked_response() -> JSONResponse:
    return JSONResponse(
        status_code=423,
        content={"error": "instance_locked", "message": "实例已锁定，请先解锁。"},
    )


def _migration_in_progress_response() -> JSONResponse:
    """迁移窗口响应：不开放混合/不确定状态的数据继续读写（工单 02 验收 2/3）。"""
    return JSONResponse(
        status_code=423,
        content={
            "error": "encryption_migration_in_progress",
            "message": "数据加密迁移进行中，已暂停读写；请稍后重试或重新解锁以继续迁移。",
        },
    )


def _touch_activity() -> None:
    """受保护端点的成功调用即视为一次可信使用者活动，重置共享闲置计时。"""
    global _last_activity_at
    _last_activity_at = _now()


async def _maybe_auto_lock() -> None:
    """闲置达到实例设置时长则自动锁定；状态轮询等公开端点也调用它以反映真实状态。

    只有受保护端点的调用会 _touch_activity，后台任务不产生 HTTP 活动，
    因此不会延长解锁状态。锁定同样按安全取消规则结束进行中操作。
    """
    global _instance_unlocked
    if not _instance_unlocked or _last_activity_at is None:
        return
    if _now() - _last_activity_at > timedelta(minutes=_idle_timeout_minutes):
        _instance_unlocked = False
        data_crypto.clear_data_key()  # 自动锁定同样清除派生密钥材料（工单 02 验收 4）
        await _cancel_inflight_tasks("实例已锁定")


async def _cancel_inflight_tasks(reason: str) -> int:
    """锁定时结束进行中操作：按安全取消规则进入 cancelled 并丢弃部分输出。"""
    async with SessionFactory() as session:
        tasks = (
            (
                await session.execute(
                    select(GenerationTaskRow).where(GenerationTaskRow.status.in_(["created", "running"]))
                )
            )
            .scalars()
            .all()
        )
        for task in tasks:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = reason
        await session.commit()
    return len(tasks)


async def _save_instance_password(password: str) -> None:
    salt = secrets.token_hex(16)
    async with SessionFactory() as session:
        session.add(
            InstanceLockRow(
                id=1,
                password_salt=salt,
                password_hash=_hash_instance_password(password, salt),
                idle_timeout_minutes=DEFAULT_IDLE_TIMEOUT_MINUTES,
                # 新行默认 migrating：设置密码必须完成加密迁移才开放读写
                data_migration_status="migrating",
            )
        )
        await session.commit()


encryption_logger = logging.getLogger("offresume.encryption")


async def _perform_data_migration() -> None:
    """把存量业务列加密迁入字段密文（数据单事务），成功后状态置 done。

    中断/失败语义（工单 02 验收 3）：数据事务整体回滚或保持原样，状态停留
    migrating，闸门拒绝读写；下次解锁携带正确密码即从头重试，已加密行按
    前缀跳过，原数据永不丢失。
    """
    global _data_migration_done
    async with engine.begin() as conn:
        await data_crypto.encrypt_rows(conn)
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
        if row is None:
            raise RuntimeError("instance lock row missing during migration")
        row.data_migration_status = "done"
        await session.commit()
    _data_migration_done = True


async def _initialize_encryption(password: str) -> None:
    """设置密码后建立信封加密（生成 DEK、用密码派生 KEK 封装落库）并完成迁移。"""
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
        if row is None:
            raise RuntimeError("instance lock row missing after save")
        kek = Fernet(data_crypto.derive_kek(password, row.password_salt))
        dek = Fernet.generate_key()
        row.data_key_wrapped = kek.encrypt(dek).decode("ascii")
        row.data_migration_status = "migrating"
        await session.commit()
    data_crypto.set_data_key(dek)
    await _perform_data_migration()


async def _unlock_data_key(row: InstanceLockRow, password: str) -> None:
    """解锁即恢复字段密钥；迁移未完成时先完成迁移再放行（重试点）。"""
    global _data_migration_done
    kek = Fernet(data_crypto.derive_kek(password, row.password_salt))
    if row.data_key_wrapped:
        dek = kek.decrypt(row.data_key_wrapped.encode("ascii"))
    elif row.data_migration_status == "done":
        # 状态 done 却没有封装密钥：库内材料被破坏，不猜测、不降级
        raise RuntimeError("data key material missing")
    else:
        dek = Fernet.generate_key()
        async with SessionFactory() as session:
            fresh = await _load_instance_lock(session)
            if fresh is None:
                raise RuntimeError("instance lock row missing during unlock")
            fresh.data_key_wrapped = kek.encrypt(dek).decode("ascii")
            await session.commit()
    data_crypto.set_data_key(dek)
    if row.data_migration_status != "done":
        await _perform_data_migration()
    else:
        _data_migration_done = True


@app.middleware("http")
async def instance_access_guard(request: Request, call_next):
    """锁定后拒绝新的敏感读取、编辑、导出、模型请求、导入、备份和恢复。

    未设置实例密码的实例（V1 升级前）不启用闸门；存量加密迁移未完成时，
    除状态/解锁等少数端点外一律 423，不开放混合状态数据的读写；
    受保护端点的成功调用即可信使用者活动，重置共享闲置计时
    （公开端点如状态轮询不计活动）。
    """
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)
    if not _instance_initialized:
        return await call_next(request)
    if (request.method, path) in INSTANCE_PUBLIC_ENDPOINTS:
        if path == "/api/instance/status":
            await _maybe_auto_lock()
        return await call_next(request)
    if not _data_migration_done:
        return _migration_in_progress_response()
    await _maybe_auto_lock()
    if not _instance_unlocked:
        return _instance_locked_response()
    _touch_activity()
    return await call_next(request)


@app.post("/api/instance/destroy")
async def destroy_instance(payload: InstanceDestroyInput) -> dict[str, Any]:
    """忘记密码时唯一的出路：明确破坏性确认后销毁全部数据并重置密码。

    没有任何重置或绕过读取的路径；本端点不校验旧密码，但要求逐字输入
    破坏性确认短语，避免与普通清空或密码重置混淆。
    """
    global _instance_initialized
    if payload.confirmation != DESTROY_CONFIRMATION_PHRASE:
        return JSONResponse(
            status_code=400,
            content={
                "error": "destroy_confirmation_mismatch",
                "message": f"请逐字输入“{DESTROY_CONFIRMATION_PHRASE}”以确认销毁。旧数据将不可恢复。",
            },
        )
    await clear_all_local_data()
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
        if row is not None:
            await session.delete(row)
            await session.commit()
    _instance_initialized = False
    data_crypto.set_plaintext_mode(True)  # 销毁后回到 V1 明文语义，重建密码时再加密
    reset_instance_runtime_state()
    return {"destroyed": True, "initialized": False}


@app.get("/api/instance/status")
async def instance_status() -> dict[str, Any]:
    """锁定/初始化状态与实例设置；锁定时仍可读，供界面展示解锁入口。"""
    await _maybe_auto_lock()
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
    initialized = row is not None
    return {
        "initialized": initialized,
        "locked": initialized and not _instance_unlocked,
        "idle_timeout_minutes": row.idle_timeout_minutes if row is not None else None,
        # 工单 02：存量加密迁移进度（界面/验收用；migrating 时闸门拒绝读写）
        "data_migration": ("done" if _data_migration_done else "migrating") if initialized else None,
    }


@app.get("/api/instance/settings")
async def get_instance_settings() -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
    if row is None:
        return JSONResponse(
            status_code=409,
            content={"error": "instance_not_initialized", "message": "实例尚未设置密码。"},
        )
    return {"idle_timeout_minutes": row.idle_timeout_minutes}


@app.put("/api/instance/settings")
async def update_instance_settings(payload: InstanceSettingsInput) -> dict[str, Any]:
    """闲置时长由实例设置决定；锁定时由闸门拒绝（423）。"""
    if not IDLE_TIMEOUT_MIN_MINUTES <= payload.idle_timeout_minutes <= IDLE_TIMEOUT_MAX_MINUTES:
        return JSONResponse(
            status_code=422,
            content={
                "error": "idle_timeout_out_of_range",
                "message": f"闲置时长须在 {IDLE_TIMEOUT_MIN_MINUTES}–{IDLE_TIMEOUT_MAX_MINUTES} 分钟之间。",
            },
        )
    global _idle_timeout_minutes
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
        if row is None:
            return JSONResponse(
                status_code=409,
                content={"error": "instance_not_initialized", "message": "实例尚未设置密码。"},
            )
        row.idle_timeout_minutes = payload.idle_timeout_minutes
        await session.commit()
    _idle_timeout_minutes = payload.idle_timeout_minutes
    return {"idle_timeout_minutes": payload.idle_timeout_minutes}


@app.put("/api/instance/password")
async def change_instance_password(payload: InstancePasswordChangeInput) -> dict[str, Any]:
    """更换实例密码：闸门要求先解锁（未解锁时 423），并校验当前密码、二次确认与强度。"""
    if payload.new_password != payload.confirmation:
        return JSONResponse(
            status_code=400,
            content={"error": "password_confirmation_mismatch", "message": "两次输入的新密码不一致。"},
        )
    if len(payload.new_password) < INSTANCE_PASSWORD_MIN_LENGTH:
        return JSONResponse(
            status_code=400,
            content={"error": "password_too_weak", "message": f"密码至少 {INSTANCE_PASSWORD_MIN_LENGTH} 个字符。"},
        )
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
        if row is None:
            return JSONResponse(
                status_code=409,
                content={"error": "instance_not_initialized", "message": "实例尚未设置密码。"},
            )
        if not _verify_instance_password(payload.current_password, row.password_salt, row.password_hash):
            return JSONResponse(
                status_code=401,
                content={"error": "invalid_password", "message": "当前密码错误。"},
            )
        if not data_crypto.has_data_key():
            # 防御：解锁状态必有字段密钥；缺失时不改密码材料，避免状态不确定
            return _instance_locked_response()
        new_salt = secrets.token_hex(16)
        new_kek = Fernet(data_crypto.derive_kek(payload.new_password, new_salt))
        row.password_salt = new_salt
        row.password_hash = _hash_instance_password(payload.new_password, new_salt)
        # 信封加密（ADR-0003）：只用新 KEK 重封装字段密钥，业务列密文不动；
        # 单行同事务更新，中断只会留下“旧密码+旧封装”或“新密码+新封装”之一。
        row.data_key_wrapped = new_kek.encrypt(data_crypto.get_data_key()).decode("ascii")
        await session.commit()
    global _failed_attempts, _restricted_until
    _failed_attempts = 0
    _restricted_until = None
    return {"changed": True}


@app.post("/api/instance/password")
async def setup_instance_password(payload: InstancePasswordInput) -> dict[str, Any]:
    """首次初始化：设置并确认实例密码；成功后实例处于解锁状态。"""
    async with SessionFactory() as session:
        if await _load_instance_lock(session) is not None:
            return JSONResponse(
                status_code=409,
                content={"error": "password_already_set", "message": "实例密码已设置。"},
            )
    if payload.password != payload.confirmation:
        return JSONResponse(
            status_code=400,
            content={"error": "password_confirmation_mismatch", "message": "两次输入的密码不一致。"},
        )
    if len(payload.password) < INSTANCE_PASSWORD_MIN_LENGTH:
        return JSONResponse(
            status_code=400,
            content={"error": "password_too_weak", "message": f"密码至少 {INSTANCE_PASSWORD_MIN_LENGTH} 个字符。"},
        )
    global _instance_initialized, _data_migration_done, _instance_unlocked, _last_activity_at
    global _failed_attempts, _restricted_until
    # 先关门再落密码行：设置密码即进入迁移窗口，并发请求一律 423，
    # 杜绝与存量加密迁移赛跑的明文写入（工单 02 验收 2）。
    _instance_initialized = True
    _data_migration_done = False
    data_crypto.set_plaintext_mode(False)
    try:
        await _save_instance_password(payload.password)
        await _initialize_encryption(payload.password)
    except Exception:
        # 迁移失败：原数据保持原样（数据事务回滚/未触碰），状态停留 migrating，
        # 不开放混合状态；重新解锁即从头重试。
        encryption_logger.exception("实例加密初始化失败")
        data_crypto.clear_data_key()
        async with SessionFactory() as session:
            row_exists = await _load_instance_lock(session) is not None
        if not row_exists:
            # 密码行未落成：回滚到未初始化的 V1 语义，避免卡在无密码的迁移门
            _instance_initialized = False
            data_crypto.set_plaintext_mode(True)
        _instance_unlocked = False
        return JSONResponse(
            status_code=500,
            content={
                "error": "encryption_migration_failed",
                "message": "加密迁移失败，原数据保持不变；请重新解锁以重试迁移。",
            },
        )
    _instance_unlocked = True
    _last_activity_at = _now()
    _failed_attempts = 0
    _restricted_until = None
    return {"initialized": True, "locked": False}


@app.post("/api/instance/unlock")
async def unlock_instance(payload: InstanceUnlockInput) -> dict[str, Any]:
    """用实例密码解锁整个共享实例；错误密码不删除也不改写任何数据。"""
    async with SessionFactory() as session:
        row = await _load_instance_lock(session)
    if row is None:
        return JSONResponse(
            status_code=409,
            content={"error": "instance_not_initialized", "message": "实例尚未设置密码。"},
        )
    global _instance_unlocked, _last_activity_at, _failed_attempts, _restricted_until
    if _restricted_until is not None and _now() < _restricted_until:
        return JSONResponse(
            status_code=429,
            content={
                "error": "password_attempts_restricted",
                "message": "错误次数过多，请稍后再试。",
                "retry_after_seconds": max(1, int((_restricted_until - _now()).total_seconds()) + 1),
            },
        )
    if not _verify_instance_password(payload.password, row.password_salt, row.password_hash):
        _failed_attempts += 1
        if _failed_attempts >= LOCK_MAX_FAILURES:
            _restricted_until = _now() + timedelta(seconds=LOCK_RESTRICT_SECONDS)
        return JSONResponse(
            status_code=401,
            content={"error": "invalid_password", "message": "密码错误。"},
        )
    try:
        # 恢复字段密钥；迁移未完成时本次解锁先完成迁移（中断后的重试点）
        await _unlock_data_key(row, payload.password)
    except Exception:
        encryption_logger.exception("解锁时恢复加密密钥失败")
        data_crypto.clear_data_key()
        _instance_unlocked = False
        return JSONResponse(
            status_code=500,
            content={
                "error": "encryption_migration_failed",
                "message": "加密迁移失败，原数据保持不变；请稍后重试解锁。",
            },
        )
    _instance_unlocked = True
    _last_activity_at = _now()
    _failed_attempts = 0
    _restricted_until = None
    return {"locked": False}


@app.post("/api/instance/lock")
async def lock_instance() -> dict[str, Any]:
    """手动锁定整个共享实例；所有会话立即要求重新解锁，进行中操作安全取消。"""
    async with SessionFactory() as session:
        if await _load_instance_lock(session) is None:
            return JSONResponse(
                status_code=409,
                content={"error": "instance_not_initialized", "message": "实例尚未设置密码。"},
            )
    global _instance_unlocked
    _instance_unlocked = False
    data_crypto.clear_data_key()  # 手动锁定立即清除派生密钥材料（工单 02 验收 4）
    cancelled = await _cancel_inflight_tasks("实例已锁定")
    return {"locked": True, "cancelled_running_tasks": cancelled}


async def current_row(session: AsyncSession) -> ResumeRow | None:
    """遗留 MVP 单行读取；仅迁移相关路径使用。API 一律走简历版本。"""
    result = await session.execute(select(ResumeRow).where(ResumeRow.id == 1))
    return result.scalar_one_or_none()


async def selected_version_row(session: AsyncSession) -> ResumeVersionRow | None:
    result = await session.execute(select(ResumeVersionRow).where(ResumeVersionRow.is_selected.is_(True)))
    return result.scalar_one_or_none()


async def require_selected_version(session: AsyncSession) -> ResumeVersionRow:
    row = await selected_version_row(session)
    if row is None:
        raise HTTPException(status_code=404, detail="当前没有已保存的简历")
    return row


async def any_version_exists(session: AsyncSession) -> bool:
    return (await session.execute(select(ResumeVersionRow.id).limit(1))).first() is not None


def touch_version(row: ResumeVersionRow) -> None:
    row.updated_at = datetime.now(timezone.utc).isoformat()


def validate_version_name(name: str | None, *, required: bool) -> str:
    value = (name or "").strip()
    if not value:
        if required:
            raise HTTPException(status_code=422, detail="版本名称不能为空")
        return ""
    return value


def validate_job_category(job_category: str | None) -> str | None:
    if job_category is None:
        return None
    value = job_category.strip()
    if value not in JOB_CATEGORIES:
        raise HTTPException(status_code=422, detail="岗位类别只能是七类岗位或通用。")
    return value


def validate_strength(strength: str | None) -> str:
    """优化强度校验：缺省/空白 → 默认中度；非法值 422（工单 09 第 5 条）。"""
    if strength is None or not strength.strip():
        return DEFAULT_OPTIMIZATION_STRENGTH
    value = strength.strip()
    if value not in OPTIMIZATION_STRENGTHS:
        raise HTTPException(status_code=422, detail="优化强度只能是轻度、中度或深度。")
    return value


def resolve_task_job_category(resume_default: str | None, override: str | None) -> str:
    """任务实际使用的岗位类别：显式覆盖优先，否则版本默认，两者皆无 → 通用。

    覆盖只影响本任务参数，不写回版本默认类别（工单 09 第 3 条）；
    非法覆盖值经 validate_job_category 抛 422。
    """
    if override is not None and override.strip():
        value = validate_job_category(override)
        if value is not None:
            return value
    if resume_default in JOB_CATEGORIES:
        return resume_default
    return "通用"


def profile_source_of(row: ResumeVersionRow) -> dict[str, Any] | None:
    """读回档案生成来源快照（只读；非档案生成版本为 None）。"""
    if not row.profile_source_snapshot:
        return None
    try:
        value = json.loads(row.profile_source_snapshot)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def serialize_version(row: ResumeVersionRow) -> dict[str, Any]:
    source = profile_source_of(row)
    if source is not None:
        # 读取端派生来源状态（改写/拆分/合并/删除/手动新增）；存储快照只读
        source = profile_generate.derive_profile_source_status(source, row.parsed_json)
    return {
        "id": row.id,
        "name": row.name,
        "job_category": row.job_category,
        "target_role": row.target_role,
        "industry": row.industry,
        "company": row.company,
        "is_selected": row.is_selected,
        "is_blank": not row.raw_text.strip(),
        "is_stale": row.parsed_from_raw_revision != row.raw_revision,
        "profile_source": source,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def first_nonempty_line(value: str) -> str:
    """JD 第一行非空内容（岗位名称默认值来源）。"""
    for line in value.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def validate_job_target_jd(jd: str | None) -> str:
    """JD 必填：去首尾空白后不得为空；保留用户原文（含首行前空行）。"""
    if jd is None or not jd.strip():
        raise HTTPException(status_code=422, detail="JD 不能为空。")
    return jd


def default_position_name(jd: str) -> str:
    """职位名称默认取 JD 第一行非空内容，超出列长截断。"""
    return first_nonempty_line(jd)[:200]


def touch_job_target(row: JobTargetRow) -> None:
    row.updated_at = datetime.now(timezone.utc).isoformat()


def serialize_job_target(row: JobTargetRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "resume_id": row.resume_id,
        "position_name": row.position_name,
        "jd": row.jd,
        "company": row.company,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def deselect_other_versions(session: AsyncSession, selected_id: int) -> None:
    await session.execute(
        update(ResumeVersionRow)
        .where(ResumeVersionRow.is_selected.is_(True), ResumeVersionRow.id != selected_id)
        .values(is_selected=False)
    )


async def select_version_row(session: AsyncSession, row: ResumeVersionRow) -> None:
    row.is_selected = True
    await deselect_other_versions(session, row.id)


def structured_state(parsed: dict[str, Any]) -> dict[str, Any]:
    """历史快照只保存结构化内容（模块/条目 + 未识别内容），不携带原始简历文本。"""
    return {
        "sections": parsed.get("sections") or [],
        "unrecognizedSegments": parsed.get("unrecognizedSegments") or [],
    }


def summarize_manual_edit(before_sections: list[dict[str, Any]], after_sections: list[dict[str, Any]]) -> str:
    """手动结构化编辑的变更摘要：按模块列出新增/删除/更新。"""

    def entries_by_type(sections: list[dict[str, Any]]) -> dict[str, list[str]]:
        return {str(section.get("type")): list(section.get("entries") or []) for section in sections}

    old = entries_by_type(before_sections)
    new = entries_by_type(after_sections)
    parts: list[str] = []
    for section_type in dict.fromkeys([*old.keys(), *new.keys()]):
        title = LABELS.get(section_type, section_type)
        if section_type not in old:
            if new[section_type]:
                parts.append(f"新增〈{title}〉")
        elif section_type not in new:
            parts.append(f"删除〈{title}〉")
        elif old[section_type] != new[section_type]:
            parts.append(f"更新〈{title}〉")
    if not parts:
        return "手动编辑结构化简历"
    return "手动编辑结构化简历：" + "、".join(parts)


async def record_edit_history(
    session: AsyncSession,
    row: ResumeVersionRow,
    *,
    summary: str,
    state: dict[str, Any],
) -> ResumeHistoryRow:
    """修改历史写入接缝：所有结构化实际写入路径统一经此记录一条完整状态快照。

    每次调用产生恰好一条历史（工单 04 的批量接受建议在单次结构写入后
    只调用一次本函数，即可保证一次批量写入只生成一条历史）。
    调用方负责先完成结构写入并递增 row.structure_revision。
    """
    entry = ResumeHistoryRow(
        resume_id=row.id,
        structure_revision=row.structure_revision,
        summary=summary[:400],
        state_json=json.dumps(state, ensure_ascii=False),
    )
    session.add(entry)
    return entry


def version_compare_meta(row: ResumeVersionRow) -> dict[str, Any]:
    """比较结果中单侧版本的摘要（名称与过期状态，供 UI 显著标记）。"""
    return {
        "id": row.id,
        "name": row.name,
        "is_stale": row.parsed_from_raw_revision != row.raw_revision,
        "is_blank": not row.raw_text.strip(),
    }


def version_sections(row: ResumeVersionRow) -> list[dict[str, Any]]:
    """比较所用的结构化模块列表；无解析结果时视为空（空白版本）。"""
    if not row.parsed_json:
        return []
    try:
        parsed = json.loads(row.parsed_json)
    except (TypeError, ValueError):
        return []
    sections = parsed.get("sections")
    return sections if isinstance(sections, list) else []


def diff_entry_rows(base_entries: list[str], other_entries: list[str]) -> list[dict[str, Any]]:
    """条目级差异：先按顺序精确匹配，再在替换块内按相似度配对为“修改”，剩余为新增/删除。

    状态方向（base=当前选中版本，other=对照版本）：
    - added：仅对照版本有；removed：仅当前版本有；modified：两边都有但文本不同。
    """
    rows: list[dict[str, Any]] = []
    matcher = SequenceMatcher(None, base_entries, other_entries, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                text = base_entries[i1 + offset]
                rows.append({"status": "unchanged", "base_text": text, "other_text": text})
        elif tag == "delete":
            for text in base_entries[i1:i2]:
                rows.append({"status": "removed", "base_text": text, "other_text": None})
        elif tag == "insert":
            for text in other_entries[j1:j2]:
                rows.append({"status": "added", "base_text": None, "other_text": text})
        else:  # replace：块内相似度配对为修改，配不上的分别记删除/新增
            block_base = base_entries[i1:i2]
            block_other = other_entries[j1:j2]
            pairs: list[tuple[float, int, int]] = []
            for bi, base_text in enumerate(block_base):
                for oj, other_text in enumerate(block_other):
                    ratio = SequenceMatcher(None, base_text, other_text).ratio()
                    if ratio >= 0.5:
                        pairs.append((ratio, bi, oj))
            paired_base: dict[int, int] = {}
            paired_other: set[int] = set()
            for _ratio, bi, oj in sorted(pairs, key=lambda item: (-item[0], item[1], item[2])):
                if bi in paired_base or oj in paired_other:
                    continue
                paired_base[bi] = oj
                paired_other.add(oj)
            for bi, base_text in enumerate(block_base):
                if bi in paired_base:
                    rows.append(
                        {
                            "status": "modified",
                            "base_text": base_text,
                            "other_text": block_other[paired_base[bi]],
                        }
                    )
                else:
                    rows.append({"status": "removed", "base_text": base_text, "other_text": None})
            for oj, other_text in enumerate(block_other):
                if oj not in paired_other:
                    rows.append({"status": "added", "base_text": None, "other_text": other_text})
    return rows


def diff_raw_text(base_text: str, other_text: str) -> dict[str, Any]:
    """原始简历文本的行级差异（unified 风格操作序列，仅读取不落库）。"""
    base_lines = base_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    other_lines = other_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    matcher = SequenceMatcher(None, base_lines, other_lines, autojunk=False)
    ops: list[dict[str, Any]] = []
    changed = False

    def push(op: str, lines: list[str]) -> None:
        if not lines:
            return
        if ops and ops[-1]["op"] == op:
            ops[-1]["lines"].extend(lines)
        else:
            ops.append({"op": op, "lines": list(lines)})

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            push("equal", base_lines[i1:i2])
        elif tag == "delete":
            push("delete", base_lines[i1:i2])
            changed = True
        elif tag == "insert":
            push("insert", other_lines[j1:j2])
            changed = True
        else:  # replace：先删当前侧，再插对照侧
            push("delete", base_lines[i1:i2])
            push("insert", other_lines[j1:j2])
            changed = True
    return {"changed": changed, "ops": ops}


def compare_version_rows(base: ResumeVersionRow, other: ResumeVersionRow) -> dict[str, Any]:
    """当前选中版本（base）与对照版本（other）的只读比较结果。"""
    base_sections = version_sections(base)
    other_sections = version_sections(other)
    base_by_type = {section.get("type"): section for section in base_sections if isinstance(section, dict)}
    other_by_type = {section.get("type"): section for section in other_sections if isinstance(section, dict)}

    ordered_types: list[Any] = []
    for section in base_sections:
        if isinstance(section, dict) and section.get("type") not in ordered_types:
            ordered_types.append(section.get("type"))
    for section in other_sections:
        if isinstance(section, dict) and section.get("type") not in ordered_types:
            ordered_types.append(section.get("type"))

    modules: list[dict[str, Any]] = []
    for section_type in ordered_types:
        base_section = base_by_type.get(section_type)
        other_section = other_by_type.get(section_type)
        if base_section is None:
            entries = [
                {"status": "added", "base_text": None, "other_text": str(text)}
                for text in (other_section.get("entries") or [])
            ]
            modules.append(
                {
                    "type": section_type,
                    "title": other_section.get("title") or section_type,
                    "status": "added",
                    "entries": entries,
                }
            )
            continue
        if other_section is None:
            entries = [
                {"status": "removed", "base_text": str(text), "other_text": None}
                for text in (base_section.get("entries") or [])
            ]
            modules.append(
                {
                    "type": section_type,
                    "title": base_section.get("title") or section_type,
                    "status": "removed",
                    "entries": entries,
                }
            )
            continue
        entry_rows = diff_entry_rows(
            [str(text) for text in (base_section.get("entries") or [])],
            [str(text) for text in (other_section.get("entries") or [])],
        )
        title_changed = (base_section.get("title") or "") != (other_section.get("title") or "")
        status = "modified" if title_changed or any(row["status"] != "unchanged" for row in entry_rows) else "unchanged"
        modules.append(
            {
                "type": section_type,
                "title": other_section.get("title") or base_section.get("title") or section_type,
                "status": status,
                "entries": entry_rows,
            }
        )

    return {
        "base": version_compare_meta(base),
        "other": version_compare_meta(other),
        "modules": modules,
        "raw_text": diff_raw_text(base.raw_text, other.raw_text),
    }


def model_config_response(row: ModelConfigRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "base_url": row.base_url,
        "model_name": row.model_name,
        "api_key_masked": "••••••••" if row.api_key_ciphertext else "",
        "has_api_key": bool(row.api_key_ciphertext),
        # 工单 12：恢复后 API Key 不可恢复的配置标为需重新配置（US199 禁发任务）
        "needs_api_key_reconfigure": bool(row.api_key_reconfigure_required),
        # 外发确认（US200/201）：恢复不继承确认状态，需重新确认后才可外发
        "outbound_confirmed": bool(row.consented_base_url) and row.consented_base_url == row.base_url,
        "is_selected": row.is_selected,
        "config_revision": row.config_revision,
        "connectivity_ok": row.connectivity_ok,
        "connectivity_tested_at": row.connectivity_tested_at,
    }


def require_connectivity_for_new_tasks(config: ModelConfigRow) -> None:
    """工单 11 AC5：模型配置只有连通性测试成功后才可用于新的 AI 任务。"""
    if config.connectivity_ok is not True:
        raise HTTPException(
            status_code=409,
            detail="模型配置尚未通过连通性测试，请先在模型配置中测试连接后再发起生成任务。",
        )


async def find_model_config(session: AsyncSession, config_id: int) -> ModelConfigRow | None:
    return await session.get(ModelConfigRow, config_id)


@app.get("/api/model-configs")
async def list_model_configs() -> dict[str, Any]:
    async with SessionFactory() as session:
        rows = (await session.execute(select(ModelConfigRow).order_by(ModelConfigRow.id))).scalars().all()
        return {"configs": [model_config_response(row) for row in rows]}


@app.post("/api/model-configs")
async def create_model_config(payload: ModelConfigInput) -> dict[str, Any]:
    if not payload.api_key:
        raise HTTPException(status_code=422, detail="请输入 API Key。")
    try:
        ciphertext = encrypt_api_key(payload.api_key)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    async with SessionFactory() as session:
        # 名称列已加密（工单 02）：库内等值查询不再命中，改为全表解密后比对（配置表极小）
        all_rows = (await session.execute(select(ModelConfigRow))).scalars().all()
        if any(item.name.strip() == payload.name.strip() for item in all_rows):
            raise HTTPException(status_code=409, detail="该配置名称已存在。")
        row = ModelConfigRow(
            name=payload.name.strip(),
            base_url=payload.base_url.strip().rstrip("/"),
            model_name=payload.model_name.strip(),
            api_key_ciphertext=ciphertext,
            is_selected=False,
            api_key_reconfigure_required=False,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return {"config": model_config_response(row)}


@app.put("/api/model-configs/{config_id}")
async def update_model_config(config_id: int, payload: ModelConfigInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await find_model_config(session, config_id)
        if row is None:
            raise HTTPException(status_code=404, detail="找不到该模型配置。")
        all_rows = (await session.execute(select(ModelConfigRow))).scalars().all()
        if any(item.id != config_id and item.name.strip() == payload.name.strip() for item in all_rows):
            raise HTTPException(status_code=409, detail="该配置名称已存在。")
        row.name = payload.name.strip()
        new_base_url = payload.base_url.strip().rstrip("/")
        new_model_name = payload.model_name.strip()
        changed_request_config = (
            row.base_url != new_base_url or row.model_name != new_model_name or bool(payload.api_key)
        )
        if row.base_url != new_base_url:
            row.consented_base_url = None
        row.base_url = new_base_url
        row.model_name = new_model_name
        if payload.api_key:
            try:
                row.api_key_ciphertext = encrypt_api_key(payload.api_key)
            except RuntimeError as error:
                raise HTTPException(status_code=503, detail=str(error)) from error
            # 用户重新录入 API Key → 清除恢复遗留的“需重新配置”标记
            row.api_key_reconfigure_required = False
        if changed_request_config:
            row.config_revision += 1
        await session.commit()
        await session.refresh(row)
        return {"config": model_config_response(row)}


@app.delete("/api/model-configs/{config_id}/api-key")
async def clear_model_config_api_key(config_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await find_model_config(session, config_id)
        if row is None:
            raise HTTPException(status_code=404, detail="找不到该模型配置。")
        row.api_key_ciphertext = ""
        row.consented_base_url = None
        row.api_key_reconfigure_required = False
        row.config_revision += 1
        await session.commit()
        return {"config": model_config_response(row)}


@app.post("/api/model-configs/{config_id}/select")
async def select_model_config(config_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await find_model_config(session, config_id)
        if row is None:
            raise HTTPException(status_code=404, detail="找不到该模型配置。")
        result = await session.execute(select(ModelConfigRow))
        for other in result.scalars().all():
            other.is_selected = other.id == config_id
        await session.commit()
        await session.refresh(row)
        return {"config": model_config_response(row)}


@app.delete("/api/model-configs/{config_id}")
async def delete_model_config(config_id: int) -> dict[str, bool]:
    async with SessionFactory() as session:
        row = await find_model_config(session, config_id)
        if row is None:
            raise HTTPException(status_code=404, detail="找不到该模型配置。")
        was_selected = row.is_selected
        await session.delete(row)
        await session.flush()
        if was_selected:
            result = await session.execute(select(ModelConfigRow).order_by(ModelConfigRow.id).limit(1))
            next_config = result.scalar_one_or_none()
            if next_config is not None:
                next_config.is_selected = True
        await session.commit()
        return {"deleted": True}


@app.post("/api/model-configs/{config_id}/confirm-resume-outbound")
async def confirm_resume_outbound(config_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await find_model_config(session, config_id)
        if row is None:
            raise HTTPException(status_code=404, detail="找不到该模型配置。")
        row.consented_base_url = row.base_url
        await session.commit()
        await session.refresh(row)
        return {"config": model_config_response(row)}


@app.post("/api/model-configs/{config_id}/test-connection")
async def test_model_config_connection(config_id: int) -> dict[str, Any]:
    """连通性测试（AC5/US232/US233）：只发最小测试请求（不含简历/档案/身份资料/历史），
    结果只保存成功/失败状态与时间，不保存响应正文或 API Key。"""
    async with SessionFactory() as session:
        row = await find_model_config(session, config_id)
        if row is None:
            raise HTTPException(status_code=404, detail="找不到该模型配置。")
        base_url = row.base_url
        model_name = row.model_name
        try:
            api_key = decrypt_api_key(row.api_key_ciphertext)
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
    request_body = {
        "model": model_name,
        "messages": [{"role": "user", "content": "Reply with exactly OK."}],
        "max_tokens": 4,
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=request_body,
            )
        if response.is_error:
            category = "认证失败" if response.status_code in {401, 403} else "服务暂不可用"
            result = {"success": False, "category": category, "technical_detail": f"HTTP {response.status_code}"}
        else:
            data = response.json()
            if not data.get("choices"):
                result = {
                    "success": False,
                    "category": "接口响应格式不正确",
                    "technical_detail": "未收到模型候选结果。",
                }
            else:
                result = {"success": True, "category": "连接成功", "technical_detail": None}
    except httpx.TimeoutException:
        result = {"success": False, "category": "连接超时", "technical_detail": "请求超过 15 秒。"}
    except (httpx.HTTPError, ValueError):
        result = {"success": False, "category": "无法连接服务", "technical_detail": "请检查接口地址和服务状态。"}
    # 只落状态与时间（US233）；响应正文与 API Key 不入库
    async with SessionFactory() as session:
        row = await find_model_config(session, config_id)
        if row is not None:
            row.connectivity_ok = bool(result["success"])
            row.connectivity_tested_at = datetime.now(timezone.utc).isoformat()
            await session.commit()
    return result


def filter_identity_info(text: str, allow_identity_info: bool) -> str:
    if allow_identity_info:
        return text
    return mask_direct_identity_patterns(text)


def resume_unusable(row: ResumeVersionRow | None, raw_revision: int) -> bool:
    """简历不能用于发起 AI 操作：缺失、未解析、解析来源已变化或版本不匹配。"""
    return (
        row is None
        or row.parse_status != "parsed"
        or row.parsed_from_raw_revision != row.raw_revision
        or row.raw_revision != raw_revision
    )


async def require_usable_resume(
    session: AsyncSession, payload_resume_id: int | None, raw_revision: int
) -> ResumeVersionRow:
    if payload_resume_id is None:
        row = await selected_version_row(session)
        if row is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的简历。")
    else:
        row = await session.get(ResumeVersionRow, payload_resume_id)
        if row is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的简历。")
    if resume_unusable(row, raw_revision):
        raise HTTPException(status_code=409, detail="当前简历已过期、未保存或未解析，不能发起全文润色。")
    return row


def render_full_resume_text(snapshot: dict[str, Any]) -> str:
    lines: list[str] = []
    for section in snapshot.get("sections") or []:
        lines.append(f"## {section.get('title') or section.get('type') or ''}")
        lines.append("\n\n".join(entry for entry in section.get("entries") or [] if entry))
        lines.append("")
    for fragment in snapshot.get("unrecognized_segments") or []:
        lines.append("## 未识别内容")
        lines.append(fragment)
        lines.append("")
    return "\n".join(lines).strip()


async def require_model_config_for_resume(session: AsyncSession, config_id: int) -> ModelConfigRow:
    config = await session.get(ModelConfigRow, config_id)
    if config is None or not config.api_key_ciphertext:
        raise HTTPException(status_code=404, detail="模型配置不存在或尚未配置 API Key。")
    if config.consented_base_url != config.base_url:
        raise HTTPException(status_code=409, detail="请先确认向该模型服务发送简历内容。")
    return config


@app.post("/api/resume-polish-preview")
async def preview_full_resume_polish(payload: FullResumePreviewInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        resume = await require_usable_resume(session, payload.resume_id, payload.raw_revision)
        config = await session.get(ModelConfigRow, payload.config_id)
        if config is None or not config.api_key_ciphertext:
            raise HTTPException(status_code=404, detail="模型配置不存在或尚未配置 API Key。")
        snapshot = full_resume_snapshot(json.loads(resume.parsed_json or "{}"), payload.allow_identity_info)
        return {
            "final_text": render_full_resume_text(snapshot),
            "service": config.base_url,
            "model": config.model_name,
            "scope": "当前结构化简历的全部模块和本次实际发送的未识别内容",
            "unrecognized_segments": snapshot["unrecognized_segments"],
            "allow_identity_info": payload.allow_identity_info,
            "raw_revision": resume.raw_revision,
            "config_revision": config.config_revision,
        }


@app.post("/api/resume-polish-tasks")
async def create_full_resume_polish_task(payload: FullResumePolishInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        resume = await require_usable_resume(session, payload.resume_id, payload.raw_revision)
        config = await require_model_config_for_resume(session, payload.config_id)
        snapshot = full_resume_snapshot(json.loads(resume.parsed_json or "{}"), payload.allow_identity_info)
        # 实际类别/强度在创建时定格进任务参数；重试复制参数即沿用（工单 09 第 3、5 条）
        job_category = resolve_task_job_category(resume.job_category, payload.job_category)
        strength = validate_strength(payload.strength)
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="full_resume_polish",
            resume_id=resume.id,
            raw_revision=payload.raw_revision,
            config_id=config.id,
            config_revision=config.config_revision,
            input_snapshot=json.dumps(snapshot, ensure_ascii=False),
            operation_params=json.dumps(
                {
                    "operation": "full_resume_polish",
                    "allow_identity_info": payload.allow_identity_info,
                    # 工单 04：记录绑定创建时结构版本（完成时原样落库）
                    "structure_revision": resume.structure_revision,
                    # 工单 09：实际使用的岗位类别与优化强度
                    "job_category": job_category,
                    "strength": strength,
                },
                ensure_ascii=False,
            ),
        )
        session.add(task)
        await session.commit()
        return {
            "task_id": task_id,
            "input_snapshot": snapshot,
            "service": config.base_url,
            "config_revision": config.config_revision,
            "status": "created",
        }


def operation_snapshot(payload: EntryOptimizationInput) -> dict[str, Any]:
    return {
        "section_type": payload.section_type,
        "entry_index": payload.entry_index,
        "entry_text": filter_identity_info(payload.entry_text, payload.allow_identity_info),
        "additional_request": payload.additional_request,
        "allow_identity_info": payload.allow_identity_info,
    }


DIAGNOSIS_RUBRIC = {
    "dimensions": {
        "structure_completeness": "只依据发送内容中可识别的标准模块、经历条目和空缺位置判断；模块实际缺失按标准记为缺项，只有内容无法阅读或无法定位时才标记信息不足。",
        "quantified_content": "只依据发送内容中明确出现的数量、比例、规模、时间或可核对结果判断；缺少此类信息是可观察的实际缺项，不得仅因此标记信息不足。详细数字分值锚点未由产品规格定义，实现不得自行发明分值区间；只有发送内容本身无法解读或关联时才标记信息不足。",
        "professional_language": "只依据发送内容中的具体程度、清晰度、动作与结果表达判断；不推断岗位匹配或招聘结论；内容无法判断时标记信息不足。",
    },
    "overall": "三个维度均有可核对分数时，综合分为三个分数的算术平均值；任一维度信息不足时不计算综合分。",
    "score_anchor_limit": "产品规格只定义 0–100 分和算术平均，不定义各分值对应的细化区间；诊断提示不得臆造未确认阈值。",
}


def diagnosis_system_prompt() -> str:
    """诊断系统提示词。独立成函数：测试可断言字段名完整，探测/工具可直接 import 复用（勿拷贝）。"""
    return (
        "请只根据输入中的当前结构化简历和未识别内容进行全文诊断。"
        "不要编造事实、数字、时间、技能、经历或招聘结论。"
        "严格返回 JSON：三个固定维度，每个维度对象必须含 key 字段"
        "（只能是 structure_completeness、quantified_content、professional_language 之一）、"
        "name（中文名称）、score、evidence[]、basis。实际缺少内容按可观察 rubric 评分；"
        "只有发送内容不足以判断时才将 score 设为 null，并在 evidence 说明信息不足。"
        "综合分为三个 score 的算术平均值；任一 score 为 null 时 overall_score 必须为 null。"
        "issues[] 按 high、medium、low 排序，每条必须含 priority 字段"
        "（只能是 high、medium、low）、location、problem、reason、suggestion。"
        "最后在 disclaimer 说明这是辅助判断、不是招聘结果预测。"
        + json.dumps({"rubric": DIAGNOSIS_RUBRIC}, ensure_ascii=False)
    )


def optimization_system_instruction(is_full_resume: bool, job_category: str, strength: str) -> str:
    """优化任务系统提示：事实边界 + 岗位规则包 + 优化强度（工单 09）。

    独立成函数：测试可断言类别/强度差异与固定事实边界；诊断、匹配与 ATS
    提示不经过本函数，类别与强度不改变其评分标准（工单 09 第 7 条）。
    旧任务 operation_params 缺字段时由调用方回退 通用/中度。
    """
    if is_full_resume:
        base = (
            "你是简历编辑器。只润色已识别内容，不添加输入没有依据的事实、数字、时间、技能或成果；"
            "缺少数据时输出待补充提示。必须原样保留输入中的每个未识别内容片段，不得改写、省略或从其他内容补回。"
        )
    else:
        base = "只优化表达，不编造事实、数字、时间、技能或成果。缺少信息时输出待补充提示。"
    rule = JOB_RULE_PACKS.get(job_category, JOB_RULE_PACKS["通用"])
    strength_rule = STRENGTH_RULES.get(strength, STRENGTH_RULES[DEFAULT_OPTIMIZATION_STRENGTH])
    return (
        f"{base}"
        f"岗位类别规则（{job_category}）：{rule}"
        f"{strength_rule}"
        "任何优化强度都不得增加输入没有依据的事实、数字、时间、技能或成果。"
    )


def full_resume_snapshot(parsed: dict[str, Any], allow_identity_info: bool) -> dict[str, Any]:
    def filter_text(value: str) -> str:
        return value if allow_identity_info else filter_identity_info(value, False)

    sections = []
    for section in parsed.get("sections") or []:
        entries = section.get("entries") or []
        if section.get("type") == "personal_info" and not allow_identity_info and entries:
            entries = ["[已过滤身份信息]"]
        sections.append(
            {
                "type": section.get("type"),
                "title": section.get("title"),
                "order": section.get("order"),
                "entries": [filter_text(entry) for entry in entries],
            }
        )
    unrecognized = []
    for segment in parsed.get("unrecognizedSegments") or []:
        filtered_segment = filter_text(segment)
        if not allow_identity_info:
            filtered_segment = re.sub(
                r"(?m)^\s*#{1,6}\s*[\u4e00-\u9fff]{2,4}\s*$", "[已过滤身份信息]", filtered_segment
            )
            filtered_segment = re.sub(
                r"(?im)^\s*(?:姓名|联系电话|手机|电话|邮箱|电子邮件|住址|家庭住址|地址)\s*[：:]\s*.*$",
                "[已过滤身份信息]",
                filtered_segment,
            )
        unrecognized.append(filtered_segment)
    return {
        "scope": "full_current_resume",
        "sections": sections,
        "unrecognized_segments": unrecognized,
        "allow_identity_info": allow_identity_info,
        "rubric": DIAGNOSIS_RUBRIC,
    }


@app.post("/api/optimization-tasks")
async def create_optimization_task(payload: EntryOptimizationInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        config = await find_model_config(session, payload.config_id)
        if payload.resume_id is None:
            resume = await selected_version_row(session)
        else:
            resume = await session.get(ResumeVersionRow, payload.resume_id)
        if config is None or not config.api_key_ciphertext:
            raise HTTPException(status_code=404, detail="模型配置不存在或尚未配置 API Key。")
        if resume_unusable(resume, payload.raw_revision):
            raise HTTPException(status_code=409, detail="当前简历版本已过期或未保存，请重新加载后再发起优化。")
        if config.consented_base_url != config.base_url:
            raise HTTPException(status_code=409, detail="请先确认向该模型服务发送简历内容。")
        parsed = json.loads(resume.parsed_json or "{}")
        sections = parsed.get("sections") or []
        section = next((item for item in sections if item.get("type") == payload.section_type), None)
        entries = (section or {}).get("entries") or []
        if payload.entry_index < 0 or payload.entry_index >= len(entries):
            raise HTTPException(status_code=422, detail="经历条目不存在，请刷新后重试。")
        server_entry = entries[payload.entry_index]
        if payload.section_type == "self_evaluation":
            # 自我评价按整节优化：快照携带全部条目（目标岗位同样随快照外发）
            server_entry = "\n\n".join(str(item) for item in entries)
        snapshot = {
            "section_type": payload.section_type,
            "entry_index": payload.entry_index,
            "entry_text": filter_identity_info(server_entry, payload.allow_identity_info),
            "additional_request": payload.additional_request,
            "allow_identity_info": payload.allow_identity_info,
        }
        target_position = (payload.target_position or "").strip()[:200]
        if target_position:
            # 只有用户提供目标岗位时才进快照；清空 → 快照不含目标（通用表达）
            snapshot["target_position"] = target_position
        # 实际类别/强度在创建时定格进任务参数；覆盖不写回版本默认类别（工单 09）
        job_category = resolve_task_job_category(resume.job_category, payload.job_category)
        strength = validate_strength(payload.strength)
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="entry_optimization",
            resume_id=resume.id,
            raw_revision=payload.raw_revision,
            config_id=config.id,
            config_revision=config.config_revision,
            input_snapshot=json.dumps(snapshot, ensure_ascii=False),
            operation_params=json.dumps(
                {
                    "section_type": payload.section_type,
                    "entry_index": payload.entry_index,
                    "additional_request": payload.additional_request,
                    "target_position": target_position or None,
                    # 工单 04：记录绑定创建时结构版本（完成时原样落库）
                    "structure_revision": resume.structure_revision,
                    # 工单 09：实际使用的岗位类别与优化强度
                    "job_category": job_category,
                    "strength": strength,
                },
                ensure_ascii=False,
            ),
        )
        session.add(task)
        await session.commit()
        return {
            "task_id": task_id,
            "input_snapshot": snapshot,
            "service": config.base_url,
            "config_revision": config.config_revision,
            "status": "created",
        }


@app.get("/api/optimization-tasks/{task_id}")
async def get_optimization_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        config = await session.get(ModelConfigRow, task.config_id)
        return {
            "task_id": task.id,
            "status": task.status,
            "output": task.output_text if task.status == "succeeded" else None,
            "error_category": task.error_category,
            "input_snapshot": json.loads(task.input_snapshot) if task.input_snapshot else None,
            "service": config.base_url if config else None,
            "config_revision": task.config_revision,
            "record": json.loads(task.record_json) if task.record_json else None,
        }


@app.get("/api/optimization-tasks/{task_id}/events")
async def stream_optimization_task(task_id: str) -> StreamingResponse:
    async def events():
        for _ in range(sse_poll_iterations()):
            async with SessionFactory() as session:
                task = await session.get(GenerationTaskRow, task_id)
                if task is None:
                    yield 'event: error\ndata: {"category":"任务不存在"}\n\n'
                    return
                payload = {
                    "task_id": task.id,
                    "status": task.status,
                    "output": task.output_text,
                    "error_category": task.error_category,
                }
                yield f"event: status\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if task.status in {"succeeded", "failed", "cancelled", "timeout"}:
                    return
            await asyncio.sleep(0.25)
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status == "running":
                set_task_status(task, "timeout")
                task.output_text = None
                task.error_category = "生成任务超时"
                await session.commit()
        yield 'event: status\ndata: {"status":"timeout","error_category":"生成任务超时"}\n\n'

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


async def diagnosis_request_context(
    session: AsyncSession, payload: DiagnosisInput, require_outbound_confirmation: bool = True
) -> tuple[ModelConfigRow, ResumeVersionRow, dict[str, Any]]:
    config = await find_model_config(session, payload.config_id)
    if payload.resume_id is None:
        resume = await selected_version_row(session)
    else:
        resume = await session.get(ResumeVersionRow, payload.resume_id)
    if config is None or not config.api_key_ciphertext:
        raise HTTPException(status_code=404, detail="模型配置不存在或尚未配置 API Key。")
    if not config.is_selected:
        raise HTTPException(status_code=409, detail="请先选择当前模型配置后再预览或发起诊断。")
    if resume_unusable(resume, payload.raw_revision):
        raise HTTPException(status_code=409, detail="当前简历版本已过期或未保存，请重新加载后再预览或发起诊断。")
    if require_outbound_confirmation and config.consented_base_url != config.base_url:
        raise HTTPException(status_code=409, detail="请先确认向该模型服务发送简历内容。")
    parsed = json.loads(resume.parsed_json or "{}")
    return config, resume, full_resume_snapshot(parsed, payload.allow_identity_info)


def parse_fenced_json(content: str) -> Any:
    """剥去模型输出外层的 Markdown 代码围栏后解析 JSON；格式不符抛 JSONDecodeError。"""
    value = content.strip()
    if value.startswith("```json"):
        value = value[7:].strip()
    elif value.startswith("```"):
        value = value[3:].strip()
    if value.endswith("```"):
        value = value[:-3].strip()
    return json.loads(value)


def extract_json_diagnosis(content: str) -> dict[str, Any]:
    parsed = parse_fenced_json(content)
    dimensions = parsed.get("dimensions")
    if not isinstance(dimensions, list) or len(dimensions) != 3:
        raise ValueError("诊断结果必须包含三个维度。")
    required = {"structure_completeness", "quantified_content", "professional_language"}
    # 兼容模型把维度标识写进 name（提示词若未显式要求 key 字段时的常见漂移）：
    # name 持有标识符或中文名时均可反查出 key，标识符形态同时换回中文展示名。
    display_names = {
        "structure_completeness": "结构完整性",
        "quantified_content": "内容量化程度",
        "professional_language": "语言专业性",
    }
    alias_to_key = {name: key for key, name in display_names.items()} | {key: key for key in required}
    resolved: list[Any] = []
    for dimension in dimensions:
        if isinstance(dimension, dict) and not dimension.get("key"):
            name_value = str(dimension.get("name") or "").strip()
            alias_key = alias_to_key.get(name_value)
            if alias_key is not None:
                dimension = {
                    **dimension,
                    "key": alias_key,
                    "name": display_names[alias_key] if name_value == alias_key else name_value,
                }
        resolved.append(dimension)
    seen = {dimension.get("key") for dimension in resolved if isinstance(dimension, dict)}
    if seen != required:
        raise ValueError("诊断结果缺少固定的三个维度。")
    dimensions = resolved
    normalized = []
    scores = []
    for dimension in dimensions:
        score = dimension.get("score")
        evidence = dimension.get("evidence")
        if score is not None and (
            not isinstance(score, (int, float)) or isinstance(score, bool) or score < 0 or score > 100
        ):
            raise ValueError("诊断分数必须在 0 到 100 之间，或标记为信息不足。")
        if score is not None:
            scores.append(float(score))
        if not isinstance(dimension.get("name"), str) or not dimension["name"].strip():
            raise ValueError("每个诊断维度都必须有名称。")
        if not isinstance(dimension.get("basis"), str) or not dimension["basis"].strip():
            raise ValueError("每个诊断维度都必须说明可观察的判断依据。")
        if (
            not isinstance(evidence, list)
            or not evidence
            or not all(isinstance(item, str) and item.strip() for item in evidence)
        ):
            raise ValueError("每个诊断维度都必须提供可观察证据。")
        normalized.append({**dimension, "status": "insufficient" if score is None else "scored", "score": score})
    issues = parsed.get("issues")
    if not isinstance(issues, list) or not all(isinstance(issue, dict) for issue in issues):
        raise ValueError("诊断结果必须包含问题清单。")
    # 兼容模型用 severity 代替 priority（提示词未点名字段名时的同义漂移）
    issues = [
        {**issue, "priority": issue["severity"]}
        if issue.get("priority") is None and issue.get("severity") in {"high", "medium", "low"}
        else issue
        for issue in issues
    ]
    priorities = []
    for issue in issues:
        if issue.get("priority") not in {"high", "medium", "low"}:
            raise ValueError("问题优先级只能是 high、medium 或 low。")
        for key in ("location", "problem", "reason", "suggestion"):
            if not isinstance(issue.get(key), str) or not issue[key].strip():
                raise ValueError("每条问题都必须包含位置、问题、优先级理由和基础建议。")
        priorities.append({"high": 0, "medium": 1, "low": 2}[issue["priority"]])
    if priorities != sorted(priorities):
        raise ValueError("问题必须按高、中、低优先级排序。")
    overall = parsed.get("overall_score")
    if len(scores) == 3:
        expected = sum(scores) / 3
        if not isinstance(overall, (int, float)) or isinstance(overall, bool):
            raise ValueError("综合分必须是三个维度分数的算术平均值。")
        if abs(float(overall) - expected) > 0.5:
            raise ValueError("综合分必须是三个维度分数的算术平均值。")
        # 容忍模型对均值的舍入（如 31.67 vs 31.666…），存回精确算术平均
        overall = expected
    elif overall is not None:
        raise ValueError("任一维度信息不足时不计算综合分。")
    return {
        "dimensions": normalized,
        "overall_score": overall,
        "issues": issues,
        "disclaimer": parsed.get("disclaimer") or "评分、优先级和建议是基于当前简历内容的辅助判断，不是招聘结果预测。",
    }


async def run_diagnosis_task(task_id: str) -> None:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None or task.status != "created":
            return
        set_task_status(task, "running")
        await session.commit()
        config = await session.get(ModelConfigRow, task.config_id)
        if config is None:
            set_task_status(task, "failed")
            task.error_category = "模型配置已删除"
            await session.commit()
            return
        if config.config_revision != task.config_revision:
            set_task_status(task, "cancelled")
            task.error_category = "模型配置在请求发出前已变更，请重新确认并发起诊断。"
            await session.commit()
            return
        base_url = config.base_url
        model_name = config.model_name
        try:
            api_key = decrypt_api_key(config.api_key_ciphertext)
        except RuntimeError:
            set_task_status(task, "failed")
            task.error_category = "模型凭据不可用"
            await session.commit()
            return
        snapshot = json.loads(task.input_snapshot)
        operation_params = json.loads(task.operation_params or "{}")
        structure_revision = operation_params.get("structure_revision")
        request_body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": diagnosis_system_prompt()},
                {"role": "user", "content": json.dumps(snapshot, ensure_ascii=False)},
            ],
            "stream": True,
        }
    try:
        content_parts: list[str] = []
        completed = False
        async with httpx.AsyncClient(timeout=task_timeout_seconds()) as client:
            async with client.stream(
                "POST",
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=request_body,
            ) as response:
                if response.is_error:
                    category = "认证失败" if response.status_code in {401, 403} else "模型服务错误"
                    raise ValueError(category)
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        completed = True
                        break
                    chunk = json.loads(data)
                    delta = (((chunk.get("choices") or [{}])[0]).get("delta") or {}).get("content")
                    if isinstance(delta, str):
                        content_parts.append(delta)
                        async with SessionFactory() as session:
                            task = await session.get(GenerationTaskRow, task_id)
                            if task is None or task.status in {"cancelled", "timeout"}:
                                return
                            if task.status == "running":
                                task.output_text = "".join(content_parts)
                                await session.commit()
        if not completed:
            raise ValueError("模型未发送完成信号")
        diagnosis = extract_json_diagnosis("".join(content_parts))
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            config = await session.get(ModelConfigRow, task.config_id) if task else None
            if task is None or task.status in {"cancelled", "succeeded", "timeout"}:
                return
            if config is None or config.config_revision != task.config_revision:
                set_task_status(task, "failed")
                task.error_category = "模型配置已变更，请重新发起任务"
                task.output_text = None
                task.record_json = None
            else:
                record_id = uuid.uuid4().hex
                resume = await session.get(ResumeVersionRow, task.resume_id) if task.resume_id is not None else None
                if resume is None or resume.raw_revision != task.raw_revision:
                    set_task_status(task, "failed")
                    task.error_category = "简历版本已变化，无法关联诊断结果"
                    task.output_text = None
                    task.record_json = None
                else:
                    record_id = uuid.uuid4().hex
                    record = DiagnosisRecordRow(
                        id=record_id,
                        task_id=task.id,
                        resume_id=task.resume_id,
                        raw_revision=task.raw_revision,
                        structure_revision=structure_revision,
                        input_snapshot=json.dumps(snapshot, ensure_ascii=False),
                        diagnosis_json=json.dumps(diagnosis, ensure_ascii=False),
                        config_revision=task.config_revision,
                        created_at=datetime.now(timezone.utc).isoformat(),
                    )
                    session.add(record)
                    set_task_status(task, "succeeded")
                    task.output_text = None
                    task.record_json = json.dumps(
                        {
                            "id": record_id,
                            "type": "resume_diagnosis",
                            "raw_revision": task.raw_revision,
                            "structure_revision": structure_revision,
                            "input_snapshot": snapshot,
                            "diagnosis": diagnosis,
                            "config_revision": task.config_revision,
                        },
                        ensure_ascii=False,
                    )
            await session.commit()
    except httpx.TimeoutException:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型响应超时；可调大 OFFRESUME_TASK_TIMEOUT_SECONDS 后重试"
                task.record_json = None
                task.output_text = None
                await session.commit()
    except ValueError as error:
        # ValueError 全部为固定文案（校验规则/完成信号/HTTP 类别）或 JSON 解析位置信息，
        # 不含简历正文与密钥——按 US67 作为脱敏技术详情直接透传，让失败可自我诊断。
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = str(error) or "模型返回的诊断结果不完整或格式不可用"
                task.record_json = None
                task.output_text = None
                await session.commit()
    except httpx.HTTPError:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型返回的诊断结果不完整或格式不可用"
                task.record_json = None
                task.output_text = None
                await session.commit()


async def run_optimization_task(task_id: str) -> None:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None or task.status != "created":
            return
        set_task_status(task, "running")
        await session.commit()
        config = await session.get(ModelConfigRow, task.config_id)
        if config is None:
            set_task_status(task, "failed")
            task.error_category = "模型配置已删除"
            await session.commit()
            return
        base_url = config.base_url
        model_name = config.model_name
        try:
            api_key = decrypt_api_key(config.api_key_ciphertext)
        except RuntimeError:
            set_task_status(task, "failed")
            task.error_category = "模型凭据不可用"
            await session.commit()
            return
        snapshot = json.loads(task.input_snapshot)
        is_full_resume = task.task_type == "full_resume_polish"
        # 岗位类别与优化强度：创建时定格在任务参数，重试复制参数即沿用（工单 09）
        params = json.loads(task.operation_params or "{}")
        job_category = params.get("job_category") or "通用"
        strength = params.get("strength") or DEFAULT_OPTIMIZATION_STRENGTH
        system_instruction = optimization_system_instruction(is_full_resume, job_category, strength)
        if is_full_resume:
            request_content = render_full_resume_text(snapshot)
        else:
            request_content = json.dumps(snapshot, ensure_ascii=False)
        request_body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": request_content},
            ],
            "stream": False,
        }
    try:
        async with httpx.AsyncClient(timeout=task_timeout_seconds()) as client:
            response = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=request_body,
            )
        if response.is_error:
            category = "认证失败" if response.status_code in {401, 403} else "模型服务错误"
            async with SessionFactory() as session:
                task = await session.get(GenerationTaskRow, task_id)
                if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                    set_task_status(task, "failed")
                    task.error_category = category
                    task.output_text = None
                    await session.commit()
            return
        data = response.json()
        choices = data.get("choices") or []
        content = (choices[0].get("message") or {}).get("content") if choices else None
        if not isinstance(content, str) or not content.strip():
            raise ValueError("模型响应没有完整内容")
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            config = await session.get(ModelConfigRow, task.config_id) if task else None
            if task is None or task.status in {"cancelled", "succeeded", "timeout"}:
                return
            if config is None or config.config_revision != task.config_revision:
                set_task_status(task, "failed")
                task.error_category = "模型配置已变更，请重新发起任务"
                task.output_text = None
                task.record_json = None
            else:
                record_id = uuid.uuid4().hex
                operation_type = "full_resume_polish" if is_full_resume else "entry_optimization"
                structure_revision = json.loads(task.operation_params or "{}").get("structure_revision", 1)
                resume = await session.get(ResumeVersionRow, task.resume_id) if task.resume_id is not None else None
                if resume is None or resume.raw_revision != task.raw_revision:
                    set_task_status(task, "failed")
                    task.error_category = "简历版本已变化，无法关联优化结果"
                    task.output_text = None
                    task.record_json = None
                else:
                    record = OptimizationRecordRow(
                        id=record_id,
                        task_id=task.id,
                        resume_id=task.resume_id,
                        operation_type=operation_type,
                        raw_revision=task.raw_revision,
                        input_snapshot=json.dumps(snapshot, ensure_ascii=False),
                        output_text=content,
                        config_revision=task.config_revision,
                        structure_revision=structure_revision,
                        created_at=datetime.now(timezone.utc).isoformat(),
                    )
                    session.add(record)
                    task.output_text = content
                    set_task_status(task, "succeeded")
                    task.record_json = json.dumps(
                        {
                            "id": record_id,
                            "type": operation_type,
                            "input_snapshot": snapshot,
                            "output": content,
                            "raw_revision": task.raw_revision,
                            "config_revision": task.config_revision,
                        },
                        ensure_ascii=False,
                    )
            await session.commit()
    except httpx.TimeoutException:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型响应超时；可调大 OFFRESUME_TASK_TIMEOUT_SECONDS 后重试"
                task.output_text = None
                await session.commit()
    except ValueError as error:
        # 固定文案（如“模型响应没有完整内容”）或 JSON 解析位置，脱敏可透传（US67）。
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = str(error) or "模型服务未返回完整结果"
                task.output_text = None
                await session.commit()
    except httpx.HTTPError:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型服务未返回完整结果"
                task.output_text = None
                await session.commit()


@app.post("/api/optimization-tasks/{task_id}/start")
async def start_optimization_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status != "created":
            return {"task_id": task_id, "status": task.status}
    spawn_background_task(run_optimization_task(task_id))
    return {"task_id": task_id, "status": "running"}


async def _retry_failed_task(
    session: AsyncSession,
    previous: GenerationTaskRow | None,
    *,
    task_types: frozenset[str],
    not_found_detail: str,
    not_retryable_detail: str,
    no_selected_config_detail: str,
    require_connectivity: bool = False,
) -> dict[str, Any]:
    """重试失败任务的共享流程：校验任务与当前选定配置，创建同输入的新任务。

    各端点的 404/409 文案不同，由调用方传入；其余校验与响应体完全共享。
    V2 任务族（工单 11）经 require_connectivity 走连通性门禁；V1 族保持原语义。
    """
    if previous is None or previous.task_type not in task_types:
        raise HTTPException(status_code=404, detail=not_found_detail)
    if previous.status != "failed":
        raise HTTPException(status_code=409, detail=not_retryable_detail)
    selected = await session.execute(select(ModelConfigRow).where(ModelConfigRow.is_selected.is_(True)))
    config = selected.scalar_one_or_none()
    if config is None:
        raise HTTPException(status_code=409, detail=no_selected_config_detail)
    if not config.api_key_ciphertext:
        raise HTTPException(status_code=409, detail="当前模型配置尚未设置 API Key，请补充密钥后再重试。")
    if config.consented_base_url != config.base_url:
        raise HTTPException(status_code=409, detail="当前模型服务地址尚未确认简历外发，请重新预览并确认后再重试。")
    if require_connectivity:
        require_connectivity_for_new_tasks(config)
    retry_task = GenerationTaskRow(
        id=uuid.uuid4().hex,
        task_type=previous.task_type,
        status="created",
        resume_id=previous.resume_id,
        raw_revision=previous.raw_revision,
        config_id=config.id,
        config_revision=config.config_revision,
        input_snapshot=previous.input_snapshot,
        operation_params=previous.operation_params,
        # 匹配任务重试继续绑定原岗位目标（工单 08：用户主动重试绑定原版本+目标）
        job_target_id=previous.job_target_id,
    )
    session.add(retry_task)
    await session.commit()
    return {
        "task_id": retry_task.id,
        "status": "created",
        "retried_from": previous.id,
        "input_snapshot": json.loads(retry_task.input_snapshot),
        "service": config.base_url,
        "config_revision": config.config_revision,
    }


@app.post("/api/optimization-tasks/{task_id}/retry")
async def retry_optimization_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        previous = await session.get(GenerationTaskRow, task_id)
        return await _retry_failed_task(
            session,
            previous,
            task_types=frozenset({"entry_optimization", "full_resume_polish"}),
            not_found_detail="找不到可重试的优化任务。",
            not_retryable_detail="只有失败的优化任务可以重试。",
            no_selected_config_detail="请先选择模型配置后再重试优化。",
        )


@app.post("/api/diagnosis-preview")
async def preview_diagnosis(payload: DiagnosisPreviewInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        config, resume, snapshot = await diagnosis_request_context(
            session, payload, require_outbound_confirmation=False
        )
        if resume.structure_revision != payload.structure_revision:
            raise HTTPException(status_code=409, detail="结构化简历已变化，请重新加载后预览。")
        return {
            "input_snapshot": snapshot,
            "service": config.base_url,
            "config_id": config.id,
            "config_revision": config.config_revision,
            "raw_revision": resume.raw_revision,
            "structure_revision": resume.structure_revision,
        }


@app.post("/api/diagnosis-tasks")
async def create_diagnosis_task(payload: DiagnosisInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        config, resume, snapshot = await diagnosis_request_context(session, payload)
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="resume_diagnosis",
            resume_id=resume.id,
            raw_revision=resume.raw_revision,
            config_id=config.id,
            config_revision=config.config_revision,
            input_snapshot=json.dumps(snapshot, ensure_ascii=False),
            operation_params=json.dumps(
                {
                    "section_type": "full_current_resume",
                    "allow_identity_info": payload.allow_identity_info,
                    "structure_revision": resume.structure_revision,
                },
                ensure_ascii=False,
            ),
        )
        session.add(task)
        await session.commit()
        return {
            "task_id": task_id,
            "input_snapshot": snapshot,
            "service": config.base_url,
            "config_revision": config.config_revision,
            "status": "created",
        }


@app.post("/api/diagnosis-tasks/{task_id}/retry")
async def retry_diagnosis_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        previous = await session.get(GenerationTaskRow, task_id)
        return await _retry_failed_task(
            session,
            previous,
            task_types=frozenset({"resume_diagnosis"}),
            not_found_detail="找不到可重试的诊断任务。",
            not_retryable_detail="只有失败的诊断任务可以重试。",
            no_selected_config_detail="请先选择模型配置后再重试诊断。",
        )


@app.get("/api/diagnosis-tasks/{task_id}")
async def get_diagnosis_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        config = await session.get(ModelConfigRow, task.config_id)
        return {
            "task_id": task.id,
            "status": task.status,
            "record": json.loads(task.record_json) if task.record_json else None,
            "error_category": task.error_category,
            "input_snapshot": json.loads(task.input_snapshot) if task.input_snapshot else None,
            "service": config.base_url if config else None,
            "config_revision": task.config_revision,
        }


@app.get("/api/diagnosis-tasks/{task_id}/events")
async def stream_diagnosis_task(task_id: str) -> StreamingResponse:
    async def events():
        for _ in range(sse_poll_iterations()):
            async with SessionFactory() as session:
                task = await session.get(GenerationTaskRow, task_id)
                if task is None:
                    yield 'event: error\ndata: {"category":"任务不存在"}\n\n'
                    return
                payload = {
                    "task_id": task.id,
                    "status": task.status,
                    "output": task.output_text if task.status == "running" else None,
                    "record": json.loads(task.record_json) if task.record_json else None,
                    "error_category": task.error_category,
                }
                yield f"event: status\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if task.status in {"succeeded", "failed", "cancelled", "timeout"}:
                    return
            await asyncio.sleep(0.25)
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status == "running":
                set_task_status(task, "timeout")
                task.output_text = None
                task.record_json = None
                task.error_category = "生成任务超时"
                await session.commit()
        yield 'event: status\ndata: {"status":"timeout","error_category":"生成任务超时"}\n\n'

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.post("/api/diagnosis-tasks/{task_id}/start")
async def start_diagnosis_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status != "created":
            return {"task_id": task_id, "status": task.status}
    spawn_background_task(run_diagnosis_task(task_id))
    return {"task_id": task_id, "status": "running"}


@app.post("/api/diagnosis-tasks/{task_id}/cancel")
async def cancel_diagnosis_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status not in {"succeeded", "failed", "cancelled", "timeout"}:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = "用户已取消"
            await session.commit()
        return {"task_id": task.id, "status": task.status}


# ---------------------------------------------------------------------------
# 岗位匹配（工单 08）：用户配置模型执行的匹配分析，不是本地匹配
# ---------------------------------------------------------------------------


def target_scope_snapshot(
    parsed: dict[str, Any], target: JobTargetRow, allow_identity_info: bool, *, scope: str
) -> dict[str, Any]:
    """岗位目标类外发最终内容：当前结构化简历 + 未识别内容 + 所选岗位目标（身份信息按次过滤）。"""
    base = full_resume_snapshot(parsed, allow_identity_info)
    return {
        "scope": scope,
        "sections": base["sections"],
        "unrecognized_segments": base["unrecognized_segments"],
        "allow_identity_info": base["allow_identity_info"],
        "job_target": {
            "id": target.id,
            "position_name": target.position_name,
            "jd": target.jd,
            "company": target.company,
        },
    }


def matching_snapshot(parsed: dict[str, Any], target: JobTargetRow, allow_identity_info: bool) -> dict[str, Any]:
    """匹配外发最终内容：当前结构化简历 + 未识别内容 + 所选岗位目标（身份信息按次过滤）。"""
    return target_scope_snapshot(parsed, target, allow_identity_info, scope="job_matching")


class TargetRequestContext(NamedTuple):
    """岗位目标类操作（匹配、定向优化）预览与创建共享的请求上下文。"""

    config: ModelConfigRow
    resume: ResumeVersionRow
    target: JobTargetRow
    snapshot: dict[str, Any]


async def _target_request_context(
    session: AsyncSession,
    payload: MatchingInput,
    *,
    operation: str,
    require_outbound_confirmation: bool,
    build_snapshot: Callable[[dict[str, Any], JobTargetRow, bool], dict[str, Any]],
) -> TargetRequestContext:
    """岗位目标类操作共享校验：选定配置、可用简历版本、显式岗位目标与结构版本一致。"""
    config = await find_model_config(session, payload.config_id)
    if payload.resume_id is None:
        resume = await selected_version_row(session)
    else:
        resume = await session.get(ResumeVersionRow, payload.resume_id)
    if config is None or not config.api_key_ciphertext:
        raise HTTPException(status_code=404, detail="模型配置不存在或尚未配置 API Key。")
    if not config.is_selected:
        raise HTTPException(status_code=409, detail=f"请先选择当前模型配置后再预览或发起{operation}。")
    if resume_unusable(resume, payload.raw_revision):
        raise HTTPException(
            status_code=409, detail=f"当前简历版本已过期或未保存，请重新加载后再预览或发起{operation}。"
        )
    target = await session.get(JobTargetRow, payload.job_target_id)
    if target is None:
        raise HTTPException(status_code=404, detail="岗位目标不存在。")
    if target.resume_id != resume.id:
        raise HTTPException(status_code=409, detail="岗位目标不属于当前简历版本，请重新选择。")
    if resume.structure_revision != payload.structure_revision:
        raise HTTPException(status_code=409, detail=f"结构化简历已变化，请重新加载后再预览或发起{operation}。")
    if require_outbound_confirmation and config.consented_base_url != config.base_url:
        raise HTTPException(status_code=409, detail="请先确认向该模型服务发送简历内容。")
    parsed = json.loads(resume.parsed_json or "{}")
    return TargetRequestContext(config, resume, target, build_snapshot(parsed, target, payload.allow_identity_info))


async def matching_request_context(
    session: AsyncSession, payload: MatchingInput, *, require_outbound_confirmation: bool = True
) -> TargetRequestContext:
    """匹配预览/创建共享校验：选定配置、可用简历版本、显式岗位目标与结构版本一致。"""
    return await _target_request_context(
        session,
        payload,
        operation="匹配分析",
        require_outbound_confirmation=require_outbound_confirmation,
        build_snapshot=matching_snapshot,
    )


@app.post("/api/matching-preview")
async def preview_matching(payload: MatchingPreviewInput) -> dict[str, Any]:
    """匹配发送前预览：最终外发内容、接收服务与发送范围；预览不要求外发确认（按次放行在创建任务时强制）。"""
    async with SessionFactory() as session:
        context = await matching_request_context(session, payload, require_outbound_confirmation=False)
        return {
            "input_snapshot": context.snapshot,
            "service": context.config.base_url,
            "config_id": context.config.id,
            "config_revision": context.config.config_revision,
            "raw_revision": context.resume.raw_revision,
            "structure_revision": context.resume.structure_revision,
            "scope": "job_matching",
        }


def matching_system_prompt() -> str:
    """匹配系统提示词：三维评分、证据要求与「信息不足 / 未匹配」区分（独立成函数便于测试断言）。"""
    return (
        "你执行岗位匹配分析：比较输入中的当前结构化简历、未识别内容与所选岗位目标（JD），"
        "按关键词匹配、经历匹配、技能匹配三个维度各给出 0-100 分。"
        "只依据发送内容判断，不编造事实，不预测招聘或录用结果。"
        "严格返回 JSON：dimensions 为三个对象，key 只能是 keyword_match、experience_match、skill_match，"
        "name 用中文（关键词匹配、经历匹配、技能匹配），score 为 0-100 整数；"
        "只有发送内容不足以判断该维度时才将 score 设为 null（信息不足），"
        "并在 basis 说明原因、resume_evidence 可为空数组。"
        "每个维度必须含 basis（判断依据）以及 jd_evidence[] 与 resume_evidence[] "
        "（分别引用 JD 位置与简历原始文本中章节/条目的可核对证据；score 非 null 时两者都必须非空）。"
        "综合分 overall_score 为三个 score 的算术平均值；任一 score 为 null 时 overall_score 必须为 null。"
        "JD 中缺少对应简历依据的要求列入 missing_requirements（未匹配），"
        "不得因缺少依据而标为信息不足；已匹配/缺失的关键词与硬技能分别列入 "
        "matched_keywords[]（含 term 与简历证据位置 resume_evidence）、missing_keywords[]、"
        "matched_skills[]（含 term 与 resume_evidence）、missing_skills[]（均为字符串数组）。"
        "最后在 disclaimer 说明匹配是辅助判断、不预测招聘或录用结果。"
    )


def extract_json_matching(content: str) -> dict[str, Any]:
    """校验并归一化模型返回的匹配 JSON；不满足契约抛 ValueError（任务判失败，不保存记录）。"""
    parsed = parse_fenced_json(content)
    dimensions = parsed.get("dimensions")
    if not isinstance(dimensions, list) or len(dimensions) != 3:
        raise ValueError("匹配结果必须包含三个维度。")
    required = {"keyword_match", "experience_match", "skill_match"}
    display_names = {"keyword_match": "关键词匹配", "experience_match": "经历匹配", "skill_match": "技能匹配"}
    alias_to_key = {name: key for key, name in display_names.items()} | {key: key for key in required}
    resolved: list[Any] = []
    for dimension in dimensions:
        if isinstance(dimension, dict) and not dimension.get("key"):
            name_value = str(dimension.get("name") or "").strip()
            alias_key = alias_to_key.get(name_value)
            if alias_key is not None:
                dimension = {
                    **dimension,
                    "key": alias_key,
                    "name": display_names[alias_key] if name_value == alias_key else name_value,
                }
        resolved.append(dimension)
    seen = {dimension.get("key") for dimension in resolved if isinstance(dimension, dict)}
    if seen != required:
        raise ValueError("匹配结果缺少固定的三个维度。")
    normalized = []
    scores: list[float] = []
    for dimension in resolved:
        if not isinstance(dimension, dict):
            raise ValueError("匹配维度格式不正确。")
        score = dimension.get("score")
        if score is not None and (
            not isinstance(score, (int, float)) or isinstance(score, bool) or score < 0 or score > 100
        ):
            raise ValueError("匹配分数必须在 0 到 100 之间，或标记为信息不足。")
        if score is not None:
            scores.append(float(score))
        if not isinstance(dimension.get("name"), str) or not dimension["name"].strip():
            raise ValueError("每个匹配维度都必须有名称。")
        if not isinstance(dimension.get("basis"), str) or not dimension["basis"].strip():
            raise ValueError("每个匹配维度都必须说明判断依据。")
        jd_evidence = dimension.get("jd_evidence")
        resume_evidence = dimension.get("resume_evidence")
        if not isinstance(jd_evidence, list) or not all(isinstance(item, str) and item.strip() for item in jd_evidence):
            raise ValueError("每个匹配维度都必须提供 JD 侧可核对证据列表。")
        if not isinstance(resume_evidence, list) or not all(
            isinstance(item, str) and item.strip() for item in resume_evidence
        ):
            raise ValueError("每个匹配维度都必须提供简历侧可核对证据列表。")
        if score is not None and (not jd_evidence or not resume_evidence):
            raise ValueError("评分维度必须同时给出 JD 与简历两侧证据。")
        normalized.append({**dimension, "status": "insufficient" if score is None else "scored", "score": score})
    overall = parsed.get("overall_score")
    if len(scores) == 3:
        expected = sum(scores) / 3
        if not isinstance(overall, (int, float)) or isinstance(overall, bool):
            raise ValueError("综合分必须是三个维度分数的算术平均值。")
        if abs(float(overall) - expected) > 0.5:
            raise ValueError("综合分必须是三个维度分数的算术平均值。")
        overall = expected
    elif overall is not None:
        raise ValueError("任一维度信息不足时不计算综合分。")

    def require_string_list(key: str) -> list[str]:
        items = parsed.get(key)
        if not isinstance(items, list) or not all(isinstance(item, str) and item.strip() for item in items):
            raise ValueError(f"{key} 必须是非空字符串数组。")
        return items

    def require_evidence_list(key: str) -> list[dict[str, str]]:
        items = parsed.get(key)
        if not isinstance(items, list):
            raise ValueError(f"{key} 必须是数组。")
        normalized_items = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError(f"{key} 条目必须包含关键词与简历证据。")
            term = item.get("term")
            evidence = item.get("resume_evidence")
            if not isinstance(term, str) or not term.strip():
                raise ValueError(f"{key} 条目缺少关键词。")
            if not isinstance(evidence, str) or not evidence.strip():
                raise ValueError(f"{key} 条目缺少简历证据位置。")
            normalized_items.append({"term": term, "resume_evidence": evidence})
        return normalized_items

    return {
        "dimensions": normalized,
        "overall_score": overall,
        "matched_keywords": require_evidence_list("matched_keywords"),
        "missing_keywords": require_string_list("missing_keywords"),
        "matched_skills": require_evidence_list("matched_skills"),
        "missing_skills": require_string_list("missing_skills"),
        "missing_requirements": require_string_list("missing_requirements"),
        "disclaimer": parsed.get("disclaimer") or "匹配分析是辅助判断，不预测招聘或录用结果。",
    }


async def run_matching_task(task_id: str) -> None:
    """执行匹配任务：流式请求用户配置的模型服务，完整成功且版本可关联才保存匹配记录。"""
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None or task.status != "created":
            return
        set_task_status(task, "running")
        await session.commit()
        config = await session.get(ModelConfigRow, task.config_id)
        if config is None:
            set_task_status(task, "failed")
            task.error_category = "模型配置已删除"
            await session.commit()
            return
        if config.config_revision != task.config_revision:
            set_task_status(task, "cancelled")
            task.error_category = "模型配置在请求发出前已变更，请重新确认并发起匹配分析。"
            await session.commit()
            return
        base_url = config.base_url
        model_name = config.model_name
        try:
            api_key = decrypt_api_key(config.api_key_ciphertext)
        except RuntimeError:
            set_task_status(task, "failed")
            task.error_category = "模型凭据不可用"
            await session.commit()
            return
        snapshot = json.loads(task.input_snapshot)
        operation_params = json.loads(task.operation_params or "{}")
        structure_revision = operation_params.get("structure_revision")
        request_body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": matching_system_prompt()},
                {"role": "user", "content": json.dumps(snapshot, ensure_ascii=False)},
            ],
            "stream": True,
        }
    try:
        content_parts: list[str] = []
        completed = False
        async with httpx.AsyncClient(timeout=task_timeout_seconds()) as client:
            async with client.stream(
                "POST",
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=request_body,
            ) as response:
                if response.is_error:
                    category = "认证失败" if response.status_code in {401, 403} else "模型服务错误"
                    raise ValueError(category)
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        completed = True
                        break
                    chunk = json.loads(data)
                    delta = (((chunk.get("choices") or [{}])[0]).get("delta") or {}).get("content")
                    if isinstance(delta, str):
                        content_parts.append(delta)
                        async with SessionFactory() as session:
                            task = await session.get(GenerationTaskRow, task_id)
                            if task is None or task.status in {"cancelled", "timeout"}:
                                return
                            if task.status == "running":
                                task.output_text = "".join(content_parts)
                                await session.commit()
        if not completed:
            raise ValueError("模型未发送完成信号")
        matching = extract_json_matching("".join(content_parts))
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            config = await session.get(ModelConfigRow, task.config_id) if task else None
            if task is None or task.status in {"cancelled", "succeeded", "timeout"}:
                return
            if config is None or config.config_revision != task.config_revision:
                set_task_status(task, "failed")
                task.error_category = "模型配置已变更，请重新发起任务"
                task.output_text = None
                task.record_json = None
            else:
                resume = await session.get(ResumeVersionRow, task.resume_id) if task.resume_id is not None else None
                if resume is None or resume.raw_revision != task.raw_revision:
                    set_task_status(task, "failed")
                    task.error_category = "简历版本已变化，无法关联匹配结果"
                    task.output_text = None
                    task.record_json = None
                elif task.job_target_id is None:
                    set_task_status(task, "failed")
                    task.error_category = "岗位目标已变化，无法关联匹配结果"
                    task.output_text = None
                    task.record_json = None
                else:
                    target = await session.get(JobTargetRow, task.job_target_id)
                    if target is None:
                        set_task_status(task, "failed")
                        task.error_category = "岗位目标已删除，无法关联匹配结果"
                        task.output_text = None
                        task.record_json = None
                    else:
                        record_id = uuid.uuid4().hex
                        target_snapshot = {
                            "id": target.id,
                            "position_name": target.position_name,
                            "jd": target.jd,
                            "company": target.company,
                        }
                        record = MatchingRecordRow(
                            id=record_id,
                            task_id=task.id,
                            resume_id=task.resume_id,
                            job_target_id=task.job_target_id,
                            raw_revision=task.raw_revision,
                            structure_revision=structure_revision,
                            input_snapshot=json.dumps(snapshot, ensure_ascii=False),
                            target_snapshot=json.dumps(target_snapshot, ensure_ascii=False),
                            matching_json=json.dumps(matching, ensure_ascii=False),
                            config_revision=task.config_revision,
                            created_at=datetime.now(timezone.utc).isoformat(),
                        )
                        session.add(record)
                        set_task_status(task, "succeeded")
                        task.output_text = None
                        task.record_json = json.dumps(
                            {
                                "id": record_id,
                                "type": "job_matching",
                                "resume_id": task.resume_id,
                                "job_target_id": task.job_target_id,
                                "raw_revision": task.raw_revision,
                                "structure_revision": structure_revision,
                                "input_snapshot": snapshot,
                                "target_snapshot": target_snapshot,
                                "matching": matching,
                                "config_revision": task.config_revision,
                            },
                            ensure_ascii=False,
                        )
            await session.commit()
    except httpx.TimeoutException:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型响应超时；可调大 OFFRESUME_TASK_TIMEOUT_SECONDS 后重试"
                task.record_json = None
                task.output_text = None
                await session.commit()
    except ValueError as error:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = str(error) or "模型返回的匹配结果不完整或格式不可用"
                task.record_json = None
                task.output_text = None
                await session.commit()
    except httpx.HTTPError:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型返回的匹配结果不完整或格式不可用"
                task.record_json = None
                task.output_text = None
                await session.commit()


@app.post("/api/matching-tasks")
async def create_matching_task(payload: MatchingInput) -> dict[str, Any]:
    """创建匹配任务（需外发确认）：固定输入快照与所选岗位目标，返回 task_id。"""
    async with SessionFactory() as session:
        context = await matching_request_context(session, payload)
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="job_matching",
            resume_id=context.resume.id,
            job_target_id=context.target.id,
            raw_revision=context.resume.raw_revision,
            config_id=context.config.id,
            config_revision=context.config.config_revision,
            input_snapshot=json.dumps(context.snapshot, ensure_ascii=False),
            operation_params=json.dumps(
                {
                    "section_type": "job_matching",
                    "job_target_id": context.target.id,
                    "allow_identity_info": payload.allow_identity_info,
                    "structure_revision": context.resume.structure_revision,
                },
                ensure_ascii=False,
            ),
        )
        session.add(task)
        await session.commit()
        return {
            "task_id": task_id,
            "input_snapshot": context.snapshot,
            "service": context.config.base_url,
            "config_revision": context.config.config_revision,
            "status": "created",
        }


@app.get("/api/matching-tasks/{task_id}")
async def get_matching_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        config = await session.get(ModelConfigRow, task.config_id)
        return {
            "task_id": task.id,
            "status": task.status,
            "record": json.loads(task.record_json) if task.record_json else None,
            "error_category": task.error_category,
            "input_snapshot": json.loads(task.input_snapshot) if task.input_snapshot else None,
            "service": config.base_url if config else None,
            "config_revision": task.config_revision,
        }


@app.get("/api/matching-tasks/{task_id}/events")
async def stream_matching_task(task_id: str) -> StreamingResponse:
    async def events():
        for _ in range(sse_poll_iterations()):
            async with SessionFactory() as session:
                task = await session.get(GenerationTaskRow, task_id)
                if task is None:
                    yield 'event: error\ndata: {"category":"任务不存在"}\n\n'
                    return
                payload = {
                    "task_id": task.id,
                    "status": task.status,
                    "output": task.output_text if task.status == "running" else None,
                    "record": json.loads(task.record_json) if task.record_json else None,
                    "error_category": task.error_category,
                }
                yield f"event: status\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if task.status in {"succeeded", "failed", "cancelled", "timeout"}:
                    return
            await asyncio.sleep(0.25)
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status == "running":
                set_task_status(task, "timeout")
                task.output_text = None
                task.record_json = None
                task.error_category = "生成任务超时"
                await session.commit()
        yield 'event: status\ndata: {"status":"timeout","error_category":"生成任务超时"}\n\n'

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.post("/api/matching-tasks/{task_id}/start")
async def start_matching_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status != "created":
            return {"task_id": task_id, "status": task.status}
    spawn_background_task(run_matching_task(task_id))
    return {"task_id": task_id, "status": "running"}


@app.post("/api/matching-tasks/{task_id}/cancel")
async def cancel_matching_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status not in {"succeeded", "failed", "cancelled", "timeout"}:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = "用户已取消"
            await session.commit()
        return {"task_id": task.id, "status": task.status}


@app.post("/api/matching-tasks/{task_id}/retry")
async def retry_matching_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        previous = await session.get(GenerationTaskRow, task_id)
        return await _retry_failed_task(
            session,
            previous,
            task_types=frozenset({"job_matching"}),
            not_found_detail="找不到可重试的匹配任务。",
            not_retryable_detail="只有失败的匹配任务可以重试。",
            no_selected_config_detail="请先选择模型配置后再重试匹配分析。",
        )


def serialize_matching_record(
    row: MatchingRecordRow,
    *,
    resume_name: str | None,
    current_raw_revision: int | None,
    current_structure_revision: int | None,
    current_target: JobTargetRow | None,
) -> dict[str, Any]:
    """序列化匹配记录：快照原样保留，输入/目标变更只在读取时标记旧内容。"""
    target_snapshot = json.loads(row.target_snapshot)
    input_stale = (
        current_raw_revision is None
        or row.raw_revision != current_raw_revision
        or (current_structure_revision is not None and row.structure_revision != current_structure_revision)
    )
    target_stale = current_target is None or any(
        getattr(current_target, field) != target_snapshot.get(field) for field in ("position_name", "jd", "company")
    )
    return {
        "id": row.id,
        "task_id": row.task_id,
        "type": "job_matching",
        "created_at": row.created_at,
        "resume_id": row.resume_id,
        "resume_name": resume_name,
        "job_target_id": row.job_target_id,
        "raw_revision": row.raw_revision,
        "structure_revision": row.structure_revision,
        "config_revision": row.config_revision,
        "input_snapshot": json.loads(row.input_snapshot),
        "target_snapshot": target_snapshot,
        "matching": json.loads(row.matching_json),
        "input_stale": input_stale,
        "target_stale": target_stale,
    }


@app.get("/api/matching-records")
async def list_matching_records(job_target_id: int | None = None) -> dict[str, Any]:
    """当前选中版本的匹配记录列表，可按岗位目标筛选；按创建时间倒序。"""
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            return {"records": [], "resume_id": None, "resume_name": None}
        statement = select(MatchingRecordRow).where(MatchingRecordRow.resume_id == selected.id)
        if job_target_id is not None:
            statement = statement.where(MatchingRecordRow.job_target_id == job_target_id)
        rows = (
            (
                await session.execute(
                    statement.order_by(MatchingRecordRow.created_at.desc(), MatchingRecordRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        version = await session.get(ResumeVersionRow, selected.id)
        records = []
        for row in rows:
            target = await session.get(JobTargetRow, row.job_target_id)
            records.append(
                serialize_matching_record(
                    row,
                    resume_name=selected.name,
                    current_raw_revision=version.raw_revision if version else None,
                    current_structure_revision=version.structure_revision if version else None,
                    current_target=target,
                )
            )
        return {"records": records, "resume_id": selected.id, "resume_name": selected.name}


@app.get("/api/matching-records/{record_id}")
async def get_matching_record(record_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await session.get(MatchingRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="匹配记录不存在。")
        version = await session.get(ResumeVersionRow, row.resume_id) if row.resume_id is not None else None
        target = await session.get(JobTargetRow, row.job_target_id)
        return {
            "record": serialize_matching_record(
                row,
                resume_name=version.name if version else None,
                current_raw_revision=version.raw_revision if version else None,
                current_structure_revision=version.structure_revision if version else None,
                current_target=target,
            )
        }


# ---------------------------------------------------------------------------
# 工单 10：为岗位目标生成定向优化建议（预览、任务生命周期、独立记录、建议接缝）
# ---------------------------------------------------------------------------
# 结构复制工单 08 的匹配任务生命周期（POST → start → SSE → cancel/retry）；
# 参数接缝用工单 09 的 resolve_task_job_category / validate_strength /
# optimization_system_instruction；建议派生与写回走工单 04 的
# derive_record_suggestions / apply_suggestion_actions / record_edit_history。
# 匹配记录与定向优化记录相互独立：匹配走 matching_records，定向优化是
# optimization_records 中 operation_type="targeted_optimization" 的独立记录类型。


def targeted_optimization_snapshot(
    parsed: dict[str, Any], target: JobTargetRow, allow_identity_info: bool
) -> dict[str, Any]:
    """定向优化外发最终内容：当前结构化简历 + 未识别内容 + 所选岗位目标（身份信息按次过滤）。"""
    return target_scope_snapshot(parsed, target, allow_identity_info, scope="targeted_optimization")


async def targeted_optimization_request_context(
    session: AsyncSession, payload: TargetedOptimizationInput, *, require_outbound_confirmation: bool = True
) -> TargetRequestContext:
    """定向优化预览/创建共享校验：选定配置、可用简历版本、显式岗位目标与结构版本一致。"""
    return await _target_request_context(
        session,
        payload,
        operation="定向优化",
        require_outbound_confirmation=require_outbound_confirmation,
        build_snapshot=targeted_optimization_snapshot,
    )


@app.post("/api/targeted-optimization-preview")
async def preview_targeted_optimization(payload: TargetedOptimizationPreviewInput) -> dict[str, Any]:
    """定向优化发送前预览：最终外发内容、接收服务与发送范围；预览不要求外发确认（按次放行在创建任务时强制）。"""
    async with SessionFactory() as session:
        context = await targeted_optimization_request_context(session, payload, require_outbound_confirmation=False)
        return {
            "input_snapshot": context.snapshot,
            "service": context.config.base_url,
            "config_id": context.config.id,
            "config_revision": context.config.config_revision,
            "raw_revision": context.resume.raw_revision,
            "structure_revision": context.resume.structure_revision,
            "scope": "targeted_optimization",
        }


def targeted_optimization_system_instruction(job_category: str, strength: str) -> str:
    """定向优化系统提示：事实边界 + 岗位规则包 + 优化强度（工单 09 接缝）+ JD 定向与建议边界（工单 10）。

    独立成函数：测试可断言实际发送的类别/强度规则与 JD 定向要求。
    """
    base = optimization_system_instruction(True, job_category, strength)
    return (
        f"{base}"
        "这是岗位定向优化：优先依据输入中的所选岗位目标（JD）调整经历展示与内容重点，"
        "岗位类别规则提供表达规范；只重组与润色已有内容的呈现，不推断用户具备任何事实或技能。"
        "严格返回 JSON：resume_text 为调整后的完整简历 Markdown（输入中的未识别内容必须原样保留）；"
        "missing_keywords[] 与 missing_skills[] 列出 JD 中简历缺失的关键词与硬技能"
        "（字符串数组，没有缺失时为空数组）。"
        "缺失关键词与技能只能作为待核实建议，不得为凑词在 resume_text 中加入没有依据的内容。"
    )


def extract_json_targeted_optimization(content: str) -> dict[str, Any]:
    """校验并归一化模型返回的定向优化 JSON；不满足契约抛 ValueError（任务判失败，不保存记录）。"""
    parsed = parse_fenced_json(content)
    resume_text = parsed.get("resume_text")
    if not isinstance(resume_text, str) or not resume_text.strip():
        raise ValueError("定向优化结果缺少 resume_text。")
    try:
        parse_resume(resume_text)
    except ValueError as error:
        raise ValueError("模型返回的定向优化结果不完整或格式不可用") from error

    def string_list(key: str) -> list[str]:
        items = parsed.get(key)
        if items is None:
            return []
        if not isinstance(items, list) or not all(isinstance(item, str) and item.strip() for item in items):
            raise ValueError(f"{key} 必须是字符串数组。")
        return items

    return {
        "resume_text": resume_text,
        "missing_keywords": string_list("missing_keywords"),
        "missing_skills": string_list("missing_skills"),
    }


async def run_targeted_optimization_task(task_id: str) -> None:
    """执行定向优化任务：流式请求用户配置的模型服务，完整成功且版本/目标可关联才保存记录。"""
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None or task.status != "created":
            return
        set_task_status(task, "running")
        await session.commit()
        config = await session.get(ModelConfigRow, task.config_id)
        if config is None:
            set_task_status(task, "failed")
            task.error_category = "模型配置已删除"
            await session.commit()
            return
        if config.config_revision != task.config_revision:
            set_task_status(task, "cancelled")
            task.error_category = "模型配置在请求发出前已变更，请重新确认并发起定向优化。"
            await session.commit()
            return
        base_url = config.base_url
        model_name = config.model_name
        try:
            api_key = decrypt_api_key(config.api_key_ciphertext)
        except RuntimeError:
            set_task_status(task, "failed")
            task.error_category = "模型凭据不可用"
            await session.commit()
            return
        snapshot = json.loads(task.input_snapshot)
        operation_params = json.loads(task.operation_params or "{}")
        structure_revision = operation_params.get("structure_revision")
        # 岗位类别与优化强度：创建时定格在任务参数，重试复制参数即沿用（工单 09）
        job_category = operation_params.get("job_category") or "通用"
        strength = operation_params.get("strength") or DEFAULT_OPTIMIZATION_STRENGTH
        request_body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": targeted_optimization_system_instruction(job_category, strength)},
                {"role": "user", "content": json.dumps(snapshot, ensure_ascii=False)},
            ],
            "stream": True,
        }
    try:
        content_parts: list[str] = []
        completed = False
        async with httpx.AsyncClient(timeout=task_timeout_seconds()) as client:
            async with client.stream(
                "POST",
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=request_body,
            ) as response:
                if response.is_error:
                    category = "认证失败" if response.status_code in {401, 403} else "模型服务错误"
                    raise ValueError(category)
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        completed = True
                        break
                    chunk = json.loads(data)
                    delta = (((chunk.get("choices") or [{}])[0]).get("delta") or {}).get("content")
                    if isinstance(delta, str):
                        content_parts.append(delta)
                        async with SessionFactory() as session:
                            task = await session.get(GenerationTaskRow, task_id)
                            if task is None or task.status in {"cancelled", "timeout"}:
                                return
                            if task.status == "running":
                                task.output_text = "".join(content_parts)
                                await session.commit()
        if not completed:
            raise ValueError("模型未发送完成信号")
        result = extract_json_targeted_optimization("".join(content_parts))
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            config = await session.get(ModelConfigRow, task.config_id) if task else None
            if task is None or task.status in {"cancelled", "succeeded", "timeout"}:
                return
            if config is None or config.config_revision != task.config_revision:
                set_task_status(task, "failed")
                task.error_category = "模型配置已变更，请重新发起任务"
                task.output_text = None
                task.record_json = None
            else:
                resume = await session.get(ResumeVersionRow, task.resume_id) if task.resume_id is not None else None
                if resume is None or resume.raw_revision != task.raw_revision:
                    set_task_status(task, "failed")
                    task.error_category = "简历版本已变化，无法关联定向优化结果"
                    task.output_text = None
                    task.record_json = None
                elif task.job_target_id is None:
                    set_task_status(task, "failed")
                    task.error_category = "岗位目标已变化，无法关联定向优化结果"
                    task.output_text = None
                    task.record_json = None
                else:
                    target = await session.get(JobTargetRow, task.job_target_id)
                    if target is None:
                        set_task_status(task, "failed")
                        task.error_category = "岗位目标已删除，无法关联定向优化结果"
                        task.output_text = None
                        task.record_json = None
                    else:
                        record_id = uuid.uuid4().hex
                        target_snapshot = {
                            "id": target.id,
                            "position_name": target.position_name,
                            "jd": target.jd,
                            "company": target.company,
                        }
                        record = OptimizationRecordRow(
                            id=record_id,
                            task_id=task.id,
                            resume_id=task.resume_id,
                            operation_type="targeted_optimization",
                            raw_revision=task.raw_revision,
                            input_snapshot=json.dumps(snapshot, ensure_ascii=False),
                            output_text=json.dumps(result, ensure_ascii=False),
                            config_revision=task.config_revision,
                            structure_revision=structure_revision,
                            job_target_id=task.job_target_id,
                            target_snapshot=json.dumps(target_snapshot, ensure_ascii=False),
                            created_at=datetime.now(timezone.utc).isoformat(),
                        )
                        session.add(record)
                        set_task_status(task, "succeeded")
                        task.output_text = json.dumps(result, ensure_ascii=False)
                        task.record_json = json.dumps(
                            {
                                "id": record_id,
                                "type": "targeted_optimization",
                                "resume_id": task.resume_id,
                                "job_target_id": task.job_target_id,
                                "raw_revision": task.raw_revision,
                                "structure_revision": structure_revision,
                                "input_snapshot": snapshot,
                                "target_snapshot": target_snapshot,
                                "output": result,
                                "config_revision": task.config_revision,
                            },
                            ensure_ascii=False,
                        )
            await session.commit()
    except httpx.TimeoutException:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型响应超时；可调大 OFFRESUME_TASK_TIMEOUT_SECONDS 后重试"
                task.output_text = None
                task.record_json = None
                await session.commit()
    except ValueError as error:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = str(error) or "模型返回的定向优化结果不完整或格式不可用"
                task.output_text = None
                task.record_json = None
                await session.commit()
    except httpx.HTTPError:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型返回的定向优化结果不完整或格式不可用"
                task.output_text = None
                task.record_json = None
                await session.commit()


@app.post("/api/targeted-optimization-tasks")
async def create_targeted_optimization_task(payload: TargetedOptimizationInput) -> dict[str, Any]:
    """创建定向优化任务（需外发确认）：固定输入快照、所选目标与本次类别/强度参数，返回 task_id。"""
    async with SessionFactory() as session:
        context = await targeted_optimization_request_context(session, payload)
        # 实际类别/强度在创建时定格进任务参数；覆盖不写回版本默认类别（工单 09）
        job_category = resolve_task_job_category(context.resume.job_category, payload.job_category)
        strength = validate_strength(payload.strength)
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="targeted_optimization",
            resume_id=context.resume.id,
            job_target_id=context.target.id,
            raw_revision=context.resume.raw_revision,
            config_id=context.config.id,
            config_revision=context.config.config_revision,
            input_snapshot=json.dumps(context.snapshot, ensure_ascii=False),
            operation_params=json.dumps(
                {
                    "section_type": "targeted_optimization",
                    "job_target_id": context.target.id,
                    "allow_identity_info": payload.allow_identity_info,
                    "structure_revision": context.resume.structure_revision,
                    # 工单 09 接缝：实际使用的岗位类别与优化强度（重试沿用）
                    "job_category": job_category,
                    "strength": strength,
                },
                ensure_ascii=False,
            ),
        )
        session.add(task)
        await session.commit()
        return {
            "task_id": task_id,
            "input_snapshot": context.snapshot,
            "service": context.config.base_url,
            "config_revision": context.config.config_revision,
            "status": "created",
            "job_category": job_category,
            "strength": strength,
        }


@app.get("/api/targeted-optimization-tasks/{task_id}")
async def get_targeted_optimization_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        config = await session.get(ModelConfigRow, task.config_id)
        return {
            "task_id": task.id,
            "status": task.status,
            "record": json.loads(task.record_json) if task.record_json else None,
            "error_category": task.error_category,
            "input_snapshot": json.loads(task.input_snapshot) if task.input_snapshot else None,
            "service": config.base_url if config else None,
            "config_revision": task.config_revision,
        }


@app.get("/api/targeted-optimization-tasks/{task_id}/events")
async def stream_targeted_optimization_task(task_id: str) -> StreamingResponse:
    async def events():
        for _ in range(sse_poll_iterations()):
            async with SessionFactory() as session:
                task = await session.get(GenerationTaskRow, task_id)
                if task is None:
                    yield 'event: error\ndata: {"category":"任务不存在"}\n\n'
                    return
                payload = {
                    "task_id": task.id,
                    "status": task.status,
                    "output": task.output_text if task.status == "running" else None,
                    "record": json.loads(task.record_json) if task.record_json else None,
                    "error_category": task.error_category,
                }
                yield f"event: status\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if task.status in {"succeeded", "failed", "cancelled", "timeout"}:
                    return
            await asyncio.sleep(0.25)
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status == "running":
                set_task_status(task, "timeout")
                task.output_text = None
                task.record_json = None
                task.error_category = "生成任务超时"
                await session.commit()
        yield 'event: status\ndata: {"status":"timeout","error_category":"生成任务超时"}\n\n'

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.post("/api/targeted-optimization-tasks/{task_id}/start")
async def start_targeted_optimization_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status != "created":
            return {"task_id": task_id, "status": task.status}
    spawn_background_task(run_targeted_optimization_task(task_id))
    return {"task_id": task_id, "status": "running"}


@app.post("/api/targeted-optimization-tasks/{task_id}/cancel")
async def cancel_targeted_optimization_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status not in {"succeeded", "failed", "cancelled", "timeout"}:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = "用户已取消"
            await session.commit()
        return {"task_id": task.id, "status": task.status}


@app.post("/api/targeted-optimization-tasks/{task_id}/retry")
async def retry_targeted_optimization_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        previous = await session.get(GenerationTaskRow, task_id)
        return await _retry_failed_task(
            session,
            previous,
            task_types=frozenset({"targeted_optimization"}),
            not_found_detail="找不到可重试的定向优化任务。",
            not_retryable_detail="只有失败的定向优化任务可以重试。",
            no_selected_config_detail="请先选择模型配置后再重试定向优化。",
        )


def serialize_targeted_record(
    row: OptimizationRecordRow,
    *,
    resume_name: str | None,
    current_raw_revision: int | None,
    current_structure_revision: int | None,
    current_target: JobTargetRow | None,
    selected: ResumeVersionRow | None,
) -> dict[str, Any]:
    """序列化岗位定向优化记录：快照原样保留，输入/目标变更只在读取时标记旧内容（镜像工单 08）。"""
    target_snapshot = json.loads(row.target_snapshot or "{}")
    input_stale = (
        current_raw_revision is None
        or row.raw_revision != current_raw_revision
        or (current_structure_revision is not None and row.structure_revision != current_structure_revision)
    )
    target_stale = current_target is None or any(
        getattr(current_target, field) != target_snapshot.get(field) for field in ("position_name", "jd", "company")
    )
    try:
        output = json.loads(row.output_text)
    except (TypeError, ValueError):
        output = {"resume_text": row.output_text or "", "missing_keywords": [], "missing_skills": []}
    states = record_suggestion_states(row)
    suggestions = []
    for item in derive_record_suggestions(row):
        state_entry = states.get(item["id"]) or {}
        state = str(state_entry.get("state") or "pending")
        if state not in {"pending", "accepted", "rejected", "edited"}:
            state = "pending"
        suggestions.append(
            {
                **item,
                "state": state,
                "decided_at": state_entry.get("decided_at"),
                "conflict": suggestion_conflict(row, item, selected),
            }
        )
    return {
        "id": row.id,
        "task_id": row.task_id,
        "type": "targeted_optimization",
        "created_at": row.created_at,
        "resume_id": row.resume_id,
        "resume_name": resume_name,
        "job_target_id": row.job_target_id,
        "raw_revision": row.raw_revision,
        "structure_revision": row.structure_revision,
        "config_revision": row.config_revision,
        "input_snapshot": json.loads(row.input_snapshot),
        "target_snapshot": target_snapshot,
        "output": output,
        "suggestion_states": states,
        "suggestions": suggestions,
        "input_stale": input_stale,
        "target_stale": target_stale,
    }


@app.get("/api/targeted-optimization-records")
async def list_targeted_optimization_records(job_target_id: int | None = None) -> dict[str, Any]:
    """当前选中版本的岗位定向优化记录列表，可按岗位目标筛选；按创建时间倒序。"""
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            return {"records": [], "resume_id": None, "resume_name": None}
        statement = select(OptimizationRecordRow).where(
            OptimizationRecordRow.resume_id == selected.id,
            OptimizationRecordRow.operation_type == "targeted_optimization",
        )
        if job_target_id is not None:
            statement = statement.where(OptimizationRecordRow.job_target_id == job_target_id)
        rows = (
            (
                await session.execute(
                    statement.order_by(OptimizationRecordRow.created_at.desc(), OptimizationRecordRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        version = await session.get(ResumeVersionRow, selected.id)
        records = []
        for row in rows:
            target = await session.get(JobTargetRow, row.job_target_id) if row.job_target_id is not None else None
            records.append(
                serialize_targeted_record(
                    row,
                    resume_name=selected.name,
                    current_raw_revision=version.raw_revision if version else None,
                    current_structure_revision=version.structure_revision if version else None,
                    current_target=target,
                    selected=selected,
                )
            )
        return {"records": records, "resume_id": selected.id, "resume_name": selected.name}


@app.get("/api/targeted-optimization-records/{record_id}")
async def get_targeted_optimization_record(record_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await session.get(OptimizationRecordRow, record_id)
        if row is None or row.operation_type != "targeted_optimization":
            raise HTTPException(status_code=404, detail="岗位定向优化记录不存在。")
        version = await session.get(ResumeVersionRow, row.resume_id) if row.resume_id is not None else None
        target = await session.get(JobTargetRow, row.job_target_id) if row.job_target_id is not None else None
        selected = await selected_version_row(session)
        return {
            "record": serialize_targeted_record(
                row,
                resume_name=version.name if version else None,
                current_raw_revision=version.raw_revision if version else None,
                current_structure_revision=version.structure_revision if version else None,
                current_target=target,
                selected=selected,
            )
        }


@app.get("/api/results")
async def list_results() -> dict[str, Any]:
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            return {"records": [], "resume_id": None, "resume_name": None}
        optimization_rows = (
            (
                await session.execute(
                    select(OptimizationRecordRow).where(
                        OptimizationRecordRow.resume_id == selected.id,
                        # 岗位定向优化记录（工单 10）有独立列表，不混入结果页优化记录
                        OptimizationRecordRow.operation_type != "targeted_optimization",
                    )
                )
            )
            .scalars()
            .all()
        )
        diagnosis_rows = (
            (await session.execute(select(DiagnosisRecordRow).where(DiagnosisRecordRow.resume_id == selected.id)))
            .scalars()
            .all()
        )
        records: list[dict[str, Any]] = []
        for row in optimization_rows:
            snapshot = json.loads(row.input_snapshot)
            if row.operation_type == "entry_optimization":
                section_type = snapshot.get("section_type", "")
                section_title = LABELS.get(section_type, section_type)
                title = f"单条经历优化 · {section_title} · 条目 {int(snapshot.get('entry_index', 0)) + 1}"
                scope = f"{section_title} · 条目 {int(snapshot.get('entry_index', 0)) + 1}"
            else:
                title = "全文润色 · 全部模块"
                scope = "当前结构化简历全文"
            records.append(
                {
                    "id": row.id,
                    "task_id": row.task_id,
                    "type": row.operation_type,
                    "title": title,
                    "created_at": row.created_at,
                    "raw_revision": row.raw_revision,
                    "structure_revision": row.structure_revision,
                    "scope": scope,
                    "resume_id": selected.id,
                    "resume_name": selected.name,
                }
            )
        for row in diagnosis_rows:
            records.append(
                {
                    "id": row.id,
                    "task_id": row.task_id,
                    "type": "resume_diagnosis",
                    "title": "全文诊断 · 全部模块",
                    "created_at": row.created_at,
                    "raw_revision": row.raw_revision,
                    "structure_revision": row.structure_revision,
                    "scope": "当前结构化简历全文",
                    "resume_id": selected.id,
                    "resume_name": selected.name,
                }
            )
        records.sort(key=lambda item: item["created_at"], reverse=True)
        return {"records": records, "resume_id": selected.id, "resume_name": selected.name}


@app.get("/api/diagnosis-records")
async def list_diagnosis_records() -> dict[str, Any]:
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            return {"records": []}
        rows = (
            (
                await session.execute(
                    select(DiagnosisRecordRow)
                    .where(DiagnosisRecordRow.resume_id == selected.id)
                    .order_by(DiagnosisRecordRow.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return {
            "records": [
                {
                    "id": row.id,
                    "task_id": row.task_id,
                    "type": "resume_diagnosis",
                    "title": "全文诊断 · 全部模块",
                    "created_at": row.created_at,
                    "raw_revision": row.raw_revision,
                    "structure_revision": row.structure_revision,
                    "scope": "当前结构化简历全文",
                    "resume_id": selected.id,
                    "resume_name": selected.name,
                    "input_snapshot": json.loads(row.input_snapshot),
                    "diagnosis": json.loads(row.diagnosis_json),
                    "config_revision": row.config_revision,
                }
                for row in rows
            ]
        }


@app.get("/api/optimization-records")
async def list_optimization_records() -> dict[str, Any]:
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            return {"records": []}
        rows = (
            (
                await session.execute(
                    select(OptimizationRecordRow)
                    .where(
                        OptimizationRecordRow.resume_id == selected.id,
                        # 岗位定向优化记录（工单 10）走独立列表端点，不混入全文/单条优化列表
                        OptimizationRecordRow.operation_type != "targeted_optimization",
                    )
                    .order_by(OptimizationRecordRow.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return {
            "records": [
                {
                    "id": row.id,
                    "task_id": row.task_id,
                    "type": row.operation_type,
                    "created_at": row.created_at,
                    "raw_revision": row.raw_revision,
                    "structure_revision": row.structure_revision,
                    "resume_id": selected.id,
                    "resume_name": selected.name,
                    "input_snapshot": json.loads(row.input_snapshot),
                    "output": row.output_text,
                    "config_revision": row.config_revision,
                }
                for row in rows
            ]
        }


@app.delete("/api/diagnosis-records/{record_id}")
async def delete_diagnosis_record(record_id: str) -> dict[str, bool]:
    async with SessionFactory() as session:
        row = await session.get(DiagnosisRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="诊断记录不存在。")
        task = await session.get(GenerationTaskRow, row.task_id)
        if task is not None:
            set_task_status(task, "result_deleted")
            task.output_text = None
            task.record_json = None
            task.input_snapshot = json.dumps({"scope": "deleted"})
            task.result_deleted_at = datetime.now(timezone.utc).isoformat()
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


@app.get("/api/diagnosis-records/{record_id}")
async def get_diagnosis_record(record_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await session.get(DiagnosisRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="诊断记录不存在。")
        return {
            "record": {
                "id": row.id,
                "task_id": row.task_id,
                "type": "resume_diagnosis",
                "title": "全文诊断 · 全部模块",
                "created_at": row.created_at,
                "raw_revision": row.raw_revision,
                "structure_revision": row.structure_revision,
                "scope": "当前结构化简历全文",
                "input_snapshot": json.loads(row.input_snapshot),
                "diagnosis": json.loads(row.diagnosis_json),
                "config_revision": row.config_revision,
            }
        }


@app.get("/api/optimization-records/{record_id}")
async def get_optimization_record(record_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await session.get(OptimizationRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="优化记录不存在。")
        snapshot = json.loads(row.input_snapshot)
        if row.operation_type == "entry_optimization":
            section_title = LABELS.get(snapshot.get("section_type", ""), snapshot.get("section_type", ""))
            title = f"单条经历优化 · {section_title} · 条目 {int(snapshot.get('entry_index', 0)) + 1}"
            scope = f"{section_title} · 条目 {int(snapshot.get('entry_index', 0)) + 1}"
        elif row.operation_type == "targeted_optimization":
            title = optimization_record_title(row)
            scope = "岗位定向优化"
        else:
            title = "全文润色 · 全部模块"
            scope = "当前结构化简历全文"
        return {
            "record": {
                "id": row.id,
                "task_id": row.task_id,
                "type": row.operation_type,
                "title": title,
                "created_at": row.created_at,
                "raw_revision": row.raw_revision,
                "structure_revision": row.structure_revision,
                "scope": scope,
                "input_snapshot": snapshot,
                "output": row.output_text,
                "config_revision": row.config_revision,
                # 工单 04：处理状态独立保存在记录上；原始建议/结果（snapshot/output）保持不可变
                "suggestion_states": record_suggestion_states(row),
                "suggestions": derive_record_suggestions(row),
            }
        }


@app.delete("/api/optimization-records/{record_id}")
async def delete_optimization_record(record_id: str) -> dict[str, bool]:
    async with SessionFactory() as session:
        row = await session.get(OptimizationRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="优化记录不存在。")
        task = await session.get(GenerationTaskRow, row.task_id)
        if task is not None:
            set_task_status(task, "result_deleted")
            task.output_text = None
            task.record_json = None
            task.input_snapshot = json.dumps({"scope": "deleted"})
            task.result_deleted_at = datetime.now(timezone.utc).isoformat()
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


@app.post("/api/optimization-tasks/{task_id}/cancel")
async def cancel_optimization_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status not in {"succeeded", "failed", "cancelled", "timeout"}:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.error_category = "用户已取消"
            await session.commit()
        return {"task_id": task.id, "status": task.status}


@app.delete("/api/generation-tasks/{task_id}")
async def delete_generation_task(task_id: str) -> dict[str, bool]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status in {"created", "running"}:
            raise HTTPException(status_code=409, detail="只能删除已进入终态的任务。")
        await session.delete(task)
        await session.commit()
        return {"deleted": True}


async def job_target_bound_tables(session: AsyncSession) -> list[str]:
    """发现绑定了 job_target_id 列的表（除 job_targets 自身）。

    工单 08/10 会为匹配记录、岗位定向优化记录与任务补 job_target_id 绑定列；
    删除路径按列存在性动态发现，届时无需修改删除端点——新表/新列自动接入级联。
    """
    tables = (await session.execute(text("SHOW TABLES"))).scalars().all()
    bound: list[str] = []
    for table in tables:
        if table == "job_targets":
            continue
        columns = await session.execute(text(f"SHOW COLUMNS FROM `{table}` LIKE 'job_target_id'"))
        if columns.first() is not None:
            bound.append(str(table))
    return bound


async def purge_job_target_bound_rows(session: AsyncSession, target_id: int) -> dict[str, Any]:
    """岗位目标删除级联：先取消绑定该目标的在途任务，再删除绑定行（规格：确认后先取消再级联）。"""
    now = datetime.now(timezone.utc).isoformat()
    cancelled = 0
    for table in await job_target_bound_tables(session):
        if table == "generation_tasks":
            running = (
                (
                    await session.execute(
                        text(
                            "SELECT id FROM generation_tasks "
                            "WHERE job_target_id = :target_id AND status IN ('created', 'running')"
                        ),
                        {"target_id": target_id},
                    )
                )
                .scalars()
                .all()
            )
            cancelled = len(running)
            if running:
                # 与 set_task_status 同语义：终态写 terminal_at、清空部分输出
                await session.execute(
                    text(
                        "UPDATE generation_tasks SET status = 'cancelled', terminal_at = :now, "
                        "error_category = '岗位目标已删除', output_text = NULL, record_json = NULL "
                        "WHERE job_target_id = :target_id AND status IN ('created', 'running')"
                    ),
                    {"now": now, "target_id": target_id},
                )
        await session.execute(
            text(f"DELETE FROM `{table}` WHERE job_target_id = :target_id"),
            {"target_id": target_id},
        )
    return {"cancelled_running_tasks": cancelled}


async def job_target_deletion_impact(session: AsyncSession, target: JobTargetRow) -> dict[str, Any]:
    """删除前影响预览：绑定该目标的在途任务与记录计数（08/10 绑定列到位后自动增长）。"""
    impact: dict[str, Any] = {"tasks": 0, "running_tasks": 0, "bound_records": {}}
    for table in await job_target_bound_tables(session):
        count = (
            await session.execute(
                text(f"SELECT COUNT(*) FROM `{table}` WHERE job_target_id = :target_id"),
                {"target_id": target.id},
            )
        ).scalar()
        count = int(count or 0)
        if table == "generation_tasks":
            impact["tasks"] = count
            running = (
                await session.execute(
                    text(
                        "SELECT COUNT(*) FROM generation_tasks "
                        "WHERE job_target_id = :target_id AND status IN ('created', 'running')"
                    ),
                    {"target_id": target.id},
                )
            ).scalar()
            impact["running_tasks"] = int(running or 0)
        else:
            impact["bound_records"][table] = count
    return {
        "target": serialize_job_target(target),
        **impact,
    }


async def delete_version_with_cascade(session: AsyncSession, version_id: int) -> dict[str, Any]:
    """删除一份简历版本：校验后先取消其在途任务，再级联删除记录、任务与快照。

    普通删除至少保留一份版本（清空全部数据走 /api/clear-all，不受此限制）。
    删除当前选中版本后，自动选中剩余版本中最近更新的一份。
    """
    versions = (await session.execute(select(ResumeVersionRow))).scalars().all()
    target = next((row for row in versions if row.id == version_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="简历版本不存在。")
    if len(versions) <= 1:
        raise HTTPException(status_code=409, detail="至少保留一份简历版本；如需清空请使用「清空全部数据」。")
    running_tasks = (
        (
            await session.execute(
                select(GenerationTaskRow).where(
                    GenerationTaskRow.resume_id == version_id,
                    GenerationTaskRow.status.in_(["created", "running"]),
                )
            )
        )
        .scalars()
        .all()
    )
    for task in running_tasks:
        set_task_status(task, "cancelled")
        task.output_text = None
        task.record_json = None
        task.error_category = "简历版本已删除"
    # 面试准备（工单 08 AC10）：随来源简历版本级联删除——记录、题目版本、
    # 编辑历史、输入快照与档案引用行一并清理
    interview_ids = (
        (await session.execute(select(InterviewRecordRow.id).where(InterviewRecordRow.resume_id == version_id)))
        .scalars()
        .all()
    )
    if interview_ids:
        slot_ids = (
            (
                await session.execute(
                    select(InterviewQuestionRow.id).where(InterviewQuestionRow.record_id.in_(interview_ids))
                )
            )
            .scalars()
            .all()
        )
        if slot_ids:
            await session.execute(
                delete(InterviewQuestionVersionRow).where(InterviewQuestionVersionRow.question_id.in_(slot_ids))
            )
            await session.execute(delete(InterviewQuestionRow).where(InterviewQuestionRow.id.in_(slot_ids)))
        await session.execute(
            delete(InterviewEditHistoryRow).where(InterviewEditHistoryRow.record_id.in_(interview_ids))
        )
        await session.execute(
            delete(CareerEntryReferenceRow).where(
                CareerEntryReferenceRow.ref_kind == "generation_record",
                CareerEntryReferenceRow.ref_id.in_([str(item) for item in interview_ids]),
            )
        )
        await session.execute(delete(InterviewRecordRow).where(InterviewRecordRow.id.in_(interview_ids)))
    for model in (
        OptimizationRecordRow,
        DiagnosisRecordRow,
        MatchingRecordRow,
        AtsRecordRow,
        RiskRecordRow,
        GenerationTaskRow,
        JobTargetRow,
        ResumeHistoryRow,
        ResumeSourceFileRow,
        CareerExtractCandidateRow,
    ):
        await session.execute(delete(model).where(model.resume_id == version_id))
    # 求职文档随简历版本级联删除：先删编辑历史，再删记录（快照/原始结果在行内）
    document_ids = (
        (await session.execute(select(JobDocumentRow.id).where(JobDocumentRow.resume_id == version_id))).scalars().all()
    )
    if document_ids:
        await session.execute(delete(JobDocumentHistoryRow).where(JobDocumentHistoryRow.document_id.in_(document_ids)))
        await session.execute(delete(JobDocumentRow).where(JobDocumentRow.resume_id == version_id))
    # 职业档案：来源简历删除后条目保留、来源标记已删除（名称快照留存）；
    # 该简历对档案条目的引用行随简历一并删除（成品快照随简历消失）
    await session.execute(
        update(CareerEntrySourceRow).where(CareerEntrySourceRow.resume_id == version_id).values(source_status="deleted")
    )
    await session.execute(
        delete(CareerEntryReferenceRow).where(
            CareerEntryReferenceRow.ref_kind == "resume",
            CareerEntryReferenceRow.ref_id == str(version_id),
        )
    )
    was_selected = target.is_selected
    await session.delete(target)
    selected_id: int | None = None
    if was_selected:
        remaining = sorted(
            (row for row in versions if row.id != version_id),
            key=lambda row: (row.updated_at, row.id),
            reverse=True,
        )
        if remaining:
            remaining[0].is_selected = True
            selected_id = remaining[0].id
    await session.commit()
    return {"deleted": True, "cancelled_running_tasks": len(running_tasks), "selected_id": selected_id}


@app.delete("/api/resume-versions/{version_id}")
async def delete_resume_version(version_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        return await delete_version_with_cascade(session, version_id)


@app.get("/api/resume-versions/{version_id}/compare")
async def compare_resume_version(version_id: int) -> dict[str, Any]:
    """比较当前选中简历版本与另一版本（工单 02，严格只读）。

    base = 当前选中版本，other = 路径中的对照版本；不能与自身比较。
    返回模块/条目差异与原始文本差异，不做任何写入，也不做 AI 优劣评分。
    """
    async with SessionFactory() as session:
        base = await selected_version_row(session)
        if base is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的简历")
        other = await session.get(ResumeVersionRow, version_id)
        if other is None:
            raise HTTPException(status_code=404, detail="简历版本不存在。")
        if other.id == base.id:
            raise HTTPException(status_code=422, detail="不能与当前选中版本比较自身。")
        return compare_version_rows(base, other)


@app.get("/api/resume-versions/{version_id}/deletion-impact")
async def resume_version_deletion_impact(version_id: int) -> dict[str, Any]:
    """删除前影响预览：该版本及将一并删除的记录、任务与输入快照计数。"""
    async with SessionFactory() as session:
        version = await session.get(ResumeVersionRow, version_id)
        if version is None:
            raise HTTPException(status_code=404, detail="简历版本不存在。")
        versions = (await session.execute(select(ResumeVersionRow.id))).scalars().all()

        async def count_of(model: Any) -> int:
            rows = (await session.execute(select(model.id).where(model.resume_id == version_id))).scalars().all()
            return len(rows)

        running = (
            (
                await session.execute(
                    select(GenerationTaskRow.id).where(
                        GenerationTaskRow.resume_id == version_id,
                        GenerationTaskRow.status.in_(["created", "running"]),
                    )
                )
            )
            .scalars()
            .all()
        )
        source_file = (
            await session.execute(select(ResumeSourceFileRow.id).where(ResumeSourceFileRow.resume_id == version_id))
        ).scalar_one_or_none()
        task_count = await count_of(GenerationTaskRow)
        return {
            "version": serialize_version(version),
            "is_last": len(versions) <= 1,
            "optimization_records": await count_of(OptimizationRecordRow),
            "diagnosis_records": await count_of(DiagnosisRecordRow),
            "matching_records": await count_of(MatchingRecordRow),
            "ats_records": await count_of(AtsRecordRow),
            "risk_records": await count_of(RiskRecordRow),
            "interview_records": await count_of(InterviewRecordRow),
            "tasks": task_count,
            "running_tasks": len(running),
            # 每个生成任务携带一份输入快照；记录自身的快照随记录计数展示
            "input_snapshots": task_count,
            "edit_history": await count_of(ResumeHistoryRow),
            "source_file": source_file is not None,
        }


@app.delete("/api/resume/current")
async def delete_current_resume() -> dict[str, Any]:
    """删除当前选中简历版本（V1：与版本删除同规则，至少保留一份）。"""
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            raise HTTPException(status_code=404, detail="当前没有简历。")
        return await delete_version_with_cascade(session, selected.id)


@app.delete("/api/clear-all")
async def clear_all_local_data() -> dict[str, Any]:
    async with SessionFactory() as session:
        running_tasks = (
            (
                await session.execute(
                    select(GenerationTaskRow).where(GenerationTaskRow.status.in_(["created", "running"]))
                )
            )
            .scalars()
            .all()
        )
        for task in running_tasks:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = "本地数据已清空"
        for model_config in (await session.execute(select(ModelConfigRow))).scalars().all():
            await session.delete(model_config)
        for row in (await session.execute(select(CustomTemplateRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(OptimizationRecordRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(DiagnosisRecordRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(MatchingRecordRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(AtsRecordRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(RiskRecordRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(JobDocumentHistoryRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(JobDocumentRow))).scalars().all():
            await session.delete(row)
        for row in (await session.execute(select(JobTargetRow))).scalars().all():
            await session.delete(row)
        for task in (await session.execute(select(GenerationTaskRow))).scalars().all():
            await session.delete(task)
        for entry in (await session.execute(select(ResumeHistoryRow))).scalars().all():
            await session.delete(entry)
        for table in (
            CareerEntryReferenceRow,
            CareerEntrySourceRow,
            CareerEntryHistoryRow,
            CareerEntryRow,
            CareerExtractCandidateRow,
        ):
            for row in (await session.execute(select(table))).scalars().all():
                await session.delete(row)
        for version in (await session.execute(select(ResumeVersionRow))).scalars().all():
            await session.delete(version)
        for source_file in (await session.execute(select(ResumeSourceFileRow))).scalars().all():
            await session.delete(source_file)
        for identity_field in (await session.execute(select(IdentityFieldRow))).scalars().all():
            await session.delete(identity_field)
        # 面试准备（工单 08）：清空全部数据一并清理记录、题目、版本与历史
        for table in (
            InterviewEditHistoryRow,
            InterviewQuestionVersionRow,
            InterviewQuestionRow,
            InterviewRecordRow,
        ):
            for row in (await session.execute(select(table))).scalars().all():
                await session.delete(row)
        legacy = await current_row(session)
        if legacy is not None:
            await session.delete(legacy)
        await session.commit()
        return {"deleted": True, "cancelled_running_tasks": len(running_tasks)}


# ---------------------------------------------------------------------------
# 加密全量备份与原子恢复（V2 工单 12）
# ---------------------------------------------------------------------------


@app.exception_handler(backup_module.BackupError)
async def backup_error_handler(_: Request, exc: backup_module.BackupError) -> JSONResponse:
    """备份/恢复管线错误统一出口：固定 error 码 + 中文文案，不携带业务内容。"""
    return JSONResponse(status_code=exc.status_code, content={"error": exc.error, "message": exc.message})


@app.get("/api/backup/inventory")
async def backup_inventory() -> dict[str, Any]:
    """备份前全量内容清单：每表与分类的数量，不含业务正文（工单 12 AC1）。

    由实例锁闸门保护（非公开端点）：锁定/迁移中一律 423。
    """
    async with SessionFactory() as session:
        return await backup_module.build_inventory(session)


class BackupCreateInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    passphrase: str = Field(min_length=1, max_length=1024)
    confirmation: str = Field(min_length=1, max_length=1024)


class BackupPathPassphraseInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    passphrase: str = Field(min_length=1, max_length=1024)


class BackupRestoreInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    passphrase: str = Field(min_length=1, max_length=1024)
    # 可选：源实例密码（恢复 API Key 分层封装用）；不提供则配置标为需重新配置
    source_instance_password: str | None = Field(default=None, max_length=1024)
    # 可选：替换前备份写入的用户路径（与本次恢复同一备份口令加密）
    pre_replace_backup_path: str | None = Field(default=None, max_length=4096)


async def _build_backup_bytes(passphrase: str) -> tuple[bytes, dict[str, Any]]:
    """导出当前实例全量数据并构造备份文件字节（创建端点与替换前备份共用）。

    API Key 密文额外由源实例 password_hash 派生的封装密钥保护（AC4）：
    备份口令单独不能恢复模型密钥。
    """
    async with SessionFactory() as session:
        lock_row = await _load_instance_lock(session)
        if lock_row is None:
            raise backup_module.BackupError("instance_not_initialized", "实例尚未设置密码。", status_code=409)
        inventory = await backup_module.build_inventory(session)
        rows = await backup_module.export_rows(session)
        api_keys: dict[str, str] = {}
        wrap_key = backup_module.derive_api_key_wrap_key(lock_row.password_hash)
        for config in (await session.execute(select(ModelConfigRow))).scalars().all():
            if not config.api_key_ciphertext:
                continue
            api_keys[str(config.id)] = (
                Fernet(wrap_key).encrypt(config.api_key_ciphertext.encode("utf-8")).decode("ascii")
            )
        instance_material = {"password_salt": lock_row.password_salt}
    file_bytes = backup_module.build_backup_file(
        passphrase=passphrase,
        rows=rows,
        api_keys=api_keys,
        inventory=inventory,
        instance_material=instance_material,
    )
    return file_bytes, inventory


def _write_backup_atomic(target: Path, file_bytes: bytes) -> None:
    """临时文件 + 原子改名落盘；失败清理半截文件并抛 BackupError。"""
    backup_module.check_free_space(str(target.parent), len(file_bytes))
    tmp = target.with_name(target.name + ".part")
    try:
        tmp.write_bytes(file_bytes)
        os.replace(tmp, target)
    except OSError as error:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise backup_module.BackupError("backup_write_failed", "备份文件写入失败，未生成完整备份。") from error


@app.post("/api/backup/preview")
async def preview_backup(payload: BackupPathPassphraseInput) -> dict[str, Any]:
    """恢复前验证与预览（工单 12 AC5/AC6）。

    管线：读信封 → 格式兼容 → 完整性(SHA-256) → 口令解密 → 关联完整性
    → 空间预检；只返回数量级元数据，不暴露业务正文，不改动任何数据。
    """
    target = Path(payload.path)
    try:
        data = target.read_bytes()
    except OSError:
        raise backup_module.BackupError("backup_file_invalid", "备份文件不存在或不可读。")
    envelope = backup_module.read_envelope(data)
    backup_module.check_format_compatibility(envelope)
    backup_payload = backup_module.decrypt_payload(envelope, payload.passphrase)
    migrated = backup_module.migrate_payload(backup_payload, envelope)
    backup_module.validate_relational_integrity(migrated)
    # 空间预检：恢复要在临时空间落迁移载荷
    backup_module.check_free_space(tempfile.gettempdir(), backup_module.estimate_required_bytes(migrated))

    async with SessionFactory() as session:
        replacement = await backup_module.build_replacement_scope(session)
    return {
        "created_at": migrated.get("created_at", envelope.get("created_at")),
        "format_version": int(envelope["format_version"]),
        "migrated_from": (
            int(envelope["format_version"])
            if int(envelope["format_version"]) < backup_module.CURRENT_FORMAT_VERSION
            else None
        ),
        "backup_scope": migrated.get("scope", envelope.get("scope", [])),
        "backup_categories": migrated.get("categories", envelope.get("categories", [])),
        "backup_total_rows": migrated.get("total_rows", envelope.get("total_rows", 0)),
        "replacement_scope": replacement["scope"],
        "replacement_total_rows": replacement["total_rows"],
    }


@app.post("/api/backup/create")
async def create_backup(payload: BackupCreateInput) -> dict[str, Any]:
    """创建加密全量备份到用户选择的路径（工单 12 AC1-AC4）。

    - 口令两次输入 + 最低强度，校验失败不落盘；口令不入库、不入文件。
    - 普通业务数据由备份口令整体加密；API Key 密文额外由源实例密码派生的
      封装密钥保护（备份口令单独不能恢复模型密钥）。
    - 不覆盖既有文件（用户另存的备份不被应用覆盖）。
    """
    backup_module.validate_backup_passphrase(payload.passphrase, payload.confirmation)
    target = Path(payload.path)
    if target.exists():
        return JSONResponse(
            status_code=409,
            content={"error": "backup_file_exists", "message": "目标路径已存在文件，不覆盖既有备份。"},
        )
    if not target.parent.is_dir():
        return JSONResponse(
            status_code=400,
            content={"error": "backup_path_invalid", "message": "备份目录不存在或不可写。"},
        )

    file_bytes, inventory = await _build_backup_bytes(payload.passphrase)
    _write_backup_atomic(target, file_bytes)

    envelope = json.loads(file_bytes.decode("utf-8"))
    logging.getLogger("offresume.backup").info(
        "备份已创建：%s（格式 v%s，%s 行）",
        target.name,
        envelope["format_version"],
        inventory["total_rows"],
    )
    return {
        "path": str(target),
        "created_at": envelope["created_at"],
        "format_version": envelope["format_version"],
        "total_rows": inventory["total_rows"],
        "scope": inventory["scope"],
        "categories": inventory["categories"],
    }


def _recover_model_config_row(
    row: dict[str, Any],
    api_keys: dict[str, str],
    source_wrap_key: bytes | None,
) -> tuple[str, bool, bool]:
    """恢复一条模型配置的 API Key 层（AC10）。

    返回 (api_key_ciphertext, needs_reconfigure, recovered)：
    - 有源密码且封装可解、且部署密钥层本机可用 → 恢复密文，计 recovered；
    - 有备份密钥但无源密码 / 部署密钥层不可用 → 空密文 + 需重新配置；
    - 备份时本就无密钥 → 空密文，无需重新配置。
    """
    wrapped = api_keys.get(str(row.get("id")))
    if wrapped is None:
        # 备份时该配置就没有 API Key：恢复空密文，无需重新配置
        return "", False, False
    if source_wrap_key is None:
        return "", True, False
    try:
        ciphertext = Fernet(source_wrap_key).decrypt(wrapped.encode("ascii")).decode("utf-8")
        # 部署密钥层校验：目标部署密钥与源不同则密文不可用 → 标为需重新配置
        decrypt_api_key(ciphertext)
    except (InvalidToken, UnicodeError, RuntimeError):
        return "", True, False
    return ciphertext, False, True


@app.post("/api/backup/restore")
async def restore_backup(payload: BackupRestoreInput) -> Any:
    """恢复备份到当前实例（工单 12 AC5-AC13）。

    管线：验证（口令/完整性/格式/空间/关联 + 源密码封装可解）→ 可选替换前
    备份 → 受保护临时空间迁移 → 单事务原子替换 → 临时材料清理 → 会话失效。
    任何失败回滚事务，目标实例数据保持不变且不锁定实例。
    """
    temp_dir: str | None = None
    try:
        # ---------- 恢复前验证（AC5：全部先于任何改动） ----------
        target = Path(payload.path)
        try:
            data = target.read_bytes()
        except OSError:
            raise backup_module.BackupError("backup_file_invalid", "备份文件不存在或不可读。")
        envelope = backup_module.read_envelope(data)
        backup_module.check_format_compatibility(envelope)
        backup_payload = backup_module.decrypt_payload(envelope, payload.passphrase)
        migrated = backup_module.migrate_payload(backup_payload, envelope)
        backup_module.validate_relational_integrity(migrated)
        backup_module.check_free_space(tempfile.gettempdir(), backup_module.estimate_required_bytes(migrated))

        api_keys: dict[str, str] = dict(migrated.get("api_keys") or {})
        source_wrap_key: bytes | None = None
        if payload.source_instance_password and api_keys:
            salt = (migrated.get("instance_material") or {}).get("password_salt")
            if not salt:
                raise backup_module.BackupError("backup_payload_invalid", "备份内容不完整，恢复已中止。")
            source_wrap_key = backup_module.derive_api_key_wrap_key_from_password(
                payload.source_instance_password, salt
            )
            # 源密码校验：任一封装解不开即拒绝（先于任何改动）
            try:
                Fernet(source_wrap_key).decrypt(next(iter(api_keys.values())).encode("ascii"))
            except InvalidToken as error:
                raise backup_module.BackupError("backup_source_password_invalid", "源实例密码不正确。") from error

        async with SessionFactory() as session:
            if await _load_instance_lock(session) is None:
                raise backup_module.BackupError("instance_not_initialized", "实例尚未设置密码。", status_code=409)

        # ---------- AC6：可选的加密替换前备份（用户路径） ----------
        pre_replace_path: str | None = None
        if payload.pre_replace_backup_path:
            pre_replace_path = payload.pre_replace_backup_path
            pre_target = Path(pre_replace_path)
            if pre_target.exists():
                raise backup_module.BackupError(
                    "backup_file_exists", "目标路径已存在文件，不覆盖既有备份。", status_code=409
                )
            if not pre_target.parent.is_dir():
                raise backup_module.BackupError("backup_path_invalid", "备份目录不存在或不可写。")
            pre_bytes, _ = await _build_backup_bytes(payload.passphrase)
            _write_backup_atomic(pre_target, pre_bytes)

        # ---------- 受保护临时空间迁移（AC7） ----------
        temp_dir = backup_module.make_protected_temp_dir()
        backup_module.write_migrated_payload(temp_dir, migrated)
        with open(os.path.join(temp_dir, "migrated-payload.json"), encoding="utf-8") as handle:
            staged = json.load(handle)
        rows = backup_module.restore_rows_json(staged["rows"])

        # API Key 分层恢复（AC10）：先补齐/覆写 model_configs 的密钥列，再做结构校验
        recovered = 0
        reconfigure = 0
        config_rows = rows.get("model_configs", [])
        for row in config_rows:
            ciphertext, needs_reconfig, got = _recover_model_config_row(row, api_keys, source_wrap_key)
            row["api_key_ciphertext"] = ciphertext
            row["api_key_reconfigure_required"] = needs_reconfig
            # US201：外发确认状态不继承为目标实例授权，恢复后需重新确认
            row["consented_base_url"] = None
            if got:
                recovered += 1
            elif needs_reconfig:
                reconfigure += 1
        backup_module.check_insertable(rows)

        # ---------- 单事务原子替换：失败整体回滚，目标数据不变（AC7） ----------
        # 在途任务先安全取消（与清空同模式），随后同事务删除运行时任务并替换业务数据
        await _cancel_inflight_tasks("实例数据恢复中")
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM generation_tasks"))
            for table_name, _ in reversed(backup_module.SCOPE_TABLES):
                await conn.execute(delete(Base.metadata.tables[table_name]))
            for table_name, _ in backup_module.SCOPE_TABLES:
                table_rows = rows.get(table_name) or []
                if table_rows:
                    await conn.execute(Base.metadata.tables[table_name].insert(), table_rows)

        # ---------- 临时材料清理（AC12：失败显示状态与位置，下次启动重试） ----------
        failed_location = backup_module.cleanup_temp_dir(temp_dir)
        temp_dir = None
        cleanup: dict[str, Any] = (
            {"status": "ok"} if failed_location is None else {"status": "failed", "location": failed_location}
        )

        # ---------- AC12：恢复后所有会话失效，需用目标实例密码重新解锁 ----------
        reset_instance_runtime_state()

        logging.getLogger("offresume.backup").info(
            "恢复完成：%s（格式 v%s，恢复 %s 行，API Key 恢复 %s / 需重配 %s）",
            target.name,
            envelope["format_version"],
            sum(len(v) for v in rows.values()),
            recovered,
            reconfigure,
        )
        return {
            "restored": True,
            "sessions_invalidated": True,
            "cleanup": cleanup,
            "api_keys_recovered": recovered,
            "api_keys_reconfigure_required": reconfigure,
            "pre_replace_backup_path": pre_replace_path,
            "format_version": int(envelope["format_version"]),
            "migrated_from": (
                int(envelope["format_version"])
                if int(envelope["format_version"]) < backup_module.CURRENT_FORMAT_VERSION
                else None
            ),
        }
    except backup_module.BackupError as error:
        return JSONResponse(
            status_code=error.status_code,
            content={"error": error.error, "message": error.message, "restored": False},
        )
    except Exception:
        logging.getLogger("offresume.backup").warning("恢复失败（内部错误），目标实例数据保持不变")
        return JSONResponse(
            status_code=500,
            content={
                "error": "backup_restore_failed",
                "message": "恢复失败，目标实例数据保持不变。",
                "restored": False,
            },
        )
    finally:
        if temp_dir is not None:
            backup_module.cleanup_temp_dir(temp_dir)


class IdentityFieldCreateInput(BaseModel):
    kind: str
    value: str = Field(max_length=500)
    label: str | None = Field(default=None, max_length=64)


class IdentityFieldUpdateInput(BaseModel):
    value: str | None = Field(default=None, max_length=500)
    label: str | None = Field(default=None, max_length=64)


class IdentityPreviewInput(BaseModel):
    allowed_ids: list[int] = Field(default_factory=list)


def serialize_identity_field(row: IdentityFieldRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "label": kind_label(row.kind, row.label),
        "value": row.value,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def validate_identity_kind(kind: str) -> None:
    if kind not in IDENTITY_FIELD_KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"身份资料类别无效：仅支持 {'、'.join(IDENTITY_FIELD_KINDS)}。",
        )


def validate_identity_value(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="身份资料内容不能为空。")
    return cleaned


@app.get("/api/identity-fields")
async def list_identity_fields() -> dict[str, Any]:
    """身份资料列表（按 id 升序）：只读展示，不含任何自动提取入口。"""
    async with SessionFactory() as session:
        rows = (await session.execute(select(IdentityFieldRow).order_by(IdentityFieldRow.id))).scalars().all()
        return {"fields": [serialize_identity_field(row) for row in rows]}


@app.post("/api/identity-fields")
async def create_identity_field(payload: IdentityFieldCreateInput) -> dict[str, Any]:
    """手动创建一条身份资料字段（工单 04 AC1）；仅此端点写入本表。"""
    validate_identity_kind(payload.kind)
    value = validate_identity_value(payload.value)
    label: str | None = None
    if payload.kind == "other":
        label = (payload.label or "").strip()
        if not label:
            raise HTTPException(status_code=422, detail="「其他」类别必须填写名称。")
    async with SessionFactory() as session:
        row = IdentityFieldRow(kind=payload.kind, label=label, value=value)
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return {"field": serialize_identity_field(row)}


@app.put("/api/identity-fields/{field_id}")
async def update_identity_field(field_id: int, payload: IdentityFieldUpdateInput) -> dict[str, Any]:
    """编辑身份资料字段：部分更新，未提交字段不动；不产生历史版本。"""
    async with SessionFactory() as session:
        row = await session.get(IdentityFieldRow, field_id)
        if row is None:
            raise HTTPException(status_code=404, detail="身份资料不存在。")
        if "value" in payload.model_fields_set:
            row.value = validate_identity_value(payload.value or "")
        if "label" in payload.model_fields_set:
            if row.kind != "other":
                raise HTTPException(status_code=422, detail="仅「其他」类别可修改名称。")
            label = (payload.label or "").strip()
            if not label:
                raise HTTPException(status_code=422, detail="「其他」类别必须填写名称。")
            row.label = label
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await session.commit()
        await session.refresh(row)
        return {"field": serialize_identity_field(row)}


@app.delete("/api/identity-fields/{field_id}")
async def delete_identity_field(field_id: int) -> dict[str, Any]:
    """删除一条身份资料字段；历史归属各记录自己的快照，不做级联改写。"""
    async with SessionFactory() as session:
        row = await session.get(IdentityFieldRow, field_id)
        if row is None:
            raise HTTPException(status_code=404, detail="身份资料不存在。")
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


@app.post("/api/identity-fields/preview")
async def preview_identity_release(payload: IdentityPreviewInput) -> dict[str, Any]:
    """按次放行预览：默认过滤直接身份信息，返回实际外发/被过滤的字段（工单 04 AC5）。

    样例文本由全部字段按「类别：值」拼接；真实生成流（06/08/09/11）复用
    app.identity.release_identity_fields 原语，本端点让可信使用者在自己的
    身份资料页面即可看到默认过滤与逐字段放行的效果。
    """
    async with SessionFactory() as session:
        rows = (await session.execute(select(IdentityFieldRow).order_by(IdentityFieldRow.id))).scalars().all()
    fields = [IdentityField(id=row.id, kind=row.kind, value=row.value, label=row.label) for row in rows]
    sample = "；".join(f"{field.display_label}：{field.value}" for field in fields if field.value)
    result = release_identity_fields(sample, fields, allowed_ids=payload.allowed_ids)
    items = [
        {
            "id": field.id,
            "kind": field.kind,
            "label": field.display_label,
            "released": field.id in result.released,
            "filtered": field.id in result.filtered,
        }
        for field in fields
    ]
    return {
        "text": result.text,
        "released": list(result.released),
        "filtered": list(result.filtered),
        "fields": items,
    }


# ---------------------------------------------------------------------------
# 工单 09：求职配套文档（发送预览、任务生命周期、独立记录、编辑历史、需核实、导出）
# ---------------------------------------------------------------------------
# 结构复制工单 08/10 的任务族先例（POST 创建 → 任务 ID SSE → 成功才保存记录）；
# 快照与身份过滤走 app.identity + app.job_documents 纯函数层；场景字段按
# 文档类型校验（自我介绍 1/3 分钟、渠道仅上下文、从不自动发送）。


class JobDocumentRow(Base):
    """求职文档记录（GLOSSARY「求职文档记录」）：一次生成成功后保存的独立文档。

    四类文档类型（求职信/投递邮件/HR 沟通话术/自我介绍）共用本表，以
    doc_type + title/purpose 区分多份记录；重生成创建新记录、不覆盖旧文档。
    raw_output 是模型原始返回（含需核实引用，不可变），content 是当前可编辑
    正文，input_snapshot/operation_params 固定当次输入与参数（重试沿用），
    target_snapshot 固定岗位目标（目标后续修改/删除只在读取时标记旧目标）。
    编辑历史在 job_document_history；删除记录级联删除快照、原始结果与历史。
    内容列全部字段级加密（ADR-0003）。
    """

    __tablename__ = "job_documents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # 复制产生的记录没有生成任务；生成记录回指任务
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # include_resume=False 的通用文档没有所属简历版本
    resume_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    doc_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    title: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    purpose: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 输入快照（结构化输入 + outbound_text + 身份过滤结果）
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 模型原始生成结果（JSON 文本，含 unverified 引用；不可变）
    raw_output: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 当前可编辑正文（初始 = 模型 document；编辑只改这里）
    content: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 生成参数（doc_type/场景/所选输入 id/上下文；重试复制同一份）
    operation_params: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 岗位目标快照 {"id","position_name","company","jd"}；通用文档为 NULL
    target_snapshot: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    raw_revision: Mapped[int | None] = mapped_column(nullable=True)
    structure_revision: Mapped[int | None] = mapped_column(nullable=True)
    # 需核实标记的用户处理状态 {marker_id: {"state","decided_at"}}；标记本身从 raw_output 派生
    verify_states: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 当前选定版本（编辑历史行 id）；复制/恢复同步维护
    current_history_id: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )
    updated_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class JobDocumentHistoryRow(Base):
    """求职文档编辑历史：每次内容/标题写入保存完整状态快照，可查看、选定与恢复。"""

    __tablename__ = "job_document_history"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 版本完整状态 {"content","title","purpose"}；恢复/选定即整体回放
    state_json: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class JobDocumentInput(BaseModel):
    """求职文档生成输入：可选简历/已核实档案/岗位目标/身份字段 + 类型场景字段 + 本次补充上下文。"""

    doc_type: str
    title: str = Field(min_length=1, max_length=120)
    purpose: str | None = Field(default=None, max_length=500)
    raw_revision: int
    structure_revision: int = 1
    config_id: int
    include_resume: bool = True
    resume_id: int | None = None
    job_target_id: int | None = None
    career_entry_ids: list[int] = Field(default_factory=list)
    identity_field_ids: list[int] = Field(default_factory=list)
    allow_identity_ids: list[int] = Field(default_factory=list)
    tone: str | None = Field(default=None, max_length=64)
    salutation: str | None = Field(default=None, max_length=200)
    email_subject: str | None = Field(default=None, max_length=200)
    channel: str | None = Field(default=None, max_length=200)
    intro_duration: str | None = None
    user_context: str | None = Field(default=None, max_length=4000)
    # 一次任务最多一个模板：标量字段结构上只接受一个；内容快照在创建时钉入参数
    template_id: int | None = None


class JobDocumentRequestContext(NamedTuple):
    """求职文档预览与创建共享的请求上下文。"""

    config: ModelConfigRow
    resume: ResumeVersionRow | None
    snapshot: dict[str, Any]
    target: JobTargetRow | None
    params: dict[str, Any]


async def job_document_request_context(
    session: AsyncSession, payload: JobDocumentInput, *, require_outbound_confirmation: bool = True
) -> JobDocumentRequestContext:
    """求职文档预览/创建共享校验：场景字段、选定配置、可选简历、显式已核实档案与身份字段。"""
    try:
        scenario = validate_scenario(
            payload.doc_type,
            tone=payload.tone,
            salutation=payload.salutation,
            email_subject=payload.email_subject,
            channel=payload.channel,
            intro_duration=payload.intro_duration,
        )
    except DocScenarioError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    config = await find_model_config(session, payload.config_id)
    if config is None or not config.api_key_ciphertext:
        raise HTTPException(status_code=404, detail="模型配置不存在或尚未配置 API Key。")
    if not config.is_selected:
        raise HTTPException(status_code=409, detail="请先选择当前模型配置后再预览或发起求职文档生成。")
    if require_outbound_confirmation and config.consented_base_url != config.base_url:
        raise HTTPException(status_code=409, detail="请先确认向该模型服务发送简历内容。")
    if require_outbound_confirmation:
        # AC5：连通性测试成功后配置才可用于新 AI 任务（预览不外发，不受此门禁）
        require_connectivity_for_new_tasks(config)

    resume: ResumeVersionRow | None = None
    resume_snapshot: dict[str, Any] | None = None
    if payload.include_resume:
        if payload.resume_id is None:
            resume = await selected_version_row(session)
        else:
            resume = await session.get(ResumeVersionRow, payload.resume_id)
        if resume is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的简历。")
        if resume_unusable(resume, payload.raw_revision):
            raise HTTPException(status_code=409, detail="当前简历已过期、未保存或未解析，不能生成求职文档。")
        if resume.structure_revision != payload.structure_revision:
            raise HTTPException(status_code=409, detail="结构化简历已变化，请重新加载后再生成求职文档。")
        parsed = json.loads(resume.parsed_json or "{}")
        resume_snapshot = {
            "id": resume.id,
            "name": resume.name,
            "raw_revision": resume.raw_revision,
            "structure_revision": resume.structure_revision,
            "sections": parsed.get("sections") or [],
            "unrecognized_segments": parsed.get("unrecognizedSegments") or [],
        }

    target: JobTargetRow | None = None
    target_snapshot: dict[str, Any] | None = None
    if payload.job_target_id is not None:
        target = await session.get(JobTargetRow, payload.job_target_id)
        if target is None:
            raise HTTPException(status_code=404, detail="岗位目标不存在。")
        if resume is not None and target.resume_id != resume.id:
            raise HTTPException(status_code=409, detail="岗位目标不属于当前简历版本，请重新选择。")
        target_snapshot = {
            "id": target.id,
            "position_name": target.position_name,
            "company": target.company,
            "jd": target.jd,
        }

    career_entries: list[dict[str, Any]] = []
    if payload.career_entry_ids:
        wanted = list(dict.fromkeys(payload.career_entry_ids))
        rows = (await session.execute(select(CareerEntryRow).where(CareerEntryRow.id.in_(wanted)))).scalars().all()
        by_id = {row.id: row for row in rows}
        if any(entry_id not in by_id for entry_id in wanted):
            raise HTTPException(status_code=404, detail="职业档案条目不存在。")
        if any(by_id[entry_id].status != "verified" for entry_id in wanted):
            raise HTTPException(status_code=409, detail="只有已核实的职业档案条目可以作为求职文档输入。")
        for entry_id in wanted:
            row = by_id[entry_id]
            career_entries.append(
                {
                    "id": row.id,
                    "entry_type": row.entry_type,
                    "title": row.title,
                    "body": row.body,
                    "time_start": row.time_start,
                    "time_end": row.time_end,
                    "org": row.org,
                    "tags": json.loads(row.tags) if row.tags else [],
                }
            )

    all_fields = (await session.execute(select(IdentityFieldRow).order_by(IdentityFieldRow.id))).scalars().all()
    all_identity = [IdentityField(id=row.id, kind=row.kind, value=row.value, label=row.label) for row in all_fields]
    selected_ids = set(payload.identity_field_ids)
    if selected_ids - {field.id for field in all_identity}:
        raise HTTPException(status_code=422, detail="身份资料字段不存在。")
    selected_identity = [field for field in all_identity if field.id in selected_ids]

    snapshot = build_job_document_snapshot(
        doc_type=payload.doc_type,
        title=payload.title.strip(),
        purpose=payload.purpose,
        scenario=scenario,
        resume=resume_snapshot,
        career_entries=career_entries,
        job_target=target_snapshot,
        selected_identity=selected_identity,
        all_identity=all_identity,
        allowed_identity_ids=payload.allow_identity_ids,
        user_context=payload.user_context,
    )
    # 模板内容快照（工单 11 AC2）：创建时钉入任务参数，模板后续编辑/删除不改历史任务
    template_snapshot = None
    if payload.template_id is not None:
        template_row = await _get_template_row(session, payload.template_id)
        if not template_row.enabled:
            raise HTTPException(status_code=409, detail="模板未启用，无法用于新的生成任务。")
        template_snapshot = template_content_snapshot(template_row)
    params = job_document_operation_params(payload, scenario)
    params["template_snapshot"] = template_snapshot
    return JobDocumentRequestContext(config, resume, snapshot, target, params)


@app.post("/api/job-documents/preview")
async def preview_job_document(payload: JobDocumentInput) -> dict[str, Any]:
    """求职文档发送前预览（AC3/AC4）：最终外发文本、接收服务（配置名称/Base URL/模型）、
    身份过滤结果、生成参数与事实约束摘要；预览不要求外发确认。"""
    async with SessionFactory() as session:
        context = await job_document_request_context(session, payload, require_outbound_confirmation=False)
        resume = context.resume
        return {
            "input_snapshot": context.snapshot,
            "service": model_service_view(context.config),
            "config_id": context.config.id,
            "config_revision": context.config.config_revision,
            "params": context.params,
            "template": context.params.get("template_snapshot"),
            "fact_constraints": fact_constraint_summary(),
            "raw_revision": resume.raw_revision if resume else None,
            "structure_revision": resume.structure_revision if resume else None,
            "scope": "job_document",
            "identity_filter": context.snapshot["identity_filter"],
        }


def job_document_operation_params(payload: JobDocumentInput, scenario: dict[str, str | None]) -> dict[str, Any]:
    """生成参数（创建时定格；重试原样复制）：类型、场景、所选输入与本次上下文。"""
    return {
        "doc_type": payload.doc_type,
        "title": payload.title.strip(),
        "purpose": payload.purpose,
        "include_resume": payload.include_resume,
        "resume_id": payload.resume_id,
        "job_target_id": payload.job_target_id,
        "career_entry_ids": list(payload.career_entry_ids),
        "identity_field_ids": list(payload.identity_field_ids),
        "allow_identity_ids": list(payload.allow_identity_ids),
        "scenario": scenario,
        "user_context": payload.user_context,
        "structure_revision": payload.structure_revision if payload.include_resume else None,
    }


async def run_job_document_task(task_id: str) -> None:
    """执行求职文档任务：流式请求用户配置的模型服务，完整成功且输入可关联才保存记录。"""
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None or task.status != "created":
            return
        set_task_status(task, "running")
        await session.commit()
        config = await session.get(ModelConfigRow, task.config_id)
        if config is None:
            set_task_status(task, "failed")
            task.error_category = "模型配置已删除"
            await session.commit()
            return
        if config.config_revision != task.config_revision:
            set_task_status(task, "cancelled")
            task.error_category = "模型配置在请求发出前已变更，请重新确认并发起求职文档生成。"
            await session.commit()
            return
        base_url = config.base_url
        model_name = config.model_name
        try:
            api_key = decrypt_api_key(config.api_key_ciphertext)
        except RuntimeError:
            set_task_status(task, "failed")
            task.error_category = "模型凭据不可用"
            await session.commit()
            return
        snapshot = json.loads(task.input_snapshot)
        operation_params = json.loads(task.operation_params or "{}")
        doc_type = operation_params.get("doc_type") or snapshot.get("doc_type") or "cover_letter"
        scenario = operation_params.get("scenario") or snapshot.get("scenario") or {}
        system_content = job_document_system_instruction(doc_type, scenario)
        # 模板（工单 11 AC2）只追加表达偏好；事实与隐私约束优先于模板规则
        system_content += "".join(render_template_prompt_lines(operation_params.get("template_snapshot")))
        request_body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": snapshot.get("outbound_text") or ""},
            ],
            "stream": True,
        }
    try:
        content_parts: list[str] = []
        completed = False
        async with httpx.AsyncClient(timeout=task_timeout_seconds()) as client:
            async with client.stream(
                "POST",
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=request_body,
            ) as response:
                if response.is_error:
                    category = "认证失败" if response.status_code in {401, 403} else "模型服务错误"
                    raise ValueError(category)
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        completed = True
                        break
                    chunk = json.loads(data)
                    delta = (((chunk.get("choices") or [{}])[0]).get("delta") or {}).get("content")
                    if isinstance(delta, str):
                        content_parts.append(delta)
                        async with SessionFactory() as session:
                            task = await session.get(GenerationTaskRow, task_id)
                            if task is None or task.status in {"cancelled", "timeout"}:
                                return
                            if task.status == "running":
                                task.output_text = "".join(content_parts)
                                await session.commit()
        if not completed:
            raise ValueError("模型未发送完成信号")
        raw_output = "".join(content_parts)
        result = extract_job_document(raw_output)
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            config = await session.get(ModelConfigRow, task.config_id) if task else None
            if task is None or task.status in {"cancelled", "succeeded", "timeout"}:
                return
            if config is None or config.config_revision != task.config_revision:
                set_task_status(task, "failed")
                task.error_category = "模型配置已变更，请重新发起任务"
                task.output_text = None
                task.record_json = None
            else:
                resume = await session.get(ResumeVersionRow, task.resume_id) if task.resume_id is not None else None
                if task.resume_id is not None and resume is None:
                    # AC6：来源版本已删除（无法关联）→ 不生成成功记录；
                    # US225/AC8：来源仅被编辑时仍按旧快照完成，记录读取时标记基于旧内容
                    set_task_status(task, "failed")
                    task.error_category = "简历版本已删除，无法关联求职文档结果"
                    task.output_text = None
                    task.record_json = None
                else:
                    params = json.loads(task.operation_params or "{}")
                    snapshot = json.loads(task.input_snapshot)
                    target_snapshot = snapshot.get("job_target")
                    record_id = uuid.uuid4().hex
                    record = JobDocumentRow(
                        id=record_id,
                        task_id=task.id,
                        resume_id=task.resume_id,
                        doc_type=params.get("doc_type") or snapshot.get("doc_type") or "cover_letter",
                        title=params.get("title") or snapshot.get("title") or "求职文档",
                        purpose=params.get("purpose") if params.get("purpose") is not None else snapshot.get("purpose"),
                        input_snapshot=task.input_snapshot,
                        raw_output=raw_output,
                        content=result["document"],
                        operation_params=task.operation_params,
                        target_snapshot=json.dumps(target_snapshot, ensure_ascii=False) if target_snapshot else None,
                        raw_revision=task.raw_revision if task.resume_id is not None else None,
                        structure_revision=params.get("structure_revision") if task.resume_id is not None else None,
                        created_at=datetime.now(timezone.utc).isoformat(),
                        updated_at=datetime.now(timezone.utc).isoformat(),
                    )
                    session.add(record)
                    history = JobDocumentHistoryRow(
                        document_id=record_id,
                        summary="生成保存",
                        state_json=json.dumps(
                            {
                                "content": result["document"],
                                "title": record.title,
                                "purpose": record.purpose,
                            },
                            ensure_ascii=False,
                        ),
                        created_at=datetime.now(timezone.utc).isoformat(),
                    )
                    session.add(history)
                    await session.flush()
                    record.current_history_id = history.id
                    set_task_status(task, "succeeded")
                    task.output_text = raw_output
                    task.record_json = json.dumps(
                        {
                            "id": record_id,
                            "type": "job_document",
                            "doc_type": record.doc_type,
                            "doc_type_label": DOC_TYPE_LABELS.get(record.doc_type, record.doc_type),
                            "title": record.title,
                            "purpose": record.purpose,
                            "resume_id": task.resume_id,
                            "content": record.content,
                            "raw_output": record.raw_output,
                            "input_snapshot": snapshot,
                            "operation_params": params,
                            "target_snapshot": target_snapshot,
                            "created_at": record.created_at,
                        },
                        ensure_ascii=False,
                    )
            await session.commit()
    except httpx.TimeoutException:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型响应超时；可调大 OFFRESUME_TASK_TIMEOUT_SECONDS 后重试"
                task.output_text = None
                task.record_json = None
                await session.commit()
    except ValueError as error:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = str(error) or "求职文档结果不完整或格式不可用"
                task.output_text = None
                task.record_json = None
                await session.commit()
    except httpx.HTTPError:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "求职文档结果不完整或格式不可用"
                task.output_text = None
                task.record_json = None
                await session.commit()


@app.post("/api/job-documents/tasks")
async def create_job_document_task(payload: JobDocumentInput) -> dict[str, Any]:
    """创建求职文档任务（需外发确认）：固定输入快照与参数（含模板快照），返回 task_id。"""
    async with SessionFactory() as session:
        context = await job_document_request_context(session, payload)
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="job_document",
            resume_id=context.resume.id if context.resume is not None else None,
            job_target_id=context.target.id if context.target is not None else None,
            raw_revision=payload.raw_revision,
            config_id=context.config.id,
            config_revision=context.config.config_revision,
            input_snapshot=json.dumps(context.snapshot, ensure_ascii=False),
            # 任务参数在请求上下文中统一构建（含模板内容快照，工单 11 AC2）
            operation_params=json.dumps(context.params, ensure_ascii=False),
        )
        session.add(task)
        await session.commit()
        return {
            "task_id": task_id,
            "input_snapshot": context.snapshot,
            "service": model_service_view(context.config),
            "params": context.params,
            "template": context.params.get("template_snapshot"),
            "fact_constraints": fact_constraint_summary(),
            "config_revision": context.config.config_revision,
            "status": "created",
        }


@app.get("/api/job-documents/tasks/{task_id}")
async def get_job_document_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        config = await session.get(ModelConfigRow, task.config_id)
        return {
            "task_id": task.id,
            "status": task.status,
            "record": json.loads(task.record_json) if task.record_json else None,
            "error_category": task.error_category,
            "input_snapshot": json.loads(task.input_snapshot) if task.input_snapshot else None,
            "params": json.loads(task.operation_params) if task.operation_params else None,
            "service": model_service_view(config) if config else None,
            "config_revision": task.config_revision,
        }


@app.get("/api/job-documents/tasks/{task_id}/events")
async def stream_job_document_task(task_id: str) -> StreamingResponse:
    async def events():
        for _ in range(sse_poll_iterations()):
            async with SessionFactory() as session:
                task = await session.get(GenerationTaskRow, task_id)
                if task is None:
                    yield 'event: error\ndata: {"category":"任务不存在"}\n\n'
                    return
                payload = {
                    "task_id": task.id,
                    "status": task.status,
                    "output": task.output_text if task.status == "running" else None,
                    "record": json.loads(task.record_json) if task.record_json else None,
                    "error_category": task.error_category,
                }
                yield f"event: status\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if task.status in {"succeeded", "failed", "cancelled", "timeout"}:
                    return
            await asyncio.sleep(0.25)
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status == "running":
                set_task_status(task, "timeout")
                task.output_text = None
                task.record_json = None
                task.error_category = "生成任务超时"
                await session.commit()
        yield 'event: status\ndata: {"status":"timeout","error_category":"生成任务超时"}\n\n'

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.post("/api/job-documents/tasks/{task_id}/start")
async def start_job_document_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status != "created":
            return {"task_id": task_id, "status": task.status}
    spawn_background_task(run_job_document_task(task_id))
    return {"task_id": task_id, "status": "running"}


@app.post("/api/job-documents/tasks/{task_id}/cancel")
async def cancel_job_document_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status not in {"succeeded", "failed", "cancelled", "timeout"}:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = "用户已取消"
            await session.commit()
        return {"task_id": task.id, "status": task.status}


@app.post("/api/job-documents/tasks/{task_id}/retry")
async def retry_job_document_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        previous = await session.get(GenerationTaskRow, task_id)
        result = await _retry_failed_task(
            session,
            previous,
            task_types=frozenset({"job_document"}),
            not_found_detail="找不到可重试的求职文档任务。",
            not_retryable_detail="只有失败的求职文档任务可以重试。",
            no_selected_config_detail="请先选择模型配置后再重试求职文档生成。",
            require_connectivity=True,
        )
        # 主动重试重新预览（AC7）：从固定快照与参数重建服务/范围/模板展示
        new_task = await session.get(GenerationTaskRow, result["task_id"])
        config = await session.get(ModelConfigRow, new_task.config_id) if new_task else None
        if new_task is not None and config is not None:
            params = json.loads(new_task.operation_params or "{}")
            result["params"] = params
            result["preview"] = task_preview_view(result["input_snapshot"], config, params)
        return result


def job_document_markers(record: JobDocumentRow) -> list[dict[str, Any]]:
    """从不可变的原始生成结果派生需核实标记，叠加用户处理状态（默认待处理）。"""
    try:
        raw = json.loads(record.raw_output)
    except (TypeError, ValueError):
        raw = {}
    unverified = raw.get("unverified") if isinstance(raw, dict) else None
    if not isinstance(unverified, list):
        unverified = []
    try:
        states = json.loads(record.verify_states) if record.verify_states else {}
    except (TypeError, ValueError):
        states = {}
    if not isinstance(states, dict):
        states = {}
    markers: list[dict[str, Any]] = []
    for index, item in enumerate(unverified):
        if not isinstance(item, dict):
            continue
        marker_id = f"m{index}"
        entry = states.get(marker_id) if isinstance(states.get(marker_id), dict) else {}
        state = str(entry.get("state") or "pending")
        if state not in {"pending", "confirmed"}:
            state = "pending"
        markers.append(
            {
                "id": marker_id,
                "quote": str(item.get("quote") or ""),
                "reason": str(item.get("reason") or ""),
                "state": state,
                "decided_at": entry.get("decided_at"),
            }
        )
    return markers


async def serialize_job_document(
    session: AsyncSession, row: JobDocumentRow, *, include_snapshot: bool = False
) -> dict[str, Any]:
    """序列化求职文档记录：快照原样保留，输入/目标变更只在读取时标记旧内容。"""
    target_snapshot = json.loads(row.target_snapshot) if row.target_snapshot else None
    resume = await session.get(ResumeVersionRow, row.resume_id) if row.resume_id is not None else None
    input_stale = row.resume_id is not None and (
        resume is None
        or resume.raw_revision != row.raw_revision
        or (row.structure_revision is not None and resume.structure_revision != row.structure_revision)
    )
    target_stale = False
    current_target: JobTargetRow | None = None
    if target_snapshot:
        current_target = await session.get(JobTargetRow, target_snapshot.get("id"))
        target_stale = current_target is None or any(
            getattr(current_target, field) != target_snapshot.get(field) for field in ("position_name", "jd", "company")
        )
    markers = job_document_markers(row)
    payload: dict[str, Any] = {
        "id": row.id,
        "task_id": row.task_id,
        "type": "job_document",
        "doc_type": row.doc_type,
        "doc_type_label": DOC_TYPE_LABELS.get(row.doc_type, row.doc_type),
        "title": row.title,
        "purpose": row.purpose,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "resume_id": row.resume_id,
        "resume_name": resume.name if resume else None,
        "raw_revision": row.raw_revision,
        "structure_revision": row.structure_revision,
        "target_snapshot": target_snapshot,
        "input_stale": input_stale,
        "target_stale": target_stale,
        "content": row.content,
        "markers": markers,
        "current_history_id": row.current_history_id,
    }
    if include_snapshot:
        payload["input_snapshot"] = json.loads(row.input_snapshot)
        payload["raw_output"] = row.raw_output
        payload["operation_params"] = json.loads(row.operation_params or "{}")
    return payload


@app.get("/api/job-documents")
async def list_job_documents(doc_type: str | None = None, job_target_id: int | None = None) -> dict[str, Any]:
    """求职文档记录列表（按创建时间倒序），可按文档类型与岗位目标筛选。"""
    if doc_type is not None and doc_type not in DOC_TYPES:
        raise HTTPException(status_code=422, detail=f"不支持的文档类型：{doc_type}。")
    async with SessionFactory() as session:
        statement = select(JobDocumentRow)
        if doc_type is not None:
            statement = statement.where(JobDocumentRow.doc_type == doc_type)
        rows = (
            (await session.execute(statement.order_by(JobDocumentRow.created_at.desc(), JobDocumentRow.id.desc())))
            .scalars()
            .all()
        )
        records = []
        for row in rows:
            if job_target_id is not None:
                target_snapshot = json.loads(row.target_snapshot) if row.target_snapshot else None
                if not target_snapshot or target_snapshot.get("id") != job_target_id:
                    continue
            records.append(await serialize_job_document(session, row))
        return {"records": records}


@app.get("/api/job-documents/{document_id}")
async def get_job_document(document_id: str) -> dict[str, Any]:
    """求职文档详情：完整输入快照、原始生成结果、当前内容与全部编辑历史版本。"""
    async with SessionFactory() as session:
        row = await session.get(JobDocumentRow, document_id)
        if row is None:
            raise HTTPException(status_code=404, detail="求职文档不存在。")
        history_rows = (
            (
                await session.execute(
                    select(JobDocumentHistoryRow)
                    .where(JobDocumentHistoryRow.document_id == document_id)
                    .order_by(JobDocumentHistoryRow.id)
                )
            )
            .scalars()
            .all()
        )
        history = [
            {
                "id": entry.id,
                "summary": entry.summary,
                "created_at": entry.created_at,
                "is_current": entry.id == row.current_history_id,
                "state": json.loads(entry.state_json),
            }
            for entry in history_rows
        ]
        return {"record": await serialize_job_document(session, row, include_snapshot=True), "history": history}


class JobDocumentUpdateInput(BaseModel):
    """编辑求职文档：只改当前记录的正文/标题/用途，不回写简历、档案或身份资料。"""

    content: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=120)
    purpose: str | None = Field(default=None, max_length=500)


class MarkerStateInput(BaseModel):
    state: str


def _job_document_history_payload(
    row: JobDocumentRow, history_rows: list[JobDocumentHistoryRow]
) -> list[dict[str, Any]]:
    return [
        {
            "id": entry.id,
            "summary": entry.summary,
            "created_at": entry.created_at,
            "is_current": entry.id == row.current_history_id,
            "state": json.loads(entry.state_json),
        }
        for entry in history_rows
    ]


async def _load_document_history(session: AsyncSession, document_id: str) -> list[JobDocumentHistoryRow]:
    return list(
        (
            (
                await session.execute(
                    select(JobDocumentHistoryRow)
                    .where(JobDocumentHistoryRow.document_id == document_id)
                    .order_by(JobDocumentHistoryRow.id)
                )
            )
            .scalars()
            .all()
        )
    )


@app.put("/api/job-documents/{document_id}")
async def update_job_document(document_id: str, payload: JobDocumentUpdateInput) -> dict[str, Any]:
    """编辑求职文档：更新当前内容并追加编辑历史版本；原始生成结果与输入快照不变。"""
    if payload.content is None and payload.title is None and payload.purpose is None:
        raise HTTPException(status_code=422, detail="没有需要保存的修改。")
    async with SessionFactory() as session:
        row = await session.get(JobDocumentRow, document_id)
        if row is None:
            raise HTTPException(status_code=404, detail="求职文档不存在。")
        if payload.content is not None:
            if not payload.content.strip():
                raise HTTPException(status_code=422, detail="文档内容不能为空。")
            row.content = payload.content
        if payload.title is not None:
            row.title = payload.title.strip()
        if payload.purpose is not None:
            row.purpose = payload.purpose
        row.updated_at = datetime.now(timezone.utc).isoformat()
        history = JobDocumentHistoryRow(
            document_id=document_id,
            summary="编辑文档",
            state_json=json.dumps(
                {"content": row.content, "title": row.title, "purpose": row.purpose}, ensure_ascii=False
            ),
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        session.add(history)
        await session.flush()
        row.current_history_id = history.id
        await session.commit()
        history_rows = await _load_document_history(session, document_id)
        return {
            "record": await serialize_job_document(session, row, include_snapshot=True),
            "history": _job_document_history_payload(row, history_rows),
        }


@app.post("/api/job-documents/{document_id}/history/{history_id}/restore")
async def restore_job_document_history(document_id: str, history_id: int) -> dict[str, Any]:
    """恢复/选定历史版本：把该版本状态回放为当前内容（原始生成结果不变）。"""
    async with SessionFactory() as session:
        row = await session.get(JobDocumentRow, document_id)
        if row is None:
            raise HTTPException(status_code=404, detail="求职文档不存在。")
        entry = await session.get(JobDocumentHistoryRow, history_id)
        if entry is None or entry.document_id != document_id:
            raise HTTPException(status_code=404, detail="编辑历史版本不存在。")
        state = json.loads(entry.state_json)
        row.content = str(state.get("content") or "")
        if state.get("title") is not None:
            row.title = str(state["title"])
        row.purpose = state.get("purpose")
        row.current_history_id = entry.id
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await session.commit()
        history_rows = await _load_document_history(session, document_id)
        return {
            "record": await serialize_job_document(session, row, include_snapshot=True),
            "history": _job_document_history_payload(row, history_rows),
        }


@app.post("/api/job-documents/{document_id}/duplicate")
async def duplicate_job_document(document_id: str) -> dict[str, Any]:
    """复制求职文档为独立新记录（不新建模型任务）；后续编辑互不影响。"""
    async with SessionFactory() as session:
        row = await session.get(JobDocumentRow, document_id)
        if row is None:
            raise HTTPException(status_code=404, detail="求职文档不存在。")
        now = datetime.now(timezone.utc).isoformat()
        copy = JobDocumentRow(
            id=uuid.uuid4().hex,
            task_id=None,
            resume_id=row.resume_id,
            doc_type=row.doc_type,
            title=f"{row.title} 副本",
            purpose=row.purpose,
            input_snapshot=row.input_snapshot,
            raw_output=row.raw_output,
            content=row.content,
            operation_params=row.operation_params,
            target_snapshot=row.target_snapshot,
            raw_revision=row.raw_revision,
            structure_revision=row.structure_revision,
            verify_states=row.verify_states,
            created_at=now,
            updated_at=now,
        )
        session.add(copy)
        history = JobDocumentHistoryRow(
            document_id=copy.id,
            summary="复制已有文档",
            state_json=json.dumps(
                {"content": copy.content, "title": copy.title, "purpose": copy.purpose}, ensure_ascii=False
            ),
            created_at=now,
        )
        session.add(history)
        await session.flush()
        copy.current_history_id = history.id
        await session.commit()
        return {"record": await serialize_job_document(session, copy, include_snapshot=True)}


@app.put("/api/job-documents/{document_id}/markers/{marker_id}")
async def update_job_document_marker(document_id: str, marker_id: str, payload: MarkerStateInput) -> dict[str, Any]:
    """处理需核实标记：只改该标记的处理状态与时间；不改原始结果、内容，不判真假。"""
    if payload.state not in {"pending", "confirmed"}:
        raise HTTPException(status_code=422, detail="标记处理状态只能是 pending 或 confirmed。")
    async with SessionFactory() as session:
        row = await session.get(JobDocumentRow, document_id)
        if row is None:
            raise HTTPException(status_code=404, detail="求职文档不存在。")
        markers = job_document_markers(row)
        if not any(marker["id"] == marker_id for marker in markers):
            raise HTTPException(status_code=404, detail="需核实标记不存在。")
        try:
            states = json.loads(row.verify_states) if row.verify_states else {}
        except (TypeError, ValueError):
            states = {}
        if not isinstance(states, dict):
            states = {}
        states[marker_id] = {
            "state": payload.state,
            "decided_at": datetime.now(timezone.utc).isoformat(),
        }
        row.verify_states = json.dumps(states, ensure_ascii=False)
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await session.commit()
        return {"record": await serialize_job_document(session, row, include_snapshot=True)}


@app.delete("/api/job-documents/{document_id}")
async def delete_job_document(document_id: str) -> dict[str, Any]:
    """删除求职文档：一并删除输入快照、原始生成结果与全部编辑历史。"""
    async with SessionFactory() as session:
        row = await session.get(JobDocumentRow, document_id)
        if row is None:
            raise HTTPException(status_code=404, detail="求职文档不存在。")
        await session.execute(delete(JobDocumentHistoryRow).where(JobDocumentHistoryRow.document_id == document_id))
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


class JobDocumentExportPayload(BaseModel):
    record_id: str
    format: Literal["txt", "md", "pdf", "docx"]


@app.post("/api/exports/job-document")
async def export_job_document(payload: JobDocumentExportPayload) -> Response:
    """导出选定求职文档为 txt/md/pdf/docx：只含文档内容与必要标识，不含简历/档案/输入快照。"""
    async with SessionFactory() as session:
        row = await session.get(JobDocumentRow, payload.record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="求职文档不存在。")
        markers = job_document_markers(row)
        target_snapshot = json.loads(row.target_snapshot) if row.target_snapshot else None
        blocks = job_document_export_blocks(
            title=row.title,
            doc_type=row.doc_type,
            created_at=row.created_at,
            target_snapshot=target_snapshot,
            markers=markers,
            content=row.content,
        )
    filename = f"job-document-{row.id[:12]}"
    if payload.format in {"txt", "md"}:
        text = render_job_document_export_text(blocks, payload.format)
        media_type = "text/plain; charset=utf-8" if payload.format == "txt" else "text/markdown; charset=utf-8"
        return Response(
            content=text.encode("utf-8"),
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}.{payload.format}"'},
        )
    data = build_document(payload.format, blocks)
    media_type = (
        "application/pdf"
        if payload.format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}.{payload.format}"'},
    )


@app.get("/api/health")
async def health() -> dict[str, str]:

    return {"status": "ok"}


@app.get("/api/resume-versions")
async def list_resume_versions() -> dict[str, Any]:
    """版本列表：按最近更新时间倒序；附当前选中标识。"""
    async with SessionFactory() as session:
        rows = (
            (
                await session.execute(
                    select(ResumeVersionRow).order_by(ResumeVersionRow.updated_at.desc(), ResumeVersionRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        selected = next((row for row in rows if row.is_selected), None)
        return {
            "versions": [serialize_version(row) for row in rows],
            "selected_id": selected.id if selected else None,
        }


@app.post("/api/resume-versions")
async def create_resume_version(payload: ResumeVersionCreateInput) -> dict[str, Any]:
    """创建空白简历版本；名称必填（可重复），创建成功后自动成为当前选中版本。"""
    name = validate_version_name(payload.name, required=True)
    job_category = validate_job_category(payload.job_category)
    async with SessionFactory() as session:
        row = ResumeVersionRow(
            name=name,
            job_category=job_category,
            target_role=(payload.target_role or "").strip() or None,
            industry=(payload.industry or "").strip() or None,
            company=(payload.company or "").strip() or None,
            is_selected=True,
            raw_text="",
            parsed_json=None,
            parse_status="not_parsed",
            raw_revision=1,
            structure_revision=0,
            parsed_from_raw_revision=0,
        )
        session.add(row)
        await session.flush()
        await deselect_other_versions(session, row.id)
        await session.commit()
        await session.refresh(row)
        return {"version": serialize_version(row)}


@app.put("/api/resume-versions/{version_id}")
async def update_resume_version(version_id: int, payload: ResumeVersionUpdateInput) -> dict[str, Any]:
    """编辑版本名称与元数据；除名称外可留空，修改即保存（自动保存）。"""
    async with SessionFactory() as session:
        row = await session.get(ResumeVersionRow, version_id)
        if row is None:
            raise HTTPException(status_code=404, detail="简历版本不存在。")
        if "name" in payload.model_fields_set:
            row.name = validate_version_name(payload.name, required=True)
        if "job_category" in payload.model_fields_set:
            row.job_category = validate_job_category(payload.job_category)
        if "target_role" in payload.model_fields_set:
            row.target_role = (payload.target_role or "").strip() or None
        if "industry" in payload.model_fields_set:
            row.industry = (payload.industry or "").strip() or None
        if "company" in payload.model_fields_set:
            row.company = (payload.company or "").strip() or None
        touch_version(row)
        await session.commit()
        await session.refresh(row)
        return {"version": serialize_version(row)}


@app.post("/api/resume-versions/{version_id}/select")
async def select_resume_version(version_id: int) -> dict[str, Any]:
    """切换当前选中简历版本；选择状态持久化，只影响后续操作。"""
    async with SessionFactory() as session:
        row = await session.get(ResumeVersionRow, version_id)
        if row is None:
            raise HTTPException(status_code=404, detail="简历版本不存在。")
        await select_version_row(session, row)
        await session.commit()
        await session.refresh(row)
        return {"version": serialize_version(row)}


@app.post("/api/resume-versions/{version_id}/duplicate")
async def duplicate_resume_version(version_id: int) -> dict[str, Any]:
    """复制简历版本：继承原文、结构化解析状态与版本元数据；不带记录/任务/快照。"""
    async with SessionFactory() as session:
        source = await session.get(ResumeVersionRow, version_id)
        if source is None:
            raise HTTPException(status_code=404, detail="简历版本不存在。")
        now = datetime.now(timezone.utc).isoformat()
        copy = ResumeVersionRow(
            name=f"{source.name} 副本",
            job_category=source.job_category,
            target_role=source.target_role,
            industry=source.industry,
            company=source.company,
            is_selected=True,
            raw_text=source.raw_text,
            parsed_json=source.parsed_json,
            parse_status=source.parse_status,
            parse_error=source.parse_error,
            raw_revision=source.raw_revision,
            structure_revision=source.structure_revision,
            parsed_from_raw_revision=source.parsed_from_raw_revision,
            created_at=now,
            updated_at=now,
        )
        session.add(copy)
        await session.flush()
        await deselect_other_versions(session, copy.id)
        await session.commit()
        await session.refresh(copy)
        return {"version": serialize_version(copy)}


async def _require_source_file(session: AsyncSession, version_id: int) -> ResumeSourceFileRow:
    version = await session.get(ResumeVersionRow, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="简历版本不存在。")
    result = await session.execute(select(ResumeSourceFileRow).where(ResumeSourceFileRow.resume_id == version_id))
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="该版本未保留导入源文件。")
    return row


@app.post("/api/resume-versions/import")
async def import_resume_file(
    file: UploadFile = File(...),
    keep_source: bool = Form(False),
    version_name: str | None = Form(None),
) -> dict[str, Any]:
    """导入文本型 PDF/.docx：本地提取并结构化解析，仅全部成功后创建并选中新版本。

    原子性（工单 05 第 5 条）：读取、提取、解析任一步失败都在建版本之前返回
    422，不写任何数据、不落临时文件；保留源文件与版本在同一次事务提交。
    """
    data = bytearray()
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > MAX_IMPORT_BYTES:
            raise HTTPException(
                status_code=422,
                detail=f"文件超过 {MAX_IMPORT_BYTES // (1024 * 1024)} MB 大小限制，请压缩或拆分后再导入。",
            )
    raw = bytes(data)
    filename = (file.filename or "").strip()
    try:
        text = extract_resume_text(filename, raw)
    except ImportFileError as error:
        raise HTTPException(status_code=422, detail=error.message) from error
    try:
        parsed = parse_resume(text)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"{error}；未创建简历版本。") from error

    default_name = Path(filename).stem or filename or "导入的简历"
    name = validate_version_name(version_name if version_name is not None else default_name, required=True)
    now = datetime.now(timezone.utc).isoformat()
    async with SessionFactory() as session:
        row = ResumeVersionRow(
            name=name,
            is_selected=True,
            raw_text=text,
            parsed_json=json.dumps(parsed, ensure_ascii=False),
            parse_status="parsed",
            parse_error=None,
            raw_revision=1,
            structure_revision=1,
            parsed_from_raw_revision=1,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        await session.flush()
        await deselect_other_versions(session, row.id)
        if keep_source:
            session.add(
                ResumeSourceFileRow(
                    resume_id=row.id,
                    filename=filename or "imported",
                    content_type=file.content_type or "application/octet-stream",
                    size=len(raw),
                    content=raw,
                )
            )
        await session.commit()
        await session.refresh(row)
        return {"version": serialize_version(row), "resume": serialize(row)}


@app.get("/api/resume-versions/{version_id}/source-file")
async def get_resume_source_file(version_id: int) -> dict[str, Any]:
    """保留源文件的元信息（文件名、大小、类型、保留时间）。"""
    async with SessionFactory() as session:
        row = await _require_source_file(session, version_id)
        return {
            "source_file": {
                "filename": row.filename,
                "size": row.size,
                "content_type": row.content_type,
                "created_at": row.created_at,
            }
        }


@app.get("/api/resume-versions/{version_id}/source-file/content")
async def download_resume_source_file(version_id: int) -> Response:
    """下载/打开保留的源文件（附件形式返回原始字节）。"""
    async with SessionFactory() as session:
        row = await _require_source_file(session, version_id)
        disposition = f"attachment; filename*=UTF-8''{quote(row.filename)}"
        return Response(
            content=row.content,
            media_type=row.content_type,
            headers={"Content-Disposition": disposition},
        )


@app.delete("/api/resume-versions/{version_id}/source-file")
async def delete_resume_source_file(version_id: int) -> dict[str, Any]:
    """单独删除保留的源文件；不影响所属简历版本。"""
    async with SessionFactory() as session:
        row = await _require_source_file(session, version_id)
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


@app.get("/api/running-tasks")
async def list_running_tasks() -> dict[str, Any]:
    """跨版本在途任务（created/running）清单与全局计数入口。"""
    async with SessionFactory() as session:
        tasks = (
            (
                await session.execute(
                    select(GenerationTaskRow).where(GenerationTaskRow.status.in_(["created", "running"]))
                )
            )
            .scalars()
            .all()
        )
        version_ids = {task.resume_id for task in tasks if task.resume_id is not None}
        version_names: dict[int, str] = {}
        if version_ids:
            versions = (
                (await session.execute(select(ResumeVersionRow).where(ResumeVersionRow.id.in_(version_ids))))
                .scalars()
                .all()
            )
            version_names = {row.id: row.name for row in versions}
        return {
            "tasks": [
                {
                    "task_id": task.id,
                    "task_type": task.task_type,
                    "status": task.status,
                    "resume_id": task.resume_id,
                    "resume_name": version_names.get(task.resume_id) if task.resume_id is not None else None,
                }
                for task in tasks
            ],
            "count": len(tasks),
        }


@app.get("/api/resume/current")
async def get_current_resume() -> dict[str, Any]:
    """当前选中简历版本的内容（MVP 单简历读取语义，作用于当前选中版本）。

    选中的空白版本（尚无任何原文）返回 null，与 MVP「尚未保存简历」空状态一致。
    """
    async with SessionFactory() as session:
        row = await selected_version_row(session)
        if row is None or not row.raw_text.strip():
            return {"resume": None}
        return {"resume": serialize(row)}


@app.put("/api/resume/current")
async def save_current_resume(payload: RawResumeInput) -> dict[str, Any]:
    if not payload.raw_text.strip():
        raise HTTPException(status_code=422, detail="简历内容不能为空")

    parsed = None
    parse_error = None
    try:
        parsed = parse_resume(payload.raw_text)
    except ValueError as error:
        parse_error = str(error)
    except Exception:
        parse_error = "本地解析失败，原始简历文本已保存；请修改后重试。"

    async with SessionFactory() as session:
        row = await selected_version_row(session)
        if row is None:
            # 空状态首次保存：必须携带用户填写的非空版本名，且解析成功才创建
            # （失败不留下半成品版本，见工单 01 第 22 条）
            name = validate_version_name(payload.version_name, required=True)
            if parsed is None:
                raise HTTPException(status_code=422, detail=parse_error or "解析失败，未创建简历版本。")
            row = ResumeVersionRow(
                name=name,
                is_selected=True,
                raw_text=payload.raw_text,
                parsed_json=json.dumps(parsed, ensure_ascii=False),
                parse_status="parsed",
                parse_error=None,
                raw_revision=1,
                structure_revision=1,
                parsed_from_raw_revision=1,
            )
            session.add(row)
            await session.flush()
            await record_edit_history(session, row, summary="首次保存并解析结构化内容", state=structured_state(parsed))
        else:
            row.raw_revision += 1
            row.raw_text = payload.raw_text
            if parsed is None:
                row.parse_status = "parse_failed"
                row.parse_error = parse_error
            else:
                row.parsed_json = json.dumps(parsed, ensure_ascii=False)
                row.parse_status = "parsed"
                row.parse_error = None
                row.structure_revision += 1
                row.parsed_from_raw_revision = row.raw_revision
                await record_edit_history(
                    session,
                    row,
                    summary="保存原始简历文本并重新解析结构化内容",
                    state=structured_state(parsed),
                )
            touch_version(row)
        await session.commit()
        await session.refresh(row)
        return {"resume": serialize(row)}


@app.put("/api/resume/current/source")
async def save_source_text(payload: RawResumeInput) -> dict[str, Any]:
    if not payload.raw_text.strip():
        raise HTTPException(status_code=422, detail="简历内容不能为空")
    async with SessionFactory() as session:
        row = await require_selected_version(session)
        if row.raw_text != payload.raw_text:
            row.raw_text = payload.raw_text
            row.raw_revision += 1
            row.parse_status = "not_parsed"
            row.parse_error = None
            touch_version(row)
        await session.commit()
        return {"resume": serialize(row)}


@app.put("/api/resume/current/structured")
async def save_structured_resume(payload: StructuredResumeInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await require_selected_version(session)
        if row.raw_revision != payload.raw_revision or row.structure_revision != payload.structure_revision:
            raise HTTPException(status_code=409, detail="简历内容已在其他位置修改，请刷新后重试。")
        if row.parsed_from_raw_revision != row.raw_revision:
            raise HTTPException(status_code=409, detail="原始简历文本已修改，过期结构化内容不可编辑。")
        parsed = json.loads(row.parsed_json or "{}")
        before_sections = parsed.get("sections") or []
        parsed["sections"] = payload.sections
        row.parsed_json = json.dumps(parsed, ensure_ascii=False)
        row.structure_revision += 1
        touch_version(row)
        await record_edit_history(
            session,
            row,
            summary=summarize_manual_edit(before_sections, payload.sections),
            state=structured_state(parsed),
        )
        await session.commit()
        return {"resume": serialize(row)}


@app.post("/api/resume/current/parse-preview")
async def preview_parse_resume(payload: RawResumeInput) -> dict[str, Any]:
    try:
        preview = parse_resume(payload.raw_text)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if payload.staged_import:
        return {"resume": preview}
    async with SessionFactory() as session:
        row = await selected_version_row(session)
        if row is None or row.raw_revision != payload.raw_revision:
            raise HTTPException(status_code=409, detail="原始简历已更改，请重新预览。")
        if row.structure_revision != payload.structure_revision:
            raise HTTPException(status_code=409, detail="结构化简历已更改，请重新预览。")
        preview.update({"rawRevision": row.raw_revision, "structureRevision": row.structure_revision})
        preview["isStale"] = row.parsed_from_raw_revision != row.raw_revision
    return {"resume": preview}


@app.put("/api/resume/current/replace")
async def replace_current_resume(payload: RawResumeInput) -> dict[str, Any]:
    if not payload.raw_text.strip():
        raise HTTPException(status_code=422, detail="简历内容不能为空")
    try:
        parsed = parse_resume(payload.raw_text)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="解析失败，当前简历未更改。") from error
    async with SessionFactory() as session:
        row = await selected_version_row(session)
        if row is None:
            # 空状态替换导入：同样要求非空版本名；解析已成功才走到这里
            name = validate_version_name(payload.version_name, required=True)
            row = ResumeVersionRow(
                name=name,
                is_selected=True,
                raw_text=payload.raw_text,
                parsed_json=json.dumps(parsed, ensure_ascii=False),
                parse_status="parsed",
                parse_error=None,
                raw_revision=1,
                structure_revision=1,
                parsed_from_raw_revision=1,
            )
            session.add(row)
            await session.flush()
            await record_edit_history(session, row, summary="首次保存并解析结构化内容", state=structured_state(parsed))
        else:
            if payload.raw_revision != row.raw_revision or payload.structure_revision != row.structure_revision:
                raise HTTPException(status_code=409, detail="简历内容已变化，请重新预览后确认替换。")
            row.raw_revision += 1
            row.structure_revision += 1
            row.raw_text = payload.raw_text
            row.parsed_json = json.dumps(parsed, ensure_ascii=False)
            row.parse_status = "parsed"
            row.parse_error = None
            row.parsed_from_raw_revision = row.raw_revision
            touch_version(row)
            await record_edit_history(
                session,
                row,
                summary="确认重解析替换结构化内容",
                state=structured_state(parsed),
            )
        await session.commit()
        await session.refresh(row)
        return {"resume": serialize(row)}


@app.post("/api/resume/current/parse")
async def retry_parse_current_resume() -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await require_selected_version(session)
        try:
            parsed = parse_resume(row.raw_text)
        except ValueError as error:
            row.parse_status = "parse_failed"
            row.parse_error = str(error)
            await session.commit()
            return {"resume": serialize(row)}
        except Exception:
            row.parse_status = "parse_failed"
            row.parse_error = "本地解析失败，原始简历文本仍已保存；请重试。"
            await session.commit()
            return {"resume": serialize(row)}
        row.parsed_json = json.dumps(parsed, ensure_ascii=False)
        row.structure_revision += 1
        row.parsed_from_raw_revision = row.raw_revision
        row.parse_status = "parsed"
        row.parse_error = None
        touch_version(row)
        await record_edit_history(session, row, summary="重试解析生成结构化内容", state=structured_state(parsed))
        await session.commit()
        return {"resume": serialize(row)}


# ---------------------------------------------------------------------------
# 岗位目标（工单 07）：简历版本子概念的 CRUD、删除影响预览与级联
# ---------------------------------------------------------------------------


@app.get("/api/resume-versions/{version_id}/job-targets")
async def list_job_targets(version_id: int) -> dict[str, Any]:
    """某简历版本的岗位目标列表：按最近更新倒序；不提供全局当前目标。"""
    async with SessionFactory() as session:
        version = await session.get(ResumeVersionRow, version_id)
        if version is None:
            raise HTTPException(status_code=404, detail="简历版本不存在。")
        rows = (
            (
                await session.execute(
                    select(JobTargetRow)
                    .where(JobTargetRow.resume_id == version_id)
                    .order_by(JobTargetRow.updated_at.desc(), JobTargetRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        return {"targets": [serialize_job_target(row) for row in rows]}


@app.post("/api/resume-versions/{version_id}/job-targets")
async def create_job_target(version_id: int, payload: JobTargetCreateInput) -> dict[str, Any]:
    """新建岗位目标：JD 必填；职位名称默认取 JD 第一行非空内容（可显式提供）；公司可选。"""
    async with SessionFactory() as session:
        version = await session.get(ResumeVersionRow, version_id)
        if version is None:
            raise HTTPException(status_code=404, detail="简历版本不存在。")
        jd = validate_job_target_jd(payload.jd)
        position_name = (payload.position_name or "").strip()[:200] or default_position_name(jd)
        row = JobTargetRow(
            resume_id=version_id,
            position_name=position_name,
            jd=jd,
            company=(payload.company or "").strip()[:200] or None,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return {"target": serialize_job_target(row)}


@app.put("/api/job-targets/{target_id}")
async def update_job_target(target_id: int, payload: JobTargetUpdateInput) -> dict[str, Any]:
    """编辑岗位目标（自动保存）：部分更新，未提交字段不动；名称清空回落 JD 首行；公司可清空。"""
    async with SessionFactory() as session:
        row = await session.get(JobTargetRow, target_id)
        if row is None:
            raise HTTPException(status_code=404, detail="岗位目标不存在。")
        if "jd" in payload.model_fields_set:
            row.jd = validate_job_target_jd(payload.jd)
        if "position_name" in payload.model_fields_set:
            name = (payload.position_name or "").strip()[:200]
            # 名称必填：清空 → 回落当前 JD 第一行非空内容（默认规则）
            row.position_name = name or default_position_name(row.jd)
        if "company" in payload.model_fields_set:
            row.company = (payload.company or "").strip()[:200] or None
        touch_job_target(row)
        await session.commit()
        await session.refresh(row)
        return {"target": serialize_job_target(row)}


@app.get("/api/job-targets/{target_id}/deletion-impact")
async def job_target_deletion_impact_endpoint(target_id: int) -> dict[str, Any]:
    """删除前影响预览：将一并取消/清除的关联任务与记录（08/10 绑定列到位后自动计数）。"""
    async with SessionFactory() as session:
        target = await session.get(JobTargetRow, target_id)
        if target is None:
            raise HTTPException(status_code=404, detail="岗位目标不存在。")
        return await job_target_deletion_impact(session, target)


@app.delete("/api/job-targets/{target_id}")
async def delete_job_target(target_id: int) -> dict[str, Any]:
    """删除岗位目标：先取消绑定该目标的在途任务，再级联删除绑定记录与任务，最后删目标本身。

    08/10 补 job_target_id 绑定列后，级联自动覆盖其匹配/定向优化记录与任务，
    本端点无需改动（见 job_target_bound_tables）。
    """
    async with SessionFactory() as session:
        target = await session.get(JobTargetRow, target_id)
        if target is None:
            raise HTTPException(status_code=404, detail="岗位目标不存在。")
        purged = await purge_job_target_bound_rows(session, target_id)
        await session.delete(target)
        await session.commit()
        return {"deleted": True, "cancelled_running_tasks": purged["cancelled_running_tasks"]}


def serialize_history_entry(entry: ResumeHistoryRow) -> dict[str, Any]:
    return {
        "id": entry.id,
        "resume_id": entry.resume_id,
        "summary": entry.summary,
        "created_at": entry.created_at,
        "structure_revision": entry.structure_revision,
    }


async def history_entry_for_selected(session: AsyncSession, entry_id: int) -> tuple[ResumeVersionRow, ResumeHistoryRow]:
    """取当前选中版本下的一条修改历史；不属于当前版本视为不存在。"""
    row = await require_selected_version(session)
    entry = await session.get(ResumeHistoryRow, entry_id)
    if entry is None or entry.resume_id != row.id:
        raise HTTPException(status_code=404, detail="修改历史条目不存在。")
    return row, entry


@app.get("/api/resume/current/history")
async def list_resume_history() -> dict[str, Any]:
    """当前选中简历版本的修改历史（新条目在前），不设数量或时间上限。"""
    async with SessionFactory() as session:
        row = await require_selected_version(session)
        entries = (
            (
                await session.execute(
                    select(ResumeHistoryRow)
                    .where(ResumeHistoryRow.resume_id == row.id)
                    .order_by(ResumeHistoryRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        return {"history": [serialize_history_entry(entry) for entry in entries]}


@app.get("/api/resume/current/history/{entry_id}")
async def get_resume_history_entry(entry_id: int) -> dict[str, Any]:
    """单条修改历史的完整结构化状态（用于查看恢复目标）。"""
    async with SessionFactory() as session:
        _, entry = await history_entry_for_selected(session, entry_id)
        return {
            "entry": {
                **serialize_history_entry(entry),
                "state": json.loads(entry.state_json),
            }
        }


class HistoryRestoreInput(BaseModel):
    raw_revision: int
    structure_revision: int


@app.post("/api/resume/current/history/{entry_id}/restore")
async def restore_resume_history_entry(entry_id: int, payload: HistoryRestoreInput) -> dict[str, Any]:
    """恢复选定历史状态为当前结构化简历（ADR-0002 乐观锁）。

    - 整体替换结构化内容（模块/条目与未识别内容），不修改原始简历文本，
      不伪造解析来源版本（parsed_from_raw_revision 保持不变）；
    - 恢复本身新增一条修改历史，可再次恢复；
    - 过期结构化内容（原文已改）不可恢复，与结构化编辑同规则。
    """
    async with SessionFactory() as session:
        row, entry = await history_entry_for_selected(session, entry_id)
        if row.raw_revision != payload.raw_revision or row.structure_revision != payload.structure_revision:
            raise HTTPException(status_code=409, detail="简历内容已在其他位置修改，请刷新后重试。")
        if row.parsed_from_raw_revision != row.raw_revision:
            raise HTTPException(status_code=409, detail="原始简历文本已修改，过期结构化内容不可恢复。")
        state = json.loads(entry.state_json)
        parsed = json.loads(row.parsed_json or "{}")
        parsed["sections"] = state.get("sections") or []
        if "unrecognizedSegments" in state:
            parsed["unrecognizedSegments"] = state.get("unrecognizedSegments") or []
        row.parsed_json = json.dumps(parsed, ensure_ascii=False)
        row.structure_revision += 1
        touch_version(row)
        restored_state = structured_state(parsed)
        await record_edit_history(
            session,
            row,
            summary=f"恢复历史状态（{entry.created_at}，条目 #{entry.id}）",
            state=restored_state,
        )
        await session.commit()
        await session.refresh(row)
        new_entry = (
            await session.execute(
                select(ResumeHistoryRow)
                .where(ResumeHistoryRow.resume_id == row.id)
                .order_by(ResumeHistoryRow.id.desc())
                .limit(1)
            )
        ).scalar_one()
        return {"resume": serialize(row), "entry": serialize_history_entry(new_entry)}


# ---------------------------------------------------------------------------
# 职业档案路由（V2 工单 03）
# ---------------------------------------------------------------------------


class CareerEntryInput(BaseModel):
    """创建/更新档案条目的公共输入：六种主类型 + 按类型可选的内容字段。"""

    entry_type: str = Field(max_length=40)
    title: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=30_000)
    time_start: str | None = Field(default=None, max_length=40)
    time_end: str | None = Field(default=None, max_length=40)
    org: str | None = Field(default=None, max_length=300)
    tags: list[str] | None = Field(default=None, max_length=50)
    source_note: str | None = Field(default=None, max_length=2_000)
    evidence: str | None = Field(default=None, max_length=5_000)
    status: str | None = Field(default=None, max_length=20)
    # 乐观锁：携带期望版本时不匹配即 409（spec「并发编辑使用版本校验」）
    expected_revision: int | None = None


class CareerEntryStatusInput(BaseModel):
    status: str = Field(max_length=20)


class CareerEntrySourceInput(BaseModel):
    resume_id: int
    note: str | None = Field(default=None, max_length=2_000)


class CareerEntryMergeInput(BaseModel):
    """用户驱动合并：内容逐字段选择保留方，来源关系选择保留方，绝不自动合并。"""

    other_id: int
    # 内容字段 → "target" | "other"；省略字段默认取 target
    content: dict[str, str] | None = None
    # 来源关系保留方：target | other | both（默认 both）
    sources: str | None = Field(default=None, max_length=10)


class CareerBatchInput(BaseModel):
    action: str = Field(max_length=20)  # status | add_tags | remove_tags | delete
    ids: list[int] = Field(min_length=1, max_length=100)
    status: str | None = Field(default=None, max_length=20)
    tags: list[str] | None = Field(default=None, max_length=50)
    # 删除类操作两段式：先不带 confirm 拿逐项影响预览，再 confirm 执行
    confirm: bool = False


def serialize_career_entry(row: CareerEntryRow, sources: list[CareerEntrySourceRow] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": row.id,
        "entry_type": row.entry_type,
        "status": row.status,
        # 下游生成/面试/文档任务的选择闸门：只有已核实条目可选
        "selectable": row.status == "verified",
        "revision": row.revision,
        "title": row.title,
        "body": row.body,
        "time_start": row.time_start,
        "time_end": row.time_end,
        "org": row.org,
        "tags": json.loads(row.tags) if row.tags else [],
        "source_note": row.source_note,
        "evidence": row.evidence,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    if sources is not None:
        payload["sources"] = [
            {
                "id": src.id,
                "resume_id": src.resume_id,
                "source_name": src.source_name,
                "note": src.note,
                "source_status": src.source_status,
                "created_at": src.created_at,
            }
            for src in sources
        ]
    return payload


def career_state_snapshot(row: CareerEntryRow) -> dict[str, Any]:
    """条目完整状态快照（内容字段 + 状态），历史恢复整体回放。"""
    return {
        "entry_type": row.entry_type,
        "status": row.status,
        "title": row.title,
        "body": row.body,
        "time_start": row.time_start,
        "time_end": row.time_end,
        "org": row.org,
        "tags": json.loads(row.tags) if row.tags else [],
        "source_note": row.source_note,
        "evidence": row.evidence,
    }


async def record_career_history(session: AsyncSession, row: CareerEntryRow, summary: str) -> CareerEntryHistoryRow:
    """每次实际写入生成一条条目修改历史（创建、编辑、状态变更、恢复、合并）。"""
    entry = CareerEntryHistoryRow(
        entry_id=row.id,
        summary=summary,
        state_json=json.dumps(career_state_snapshot(row), ensure_ascii=False),
    )
    session.add(entry)
    return entry


def apply_career_state(row: CareerEntryRow, state: dict[str, Any]) -> None:
    row.entry_type = state.get("entry_type", row.entry_type)
    row.status = state.get("status", row.status)
    row.title = state.get("title")
    row.body = state.get("body")
    row.time_start = state.get("time_start")
    row.time_end = state.get("time_end")
    row.org = state.get("org")
    row.tags = json.dumps(state.get("tags") or [], ensure_ascii=False)
    row.source_note = state.get("source_note")
    row.evidence = state.get("evidence")


async def mark_references_source_modified(session: AsyncSession, entry_id: int) -> int:
    """编辑已引用条目：全部 active 引用标记来源已修改（不自动同步内容）。"""
    now = datetime.now(timezone.utc).isoformat()
    result = await session.execute(
        update(CareerEntryReferenceRow)
        .where(
            CareerEntryReferenceRow.entry_id == entry_id,
            CareerEntryReferenceRow.ref_status == "active",
        )
        .values(ref_status="source_modified", updated_at=now)
    )
    return result.rowcount or 0


async def career_entry_row(session: AsyncSession, entry_id: int) -> CareerEntryRow:
    row = await session.get(CareerEntryRow, entry_id)
    if row is None:
        raise HTTPException(status_code=404, detail="档案条目不存在。")
    return row


async def career_sources_of(session: AsyncSession, entry_id: int) -> list[CareerEntrySourceRow]:
    return list(
        (
            await session.execute(
                select(CareerEntrySourceRow)
                .where(CareerEntrySourceRow.entry_id == entry_id)
                .order_by(CareerEntrySourceRow.id.asc())
            )
        )
        .scalars()
        .all()
    )


async def register_career_entry_reference(
    session: AsyncSession,
    entry_id: int,
    ref_kind: str,
    ref_id: int | str,
    ref_label: str | None = None,
) -> CareerEntryReferenceRow:
    """登记「简历版本/生成记录 → 档案条目」引用（供档案生成等后续工单调用）。"""
    row = CareerEntryReferenceRow(
        entry_id=entry_id,
        ref_kind=ref_kind,
        ref_id=str(ref_id),
        ref_label=ref_label,
        ref_status="active",
    )
    session.add(row)
    return row


def _career_tags_param(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    return [part.strip() for part in raw.split(",") if part.strip()]


def _career_entry_matches(
    row: CareerEntryRow,
    tags: list[str] | None,
    entry_type: str | None,
    status: str | None,
    org: str | None,
    time_from: str | None,
    time_to: str | None,
    q: str | None,
    selectable_only: bool,
) -> bool:
    """筛选在解密后于应用层完成（内容列密文不参与 SQL 过滤）。

    - tags：全部命中（AND）；
    - time_from/time_to：条目时间区间与筛选区间重叠；无起止时间的条目不算命中；
    - q：标题/正文/组织/标签/来源说明/文字证据的本地全文包含匹配（忽略大小写）。
    """
    if entry_type and row.entry_type != entry_type:
        return False
    if status and row.status != status:
        return False
    if selectable_only and row.status != "verified":
        return False
    entry_tags = json.loads(row.tags) if row.tags else []
    if tags and not all(tag in entry_tags for tag in tags):
        return False
    if org and org.lower() not in (row.org or "").lower():
        return False
    if time_from or time_to:
        if not row.time_start:
            return False
        end = row.time_end or "9999-99"
        if time_to and row.time_start > time_to:
            return False
        if time_from and end < time_from:
            return False
    if q:
        needle = q.lower()
        haystack = " ".join(
            filter(
                None,
                [row.title, row.body, row.org, " ".join(entry_tags), row.source_note, row.evidence],
            )
        ).lower()
        if needle not in haystack:
            return False
    return True


@app.post("/api/career-profile/entries")
async def create_career_entry(payload: CareerEntryInput) -> dict[str, Any]:
    """新建档案条目：默认草稿状态；疑似重复只在响应中提示，绝不自动合并。"""
    if payload.entry_type not in CAREER_ENTRY_TYPES:
        raise HTTPException(status_code=400, detail="未知的档案条目类型。")
    status = payload.status or "draft"
    if status not in CAREER_ENTRY_STATUSES:
        raise HTTPException(status_code=400, detail="未知的档案条目状态。")
    async with SessionFactory() as session:
        row = CareerEntryRow(
            entry_type=payload.entry_type,
            status=status,
            title=payload.title,
            body=payload.body,
            time_start=payload.time_start,
            time_end=payload.time_end,
            org=payload.org,
            tags=json.dumps(payload.tags or [], ensure_ascii=False),
            source_note=payload.source_note,
            evidence=payload.evidence,
        )
        session.add(row)
        await session.flush()
        await record_career_history(session, row, "创建条目")
        await session.commit()
        await session.refresh(row)
        # 疑似重复提示：同类型且（标题相同或组织相同）的既有条目，仅提示
        candidates = (
            (
                await session.execute(
                    select(CareerEntryRow).where(
                        CareerEntryRow.entry_type == payload.entry_type,
                        CareerEntryRow.id != row.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        hints = []
        for other in candidates:
            same_title = payload.title and other.title and payload.title.strip().lower() == other.title.strip().lower()
            same_org = payload.org and other.org and payload.org.strip().lower() == other.org.strip().lower()
            if same_title or same_org:
                hints.append({"id": other.id, "title": other.title, "org": other.org, "status": other.status})
        return {"entry": serialize_career_entry(row), "duplicate_hints": hints}


@app.get("/api/career-profile/entries")
async def list_career_entries(
    entry_type: str | None = None,
    status: str | None = None,
    tags: str | None = None,
    org: str | None = None,
    time_from: str | None = None,
    time_to: str | None = None,
    q: str | None = None,
    selectable_only: bool = False,
) -> dict[str, Any]:
    """条目列表：类型/标签/时间/组织/状态筛选 + 本地全文搜索，新条目在前。"""
    wanted_tags = _career_tags_param(tags)
    async with SessionFactory() as session:
        rows = (await session.execute(select(CareerEntryRow).order_by(CareerEntryRow.id.desc()))).scalars().all()
        matched = [
            row
            for row in rows
            if _career_entry_matches(row, wanted_tags, entry_type, status, org, time_from, time_to, q, selectable_only)
        ]
        return {"entries": [serialize_career_entry(row) for row in matched]}


@app.get("/api/career-profile/entries/{entry_id}")
async def get_career_entry(entry_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await career_entry_row(session, entry_id)
        sources = await career_sources_of(session, row.id)
        return {"entry": serialize_career_entry(row, sources)}


@app.put("/api/career-profile/entries/{entry_id}")
async def update_career_entry(entry_id: int, payload: CareerEntryInput) -> dict[str, Any]:
    """编辑条目：已核实条目内容变更后回到待确认；引用方标记来源已修改。

    内容未实际变化时不改写、不生成历史；expected_revision 不匹配返回 409。
    """
    if payload.entry_type not in CAREER_ENTRY_TYPES:
        raise HTTPException(status_code=400, detail="未知的档案条目类型。")
    async with SessionFactory() as session:
        row = await career_entry_row(session, entry_id)
        if payload.expected_revision is not None and payload.expected_revision != row.revision:
            raise HTTPException(status_code=409, detail="条目已在其他位置修改，请刷新后重试。")
        changes: list[str] = []
        proposed = {
            "title": payload.title,
            "body": payload.body,
            "time_start": payload.time_start,
            "time_end": payload.time_end,
            "org": payload.org,
            "source_note": payload.source_note,
            "evidence": payload.evidence,
        }
        for field, value in proposed.items():
            if value is not None and value != getattr(row, field):
                setattr(row, field, value)
                changes.append(field)
        if payload.tags is not None:
            new_tags = json.dumps(payload.tags, ensure_ascii=False)
            if new_tags != (row.tags or json.dumps([], ensure_ascii=False)):
                row.tags = new_tags
                changes.append("tags")
        if payload.entry_type != row.entry_type:
            row.entry_type = payload.entry_type
            changes.append("entry_type")
        status_before = row.status
        if payload.status is not None:
            if payload.status not in CAREER_ENTRY_STATUSES:
                raise HTTPException(status_code=400, detail="未知的档案条目状态。")
            if payload.status != row.status:
                row.status = payload.status
                changes.append("status")
        content_changed = any(field != "status" for field in changes)
        if content_changed and status_before == "verified" and row.status == "verified":
            # 编辑已核实条目 → 回到待确认，新内容必须重新核实
            row.status = "pending"
            if "status" not in changes:
                changes.append("status")
        if not changes:
            payload_out = serialize_career_entry(row)
            await session.rollback()
            return {"entry": payload_out, "changed": [], "marked_references": 0}
        marked = 0
        if content_changed:
            marked = await mark_references_source_modified(session, row.id)
        row.revision += 1
        row.updated_at = datetime.now(timezone.utc).isoformat()
        summary = "修改" + "、".join(_CAREER_FIELD_LABELS.get(field, field) for field in changes)
        await record_career_history(session, row, summary)
        await session.commit()
        await session.refresh(row)
        return {
            "entry": serialize_career_entry(row),
            "changed": changes,
            "marked_references": marked,
        }


_CAREER_FIELD_LABELS = {
    "title": "标题",
    "body": "正文",
    "time_start": "开始时间",
    "time_end": "结束时间",
    "org": "组织/学校",
    "tags": "标签",
    "source_note": "来源说明",
    "evidence": "文字证据",
    "entry_type": "类型",
    "status": "状态",
    "draft": "草稿",
    "pending": "待确认",
    "verified": "已核实",
}


@app.post("/api/career-profile/entries/{entry_id}/status")
async def set_career_entry_status(entry_id: int, payload: CareerEntryStatusInput) -> dict[str, Any]:
    """显式状态流转（草稿/待确认/已核实），状态变更写入修改历史。"""
    if payload.status not in CAREER_ENTRY_STATUSES:
        raise HTTPException(status_code=400, detail="未知的档案条目状态。")
    async with SessionFactory() as session:
        row = await career_entry_row(session, entry_id)
        if row.status == payload.status:
            return {"entry": serialize_career_entry(row), "changed": False}
        before, row.status = row.status, payload.status
        row.revision += 1
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await record_career_history(
            session, row, f"状态 {_CAREER_FIELD_LABELS[before]} → {_CAREER_FIELD_LABELS[row.status]}"
        )
        await session.commit()
        await session.refresh(row)
        return {"entry": serialize_career_entry(row), "changed": True}


@app.get("/api/career-profile/entries/{entry_id}/history")
async def list_career_entry_history(entry_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        await career_entry_row(session, entry_id)
        entries = (
            (
                await session.execute(
                    select(CareerEntryHistoryRow)
                    .where(CareerEntryHistoryRow.entry_id == entry_id)
                    .order_by(CareerEntryHistoryRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        return {
            "history": [{"id": entry.id, "summary": entry.summary, "created_at": entry.created_at} for entry in entries]
        }


@app.get("/api/career-profile/entries/{entry_id}/history/{history_id}")
async def get_career_entry_history(entry_id: int, history_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        await career_entry_row(session, entry_id)
        entry = await session.get(CareerEntryHistoryRow, history_id)
        if entry is None or entry.entry_id != entry_id:
            raise HTTPException(status_code=404, detail="条目修改历史不存在。")
        return {
            "entry": {
                "id": entry.id,
                "summary": entry.summary,
                "created_at": entry.created_at,
                "state": json.loads(entry.state_json),
            }
        }


@app.post("/api/career-profile/entries/{entry_id}/history/{history_id}/restore")
async def restore_career_entry_history(entry_id: int, history_id: int) -> dict[str, Any]:
    """恢复条目到选定历史状态；恢复本身新增一条历史，可再次恢复。"""
    async with SessionFactory() as session:
        row = await career_entry_row(session, entry_id)
        entry = await session.get(CareerEntryHistoryRow, history_id)
        if entry is None or entry.entry_id != entry_id:
            raise HTTPException(status_code=404, detail="条目修改历史不存在。")
        state = json.loads(entry.state_json)
        content_changed = any(
            state.get(field) != career_state_snapshot(row).get(field) for field in CAREER_CONTENT_FIELDS
        )
        apply_career_state(row, state)
        marked = 0
        if content_changed:
            marked = await mark_references_source_modified(session, row.id)
        row.revision += 1
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await record_career_history(session, row, f"恢复历史状态（{entry.created_at}，历史条目 #{entry.id}）")
        await session.commit()
        await session.refresh(row)
        return {"entry": serialize_career_entry(row), "marked_references": marked}


@app.post("/api/career-profile/entries/{entry_id}/sources")
async def add_career_entry_source(entry_id: int, payload: CareerEntrySourceInput) -> dict[str, Any]:
    """为条目登记来源简历关系（名称快照随关系保存）。"""
    async with SessionFactory() as session:
        row = await career_entry_row(session, entry_id)
        resume = await session.get(ResumeVersionRow, payload.resume_id)
        if resume is None:
            raise HTTPException(status_code=404, detail="来源简历版本不存在。")
        source = CareerEntrySourceRow(
            entry_id=row.id,
            resume_id=resume.id,
            source_name=resume.name,
            note=payload.note,
            source_status="active",
        )
        session.add(source)
        await session.commit()
        await session.refresh(source)
        sources = await career_sources_of(session, row.id)
        return {"entry": serialize_career_entry(row, sources)}


@app.get("/api/career-profile/entries/{entry_id}/delete-impact")
async def career_entry_delete_impact(entry_id: int) -> dict[str, Any]:
    """删除前影响预览：被哪些简历版本和生成记录引用（含来源关系与历史计数）。"""
    async with SessionFactory() as session:
        row = await career_entry_row(session, entry_id)
        references = (
            (
                await session.execute(
                    select(CareerEntryReferenceRow)
                    .where(CareerEntryReferenceRow.entry_id == row.id)
                    .order_by(CareerEntryReferenceRow.id.asc())
                )
            )
            .scalars()
            .all()
        )
        sources = await career_sources_of(session, row.id)
        history_count = (
            (await session.execute(select(CareerEntryHistoryRow.id).where(CareerEntryHistoryRow.entry_id == row.id)))
            .scalars()
            .all()
        )
        return {
            "entry": serialize_career_entry(row),
            "references": [
                {
                    "id": ref.id,
                    "ref_kind": ref.ref_kind,
                    "ref_id": ref.ref_id,
                    "ref_label": ref.ref_label,
                    "ref_status": ref.ref_status,
                }
                for ref in references
            ],
            "sources": [
                {
                    "id": src.id,
                    "resume_id": src.resume_id,
                    "source_name": src.source_name,
                    "source_status": src.source_status,
                }
                for src in sources
            ],
            "history_count": len(history_count),
        }


@app.delete("/api/career-profile/entries/{entry_id}")
async def delete_career_entry(entry_id: int) -> dict[str, Any]:
    """删除条目及其历史与来源关系；引用成品快照保留并标记来源已删除。"""
    async with SessionFactory() as session:
        row = await career_entry_row(session, entry_id)
        references = (
            (await session.execute(select(CareerEntryReferenceRow).where(CareerEntryReferenceRow.entry_id == row.id)))
            .scalars()
            .all()
        )
        now = datetime.now(timezone.utc).isoformat()
        for ref in references:
            ref.ref_status = "source_deleted"
            ref.updated_at = now
        for history in (
            (await session.execute(select(CareerEntryHistoryRow).where(CareerEntryHistoryRow.entry_id == row.id)))
            .scalars()
            .all()
        ):
            await session.delete(history)
        for source in await career_sources_of(session, row.id):
            await session.delete(source)
        await session.delete(row)
        await session.commit()
        return {"deleted": True, "marked_references": len(references)}


@app.post("/api/career-profile/entries/{entry_id}/merge")
async def merge_career_entry(entry_id: int, payload: CareerEntryMergeInput) -> dict[str, Any]:
    """用户驱动合并：内容逐字段、来源整体由用户选择，系统绝不自动裁定。"""
    if payload.sources is not None and payload.sources not in ("target", "other", "both"):
        raise HTTPException(status_code=400, detail="来源保留方必须是 target、other 或 both。")
    async with SessionFactory() as session:
        target = await career_entry_row(session, entry_id)
        other = await career_entry_row(session, payload.other_id)
        if target.id == other.id:
            raise HTTPException(status_code=400, detail="不能与自身合并。")
        if target.entry_type != other.entry_type:
            raise HTTPException(status_code=400, detail="只能合并相同主类型的档案条目。")
        target_state = career_state_snapshot(target)
        other_state = career_state_snapshot(other)
        choices = payload.content or {}
        for field in CAREER_CONTENT_FIELDS:
            choice = choices.get(field, "target")
            if choice not in ("target", "other"):
                raise HTTPException(status_code=400, detail=f"字段 {field} 的保留方必须是 target 或 other。")
            if choice == "other":
                target_state[field] = other_state[field]
        content_changed = any(
            target_state[field] != career_state_snapshot(target).get(field) for field in CAREER_CONTENT_FIELDS
        )
        apply_career_state(target, target_state)
        source_mode = payload.sources or "both"
        other_sources = await career_sources_of(session, other.id)
        if source_mode == "other":
            for source in await career_sources_of(session, target.id):
                await session.delete(source)
            for source in other_sources:
                source.entry_id = target.id
        elif source_mode == "both":
            existing = {(src.resume_id, src.note) for src in await career_sources_of(session, target.id)}
            for source in other_sources:
                if (source.resume_id, source.note) in existing:
                    await session.delete(source)
                else:
                    existing.add((source.resume_id, source.note))
                    source.entry_id = target.id
        # other 的引用关系移交 target，并标记来源已修改（内容可能已变）
        now = datetime.now(timezone.utc).isoformat()
        for ref in (
            (await session.execute(select(CareerEntryReferenceRow).where(CareerEntryReferenceRow.entry_id == other.id)))
            .scalars()
            .all()
        ):
            ref.entry_id = target.id
            if ref.ref_status == "active":
                ref.ref_status = "source_modified"
            ref.updated_at = now
        # other 及其历史、独有来源关系随合并删除
        for history in (
            (await session.execute(select(CareerEntryHistoryRow).where(CareerEntryHistoryRow.entry_id == other.id)))
            .scalars()
            .all()
        ):
            await session.delete(history)
        if source_mode == "target":
            for source in other_sources:
                await session.delete(source)
        await session.delete(other)
        status_before = target.status
        if content_changed and status_before == "verified":
            target.status = "pending"
        target.revision += 1
        target.updated_at = now
        await record_career_history(session, target, f"合并条目 #{other.id}")
        await session.commit()
        await session.refresh(target)
        return {"entry": serialize_career_entry(target), "merged_id": other.id, "content_changed": content_changed}


@app.post("/api/career-profile/entries/batch")
async def batch_career_entries(payload: CareerBatchInput) -> dict[str, Any]:
    """批量状态/标签/删除：逐项返回影响；删除需 confirm 两段式；不改写正文。"""
    if payload.action not in ("status", "add_tags", "remove_tags", "delete"):
        raise HTTPException(status_code=400, detail="未知的批量操作。")
    if payload.action == "status" and (payload.status not in CAREER_ENTRY_STATUSES):
        raise HTTPException(status_code=400, detail="未知的档案条目状态。")
    if payload.action in ("add_tags", "remove_tags") and not payload.tags:
        raise HTTPException(status_code=400, detail="批量标签操作必须提供标签。")
    async with SessionFactory() as session:
        items: list[dict[str, Any]] = []
        rows: list[CareerEntryRow] = []
        for entry_id in payload.ids:
            row = await session.get(CareerEntryRow, entry_id)
            if row is None:
                items.append({"id": entry_id, "ok": False, "error": "档案条目不存在。"})
            else:
                rows.append(row)
                items.append({"id": entry_id, "ok": True})
        by_id = {item["id"]: item for item in items}

        if payload.action == "delete" and not payload.confirm:
            # 预览段：逐项展示引用影响，不删除任何数据
            for row in rows:
                ref_count = (
                    (
                        await session.execute(
                            select(CareerEntryReferenceRow.id).where(
                                CareerEntryReferenceRow.entry_id == row.id,
                                CareerEntryReferenceRow.ref_status != "source_deleted",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                history_count = (
                    (
                        await session.execute(
                            select(CareerEntryHistoryRow.id).where(CareerEntryHistoryRow.entry_id == row.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                source_count = (
                    (
                        await session.execute(
                            select(CareerEntrySourceRow.id).where(CareerEntrySourceRow.entry_id == row.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                by_id[row.id]["preview"] = {
                    "title": row.title,
                    "status": row.status,
                    "active_references": len(ref_count),
                    "history_count": len(history_count),
                    "sources_count": len(source_count),
                }
            return {"action": payload.action, "executed": False, "items": items}

        now = datetime.now(timezone.utc).isoformat()
        for row in rows:
            item = by_id[row.id]
            if payload.action == "status":
                before = row.status
                item["before"] = before
                if before != payload.status:
                    row.status = payload.status
                    row.revision += 1
                    row.updated_at = now
                    await record_career_history(
                        session,
                        row,
                        f"批量修改状态 {_CAREER_FIELD_LABELS[before]} → {_CAREER_FIELD_LABELS[row.status]}",
                    )
                item["after"] = row.status
            elif payload.action in ("add_tags", "remove_tags"):
                current = json.loads(row.tags) if row.tags else []
                item["before"] = current
                wanted = payload.tags or []
                if payload.action == "add_tags":
                    merged = current + [tag for tag in wanted if tag not in current]
                else:
                    merged = [tag for tag in current if tag not in wanted]
                if merged != current:
                    row.tags = json.dumps(merged, ensure_ascii=False)
                    if row.status == "verified":
                        row.status = "pending"
                    row.revision += 1
                    row.updated_at = now
                    action_label = "批量添加标签" if payload.action == "add_tags" else "批量移除标签"
                    await record_career_history(session, row, action_label)
                    references = (
                        (
                            await session.execute(
                                select(CareerEntryReferenceRow).where(
                                    CareerEntryReferenceRow.entry_id == row.id,
                                    CareerEntryReferenceRow.ref_status == "active",
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for reference in references:
                        reference.ref_status = "source_modified"
                        reference.updated_at = now
                    item["marked_references"] = len(references)
                item["after"] = merged
                item["status"] = row.status
            elif payload.action == "delete":
                references = (
                    (
                        await session.execute(
                            select(CareerEntryReferenceRow).where(CareerEntryReferenceRow.entry_id == row.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                for ref in references:
                    ref.ref_status = "source_deleted"
                    ref.updated_at = now
                for history in (
                    (
                        await session.execute(
                            select(CareerEntryHistoryRow).where(CareerEntryHistoryRow.entry_id == row.id)
                        )
                    )
                    .scalars()
                    .all()
                ):
                    await session.delete(history)
                for source in await career_sources_of(session, row.id):
                    await session.delete(source)
                await session.delete(row)
                item["marked_references"] = len(references)
        await session.commit()
        return {"action": payload.action, "executed": True, "items": items}


# ---------------------------------------------------------------------------
# 工单 05：从简历提取档案候选（本地提取 → 逐项编辑 → 确认/放弃）
# ---------------------------------------------------------------------------
# 候选是暂存批次：提取重置全部 active 候选；未确认候选不落为档案条目、
# 不参与下游选择。提取只读当前有效结构化简历与未识别内容（过期 409），
# 完全本地运行、不调用模型服务、不创建生成任务。


def serialize_career_candidate(row: CareerExtractCandidateRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "resume_id": row.resume_id,
        "origin": row.origin,
        "entry_type": row.entry_type,
        "state": row.state,
        "title": row.title,
        "body": row.body,
        "time_start": row.time_start,
        "time_end": row.time_end,
        "org": row.org,
        "tags": json.loads(row.tags) if row.tags else [],
        "source_note": row.source_note,
        "source_text": row.source_text,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def _career_extract_snapshot(session: AsyncSession) -> tuple[ResumeVersionRow, dict[str, Any]]:
    """提取前置：需要已保存、已解析且不过期的结构化简历；返回快照。"""
    selected = await require_selected_version(session)
    if selected.parse_status != "parsed" or selected.parsed_from_raw_revision != selected.raw_revision:
        raise HTTPException(
            status_code=409,
            detail="尚未完成简历解析或原始简历文本已修改（结构过期），请先重新解析再提取档案候选。",
        )
    try:
        parsed = json.loads(selected.parsed_json or "{}")
    except (TypeError, ValueError):
        parsed = {}
    snapshot = {
        "sections": parsed.get("sections") or [],
        "unrecognizedSegments": parsed.get("unrecognizedSegments") or [],
    }
    return selected, snapshot


async def _active_candidate_row(session: AsyncSession, candidate_id: int) -> CareerExtractCandidateRow:
    row = await session.get(CareerExtractCandidateRow, candidate_id)
    if row is None:
        raise HTTPException(status_code=404, detail="提取候选不存在。")
    return row


@app.post("/api/career-profile/extract")
async def extract_career_candidates() -> dict[str, Any]:
    """从当前有效结构化简历与未识别内容本地提取候选（重置候选批次）。

    完全本地：不调用模型服务、不创建生成任务、不外发任何数据。
    过期或未解析的结构化内容不能发起提取（409，档案来源必须是当前有效简历）。
    """
    async with SessionFactory() as session:
        selected, snapshot = await _career_extract_snapshot(session)
        extracted = extract_profile_candidates(snapshot)
        # 新一次提取即新批次：旧的未处理候选整体让位（确认/放弃过的行一并清理）
        await session.execute(delete(CareerExtractCandidateRow))
        now = datetime.now(timezone.utc).isoformat()
        for item in extracted:
            session.add(
                CareerExtractCandidateRow(
                    resume_id=selected.id,
                    origin=item["origin"],
                    entry_type=item["entry_type"],
                    state="active",
                    title=item["title"],
                    body=item["body"],
                    time_start=item["time_start"],
                    time_end=item["time_end"],
                    org=item["org"],
                    tags=json.dumps(item["tags"], ensure_ascii=False),
                    source_note=item["source_note"],
                    source_text=item["source_text"],
                    created_at=now,
                    updated_at=now,
                )
            )
        await session.commit()
        rows = (
            (await session.execute(select(CareerExtractCandidateRow).order_by(CareerExtractCandidateRow.id.asc())))
            .scalars()
            .all()
        )
        return {
            "resume_id": selected.id,
            "resume_name": selected.name,
            "raw_revision": selected.raw_revision,
            "structure_revision": selected.structure_revision,
            "candidates": [serialize_career_candidate(row) for row in rows],
        }


@app.get("/api/career-profile/candidates")
async def list_career_candidates() -> dict[str, Any]:
    """当前未处理（active）的提取候选批次，按提取顺序返回。"""
    async with SessionFactory() as session:
        rows = (
            (
                await session.execute(
                    select(CareerExtractCandidateRow)
                    .where(CareerExtractCandidateRow.state == "active")
                    .order_by(CareerExtractCandidateRow.id.asc())
                )
            )
            .scalars()
            .all()
        )
        return {"candidates": [serialize_career_candidate(row) for row in rows]}


class CareerCandidatePatchInput(BaseModel):
    """编辑候选的主类型与字段（只允许改 active 候选；null 字段不覆盖）。"""

    entry_type: str | None = None
    title: str | None = None
    body: str | None = None
    time_start: str | None = None
    time_end: str | None = None
    org: str | None = None
    tags: list[str] | None = None
    source_note: str | None = None


@app.patch("/api/career-profile/candidates/{candidate_id}")
async def update_career_candidate(candidate_id: int, payload: CareerCandidatePatchInput) -> dict[str, Any]:
    """逐项编辑候选：可改主类型（含为未归类候选指定类型）与各内容字段。"""
    async with SessionFactory() as session:
        row = await _active_candidate_row(session, candidate_id)
        if row.state != "active":
            raise HTTPException(status_code=409, detail="该候选已确认或已放弃，不能编辑。")
        if payload.entry_type is not None:
            if payload.entry_type not in CAREER_ENTRY_TYPES:
                raise HTTPException(status_code=400, detail="未知的档案条目类型。")
            row.entry_type = payload.entry_type
        for field in ("title", "body", "time_start", "time_end", "org", "source_note"):
            value = getattr(payload, field)
            if value is not None:
                setattr(row, field, value)
        if payload.tags is not None:
            row.tags = json.dumps(payload.tags, ensure_ascii=False)
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await session.commit()
        await session.refresh(row)
        return {"candidate": serialize_career_candidate(row)}


@app.post("/api/career-profile/candidates/{candidate_id}/confirm")
async def confirm_career_candidate(candidate_id: int) -> dict[str, Any]:
    """确认候选 → 落为档案条目（带来源简历关系），候选标记 confirmed。

    状态规则：结构化来源落为待确认，未识别内容来源落为草稿——均不自动
    标为已核实；未指定主类型的候选不能确认（无法归类的未识别内容须由
    用户先指定主类型）。确认后条目走 03 的状态机，可再手动标为已核实。
    """
    async with SessionFactory() as session:
        row = await _active_candidate_row(session, candidate_id)
        if row.state != "active":
            raise HTTPException(status_code=409, detail="该候选已确认或已放弃。")
        if not row.entry_type:
            raise HTTPException(status_code=400, detail="请先为候选指定档案主类型，再确认。")
        status = "pending" if row.origin == "structured" else "draft"
        entry = CareerEntryRow(
            entry_type=row.entry_type,
            status=status,
            title=row.title,
            body=row.body,
            time_start=row.time_start,
            time_end=row.time_end,
            org=row.org,
            tags=row.tags or json.dumps([], ensure_ascii=False),
            source_note=row.source_note,
            evidence=None,
        )
        session.add(entry)
        await session.flush()
        await record_career_history(session, entry, "从简历提取确认")
        # 来源简历关系：简历已删除则跳过（候选只是暂存，条目本身保留）
        version = await session.get(ResumeVersionRow, row.resume_id)
        if version is not None:
            session.add(
                CareerEntrySourceRow(
                    entry_id=entry.id,
                    resume_id=version.id,
                    source_name=version.name,
                    source_status="active",
                )
            )
        row.state = "confirmed"
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await session.commit()
        await session.refresh(row)
        await session.refresh(entry)
        return {"candidate": serialize_career_candidate(row), "entry": serialize_career_entry(entry)}


@app.post("/api/career-profile/candidates/{candidate_id}/discard")
async def discard_career_candidate(candidate_id: int) -> dict[str, Any]:
    """放弃候选：只标记 discarded，不创建档案条目。"""
    async with SessionFactory() as session:
        row = await _active_candidate_row(session, candidate_id)
        if row.state != "active":
            raise HTTPException(status_code=409, detail="该候选已确认或已放弃。")
        row.state = "discarded"
        row.updated_at = datetime.now(timezone.utc).isoformat()
        await session.commit()
        await session.refresh(row)
        return {"candidate": serialize_career_candidate(row)}


# ---------------------------------------------------------------------------
# 工单 06：从职业档案生成简历（确定性选材与拼装，绝不调用模型）
# ---------------------------------------------------------------------------


class ProfileGenerateManualAddition(BaseModel):
    """预览/生成草稿中的手动添加内容：只属于本次新简历，不写回职业档案。"""

    module: str | None = Field(default=None, max_length=40)
    text: str = Field(max_length=30_000)


class ProfileGenerateJobTarget(BaseModel):
    """定向生成的临时岗位目标输入：新简历成功创建后才落库。"""

    position_name: str | None = Field(default=None, max_length=200)
    jd: str = Field(default="", max_length=20_000)
    company: str | None = Field(default=None, max_length=200)


class ProfileGenerateInput(BaseModel):
    """档案生成简历的选择输入：entry_ids 顺序即模块内条目顺序。"""

    entry_ids: list[int]
    identity_field_ids: list[int] = Field(default_factory=list)
    # key 为条目 id 字符串（JSON 对象键），value 为目标简历模块
    module_overrides: dict[str, str] = Field(default_factory=dict)
    manual_additions: list[ProfileGenerateManualAddition] = Field(default_factory=list)
    job_target: ProfileGenerateJobTarget | None = None


class ProfileGenerateCreateInput(ProfileGenerateInput):
    """生成新简历：在选择之上增加版本名称（定向生成靠 job_target 是否存在区分）。"""

    name: str = Field(max_length=200)


async def load_profile_draft(
    session: AsyncSession, payload: ProfileGenerateInput
) -> tuple[list[CareerEntryRow], list[dict[str, Any]], dict[int, str], list[dict[str, Any]]]:
    """校验选择并装载草稿原料（预览与生成共用的门禁）。

    - 条目必选且全部存在、全部已核实（未确认条目不可选择）；
    - 身份字段按字段选择，未知 id 拒绝；
    - 模块映射只接受标准模块、且必须指向已选条目；
    - 手动添加文本非空、模块合法。
    """
    if not payload.entry_ids:
        raise HTTPException(status_code=400, detail="未选择任何已核实的职业档案条目，未创建简历。")
    ordered_ids: list[int] = []
    for entry_id in payload.entry_ids:
        if entry_id not in ordered_ids:
            ordered_ids.append(entry_id)
    rows = (await session.execute(select(CareerEntryRow).where(CareerEntryRow.id.in_(ordered_ids)))).scalars().all()
    by_id = {row.id: row for row in rows}
    missing = [entry_id for entry_id in ordered_ids if entry_id not in by_id]
    if missing:
        raise HTTPException(status_code=400, detail=f"档案条目不存在（{missing}），未创建简历。")
    unverified = [entry_id for entry_id in ordered_ids if by_id[entry_id].status != "verified"]
    if unverified:
        raise HTTPException(status_code=400, detail="只能选择已核实的职业档案条目，请先确认所选条目。")
    entries = [by_id[entry_id] for entry_id in ordered_ids]

    identity_rows = (await session.execute(select(IdentityFieldRow).order_by(IdentityFieldRow.id))).scalars().all()
    identity_by_id = {row.id: row for row in identity_rows}
    unknown_fields = [field_id for field_id in payload.identity_field_ids if field_id not in identity_by_id]
    if unknown_fields:
        raise HTTPException(status_code=400, detail=f"身份资料字段不存在（{unknown_fields}）。")
    fields = [IdentityField(id=row.id, kind=row.kind, value=row.value, label=row.label) for row in identity_rows]
    identity_snapshot = build_identity_snapshot(fields, payload.identity_field_ids)

    entry_id_set = set(ordered_ids)
    module_overrides: dict[int, str] = {}
    for raw_id, module in payload.module_overrides.items():
        try:
            entry_id = int(raw_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=f"模块映射的条目 id 无效：{raw_id}。") from error
        if entry_id not in entry_id_set:
            raise HTTPException(status_code=400, detail=f"模块映射引用了未选中的条目：{entry_id}。")
        if module not in profile_generate.MODULE_LABELS:
            raise HTTPException(status_code=400, detail=f"未知的简历模块：{module}。")
        module_overrides[entry_id] = module

    manual_additions: list[dict[str, Any]] = []
    for addition in payload.manual_additions:
        if addition.module is not None and addition.module not in profile_generate.MODULE_LABELS:
            raise HTTPException(status_code=400, detail=f"未知的简历模块：{addition.module}。")
        text = addition.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="手动添加内容不能为空。")
        manual_additions.append({"module": addition.module, "text": text})

    return entries, identity_snapshot, module_overrides, manual_additions


def profile_entry_dicts(entries: list[CareerEntryRow]) -> list[dict[str, Any]]:
    """条目行 → 拼装用内容字典（含 id；快照字段与档案条目内容一致）。"""
    dicts: list[dict[str, Any]] = []
    for row in entries:
        item = career_state_snapshot(row)
        item["id"] = row.id
        dicts.append(item)
    return dicts


def profile_job_target_echo(job: ProfileGenerateJobTarget | None) -> dict[str, Any] | None:
    """定向输入的规范化回显（与落库同一套 JD/名称规则；预览不落库）。"""
    if job is None:
        return None
    jd = validate_job_target_jd(job.jd)
    position_name = (job.position_name or "").strip()[:200] or default_position_name(jd)
    return {
        "position_name": position_name,
        "jd": jd,
        "company": (job.company or "").strip()[:200] or None,
    }


@app.post("/api/career-profile/generate/preview")
async def preview_profile_generate(payload: ProfileGenerateInput) -> dict[str, Any]:
    """生成预览：确定性拼装本次草稿——只读，不落库、不改档案、不调模型。

    预览阶段的调整只作用于请求携带的草稿（改选择/顺序/映射/手动内容后
    重新请求），职业档案与身份资料本身不被修改。
    """
    async with SessionFactory() as session:
        entries, identity_snapshot, module_overrides, manual_additions = await load_profile_draft(session, payload)
    draft = profile_generate.assemble_draft(
        profile_entry_dicts(entries),
        identity_snapshot,
        module_overrides,
        manual_additions,
    )
    draft["job_target"] = profile_job_target_echo(payload.job_target)
    return draft


def build_profile_source(
    entries: list[CareerEntryRow],
    draft: dict[str, Any],
    identity_field_ids: list[int],
    job_target: dict[str, Any] | None,
    created_at: str,
) -> dict[str, Any]:
    """固化档案生成来源快照（只读；记录条目内容、字段、顺序与来源标识）。

    创建后不再随档案或简历变化改写；后续简历编辑的来源状态由读取端
    比对派生（见 `profile_source_with_status`），本字典保持创建时原样。
    """
    module_by_entry = {item["entry_id"]: item["module"] for item in draft["mapping"]}
    text_by_entry: dict[int, str] = {}
    order_in_module: dict[int, int] = {}
    for module in draft["modules"]:
        for index, item in enumerate(module["entries"]):
            entry_id = item.get("entry_id")
            if entry_id is None:
                continue
            text_by_entry[entry_id] = item["text"]
            order_in_module[entry_id] = index

    snapshot_entries: list[dict[str, Any]] = []
    for row in entries:
        content: dict[str, Any] = {}
        for field in CAREER_CONTENT_FIELDS:
            value = getattr(row, field)
            if field == "tags":
                value = json.loads(value) if value else []
            content[field] = value
        snapshot_entries.append(
            {
                "entry_id": row.id,
                "entry_type": row.entry_type,
                "module": module_by_entry.get(row.id),
                "order": order_in_module.get(row.id, 0),
                "content": content,
                "text": text_by_entry.get(row.id, ""),
            }
        )

    return {
        "kind": "profile_generation",
        "created_at": created_at,
        "entries": snapshot_entries,
        "identity_fields": list(draft["identity_fields"]),
        "manual_additions": list(draft["manual_additions"]),
        "module_order": list(draft["order"]["modules"]),
        "entry_order": {module: list(ids) for module, ids in draft["order"]["entries"].items()},
        "job_target": job_target,
        "source": {
            "entry_ids": [row.id for row in entries],
            "identity_field_ids": list(identity_field_ids),
        },
    }


@app.post("/api/career-profile/generate")
async def generate_resume_from_profile(payload: ProfileGenerateCreateInput) -> dict[str, Any]:
    """从档案生成新简历版本：确定性拼装，绝不调用模型（工单 06）。

    原子性：新简历、来源快照、引用登记与（定向时的）岗位目标在同一事务
    提交；任一步失败整体回滚——失败或取消不留下新简历，也不留下岗位目标。
    定向生成的岗位目标只在新简历成功创建的同一事务里落库。
    """
    name = validate_version_name(payload.name, required=True)
    job_target = profile_job_target_echo(payload.job_target)  # 定向输入校验（JD 非空）
    created_at = datetime.now(timezone.utc).isoformat()

    async with SessionFactory() as session:
        entries, identity_snapshot, module_overrides, manual_additions = await load_profile_draft(session, payload)
        draft = profile_generate.assemble_draft(
            profile_entry_dicts(entries),
            identity_snapshot,
            module_overrides,
            manual_additions,
        )
        raw_text = profile_generate.draft_to_raw_text(draft)
        parsed = profile_generate.draft_to_parsed(draft)
        parsed["rawText"] = raw_text
        snapshot = build_profile_source(entries, draft, payload.identity_field_ids, job_target, created_at)

        row = ResumeVersionRow(
            name=name,
            is_selected=True,
            raw_text=raw_text,
            parsed_json=json.dumps(parsed, ensure_ascii=False),
            parse_status="parsed",
            parse_error=None,
            raw_revision=1,
            structure_revision=1,
            parsed_from_raw_revision=1,
            profile_source_snapshot=json.dumps(snapshot, ensure_ascii=False),
            created_at=created_at,
            updated_at=created_at,
        )
        session.add(row)
        await session.flush()
        await deselect_other_versions(session, row.id)

        target_row: JobTargetRow | None = None
        if job_target is not None:
            target_row = JobTargetRow(
                resume_id=row.id,
                position_name=job_target["position_name"],
                jd=job_target["jd"],
                company=job_target["company"],
            )
            session.add(target_row)

        for entry in entries:
            await register_career_entry_reference(session, entry.id, "resume", row.id, ref_label=name)

        await session.commit()
        await session.refresh(row)
        if target_row is not None:
            await session.refresh(target_row)

    return {
        "version": serialize_version(row),
        "resume": serialize(row),
        "job_target": serialize_job_target(target_row) if target_row is not None else None,
        "profile_source": profile_source_of(row),
    }


class ResumeDocumentExportPayload(BaseModel):
    """导出 PDF/DOCX 请求：来源限当前结构化简历或完整全文优化记录。"""

    format: Literal["pdf", "docx"]
    source: Literal["current_resume", "full_optimization"]
    record_id: str | None = None


@app.post("/api/exports/resume-document")
async def export_resume_document(payload: ResumeDocumentExportPayload) -> Response:
    """生成当前选中简历版本的结构化简历或全文优化记录的 PDF/DOCX 文件。

    单栏标准模板，保持模块/条目/未识别内容顺序；文件头写明来源与简历版本。
    过期或未解析的结构化内容、单条优化记录、诊断记录与原始文本不可导出。
    """
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的简历。")
        if payload.source == "current_resume":
            if selected.parse_status != "parsed" or selected.parsed_from_raw_revision != selected.raw_revision:
                raise HTTPException(status_code=409, detail="当前结构化内容已过期或未解析成功，不能作为导出来源。")
            parsed = json.loads(selected.parsed_json) if selected.parsed_json else {}
            blocks = document_blocks(
                source_label="当前结构化简历",
                version_name=selected.name,
                sections=parsed.get("sections") or [],
                unrecognized_segments=parsed.get("unrecognizedSegments") or [],
            )
            filename = "offresume-current-resume"
        else:
            row = await session.get(OptimizationRecordRow, payload.record_id) if payload.record_id else None
            if row is None or row.resume_id != selected.id:
                raise HTTPException(status_code=404, detail="优化记录不存在。")
            if row.operation_type != "full_resume_polish":
                raise HTTPException(
                    status_code=409,
                    detail="单条优化记录仅支持纯文本与 Markdown 导出，不生成会被误认为完整简历的 PDF/Word 文件。",
                )
            blocks = meta_blocks("全文润色 · 全部模块", selected.name) + blocks_from_text(row.output_text)
            filename = "offresume-full-optimization"
    data = build_document(payload.format, blocks)
    media_type = (
        "application/pdf"
        if payload.format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}.{payload.format}"'},
    )


# ---------------------------------------------------------------------------
# 工单 04：确认 AI 优化建议（逐条接受/拒绝/编辑/合并与批量确认）
# ---------------------------------------------------------------------------
# 建议从不可变的优化记录内容（input_snapshot + output_text）确定性派生；
# 处理状态独立保存在记录的 suggestion_states 列，不改写原始建议与结果。
# 写入目标只可能是已识别的模块/条目；未识别内容永远不是建议写回单元。


def record_suggestion_states(record: OptimizationRecordRow) -> dict[str, dict[str, Any]]:
    """读取记录上独立保存的建议处理状态（坏数据按空处理，不影响原始内容）。"""
    if not record.suggestion_states:
        return {}
    try:
        parsed = json.loads(record.suggestion_states)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def suggestion_unit_key(section_type: str, entry_index: int) -> str:
    """建议稳定标识：绑定创建时的模块与条目序号。"""
    return f"{section_type}#{entry_index}"


def derive_record_suggestions(record: OptimizationRecordRow) -> list[dict[str, Any]]:
    """从记录的输入快照与结果派生结构化建议列表（确定性、可重复计算）。

    - 单条经历优化：快照绑定一个条目，结果整段作为该条目的建议文本；
    - 全文润色：结果按模块类型对齐创建时快照，仅对有差异的已识别条目形成建议；
      输出中的未识别片段与快照中的未识别内容都不派生建议（非写回目标）；
    - 岗位定向优化（工单 10）：结果 JSON 中的 resume_text 同样按模块对齐派生；
      missing_keywords/missing_skills 不派生直接写入单元，只随记录展示供核实。
    """
    try:
        snapshot = json.loads(record.input_snapshot)
    except (TypeError, ValueError):
        return []
    output = record.output_text or ""
    if not output.strip():
        return []
    if record.operation_type == "targeted_optimization":
        try:
            payload = json.loads(output)
        except (TypeError, ValueError):
            return []
        output = (payload or {}).get("resume_text") if isinstance(payload, dict) else None
        if not isinstance(output, str) or not output.strip():
            return []
    suggestions: list[dict[str, Any]] = []

    def push(section_type: str, entry_index: int, original: Any, proposed: Any) -> None:
        original_text = str(original)
        proposed_text = str(proposed)
        if proposed_text == original_text:
            return
        suggestions.append(
            {
                "id": suggestion_unit_key(section_type, entry_index),
                "section_type": section_type,
                "section_title": LABELS.get(section_type, section_type),
                "entry_index": entry_index,
                "original_text": original_text,
                "proposed_text": proposed_text,
            }
        )

    if record.operation_type == "entry_optimization":
        section_type = str(snapshot.get("section_type") or "")
        if section_type:
            push(section_type, int(snapshot.get("entry_index") or 0), snapshot.get("entry_text") or "", output)
        return suggestions
    # 定向优化结果 JSON 的 resume_text 已在上方提取为 output

    if record.operation_type == "full_resume_polish" or record.operation_type == "targeted_optimization":
        try:
            proposed_parsed = parse_resume(output)
        except ValueError:
            return []
        proposed_sections = {
            str(section.get("type")): section
            for section in proposed_parsed.get("sections") or []
            if section.get("type")
        }
        for section in snapshot.get("sections") or []:
            section_type = str(section.get("type") or "")
            if not section_type:
                continue
            proposed_entries = (proposed_sections.get(section_type) or {}).get("entries") or []
            for index, original in enumerate(section.get("entries") or []):
                if index >= len(proposed_entries):
                    break
                push(section_type, index, original, proposed_entries[index])
        return suggestions

    return suggestions


def suggestion_conflict(
    record: OptimizationRecordRow, suggestion: dict[str, Any], selected: ResumeVersionRow | None
) -> dict[str, Any]:
    """建议可否写回的冲突判定（工单 04 第 6 条）。

    绑定：创建时简历版本 + 结构版本 + 目标条目。条目被编辑/删除/重解析/回退、
    结构版本不匹配、版本不匹配或结构过期都会阻止写入并给出下一步提示。
    """
    if selected is None:
        return {"blocked": True, "reason": "当前没有已保存的简历版本，请先录入简历。"}
    if record.resume_id != selected.id:
        return {"blocked": True, "reason": "该建议属于其他简历版本，请切换到对应版本后再处理。"}
    if selected.parsed_from_raw_revision != selected.raw_revision:
        return {"blocked": True, "reason": "原始简历文本已修改，过期结构化内容不可接受建议，请先重新解析。"}
    allowed = {record.structure_revision}
    if record.applied_structure_revision is not None:
        allowed.add(record.applied_structure_revision)
    if selected.structure_revision not in allowed:
        return {
            "blocked": True,
            "reason": "简历结构已变化（条目可能已被编辑、删除、重解析或回退），请刷新后重新处理或重新发起优化。",
        }
    try:
        parsed = json.loads(selected.parsed_json or "{}")
    except (TypeError, ValueError):
        parsed = {}
    section = next(
        (item for item in parsed.get("sections") or [] if item.get("type") == suggestion["section_type"]),
        None,
    )
    entries = (section or {}).get("entries") or []
    if int(suggestion["entry_index"]) >= len(entries):
        return {"blocked": True, "reason": "目标条目已被删除，建议不能覆盖新内容，请重新发起优化。"}
    return {"blocked": False, "reason": None}


def optimization_record_title(record: OptimizationRecordRow) -> str:
    """记录标题（与结果列表一致的自动生成标题）。"""
    try:
        snapshot = json.loads(record.input_snapshot)
    except (TypeError, ValueError):
        snapshot = {}
    if record.operation_type == "entry_optimization":
        section_type = str(snapshot.get("section_type") or "")
        title = LABELS.get(section_type, section_type)
        return f"单条经历优化 · {title} · 条目 {int(snapshot.get('entry_index') or 0) + 1}"
    if record.operation_type == "targeted_optimization":
        try:
            target_snapshot = json.loads(record.target_snapshot or "{}")
        except (TypeError, ValueError):
            target_snapshot = {}
        position_name = str(target_snapshot.get("position_name") or "").strip() or "岗位目标"
        return f"岗位定向优化 · {position_name}"
    return "全文润色 · 全部模块"


@app.get("/api/suggestions/pending")
async def list_pending_suggestions() -> dict[str, Any]:
    """当前选中简历版本的建议确认面：全部优化记录派生的建议及其处理状态与冲突。"""
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        rows: list[OptimizationRecordRow] = []
        if selected is not None:
            rows = list(
                (
                    await session.execute(
                        select(OptimizationRecordRow)
                        .where(OptimizationRecordRow.resume_id == selected.id)
                        .order_by(OptimizationRecordRow.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
        section_order: dict[str, int] = {}
        if selected is not None and selected.parsed_json:
            try:
                for position, section in enumerate(json.loads(selected.parsed_json).get("sections") or []):
                    section_order[str(section.get("type"))] = position
            except (TypeError, ValueError):
                section_order = {}
        suggestions: list[dict[str, Any]] = []
        counts = {"pending": 0, "accepted": 0, "rejected": 0, "edited": 0}
        for record in rows:
            states = record_suggestion_states(record)
            for item in derive_record_suggestions(record):
                state_entry = states.get(item["id"]) or {}
                state = str(state_entry.get("state") or "pending")
                if state not in counts:
                    state = "pending"
                counts[state] += 1
                suggestion = {
                    "id": item["id"],
                    "record_id": record.id,
                    "record_type": record.operation_type,
                    "record_title": optimization_record_title(record),
                    "record_created_at": record.created_at,
                    "resume_id": record.resume_id,
                    "structure_revision": record.structure_revision,
                    "section_type": item["section_type"],
                    "section_title": item["section_title"],
                    "entry_index": item["entry_index"],
                    "original_text": item["original_text"],
                    "proposed_text": item["proposed_text"],
                    "state": state,
                    "decided_at": state_entry.get("decided_at"),
                    "conflict": suggestion_conflict(record, item, selected),
                }
                suggestions.append(suggestion)
        suggestions.sort(
            key=lambda item: (
                section_order.get(item["section_type"], len(section_order)),
                item["entry_index"],
                item["record_created_at"],
            )
        )
        return {
            "version": serialize_version(selected) if selected is not None else None,
            "suggestions": suggestions,
            "counts": counts,
        }


class SuggestionActionInput(BaseModel):
    record_id: str
    suggestion_id: str
    action: Literal["accept", "reject", "edit"]
    # accept 不带 text → 采用建议文本；edit 必须带 text；合并时各条目携带同一最终文本
    text: str | None = Field(default=None, max_length=50_000)


class SuggestionApplyInput(BaseModel):
    actions: list[SuggestionActionInput] = Field(min_length=1)


def summarize_suggestion_write(units: list[tuple[str, int]], merged: bool) -> str:
    parts = [
        f"〈{LABELS.get(section_type, section_type)}〉条目 {entry_index + 1}" for section_type, entry_index in units
    ]
    verb = "合并并接受 AI 建议" if merged else "接受 AI 建议"
    return f"{verb}：" + "、".join(parts)


@app.post("/api/suggestions/apply")
async def apply_suggestion_actions(payload: SuggestionApplyInput) -> dict[str, Any]:
    """逐条接受/拒绝/编辑、同条目合并与批量确认的统一写入口（工单 04）。

    - 只有 accept / edit 产生结构写入；写入目标仅限已识别的模块/条目，
      未识别内容不参与写回；一次调用内的全部写入合并为一次结构保存，
      恰好调用一次 record_edit_history（一次批量写入只生成一条修改历史）；
    - reject 只翻转记录上独立保存的处理状态，不写简历、不留历史；
    - 冲突（版本不匹配、结构变化、条目被编辑/删除、结构过期）整体阻止本次
      调用并返回下一步提示，已保存的处理状态保持不变。
    """
    async with SessionFactory() as session:
        selected = await require_selected_version(session)

        records: dict[str, OptimizationRecordRow] = {}
        for action in payload.actions:
            if action.record_id in records:
                continue
            record = await session.get(OptimizationRecordRow, action.record_id)
            if record is None:
                raise HTTPException(status_code=404, detail="优化记录不存在。")
            records[action.record_id] = record

        # 每条动作解析到具体建议，校验状态与（写入动作的）冲突
        resolved: list[tuple[SuggestionActionInput, OptimizationRecordRow, dict[str, Any]]] = []
        seen_keys: set[tuple[str, str]] = set()
        for action in payload.actions:
            key = (action.record_id, action.suggestion_id)
            if key in seen_keys:
                raise HTTPException(status_code=422, detail="同一条建议在一次操作中重复出现。")
            seen_keys.add(key)
            record = records[action.record_id]
            suggestion = next(
                (item for item in derive_record_suggestions(record) if item["id"] == action.suggestion_id),
                None,
            )
            if suggestion is None:
                raise HTTPException(status_code=404, detail="建议不存在。")
            state = str((record_suggestion_states(record).get(action.suggestion_id) or {}).get("state") or "pending")
            if state != "pending":
                raise HTTPException(status_code=409, detail="该建议已处理，请刷新后查看最新状态。")
            if action.action in {"accept", "edit"}:
                conflict = suggestion_conflict(record, suggestion, selected)
                if conflict["blocked"]:
                    raise HTTPException(status_code=409, detail=conflict["reason"])
                if action.action == "edit" and not (action.text or "").strip():
                    raise HTTPException(status_code=422, detail="编辑后的确认内容不能为空。")
            resolved.append((action, record, suggestion))

        # 写入动作按结构化单元（模块+条目）分组：同条目多条建议 = 合并为一次最终编辑；
        # reject 动作只翻状态，不进入写入分组
        write_groups: dict[
            tuple[str, int], list[tuple[SuggestionActionInput, OptimizationRecordRow, dict[str, Any]]]
        ] = {}
        for item in resolved:
            action, _record, suggestion = item
            if action.action == "reject":
                continue
            unit = (suggestion["section_type"], int(suggestion["entry_index"]))
            write_groups.setdefault(unit, []).append(item)

        final_texts: dict[tuple[str, int], str] = {}
        merged_units: set[tuple[str, int]] = set()
        for unit, items in write_groups.items():
            texts = [
                action.text if action.text is not None else suggestion["proposed_text"]
                for action, _record, suggestion in items
            ]
            if len(items) > 1:
                merged_units.add(unit)
                if any(text != texts[0] for text in texts[1:]):
                    raise HTTPException(
                        status_code=422,
                        detail="同一条目存在多条不同建议，请先合并为一次最终编辑后再确认。",
                    )
            final_texts[unit] = texts[0]

        # 正在写入的条目上不得遗留未包含在本次操作中的待处理建议（避免写入后被搁置）
        if write_groups:
            pending_on_units: set[tuple[str, int]] = set()
            for record in (
                await session.execute(
                    select(OptimizationRecordRow).where(OptimizationRecordRow.resume_id == selected.id)
                )
            ).scalars():
                states = record_suggestion_states(record)
                for item in derive_record_suggestions(record):
                    if str((states.get(item["id"]) or {}).get("state") or "pending") != "pending":
                        continue
                    unit = (item["section_type"], int(item["entry_index"]))
                    if unit in write_groups and (record.id, item["id"]) not in seen_keys:
                        pending_on_units.add(unit)
            if pending_on_units:
                raise HTTPException(
                    status_code=409,
                    detail="目标条目还有其他待处理建议，请先合并为一次最终编辑或拒绝后再写入。",
                )

        now = datetime.now(timezone.utc).isoformat()
        new_states: dict[str, dict[str, Any]] = {}
        for action, record, suggestion in resolved:
            states = record_suggestion_states(record)
            if action.action == "reject":
                state = "rejected"
                state_entry: dict[str, Any] = {"state": state, "decided_at": now}
            else:
                effective = action.text if action.text is not None else suggestion["proposed_text"]
                state = "accepted" if effective == suggestion["proposed_text"] else "edited"
                # 工单 13：接受/编辑落库最终写入文本，供完整优化报告的「实际写入修改」引用
                state_entry = {"state": state, "decided_at": now, "final_text": effective}
            states[suggestion["id"]] = state_entry
            record.suggestion_states = json.dumps(states, ensure_ascii=False)
            new_states.setdefault(record.id, {})[suggestion["id"]] = state

        wrote = bool(write_groups)
        if wrote:
            parsed = json.loads(selected.parsed_json or "{}")
            sections = parsed.get("sections") or []
            for (section_type, entry_index), final_text in final_texts.items():
                section = next((item for item in sections if item.get("type") == section_type), None)
                entries = (section or {}).get("entries") or []
                if section is None or entry_index >= len(entries):
                    raise HTTPException(
                        status_code=409, detail="目标条目已被删除，建议不能覆盖新内容，请重新发起优化。"
                    )
                entries[entry_index] = final_text
                section["entries"] = entries
            parsed["sections"] = sections
            selected.parsed_json = json.dumps(parsed, ensure_ascii=False)
            selected.structure_revision += 1
            touch_version(selected)
            units = sorted(write_groups.keys())
            await record_edit_history(
                session,
                selected,
                summary=summarize_suggestion_write(units, merged=bool(merged_units)),
                state=structured_state(parsed),
            )
            contributing_ids = {record.id for items in write_groups.values() for _action, record, _suggestion in items}
            for record_id in contributing_ids:
                records[record_id].applied_structure_revision = selected.structure_revision

        await session.commit()
        response: dict[str, Any] = {"wrote": wrote, "states": new_states, "history_added": 1 if wrote else 0}
        if wrote:
            await session.refresh(selected)
            response["resume"] = serialize(selected)
        return response


# ---------------------------------------------------------------------------
# 工单 11：检测简历文本的 ATS 适配度（本地规则、检测记录、整改写回、PDF 导出）
# ---------------------------------------------------------------------------
# 检测完全在本地执行：只读当前结构化简历与未识别内容，不调用模型、不外发、
# 不创建生成任务；只在用户主动发起 POST /api/ats/checks 时产生检测记录。
# 整改写回镜像工单 04 的事务模式：逐条接受/拒绝/编辑、冲突整体阻止、
# 一次批量写入恰好调用一次 record_edit_history。


def record_remediation_states(record: AtsRecordRow) -> dict[str, dict[str, Any]]:
    """读取 ATS 记录上独立保存的整改处理状态（坏数据按空处理）。"""
    if not record.remediation_states:
        return {}
    try:
        parsed = json.loads(record.remediation_states)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def ats_remediation_conflict(
    record: AtsRecordRow, remediation: dict[str, Any], selected: ResumeVersionRow | None
) -> dict[str, Any]:
    """整改建议可否写回的冲突判定（镜像工单 04 的 suggestion_conflict）。

    绑定：创建时简历版本 + 结构版本 + 目标单元。条目/章节被编辑、删除、
    重解析或回退、版本不匹配或结构过期都会阻止写入并给出下一步提示。
    """
    if selected is None:
        return {"blocked": True, "reason": "当前没有已保存的简历版本，请先录入简历。"}
    if record.resume_id != selected.id:
        return {"blocked": True, "reason": "该整改建议属于其他简历版本，请切换到对应版本后再处理。"}
    if selected.parsed_from_raw_revision != selected.raw_revision:
        return {"blocked": True, "reason": "原始简历文本已修改，过期结构化内容不可接受整改建议，请先重新解析。"}
    allowed = {record.structure_revision}
    if record.applied_structure_revision is not None:
        allowed.add(record.applied_structure_revision)
    if selected.structure_revision not in allowed:
        return {
            "blocked": True,
            "reason": "简历结构已变化（内容可能已被编辑、重解析或回退），请刷新后重新检测或重新处理。",
        }
    target = remediation.get("target") or {}
    try:
        parsed = json.loads(selected.parsed_json or "{}")
    except (TypeError, ValueError):
        parsed = {}
    section = next(
        (item for item in parsed.get("sections") or [] if item.get("type") == target.get("section_type")),
        None,
    )
    if section is None:
        return {"blocked": True, "reason": "目标章节已被删除，整改建议不能覆盖新内容，请重新发起检测。"}
    if target.get("field") == "title":
        return {"blocked": False, "reason": None}
    entries = section.get("entries") or []
    entry_index = target.get("entry_index")
    if entry_index is None or int(entry_index) >= len(entries):
        return {"blocked": True, "reason": "目标条目已被删除，整改建议不能覆盖新内容，请重新发起检测。"}
    return {"blocked": False, "reason": None}


def ats_unit_key(remediation: dict[str, Any]) -> tuple[str, str, int | None]:
    """整改写回单元：(章节类型, 字段, 条目序号)；章节标题单元的序号为 None。"""
    target = remediation.get("target") or {}
    field = str(target.get("field") or "entry")
    entry_index = target.get("entry_index")
    return (
        str(target.get("section_type") or ""),
        field,
        int(entry_index) if entry_index is not None else None,
    )


async def retained_source_fingerprint(session: AsyncSession, resume_id: int) -> str | None:
    """当前保留源文件指纹（不加载文件内容）；没有保留文件时为 None。"""
    result = await session.execute(
        select(
            ResumeSourceFileRow.filename,
            ResumeSourceFileRow.size,
            ResumeSourceFileRow.created_at,
        ).where(ResumeSourceFileRow.resume_id == resume_id)
    )
    row = result.first()
    if row is None:
        return None
    return f"{row.filename}:{row.size}:{row.created_at}"


async def retained_source_row(session: AsyncSession, resume_id: int) -> ResumeSourceFileRow | None:
    result = await session.execute(select(ResumeSourceFileRow).where(ResumeSourceFileRow.resume_id == resume_id))
    return result.scalar_one_or_none()


def serialize_ats_record(
    row: AtsRecordRow,
    *,
    resume_name: str | None,
    version: ResumeVersionRow | None,
    selected: ResumeVersionRow | None,
    current_source_fingerprint: str | None = None,
) -> dict[str, Any]:
    """序列化 ATS 检测记录：分析快照原样保留，内容/源文件变化只在读取时标记旧内容。"""
    analysis = json.loads(row.analysis_json)
    states = record_remediation_states(row)
    input_stale = (
        version is None
        or version.raw_revision != row.raw_revision
        or version.structure_revision != row.structure_revision
    )
    # 工单 12：所用保留源文件被修改、替换或删除 → 记录保留并标记基于旧内容
    source_stale = row.source_kind == "retained" and current_source_fingerprint != row.source_fingerprint
    remediations = []
    for item in analysis.get("remediations") or []:
        state_entry = states.get(item.get("id")) or {}
        state = str(state_entry.get("state") or "pending")
        if state not in {"pending", "accepted", "rejected", "edited"}:
            state = "pending"
        remediations.append(
            {
                **item,
                "state": state,
                "decided_at": state_entry.get("decided_at"),
                "conflict": ats_remediation_conflict(row, item, selected),
            }
        )
    return {
        "id": row.id,
        "type": "ats_check",
        "created_at": row.created_at,
        "resume_id": row.resume_id,
        "resume_name": resume_name,
        "raw_revision": row.raw_revision,
        "structure_revision": row.structure_revision,
        "source": analysis.get("source"),
        "source_kind": row.source_kind,
        "source_name": row.source_name,
        "analysis": analysis,
        "input_snapshot": json.loads(row.input_snapshot),
        "remediation_states": states,
        "remediations": remediations,
        "input_stale": input_stale,
        "source_stale": source_stale,
    }


class AtsCheckInput(BaseModel):
    """ATS 检测发起参数：版式来源三选一（工单 12）。

    auto（默认）= 该版本保留源文件，没有则回退纯文本；retained = 强制使用
    保留源文件（没有则 409）；text_only = 强制纯文本（工单 11 行为）。
    """

    source: Literal["auto", "retained", "text_only"] = "auto"


async def _ats_check_snapshot(session: AsyncSession) -> tuple[ResumeVersionRow, dict[str, Any]]:
    """检测前置：需要已保存、已解析且不过期的结构化简历；返回快照。"""
    selected = await require_selected_version(session)
    if selected.parse_status != "parsed" or selected.parsed_from_raw_revision != selected.raw_revision:
        raise HTTPException(
            status_code=409,
            detail="尚未完成简历解析或原始简历文本已修改（结构过期），请先重新解析再进行 ATS 检测。",
        )
    try:
        parsed = json.loads(selected.parsed_json or "{}")
    except (TypeError, ValueError):
        parsed = {}
    snapshot = {
        "sections": parsed.get("sections") or [],
        "unrecognizedSegments": parsed.get("unrecognizedSegments") or [],
    }
    return selected, snapshot


async def _persist_ats_check(
    session: AsyncSession,
    selected: ResumeVersionRow,
    snapshot: dict[str, Any],
    analysis: dict[str, Any],
    *,
    source_kind: str,
    source_name: str | None,
    source_fingerprint: str | None,
) -> AtsRecordRow:
    row = AtsRecordRow(
        id=uuid.uuid4().hex,
        resume_id=selected.id,
        raw_revision=selected.raw_revision,
        structure_revision=selected.structure_revision,
        input_snapshot=json.dumps(snapshot, ensure_ascii=False),
        analysis_json=json.dumps(analysis, ensure_ascii=False),
        source_kind=source_kind,
        source_name=source_name,
        source_fingerprint=source_fingerprint,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


@app.post("/api/ats/checks")
async def create_ats_check(payload: AtsCheckInput | None = None) -> dict[str, Any]:
    """用户主动发起一次本地 ATS 检测（不调用模型、不外发、不建任务）。

    版式来源默认用该版本保留的导入源文件；没有保留文件时回退纯文本（字体与
    布局、图片/表格/文本框等版式项标为无法检测）。显式 source 可强制选择。
    每次主动调用创建一条独立记录。
    """
    requested = payload.source if payload is not None else "auto"
    async with SessionFactory() as session:
        selected, snapshot = await _ats_check_snapshot(session)
        source_row = await retained_source_row(session, selected.id)
        if requested == "retained" and source_row is None:
            raise HTTPException(
                status_code=409,
                detail="该版本未保留导入源文件，请改用本次临时文件或纯文本来源。",
            )
        if source_row is not None and requested in {"auto", "retained"}:
            analysis = analyze_with_layout(snapshot, source_row.filename, source_row.content, kind="retained")
            row = await _persist_ats_check(
                session,
                selected,
                snapshot,
                analysis,
                source_kind="retained",
                source_name=source_row.filename,
                source_fingerprint=f"{source_row.filename}:{source_row.size}:{source_row.created_at}",
            )
        else:
            analysis = analyze_text_ats(snapshot)
            row = await _persist_ats_check(
                session,
                selected,
                snapshot,
                analysis,
                source_kind="text_only",
                source_name=None,
                source_fingerprint=None,
            )
        fingerprint = await retained_source_fingerprint(session, row.resume_id)
        return {
            "record": serialize_ats_record(
                row,
                resume_name=selected.name,
                version=selected,
                selected=selected,
                current_source_fingerprint=fingerprint,
            )
        }


@app.post("/api/ats/checks/temp-file")
async def create_ats_check_temp(file: UploadFile = File(...)) -> dict[str, Any]:
    """用户为本次检测临时选择 PDF/`.docx`：仅本次读取、不持久化（工单 12）。

    文件只读入内存做版式解析，不落库、不落临时文件；提取文本与当前版本原文
    比对，可能不一致时附非阻断核对提示。
    """
    data = bytearray()
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > MAX_IMPORT_BYTES:
            raise HTTPException(
                status_code=422,
                detail=f"文件超过 {MAX_IMPORT_BYTES // (1024 * 1024)} MB 大小限制，请压缩或拆分后再检测。",
            )
    raw = bytes(data)
    filename = (file.filename or "").strip()
    if not filename:
        raise HTTPException(status_code=422, detail="请选择要检测的 PDF 或 .docx 文件。")
    async with SessionFactory() as session:
        selected, snapshot = await _ats_check_snapshot(session)
        try:
            file_text: str | None = extract_resume_text(filename, raw)
        except ImportFileError:
            file_text = None
        hint = source_mismatch_hint(file_text, selected.raw_text)
        try:
            analysis = analyze_with_layout(snapshot, filename, raw, kind="temp", mismatch_hint=hint)
        except ImportFileError as error:
            raise HTTPException(status_code=422, detail=error.message) from error
        row = await _persist_ats_check(
            session,
            selected,
            snapshot,
            analysis,
            source_kind="temp",
            source_name=filename,
            source_fingerprint=None,
        )
        fingerprint = await retained_source_fingerprint(session, row.resume_id)
        return {
            "record": serialize_ats_record(
                row,
                resume_name=selected.name,
                version=selected,
                selected=selected,
                current_source_fingerprint=fingerprint,
            )
        }


@app.get("/api/ats/records")
async def list_ats_records() -> dict[str, Any]:
    """当前选中简历版本的 ATS 检测记录，按创建时间倒序；读取时标记旧内容。"""
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            return {"records": [], "resume_id": None, "resume_name": None}
        rows = (
            (
                await session.execute(
                    select(AtsRecordRow)
                    .where(AtsRecordRow.resume_id == selected.id)
                    .order_by(AtsRecordRow.created_at.desc(), AtsRecordRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        fingerprint = await retained_source_fingerprint(session, selected.id)
        records = [
            serialize_ats_record(
                row,
                resume_name=selected.name,
                version=selected,
                selected=selected,
                current_source_fingerprint=fingerprint,
            )
            for row in rows
        ]
        return {"records": records, "resume_id": selected.id, "resume_name": selected.name}


@app.get("/api/ats/records/{record_id}")
async def get_ats_record(record_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await session.get(AtsRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="ATS 检测记录不存在。")
        version = await session.get(ResumeVersionRow, row.resume_id)
        selected = await selected_version_row(session)
        fingerprint = await retained_source_fingerprint(session, row.resume_id)
        return {
            "record": serialize_ats_record(
                row,
                resume_name=version.name if version else None,
                version=version,
                selected=selected,
                current_source_fingerprint=fingerprint,
            )
        }


@app.delete("/api/ats/records/{record_id}")
async def delete_ats_record(record_id: str) -> dict[str, bool]:
    """单条 ATS 检测记录删除：立即移除且不可恢复（先由前端确认）。"""
    async with SessionFactory() as session:
        row = await session.get(AtsRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="ATS 检测记录不存在。")
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


class AtsSuggestionActionInput(BaseModel):
    record_id: str
    suggestion_id: str
    action: Literal["accept", "reject", "edit"]
    # accept 不带 text → 采用建议文本；edit 必须带 text
    text: str | None = Field(default=None, max_length=50_000)


class AtsSuggestionApplyInput(BaseModel):
    actions: list[AtsSuggestionActionInput] = Field(min_length=1)


def summarize_ats_write(units: list[tuple[str, str, int | None]]) -> str:
    parts: list[str] = []
    for section_type, field, entry_index in units:
        label = LABELS.get(section_type, section_type)
        if field == "title":
            parts.append(f"〈{label}〉章节标题")
        else:
            parts.append(f"〈{label}〉条目 {int(entry_index or 0) + 1}")
    return "接受 ATS 文本整改：" + "、".join(parts)


@app.post("/api/ats/suggestions/apply")
async def apply_ats_remediations(payload: AtsSuggestionApplyInput) -> dict[str, Any]:
    """ATS 文本整改逐条接受/拒绝/编辑的统一写入口（镜像工单 04 的事务模式）。

    - 只有 accept / edit 产生结构写入；写入目标仅限已识别的章节标题与条目，
      未识别内容与版式问题（图片/表格/字体）不参与写回；一次调用内的全部
      写入合并为一次结构保存，恰好调用一次 record_edit_history（一次批量
      写入只生成一条修改历史）；
    - reject 只翻转记录上独立保存的处理状态，不写简历、不留历史；
    - 冲突（版本不匹配、结构变化、目标被删、结构过期）整体阻止本次调用并
      返回下一步提示，已保存的处理状态保持不变；
    - 目标单元上遗留的其他待处理建议（本流程或其他优化建议）先要求合并或
      拒绝，避免写入后被搁置。
    """
    async with SessionFactory() as session:
        selected = await require_selected_version(session)

        records: dict[str, AtsRecordRow] = {}
        for action in payload.actions:
            if action.record_id in records:
                continue
            record = await session.get(AtsRecordRow, action.record_id)
            if record is None:
                raise HTTPException(status_code=404, detail="ATS 检测记录不存在。")
            records[action.record_id] = record

        # 每条动作解析到具体整改建议，校验状态与（写入动作的）冲突
        resolved: list[tuple[AtsSuggestionActionInput, AtsRecordRow, dict[str, Any]]] = []
        seen_keys: set[tuple[str, str]] = set()
        for action in payload.actions:
            key = (action.record_id, action.suggestion_id)
            if key in seen_keys:
                raise HTTPException(status_code=422, detail="同一条建议在一次操作中重复出现。")
            seen_keys.add(key)
            record = records[action.record_id]
            try:
                analysis = json.loads(record.analysis_json)
            except (TypeError, ValueError):
                analysis = {}
            remediation = next(
                (item for item in analysis.get("remediations") or [] if item.get("id") == action.suggestion_id),
                None,
            )
            if remediation is None:
                raise HTTPException(status_code=404, detail="整改建议不存在。")
            state = str((record_remediation_states(record).get(action.suggestion_id) or {}).get("state") or "pending")
            if state != "pending":
                raise HTTPException(status_code=409, detail="该建议已处理，请刷新后查看最新状态。")
            if action.action in {"accept", "edit"}:
                conflict = ats_remediation_conflict(record, remediation, selected)
                if conflict["blocked"]:
                    raise HTTPException(status_code=409, detail=conflict["reason"])
                if action.action == "edit" and not (action.text or "").strip():
                    raise HTTPException(status_code=422, detail="编辑后的确认内容不能为空。")
            resolved.append((action, record, remediation))

        # 写入动作按结构化单元分组：同单元多条建议 = 合并为一次最终编辑；
        # reject 动作只翻状态，不进入写入分组（单元顺序 = 请求中首次出现顺序）
        write_groups: dict[
            tuple[str, str, int | None], list[tuple[AtsSuggestionActionInput, AtsRecordRow, dict[str, Any]]]
        ] = {}
        for action, record, remediation in resolved:
            if action.action == "reject":
                continue
            write_groups.setdefault(ats_unit_key(remediation), []).append((action, record, remediation))

        final_texts: dict[tuple[str, str, int | None], str] = {}
        for unit, items in write_groups.items():
            texts = [
                action.text if action.text is not None else remediation["proposed_text"]
                for action, _record, remediation in items
            ]
            if len(items) > 1 and any(text != texts[0] for text in texts[1:]):
                raise HTTPException(
                    status_code=422,
                    detail="同一单元存在多条不同整改建议，请先合并为一次最终编辑后再确认。",
                )
            final_texts[unit] = texts[0]

        # 正在写入的单元上不得遗留未包含在本次操作中的待处理建议
        if write_groups:
            pending_units: set[tuple[str, str, int | None]] = set()
            ats_rows = (
                await session.execute(select(AtsRecordRow).where(AtsRecordRow.resume_id == selected.id))
            ).scalars()
            for other in ats_rows:
                other_states = record_remediation_states(other)
                try:
                    other_analysis = json.loads(other.analysis_json)
                except (TypeError, ValueError):
                    other_analysis = {}
                for item in other_analysis.get("remediations") or []:
                    if str((other_states.get(item.get("id")) or {}).get("state") or "pending") != "pending":
                        continue
                    unit = ats_unit_key(item)
                    if unit in write_groups and (other.id, item.get("id")) not in seen_keys:
                        pending_units.add(unit)
            # 工单 04 的优化建议同样占用条目单元，先要求处理避免写入后被搁置
            optimization_rows = (
                await session.execute(
                    select(OptimizationRecordRow).where(OptimizationRecordRow.resume_id == selected.id)
                )
            ).scalars()
            for other in optimization_rows:
                other_states = record_suggestion_states(other)
                for item in derive_record_suggestions(other):
                    if str((other_states.get(item["id"]) or {}).get("state") or "pending") != "pending":
                        continue
                    unit = (str(item["section_type"]), "entry", int(item["entry_index"]))
                    if unit in write_groups and (other.id, item["id"]) not in seen_keys:
                        pending_units.add(unit)
            if pending_units:
                raise HTTPException(
                    status_code=409,
                    detail="目标单元还有其他待处理建议，请先合并为一次最终编辑或拒绝后再写入。",
                )

        now = datetime.now(timezone.utc).isoformat()
        new_states: dict[str, dict[str, Any]] = {}
        for action, record, remediation in resolved:
            states = record_remediation_states(record)
            if action.action == "reject":
                state = "rejected"
            else:
                effective = action.text if action.text is not None else remediation["proposed_text"]
                state = "accepted" if effective == remediation["proposed_text"] else "edited"
            states[remediation["id"]] = {"state": state, "decided_at": now}
            record.remediation_states = json.dumps(states, ensure_ascii=False)
            new_states.setdefault(record.id, {})[remediation["id"]] = state

        wrote = bool(write_groups)
        if wrote:
            parsed = json.loads(selected.parsed_json or "{}")
            sections = parsed.get("sections") or []
            for (section_type, field, entry_index), final_text in final_texts.items():
                section = next((item for item in sections if item.get("type") == section_type), None)
                if section is None:
                    raise HTTPException(
                        status_code=409,
                        detail="目标章节已被删除，整改建议不能覆盖新内容，请重新发起检测。",
                    )
                if field == "title":
                    section["title"] = final_text
                    continue
                entries = section.get("entries") or []
                if entry_index is None or entry_index >= len(entries):
                    raise HTTPException(
                        status_code=409,
                        detail="目标条目已被删除，整改建议不能覆盖新内容，请重新发起检测。",
                    )
                entries[entry_index] = final_text
                section["entries"] = entries
            parsed["sections"] = sections
            selected.parsed_json = json.dumps(parsed, ensure_ascii=False)
            selected.structure_revision += 1
            touch_version(selected)
            units = list(final_texts.keys())
            await record_edit_history(
                session,
                selected,
                summary=summarize_ats_write(units),
                state=structured_state(parsed),
            )
            contributing_ids = {record.id for items in write_groups.values() for _action, record, _remediation in items}
            for record_id in contributing_ids:
                records[record_id].applied_structure_revision = selected.structure_revision

        await session.commit()
        response: dict[str, Any] = {
            "wrote": wrote,
            "states": new_states,
            "history_added": 1 if wrote else 0,
        }
        if wrote:
            await session.refresh(selected)
            response["resume"] = serialize(selected)
        return response


class AtsRecordExportPayload(BaseModel):
    """ATS 记录导出请求：单条记录单独导出 PDF（不进入完整优化报告）。"""

    record_id: str
    format: Literal["pdf"] = "pdf"


@app.post("/api/exports/ats-record")
async def export_ats_record(payload: AtsRecordExportPayload) -> Response:
    """单条 ATS 检测记录 → PDF（复用工单 06 的单栏标准模板生成器）。"""
    async with SessionFactory() as session:
        row = await session.get(AtsRecordRow, payload.record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="ATS 检测记录不存在。")
        version = await session.get(ResumeVersionRow, row.resume_id)
        try:
            analysis = json.loads(row.analysis_json)
        except (TypeError, ValueError):
            analysis = {}
        stale = (
            version is None
            or version.raw_revision != row.raw_revision
            or version.structure_revision != row.structure_revision
        )
        fingerprint = await retained_source_fingerprint(session, row.resume_id)
        stale = stale or (row.source_kind == "retained" and fingerprint != row.source_fingerprint)
        blocks = ats_document_blocks(
            version_name=version.name if version else "（已删除的简历版本）",
            analysis=analysis,
            created_at=row.created_at,
            stale=stale,
            remediations=analysis.get("remediations") or [],
            states=record_remediation_states(row),
        )
    data = build_document(payload.format, blocks)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="offresume-ats-check.pdf"'},
    )


class OptimizationReportExportPayload(BaseModel):
    """完整优化报告导出请求（工单 13）：绑定一条全文优化记录，诊断可选。"""

    record_id: str
    diagnosis_record_id: str | None = None
    format: Literal["pdf"] = "pdf"


@app.post("/api/exports/optimization-report")
async def export_optimization_report(payload: OptimizationReportExportPayload) -> Response:
    """全文优化记录 → 完整优化报告 PDF（复用工单 06 的单栏标准模板生成器）。

    - 只绑定用户选定的一条全文优化记录；单条经历优化记录拒绝作为报告来源；
    - 诊断记录可选且必须属于同一简历版本；没有诊断/没有已写入修改时仍导出并说明；
    - 来源只写标识（操作范围/时间/输入版本/目标岗位），不附完整模型输入快照；
      不包含 ATS、匹配、其他优化记录或岗位目标列表（仅从选定记录取数）。
    """
    async with SessionFactory() as session:
        row = await session.get(OptimizationRecordRow, payload.record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="优化记录不存在。")
        if row.operation_type == "entry_optimization":
            raise HTTPException(
                status_code=409,
                detail="单条经历优化记录不能作为完整报告来源，请选择完整全文优化记录。",
            )
        version = await session.get(ResumeVersionRow, row.resume_id) if row.resume_id is not None else None

        try:
            params = json.loads((await session.get(GenerationTaskRow, row.task_id)).operation_params or "{}")
        except (AttributeError, TypeError, ValueError):
            params = {}
        job_category = str(params.get("job_category") or "通用")
        strength = str(params.get("strength") or DEFAULT_OPTIMIZATION_STRENGTH)

        try:
            snapshot = json.loads(row.input_snapshot)
        except (TypeError, ValueError):
            snapshot = {}
        target_position = str(snapshot.get("target_position") or params.get("target_position") or "").strip() or None

        states = record_suggestion_states(row)
        suggestions: list[dict[str, Any]] = []
        for item in derive_record_suggestions(row):
            state_entry = states.get(item["id"]) or {}
            suggestions.append(
                {
                    "section_title": item["section_title"],
                    "entry_index": item["entry_index"],
                    "state": str(state_entry.get("state") or "pending"),
                    "proposed_text": item["proposed_text"],
                    "final_text": state_entry.get("final_text"),
                }
            )

        diagnosis: dict[str, Any] | None = None
        diagnosis_created_at: str | None = None
        if payload.diagnosis_record_id:
            diag = await session.get(DiagnosisRecordRow, payload.diagnosis_record_id)
            if diag is None:
                raise HTTPException(status_code=404, detail="诊断记录不存在。")
            if diag.resume_id != row.resume_id:
                raise HTTPException(status_code=409, detail="诊断记录不属于同一简历版本，请重新选择。")
            try:
                diagnosis = json.loads(diag.diagnosis_json)
            except (TypeError, ValueError):
                diagnosis = {}
            diagnosis_created_at = diag.created_at

        blocks = optimization_report_blocks(
            version_name=version.name if version else "（已删除的简历版本）",
            operation_title=optimization_record_title(row),
            scope="当前结构化简历全文",
            created_at=row.created_at,
            raw_revision=row.raw_revision,
            structure_revision=row.structure_revision,
            target_position=target_position,
            job_category=job_category,
            job_category_fallback="job_category" not in params,
            strength=strength,
            strength_fallback="strength" not in params,
            output_text=row.output_text or "",
            suggestions=suggestions,
            diagnosis=diagnosis,
            diagnosis_created_at=diagnosis_created_at,
        )
    data = build_document(payload.format, blocks)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="offresume-optimization-report.pdf"'},
    )


# ---------------------------------------------------------------------------
# 自定义模板（工单 10）
# ---------------------------------------------------------------------------


def _template_response(row: CustomTemplateRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "optimization_rules": json.loads(row.optimization_rules),
        "keyword_preferences": json.loads(row.keyword_preferences),
        "expression_style": row.expression_style,
        "format_version": row.format_version,
        "enabled": row.enabled,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _template_validation_gate(
    name: str,
    optimization_rules: list[str],
    keyword_preferences: list[str],
    expression_style: str,
    confirm_sensitive: bool,
) -> JSONResponse | None:
    """创建/编辑/导入共用的内容闸门：先校验（400 稳定错误码），再敏感扫描。

    疑似敏感内容未确认时返回 400 + warnings，不产生任何写入（US166）。
    """
    try:
        validate_template_definition(name, optimization_rules, keyword_preferences, expression_style)
    except TemplateRuleError as error:
        return JSONResponse(status_code=400, content={"error": error.code, "message": error.message})
    warnings = scan_sensitive_content(name, optimization_rules, keyword_preferences, expression_style)
    if warnings and not confirm_sensitive:
        return JSONResponse(
            status_code=400,
            content={
                "error": "sensitive_content_unconfirmed",
                "message": "模板内容包含疑似敏感信息，确认后才能保存。",
                "warnings": warnings,
            },
        )
    return None


@app.post("/api/templates")
async def create_template(payload: CustomTemplateInput) -> dict[str, Any]:
    gate = _template_validation_gate(
        payload.name,
        payload.optimization_rules,
        payload.keyword_preferences,
        payload.expression_style,
        payload.confirm_sensitive,
    )
    if gate is not None:
        return gate
    async with SessionFactory() as session:
        row = CustomTemplateRow(
            name=payload.name,
            optimization_rules=json.dumps(payload.optimization_rules, ensure_ascii=False),
            keyword_preferences=json.dumps(payload.keyword_preferences, ensure_ascii=False),
            expression_style=payload.expression_style,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return {"template": _template_response(row)}


@app.get("/api/templates")
async def list_templates() -> dict[str, Any]:
    async with SessionFactory() as session:
        rows = (await session.execute(select(CustomTemplateRow).order_by(CustomTemplateRow.id.desc()))).scalars().all()
        return {"templates": [_template_response(row) for row in rows]}


class CustomTemplateUpdateInput(BaseModel):
    """编辑请求：只提交要改的字段；缺省字段保持原值。"""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    optimization_rules: list[str] | None = None
    keyword_preferences: list[str] | None = None
    expression_style: str | None = None
    confirm_sensitive: bool = False


async def _get_template_row(session: AsyncSession, template_id: int) -> CustomTemplateRow:
    row = await session.get(CustomTemplateRow, template_id)
    if row is None:
        raise HTTPException(status_code=404, detail="模板不存在。")
    return row


@app.get("/api/templates/{template_id}")
async def get_template(template_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await _get_template_row(session, template_id)
        return {"template": _template_response(row)}


@app.put("/api/templates/{template_id}")
async def update_template(template_id: int, payload: CustomTemplateUpdateInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await _get_template_row(session, template_id)
        # 按“编辑后的最终内容”过闸门：校验与敏感扫描针对合并结果
        final_name = payload.name if payload.name is not None else row.name
        final_rules = (
            payload.optimization_rules if payload.optimization_rules is not None else json.loads(row.optimization_rules)
        )
        final_keywords = (
            payload.keyword_preferences
            if payload.keyword_preferences is not None
            else json.loads(row.keyword_preferences)
        )
        final_style = payload.expression_style if payload.expression_style is not None else row.expression_style
        gate = _template_validation_gate(
            final_name, final_rules, final_keywords, final_style, payload.confirm_sensitive
        )
        if gate is not None:
            return gate
        if payload.name is not None:
            row.name = payload.name
        if payload.optimization_rules is not None:
            row.optimization_rules = json.dumps(payload.optimization_rules, ensure_ascii=False)
        if payload.keyword_preferences is not None:
            row.keyword_preferences = json.dumps(payload.keyword_preferences, ensure_ascii=False)
        if payload.expression_style is not None:
            row.expression_style = payload.expression_style
        await session.commit()
        await session.refresh(row)
        return {"template": _template_response(row)}


@app.delete("/api/templates/{template_id}")
async def delete_template(template_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await _get_template_row(session, template_id)
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


async def _set_template_enabled(template_id: int, enabled: bool) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await _get_template_row(session, template_id)
        row.enabled = enabled
        await session.commit()
        await session.refresh(row)
        return {"template": _template_response(row)}


@app.post("/api/templates/{template_id}/enable")
async def enable_template(template_id: int) -> dict[str, Any]:
    return await _set_template_enabled(template_id, True)


@app.post("/api/templates/{template_id}/disable")
async def disable_template(template_id: int) -> dict[str, Any]:
    return await _set_template_enabled(template_id, False)


@app.post("/api/templates/import")
async def import_template(
    file: UploadFile = File(...),
    mode: str = Form(""),
    new_name: str | None = Form(None),
    confirm_sensitive: bool = Form(False),
    confirm_replace: bool = Form(False),
) -> dict[str, Any]:
    """导入本地模板文件：先校验再写入；成功默认未启用（US167/169）。

    同名处理（US168）：无 mode 时返回 409 冲突 + 字段级差异，不写库；
    save_as 用 new_name 另存（同样不得与已有模板同名）；replace 需
    confirm_replace 确认后原位替换。任一步失败都不改动已有模板。
    """
    if mode not in ("", "save_as", "replace"):
        return JSONResponse(status_code=400, content={"error": "invalid_mode", "message": "无效的导入模式。"})
    raw = await file.read()
    try:
        definition = parse_import_file(raw)
    except TemplateRuleError as error:
        return JSONResponse(status_code=400, content={"error": error.code, "message": error.message})
    gate = _template_validation_gate(
        definition["name"],
        definition["optimization_rules"],
        definition["keyword_preferences"],
        definition["expression_style"],
        confirm_sensitive,
    )
    if gate is not None:
        return gate
    async with SessionFactory() as session:
        rows = (await session.execute(select(CustomTemplateRow))).scalars().all()

        def find_by_name(target: str) -> CustomTemplateRow | None:
            return next((row for row in rows if row.name == target), None)

        def row_definition(row: CustomTemplateRow) -> dict[str, Any]:
            return {
                "name": row.name,
                "optimization_rules": json.loads(row.optimization_rules),
                "keyword_preferences": json.loads(row.keyword_preferences),
                "expression_style": row.expression_style,
                "format_version": row.format_version,
            }

        if mode == "":
            existing = find_by_name(definition["name"])
            if existing is not None:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": "template_name_conflict",
                        "message": f"已存在同名模板“{definition['name']}”，请选择另存为或确认替换。",
                        "existing_id": existing.id,
                        "diff": template_diff(row_definition(existing), definition),
                    },
                )
        elif mode == "save_as":
            if new_name is None or not new_name.strip():
                return JSONResponse(
                    status_code=400, content={"error": "new_name_required", "message": "另存为需要新的模板名称。"}
                )
            try:
                validate_template_definition(
                    new_name,
                    definition["optimization_rules"],
                    definition["keyword_preferences"],
                    definition["expression_style"],
                    definition["format_version"],
                )
            except TemplateRuleError as error:
                return JSONResponse(status_code=400, content={"error": error.code, "message": error.message})
            # 另存为的新名称也是内容的一部分：按新名称重跑敏感扫描
            renamed_gate = _template_validation_gate(
                new_name,
                definition["optimization_rules"],
                definition["keyword_preferences"],
                definition["expression_style"],
                confirm_sensitive,
            )
            if renamed_gate is not None:
                return renamed_gate
            existing = find_by_name(new_name)
            if existing is not None:
                renamed = {**definition, "name": new_name}
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": "template_name_conflict",
                        "message": f"已存在同名模板“{new_name}”，请换一个名称。",
                        "existing_id": existing.id,
                        "diff": template_diff(row_definition(existing), renamed),
                    },
                )
            definition = {**definition, "name": new_name}
        else:  # replace
            existing = find_by_name(definition["name"])
            if existing is None:
                return JSONResponse(
                    status_code=404,
                    content={"error": "template_not_found", "message": "没有同名模板可替换。"},
                )
            if not confirm_replace:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": "replace_confirmation_required",
                        "message": "替换同名模板需要确认；请先查看差异。",
                        "existing_id": existing.id,
                        "diff": template_diff(row_definition(existing), definition),
                    },
                )
            existing.optimization_rules = json.dumps(definition["optimization_rules"], ensure_ascii=False)
            existing.keyword_preferences = json.dumps(definition["keyword_preferences"], ensure_ascii=False)
            existing.expression_style = definition["expression_style"]
            existing.format_version = definition["format_version"]
            existing.enabled = False  # 导入默认未启用（US169）
            await session.commit()
            await session.refresh(existing)
            return {"template": _template_response(existing)}

        row = CustomTemplateRow(
            name=definition["name"],
            optimization_rules=json.dumps(definition["optimization_rules"], ensure_ascii=False),
            keyword_preferences=json.dumps(definition["keyword_preferences"], ensure_ascii=False),
            expression_style=definition["expression_style"],
            format_version=definition["format_version"],
            enabled=False,  # 导入默认未启用（US169）
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return {"template": _template_response(row)}


@app.get("/api/templates/{template_id}/export")
async def export_template(template_id: int) -> Response:
    """导出模板定义文件（US175）：只有名称、规则、关键词、风格与格式版本。

    不含 id、启用状态、任务历史、个人资料、模型地址或 API Key；预览与
    “外部文件可能被其他人读取”的提醒由界面在下载前完成（US176）。
    """
    async with SessionFactory() as session:
        row = await _get_template_row(session, template_id)
        definition = build_export_definition(
            row.name,
            json.loads(row.optimization_rules),
            json.loads(row.keyword_preferences),
            row.expression_style,
            row.format_version,
        )
    payload = json.dumps(definition, ensure_ascii=False, indent=2)
    return Response(
        content=payload.encode("utf-8"),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="offresume-template-{template_id}.json"',
            "X-OffResume-Export-Notice": "external-file",
        },
    )


def template_content_snapshot(row: CustomTemplateRow) -> dict[str, Any]:
    """模板内容快照原语（US170）：工单 11 在任务创建时调用并随任务保存。

    返回独立的纯数据副本（列表/字符串均新建），此后模板的编辑、同名替换
    或删除都不改变已取得的快照；不含启用状态等应用状态，只含可解释任务
    生成规则的内容。
    """
    return {
        "template_id": row.id,
        "template_name": row.name,
        "format_version": row.format_version,
        "optimization_rules": json.loads(row.optimization_rules),
        "keyword_preferences": json.loads(row.keyword_preferences),
        "expression_style": row.expression_style,
        "snapshot_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/templates/{template_id}/snapshot")
async def get_template_snapshot(template_id: int) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await _get_template_row(session, template_id)
        return {"snapshot": template_content_snapshot(row)}


# ---------------------------------------------------------------------------
# 本地风险与合规检测（工单 07）：用户主动发起，完全本地——不创建生成任务、
# 不调用模型、不外发；检测输入只含当前有效结构化简历与未识别内容。
# ---------------------------------------------------------------------------

RISK_FINDING_STATES = ("已核实", "计划修改", "忽略")


def record_finding_states(record: RiskRecordRow) -> dict[str, dict[str, Any]]:
    """读取风险记录上独立保存的用户处理状态（坏数据按空处理）。"""
    if not record.finding_states:
        return {}
    try:
        parsed = json.loads(record.finding_states)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def serialize_risk_record(
    row: RiskRecordRow,
    *,
    resume_name: str | None,
    version: ResumeVersionRow | None,
) -> dict[str, Any]:
    """序列化风险检测记录：结果快照原样保留，内容变化只在读取时标记旧内容。

    每条问题合并展示用户处理状态（state/note/decided_at）；状态只是用户的
    处理决定，不改写原始检测结果，也不代表系统确认问题真实性。
    """
    results = json.loads(row.results_json)
    states = record_finding_states(row)
    input_stale = (
        version is None
        or version.raw_revision != row.raw_revision
        or version.structure_revision != row.structure_revision
    )
    findings = []
    for item in results.get("findings") or []:
        entry = states.get(item.get("id")) or {}
        state = entry.get("state")
        if state not in RISK_FINDING_STATES:
            state = None
        findings.append(
            {
                **item,
                "state": state,
                "note": entry.get("note") if isinstance(entry.get("note"), str) else "",
                "decided_at": entry.get("decided_at") if state is not None else None,
            }
        )
    return {
        "id": row.id,
        "type": "risk_check",
        "created_at": row.created_at,
        "resume_id": row.resume_id,
        "resume_name": resume_name,
        "raw_revision": row.raw_revision,
        "structure_revision": row.structure_revision,
        "rule_version": row.rule_version,
        "results": {**results, "findings": findings},
        "input_snapshot": json.loads(row.input_snapshot),
        "finding_states": states,
        "input_stale": input_stale,
    }


async def _risk_check_snapshot(session: AsyncSession) -> tuple[ResumeVersionRow, dict[str, Any]]:
    """检测前置：需要已保存、已解析且不过期的结构化简历；返回快照。"""
    selected = await require_selected_version(session)
    if selected.parse_status != "parsed" or selected.parsed_from_raw_revision != selected.raw_revision:
        raise HTTPException(
            status_code=409,
            detail="尚未完成简历解析或原始简历文本已修改（结构过期），请先重新解析再进行风险检测。",
        )
    try:
        parsed = json.loads(selected.parsed_json or "{}")
    except (TypeError, ValueError):
        parsed = {}
    snapshot = {
        "sections": parsed.get("sections") or [],
        "unrecognizedSegments": parsed.get("unrecognizedSegments") or [],
    }
    return selected, snapshot


@app.post("/api/risk/checks")
async def create_risk_check() -> dict[str, Any]:
    """用户主动发起一次本地风险检测（不调用模型、不外发、不建任务）。

    每次主动调用创建一条独立记录，保存输入快照、规则版本与六类规则结果；
    规则升级不改写旧记录，重新检测即新记录。
    """
    async with SessionFactory() as session:
        selected, snapshot = await _risk_check_snapshot(session)
        results = analyze_risks(snapshot)
        row = RiskRecordRow(
            id=uuid.uuid4().hex,
            resume_id=selected.id,
            raw_revision=selected.raw_revision,
            structure_revision=selected.structure_revision,
            input_snapshot=json.dumps(snapshot, ensure_ascii=False),
            rule_version=str(results.get("rule_version") or ""),
            results_json=json.dumps(results, ensure_ascii=False),
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return {"record": serialize_risk_record(row, resume_name=selected.name, version=selected)}


@app.get("/api/risk/records")
async def list_risk_records() -> dict[str, Any]:
    """当前选中简历版本的风险检测记录，按创建时间倒序；读取时标记旧内容。"""
    async with SessionFactory() as session:
        selected = await selected_version_row(session)
        if selected is None:
            return {"records": [], "resume_id": None, "resume_name": None}
        rows = (
            (
                await session.execute(
                    select(RiskRecordRow)
                    .where(RiskRecordRow.resume_id == selected.id)
                    .order_by(RiskRecordRow.created_at.desc(), RiskRecordRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        records = [serialize_risk_record(row, resume_name=selected.name, version=selected) for row in rows]
        return {"records": records, "resume_id": selected.id, "resume_name": selected.name}


async def _load_risk_record(session: AsyncSession, record_id: str) -> tuple[RiskRecordRow, ResumeVersionRow | None]:
    row = await session.get(RiskRecordRow, record_id)
    if row is None:
        raise HTTPException(status_code=404, detail="风险检测记录不存在。")
    version = await session.get(ResumeVersionRow, row.resume_id)
    return row, version


@app.get("/api/risk/records/{record_id}")
async def get_risk_record(record_id: str) -> dict[str, Any]:
    """单条风险检测记录：规则版本、六类结果、处理状态与输入快照。"""
    async with SessionFactory() as session:
        row, version = await _load_risk_record(session, record_id)
        return {"record": serialize_risk_record(row, resume_name=version.name if version else None, version=version)}


class RiskFindingStateInput(BaseModel):
    """逐条处理状态：已核实 / 计划修改 / 忽略，可附备注；state 为 null 表示清除。"""

    state: Literal["已核实", "计划修改", "忽略"] | None = None
    note: str | None = Field(default=None, max_length=500)


@app.patch("/api/risk/records/{record_id}/findings/{finding_id}")
async def update_risk_finding_state(record_id: str, finding_id: str, payload: RiskFindingStateInput) -> dict[str, Any]:
    """设置单条问题的用户处理状态与备注（或清除）。

    状态是用户的处理决定，不是系统对问题真实性的确认；只改 finding_states，
    不改写 results_json 中的原始检测结果。
    """
    async with SessionFactory() as session:
        row, version = await _load_risk_record(session, record_id)
        try:
            results = json.loads(row.results_json)
        except (TypeError, ValueError):
            results = {}
        finding_ids = {item.get("id") for item in results.get("findings") or []}
        if finding_id not in finding_ids:
            raise HTTPException(status_code=404, detail="该问题不存在于本条检测记录。")
        states = record_finding_states(row)
        if payload.state is None:
            states.pop(finding_id, None)
        else:
            states[finding_id] = {
                "state": payload.state,
                "note": payload.note or "",
                "decided_at": datetime.now(timezone.utc).isoformat(),
            }
        row.finding_states = json.dumps(states, ensure_ascii=False) if states else None
        await session.commit()
        await session.refresh(row)
        return {"record": serialize_risk_record(row, resume_name=version.name if version else None, version=version)}


@app.delete("/api/risk/records/{record_id}")
async def delete_risk_record(record_id: str) -> dict[str, Any]:
    """单独删除一条风险检测记录及其输入快照（不可恢复）。"""
    async with SessionFactory() as session:
        row, _version = await _load_risk_record(session, record_id)
        await session.delete(row)
        await session.commit()
        return {"deleted": True}


# ---------------------------------------------------------------------------
# 面试准备（V2 工单 08）：基于选定简历/已核实档案/可选岗位目标的 AI 面试手册
# ---------------------------------------------------------------------------

# 问题类别（spec US89：简历经历追问、行为面试、岗位专业问题、通用问题）
INTERVIEW_QUESTION_CATEGORIES = ("resume_followup", "behavioral", "professional", "general")
INTERVIEW_CATEGORY_LABELS: dict[str, str] = {
    "resume_followup": "简历经历追问",
    "behavioral": "行为面试",
    "professional": "岗位专业问题",
    "general": "通用问题",
}
# 面试记录准备进度状态（spec US105：生成中/待整理/已准备；由用户管理）
INTERVIEW_RECORD_STATUSES = ("generating", "organizing", "ready")
INTERVIEW_STATUS_LABELS: dict[str, str] = {
    "generating": "生成中",
    "organizing": "待整理",
    "ready": "已准备",
}
# 题目版本来源：模型生成 vs 用户编辑（原始模型结果永不被用户编辑改写）
INTERVIEW_VERSION_SOURCES = ("model", "user_edit")


class InterviewInput(BaseModel):
    """面试准备任务输入（AC1/AC2）：选定简历版本、可选岗位目标、显式已核实档案条目、
    问题类别与数量上限、用户补充上下文、按次身份放行与未识别内容勾选、可选模板。"""

    resume_id: int | None = None
    raw_revision: int
    structure_revision: int = 1
    config_id: int
    job_target_id: int | None = None
    career_entry_ids: list[int] = Field(default_factory=list)
    include_unrecognized: bool = False
    allowed_identity_ids: list[int] = Field(default_factory=list)
    categories: list[str] = Field(min_length=1)
    question_count: int = Field(ge=1, le=50)
    supplementary_context: str = Field(default="", max_length=5_000)
    # 一次任务最多一个模板：标量字段结构上只接受一个；内容快照在创建时钉入参数
    template_id: int | None = None


class InterviewPreviewInput(InterviewInput):
    pass


class InterviewRequestContext(NamedTuple):
    """面试预览与创建共享的请求上下文：接收服务 + 固定输入快照 + 实际发送文本。"""

    config: ModelConfigRow
    resume: ResumeVersionRow
    snapshot: dict[str, Any]
    final_text: str
    identity: dict[str, Any]
    params: dict[str, Any]


def render_interview_final_text(snapshot: dict[str, Any]) -> str:
    """由（已按次过滤身份信息的）输入快照渲染实际发送给模型服务的最终文本。

    预览与任务创建走同一渲染器：预览看到的最终文本与真正外发的内容逐字节一致。
    """
    lines: list[str] = []
    for section in snapshot.get("sections") or []:
        title = section.get("title") or section.get("type") or ""
        lines.append(f"## {title}")
        lines.append("\n".join(entry for entry in section.get("entries") or [] if entry))
        lines.append("")
    career_entries = snapshot.get("career_entries") or []
    if career_entries:
        lines.append("## 职业档案条目（已核实）")
        for entry in career_entries:
            head = str(entry.get("title") or "").strip()
            org = str(entry.get("org") or "").strip()
            time_range = "～".join(
                p for p in (str(entry.get("time_start") or ""), str(entry.get("time_end") or "")) if p
            )
            meta = "｜".join(p for p in (org, time_range) if p)
            lines.append(f"### {head}" + (f"（{meta}）" if meta else ""))
            body = str(entry.get("body") or "").strip()
            if body:
                lines.append(body)
            evidence = str(entry.get("evidence") or "").strip()
            if evidence:
                lines.append(f"证据：{evidence}")
            lines.append("")
    target = snapshot.get("job_target")
    if target:
        lines.append("## 岗位目标")
        position = str(target.get("position_name") or "").strip()
        company = str(target.get("company") or "").strip()
        if position:
            lines.append(f"职位：{position}")
        if company:
            lines.append(f"公司：{company}")
        jd = str(target.get("jd") or "").strip()
        if jd:
            lines.append("JD：")
            lines.append(jd)
        lines.append("")
    for segment in snapshot.get("unrecognized_segments") or []:
        lines.append("## 未识别内容")
        lines.append(segment)
        lines.append("")
    supplementary = str(snapshot.get("supplementary_context") or "").strip()
    if supplementary:
        lines.append("## 用户补充上下文")
        lines.append(supplementary)
        lines.append("")
    return "\n".join(lines).strip()


async def interview_request_context(
    session: AsyncSession, payload: InterviewInput, *, require_outbound_confirmation: bool = True
) -> InterviewRequestContext:
    """面试预览/创建共享校验与快照构建（AC1/AC2/AC4）。

    输入范围（spec「面试准备只允许使用…」）：当前有效结构化简历 + 显式选择的
    已核实档案条目 + 可选岗位目标 + 用户补充上下文 + 用户按次放行的身份字段；
    未识别内容仅在主动勾选后进入。身份信息默认过滤，逐字段放行的结果随
    快照与预览一并返回。
    """
    if not set(payload.categories) <= set(INTERVIEW_QUESTION_CATEGORIES):
        raise HTTPException(
            status_code=422,
            detail=f"问题类别无效：仅支持 {'、'.join(INTERVIEW_CATEGORY_LABELS[c] for c in INTERVIEW_QUESTION_CATEGORIES)}。",
        )
    config = await find_model_config(session, payload.config_id)
    if payload.resume_id is None:
        resume = await selected_version_row(session)
    else:
        resume = await session.get(ResumeVersionRow, payload.resume_id)
    if config is None or not config.api_key_ciphertext:
        raise HTTPException(status_code=404, detail="模型配置不存在或尚未配置 API Key。")
    if not config.is_selected:
        raise HTTPException(status_code=409, detail="请先选择当前模型配置后再预览或发起面试准备。")
    if resume_unusable(resume, payload.raw_revision):
        raise HTTPException(
            status_code=409, detail="当前简历版本已过期、未保存或未解析，请重新加载后再预览或发起面试准备。"
        )
    if resume.structure_revision != payload.structure_revision:
        raise HTTPException(status_code=409, detail="结构化简历已变化，请重新加载后再预览或发起面试准备。")
    if require_outbound_confirmation and config.consented_base_url != config.base_url:
        raise HTTPException(status_code=409, detail="请先确认向该模型服务发送简历内容。")
    if require_outbound_confirmation:
        # AC5：连通性测试成功后配置才可用于新 AI 任务（预览不外发，不受此门禁）
        require_connectivity_for_new_tasks(config)

    # 已核实档案条目：仅显式选择的条目进入输入；缺失 404、未核实 422（AC1 闸门）
    career_entries: list[dict[str, Any]] = []
    if payload.career_entry_ids:
        rows = (
            (await session.execute(select(CareerEntryRow).where(CareerEntryRow.id.in_(set(payload.career_entry_ids)))))
            .scalars()
            .all()
        )
        by_id = {row.id: row for row in rows}
        for entry_id in payload.career_entry_ids:
            row = by_id.get(entry_id)
            if row is None:
                raise HTTPException(status_code=404, detail="档案条目不存在。")
            if row.status != "verified":
                raise HTTPException(
                    status_code=422,
                    detail=f"档案条目「{row.title or row.id}」未核实，只有已核实条目可进入面试输入。",
                )
            career_entries.append(
                {
                    "id": row.id,
                    "entry_type": row.entry_type,
                    "title": row.title,
                    "body": row.body,
                    "time_start": row.time_start,
                    "time_end": row.time_end,
                    "org": row.org,
                    "tags": json.loads(row.tags) if row.tags else [],
                    "evidence": row.evidence,
                }
            )

    job_target: dict[str, Any] | None = None
    if payload.job_target_id is not None:
        target = await session.get(JobTargetRow, payload.job_target_id)
        if target is None:
            raise HTTPException(status_code=404, detail="岗位目标不存在。")
        if target.resume_id != resume.id:
            raise HTTPException(status_code=409, detail="岗位目标不属于当前简历版本，请重新选择。")
        job_target = {
            "id": target.id,
            "position_name": target.position_name,
            "jd": target.jd,
            "company": target.company,
        }

    identity_rows = (await session.execute(select(IdentityFieldRow).order_by(IdentityFieldRow.id))).scalars().all()
    identity_fields = [
        IdentityField(id=row.id, kind=row.kind, value=row.value, label=row.label) for row in identity_rows
    ]
    allowed_ids = set(payload.allowed_identity_ids)

    parsed = json.loads(resume.parsed_json or "{}")
    raw_sections = []
    for section in parsed.get("sections") or []:
        entries = section.get("entries") or []
        raw_sections.append(
            {
                "type": section.get("type"),
                "title": section.get("title"),
                "order": section.get("order"),
                "entries": [str(entry) for entry in entries],
            }
        )
    unrecognized: list[str] = []
    if payload.include_unrecognized:
        unrecognized = [str(segment) for segment in parsed.get("unrecognizedSegments") or []]

    # 按次逐字段放行：每个文本片段独立过滤，放行/过滤结果取并集；
    # 过滤后的片段同时进入结构化快照与最终文本，快照即实际发送内容。
    released: set[int] = set()
    filtered: set[int] = set()

    def filter_piece(text: str) -> str:
        result = release_identity_fields(text, identity_fields, allowed_ids=allowed_ids)
        released.update(result.released)
        filtered.update(result.filtered)
        return result.text

    sections = [
        {**section, "entries": [filter_piece(entry) for entry in section["entries"]]} for section in raw_sections
    ]
    career_snapshot = [
        {
            **entry,
            **{
                key: (
                    filter_piece(str(entry[key]))
                    if isinstance(entry.get(key), str) and entry.get(key)
                    else entry.get(key)
                )
                for key in ("title", "body", "org", "evidence")
            },
        }
        for entry in career_entries
    ]
    target_snapshot = None
    if job_target is not None:
        target_snapshot = {
            **job_target,
            **{
                key: (filter_piece(str(job_target[key])) if job_target.get(key) else job_target.get(key))
                for key in ("position_name", "jd", "company")
            },
        }
    unrecognized_filtered = [filter_piece(segment) for segment in unrecognized]
    supplementary_filtered = filter_piece(payload.supplementary_context) if payload.supplementary_context else ""

    identity_report_fields = [
        {
            "id": field.id,
            "kind": field.kind,
            "label": field.display_label,
            "released": field.id in released,
            "filtered": field.id in filtered,
        }
        for field in identity_fields
    ]

    snapshot: dict[str, Any] = {
        "scope": "interview_preparation",
        "sections": sections,
        "career_entries": career_snapshot,
        "job_target": target_snapshot,
        "unrecognized_segments": unrecognized_filtered,
        "supplementary_context": supplementary_filtered,
        "categories": list(payload.categories),
        "question_count": payload.question_count,
        "include_unrecognized": payload.include_unrecognized,
        "identity": {
            "released": sorted(released),
            "filtered": sorted(filtered),
            "selected": build_identity_snapshot(identity_fields, allowed_ids),
        },
    }
    final_text = render_interview_final_text(snapshot)
    snapshot["final_text"] = final_text
    identity_report = {
        "released": sorted(released),
        "filtered": sorted(filtered),
        "fields": identity_report_fields,
    }
    # 模板内容快照（工单 11 AC2）：创建时钉入任务参数，模板后续编辑/删除不改历史任务
    template_snapshot = None
    if payload.template_id is not None:
        template_row = await _get_template_row(session, payload.template_id)
        if not template_row.enabled:
            raise HTTPException(status_code=409, detail="模板未启用，无法用于新的生成任务。")
        template_snapshot = template_content_snapshot(template_row)
    params: dict[str, Any] = {
        # mode=full：成功创建新面试记录；单题重生成走 mode=single_question
        "mode": "full",
        "structure_revision": resume.structure_revision,
        "categories": list(payload.categories),
        "question_count": payload.question_count,
        "supplementary_context": payload.supplementary_context,
        "include_unrecognized": payload.include_unrecognized,
        "allowed_identity_ids": sorted(set(payload.allowed_identity_ids)),
        "career_entry_ids": list(payload.career_entry_ids),
        "job_target_id": payload.job_target_id,
        "template_snapshot": template_snapshot,
    }
    return InterviewRequestContext(config, resume, snapshot, final_text, identity_report, params)


def model_service_view(config: ModelConfigRow) -> dict[str, Any]:
    """预览/创建/重试响应中的接收服务视图（AC4：配置名称 + Base URL + 模型名称）。"""
    return {
        "config_id": config.id,
        "name": config.name,
        "base_url": config.base_url,
        "model_name": config.model_name,
        "config_revision": config.config_revision,
    }


def fact_constraint_summary() -> list[str]:
    """统一事实与隐私约束摘要（AC3）：预览与重试展示；约束优先于模板规则。"""
    return [
        "只依据输入资料生成，不补造事实、数字、时间、职责、技能或成果",
        "无法对应输入资料的表述将标记为需核实或待补充，用户确认不代表系统验证",
        "直接身份信息默认过滤，仅放行用户按次选择的字段",
        "模板只影响表达偏好，不能扩大外发范围或要求补造事实",
    ]


def task_preview_view(snapshot: dict[str, Any], config: ModelConfigRow, params: dict[str, Any]) -> dict[str, Any]:
    """统一发送前预览视图（AC3/AC4/AC7）：最终文本、接收服务、身份过滤结果、
    生成参数、模板快照与事实约束摘要。预览、创建与主动重试共用同一视图语义，
    重试从固定快照重建展示，不读取模板当前值。

    快照形态兼容 08（identity.final_text）与 09（identity_filter/outbound_text）。
    """
    identity_block = snapshot.get("identity") or {}
    filter_block = snapshot.get("identity_filter") or {}
    released = sorted(identity_block.get("released") or filter_block.get("released") or [])
    filtered = sorted(identity_block.get("filtered") or filter_block.get("filtered") or [])
    fields = identity_block.get("fields")
    if fields is None:
        entries = identity_block.get("selected") or snapshot.get("identity_fields") or []
        released_set = set(released)
        filtered_set = set(filtered)
        fields = [
            {
                "id": entry.get("field_id"),
                "kind": entry.get("kind"),
                "label": entry.get("label"),
                "released": entry.get("field_id") in released_set,
                "filtered": entry.get("field_id") in filtered_set,
            }
            for entry in entries
        ]
    return {
        "final_text": str(snapshot.get("final_text") or snapshot.get("outbound_text") or ""),
        "service": model_service_view(config),
        "identity": {"released": released, "filtered": filtered, "fields": fields},
        "params": params,
        "template": params.get("template_snapshot"),
        "fact_constraints": fact_constraint_summary(),
    }


@app.post("/api/interview-preview")
async def preview_interview(payload: InterviewPreviewInput) -> dict[str, Any]:
    """生成前预览（AC3/AC4）：最终文本、接收服务、身份过滤、生成参数与事实约束摘要。"""
    async with SessionFactory() as session:
        context = await interview_request_context(session, payload, require_outbound_confirmation=False)
        return {
            "input_snapshot": context.snapshot,
            "final_text": context.final_text,
            "identity": context.identity,
            "service": model_service_view(context.config),
            "params": context.params,
            "template": context.params.get("template_snapshot"),
            "fact_constraints": fact_constraint_summary(),
            "raw_revision": context.resume.raw_revision,
            "structure_revision": context.resume.structure_revision,
        }


@app.post("/api/interview-tasks")
async def create_interview_task(payload: InterviewInput) -> dict[str, Any]:
    """创建面试准备任务（整份生成，mode=full）：POST 建行，start 后才外发（V1 任务契约）。"""
    async with SessionFactory() as session:
        context = await interview_request_context(session, payload)
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="interview_preparation",
            resume_id=context.resume.id,
            raw_revision=context.resume.raw_revision,
            config_id=context.config.id,
            config_revision=context.config.config_revision,
            input_snapshot=json.dumps(context.snapshot, ensure_ascii=False),
            # 任务参数在请求上下文中统一构建（含模板内容快照，工单 11 AC2）
            operation_params=json.dumps(context.params, ensure_ascii=False),
            # 绑定岗位目标：目标删除时取消/清理在途任务（工单 07 动态级联按列发现）；
            # 已完成面试记录存于 interview_records（无绑定列），按规格保留并标记基于旧目标
            job_target_id=payload.job_target_id,
        )
        session.add(task)
        await session.commit()
        return {
            "task_id": task_id,
            "input_snapshot": context.snapshot,
            "final_text": context.final_text,
            "identity": context.identity,
            "service": model_service_view(context.config),
            "params": context.params,
            "template": context.params.get("template_snapshot"),
            "fact_constraints": fact_constraint_summary(),
            "config_revision": context.config.config_revision,
            "status": "created",
        }


class InterviewRecordRow(Base):
    """面试准备记录（GLOSSARY「面试准备记录」）：一次完整成功的面试手册生成结果。

    保存创建时的简历版本（resume_id + raw/structure revision）、输入快照、岗位
    目标快照、生成参数与来源状态。题目、题目版本与编辑历史存独立表，随本记录
    删除级联清理。用户编辑只新增版本/历史，不改写原始模型结果与输入快照；
    来源简历/岗位目标变化只在读取时标记基于旧内容（AC8）。
    """

    __tablename__ = "interview_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resume_id: Mapped[int] = mapped_column(nullable=False, index=True)
    raw_revision: Mapped[int] = mapped_column(nullable=False)
    structure_revision: Mapped[int] = mapped_column(nullable=False)
    # 输入快照：实际发送内容（含 final_text）+ 所选资料 + 身份字段选择与过滤结果
    input_snapshot: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 岗位目标快照（可空 = 通用面试准备）；目标删除/修改不删本记录，只标记基于旧目标
    target_snapshot: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    generation_params: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 原始模型建议不可变；用户编辑只改 advice_current，历史可恢复
    advice_original: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    advice_current: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)
    # 准备进度（生成中/待整理/已准备），由用户管理，不由系统评估质量
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="organizing")
    config_id: Mapped[int] = mapped_column(nullable=False)
    config_revision: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class InterviewQuestionRow(Base):
    """题目槽位：同一道题的全部版本挂在本行下；删除为软删除（历史可恢复）。"""

    __tablename__ = "interview_questions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    order_index: Mapped[int] = mapped_column(nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    current_version_id: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class InterviewQuestionVersionRow(Base):
    """题目版本：source=model 为原始模型输出（不可变），source=user_edit 为用户编辑。

    单题重生成产生新的 model 版本但不改 current_version_id（候选不覆盖用户编辑，
    AC6）；用户显式选择版本才切换当前版本（AC7）。
    """

    __tablename__ = "interview_question_versions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    question_id: Mapped[int] = mapped_column(nullable=False, index=True)
    seq: Mapped[int] = mapped_column(nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    # JSON：{question, star_points, reference_answer, needs_more_info}
    content: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


class InterviewEditHistoryRow(Base):
    """面试记录编辑历史：编辑/删除/恢复/选择版本逐条留痕，restore_state 可整体回放。"""

    __tablename__ = "interview_edit_history"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    question_id: Mapped[int | None] = mapped_column(nullable=True)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    summary: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    # 回放目标状态（JSON）：{question_id, deleted, current_version_id} 或 {advice}
    restore_state: Mapped[str] = mapped_column(EncryptedText, nullable=False)
    created_at: Mapped[str] = mapped_column(
        String(40), nullable=False, default=lambda: datetime.now(timezone.utc).isoformat()
    )


def interview_system_prompt(template_snapshot: dict[str, Any] | None = None) -> str:
    """面试准备系统提示词：事实边界 + 四类问题 + 固定 JSON 输出形状。

    模板（工单 11 AC2）只追加表达偏好；事实准确性与隐私约束始终优先于模板规则。
    """
    prompt = (
        "你是面试准备教练。只根据用户提供的输入资料（结构化简历、已核实职业档案条目、"
        "岗位目标、用户补充上下文）生成面试准备内容。"
        "严禁编造输入中没有依据的事实、数字、时间、职责、技能或成果；"
        "资料不足时把对应 STAR 要点或参考回答写为“待补充”，并把 needs_more_info 设为 true，绝不补造事实。"
        "问题类别只能是 resume_followup（简历经历追问）、behavioral（行为面试）、"
        "professional（岗位专业问题）、general（通用问题）。"
        '严格返回 JSON：{"questions": [{"category": "...", "question": "...", '
        '"star_points": ["..."], "reference_answer": "...", "needs_more_info": false}], '
        '"advice": "面试准备建议"}。'
        "star_points 按 STAR（情境、任务、行动、结果）给出可在输入资料中核对的要点；"
        "只生成用户所选类别与数量上限内的问题。"
    )
    template_lines = render_template_prompt_lines(template_snapshot)
    if template_lines:
        prompt += "".join(template_lines)
    return prompt


def render_template_prompt_lines(template_snapshot: dict[str, Any] | None) -> list[str]:
    """把模板内容快照渲染为系统提示追加行；无模板返回空列表。

    模板只表达生成偏好（优化规则/关键词/风格），事实约束与隐私约束优先，
    因此这里只描述表达要求，不引入新的事实来源或外发范围。
    """
    if not template_snapshot:
        return []
    lines = ["用户选择的自定义模板（只影响表达与措辞偏好，事实准确性与隐私约束优先）："]
    rules = [str(rule) for rule in template_snapshot.get("optimization_rules") or [] if str(rule).strip()]
    if rules:
        lines.append("优化规则：" + "；".join(rules) + "。")
    keywords = [str(k) for k in template_snapshot.get("keyword_preferences") or [] if str(k).strip()]
    if keywords:
        lines.append("关键词偏好：" + "、".join(keywords) + "。")
    style = str(template_snapshot.get("expression_style") or "").strip()
    if style:
        lines.append("表达风格：" + style + "。")
    if len(lines) == 1:
        return []
    return ["\n" + "\n".join(lines)]


def extract_json_interview(content: str) -> dict[str, Any]:
    """解析并校验面试准备 JSON 输出；格式不符抛 ValueError（固定文案，可安全入 error_category）。"""
    parsed = parse_fenced_json(content)
    questions = parsed.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError("面试结果必须包含问题清单。")
    normalized: list[dict[str, Any]] = []
    for item in questions:
        if not isinstance(item, dict):
            raise ValueError("问题清单的每一项都必须是对象。")
        category = item.get("category")
        if category not in INTERVIEW_QUESTION_CATEGORIES:
            raise ValueError("问题类别无效。")
        question = item.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("每道问题都必须有题干。")
        star_points = item.get("star_points")
        if not isinstance(star_points, list) or not all(isinstance(point, str) for point in star_points):
            raise ValueError("每道问题的 STAR 要点必须是文本列表。")
        answer = item.get("reference_answer")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("每道问题都必须有参考回答。")
        normalized.append(
            {
                "category": category,
                "question": question.strip(),
                "star_points": star_points,
                "reference_answer": answer,
                "needs_more_info": bool(item.get("needs_more_info", False)),
            }
        )
    advice = parsed.get("advice")
    if not isinstance(advice, str) or not advice.strip():
        advice = "待补充：模型未提供准备建议。"
    return {"questions": normalized, "advice": advice}


def interview_question_content(version: InterviewQuestionVersionRow) -> dict[str, Any]:
    try:
        return json.loads(version.content)
    except (TypeError, ValueError):
        return {}


def serialize_interview_version(
    version: InterviewQuestionVersionRow, *, current_version_id: int | None
) -> dict[str, Any]:
    return {
        "id": version.id,
        "seq": version.seq,
        "source": version.source,
        "content": interview_question_content(version),
        "is_current": version.id == current_version_id,
        "created_at": version.created_at,
    }


async def interview_questions_of(session: AsyncSession, record_id: str) -> list[dict[str, Any]]:
    """记录下的题目（含删除项）与全部版本；current_version 指向用户选定版本。"""
    slots = (
        (
            await session.execute(
                select(InterviewQuestionRow)
                .where(InterviewQuestionRow.record_id == record_id)
                .order_by(InterviewQuestionRow.order_index.asc(), InterviewQuestionRow.id.asc())
            )
        )
        .scalars()
        .all()
    )
    questions: list[dict[str, Any]] = []
    for slot in slots:
        versions = (
            (
                await session.execute(
                    select(InterviewQuestionVersionRow)
                    .where(InterviewQuestionVersionRow.question_id == slot.id)
                    .order_by(InterviewQuestionVersionRow.seq.asc())
                )
            )
            .scalars()
            .all()
        )
        version_payloads = [
            serialize_interview_version(version, current_version_id=slot.current_version_id) for version in versions
        ]
        current = next((v for v in version_payloads if v["is_current"]), None)
        questions.append(
            {
                "id": slot.id,
                "category": slot.category,
                "category_label": INTERVIEW_CATEGORY_LABELS.get(slot.category, slot.category),
                "order_index": slot.order_index,
                "deleted": slot.deleted,
                "current_version": current,
                "versions": version_payloads,
            }
        )
    return questions


def serialize_interview_record(
    row: InterviewRecordRow,
    *,
    resume_name: str | None,
    current_raw_revision: int | None,
    current_structure_revision: int | None,
    current_target: JobTargetRow | None,
) -> dict[str, Any]:
    """序列化面试记录：快照原样保留，来源变化只在读取时标记基于旧内容/旧目标（AC8）。"""
    try:
        target_snapshot = json.loads(row.target_snapshot) if row.target_snapshot else None
    except (TypeError, ValueError):
        target_snapshot = None
    input_stale = (
        current_raw_revision is None
        or row.raw_revision != current_raw_revision
        or (current_structure_revision is not None and row.structure_revision != current_structure_revision)
    )
    target_stale = False
    if target_snapshot:
        target_stale = current_target is None or any(
            getattr(current_target, field) != target_snapshot.get(field) for field in ("position_name", "jd", "company")
        )
    try:
        params = json.loads(row.generation_params)
    except (TypeError, ValueError):
        params = {}
    try:
        snapshot = json.loads(row.input_snapshot)
    except (TypeError, ValueError):
        snapshot = {}
    return {
        "id": row.id,
        "task_id": row.task_id,
        "type": "interview_preparation",
        "created_at": row.created_at,
        "resume_id": row.resume_id,
        "resume_name": resume_name,
        "raw_revision": row.raw_revision,
        "structure_revision": row.structure_revision,
        "config_revision": row.config_revision,
        "status": row.status,
        "status_label": INTERVIEW_STATUS_LABELS.get(row.status, row.status),
        "input_snapshot": snapshot,
        "target_snapshot": target_snapshot,
        "generation_params": params,
        "advice_original": row.advice_original,
        "advice_current": row.advice_current,
        "input_stale": input_stale,
        "target_stale": target_stale,
    }


async def _interview_context_for_stale(
    session: AsyncSession, row: InterviewRecordRow
) -> tuple[ResumeVersionRow | None, JobTargetRow | None]:
    version = await session.get(ResumeVersionRow, row.resume_id)
    target: JobTargetRow | None = None
    if row.target_snapshot:
        try:
            snapshot_id = json.loads(row.target_snapshot).get("id")
        except (TypeError, ValueError):
            snapshot_id = None
        if snapshot_id is not None:
            target = await session.get(JobTargetRow, snapshot_id)
    return version, target


@app.get("/api/interview-records")
async def list_interview_records(resume_id: int | None = None) -> dict[str, Any]:
    """面试准备记录列表（默认当前选中简历版本），按创建时间倒序；读取时标记旧内容。"""
    async with SessionFactory() as session:
        if resume_id is None:
            selected = await selected_version_row(session)
            if selected is None:
                return {"records": [], "resume_id": None, "resume_name": None}
            version = selected
        else:
            version = await session.get(ResumeVersionRow, resume_id)
            if version is None:
                return {"records": [], "resume_id": resume_id, "resume_name": None}
        rows = (
            (
                await session.execute(
                    select(InterviewRecordRow)
                    .where(InterviewRecordRow.resume_id == version.id)
                    .order_by(InterviewRecordRow.created_at.desc(), InterviewRecordRow.id.desc())
                )
            )
            .scalars()
            .all()
        )
        records = []
        for row in rows:
            _, target = await _interview_context_for_stale(session, row)
            records.append(
                serialize_interview_record(
                    row,
                    resume_name=version.name,
                    current_raw_revision=version.raw_revision,
                    current_structure_revision=version.structure_revision,
                    current_target=target,
                )
            )
        return {"records": records, "resume_id": version.id, "resume_name": version.name}


@app.get("/api/interview-records/{record_id}")
async def get_interview_record(record_id: str) -> dict[str, Any]:
    """单条面试记录：题目（含版本）、建议、生成参数与来源状态。"""
    async with SessionFactory() as session:
        row = await session.get(InterviewRecordRow, record_id)
        if row is None:
            raise HTTPException(status_code=404, detail="面试准备记录不存在。")
        version, target = await _interview_context_for_stale(session, row)
        payload = serialize_interview_record(
            row,
            resume_name=version.name if version else None,
            current_raw_revision=version.raw_revision if version else None,
            current_structure_revision=version.structure_revision if version else None,
            current_target=target,
        )
        payload["questions"] = await interview_questions_of(session, record_id)
        return {"record": payload}


@app.get("/api/interview-tasks/{task_id}")
async def get_interview_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        config = await session.get(ModelConfigRow, task.config_id)
        return {
            "task_id": task.id,
            "status": task.status,
            "record": json.loads(task.record_json) if task.record_json else None,
            "error_category": task.error_category,
            "input_snapshot": json.loads(task.input_snapshot) if task.input_snapshot else None,
            "params": json.loads(task.operation_params) if task.operation_params else None,
            "service": model_service_view(config) if config else None,
            "config_revision": task.config_revision,
        }


@app.get("/api/interview-tasks/{task_id}/events")
async def stream_interview_task(task_id: str) -> StreamingResponse:
    async def events():
        for _ in range(sse_poll_iterations()):
            async with SessionFactory() as session:
                task = await session.get(GenerationTaskRow, task_id)
                if task is None:
                    yield 'event: error\ndata: {"category":"任务不存在"}\n\n'
                    return
                payload = {
                    "task_id": task.id,
                    "status": task.status,
                    "output": task.output_text if task.status == "running" else None,
                    "record": json.loads(task.record_json) if task.record_json else None,
                    "error_category": task.error_category,
                }
                yield f"event: status\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if task.status in {"succeeded", "failed", "cancelled", "timeout"}:
                    return
            await asyncio.sleep(0.25)
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status == "running":
                set_task_status(task, "timeout")
                task.output_text = None
                task.record_json = None
                task.error_category = "生成任务超时"
                await session.commit()
        yield 'event: status\ndata: {"status":"timeout","error_category":"生成任务超时"}\n\n'

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.post("/api/interview-tasks/{task_id}/start")
async def start_interview_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status != "created":
            return {"task_id": task_id, "status": task.status}
    spawn_background_task(run_interview_task(task_id))
    return {"task_id": task_id, "status": "running"}


@app.post("/api/interview-tasks/{task_id}/cancel")
async def cancel_interview_task(task_id: str) -> dict[str, str]:
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="生成任务不存在。")
        if task.status not in {"succeeded", "failed", "cancelled", "timeout"}:
            set_task_status(task, "cancelled")
            task.output_text = None
            task.record_json = None
            task.error_category = "用户已取消"
            await session.commit()
        return {"task_id": task.id, "status": task.status}


@app.post("/api/interview-tasks/{task_id}/retry")
async def retry_interview_task(task_id: str) -> dict[str, Any]:
    async with SessionFactory() as session:
        previous = await session.get(GenerationTaskRow, task_id)
        result = await _retry_failed_task(
            session,
            previous,
            task_types=frozenset({"interview_preparation"}),
            not_found_detail="找不到可重试的面试准备任务。",
            not_retryable_detail="只有失败的面试准备任务可以重试。",
            no_selected_config_detail="请先选择模型配置后再重试面试准备。",
            require_connectivity=True,
        )
        # 主动重试重新预览（AC7）：从固定快照与参数重建服务/范围/模板展示
        new_task = await session.get(GenerationTaskRow, result["task_id"])
        config = await session.get(ModelConfigRow, new_task.config_id) if new_task else None
        if new_task is not None and config is not None:
            params = json.loads(new_task.operation_params or "{}")
            result["params"] = params
            result["preview"] = task_preview_view(result["input_snapshot"], config, params)
        return result


async def _persist_interview_success(
    session: AsyncSession,
    task: GenerationTaskRow,
    snapshot: dict[str, Any],
    operation_params: dict[str, Any],
    interview: dict[str, Any],
) -> str:
    """完整成功才落库：独立面试记录 + 题目槽位 + 模型版本 + 建议 + 档案引用。

    只在任务仍处 running（未被取消/超时）且来源简历仍存在时写入；简历已删除
    抛 ValueError 走失败分支，避免孤儿记录（删除级联已先取消在途任务，这里兜竞态）。
    """
    resume = await session.get(ResumeVersionRow, task.resume_id) if task.resume_id is not None else None
    if resume is None:
        raise ValueError("简历版本已删除，无法关联面试记录")
    requested = set(operation_params.get("categories") or INTERVIEW_QUESTION_CATEGORIES)
    question_count = int(operation_params.get("question_count") or 50)
    questions = [item for item in interview["questions"] if item["category"] in requested][:question_count]
    if not questions:
        raise ValueError("生成结果中没有符合所选类别的问题")

    record_id = uuid.uuid4().hex
    target = snapshot.get("job_target")
    record = InterviewRecordRow(
        id=record_id,
        task_id=task.id,
        resume_id=task.resume_id,
        raw_revision=task.raw_revision,
        structure_revision=int(operation_params.get("structure_revision") or task.raw_revision),
        input_snapshot=json.dumps(snapshot, ensure_ascii=False),
        target_snapshot=json.dumps(target, ensure_ascii=False) if target else None,
        generation_params=json.dumps(operation_params, ensure_ascii=False),
        advice_original=interview["advice"],
        advice_current=interview["advice"],
        status="organizing",
        config_id=task.config_id,
        config_revision=task.config_revision,
    )
    session.add(record)
    for index, item in enumerate(questions):
        slot = InterviewQuestionRow(
            record_id=record_id,
            category=item["category"],
            order_index=index,
            deleted=False,
        )
        session.add(slot)
        await session.flush()
        version = InterviewQuestionVersionRow(
            question_id=slot.id,
            seq=1,
            source="model",
            content=json.dumps(
                {
                    "question": item["question"],
                    "star_points": item["star_points"],
                    "reference_answer": item["reference_answer"],
                    "needs_more_info": item.get("needs_more_info", False),
                },
                ensure_ascii=False,
            ),
        )
        session.add(version)
        await session.flush()
        slot.current_version_id = version.id
    # 档案条目引用：删除档案前的引用展示（条目缺失则跳过——快照仍钉住内容）
    for entry_id in operation_params.get("career_entry_ids") or []:
        entry = await session.get(CareerEntryRow, entry_id)
        if entry is not None:
            session.add(
                CareerEntryReferenceRow(
                    entry_id=entry.id,
                    ref_kind="generation_record",
                    ref_id=record_id,
                    ref_label="面试准备记录",
                    ref_status="active",
                )
            )
    set_task_status(task, "succeeded")
    task.output_text = None
    task.record_json = json.dumps(
        {
            "id": record_id,
            "type": "interview_preparation",
            "raw_revision": task.raw_revision,
            "structure_revision": record.structure_revision,
            "question_count": len(questions),
        },
        ensure_ascii=False,
    )
    return record_id


async def run_interview_task(task_id: str) -> None:
    """面试准备任务 worker（V1 任务生命周期）：完整成功才保存记录，失败/取消丢弃部分输出。"""
    async with SessionFactory() as session:
        task = await session.get(GenerationTaskRow, task_id)
        if task is None or task.status != "created":
            return
        set_task_status(task, "running")
        await session.commit()
        config = await session.get(ModelConfigRow, task.config_id)
        if config is None:
            set_task_status(task, "failed")
            task.error_category = "模型配置已删除"
            await session.commit()
            return
        if config.config_revision != task.config_revision:
            set_task_status(task, "cancelled")
            task.error_category = "模型配置在请求发出前已变更，请重新确认并发起面试准备。"
            await session.commit()
            return
        base_url = config.base_url
        model_name = config.model_name
        try:
            api_key = decrypt_api_key(config.api_key_ciphertext)
        except RuntimeError:
            set_task_status(task, "failed")
            task.error_category = "模型凭据不可用"
            await session.commit()
            return
        snapshot = json.loads(task.input_snapshot)
        operation_params = json.loads(task.operation_params or "{}")
        final_text = str(snapshot.get("final_text") or render_interview_final_text(snapshot))
        request_body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": interview_system_prompt(operation_params.get("template_snapshot"))},
                {"role": "user", "content": final_text},
            ],
            "stream": True,
        }
    try:
        content_parts: list[str] = []
        completed = False
        async with httpx.AsyncClient(timeout=task_timeout_seconds()) as client:
            async with client.stream(
                "POST",
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=request_body,
            ) as response:
                if response.is_error:
                    category = "认证失败" if response.status_code in {401, 403} else "模型服务错误"
                    raise ValueError(category)
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        completed = True
                        break
                    chunk = json.loads(data)
                    delta = (((chunk.get("choices") or [{}])[0]).get("delta") or {}).get("content")
                    if isinstance(delta, str):
                        content_parts.append(delta)
                        async with SessionFactory() as session:
                            task = await session.get(GenerationTaskRow, task_id)
                            if task is None or task.status in {"cancelled", "timeout"}:
                                return
                            if task.status == "running":
                                task.output_text = "".join(content_parts)
                                await session.commit()
        if not completed:
            raise ValueError("模型未发送完成信号")
        interview = extract_json_interview("".join(content_parts))
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            config = await session.get(ModelConfigRow, task.config_id) if task else None
            if task is None or task.status in {"cancelled", "succeeded", "timeout"}:
                return
            if config is None or config.config_revision != task.config_revision:
                set_task_status(task, "failed")
                task.error_category = "模型配置已变更，请重新发起任务"
                task.output_text = None
                task.record_json = None
            else:
                snapshot = json.loads(task.input_snapshot)
                operation_params = json.loads(task.operation_params or "{}")
                if operation_params.get("mode") == "single_question":
                    await _persist_interview_single_success(session, task, operation_params, interview)
                else:
                    await _persist_interview_success(session, task, snapshot, operation_params, interview)
            await session.commit()
    except httpx.TimeoutException:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型响应超时；可调大 OFFRESUME_TASK_TIMEOUT_SECONDS 后重试"
                task.record_json = None
                task.output_text = None
                await session.commit()
    except ValueError as error:
        # ValueError 全部为固定文案（校验规则/完成信号/HTTP 类别），不含简历正文与密钥
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = str(error) or "模型返回的面试结果不完整或格式不可用"
                task.record_json = None
                task.output_text = None
                await session.commit()
    except httpx.HTTPError:
        async with SessionFactory() as session:
            task = await session.get(GenerationTaskRow, task_id)
            if task and task.status not in {"cancelled", "succeeded", "timeout"}:
                set_task_status(task, "failed")
                task.error_category = "模型返回的面试结果不完整或格式不可用"
                task.record_json = None
                task.output_text = None
                await session.commit()


class InterviewQuestionEditInput(BaseModel):
    """编辑题目：只提交需要修改的字段；未提交字段沿用当前版本（部分编辑）。"""

    question: str | None = Field(default=None, max_length=2_000)
    star_points: list[str] | None = Field(default=None, max_length=50)
    reference_answer: str | None = Field(default=None, max_length=20_000)


class InterviewRecordStatusInput(BaseModel):
    status: str = Field(max_length=20)


class InterviewAdviceInput(BaseModel):
    advice: str = Field(max_length=20_000)


async def _load_interview_record(session: AsyncSession, record_id: str) -> InterviewRecordRow:
    row = await session.get(InterviewRecordRow, record_id)
    if row is None:
        raise HTTPException(status_code=404, detail="面试准备记录不存在。")
    return row


async def _load_interview_question(session: AsyncSession, record_id: str, question_id: int) -> InterviewQuestionRow:
    slot = await session.get(InterviewQuestionRow, question_id)
    if slot is None or slot.record_id != record_id:
        raise HTTPException(status_code=404, detail="题目不存在。")
    return slot


async def serialize_interview_question(session: AsyncSession, slot: InterviewQuestionRow) -> dict[str, Any]:
    """单个题目槽位的序列化（列表与单题操作响应共用）。"""
    versions = (
        (
            await session.execute(
                select(InterviewQuestionVersionRow)
                .where(InterviewQuestionVersionRow.question_id == slot.id)
                .order_by(InterviewQuestionVersionRow.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    version_payloads = [
        serialize_interview_version(version, current_version_id=slot.current_version_id) for version in versions
    ]
    current = next((v for v in version_payloads if v["is_current"]), None)
    return {
        "id": slot.id,
        "category": slot.category,
        "category_label": INTERVIEW_CATEGORY_LABELS.get(slot.category, slot.category),
        "order_index": slot.order_index,
        "deleted": slot.deleted,
        "current_version": current,
        "versions": version_payloads,
    }


def add_interview_history(
    session: AsyncSession,
    record_id: str,
    *,
    question_id: int | None,
    action: str,
    summary: str,
    restore_state: dict[str, Any],
) -> InterviewEditHistoryRow:
    """追加一条编辑历史（编辑/删除/选择/恢复/改建议逐条留痕，可整体回放）。"""
    entry = InterviewEditHistoryRow(
        record_id=record_id,
        question_id=question_id,
        action=action,
        summary=summary,
        restore_state=json.dumps(restore_state, ensure_ascii=False),
    )
    session.add(entry)
    return entry


async def next_interview_version_seq(session: AsyncSession, question_id: int) -> int:
    result = await session.execute(
        select(InterviewQuestionVersionRow.seq)
        .where(InterviewQuestionVersionRow.question_id == question_id)
        .order_by(InterviewQuestionVersionRow.seq.desc())
        .limit(1)
    )
    current = result.scalar_one_or_none()
    return (current or 0) + 1


async def _selected_model_config(session: AsyncSession, *, operation: str) -> ModelConfigRow:
    """当前选定模型配置（含 API Key 与外发确认）；面试任务族共享校验。"""
    selected = (
        await session.execute(select(ModelConfigRow).where(ModelConfigRow.is_selected.is_(True)))
    ).scalar_one_or_none()
    if selected is None:
        raise HTTPException(status_code=409, detail=f"请先选择当前模型配置后再{operation}。")
    if not selected.api_key_ciphertext:
        raise HTTPException(status_code=409, detail="当前模型配置尚未设置 API Key，请补充密钥后再操作。")
    if selected.consented_base_url != selected.base_url:
        raise HTTPException(status_code=409, detail="当前模型服务地址尚未确认简历外发，请重新预览并确认后再操作。")
    return selected


@app.post("/api/interview-records/{record_id}/questions/{question_id}/regenerate")
async def regenerate_interview_question(record_id: str, question_id: int) -> dict[str, Any]:
    """单题重生成（AC6）：以记录固定的输入快照创建新任务；成功后产生新候选版本，
    不改写用户编辑、不切换当前版本。"""
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        slot = await _load_interview_question(session, record_id, question_id)
        if slot.deleted:
            raise HTTPException(status_code=409, detail="题目已删除，请先恢复后再重新生成。")
        config = await _selected_model_config(session, operation="重新生成题目")
        # AC5：单题重生成也是新 AI 任务，要求连通性测试成功
        require_connectivity_for_new_tasks(config)
        params = json.loads(record.generation_params or "{}")
        params["mode"] = "single_question"
        params["record_id"] = record.id
        params["question_id"] = slot.id
        job_target_id: int | None = None
        if record.target_snapshot:
            try:
                job_target_id = json.loads(record.target_snapshot).get("id")
            except (TypeError, ValueError):
                job_target_id = None
        task_id = uuid.uuid4().hex
        task = GenerationTaskRow(
            id=task_id,
            task_type="interview_preparation",
            resume_id=record.resume_id,
            raw_revision=record.raw_revision,
            config_id=config.id,
            config_revision=config.config_revision,
            # 固定输入快照：单题重生成重放记录创建时的外发内容（V1 语义）
            input_snapshot=record.input_snapshot,
            operation_params=json.dumps(params, ensure_ascii=False),
            job_target_id=job_target_id,
        )
        session.add(task)
        await session.commit()
        snapshot = json.loads(record.input_snapshot or "{}")
        return {
            "task_id": task_id,
            "status": "created",
            "question_id": slot.id,
            "input_snapshot": snapshot,
            "final_text": snapshot.get("final_text"),
            "service": config.base_url,
            "config_revision": config.config_revision,
        }


@app.post("/api/interview-records/{record_id}/questions/{question_id}/edit")
async def edit_interview_question(
    record_id: str, question_id: int, payload: InterviewQuestionEditInput
) -> dict[str, Any]:
    """编辑题目（AC7/AC8）：生成 user_edit 版本并设为当前；原始模型版本与输入快照不变。"""
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        slot = await _load_interview_question(session, record_id, question_id)
        if slot.deleted:
            raise HTTPException(status_code=409, detail="题目已删除，请先恢复后再编辑。")
        if slot.current_version_id is None:
            raise HTTPException(status_code=409, detail="当前没有可编辑的题目版本。")
        provided = payload.model_fields_set
        if not provided:
            raise HTTPException(status_code=422, detail="没有需要保存的修改。")
        base_version = await session.get(InterviewQuestionVersionRow, slot.current_version_id)
        if base_version is None:
            raise HTTPException(status_code=409, detail="当前题目版本不存在，请刷新后重试。")
        content = interview_question_content(base_version)
        if "question" in provided:
            question_text = (payload.question or "").strip()
            if not question_text:
                raise HTTPException(status_code=422, detail="题干不能为空。")
            content["question"] = question_text
        if "star_points" in provided:
            points = payload.star_points
            if points is None or not all(isinstance(point, str) for point in points):
                raise HTTPException(status_code=422, detail="STAR 要点必须是文本列表。")
            content["star_points"] = points
        if "reference_answer" in provided:
            answer = (payload.reference_answer or "").strip()
            if not answer:
                raise HTTPException(status_code=422, detail="参考回答不能为空。")
            content["reference_answer"] = answer
        restore_state = {
            "question_id": slot.id,
            "deleted": slot.deleted,
            "current_version_id": slot.current_version_id,
        }
        version = InterviewQuestionVersionRow(
            question_id=slot.id,
            seq=await next_interview_version_seq(session, slot.id),
            source="user_edit",
            content=json.dumps(content, ensure_ascii=False),
        )
        session.add(version)
        await session.flush()
        slot.current_version_id = version.id
        add_interview_history(
            session,
            record.id,
            question_id=slot.id,
            action="edit_question",
            summary=f"编辑题目：{str(content.get('question') or '')[:40]}",
            restore_state=restore_state,
        )
        await session.commit()
        await session.refresh(slot)
        return {"question": await serialize_interview_question(session, slot)}


@app.post("/api/interview-records/{record_id}/questions/{question_id}/delete")
async def delete_interview_question(record_id: str, question_id: int) -> dict[str, Any]:
    """删除题目（AC7）：软删除并留历史，可经历史恢复。"""
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        slot = await _load_interview_question(session, record_id, question_id)
        if slot.deleted:
            raise HTTPException(status_code=409, detail="题目已删除。")
        restore_state = {
            "question_id": slot.id,
            "deleted": False,
            "current_version_id": slot.current_version_id,
        }
        slot.deleted = True
        add_interview_history(
            session,
            record.id,
            question_id=slot.id,
            action="delete_question",
            summary="删除题目",
            restore_state=restore_state,
        )
        await session.commit()
        await session.refresh(slot)
        return {"question": await serialize_interview_question(session, slot)}


@app.post("/api/interview-records/{record_id}/questions/{question_id}/versions/{version_id}/select")
async def select_interview_question_version(record_id: str, question_id: int, version_id: int) -> dict[str, Any]:
    """选择当前题目版本（AC7）：复制与导出以选定版本为准；切换留历史可回放。"""
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        slot = await _load_interview_question(session, record_id, question_id)
        version = await session.get(InterviewQuestionVersionRow, version_id)
        if version is None or version.question_id != slot.id:
            raise HTTPException(status_code=404, detail="题目版本不存在。")
        if slot.current_version_id == version.id:
            return {"question": await serialize_interview_question(session, slot)}
        restore_state = {
            "question_id": slot.id,
            "deleted": slot.deleted,
            "current_version_id": slot.current_version_id,
        }
        slot.current_version_id = version.id
        add_interview_history(
            session,
            record.id,
            question_id=slot.id,
            action="select_version",
            summary=f"选择题目版本 v{version.seq}",
            restore_state=restore_state,
        )
        await session.commit()
        await session.refresh(slot)
        return {"question": await serialize_interview_question(session, slot)}


@app.get("/api/interview-records/{record_id}/history")
async def list_interview_record_history(record_id: str) -> dict[str, Any]:
    """编辑历史列表（按时间正序）：编辑/删除/选择/恢复/改建议逐条可查。"""
    async with SessionFactory() as session:
        await _load_interview_record(session, record_id)
        entries = (
            (
                await session.execute(
                    select(InterviewEditHistoryRow)
                    .where(InterviewEditHistoryRow.record_id == record_id)
                    .order_by(InterviewEditHistoryRow.id.asc())
                )
            )
            .scalars()
            .all()
        )
        return {
            "history": [
                {
                    "id": entry.id,
                    "question_id": entry.question_id,
                    "action": entry.action,
                    "summary": entry.summary,
                    "created_at": entry.created_at,
                }
                for entry in entries
            ]
        }


@app.post("/api/interview-records/{record_id}/history/{history_id}/restore")
async def restore_interview_record_history(record_id: str, history_id: int) -> dict[str, Any]:
    """恢复历史状态（AC7）：整体回放该条历史的 restore_state；恢复动作自身留痕可撤销。"""
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        entry = await session.get(InterviewEditHistoryRow, history_id)
        if entry is None or entry.record_id != record_id:
            raise HTTPException(status_code=404, detail="编辑历史不存在。")
        try:
            state = json.loads(entry.restore_state)
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=409, detail="该历史条目不可恢复。") from error

        if "advice" in state:
            undo_state: dict[str, Any] = {"advice": record.advice_current}
            record.advice_current = state.get("advice")
            summary = "恢复准备建议"
            question_id: int | None = None
        else:
            slot = await session.get(InterviewQuestionRow, state.get("question_id"))
            if slot is None or slot.record_id != record.id:
                raise HTTPException(status_code=404, detail="历史关联的题目不存在。")
            undo_state = {
                "question_id": slot.id,
                "deleted": slot.deleted,
                "current_version_id": slot.current_version_id,
            }
            if "deleted" in state:
                slot.deleted = bool(state["deleted"])
            if state.get("current_version_id") is not None:
                version = await session.get(InterviewQuestionVersionRow, state["current_version_id"])
                if version is None or version.question_id != slot.id:
                    raise HTTPException(status_code=409, detail="历史关联的题目版本不存在。")
                slot.current_version_id = version.id
            summary = f"恢复历史记录 #{entry.id}"
            question_id = slot.id
        add_interview_history(
            session,
            record.id,
            question_id=question_id,
            action="restore",
            summary=summary,
            restore_state=undo_state,
        )
        await session.commit()
        return {"restored": True}


@app.patch("/api/interview-records/{record_id}")
async def update_interview_record_status(record_id: str, payload: InterviewRecordStatusInput) -> dict[str, Any]:
    """设置准备进度状态（AC7）：生成中/待整理/已准备，由用户管理。"""
    if payload.status not in INTERVIEW_RECORD_STATUSES:
        raise HTTPException(
            status_code=422,
            detail="状态无效：仅支持 生成中、待整理、已准备。",
        )
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        record.status = payload.status
        await session.commit()
        await session.refresh(record)
        version = await session.get(ResumeVersionRow, record.resume_id)
        _, target = await _interview_context_for_stale(session, record)
        return {
            "record": serialize_interview_record(
                record,
                resume_name=version.name if version else None,
                current_raw_revision=version.raw_revision if version else None,
                current_structure_revision=version.structure_revision if version else None,
                current_target=target,
            )
        }


@app.post("/api/interview-records/{record_id}/advice")
async def edit_interview_advice(record_id: str, payload: InterviewAdviceInput) -> dict[str, Any]:
    """编辑准备建议（AC7/AC8）：只改 advice_current；原始模型建议不可变，历史可恢复。"""
    advice = payload.advice.strip()
    if not advice:
        raise HTTPException(status_code=422, detail="准备建议不能为空。")
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        undo_state = {"advice": record.advice_current}
        record.advice_current = advice
        add_interview_history(
            session,
            record.id,
            question_id=None,
            action="edit_advice",
            summary="编辑准备建议",
            restore_state=undo_state,
        )
        await session.commit()
        return {"advice_original": record.advice_original, "advice_current": record.advice_current}


async def _persist_interview_single_success(
    session: AsyncSession,
    task: GenerationTaskRow,
    operation_params: dict[str, Any],
    interview: dict[str, Any],
) -> None:
    """单题重生成成功：在原题槽位追加 model 候选版本，不切换当前版本（AC6）。"""
    record = await session.get(InterviewRecordRow, operation_params.get("record_id") or "")
    if record is None:
        raise ValueError("面试记录已删除，无法关联面试结果")
    slot = await session.get(InterviewQuestionRow, operation_params.get("question_id") or 0)
    if slot is None or slot.record_id != record.id:
        raise ValueError("题目不存在，无法关联面试结果")
    if slot.deleted:
        raise ValueError("题目已删除，无法写入新版本")
    item = interview["questions"][0]
    version = InterviewQuestionVersionRow(
        question_id=slot.id,
        seq=await next_interview_version_seq(session, slot.id),
        source="model",
        content=json.dumps(
            {
                "question": item["question"],
                "star_points": item["star_points"],
                "reference_answer": item["reference_answer"],
                "needs_more_info": item.get("needs_more_info", False),
            },
            ensure_ascii=False,
        ),
    )
    session.add(version)
    await session.flush()
    # 刻意不改 slot.current_version_id：候选须由用户显式选择，不覆盖用户编辑
    set_task_status(task, "succeeded")
    task.output_text = None
    task.record_json = json.dumps(
        {
            "type": "interview_question",
            "record_id": record.id,
            "question_id": slot.id,
            "version_id": version.id,
        },
        ensure_ascii=False,
    )


class InterviewHandbookExportPayload(BaseModel):
    """导出面试手册（AC9）：选定题目 + 必要标识；txt/md/pdf/word 四格式。"""

    record_id: str
    format: Literal["txt", "md", "pdf", "docx"]
    question_ids: list[int] | None = None
    # 用户可取消来源管理字段（spec「导出前显示来源…可取消」）；正文占位不隐藏
    include_source_meta: bool = True


@app.post("/api/exports/interview-handbook")
async def export_interview_handbook(payload: InterviewHandbookExportPayload) -> Response:
    """导出选定面试内容为纯文本 / Markdown / PDF / Word。

    只包含选定（未删除）题目的当前版本内容与必要标识；删除的题目、未选中的
    题目与输入快照都不进入导出文件。
    """
    async with SessionFactory() as session:
        record = await session.get(InterviewRecordRow, payload.record_id)
        if record is None:
            raise HTTPException(status_code=404, detail="面试准备记录不存在。")
        questions = await interview_questions_of(session, record.id)
        selected = [question for question in questions if not question["deleted"]]
        if payload.question_ids is not None:
            wanted = set(payload.question_ids)
            selected = [question for question in selected if question["id"] in wanted]
        version = await session.get(ResumeVersionRow, record.resume_id)
        target_label: str | None = None
        if record.target_snapshot:
            try:
                target = json.loads(record.target_snapshot)
            except (TypeError, ValueError):
                target = {}
            position = str(target.get("position_name") or "").strip()
            company = str(target.get("company") or "").strip()
            if position and company:
                target_label = f"{position}（{company}）"
            elif position or company:
                target_label = position or company
        export_questions = []
        for question in selected:
            content = question["current_version"]["content"] if question.get("current_version") else {}
            export_questions.append(
                {
                    "category_label": question["category_label"],
                    "question": content.get("question") or "",
                    "star_points": content.get("star_points") or [],
                    "reference_answer": content.get("reference_answer") or "",
                    "needs_more_info": content.get("needs_more_info", False),
                }
            )
        blocks = interview_handbook_blocks(
            source_label="面试准备记录",
            resume_name=version.name if version else "（已删除的简历版本）",
            status_label=INTERVIEW_STATUS_LABELS.get(record.status, record.status),
            target_label=target_label,
            created_at=record.created_at,
            questions=export_questions,
            advice=record.advice_current,
            include_source_meta=payload.include_source_meta,
        )
    filename = f"offresume-interview-{record.id[:8]}"
    if payload.format in {"txt", "md"}:
        text = blocks_to_text(blocks) if payload.format == "txt" else blocks_to_markdown(blocks)
        media_type = "text/plain" if payload.format == "txt" else "text/markdown"
        return Response(
            content=text.encode("utf-8"),
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}.{payload.format}"'},
        )
    data = build_document(payload.format, blocks)
    media_type = (
        "application/pdf"
        if payload.format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}.{payload.format}"'},
    )


@app.delete("/api/interview-records/{record_id}")
async def delete_interview_record(record_id: str) -> dict[str, Any]:
    """删除面试记录（AC10）：题目版本、编辑历史、输入快照与档案引用一并删除。"""
    async with SessionFactory() as session:
        record = await _load_interview_record(session, record_id)
        slot_ids = (
            (await session.execute(select(InterviewQuestionRow.id).where(InterviewQuestionRow.record_id == record_id)))
            .scalars()
            .all()
        )
        if slot_ids:
            await session.execute(
                delete(InterviewQuestionVersionRow).where(InterviewQuestionVersionRow.question_id.in_(slot_ids))
            )
            await session.execute(delete(InterviewQuestionRow).where(InterviewQuestionRow.id.in_(slot_ids)))
        await session.execute(delete(InterviewEditHistoryRow).where(InterviewEditHistoryRow.record_id == record_id))
        await session.execute(
            delete(CareerEntryReferenceRow).where(
                CareerEntryReferenceRow.ref_kind == "generation_record",
                CareerEntryReferenceRow.ref_id == record_id,
            )
        )
        await session.delete(record)
        await session.commit()
        return {"deleted": True}
