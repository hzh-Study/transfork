# -*- coding: utf-8 -*-
"""实测代理3：全文诊断旅程（真实模型，流式）。

被测实例：http://127.0.0.1:8000（用户开发实例）。
步骤：GET resume/current → 外发确认 → diagnosis-preview（本地）→
创建诊断任务 → start → 消费 SSE events 到终态 → 断言记录/结果页/脱敏。
只做允许的操作：读取、预览、创建任务、启动、读取记录；不删除任何东西。
"""
from __future__ import annotations

import json
import re
import sys
import time

import httpx

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "http://127.0.0.1:8000/api"
PHONE = "13800138000"
TERMINAL = {"succeeded", "failed", "cancelled", "timeout"}
DIM_KEYS = {"structure_completeness", "quantified_content", "professional_language"}


def ev(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", flush=True)
    sys.exit(1)


def jdump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def read_events_terminal(client: httpx.Client, task_id: str, timeout: float = 130.0):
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
    model_calls = 0
    errors: list[str] = []

    # ---------- 1. GET /api/resume/current ----------
    r = client.get("/resume/current")
    if r.status_code != 200:
        fail(f"resume/current {r.status_code}")
    resume = r.json()["resume"]
    raw_rev = resume["rawRevision"]
    struct_rev = resume["structureRevision"]
    ev(
        f"1) GET /api/resume/current -> {r.status_code} rawRevision={raw_rev} "
        f"structureRevision={struct_rev} parseStatus={resume['parseStatus']} isStale={resume['isStale']}"
    )
    raw_text = resume.get("rawText") or ""
    ev(f"   简历开头: {jdump(raw_text[:60])}")

    # ---------- 外发确认（响应不暴露 consented_base_url，按任务要求补做，幂等） ----------
    r = client.post("/model-configs/1/confirm-resume-outbound")
    ev(f"   POST /api/model-configs/1/confirm-resume-outbound -> {r.status_code} body={r.text[:250]}")
    if r.status_code != 200:
        fail(f"外发确认失败 HTTP {r.status_code}")

    # ---------- 2. POST /api/diagnosis-preview（本地生成，不调模型） ----------
    t0 = time.monotonic()
    r = client.post(
        "/diagnosis-preview",
        json={"raw_revision": raw_rev, "structure_revision": struct_rev, "config_id": 1},
    )
    elapsed = time.monotonic() - t0
    ev(f"2) POST /api/diagnosis-preview -> {r.status_code} 耗时{elapsed:.2f}s（应远小于模型调用）")
    if r.status_code != 200:
        fail(f"diagnosis-preview HTTP {r.status_code} {r.text[:300]}")
    preview = r.json()
    for key in ("input_snapshot", "service", "config_id", "config_revision", "raw_revision", "structure_revision"):
        if key not in preview:
            fail(f"preview 响应缺少字段 {key}")
    snap = preview["input_snapshot"]
    for key in ("scope", "sections", "unrecognized_segments", "rubric", "allow_identity_info"):
        if key not in snap:
            fail(f"input_snapshot 缺少字段 {key}")
    if snap.get("scope") != "full_current_resume":
        fail(f"preview scope 应为 full_current_resume，实际 {snap.get('scope')}")
    if snap.get("allow_identity_info") is not False:
        fail("preview allow_identity_info 应为 false")
    snap_text = jdump(snap)
    if PHONE in snap_text:
        fail("preview input_snapshot 含明文电话")
    ev(
        f"   断言通过：preview 结构合法（scope={snap['scope']} sections={len(snap['sections'])} "
        f"rubric维度={list(snap['rubric']['dimensions'])}），不含明文电话"
    )
    ev(f"   未识别片段(脱敏后): {jdump(snap.get('unrecognized_segments'))[:200]}")
    ev(f"   service={preview['service']} config_revision={preview['config_revision']}")

    # ---------- 3. 创建任务 → start → SSE 到终态 ----------
    r = client.post(
        "/diagnosis-tasks",
        json={"raw_revision": raw_rev, "structure_revision": struct_rev, "config_id": 1},
    )
    ev(f"3) POST /api/diagnosis-tasks -> {r.status_code} body={r.text[:400]}")
    if r.status_code != 200:
        fail(f"创建诊断任务失败 HTTP {r.status_code} {r.text[:300]}")
    created = r.json()
    task_id = created["task_id"]
    create_snap_text = jdump(created["input_snapshot"])
    if PHONE in create_snap_text:
        fail("创建返回的 input_snapshot 含明文电话")
    ev(f"   断言通过：input_snapshot 不含明文电话；service={created['service']} status={created['status']}")

    r = client.post(f"/diagnosis-tasks/{task_id}/start")
    ev(f"   POST /api/diagnosis-tasks/{task_id}/start -> {r.status_code} body={r.text[:200]}")
    if r.status_code != 200:
        fail(f"start 失败 HTTP {r.status_code}")

    t0 = time.monotonic()
    frames, final = read_events_terminal(client, task_id)
    elapsed = time.monotonic() - t0
    model_calls += 1
    statuses = [f[1].get("status") for f in frames]
    ev(
        f"   SSE 消费 {len(frames)} 帧，耗时 {elapsed:.1f}s，状态序列={statuses[:8]}{'...' if len(statuses) > 8 else ''}"
    )
    ev(f"   终态帧: {jdump(final)[:400]}")

    status = final.get("status") if final else None
    if status != "succeeded":
        # 铁律：失败先记录，最多人工再试 1 次
        errors.append(f"首轮终态={status} error={final.get('error_category') if final else None}")
        ev(f"   首轮非 succeeded（{errors[-1]}），按铁律人工重试 1 次")
        r = client.post(f"/diagnosis-tasks/{task_id}/retry")
        ev(f"   POST /api/diagnosis-tasks/{task_id}/retry -> {r.status_code} body={r.text[:400]}")
        if r.status_code != 200:
            fail(f"重试创建失败 HTTP {r.status_code}")
        task_id = r.json()["task_id"]
        r = client.post(f"/diagnosis-tasks/{task_id}/start")
        if r.status_code != 200:
            fail(f"重试 start HTTP {r.status_code}")
        t0 = time.monotonic()
        frames, final = read_events_terminal(client, task_id)
        elapsed = time.monotonic() + 0  # noqa: F841
        model_calls += 1
        status = final.get("status") if final else None
        ev(f"   重试 SSE {len(frames)} 帧 终态={status} error={final.get('error_category') if final else None}")

    if status != "succeeded":
        fail(f"两次尝试后任务仍未成功: status={status} errors={errors}")

    # ---------- 4. 断言 ----------
    r = client.get(f"/diagnosis-tasks/{task_id}")
    task_body = r.json()
    ev(f"4) GET /api/diagnosis-tasks/{task_id} -> {r.status_code} status={task_body['status']} error={task_body.get('error_category')}")
    if task_body["status"] != "succeeded":
        fail(f"任务未成功: {task_body['status']}")
    if task_body.get("record") is None:
        fail("任务未携带 record")

    # 记录详情
    r = client.get("/diagnosis-records")
    if r.status_code != 200:
        fail(f"diagnosis-records HTTP {r.status_code}")
    records = r.json()["records"]
    record = next((x for x in records if x["task_id"] == task_id), None)
    if record is None:
        fail("diagnosis-records 中找不到新记录")
    record_id = record["id"]
    ev(f"   GET /api/diagnosis-records -> {r.status_code} 新记录 id={record_id} raw_revision={record['raw_revision']}")

    r = client.get(f"/diagnosis-records/{record_id}")
    if r.status_code != 200:
        fail(f"记录详情 HTTP {r.status_code}")
    detail = r.json()["record"]
    diagnosis = detail["diagnosis"]
    ev(f"   GET /api/diagnosis-records/{record_id} -> {r.status_code} diagnosis 键={list(diagnosis)}")

    # 4a. 三个维度：有分数或「信息不足」
    dims = diagnosis.get("dimensions") or []
    keys = {d.get("key") for d in dims}
    if keys != DIM_KEYS:
        fail(f"维度集合不正确: {keys}")
    for d in dims:
        score = d.get("score")
        status_d = d.get("status")
        if score is None:
            if status_d != "insufficient":
                fail(f"维度 {d.get('key')} score 为 null 但 status={status_d}")
            ev(f"   维度 {d.get('key')}: 信息不足(status=insufficient)")
        else:
            if not isinstance(score, (int, float)) or not (0 <= score <= 100):
                fail(f"维度 {d.get('key')} 分数非法: {score}")
            ev(f"   维度 {d.get('key')} ({d.get('name')}): score={score} status={status_d}")
        evd = d.get("evidence")
        if not isinstance(evd, list) or not evd or not all(isinstance(x, str) and x.strip() for x in evd):
            fail(f"维度 {d.get('key')} evidence 非法: {evd}")
        if not str(d.get("basis") or "").strip():
            fail(f"维度 {d.get('key')} 缺少 basis")
        ev(f"     evidence[0]: {evd[0][:160]}")

    overall = diagnosis.get("overall_score")
    scored = [d["score"] for d in dims if d.get("score") is not None]
    if len(scored) == 3:
        expected = sum(scored) / 3
        if overall is None or abs(float(overall) - expected) > 1e-6:
            fail(f"综合分应为算术平均 {expected}，实际 {overall}")
        ev(f"   综合分 overall_score={overall} = 三维度均值({scored})")
    else:
        if overall is not None:
            fail(f"存在信息不足维度时 overall_score 应为 null，实际 {overall}")
        ev("   存在信息不足维度，overall_score=null（符合规则）")

    # 4b. issues：优先级与理由
    issues = diagnosis.get("issues") or []
    if not issues:
        fail("issues 为空")
    prio_rank = {"high": 0, "medium": 1, "low": 2}
    ranks = []
    for i, issue in enumerate(issues):
        if issue.get("priority") not in prio_rank:
            fail(f"issues[{i}] 优先级非法: {issue.get('priority')}")
        for key in ("location", "problem", "reason", "suggestion"):
            if not str(issue.get(key) or "").strip():
                fail(f"issues[{i}] 缺少 {key}")
        ranks.append(prio_rank[issue["priority"]])
    if ranks != sorted(ranks):
        fail(f"issues 未按 high→medium→low 排序: {[i['priority'] for i in issues]}")
    ev(f"   断言通过：{len(issues)} 条 issues，优先级 {[i['priority'] for i in issues]} 且均含 reason")
    ev(f"   首条 issue: {jdump({k: issues[0][k] for k in ('priority','location','problem')})[:220]}")

    # 4c. 非招聘预测声明
    disclaimer = diagnosis.get("disclaimer") or ""
    if not disclaimer.strip():
        fail("缺少 disclaimer")
    if not any(w in disclaimer for w in ("招聘", "不是", "辅助")):
        fail(f"disclaimer 未体现非招聘预测声明: {disclaimer}")
    ev(f"   断言通过：disclaimer={disclaimer[:120]}")

    # 4d. input_snapshot 不含明文电话
    for label, snap_obj in (("记录", detail.get("input_snapshot")), ("任务", task_body.get("input_snapshot"))):
        text = jdump(snap_obj)
        if PHONE in text:
            fail(f"{label} input_snapshot 含明文电话")
    ev(f"   断言通过：记录/任务 input_snapshot 均不含明文电话 {PHONE}")

    # ---------- 5. 证据与张三简历对应 ----------
    all_evidence = " ".join(
        [x for d in dims for x in (d.get("evidence") or [])] + [d.get("basis", "") for d in dims]
    ) + " " + " ".join(i.get("problem", "") + i.get("reason", "") for i in issues)
    signals = {
        "张三/某某公司/某某大学": any(k in all_evidence for k in ("某某公司", "某某大学", "张三", "后端工程师")),
        "量化程度低/缺量化": any(k in all_evidence for k in ("量化", "数量", "比例", "数据", "百分", "提升", "负责")),
        "模块缺失/结构": any(k in all_evidence for k in ("技能", "项目", "模块", "缺失", "空缺", "自我评价")),
        "语言具体度": any(k in all_evidence for k in ("负责", "API", "具体", "动作", "结果")),
    }
    hit = [k for k, v in signals.items() if v]
    ev(f"5) 证据与张三简历对应信号命中: {hit}")
    if not hit:
        fail(f"诊断证据无法对应简历实际内容: {all_evidence[:400]}")
    # 量化维度为低分是合理信号（简历只有“负责API开发”）
    quant = next(d for d in dims if d["key"] == "quantified_content")
    ev(f"   quantified_content score={quant.get('score')} evidence={jdump(quant.get('evidence'))[:240]}")

    # ---------- 4e. GET /api/results 出现新 diagnosis 记录 ----------
    r = client.get("/results")
    if r.status_code != 200:
        fail(f"results HTTP {r.status_code}")
    listed = next((x for x in r.json()["records"] if x["id"] == record_id), None)
    if listed is None:
        fail("/api/results 中看不到新 diagnosis 记录")
    if listed.get("type") != "resume_diagnosis":
        fail(f"结果类型应为 resume_diagnosis，实际 {listed.get('type')}")
    ev(
        f"   GET /api/results -> {r.status_code} 可见记录 id={listed['id']} type={listed['type']} "
        f"title={listed['title']} scope={listed['scope']}"
    )

    print(
        "SUMMARY "
        + jdump(
            {
                "task_id": task_id,
                "record_id": record_id,
                "status": status,
                "model_calls": model_calls,
                "overall_score": overall,
                "issues": len(issues),
                "sse_frames": len(frames),
                "elapsed_s": round(elapsed, 1),
                "errors": errors,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
