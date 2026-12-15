"""AI-powered + deterministic OpenAPI test case generator and Pytest code exporter."""

from __future__ import annotations

import json
import os
import pprint
import re
from pathlib import Path
from typing import Any, Protocol

import httpx

from src.models import EndpointSpec, GeneratedTestCase


class TestGenerator(Protocol):
    name: str

    def generate(self, endpoints: list[EndpointSpec]) -> list[GeneratedTestCase]:
        ...


def _build_valid_payload(schema: dict[str, Any]) -> dict[str, Any]:
    props = schema.get("properties", {})
    payload: dict[str, Any] = {}
    for field_name, prop in props.items():
        if "example" in prop:
            payload[field_name] = prop["example"]
            continue
        ptype = prop.get("type", "string")
        if ptype == "integer":
            payload[field_name] = int(prop.get("minimum", 1))
        elif ptype == "number":
            payload[field_name] = float(prop.get("minimum", 10.0))
        elif ptype == "boolean":
            payload[field_name] = True
        elif prop.get("format") == "email":
            payload[field_name] = "qa@novapay.dev"
        else:
            min_len = int(prop.get("minLength", 3))
            payload[field_name] = "A" * max(3, min_len)
    return payload


def _fill_path_params(endpoint: EndpointSpec, override_id: str | None = None) -> str:
    resolved = endpoint.path
    for param in endpoint.path_params:
        pname = param["name"]
        value = override_id if override_id is not None else str(param.get("example", "ord-101"))
        resolved = resolved.replace(f"{{{pname}}}", value)
    return resolved


