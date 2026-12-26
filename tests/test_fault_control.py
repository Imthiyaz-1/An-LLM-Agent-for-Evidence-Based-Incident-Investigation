import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import fault_control
import faults


class FaultControlTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.control_db = os.path.join(self.temp_dir.name, "control.sqlite3")
        self.telemetry_db = os.path.join(self.temp_dir.name, "telemetry.sqlite3")
        self.env = patch.multiple(
            fault_control,
            CONTROL_DB_PATH=self.control_db,
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.faults_path = patch.object(faults, "CONTROL_DB_PATH", self.control_db)
        self.faults_path.start()
        self.addCleanup(self.faults_path.stop)
        self.storage_path = patch("storage.DB_PATH", self.telemetry_db)
        self.storage_path.start()
        self.addCleanup(self.storage_path.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def test_inject_sets_one_active_fault_and_reset_restores_defaults(self):
        fault_control.inject("bad-config")
        self.assertEqual(faults.active_fault(), "bad-config")
        self.assertEqual(
            faults.setting("gateway_upstream_url"),
            "http://orders:8999",
        )

        fault_control.reset()
        self.assertIsNone(faults.active_fault())
        self.assertEqual(
            faults.setting("gateway_upstream_url"),
            "http://orders:8001",
        )
        self.assertGreater(float(faults.setting("api_key_expires_at")), 0)

    def test_unknown_fault_does_not_change_active_fault(self):
        fault_control.inject("dependency-outage")
        with self.assertRaises(ValueError):
            fault_control.inject("unknown")
        self.assertEqual(faults.active_fault(), "dependency-outage")

    def test_bad_deploy_adds_neutral_deploy_record(self):
        fault_control.inject("bad-deploy")
        db = sqlite3.connect(self.telemetry_db)
        try:
            row = db.execute(
                "SELECT revision, summary FROM deploy_history "
                "WHERE service = 'orders' AND revision = 'orders-1.1'"
            ).fetchone()
        finally:
            db.close()
        self.assertEqual(row, ("orders-1.1", "Request validation and state handling update."))
        self.assertNotIn("bad-deploy", row[1])


if __name__ == "__main__":
    unittest.main()
