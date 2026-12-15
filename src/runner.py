"""Executes generated API test cases, validates OpenAPI contracts, and renders Markdown reports."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx

from src.contract_validator import validate_response_against_spec
from src.models import EndpointSpec, ExecutionRecord, GeneratedTestCase


def _find_endpoint(endpoints: list[EndpointSpec], method: str, request_path: str) -> EndpointSpec | None:
    for ep in endpoints:
        if ep.method != method:
            continue
        if ep.path == request_path:
            return ep
        # Match parameterized path like /api/v1/orders/{order_id}
        ep_parts = ep.path.strip("/").split("/")
        req_parts = request_path.strip("/").split("/")
        if len(ep_parts) == len(req_parts) and all(
            e == r or (e.startswith("{") and e.endswith("}")) for e, r in zip(ep_parts, req_parts)
        ):
            return ep
    return None


def execute_test_plan(
    cases: list[GeneratedTestCase],
    endpoints: list[EndpointSpec],
    base_url: str,
    extra_headers: dict[str, str] | None = None,
) -> list[ExecutionRecord]:
    records: list[ExecutionRecord] = []

    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        for case in cases:
            headers = dict(case.headers)
            if extra_headers:
                headers.update(extra_headers)

            resp = client.request(
                method=case.method,
                url=case.path,
                headers=headers,
                json=case.body,
            )

            errors: list[str] = []
            if resp.status_code not in case.expected_statuses:
                errors.append(
                    f"Expected status in {case.expected_statuses}, got {resp.status_code}: {resp.text[:200]}"
                )

            schema_valid = True
            if case.validate_response_schema:
                endpoint = _find_endpoint(endpoints, case.method, case.path)
                if endpoint is not None:
                    try:
                        payload = resp.json()
                    except Exception:
                        payload = None
                    if payload is not None:
                        contract = validate_response_against_spec(endpoint, resp.status_code, payload)
                        if not contract.valid:
                            schema_valid = False
                            errors.extend([f"Schema drift -> {err}" for err in contract.errors])

            records.append(
                ExecutionRecord(
                    test_id=case.id,
                    name=case.name,
                    category=case.category,
                    method=case.method,
                    path=case.path,
                    expected_statuses=case.expected_statuses,
                    actual_status=resp.status_code,
                    passed=len(errors) == 0,
                    schema_valid=schema_valid,
                    errors=errors,
                )
            )

    return records


def render_markdown_report(records: list[ExecutionRecord], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    passed_count = sum(1 for r in records if r.passed)
    failed_count = len(records) - passed_count
    drift_count = sum(1 for r in records if not r.schema_valid)

    lines = [
        "# AI API Test & Contract Report",
        "",
        f"Generated at: {datetime.now(timezone.utc).isoformat()}",
        f"- Total tests: **{len(records)}**",
        f"- Passed: **{passed_count}**",
        f"- Failed: **{failed_count}**",
        f"- Contract schema drifts detected: **{drift_count}**",
        "",
        "## Execution Summary",
        "",
        "| ID | Category | Method & Path | Expected | Actual | Schema Valid | Result |",
        "|---|---|---|---|---:|---|---|",
    ]

    for r in records:
        status_label = "PASS" if r.passed else "FAIL"
        lines.append(
            f"| {r.test_id} | `{r.category}` | `{r.method} {r.path}` | {r.expected_statuses} | {r.actual_status} | "
            f"{'Yes' if r.schema_valid else 'No'} | {status_label} |"
        )

    failures = [r for r in records if not r.passed]
    if failures:
        lines.extend(["", "## Failures & Contract Drift Details", ""])
        for f in failures:
            lines.append(f"### {f.test_id}: {f.name}")
            for err in f.errors:
                lines.append(f"- {err}")
            lines.append("")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
