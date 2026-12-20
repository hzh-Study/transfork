"""工单 12：ATS 版式本地检测的模块契约（固定 PDF/.docx 夹具 → 可检测/无法检测分类）。

切口是纯模块函数 app.ats_layout：
- `analyze_layout(filename, data)`：文件字节 → 逐项版式检测（图片、表格、字体、
  字号、分栏、文本框），逐项给分与依据；按文件格式如实标注可检测/无法检测；
- `analyze_with_layout(...)`：文本检测（工单 11）+ 版式检测合并为一次分析，
  来源显式显示，版式问题只进检测项（guidance），从不产生结构化整改建议；
- `source_mismatch_hint(...)`：临时文件与版本内容可能不一致时的非阻断提示。
完全本地：不调用模型、不访问网络（零外发由 HTTP 层测试护栏覆盖）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.ats_layout import analyze_layout, analyze_with_layout, source_mismatch_hint
from app.file_import import ImportFileError

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def item(result: dict, key: str) -> dict:
    return result["items"][key]


def dimension(analysis: dict, key: str) -> dict:
    return next(d for d in analysis["dimensions"] if d["key"] == key)


# ---------------------------------------------------------------------------
# 逐夹具分类：可检测 vs 无法检测（固定字节 → 精确分类与依据）
# ---------------------------------------------------------------------------


def test_image_pdf_detects_image_and_fonts_layout_items_undetectable():
    result = analyze_layout("layout_image.pdf", fixture_bytes("layout_image.pdf"))
    assert result["format"] == "pdf"
    assert set(result["items"]) == {
        "font_family",
        "font_size",
        "single_column",
        "images",
        "tables",
        "text_boxes",
    }

    images = item(result, "images")
    assert images["status"] == "detectable"
    assert images["score"] == 0
    assert images["evidence"] == ["发现图片 1 处，ATS 可能无法解析图片内容"]
    assert images["guidance"]

    font_family = item(result, "font_family")
    assert font_family["status"] == "detectable"
    assert font_family["score"] == 100
    assert font_family["evidence"] == ["使用的字体：Helvetica"]

    font_size = item(result, "font_size")
    assert font_size["status"] == "detectable"
    assert font_size["score"] == 100
    assert font_size["evidence"] == ["检测到字号：11 磅"]

    # PDF 无表格/文本框语义、分栏不可靠 → 如实标为无法检测（不计零分、不视为通过）
    for key, needle in (
        ("tables", "表格"),
        ("single_column", "单栏"),
        ("text_boxes", "文本框"),
    ):
        entry = item(result, key)
        assert entry["status"] == "undetectable", key
        assert entry["score"] is None
        assert entry["guidance"] and needle in entry["guidance"]


def test_table_docx_detects_table_risk_and_passes_the_rest():
    result = analyze_layout("layout_table.docx", fixture_bytes("layout_table.docx"))
    assert result["format"] == "docx"

    tables = item(result, "tables")
    assert tables["status"] == "detectable"
    assert tables["score"] == 0
    assert tables["evidence"] == ["发现表格 1 个，ATS 难以解析表格内容"]
    assert tables["guidance"]

    assert item(result, "images") == {
        "key": "images",
        "title": "图片不影响解析",
        "status": "detectable",
        "score": 100,
        "evidence": ["未发现图片"],
        "guidance": None,
    }
    assert item(result, "text_boxes")["status"] == "detectable"
    assert item(result, "text_boxes")["score"] == 100
    assert item(result, "font_family")["score"] == 100
    assert item(result, "font_family")["evidence"] == ["使用的字体：Arial"]
    assert item(result, "font_size")["score"] == 100
    assert item(result, "font_size")["evidence"] == ["检测到字号：11 磅"]
    assert item(result, "single_column")["score"] == 100
    assert item(result, "single_column")["evidence"] == ["未检测到分栏，按单栏布局处理"]


def test_creative_docx_flags_fonts_sizes_columns_image_and_textbox():
    result = analyze_layout("layout_creative.docx", fixture_bytes("layout_creative.docx"))
    assert result["format"] == "docx"

    assert item(result, "font_family")["score"] == 0
    assert item(result, "font_family")["evidence"] == ["非常见字体：Comic Sans MS"]
    assert item(result, "font_size")["score"] == 0
    assert item(result, "font_size")["evidence"] == ["存在过小字号：8 磅（建议正文不小于 10.5 磅）"]
    assert item(result, "single_column")["score"] == 0
    assert item(result, "single_column")["evidence"] == [
        "检测到 2 栏分栏布局，ATS 可能无法按顺序解析"
    ]
    assert item(result, "images")["score"] == 0
    assert item(result, "images")["evidence"] == ["发现图片 1 处，ATS 可能无法解析图片内容"]
    assert item(result, "text_boxes")["score"] == 0
    assert item(result, "text_boxes")["evidence"] == ["发现文本框与图形元素 1 处"]
    # 没有表格：可检测且通过
    assert item(result, "tables")["score"] == 100
    assert item(result, "tables")["evidence"] == ["未发现表格"]


def test_plain_text_docx_layout_fully_detectable_and_clean():
    result = analyze_layout("resume_text.docx", fixture_bytes("resume_text.docx"))
    assert result["format"] == "docx"
    assert all(entry["status"] == "detectable" for entry in result["items"].values())
    assert all(entry["score"] == 100 for entry in result["items"].values())
    assert item(result, "font_family")["evidence"] == ["未显式指定字体，沿用文档默认"]
    assert item(result, "font_size")["evidence"] == ["未显式指定字号，沿用文档默认"]


def test_plain_text_pdf_layout_classification():
    result = analyze_layout("resume_text.pdf", fixture_bytes("resume_text.pdf"))
    assert result["format"] == "pdf"
    assert item(result, "font_family")["score"] == 100
    assert item(result, "font_size")["score"] == 100
    assert item(result, "images")["score"] == 100
    assert item(result, "images")["evidence"] == ["未发现图片"]
    for key in ("single_column", "tables", "text_boxes"):
        assert item(result, key)["status"] == "undetectable"
        assert item(result, key)["score"] is None


def test_scanned_pdf_fonts_undetectable_not_zero():
    result = analyze_layout("scanned_image.pdf", fixture_bytes("scanned_image.pdf"))
    for key in ("font_family", "font_size"):
        entry = item(result, key)
        assert entry["status"] == "undetectable", key
        assert entry["score"] is None
        assert entry["guidance"] and "扫描" in entry["guidance"]
    # 图片项仍按结构可检测（该夹具无内嵌图片 XObject → 通过）
    assert item(result, "images")["status"] == "detectable"
    assert item(result, "images")["score"] == 100


def test_unsupported_and_corrupt_files_rejected_with_reason():
    with pytest.raises(ImportFileError) as unsupported:
        analyze_layout("resume_old.doc", fixture_bytes("resume_old.doc"))
    assert unsupported.value.code == "unsupported_format"

    with pytest.raises(ImportFileError) as corrupt:
        analyze_layout("broken.pdf", b"this is not a pdf at all")
    assert corrupt.value.code == "corrupt"

    with pytest.raises(ImportFileError) as too_large:
        analyze_layout("huge.pdf", b"x" * (20 * 1024 * 1024 + 1))
    assert too_large.value.code == "too_large"


# ---------------------------------------------------------------------------
# 合并：文本检测 + 版式检测 → 一次分析（来源显式、版式不进整改写回）
# ---------------------------------------------------------------------------

CLEAN_SNAPSHOT = {
    "sections": [
        {"type": "personal_info", "title": "个人基础信息", "entries": ["张三｜13800000000｜z@example.com"]},
        {"type": "education", "title": "教育经历", "entries": ["星河大学 计算机 2018.09-2022.06"]},
        {"type": "work_experience", "title": "工作经历", "entries": ["星河科技｜工程师"]},
        {"type": "project_experience", "title": "项目经历", "entries": []},
        {"type": "skills", "title": "技能清单", "entries": ["Python"]},
        {"type": "self_evaluation", "title": "自我评价", "entries": ["认真负责"]},
    ],
    "unrecognizedSegments": [],
}


def test_merge_layout_keeps_text_remediations_and_marks_source():
    analysis = analyze_with_layout(
        CLEAN_SNAPSHOT,
        "layout_table.docx",
        fixture_bytes("layout_table.docx"),
        kind="retained",
    )
    # 来源显式：类型 + 文件名
    assert analysis["source"]["kind"] == "retained"
    assert analysis["source"]["name"] == "layout_table.docx"
    assert analysis["source"]["label"] == "保留源文件：layout_table.docx"

    # 文本维度原样保留；版式项换为可检测结果
    assert dimension(analysis, "format_standards")["score"] == 100.0
    assert dimension(analysis, "section_headings")["score"] == 100.0
    font = dimension(analysis, "font_layout")
    assert font["status"] == "detectable"
    assert font["score"] == 100.0
    assert font["coverage"] == {"detectable": 3, "total": 3}
    special = dimension(analysis, "special_elements")
    assert special["status"] == "detectable"
    assert special["coverage"] == {"detectable": 4, "total": 4}
    assert next(i for i in special["items"] if i["key"] == "tables")["score"] == 0
    # 图片 100 + 表格 0 + 文本框 100 + 表情符号 100 → 75
    assert special["score"] == 75.0

    # 四维全部可检测 → 总分为四维平均（100、100、100、75）
    assert analysis["composite"] == {
        "score": 93.8,
        "basis": "detectable_dimensions_mean",
        "detectable_dimensions": 4,
        "total_dimensions": 4,
    }
    assert analysis["coverage"]["items_detectable"] == 12
    assert analysis["coverage"]["items_total"] == 12

    # 版式问题只进检测项，从不产生结构化整改建议
    text_kinds = {"section_naming", "time_format", "contact_format", "plain_markup", "special_symbols"}
    for remediation in analysis["remediations"]:
        assert set(remediation["kinds"]) <= text_kinds
    assert analysis["remediations"] == []  # 干净快照：文本也无建议


def test_merge_temp_source_label_and_mismatch_hint():
    analysis = analyze_with_layout(
        CLEAN_SNAPSHOT,
        "layout_image.pdf",
        fixture_bytes("layout_image.pdf"),
        kind="temp",
        mismatch_hint="临时文件内容可能与当前版本不一致，请核对后再参考本次检测结果。",
    )
    source = analysis["source"]
    assert source["kind"] == "temp"
    assert source["name"] == "layout_image.pdf"
    assert "仅本次读取、不保存" in source["label"]
    assert source["mismatch_hint"]

    # 没有提示时不携带 mismatch_hint 键（纯文本来源的 source 保持工单 11 形状）
    plain = analyze_with_layout(
        CLEAN_SNAPSHOT, "layout_image.pdf", fixture_bytes("layout_image.pdf"), kind="temp"
    )
    assert "mismatch_hint" not in plain["source"]


def test_text_only_source_shape_unchanged_from_ticket_11():
    from app.ats_rules import analyze_text_ats

    merged = analyze_with_layout(CLEAN_SNAPSHOT, "", b"", kind="text_only")
    assert merged == analyze_text_ats(CLEAN_SNAPSHOT)
    assert merged["source"] == {"kind": "text_only", "label": "当前结构化简历 + 未识别内容"}


# ---------------------------------------------------------------------------
# 临时文件与版本内容一致性提示（非阻断）
# ---------------------------------------------------------------------------


def test_mismatch_hint_flags_disjoint_content_and_accepts_matching():
    raw = "## 工作经历\n\n星河科技｜工程师\n- 负责服务开发\n"
    matching = "星河科技｜工程师\n负责服务开发\n"
    disjoint = "John Doe - Software Engineer\nEmail: other@example.com\n"

    assert source_mismatch_hint(matching, raw) is None
    hint = source_mismatch_hint(disjoint, raw)
    assert hint and "不一致" in hint

    # 提不出文本时也提示人工核对，但不阻断
    empty_hint = source_mismatch_hint("", raw)
    assert empty_hint and "核对" in empty_hint
