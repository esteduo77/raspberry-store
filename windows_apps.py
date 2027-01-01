#!/usr/bin/env python3
"""Installation et lancement d'applications Windows dans Raspberry Store.

Nécessite Raspberry Pi OS 64 bits et Wine x86/x64 déjà installé.
Le module ne télécharge pas et n'installe pas Wine.
"""
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import time
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox

MACHINES = {0x14C: "x86 (32 bits)", 0x8664: "x64", 0xAA64: "ARM64"}



def wine_apt_candidate(output):
    """Lit la version Candidate renvoyée par apt-cache policy."""
    match = re.search(r"^\s*Candidate:\s*(\S+)", output, re.MULTILINE)
    candidate = match.group(1) if match else "(none)"
    return candidate if candidate not in ("(none)", "(unknown)") else None


def wine_install_plan_is_safe(output):
    """Refuse une simulation APT qui prévoit de retirer des paquets."""
    return not re.search(r"^Remv\s", output, re.MULTILINE)


def install_wine(root):
    """Installe Box64 et Wine x86-64 uniquement si les dépôts APT les fournissent."""
    if platform.machine().lower() not in ("aarch64", "arm64"):
        messagebox.showerror(
            "Wine",
            "Cette installation Box64 est réservée à Raspberry Pi OS 64 bits (ARM64).")
        return False

    box64 = shutil.which("box64")
    if box64 and find_wine():
        messagebox.showinfo(
            "Wine prêt",
            "Box64 et Wine sont déjà accessibles. Tu peux essayer d'installer un programme Windows.")
        return True

    required_tools = ("apt-cache", "apt-get", "dpkg", "pkexec")
    if any(not shutil.which(tool) for tool in required_tools):
        messagebox.showerror(
            "Wine",
            "APT, dpkg ou pkexec est indisponible. Aucun changement n'a été effectué.")
        return False

    try:
        foreign = subprocess.run(
            ["dpkg", "--print-foreign-architectures"],
            capture_output=True, text=True, timeout=15, check=True).stdout.split()
        if "amd64" not in foreign:
            messagebox.showwarning(
                "Préparation nécessaire",
                "L'architecture amd64 n'est pas activée dans APT. "
                "Raspberry Store ne modifie pas automatiquement les architectures du système. "
                "Aucun paquet n'a été installé.")
            return False

        packages = ("box64", "wine64:amd64")
        unavailable = []
        versions = []
        for package in packages:
            policy = subprocess.run(
                ["apt-cache", "policy", package],
                capture_output=True, text=True, timeout=20, check=True)
            candidate = wine_apt_candidate(policy.stdout)
            if not candidate:
                unavailable.append(package)
            else:
                versions.append(package + " (" + candidate + ")")

        if unavailable:
            messagebox.showwarning(
                "Wine indisponible dans les dépôts",
                "Paquet(s) sans version candidate : " + ", ".join(unavailable) + ".\n\n"
                "Raspberry Store n'ajoute aucun dépôt tiers et n'exécute aucun script externe. "
                "Aucun changement n'a été effectué.")
            return False

        simulation = subprocess.run(
            ["apt-get", "-s", "install", "--no-install-recommends", *packages],
            capture_output=True, text=True, timeout=60)
        if simulation.returncode != 0:
            details = (simulation.stderr or simulation.stdout)[-1400:]
            messagebox.showerror(
                "Installation Wine impossible",
                "APT ne peut pas résoudre les dépendances. Aucun paquet n'a été installé.\n\n"
                + details)
            return False
        if not wine_install_plan_is_safe(simulation.stdout):
            messagebox.showerror(
                "Installation Wine bloquée",
                "La simulation prévoit de supprimer des paquets existants. "
                "Pour protéger le système, Raspberry Store annule l'installation.")
            return False

        if not messagebox.askyesno(
            "Installer Wine + Box64",
            "Paquets proposés : " + ", ".join(versions) + ".\n\n"
            "APT installera ces paquets et leurs dépendances depuis les dépôts déjà configurés. "
            "La simulation ne prévoit aucune suppression. Continuer ?"):
            return False

        result = subprocess.run(
            ["pkexec", "apt-get", "install", "-y", "--no-install-recommends", *packages],
            timeout=900)
        if result.returncode != 0:
            messagebox.showerror(
                "Installation inachevée",
                "APT n'a pas terminé l'installation. Vérifie le gestionnaire de paquets puis réessaie.")
            return False

        if not shutil.which("box64") or not find_wine():
            messagebox.showwarning(
                "Vérification incomplète",
                "APT a terminé, mais Box64 ou Wine reste introuvable dans le PATH. "
                "Redémarre Raspberry Store et vérifie les paquets installés.")
            return False

        messagebox.showinfo(
            "Wine installé",
            "Box64 et Wine sont accessibles. La compatibilité reste variable : "
            "tous les programmes Windows ne fonctionneront pas sur Raspberry Pi.")
        return True
    except (OSError, subprocess.SubprocessError) as error:
        messagebox.showerror("Installation Wine impossible", str(error))
        return False

