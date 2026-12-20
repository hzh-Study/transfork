"""US65：任务超时由部署环境配置（OFFRESUME_TASK_TIMEOUT_SECONDS）。"""

from app.main import sse_poll_iterations, task_timeout_seconds


def test_default_timeout_is_120_seconds(monkeypatch):
    monkeypatch.delenv("OFFRESUME_TASK_TIMEOUT_SECONDS", raising=False)
    assert task_timeout_seconds() == 120.0
    # SSE 轮询窗口与超时对齐：每拍 0.25s
    assert sse_poll_iterations() == 480


def test_env_override_scales_timeout_and_sse_window(monkeypatch):
    monkeypatch.setenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "45")
    assert task_timeout_seconds() == 45.0
    assert sse_poll_iterations() == 180


def test_invalid_or_nonpositive_value_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "not-a-number")
    assert task_timeout_seconds() == 120.0
    monkeypatch.setenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "-5")
    assert task_timeout_seconds() == 120.0
    monkeypatch.setenv("OFFRESUME_TASK_TIMEOUT_SECONDS", "0")
    assert task_timeout_seconds() == 120.0
