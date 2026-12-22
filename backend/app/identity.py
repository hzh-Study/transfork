# -*- coding: utf-8 -*-
"""身份资料领域原语（V2 工单 04）。

身份资料（姓名、电话、邮箱、住址等直接身份信息）只由可信使用者手动维护，
不从简历、职业档案或导入文件自动提取。本模块是不碰数据库的确定性纯函数层：

- `build_identity_snapshot`：生成时把「当次选中字段」固化成快照条目，
  供每份简历/面试记录/求职文档的输入快照存档（工单 06/08/09 消费形状）。
  身份资料本身不提供历史版本，历史归属各记录自己的快照。
- `release_identity_fields`：直接身份信息默认过滤原语——按字段值精确匹配
  文本中的出现处，未按次放行的一律替换为占位符，并报告实际放行/被过滤
  的字段 id，供生成预览展示实际外发范围。

匹配语义（契约测试固定）：值精确、区分大小写；空值不参与匹配；多字段值
重叠时按值长度从长到短处理，先命中的区段整体消费（放行或掩码），短值不
再在该区段内二次命中。`released` = 放行且值出现在过滤后文本中的字段；
`filtered` = 未放行、值出现在原文但已从过滤后文本中消失的字段——放行较长
值时其内部包含的短值随之可见，不算被过滤。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# 字段类别（工单 04 范围：姓名、电话、邮箱、住址 + 其他可选字段）。
IDENTITY_FIELD_KINDS = ("name", "phone", "email", "address", "other")

KIND_LABELS: dict[str, str] = {
    "name": "姓名",
    "phone": "电话",
    "email": "邮箱",
    "address": "住址",
    "other": "其他",
}

#: 未放行的直接身份信息在文本中的占位符（与 V1 过滤文案同族）。
MASK = "[已过滤身份信息]"


@dataclass(frozen=True)
class IdentityField:
    """一条身份资料字段（id 为 identity_fields 表主键）。"""

    id: int
    kind: str
    value: str
    label: str | None = None

    @property
    def display_label(self) -> str:
        if self.kind == "other" and self.label:
            return self.label
        return KIND_LABELS.get(self.kind, self.kind)


@dataclass(frozen=True)
class IdentityRelease:
    """一次按次放行的结果：过滤后文本 + 实际命中的放行/过滤字段 id（按 id 升序）。"""

    text: str
    released: tuple[int, ...]
    filtered: tuple[int, ...]


def kind_label(kind: str, label: str | None = None) -> str:
    if kind == "other" and label:
        return label
    return KIND_LABELS.get(kind, kind)


def mask_direct_identity_patterns(text: str) -> str:
    """按形态掩码直接身份信息（邮箱、电话、标签行）——V1 `filter_identity_info` 的核心。

    只做正则形态掩码，不依赖身份资料库；与 `release_identity_fields` 组合时
    应只作用于「未被按次放行」的文本区段，避免把已放行的值再次掩码。
    """
    filtered = re.sub(r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", MASK, text)

    def filter_phone(match: re.Match[str]) -> str:
        value = match.group(0)
        digits = re.sub(r"\D", "", value)
        if re.fullmatch(r"\d{4}\s*[-–—]\s*\d{4}", value) or len(digits) < 9:
            return value
        return MASK

    filtered = re.sub(r"(?<!\d)(?:\+?\d[\d ()-]{7,}\d)(?!\d)", filter_phone, filtered)
    return re.sub(r"(?im)^\s*(?:姓名|姓名：|电话|手机|邮箱|电子邮件|住址|地址)\s*[:：].*$", MASK, filtered)


def build_identity_snapshot(fields: Sequence[IdentityField], selected_ids: Iterable[int]) -> list[dict[str, object]]:
    """把选中的身份资料字段固化为快照条目（按字段 id 升序）。

    未选中、未知 id 的字段绝不进入快照——「未选择字段不进入生成内容或
    输入快照」的快照侧保证。
    """
    wanted = set(selected_ids)
    snapshot: list[dict[str, object]] = []
    for field in sorted(fields, key=lambda f: f.id):
        if field.id not in wanted:
            continue
        snapshot.append(
            {
                "field_id": field.id,
                "kind": field.kind,
                "label": kind_label(field.kind, field.label),
                "value": field.value,
            }
        )
    return snapshot


def release_identity_fields(
    text: str, fields: Sequence[IdentityField], allowed_ids: Iterable[int] = frozenset()
) -> IdentityRelease:
    """按次放行直接身份信息：默认过滤，未放行的字段值出现处替换为 MASK。

    `released` 只含「放行且值仍出现在输出中」的字段；`filtered` 只含
    「未放行、原文有而输出已消失」的字段。放行但未出现（或被更长的未放行
    值一并掩码）的字段两边都不报。
    """
    allowed = set(allowed_ids)
    candidates = [f for f in fields if f.value]
    candidates.sort(key=lambda f: len(f.value), reverse=True)

    # 段列表：("raw", 原文) / ("kept", 放行值) / ("masked", MASK)
    segments: list[tuple[str, str]] = [("raw", text)]
    for field in candidates:
        next_segments: list[tuple[str, str]] = []
        is_allowed = field.id in allowed
        for mode, chunk in segments:
            if mode != "raw" or field.value not in chunk:
                next_segments.append((mode, chunk))
                continue
            parts = chunk.split(field.value)
            for index, part in enumerate(parts):
                if part:
                    next_segments.append(("raw", part))
                if index < len(parts) - 1:
                    # 放行区段整体消费：短值不再在其中二次命中
                    next_segments.append(("kept", field.value) if is_allowed else ("masked", MASK))
        segments = next_segments

    out = "".join(chunk for _, chunk in segments)
    released = tuple(sorted(f.id for f in candidates if f.id in allowed and f.value in out))
    filtered = tuple(sorted(f.id for f in candidates if f.id not in allowed and f.value in text and f.value not in out))
    return IdentityRelease(text=out, released=released, filtered=filtered)
