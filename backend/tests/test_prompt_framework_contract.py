"""统一六段式系统提示框架契约（prompt-optimization AC-01/AC-02）。

观察 seam：各提示词生成函数的返回文本（公共可 import 接口）。
断言六段结构、输出前自检清单与「不引入示例」，不锁定段落内部措辞。
"""

import pytest

from app.job_documents import job_document_system_instruction
from app.main import (
    diagnosis_system_prompt,
    interview_system_prompt,
    matching_system_prompt,
    optimization_system_instruction,
    targeted_optimization_system_instruction,
)

SECTIONS = (
    "【角色定位】",
    "【任务目标】",
    "【输入说明】",
    "【事实与隐私边界】",
    "【输出契约】",
    "【输出前自检】",
)


def all_prompts() -> list[tuple[str, str]]:
    return [
        ("diagnosis", diagnosis_system_prompt()),
        ("optimization_full", optimization_system_instruction(True, "通用", "中度")),
        ("optimization_entry", optimization_system_instruction(False, "通用", "中度")),
        ("matching", matching_system_prompt()),
        ("targeted", targeted_optimization_system_instruction("通用", "中度")),
        ("job_document", job_document_system_instruction("cover_letter", {})),
        ("interview", interview_system_prompt(None)),
    ]


@pytest.mark.parametrize(
    ("name", "prompt"),
    all_prompts(),
    ids=[name for name, _ in all_prompts()],
)
def test_six_section_framework_present(name: str, prompt: str) -> None:
    """AC-01：每个系统提示都按六段式框架组织。"""
    for marker in SECTIONS:
        assert marker in prompt, f"{name} 提示词缺少 {marker}"


@pytest.mark.parametrize(
    ("name", "prompt"),
    all_prompts(),
    ids=[name for name, _ in all_prompts()],
)
def test_self_check_section_covers_key_dimensions(name: str, prompt: str) -> None:
    """AC-02：输出前自检清单覆盖事实有据、契约完整与边界遵守。"""
    self_check = prompt.split("【输出前自检】", 1)[1]
    assert "事实" in self_check, f"{name} 自检缺少事实有据项"
    assert "输出契约" in self_check, f"{name} 自检缺少输出契约项"
    assert "边界" in self_check, f"{name} 自检缺少边界遵守项"


@pytest.mark.parametrize(
    ("name", "prompt"),
    all_prompts(),
    ids=[name for name, _ in all_prompts()],
)
def test_no_few_shot_examples(name: str, prompt: str) -> None:
    """AC-02：纯指令式，不附示例内容（覆盖常见示例标记词，不止「示例」二字）。"""
    for marker in ("示例", "例如", "比如", "样例", "Sample", "e.g."):
        assert marker not in prompt, f"{name} 提示词疑似引入示例内容：命中 {marker!r}"
