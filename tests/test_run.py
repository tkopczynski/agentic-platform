from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_run_echoes_instructions():
    r = client.post("/api/run", json={"instructions": "do the thing"})
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "received": "do the thing"}


def test_run_accepts_empty_string():
    r = client.post("/api/run", json={"instructions": ""})
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "received": ""}


def test_run_rejects_missing_instructions():
    r = client.post("/api/run", json={})
    assert r.status_code == 422


def test_run_rejects_wrong_type():
    r = client.post("/api/run", json={"instructions": 123})
    assert r.status_code == 422