def find_wine():
    return shutil.which("wine") or shutil.which("wine64")


def system_problem():
    if platform.machine().lower() not in ("aarch64", "arm64"):
        return "Les applications Windows via Wine nécessitent ici Raspberry Pi OS 64 bits (ARM64)."
    if not shutil.which("box64"):
        return (
            "Box64 est introuvable. Utilise le bouton « Installer Wine + Box64 » dans l'onglet "
            "Installation pour vérifier les paquets compatibles."
        )
    if not find_wine():
        return (
            "Wine est introuvable. Utilise le bouton « Installer Wine + Box64 » dans l'onglet "
            "Installation, puis relance Raspberry Store."
        )
    return None


def exe_architecture(path):
    with open(path, "rb") as file:
        header = file.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise ValueError("Ce fichier n'est pas un programme Windows valide.")
        file.seek(struct.unpack_from("<I", header, 0x3C)[0])
        signature = file.read(6)
    if len(signature) < 6 or signature[:4] != b"PE\0\0":
        raise ValueError("Programme DOS/16 bits, fichier abîmé ou format PE non reconnu.")
    return MACHINES.get(struct.unpack_from("<H", signature, 4)[0], "inconnue")


def wine_environment(prefix):
    env = os.environ.copy()
    env["WINEPREFIX"] = str(prefix)
    env.setdefault("WINEDEBUG", "-all")
    env["WINEDLLOVERRIDES"] = "winemenubuilder.exe=d"
    return env


def wait_process(root, command, env):
    process = subprocess.Popen(command, env=env)
    while process.poll() is None:
        root.update()
        time.sleep(0.1)
    return process.returncode


def list_programs(prefix):
    drive = prefix / "drive_c"
    programs = set()
    for folder, subfolders, files in os.walk(drive):
        if Path(folder) == drive:
            subfolders[:] = [d for d in subfolders if d.lower() != "windows"]
        for filename in files:
            if filename.lower().endswith(".exe") and not filename.lower().startswith(("unins", "setup")):
                programs.add(Path(folder) / filename)
    return programs


def choose_program(prefix, new_programs):
    programs = sorted(new_programs, key=lambda p: p.stat().st_size, reverse=True)
    if len(programs) == 1:
        return programs[0]
    if programs:
        proposed = programs[0]
        if messagebox.askyesno("Programme principal", f"Le programme à lancer est-il « {proposed.name} » ?"):
            return proposed
    selected = filedialog.askopenfilename(
        title="Choisis le programme à lancer",
        initialdir=str(prefix / "drive_c"),
        filetypes=[("Programmes Windows", "*.exe *.EXE")])
    return Path(selected) if selected else None


def create_shortcut(name, app_folder, app_id, desktop):
    clean_name = " ".join(name.split()).replace("\n", " ").replace("\r", " ")
    script = Path(__file__).resolve()
    shortcut = desktop / f"Raspberry-Store-{app_id}.desktop"
    shortcut.write_text(
        "[Desktop Entry]\nType=Application\n"
        f"Name={clean_name}\n"
        f'Exec=python3 "{script}" --run "{app_folder}"\n'
        "Icon=application-x-ms-dos-executable\nTerminal=false\nCategories=Utility;\n",
        encoding="utf-8")
    shortcut.chmod(0o755)
    return shortcut


