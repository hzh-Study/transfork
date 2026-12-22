"""工单 07：本地风险检测规则契约（固定结构化输入 → 精确可观察输出）。

切口是纯模块函数 app.risk_rules.analyze_risks：
- 六类固定规则（时间断层 / 经历矛盾 / 疑似夸大 / 敏感信息 / 歧视性信息 / 缺乏佐证）；
- 每条问题带类别、规则版本、原文证据与位置、提示原因、适用限制、修正建议，
  以及 高/中/低 等级或「无法判断」（无法判断不计入等级数量，不代表通过）；
- 输入只有当前有效结构化简历与未识别内容，纯本地确定性：不调用模型、不访问
  网络、不读数据库；规则升级不改写历史记录（规则版本随记录保存）。
"""

from __future__ import annotations

from app.risk_rules import CATEGORIES, RULE_VERSION, analyze_risks

GAP_SECTIONS = [
    {
        "type": "education",
        "title": "教育经历",
        "entries": ["星河大学 计算机科学与技术 2018.09-2022.06"],
    },
    {
        "type": "work_experience",
        "title": "工作经历",
        "entries": [
            "星河科技｜后端工程师\n2022.07-2023.06\n• 负责服务开发",
            "银河科技｜后端工程师\n2024.01-2025.03\n• 负责平台重构",
        ],
    },
]


def test_time_gap_finding_stamped_with_rule_version():
    """明确日期空档（≥6 个月）产生时间断层问题，且类别与规则版本齐全。"""
    result = analyze_risks({"sections": GAP_SECTIONS, "unrecognizedSegments": []})

    assert result["rule_version"] == RULE_VERSION
    findings = [f for f in result["findings"] if f["category"] == "时间断层"]
    assert findings, result["findings"]
    finding = findings[0]
    assert finding["rule_version"] == RULE_VERSION
    assert finding["category"] in CATEGORIES
    assert finding["level"] in ("高", "中", "低")
    # 证据必须包含空档两端的明确日期与间隔说明
    assert "2023.06" in finding["evidence"]
    assert "2024.01" in finding["evidence"]
    # 位置指向后一个条目（空档结束处）
    assert finding["location"]["section_type"] == "work_experience"
    assert finding["location"]["entry_index"] == 1
    for field in ("reason", "limits", "suggestion"):
        assert isinstance(finding[field], str) and finding[field], field


FUZZY_GAP_SECTIONS = [
    {
        "type": "education",
        "title": "教育经历",
        "entries": ["星河大学 计算机科学与技术 2018-2020"],
    },
    {
        "type": "work_experience",
        "title": "工作经历",
        "entries": ["星河科技｜后端工程师\n2021.03-2022.06\n• 负责服务开发"],
    },
]


def test_year_only_dates_yield_undecidable_and_exclude_from_totals():
    """年份精度导致空档无法可靠计算 → 无法判断；不计入高/中/低数量，也不代表通过。"""
    result = analyze_risks({"sections": FUZZY_GAP_SECTIONS, "unrecognizedSegments": []})

    findings = [f for f in result["findings"] if f["category"] == "时间断层"]
    assert len(findings) == 1, result["findings"]
    finding = findings[0]
    assert finding["level"] == "无法判断"
    assert finding["undecidable_reason"]
    # 无法判断既不进等级计数，也不算通过：三个等级全为 0，单独计数
    assert result["level_totals"] == {"高": 0, "中": 0, "低": 0}
    assert result["undecidable_count"] == 1


CONTRADICTION_SECTIONS = [
    {
        "type": "work_experience",
        "title": "工作经历",
        "entries": [
            "星河科技｜后端工程师\n2022.01-2024.06\n• 负责服务开发",
            "银河科技｜后端工程师\n2023.09-2025.01\n• 负责平台重构",
        ],
    },
]


def test_overlapping_work_periods_flagged_as_contradiction():
    """工作经历内两段明确重叠的日期区间 → 经历矛盾，证据含两端日期。"""
    result = analyze_risks({"sections": CONTRADICTION_SECTIONS, "unrecognizedSegments": []})

    contradictions = [f for f in result["findings"] if f["category"] == "经历矛盾"]
    assert len(contradictions) == 1, result["findings"]
    finding = contradictions[0]
    assert finding["rule_version"] == RULE_VERSION
    assert finding["level"] in ("高", "中")
    assert "2022.01" in finding["evidence"] or "2024.06" in finding["evidence"]
    assert finding["location"]["section_type"] == "work_experience"
    for field in ("reason", "limits", "suggestion", "evidence"):
        assert isinstance(finding[field], str) and finding[field], field
    # 重叠不是空档：同输入不得同时报时间断层
    assert not [f for f in result["findings"] if f["category"] == "时间断层"]


EXAGGERATION_INPUT = {
    "sections": [
        {
            "type": "self_evaluation",
            "title": "自我评价",
            "entries": ["行业顶级专家，完美解决各类疑难问题"],
        },
    ],
    "unrecognizedSegments": ["拥有全球领先的技术视野"],
}


