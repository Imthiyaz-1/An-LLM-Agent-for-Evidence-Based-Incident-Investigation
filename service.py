import json
import math
import os
import threading
import time
import tracemalloc
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import faults
import storage


LEAKED_BYTES = []
LEAK_LOCK = threading.Lock()
tracemalloc.start()


def memory_bytes():
    return tracemalloc.get_traced_memory()[0]


def request_json(url, payload, timeout=2.0):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        body = response.read().decode("utf-8")
        try:
            status = getattr(response, "status", getattr(response, "code", 502))
            return status, json.loads(body)
        except json.JSONDecodeError:
            return status, {"error": "upstream returned invalid JSON"}


class Handler(BaseHTTPRequestHandler):
    server_version = "IncidentDemo/1.0"

    def log_message(self, _format, *_args):
        return

    def send_json(self, status, body):
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def read_payload(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 16_384:
                raise ValueError("Request body must be at most 16384 bytes.")
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("Request body must be a JSON object.")
            return payload
        except (ValueError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid JSON request body.") from exc

    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"status": "ok", "service": self.server.service_name})
            return
        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        started = time.perf_counter()
        status = 500
        try:
            payload = self.read_payload()
            status, response = self.handle_request(payload)
        except ValueError as exc:
            status, response = 400, {"error": str(exc)}
        except Exception as exc:
            storage.event(
                self.server.service_name,
                "ERROR",
                "Request processing failed.",
                {"error_type": type(exc).__name__},
            )
            status, response = 500, {"error": "request processing failed"}
        elapsed_ms = (time.perf_counter() - started) * 1000
        storage.metric(self.server.service_name, "request_latency", elapsed_ms, "ms")
        storage.metric(self.server.service_name, "request_count", 1, "request")
        storage.metric(
            self.server.service_name,
            "http_status",
            status,
            "status_code",
        )
        if self.server.service_name == "api-gateway":
            storage.metric("api-gateway", "process_memory", memory_bytes(), "byte")
        self.send_json(status, response)

    def handle_request(self, payload):
        service = self.server.service_name
        if service == "api-gateway" and self.path == "/orders":
            active = faults.active_fault()
            if active == "memory-leak":
                with LEAK_LOCK:
                    LEAKED_BYTES.append(bytearray(16 * 1024))
                storage.metric("api-gateway", "process_memory", memory_bytes(), "byte")
            elif LEAKED_BYTES:
                with LEAK_LOCK:
                    LEAKED_BYTES.clear()
            target = faults.setting(
                "gateway_upstream_url",
                os.environ.get("ORDERS_URL", "http://orders:8001"),
            )
            try:
                return request_json(target + "/orders", payload)
            except (urllib.error.URLError, TimeoutError) as exc:
                storage.event(
                    service,
                    "ERROR",
                    "Configured upstream request failed.",
                    {"upstream": target, "error_type": type(exc).__name__},
                )
                return 502, {"error": "upstream request failed"}

        if service == "orders" and self.path == "/orders":
            if faults.active_fault() == "slow-query":
                query_started = time.perf_counter()
                time.sleep(0.8)
                storage.metric(
                    "orders",
                    "database_query_latency",
                    (time.perf_counter() - query_started) * 1000,
                    "ms",
                    {"query": "order_lookup"},
                )
            if faults.active_fault() == "bad-deploy":
                storage.event(
                    service,
                    "ERROR",
                    "Order state transition rejected.",
                    {"revision": "orders-1.1"},
                )
                return 500, {"error": "order processing failed"}
            try:
                amount = float(payload.get("amount", 42.0))
            except (TypeError, ValueError):
                raise ValueError("amount must be numeric.")
            if not math.isfinite(amount) or amount <= 0 or amount > 1_000_000:
                raise ValueError("amount must be greater than zero and at most 1000000.")
            order_id = str(uuid.uuid4())
            with storage.connect() as db:
                db.execute(
                    "INSERT INTO orders (id, created_at, amount, status) VALUES (?, ?, ?, ?)",
                    (order_id, time.time(), amount, "pending"),
                )
            try:
                status, payment = request_json(
                    os.environ.get("PAYMENTS_URL", "http://payments:8002") + "/charge",
                    {"order_id": order_id, "amount": amount},
                )
            except (urllib.error.URLError, TimeoutError) as exc:
                storage.event(
                    service,
                    "ERROR",
                    "Payment service request failed.",
                    {"error_type": type(exc).__name__, "order_id": order_id},
                )
                return 502, {"error": "payment service request failed"}
            with storage.connect() as db:
                db.execute(
                    "UPDATE orders SET status = ? WHERE id = ?",
                    ("authorized" if status == 200 else "payment_failed", order_id),
                )
            return status, {"order_id": order_id, "payment": payment}

        if service == "payments" and self.path == "/charge":
            if faults.active_fault() == "dependency-outage":
                storage.event(
                    service,
                    "ERROR",
                    "Settlement dependency is unavailable.",
                    {"dependency": "settlement-api", "order_id": payload.get("order_id")},
                )
                return 503, {"error": "settlement dependency unavailable"}
            expires_at = float(
                faults.setting("api_key_expires_at", str(time.time() + 86400))
            )
            if expires_at <= time.time():
                storage.event(
                    service,
                    "ERROR",
                    "Credential rejected because its expiration time has passed.",
                    {
                        "credential": "settlement-api-key",
                        "expires_at": expires_at,
                    },
                )
                return 401, {"error": "payment authorization rejected"}
            order_id = payload.get("order_id")
            if not isinstance(order_id, str) or not order_id:
                raise ValueError("order_id is required.")
            return 200, {"status": "authorized", "order_id": order_id}

        return 404, {"error": "not found"}


def main(service_name):
    ports = {"gateway": 8000, "orders": 8001, "payments": 8002}
    if service_name not in ports:
        raise SystemExit("Service must be gateway, orders, or payments.")
    storage.initialize()
    service_label = "api-gateway" if service_name == "gateway" else service_name
    storage.event(
        service_label,
        "INFO",
        "Service started.",
        {"port": ports[service_name]},
    )
    server = ThreadingHTTPServer(
        ("0.0.0.0", int(os.environ.get("PORT", ports[service_name]))),
        Handler,
    )
    server.service_name = service_label
    server.serve_forever()


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        raise SystemExit("Usage: service.py gateway|orders|payments")
    main(sys.argv[1])
