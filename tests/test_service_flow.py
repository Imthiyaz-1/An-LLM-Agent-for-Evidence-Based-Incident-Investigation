import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import fault_control
import faults
import service
import storage


class ServiceFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.telemetry_db = os.path.join(self.temp_dir.name, "telemetry.sqlite3")
        self.control_db = os.path.join(self.temp_dir.name, "control.sqlite3")
        self.patches = [
            patch.object(storage, "DB_PATH", self.telemetry_db),
            patch.object(faults, "CONTROL_DB_PATH", self.control_db),
            patch.object(fault_control, "CONTROL_DB_PATH", self.control_db),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.servers = []
        self.threads = []
        for name in ("payments", "orders", "api-gateway"):
            server = ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
            server.service_name = name
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.servers.append(server)
            self.threads.append(thread)
        self.urls = {
            server.service_name: "http://127.0.0.1:%s" % server.server_port
            for server in self.servers
        }
        self.env_patch = patch.dict(
            os.environ,
            {
                "PAYMENTS_URL": self.urls["payments"],
                "ORDERS_URL": self.urls["orders"],
            },
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(self.stop_servers)
        storage.initialize()
        fault_control.reset()

    def stop_servers(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=2)

    def post_order(self):
        request = urllib.request.Request(
            self.urls["api-gateway"] + "/orders",
            data=json.dumps({"amount": 25}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_normal_flow_and_all_six_faults_are_observable(self):
        self.assertEqual(self.post_order()[0], 200)

        fault_control.inject("bad-config")
        self.assertEqual(self.post_order()[0], 502)

        fault_control.inject("memory-leak")
        self.assertEqual(self.post_order()[0], 200)
        self.assertEqual(len(service.LEAKED_BYTES), 1)
        fault_control.reset()
        self.assertEqual(self.post_order()[0], 200)
        self.assertEqual(len(service.LEAKED_BYTES), 0)

        fault_control.inject("slow-query")
        self.assertEqual(self.post_order()[0], 200)
        db = sqlite3.connect(self.telemetry_db)
        try:
            query_latency = db.execute(
                "SELECT MAX(value) FROM metrics "
                "WHERE service = 'orders' AND name = 'database_query_latency'"
            ).fetchone()[0]
        finally:
            db.close()
        self.assertGreaterEqual(query_latency, 700)

        fault_control.inject("expired-api-key")
        status = self.post_order()[0]
        if status != 401:
            db = sqlite3.connect(self.telemetry_db)
            try:
                errors = db.execute(
                    "SELECT service, message, attributes_json FROM events "
                    "WHERE level = 'ERROR' ORDER BY timestamp DESC LIMIT 5"
                ).fetchall()
            finally:
                db.close()
            self.fail("Expected 401, got %s; recent errors: %r" % (status, errors))

        fault_control.inject("bad-deploy")
        self.assertEqual(self.post_order()[0], 500)

        fault_control.inject("dependency-outage")
        self.assertEqual(self.post_order()[0], 503)


if __name__ == "__main__":
    unittest.main()
