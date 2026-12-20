"""ATS 文本适配度本地规则（工单 11）。

纯本地、确定性：不调用模型、不访问网络、不读数据库。输入只有当前结构化
简历的模块/条目与未识别内容——原始简历文本（rawText）永远不进入本模块，
检测结果中也不得出现原文。

四维（GLOSSARY / V1 规格）：格式规范、章节标题、字体与布局、特殊元素。
逐项给分（0/100，无法检测为 None）与依据；维度分 = 该维度可检测项的算术
平均（保留 1 位小数）；总分 = 可检测维度分的算术平均。无法检测项既不计
零分也不视为通过；不设通过线或等级。

纯文本来源下，字体与布局维度整体、以及图片/表格/文本框项无法检测；
可检测的文本问题由本地规则生成逐单元整改建议（章节命名 / 时间格式 /
联系方式格式 / Markdown 残留 / 表情符号），每个写回单元至多一条建议，
同一单元的多个修复按固定顺序组合为一次最终文本。未识别内容参与检查并
给出依据，但永远不是写回单元。
"""

from __future__ import annotations

import re
from typing import Any, Mapping

# 与 main.LABELS 保持一致（test_ats_rules_contract 有同步护栏测试）
STANDARD_TITLES: dict[str, str] = {
    "personal_info": "个人基础信息",
    "education": "教育经历",
    "work_experience": "工作经历",
    "project_experience": "项目经历",
    "skills": "技能清单",
    "self_evaluation": "自我评价",
}

SOURCE_LABEL = "当前结构化简历 + 未识别内容"
UNRECOGNIZED_LABEL = "未识别内容"

KIND_TITLES: dict[str, str] = {
    "section_naming": "规范章节命名",
    "time_format": "统一时间格式",
    "contact_format": "规范联系方式格式",
    "plain_markup": "清理 Markdown 标记",
    "special_symbols": "移除表情与装饰符号",
}

# 文本修复的应用顺序（_FIXES）：同单元多修复按此顺序组合，kinds 也按此顺序

# 日期：年份限 1xxx/2xxx，月份限 01-12 且后随非数字（避免吞掉 "2018-2022" 年份区间
# 与电话号中的数字段），规范形为 YYYY.MM（可带 .DD）
_DATE_RE = re.compile(
    r"([12]\d{3})([./\-年])(0?[1-9]|1[0-2])(?!\d)月?(?:[./\-](0?[1-9]|[12]\d|3[01])(?!\d)日?)?"
)
# 手机号：11 位（或 +86 + 11 位），数字间仅允许单个空格/点/短横分隔
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[\s.-]*)?1[3-9]\d(?:[\s.-]?\d){8}(?!\d)")
_MARKUP_RE = re.compile(r"\*\*|`[^`]*`|~~[^~]*~~|\[[^\]]*\]\([^)]*\)")
_SYMBOL_RE = re.compile(
    r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F→←↑↓★☆✦✧✨⚡❄♥❤♦♠♣]"
)


def _normalize_date_match(match: re.Match[str]) -> str:
    year, _sep, month, day = match.group(1), match.group(2), match.group(3), match.group(4)
    canonical = f"{year}.{int(month):02d}"
    if day:
        canonical += f".{int(day):02d}"
    return canonical


def _phone_canonical(fragment: str) -> str | None:
    """候选片段是否为手机号；是则返回规范形（纯 11 位数字），否则 None。"""
    digits = re.sub(r"\D", "", fragment)
    if len(digits) == 11 and digits.startswith("1") and digits[1] in "3456789":
        return digits
    if len(digits) == 13 and digits.startswith("86"):
        body = digits[2:]
        if body.startswith("1") and body[1] in "3456789":
            return body
    return None


def _normalize_dates(text: str) -> tuple[str, list[str]]:
    fragments: list[str] = []

    def repl(match: re.Match[str]) -> str:
        canonical = _normalize_date_match(match)
        if match.group(0) != canonical:
            fragments.append(match.group(0))
        return canonical

    return _DATE_RE.sub(repl, text), fragments


