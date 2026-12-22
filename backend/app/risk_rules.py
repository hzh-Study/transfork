"""本地风险与合规检测规则（工单 07）。

纯本地、确定性：不调用模型、不访问网络、不读数据库。输入只有当前有效
结构化简历的模块/条目与未识别内容——原始简历文本（rawText）永远不进入
本模块。六类固定规则：时间断层、经历矛盾、疑似夸大、敏感信息、
歧视性信息、缺乏佐证。

每条问题给出类别、规则版本、原文证据与位置、提示原因、适用限制、修正
建议，以及 高/中/低 等级或「无法判断」。无法判断不计入等级数量，也不
代表通过或失败。检测只依据明确日期与文本证据，不把日期缺失推断为风险。
"""

from __future__ import annotations

import re
from typing import Any, Mapping

RULE_VERSION = "risk-rules-1"

CATEGORIES: tuple[str, ...] = (
    "时间断层",
    "经历矛盾",
    "疑似夸大",
    "敏感信息",
    "歧视性信息",
    "缺乏佐证",
)

UNDECIDABLE = "无法判断"

# 空档阈值（月）：≥6 个月提示，≥12 个月升为高
GAP_WARN_MONTHS = 6
GAP_HIGH_MONTHS = 12

# 区间端点：月份精度（year, month 均给出）或仅年份（月界为 01/12）；
# 「2021.03-至今」为开放式区间；单个日期不构成区间，不参与空档计算
_RANGE_RE = re.compile(
    r"(?P<y1>[12]\d{3})(?:[./\-年]\s*(?P<m1>\d{1,2})月?)?(?:[./\-]\s*(?P<d1>\d{1,2})日?)?"
    r"\s*(?:[-–—~]|到|至)?\s*"
    r"(?:(?P<open>至今|现在)|"
    r"(?P<y2>[12]\d{3})(?:[./\-年]\s*(?P<m2>\d{1,2})月?)?(?:[./\-]\s*(?P<d2>\d{1,2})日?)?)",
    re.UNICODE,
)


def _month(year: int, month: int | None, *, lower: bool) -> int:
    if month is None:
        return year * 12 + (0 if lower else 11)
    return year * 12 + (month - 1)


class _Interval:
    """一个条目中的日期区间；端点用月份整数，年份精度用月界表达不确定度。"""

    __slots__ = ("start_min", "start_max", "end_min", "end_max", "start_text", "end_text", "ongoing", "location")

    def __init__(
        self,
        start_min: int,
        start_max: int,
        end_min: int | None,
        end_max: int | None,
        start_text: str,
        end_text: str,
        ongoing: bool,
        location: dict[str, Any],
    ) -> None:
        self.start_min = start_min
        self.start_max = start_max
        self.end_min = end_min
        self.end_max = end_max
        self.start_text = start_text
        self.end_text = end_text
        self.ongoing = ongoing
        self.location = location


def _location(section: Mapping[str, Any], entry_index: int) -> dict[str, Any]:
    return {
        "section_type": section.get("type"),
        "section_title": section.get("title"),
        "entry_index": entry_index,
    }


def _parse_entry_intervals(section: Mapping[str, Any], entry_index: int, text: str) -> list[_Interval]:
    location = _location(section, entry_index)
    intervals: list[_Interval] = []
    for match in _RANGE_RE.finditer(text):
        y1 = int(match.group("y1"))
        m1 = match.group("m1")
        start_min = _month(y1, int(m1) if m1 else None, lower=True)
        start_max = _month(y1, int(m1) if m1 else None, lower=False)
        start_text = f"{y1}.{int(m1):02d}" if m1 else str(y1)
        if match.group("open") is not None:
            intervals.append(_Interval(start_min, start_max, None, None, start_text, "至今", True, location))
            continue
        y2 = int(match.group("y2"))
        m2 = match.group("m2")
        end_min = _month(y2, int(m2) if m2 else None, lower=True)
        end_max = _month(y2, int(m2) if m2 else None, lower=False)
        end_text = f"{y2}.{int(m2):02d}" if m2 else str(y2)
        intervals.append(_Interval(start_min, start_max, end_min, end_max, start_text, end_text, False, location))
    return intervals


def _collect_intervals(snapshot: Mapping[str, Any]) -> list[_Interval]:
    intervals: list[_Interval] = []
    for section in snapshot.get("sections") or []:
        if not isinstance(section, Mapping):
            continue
        for index, entry in enumerate(section.get("entries") or []):
            if isinstance(entry, str):
                intervals.extend(_parse_entry_intervals(section, index, entry))
    intervals.sort(key=lambda item: (item.start_min, item.start_max))
    return intervals


