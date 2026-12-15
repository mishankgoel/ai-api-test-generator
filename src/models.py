"""Shared data models for OpenAPI parsing, AI test generation, and contract validation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

TestCategory = Literal[
    "happy_path",
    "negative_validation",
    "boundary",
    "security_auth",
    "security_injection",
]


@dataclass
class EndpointSpec:
    method: str
    path: str
    operation_id: str
    summary: str
    requires_auth: bool
    auth_header_name: str | None
    path_params: list[dict[str, Any]]
    request_schema: dict[str, Any] | None
    response_schemas: dict[str, dict[str, Any]]


@dataclass
class GeneratedTestCase:
    id: str
    name: str
    category: TestCategory
    method: str
    path: str
    headers: dict[str, str] = field(default_factory=dict)
    body: dict[str, Any] | None = None
    expected_statuses: list[int] = field(default_factory=lambda: [200])
    validate_response_schema: bool = True
    rationale: str = ""
    generator_name: str = "deterministic-ai"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ContractValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)


@dataclass
class ExecutionRecord:
    test_id: str
    name: str
    category: str
    method: str
    path: str
    expected_statuses: list[int]
    actual_status: int
    passed: bool
    schema_valid: bool
    errors: list[str] = field(default_factory=list)
