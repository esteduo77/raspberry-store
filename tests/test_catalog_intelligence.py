import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import catalog_intelligence as ci


class CatalogIntelligenceTests(unittest.TestCase):
    def test_read_os_release_extracts_only_supported_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            release = Path(folder) / "os-release"
            release.write_text(
                'ID=raspbian\nID_LIKE="debian"\nVERSION_ID="12"\n'
                'PRETTY_NAME="Raspberry Pi OS 12"\nIGNORED=value\n',
                encoding="utf-8")
            profile = ci.read_os_release(release)
            self.assertEqual(profile["ID"], "raspbian")
            self.assertEqual(profile["ID_LIKE"], "debian")
            self.assertEqual(profile["VERSION_ID"], "12")
            self.assertNotIn("IGNORED", profile)

    @patch.object(ci, "system_architecture", return_value="arm64")
    @patch.object(ci, "read_os_release", return_value={
        "ID": "raspbian", "ID_LIKE": "debian", "VERSION_ID": "12",
        "PRETTY_NAME": "Raspberry Pi OS 12"})
    def test_system_profile_reports_os_and_architecture(self, _release, _arch):
        profile = ci.system_profile()
        self.assertEqual(profile["architecture"], "arm64")
        self.assertEqual(profile["os_id"], "raspbian")
        self.assertEqual(profile["os_like"], ["debian"])
        self.assertEqual(profile["os_version"], "12")

    def test_declared_compatibility_accepts_matching_constraints(self):
        result = ci.assess_declared_compatibility(
            {"supported_architectures": ["arm64", "armhf"],
             "supported_os": ["raspbian", "debian"], "min_os_version": "11"},
            {"architecture": "arm64", "os_id": "raspbian",
             "os_like": ["debian"], "os_version": "12"})
        self.assertEqual(result["status"], "declared-compatible")

    def test_declared_compatibility_rejects_architecture_and_os_mismatch(self):
        result = ci.assess_declared_compatibility(
            {"supported_architectures": ["amd64"], "supported_os": ["ubuntu"],
             "min_os_version": "13"},
            {"architecture": "arm64", "os_id": "raspbian",
             "os_like": ["debian"], "os_version": "12"})
        self.assertEqual(result["status"], "incompatible")
        self.assertIn("architecture", result["detail"])
        self.assertIn("système requis", result["detail"])
        self.assertIn("version OS", result["detail"])

    def test_declared_compatibility_does_not_claim_launch_success_without_constraints(self):
        result = ci.assess_declared_compatibility(
            {}, {"architecture": "arm64", "os_id": "raspbian",
                 "os_like": ["debian"], "os_version": "12"})
        self.assertEqual(result["status"], "unknown")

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
                    stream.write("{ligne invalide}\n")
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


    def test_elf_inspection_rejects_non_elf_without_running_it(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "not-elf"
            candidate.write_text("not a binary", encoding="utf-8")
            with patch.object(ci.shutil, "which") as which:
                result = ci.inspect_elf_dependencies(candidate)
            self.assertEqual(result["status"], "not-elf")
            which.assert_not_called()

    @patch.object(ci.shutil, "which", side_effect=lambda name: "/usr/bin/" + name)
    @patch.object(ci, "_run")
    def test_elf_inspection_reports_missing_needed_libraries(self, run, _which):
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "demo"
            candidate.write_bytes(bytes([127]) + b"ELF" + bytes(32))
            run.side_effect = [
                (0, "Machine: AArch64", ""),
                (0, " 0x00000001 (NEEDED) Shared library: [libc.so.6]\n"
                    " 0x00000001 (NEEDED) Shared library: [libmissing.so.1]", ""),
                (0, "  libc.so.6 (libc6,AArch64) => /lib/libc.so.6", "")
            ]
            result = ci.inspect_elf_dependencies(candidate)
            self.assertEqual(result["status"], "missing")
            self.assertEqual(result["architecture"], "AArch64")
            self.assertEqual(result["needed"], ["libc.so.6", "libmissing.so.1"])
            self.assertEqual(result["missing"], ["libmissing.so.1"])
            self.assertEqual(run.call_args_list[0].args[0][:2], ["readelf", "-h"])
            self.assertEqual(run.call_args_list[1].args[0][:2], ["readelf", "-d"])
            self.assertEqual(run.call_args_list[2].args[0][:2], ["ldconfig", "-p"])

    @patch.object(ci.shutil, "which", return_value="/usr/bin/readelf")
    @patch.object(ci, "_run")
    def test_elf_inspection_handles_static_elf_without_needed_entries(self, run, _which):
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "static"
            candidate.write_bytes(bytes([127]) + b"ELF" + bytes(32))
            run.side_effect = [
                (0, "Machine: AArch64", ""),
                (0, "There is no dynamic section in this file.", "")
            ]
            result = ci.inspect_elf_dependencies(candidate)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["needed"], [])
            self.assertEqual(result["missing"], [])

    @patch.object(ci.shutil, "which", return_value=None)
    def test_elf_inspection_reports_missing_readelf(self, _which):
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "demo"
            candidate.write_bytes(bytes([127]) + b"ELF" + bytes(32))
            result = ci.inspect_elf_dependencies(candidate)
            self.assertEqual(result["status"], "unknown")
            self.assertIn("readelf", result["detail"])


    def test_record_operation_writes_bounded_stdout_and_stderr_log(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            operations = root / "operations.jsonl"
            logs = root / "operation-logs"
            with patch.object(ci, "STATE_DIR", root), \
                 patch.object(ci, "OPERATIONS_FILE", operations), \
                 patch.object(ci, "OPERATION_LOG_DIR", logs):
                ci.record_operation(
                    "Demo", "install", "failed", "Erreur",
                    app_id="demo.app", source="apt", exit_code=1,
                    duration_ms=125, stdout="sortie test", stderr="erreur test")
                entries = ci.read_operations()
            self.assertEqual(len(entries), 1)
            entry = entries[0]
            self.assertEqual(entry["app_id"], "demo.app")
            self.assertEqual(entry["source"], "apt")
            self.assertEqual(entry["exit_code"], 1)
            self.assertEqual(entry["duration_ms"], 125)
            log_path = logs / entry["log_file"]
            content = log_path.read_text(encoding="utf-8")
            self.assertIn("sortie test", content)
            self.assertIn("erreur test", content)

    def test_record_operation_truncates_large_log(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(ci, "STATE_DIR", root), \
                 patch.object(ci, "OPERATIONS_FILE", root / "operations.jsonl"), \
                 patch.object(ci, "OPERATION_LOG_DIR", root / "operation-logs"):
                ci.record_operation("Demo", "install", "failed", stdout="x" * 200000)
                entry = ci.read_operations()[0]
            self.assertTrue(entry["log_truncated"])
            self.assertLessEqual(
                (root / "operation-logs" / entry["log_file"]).stat().st_size,
                ci.MAX_OPERATION_LOG_BYTES)


if __name__ == "__main__":
    unittest.main()