class DeterministicAIGenerator:
    """Offline schema-aware generator producing happy-path, negative, boundary, and security tests."""

    name = "deterministic-schema-ai"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.getenv("API_KEY", "demo-secret-key-user1")

    def generate(self, endpoints: list[EndpointSpec]) -> list[GeneratedTestCase]:
        cases: list[GeneratedTestCase] = []
        counter = 1

        def next_id() -> str:
            nonlocal counter
            tid = f"TC-{counter:03d}"
            counter += 1
            return tid

        for ep in endpoints:
            auth_headers = {ep.auth_header_name: self.api_key} if ep.requires_auth and ep.auth_header_name else {}
            target_path = _fill_path_params(ep)
            success_status = 201 if "201" in ep.response_schemas else 200
            valid_body = _build_valid_payload(ep.request_schema) if ep.request_schema else None

            # 1. Happy path
            cases.append(
                GeneratedTestCase(
                    id=next_id(),
                    name=f"{ep.operation_id}: happy path returns {success_status}",
                    category="happy_path",
                    method=ep.method,
                    path=target_path,
                    headers=dict(auth_headers),
                    body=valid_body,
                    expected_statuses=[success_status],
                    validate_response_schema=True,
                    rationale="Valid request matching OpenAPI contract should succeed and satisfy response schema.",
                    generator_name=self.name,
                )
            )

            # 2. Missing/invalid auth checks
            if ep.requires_auth and ep.auth_header_name:
                cases.append(
                    GeneratedTestCase(
                        id=next_id(),
                        name=f"{ep.operation_id}: rejects missing {ep.auth_header_name} with 401",
                        category="security_auth",
                        method=ep.method,
                        path=target_path,
                        headers={},
                        body=valid_body,
                        expected_statuses=[401],
                        validate_response_schema=True,
                        rationale="Protected endpoint must reject unauthenticated requests.",
                        generator_name=self.name,
                    )
                )
                cases.append(
                    GeneratedTestCase(
                        id=next_id(),
                        name=f"{ep.operation_id}: rejects invalid API key with 401",
                        category="security_auth",
                        method=ep.method,
                        path=target_path,
                        headers={ep.auth_header_name: "invalid-token-000"},
                        body=valid_body,
                        expected_statuses=[401],
                        validate_response_schema=True,
                        rationale="Protected endpoint must reject forged or invalid credentials.",
                        generator_name=self.name,
                    )
                )

            # 3. Path param IDOR & 404 checks
            if ep.path_params:
                cases.append(
                    GeneratedTestCase(
                        id=next_id(),
                        name=f"{ep.operation_id}: returns 404 for nonexistent resource ID",
                        category="negative_validation",
                        method=ep.method,
                        path=_fill_path_params(ep, override_id="ord-nonexistent-999"),
                        headers=dict(auth_headers),
                        body=valid_body,
                        expected_statuses=[404],
                        validate_response_schema=True,
                        rationale="Unknown resource ID should return clean 404 ErrorResponse.",
                        generator_name=self.name,
                    )
                )
                if ep.requires_auth and ep.auth_header_name and "403" in ep.response_schemas:
                    cases.append(
                        GeneratedTestCase(
                            id=next_id(),
                            name=f"{ep.operation_id}: prevents IDOR access to another user's order (403)",
                            category="security_auth",
                            method=ep.method,
                            path=_fill_path_params(ep, override_id="ord-202"),
                            headers=dict(auth_headers),
                            body=valid_body,
                            expected_statuses=[403],
                            validate_response_schema=True,
                            rationale="User-1 must not read User-2's order (Broken Object Level Authorization check).",
                            generator_name=self.name,
                        )
                    )

            # 4. Request schema negative, boundary & injection checks
            if ep.request_schema and valid_body is not None:
                props = ep.request_schema.get("properties", {})
                required_fields = ep.request_schema.get("required", [])

                for req_field in required_fields:
                    missing_body = dict(valid_body)
                    missing_body.pop(req_field, None)
                    cases.append(
                        GeneratedTestCase(
                            id=next_id(),
                            name=f"{ep.operation_id}: rejects missing required field '{req_field}'",
                            category="negative_validation",
                            method=ep.method,
                            path=target_path,
                            headers=dict(auth_headers),
                            body=missing_body,
                            expected_statuses=[400, 422],
                            validate_response_schema=True,
                            rationale=f"'{req_field}' is marked required in OpenAPI schema.",
                            generator_name=self.name,
                        )
                    )

                for fname, prop in props.items():
                    if prop.get("format") == "email":
                        bad_email_body = dict(valid_body)
                        bad_email_body[fname] = "not-an-email"
                        cases.append(
                            GeneratedTestCase(
                                id=next_id(),
                                name=f"{ep.operation_id}: rejects malformed email in '{fname}'",
                                category="negative_validation",
                                method=ep.method,
                                path=target_path,
                                headers=dict(auth_headers),
                                body=bad_email_body,
                                expected_statuses=[400, 422],
                                validate_response_schema=True,
                                rationale=f"Field '{fname}' specifies format: email.",
                                generator_name=self.name,
                            )
                        )

                    if "minimum" in prop and prop.get("type") in {"integer", "number"}:
                        below_min_body = dict(valid_body)
                        below_min_body[fname] = -5 if prop.get("type") == "integer" else -0.5
                        cases.append(
                            GeneratedTestCase(
                                id=next_id(),
                                name=f"{ep.operation_id}: rejects negative/below-minimum '{fname}'",
                                category="boundary",
                                method=ep.method,
                                path=target_path,
                                headers=dict(auth_headers),
                                body=below_min_body,
                                expected_statuses=[400, 422],
                                validate_response_schema=True,
                                rationale=f"Field '{fname}' has minimum={prop['minimum']}.",
                                generator_name=self.name,
                            )
                        )

                    if "maximum" in prop and prop.get("type") == "integer":
                        above_max_body = dict(valid_body)
                        above_max_body[fname] = int(prop["maximum"]) + 1
                        cases.append(
                            GeneratedTestCase(
                                id=next_id(),
                                name=f"{ep.operation_id}: rejects above-maximum '{fname}'",
                                category="boundary",
                                method=ep.method,
                                path=target_path,
                                headers=dict(auth_headers),
                                body=above_max_body,
                                expected_statuses=[400, 422],
                                validate_response_schema=True,
                                rationale=f"Field '{fname}' has maximum={prop['maximum']}.",
                                generator_name=self.name,
                            )
                        )

                    if prop.get("type") == "string" and prop.get("format") != "email":
                        if "minLength" in prop and int(prop["minLength"]) > 1:
                            short_body = dict(valid_body)
                            short_body[fname] = "X" * (int(prop["minLength"]) - 1)
                            cases.append(
                                GeneratedTestCase(
                                    id=next_id(),
                                    name=f"{ep.operation_id}: rejects below-minLength '{fname}'",
                                    category="boundary",
                                    method=ep.method,
                                    path=target_path,
                                    headers=dict(auth_headers),
                                    body=short_body,
                                    expected_statuses=[400, 422],
                                    validate_response_schema=True,
                                    rationale=f"Field '{fname}' has minLength={prop['minLength']}.",
                                    generator_name=self.name,
                                )
                            )

                        sqli_body = dict(valid_body)
                        sqli_body[fname] = "SKU'; DROP TABLE orders;--"
                        cases.append(
                            GeneratedTestCase(
                                id=next_id(),
                                name=f"{ep.operation_id}: blocks SQL injection payload in '{fname}'",
                                category="security_injection",
                                method=ep.method,
                                path=target_path,
                                headers=dict(auth_headers),
                                body=sqli_body,
                                expected_statuses=[400, 422],
                                validate_response_schema=True,
                                rationale="API should sanitize/reject SQL injection patterns cleanly.",
                                generator_name=self.name,
                            )
                        )

        return cases


def _build_llm_prompt(endpoints: list[EndpointSpec]) -> str:
    compact = [
        {
            "operation_id": ep.operation_id,
            "method": ep.method,
            "path": ep.path,
            "requires_auth": ep.requires_auth,
            "auth_header": ep.auth_header_name,
            "request_schema": ep.request_schema,
        }
        for ep in endpoints
        if ep.request_schema
    ]
    return "\n".join(
        [
            "You are an expert API SDET.",
            "Given these OpenAPI endpoints, generate up to 3 extra tricky edge-case or security test cases as JSON.",
            'Respond ONLY with JSON: {"cases": [{"name": str, "category": "boundary"|"negative_validation"|"security_injection", "method": str, "path": str, "body": dict, "expected_statuses": [400, 422], "rationale": str}]}',
            f"Endpoints: {json.dumps(compact)}",
        ]
    )


