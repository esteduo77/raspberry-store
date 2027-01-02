import json
import tempfile
import unittest
from pathlib import Path

from community_catalog import (add_community_app, update_community_app_metadata,
                               validate_community_app, validate_community_catalog)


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



    def test_catalog_validator_reports_duplicate_entries(self):
        item = self.valid_app()
        report = validate_community_catalog({"schema_version": 1, "apps": [item, item]})
        self.assertFalse(report["valid"])
        self.assertTrue(any("doublon" in error for error in report["errors"]))

    def test_catalog_validator_rejects_invalid_optional_metadata(self):
        item = self.valid_app(category="Outils", homepage="http://example.org")
        report = validate_community_catalog({"schema_version": 1, "apps": [item]})
        self.assertFalse(report["valid"])
        self.assertTrue(any("homepage" in error for error in report["errors"]))

    def test_catalog_validator_warns_about_unknown_fields(self):
        item = self.valid_app(extra_field="ignored")
        report = validate_community_catalog({"schema_version": 1, "apps": [item]})
        self.assertTrue(report["valid"])
        self.assertTrue(report["warnings"])

    def test_validated_optional_metadata_is_preserved(self):
        item = self.valid_app(category="Navigateurs", tags=["internet"],
                              homepage="https://example.org/")
        result = validate_community_app(item)
        self.assertEqual(result["category"], "Navigateurs")
        self.assertEqual(result["tags"], ["internet"])

    def test_preserves_declared_compatibility_fields(self):
        item = self.valid_app(
            supported_architectures=["arm64", "armhf"],
            supported_os=["raspbian", "debian"],
            min_os_version="12")
        result = validate_community_app(item)
        self.assertEqual(result["supported_architectures"], ["arm64", "armhf"])
        self.assertEqual(result["supported_os"], ["raspbian", "debian"])
        self.assertEqual(result["min_os_version"], "12")

    def test_rejects_invalid_compatibility_metadata(self):
        with self.assertRaises(ValueError):
            validate_community_app(self.valid_app(
                supported_architectures=["arm64; apt install something"]))
        with self.assertRaises(ValueError):
            validate_community_app(self.valid_app(min_os_version="12;bad"))


if __name__ == "__main__":
    unittest.main()
