"""统一六段式系统提示框架（prompt-optimization D-03）。

所有发给模型的系统提示经 ``build_system_prompt`` 组装为固定六段：
角色定位 → 任务目标 → 输入说明 → 事实与隐私边界 → 输出契约 → 输出前自检。
纯指令式（D-06）：不附 few-shot 示例。提示词生成函数保持可独立 import 测试。
"""

from __future__ import annotations

from collections.abc import Sequence

# 段标记唯一事实源（组装引用这些常量；测试自声明 SECTIONS 保持独立 oracle）
ROLE_MARKER = "【角色定位】"
TASK_MARKER = "【任务目标】"
INPUT_MARKER = "【输入说明】"
BOUNDARY_MARKER = "【事实与隐私边界】"
CONTRACT_MARKER = "【输出契约】"
SELF_CHECK_MARKER = "【输出前自检】"


def build_system_prompt(
    *,
    role: str,
    task: str,
    input_spec: str,
    boundaries: Sequence[str],
    output_contract: str,
    self_checks: Sequence[str],
    trailing: str = "",
) -> str:
    """按六段式框架组装系统提示。

    ``self_checks`` 为输出前逐项自检清单；``trailing`` 以独立行块追加在
    六段之后（如用户模板偏好行），不新增六段之一，事实与隐私约束优先级不变。
    """
    if not boundaries:
        raise ValueError("boundaries 不能为空：事实与隐私边界是提示词的硬约束段。")
    if not self_checks:
        raise ValueError("self_checks 不能为空：输出前自检是提示词的必备段。")
    numbered_checks = "；".join(f"{index}) {check}" for index, check in enumerate(self_checks, start=1))
    parts = [
        f"{ROLE_MARKER}{role}",
        f"{TASK_MARKER}{task}",
        f"{INPUT_MARKER}{input_spec}",
        BOUNDARY_MARKER + " ".join(str(item) for item in boundaries),
        f"{CONTRACT_MARKER}{output_contract}",
        f"{SELF_CHECK_MARKER}输出前逐项确认：{numbered_checks}。全部满足后再输出。",
    ]
    if trailing:
        parts.append(trailing)
    return "\n".join(parts)
