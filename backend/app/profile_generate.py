# -*- coding: utf-8 -*-
"""档案生成简历的确定性拼装原语（V2 工单 06）。

从已核实职业档案条目与当次选中的身份资料字段纯函数拼装简历草稿：

- 固定「档案主类型 → 简历模块」映射（`DEFAULT_MODULE_BY_TYPE`），
  证书/奖项等无默认模块的主类型进入未识别内容，可用 `module_overrides`
  按条目重定向；
- 标准模块顺序 `MODULE_ORDER`，没有内容的模块不创建；
- `render_entry_text` 把条目内容字段渲染为结构化条目文本（证据说明与
  来源说明是档案元数据，只进来源快照，不进简历正文）；
- 身份资料只携带当次选中的字段（快照形状由 `app.identity` 提供）。

本模块不碰数据库、绝不调用模型——生成流程是确定性选材与拼装。
"""

from __future__ import annotations

import json
from typing import Any

#: 标准简历模块顺序（生成预览与拼装共用；顺序即用户看到的模块排序）。
MODULE_ORDER = (
    "personal_info",
    "work_experience",
    "project_experience",
    "skills",
    "education",
    "self_evaluation",
)

MODULE_LABELS: dict[str, str] = {
    "personal_info": "个人基础信息",
    "education": "教育经历",
    "work_experience": "工作经历",
    "project_experience": "项目经历",
    "skills": "技能清单",
    "self_evaluation": "自我评价",
}

#: 档案主类型 → 简历模块；None 表示无默认模块（内容进未识别内容）。
DEFAULT_MODULE_BY_TYPE: dict[str, str | None] = {
    "work_experience": "work_experience",
    "project_experience": "project_experience",
    "skill": "skills",
    "education": "education",
    "certificate": None,
    "award": None,
}


def format_period(time_start: str | None, time_end: str | None) -> str:
    start = (time_start or "").strip()
    end = (time_end or "").strip()
    if start and end:
        return f"{start} ~ {end}"
    return start or end or ""


def render_entry_text(entry: dict[str, Any]) -> str:
    """把档案条目内容字段渲染为一条结构化简历条目文本。

    首行标题串：标题｜组织｜时间范围（缺省项跳过）；其后为正文与标签行。
    `source_note`/`evidence` 是档案元数据，不进简历正文（只进来源快照）。
    """
    header: list[str] = []
    for value in (entry.get("title"), entry.get("org")):
        text = (value or "").strip()
        if text:
            header.append(text)
    period = format_period(entry.get("time_start"), entry.get("time_end"))
    if period:
        header.append(period)

    lines: list[str] = []
    if header:
        lines.append("｜".join(header))
    body = (entry.get("body") or "").strip()
    if body:
        lines.append(body)
    tags = entry.get("tags") or []
    tag_texts = [str(tag).strip() for tag in tags if str(tag).strip()]
    if tag_texts:
        lines.append("标签：" + "、".join(tag_texts))
    return "\n".join(lines).strip()


def render_identity_text(identity_snapshot: list[dict[str, Any]]) -> str:
    """当次选中的身份资料字段渲染为个人基础信息模块的一条条目。"""
    return "\n".join(
        f"{field.get('label') or field.get('kind')}：{field.get('value')}" for field in identity_snapshot
    ).strip()


def resolve_module(entry_type: str, entry_id: int, module_overrides: dict[int, str] | None = None) -> str | None:
    """条目最终归属模块：按条目覆盖优先，否则按主类型默认映射。"""
    overrides = module_overrides or {}
    if entry_id in overrides:
        return overrides[entry_id]
    return DEFAULT_MODULE_BY_TYPE.get(entry_type)


