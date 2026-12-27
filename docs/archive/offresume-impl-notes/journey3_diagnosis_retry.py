# -*- coding: utf-8 -*-
"""实测代理3（续）：对首轮失败的诊断任务人工重试 1 次并完成全部断言。"""
from __future__ import annotations

import json
import sys
import time

import httpx

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "http://127.0.0.1:8000/api"
PHONE = "13800138000"
TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}
DIM_KEYS = {"structure_completeness", "quantified_content", "professional_language"}
FIRST_TASK = "321f2223a743486b9fdd29f062709dba"


def ev(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", flush=True)
    sys.exit(1)


def jdump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def read_events_terminal(client: httpx.Client, task_id: str, timeout: float = 60.0):
    frames = []
    deadline = time.monotonic() + timeout
    current_event = None
    with client.stream("GET", f"/diagnosis-tasks/{task_id}/events") as resp:
        if resp.status_code != 200:
            fail(f"events HTTP {resp.status_code}")
        for line in resp.iter_lines():
            if time.monotonic() > deadline:
                fail("读取 SSE events 超时")
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
                frames.append((current_event or "", data))
                if current_event == "status" and data.get("status") in TERMINAL:
                    return frames, data
    return frames, (frames[-1][1] if frames else None)


def main() -> None:
    client = httpx.Client(base_url=BASE, timeout=60.0)
    errors = ["首轮任务 " + FIRST_TASK + "：SSE 30s 轮询超时(生成任务超时)，随后后台以「模型返回的诊断结果不完整或格式不可用」failed（模型返回不合法 JSON，原始片段因失败清除策略无法从 API 取回）"]

    # 首轮失败事实
    r = client.get(f"/diagnosis-tasks/{FIRST_TASK}")
    ev(f"0) 首轮 GET /api/diagnosis-tasks/{FIRST_TASK} -> {r.status_code} status={r.json()['status']} error={r.json().get('error_category')}")

    # ---------- 人工重试 1 次（retry 端点，现为 failed 可重试） ----------
    r = client.post(f"/diagnosis-tasks/{FIRST_TASK}/retry")
    ev(f"1) POST /api/diagnosis-tasks/{FIRST_TASK}/retry -> {r.status_code} body={r.text[:400]}")
    if r.status_code != 200:
        fail(f"retry HTTP {r.status_code} {r.text[:300]}")
    created = r.json()
    task_id = created["task_id"]
    if created.get("input_snapshot") and PHONE in jdump(created["input_snapshot"]):
        fail("重试 input_snapshot 含明文电话")
    ev(f"   新任务 task_id={task_id} status={created['status']} service={created.get('service')}")

    r = client.post(f"/diagnosis-tasks/{task_id}/start")
    ev(f"   POST /api/diagnosis-tasks/{task_id}/start -> {r.status_code} body={r.text[:150]}")
    if r.status_code != 200:
        fail(f"start HTTP {r.status_code}")

    t0 = time.monotonic()
    frames, final = read_events_terminal(client, task_id)
    elapsed = time.monotonic() - t0
    statuses = [f[1].get("status") for f in frames]
    running_with_output = sum(1 for e, d in frames if d.get("status") == "running" and d.get("output"))
    ev(
        f"   SSE 消费 {len(frames)} 帧，耗时 {elapsed:.1f}s，含流式输出帧 {running_with_output} 个，"
        f"状态序列头={statuses[:5]} 尾={statuses[-3:]}"
    )
    ev(f"   终态帧: {jdump(final)[:500]}")
    status = final.get("status") if final else None
    if status == "timeout":
        # SSE 30s 轮询窗口先到：后台模型任务可能仍在跑，稍等其真实落点
        ev("   SSE 报 timeout（30s 轮询窗口），等待后台任务真实终态（最多 90s）")
        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            time.sleep(2.0)
            g = client.get(f"/diagnosis-tasks/{task_id}").json()
            if g["status"] in {"succeeded", "failed", "cancelled"}:
                ev(f"   后台任务落点: status={g['status']} error={g.get('error_category')}")
                break
        else:
            g = client.get(f"/diagnosis-tasks/{task_id}").json()
            ev(f"   等待结束仍为 status={g['status']}")
        status = g["status"]
        final = g
    if status != "succeeded":
        errors.append(f"重试任务 {task_id} 终态={status} error={final.get('error_category') if final else None}")
        fail(f"重试后仍未成功: {errors}")

    # ---------- 断言 ----------
    r = client.get(f"/diagnosis-tasks/{task_id}")
    task_body = r.json()
    ev(f"2) GET /api/diagnosis-tasks/{task_id} -> {r.status_code} status={task_body['status']}")
    if task_body["status"] != "succeeded" or task_body.get("record") is None:
        fail(f"任务未成功或无 record: {task_body['status']}")

    r = client.get("/diagnosis-records")
    records = r.json()["records"]
    record = next((x for x in records if x["task_id"] == task_id), None)
    if record is None:
        fail("diagnosis-records 中找不到新记录")
    record_id = record["id"]
    ev(f"   GET /api/diagnosis-records -> {r.status_code} 共 {len(records)} 条，新记录 id={record_id} raw_revision={record['raw_revision']}")

    r = client.get(f"/diagnosis-records/{record_id}")
    detail = r.json()["record"]
    diagnosis = detail["diagnosis"]
    ev(f"   GET /api/diagnosis-records/{record_id} -> {r.status_code} 键={list(diagnosis)}")

    dims = diagnosis.get("dimensions") or []
    if {d.get("key") for d in dims} != DIM_KEYS:
        fail(f"维度集合不正确: {[d.get('key') for d in dims]}")
    scored, insufficient = [], []
    for d in dims:
        score = d.get("score")
        evd = d.get("evidence")
        if score is None:
            if d.get("status") != "insufficient":
                fail(f"{d.get('key')} score=null 但 status={d.get('status')}")
            insufficient.append(d["key"])
        else:
            if not isinstance(score, (int, float)) or isinstance(score, bool) or not (0 <= score <= 100):
                fail(f"{d.get('key')} 分数非法: {score}")
            scored.append(float(score))
        if not isinstance(evd, list) or not evd or not all(isinstance(x, str) and x.strip() for x in evd):
            fail(f"{d.get('key')} evidence 非法: {evd}")
        if not str(d.get("basis") or "").strip():
            fail(f"{d.get('key')} 缺少 basis")
        ev(
            f"   维度 {d['key']} ({d.get('name')}): score={score} status={d.get('status')} "
            f"evidence={jdump(evd)[:200]}"
        )

    overall = diagnosis.get("overall_score")
    if len(scored) == 3:
        expected = sum(scored) / 3
        if overall is None or abs(float(overall) - expected) > 1e-6:
            fail(f"综合分应为三维度均值 {expected}，实际 {overall}")
        ev(f"   断言通过：overall_score={overall}==均值{scored}")
    else:
        if overall is not None:
            fail(f"存在信息不足({insufficient})时 overall_score 应为 null，实际 {overall}")
        ev(f"   断言通过：维度 {insufficient} 信息不足，overall_score=null")

    issues = diagnosis.get("issues") or []
    if not issues:
        fail("issues 为空")
    rank = {"high": 0, "medium": 1, "low": 2}
    ranks = []
    for i, issue in enumerate(issues):
        if issue.get("priority") not in rank:
            fail(f"issues[{i}] 优先级非法 {issue.get('priority')}")
        for key in ("location", "problem", "reason", "suggestion"):
            if not str(issue.get(key) or "").strip():
                fail(f"issues[{i}] 缺少 {key}")
        ranks.append(rank[issue["priority"]])
    if ranks != sorted(ranks):
        fail(f"issues 未按优先级排序: {[i['priority'] for i in issues]}")
    ev(f"   断言通过：{len(issues)} 条 issues 优先级 {[i['priority'] for i in issues]}，均含 location/problem/reason/suggestion")
    for issue in issues[:3]:
        ev(f"     - [{issue['priority']}] {issue['location']} | {issue['problem'][:60]} | 理由: {issue['reason'][:80]}")

    disclaimer = diagnosis.get("disclaimer") or ""
    if not disclaimer.strip() or not any(w in disclaimer for w in ("招聘", "不是", "辅助")):
        fail(f"disclaimer 缺失或未含非招聘预测声明: {disclaimer}")
    ev(f"   断言通过：disclaimer={disclaimer}")

    for label, obj in (("记录", detail.get("input_snapshot")), ("任务", task_body.get("input_snapshot")), ("创建", created.get("input_snapshot"))):
        if obj is not None and PHONE in jdump(obj):
            fail(f"{label} input_snapshot 含明文电话")
    ev(f"   断言通过：记录/任务/创建 input_snapshot 均不含明文电话 {PHONE}")

    # 证据与张三简历对应
    corpus = " ".join(
        [x for d in dims for x in (d.get("evidence") or []) + [d.get("basis") or ""]]
        + [i.get("problem", "") + i.get("reason", "") + i.get("suggestion", "") for i in issues]
    )
    signals = {
        "简历主体(某某公司/某某大学/后端工程师)": any(k in corpus for k in ("某某公司", "某某大学", "后端工程师", "张三")),
        "量化程度低是合理信号(仅‘负责API开发’)": any(k in corpus for k in ("量化", "数量", "比例", "数据", "成果", "数字")),
        "结构/模块缺失(技能、项目等空模块)": any(k in corpus for k in ("技能", "项目", "模块", "缺失", "空缺", "自我评价", "经历")),
        "语言具体度(负责/API 具体动作)": any(k in corpus for k in ("负责", "API", "具体", "动作", "结果")),
    }
    hit = [k for k, v in signals.items() if v]
    ev(f"3) 证据对应信号命中: {hit}")
    if len(hit) < 2:
        fail(f"证据与张三简历实际内容对应不足: {corpus[:500]}")
    quant = next(d for d in dims if d["key"] == "quantified_content")
    ev(f"   quantified_content: score={quant.get('score')} evidence={jdump(quant.get('evidence'))[:300]}")

    # GET /api/results
    r = client.get("/results")
    listed = next((x for x in r.json()["records"] if x["id"] == record_id), None)
    if listed is None or listed.get("type") != "resume_diagnosis":
        fail(f"/api/results 未出现新 diagnosis 记录: {listed}")
    ev(f"   GET /api/results -> {r.status_code} 可见 id={listed['id']} type={listed['type']} title={listed['title']}")

    # 脱敏检查：记录全文（含诊断正文）不得出现明文电话
    full = jdump(detail)
    if PHONE in full:
        fail("记录详情全文含明文电话")
    ev(f"   断言通过：记录详情全文（{len(full)} 字符）不含明文电话")

    print(
        "SUMMARY "
        + jdump(
            {
                "first_task": FIRST_TASK,
                "first_status": "failed(非法JSON)",
                "task_id": task_id,
                "record_id": record_id,
                "status": status,
                "model_calls": 2,
                "overall_score": overall,
                "insufficient": insufficient,
                "issues": len(issues),
                "sse_frames": len(frames),
                "stream_frames_with_output": running_with_output,
                "elapsed_s": round(elapsed, 1),
                "errors": errors,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
