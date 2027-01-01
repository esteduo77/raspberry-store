import struct
import tempfile
import unittest
from pathlib import Path

import windows_apps


class WindowsAppsTests(unittest.TestCase):
    def test_reads_x64_pe_architecture(self):
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / 'sample.exe'
            header = bytearray(64)
            header[:2] = b'MZ'
            struct.pack_into('<I', header, 0x3C, 64)
            executable.write_bytes(bytes(header) + b'PE\0\0' + struct.pack('<H', 0x8664))
            self.assertEqual(windows_apps.exe_architecture(executable), 'x64')

    def test_rejects_non_pe_file(self):
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / 'not-an-exe.exe'
            executable.write_bytes(b'not a PE file')
            with self.assertRaises(ValueError):
                windows_apps.exe_architecture(executable)

    def test_reads_available_wine_apt_candidate(self):
        output = "wine:\n  Installed: (none)\n  Candidate: 9.0-2\n"
        self.assertEqual(windows_apps.wine_apt_candidate(output), "9.0-2")

    def test_rejects_missing_wine_apt_candidate(self):
        output = "wine:\n  Installed: (none)\n  Candidate: (none)\n"
        self.assertIsNone(windows_apps.wine_apt_candidate(output))

    def test_wine_install_plan_rejects_removing_existing_packages(self):
        self.assertFalse(windows_apps.wine_install_plan_is_safe(
            "Inst libexample (2.0)\\nRemv important-package [1.0]\\n"))

    def test_wine_install_plan_accepts_non_destructive_simulation(self):
        self.assertTrue(windows_apps.wine_install_plan_is_safe(
            "Inst libexample (2.0)\\nConf libexample (2.0)\\n"))

    def test_wine_environment_is_isolated_per_prefix(self):
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder) / 'wine-prefix'
            env = windows_apps.wine_environment(prefix)
            self.assertEqual(env['WINEPREFIX'], str(prefix))
            self.assertEqual(env['WINEDLLOVERRIDES'], 'winemenubuilder.exe=d')


if __name__ == '__main__':
    unittest.main()
