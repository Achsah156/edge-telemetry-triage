# Edge-to-Cloud Telemetry Incident Triage Agent

![CI](https://github.com/Achsah156/edge-telemetry-triage/actions/workflows/ci.yml/badge.svg)


A FastAPI + SQLite + Docker microservice that ingests IoT edge telemetry, runs relational SQL outage aggregations, generates structured incident diagnoses via an LLM (OpenAI / Gemini / offline deterministic fallback), and validates every AI claim with **deterministic Python guardrails**.

## Architecture

```text
+------------------+     POST /ingest      +--------------------+
| IoT Edge Devices | --------------------> |  FastAPI Gateway   |
| (6 fleet nodes)  |                       |  (Pydantic + REST) |
+------------------+                       +---------+----------+
                                                     |
                                                     v
                                           +---------+----------+
                                           |   SQLite (3NF)     |
                                           | devices            |
                                           | error_codes        |
                                           | api_logs           |
                                           +---------+----------+
                                                     |
                    INNER JOIN / LEFT JOIN / GROUP BY|
                                                     v
+------------------+     POST /triage/{id} +---------+----------+
| Support Engineer | <-------------------- |   triage_agent.py  |
| JSON + Markdown  |   VERIFIED / REVIEW   | 1. llm_client.py   |
+------------------+                       | 2. verify_diagnosis|
                                           +--------------------+
