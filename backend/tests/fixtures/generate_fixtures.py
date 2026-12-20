# -*- coding: utf-8 -*-
"""重新生成导入契约测试的固定字节夹具（工单 05）。

用法（仓库根目录）：
    .venv/Scripts/python.exe backend/tests/fixtures/generate_fixtures.py

夹具一经生成即固定提交；只有需要更换样例内容时才重跑本脚本。
依赖：pypdf（加密夹具用其 writer.encrypt）。
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from pypdf import PdfWriter

HERE = Path(__file__).resolve().parent

PDF_TEXT_LINES = [
    "John Doe - Software Engineer",
    "Email: john.doe@example.com",
    "Experience:",
    "- Built data pipelines at Acme Corp",
    "- Led migration to cloud",
]

DOCX_PARAGRAPHS = [
    "## 个人信息",
    "张三 | 13800000000 | zhangsan@example.com",
    "## 工作经历",
    "星河科技 | 工程师",
    "- 负责服务开发",
    "- 主导导入功能落地",
    "## 技能清单",
    "Python, FastAPI, Vue",
]


def _build_pdf(lines: list[str], *, image_only: bool = False) -> bytes:
    """手工构建最小文本型 PDF（或无文本的内容流，用于模拟扫描件）。"""
    if image_only:
        # 只画一个矩形填充页面，不含任何文本绘制操作
        content = b"0.9 g 72 72 468 648 re f\n"
    else:
        ops = [b"BT /F1 11 Tf 72 720 Td 14 TL\n"]
        for index, line in enumerate(lines):
            if index:
                ops.append(b"T*\n")
            escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            ops.append(f"({escaped}) Tj\n".encode("latin-1"))
        ops.append(b"ET\n")
        content = b"".join(ops)

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n").encode()
    return bytes(out)


def _build_docx(paragraphs: list[str]) -> bytes:
    body_parts = []
    for text in paragraphs:
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        body_parts.append(f'<w:p><w:r><w:t xml:space="preserve">{escaped}</w:t></w:r></w:p>')
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(body_parts) + "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document_xml)
    return buffer.getvalue()


def _build_encrypted_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret-password")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def main() -> None:
    (HERE / "resume_text.pdf").write_bytes(_build_pdf(PDF_TEXT_LINES))
    (HERE / "scanned_image.pdf").write_bytes(_build_pdf([], image_only=True))
    (HERE / "encrypted.pdf").write_bytes(_build_encrypted_pdf())
    (HERE / "resume_text.docx").write_bytes(_build_docx(DOCX_PARAGRAPHS))
    (HERE / "empty.docx").write_bytes(_build_docx([]))
    # 旧式 .doc：OLE 复合文档魔数 + 填充（仅用于扩展名拒绝路径）
    (HERE / "resume_old.doc").write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 64)
    print("fixtures written to", HERE)


if __name__ == "__main__":
    main()
