"""Smoke tests proving the pytest infrastructure itself works."""


async def test_health(client):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


async def test_resume_empty_by_default(client):
    resp = await client.get("/api/resume/current")
    assert resp.status_code == 200
    assert resp.json()["resume"] is None
