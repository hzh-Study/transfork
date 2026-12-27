"""可控 OpenAI 兼容测试服务（验收辅助）。

模式（mode）：
- ok           ：流式返回完整诊断 JSON + [DONE]；非流式返回完整优化结果
- http500      ：一律返回 HTTP 500
- truncated    ：流式发若干 chunk 但不发 [DONE]；非流式返回被截断的非法 JSON
- slow         ：先 sleep delay 秒，再按 ok 行为响应（非流式为主）
- stream_slow  ：流式按 chunk_interval 慢速发 chunk，共 chunk_count 个后发 [DONE]
- stream_hang  ：流式按 chunk_interval 永久发 chunk，不发 [DONE]（用于 SSE 超时路径）
- diagnosis_drifted：流式返回真实模型常见漂移形态的诊断 JSON（无 key、severity、综合分两位小数、围栏包裹）
- matching_ok          ：流式返回完整岗位匹配 JSON + [DONE]（三维均评分）
- matching_insufficient：流式返回岗位匹配 JSON，技能维 score=null（信息不足，不算综合分）
- targeted_optimization_ok：流式返回岗位定向优化 JSON（resume_text + 缺失关键词/技能）+ [DONE]
- interview_ok         ：流式返回完整面试准备 JSON（四类问题 + STAR 要点 + 参考回答 + 准备建议）+ [DONE]
- interview_stream_slow：慢速流式返回完整面试准备 JSON（chunk_interval/chunk_count 可调）+ [DONE]
- job_document_ok：流式返回求职文档 JSON（document + unverified 需核实引用）+ [DONE]
- diagnosis_invalid_then_ok：第 1 次请求返回非法诊断 JSON，第 2 次起返回合法 JSON（格式重试成功）
- diagnosis_invalid_always：每次请求都返回非法诊断 JSON（格式重试后仍失败）
- polish_missing_then_ok：非流式，第 1 次返回缺失未识别片段的润色文本，第 2 次起包含（片段校验重试成功）
- polish_missing_always：非流式，每次返回缺失未识别片段的润色文本（片段校验重试后仍失败）

requests 记录每个收到的请求体，供“不重复创建模型请求”等断言使用。
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

OPTIMIZATION_OK_CONTENT = "优化后的经历表述：负责服务开发与系统稳定性建设，覆盖需求交付与线上保障。"

# 整份润色用未识别片段标题：mock 响应与 test_format_retry 的 RAW_RESUME 共同引用此常量（单一事实源）
UNRECOGNIZED_TITLE = "张三的个人简历"

DIAGNOSIS_OK: dict[str, Any] = {
    "dimensions": [
        {
            "key": "structure_completeness",
            "name": "结构完整性",
            "score": 80,
            "basis": "依据可识别的标准模块与经历条目判断",
            "evidence": ["包含工作经历模块", "教育经历模块存在"],
        },
        {
            "key": "quantified_content",
            "name": "内容量化程度",
            "score": 70,
            "basis": "依据数量、比例或可核对结果判断",
            "evidence": ["职责描述缺少数字指标"],
        },
        {
            "key": "professional_language",
            "name": "语言专业性",
            "score": 90,
            "basis": "依据表达清晰度与动作结果表达判断",
            "evidence": ["表达清晰、动作明确"],
        },
    ],
    "issues": [
        {
            "location": "工作经历",
            "problem": "成果缺少可核对的量化指标",
            "reason": "未见数字、比例或规模描述",
            "suggestion": "补充可核对的成果数字",
            "priority": "high",
        }
    ],
    "overall_score": 80.0,
    "disclaimer": "评分、优先级和建议是基于当前简历内容的辅助判断，不是招聘结果预测。",
}


def _drifted_diagnosis_payload() -> str:
    """真实模型常见字段漂移（mimo-v2.6-flash 实测）：无 key（标识写进 name）、
    priority→severity、综合分两位小数舍入、整段裹 ```json 围栏。"""
    payload: dict[str, Any] = json.loads(json.dumps(DIAGNOSIS_OK))
    payload["dimensions"][1]["score"] = 71  # 80/71/90 均值 80.333…，模型会写 80.33
    for dimension in payload["dimensions"]:
        dimension["name"] = dimension.pop("key")
    issue = payload["issues"][0]
    issue["severity"] = issue.pop("priority")
    scores = [d["score"] for d in payload["dimensions"]]
    payload["overall_score"] = round(sum(scores) / 3, 2)
    return "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"


MATCHING_OK: dict[str, Any] = {
    "dimensions": [
        {
            "key": "keyword_match",
            "name": "关键词匹配",
            "score": 80,
            "basis": "依据 JD 任职要求关键词与简历条目用词的可核对对应判断",
            "jd_evidence": ["任职要求：5 年以上经验"],
            "resume_evidence": ["工作经历 · 条目 1：星河科技｜工程师"],
        },
        {
            "key": "experience_match",
            "name": "经历匹配",
            "score": 70,
            "basis": "依据 JD 岗位职责与简历工作经历内容的可核对重合判断",
            "jd_evidence": ["负责团队核心页面开发"],
            "resume_evidence": ["工作经历 · 条目 1：负责服务开发"],
        },
        {
            "key": "skill_match",
            "name": "技能匹配",
            "score": 90,
            "basis": "依据 JD 所需技能与简历技能清单的可核对对应判断",
            "jd_evidence": ["团队核心页面开发"],
            "resume_evidence": ["技能清单：Python"],
        },
    ],
    "overall_score": 80.0,
    "matched_keywords": [
        {"term": "服务开发", "resume_evidence": "工作经历 · 条目 1"},
    ],
    "missing_keywords": ["页面开发"],
    "matched_skills": [
        {"term": "Python", "resume_evidence": "技能清单"},
    ],
    "missing_skills": ["React"],
    "missing_requirements": ["5 年以上经验"],
    "disclaimer": "匹配分析是辅助判断，不预测招聘或录用结果。",
}


def _matching_payload(insufficient: bool) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(json.dumps(MATCHING_OK))
    if insufficient:
        payload["dimensions"][2]["score"] = None
        payload["dimensions"][2]["basis"] = "发送内容中的技能信息无法与 JD 技能要求建立可核对对应。"
        payload["dimensions"][2]["resume_evidence"] = []
        payload["overall_score"] = None
    else:
        scores = [d["score"] for d in payload["dimensions"]]
        payload["overall_score"] = sum(scores) / 3
    return payload


# 岗位定向优化（工单 10）：完整简历 Markdown + JD 缺失关键词/技能（仅作建议）
TARGETED_OK: dict[str, Any] = {
    "resume_text": (
        "## 教育经历\n\n星河大学｜计算机科学与技术\n\n"
        "## 工作经历\n\n星河科技｜工程师\n- 负责服务开发，覆盖团队核心页面方向\n\n"
        "## 自我评价\n\n认真负责的工程师，注重团队核心页面交付体验。\n\n"
        "## 技能清单\n\nPython\n"
    ),
    "missing_keywords": ["页面开发"],
    "missing_skills": ["React"],
}

# 面试准备（工单 08）：四类问题 + 每题 STAR 要点与参考回答 + 准备建议
INTERVIEW_OK: dict[str, Any] = {
    "questions": [
        {
            "category": "resume_followup",
            "question": "请介绍你在星河科技负责的核心服务开发工作。",
            "star_points": ["任务：负责服务开发", "行动：设计并实现核心接口", "结果：服务按期上线"],
            "reference_answer": "我在星河科技负责服务开发，按期完成核心接口交付。",
            "needs_more_info": False,
        },
        {
            "category": "behavioral",
            "question": "请分享一次你解决复杂技术难题的经历。",
            "star_points": ["任务：定位线上不稳定问题", "行动：梳理链路并补充监控", "结果：故障率下降"],
            "reference_answer": "我曾定位一次线上不稳定问题，通过链路梳理与监控补充解决了它。",
            "needs_more_info": True,
        },
        {
            "category": "professional",
            "question": "FastAPI 的依赖注入在实际项目中如何使用？",
            "star_points": ["概念：Depends 组合依赖", "实践：共享校验与会话", "注意：作用域与缓存"],
            "reference_answer": "FastAPI 通过 Depends 组合可复用的依赖函数，例如数据库会话与权限校验。",
            "needs_more_info": False,
        },
        {
            "category": "general",
            "question": "你为什么想加入我们公司？",
            "star_points": ["动机：方向匹配", "依据：岗位职责与经历重合", "补充：长期成长诉求"],
            "reference_answer": "我的经历与岗位职责重合，希望在该方向持续深入。",
            "needs_more_info": False,
        },
    ],
    "advice": "面试前请按 STAR 结构完整演练每道题，并核对简历中的时间线与数字。",
}

# 求职文档（工单 09）：document 正文 + 无法对应输入资料的需核实事实引用
JOB_DOCUMENT_OK: dict[str, Any] = {
    "document": (
        "尊敬的招聘经理：\n\n"
        "我目前在星河科技担任工程师，负责服务开发，与贵司高级前端工程师的岗位要求方向一致，"
        "希望申请该职位。\n\n此致\n敬礼"
    ),
    "unverified": [{"quote": "与贵司高级前端工程师的岗位要求方向一致", "reason": "输入资料未包含与该岗位的匹配结论"}],
}


class _ClientDisconnectedError(Exception):
    """模型请求客户端在流式响应结束前取消连接。"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args: Any) -> None:  # 静默访问日志
        pass

    def _read_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802 - http.server 命名约定
        server = self.server  # type: ignore[assignment]
        body = self._read_body()
        with server.lock:
            server.requests.append(body)
            server.request_started.set()
            mode = server.mode
        try:
            if mode == "http500":
                self._send(500, b'{"error":"internal"}')
                return
            if mode == "slow":
                time.sleep(server.delay)
                mode = "ok"
            stream = bool(body.get("stream"))
            if stream:
                self._handle_stream(mode, server)
            else:
                self._handle_json(mode, server)
        except (BrokenPipeError, ConnectionResetError, _ClientDisconnectedError):
            pass  # 客户端已断开（超时/取消场景）
        finally:
            server.request_finished.set()

    def _handle_json(self, mode: str, server: Any) -> None:
        if mode in {"polish_missing_then_ok", "polish_missing_always"}:
            with server.lock:
                attempt = len(server.requests)
            # UNRECOGNIZED_TITLE 为整份润色快照中的未识别片段标题（与 test_format_retry 共用常量）
            if mode == "polish_missing_then_ok" and attempt >= 2:
                text = f"{UNRECOGNIZED_TITLE}\n\n{OPTIMIZATION_OK_CONTENT}"
            else:
                text = OPTIMIZATION_OK_CONTENT
            payload = json.dumps(
                {"choices": [{"message": {"content": text}}]},
                ensure_ascii=False,
            ).encode("utf-8")
            self._send(200, payload)
            return
        if mode == "truncated":
            # 响应体被截断：json 解析失败 → 应用侧应判失败
            payload = b'{"choices":[{"message":{"content":"trunc'
        else:
            payload = json.dumps(
                {"choices": [{"message": {"content": OPTIMIZATION_OK_CONTENT}}]},
                ensure_ascii=False,
            ).encode("utf-8")
        self._send(200, payload)

    def _handle_stream(self, mode: str, server: Any) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def emit(content: str) -> None:
            chunk = json.dumps({"choices": [{"delta": {"content": content}}]}, ensure_ascii=False)
            try:
                self.wfile.write(f"data: {chunk}\n\n".encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                raise _ClientDisconnectedError

        if mode == "ok":
            full = json.dumps(DIAGNOSIS_OK, ensure_ascii=False)
            step = max(1, len(full) // 6)
            for i in range(0, len(full), step):
                emit(full[i : i + step])
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode == "diagnosis_drifted":
            full = _drifted_diagnosis_payload()
            step = max(1, len(full) // 6)
            for i in range(0, len(full), step):
                emit(full[i : i + step])
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode in {"matching_ok", "matching_insufficient"}:
            full = json.dumps(_matching_payload(insufficient=mode == "matching_insufficient"), ensure_ascii=False)
            step = max(1, len(full) // 6)
            for i in range(0, len(full), step):
                emit(full[i : i + step])
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode == "targeted_optimization_ok":
            full = json.dumps(TARGETED_OK, ensure_ascii=False)
            step = max(1, len(full) // 6)
            for i in range(0, len(full), step):
                emit(full[i : i + step])
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode == "interview_ok":
            full = json.dumps(INTERVIEW_OK, ensure_ascii=False)
            step = max(1, len(full) // 6)
            for i in range(0, len(full), step):
                emit(full[i : i + step])
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode == "interview_stream_slow":
            # 工单 11：慢速完整面试流——给断线恢复/取消/锁定留出在途窗口
            full = json.dumps(INTERVIEW_OK, ensure_ascii=False)
            step = max(1, len(full) // max(1, server.chunk_count))
            parts = [full[i : i + step] for i in range(0, len(full), step)]
            for part in parts:
                emit(part)
                time.sleep(server.chunk_interval)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode in {"diagnosis_invalid_then_ok", "diagnosis_invalid_always"}:
            with server.lock:
                attempt = len(server.requests)
            if mode == "diagnosis_invalid_then_ok" and attempt >= 2:
                full = json.dumps(DIAGNOSIS_OK, ensure_ascii=False)
            else:
                # dimensions 类型非法 → extract_json_diagnosis 判格式错误（可触发一次重试）
                full = json.dumps(
                    {"dimensions": "invalid", "issues": [], "overall_score": None},
                    ensure_ascii=False,
                )
            step = max(1, len(full) // 6)
            for i in range(0, len(full), step):
                emit(full[i : i + step])
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode == "job_document_ok":
            full = json.dumps(JOB_DOCUMENT_OK, ensure_ascii=False)
            step = max(1, len(full) // 6)
            for i in range(0, len(full), step):
                emit(full[i : i + step])
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode == "truncated":
            for part in ('{"dimensions":[', '{"key":"structure_completeness"'):
                emit(part)
                time.sleep(0.05)
            return  # 不发 [DONE]
        if mode == "stream_slow":
            full = json.dumps(DIAGNOSIS_OK, ensure_ascii=False)
            step = max(1, len(full) // max(1, server.chunk_count))
            parts = [full[i : i + step] for i in range(0, len(full), step)]
            for part in parts:
                emit(part)
                time.sleep(server.chunk_interval)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if mode == "stream_hang":
            index = 0
            while not server.hang_stop.is_set():
                emit(f'{{"partial":{index}}}')
                index += 1
                if server.hang_stop.wait(server.chunk_interval):
                    break
            return  # 不发 [DONE]，连接关闭即等价于流被截断
        # 未知模式按 ok 处理
        full = json.dumps(DIAGNOSIS_OK, ensure_ascii=False)
        emit(full)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class MockOpenAIServer:
    def __init__(self) -> None:
        self.mode = "ok"
        self.delay = 0.0
        self.chunk_interval = 0.3
        self.chunk_count = 12
        self.hang_stop = threading.Event()
        self.request_started = threading.Event()
        self.request_finished = threading.Event()
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.mode = self.mode  # type: ignore[attr-defined]
        self._server.delay = self.delay  # type: ignore[attr-defined]
        self._server.chunk_interval = self.chunk_interval  # type: ignore[attr-defined]
        self._server.chunk_count = self.chunk_count  # type: ignore[attr-defined]
        self._server.hang_stop = self.hang_stop  # type: ignore[attr-defined]
        self._server.request_started = self.request_started  # type: ignore[attr-defined]
        self._server.request_finished = self.request_finished  # type: ignore[attr-defined]
        self._server.requests = self.requests  # type: ignore[attr-defined]
        self._server.lock = self.lock  # type: ignore[attr-defined]
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    @property
    def request_count(self) -> int:
        with self.lock:
            return len(self.requests)

    def set_mode(self, mode: str, **kwargs: Any) -> None:
        with self.lock:
            self.mode = mode
            self._server.mode = mode  # type: ignore[attr-defined]
            for key, value in kwargs.items():
                setattr(self, key, value)
                setattr(self._server, key, value)

    def reset(self) -> None:
        with self.lock:
            self.requests.clear()
            self.request_started.clear()
            self.request_finished.clear()

    def wait_for_request(self, timeout: float = 5.0) -> bool:
        return self.request_started.wait(timeout)

    def wait_for_response(self, timeout: float = 5.0) -> bool:
        return self.request_finished.wait(timeout)

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)
