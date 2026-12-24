# Edge-to-Cloud Telemetry Incident Triage Agent


![CI](https://github.com/Achsah156/edge-telemetry-triage/actions/workflows/ci.yml/badge.svg)

A containerized FastAPI microservice and live operations console that ingests IoT edge telemetry logs into a 3NF SQLite database, aggregates fleet outages with explicit SQL `LEFT JOIN` / `GROUP BY` queries, drafts incident reports through a modular LLM adapter (running in deterministic `mock` mode in production), and cross-checks cited error codes against SQL ground truth before an engineer trusts the diagnosis.

- **Live Operations Dashboard:** https://edge-telemetry-triage.onrender.com
- **Interactive Swagger UI (OpenAPI 3.1):** https://edge-telemetry-triage.onrender.com/docs
- **Health Check:** https://edge-telemetry-triage.onrender.com/health
- **Note:** Hosted on Render's free tier; the first request after idling may take ~30–60 seconds to wake the container.

![Edge-to-Cloud Telemetry Incident Triage Console](docs/dashboard.png)

## Key Features

- **Operations Console (`/`):** Dark-mode HTML/CSS/JS dashboard served directly by FastAPI with live KPI cards (`6` devices, `42` seeded active errors, `1` healthy node, `5360 ms` peak latency), error category breakdown (`401`, `429`, `504`, `422`), one-click **Run Triage**, a live `POST /ingest` simulator with auto-refresh, and a one-click **Copy Report** button for formatted Markdown escalations.
- **3NF Relational Schema (SQLite):** Normalized into `devices`, `error_codes`, and `api_logs` with foreign-key enforcement and startup auto-seeding across 6 simulated devices (`edge-vizag-01` through `edge-chn-06`).
- **Explicit SQL Analytics:** Computes fleet health using `LEFT JOIN` + `GROUP BY` so healthy nodes with zero errors remain visible, separating nominal `200 OK` requests from unresolved errors (`>= 400`).
- **Deterministic Hallucination Guardrail (`verify_diagnosis`):** Compares the set of `cited_error_codes` returned by the diagnosis layer against SQL ground truth (`set(cited) - set(actual)` and `set(actual) - set(cited)`), validates required keys and non-empty text fields, and tags outputs as `VERIFIED` or `NEEDS_HUMAN_REVIEW`.
- **Automated Testing & CI:** Pytest suite (4 tests using isolated temporary databases, including a hallucination-detection test) executed on pushes to `main` via GitHub Actions (`CI - Test Edge Telemetry Triage Agent`).
- **Containerized Delivery:** Packaged on `python:3.12-slim` with `Dockerfile`, `docker-compose.yml` (named volume for local persistence), and `.dockerignore` (reduced local Docker build context from `71.17MB` to `54.08kB` and `COPY . .` from `28.7s` to `0.1s`).

## Project Structure

| File | Purpose |
| :--- | :--- |
| `main.py` | FastAPI app exposing `/`, `/health`, `/ingest`, `/incidents/summary`, `/triage/{device_id}`, and `/docs` |
| `database.py` | SQLite 3NF schema setup, log inserts, unknown-device checks, and `JOIN` / `GROUP BY` queries |
| `seed_data.py` | Seeds sample devices, HTTP error definitions/runbook hints, and initial telemetry logs |
| `llm_client.py` | Modular diagnosis client (`mock` default, plus pluggable OpenAI and Gemini `httpx` adapters) |
| `triage_agent.py` | Orchestrates `SQL -> LLM -> Guardrail -> Markdown` via `run_triage()` and `verify_diagnosis()` |
| `dashboard.html` | Zero-dependency dark-mode Operations Console served at `/` |
| `test_app.py` | Pytest suite covering core workflows and hallucination detection on isolated temp DBs |
| `Dockerfile`, `docker-compose.yml`, `.dockerignore` | Container build, local Compose orchestration (`telemetry_data` volume), and build-context hygiene |

## REST API Endpoints

| Method | Path | Purpose | Verified Responses |
| :--- | :--- | :--- | :--- |
| `GET` | `/` | Serves the Incident Operations Dashboard | `200 OK` |
| `GET` | `/health` | Container and Render health check | `200 OK` |
| `POST` | `/ingest` | Validates and stores a telemetry event in `api_logs` | `201 Created`, `422` (invalid field, e.g., negative `latency_ms`), `404` (unknown `device_id`) |
| `GET` | `/incidents/summary` | Returns fleet stats and error category breakdowns via `LEFT JOIN` / `GROUP BY` | `200 OK` |
| `POST` | `/triage/{device_id}` | Runs SQL lookup, diagnosis generation, guardrail check, and Markdown report | `200 OK`, `404` (unknown `device_id`) |
| `GET` | `/docs` | Auto-generated Swagger UI (OpenAPI 3.1) | `200 OK` |

### Quick Verification Commands

```bash
# Reject negative latency via Pydantic (422 Unprocessable Entity)
curl -X POST [https://edge-telemetry-triage.onrender.com/ingest](https://edge-telemetry-triage.onrender.com/ingest) \
  -H "Content-Type: application/json" \
  -d '{"device_id":"edge-vizag-01","endpoint":"/v1/telemetry/push","status_code":504,"latency_ms":-50,"payload_snippet":"string","timestamp":"string","is_resolved":0}'

# Reject unknown device cleanly (404 Not Found)
curl -X POST [https://edge-telemetry-triage.onrender.com/triage/unknown-device-99](https://edge-telemetry-triage.onrender.com/triage/unknown-device-99)
```

## AI Provider & Guardrail Mode

- **Deployed mode (`LLM_PROVIDER=mock`):** The live Render deployment and default Compose config run in deterministic offline `mock` mode, building grounded root-cause explanations, customer summaries, and runbook-backed fixes directly from SQL rows.
- **Pluggable live adapters:** `llm_client.py` includes `openai` (`gpt-4o-mini` default) and `gemini` (`gemini-2.0-flash` default) HTTP integrations using `httpx.post` (`timeout=20.0`). Live provider calls have **not** been tested against real API keys in this repo yet.
- **Fallback behavior:** Live provider exceptions currently fall back to `_mock_diagnosis()` so requests do not crash, keeping the API responsive.

## Environment Variables

Copy `.env.example` to `.env` for local overrides (`.env` is excluded by both `.gitignore` and `.dockerignore`).

| Variable | Default / Example | Purpose |
| :--- | :--- | :--- |
| `DB_PATH` | `/app/data/telemetry.db` | SQLite database file location |
| `LLM_PROVIDER` | `mock` | Diagnosis backend (`mock`, `openai`, or `gemini`) |
| `OPENAI_API_KEY` | `""` | Optional API key when `LLM_PROVIDER=openai` |
| `OPENAI_MODEL` | `gpt-4o-mini` | Optional OpenAI model override |
| `GEMINI_API_KEY` | `""` | Optional API key when `LLM_PROVIDER=gemini` |
| `GEMINI_MODEL` | `gemini-2.0-flash` | Optional Gemini model override |

## Running Locally

### Option 1: Docker Compose (Recommended)

```bash
docker compose up --build -d
docker compose ps
docker compose logs --tail=30
```

Open:
- Dashboard: http://localhost:8000
- Health Check: http://localhost:8000/health
- Swagger UI: http://localhost:8000/docs

Stop the container (keeps the local `telemetry_data` SQLite volume):

```bash
docker compose down
```

### Option 2: Python Virtual Environment & Tests

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest -v
uvicorn main:app --reload
```

## Database Persistence Behavior

- **Local Docker Compose:** Persists SQLite inside the named Docker volume `edge-telemetry-triage_telemetry_data` mounted to `/app/data/telemetry.db` across container restarts (`docker compose down -v` resets it).
- **Render free tier:** Uses an ephemeral container filesystem; newly ingested events persist while the container stays warm and reset to the seeded baseline on container restarts or redeploys.

## Known Limitations & Production Roadmap

Identified during self-review of `llm_client.py` and `triage_agent.py`:

- **Observability on LLM fallback:** Add structured warning logs when a live LLM call fails instead of silently falling back to `_mock_diagnosis()`.
- **API key hygiene for Gemini:** Move the Gemini API key from the URL query parameter (`?key=...`) into the `x-goog-api-key` request header.
- **Prompt truncation vs. guardrail scope:** `_build_prompt()` sends `logs[:25]` while `verify_diagnosis()` checks all unresolved logs; adding aggregate error-code counts to the prompt keeps both aligned past 25 logs.
- **Guardrail hardening:** Validate non-dict JSON responses, reject `bool`/`float` values in `cited_error_codes`, expand checks beyond structured code lists, and add dedicated Pytest tests for omitted error codes and live-provider fallback.
- **Scaling for enterprise traffic:** Replace SQLite with managed PostgreSQL + Alembic migrations, ingest high-volume device streams through a queue (Kafka/AWS SQS), and lock down endpoints with JWT/OAuth authentication, RBAC, and rate limiting.
