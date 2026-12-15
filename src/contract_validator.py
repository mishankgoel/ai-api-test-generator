"""Validates live JSON API responses against OpenAPI JSON Schemas."""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from src.models import ContractValidationResult, EndpointSpec


def validate_response_against_spec(
    endpoint: EndpointSpec,
    status_code: int,
    payload: Any,
) -> ContractValidationResult:
    schema = endpoint.response_schemas.get(str(status_code))
    if not schema:
        return ContractValidationResult(valid=True, errors=[])

    validator = Draft202012Validator(schema)
    errors: list[str] = []
    for err in sorted(validator.iter_errors(payload), key=lambda e: list(e.path)):
        json_path = ".".join(str(p) for p in err.path) or "$"
        errors.append(f"{json_path}: {err.message}")

    return ContractValidationResult(valid=len(errors) == 0, errors=errors)
