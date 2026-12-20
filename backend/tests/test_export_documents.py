"""导出文档模块契约测试（工单 06）。

固定结构化简历夹具 → 生成 PDF / DOCX → 重新打开读取，断言来源与版本标识、
模块/条目/未识别内容顺序、空模块跳过、单栏标准模板（无表格）。纯本地、不跑 e2e。
"""

from __future__ import annotations

import io
import re

import docx
from pypdf import PdfReader

from app.export_documents import blocks_from_text, build_docx, build_pdf, document_blocks

# 固定结构化简历夹具：含多模块、多条目、空模块与未识别内容
FIXTURE_SECTIONS = [
    {"type": "education", "title": "教育经历", "order": 0, "entries": ["星河大学｜计算机科学与技术｜2018-2022"]},
    {
        "type": "work_experience",
        "title": "工作经历",
        "order": 1,
        "entries": ["星河科技｜工程师\n- 负责服务开发", "云杉科技｜高级工程师\n- 负责平台维护"],
    },
    {"type": "skills", "title": "技能清单", "order": 2, "entries": []},
    {"type": "self_evaluation", "title": "自我评价", "order": 3, "entries": ["踏实、好学"]},
]
FIXTURE_UNRECOGNIZED = ["证书：PMP（项目管理）", "兴趣：开源贡献"]
FIXTURE_SOURCE_LABEL = "当前结构化简历"
FIXTURE_VERSION_NAME = "验收简历"


def fixture_blocks(status_note: str | None = None):
    return document_blocks(
        source_label=FIXTURE_SOURCE_LABEL,
        version_name=FIXTURE_VERSION_NAME,
        sections=FIXTURE_SECTIONS,
        unrecognized_segments=FIXTURE_UNRECOGNIZED,
        status_note=status_note,
    )


def normalized_pdf_text(data: bytes) -> str:
    """读取 PDF 字节全文并折叠空白，便于跨行断言子串位置。"""
    reader = PdfReader(io.BytesIO(data))
    raw = "\n".join(page.extract_text() or "" for page in reader.pages)
    return re.sub(r"\s+", "", raw)


def assert_order(haystack: str, needles: list[str]) -> None:
    cursor = 0
    for needle in needles:
        compact = re.sub(r"\s+", "", needle)
        position = haystack.find(compact, cursor)
        assert position != -1, f"缺少内容或顺序错误: {needle!r}（全文: {haystack[:400]}…）"
        cursor = position + len(compact)


def test_docx_fixture_preserves_order_content_and_single_column():
    data = build_docx(fixture_blocks())
    assert data[:2] == b"PK", "docx 必须是 zip 容器"

    document = docx.Document(io.BytesIO(data))
    assert document.tables == [], "单栏标准模板不得包含表格"
    texts = [paragraph.text for paragraph in document.paragraphs]

    # 来源与版本在文档开头
    assert any(FIXTURE_SOURCE_LABEL in text for text in texts[:3])
    assert any(FIXTURE_VERSION_NAME in text for text in texts[:3])

    joined = "\n".join(texts)
    assert_order(
        joined,
        [
            FIXTURE_SOURCE_LABEL,
            FIXTURE_VERSION_NAME,
            "教育经历",
            "星河大学｜计算机科学与技术｜2018-2022",
            "工作经历",
            "星河科技｜工程师",
            "负责服务开发",
            "云杉科技｜高级工程师",
            "负责平台维护",
            "自我评价",
            "踏实、好学",
            "未识别内容",
            "证书：PMP（项目管理）",
            "兴趣：开源贡献",
        ],
    )
    # 空模块不进入导出
    assert "技能清单" not in joined


def test_pdf_fixture_preserves_order_content_and_source_marker():
    data = build_pdf(fixture_blocks())
    text = normalized_pdf_text(data)
    assert_order(
        text,
        [
            FIXTURE_SOURCE_LABEL,
            FIXTURE_VERSION_NAME,
            "教育经历",
            "星河大学｜计算机科学与技术｜2018-2022",
            "工作经历",
            "星河科技｜工程师",
            "负责服务开发",
            "云杉科技｜高级工程师",
            "负责平台维护",
            "自我评价",
            "踏实、好学",
            "未识别内容",
            "证书：PMP（项目管理）",
            "兴趣：开源贡献",
        ],
    )
    assert "技能清单" not in text
    assert data[:5] == b"%PDF-", "PDF 文件头必须有效"


def test_draft_status_note_is_marked_in_both_formats():
    note = "【未保存草稿】"
    docx_text = "\n".join(p.text for p in docx.Document(io.BytesIO(build_docx(fixture_blocks(note)))).paragraphs)
    pdf_text = normalized_pdf_text(build_pdf(fixture_blocks(note)))
    assert note in docx_text
    assert note in pdf_text


def test_blocks_from_text_splits_markdown_style_optimization_output():
    blocks = blocks_from_text("## 工作经历\n\n星河科技｜工程师\n- 负责服务开发\n\n## 技能清单\n\nPython、FastAPI")
    assert [kind for kind, _ in blocks].count("heading") == 2
    joined = "\n".join(text for _, text in blocks)
    assert_order(joined, ["工作经历", "星河科技｜工程师", "负责服务开发", "技能清单", "Python、FastAPI"])


def test_docx_and_pdf_from_optimization_text_keep_paragraph_order():
    blocks = blocks_from_text("## 工作经历\n\n星河科技｜工程师\n\n## 技能清单\n\nPython、FastAPI")
    docx_text = "\n".join(p.text for p in docx.Document(io.BytesIO(build_docx(blocks))).paragraphs)
    assert_order(docx_text, ["工作经历", "星河科技｜工程师", "技能清单", "Python、FastAPI"])
    pdf_text = normalized_pdf_text(build_pdf(blocks))
    assert_order(pdf_text, ["工作经历", "星河科技｜工程师", "技能清单", "Python、FastAPI"])
