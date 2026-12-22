import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[2] / "engine" / "infrastructure_inventory.py"
SPEC = importlib.util.spec_from_file_location("rf983_infrastructure_inventory", MODULE)
inventory = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory)


class InfrastructureInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "inventory.json"

    def tearDown(self):
        self.temp.cleanup()

    def write(self, payload):
        self.path.write_text(json.dumps(payload), encoding="utf-8")

    def test_missing_inventory_is_explicitly_unavailable(self):
        result = inventory.read_inventory(self.path)
        self.assertFalse(result["available"])
        self.assertEqual(result["source"], "not_configured")

    def test_returns_only_allowlisted_capacity_and_service_fields(self):
        self.write({
            "schema_version": 1,
            "updated_at": "2026-12-22T12:00:00Z",
            "nodes": [{
                "id": "primary-node", "name": "RF983 Primary", "role": "control",
                "status": "planned", "cpu_cores": 4, "memory_mb": 8192,
                "storage_gb": 100, "managed_by": "RF983"
            }],
            "services": [{
                "id": "cloud", "name": "RF983 Cloud", "category": "storage",
                "status": "planned", "managed_by": "RF983"
            }]
        })
        result = inventory.read_inventory(self.path)
        self.assertTrue(result["available"])
        self.assertEqual(result["counts"]["nodes"], 1)
        self.assertEqual(result["nodes"][0]["memory_mb"], 8192)
        self.assertNotIn("private_ip", result["nodes"][0])

    def test_rejects_secret_or_unrecognised_fields(self):
        self.write({
            "schema_version": 1, "nodes": [{
                "id": "node1", "name": "Node", "role": "server",
                "status": "online", "api_token": "must-never-leak"
            }], "services": []
        })
        result = inventory.read_inventory(self.path)
        self.assertFalse(result["available"])
        self.assertEqual(result["source"], "invalid")
        self.assertNotIn("must-never-leak", json.dumps(result))

    def test_rejects_duplicate_ids(self):
        item = {"id": "node1", "name": "Node", "role": "server", "status": "planned"}
        self.write({"schema_version": 1, "nodes": [item, item], "services": []})
        self.assertFalse(inventory.read_inventory(self.path)["available"])

    def test_rejects_invalid_capacity_and_status(self):
        self.write({"schema_version": 1, "nodes": [{
            "id": "node1", "name": "Node", "role": "server",
            "status": "owned-by-attacker", "cpu_cores": -1
        }], "services": []})
        self.assertFalse(inventory.read_inventory(self.path)["available"])

    def test_bounds_collection_size(self):
        nodes = [{"id": f"n{i}", "name": f"Node {i}", "role": "server"} for i in range(101)]
        self.write({"schema_version": 1, "nodes": nodes, "services": []})
        self.assertFalse(inventory.read_inventory(self.path)["available"])


if __name__ == "__main__":
    unittest.main()
