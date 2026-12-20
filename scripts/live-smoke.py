# -*- coding: utf-8 -*-
"""真实模型手动冒烟（规格 Testing Decisions：真实模型连通性可另作手动冒烟）。

对一个已运行的实例依次执行：连接测试 → 单条经历优化 → 全文润色 → 全文诊断，
打印通过矩阵与真实模型调用次数。只读配置 + 创建任务/记录；不删除任何数据。

用法（.venv 内需安装 httpx，即 backend 依赖）：
    .venv/Scripts/python.exe scripts/live-smoke.py                # 全部旅程
    .venv/Scripts/python.exe scripts/live-smoke.py --only diagnosis
    .venv/Scripts/python.exe scripts/live-smoke.py --base http://127.0.0.1:8000

前置：实例已选中模型配置（含 API Key）；外发确认缺失时脚本会幂等补做
（运行本脚本即视为用户同意向所配模型服务发送简历内容）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

import httpx

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}
DIM_KEYS = {"structure_completeness", "quantified_content", "professional_language"}


def read_events_terminal(client: httpx.Client, url: str, timeout: float = 150.0) -> tuple[list, dict | None]:
    frames: list[tuple[str, dict]] = []
    deadline = time.monotonic() + timeout
    current_event = None
    with client.stream("GET", url) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"events HTTP {resp.status_code}")
        for line in resp.iter_lines():
            if time.monotonic() > deadline:
                raise RuntimeError("读取 SSE events 超时")
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
                frames.append((current_event or "", data))
                if current_event == "status" and data.get("status") in TERMINAL:
                    return frames, data
    return frames, (frames[-1][1] if frames else None)


def run_task(client: httpx.Client, create_path: str, payload: dict, start_path: str, events_path: str) -> dict:
    created = client.post(create_path, json=payload)
    if created.status_code != 200:
        raise RuntimeError(f"创建任务 {create_path} HTTP {created.status_code}: {created.text[:300]}")
    task_id = created.json()["task_id"]
    snapshot_text = json.dumps(created.json().get("input_snapshot"), ensure_ascii=False)
    if "13800138000" in snapshot_text:
        raise RuntimeError("input_snapshot 含明文电话（身份过滤失效）")
    started = client.post(start_path.format(task_id=task_id))
    if started.status_code != 200:
        raise RuntimeError(f"start HTTP {started.status_code}: {started.text[:300]}")
    t0 = time.monotonic()
    _, final = read_events_terminal(client, events_path.format(task_id=task_id))
    elapsed = time.monotonic() - t0
    if not final or final.get("status") != "succeeded":
        raise RuntimeError(f"任务未成功: {final}")
    return {"task_id": task_id, "elapsed_s": round(elapsed, 1), "record": final.get("record")}


def journey_connection(client: httpx.Client) -> str:
    configs = client.get("/model-configs").json()["configs"]
    selected = next((c for c in configs if c.get("is_selected")), None)
    if not selected or not selected.get("has_api_key"):
        raise RuntimeError("没有已选中且含 API Key 的模型配置")
    client.post(f"/model-configs/{selected['id']}/confirm-resume-outbound")
    t0 = time.monotonic()
    result = client.post(f"/model-configs/{selected['id']}/test-connection").json()
    if not result.get("success"):
        raise RuntimeError(f"连接测试失败: {result}")
    text = json.dumps(result, ensure_ascii=False)
    if "sk-" in text:
        raise RuntimeError("连接测试响应疑似泄露密钥")
    return f"{selected['name']} @ {selected['base_url']} 连接成功（{time.monotonic() - t0:.1f}s）"


def journey_optimization(client: httpx.Client) -> str:
    resume = client.get("/resume/current").json()["resume"]
    if not resume:
        raise RuntimeError("当前没有简历")
    entry = None
    for section in resume.get("sections") or []:
        if section.get("entries"):
            entry = (section, section["entries"][0])
            break
    if entry is None:
        raise RuntimeError("当前简历没有可优化的结构化条目（跳过不算失败时请用 --only 排除）")
    section, text = entry
    created = client.post(
        "/optimization-tasks",
        json={
            "resume_id": resume["id"] if "id" in resume else 1,
            "raw_revision": resume["rawRevision"],
            "section_type": section["type"],
            "entry_index": 0,
            "entry_text": text,
            "additional_request": "更量化：尽量补充可核对的数量、比例或规模",
            "allow_identity_info": False,
        },
    )
    if created.status_code != 200:
        raise RuntimeError(f"创建优化任务 HTTP {created.status_code}: {created.text[:300]}")
    task_id = created.json()["task_id"]
    client.post(f"/optimization-tasks/{task_id}/start")
    t0 = time.monotonic()
    _, final = read_events_terminal(client, f"/optimization-tasks/{task_id}/events")
    elapsed = time.monotonic() - t0
    if not final or final.get("status") != "succeeded":
        raise RuntimeError(f"优化任务未成功: {final}")
    record = final.get("record") or {}
    output = record.get("output") or ""
    if not output.strip():
        raise RuntimeError("优化输出为空")
    return f"{section['title']}条目优化成功（{elapsed:.1f}s，输出{len(output)}字，记录 {record.get('id', '?')[:8]}…）"


def journey_polish(client: httpx.Client) -> str:
    resume = client.get("/resume/current").json()["resume"]
    if not resume:
        raise RuntimeError("当前没有简历")
    preview = client.post(
        "/resume-polish-preview",
        json={"resume_id": 1, "raw_revision": resume["rawRevision"], "allow_identity_info": False, "config_id": 1},
    )
    if preview.status_code != 200:
        raise RuntimeError(f"润色预览 HTTP {preview.status_code}: {preview.text[:300]}")
    final_text = preview.json().get("final_text", "")
    if "13800138000" in final_text:
        raise RuntimeError("润色预览未过滤电话")
    result = run_task(
        client,
        "/resume-polish-tasks",
        {"resume_id": 1, "raw_revision": resume["rawRevision"], "config_id": 1, "allow_identity_info": False},
        "/optimization-tasks/{task_id}/start",
        "/optimization-tasks/{task_id}/events",
    )
    record = result["record"] or {}
    output = record.get("output") or ""
    if not output.strip():
        raise RuntimeError("润色输出为空")
    return f"全文润色成功（{result['elapsed_s']}s，输出{len(output)}字，记录 {str(record.get('id', '?'))[:8]}…）"


def journey_diagnosis(client: httpx.Client) -> str:
    resume = client.get("/resume/current").json()["resume"]
    if not resume:
        raise RuntimeError("当前没有简历")
    preview = client.post(
        "/diagnosis-preview",
        json={"raw_revision": resume["rawRevision"], "structure_revision": resume["structureRevision"], "config_id": 1},
    )
    if preview.status_code != 200:
        raise RuntimeError(f"诊断预览 HTTP {preview.status_code}: {preview.text[:300]}")
    result = run_task(
        client,
        "/diagnosis-tasks",
        {"raw_revision": resume["rawRevision"], "structure_revision": resume["structureRevision"], "config_id": 1},
        "/diagnosis-tasks/{task_id}/start",
        "/diagnosis-tasks/{task_id}/events",
    )
    record = result["record"] or {}
    diagnosis = record.get("diagnosis") or {}
    dims = diagnosis.get("dimensions") or []
    keys = {d.get("key") for d in dims}
    if keys != DIM_KEYS:
        raise RuntimeError(f"维度集合不正确: {keys}")
    for d in dims:
        if d.get("score") is None and d.get("status") != "insufficient":
            raise RuntimeError(f"维度 {d.get('key')} 分数与状态不一致")
        if not d.get("evidence"):
            raise RuntimeError(f"维度 {d.get('key')} 缺少证据")
    overall = diagnosis.get("overall_score")
    scored = [d["score"] for d in dims if d.get("score") is not None]
    if len(scored) == 3:
        mean = sum(scored) / 3
        if overall is None or abs(float(overall) - mean) > 1e-6:
            raise RuntimeError(f"综合分不是精确算术平均: overall={overall} mean={mean}")
    elif overall is not None:
        raise RuntimeError("存在信息不足维度时不应有综合分")
    if not diagnosis.get("issues"):
        raise RuntimeError("issues 为空")
    if not (diagnosis.get("disclaimer") or "").strip():
        raise RuntimeError("缺少 disclaimer")
    return (
        f"全文诊断成功（{result['elapsed_s']}s，分数 {scored}，综合分 {overall}，"
        f"{len(diagnosis['issues'])} 条 issues，记录 {str(record.get('id', '?'))[:8]}…）"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="真实模型手动冒烟")
    parser.add_argument("--base", default="http://127.0.0.1:8000/api", help="实例 API 地址")
    parser.add_argument("--only", default="all", help="逗号分隔：connection,optimization,polish,diagnosis 或 all")
    args = parser.parse_args()

    wanted = {"connection", "optimization", "polish", "diagnosis"} if args.only == "all" else set(
        part.strip() for part in args.only.split(",")
    )
    journeys = [
        ("connection", journey_connection),
        ("optimization", journey_optimization),
        ("polish", journey_polish),
        ("diagnosis", journey_diagnosis),
    ]

    results: dict[str, str] = {}
    failures: dict[str, str] = {}
    with httpx.Client(base_url=args.base, timeout=180.0) as client:
        health = client.get("/health")
        if health.status_code != 200:
            print(f"FAIL 实例不健康: {args.base} -> {health.status_code}")
            return 1
        print(f"实例 {args.base} health OK\n")
        for name, fn in journeys:
            if name not in wanted:
                continue
            try:
                detail = fn(client)
                results[name] = detail
                print(f"PASS [{name}] {detail}")
            except Exception as error:  # noqa: BLE001 — 冒烟逐项收集
                failures[name] = str(error)
                print(f"FAIL [{name}] {error}")

    print("\n== 冒烟矩阵 ==")
    for name, _ in journeys:
        if name not in wanted:
            continue
        mark = "PASS" if name in results else ("FAIL" if name in failures else "skip")
        print(f"  {mark}  {name}")
    if failures:
        print("\n失败详情：")
        for name, detail in failures.items():
            print(f"  - {name}: {detail}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
