# -*- coding: utf-8 -*-
"""实测代理1：外发确认 + 连接测试 + 单条经历优化旅程（真实模型）。

被测实例：http://127.0.0.1:8000（用户开发实例）。
脚本只做允许的操作：外发确认、连通性测试、预览、创建/启动任务、读取记录；
若示例简历缺少结构化条目，会临时补一条工作经历条目并在旅程结束后恢复原结构。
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

events_log: list[str] = []


def ev(msg: str) -> None:
    print(msg, flush=True)
    events_log.append(msg)


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", flush=True)
    sys.exit(1)


def jdump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def frontend_local_preview(text: str) -> str:
    """前端单条优化本地预览的同款过滤（frontend/src/views/ResumeIntakeView.vue:62）。"""
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", "[已过滤身份信息]", text, flags=re.I)
    return re.sub(r"(?<!\d)(?:\+?\d[\d ()-]{7,}\d)(?!\d)", "[已过滤身份信息]", text)


def read_events_terminal(client: httpx.Client, task_id: str, timeout: float = 40.0):
    frames = []
    deadline = time.monotonic() + timeout
    current_event = None
    with client.stream("GET", f"/optimization-tasks/{task_id}/events") as resp:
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


def run_task_to_terminal(client: httpx.Client, task_id: str, label: str):
    r = client.post(f"/optimization-tasks/{task_id}/start")
    ev(f"[{label}] POST /optimization-tasks/{task_id}/start -> {r.status_code} {r.text[:200]}")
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

    # ---------- 1. GET /api/model-configs + 外发确认 ----------
    r = client.get("/model-configs")
    ev(f"1) GET /api/model-configs -> {r.status_code}")
    if r.status_code != 200:
        fail(f"model-configs {r.status_code}")
    configs = r.json()["configs"]
    cfg = next((c for c in configs if c.get("is_selected")), None)
    if cfg is None:
        fail("没有选中的模型配置")
    ev(
        f"   选中配置 id={cfg['id']} name={cfg['name']} base_url={cfg['base_url']} "
        f"model={cfg['model_name']} has_api_key={cfg['has_api_key']} masked={cfg['api_key_masked']} "
        f"config_revision={cfg['config_revision']}"
    )
    # 响应不暴露 consented_base_url 字段；按任务要求直接补做外发确认（幂等，用户已授权）
    r = client.post(f"/model-configs/{cfg['id']}/confirm-resume-outbound")
    ev(f"   POST /model-configs/{cfg['id']}/confirm-resume-outbound -> {r.status_code} body={r.text[:300]}")
    if r.status_code != 200:
        fail(f"外发确认失败 HTTP {r.status_code}")

    # ---------- 2. test-connection ----------
    t0 = time.monotonic()
    r = client.post(f"/model-configs/{cfg['id']}/test-connection")
    model_calls += 1
    elapsed = time.monotonic() - t0
    body = r.json()
    ev(
        f"2) POST /model-configs/{cfg['id']}/test-connection -> {r.status_code} "
        f"耗时{elapsed:.1f}s body={r.text}"
    )
    raw = r.text
    leaks = []
    if PHONE in raw:
        leaks.append("简历电话明文")
    if "张三" in raw:
        leaks.append("简历姓名明文")
    if re.search(r"sk-[A-Za-z0-9]{8,}", raw):
        leaks.append("疑似 API Key 明文")
    if "••••" not in raw and "api_key" in raw.lower():
        leaks.append("响应出现 api_key 字段")
    if leaks:
        fail(f"test-connection 响应泄露: {leaks}")
    ev("   断言通过：响应不含 API Key 明文、不含简历电话/姓名明文")
    if not body.get("success"):
        fail(f"连通性测试失败: {body}")

    # ---------- 3. GET /api/resume/current ----------
    r = client.get("/resume/current")
    resume = r.json()["resume"]
    raw_rev = resume["rawRevision"]
    struct_rev = resume["structureRevision"]
    sections = resume["sections"]
    ev(
        f"3) GET /api/resume/current -> {r.status_code} rawRevision={raw_rev} "
        f"structureRevision={struct_rev} parseStatus={resume['parseStatus']} isStale={resume['isStale']}"
    )
    original_sections = json.loads(jdump(sections))
    work = next((s for s in sections if s.get("type") == "work_experience"), None)
    if work is None:
        fail("结构化简历缺少 work_experience 模块")

    enriched = False
    if not work.get("entries"):
        # 环境样例简历（无 # 标题的纯文本）解析后各模块均无条目、全文落在未识别片段。
        # 单条优化必须基于结构化条目，故按 raw_text 内容临时补一条工作经历（旅程结束恢复）。
        ev("   work_experience.entries 为空（样例简历纯文本无 # 标题，全部落入未识别片段）")
        ev("   临时补结构化条目（仅结构化 sections，rawText 不变；旅程结束后恢复）")
        new_sections = json.loads(jdump(sections))
        for s in new_sections:
            if s.get("type") == "work_experience":
                s["entries"] = ["2024-至今 某某公司 后端工程师\n• 负责API开发"]
        r = client.put(
            "/resume/current/structured",
            json={"sections": new_sections, "raw_revision": raw_rev, "structure_revision": struct_rev},
        )
        ev(f"   PUT /api/resume/current/structured -> {r.status_code} body={r.text[:300]}")
        if r.status_code != 200:
            fail(f"结构化写入失败 HTTP {r.status_code} {r.text[:300]}")
        enriched = True
        resume = r.json()["resume"]
        struct_rev = resume["structureRevision"]
        sections = resume["sections"]
        work = next(s for s in sections if s.get("type") == "work_experience")

    entries = work.get("entries") or []
    if not entries:
        fail("work_experience 仍无可用条目")
    entry_index = 0
    entry_text = entries[entry_index]
    ev(f"   选中条目 work_experience[{entry_index}]: {jdump(entry_text)}")
    summary["enriched"] = enriched
    summary["structure_revision_after_edit"] = struct_rev

    # ---------- 4a. 预览（代码事实：单条优化没有服务端 preview 端点） ----------
    # backend/app/main.py 路由仅有 /resume-polish-preview、/diagnosis-preview、
    # /resume/current/parse-preview；前端在本地做身份过滤预览（ResumeIntakeView.vue:62）。
    local_preview = frontend_local_preview(entry_text)
    ev(f"4a-i) 本地预览（前端同款过滤，无模型调用/不建任务）: {jdump(local_preview)}")
    if PHONE in local_preview:
        fail("本地预览仍含明文电话")
    ev(f"   断言通过：本地预览不含明文电话 {PHONE}")

    # 非空证明：phone 真实存在于将发送文本体系中且被过滤 —— 用全文润色预览（本地、不调模型、不建任务）
    r = client.post(
        "/resume-polish-preview",
        json={"raw_revision": raw_rev, "allow_identity_info": False, "config_id": cfg["id"]},
    )
    ev(f"   POST /api/resume-polish-preview(allow=false) -> {r.status_code}")
    if r.status_code != 200:
        fail(f"polish preview HTTP {r.status_code} {r.text[:300]}")
    final_text = r.json()["final_text"]
    if PHONE in final_text:
        fail("全文预览仍含明文电话")
    if "[已过滤身份信息]" not in final_text:
        fail("全文预览未出现 [已过滤身份信息] 占位，过滤未生效")
    snippet = final_text[:180].replace("\n", "\\n")
    ev(f"   断言通过：电话已被身份过滤（非空证明），预览片段: {snippet}")

    # ---------- 4b. 创建任务 -> start -> SSE 到终态 ----------
    r = client.post(
        "/optimization-tasks",
        json={
            "resume_id": 1,
            "raw_revision": raw_rev,
            "section_type": "work_experience",
            "entry_index": entry_index,
            "entry_text": entry_text,
            "additional_request": "更量化：尽量补充可核对的数量、比例或规模",
            "allow_identity_info": False,
            "config_id": cfg["id"],
        },
    )
    ev(f"4b) POST /api/optimization-tasks -> {r.status_code} body={r.text[:600]}")
    if r.status_code != 200:
        fail(f"创建任务失败 HTTP {r.status_code} {r.text[:300]}")
    created = r.json()
    task_id = created["task_id"]
    snap = created["input_snapshot"]
    snap_text = jdump(snap)
    ev(f"   服务端将发送快照(脱敏展示): {snap_text[:300]}")
    if PHONE in snap_text:
        fail("创建返回的 input_snapshot 含明文电话")
    ev(f"   断言通过：input_snapshot 不含明文电话；additional_request={snap.get('additional_request')}")

    final, _ = run_task_to_terminal(client, task_id, "首轮")
    model_calls += 1

    if final is None or final.get("status") != "succeeded":
        # 铁律：失败先记录，最多人工再试 1 次
        ev(f"   首轮终态非 succeeded（{final}），按铁律人工重试 1 次")
        r = client.post(f"/optimization-tasks/{task_id}/retry")
        ev(f"   POST /optimization-tasks/{task_id}/retry -> {r.status_code} body={r.text[:400]}")
        if r.status_code != 200:
            fail(f"重试创建失败 HTTP {r.status_code}")
        task_id = r.json()["task_id"]
        final, _ = run_task_to_terminal(client, task_id, "重试")
        model_calls += 1

    status = final.get("status") if final else None
    ev(f"   任务终态: {status}")

    # ---------- 4c. 断言 ----------
    r = client.get(f"/optimization-tasks/{task_id}")
    task_body = r.json()
    ev(f"4c) GET /api/optimization-tasks/{task_id} -> {r.status_code} status={task_body['status']}")
    if task_body["status"] != "succeeded":
        fail(f"任务未成功: {task_body['status']} error={task_body.get('error_category')}")
    output = task_body.get("output") or ""
    if not output.strip():
        fail("模型返回内容为空")
    ev(f"   模型输出({len(output)}字符)片段: {output[:200].replace(chr(10), ' / ')}")

    r = client.get("/optimization-records")
    records = r.json()["records"]
    record = next((x for x in records if x["task_id"] == task_id), None)
    if record is None:
        fail("optimization-records 中找不到新记录")
    rec_snap = jdump(record.get("input_snapshot"))
    if PHONE in rec_snap:
        fail("记录 input_snapshot 含明文电话")
    ev(
        f"   GET /api/optimization-records -> {r.status_code} 新记录 id={record['id']} "
        f"type={record['type']} raw_revision={record['raw_revision']} input_snapshot 不含明文电话"
    )

    r = client.get("/results")
    listed = next((x for x in r.json()["records"] if x["id"] == record["id"]), None)
    if listed is None:
        fail("/api/results 中看不到新记录")
    ev(f"   GET /api/results -> {r.status_code} 可见记录 id={listed['id']} title={listed['title']}")

    # ---------- 恢复原结构 ----------
    if enriched:
        r = client.put(
            "/resume/current/structured",
            json={
                "sections": original_sections,
                "raw_revision": raw_rev,
                "structure_revision": struct_rev,
            },
        )
        ev(f"恢复) PUT /api/resume/current/structured -> {r.status_code}（结构恢复为测试前内容）")
        if r.status_code != 200:
            ev(f"   警告：恢复失败 {r.text[:200]}")

    summary.update(
        {
            "task_id": task_id,
            "status": status,
            "record_id": record["id"],
            "model_calls": model_calls,
            "output_len": len(output),
        }
    )
    print("SUMMARY " + jdump(summary), flush=True)


if __name__ == "__main__":
    main()
