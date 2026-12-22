"""验收：ticket01 第6条 —— 可启动的应用与本地持久化；服务重启后已保存简历仍可查看。

方式：以 uvicorn 子进程（端口 8001，DATABASE_URL 与加密密钥继承自当前 pytest 运行
环境）创建简历 → 终止进程 → 重新启动 → 简历仍在且内容一致。可移植：不依赖本机路径。
"""

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
PORT = 8001
BASE_URL = f"http://127.0.0.1:{PORT}"


def _encryption_key() -> str:
    """子进程需要与本进程一致的密钥：优先继承环境变量，缺失时生成一次性密钥。"""
    key = os.environ.get("OFFRESUME_ENCRYPTION_KEY")
    if key:
        return key
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


RAW_RESUME = """## 教育经历

星河大学｜计算机科学与技术｜2018-2022

## 工作经历

星河科技｜工程师
- 负责服务开发与稳定性建设

## 技能清单

Python、FastAPI、MySQL
"""


def _port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _server_responding(port: int) -> bool:
    """Windows 的 SO_REUSEADDR 允许双绑定，bind 探测测不出活监听——用真实连接判定。"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _port_owner(port: int) -> str:
    """查询占用端口的进程身份，让「残留服务」报错时直接指认（来源此前未定位）。"""
    try:
        if sys.platform == "win32":
            out = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    f"(Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            pid = (out.stdout or "").strip().splitlines()
            pid = pid[-1].strip() if pid else ""
            if pid.isdigit():
                name = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", f"(Get-Process -Id {pid}).ProcessName"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                return f"pid={pid} process={(name.stdout or '').strip() or '?'}"
            return "pid 未检出"
        out = subprocess.run(
            ["sh", "-c", f"ss -ltnp 2>/dev/null | grep ':{port} ' || lsof -ti:{port} 2>/dev/null | head -1"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return (out.stdout or "").strip() or "占用者未检出"
    except Exception as error:  # noqa: BLE001 — 指认失败不应掩盖原始断言
        return f"查询失败: {error}"


def _spawn_uvicorn(log_path: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env["OFFRESUME_ENCRYPTION_KEY"] = _encryption_key()
    log_file = open(log_path, "ab")
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )


async def _wait_healthy(timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient(timeout=3.0) as http:
        while time.monotonic() < deadline:
            try:
                resp = await http.get(f"{BASE_URL}/api/health")
                if resp.status_code == 200 and resp.json().get("status") == "ok":
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.3)
    raise AssertionError(f"uvicorn 未在 {timeout}s 内就绪: {BASE_URL}/api/health")


async def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            await asyncio.to_thread(proc.wait, timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            await asyncio.to_thread(proc.wait, timeout=15)


@pytest.mark.asyncio
async def test_restart_keeps_saved_resume_visible(tmp_path):
    """失败时附带 uvicorn 日志尾部；开工前用连接探测拦截残留服务并指认其 PID。

    残留 uvicorn 的来源至今未定位（Windows SO_REUSEADDR 双绑定曾让它隐身）——
    若守卫触发，请把报错里的 pid/process 与产生该进程的操作对照记录。
    """
    assert _port_is_free(PORT), f"端口 {PORT} 已被占用，无法进行重启验收"
    log_path = tmp_path / "uvicorn-restart.log"
    try:
        await _run_restart_check(log_path)
    except BaseException as error:
        log_tail = (
            log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            if log_path.exists()
            else "(uvicorn 日志不存在)"
        )
        raise AssertionError(f"{error}\n--- uvicorn 日志尾部 ---\n{log_tail}") from error


async def _run_restart_check(log_path) -> None:
    if _server_responding(PORT):
        raise AssertionError(
            f"端口 {PORT} 在测试开始前已有服务在应答（Windows 双绑定会掩盖它）。占用者: {_port_owner(PORT)}。"
            "残留来源此前未定位——请结束该进程并记录其身份。"
        )
    # 本用例验收「无实例密码（V1 兼容）实例」的重启持久化；实例锁定生命周期
    # 由 test_instance_password_locking 覆盖。库中可能残留其他用例/轮次写入的
    # instance_lock 行与业务数据（含工单 02 的密文行——未初始化实例无密钥读不了），
    # 全表清掉，保证子进程以干净的未初始化实例启动。
    from conftest import TABLES

    from app.main import engine

    async with engine.begin() as conn:
        for table in TABLES:
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")
    proc = _spawn_uvicorn(log_path)
    try:
        await _wait_healthy()

        async with httpx.AsyncClient(timeout=10.0) as http:
            # 清空历史数据，保证从干净状态开始。
            # V1 普通删除不允许删除最后一份简历版本，清理改走「清空全部数据」
            resp = await http.get(f"{BASE_URL}/api/resume/current")
            assert resp.status_code == 200, resp.text
            if resp.json()["resume"] is not None:
                resp = await http.delete(f"{BASE_URL}/api/clear-all")
                assert resp.status_code == 200, resp.text

            # 创建简历并读取快照
            resp = await http.put(
                f"{BASE_URL}/api/resume/current",
                json={"raw_text": RAW_RESUME, "version_name": "重启验收简历"},
            )
            assert resp.status_code == 200, resp.text
            before = resp.json()["resume"]
            assert before["parseStatus"] == "parsed"
            assert before["rawText"] == RAW_RESUME

            resp = await http.get(f"{BASE_URL}/api/resume/current")
            assert resp.status_code == 200
            read_back = resp.json()["resume"]
            assert read_back["rawText"] == before["rawText"]
            assert read_back["rawRevision"] == before["rawRevision"]
            assert read_back["structureRevision"] == before["structureRevision"]
            assert read_back["sections"] == before["sections"]
    finally:
        await _stop(proc)

    # 服务已终止：进程必须真的退出（否则 Windows 双绑定会让后续检查打到僵尸服务）
    assert proc.poll() is not None, "uvicorn 子进程未退出，端口不会真正释放"
    assert _port_is_free(PORT), "进程终止后端口应释放"
    async with httpx.AsyncClient(timeout=2.0) as http:
        with pytest.raises(httpx.HTTPError):
            await http.get(f"{BASE_URL}/api/health")

    # 重新启动服务，校验持久化
    proc = _spawn_uvicorn(log_path)
    try:
        await _wait_healthy()
        async with httpx.AsyncClient(timeout=10.0) as http:
            resp = await http.get(f"{BASE_URL}/api/resume/current")
            assert resp.status_code == 200, resp.text
            after = resp.json()["resume"]
            assert after is not None, "重启后已保存简历仍应可查看"
            assert after["rawText"] == RAW_RESUME
            assert after["rawText"] == before["rawText"]
            assert after["rawRevision"] == before["rawRevision"]
            assert after["structureRevision"] == before["structureRevision"]
            assert after["parseStatus"] == "parsed"
            assert after["sections"] == before["sections"]

            # 结构化模块可逐项比对：教育/工作/技能三段与条目内容一致
            titles = [section["title"] for section in after["sections"] if section["entries"]]
            assert titles, "重启后结构化模块不应为空"
            work = next(s for s in after["sections"] if s["type"] == "work_experience")
            assert any("负责服务开发与稳定性建设" in entry for entry in work["entries"])
    finally:
        await _stop(proc)
