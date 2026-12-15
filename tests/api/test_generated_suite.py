"""End-to-end API contract, negative, and security tests executed against the demo server."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Iterator

import httpx
import pytest

from demo_api.server import start_demo_server
from src.ai_generator import create_generator, export_pytest_file, save_test_plan
from src.contract_validator import validate_response_against_spec
from src.openapi_parser import parse_endpoints
from src.runner import execute_test_plan, render_markdown_report

SPEC_PATH = Path(__file__).resolve().parents[2] / "specs" / "orders_openapi.yaml"
ENDPOINTS = parse_endpoints(SPEC_PATH)
GENERATED_CASES = create_generator().generate(ENDPOINTS)


@pytest.fixture(scope="session")
def api_base_url() -> Iterator[str]:
    server, _store = start_demo_server("127.0.0.1", 0, drift_mode=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()


def _find_endpoint(method: str, request_path: str):
    for ep in ENDPOINTS:
        if ep.method != method:
            continue
        ep_parts = ep.path.strip("/").split("/")
        req_parts = request_path.strip("/").split("/")
        if len(ep_parts) == len(req_parts) and all(
            e == r or (e.startswith("{") and e.endswith("}")) for e, r in zip(ep_parts, req_parts)
        ):
            return ep
    return None


@pytest.mark.parametrize("case", GENERATED_CASES, ids=[f"{c.id} {c.name}" for c in GENERATED_CASES])
def test_generated_api_case(api_base_url: str, case) -> None:
    response = httpx.request(
        method=case.method,
        url=f"{api_base_url}{case.path}",
        headers=case.headers,
        json=case.body,
        timeout=10.0,
    )
    assert response.status_code in case.expected_statuses, (
        f"{case.id} ({case.category}) expected {case.expected_statuses}, "
        f"got {response.status_code}: {response.text}"
    )

    endpoint = _find_endpoint(case.method, case.path)
    assert endpoint is not None
    contract = validate_response_against_spec(endpoint, response.status_code, response.json())
    assert contract.valid, f"Schema drift on {case.id}: {contract.errors}"


def test_generates_artifacts_and_catches_contract_drift(api_base_url: str) -> None:
    root = Path(__file__).resolve().parents[2]
    save_test_plan(GENERATED_CASES, root / "generated" / "test_plan.json")
    export_pytest_file(GENERATED_CASES, root / "generated" / "test_generated_api.py")

    clean_records = execute_test_plan(GENERATED_CASES, ENDPOINTS, base_url=api_base_url)
    report_path = render_markdown_report(clean_records, root / "reports" / "api-test-report.md")
    assert report_path.exists()
    assert all(r.passed for r in clean_records)

    # Now enable simulated API drift mode and verify the runner catches all injected defects
    drift_records = execute_test_plan(
        GENERATED_CASES,
        ENDPOINTS,
        base_url=api_base_url,
        extra_headers={"X-Demo-Mode": "drift"},
    )
    failures = [r for r in drift_records if not r.passed]
    assert len(failures) >= 3
    assert any(not r.schema_valid for r in failures)
