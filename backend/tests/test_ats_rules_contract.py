"""工单 11：ATS 文本检测本地规则契约（固定结构化输入 → 精确可观察输出）。

切口是纯模块函数 app.ats_rules.analyze_text_ats：
- 四维评分（格式规范 / 章节标题 / 字体与布局 / 特殊元素）逐项给分与依据；
- 本工单为纯文本来源：字体与布局维度、图片/表格/文本框项标为无法检测
  （既不计零分也不视为通过）；
- 总分 = 可检测维度的算术平均（保留 1 位小数），同时给出覆盖计数，不设通过线；
- 章节命名 / 时间格式 / 联系方式格式 / Markdown 残留 / 表情符号由本地规则
  生成逐单元整改建议（确定性、每单元至多一条，组合全部文本修复）；
- 检测输入只有结构化简历与未识别内容，绝不包含原始简历文本。
"""

from __future__ import annotations

from app.ats_rules import STANDARD_TITLES, analyze_text_ats

CLEAN_SECTIONS = [
    {
        "type": "personal_info",
        "title": "个人基础信息",
        "entries": ["张三｜13800000000｜zhangsan@example.com"],
    },
    {
        "type": "education",
        "title": "教育经历",
        "entries": ["星河大学 计算机科学与技术 2018.09-2022.06"],
    },
    {
        "type": "work_experience",
        "title": "工作经历",
        "entries": ["星河科技｜后端工程师\n• 负责服务开发"],
    },
    {
        "type": "project_experience",
        "title": "项目经历",
        "entries": ["内部平台重构\n• 提升部署效率"],
    },
    {"type": "skills", "title": "技能清单", "entries": ["Python、FastAPI、MySQL"]},
    {"type": "self_evaluation", "title": "自我评价", "entries": ["认真负责，注重工程质量"]},
]

MESSY_SECTIONS = [
    {
        "type": "personal_info",
        "title": "个人资料",
        "entries": ["联系电话：138-0000-0000"],
    },
    {
        "type": "education",
        "title": "教育经历",
        "entries": ["星河大学｜2018年9月-2022年6月"],
    },
    {
        "type": "work_experience",
        "title": "工作经验",
        "entries": ["**资深工程师**｜2020/3-2021/5\n• 带领团队🚀"],
    },
    {"type": "project_experience", "title": "项目经历", "entries": []},
    {"type": "skills", "title": "技能清单", "entries": ["Python、**FastAPI**"]},
    {"type": "self_evaluation", "title": "自我评价", "entries": ["认真负责"]},
]


def dimension(result: dict, key: str) -> dict:
    return next(item for item in result["dimensions"] if item["key"] == key)


def item(result: dict, dimension_key: str, item_key: str) -> dict:
    return next(i for i in dimension(result, dimension_key)["items"] if i["key"] == item_key)


def test_standard_titles_match_main_labels():
    """同步护栏：本地规则的标准章节名必须与 main.LABELS 一致，防止两处漂移。"""
    from app.main import LABELS

    assert STANDARD_TITLES == LABELS


