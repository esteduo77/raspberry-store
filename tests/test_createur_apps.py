import tempfile
import unittest
import zipfile
from pathlib import Path

import createur_apps


class ApplicationWorkshopTests(unittest.TestCase):
    def test_clean_name(self):
        self.assertEqual(createur_apps.clean_name("  Mon/App!!  "), "Mon App")

    def test_collect_files_ignores_dev_folders(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            (root / "main.py").write_text("print('ok')", encoding="utf-8")
            (root / ".venv").mkdir()
            (root / ".venv" / "ignored.py").write_text("", encoding="utf-8")
            found = createur_apps.collect_files([root])
            self.assertEqual(set(found), {"main.py"})

    def test_python_package_is_created_without_running_source(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "main.py"
            source.write_text("print('not executed')\n", encoding="utf-8")
            output, mode, _ = createur_apps.create_package([str(source)], "Test App", temp)
            self.assertEqual(mode, "python")
            self.assertTrue(output.is_file())
            with zipfile.ZipFile(output) as archive:
                self.assertIn("main.py", archive.namelist())
                self.assertIn("fichiers/main.py", archive.namelist())
                self.assertIn("manifest.json", archive.namelist())
                self.assertIn("print('not executed')", archive.read("fichiers/main.py").decode())

    def test_archive_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "unsafe.zip"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("../outside.txt", "unsafe")
            with self.assertRaises(ValueError):
                createur_apps.extract_archive(source, Path(temp) / "out")


if __name__ == "__main__":
    unittest.main()
