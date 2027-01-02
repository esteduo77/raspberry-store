import base64
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from signed_catalog import (
    canonical_signed_payload,
    merge_verified_catalog,
    verify_signed_catalog_bundle,
)


class SignedCatalogTests(unittest.TestCase):
    def make_bundle(self, version=1):
        return {
            "bundle_schema_version": 1,
            "catalog_version": version,
            "generated_at": 1800000000,
            "catalog": {
                "schema_version": 1,
                "apps": [{
                    "name": "Firefox",
                    "description": "Navigateur",
                    "kind": "apt",
                    "target": "firefox",
                    "logo": "firefox",
                }],
            },
            "signature": base64.b64encode(b"x" * 64).decode("ascii"),
        }

    def test_canonical_payload_is_stable(self):
        bundle = self.make_bundle()
        first = canonical_signed_payload(bundle)
        bundle["catalog"] = dict(reversed(list(bundle["catalog"].items())))
        self.assertEqual(first, canonical_signed_payload(bundle))

    def test_valid_signature_returns_catalog_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder) / "trusted.pem"
            key.write_text("test public key", encoding="utf-8")
            with patch("signed_catalog.subprocess.run",
                       return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
                result = verify_signed_catalog_bundle(self.make_bundle(), key)
        self.assertEqual(result["catalog_version"], 1)
        self.assertEqual(result["valid_count"], 1)
        self.assertIn("-verify", run.call_args.args[0])

    def test_rejects_bad_signature(self):
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder) / "trusted.pem"
            key.write_text("test public key", encoding="utf-8")
            failed = subprocess.CompletedProcess([], 1, "", "bad signature")
            with patch("signed_catalog.subprocess.run", return_value=failed):
                with self.assertRaisesRegex(ValueError, "Signature invalide"):
                    verify_signed_catalog_bundle(self.make_bundle(), key)

    def test_rejects_rollback_version(self):
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder) / "trusted.pem"
            key.write_text("test public key", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "plus récente"):
                verify_signed_catalog_bundle(self.make_bundle(3), key, minimum_version=3)

    def test_rejects_invalid_catalog_before_signature_check(self):
        bundle = self.make_bundle()
        bundle["catalog"]["apps"][0]["target"] = "bad;command"
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder) / "trusted.pem"
            key.write_text("test public key", encoding="utf-8")
            with patch("signed_catalog.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "Catalogue signé invalide"):
                    verify_signed_catalog_bundle(bundle, key)
                run.assert_not_called()

    def test_merge_records_version_and_blocks_downgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            verified = {
                "catalog_version": 4,
                "catalog": self.make_bundle()["catalog"],
            }
            self.assertEqual(merge_verified_catalog(path, verified), 1)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["signed_catalog_version"], 4)
            with self.assertRaisesRegex(ValueError, "déjà été importée"):
                merge_verified_catalog(path, verified)


if __name__ == "__main__":
    unittest.main()
