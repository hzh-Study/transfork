"""日志脱敏（V2 工单 02 验收 6）。

规格 US181/182：应用日志与错误提示不得包含简历、档案、身份资料、模型输入
输出、API Key 或完整敏感请求 URL；只保留任务类型、状态、时间与脱敏错误类别。

结构上应用从不把业务正文写进日志；本模块是防线兜底：在 LogRecord 工厂处
对所有日志器（含 uvicorn、httpx、retention）统一抹除——
- 应用字段密文（ENC1$…）与 Fernet 形态串（gAAAAA…）；
- 形似 API Key 的凭证串（sk-… / Bearer …）；
- URL 的查询串（http(s) 地址保留主机路径，? 之后一律替换）。
"""

from __future__ import annotations

import logging
import re

_CIPHER_RE = re.compile(r"ENC1\$[A-Za-z0-9_\-=/+]+")
_FERNET_RE = re.compile(r"gAAAAA[A-Za-z0-9_\-=/+]+")
_API_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE)
_URL_QUERY_RE = re.compile(r"(https?://[^\s\"'<>]+?)\?[^\s\"'<>]*")

_installed = False
_original_factory: logging.LogRecordFactory | None = None


def scrub_text(text: str) -> str:
    """对单条文本执行全部脱敏规则（幂等，可单独做契约测试）。"""
    text = _CIPHER_RE.sub("ENC1$<redacted>", text)
    text = _FERNET_RE.sub("<redacted>", text)
    text = _API_KEY_RE.sub("<redacted-key>", text)
    text = _BEARER_RE.sub(r"\1<redacted-key>", text)
    text = _URL_QUERY_RE.sub(r"\1?<redacted>", text)
    return text


def install() -> None:
    """把脱敏挂到 LogRecord 工厂上；进程内只安装一次。

    工厂在每条记录创建时生效，无论日志器层级/处理器归属（含 pytest caplog），
    因此测试与生产走同一条脱敏路径。
    """
    global _installed, _original_factory
    if _installed:
        return
    _installed = True
    _original_factory = logging.getLogRecordFactory()

    def _factory(*args: object, **kwargs: object) -> logging.LogRecord:
        record = _original_factory(*args, **kwargs)  # type: ignore[misc]
        try:
            if isinstance(record.msg, str):
                record.msg = scrub_text(record.msg)
            if isinstance(record.args, dict):
                record.args = {
                    key: scrub_text(value) if isinstance(value, str) else value for key, value in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(scrub_text(arg) if isinstance(arg, str) else arg for arg in record.args)
        except Exception:  # noqa: BLE001 - 脱敏失败绝不能打断日志本身
            pass
        return record

    logging.setLogRecordFactory(_factory)
