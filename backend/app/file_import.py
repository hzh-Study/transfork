# -*- coding: utf-8 -*-
"""本地文件导入提取（工单 05）：PDF / .docx → 非空文本，失败给出明确原因。

规格边界（docs/archive/offresume-v1/spec.md 实现决策）：
- 单文件上限 20 MB，仅支持文本型 PDF 与 `.docx`；
- 拒绝 `.doc`、扫描/图片 PDF、加密文件、空提取结果与损坏文件；
- 提取只读入内存，不落临时文件，失败不留任何痕迹（原子导入的前提）。

公共切口：`extract_resume_text(filename, data)`。抛出 `ImportFileError`，
带机器可读 `code` 与用户可读中文 `message`。
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile

MAX_IMPORT_BYTES = 20 * 1024 * 1024

_PDF_SUFFIX = ".pdf"
_DOCX_SUFFIX = ".docx"
_DOC_SUFFIX = ".doc"

_WORD_DOCUMENT_XML = "word/document.xml"
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ImportFileError(Exception):
    """导入文件被拒绝；code 供测试与上层分支，message 直接展示给用户。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _suffix_of(filename: str) -> str:
    name = (filename or "").strip().lower()
    dot = name.rfind(".")
    return name[dot:] if dot >= 0 else ""


def _check_size(data: bytes) -> None:
    if len(data) > MAX_IMPORT_BYTES:
        raise ImportFileError(
            "too_large",
            f"文件超过 {MAX_IMPORT_BYTES // (1024 * 1024)} MB 大小限制，请压缩或拆分后再导入。",
        )


def _check_format(filename: str) -> str:
    suffix = _suffix_of(filename)
    if suffix == _DOC_SUFFIX:
        raise ImportFileError(
            "unsupported_format",
            "不支持旧版 .doc 格式；请另存为文本型 PDF 或 .docx 后重试。",
        )
    if suffix not in {_PDF_SUFFIX, _DOCX_SUFFIX}:
        raise ImportFileError(
            "unsupported_format",
            "仅支持文本型 PDF（.pdf）和 Word（.docx）文件；.doc、图片及其他格式不受支持。",
        )
    return suffix


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ImportFileError(
                "encrypted",
                "PDF 文件已加密或受密码保护，请先解除密码后再导入。",
            )
        pages = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")
        text = "\n".join(pages)
    except ImportFileError:
        raise
    except PdfReadError as error:
        raise ImportFileError("corrupt", "PDF 文件损坏或无法读取，请确认文件完整后重试。") from error
    except Exception as error:  # noqa: BLE001 - 解析期任何异常都归为文件不可读
        raise ImportFileError("corrupt", "PDF 文件损坏或无法读取，请确认文件完整后重试。") from error

    if not text.strip():
        raise ImportFileError(
            "scanned_pdf",
            "未能在 PDF 中提取到文本，文件可能是扫描件或图片型 PDF；本版本不支持 OCR，请提供文本型 PDF。",
        )
    return text.strip()


def _extract_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if _WORD_DOCUMENT_XML not in archive.namelist():
                raise ImportFileError(
                    "corrupt",
                    ".docx 文件缺少正文内容，可能已损坏或不是有效的 Word 文档。",
                )
            xml_bytes = archive.read(_WORD_DOCUMENT_XML)
    except ImportFileError:
        raise
    except (zipfile.BadZipFile, KeyError, OSError) as error:
        raise ImportFileError("corrupt", ".docx 文件损坏或不是有效的 Word 文档，请确认后重试。") from error

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as error:
        raise ImportFileError("corrupt", ".docx 文件损坏或不是有效的 Word 文档，请确认后重试。") from error

    paragraphs: list[str] = []
    for paragraph in root.iter(f"{_WORD_NS}p"):
        fragments = [node.text or "" for node in paragraph.iter(f"{_WORD_NS}t")]
        paragraphs.append("".join(fragments).strip())
    text = "\n".join(paragraph for paragraph in paragraphs if paragraph)
    if not text.strip():
        raise ImportFileError("empty_text", "未能从 .docx 文件中提取到任何文本，文件内容可能为空。")
    return text


def extract_resume_text(filename: str, data: bytes) -> str:
    """从上传文件字节中提取非空简历文本；被拒绝时抛出 ImportFileError。"""
    _check_size(data)
    suffix = _check_format(filename)
    if suffix == _PDF_SUFFIX:
        return _extract_pdf(data)
    return _extract_docx(data)
