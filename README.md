# AI OpenAPI Test Generator & Contract Runner (Python + Pytest)

An **SDET portfolio project** in **Python + Pytest** that reads an OpenAPI 3.0 specification, automatically generates positive, negative, boundary, and security test cases (with optional Gemini/OpenAI augmentation + a zero-key offline generator), exports standalone Pytest code, and catches API **contract drift**.

## What It Does

1. **Parses OpenAPI Specs ([openapi_parser.py](src/openapi_parser.py)):** Resolves `$ref` schemas, auth headers (`X-API-Key`), path parameters, and constraints (`required`, `minimum`, `maximum`, `minLength`, `format: email`).
2. **Generates Comprehensive Test Suites ([ai_generator.py](src/ai_generator.py)):**
   - **Happy path** (`200` / `201`)
   - **Negative validation** (missing required fields, invalid email format, nonexistent resource `404`)
   - **Boundary values** (negative/below-minimum quantity, above-maximum quantity, short strings)
   - **Security checks** (missing/invalid API key `401`, cross-user IDOR access `403`, SQL injection payloads)
   - Exports both `generated/test_plan.json` and runnable `generated/test_generated_api.py`.
3. **Validates Live API Contracts ([contract_validator.py](src/contract_validator.py)):** Uses `jsonschema` to verify every response matches the OpenAPI response schema and catches type/field drift.
4. **Demo Target with Drift Mode ([server.py](demo_api/server.py)):** Includes a local Orders API supporting normal mode and `X-Demo-Mode: drift` (simulating negative-quantity validation bugs, string-vs-number schema drift, and broken auth).

## Architecture

```mermaid
flowchart LR
    S["OpenAPI Spec (YAML/JSON)"] --> P["openapi_parser.py"]
    P --> G["ai_generator.py (Offline Schema AI / Gemini / OpenAI)"]
    G --> E["generated/test_plan.json + test_generated_api.py"]
    G --> R["runner.py / Pytest"]
    R --> A["Target API (demo_api/server.py)"]
    A --> V["contract_validator.py (jsonschema)"]
    V --> M["reports/api-test-report.md"]
```

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 1. Run all unit & live API contract tests
pytest

# 2. Use the CLI to generate standalone test files
python -m src.cli generate --spec specs/orders_openapi.yaml
```

To run the CLI against a live demo server (normal vs. simulated drift):

```bash
# Terminal 1
python -m demo_api.server

# Terminal 2
python -m src.cli run --spec specs/orders_openapi.yaml
python -m src.cli run --spec specs/orders_openapi.yaml --drift
```

## Using Gemini or OpenAI (Optional)

```bash
AI_PROVIDER=gemini GEMINI_API_KEY="your_key" pytest
```
