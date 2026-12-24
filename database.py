import os
import sqlite3
from typing import Any, Dict, List, Optional

DEFAULT_DB_PATH = os.getenv("DB_PATH", "telemetry.db")


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Create a SQLite connection with foreign keys enabled and dict-like rows."""
    path = db_path or os.getenv("DB_PATH", DEFAULT_DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    """Create the 3 normalized tables if they do not exist."""
    conn = get_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                firmware_version TEXT NOT NULL,
                region TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'DEGRADED', 'OFFLINE'))
            );

            CREATE TABLE IF NOT EXISTS error_codes (
                code INTEGER PRIMARY KEY,
                category TEXT NOT NULL,
                default_severity TEXT NOT NULL CHECK (default_severity IN ('INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
                runbook_hint TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS api_logs (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
                payload_snippet TEXT NOT NULL,
                is_resolved INTEGER NOT NULL DEFAULT 0 CHECK (is_resolved IN (0, 1)),
                FOREIGN KEY (device_id) REFERENCES devices(device_id) ON DELETE CASCADE,
                FOREIGN KEY (status_code) REFERENCES error_codes(code)
            );

            CREATE INDEX IF NOT EXISTS idx_api_logs_device_status
                ON api_logs(device_id, status_code);
            CREATE INDEX IF NOT EXISTS idx_api_logs_timestamp
                ON api_logs(timestamp);
            """
        )
        conn.commit()
    finally:
        conn.close()


def device_exists(device_id: str, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def status_code_exists(code: int, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM error_codes WHERE code = ?",
            (code,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def insert_log(
    device_id: str,
    timestamp: str,
    endpoint: str,
    status_code: int,
    latency_ms: int,
    payload_snippet: str,
    is_resolved: int = 0,
    db_path: Optional[str] = None,
) -> int:
    """Insert a single telemetry log entry and return its generated log_id."""
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            """
            INSERT INTO api_logs (
                device_id, timestamp, endpoint, status_code,
                latency_ms, payload_snippet, is_resolved
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                device_id,
                timestamp,
                endpoint,
                status_code,
                latency_ms,
                payload_snippet,
                is_resolved,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def get_device_failed_logs(
    device_id: str,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Multi-table INNER JOIN fetching all unresolved error logs (>= 400) for a device,
    enriched with device metadata and error code runbook hints.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                l.log_id,
                l.device_id,
                d.firmware_version,
                d.region,
                d.status AS device_status,
                l.timestamp,
                l.endpoint,
                l.status_code,
                e.category AS error_category,
                e.default_severity,
                e.runbook_hint,
                l.latency_ms,
                l.payload_snippet,
                l.is_resolved
            FROM api_logs l
            INNER JOIN devices d ON l.device_id = d.device_id
            INNER JOIN error_codes e ON l.status_code = e.code
            WHERE l.device_id = ?
              AND l.status_code >= 400
              AND l.is_resolved = 0
            ORDER BY l.timestamp DESC
            """,
            (device_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_incident_summary(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    LEFT JOIN + GROUP BY query aggregating total requests, failed requests,
    average latency, and max latency per device (including healthy devices with 0 errors).
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                d.device_id,
                d.firmware_version,
                d.region,
                d.status AS device_status,
                COUNT(l.log_id) AS total_requests,
                SUM(CASE WHEN l.status_code >= 400 AND l.is_resolved = 0 THEN 1 ELSE 0 END) AS active_errors,
                ROUND(COALESCE(AVG(l.latency_ms), 0), 2) AS avg_latency_ms,
                COALESCE(MAX(l.latency_ms), 0) AS max_latency_ms
            FROM devices d
            LEFT JOIN api_logs l ON d.device_id = l.device_id
            GROUP BY d.device_id, d.firmware_version, d.region, d.status
            ORDER BY active_errors DESC, max_latency_ms DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_error_breakdown_by_category(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    INNER JOIN + GROUP BY query showing unresolved incident volume by error category and severity.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                e.code AS status_code,
                e.category,
                e.default_severity,
                COUNT(l.log_id) AS error_count,
                COUNT(DISTINCT l.device_id) AS affected_devices,
                ROUND(AVG(l.latency_ms), 2) AS avg_latency_ms
            FROM api_logs l
            INNER JOIN error_codes e ON l.status_code = e.code
            WHERE l.status_code >= 400
              AND l.is_resolved = 0
            GROUP BY e.code, e.category, e.default_severity
            ORDER BY error_count DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()