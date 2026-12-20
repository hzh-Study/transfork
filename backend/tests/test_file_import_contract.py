# -*- coding: utf-8 -*-
"""工单 05：文件解析模块契约测试（固定字节夹具 → 提取文本 / 错误类型 / 文件限制）。

切口是 backend/app/file_import.py 的公共函数 `extract_resume_text(filename, data)`：
输入文件名与原始字节，要么返回非空提取文本，要么抛出带错误码与用户可读
原因的 ImportFileError。夹具由 fixtures/generate_fixtures.py 生成并固定提交。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.file_import import (
    MAX_IMPORT_BYTES,
    ImportFileError,
    extract_resume_text,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class TestExtraction:
    def test_text_pdf_extracts_lines(self) -> None:
        text = extract_resume_text("resume_text.pdf", fixture_bytes("resume_text.pdf"))
        assert text == (
            "John Doe - Software Engineer\n"
            "Email: john.doe@example.com\n"
            "Experience:\n"
            "- Built data pipelines at Acme Corp\n"
            "- Led migration to cloud"
        )

    def test_docx_extracts_paragraphs_in_order(self) -> None:
        text = extract_resume_text("resume_text.docx", fixture_bytes("resume_text.docx"))
        lines = text.split("\n")
        assert lines[0] == "## 个人信息"
        assert lines[1] == "张三 | 13800000000 | zhangsan@example.com"
        assert "星河科技 | 工程师" in lines
        assert "Python, FastAPI, Vue" in lines

    def test_docx_uppercase_extension_accepted(self) -> None:
        text = extract_resume_text("RESUME.DOCX", fixture_bytes("resume_text.docx"))
        assert "## 个人信息" in text


class TestRejections:
    def test_doc_rejected_with_reason(self) -> None:
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("resume_old.doc", fixture_bytes("resume_old.doc"))
        assert excinfo.value.code == "unsupported_format"
        assert ".doc" in excinfo.value.message

    def test_other_format_rejected(self) -> None:
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("notes.txt", b"hello world")
        assert excinfo.value.code == "unsupported_format"
        assert "PDF" in excinfo.value.message and ".docx" in excinfo.value.message

    def test_scanned_image_pdf_rejected(self) -> None:
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("scanned.pdf", fixture_bytes("scanned_image.pdf"))
        assert excinfo.value.code == "scanned_pdf"
        assert "扫描" in excinfo.value.message

    def test_encrypted_pdf_rejected(self) -> None:
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("locked.pdf", fixture_bytes("encrypted.pdf"))
        assert excinfo.value.code == "encrypted"
        assert "加密" in excinfo.value.message or "密码" in excinfo.value.message

    def test_empty_docx_rejected(self) -> None:
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("empty.docx", fixture_bytes("empty.docx"))
        assert excinfo.value.code == "empty_text"
        assert excinfo.value.message

    def test_corrupt_pdf_rejected(self) -> None:
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("broken.pdf", b"%PDF-1.4\nnot really a pdf")
        assert excinfo.value.code == "corrupt"

    def test_corrupt_docx_rejected(self) -> None:
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("broken.docx", b"PK\x03\x04 not a real zip archive")
        assert excinfo.value.code == "corrupt"


class TestFileLimits:
    def test_oversize_pdf_rejected_before_parsing(self) -> None:
        oversized = b"%PDF-1.4\n" + b"0" * (MAX_IMPORT_BYTES + 1)
        with pytest.raises(ImportFileError) as excinfo:
            extract_resume_text("huge.pdf", oversized)
        assert excinfo.value.code == "too_large"
        assert "20 MB" in excinfo.value.message

    def test_limit_is_twenty_megabytes(self) -> None:
        assert MAX_IMPORT_BYTES == 20 * 1024 * 1024
