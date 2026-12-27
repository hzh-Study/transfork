"""求职配套文档领域原语（V2 工单 09）。

确定性纯函数层，不碰数据库（模式同 identity.py / export_documents.py）：

- 文档类型与场景字段校验：求职信、投递邮件、HR 沟通话术、自我介绍四类独立
  记录；每类有自己的场景字段，自我介绍必须声明 1/3 分钟目标，沟通渠道只是
  生成上下文（本应用从不自动发送任何消息）。
- 最终外发文本渲染与身份过滤：把当前有效简历、已核实档案条目、岗位目标
  （职位/公司/JD）、当次选中的身份字段与本次补充上下文渲染为 outbound_text；
  直接身份信息默认过滤，未按次放行的字段值与文本中的形态 PII 一律掩码，
  放行的字段值在区段内保留（复用 app.identity 原语）。
- 输入快照组装：结构化输入（简历/档案/身份/目标/场景/上下文）+ 过滤后的
  outbound_text + 过滤结果；快照整体固定在生成任务与求职文档记录上。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from app.export_documents import blocks_from_text
from app.identity import (
    IdentityField,
    IdentityRelease,
    mask_direct_identity_patterns,
    release_identity_fields,
)
from app.prompt_framework import build_system_prompt

DOC_TYPES = ("cover_letter", "application_email", "hr_message", "self_intro")

DOC_TYPE_LABELS: dict[str, str] = {
    "cover_letter": "求职信",
    "application_email": "投递邮件",
    "hr_message": "HR 沟通话术",
    "self_intro": "自我介绍",
}

INTRO_DURATIONS = ("1min", "3min")
INTRO_DURATION_LABELS: dict[str, str] = {"1min": "1 分钟", "3min": "3 分钟"}

# 场景字段 → 允许的文档类型（未列出的字段只允许 tone / user_context）
_SCENARIO_FIELD_TYPES: dict[str, tuple[str, ...]] = {
    "salutation": ("cover_letter", "application_email"),
    "email_subject": ("application_email",),
    "channel": ("hr_message",),
    "intro_duration": ("self_intro",),
}


class DocScenarioError(ValueError):
    """场景字段不合法：路由转成 422，消息为可直接展示的中文说明。"""


def validate_scenario(
    doc_type: str,
    *,
    tone: str | None = None,
    salutation: str | None = None,
    email_subject: str | None = None,
    channel: str | None = None,
    intro_duration: str | None = None,
) -> dict[str, str | None]:
    """校验文档类型与场景字段，返回归一化场景字典（未用字段为 None）。"""
    if doc_type not in DOC_TYPES:
        raise DocScenarioError(f"不支持的文档类型：{doc_type}。")
    provided = {
        "salutation": salutation,
        "email_subject": email_subject,
        "channel": channel,
        "intro_duration": intro_duration,
    }
    for field, value in provided.items():
        if value is None:
            continue
        allowed_types = _SCENARIO_FIELD_TYPES[field]
        if doc_type not in allowed_types:
            labels = "、".join(DOC_TYPE_LABELS[item] for item in allowed_types)
            raise DocScenarioError(f"场景字段「{field}」只适用于 {labels}。")
    if doc_type == "self_intro":
        if intro_duration not in INTRO_DURATIONS:
            raise DocScenarioError("自我介绍必须选择 1 分钟或 3 分钟目标。")
    elif intro_duration is not None:  # 上方 allowed_types 已覆盖，保底防御
        raise DocScenarioError("自我介绍时长只适用于自我介绍文档。")
    return {
        "tone": tone,
        "salutation": salutation,
        "email_subject": email_subject,
        "channel": channel,
        "intro_duration": intro_duration,
    }


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _render_resume(resume: Mapping[str, Any]) -> list[str]:
    lines = ["【简历内容】"]
    for section in resume.get("sections") or []:
        title = _clean(section.get("title") or section.get("type"))
        entries = [_clean(entry) for entry in section.get("entries") or [] if _clean(entry)]
        if not entries:
            continue
        if title:
            lines.append(f"## {title}")
        lines.extend(entries)
        lines.append("")
    for fragment in resume.get("unrecognized_segments") or []:
        if _clean(fragment):
            lines.append(_clean(fragment))
            lines.append("")
    return lines


def _render_career_entries(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = ["【职业档案条目】"]
    for entry in entries:
        head_parts = [
            part
            for part in (
                _clean(entry.get("title")),
                _clean(entry.get("org")),
                " · ".join(part for part in (_clean(entry.get("time_start")), _clean(entry.get("time_end"))) if part),
            )
            if part
        ]
        if head_parts:
            lines.append("- " + "｜".join(head_parts))
        body = _clean(entry.get("body"))
        if body:
            lines.append(f"  {body}")
    lines.append("")
    return lines


def _render_target(target: Mapping[str, Any]) -> list[str]:
    lines = ["【岗位目标】"]
    position = _clean(target.get("position_name"))
    company = _clean(target.get("company"))
    if position or company:
        lines.append("职位：" + "｜".join(part for part in (position, company) if part))
    jd = _clean(target.get("jd"))
    if jd:
        lines.append("JD：")
        lines.append(jd)
    lines.append("")
    return lines


def _render_identity(selected: Sequence[IdentityField]) -> list[str]:
    if not selected:
        return []
    lines = ["【身份信息】"]
    for field in selected:
        lines.append(f"{field.display_label}：{field.value}")
    lines.append("")
    return lines


def _scenario_lines(doc_type: str, scenario: Mapping[str, str | None]) -> list[str]:
    lines = ["【生成要求】", f"文档类型：{DOC_TYPE_LABELS[doc_type]}"]
    if scenario.get("tone"):
        lines.append(f"语气：{_clean(scenario['tone'])}")
    if scenario.get("salutation"):
        lines.append(f"称呼：{_clean(scenario['salutation'])}")
    if scenario.get("email_subject"):
        lines.append(f"邮件主题：{_clean(scenario['email_subject'])}")
    if scenario.get("channel"):
        lines.append(f"沟通渠道（仅作上下文，不自动发送）：{_clean(scenario['channel'])}")
    if scenario.get("intro_duration"):
        lines.append(f"自我介绍时长：{INTRO_DURATION_LABELS.get(_clean(scenario['intro_duration']), '')}")
    lines.append("")
    return lines


def _mask_outside_released(text: str, released_values: Sequence[str]) -> str:
    """对未放行区段做形态 PII 掩码；放行值整体保留，不被二次掩码。"""
    values = sorted({value for value in released_values if value}, key=len, reverse=True)
    segments: list[tuple[str, str]] = [("raw", text)]
    for value in values:
        next_segments: list[tuple[str, str]] = []
        for mode, chunk in segments:
            if mode != "raw" or value not in chunk:
                next_segments.append((mode, chunk))
                continue
            parts = chunk.split(value)
            for index, part in enumerate(parts):
                if part:
                    next_segments.append(("raw", part))
                if index < len(parts) - 1:
                    next_segments.append(("kept", value))
        segments = next_segments
    return "".join(mask_direct_identity_patterns(chunk) if mode == "raw" else chunk for mode, chunk in segments)


def render_and_filter_outbound(
    *,
    doc_type: str,
    scenario: Mapping[str, str | None],
    resume: Mapping[str, Any] | None,
    career_entries: Sequence[Mapping[str, Any]],
    job_target: Mapping[str, Any] | None,
    selected_identity: Sequence[IdentityField],
    all_identity: Sequence[IdentityField],
    allowed_identity_ids: Sequence[int],
    user_context: str | None,
) -> tuple[str, IdentityRelease]:
    """渲染最终外发文本并执行身份过滤：默认过滤、按次放行。

    返回 (outbound_text, release)；release 报告实际放行/被过滤字段 id，
    供发送预览展示实际外发范围。
    """
    parts: list[str] = []
    parts.extend(_scenario_lines(doc_type, scenario))
    if resume is not None:
        parts.extend(_render_resume(resume))
    if career_entries:
        parts.extend(_render_career_entries(career_entries))
    if job_target is not None:
        parts.extend(_render_target(job_target))
    parts.extend(_render_identity(selected_identity))
    if _clean(user_context):
        parts.append("【补充上下文】")
        parts.append(_clean(user_context))
        parts.append("")
    raw_text = "\n".join(parts).strip()

    release = release_identity_fields(raw_text, all_identity, allowed_ids=allowed_identity_ids)
    released_values = [field.value for field in all_identity if field.id in release.released]
    outbound = _mask_outside_released(release.text, released_values)
    return outbound, release


def build_job_document_snapshot(
    *,
    doc_type: str,
    title: str,
    purpose: str | None,
    scenario: Mapping[str, str | None],
    resume: Mapping[str, Any] | None,
    career_entries: Sequence[Mapping[str, Any]],
    job_target: Mapping[str, Any] | None,
    selected_identity: Sequence[IdentityField],
    all_identity: Sequence[IdentityField],
    allowed_identity_ids: Sequence[int],
    user_context: str | None,
) -> dict[str, Any]:
    """组装求职文档输入快照：结构化输入 + 过滤后的 outbound_text + 过滤结果。

    outbound_text 是唯一会被发送给模型服务的正文；结构化输入只随记录存档
    （输入快照），用于追溯与重试展示。
    """
    outbound, release = render_and_filter_outbound(
        doc_type=doc_type,
        scenario=scenario,
        resume=resume,
        career_entries=career_entries,
        job_target=job_target,
        selected_identity=selected_identity,
        all_identity=all_identity,
        allowed_identity_ids=allowed_identity_ids,
        user_context=user_context,
    )
    snapshot: dict[str, Any] = {
        "scope": "job_document",
        "doc_type": doc_type,
        "title": title,
        "purpose": purpose,
        "scenario": dict(scenario),
        "outbound_text": outbound,
        "identity_filter": {"released": list(release.released), "filtered": list(release.filtered)},
        "user_context": user_context,
    }
    if resume is not None:
        snapshot["resume"] = dict(resume)
    if career_entries:
        snapshot["career_entries"] = [dict(entry) for entry in career_entries]
    if job_target is not None:
        snapshot["job_target"] = dict(job_target)
    if selected_identity:
        snapshot["identity_fields"] = [
            {
                "field_id": field.id,
                "kind": field.kind,
                "label": field.display_label,
                "value": field.value,
            }
            for field in selected_identity
        ]
    return snapshot


def _parse_fenced_json(content: str) -> Any:
    """剥去模型输出外层 Markdown 代码围栏后解析 JSON（与 main.parse_fenced_json 同语义）。"""
    value = content.strip()
    if value.startswith("```json"):
        value = value[7:].strip()
    elif value.startswith("```"):
        value = value[3:].strip()
    if value.endswith("```"):
        value = value[:-3].strip()
    return json.loads(value)


_TYPE_INSTRUCTIONS: dict[str, str] = {
    "cover_letter": "根据输入资料撰写一封求职信：说明申请意愿并用输入中的经历支撑匹配点。",
    "application_email": "根据输入资料撰写投递邮件正文：包含申请意愿与简要亮点；邮件主题由输入的场景字段给出，写进 document 开头一行。",
    "hr_message": "根据输入资料撰写与 HR 的沟通话术：适用于输入中给定的沟通渠道场景（仅作上下文，本应用不会代为发送）。",
    "self_intro": "根据输入资料撰写自我介绍：严格按输入给定的时长目标（1 分钟或 3 分钟）控制篇幅。",
}


def job_document_system_instruction(doc_type: str, scenario: Mapping[str, str | None], *, trailing: str = "") -> str:
    """求职文档系统提示：类型任务 + 事实边界 + 需核实标记 + 严格 JSON 契约。

    独立成函数：测试可断言实际发送的类型规则与事实约束。
    ``trailing`` 以独立行块追加在六段之后（如用户模板偏好行），不新增六段之一。
    """
    type_part = _TYPE_INSTRUCTIONS.get(doc_type, _TYPE_INSTRUCTIONS["cover_letter"])
    duration = ""
    if scenario.get("intro_duration"):
        duration = f"自我介绍时长目标：{INTRO_DURATION_LABELS.get(_clean(scenario['intro_duration']), '')}。"
    return build_system_prompt(
        role="你是求职文档写作专家，只基于输入资料撰写文档。",
        task=f"{type_part}{duration}",
        input_spec="输入为结构化简历、职业档案条目、岗位目标、用户上下文与场景字段。",
        boundaries=[
            "只能使用输入资料中出现的事实；不得编造输入中没有的数字、职责、时间、技能、公司或成果。",
            "无法在输入资料中找到对应依据的事实表述，必须列入 unverified"
            "（quote 须逐字取自 document 中的片段，reason 说明缺口）；有依据的内容不要列入 unverified。",
        ],
        output_contract=(
            "严格返回 JSON：document 为文档正文字符串；unverified 为对象数组，每项含 quote 与 reason，"
            "没有需核实内容时为空数组。"
        ),
        self_checks=[
            "文档中的每项事实均有输入资料依据，未编造数字、职责、时间、技能、公司或成果",
            "输出完整符合【输出契约】：document 为非空字符串，unverified 各项含 quote 与 reason",
            "未违反【事实与隐私边界】：无依据表述已列入 unverified 且 quote 逐字取自 document",
        ],
        trailing=trailing,
    )


def extract_job_document(content: str) -> dict[str, Any]:
    """校验并归一化模型返回的求职文档 JSON；不满足契约抛 ValueError（任务判失败，不保存记录）。"""
    parsed = _parse_fenced_json(content)
    if not isinstance(parsed, dict):
        raise ValueError("求职文档结果必须是 JSON 对象。")
    document = parsed.get("document")
    if not isinstance(document, str) or not document.strip():
        raise ValueError("求职文档结果缺少 document。")
    unverified = parsed.get("unverified")
    if unverified is None:
        unverified = []
    if not isinstance(unverified, list):
        raise ValueError("unverified 必须是数组。")
    normalized: list[dict[str, str]] = []
    for item in unverified:
        if not isinstance(item, dict):
            raise ValueError("unverified 每项必须是对象。")
        quote = item.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            raise ValueError("unverified.quote 必须是非空字符串。")
        quote = quote.strip()
        if quote not in document:
            raise ValueError("unverified.quote 必须逐字出现在 document 中。")
        reason = item.get("reason")
        normalized.append({"quote": quote, "reason": reason if isinstance(reason, str) else ""})
    return {"document": document, "unverified": normalized}


def job_document_export_blocks(
    *,
    title: str,
    doc_type: str,
    created_at: str,
    target_snapshot: Mapping[str, Any] | None,
    markers: Sequence[Mapping[str, Any]],
    content: str,
) -> list[tuple[str, str]]:
    """求职文档 → 导出块序列（工单 09：只含选定文档与必要标识）。

    纯本地渲染。文件头只写文档类型、标题、生成时间与目标岗位标识（职位/公司），
    不附完整简历、职业档案、身份资料或模型输入快照；需核实标记单独成节，
    不因导出被隐藏；正文为当前选定版本内容。
    """
    blocks: list[tuple[str, str]] = [
        ("meta", "来源：求职文档记录"),
        ("meta", f"文档类型：{DOC_TYPE_LABELS.get(doc_type, doc_type)}"),
        ("meta", f"标题：{title}"),
        ("meta", f"生成时间：{created_at}"),
    ]
    if target_snapshot:
        position = _clean(target_snapshot.get("position_name"))
        company = _clean(target_snapshot.get("company"))
        identifier = "｜".join(part for part in (position, company) if part)
        if identifier:
            blocks.append(("meta", f"目标岗位：{identifier}"))
    if markers:
        blocks.append(("heading", "需核实内容"))
        state_labels = {"pending": "待处理", "confirmed": "已核实（用户确认）"}
        for marker in markers:
            state = state_labels.get(str(marker.get("state") or "pending"), "待处理")
            line = f"（{state}）{_clean(marker.get('quote'))}"
            reason = _clean(marker.get("reason"))
            if reason:
                line += f"——{reason}"
            blocks.append(("body", line))
    blocks.append(("heading", "正文"))
    blocks.extend(blocks_from_text(content))
    return blocks


def render_job_document_export_text(blocks: Sequence[tuple[str, str]], fmt: str) -> str:
    """块序列 → 纯文本/Markdown 导出文本（块间空行保段落；md 标题与来源行加标记）。"""
    if fmt == "txt":
        return "\n\n".join(text for _kind, text in blocks)
    lines: list[str] = []
    for kind, text in blocks:
        if kind == "heading":
            lines.append(f"## {text}")
        elif kind == "meta":
            lines.append(f"> {text}")
        else:
            lines.append(text)
        lines.append("")
    return "\n".join(lines).strip() + "\n"