def assemble_draft(
    entries: list[dict[str, Any]],
    identity_snapshot: list[dict[str, Any]],
    module_overrides: dict[int, str] | None = None,
    manual_additions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把选中条目、身份字段与手动添加拼装为预览/生成共用的简历草稿。

    `entries` 必须是已核实且按用户期望顺序排列的条目内容字典
    （含 id/entry_type/内容字段）；未选中的条目不应出现在入参里。
    返回的 modules 只包含有内容的模块；无主模块的条目内容进入
    `unrecognized`（未识别内容），保证资料不丢失。
    """
    overrides = module_overrides or {}
    adds = manual_additions or []

    mapping: list[dict[str, Any]] = []
    buckets: dict[str, list[dict[str, Any]]] = {module: [] for module in MODULE_ORDER}
    order_entries: dict[str, list[int]] = {}
    unrecognized: list[str] = []

    for entry in entries:
        entry_id = int(entry["id"])
        module = resolve_module(str(entry["entry_type"]), entry_id, overrides)
        text = render_entry_text(entry)
        mapping.append(
            {
                "entry_id": entry_id,
                "entry_type": entry.get("entry_type"),
                "module": module,
                "title": entry.get("title"),
            }
        )
        if module is None:
            if text:
                unrecognized.append(text)
            continue
        buckets[module].append({"entry_id": entry_id, "text": text, "origin": "profile"})
        order_entries.setdefault(module, []).append(entry_id)

    if identity_snapshot:
        identity_text = render_identity_text(identity_snapshot)
        if identity_text:
            buckets["personal_info"].append({"text": identity_text, "origin": "identity"})

    for addition in adds:
        text = str(addition.get("text") or "").strip()
        if not text:
            continue
        module = addition.get("module")
        if module:
            buckets[module].append({"text": text, "origin": "manual"})
        else:
            unrecognized.append(text)

    modules = [
        {"type": module, "title": MODULE_LABELS[module], "entries": buckets[module]}
        for module in MODULE_ORDER
        if buckets[module]
    ]

    return {
        "modules": modules,
        "mapping": mapping,
        "order": {
            "modules": [module["type"] for module in modules],
            "entries": order_entries,
        },
        "identity_fields": list(identity_snapshot),
        "unrecognized": unrecognized,
        "manual_additions": [
            {"module": addition.get("module"), "text": str(addition.get("text") or "").strip()}
            for addition in adds
            if str(addition.get("text") or "").strip()
        ],
    }


def draft_to_raw_text(draft: dict[str, Any]) -> str:
    """把草稿拼装为原始简历文本（模块按标准顺序；未识别内容收尾归集）。

    未识别内容放在最后的非标准标题下：重新解析时该段落入未识别内容，
    与结构化草稿的归类保持一致。
    """
    blocks: list[str] = []
    for module in draft["modules"]:
        lines = [f"## {module['title']}"]
        for index, entry in enumerate(module["entries"]):
            if index:
                lines.append("")
            lines.append(entry["text"])
        blocks.append("\n".join(lines))
    if draft["unrecognized"]:
        lines = ["# 未归类内容"]
        for segment in draft["unrecognized"]:
            lines.append("")
            lines.append(segment)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks).strip() + "\n"


def draft_to_parsed(draft: dict[str, Any]) -> dict[str, Any]:
    """把草稿固化为结构化简历（rawText 由调用方回填；无空模块）。"""
    return {
        "rawText": "",
        "sections": [
            {
                "type": module["type"],
                "title": module["title"],
                "order": order,
                "entries": [entry["text"] for entry in module["entries"]],
            }
            for order, module in enumerate(draft["modules"])
        ],
        "unrecognizedSegments": list(draft["unrecognized"]),
    }


# ---------------------------------------------------------------------------
# 来源状态派生（读取端；存储的快照永不改写）
# ---------------------------------------------------------------------------

#: 来源状态词汇（spec 故事 78）：内容原样保留 / 改写 / 拆分 / 合并 / 已删除。
SOURCE_STATUSES = ("active", "modified", "split", "merged", "deleted")


def _nonempty_lines(text: str) -> list[str]:
    return [line for line in text.split("\n") if line.strip()]


def derive_entry_status(snapshot_text: str, current: list[str], siblings: list[str]) -> str:
    """把一条快照条目与当前内容比对，派生来源状态（确定性启发式）。

    规则顺序（契约测试固定）：
    1. 文本原样出现在当前条目列表 → `active`；
    2. 某个当前条目完整包含本条目且同时完整包含同模块另一快照条目 → `merged`；
    3. 没有单条完整包含，但本条目每一非空行都能在当前条目中找到 → `split`；
    4. 存在任意行级重叠（或当前条目是本条目的子串）→ `modified`；
    5. 零重叠：模块/未识别段为空 → `deleted`，否则视为就地改写 → `modified`。

    局限：整段替换与「在多个条目中删除其一」在无行级重叠时不可区分，
    按就地改写归入 modified——状态一定离开 active，方向语义次之。
    """
    if not snapshot_text.strip():
        return "active"
    if snapshot_text in current:
        return "active"
    for candidate in current:
        if snapshot_text in candidate and any(
            sibling and sibling != snapshot_text and sibling in candidate for sibling in siblings
        ):
            return "merged"
    lines = _nonempty_lines(snapshot_text)
    if lines and not any(snapshot_text in candidate for candidate in current):
        if all(any(line in candidate for candidate in current) for line in lines):
            return "split"
    if any(any(line in candidate for candidate in current) for line in lines):
        return "modified"
    if any(line in snapshot_text for candidate in current for line in _nonempty_lines(candidate)):
        return "modified"
    return "deleted" if not current else "modified"


def derive_profile_source_status(snapshot: dict[str, Any], parsed_json: str | None) -> dict[str, Any]:
    """为读回的档案生成来源快照附加派生视图（存储快照本身只读、不改写）。

    - 每个快照条目附加 `status`：与当前结构化内容（或未识别内容）比对得出；
    - 顶层 `content_outside_snapshot`：当前内容中存在创建时快照之外的文本
      （改写、手动新增等都会置 True，初始生成为 False）。
    """
    try:
        parsed = json.loads(parsed_json) if parsed_json else None
    except (TypeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        parsed = {}
    sections = parsed.get("sections") or []
    segments = [str(item) for item in parsed.get("unrecognizedSegments") or []]

    current_by_module: dict[str, list[str]] = {}
    for section in sections:
        module = str(section.get("type") or "")
        current_by_module.setdefault(module, []).extend(str(e) for e in section.get("entries") or [])

    snapshot_entries = list(snapshot.get("entries") or [])
    entries_out: list[dict[str, Any]] = []
    for entry in snapshot_entries:
        module = entry.get("module")
        current = current_by_module.get(str(module), []) if module else segments
        siblings = [str(other.get("text") or "") for other in snapshot_entries if other.get("module") == module]
        status = derive_entry_status(str(entry.get("text") or ""), current, siblings)
        entries_out.append({**entry, "status": status})

    known: set[str] = {
        str(entry.get("text") or "") for entry in snapshot_entries if str(entry.get("text") or "").strip()
    }
    known.update(
        str(item.get("text") or "")
        for item in snapshot.get("manual_additions") or []
        if str(item.get("text") or "").strip()
    )
    identity_text = render_identity_text(snapshot.get("identity_fields") or [])
    if identity_text:
        known.add(identity_text)

    outside = any(
        text not in known for section in sections for text in (str(e) for e in section.get("entries") or [])
    ) or any(text not in known for text in segments)

    return {**snapshot, "entries": entries_out, "content_outside_snapshot": outside}
