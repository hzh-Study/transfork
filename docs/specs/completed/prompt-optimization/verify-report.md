---
feature: prompt-optimization
spec_receipt_sha256: 38e3454653070d19bb3640141ffb30b3ba213b75c4576954a484eca4f3f08885
tasks_receipt_sha256: 8be87f0ecf040e85093a7ec232043f3057605e9ec51b6fad687711aa10bc57f5
review_fixed_point: fe29653450b3cdfd6a2150ae64b5596f2dd46046
review_head: fe29653450b3cdfd6a2150ae64b5596f2dd46046
review_scope_sha256: bf38d6a9535bf0f85517ae0b3e8e7b77dddcb22ad7d9d032ad16957372b44bff
review_mode: parallel_subagents
standards_verdict: APPROVE
spec_verdict: APPROVE
must_fix_rounds: 0
stage_trace:
  propose: completed
  apply: completed
  archive: completed
---

# prompt-optimization · Evidence

Repair revision: `none`

## AC → Task → Result

| AC | Task | Result | Evidence |
|---|---|---|---|
| AC-01 | T-01 | PASS | `test_prompt_framework_contract.py::test_six_section_framework_present`（7 个提示变体六段齐全）+ `test_role_rules_strength`/`test_diagnosis_extract` 既有断言在新提示下保持通过 |
| AC-02 | T-01 | PASS | `test_self_check_section_covers_key_dimensions`（事实/输出契约/边界三类覆盖）+ `test_no_few_shot_examples`（6 个示例标记词扫描） |
| AC-03 | T-02 | PASS | `test_format_retry.py::test_format_error_retries_once_then_succeeds`（request_count==2、反馈含错误）与 `::test_format_error_fails_after_exactly_one_retry`（失败恰 2 次请求） |
| AC-04 | T-03 | PASS | `test_missing_unrecognized_segment_retries_then_succeeds`、`::test_missing_unrecognized_segment_fails_after_one_retry`（request_count==2、error_category 不含片段正文）+ `test_suggestion_review::test_polish_output_missing_unrecognized_fails_after_one_retry` |
| AC-05 | T-01～T-03 | PASS | 新增 `test_prompt_framework_contract.py`、`test_format_retry.py`；受影响断言按 Spec 更新（`test_suggestion_review` 旧行为由 AC-04 取代并改写）；全量 pytest 525 passed |

## TDD Evidence

| Task | AC | Test | Test File | RED | GREEN |
|---|---|---|---|---|---|
| T-01 | AC-01/AC-02 | `test_six_section_framework_present` 等 3 组参数化 | `backend/tests/test_prompt_framework_contract.py` | 14 failed / 7 passed（六段标记与自检段全部缺失） | 30 passed（契约 + 诊断既有断言） |
| T-02 | AC-03 | `test_format_error_retries_once_then_succeeds`、`test_format_error_fails_after_exactly_one_retry` | `backend/tests/test_format_retry.py` | 2 failed（首答失败即终止、仅 1 次请求） | 11 passed（契约 + 诊断 + 重试 2 例） |
| T-03 | AC-04 | `test_missing_unrecognized_segment_retries_then_succeeds`、`::fails_after_one_retry` | `backend/tests/test_format_retry.py` | 2 failed（片段缺失无重试、任务直接失败） | 4 passed（格式重试 + 片段重试全文件） |

## Verification

| Command | Exit Code | Result | Evidence |
|---|---|---|---|
| `pytest -q`（全量，最终轮） | 0 | PASS | 525 passed / 673s（Advisory 终轮修复后重跑；前几轮修复后分别重跑亦 525 passed） |
| `pytest`（受影响子集：job_documents/interview/v2/suggestion/role_rules/format_retry/契约） | 0 | PASS | 多轮子集验证 65/72/58/34 passed，逐轮修复后复跑 |
| `ruff check backend/` | 0 | PASS | All checks passed（每轮修复后复跑） |
| `ruff format --check backend/` | 0 | PASS | 67 files already formatted |
| `python -m compileall -q backend/app` | 0 | PASS | 无语法错误 |
| `python scripts/check-glossary-avoid.py` | 0 | PASS | 通过（检查 16 个词条） |

## Review

Fixed point: `fe29653450b3cdfd6a2150ae64b5596f2dd46046`

Review HEAD: `fe29653450b3cdfd6a2150ae64b5596f2dd46046`

Review scope: `bf38d6a9535bf0f85517ae0b3e8e7b77dddcb22ad7d9d032ad16957372b44bff`

Reviewed paths: `backend/app/main.py`、`backend/app/job_documents.py`、`backend/app/prompt_framework.py`、`backend/tests/mock_openai_server.py`、`backend/tests/test_format_retry.py`、`backend/tests/test_prompt_framework_contract.py`、`backend/tests/test_suggestion_review.py`

Excluded pre-existing paths: 执行前已存在的 76 个未提交路径（样式、docs/harness、docs/knowledge、index.html 等，与本需求无关）；完整清单见私有 `review-state.json`。