def test_clean_resume_scores_full_and_layout_undetectable():
    result = analyze_text_ats({"sections": CLEAN_SECTIONS, "unrecognizedSegments": []})

    assert result["source"] == {"kind": "text_only", "label": "当前结构化简历 + 未识别内容"}

    fmt = dimension(result, "format_standards")
    assert fmt["title"] == "格式规范"
    assert fmt["status"] == "detectable"
    assert fmt["score"] == 100.0
    assert fmt["coverage"] == {"detectable": 3, "total": 3}
    assert [i["key"] for i in fmt["items"]] == ["time_format", "contact_format", "plain_markup"]
    assert all(i["status"] == "detectable" and i["score"] == 100 for i in fmt["items"])
    assert item(result, "format_standards", "time_format")["evidence"] == ["所有日期均为 YYYY.MM 格式"]
    assert item(result, "format_standards", "contact_format")["evidence"] == ["联系方式均为可识别的标准格式"]
    assert item(result, "format_standards", "plain_markup")["evidence"] == ["未发现 Markdown 标记残留"]

    headings = dimension(result, "section_headings")
    assert headings["title"] == "章节标题"
    assert headings["status"] == "detectable"
    assert headings["score"] == 100.0
    assert item(result, "section_headings", "standard_titles")["evidence"] == ["全部章节使用标准命名"]
    assert item(result, "section_headings", "core_sections")["evidence"] == ["核心章节齐全"]

    font = dimension(result, "font_layout")
    assert font["title"] == "字体与布局"
    assert font["status"] == "undetectable"
    assert font["score"] is None
    assert font["coverage"] == {"detectable": 0, "total": 3}
    for entry in font["items"]:
        assert entry["status"] == "undetectable"
        assert entry["score"] is None
        assert entry["evidence"] == ["文本来源不含该维度信息，无法检测"]
        assert entry["guidance"]

    special = dimension(result, "special_elements")
    assert special["title"] == "特殊元素"
    assert special["status"] == "detectable"
    assert special["score"] == 100.0
    assert special["coverage"] == {"detectable": 1, "total": 4}
    assert item(result, "special_elements", "special_symbols")["evidence"] == ["未发现表情或装饰符号"]
    for key in ("images", "tables", "text_boxes"):
        undetectable = item(result, "special_elements", key)
        assert undetectable["status"] == "undetectable"
        assert undetectable["score"] is None
        assert undetectable["guidance"]

    assert result["composite"] == {
        "score": 100.0,
        "basis": "detectable_dimensions_mean",
        "detectable_dimensions": 3,
        "total_dimensions": 4,
    }
    assert result["coverage"] == {
        "dimensions_detectable": 3,
        "dimensions_total": 4,
        "items_detectable": 6,
        "items_total": 12,
    }
    # 干净简历没有任何整改建议；未识别内容为空
    assert result["remediations"] == []
    assert result["unrecognized_offenses"] == []


def test_messy_resume_exact_scores_evidence_and_coverage():
    result = analyze_text_ats({"sections": MESSY_SECTIONS, "unrecognizedSegments": []})

    fmt = dimension(result, "format_standards")
    assert fmt["score"] == 0.0
    assert item(result, "format_standards", "time_format")["score"] == 0
    assert item(result, "format_standards", "time_format")["evidence"] == [
        "〈教育经历〉条目 1：2018年9月",
        "〈教育经历〉条目 1：2022年6月",
        "〈工作经历〉条目 1：2020/3",
        "〈工作经历〉条目 1：2021/5",
    ]
    assert item(result, "format_standards", "contact_format")["evidence"] == [
        "〈个人基础信息〉条目 1：138-0000-0000",
    ]
    assert item(result, "format_standards", "plain_markup")["evidence"] == [
        "〈工作经历〉条目 1：**",
        "〈技能清单〉条目 1：**",
    ]

    headings = dimension(result, "section_headings")
    assert headings["score"] == 50.0
    assert item(result, "section_headings", "standard_titles")["score"] == 0
    assert item(result, "section_headings", "standard_titles")["evidence"] == [
        "〈个人资料〉应使用标准名「个人基础信息」",
        "〈工作经验〉应使用标准名「工作经历」",
    ]
    assert item(result, "section_headings", "core_sections")["score"] == 100

    special = dimension(result, "special_elements")
    assert special["score"] == 0.0
    assert item(result, "special_elements", "special_symbols")["evidence"] == [
        "〈工作经历〉条目 1：🚀",
    ]

    font = dimension(result, "font_layout")
    assert font["status"] == "undetectable"
    assert font["score"] is None

    # 总分 = 可检测维度（0、50、0）算术平均，无法检测维度不计
    assert result["composite"] == {
        "score": 16.7,
        "basis": "detectable_dimensions_mean",
        "detectable_dimensions": 3,
        "total_dimensions": 4,
    }
    assert result["coverage"] == {
        "dimensions_detectable": 3,
        "dimensions_total": 4,
        "items_detectable": 6,
        "items_total": 12,
    }


