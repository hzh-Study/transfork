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

if not os.environ.get("OFFRESUME_ENCRYPTION_KEY"):
    from cryptography.fernet import Fernet

    os.environ["OFFRESUME_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

TABLES = (
    "generation_tasks",
    "optimization_records",
    "diagnosis_records",
    "matching_records",
    "ats_records",
    "model_configs",
    "current_resume",
    "resume_versions",
    "job_targets",
    "resume_edit_history",
    "resume_source_files",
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