def _normalize_contact(text: str) -> tuple[str, list[str]]:
    fragments: list[str] = []

    def repl(match: re.Match[str]) -> str:
        canonical = _phone_canonical(match.group(0))
        if canonical is None:
            return match.group(0)
        if match.group(0) != canonical:
            fragments.append(match.group(0))
            return canonical
        return match.group(0)

    return _PHONE_RE.sub(repl, text), fragments


def _strip_markup(text: str) -> tuple[str, list[str]]:
    fragments: list[str] = []

    def repl(match: re.Match[str]) -> str:
        fragments.append(match.group(0))
        value = match.group(0)
        if value.startswith("**"):
            return ""
        if value.startswith("`"):
            return value[1:-1]
        if value.startswith("~~"):
            return value[2:-2]
        # Markdown 链接 [文字](地址) → 文字
        return value[1 : value.index("](")]

    return _MARKUP_RE.sub(repl, text), fragments


def _strip_symbols(text: str) -> tuple[str, list[str]]:
    fragments: list[str] = []

    def repl(match: re.Match[str]) -> str:
        fragments.append(match.group(0))
        return ""

    return _SYMBOL_RE.sub(repl, text), fragments


_FIXES: tuple[tuple[str, Any], ...] = (
    ("time_format", _normalize_dates),
    ("contact_format", _normalize_contact),
    ("plain_markup", _strip_markup),
    ("special_symbols", _strip_symbols),
)


def _location(section_type: str, entry_index: int | None) -> str:
    label = STANDARD_TITLES.get(section_type, section_type)
    if entry_index is None:
        return f"〈{label}〉"
    return f"〈{label}〉条目 {entry_index + 1}"


def _scan_text_items(
    entries: list[tuple[str, str]], unrecognized: list[str]
) -> dict[str, list[str]]:
    """扫描所有文本检查项，返回 item_key → 依据行（已按出现顺序去重）。"""
    evidence: dict[str, list[str]] = {
        "time_format": [],
        "contact_format": [],
        "plain_markup": [],
        "special_symbols": [],
    }
    # entries: (location, text)；未识别内容单独加前缀
    located: list[tuple[str, str]] = list(entries)
    for fragment in unrecognized:
        if fragment and fragment.strip():
            located.append((UNRECOGNIZED_LABEL, fragment))

    for location, text in located:
        _fixed, date_frags = _normalize_dates(str(text))
        for frag in date_frags:
            line = f"{location}：{frag}"
            if line not in evidence["time_format"]:
                evidence["time_format"].append(line)
        _fixed, phone_frags = _normalize_contact(str(text))
        for frag in phone_frags:
            line = f"{location}：{frag}"
            if line not in evidence["contact_format"]:
                evidence["contact_format"].append(line)
        _fixed, markup_frags = _strip_markup(str(text))
        for frag in markup_frags:
            line = f"{location}：{frag}"
            if line not in evidence["plain_markup"]:
                evidence["plain_markup"].append(line)
        _fixed, symbol_frags = _strip_symbols(str(text))
        for frag in symbol_frags:
            line = f"{location}：{frag}"
            if line not in evidence["special_symbols"]:
                evidence["special_symbols"].append(line)
    return evidence


def _unrecognized_key_hits(unrecognized: list[str]) -> set[str]:
    keys: set[str] = set()
    for fragment in unrecognized:
        if not fragment or not fragment.strip():
            continue
        if _normalize_dates(fragment)[1]:
            keys.add("time_format")
        if _normalize_contact(fragment)[1]:
            keys.add("contact_format")
        if _strip_markup(fragment)[1]:
            keys.add("plain_markup")
        if _strip_symbols(fragment)[1]:
            keys.add("special_symbols")
    return keys


