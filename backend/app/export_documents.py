"""导出文档生成（工单 06）：结构化简历 / 全文优化记录 → 单栏标准模板 PDF 与 DOCX。

纯本地渲染：不调用模型、不访问数据库。来源解析与状态校验在 main.py 的
导出路由完成；本模块只负责「块序列 → 文件字节」，因此可用固定夹具做
模块契约测试（生成后重新打开读取，断言顺序与内容）。

块序列约定（保持模块/条目/未识别内容顺序）：
- ``meta``    来源、简历版本、状态标记（如未保存草稿）等文件头信息
- ``heading`` 模块标题 / 未识别内容标题
- ``body``    条目或未识别片段段落
"""

from __future__ import annotations

import io
import re
from typing import Any, Mapping, Sequence
from xml.sax.saxutils import escape as xml_escape

Block = tuple[str, str]

UNRECOGNIZED_TITLE = "未识别内容"

_PDF_FONT = "STSong-Light"  # reportlab 内置 CJK CID 字体，无需外部字体文件


def _clean(value: Any) -> str:
    return "" if value is None else str(value)


def meta_blocks(source_label: str, version_name: str, status_note: str | None = None) -> list[Block]:
    """文件头：状态标记（如有）+ 来源 + 简历版本。"""
    blocks: list[Block] = []
    if status_note:
        blocks.append(("meta", status_note))
    blocks.append(("meta", f"来源：{source_label}"))
    blocks.append(("meta", f"简历版本：{version_name}"))
    return blocks


def document_blocks(
    *,
    source_label: str,
    version_name: str,
    sections: Sequence[Mapping[str, Any]],
    unrecognized_segments: Sequence[str],
    status_note: str | None = None,
) -> list[Block]:
    """固定结构化简历 → 导出块序列（跳过空模块，保持既有顺序）。"""
    blocks = meta_blocks(source_label, version_name, status_note)
    for section in sections:
        entries = [entry for entry in (section.get("entries") or []) if _clean(entry).strip()]
        if not entries:
            continue
        blocks.append(("heading", _clean(section.get("title") or section.get("type"))))
        blocks.extend(("body", _clean(entry)) for entry in entries)
    fragments = [fragment for fragment in unrecognized_segments if _clean(fragment).strip()]
    if fragments:
        blocks.append(("heading", UNRECOGNIZED_TITLE))
        blocks.extend(("body", _clean(fragment)) for fragment in fragments)
    return blocks


def blocks_from_text(text: str) -> list[Block]:
    """全文优化记录输出（Markdown 风格纯文本）→ 导出块序列。

    空行分段；以 ``#`` 开头的段落首行成为标题（保序），其余成为正文段落。
    """
    blocks: list[Block] = []
    for chunk in re.split(r"\n[ \t]*\n", _clean(text).strip()):
        if not chunk.strip():
            continue
        lines = chunk.splitlines()
        heading = re.match(r"^#{1,6}\s+(.+?)\s*#*$", lines[0].strip())
        if heading:
            blocks.append(("heading", heading.group(1)))
            rest = "\n".join(lines[1:]).strip()
            if rest:
                blocks.append(("body", rest))
        else:
            blocks.append(("body", chunk.strip()))
    return blocks


