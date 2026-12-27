# -*- coding: utf-8 -*-
"""实测代理2：全文润色旅程（真实模型）。

流程：
1) GET /api/resume/current 确认简历可用（parsed、未过期）
2) 外发确认（API 不暴露 consented_base_url，按任务要求对 config 1 幂等补做确认）
3) POST /api/resume-polish-preview（本地生成、不调模型、不建任务）
   断言：预览含未识别内容片段、明文电话被过滤
4) POST /api/resume-polish-tasks 创建任务 → POST /api/optimization-tasks/{id}/start
   → 消费 SSE /events 到终态（失败按铁律最多人工重试 1 次）
5) 断言：succeeded、输出非空且与原简历相关、GET /api/results 出现新的
   full_resume_polish 记录（与既有 02:58 记录区分）、记录 input_snapshot 不含明文电话

被测实例：http://127.0.0.1:8000（用户开发实例）。只做允许的操作。
"""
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

events_log: list[str] = []


def ev(msg: str) -> None:
    print(msg, flush=True)
    events_log.append(msg)


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", flush=True)
    sys.exit(1)


def jdump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def read_events_terminal(client: httpx.Client, task_id: str, timeout: float = 45.0):
    """消费 SSE /events 直到终态帧，返回 (frames, final_payload)。"""
    frames = []
    deadline = time.monotonic() + timeout
    current_event = None
    with client.stream("GET", f"/optimization-tasks/{task_id}/events") as resp:
        if resp.status_code != 200:
            fail(f"events HTTP {resp.status_code}")
        for line in resp.iter_lines():
            if time.monotonic() > deadline:
                break
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
                frames.append((current_event or "", data))
                if current_event == "status" and data.get("status") in TERMINAL:
                    return frames, data
    # SSE 未给出终态：回退轮询 GET
    poll_deadline = time.monotonic() + 15.0
    while time.monotonic() < poll_deadline:
        r = client.get(f"/optimization-tasks/{task_id}")
        if r.status_code == 200:
            body = r.json()
            if body["status"] in TERMINAL:
                return frames, {
                    "task_id": task_id,
                    "status": body["status"],
                    "output": body.get("output"),
                    "error_category": body.get("error_category"),
                }
        time.sleep(0.3)
    return frames, (frames[-1][1] if frames else None)


def run_task_to_terminal(client: httpx.Client, task_id: str, label: str):
    r = client.post(f"/optimization-tasks/{task_id}/start")
    ev(f"[{label}] POST /optimization-tasks/{task_id}/start -> {r.status_code} body={r.text[:200]}")
    if r.status_code != 200:
        fail(f"start 失败 HTTP {r.status_code}")
    t0 = time.monotonic()
    frames, final = read_events_terminal(client, task_id)
    elapsed = time.monotonic() - t0
    ev(
        f"[{label}] SSE 消费 {len(frames)} 帧，耗时 {elapsed:.1f}s，终态="
        f"{final.get('status') if final else None} error={final.get('error_category') if final else None}"
    )
    return final, elapsed


