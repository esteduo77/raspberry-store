#!/usr/bin/env python3
"""Atelier d'applications Raspberry Store : analyse et prépare des ZIP sans lancer les sources."""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

MAX_OCTETS = 500 * 1024 * 1024
MAX_MEMBERS = 10000
IGNORES = {".git", ".venv", "__pycache__", "node_modules"}
PYTHON_PACKAGES = {
    "PIL": "pillow", "cv2": "opencv-python-headless", "numpy": "numpy",
    "requests": "requests", "pygame": "pygame", "flask": "flask",
    "yaml": "PyYAML", "bs4": "beautifulsoup4", "serial": "pyserial",
    "gpiozero": "gpiozero", "matplotlib": "matplotlib", "pandas": "pandas",
}
INTERPRETERS = {
    ".sh": ("bash", "bash"), ".js": ("node", "nodejs"), ".rb": ("ruby", "ruby"),
    ".pl": ("perl", "perl"), ".lua": ("lua", "lua5.4"), ".php": ("php", "php-cli"),
    ".jar": ("java", "default-jre"), ".love": ("love", "love"),
}
ELF_MODES = {3: "qemu-i386", 62: "box64", 40: "native", 183: "native",
             243: "qemu-riscv64", 20: "qemu-ppc", 21: "qemu-ppc64le", 8: "qemu-mips"}


def clean_name(value):
    value = re.sub(r"[^\w .-]", " ", str(value), flags=re.UNICODE)
    return " ".join(value.split()).strip(". ")[:60] or "Mon application"


def elf_machine(path):
    try:
        with Path(path).open("rb") as stream:
            header = stream.read(20)
    except OSError:
        return None
    if len(header) < 20 or header[:4] != b"\x7fELF":
        return None
    endian = "little" if header[5] == 1 else "big" if header[5] == 2 else None
    if endian is None:
        return None
    return int.from_bytes(header[18:20], endian)


def collect_files(sources):
    files = {}
    total = 0
    for raw in sources:
        source = Path(raw).expanduser().resolve()
        if not source.exists():
            raise ValueError(f"Fichier introuvable : {source}")
        candidates = ([p for p in source.rglob("*") if p.is_file() and not p.is_symlink()
                       and not (IGNORES & set(p.relative_to(source).parts))]
                      if source.is_dir() else [source])
        for path in candidates:
            relative = path.relative_to(source).as_posix() if source.is_dir() else path.name
            safe = PurePosixPath(relative)
            if safe.is_absolute() or ".." in safe.parts or relative in files:
                raise ValueError(f"Chemin de fichier invalide ou en double : {relative}")
            size = path.stat().st_size
            total += size
            if total > MAX_OCTETS:
                raise ValueError("La sélection dépasse 500 Mo.")
            files[relative] = path
    if not files:
        raise ValueError("Aucun fichier exploitable dans la sélection.")
    return files


def _safe_member(name):
    path = PurePosixPath(name.replace("\\", "/"))
    return not path.is_absolute() and ".." not in path.parts and bool(path.parts)


