"""CLI entrypoint for generating and running OpenAPI-driven API tests."""

from __future__ import annotations

import argparse
import os
import sys

from src.ai_generator import create_generator, export_pytest_file, save_test_plan
from src.openapi_parser import parse_endpoints
from src.runner import execute_test_plan, render_markdown_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI OpenAPI Test Generator & Contract Runner")
    sub = parser.add_subparsers(dest="command", required=True)

    gen_cmd = sub.add_parser("generate", help="Parse OpenAPI spec and export test plan + Pytest file")
    gen_cmd.add_argument("--spec", default="specs/orders_openapi.yaml")
    gen_cmd.add_argument("--plan-out", default="generated/test_plan.json")
    gen_cmd.add_argument("--pytest-out", default="generated/test_generated_api.py")

    run_cmd = sub.add_parser("run", help="Generate tests, execute against target API, and write report")
    run_cmd.add_argument("--spec", default="specs/orders_openapi.yaml")
    run_cmd.add_argument("--base-url", default=os.getenv("API_BASE_URL", "http://127.0.0.1:8000"))
    run_cmd.add_argument("--report-out", default="reports/api-test-report.md")
    run_cmd.add_argument("--drift", action="store_true", help="Send X-Demo-Mode: drift to simulate contract bugs")

    args = parser.parse_args(argv)
    endpoints = parse_endpoints(args.spec)
    generator = create_generator()
    cases = generator.generate(endpoints)

    if args.command == "generate":
        plan_path = save_test_plan(cases, args.plan_out)
        py_path = export_pytest_file(cases, args.pytest_out)
        print(f"Generated {len(cases)} test cases using '{generator.name}':")
        print(f"  - JSON plan:   {plan_path}")
        print(f"  - Pytest file: {py_path}")
        return 0

    if args.command == "run":
        extra_headers = {"X-Demo-Mode": "drift"} if args.drift else None
        records = execute_test_plan(cases, endpoints, base_url=args.base_url, extra_headers=extra_headers)
        report_path = render_markdown_report(records, args.report_out)
        passed = sum(1 for r in records if r.passed)
        print(f"Executed {len(records)} API tests: {passed} passed, {len(records) - passed} failed.")
        print(f"Report written to: {report_path}")
        return 0 if passed == len(records) else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