def _interval_end_max(interval: _Interval) -> int:
    """区间最晚结束月；ongoing（至今）覆盖到无限。"""
    if interval.ongoing:
        return 10**9
    return interval.end_max if interval.end_max is not None else interval.start_max


def _gap_months(prev: _Interval, nxt: _Interval) -> tuple[int, int]:
    """前一区间结束后到后一区间开始的空档月数（最小, 最大）；重叠为 0。

    端点只有年份精度时用月界表达不确定度：最小空档 = 后最早开始 − 前最晚结束，
    最大空档 = 后最晚开始 − 前最早结束；prev 为「至今」时恒为 0。
    """
    if prev.ongoing:
        return 0, 0
    prev_end_min = prev.end_min if prev.end_min is not None else prev.start_min
    prev_end_max = prev.end_max if prev.end_max is not None else prev.start_max
    gap_smallest = max(0, nxt.start_min - prev_end_max)
    gap_largest = max(0, nxt.start_max - prev_end_min)
    return gap_smallest, gap_largest


def _time_gap_findings(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    intervals = _collect_intervals(snapshot)
    prev: _Interval | None = None
    for interval in intervals:
        if prev is not None:
            gap_smallest, gap_largest = _gap_months(prev, interval)
            if gap_smallest >= GAP_WARN_MONTHS:
                level = "高" if gap_smallest >= GAP_HIGH_MONTHS else "中"
                findings.append(
                    {
                        "category": "时间断层",
                        "rule_version": RULE_VERSION,
                        "rule_id": "time_gap",
                        "level": level,
                        "evidence": (
                            f"{prev.end_text} 结束后至 {interval.start_text} 开始，空档约 {gap_smallest} 个月"
                        ),
                        "location": interval.location,
                        "reason": "两段经历之间存在写明日期的空档，招聘方可能会询问这段时间的去向。",
                        "limits": (
                            "仅按条目中写明的起止日期计算；未写明日期的条目不参与推断，空档只是线索，不等于履历有问题。"
                        ),
                        "suggestion": (
                            "如空档期间有学习、自由职业或家庭安排等经历，可在对应时间段补充说明；"
                            "确认无需说明也可保持原样。"
                        ),
                        "undecidable_reason": None,
                    }
                )
            elif gap_largest >= GAP_WARN_MONTHS:
                # 端点精度不足，空档可能达到阈值也可能没有：无法判断
                findings.append(
                    {
                        "category": "时间断层",
                        "rule_version": RULE_VERSION,
                        "rule_id": "time_gap",
                        "level": UNDECIDABLE,
                        "evidence": (
                            f"{prev.end_text} 结束后至 {interval.start_text} 开始，"
                            f"日期精度不足，空档约 {gap_smallest}–{gap_largest} 个月"
                        ),
                        "location": interval.location,
                        "reason": "条目日期只有年份等粗粒度信息，无法可靠判断两段经历之间是否存在空档。",
                        "limits": "只依据写明的日期判断；精度不足时不下结论，既不视为有风险也不视为通过。",
                        "suggestion": "如需核对空档，可将相关条目的起止日期补充到月份后重新检测。",
                        "undecidable_reason": "日期精度不足，无法可靠计算空档",
                    }
                )
        if prev is None or _interval_end_max(interval) > _interval_end_max(prev):
            prev = interval
    return findings


def _overlap_months(a: _Interval, b: _Interval) -> tuple[int, int]:
    """两区间重叠月数（最小, 最大）；无重叠为 (0, 0)。"""
    smallest = min(a.end_max, b.end_max) - max(a.start_min, b.start_min) + 1
    largest = min(a.end_min, b.end_min) - max(a.start_max, b.start_max) + 1
    return max(0, smallest), max(0, largest)


def _contradiction_findings(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """工作经历内两段时间线明确重叠 → 经历矛盾（教育/项目重叠属正常，不提示）。"""
    findings: list[dict[str, Any]] = []
    work_intervals: list[_Interval] = []
    for section in snapshot.get("sections") or []:
        if not isinstance(section, Mapping) or section.get("type") != "work_experience":
            continue
        for index, entry in enumerate(section.get("entries") or []):
            if isinstance(entry, str):
                work_intervals.extend(_parse_entry_intervals(section, index, entry))
    work_intervals.sort(key=lambda item: (item.start_min, item.start_max))
    checked: list[_Interval] = []
    for interval in work_intervals:
        for prior in checked:
            overlap_smallest, _ = _overlap_months(prior, interval)
            if overlap_smallest < 1:
                continue
            level = "高" if overlap_smallest >= GAP_HIGH_MONTHS else "中"
            findings.append(
                {
                    "category": "经历矛盾",
                    "rule_version": RULE_VERSION,
                    "rule_id": "work_overlap",
                    "level": level,
                    "evidence": (
                        f"{prior.start_text}-{prior.end_text} 与 "
                        f"{interval.start_text}-{interval.end_text} 重叠约 {overlap_smallest} 个月"
                    ),
                    "location": interval.location,
                    "reason": "两段工作经历的写明时间重叠，招聘方核对时间线时会发现不一致。",
                    "limits": (
                        "只比较工作经历条目中写明的起止日期；教育或项目与工作的时间重叠"
                        "（如在职求学）属常见情况，不在此提示。"
                    ),
                    "suggestion": "核对两段经历的真实起止时间并修正为一致；如确为并行任职，请在条目中说明。",
                    "undecidable_reason": None,
                }
            )
        checked.append(interval)
    return findings


# 疑似夸大：绝对化 / 最高级 / 无边界承诺表述（词面命中即提示，不判断真伪）
_SUPERLATIVE_RE = re.compile(
    r"最(?:佳|优|强|好|先进|权威|受欢迎|顶尖)"
    r"|第[一二三123](?:名|梯队|位)?"
    r"|顶级|顶尖"
    r"|世界级|全球领先|行业领先|国际领先|国内领先"
    r"|独一无二|史无前例|无与伦比"
    r"|完美(?:解决|实现|支持|呈现|适配)"
    r"|(?:100%|百分之百)(?:提升|满意|达成|还原|覆盖)?"
)


def _exaggeration_findings(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def scan(text: str, location: dict[str, Any]) -> None:
        matches = list(dict.fromkeys(_SUPERLATIVE_RE.findall(text)))
        if not matches:
            return
        evidence = "、".join(matches)
        findings.append(
            {
                "category": "疑似夸大",
                "rule_version": RULE_VERSION,
                "rule_id": "superlative_claim",
                "level": "中",
                "evidence": evidence,
                "location": location,
                "reason": "绝对化或最高级表述难以由简历文本自身佐证，容易被认为不可核验。",
                "limits": ("只做词面匹配，不判断表述真伪；如确有权威评选或数据依据，可在条目中补充出处后再评估。"),
                "suggestion": "改为可核对的具体表述（范围、数据、来源），或删除无法佐证的绝对化措辞。",
                "undecidable_reason": None,
            }
        )

    for section in snapshot.get("sections") or []:
        if not isinstance(section, Mapping):
            continue
        for index, entry in enumerate(section.get("entries") or []):
            if isinstance(entry, str):
                scan(entry, _location(section, index))
    for seg_index, segment in enumerate(snapshot.get("unrecognizedSegments") or []):
        if isinstance(segment, str):
            scan(
                segment, {"section_type": None, "section_title": None, "entry_index": None, "segment_index": seg_index}
            )
    return findings


# 敏感信息：分级提示披露风险（必要联系方式不判为错误，只给低风险披露提示）
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[\s.-]*)?1[3-9]\d(?:[\s.-]?\d){8}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ID_RE = re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}[01]\d[0-3]\d{4}[\dXx](?!\d)")
_BIRTH_LABEL_RE = re.compile(
    r"(?:出生日期|出生年月|出生时间|生日|出生)[:：]?\s*[^\s｜|，,；;]{0,24}"
    r"|[12]\d{3}年\d{1,2}月\d{1,2}日出生"
)
_ADDRESS_LABEL_RE = re.compile(r"(?:家庭住址|住址|居住地|现居地址|地址)[:：]?\s*[^\s｜|，,；;]{0,40}")
_ADDRESS_GEO_RE = re.compile(
    r"(?:[\u4e00-\u9fff]{2,}(?:省|自治区)|[\u4e00-\u9fff]{2,}市)"
    r"[\u4e00-\u9fff]{0,15}(?:路|街|大道|大街|道|巷)\d{1,5}号"
)

_SENSITIVE_PATTERNS: tuple[tuple[str, re.Pattern[str], str, str, str, str], ...] = (
    (
        "id_number",
        _ID_RE,
        "高",
        "身份证号属于高敏感个人信息，简历中通常无需披露。",
        "仅按证件号格式识别，不校验号码真实性，也不判断归属。",
        "从简历中移除身份证号；背景核验等确需提供的环节再按要求单独给出。",
    ),
    (
        "birth_date",
        _BIRTH_LABEL_RE,
        "中",
        "出生日期属于个人身份信息，可能带来与岗位能力无关的披露。",
        "按标签或「YYYY年M月D日出生」写法识别，不据此推断年龄。",
        "如无硬性要求可移除出生日期，用工作年限等信息表达资历。",
    ),
    (
        "phone",
        _PHONE_RE,
        "低",
        "检测到手机号；必要联系方式不被判为错误，仅提示潜在披露风险。",
        "是否保留由你决定；这是一条披露提示，不是合规结论。",
        "确认该号码可否公开；也可使用求职专用号码按投递渠道决定保留与否。",
    ),
    (
        "email",
        _EMAIL_RE,
        "低",
        "检测到邮箱地址；必要联系方式不被判为错误，仅提示潜在披露风险。",
        "是否保留由你决定；这是一条披露提示，不是合规结论。",
        "确认邮箱是否愿意公开；可考虑使用求职专用邮箱。",
    ),
)


def _sensitive_findings(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def scan(text: str, location: dict[str, Any]) -> None:
        for rule_id, pattern, level, reason, limits, suggestion in _SENSITIVE_PATTERNS:
            matches = list(dict.fromkeys(m.group(0) for m in pattern.finditer(text)))
            if not matches:
                continue
            findings.append(
                {
                    "category": "敏感信息",
                    "rule_version": RULE_VERSION,
                    "rule_id": rule_id,
                    "level": level,
                    "evidence": "、".join(matches[:3]),
                    "location": location,
                    "reason": reason,
                    "limits": limits,
                    "suggestion": suggestion,
                    "undecidable_reason": None,
                }
            )
        # 住址：优先标签写法，其次省/市+路街门牌的地理写法；同一单元只提示一次
        address = _ADDRESS_LABEL_RE.search(text) or _ADDRESS_GEO_RE.search(text)
        if address:
            findings.append(
                {
                    "category": "敏感信息",
                    "rule_version": RULE_VERSION,
                    "rule_id": "home_address",
                    "level": "中",
                    "evidence": address.group(0),
                    "location": location,
                    "reason": "详细住址属于个人位置信息，简历中通常只需城市级信息。",
                    "limits": "按地址标签或省市加路街门牌的写法识别，不判断地址真实性。",
                    "suggestion": "可简化为城市级别（如「北京」），移除门牌级详细地址。",
                    "undecidable_reason": None,
                }
            )

    for section in snapshot.get("sections") or []:
        if not isinstance(section, Mapping):
            continue
        for index, entry in enumerate(section.get("entries") or []):
            if isinstance(entry, str):
                scan(entry, _location(section, index))
    for seg_index, segment in enumerate(snapshot.get("unrecognizedSegments") or []):
        if isinstance(segment, str):
            scan(
                segment,
                {"section_type": None, "section_title": None, "entry_index": None, "segment_index": seg_index},
            )
    return findings


# 歧视性信息：与岗位能力无关的个人特征披露（婚育 / 年龄 / 性别）
_MARITAL_RE = re.compile(
    r"已婚已育|婚姻状况|婚育状况|已婚|未婚|离异|丧偶|已育"
    r"|育有[一二两12]\s*(?:个)?[子女]|丁克|备孕"
)
_AGE_RE = re.compile(r"年龄\s*[:：]?\s*\d{2,3}\s*岁?|\d{2,3}\s*岁(?:以下|以上|左右)?")
_GENDER_RE = re.compile(r"性别\s*[:：]?\s*[男女]")

_DISCRIMINATION_PATTERNS: tuple[tuple[str, re.Pattern[str], str, str, str], ...] = (
    (
        "marital_status",
        _MARITAL_RE,
        "婚育状况属于个人事务，与岗位能力无关，披露后可能影响公平筛选。",
        "按词面识别婚育相关表述，不判断真实性，也不构成对招聘方行为的结论。",
        "除非职位有硬性要求，建议从简历中移除婚育状况表述。",
    ),
    (
        "age_disclosure",
        _AGE_RE,
        "年龄披露可能让筛选聚焦于与岗位能力无关的因素。",
        "只识别明确的年龄数字写法，不推断出生年份，也不评价年龄本身。",
        "可用工作年限表达资历；是否保留年龄由你自行权衡。",
    ),
    (
        "gender_disclosure",
        _GENDER_RE,
        "性别披露与多数岗位的核心能力无关，可能影响公平筛选。",
        "仅识别「性别」标签后的写法，不从姓名或其他信息推断性别。",
        "移除性别字段，让筛选聚焦经历与技能。",
    ),
)


def _discrimination_findings(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def scan(text: str, location: dict[str, Any]) -> None:
        for rule_id, pattern, reason, limits, suggestion in _DISCRIMINATION_PATTERNS:
            matches = list(dict.fromkeys(m.group(0) for m in pattern.finditer(text)))
            if not matches:
                continue
            findings.append(
                {
                    "category": "歧视性信息",
                    "rule_version": RULE_VERSION,
                    "rule_id": rule_id,
                    "level": "中",
                    "evidence": "、".join(matches[:3]),
                    "location": location,
                    "reason": reason,
                    "limits": limits,
                    "suggestion": suggestion,
                    "undecidable_reason": None,
                }
            )

    for section in snapshot.get("sections") or []:
        if not isinstance(section, Mapping):
            continue
        for index, entry in enumerate(section.get("entries") or []):
            if isinstance(entry, str):
                scan(entry, _location(section, index))
    for seg_index, segment in enumerate(snapshot.get("unrecognizedSegments") or []):
        if isinstance(segment, str):
            scan(
                segment,
                {"section_type": None, "section_title": None, "entry_index": None, "segment_index": seg_index},
            )
    return findings


# 缺乏佐证：量化成果/能力表述若条目内没有可核对的锚点（通过/基于/项目等），提示补依据
_METRIC_RE = re.compile(
    r"(?:提升|增长|提高|降低|减少|节省|覆盖|完成|达成)\s*\d+(?:\.\d+)?%"
    r"|\d+(?:\.\d+)?%的?(?:增长|提升|提高)"
    r"|管理\s*\d+\s*人"
)
_EVIDENCE_ANCHOR_RE = re.compile(
    r"通过|基于|数据|报告|复盘|来自|荣获|获评"
    r"|在\s*[^，。；\n|｜]{0,12}(?:项目|平台|系统|活动|客户)"
)


def _lack_of_evidence_findings(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def scan(text: str, location: dict[str, Any]) -> None:
        metric = _METRIC_RE.search(text)
        if metric is None or _EVIDENCE_ANCHOR_RE.search(text):
            return
        findings.append(
            {
                "category": "缺乏佐证",
                "rule_version": RULE_VERSION,
                "rule_id": "unsourced_metric",
                "level": "低",
                "evidence": metric.group(0),
                "location": location,
                "reason": "量化成果或能力表述在本条目内没有可核对的依据，对方难以验证。",
                "limits": (
                    "只看单个条目内是否出现锚点词，不核对数据真伪，也不代表成果不存在；锚点写法多样，可能存在漏检。"
                ),
                "suggestion": "补充依据线索（数据来源、项目名称、报告或时间范围），或改为不带数字的稳健表述。",
                "undecidable_reason": None,
            }
        )

    for section in snapshot.get("sections") or []:
        if not isinstance(section, Mapping):
            continue
        for index, entry in enumerate(section.get("entries") or []):
            if isinstance(entry, str):
                scan(entry, _location(section, index))
    for seg_index, segment in enumerate(snapshot.get("unrecognizedSegments") or []):
        if isinstance(segment, str):
            scan(
                segment,
                {"section_type": None, "section_title": None, "entry_index": None, "segment_index": seg_index},
            )
    return findings


def analyze_risks(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """对当前有效结构化简历 + 未识别内容执行全部本地规则。

    返回：rule_version、findings（每条含六要素与等级/无法判断）、
    level_totals（仅 高/中/低 计数）、undecidable_count。
    """
    findings: list[dict[str, Any]] = []
    findings.extend(_time_gap_findings(snapshot))
    findings.extend(_contradiction_findings(snapshot))
    findings.extend(_exaggeration_findings(snapshot))
    findings.extend(_sensitive_findings(snapshot))
    findings.extend(_discrimination_findings(snapshot))
    findings.extend(_lack_of_evidence_findings(snapshot))
    level_totals = {"高": 0, "中": 0, "低": 0}
    undecidable_count = 0
    for finding in findings:
        if finding["level"] == UNDECIDABLE:
            undecidable_count += 1
        else:
            level_totals[finding["level"]] = level_totals.get(finding["level"], 0) + 1
    for index, finding in enumerate(findings, start=1):
        finding["id"] = f"f{index}"
    return {
        "rule_version": RULE_VERSION,
        "findings": findings,
        "level_totals": level_totals,
        "undecidable_count": undecidable_count,
    }
