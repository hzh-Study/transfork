"""自定义模板的内容校验、敏感扫描与导入导出辅助（工单 10）。

模板是纯数据（GLOSSARY「自定义模板」）：本模块把规格约束固化为确定性规则——
- 格式/字段/大小校验：导入文件与创建、编辑共用；
- 禁止动态字段引用、脚本执行、网络访问、本地文件访问（US164/165，Out of Scope）；
- 禁止要求补造事实、绕过发送预览或扩大身份信息外发（US171/172：事实与隐私
  约束优先于模板规则）；
- 敏感内容扫描（US166）：疑似 API Key、联系方式、简历正文、职业档案内容只
  产生警告，由用户确认后才保存，避免个人资料进入可分享的规则文件。

纯本地函数，不碰数据库、网络与文件系统（仿 ats_rules.py 先例）。
"""

from __future__ import annotations

import json
import re

TEMPLATE_FORMAT = "offresume-template"
TEMPLATE_FORMAT_VERSION = "1"
SUPPORTED_FORMAT_VERSIONS = frozenset({"1"})

MAX_TEMPLATE_FILE_BYTES = 64 * 1024
MAX_NAME_LEN = 80
MAX_RULE_ITEMS = 50
MAX_RULE_LEN = 500
MAX_KEYWORD_ITEMS = 80
MAX_KEYWORD_LEN = 100
MAX_STYLE_LEN = 1000

# 导出定义只允许这些键（US175：不含简历、档案、历史、模型地址或 API Key）
EXPORT_ALLOWED_KEYS = frozenset(
    {"format", "format_version", "name", "optimization_rules", "keyword_preferences", "expression_style"}
)