def extract_archive(source, destination):
    """Extrait uniquement les fichiers réguliers et dossiers dans une destination contrôlée."""
    destination = Path(destination).resolve()
    count = 0
    total = 0
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            if len(members) > MAX_MEMBERS:
                raise ValueError("Archive refusée : trop de fichiers.")
            for info in members:
                if not _safe_member(info.filename):
                    raise ValueError(f"Chemin dangereux dans l'archive : {info.filename}")
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValueError("Les liens symboliques dans les ZIP ne sont pas acceptés.")
                total += info.file_size
                count += 1
                if total > MAX_OCTETS:
                    raise ValueError("Archive trop volumineuse après extraction.")
                target = (destination / PurePosixPath(info.filename)).resolve()
                if destination not in target.parents and target != destination:
                    raise ValueError("Chemin d'extraction hors du dossier autorisé.")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    if mode & 0o111:
                        target.chmod(target.stat().st_mode | 0o111)
        return
    try:
        with tarfile.open(source, "r:*") as archive:
            members = archive.getmembers()
            if len(members) > MAX_MEMBERS:
                raise ValueError("Archive refusée : trop de fichiers.")
            for member in members:
                if not _safe_member(member.name) or not (member.isfile() or member.isdir()):
                    if member.isdir() is False and member.isfile() is False:
                        continue
                    raise ValueError(f"Entrée TAR non autorisée : {member.name}")
                total += max(0, member.size)
                count += 1
                if total > MAX_OCTETS:
                    raise ValueError("Archive trop volumineuse après extraction.")
                target = (destination / PurePosixPath(member.name)).resolve()
                if destination not in target.parents and target != destination:
                    raise ValueError("Chemin d'extraction hors du dossier autorisé.")
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    src = archive.extractfile(member)
                    if src is None:
                        raise ValueError(f"Impossible de lire {member.name}")
                    with src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    target.chmod(0o755 if member.mode & 0o111 else 0o644)
    except tarfile.TarError as error:
        raise ValueError(f"Archive non reconnue : {error}") from error


