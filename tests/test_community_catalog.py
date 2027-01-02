import json
import tempfile
import unittest
from pathlib import Path

from community_catalog import add_community_app, update_community_app_metadata, validate_community_app


class CommunityCatalogTests(unittest.TestCase):
    def valid_app(self, **changes):
        item = {
            "name": "Firefox",
            "description": "Navigateur Web",
            "kind": "apt",
            "target": "firefox",
            "logo": "firefox",
        }
        item.update(changes)
        return item

    def test_validates_native_package(self):
        result = validate_community_app(self.valid_app())
        self.assertEqual(result["target"], "firefox")

    def test_rejects_unsafe_web_url(self):
        with self.assertRaises(ValueError):
            validate_community_app(self.valid_app(
                kind="web", target="http://example.org"))

    def test_rejects_invalid_apt_target(self):
        with self.assertRaises(ValueError):
            validate_community_app(self.valid_app(target="firefox; rm -rf /"))

    def test_adds_and_reloads_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            added = add_community_app(path, self.valid_app())
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(added["name"], "Firefox")
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["apps"][0]["target"], "firefox")

    def test_duplicate_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            add_community_app(path, self.valid_app())
            with self.assertRaises(ValueError):
                add_community_app(path, self.valid_app())

    def test_existing_catalog_is_not_overwritten_on_invalid_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            add_community_app(path, self.valid_app())
            before = path.read_text(encoding="utf-8")
            with self.assertRaises(ValueError):
                add_community_app(path, self.valid_app(target=";bad"))
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_updates_category_and_description(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            add_community_app(path, self.valid_app())
            updated = update_community_app_metadata(
                path, "Firefox", "Navigateurs", "Navigateur modifié")
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(updated["category"], "Navigateurs")
        self.assertEqual(data["apps"][0]["description"], "Navigateur modifié")

    def test_rejects_empty_or_long_category(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            add_community_app(path, self.valid_app())
            with self.assertRaises(ValueError):
                update_community_app_metadata(path, "Firefox", " ")
            with self.assertRaises(ValueError):
                update_community_app_metadata(path, "Firefox", "x" * 61)


if __name__ == "__main__":
    unittest.main()
