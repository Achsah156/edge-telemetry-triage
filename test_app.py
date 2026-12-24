import os
import pytest
from fastapi.testclient import TestClient

from main import app
from seed_data import seed_database
from triage_agent import run_triage


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Give every test a fresh, seeded SQLite database."""
    db_file = str(tmp_path / "test_telemetry.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    seed_database(db_path=db_file, force_reset=True)
    yield db_file


def test_health_and_ingest():
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"

    resp = client.post(
        "/ingest",
        json={
            "device_id": "edge-chn-06",
            "endpoint": "/v1/telemetry/push",
            "status_code": 504,
            "latency_ms": 3950,
            "payload_snippet": '{"error":"simulated_timeout"}',
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["device_id"] == "edge-chn-06"
    assert isinstance(data["log_id"], int)


def test_sql_incident_summary_aggregation():
    client = TestClient(app)
    resp = client.get("/incidents/summary")
    assert resp.status_code == 200
    body = resp.json()

    devices = {row["device_id"]: row for row in body["device_summary"]}
    assert len(devices) == 6
    # Healthy device is preserved because of LEFT JOIN
    assert devices["edge-chn-06"]["active_errors"] == 0
    assert devices["edge-vizag-01"]["active_errors"] >= 8
    assert devices["edge-del-05"]["max_latency_ms"] > 3000

    categories = {row["status_code"]: row for row in body["error_category_breakdown"]}
    assert {401, 422, 429, 504}.issubset(set(categories.keys()))


def test_verified_triage_endpoint():
    client = TestClient(app)
    resp = client.post("/triage/edge-vizag-01")
    assert resp.status_code == 200
    body = resp.json()

    assert body["verification_status"] == "VERIFIED"
    assert body["guardrail_flags"] == []
    assert 401 in body["sql_ground_truth_codes"]
    assert 504 in body["sql_ground_truth_codes"]
    assert "Incident Escalation Report" in body["markdown_report"]


def test_guardrail_catches_llm_hallucination(isolated_db):
    def hallucinating_llm(device_id, logs):
        return {
            "suspected_root_cause": "Fake database crash caused HTTP 500.",
            "cited_error_codes": [500, 503],  # Neither exists in edge-blr-03 logs (only 429)
            "customer_summary": "A server error occurred.",
            "recommended_fix": "Restart the cluster.",
        }

    result = run_triage("edge-blr-03", db_path=isolated_db, llm_fn=hallucinating_llm)
    assert result["verification_status"] == "NEEDS_HUMAN_REVIEW"
    assert any("Hallucinated error code(s)" in flag for flag in result["guardrail_flags"])
    assert any("Omitted actual error code(s)" in flag for flag in result["guardrail_flags"])