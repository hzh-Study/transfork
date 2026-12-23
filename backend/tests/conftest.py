"""Pytest shared fixtures: isolated MySQL test database + FastAPI ASGI client.

DATABASE_URL and OFFRESUME_ENCRYPTION_KEY are injected before app.main is
imported. Parallel suites point DATABASE_URL at separate databases
(offresume_test_a / offresume_test_b) so they never collide.
"""

import os

os.environ.setdefault(
    "DATABASE_URL",
    "mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume_test_a?charset=utf8mb4",
)


def pytest_sessionstart(session):
    """MySQL 掉线/库缺失时快败，给可操作指引——否则 264 个用例各报一遍连接错。"""
    import pymysql
    import pytest
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import SQLAlchemyError

    url = make_url(os.environ["DATABASE_URL"])
    if url.get_backend_name() != "mysql":  # 非 mysql 后端（如 sqlite 覆盖）不探活
        return
    try:
        conn = pymysql.connect(
            host=url.host or "127.0.0.1",
            port=url.port or 3306,
            user=url.username,
            password=url.password,
            database=url.database,
            connect_timeout=3,
        )
        conn.close()
    except (pymysql.err.MySQLError, OSError, SQLAlchemyError) as e:
        pytest.exit(
            f"MySQL 不可达或库缺失（{url.host}:{url.port}/{url.database}）：{e!r}\n"
            "启动便携 MySQL 见 README「无 Docker 的便携验收环境」第 1 步；"
            "库与用户初始化见同节第 2 步。",
            returncode=1,
        )


if not os.environ.get("OFFRESUME_ENCRYPTION_KEY"):
    from cryptography.fernet import Fernet

    os.environ["OFFRESUME_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

TABLES = (
    "instance_lock",
    "custom_templates",
    "generation_tasks",
    "optimization_records",
    "diagnosis_records",
    "matching_records",
    "ats_records",
    "risk_records",
    "model_configs",
    "current_resume",
    "resume_versions",
    "job_targets",
    "resume_edit_history",
    "resume_source_files",
    "career_entries",
    "career_entry_history",
    "career_entry_sources",
    "career_entry_references",
    "career_extract_candidates",
    "identity_fields",
    "interview_records",
    "interview_questions",
    "interview_question_versions",
    "interview_edit_history",
    "job_documents",
    "job_document_history",
)


@pytest_asyncio.fixture
async def client():
    """Fresh-schema FastAPI client: drops all tables, runs lifespan, yields client."""
    from app.main import app, engine

    async with engine.begin() as conn:
        for table in TABLES:
            await conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


@pytest_asyncio.fixture(autouse=True)
async def _dispose_engine_after_each_test():
    """每测试清空 engine 连接池：池永远从空开始，杜绝跨事件循环连接泄漏。

    lifespan 启动失败的用例不会走关闭路径，池里会残留本测试 loop 的连接；
    下一用例（新 loop）取到即报 Future attached to a different loop——CI 时序
    下必现（见 test_resume_version_migration 的触发器用例）。本夹具与 client
    同为 function 级且先于它实例化，LIFO 保证在 lifespan 关闭之后执行；
    dispose 落在创建连接的同一 loop 内，安全。
    """
    yield
    from app.main import engine

    await engine.dispose()