def install_windows_app(root, source, name, apps_dir, desktop):
    source = Path(source).resolve()
    suffix = source.suffix.lower()
    if suffix not in (".exe", ".msi") or not source.is_file():
        messagebox.showerror("Format non pris en charge", "Choisis un fichier .exe ou .msi existant.")
        return None
    problem = system_problem()
    if problem:
        messagebox.showerror("Applications Windows", problem)
        return None
    architecture = "MSI (architecture à déterminer par Wine)"
    if suffix == ".exe":
        try:
            architecture = exe_architecture(source)
        except (OSError, ValueError) as error:
            messagebox.showerror("Applications Windows", str(error))
            return None
    if not messagebox.askyesno(
            "Confirmer l'installation",
            "Wine exécute des programmes Windows avec les droits de ton compte et peut accéder à tes fichiers. "
            "N'installe que des fichiers provenant d'une source de confiance.\n\n"
            f"Architecture détectée : {architecture}.\n"
            "La compatibilité avec ARM64 n'est pas garantie. Continuer ?"):
        return None

    portable = suffix == ".exe" and not messagebox.askyesno(
        "Type de fichier",
        "Ce fichier est-il un installeur ?\n\nOui : il installe une application.\nNon : c'est l'application elle-même (portable).")
    app_id = uuid.uuid4().hex[:12]
    apps_dir = Path(apps_dir).resolve()
    desktop = Path(desktop).resolve()
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop.mkdir(parents=True, exist_ok=True)
    app_folder = apps_dir / app_id
    prefix = app_folder / "prefix"
    env = wine_environment(prefix)
    wine = find_wine()
    success = False
    try:
        prefix.mkdir(parents=True)
        if wait_process(root, [wine, "wineboot", "-i"], env) != 0:
            raise RuntimeError("Wine n'a pas pu préparer son environnement.")
        if portable:
            target_folder = prefix / "drive_c" / "portable"
            target_folder.mkdir(parents=True)
            program = target_folder / source.name
            shutil.copy2(source, program)
        else:
            before = list_programs(prefix)
            command = [wine, "msiexec", "/i", str(source)] if suffix == ".msi" else [wine, str(source)]
            code = wait_process(root, command, env)
            if shutil.which("wineserver"):
                wait_process(root, ["wineserver", "-w"], env)
            new_programs = list_programs(prefix) - before
            if code != 0 and not new_programs:
                raise RuntimeError(f"L'installeur a échoué (code {code}).")
            program = choose_program(prefix, new_programs)
            if program is None:
                return None
        program = Path(program).resolve()
        if not program.is_relative_to(app_folder):
            raise RuntimeError("Le programme choisi est en dehors de l'environnement isolé de l'application.")
        metadata = {
            "id": app_id, "name": name, "description": "Application Windows — " + architecture,
            "kind": "windows", "type": "windows",
            "program": program.relative_to(app_folder).as_posix(),
            "installed_at": int(time.time())
        }
        (app_folder / "application.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        create_shortcut(name, app_folder, app_id, desktop)
        success = True
        messagebox.showinfo("Raspberry Store", name + " a été ajoutée.")
        return app_folder
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        messagebox.showerror("Installation impossible", str(error))
        return None
    finally:
        if not success:
            shutil.rmtree(app_folder, ignore_errors=True)


def run_windows_app(app_folder):
    problem = system_problem()
    if problem:
        raise RuntimeError(problem)
    app_folder = Path(app_folder).resolve()
    metadata = json.loads((app_folder / "application.json").read_text(encoding="utf-8"))
    program = (app_folder / metadata["program"]).resolve()
    if not program.is_relative_to(app_folder) or not program.is_file():
        raise RuntimeError("Le programme enregistré est introuvable ou son chemin est invalide.")
    subprocess.Popen(
        [find_wine(), str(program)], cwd=program.parent,
        env=wine_environment(app_folder / "prefix"))


def main():
    import sys
    arguments = sys.argv[1:]
    if len(arguments) == 2 and arguments[0] == "--run":
        run_windows_app(arguments[1])
    else:
        print("Ce module est utilisé par Raspberry Store pour installer et lancer les applications Windows.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Applications Windows", str(error))
        root.destroy()
