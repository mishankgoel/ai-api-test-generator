"""Parses OpenAPI 3.x YAML/JSON specifications and resolves $ref component schemas."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from src.models import EndpointSpec

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def resolve_refs(node: Any, root: dict[str, Any]) -> Any:
    """Recursively dereference local JSON pointers (e.g. '#/components/schemas/OrderResponse')."""
    if isinstance(node, list):
        return [resolve_refs(item, root) for item in node]

    if not isinstance(node, dict):
        return node

    if "$ref" in node and isinstance(node["$ref"], str):
        ref = node["$ref"]
        if not ref.startswith("#/"):
            return node
        parts = ref.removeprefix("#/").split("/")
        target: Any = root
        for part in parts:
            target = target[part]
        return resolve_refs(target, root)

    return {k: resolve_refs(v, root) for k, v in node.items()}


def load_openapi_spec(spec_path: str | Path) -> dict[str, Any]:
    path = Path(spec_path)
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(raw)
    return yaml.safe_load(raw)


def parse_endpoints(spec_path: str | Path) -> list[EndpointSpec]:
    root = load_openapi_spec(spec_path)
    security_schemes = root.get("components", {}).get("securitySchemes", {})
    global_security = root.get("security", [])

    endpoints: list[EndpointSpec] = []
    for route_path, path_item in root.get("paths", {}).items():
        if not isinstance(path_item, dict):
            continue

        for method, operation in path_item.items():
            if method.lower() not in HTTP_METHODS or not isinstance(operation, dict):
                continue

            sec_entries = operation.get("security", global_security)
            requires_auth = bool(sec_entries)
            auth_header_name: str | None = None
            if requires_auth and isinstance(sec_entries, list):
                for entry in sec_entries:
                    if isinstance(entry, dict):
                        for scheme_name in entry:
                            scheme = security_schemes.get(scheme_name, {})
                            if scheme.get("type") == "apiKey" and scheme.get("in") == "header":
                                auth_header_name = scheme.get("name", "X-API-Key")
                                break

            raw_params = operation.get("parameters", [])
            path_params = [
                resolve_refs(p, root)
                for p in raw_params
                if isinstance(p, dict) and p.get("in") == "path"
            ]

            req_schema = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema")
            )
            resolved_req_schema = resolve_refs(req_schema, root) if req_schema else None

            response_schemas: dict[str, dict[str, Any]] = {}
            for status_code, resp_obj in operation.get("responses", {}).items():
                if not isinstance(resp_obj, dict):
                    continue
                resp_schema = (
                    resp_obj.get("content", {})
                    .get("application/json", {})
                    .get("schema")
                )
                if resp_schema:
                    response_schemas[str(status_code)] = resolve_refs(resp_schema, root)

            endpoints.append(
                EndpointSpec(
                    method=method.upper(),
                    path=route_path,
                    operation_id=operation.get("operationId", f"{method}_{route_path}"),
                    summary=operation.get("summary", ""),
                    requires_auth=requires_auth,
                    auth_header_name=auth_header_name,
                    path_params=path_params,
                    request_schema=resolved_req_schema,
                    response_schemas=response_schemas,
                )
            )

    return endpoints
