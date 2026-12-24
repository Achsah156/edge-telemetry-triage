from datetime import datetime, timedelta, timezone
from typing import Optional

from database import get_connection, init_db

DEVICES = [
    ("edge-vizag-01", "v1.4.2", "ap-south-1", "DEGRADED"),
    ("edge-hyd-02", "v1.4.2", "ap-south-1", "DEGRADED"),
    ("edge-blr-03", "v2.1.0", "ap-south-1", "DEGRADED"),
    ("edge-mum-04", "v2.1.0", "ap-south-1", "DEGRADED"),
    ("edge-del-05", "v2.1.1", "ap-south-2", "DEGRADED"),
    ("edge-chn-06", "v2.1.1", "ap-south-1", "ACTIVE"),
]

ERROR_CODES = [
    (200, "OK", "INFO", "Nominal telemetry ingestion; no action needed."),
    (401, "AUTH_EXPIRED", "HIGH", "Rotate device JWT/mTLS certificate and push firmware v2.1.1+ token-refresh patch."),
    (422, "MALFORMED_PAYLOAD", "MEDIUM", "Validate JSON schema at the edge gateway before HTTP transmission; inspect firmware serializer."),
    (429, "RATE_LIMITED", "HIGH", "Enable exponential backoff with jitter on the edge client and review per-tenant API burst quota."),
    (504, "GATEWAY_TIMEOUT", "CRITICAL", "Check upstream broker/DB latency, regional NAT health, and increase retry timeout thresholds."),
]


def seed_database(db_path: Optional[str] = None, force_reset: bool = False) -> int:
    """
    Populate 6 IoT edge devices, 5 status codes, and 66 telemetry logs
    with 4 injected failure patterns:
      1. Firmware v1.4.2 auth expiry bursts (401)
      2. High-frequency rate-limit spikes (429)
      3. Malformed JSON payloads (422)
      4. Gateway timeouts with latency_ms > 3000 (504)
    """
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        existing_logs = conn.execute("SELECT COUNT(*) FROM api_logs").fetchone()[0]
        if existing_logs > 0 and not force_reset:
            return existing_logs

        if force_reset:
            conn.execute("DELETE FROM api_logs;")
            conn.execute("DELETE FROM devices;")
            conn.execute("DELETE FROM error_codes;")

        conn.executemany(
            """
            INSERT OR REPLACE INTO devices (device_id, firmware_version, region, status)
            VALUES (?, ?, ?, ?)
            """,
            DEVICES,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO error_codes (code, category, default_severity, runbook_hint)
            VALUES (?, ?, ?, ?)
            """,
            ERROR_CODES,
        )

        base_time = datetime(2026, 12, 24, 8, 0, 0, tzinfo=timezone.utc)
        logs = []

        def ts(minutes_offset: int) -> str:
            return (base_time + timedelta(minutes=minutes_offset)).isoformat()

        # Pattern 1: Firmware v1.4.2 401 Auth Expiry burst (edge-vizag-01 & edge-hyd-02)
        for i in range(8):
            logs.append((
                "edge-vizag-01", ts(i * 2), "/v1/telemetry/push", 401, 140 + i * 7,
                '{"error":"jwt_expired","fw":"v1.4.2","token_age_sec":86900}', 0
            ))
        for i in range(6):
            logs.append((
                "edge-hyd-02", ts(5 + i * 2), "/v1/telemetry/push", 401, 130 + i * 6,
                '{"error":"invalid_signature","fw":"v1.4.2","kid":"key-2025-old"}', 0
            ))

        # Pattern 2: 429 Rate-Limit spike (edge-blr-03)
        for i in range(10):
            logs.append((
                "edge-blr-03", ts(10 + i), "/v1/telemetry/batch", 429, 95 + i * 5,
                f'{{"error":"quota_exceeded","req_per_min":{140 + i * 10},"retry_after":30}}', 0
            ))

        # Pattern 3: 422 Malformed JSON payloads (edge-mum-04)
        for i in range(8):
            logs.append((
                "edge-mum-04", ts(20 + i * 3), "/v1/telemetry/push", 422, 110 + i * 4,
                '{"temp_c":"NaN_sensor_err","humidity":null,"schema_err":"missing closing brace"}', 0
            ))

        # Pattern 4: 504 Gateway Timeouts with latency_ms > 3000 (edge-del-05)
        for i in range(8):
            logs.append((
                "edge-del-05", ts(30 + i * 4), "/v1/telemetry/stream", 504, 3400 + i * 280,
                '{"error":"upstream_timeout","region":"ap-south-2","broker":"mqtt-edge-02"}', 0
            ))

        # Secondary overlapping errors on edge-vizag-01 (one 504) for richer multi-code testing
        logs.append((
            "edge-vizag-01", ts(45), "/v1/telemetry/heartbeat", 504, 4120,
            '{"error":"upstream_timeout","endpoint":"heartbeat"}', 0
        ))
        logs.append((
            "edge-vizag-01", ts(46), "/v1/telemetry/heartbeat", 504, 3890,
            '{"error":"upstream_timeout","endpoint":"heartbeat"}', 0
        ))

        # Healthy 200 OK baseline logs across all 6 devices (24 logs total)
        for d_idx, (device_id, _, _, _) in enumerate(DEVICES):
            for j in range(4):
                logs.append((
                    device_id, ts(60 + d_idx * 5 + j), "/v1/telemetry/push", 200, 65 + (j * 12) + d_idx * 5,
                    '{"temp_c":27.4,"humidity":61,"battery_pct":92}', 1
                ))

        conn.executemany(
            """
            INSERT INTO api_logs (
                device_id, timestamp, endpoint, status_code,
                latency_ms, payload_snippet, is_resolved
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            logs,
        )
        conn.commit()
        return len(logs)
    finally:
        conn.close()


if __name__ == "__main__":
    count = seed_database(force_reset=True)
    print(f"Seeded {len(DEVICES)} devices, {len(ERROR_CODES)} error codes, and {count} telemetry logs.")