def build_docx(blocks: Sequence[Block]) -> bytes:
    """块序列 → DOCX 字节（单栏、无表格、无图片）。"""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal.font.size = Pt(11)
    rpr = normal.element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:eastAsia"), "微软雅黑")

    for kind, text in blocks:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(text)
        if kind == "meta":
            run.font.size = Pt(9)
            run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
        elif kind == "heading":
            run.bold = True
            run.font.size = Pt(14)
            paragraph.paragraph_format.space_before = Pt(10)
        else:
            paragraph.paragraph_format.space_after = Pt(6)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def build_pdf(blocks: Sequence[Block]) -> bytes:
    """块序列 → PDF 字节（A4 单栏标准模板，内置 CJK 字体）。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    pdfmetrics.registerFont(UnicodeCIDFont(_PDF_FONT))

    meta_style = ParagraphStyle("meta", fontName=_PDF_FONT, fontSize=9, leading=13, textColor="#64748B")
    heading_style = ParagraphStyle(
        "heading", fontName=_PDF_FONT, fontSize=14, leading=20, spaceBefore=10, spaceAfter=4, textColor="#0F172A"
    )
    body_style = ParagraphStyle("body", fontName=_PDF_FONT, fontSize=11, leading=17, spaceAfter=5, textColor="#0F172A")
    styles = {"meta": meta_style, "heading": heading_style, "body": body_style}

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title="OffResume 导出文档",
    )
    flowables = [Paragraph(xml_escape(text).replace("\n", "<br/>"), styles[kind]) for kind, text in blocks]
    document.build(flowables)
    return buffer.getvalue()


def build_document(fmt: str, blocks: Sequence[Block]) -> bytes:
    if fmt == "pdf":
        return build_pdf(blocks)
    if fmt == "docx":
        return build_docx(blocks)
    raise ValueError(f"不支持的导出格式: {fmt}")


def ats_document_blocks(
    *,
    version_name: str,
    analysis: Mapping[str, Any],
    created_at: str,
    stale: bool,
    remediations: Sequence[Mapping[str, Any]],
    states: Mapping[str, Any],
) -> list[Block]:
    """ATS 检测记录 → 导出块序列（工单 11：四维评分、逐项依据、覆盖与整改建议）。

    纯本地渲染，来源逐次写明（检测来源 + 简历版本 + 检测时间）；总分只对
    可检测维度取算术平均并显示覆盖，无法检测项标注「无法检测」，全文不出现
    通过线或等级判定；整改建议带处理状态。
    """
    source = analysis.get("source") or {}
    composite = analysis.get("composite") or {}
    coverage = analysis.get("coverage") or {}
    blocks: list[Block] = []
    if stale:
        blocks.append(("meta", "基于旧内容：检测后简历内容或版式来源已变化"))
    blocks.append(("meta", "来源：ATS 检测记录"))
    blocks.append(("meta", f"检测来源：{source.get('label') or '当前结构化简历 + 未识别内容'}"))
    if source.get("mismatch_hint"):
        blocks.append(("meta", f"提示：{source['mismatch_hint']}"))
    blocks.append(("meta", f"简历版本：{version_name}"))
    blocks.append(("meta", f"检测时间：{created_at}"))
    score = composite.get("score")
    blocks.append(
        (
            "meta",
            f"总分：{score if score is not None else '无法计算'}"
            "（可检测维度算术平均，不设通过线或等级）",
        )
    )
    blocks.append(
        (
            "meta",
            "覆盖：可检测维度 "
            f"{coverage.get('dimensions_detectable')}/{coverage.get('dimensions_total')}"
            " · 可检测项 "
            f"{coverage.get('items_detectable')}/{coverage.get('items_total')}",
        )
    )

    status_labels = {"detectable": "可检测", "undetectable": "无法检测"}
    for dimension in analysis.get("dimensions") or []:
        title = str(dimension.get("title") or "")
        status = status_labels.get(str(dimension.get("status")), "")
        head = f"{title}（{status}）"
        dimension_score = dimension.get("score")
        if dimension_score is not None:
            head += f" · {dimension_score} 分"
        blocks.append(("heading", head))
        for entry in dimension.get("items") or []:
            entry_score = entry.get("score")
            score_label = "无法检测" if entry_score is None else f"{entry_score} 分"
            blocks.append(("body", f"{entry.get('title')}：{score_label}"))
            for evidence in entry.get("evidence") or []:
                blocks.append(("body", f"依据：{evidence}"))
            if entry.get("guidance"):
                blocks.append(("body", f"说明：{entry['guidance']}"))

    blocks.append(("heading", "整改建议"))
    state_labels = {"pending": "待处理", "accepted": "已接受", "rejected": "已拒绝", "edited": "已编辑"}
    if not remediations:
        blocks.append(("body", "没有可写回的文本整改建议。"))
    for item in remediations:
        state = str((states.get(item.get("id")) or {}).get("state") or "pending")
        label = state_labels.get(state, "待处理")
        blocks.append(("body", f"{item.get('location')}：{item.get('title')}（{label}）"))
        blocks.append(("body", f"建议改为：{item.get('proposed_text')}"))
    return blocks
