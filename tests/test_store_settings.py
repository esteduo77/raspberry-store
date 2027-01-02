import json
import tempfile
import unittest
from pathlib import Path

import main


class StoreSettingsTests(unittest.TestCase):
    def test_missing_file_returns_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            result = main.load_store_settings(Path(folder) / "missing.json")
        self.assertEqual(result, main.DEFAULT_SETTINGS)

    def test_load_ignores_unknown_and_non_boolean_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text(json.dumps({
                "desktop_notifications": False,
                "check_github_updates_when_opening": "yes",
                "unknown": True,
            }), encoding="utf-8")
            result = main.load_store_settings(path)
        self.assertFalse(result["desktop_notifications"])
        self.assertTrue(result["check_github_updates_when_opening"])
        self.assertNotIn("unknown", result)

    def test_save_and_reload_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nested" / "settings.json"
            expected = {
                "desktop_notifications": False,
                "check_github_updates_when_opening": False,
            }
            saved = main.save_store_settings(expected, path)
            self.assertEqual(saved, expected)
            self.assertEqual(main.load_store_settings(path), expected)
            self.assertFalse(path.with_name(path.name + ".tmp").exists())

    def test_save_rejects_non_boolean_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            with self.assertRaises(ValueError):
                main.save_store_settings({
                    "desktop_notifications": "false",
                    "check_github_updates_when_opening": True,
                }, path)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
