import pytest
from fastapi.testclient import TestClient

from app import main
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolate_results(monkeypatch, tmp_path):
    results_dir = tmp_path / "run_outputs"
    results_dir.mkdir()
    monkeypatch.setattr(main, "RESULTS_DIR", results_dir)
    monkeypatch.setattr(main, "RESULTS", {})
    yield results_dir


def test_get_result_returns_csv_with_attachment(isolate_results):
    rid = "abc123"
    path = isolate_results / f"{rid}.csv"
    path.write_text("a,b\n1,2\n")
    main.RESULTS[rid] = path

    r = client.get(f"/api/results/{rid}")

    assert r.status_code == 200
    assert r.text == "a,b\n1,2\n"
    assert r.headers["content-type"].startswith("text/csv")
    cd = r.headers["content-disposition"]
    assert "attachment" in cd
    assert f"{rid}.csv" in cd


def test_get_result_returns_txt_with_attachment(isolate_results):
    rid = "deadbeef"
    path = isolate_results / f"{rid}.txt"
    path.write_text("hello world")
    main.RESULTS[rid] = path

    r = client.get(f"/api/results/{rid}")

    assert r.status_code == 200
    assert r.text == "hello world"
    assert r.headers["content-type"].startswith("text/plain")
    cd = r.headers["content-disposition"]
    assert "attachment" in cd
    assert f"{rid}.txt" in cd


def test_get_result_unknown_id_returns_404():
    r = client.get("/api/results/does-not-exist")
    assert r.status_code == 404
    assert r.json() == {"status": "error", "error": "not found"}
