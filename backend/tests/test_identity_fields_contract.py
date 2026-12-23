# -*- coding: utf-8 -*-
"""工单 04：身份资料领域原语契约测试（字段快照 + 默认过滤/按次放行）。

切口是 backend/app/identity.py 的两个公共函数：
- `build_identity_snapshot(fields, selected_ids)`：为每份简历/面试记录/求职文档
  在生成时保存「当次选中字段」快照（GLOSSARY「输入快照」的字段级组成）；
  未选中字段绝不进入快照。
- `release_identity_fields(text, fields, allowed_ids)`：直接身份信息
  （GLOSSARY「直接身份信息」）默认过滤原语——按字段值精确匹配，未放行的
  出现处替换为占位符，返回实际放行/被过滤的字段 id，供生成预览展示。

身份资料只由用户手动维护（不自动提取）；本文件不涉及持久化与路由。
"""

from __future__ import annotations

from app.identity import (
    IDENTITY_FIELD_KINDS,
    MASK,
    IdentityField,
    build_identity_snapshot,
    release_identity_fields,
)

NAME = IdentityField(id=1, kind="name", value="张三")
PHONE = IdentityField(id=2, kind="phone", value="13800000000")
EMAIL = IdentityField(id=3, kind="email", value="zhangsan@example.com")
ADDRESS = IdentityField(id=4, kind="address", value="张三小区5号楼")
FIELDS = [NAME, PHONE, EMAIL, ADDRESS]


class TestKinds:
    def test_specified_kinds_are_supported(self) -> None:
        for kind in ("name", "phone", "email", "address"):
            assert kind in IDENTITY_FIELD_KINDS


class TestBuildSnapshot:
    def test_selected_fields_snapshot_in_stable_order(self) -> None:
        snapshot = build_identity_snapshot(FIELDS, selected_ids=[3, 1])
        assert [entry["field_id"] for entry in snapshot] == [1, 3]
        assert snapshot[0] == {"field_id": 1, "kind": "name", "label": "姓名", "value": "张三"}
        assert snapshot[1]["label"] == "邮箱"

    def test_unselected_fields_never_enter_snapshot(self) -> None:
        snapshot = build_identity_snapshot(FIELDS, selected_ids=[2])
        assert len(snapshot) == 1
        assert snapshot[0]["value"] == "13800000000"
        values = [entry["value"] for entry in snapshot]
        assert "张三" not in values
        assert "zhangsan@example.com" not in values

    def test_empty_selection_yields_empty_snapshot(self) -> None:
        assert build_identity_snapshot(FIELDS, selected_ids=[]) == []

    def test_unknown_ids_are_ignored(self) -> None:
        snapshot = build_identity_snapshot(FIELDS, selected_ids=[999])
        assert snapshot == []


class TestReleaseIdentityFields:
    def test_default_filters_every_present_value(self) -> None:
        text = "候选人张三，电话 13800000000，邮箱 zhangsan@example.com"
        result = release_identity_fields(text, FIELDS, allowed_ids=frozenset())
        assert result.released == ()
        assert set(result.filtered) == {1, 2, 3}
        assert "张三" not in result.text
        assert "13800000000" not in result.text
        assert "zhangsan@example.com" not in result.text
        assert MASK in result.text

    def test_allowlisted_field_value_is_released(self) -> None:
        text = "候选人张三，电话 13800000000"
        result = release_identity_fields(text, FIELDS, allowed_ids=frozenset({2}))
        assert result.released == (2,)
        assert result.filtered == (1,)
        assert "13800000000" in result.text
        assert "张三" not in result.text

    def test_allowed_but_absent_field_is_not_reported_released(self) -> None:
        text = "岗位职责：负责后端服务。"
        result = release_identity_fields(text, FIELDS, allowed_ids=frozenset({1, 2}))
        assert result.released == ()
        assert result.filtered == ()
        assert result.text == text

    def test_absent_fields_never_reported(self) -> None:
        text = "只有邮箱 zhangsan@example.com 出现。"
        result = release_identity_fields(text, FIELDS, allowed_ids=frozenset())
        assert result.filtered == (3,)
        assert set(result.filtered) != {1, 2, 3}

    def test_overlapping_values_longest_match_wins(self) -> None:
        # 地址包含姓名子串：地址整体放行后，姓名不在剩余文本中再次命中。
        result = release_identity_fields("住址：张三小区5号楼", FIELDS, allowed_ids=frozenset({4}))
        assert result.released == (4,)
        assert result.filtered == ()
        assert "张三小区5号楼" in result.text

        # 反向：姓名未放行时，先按更长的地址整体过滤，避免半截替换。
        result = release_identity_fields("住址：张三小区5号楼", FIELDS, allowed_ids=frozenset())
        assert set(result.filtered) == {1, 4}
        assert "张三" not in result.text
        assert MASK in result.text

    def test_mask_is_idempotent_on_already_masked_text(self) -> None:
        text = f"联系方式：{MASK}"
        result = release_identity_fields(text, FIELDS, allowed_ids=frozenset())
        assert result.text == text
        assert result.filtered == ()
