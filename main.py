from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field


from database import (
    device_exists,
    get_error_breakdown_by_category,
    get_incident_summary,
    init_db,
    insert_log,
    status_code_exists,
)
from seed_data import seed_database
from triage_agent import run_triage

load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_database(force_reset=False)
    yield


app = FastAPI(
    title="Edge-to-Cloud Telemetry Incident Triage Agent",
    description=(
        "REST API ingesting IoT edge telemetry into normalized SQLite tables, "
        "aggregating outages with SQL JOINs/GROUP BY, and triaging incidents with "
        "LLM diagnosis + deterministic Python guardrails."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


class TelemetryIngestRequest(BaseModel):
    device_id: str = Field(..., examples=["edge-vizag-01"])
    endpoint: str = Field(..., examples=["/v1/telemetry/push"])
    status_code: int = Field(..., ge=100, le=599, examples=[504])
    latency_ms: int = Field(..., ge=0, examples=[3650])
    payload_snippet: str = Field(..., min_length=1, max_length=2000)
    timestamp: str | None = Field(
        default=None,
        description="Optional ISO-8601 timestamp; defaults to current UTC time.",
    )
    is_resolved: int = Field(default=0, ge=0, le=1)

DASHBOARD_FILE = Path(__file__).resolve().parent / "dashboard.html"


@app.get("/", include_in_schema=False)
def serve_dashboard() -> FileResponse:
    """Serve the live Incident Operations Dashboard UI."""
    return FileResponse(DASHBOARD_FILE)
@app.get("/health", tags=["Operations"])
def health_check() -> Dict[str, str]:
    """Liveness/readiness endpoint for Docker and cloud orchestrators."""
    return {"status": "healthy", "service": "edge-telemetry-triage"}


@app.post("/ingest", status_code=201, tags=["Telemetry"])
def ingest_telemetry(payload: TelemetryIngestRequest) -> Dict[str, Any]:
    """Validate and persist an incoming IoT telemetry log into api_logs."""
    if not device_exists(payload.device_id):
        raise HTTPException(
            status_code=404,
            detail=f"Unknown device_id '{payload.device_id}'. Register the device first.",
        )
    if not status_code_exists(payload.status_code):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported status_code '{payload.status_code}' in error_codes catalog.",
        )

    ts = payload.timestamp or datetime.now(timezone.utc).isoformat()
    log_id = insert_log(
        device_id=payload.device_id,
        timestamp=ts,
        endpoint=payload.endpoint,
        status_code=payload.status_code,
        latency_ms=payload.latency_ms,
        payload_snippet=payload.payload_snippet,
        is_resolved=payload.is_resolved,
    )
    return {
        "message": "Telemetry log ingested successfully.",
        "log_id": log_id,
        "device_id": payload.device_id,
        "status_code": payload.status_code,
    }


@app.get("/incidents/summary", tags=["Incidents"])
def incidents_summary() -> Dict[str, Any]:
    """Return aggregated outage metrics using SQL LEFT JOIN / INNER JOIN + GROUP BY."""
    by_device: List[Dict[str, Any]] = get_incident_summary()
    by_category: List[Dict[str, Any]] = get_error_breakdown_by_category()
    return {
        "device_summary": by_device,
        "error_category_breakdown": by_category,
    }


@app.post("/triage/{device_id}", tags=["Triage"])
def triage_device(device_id: str) -> Dict[str, Any]:
    """Run SQL ground-truth lookup -> LLM diagnosis -> deterministic guardrails."""
    if not device_exists(device_id):
        raise HTTPException(
            status_code=404,
            detail=f"Unknown device_id '{device_id}'.",
        )
    return run_triage(device_id)