def python_dependencies(files):
    local = {Path(name).stem for name in files}
    imports = set()
    for name, path in files.items():
        if not name.endswith(".py"):
            continue
        try:
            tree = ast.parse(path.read_bytes(), filename=name)
        except SyntaxError as error:
            raise ValueError(f"{name}, ligne {error.lineno} : syntaxe Python invalide.") from error
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(item.name.split(".")[0] for item in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imports.add(node.module.split(".")[0])
    standard = getattr(sys, "stdlib_module_names", set())
    external = imports - local - standard
    return sorted({PYTHON_PACKAGES[item] for item in external if item in PYTHON_PACKAGES}), \
        sorted(item for item in external if item not in PYTHON_PACKAGES)


def detect_program(files):
    ranked = []
    for name, path in files.items():
        suffix = path.suffix.lower()
        base = path.name.lower()
        machine = elf_machine(path)
        if machine is not None and machine in ELF_MODES:
            ranked.append((100, name, ELF_MODES[machine]))
        elif suffix in (".exe", ".msi"):
            ranked.append((80, name, "wine"))
        elif suffix == ".py" and base not in ("setup.py", "__init__.py", "conftest.py"):
            ranked.append((70 if base in ("main.py", "app.py", "run.py") else 55, name, "python"))
        elif base == "index.html":
            ranked.append((65, name, "web"))
        elif suffix in INTERPRETERS:
            ranked.append((50, name, INTERPRETERS[suffix][0]))
    return [(name, mode) for _, name, mode in sorted(ranked, reverse=True)]


def _launcher(config):
    encoded = repr(config)
    return f'''#!/usr/bin/env python3
import os, shutil, subprocess, sys
from pathlib import Path
APP = Path(__file__).resolve().parent
CONFIG = {encoded}
program = APP / CONFIG["program"]
mode = CONFIG["mode"]
if mode == "web":
    subprocess.Popen(["xdg-open", str(program)])
elif mode == "python":
    subprocess.Popen([sys.executable, str(program)], cwd=str(program.parent))
elif mode == "wine":
    wine = shutil.which("wine") or shutil.which("wine64")
    if not wine:
        raise SystemExit("Wine est absent. Installe-le depuis Raspberry Store.")
    command = [wine] + (["msiexec", "/i"] if program.suffix.lower() == ".msi" else []) + [str(program)]
    subprocess.Popen(command, cwd=str(program.parent))
elif mode == "native" or mode.startswith("qemu-") or mode == "box64":
    command = [str(program)]
    if mode != "native":
        tool = shutil.which(mode)
        if not tool:
            raise SystemExit("Composant manquant : " + mode)
        command.insert(0, tool)
    program.chmod(program.stat().st_mode | 0o111)
    subprocess.Popen(command, cwd=str(program.parent))
elif mode == "compiler":
    binary = APP / ".programme-compile"
    if not binary.exists():
        sources = [str(APP / item) for item in CONFIG["sources"]]
        cpp = any(Path(item).suffix.lower() != ".c" for item in sources)
        compiler = shutil.which("g++" if cpp else "gcc")
        if not compiler:
            raise SystemExit("Installe build-essential depuis Raspberry Store.")
        result = subprocess.run([compiler, *sources, "-o", str(binary), "-lm"])
        if result.returncode:
            raise SystemExit("La compilation a échoué.")
    subprocess.Popen([str(binary)], cwd=str(APP))
else:
    tool = shutil.which(mode)
    if not tool:
        raise SystemExit("Interpréteur manquant : " + mode)
    command = [tool] + (["-jar"] if mode == "java" else []) + [str(program)]
    subprocess.Popen(command, cwd=str(program.parent))
'''


def create_package(sources, name=None, output_dir="."):
    if len(sources) == 1:
        source = Path(sources[0]).expanduser().resolve()
        archive_name = source.name.lower()
        if source.is_file() and archive_name.endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2")):
            with tempfile.TemporaryDirectory(prefix="raspberry-workshop-") as temporary:
                extract_archive(source, temporary)
                return create_package([temporary], name or source.stem, output_dir)
    files = collect_files(sources)
    app_name = clean_name(name or Path(sources[0]).stem)
    remarks = []
    candidates = detect_program(files)
    c_sources = [key for key in files if Path(key).suffix.lower() in (".c", ".cc", ".cpp")]
    content = {}
    manifest = {"name": app_name, "version": "1.0.0"}
    if candidates:
        program, mode = candidates[0]
        if len(candidates) > 1:
            remarks.append("Plusieurs lanceurs détectés : " + ", ".join(item[0] for item in candidates[:8]))
    elif c_sources:
        program, mode = c_sources[0], "compiler"
        remarks.append("Le code C/C++ sera compilé au premier lancement ; build-essential sera nécessaire.")
    elif any(Path(key).name.lower() == "index.html" for key in files):
        program, mode = next(key for key in files if Path(key).name.lower() == "index.html"), "web"
    elif any(Path(key).suffix.lower() == ".py" for key in files):
        raise ValueError("Aucun lanceur Python principal détecté. Nomme-le main.py, app.py ou run.py.")
    else:
        raise ValueError("Aucun programme reconnu. Fournis un projet Python, web, Linux, Windows ou C/C++.")
    # Les sources sont isolées dans fichiers/ pour ne jamais écraser le lanceur généré.
    content.update({"fichiers/" + relative: value for relative, value in files.items()})
    program_path = "fichiers/" + program
    if mode == "python":
        if "requirements.txt" in files:
            content["requirements.txt"] = files["requirements.txt"]
        known, unknown = python_dependencies(files)
        if "requirements.txt" not in files and known:
            content["requirements.txt"] = ("\n".join(known) + "\n").encode()
            remarks.append("Dépendances Python détectées : " + ", ".join(known))
        if unknown:
            remarks.append("Modules Python à vérifier manuellement : " + ", ".join(unknown))
    if mode == "box64":
        remarks.append("Binaire PC 64 bits : Box64 et ses bibliothèques doivent être compatibles.")
    elif mode.startswith("qemu-"):
        remarks.append("Binaire d'une autre architecture : QEMU user-mode est nécessaire.")
    elif mode == "wine":
        remarks.append("Programme Windows : Wine peut ne pas prendre en charge toutes ses fonctions.")
    elif mode == "native":
        remarks.append("Binaire ARM détecté ; ses bibliothèques système restent à vérifier.")
    if mode in ("native", "box64") or mode.startswith("qemu-"):
        manifest["architecture_mode"] = mode
    manifest["kind"] = "python" if mode == "python" else "webapp" if mode == "web" else "adapted"
    manifest["entrypoint"] = program_path
    content["main.py"] = _launcher({
        "program": program_path, "mode": mode,
        "sources": ["fichiers/" + item for item in c_sources],
    }).encode("utf-8")
    content["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    output = Path(output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / (app_name + ".zip")
    if target.exists():
        raise ValueError(f"{target.name} existe déjà ; choisis un autre nom ou dossier.")
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for relative, value in content.items():
            if isinstance(value, bytes):
                archive.writestr(relative, value)
            else:
                archive.write(value, relative)
    return target, mode, remarks


def interface(parent=None):
    import tkinter as tk
    from tkinter import filedialog, messagebox
    window = tk.Toplevel(parent) if parent is not None else tk.Tk()
    window.title("Atelier d’applications — Raspberry Store")
    window.geometry("560x440")
    window.minsize(480, 360)
    sources = []
    name = tk.StringVar()
    status = tk.StringVar(value="Choisis un fichier ou un dossier à analyser.")
    tk.Label(window, text="Atelier d’applications", font=("Arial", 19, "bold"),
             fg="#e52535").pack(pady=(18, 8))
    tk.Label(window, text="Prépare un paquet ZIP sans exécuter le programme importé.",
             wraplength=480).pack(pady=(0, 12))

    def choose_folder():
        chosen = filedialog.askdirectory(parent=window)
        if chosen:
            sources[:] = [chosen]
            name.set(clean_name(Path(chosen).name))
            status.set("Dossier sélectionné : " + Path(chosen).name)

    def choose_files():
        chosen = filedialog.askopenfilenames(parent=window)
        if chosen:
            sources[:] = list(chosen)
            name.set(clean_name(Path(chosen[0]).stem))
            status.set(f"{len(sources)} fichier(s) sélectionné(s).")

    def build():
        if not sources:
            messagebox.showwarning("Atelier", "Choisis d’abord des fichiers ou un dossier.", parent=window)
            return
        destination = filedialog.askdirectory(parent=window, title="Enregistrer le paquet ZIP")
        if not destination:
            return
        try:
            archive, mode, remarks = create_package(sources, name.get(), destination)
        except (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError) as error:
            messagebox.showerror("Adaptation impossible", str(error), parent=window)
            return
        details = [f"Mode détecté : {mode}", f"Paquet créé : {archive}",
                   *remarks, "Installe ce ZIP avec l’onglet « Ajouter un fichier » du Store."]
        messagebox.showinfo("Paquet préparé", "\n\n".join(details), parent=window)
        status.set("Paquet créé : " + archive.name)

    tk.Button(window, text="Choisir des fichiers", command=choose_files).pack(fill="x", padx=35, pady=5)
    tk.Button(window, text="Choisir un dossier", command=choose_folder).pack(fill="x", padx=35, pady=5)
    tk.Label(window, text="Nom de l’application").pack(pady=(12, 2))
    tk.Entry(window, textvariable=name).pack(fill="x", padx=35)
    tk.Label(window, textvariable=status, wraplength=480, justify="left").pack(padx=25, pady=15)
    tk.Button(window, text="Créer le paquet adapté", command=build,
              bg="#e52535", fg="white", font=("Arial", 11, "bold")).pack(pady=8)
    if parent is None:
        window.mainloop()
    return window


def main():
    parser = argparse.ArgumentParser(description="Atelier d'applications Raspberry Store.")
    parser.add_argument("sources", nargs="*")
    parser.add_argument("--nom")
    parser.add_argument("--sortie", default=".")
    args = parser.parse_args()
    if not args.sources:
        interface()
        return
    try:
        archive, mode, remarks = create_package(args.sources, args.nom, args.sortie)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Erreur : {error}") from error
    print(f"Paquet créé ({mode}) : {archive}")
    for remark in remarks:
        print("- " + remark)


if __name__ == "__main__":
    main()
