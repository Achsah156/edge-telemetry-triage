import json
import os
from collections import Counter
from typing import Any, Dict, List

import httpx


def _build_prompt(device_id: str, logs: List[Dict[str, Any]]) -> str:
    compact_logs = [
        {
            "timestamp": log["timestamp"],
            "endpoint": log["endpoint"],
            "status_code": log["status_code"],
            "category": log["error_category"],
            "latency_ms": log["latency_ms"],
            "firmware_version": log["firmware_version"],
            "payload_snippet": log["payload_snippet"],
            "runbook_hint": log["runbook_hint"],
        }
        for log in logs[:25]
    ]
    return (
        "You are a senior Cloud Technical Support Engineer triaging IoT edge telemetry failures.\n"
        f"Analyze the following unresolved error logs for device '{device_id}'.\n"
        "Respond ONLY with valid JSON containing these exact keys:\n"
        "- suspected_root_cause (string)\n"
        "- cited_error_codes (array of integers seen ONLY in the logs)\n"
        "- customer_summary (string, concise, non-jargon update for the customer)\n"
        "- recommended_fix (string, concrete actionable steps)\n\n"
        f"LOGS:\n{json.dumps(compact_logs, indent=2)}"
    )


def _mock_diagnosis(device_id: str, logs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Deterministic offline fallback producing grounded structured JSON."""
    if not logs:
        return {
            "suspected_root_cause": "No unresolved error logs found for this device.",
            "cited_error_codes": [],
            "customer_summary": f"Device {device_id} is currently reporting nominal telemetry.",
            "recommended_fix": "No remediation required. Continue standard monitoring.",
        }

    counts = Counter(log["status_code"] for log in logs)
    cited_codes = sorted(counts.keys())
    primary_code, primary_count = counts.most_common(1)[0]
    fw = logs[0]["firmware_version"]
    region = logs[0]["region"]
    max_latency = max(log["latency_ms"] for log in logs)
    hints = {log["status_code"]: log["runbook_hint"] for log in logs}

    cause_map = {
        401: (
            f"Expired authentication tokens/certificates on firmware {fw} triggered "
            f"{primary_count} HTTP 401 failures in {region}."
        ),
        429: (
            f"Aggressive polling/batching triggered {primary_count} HTTP 429 rate-limit "
            f"responses in {region}."
        ),
        422: (
            f"Malformed JSON telemetry payloads (invalid sensor serialization) caused "
            f"{primary_count} HTTP 422 rejections."
        ),
        504: (
            f"Upstream gateway timeouts caused {primary_count} HTTP 504 errors "
            f"(peak latency {max_latency} ms in {region})."
        ),
    }

    primary_cause = cause_map.get(
        primary_code,
        f"Repeated HTTP {primary_code} errors ({primary_count} events) detected on {device_id}.",
    )
    if len(cited_codes) > 1:
        secondary = [c for c in cited_codes if c != primary_code]
        primary_cause += f" Secondary error code(s) also observed: {secondary}."

    recommended_steps = " ".join(f"[{c}] {hints[c]}" for c in cited_codes)

    return {
        "suspected_root_cause": primary_cause,
        "cited_error_codes": cited_codes,
        "customer_summary": (
            f"We detected {len(logs)} active telemetry error(s) on device {device_id} "
            f"(firmware {fw}, region {region}), primarily HTTP {primary_code}. "
            f"Our team has identified the likely cause and prepared a remediation plan."
        ),
        "recommended_fix": recommended_steps,
    }


def _call_openai(prompt: str) -> Dict[str, Any]:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("OPENAI_API_KEY is not set.")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "Return strictly valid JSON only."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
    }
    resp = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json=payload,
        timeout=20.0,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    return json.loads(content)


def _call_gemini(prompt: str) -> Dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set.")
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    resp = httpx.post(url, json=payload, timeout=20.0)
    resp.raise_for_status()
    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def generate_diagnosis(device_id: str, logs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Generate a structured incident diagnosis using OpenAI, Gemini,
    or the smart deterministic offline mock fallback.
    """
    provider = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    if provider == "openai":
        try:
            return _call_openai(_build_prompt(device_id, logs))
        except Exception:
            return _mock_diagnosis(device_id, logs)
    if provider == "gemini":
        try:
            return _call_gemini(_build_prompt(device_id, logs))
        except Exception:
            return _mock_diagnosis(device_id, logs)
    return _mock_diagnosis(device_id, logs)