共执行 5 轮并行双轴复审（Standards + Spec 各 5 个独立只读 sub-agent，每轮同一 fixed point 冻结 bundle）。前 4 轮产生 advisory 并经用户 `fix_all` 授权修复，每轮修复后重跑全量验证并以同一 fixed point 重新冻结 bundle 完整复审；第 5 轮两轴零 finding。

### Standards

Verdict: `APPROVE`（第 5 轴终轮）

```
## Standards 报告（第五轮）
### 上一轮 advisory 核查
- STD-A07: resolved — test_format_retry 改从 mock_openai_server 导入
  UNRECOGNIZED_TITLE 构造 RAW_RESUME，本地 UNRECOGNIZED_SEGMENT 已删除，
  依赖方向反转为测试引用 mock 常量，单一事实源成立。
- STD-A08: resolved — interview 第一条 boundary 尾标点为「成果。」；全部 7 处
  boundaries 尾标点均为「。」，段拼接处无「；」尾巴。
### findings
无新增 findings。A01–A06 回潮复核全部通过（stream_chat_content/http_error_category/
build_retry_body 单一事实源、trailing 双路径已收敛、TypedDict、具名 *_MARKER 常量、
glossary-avoid 16 词条通过）。
### verdict
APPROVE
```

Standards 历史轮次：第 1 轮 APPROVE + 3 ADVISORY（STD-A01～A03）；第 2 轮 APPROVE + 1 NIT（STD-A04）；第 3 轮 APPROVE + 2 NIT（STD-A05/A06）；第 4 轮 APPROVE + 2 ADVISORY（STD-A07/A08）；第 5 轮 APPROVE + 0 findings。must_fix_rounds = 0（全程无 MUST_FIX）。

### Spec

Verdict: `APPROVE`（第 5 轮终轮）

```
## Spec 报告（第五轮）
### 本轮修复的 Spec 影响核查
1. boundary 尾标点 ；→。：句末标点，句义不变；AC 断言均为内容级，无影响。
2. trailing docstring 措辞修正：纯注释改动，与 D-01 语义一致。
3. test_format_retry 导入 mock 常量：仅测试侧重构，生产代码零改动。
### 逐 AC/D 复核
AC-01～AC-05 全部满足；D-01～D-07 全部遵守；无 scope creep；
隐私/ADR 硬约束未触碰。
### findings
SPEC-A01 [RESOLVED]（docstring 措辞，本轮关闭）；无新增 finding。
### verdict
APPROVE
```

Spec 历史轮次：第 1～4 轮均 APPROVE（第 1 轮 2 ADVISORY：SPEC-A01 entry 空集说明、SPEC-A03 共享实现测试说明，均 resolved；第 4 轮 1 INFO：SPEC-A01 docstring 措辞，第 5 轮 resolved）；第 5 轮 0 findings。

### Advisory Resolution

Choice: `fix_all`

Advisory remediation rounds: `4`

稳定 Advisory ID 与处置（全部经用户 `fix_all` 授权修复并复审 resolved）：

| 轮次 | ID | 内容 | 处置 |
|---|---|---|---|
| 1 → 2 | STD-A01 / SPEC-A02 | `trailing` 参数无调用方 | resolved：interview 改经 trailing 传模板行 |
| 1 → 2 | STD-A02 | 重试请求体与 HTTP 错误文案双份 | resolved：抽 `build_retry_body` / `http_error_category` |
| 1 → 2 | STD-A03 | parts 用 `dict[str, Any]` | resolved：`OptimizationPromptParts(TypedDict)` |
| 1 → 2 | SPEC-A01 | 单条优化片段校验空转说明 | resolved：docstring 注明空集与 D-05 依据 |
| 1 → 2 | SPEC-A03 | 重试测试仅直测诊断路径 | resolved：docstring 注明 5 路径共享实现 |
| 2 → 3 | STD-A04 | `SECTION_MARKERS` 未引用/双源 | resolved：删常量，六个具名 `*_MARKER` 为唯一事实源 |
| 3 → 4 | STD-A05 | 模板追加双路径 | resolved：job_document 收 `trailing`，换行语义统一 |
| 3 → 4 | STD-A06 | few-shot 断言偏弱 | resolved：6 个示例标记词扫描 |
| 4 → 5 | STD-A07 | mock/测试字面量耦合 | resolved：依赖反转，测试引用 mock 常量 |
| 4 → 5 | STD-A08 | interview boundary 尾标点 | resolved：`；`→`。` |
| 4 → 5 | SPEC-A01 | trailing docstring 措辞 | resolved：改为「独立行块，不新增六段之一」 |

每轮修复后均重跑 ruff/format/compileall + 受影响子集 + 全量 pytest（525 passed），并以同一 fixed point 重新冻结 Review Bundle 执行完整双轴复审。第 5 轮两轴 APPROVE 且零 finding，Advisory 全部核销。
