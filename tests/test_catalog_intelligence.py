import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import catalog_intelligence as ci


class CatalogIntelligenceTests(unittest.TestCase):
    def test_check_icon_file_accepts_supported_nonempty_icon(self):
        with tempfile.TemporaryDirectory() as folder:
            icon = Path(folder) / "icon.png"
            icon.write_bytes(b"x" * 128)
            self.assertTrue(ci.check_icon_file(icon))

    def test_check_icon_file_rejects_tiny_or_unknown_file(self):
        with tempfile.TemporaryDirectory() as folder:
            tiny = Path(folder) / "tiny.png"
            tiny.write_bytes(b"x" * 10)
            unknown = Path(folder) / "icon.exe"
            unknown.write_bytes(b"x" * 128)
            self.assertFalse(ci.check_icon_file(tiny))
            self.assertFalse(ci.check_icon_file(unknown))

    @patch.object(ci, "system_architecture", return_value="arm64")
    @patch.object(ci.shutil, "which", return_value="/usr/bin/apt-cache")
    @patch.object(ci, "_run")
    def test_apt_audit_reports_architecture_mismatch(self, run, _which, _arch):
        run.side_effect = [
            (0, "Candidate: 1.0", ""),
            (0, "Architecture: amd64\n", "")
        ]
        result = ci.audit_app("Example", "apt", "example")
        self.assertEqual(result["status"], "incompatible")
        self.assertIn("amd64", result["detail"])

    @patch.object(ci, "system_architecture", return_value="arm64")
    @patch.object(ci.shutil, "which", return_value="/usr/bin/apt-cache")
    @patch.object(ci, "_run")
    def test_apt_audit_marks_missing_candidate_unknown(self, run, _which, _arch):
        run.return_value = (0, "Candidate: (none)", "")
        result = ci.audit_app("Example", "apt", "missing")
        self.assertEqual(result["status"], "unknown")

    def test_operation_log_keeps_valid_entries_when_one_line_is_corrupt(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "operations.jsonl"
            with patch.object(ci, "OPERATIONS_FILE", log):
                ci.record_operation("Demo", "install", "success", "OK",
                                    app_id="org.demo.App", source="flatpak",
                                    exit_code=0, duration_ms=1250)
                with log.open("a", encoding="utf-8") as stream:
                    stream.write("{ligne invalide}\\n")
                ci.record_operation("Second", "update", "failed", "Erreur")
                entries = ci.read_operations()
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0]["app_id"], "org.demo.App")
            self.assertEqual(entries[0]["source"], "flatpak")
            self.assertEqual(entries[0]["exit_code"], 0)
            self.assertEqual(entries[0]["duration_ms"], 1250)
            self.assertEqual(entries[1]["name"], "Second")

    def test_operation_log_rejects_invalid_limits(self):
        self.assertEqual(ci.read_operations(0), [])
        self.assertEqual(ci.read_operations(-1), [])
        self.assertEqual(ci.read_operations(True), [])

    @patch.object(ci, "read_history", return_value=[
        {"kind": "apt", "action": "install", "target": "tracked"},
        {"kind": "apt", "action": "remove", "target": "ignored"}
    ])
    @patch.object(ci.shutil, "which", return_value="/usr/bin/apt")
    @patch.object(ci, "_run", return_value=(0, "tracked/stable 2.0 arm64 [upgradable from: 1.0]", ""))
    def test_tracked_updates_only_returns_tracked_installs(self, _run_mock, _which, _history):
        result = ci.tracked_apt_updates()
        self.assertEqual([item["package"] for item in result], ["tracked"])


if __name__ == "__main__":
    unittest.main()