def test_superlative_claims_flagged_in_sections_and_unrecognized():
    """绝对化/顶级表述 → 疑似夸大；结构化条目与未识别内容都要扫描。"""
    result = analyze_risks(EXAGGERATION_INPUT)

    exagg = [f for f in result["findings"] if f["category"] == "疑似夸大"]
    assert len(exagg) >= 2, result["findings"]
    section_finding = next(f for f in exagg if f["location"].get("entry_index") is not None)
    segment_finding = next(f for f in exagg if f["location"].get("segment_index") == 0)
    assert "顶级" in section_finding["evidence"] or "完美" in section_finding["evidence"]
    assert "全球领先" in segment_finding["evidence"]
    assert section_finding["level"] in ("高", "中", "低")
    assert section_finding["rule_version"] == RULE_VERSION
    for finding in (section_finding, segment_finding):
        for field in ("reason", "limits", "suggestion"):
            assert isinstance(finding[field], str) and finding[field], field


SENSITIVE_INPUT = {
    "sections": [
        {
            "type": "personal_info",
            "title": "个人基础信息",
            "entries": [
                "张三｜13800000000｜zhangsan@example.com｜"
                "身份证号 110101199001011234｜出生日期 1990-01-01｜"
                "住址 北京市海淀区中关村大街1号"
            ],
        },
    ],
    "unrecognizedSegments": [],
}


def test_sensitive_info_levels_id_high_contact_disclosure_only():
    """敏感信息分级：身份证→高、出生日期/住址→中；必要联系方式仅低风险披露提示。"""
    result = analyze_risks(SENSITIVE_INPUT)

    sensitive = {f["rule_id"]: f for f in result["findings"] if f["category"] == "敏感信息"}
    assert set(sensitive) >= {"id_number", "birth_date", "home_address", "phone", "email"}, sensitive
    assert sensitive["id_number"]["level"] == "高"
    assert sensitive["birth_date"]["level"] == "中"
    assert sensitive["home_address"]["level"] == "中"
    # 必要联系方式不被判定为错误：只提示潜在披露风险 → 低
    assert sensitive["phone"]["level"] == "低"
    assert sensitive["email"]["level"] == "低"
    assert "13800000000" in sensitive["phone"]["evidence"]
    assert "110101199001011234" in sensitive["id_number"]["evidence"]
    for finding in sensitive.values():
        assert finding["rule_version"] == RULE_VERSION
        assert finding["location"]["section_type"] == "personal_info"
        for field in ("reason", "limits", "suggestion"):
            assert isinstance(finding[field], str) and finding[field], field


DISCRIMINATION_INPUT = {
    "sections": [
        {
            "type": "personal_info",
            "title": "个人基础信息",
            "entries": ["李四｜已婚已育｜45岁｜性别 男"],
        },
    ],
    "unrecognizedSegments": [],
}


def test_discrimination_disclosures_flagged_middle_level():
    """婚育、年龄、性别披露 → 歧视性信息（中），提示可能影响公平筛选。"""
    result = analyze_risks(DISCRIMINATION_INPUT)

    flagged = {f["rule_id"]: f for f in result["findings"] if f["category"] == "歧视性信息"}
    assert set(flagged) >= {"marital_status", "age_disclosure", "gender_disclosure"}, flagged
    assert "已婚已育" in flagged["marital_status"]["evidence"]
    assert "45岁" in flagged["age_disclosure"]["evidence"]
    assert "性别" in flagged["gender_disclosure"]["evidence"]
    for finding in flagged.values():
        assert finding["level"] == "中"
        assert finding["rule_version"] == RULE_VERSION
        for field in ("reason", "limits", "suggestion"):
            assert isinstance(finding[field], str) and finding[field], field


LACK_OF_EVIDENCE_INPUT = {
    "sections": [
        {
            "type": "self_evaluation",
            "title": "自我评价",
            "entries": ["带领团队实现业绩提升150%"],
        },
        {
            "type": "work_experience",
            "title": "工作经历",
            "entries": ["星河科技｜后端工程师\n2022.01-2023.01\n• 通过重构使查询性能提升30%"],
        },
    ],
    "unrecognizedSegments": [],
}


def test_unsourced_quantified_claims_flagged_but_anchored_not():
    """无依据的量化成果 → 缺乏佐证（低）；条目内有锚点（如「通过」）不提示。"""
    result = analyze_risks(LACK_OF_EVIDENCE_INPUT)

    lacking = [f for f in result["findings"] if f["category"] == "缺乏佐证"]
    assert len(lacking) == 1, result["findings"]
    finding = lacking[0]
    assert finding["level"] == "低"
    assert "150%" in finding["evidence"]
    assert finding["location"]["section_type"] == "self_evaluation"
    assert finding["location"]["entry_index"] == 0
    assert finding["rule_version"] == RULE_VERSION
    for field in ("reason", "limits", "suggestion"):
        assert isinstance(finding[field], str) and finding[field], field
