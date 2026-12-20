# -*- coding: utf-8 -*-
"""校验 requirements 的钉住版本全部原样出现在 requirements.lock 中。

纯文件比对、不依赖安装环境——CI backend job 与 pre-push 钩子均可用。
只做正向检查（requirements ⊆ lock）：lock 中多出的传递依赖是正常的。

用法：.venv/Scripts/python.exe scripts/check-lock-sync.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQ_FILES = [ROOT / "backend" / "requirements.txt", ROOT / "backend" / "requirements-dev.txt"]
LOCK_FILE = ROOT / "backend" / "requirements.lock.txt"
PIN_RE = re.compile(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?\s*==\s*([A-Za-z0-9_.\-+]+)")


def parse_pins(path: Path) -> list[tuple[str, str]]:
    pins: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        m = PIN_RE.match(line)
        if not m:
            raise SystemExit(f"{path.name}: 无法解析的依赖行（必须 name==version 钉住）: {line!r}")
        pins.append((m.group(1).lower(), m.group(2)))
    return pins


def main() -> int:
    lock_pins: dict[str, str] = {}
    for name, ver in parse_pins(LOCK_FILE):
        lock_pins[name] = ver
    missing: list[str] = []
    mismatched: list[str] = []
    for req_file in REQ_FILES:
        for name, ver in parse_pins(req_file):
            if name not in lock_pins:
                missing.append(f"{req_file.name}: {name}=={ver}")
            elif lock_pins[name] != ver:
                mismatched.append(f"{name}: {req_file.name} 要求 {ver}，lock 为 {lock_pins[name]}")
    if missing or mismatched:
        print("lock 与 requirements 不同步：", file=sys.stderr)
        for item in missing:
            print(f"  缺失于 lock: {item}", file=sys.stderr)
        for item in mismatched:
            print(f"  版本不一致: {item}", file=sys.stderr)
        print("重新生成: .venv/Scripts/python.exe scripts/regen_lock.py", file=sys.stderr)
        return 1
    total = len(parse_pins(REQ_FILES[0])) + len(parse_pins(REQ_FILES[1]))
    print(f"lock 同步检查通过：requirements {total} 个钉住版本全部在 lock 中")
    return 0


if __name__ == "__main__":
    sys.exit(main())
