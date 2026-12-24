from typing import Any, Callable, Dict, List, Optional, Tuple

from database import get_device_failed_logs
from llm_client import generate_diagnosis

REQUIRED_KEYS = {
    "suspected_root_cause",
    "cited_error_codes",
    "customer_summary",
    "recommended_fix",
}


def verify_diagnosis(
    diagnosis: Dict[str, Any],
    ground_truth_logs: List[Dict[str, Any]],
) -> Tuple[str, List[str]]:
    """
    Deterministic guardrail cross-checking LLM output against SQL ground truth.
    Returns (verification_status, guardrail_flags).
    """
    flags: List[str] = []

    missing_keys = REQUIRED_KEYS - set(diagnosis.keys())
    if missing_keys:
        flags.append(f"Missing required diagnosis keys: {sorted(missing_keys)}")

    actual_codes = sorted({int(log["status_code"]) for log in ground_truth_logs})
    cited_raw = diagnosis.get("cited_error_codes", [])
    if not isinstance(cited_raw, list):
        flags.append("cited_error_codes must be a list of integers.")
        cited_codes: List[int] = []
    else:
        try:
            cited_codes = sorted({int(c) for c in cited_raw})
        except (TypeError, ValueError):
            flags.append("cited_error_codes contains non-integer values.")
            cited_codes = []

    # Hallucination check: did the LLM cite an error code that is NOT in SQL?
    hallucinated_codes = sorted(set(cited_codes) - set(actual_codes))
    if hallucinated_codes:
        flags.append(
            f"Hallucinated error code(s) not present in SQL ground truth: {hallucinated_codes}"
        )

    # Completeness check: did the LLM miss any actual error codes?
    missed_codes = sorted(set(actual_codes) - set(cited_codes))
    if missed_codes:
        flags.append(
            f"Omitted actual error code(s) present in SQL ground truth: {missed_codes}"
        )

    # Empty text safety check
    for text_key in ("suspected_root_cause", "customer_summary", "recommended_fix"):
        val = diagnosis.get(text_key, "")
        if not isinstance(val, str) or not val.strip():
            flags.append(f"Field '{text_key}' is empty or not a valid string.")

    status = "VERIFIED" if not flags else "NEEDS_HUMAN_REVIEW"
    return status, flags


def build_markdown_report(
    device_id: str,
    logs: List[Dict[str, Any]],
    diagnosis: Dict[str, Any],
    verification_status: str,
    guardrail_flags: List[str],
) -> str:
    fw = logs[0]["firmware_version"] if logs else "unknown"
    region = logs[0]["region"] if logs else "unknown"
    actual_codes = sorted({log["status_code"] for log in logs})
    flags_md = (
        "\n".join(f"- ⚠️ {flag}" for flag in guardrail_flags)
        if guardrail_flags
        else "- None (All LLM claims match SQL ground truth.)"
    )
    return (
        f"## Incident Escalation Report — `{device_id}`\n\n"
        f"- **Verification Status:** `{verification_status}`\n"
        f"- **Firmware / Region:** `{fw}` / `{region}`\n"
        f"- **Active Error Logs:** {len(logs)}\n"
        f"- **SQL Ground Truth Codes:** `{actual_codes}`\n\n"
        f"### Suspected Root Cause\n{diagnosis.get('suspected_root_cause', 'N/A')}\n\n"
        f"### Customer Summary\n{diagnosis.get('customer_summary', 'N/A')}\n\n"
        f"### Recommended Fix\n{diagnosis.get('recommended_fix', 'N/A')}\n\n"
        f"### Guardrail Verification Notes\n{flags_md}\n"
    )


def run_triage(
    device_id: str,
    db_path: Optional[str] = None,
    llm_fn: Callable[[str, List[Dict[str, Any]]], Dict[str, Any]] = generate_diagnosis,
) -> Dict[str, Any]:
    """Execute the full SQL -> LLM -> Guardrail pipeline for a device."""
    logs = get_device_failed_logs(device_id, db_path=db_path)
    diagnosis = llm_fn(device_id, logs)
    verification_status, guardrail_flags = verify_diagnosis(diagnosis, logs)
    markdown_report = build_markdown_report(
        device_id, logs, diagnosis, verification_status, guardrail_flags
    )

    return {
        "device_id": device_id,
        "active_error_count": len(logs),
        "sql_ground_truth_codes": sorted({int(log["status_code"]) for log in logs}),
        "verification_status": verification_status,
        "guardrail_flags": guardrail_flags,
        "diagnosis": diagnosis,
        "markdown_report": markdown_report,
    }