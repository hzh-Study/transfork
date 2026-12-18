from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import String, Text, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume?charset=utf8mb4",
)
engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class ResumeRow(Base):
    __tablename__ = "current_resume"

    id: Mapped[int] = mapped_column(primary_key=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    parse_status: Mapped[str] = mapped_column(String(24), nullable=False, default="not_parsed")
    parse_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_revision: Mapped[int] = mapped_column(default=1, nullable=False)
    structure_revision: Mapped[int] = mapped_column(default=1, nullable=False)
    parsed_from_raw_revision: Mapped[int] = mapped_column(default=0, nullable=False)


class RawResumeInput(BaseModel):
    raw_text: str = Field(max_length=100_000)
    raw_revision: int | None = None
    structure_revision: int | None = None
    staged_import: bool = False


class StructuredResumeInput(BaseModel):
    sections: list[dict[str, Any]]
    raw_revision: int
    structure_revision: int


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


def serialize(row: ResumeRow) -> dict[str, Any]:
    parsed = json.loads(row.parsed_json) if row.parsed_json else {
        "rawText": row.raw_text,
        "sections": [],
        "unrecognizedSegments": [row.raw_text.strip()] if row.raw_text.strip() else [],
    }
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


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        columns = await connection.exec_driver_sql("SHOW COLUMNS FROM current_resume")
        existing_columns = {row[0] for row in columns.fetchall()}
        defaults = {"raw_revision": 1, "structure_revision": 0, "parsed_from_raw_revision": 0}
        for name, default in defaults.items():
            if name not in existing_columns:
                await connection.exec_driver_sql(
                    f"ALTER TABLE current_resume ADD COLUMN {name} INT NOT NULL DEFAULT {default}"
                )
        await connection.exec_driver_sql(
            "UPDATE current_resume SET parsed_from_raw_revision = raw_revision "
            "WHERE parse_status = 'parsed' AND parsed_json IS NOT NULL"
        )
        await connection.exec_driver_sql(
            "UPDATE current_resume SET structure_revision = 0, parsed_from_raw_revision = 0 "
            "WHERE parse_status != 'parsed' AND parsed_json IS NULL"
        )
    yield
    await engine.dispose()


app = FastAPI(title="OffResume API", lifespan=lifespan)


async def current_row(session: AsyncSession) -> ResumeRow | None:
    result = await session.execute(select(ResumeRow).where(ResumeRow.id == 1))
    return result.scalar_one_or_none()


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/resume/current")
async def get_current_resume() -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await current_row(session)
        return {"resume": serialize(row) if row else None}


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
        row = await current_row(session)
        if row is None:
            row = ResumeRow(id=1, raw_text=payload.raw_text, parsed_json=None, parse_status="parse_failed", raw_revision=1, structure_revision=0, parsed_from_raw_revision=0)
            session.add(row)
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
        await session.commit()
        await session.refresh(row)
        return {"resume": serialize(row)}


@app.put("/api/resume/current/source")
async def save_source_text(payload: RawResumeInput) -> dict[str, Any]:
    if not payload.raw_text.strip():
        raise HTTPException(status_code=422, detail="简历内容不能为空")
    async with SessionFactory() as session:
        row = await current_row(session)
        if row is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的简历")
        if row.raw_text != payload.raw_text:
            row.raw_text = payload.raw_text
            row.raw_revision += 1
            row.parse_status = "not_parsed"
            row.parse_error = None
        await session.commit()
        return {"resume": serialize(row)}


@app.put("/api/resume/current/structured")
async def save_structured_resume(payload: StructuredResumeInput) -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await current_row(session)
        if row is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的简历")
        if row.raw_revision != payload.raw_revision or row.structure_revision != payload.structure_revision:
            raise HTTPException(status_code=409, detail="简历内容已在其他位置修改，请刷新后重试。")
        if row.parsed_from_raw_revision != row.raw_revision:
            raise HTTPException(status_code=409, detail="原始简历文本已修改，过期结构化内容不可编辑。")
        parsed = json.loads(row.parsed_json or "{}")
        parsed["sections"] = payload.sections
        row.parsed_json = json.dumps(parsed, ensure_ascii=False)
        row.structure_revision += 1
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
        row = await current_row(session)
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
        row = await current_row(session)
        if row is None:
            row = ResumeRow(id=1, raw_text=payload.raw_text, parsed_json=json.dumps(parsed, ensure_ascii=False), parse_status="parsed", raw_revision=1, structure_revision=1, parsed_from_raw_revision=1)
            session.add(row)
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
        await session.commit()
        await session.refresh(row)
        return {"resume": serialize(row)}


@app.post("/api/resume/current/parse")
async def retry_parse_current_resume() -> dict[str, Any]:
    async with SessionFactory() as session:
        row = await current_row(session)
        if row is None:
            raise HTTPException(status_code=404, detail="当前没有已保存的原始简历文本")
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
        await session.commit()
        return {"resume": serialize(row)}