def _detectable_item(key: str, title: str, *, pass_evidence: str, evidence: list[str]) -> dict[str, Any]:
    return {
        "key": key,
        "title": title,
        "status": "detectable",
        "score": 100 if not evidence else 0,
        "evidence": evidence if evidence else [pass_evidence],
        "guidance": None,
    }


def _undetectable_item(key: str, title: str, guidance: str) -> dict[str, Any]:
    return {
        "key": key,
        "title": title,
        "status": "undetectable",
        "score": None,
        "evidence": ["文本来源不含该维度信息，无法检测"],
        "guidance": guidance,
    }


def _build_remediations(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """逐写回单元生成整改建议：章节标题一条、条目一条（组合全部文本修复）。"""
    remediations: list[dict[str, Any]] = []
    for section in sections:
        section_type = str(section.get("type") or "")
        if section_type not in STANDARD_TITLES:
            continue
        canonical = STANDARD_TITLES[section_type]
        title = str(section.get("title") or "").strip()
        if title != canonical:
            remediations.append(
                {
                    "id": f"rm:{section_type}:title",
                    "kinds": ["section_naming"],
                    "title": KIND_TITLES["section_naming"],
                    "location": _location(section_type, None),
                    "target": {"section_type": section_type, "field": "title", "entry_index": None},
                    "original_text": title,
                    "proposed_text": canonical,
                }
            )
        for index, entry in enumerate(section.get("entries") or []):
            original = str(entry or "")
            if not original.strip():
                continue
            # 逐个修复按固定顺序应用，只有确实改变当前文本的修复计入 kinds
            current = original
            kinds: list[str] = []
            for kind, fix in _FIXES:
                before = current
                current, _frags = fix(current)
                if current != before:
                    kinds.append(kind)
            if not kinds:
                continue
            remediations.append(
                {
                    "id": f"rm:{section_type}:entry:{index}",
                    "kinds": kinds,
                    "title": "、".join(KIND_TITLES[kind] for kind in kinds),
                    "location": _location(section_type, index),
                    "target": {
                        "section_type": section_type,
                        "field": "entry",
                        "entry_index": index,
                    },
                    "original_text": original,
                    "proposed_text": current,
                }
            )
    return remediations


def analyze_text_ats(parsed: Mapping[str, Any]) -> dict[str, Any]:
    """当前结构化简历 + 未识别内容 → ATS 四维文本检测结果（确定性）。"""
    sections = [s for s in (parsed.get("sections") or []) if isinstance(s, Mapping)]
    unrecognized = [str(s) for s in (parsed.get("unrecognizedSegments") or [])]

    located_entries: list[tuple[str, str]] = []
    for section in sections:
        section_type = str(section.get("type") or "")
        for index, entry in enumerate(section.get("entries") or []):
            if entry and str(entry).strip():
                located_entries.append((_location(section_type, index), str(entry)))
    scan = _scan_text_items(located_entries, unrecognized)
    unrecognized_hits = _unrecognized_key_hits(unrecognized)

    # 章节标题检查
    standard_evidence: list[str] = []
    for section in sections:
        section_type = str(section.get("type") or "")
        if section_type not in STANDARD_TITLES:
            continue
        canonical = STANDARD_TITLES[section_type]
        title = str(section.get("title") or "").strip()
        if title != canonical:
            display = title if title else "（空标题）"
            standard_evidence.append(f"〈{display}〉应使用标准名「{canonical}」")
    section_types = {str(s.get("type") or "") for s in sections}
    core_evidence: list[str] = []
    for required in ("work_experience", "education"):
        if required not in section_types:
            core_evidence.append(f"缺少〈{STANDARD_TITLES[required]}〉章节")

    format_items = [
        _detectable_item(
            "time_format",
            "时间格式规范",
            pass_evidence="所有日期均为 YYYY.MM 格式",
            evidence=scan["time_format"],
        ),
        _detectable_item(
            "contact_format",
            "联系方式格式规范",
            pass_evidence="联系方式均为可识别的标准格式",
            evidence=scan["contact_format"],
        ),
        _detectable_item(
            "plain_markup",
            "正文无 Markdown 标记残留",
            pass_evidence="未发现 Markdown 标记残留",
            evidence=scan["plain_markup"],
        ),
    ]
    heading_items = [
        _detectable_item(
            "standard_titles",
            "章节使用标准命名",
            pass_evidence="全部章节使用标准命名",
            evidence=standard_evidence,
        ),
        _detectable_item(
            "core_sections",
            "核心章节齐全",
            pass_evidence="核心章节齐全",
            evidence=core_evidence,
        ),
    ]
    font_items = [
        _undetectable_item(
            "font_family",
            "字体统一可读",
            "文本模式无法检测字体：请在保留源文件或提供版式来源后重新检测，并人工确认全文使用常见可读字体。",
        ),
        _undetectable_item(
            "font_size",
            "字号层次清晰",
            "文本模式无法检测字号：请在源文件中确认标题与正文字号有清晰层次、正文不小于 10.5 磅。",
        ),
        _undetectable_item(
            "single_column",
            "单栏标准布局",
            "文本模式无法检测版式：请在源文件中确认使用单栏布局、无分栏与文本框环绕。",
        ),
    ]
    special_items = [
        _undetectable_item(
            "images",
            "图片不影响解析",
            "文本模式无法检测图片：请在源文件中检查照片/图标等图片，非必要不放图片，或提供版式来源后重新检测。",
        ),
        _undetectable_item(
            "tables",
            "表格可被线性解析",
            "文本模式无法检测表格：请在源文件中检查表格，ATS 难以解析表格，建议改为纯文本条目。",
        ),
        _undetectable_item(
            "text_boxes",
            "无文本框与图形元素",
            "文本模式无法检测文本框与图形：请在源文件中检查文本框、时间线等图形元素，建议改为标准段落。",
        ),
        _detectable_item(
            "special_symbols",
            "正文无表情与装饰符号",
            pass_evidence="未发现表情或装饰符号",
            evidence=scan["special_symbols"],
        ),
    ]

    dimensions: list[dict[str, Any]] = []
    for key, title, items in (
        ("format_standards", "格式规范", format_items),
        ("section_headings", "章节标题", heading_items),
        ("font_layout", "字体与布局", font_items),
        ("special_elements", "特殊元素", special_items),
    ):
        detectable = [i for i in items if i["status"] == "detectable"]
        if detectable:
            score = round(sum(int(i["score"]) for i in detectable) / len(detectable), 1)
            status = "detectable"
        else:
            score = None
            status = "undetectable"
        dimensions.append(
            {
                "key": key,
                "title": title,
                "status": status,
                "score": score,
                "coverage": {"detectable": len(detectable), "total": len(items)},
                "items": items,
            }
        )

    detectable_dimensions = [d for d in dimensions if d["status"] == "detectable"]
    composite_score = (
        round(sum(float(d["score"]) for d in detectable_dimensions) / len(detectable_dimensions), 1)
        if detectable_dimensions
        else None
    )
    all_items = [i for d in dimensions for i in d["items"]]
    return {
        "source": {"kind": "text_only", "label": SOURCE_LABEL},
        "dimensions": dimensions,
        "composite": {
            "score": composite_score,
            "basis": "detectable_dimensions_mean",
            "detectable_dimensions": len(detectable_dimensions),
            "total_dimensions": len(dimensions),
        },
        "coverage": {
            "dimensions_detectable": len(detectable_dimensions),
            "dimensions_total": len(dimensions),
            "items_detectable": sum(1 for i in all_items if i["status"] == "detectable"),
            "items_total": len(all_items),
        },
        "remediations": _build_remediations(sections),
        "unrecognized_offenses": sorted(unrecognized_hits),
    }
