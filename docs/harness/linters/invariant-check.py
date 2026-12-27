#!/usr/bin/env python3
"""HelixHarness invariant baseline checks (stdlib only, Python 3.10+).

Locates the repo root from this file's position (parents[3]), never from CWD.
Warning-oriented for soft facts; hard failures only when a confirmed normative
anchor (ADR / entry / required docs) is missing. Exit 0 when nothing fails.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

# Confirmed normative anchors (see docs/harness/invariants/biz.md).
REQUIRED_PATHS = [
    "docs/harness/index.md",
    "docs/knowledge/index.md",
    "docs/knowledge/project-context.md",
    "docs/adr/0001-single-trusted-user-instance.md",
    "docs/adr/0002-versioned-resume-parse-state.md",
    "docs/adr/0003-envelope-data-encryption.md",
    "GLOSSARY.md",
    "CODING_STANDARDS.md",
]

# Soft structure checks — report only.
SOFT_PATHS = [
    "backend/app/main.py",
    "docs/knowledge/architecture.md",
    "docs/knowledge/domain-model.md",
    "docs/knowledge/service-boundary.md",
    "docs/knowledge/service-meta.yaml",
]

# Patterns that would violate confirmed constraints if introduced casually.
# These are heuristics for review aid, not a full security scanner.
FORBIDDEN_PATTERNS: list[tuple[str, str, str]] = [
    (
        r"JWT|json\.web\.token|OAuth2PasswordBearer",
        "backend",
        "账号体系可能违反 ADR-0001 单可信使用者实例（确认是否应改 ADR）",
    ),
    (
        r"\bSELECT\s+\*\s+FROM\b",
        "backend/app",
        "裸 SELECT * 风格提示（评审确认是否拉取超大加密列）",
    ),
]


def main() -> int:
    print("=== HelixHarness invariant-check ===")
    print(f"root={ROOT}")
    hard_fail = 0
    warn = 0

    if not ROOT.is_dir():
        print("FATAL: project root not resolvable from script location")
        return 2

    for rel in REQUIRED_PATHS:
        path = ROOT / rel
        if path.is_file() or path.is_dir():
            print(f"OK  {rel}")
        else:
            print(f"FAIL missing required anchor: {rel}")
            hard_fail += 1

    for rel in SOFT_PATHS:
        path = ROOT / rel
        if path.is_file() or path.is_dir():
            print(f"OK  {rel}")
        else:
            print(f"WARN missing soft path: {rel}")
            warn += 1

    for pattern, scope, message in FORBIDDEN_PATTERNS:
        base = ROOT / scope
        if not base.exists():
            continue
        rx = re.compile(pattern, re.IGNORECASE)
        hits = 0
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix not in {".py", ".md", ".ts", ".vue", ".js", ".yaml", ".yml"}:
                continue
            if any(part in {"node_modules", "__pycache__", ".venv", "dist"} for part in path.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if rx.search(text):
                hits += 1
                if hits <= 3:
                    print(f"WARN pattern '{pattern}' in {path.relative_to(ROOT)}: {message}")
        if hits:
            warn += hits

    if hard_fail:
        print(f"=== FAIL: {hard_fail} required anchor(s) missing, {warn} warning(s) ===")
        return 1

    if warn == 0:
        print("No invariant violations detected.")
    else:
        print(f"Completed with {warn} warning(s); no hard failures.")
    print("=== invariant-check complete ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
