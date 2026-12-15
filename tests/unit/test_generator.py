"""Unit tests for OpenAPI parsing, AI test generation, contract validation, and code export."""

from __future__ import annotations

from pathlib import Path

from src.ai_generator import DeterministicAIGenerator, export_pytest_file
from src.contract_validator import validate_response_against_spec
from src.openapi_parser import parse_endpoints

SPEC_PATH = Path(__file__).resolve().parents[2] / "specs" / "orders_openapi.yaml"


def test_openapi_parser_resolves_refs_and_security() -> None:
    endpoints = parse_endpoints(SPEC_PATH)
    by_op = {ep.operation_id: ep for ep in endpoints}

    assert set(by_op.keys()) == {"getHealth", "createOrder", "getOrder", "cancelOrder"}

    create_ep = by_op["createOrder"]
    assert create_ep.requires_auth is True
    assert create_ep.auth_header_name == "X-API-Key"
    assert create_ep.request_schema is not None
    assert "customer_email" in create_ep.request_schema["properties"]
    assert "201" in create_ep.response_schemas
    assert by_op["getHealth"].requires_auth is False


def test_deterministic_generator_covers_all_categories() -> None:
    endpoints = parse_endpoints(SPEC_PATH)
    cases = DeterministicAIGenerator().generate(endpoints)
    categories = {c.category for c in cases}

    assert categories == {
        "happy_path",
        "negative_validation",
        "boundary",
        "security_auth",
        "security_injection",
    }
    assert any("IDOR" in c.name and 403 in c.expected_statuses for c in cases)
    assert any("SQL injection" in c.name for c in cases)


def test_contract_validator_detects_type_drift() -> None:
    endpoints = parse_endpoints(SPEC_PATH)
    get_ep = next(ep for ep in endpoints if ep.operation_id == "getOrder")

    valid_payload = {
        "order_id": "ord-101",
        "owner_id": "user-1",
        "customer_email": "alex@novapay.dev",
        "item_sku": "SKU-HEADPHONES-01",
        "quantity": 2,
        "unit_price": 49.5,
        "total": 99.0,
        "status": "created",
    }
    assert validate_response_against_spec(get_ep, 200, valid_payload).valid is True

    drifted_payload = dict(valid_payload, total="99.00")
    drift_result = validate_response_against_spec(get_ep, 200, drifted_payload)
    assert drift_result.valid is False
    assert any("total" in err for err in drift_result.errors)


def test_export_pytest_file_writes_valid_python(tmp_path: Path) -> None:
    endpoints = parse_endpoints(SPEC_PATH)
    cases = DeterministicAIGenerator().generate(endpoints)
    out_file = tmp_path / "test_exported.py"

    export_pytest_file(cases, out_file)
    source = out_file.read_text(encoding="utf-8")

    namespace: dict = {}
    exec(compile(source, str(out_file), "exec"), namespace)
    assert len(namespace["TEST_CASES"]) == len(cases)
    assert "def test_generated_api_contract" in source
    assert "TC-001" in source
