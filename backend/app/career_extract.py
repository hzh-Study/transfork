"""从当前有效结构化简历与未识别内容本地提取档案候选（工单 05）。

纯函数、确定性、完全本地：不碰数据库、不发 HTTP、不调用模型服务。
输入是解析快照（{"sections": [...], "unrecognizedSegments": [...]}，
与风险检测的输入快照同构），输出是候选字典列表（不含 id/state/时间戳，
落库与序列化由 main.py 负责）。

归类规则：
- 工作经历/项目经历/教育培训 → 对应档案主类型，逐条做本地启发式拆分
  （标题、组织或学校、时间范围、正文），用户确认前可再编辑；
- 技能清单按行拆成多条技能候选；
- 自我评价（结构化但无档案主类型）与全部未识别内容 → 未归类候选，
  只携带候选正文（entry_type=None），由用户指定主类型后才能确认；
- 个人信息不进入候选（身份信息只由用户手动维护，见 spec 身份资料）。
"""

from __future__ import annotations

import re
from typing import Any

# 档案六主类型（与 main.CAREER_ENTRY_TYPES 一致；此处独立声明避免循环导入，
# test_profile_extract 的分组断言是两边不漂移的护栏）
CAREER_ENTRY_TYPES = ("work_experience", "project_experience", "skill", "certificate", "award", "education")

# 时间范围：2021.03 - 2023.06 / 2021年3月-2023年6月 / 2021.03-至今
_RANGE_RE = re.compile(
    r"(?P<y1>\d{4})\s*[./\-年]\s*(?P<m1>\d{1,2})\s*月?\s*"
    r"[-–~至]\s*"
    r"(?:(?P<y2>\d{4})\s*[./\-年]\s*(?P<m2>\d{1,2})\s*月?|至今|现在)"
)
# 标题行内的组织/职位分隔：星河科技｜后端工程师
_ORG_SPLIT_RE = re.compile(r"[｜|]")
# 行首列表符号
_BULLET_RE = re.compile(r"^[-*+•]\s*")


def parse_time_range(line: str) -> tuple[str | None, str | None]:
    """从一行文本抽出 (time_start, time_end)，格式 YYYY-MM；无范围或开放结尾为 None。"""
    match = _RANGE_RE.search(line)
    if not match:
        return None, None
    start = f"{match.group('y1')}-{int(match.group('m1')):02d}"
    if match.group("y2"):
        end = f"{match.group('y2')}-{int(match.group('m2')):02d}"
    else:
        end = None
    return start, end


def _strip_dates(line: str) -> str:
    return _RANGE_RE.sub("", line).strip().strip("-–~至 ,，").strip()


def _split_title_org(line: str) -> tuple[str | None, str | None]:
    parts = _ORG_SPLIT_RE.split(line, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[1].strip(), parts[0].strip()
    return line.strip() or None, None


def _parse_block(entry_text: str) -> dict[str, Any]:
    """工作/项目/教育整块文本 → 标题、组织或学校、时间范围与正文。"""
    lines = [line.strip() for line in entry_text.split("\n") if line.strip()]
    if not lines:
        return {"title": None, "org": None, "time_start": None, "time_end": None, "body": None}
    time_start: str | None = None
    time_end: str | None = None
    title_index = None
    for index, line in enumerate(lines):
        start, end = parse_time_range(line)
        if start and time_start is None:
            time_start, time_end = start, end
        if title_index is None and not start:
            title_index = index
    if title_index is None:
        # 整块都带日期（如教育单行）：去掉日期后的剩余文本作标题
        title_index = 0
        lines[0] = _strip_dates(lines[0]) or lines[0]
    title, org = _split_title_org(lines[title_index])
    body_lines = [line for index, line in enumerate(lines) if index != title_index]
    return {
        "title": title,
        "org": org,
        "time_start": time_start,
        "time_end": time_end,
        "body": "\n".join(body_lines) or None,
    }


def _raw_candidate(origin: str, text: str) -> dict[str, Any]:
    """未归类候选：只携带候选正文，主类型由用户确认前指定。"""
    return {
        "origin": origin,
        "entry_type": None,
        "title": None,
        "body": text,
        "time_start": None,
        "time_end": None,
        "org": None,
        "tags": [],
        "source_note": None,
        "source_text": text,
    }


def _structured_candidate(entry_type: str, entry_text: str) -> dict[str, Any]:
    parsed = _parse_block(entry_text)
    return {
        "origin": "structured",
        "entry_type": entry_type,
        "source_text": entry_text,
        "tags": [],
        "source_note": None,
        **parsed,
    }


def extract_profile_candidates(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """解析快照 → 候选列表（结构化六类在前、未归类在后，保持出现顺序）。"""
    candidates: list[dict[str, Any]] = []
    sections = snapshot.get("sections") or []
    for section in sections:
        section_type = section.get("type")
        entries = [e for e in (section.get("entries") or []) if str(e).strip()]
        if section_type == "personal_info":
            continue  # 身份信息只由用户手动维护，不进职业档案
        if section_type in {"work_experience", "project_experience", "education"}:
            candidates.extend(_structured_candidate(section_type, entry) for entry in entries)
        elif section_type == "skills":
            for entry in entries:
                for line in entry.split("\n"):
                    value = _BULLET_RE.sub("", line).strip()
                    if value:
                        candidates.append(_structured_candidate("skill", value))
        elif section_type == "self_evaluation":
            text = "\n".join(entries).strip()
            if text:
                candidates.append(_raw_candidate("structured", text))
        # 其他未知模块类型：忽略（解析器当前不会产出）
    for segment in snapshot.get("unrecognizedSegments") or []:
        text = str(segment).strip()
        if text:
            candidates.append(_raw_candidate("unrecognized", text))
    return candidates
