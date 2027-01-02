import tempfile
import unittest
from pathlib import Path

from uninstall_preview import build_uninstall_preview


class UninstallPreviewTests(unittest.TestCase):
    def test_inventory_counts_files_and_directories_without_modifying_them(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "application"
            root.mkdir()
            (root / "sub").mkdir()
            payload = root / "sub" / "data.bin"
            payload.write_bytes(b"raspberry")
            result = build_uninstall_preview(root)
            self.assertEqual(result["total_bytes"], 9)
            self.assertIn("sub/", result["entries"])
            self.assertIn("sub/data.bin", result["entries"])
            self.assertEqual(payload.read_bytes(), b"raspberry")

    def test_inventory_is_bounded_and_reports_omitted_entries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for index in range(5):
                (root / f"file-{index}.txt").write_text("x", encoding="utf-8")
            result = build_uninstall_preview(root, max_entries=2)
            self.assertEqual(len(result["entries"]), 2)
            self.assertEqual(result["omitted"], 3)
            self.assertEqual(result["total_bytes"], 5)

    def test_symlink_is_listed_without_counting_target_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / "outside.txt"
            target.write_text("outside data", encoding="utf-8")
            root = base / "application"
            root.mkdir()
            link = root / "outside-link"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks are not supported in this environment")
            result = build_uninstall_preview(root)
            self.assertEqual(result["total_bytes"], 0)
            self.assertEqual(result["entries"], ["outside-link [lien symbolique]"])
            self.assertTrue(target.exists())


if __name__ == "__main__":
    unittest.main()
