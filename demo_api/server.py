"""Local NovaPay Orders REST API server for testing contract validation and security checks."""

from __future__ import annotations

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

VALID_API_KEYS: dict[str, str] = {
    "demo-secret-key-user1": "user-1",
    "demo-secret-key-user2": "user-2",
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SQLI_OR_XSS_RE = re.compile(r"('|--|;|<script|\bDROP\b|\bUNION\b|\bSELECT\b)", re.IGNORECASE)


class OrdersStore:
    """In-memory order repository seeded with sample orders for user-1 and user-2."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._counter = 102
        self._orders: dict[str, dict[str, Any]] = {
            "ord-101": {
                "order_id": "ord-101",
                "owner_id": "user-1",
                "customer_email": "alex@novapay.dev",
                "item_sku": "SKU-HEADPHONES-01",
                "quantity": 2,
                "unit_price": 49.5,
                "total": 99.0,
                "status": "created",
            },
            "ord-202": {
                "order_id": "ord-202",
                "owner_id": "user-2",
                "customer_email": "sam@novapay.dev",
                "item_sku": "SKU-KEYBOARD-02",
                "quantity": 1,
                "unit_price": 120.0,
                "total": 120.0,
                "status": "created",
            },
        }

    def create(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._counter += 1
        order_id = f"ord-{self._counter}"
        quantity = int(payload["quantity"])
        unit_price = float(payload["unit_price"])
        order = {
            "order_id": order_id,
            "owner_id": owner_id,
            "customer_email": payload["customer_email"],
            "item_sku": payload["item_sku"],
            "quantity": quantity,
            "unit_price": unit_price,
            "total": round(quantity * unit_price, 2),
            "status": "created",
        }
        self._orders[order_id] = order
        return order

    def get(self, order_id: str) -> dict[str, Any] | None:
        return self._orders.get(order_id)

    def cancel(self, order_id: str) -> dict[str, Any] | None:
        order = self._orders.get(order_id)
        if not order:
            return None
        order["status"] = "cancelled"
        return order


def _validate_order_payload(payload: Any, drift_mode: bool) -> str | None:
    if not isinstance(payload, dict):
        return "Request body must be a JSON object"

    required = ["customer_email", "item_sku", "quantity", "unit_price"]
    for field in required:
        if field not in payload or payload[field] is None:
            return f"Missing required field: {field}"

    email = payload["customer_email"]
    if not isinstance(email, str) or not EMAIL_RE.match(email):
        return "Invalid customer_email format"

    sku = payload["item_sku"]
    if not isinstance(sku, str) or len(sku) < 3 or len(sku) > 32:
        return "item_sku must be a string between 3 and 32 characters"
    if SQLI_OR_XSS_RE.search(sku):
        return "Disallowed characters detected in item_sku"

    qty = payload["quantity"]
    if isinstance(qty, bool) or not isinstance(qty, int):
        return "quantity must be an integer"
    if not drift_mode and (qty < 1 or qty > 100):
        return "quantity must be between 1 and 100"

    price = payload["unit_price"]
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        return "unit_price must be a number"
    if price < 0.01:
        return "unit_price must be >= 0.01"

    return None


def make_handler(store: OrdersStore, default_drift: bool = False) -> type[BaseHTTPRequestHandler]:
    class OrdersHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Keep pytest output clean

        def _is_drift(self) -> bool:
            header = self.headers.get("X-Demo-Mode", "").lower()
            if header == "drift":
                return True
            if header == "normal":
                return False
            return default_drift

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            encoded = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _authenticate(self) -> str | None:
            key = self.headers.get("X-API-Key", "")
            return VALID_API_KEYS.get(key)

        def _read_json_body(self) -> tuple[Any, str | None]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                return json.loads(raw.decode("utf-8")), None
            except Exception:
                return None, "Malformed JSON payload"

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/health":
                self._send_json(200, {"status": "ok"})
                return

            if path.startswith("/api/v1/orders/"):
                owner = self._authenticate()
                if not owner:
                    self._send_json(401, {"error": "Missing or invalid X-API-Key"})
                    return

                order_id = path.removeprefix("/api/v1/orders/").strip("/")
                if "/" in order_id or not order_id:
                    self._send_json(404, {"error": "Endpoint not found"})
                    return

                order = store.get(order_id)
                if not order:
                    self._send_json(404, {"error": f"Order '{order_id}' not found"})
                    return

                if order["owner_id"] != owner:
                    self._send_json(403, {"error": "Forbidden: order belongs to another user"})
                    return

                payload = dict(order)
                if self._is_drift():
                    # Intentional schema contract drift: number returned as string
                    payload["total"] = f"{payload['total']:.2f}"
                self._send_json(200, payload)
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            drift = self._is_drift()

            if path == "/api/v1/orders":
                owner = self._authenticate()
                if not owner:
                    self._send_json(401, {"error": "Missing or invalid X-API-Key"})
                    return

                body, parse_err = self._read_json_body()
                if parse_err:
                    self._send_json(400, {"error": parse_err})
                    return

                validation_err = _validate_order_payload(body, drift_mode=drift)
                if validation_err:
                    self._send_json(400, {"error": validation_err})
                    return

                created = store.create(owner, body)
                self._send_json(201, created)
                return

            if path.startswith("/api/v1/orders/") and path.endswith("/cancel"):
                owner = self._authenticate()
                if not owner and not drift:
                    self._send_json(401, {"error": "Missing or invalid X-API-Key"})
                    return

                order_id = path.removeprefix("/api/v1/orders/").removesuffix("/cancel").strip("/")
                order = store.get(order_id)
                if not order:
                    self._send_json(404, {"error": f"Order '{order_id}' not found"})
                    return
                if not drift and order["owner_id"] != owner:
                    self._send_json(403, {"error": "Forbidden: order belongs to another user"})
                    return

                cancelled = store.cancel(order_id)
                assert cancelled is not None
                self._send_json(200, cancelled)
                return

            self._send_json(404, {"error": "Not found"})

    return OrdersHandler


def start_demo_server(
    host: str = "127.0.0.1",
    port: int = 0,
    drift_mode: bool | None = None,
) -> tuple[ThreadingHTTPServer, OrdersStore]:
    store = OrdersStore()
    is_drift = drift_mode if drift_mode is not None else os.getenv("API_DRIFT_MODE", "false").lower() == "true"
    server = ThreadingHTTPServer((host, port), make_handler(store, default_drift=is_drift))
    return server, store


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    srv, _ = start_demo_server("127.0.0.1", port)
    print(f"NovaPay Orders API running on http://127.0.0.1:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()
