"""extract_json_diagnosis 对真实模型维度键漂移的兼容（key 缺失时从 name 解析）。"""

import copy

import pytest

from app.main import extract_json_diagnosis

BASE = {
    "dimensions": [
        {
            "key": "structure_completeness",
            "name": "结构完整性",
            "score": 40,
            "evidence": ["教育经历仅时间学校专业"],
            "basis": "依据可识别模块与条目",
        },
        {
            "key": "quantified_content",
            "name": "内容量化程度",
            "score": 25,
            "evidence": ["无数量比例"],
            "basis": "依据数量比例规模",
        },
        {
            "key": "professional_language",
            "name": "语言专业性",
            "score": 40,
            "evidence": ["仅负责API开发"],
            "basis": "依据具体程度",
        },
    ],
    "overall_score": 35.0,
    "issues": [
        {
            "priority": "high",
            "location": "工作经历",
            "problem": "缺少量化",
            "reason": "无法核对规模",
            "suggestion": "补充数字",
        }
    ],
    "disclaimer": "辅助判断，不是招聘结果预测。",
}


def test_canonical_format_still_passes():
    result = extract_json_diagnosis(json_text(BASE))
    assert result["overall_score"] == 35.0
    assert result["dimensions"][0]["key"] == "structure_completeness"
    assert result["dimensions"][0]["name"] == "结构完整性"


def test_model_that_puts_identifier_in_name_without_key_is_accepted():
    """真实模型漂移：无 key 字段，name 直接持有标识符（mimo-v2.6-flash 实测输出形态）。"""
    payload = copy.deepcopy(BASE)
    for dimension in payload["dimensions"]:
        dimension["name"] = dimension.pop("key")  # name="structure_completeness" 等
    result = extract_json_diagnosis(json_text(payload))
    keys = [d["key"] for d in result["dimensions"]]
    assert keys == ["structure_completeness", "quantified_content", "professional_language"]
    # 标识符被换回中文展示名
    assert [d["name"] for d in result["dimensions"]] == ["结构完整性", "内容量化程度", "语言专业性"]


def test_chinese_name_without_key_is_accepted_via_reverse_alias():
    payload = copy.deepcopy(BASE)
    for dimension in payload["dimensions"]:
        dimension.pop("key")  # 只剩中文 name
    result = extract_json_diagnosis(json_text(payload))
    keys = [d["key"] for d in result["dimensions"]]
    assert keys == ["structure_completeness", "quantified_content", "professional_language"]


def test_unknown_keys_still_rejected():
    payload = copy.deepcopy(BASE)
    payload["dimensions"][0]["key"] = "not_a_dimension"
    payload["dimensions"][0]["name"] = "结构完整性"
    with pytest.raises(ValueError, match="固定的三个维度"):
        extract_json_diagnosis(json_text(payload))


def test_leading_prose_before_fenced_json_is_still_rejected_currently():
    """当前提取器只剥紧贴开头的围栏；带散文前缀的输出应明确失败（记录现状，不放宽）。"""
    content = "好的，以下是诊断结果：\n" + json_text(BASE)
    with pytest.raises(Exception):
        extract_json_diagnosis(content)


def json_text(payload) -> str:
    import json

    return "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"


def test_severity_alias_for_priority_accepted():
    """真实模型漂移：issue 用 severity 而非 priority（提示词未点名字段时）。"""
    payload = copy.deepcopy(BASE)
    issue = payload["issues"][0]
    issue["severity"] = issue.pop("priority")
    result = extract_json_diagnosis(json_text(payload))
    assert result["issues"][0]["priority"] == "high"


def test_overall_rounded_to_two_decimals_normalized_to_exact_mean():
    """真实模型漂移：综合分四舍五入到两位小数（31.67），应接受并归一化为精确均值。"""
    payload = copy.deepcopy(BASE)
    for dimension, score in zip(payload["dimensions"], (40, 20, 35)):
        dimension["score"] = score
    payload["overall_score"] = 31.67
    result = extract_json_diagnosis(json_text(payload))
    assert abs(result["overall_score"] - (40 + 20 + 35) / 3) < 1e-9


def test_overall_far_from_mean_still_rejected():
    """综合分与均值偏差超出舍入范围 → 仍拒绝（防幻觉综合分）。"""
    payload = copy.deepcopy(BASE)
    payload["overall_score"] = 50
    with pytest.raises(ValueError, match="综合分"):
        extract_json_diagnosis(json_text(payload))


def test_system_prompt_names_every_required_field():
    """提示词必须点名每个必填字段——真模型三轮失败的根因就是提示词欠指定，此为机械护栏。"""
    from app.main import diagnosis_system_prompt

    prompt = diagnosis_system_prompt()
    for needle in (
        "key 字段",
        "priority 字段",
        "structure_completeness",
        "quantified_content",
        "professional_language",
        "evidence[]",
        "basis",
        "location、problem、reason、suggestion",
        "overall_score",
        "不是招聘结果预测",
    ):
        assert needle in prompt, f"诊断提示词缺少: {needle}"