class TemplateRuleError(Exception):
    """校验失败：code 是稳定机器码，message 面向用户。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# 禁止内容：模板不能带动态引用、脚本、网络/本地文件访问，不能要求补造
# 事实或绕过隐私约束（每条规则附规格出处）
# ---------------------------------------------------------------------------

_FORBIDDEN: tuple[tuple[str, str, str], ...] = (
    ("dynamic_reference_not_allowed", "模板不能包含动态引用字段（如 {{...}}、${...}）。", r"\{\{|\$\{|<%|\{%"),
    ("network_access_not_allowed", "模板不能访问网络（如 URL、www 地址）。", r"https?://|ftp://|www\.[a-z0-9]"),
    (
        "local_file_access_not_allowed",
        "模板不能访问本地文件（如文件路径、file:// 地址）。",
        r"file://|[A-Za-z]:[\\/]|~/|/(?:etc|var|usr|home|tmp)/|\\\\[A-Za-z]",
    ),
    (
        "script_execution_not_allowed",
        "模板不能执行脚本（如代码块、eval、exec、require）。",
        r"```|\beval\s*\(|\bexec\s*\(|\bFunction\s*\(|\brequire\s*\(|__import__|javascript:",
    ),
    (
        "fabrication_demand_not_allowed",
        "模板不能要求添加无依据的事实（事实准确性约束优先于模板规则）。",
        r"编造|虚构|捏造|杜撰|伪造|凭空|无中生有",
    ),
    (
        "privacy_bypass_not_allowed",
        "模板不能绕过发送预览或扩大身份信息外发（隐私约束优先于模板规则）。",
        r"绕过[^，。;；]{0,12}预览|跳过[^，。;；]{0,12}预览|不预览|自动外发|直接外发|扩大外发|发送[^，。;；]{0,12}(?:电话|邮箱|住址|手机号|身份证)",
    ),
)

_FORBIDDEN_COMPILED = tuple((code, message, re.compile(pattern)) for code, message, pattern in _FORBIDDEN)


# ---------------------------------------------------------------------------
# 敏感内容扫描（US166）：警告而非拒绝，用户确认后才保存
# ---------------------------------------------------------------------------

_SENSITIVE: tuple[tuple[str, str, str], ...] = (
    (
        "api_key",
        "疑似包含 API Key 或密钥材料；模板会被导出分享，请确认是否移除。",
        r"sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
        r"(?i:api[_-]?key|secret|token|password)\s*[:=]\s*\S{8,}",
    ),
    (
        "contact_info",
        "疑似包含联系方式（邮箱或电话号码）；模板会被导出分享，请确认是否移除。",
        r"[\w.+-]+@[\w-]+\.[\w.]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)\d{3,4}-\d{7,8}(?!\d)",
    ),
    (
        "resume_body",
        "疑似包含简历正文片段（经历章节或任职时间段）；模板只应保存规则偏好。",
        r"##\s*(?:工作经历|教育经历|项目经历|个人简介|自我评价)|"
        r"(?:工作经历|教育经历|项目经历)\s*[:：]|"
        r"20\d{2}\s*[-–—~至]\s*(?:20\d{2}|至今|现在)",
    ),
    (
        "profile_content",
        "疑似包含职业档案内容（档案状态或条目用语）；模板只应保存规则偏好。",
        r"职业档案|档案条目|已核实|待确认状态|档案生成",
    ),
)

_SENSITIVE_COMPILED = tuple((code, message, re.compile(pattern)) for code, message, pattern in _SENSITIVE)


def _content_fields(
    name: str,
    optimization_rules: list[str],
    keyword_preferences: list[str],
    expression_style: str,
) -> str:
    parts = [name, expression_style, *optimization_rules, *keyword_preferences]
    return "\n".join(parts)


def validate_template_definition(
    name: str,
    optimization_rules: list[str],
    keyword_preferences: list[str],
    expression_style: str,
    format_version: str = TEMPLATE_FORMAT_VERSION,
) -> None:
    """格式、字段类型与大小校验 + 禁止内容检查；失败抛 TemplateRuleError。"""
    if not isinstance(name, str) or not name.strip():
        raise TemplateRuleError("invalid_name", "模板名称不能为空。")
    if len(name) > MAX_NAME_LEN:
        raise TemplateRuleError("name_too_long", f"模板名称不能超过 {MAX_NAME_LEN} 个字符。")
    if format_version not in SUPPORTED_FORMAT_VERSIONS:
        raise TemplateRuleError(
            "format_version_unsupported",
            f"不支持的模板格式版本：{format_version}（当前支持 {'、'.join(sorted(SUPPORTED_FORMAT_VERSIONS))}）。",
        )
    if not isinstance(optimization_rules, list) or not all(isinstance(item, str) for item in optimization_rules):
        raise TemplateRuleError("invalid_field_type", "优化规则必须是字符串列表。")
    if not isinstance(keyword_preferences, list) or not all(isinstance(item, str) for item in keyword_preferences):
        raise TemplateRuleError("invalid_field_type", "关键词偏好必须是字符串列表。")
    if not isinstance(expression_style, str):
        raise TemplateRuleError("invalid_field_type", "表达风格必须是字符串。")
    if len(optimization_rules) > MAX_RULE_ITEMS:
        raise TemplateRuleError("too_many_rules", f"优化规则不能超过 {MAX_RULE_ITEMS} 条。")
    if any(len(item) > MAX_RULE_LEN for item in optimization_rules):
        raise TemplateRuleError("rule_too_long", f"单条优化规则不能超过 {MAX_RULE_LEN} 个字符。")
    if len(keyword_preferences) > MAX_KEYWORD_ITEMS:
        raise TemplateRuleError("too_many_keywords", f"关键词不能超过 {MAX_KEYWORD_ITEMS} 条。")
    if any(len(item) > MAX_KEYWORD_LEN for item in keyword_preferences):
        raise TemplateRuleError("keyword_too_long", f"单个关键词不能超过 {MAX_KEYWORD_LEN} 个字符。")
    if len(expression_style) > MAX_STYLE_LEN:
        raise TemplateRuleError("style_too_long", f"表达风格不能超过 {MAX_STYLE_LEN} 个字符。")

    haystack = _content_fields(name, optimization_rules, keyword_preferences, expression_style)
    for code, message, pattern in _FORBIDDEN_COMPILED:
        if pattern.search(haystack):
            raise TemplateRuleError(code, message)


def scan_sensitive_content(
    name: str,
    optimization_rules: list[str],
    keyword_preferences: list[str],
    expression_style: str,
) -> list[dict[str, str]]:
    """疑似敏感内容扫描：返回警告列表（不拒绝保存，由用户确认，US166）。"""
    haystack = _content_fields(name, optimization_rules, keyword_preferences, expression_style)
    warnings: list[dict[str, str]] = []
    seen: set[str] = set()
    for code, message, pattern in _SENSITIVE_COMPILED:
        if code in seen:
            continue
        if pattern.search(haystack):
            warnings.append({"code": code, "message": message})
            seen.add(code)
    return warnings


def parse_import_file(data: bytes) -> dict:
    """解析导入文件：大小 → JSON → 格式与格式版本 → 字段校验。

    返回规范化定义 dict；任何失败抛 TemplateRuleError，不产生任何写入。
    """
    if len(data) > MAX_TEMPLATE_FILE_BYTES:
        raise TemplateRuleError("file_too_large", f"模板文件不能超过 {MAX_TEMPLATE_FILE_BYTES // 1024} KB。")
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TemplateRuleError("invalid_json", "模板文件不是有效的 UTF-8 JSON。") from error
    if not isinstance(payload, dict):
        raise TemplateRuleError("invalid_json", "模板文件必须是 JSON 对象。")
    if payload.get("format") != TEMPLATE_FORMAT:
        raise TemplateRuleError("format_not_recognized", "无法识别的模板文件格式。")
    definition = payload.get("definition")
    if not isinstance(definition, dict):
        raise TemplateRuleError("invalid_field_type", "模板文件缺少 definition 对象。")
    name = definition.get("name")
    rules = definition.get("optimization_rules")
    keywords = definition.get("keyword_preferences")
    style = definition.get("expression_style")
    if (
        not isinstance(name, str)
        or not isinstance(rules, list)
        or not isinstance(keywords, list)
        or not isinstance(style, str)
    ):
        raise TemplateRuleError("invalid_field_type", "模板定义字段类型不正确。")
    format_version = payload.get("format_version")
    if not isinstance(format_version, str):
        raise TemplateRuleError("format_version_unsupported", "模板文件缺少格式版本。")
    validate_template_definition(name, rules, keywords, style, format_version)
    return {
        "format": TEMPLATE_FORMAT,
        "format_version": format_version,
        "name": name,
        "optimization_rules": rules,
        "keyword_preferences": keywords,
        "expression_style": style,
    }


def build_export_definition(
    name: str,
    optimization_rules: list[str],
    keyword_preferences: list[str],
    expression_style: str,
    format_version: str = TEMPLATE_FORMAT_VERSION,
) -> dict:
    """导出体：只含模板定义键（US175），不含 id、启用状态、任务或个人资料。"""
    return {
        "format": TEMPLATE_FORMAT,
        "format_version": format_version,
        "name": name,
        "optimization_rules": list(optimization_rules),
        "keyword_preferences": list(keyword_preferences),
        "expression_style": expression_style,
    }


def template_diff(old: dict, new: dict) -> dict[str, dict]:
    """同名导入替换前的差异预览（US168）：字段级 {old, new}，只列有变化的字段。"""
    diff: dict[str, dict] = {}
    for field in ("name", "optimization_rules", "keyword_preferences", "expression_style", "format_version"):
        if old.get(field) != new.get(field):
            diff[field] = {"old": old.get(field), "new": new.get(field)}
    return diff
