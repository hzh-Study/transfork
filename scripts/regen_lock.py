# -*- coding: utf-8 -*-
"""重新生成 backend/requirements.lock.txt——强制使用仓库 venv 的 pip freeze。

用法（任意 python 都行，脚本会自己定位 venv）：
    python scripts/regen_lock.py

背景：此前用系统 python 跑 pip freeze 把 lock 清成了0个包；本脚本杜绝
「用哪个解释器全凭记性」——venv 不存在时直接报错而不是静默产出空 lock。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_FILE = ROOT / "backend" / "requirements.lock.txt"
CANDIDATES = [
    ROOT / ".venv" / "Scripts" / "python.exe",
    ROOT / ".venv" / "bin" / "python",
]


def venv_python() -> Path:
    for path in CANDIDATES:
        if path.exists():
            return path
    raise SystemExit("找不到仓库 venv（.venv/）——先创建：python -m venv .venv")


def main() -> int:
    py = venv_python()
    result = subprocess.run([str(py), "-m", "pip", "freeze"], capture_output=True, text=True, check=True)
    body = [line for line in result.stdout.splitlines() if line.strip()]
    if len(body) < 10:
        raise SystemExit(f"pip freeze 只产出 {len(body)} 个包，疑似解释器不对，拒绝写入空 lock")
    header: list[str] = []
    if LOCK_FILE.exists():
        for line in LOCK_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                header.append(line)
            else:
                break
    if not header:
        header = ["# 完整锁定文件（pip freeze）。重新生成：python scripts/regen_lock.py"]
    LOCK_FILE.write_text("\n".join(header + body) + "\n", encoding="utf-8")
    print(f"lock 已重生成：{len(body)} 个包（来自 {py}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