def test_messy_resume_exact_remediations_combined_per_unit():
    result = analyze_text_ats({"sections": MESSY_SECTIONS, "unrecognizedSegments": []})

    remediations = result["remediations"]
    assert [entry["id"] for entry in remediations] == [
        "rm:personal_info:title",
        "rm:personal_info:entry:0",
        "rm:education:entry:0",
        "rm:work_experience:title",
        "rm:work_experience:entry:0",
        "rm:skills:entry:0",
    ]

    by_id = {entry["id"]: entry for entry in remediations}

    assert by_id["rm:personal_info:title"] == {
        "id": "rm:personal_info:title",
        "kinds": ["section_naming"],
        "title": "规范章节命名",
        "location": "〈个人基础信息〉",
        "target": {"section_type": "personal_info", "field": "title", "entry_index": None},
        "original_text": "个人资料",
        "proposed_text": "个人基础信息",
    }
    assert by_id["rm:personal_info:entry:0"]["kinds"] == ["contact_format"]
    assert by_id["rm:personal_info:entry:0"]["proposed_text"] == "联系电话：13800000000"
    assert by_id["rm:personal_info:entry:0"]["target"] == {
        "section_type": "personal_info",
        "field": "entry",
        "entry_index": 0,
    }
    assert by_id["rm:education:entry:0"]["kinds"] == ["time_format"]
    assert by_id["rm:education:entry:0"]["proposed_text"] == "星河大学｜2018.09-2022.06"
    assert by_id["rm:work_experience:title"]["proposed_text"] == "工作经历"
    # 同一单元的多个文本问题合并为一条整改，修复按固定顺序组合
    assert by_id["rm:work_experience:entry:0"]["kinds"] == [
        "time_format",
        "plain_markup",
        "special_symbols",
    ]
    assert by_id["rm:work_experience:entry:0"]["title"] == "统一时间格式、清理 Markdown 标记、移除表情与装饰符号"
    assert by_id["rm:work_experience:entry:0"]["proposed_text"] == "资深工程师｜2020.03-2021.05\n• 带领团队"
    assert by_id["rm:skills:entry:0"]["proposed_text"] == "Python、FastAPI"


def test_unrecognized_content_is_checked_but_never_a_write_target():
    parsed = {
        "sections": CLEAN_SECTIONS,
        "unrecognizedSegments": ["兴趣爱好：旅游、摄影 🏖"],
    }
    result = analyze_text_ats(parsed)

    assert item(result, "special_elements", "special_symbols")["score"] == 0
    assert item(result, "special_elements", "special_symbols")["evidence"] == [
        "未识别内容：🏖",
    ]
    # 未识别内容产生依据但不产生整改写回单元
    assert result["unrecognized_offenses"] == ["special_symbols"]
    assert all(entry["target"]["section_type"] != "unrecognized" for entry in result["remediations"])
    assert result["remediations"] == []


def test_core_sections_missing_is_detectable_but_guidance_only():
    sections = [dict(section) for section in CLEAN_SECTIONS]
    sections = [s for s in sections if s["type"] != "education"]
    result = analyze_text_ats({"sections": sections, "unrecognizedSegments": []})

    core = item(result, "section_headings", "core_sections")
    assert core["score"] == 0
    assert core["evidence"] == ["缺少〈教育经历〉章节"]
    # 缺章节不能通过整改写回补建，只给修正说明
    assert all(
        entry["kinds"] != ["section_naming"] or entry["target"]["entry_index"] is None
        for entry in result["remediations"]
    )
    assert not any(entry["target"]["section_type"] == "education" for entry in result["remediations"])

    headings = dimension(result, "section_headings")
    assert headings["score"] == 50.0
    assert result["composite"]["score"] == 83.3


def test_analysis_never_contains_raw_text():
    parsed = {
        "sections": CLEAN_SECTIONS,
        "unrecognizedSegments": ["页眉：机密文件"],
        "rawText": "这是一段绝不允许进入检测的原始简历文本 SECRET_RAW",
    }
    result = analyze_text_ats(parsed)
    import json

    assert "SECRET_RAW" not in json.dumps(result, ensure_ascii=False)
