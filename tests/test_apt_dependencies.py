import subprocess
import unittest
from unittest.mock import patch

import main


class AptDependencyInstallerTests(unittest.TestCase):
    def setUp(self):
        self.store = main.RaspberryStore.__new__(main.RaspberryStore)
        self.store.root = None
        self.which = patch("main.shutil.which", return_value="/usr/bin/tool")
        self.which.start()
        self.addCleanup(self.which.stop)

    def test_empty_dependencies_do_nothing(self):
        with patch("main.subprocess.run") as run:
            self.store.install_declared_apt_dependencies([])
        run.assert_not_called()

    def test_rejects_invalid_package_name_before_running_commands(self):
        with patch("main.subprocess.run") as run:
            with self.assertRaises(ValueError):
                self.store.install_declared_apt_dependencies(["libc6;touch"])
        run.assert_not_called()

    def test_rejects_more_than_thirty_packages(self):
        with patch("main.subprocess.run") as run:
            with self.assertRaises(ValueError):
                self.store.install_declared_apt_dependencies(
                    [f"package-{index}" for index in range(31)])
        run.assert_not_called()

    def test_rejects_unavailable_package(self):
        missing = subprocess.CompletedProcess([], 100, "", "not found")
        with patch("main.subprocess.run", return_value=missing):
            with self.assertRaisesRegex(RuntimeError, "dépôts APT configurés"):
                self.store.install_declared_apt_dependencies(["package-one"])

    def test_rejects_plan_that_removes_installed_packages(self):
        available = subprocess.CompletedProcess([], 0, "Package: package-one\n", "")
        simulation = subprocess.CompletedProcess(
            [], 0, "Remv desktop-environment [1.0]\nInst package-one (2.0)\n", "")
        with patch("main.subprocess.run", side_effect=[available, simulation]):
            with self.assertRaisesRegex(RuntimeError, "retirer des paquets"):
                self.store.install_declared_apt_dependencies(["package-one"])

    def test_user_can_cancel_after_safe_simulation(self):
        available = subprocess.CompletedProcess([], 0, "Package: package-one\n", "")
        simulation = subprocess.CompletedProcess([], 0, "Inst package-one (2.0)\n", "")
        with patch("main.subprocess.run", side_effect=[available, simulation]), \
             patch("main.messagebox.askyesno", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "annulée"):
                self.store.install_declared_apt_dependencies(["package-one"])

    def test_installs_deduplicated_packages_only_after_safe_simulation_and_confirmation(self):
        available = subprocess.CompletedProcess([], 0, "Package: package-one\n", "")
        simulation = subprocess.CompletedProcess([], 0, "Inst package-one (2.0)\n", "")
        installed = subprocess.CompletedProcess([], 0, "", "")
        with patch("main.subprocess.run", side_effect=[available, simulation, installed]) as run, \
             patch("main.messagebox.askyesno", return_value=True) as confirm:
            self.store.install_declared_apt_dependencies(["package-one", "package-one"])
        self.assertEqual(run.call_count, 3)
        self.assertEqual(
            run.call_args.args[0],
            ["pkexec", "apt-get", "install", "-y", "--no-install-recommends", "package-one"])
        confirm.assert_called_once()


if __name__ == "__main__":
    unittest.main()