def _extract_json(raw: str) -> dict[str, Any] | None:
    cleaned = re.sub(r"^```json\s*|```$", "", raw.strip(), flags=re.IGNORECASE | re.MULTILINE).strip()
    try:
        return json.loads(cleaned)
    except Exception:
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            return None
        try:
            return json.loads(match.group(0))
        except Exception:
            return None


class CloudAugmentedAIGenerator:
    """Combines deterministic OpenAPI baseline coverage with optional Gemini/OpenAI extra edge cases."""

    def __init__(self, provider_mode: str, api_key: str, model: str) -> None:
        self.provider_mode = provider_mode
        self.api_key = api_key
        self.model = model
        self.name = f"{provider_mode}:{model}"
        self.baseline = DeterministicAIGenerator()

    def generate(self, endpoints: list[EndpointSpec]) -> list[GeneratedTestCase]:
        cases = self.baseline.generate(endpoints)
        extra = self._query_llm(endpoints, start_index=len(cases) + 1)
        return cases + extra

    def _query_llm(self, endpoints: list[EndpointSpec], start_index: int) -> list[GeneratedTestCase]:
        prompt = _build_llm_prompt(endpoints)
        try:
            if self.provider_mode == "gemini":
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{self.model}:generateContent?key={self.api_key}"
                )
                resp = httpx.post(
                    url,
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                    },
                    timeout=15.0,
                )
                resp.raise_for_status()
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            else:
                resp = httpx.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "user", "content": prompt}],
                    },
                    timeout=15.0,
                )
                resp.raise_for_status()
                text = resp.json()["choices"][0]["message"]["content"]

            parsed = _extract_json(text) or {}
            raw_cases = parsed.get("cases", [])
            auth_header_default = next((ep.auth_header_name for ep in endpoints if ep.auth_header_name), "X-API-Key")
            api_key_val = os.getenv("API_KEY", "demo-secret-key-user1")

            out: list[GeneratedTestCase] = []
            for idx, item in enumerate(raw_cases[:3]):
                out.append(
                    GeneratedTestCase(
                        id=f"TC-{start_index + idx:03d}",
                        name=str(item.get("name", f"AI edge case {idx + 1}")),
                        category=item.get("category", "negative_validation"),
                        method=str(item.get("method", "POST")).upper(),
                        path=str(item.get("path", "/api/v1/orders")),
                        headers={auth_header_default: api_key_val} if auth_header_default else {},
                        body=item.get("body"),
                        expected_statuses=[int(s) for s in item.get("expected_statuses", [400, 422])],
                        validate_response_schema=True,
                        rationale=str(item.get("rationale", "Generated by cloud LLM.")),
                        generator_name=self.name,
                    )
                )
            return out
        except Exception as exc:
            print(f"[{self.name}] Falling back to deterministic schema generator: {exc}")
            return []


def create_generator() -> TestGenerator:
    mode = os.getenv("AI_PROVIDER", "mock").lower()
    if mode == "gemini" and os.getenv("GEMINI_API_KEY"):
        return CloudAugmentedAIGenerator(
            provider_mode="gemini",
            api_key=os.environ["GEMINI_API_KEY"],
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        )
    if mode == "openai" and os.getenv("OPENAI_API_KEY"):
        return CloudAugmentedAIGenerator(
            provider_mode="openai",
            api_key=os.environ["OPENAI_API_KEY"],
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        )
    return DeterministicAIGenerator()


def save_test_plan(cases: list[GeneratedTestCase], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([c.to_dict() for c in cases], indent=2), encoding="utf-8")
    return path


def export_pytest_file(cases: list[GeneratedTestCase], output_path: str | Path) -> Path:
    """Export standalone, human-reviewable Pytest code from generated test cases."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    serialized = pprint.pformat([c.to_dict() for c in cases], indent=2, width=100, sort_dicts=False)
    content = f'''"""Auto-generated Pytest API test suite from OpenAPI spec."""

import os
import httpx
import pytest

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")

TEST_CASES = {serialized}


@pytest.mark.parametrize("case", TEST_CASES, ids=[f"{{c['id']}} {{c['name']}}" for c in TEST_CASES])
def test_generated_api_contract(case: dict) -> None:
    response = httpx.request(
        method=case["method"],
        url=f"{{BASE_URL}}{{case['path']}}",
        headers=case["headers"],
        json=case["body"],
        timeout=10.0,
    )
    assert response.status_code in case["expected_statuses"], (
        f"{{case['id']}} expected {{case['expected_statuses']}}, got {{response.status_code}}: {{response.text}}"
    )
'''
    path.write_text(content, encoding="utf-8")
    return path
