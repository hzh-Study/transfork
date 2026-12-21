#!/usr/bin/env python
"""GLOSSARY `_Avoid_` 词条机械化检查（用户可见文案域）。

范围（与 CODING_STANDARDS「命名与用户可见文案」对齐）：
- backend/app/**/*.py：仅字符串字面量（ast 提取，天然排除注释/文档字符串以外的注释）
- frontend/src/**/*.vue：仅 <template> 块（用户可见文案所在）

词条来源：GLOSSARY.md 的 `_Avoid_` 行，按「、」拆分并剥掉条件括号；
带条件的词条（如「当前简历（过期时）」）语义依赖上下文，留给评审判断，不进本检查。
额外词内联：`原文`——在本仓库任何用户可见文案中均无合法用法（规范名：原始简历文本）。

行内豁免：同一行含 `glossary-allow` 标记则跳过（用于模型提示词等非用户可见但含词条的字符串）。

用法：python scripts/check-glossary-avoid.py   （pre-push 与 CI 调用；有违规 exit 1）
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GLOSSARY = ROOT / "GLOSSARY.md"

# 条件不进机械检查的词条之外，额外词内禁（见模块 docstring）
EXTRA_BANNED = {"原文"}
SUPPRESSION = "glossary-allow"


def load_banned() -> set[str]:
    banned: set[str] = set(EXTRA_BANNED)
    for line in GLOSSARY.read_text(encoding="utf-8").splitlines():
        if not line.startswith("_Avoid_: "):
            continue
        for term in line[len("_Avoid_: ") :].split("、"):
            term = term.strip()
            if not term or "（" in term:  # 带条件的词条留给评审
                continue
            banned.add(term)
    return banned


def check_text(text: str, banned: set[str]) -> list[str]:
    hits = []
    for term in sorted(banned):
        if term in text:
            hits.append(term)
    return hits


def scan_python(banned: set[str]) -> list[str]:
    findings = []
    for path in sorted((ROOT / "backend" / "app").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        try:
            tree = ast.parse(source)
        except SyntaxError as e:  # 语法错误由 compileall/ruff 负责，这里直接失败
            print(f"{path}: 无法解析: {e}", file=sys.stderr)
            sys.exit(2)
        # docstring 是代码文档，不是用户可见文案——与注释同样不在标准管辖内
        docstrings: set[ast.AST] = set()
        for parent in ast.walk(tree):
            body = getattr(parent, "body", None)
            if (
                isinstance(body, list)
                and body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstrings.add(body[0].value)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if node in docstrings:
                continue
            if SUPPRESSION in (lines[node.lineno - 1] if node.lineno <= len(lines) else ""):
                continue
            for term in check_text(node.value, banned):
                snippet = (lines[node.lineno - 1] if node.lineno <= len(lines) else node.value).strip()
                findings.append(f"{path.relative_to(ROOT)}:{node.lineno}: [{term}] {snippet[:120]}")
    return findings


def scan_vue_templates(banned: set[str]) -> list[str]:
    findings = []
    for path in sorted((ROOT / "frontend" / "src").rglob("*.vue")):
        source = path.read_text(encoding="utf-8")
        m = re.search(r"<template>([\s\S]*)</template>", source)
        if not m:
            continue
        start_line = source[: m.start()].count("\n") + 1
        for offset, line in enumerate(m.group(1).splitlines()):
            if SUPPRESSION in line:
                continue
            for term in check_text(line, banned):
                findings.append(f"{path.relative_to(ROOT)}:{start_line + offset}: [{term}] {line.strip()[:120]}")
    return findings


def main() -> int:
    banned = load_banned()
    findings = scan_python(banned) + scan_vue_templates(banned)
    if findings:
        print("GLOSSARY _Avoid_ 词条出现在用户可见文案域：", file=sys.stderr)
        for f in findings:
            print(f"  {f}", file=sys.stderr)
        print("（规范名见 GLOSSARY.md；非用户可见的合法用途加行内 glossary-allow 标记）", file=sys.stderr)
        return 1
    print(f"glossary-avoid: 通过（检查 {len(banned)} 个词条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
