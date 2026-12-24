#!/usr/bin/env python
"""Vue 模板 e2e 锚点属性保全检查（只增不删）。

e2e（Playwright）靠这些锚点定位，模板里静默删除会让5 分钟的 E2E 才发现
（本会话重构 15 视图时人工比对了 7+ 次，此脚本将其机械化）：

- data-testid / :data-testid        —— getByTestId（动态绑定整值比对，
                                      模板串前缀即 e2e 的前缀匹配锚）
- aria-label / :aria-label          —— getByLabel、region/dialog 可访问名
- role / :role                      —— getByRole 语义
- aria-labelledby（含动态）          —— region 命名
- for / :for 与 id / :id            —— label 关联（getByLabel 解析链）

语义：对 merge-base(base, HEAD) 与 HEAD 两版逐文件比对，base 中出现的
(属性名, 属性值) 必须在新版继续出现（超集）；新增不拦。

豁免：有意删除（功能移除）时，在提交信息加一行
    drop-vue-attrs: frontend/src/views/Foo.vue
（可多行多文件），列出的文件整体跳过检查。

用法：python scripts/check-vue-attrs.py [--base <ref>] [--worktree]
  --base      比对基线（默认：$VUE_ATTRS_BASE > $GITHUB_BASE_REF 的
              origin/<ref> > origin/main，均经 merge-base 解析）
  --worktree  与工作区比对（默认与 HEAD 比对；pre-push/CI 推的是 commit）
（pre-push 与 CI 调用；有未豁免的删除 exit 1）
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 静态属性（值在引号里原样保存）
_STATIC = ("data-testid", "aria-label", "role", "aria-labelledby", "for", "id")
# 动态绑定属性（:name="expr"，整段 expr 比对）
_DYNAMIC = ("data-testid", "aria-label", "role", "aria-labelledby", "for", "id")

# 静态：属性名前不能有 :（排除绑定）或单词字符/连字符
_PAT_STATIC = re.compile(
    r"(?<![:\w-])(" + "|".join(map(re.escape, _STATIC)) + r')="([^"]*)"'
)
# 动态：:name="expr"
_PAT_DYNAMIC = re.compile(
    r":(" + "|".join(map(re.escape, _DYNAMIC)) + r')="([^"]*)"'
)
# 豁免：drop-vue-attrs: path1, path2
_PAT_EXEMPT = re.compile(r"^drop-vue-attrs:\s*(.+)$", re.MULTILINE)


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def extract_attrs(text: str) -> set[tuple[str, str]]:
    """提取模板锚点属性集合；(属性名, 属性值)。"""
    attrs: set[tuple[str, str]] = set()
    for m in _PAT_STATIC.finditer(text):
        attrs.add((m.group(1), m.group(2)))
    for m in _PAT_DYNAMIC.finditer(text):
        attrs.add((":" + m.group(1), m.group(2)))
    return attrs


def resolve_base(explicit: str | None) -> str | None:
    """确定比对基线 ref，返回 merge-base sha（失败返回 None=跳过）。"""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_base = os.environ.get("VUE_ATTRS_BASE", "").strip()
    if env_base and env_base != "0" * 40:
        candidates.append(env_base)
    base_ref = os.environ.get("GITHUB_BASE_REF", "").strip()
    if base_ref:
        candidates.append(f"origin/{base_ref}")
    candidates.append("origin/main")
    for ref in candidates:
        try:
            mb = git("merge-base", ref, "HEAD", check=False)
        except FileNotFoundError:
            print("vue-attrs: git 不可用", file=sys.stderr)
            sys.exit(2)
        if mb.returncode == 0 and mb.stdout.strip():
            return mb.stdout.strip()
    return None


def load_exemptions(merge_base: str) -> set[str]:
    """收集 merge-base..HEAD 提交信息里的 drop-vue-attrs 豁免文件。"""
    log = git("log", f"{merge_base}..HEAD", "--format=%B", check=False)
    if log.returncode != 0:
        return set()
    exempt: set[str] = set()
    for m in _PAT_EXEMPT.finditer(log.stdout):
        for part in re.split(r"[,\s]+", m.group(1)):
            if part:
                exempt.add(part.strip())
    return exempt


def main() -> int:
    parser = argparse.ArgumentParser(description="Vue 模板锚点属性保全检查")
    parser.add_argument("--base", default=None, help="比对基线 ref")
    parser.add_argument(
        "--worktree",
        action="store_true",
        help="与工作区比对（默认与 HEAD 比对）",
    )
    args = parser.parse_args()

    merge_base = resolve_base(args.base)
    if merge_base is None:
        print("vue-attrs: 跳过（找不到比对基线，如 origin/main）")
        return 0

    diff_args = ["diff", "--name-only", "--diff-filter=MD", merge_base]
    if not args.worktree:
        diff_args.append("HEAD")
    diff = git(
        *diff_args,
        "--",
        "frontend/src",
        check=False,
    )
    if diff.returncode != 0:
        print(f"vue-attrs: git diff 失败: {diff.stderr.strip()}", file=sys.stderr)
        return 2
    files = [p for p in diff.stdout.splitlines() if p.endswith(".vue")]
    if not files:
        print("vue-attrs: 通过（无改动的 .vue 文件）")
        return 0

    exempt = load_exemptions(merge_base)
    findings: list[str] = []
    checked = 0

    for path in files:
        if path in exempt:
            continue
        old = git("show", f"{merge_base}:{path}", check=False)
        if old.returncode != 0:
            continue  # 新增文件：无基线要求
        if args.worktree:
            new_path = ROOT / path
            if not new_path.exists():
                findings.append(f"{path}: 文件被删除（e2e 锚点随之全部失效）")
                continue
            new_text = new_path.read_text(encoding="utf-8")
        else:
            new = git("show", f"HEAD:{path}", check=False)
            if new.returncode != 0:
                findings.append(f"{path}: 文件被删除（e2e 锚点随之全部失效）")
                continue
            new_text = new.stdout

        checked += 1
        old_attrs = extract_attrs(old.stdout)
        new_attrs = extract_attrs(new_text)
        for name, value in sorted(old_attrs - new_attrs):
            shown = value if len(value) <= 80 else value[:77] + "..."
            findings.append(f'{path}: 删除锚点 {name}="{shown}"')

    if findings:
        print("Vue 模板 e2e 锚点属性被删除（e2e 将在 5 分钟后才失败）：", file=sys.stderr)
        for f in findings:
            print(f"  {f}", file=sys.stderr)
        print(
            "恢复该属性；确属功能移除时在提交信息加：\n"
            "  drop-vue-attrs: <相对路径>（可多行多文件）",
            file=sys.stderr,
        )
        return 1

    skipped = len(exempt & set(files))
    note = f"，豁免 {skipped} 个文件" if skipped else ""
    print(f"vue-attrs: 通过（检查 {checked} 个文件{note}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
