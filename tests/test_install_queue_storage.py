import json
import tempfile
import unittest
from pathlib import Path

from install_queue_storage import load_install_queue, save_install_queue


class InstallQueueStorageTests(unittest.TestCase):
    def item(self, status="pending"):
        return {"name": "Firefox", "kind": "apt", "target": "firefox",
                "status": status, "updated_at": 123}

    def test_save_and_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nested" / "queue.json"
            expected = [self.item()]
            self.assertEqual(save_install_queue(expected, path), expected)
            self.assertEqual(load_install_queue(path), expected)
            self.assertFalse(path.with_name("queue.json.tmp").exists())

    def test_running_operation_recovers_as_pending(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "queue.json"
            save_install_queue([self.item("running")], path)
            restored = load_install_queue(path)
        self.assertEqual(restored[0]["status"], "pending")

    def test_unknown_status_is_reset_to_pending(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "queue.json"
            path.write_text(json.dumps({"schema_version": 1,
                                        "items": [self.item("unknown")]}),
                            encoding="utf-8")
            self.assertEqual(load_install_queue(path)[0]["status"], "pending")

    def test_rejects_command_like_or_invalid_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "queue.json"
            with self.assertRaises(ValueError):
                save_install_queue([{"name": "x", "kind": [], "target": "apt"}], path)
            self.assertFalse(path.exists())

    def test_rejects_unsupported_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "queue.json"
            path.write_text(json.dumps({"schema_version": 9, "items": []}),
                            encoding="utf-8")
            with self.assertRaises(ValueError):
                load_install_queue(path)


if __name__ == "__main__":
    unittest.main()
