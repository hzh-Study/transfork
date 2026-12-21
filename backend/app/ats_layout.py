# -*- coding: utf-8 -*-
"""ATS 版式本地检测（工单 12）。

纯本地、确定性：不调用模型、不访问网络、不读数据库。输入是版式来源文件
（该版本保留的导入源文件，或用户本次临时选择的 PDF/`.docx`）与工单 11 的
结构化检测快照。

- `analyze_layout(filename, data)`：文件字节 → 六个版式检测项（字体、字号、
  分栏、图片、表格、文本框），逐项给分与依据；按文件格式如实标注可检测或
  无法检测——PDF 没有表格/文本框语义、分栏不可靠，对应项保持无法检测
  （既不计零分也不视为通过）。
- `analyze_with_layout(...)`：文本检测（工单 11）+ 版式检测合并为一次分析。
  版式来源只替换对应检测项并重算评分/覆盖；文本整改建议原样保留，版式问题
  从不产生结构化写回建议。
- `source_mismatch_hint(...)`：临时文件与版本内容可能不一致时的非阻断提示。
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Mapping

from .file_import import ImportFileError, _check_format, _check_size

LAYOUT_ITEM_KEYS = ("font_family", "font_size", "single_column", "images", "tables", "text_boxes")

TITLES: dict[str, str] = {
    "font_family": "字体统一可读",
    "font_size": "字号层次清晰",
    "single_column": "单栏标准布局",
    "images": "图片不影响解析",
    "tables": "表格可被线性解析",
    "text_boxes": "无文本框与图形元素",
}

# ATS 常见可读字体（小写比较）；之外的字体视为创意排版风险
SAFE_FONTS = {
    "arial",
    "calibri",
    "cambria",
    "courier new",
    "dengxian",
    "garamond",
    "georgia",
    "helvetica",
    "microsoft yahei",
    "noto sans",
    "pingfang sc",
    "simsun",
    "simhei",
    "source han sans",
    "stsong",
    "songti",
    "tahoma",
    "times new roman",
    "verdana",
    "等线",
    "宋体",
    "微软雅黑",
    "黑体",
}

FONT_SIZE_MIN_PT = 10.5

TEXT_ONLY_LABEL = "当前结构化简历 + 未识别内容"
_NO_TEXT_HINT = "无法提取文件文本与当前版本比对，请人工核对文件与版本内容是否一致。"
_MISMATCH_HINT = "临时文件内容可能与当前版本不一致，请核对后再参考本次检测结果。"


def source_label(kind: str, filename: str) -> str:
    """来源显示标签：类型 + 文件名（临时文件附加隐私说明）。"""
    if kind == "retained":
        return f"保留源文件：{filename}"
    if kind == "temp":
        return f"本次临时文件：{filename}（仅本次读取、不保存）"
    return TEXT_ONLY_LABEL


def _item(
    key: str,
    *,
    status: str,
    score: int | None,
    evidence: list[str],
    guidance: str | None,
) -> dict[str, Any]:
    return {
        "key": key,
        "title": TITLES[key],
        "status": status,
        "score": score,
        "evidence": evidence,
        "guidance": guidance,
    }


def _detectable(key: str, score: int, evidence: list[str], guidance: str | None = None) -> dict[str, Any]:
    return _item(key, status="detectable", score=score, evidence=evidence, guidance=guidance)


def _undetectable(key: str, evidence: str, guidance: str) -> dict[str, Any]:
    return _item(key, status="undetectable", score=None, evidence=[evidence], guidance=guidance)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _fmt_pt(value: float) -> str:
    return f"{value:g}"


def _dedup(values: list[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _font_family_item(fonts: list[str]) -> dict[str, Any]:
    if not fonts:
        return _detectable("font_family", 100, ["未显式指定字体，沿用文档默认"])
    unsafe = [name for name in fonts if name.strip().lower() not in SAFE_FONTS]
    if unsafe:
        return _detectable(
            "font_family",
            0,
            [f"非常见字体：{'、'.join(unsafe)}"],
            "请改用 Arial、Calibri、Times New Roman 等 ATS 常见可读字体。",
        )
    return _detectable("font_family", 100, [f"使用的字体：{'、'.join(fonts)}"])


def _font_size_item(points: list[float]) -> dict[str, Any]:
    if not points:
        return _detectable("font_size", 100, ["未显式指定字号，沿用文档默认"])
    unique = sorted(set(points))
    small = [point for point in unique if point < FONT_SIZE_MIN_PT]
    if small:
        return _detectable(
            "font_size",
            0,
            [f"存在过小字号：{'、'.join(_fmt_pt(point) for point in small)} 磅（建议正文不小于 10.5 磅）"],
            "请将过小字号放大到 10.5 磅及以上，保证 ATS 与人工均可读。",
        )
    return _detectable(
        "font_size",
        100,
        [f"检测到字号：{'、'.join(_fmt_pt(point) for point in unique)} 磅"],
    )


def _count_item(key: str, count: int, risk: str, clean: str, guidance: str | None) -> dict[str, Any]:
    if count:
        return _detectable(key, 0, [risk], guidance)
    return _detectable(key, 100, [clean])


def _analyze_docx(data: bytes) -> dict[str, dict[str, Any]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "word/document.xml" not in archive.namelist():
                raise ImportFileError(
                    "corrupt",
                    ".docx 文件缺少正文内容，可能已损坏或不是有效的 Word 文档。",
                )
            xml_bytes = archive.read("word/document.xml")
    except ImportFileError:
        raise
    except (zipfile.BadZipFile, KeyError, OSError) as error:
        raise ImportFileError("corrupt", ".docx 文件损坏或不是有效的 Word 文档，请确认后重试。") from error

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as error:
        raise ImportFileError("corrupt", ".docx 文件损坏或不是有效的 Word 文档，请确认后重试。") from error

    fonts: list[str] = []
    half_points: list[int] = []
    column_counts: list[int] = []
    tables = 0
    images = 0
    text_boxes = 0
    for element in root.iter():
        name = _local(element.tag)
        if name == "rFonts":
            for attr, value in element.attrib.items():
                if _local(attr) in {"ascii", "hAnsi"} and value:
                    fonts.append(str(value))
        elif name == "sz":
            for attr, value in element.attrib.items():
                if _local(attr) == "val":
                    try:
                        half_points.append(int(value))
                    except ValueError:
                        continue
        elif name == "cols":
            for attr, value in element.attrib.items():
                if _local(attr) == "num":
                    try:
                        column_counts.append(int(value))
                    except ValueError:
                        continue
        elif name == "tbl":
            tables += 1
        elif name in {"drawing", "imagedata"}:
            images += 1
        elif name == "txbxContent":
            text_boxes += 1

    if any(count > 1 for count in column_counts):
        widest = max(column_counts)
        single_column = _detectable(
            "single_column",
            0,
            [f"检测到 {widest} 栏分栏布局，ATS 可能无法按顺序解析"],
            "请改为单栏标准布局，避免分栏与文本框环绕。",
        )
    else:
        single_column = _detectable("single_column", 100, ["未检测到分栏，按单栏布局处理"])

    return {
        "font_family": _font_family_item(_dedup(fonts)),
        "font_size": _font_size_item([half / 2 for half in half_points]),
        "single_column": single_column,
        "images": _count_item(
            "images",
            images,
            f"发现图片 {images} 处，ATS 可能无法解析图片内容",
            "未发现图片",
            "请移除非必要照片/图标，或确保关键信息以文本形式呈现。",
        ),
        "tables": _count_item(
            "tables",
            tables,
            f"发现表格 {tables} 个，ATS 难以解析表格内容",
            "未发现表格",
            "ATS 难以解析表格，请改为纯文本条目。",
        ),
        "text_boxes": _count_item(
            "text_boxes",
            text_boxes,
            f"发现文本框与图形元素 {text_boxes} 处",
            "未发现文本框与图形元素",
            "请将文本框、时间线等图形元素改为标准段落。",
        ),
    }


def _pdf_image_count(page: Any) -> int:
    count = 0
    try:
        resources = page.get("/Resources")
        if resources is None:
            return 0
        resources = resources.get_object()
        xobjects = resources.get("/XObject")
        if xobjects is None:
            return 0
        for _name, reference in xobjects.get_object().items():
            xobject = reference.get_object()
            if str(xobject.get("/Subtype") or "") == "/Image":
                count += 1
    except Exception:  # noqa: BLE001 - 资源结构异常按未发现图片处理
        return 0
    return count


def _analyze_pdf(data: bytes) -> dict[str, dict[str, Any]]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ImportFileError(
                "encrypted",
                "PDF 文件已加密或受密码保护，请先解除密码后再检测。",
            )
        fonts: list[str] = []
        points: list[float] = []
        images = 0
        for page in reader.pages:
            images += _pdf_image_count(page)

            def visitor(_text: str, _cm: Any, _tm: Any, font_dict: Any, font_size: Any) -> None:
                if font_dict is None:
                    return  # pypdf 对空白/换行回调默认字号（12）且无字体，忽略
                base_font = font_dict.get("/BaseFont")
                if base_font:
                    fonts.append(str(base_font).lstrip("/"))
                try:
                    size = float(font_size)
                except (TypeError, ValueError):
                    return
                if size > 0:
                    points.append(size)

            page.extract_text(visitor_text=visitor)
    except ImportFileError:
        raise
    except PdfReadError as error:
        raise ImportFileError("corrupt", "PDF 文件损坏或无法读取，请确认文件完整后重试。") from error
    except Exception as error:  # noqa: BLE001 - 解析期任何异常都归为文件不可读
        raise ImportFileError("corrupt", "PDF 文件损坏或无法读取，请确认文件完整后重试。") from error

    unique_fonts = _dedup(fonts)
    if unique_fonts:
        font_family = _font_family_item(unique_fonts)
        font_size = (
            _font_size_item(sorted(set(points)))
            if points
            else _detectable("font_size", 100, ["未读取到字号信息，沿用文档默认"])
        )
    else:
        # 没有可读文本（扫描件等）：字体/字号如实标为无法检测，不计零分
        font_family = _undetectable(
            "font_family",
            "未在 PDF 中读取到文本，无法检测字体",
            "未在 PDF 中读取到文本（可能是扫描件），无法检测字体；请提供文本型文件或人工确认字体。",
        )
        font_size = _undetectable(
            "font_size",
            "未在 PDF 中读取到文本，无法检测字号",
            "未在 PDF 中读取到文本（可能是扫描件），无法检测字号；请提供文本型文件或人工确认字号。",
        )

    return {
        "font_family": font_family,
        "font_size": font_size,
        "single_column": _undetectable(
            "single_column",
            "该文件格式无法可靠检测此项",
            "PDF 版式解析有限，无法可靠判断分栏；请人工确认使用单栏布局。",
        ),
        "images": _count_item(
            "images",
            images,
            f"发现图片 {images} 处，ATS 可能无法解析图片内容",
            "未发现图片",
            "请移除非必要照片/图标，或确保关键信息以文本形式呈现。",
        ),
        "tables": _undetectable(
            "tables",
            "该文件格式无法可靠检测此项",
            "PDF 不包含表格语义，无法可靠检测表格；请人工确认或改用 .docx 文件检测。",
        ),
        "text_boxes": _undetectable(
            "text_boxes",
            "该文件格式无法可靠检测此项",
            "PDF 无法区分正文与文本框，无法检测文本框；请人工确认无文本框与图形元素。",
        ),
    }


def analyze_layout(filename: str, data: bytes) -> dict[str, Any]:
    """PDF/.docx 版式来源字节 → 逐项版式检测结果；被拒绝时抛出 ImportFileError。"""
    _check_size(data)
    suffix = _check_format(filename)
    if suffix == ".pdf":
        return {"format": "pdf", "items": _analyze_pdf(data)}
    return {"format": "docx", "items": _analyze_docx(data)}


def source_mismatch_hint(file_text: str | None, raw_text: str) -> str | None:
    """临时文件提取文本与版本原文比对；可能不一致时返回非阻断提示。"""
    if not file_text or not file_text.strip():
        return _NO_TEXT_HINT
    lines = [line.strip() for line in file_text.splitlines() if line.strip()]
    if not lines:
        return _NO_TEXT_HINT
    raw_norm = re.sub(r"\s+", "", raw_text or "")
    matched = sum(1 for line in lines if re.sub(r"\s+", "", line) in raw_norm)
    if matched / len(lines) < 0.5:
        return _MISMATCH_HINT
    return None


def analyze_with_layout(
    parsed: Mapping[str, Any],
    filename: str,
    data: bytes,
    *,
    kind: str,
    mismatch_hint: str | None = None,
) -> dict[str, Any]:
    """文本检测（工单 11）+ 版式检测 → 一次分析；kind=text_only 时原样返回文本分析。"""
    from .ats_rules import analyze_text_ats

    analysis = analyze_text_ats(parsed)
    if kind == "text_only":
        return analysis

    layout = analyze_layout(filename, data)
    source: dict[str, Any] = {"kind": kind, "label": source_label(kind, filename), "name": filename}
    if mismatch_hint:
        source["mismatch_hint"] = mismatch_hint
    analysis["source"] = source

    replacements = layout["items"]
    for dimension in analysis["dimensions"]:
        for index, entry in enumerate(dimension["items"]):
            if entry["key"] in replacements:
                dimension["items"][index] = replacements[entry["key"]]
        detectable = [entry for entry in dimension["items"] if entry["status"] == "detectable"]
        if detectable:
            dimension["status"] = "detectable"
            dimension["score"] = round(sum(int(entry["score"]) for entry in detectable) / len(detectable), 1)
        else:
            dimension["status"] = "undetectable"
            dimension["score"] = None
        dimension["coverage"] = {"detectable": len(detectable), "total": len(dimension["items"])}

    detectable_dimensions = [d for d in analysis["dimensions"] if d["status"] == "detectable"]
    analysis["composite"] = {
        "score": (
            round(sum(float(d["score"]) for d in detectable_dimensions) / len(detectable_dimensions), 1)
            if detectable_dimensions
            else None
        ),
        "basis": "detectable_dimensions_mean",
        "detectable_dimensions": len(detectable_dimensions),
        "total_dimensions": len(analysis["dimensions"]),
    }
    all_items = [entry for dimension in analysis["dimensions"] for entry in dimension["items"]]
    analysis["coverage"] = {
        "dimensions_detectable": len(detectable_dimensions),
        "dimensions_total": len(analysis["dimensions"]),
        "items_detectable": sum(1 for entry in all_items if entry["status"] == "detectable"),
        "items_total": len(all_items),
    }
    # remediations 保持工单 11 的文本整改建议：版式问题只进检测项，永不写回
    return analysis