def main() -> None:
    client = httpx.Client(base_url=BASE, timeout=60.0)
    model_calls = 0
    summary: dict = {}

    # ---------- 1. GET /api/resume/current ----------
    r = client.get("/resume/current")
    if r.status_code != 200:
        fail(f"resume/current HTTP {r.status_code}")
    resume = r.json()["resume"]
    if resume is None:
        fail("当前没有简历")
    raw_rev = resume["rawRevision"]
    ev(
        f"1) GET /api/resume/current -> {r.status_code} parseStatus={resume['parseStatus']} "
        f"isStale={resume['isStale']} rawRevision={raw_rev} structureRevision={resume['structureRevision']} "
        f"parsedFromRawRevision={resume['parsedFromRawRevision']}"
    )
    if resume["parseStatus"] != "parsed":
        fail(f"简历未解析: {resume['parseStatus']}")
    if resume["isStale"]:
        fail("简历已过期（parsedFromRawRevision != rawRevision）")
    if PHONE not in resume["rawText"]:
        fail("样例简历原始文本中找不到测试电话，断言基线不成立")
    ev(f"   简历可用；rawText 片段(脱敏): {resume['rawText'][:60].replace(chr(10), ' / ')}...（含电话基线）")

    # ---------- 2. 模型配置 + 外发确认 ----------
    r = client.get("/model-configs")
    if r.status_code != 200:
        fail(f"model-configs HTTP {r.status_code}")
    configs = r.json()["configs"]
    cfg = next((c for c in configs if c["id"] == 1), None)
    if cfg is None:
        fail("找不到模型配置 id=1")
    ev(
        f"2) GET /api/model-configs -> {r.status_code} id={cfg['id']} name={cfg['name']} "
        f"base_url={cfg['base_url']} model={cfg['model_name']} is_selected={cfg['is_selected']} "
        f"has_api_key={cfg['has_api_key']} config_revision={cfg['config_revision']}"
    )
    if not cfg["is_selected"] or not cfg["has_api_key"]:
        fail("配置 1 未选中或缺少 API Key")
    # 响应不暴露 consented_base_url；按任务要求幂等补做外发确认（用户已授权本次测试外发）
    r = client.post("/model-configs/1/confirm-resume-outbound")
    ev(f"   POST /api/model-configs/1/confirm-resume-outbound -> {r.status_code} body={r.text[:250]}")
    if r.status_code != 200:
        fail(f"外发确认失败 HTTP {r.status_code}")

    # ---------- 3. POST /api/resume-polish-preview（本地，不调模型、不建任务） ----------
    results_before = client.get("/results").json()["records"]
    polish_before = [x for x in results_before if x["type"] == "full_resume_polish"]
    ev(f"   旅程前 /api/results 共 {len(results_before)} 条，其中 full_resume_polish {len(polish_before)} 条"
       f"（旧润色 id={polish_before[0]['id'] if polish_before else None}）")

    t0 = time.monotonic()
    r = client.post(
        "/resume-polish-preview",
        json={"resume_id": 1, "raw_revision": raw_rev, "allow_identity_info": False, "config_id": 1},
    )
    preview_elapsed = time.monotonic() - t0
    ev(f"3) POST /api/resume-polish-preview -> {r.status_code} 耗时{preview_elapsed:.3f}s")
    if r.status_code != 200:
        fail(f"preview HTTP {r.status_code} {r.text[:300]}")
    body = r.json()
    final_text = body.get("final_text") or ""
    segs = body.get("unrecognized_segments") or []
    ev(
        f"   scope={body.get('scope')} service={body.get('service')} model={body.get('model')} "
        f"allow_identity_info={body.get('allow_identity_info')} raw_revision={body.get('raw_revision')} "
        f"config_revision={body.get('config_revision')}"
    )
    ev(f"   unrecognized_segments 数量={len(segs)}，final_text 长度={len(final_text)}")
    # 断言 A：预览含未识别内容片段
    if not segs:
        fail("预览未包含未识别内容片段（unrecognized_segments 为空）")
    if "## 未识别内容" not in final_text:
        fail("final_text 中没有「未识别内容」段落")
    if PHONE not in jdump(segs) and not any("张三" in s for s in segs):
        ev("   注意：未识别片段中未见原始电话/姓名（可能已被上游过滤），继续断言输出侧")
    ev(f"   断言通过：预览含未识别内容片段（{len(segs)} 段），片段开头: {jdump(segs[0])[:120]}")
    # 断言 B：身份信息（电话）被过滤
    if PHONE in final_text:
        fail(f"预览 final_text 仍含明文电话 {PHONE}")
    if "[已过滤身份信息]" not in final_text:
        fail("预览未出现 [已过滤身份信息] 占位，身份过滤未生效")
    snippet = final_text[:200].replace("\n", "\\n")
    ev(f"   断言通过：明文电话 {PHONE} 已被过滤，final_text 片段: {snippet}")
    # 预览不建任务：results 数量不变
    results_mid = client.get("/results").json()["records"]
    if len(results_mid) != len(results_before):
        fail("preview 竟然产生了新结果记录")
    ev("   断言通过：preview 未创建任务/记录（/api/results 数量不变）")

    # ---------- 4. 创建润色任务 → start → SSE 到终态 ----------
    r = client.post(
        "/resume-polish-tasks",
        json={"resume_id": 1, "raw_revision": raw_rev, "allow_identity_info": False, "config_id": 1},
    )
    ev(f"4) POST /api/resume-polish-tasks -> {r.status_code} body={r.text[:500]}")
    if r.status_code == 409 and "确认" in r.text:
        ev("   外发确认缺失，补做确认后重建任务")
        client.post("/model-configs/1/confirm-resume-outbound")
        r = client.post(
            "/resume-polish-tasks",
            json={"resume_id": 1, "raw_revision": raw_rev, "allow_identity_info": False, "config_id": 1},
        )
        ev(f"   重建 POST /api/resume-polish-tasks -> {r.status_code} body={r.text[:500]}")
    if r.status_code != 200:
        fail(f"创建润色任务失败 HTTP {r.status_code} {r.text[:300]}")
    created = r.json()
    task_id = created["task_id"]
    snap_text = jdump(created.get("input_snapshot"))
    ev(f"   task_id={task_id} service={created.get('service')} config_revision={created.get('config_revision')}")
    if PHONE in snap_text:
        fail("创建返回的 input_snapshot 含明文电话")
    ev("   断言通过：创建返回的 input_snapshot 不含明文电话")
    if created.get("status") != "created":
        fail(f"新建任务状态应为 created，实际 {created.get('status')}")

    final, elapsed = run_task_to_terminal(client, task_id, "首轮")
    model_calls += 1

    if final is None or final.get("status") != "succeeded":
        # 铁律：失败先记录，最多人工再试 1 次
        ev(f"   首轮终态非 succeeded（{jdump(final)}），按铁律人工重试 1 次")
        r = client.post(f"/optimization-tasks/{task_id}/retry")
        ev(f"   POST /optimization-tasks/{task_id}/retry -> {r.status_code} body={r.text[:400]}")
        if r.status_code != 200:
            fail(f"重试创建失败 HTTP {r.status_code} {r.text[:300]}")
        task_id = r.json()["task_id"]
        final, elapsed = run_task_to_terminal(client, task_id, "重试")
        model_calls += 1

    status = final.get("status") if final else None
    ev(f"   任务终态: {status}（累计真实模型调用 {model_calls} 次）")
    if status != "succeeded":
        summary.update({"task_id": task_id, "status": status, "model_calls": model_calls})
        print("SUMMARY " + jdump(summary), flush=True)
        fail(f"两次尝试后任务仍未成功: {jdump(final)}")

    # ---------- 5. 成功断言 ----------
    r = client.get(f"/optimization-tasks/{task_id}")
    task_body = r.json()
    ev(f"5) GET /api/optimization-tasks/{task_id} -> {r.status_code} status={task_body['status']}")
    if task_body["status"] != "succeeded":
        fail(f"任务未成功: {task_body['status']} error={task_body.get('error_category')}")
    output = task_body.get("output") or ""
    if not output.strip():
        fail("生成内容为空")
    ev(f"   输出长度={len(output)} 字符，片段: {output[:200].replace(chr(10), ' / ')}")

    # 与原简历相关：与 rawText 关键片段做重叠检查
    keywords = ["某某大学", "某某公司", "后端工程师", "计算机科学", "API", "教育经历", "工作经历"]
    hits = [k for k in keywords if k in output]
    ev(f"   与原简历关键词重叠: {hits}")
    if len(hits) < 2:
        fail(f"生成内容与原简历相关性不足，仅命中 {hits}")
    if PHONE in output:
        ev("   注意：模型输出中出现明文电话（输入快照已过滤；非本旅程断言项，如实记录）")
    ev("   断言通过：生成内容非空且与原简历相关")

    # GET /api/optimization-records：记录 input_snapshot 不含明文电话
    r = client.get("/optimization-records")
    records = r.json()["records"]
    record = next((x for x in records if x["task_id"] == task_id), None)
    if record is None:
        fail("optimization-records 中找不到新任务对应记录")
    rec_snap = jdump(record.get("input_snapshot"))
    if PHONE in rec_snap:
        fail("记录 input_snapshot 含明文电话")
    ev(
        f"   GET /api/optimization-records -> {r.status_code} 记录 id={record['id']} "
        f"type={record['type']} created_at={record['created_at']} raw_revision={record['raw_revision']} "
        f"input_snapshot 不含明文电话"
    )
    if record["type"] != "full_resume_polish":
        fail(f"记录类型应为 full_resume_polish，实际 {record['type']}")

    # GET /api/results：出现新的 full_resume_polish 记录（区分旧 02:58 记录）
    r = client.get("/results")
    results_after = r.json()["records"]
    old_ids = {x["id"] for x in results_before}
    new_polish = [
        x for x in results_after if x["type"] == "full_resume_polish" and x["id"] not in old_ids
    ]
    ev(f"   GET /api/results -> {r.status_code} 共 {len(results_after)} 条，新增润色记录 {len(new_polish)} 条")
    if len(new_polish) != 1:
        fail(f"应恰好出现 1 条新的 full_resume_polish 记录，实际 {len(new_polish)} 条")
    listed = new_polish[0]
    if listed["task_id"] != task_id:
        fail(f"新记录 task_id 不匹配: {listed['task_id']} != {task_id}")
    old_rec = polish_before[0] if polish_before else None
    ev(
        f"   新记录 id={listed['id']} created_at={listed['created_at']} title={listed['title']}；"
        f"旧润色记录 id={old_rec['id'] if old_rec else None} created_at={old_rec['created_at'] if old_rec else None}"
    )
    if old_rec and listed["id"] == old_rec["id"]:
        fail("新记录与旧 02:58 记录未区分（id 相同）")
    ev("   断言通过：/api/results 出现可与旧记录区分的新 full_resume_polish 记录")

    summary.update(
        {
            "task_id": task_id,
            "status": status,
            "record_id": record["id"],
            "new_result_id": listed["id"],
            "model_calls": model_calls,
            "output_len": len(output),
            "sse_elapsed_s": round(elapsed, 1),
            "keyword_hits": hits,
        }
    )
    print("SUMMARY " + jdump(summary), flush=True)


if __name__ == "__main__":
    main()
