#!/usr/bin/env python3
"""Raspberry Store — installateur local d'applications web pour Raspberry Pi OS."""

import json
import re
import shutil
import subprocess
import tkinter as tk
import uuid
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from tkinter import filedialog, messagebox, simpledialog, ttk
import tempfile
import threading

# On conserve ce dossier pour ne pas casser les installations existantes.
BASE = Path.home() / "Motamii-Installer"
APPS = BASE / "applications"
ICONS = BASE / "icones"
DESKTOP = Path.home() / "Desktop"
if not DESKTOP.exists():
    DESKTOP = Path.home() / "Bureau"

for folder in (BASE, APPS, ICONS, DESKTOP):
    folder.mkdir(parents=True, exist_ok=True)


def launcher_code():
    return '''#!/usr/bin/env python3
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from functools import partial
import threading
import subprocess
import shutil
import tempfile

app = Path(__file__).resolve().parent

def main():
    chromium = shutil.which("chromium") or shutil.which("chromium-browser")
    if not chromium:
        raise RuntimeError("Chromium est introuvable. Installe-le avec Raspberry Pi OS.")
    handler = partial(SimpleHTTPRequestHandler, directory=str(app))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="raspberry-store-") as profile:
            subprocess.run([
                chromium,
                "--app=http://127.0.0.1:" + str(server.server_port),
                "--user-data-dir=" + profile,
                "--no-first-run",
                "--no-default-browser-check"
            ], check=False)
    finally:
        server.shutdown()
        server.server_close()

if __name__ == "__main__":
    main()
'''


def desktop_shortcut(name, app_folder, app_id):
    shortcut = DESKTOP / f"Raspberry-Store-{app_id}.desktop"
    content = f'''[Desktop Entry]
Type=Application
Name={name}
Exec=python3 "{app_folder / "lancer.py"}"
Icon=applications-internet
Terminal=false
Categories=Network;
'''
    shortcut.write_text(content, encoding="utf-8")
    shortcut.chmod(0o755)
    return shortcut


class RaspberryStore:
    def __init__(self, root):
        self.root = root
        root.title("Raspberry Store")
        root.geometry("760x570")
        root.minsize(620, 460)
        root.configure(bg="#ffffff")

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TNotebook", background="white", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(22, 12), font=("Arial", 11, "bold"))
        style.configure("TButton", padding=9, font=("Arial", 10))

        header = tk.Frame(root, bg="#e52535", height=90)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="Raspberry Store", bg="#e52535", fg="white",
                 font=("Arial", 27, "bold")).pack(pady=(10, 0))
        tk.Label(header, text="INSTALLER  •  ICÔNES", bg="#e52535", fg="white",
                 font=("Arial", 10, "bold")).pack()

        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=18, pady=18)
        self.install_tab = tk.Frame(self.tabs, bg="white")
        self.icons_tab = tk.Frame(self.tabs, bg="white")
        self.tabs.add(self.install_tab, text="  Installer  ")
        self.tabs.add(self.icons_tab, text="  Gérer les icônes  ")
        self.build_install_tab()
        self.build_icons_tab()

    def title(self, parent, text):
        tk.Label(parent, text=text, bg="white", fg="#222222",
                 font=("Arial", 17, "bold")).pack(pady=(20, 12))

    def build_install_tab(self):
        p = self.install_tab
        self.title(p, "Installer une application")
        tk.Label(p, text="Installe une application web depuis un fichier ZIP.",
                 bg="white", fg="#555555", font=("Arial", 11)).pack(pady=5)
        tk.Label(p, text="Le fichier ZIP doit contenir index.html à sa racine.",
                 bg="white", fg="#777777", font=("Arial", 9)).pack(pady=5)
        tk.Button(p, text="＋  Choisir un fichier ZIP", command=self.install_zip,
                  bg="#e52535", fg="white", activebackground="#c91d2b",
                  font=("Arial", 13, "bold"), relief="flat",
                  padx=20, pady=13).pack(pady=25)
        self.install_status = tk.Label(p, text="Prêt à installer", bg="white",
                                       fg="#555555", font=("Arial", 10))
        self.install_status.pack(pady=10)
        tk.Label(p, text="Les applications installées apparaîtront sur ton bureau.",
                 bg="white", fg="#777777", font=("Arial", 9)).pack(side="bottom", pady=20)

    def install_zip(self):
        filename = filedialog.askopenfilename(
            title="Choisir une application ZIP",
            filetypes=[("Fichiers ZIP", "*.zip")])
        if not filename:
            return
        name = simpledialog.askstring("Nom de l'application",
                                      "Comment veux-tu appeler cette application ?")
        if not name or not name.strip():
            return
        name = name.strip()
        zip_path = Path(filename)
        app_id = uuid.uuid4().hex[:12]
        destination = APPS / app_id

        try:
            with zipfile.ZipFile(zip_path, "r") as archive:
                files = archive.infolist()
                if len(files) > 10000:
                    raise ValueError("Le ZIP contient trop de fichiers.")
                if sum(item.file_size for item in files) > 500 * 1024 * 1024:
                    raise ValueError("Le ZIP dépasse la limite de 500 Mo.")

                safe_files = []
                for item in files:
                    path = PurePosixPath(item.filename)
                    if path.is_absolute() or ".." in path.parts or item.filename.startswith(("/", "\\\\")):
                        raise ValueError("Le ZIP contient un chemin interdit.")
                    safe_files.append(item)

                if not any(item.filename.rstrip("/") == "index.html" for item in safe_files):
                    raise ValueError("Le ZIP doit contenir index.html à sa racine.")

                destination.mkdir(parents=True)
                for item in safe_files:
                    target = destination.joinpath(*PurePosixPath(item.filename).parts)
                    if not target.resolve().is_relative_to(destination.resolve()):
                        raise ValueError("Chemin de fichier invalide.")
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(item) as source, target.open("wb") as output:
                            shutil.copyfileobj(source, output)

            (destination / "lancer.py").write_text(launcher_code(), encoding="utf-8")
            (destination / "application.json").write_text(
                json.dumps({"name": name, "id": app_id}, ensure_ascii=False, indent=2),
                encoding="utf-8")
            desktop_shortcut(name, destination, app_id)
            self.install_status.config(text="Application installée : " + name, fg="#16833b")
            messagebox.showinfo("Raspberry Store",
                                name + " a été installée !\\nSon raccourci est sur le bureau.")
            self.refresh_icons()
        except Exception as error:
            shutil.rmtree(destination, ignore_errors=True)
            messagebox.showerror("Erreur d'installation", str(error))
            self.install_status.config(text="Installation échouée", fg="#e52535")

    def build_icons_tab(self):
        p = self.icons_tab
        self.title(p, "Gestion des icônes")
        tk.Label(p, text="Sélectionne une application Raspberry Store :",
                 bg="white", font=("Arial", 11)).pack(pady=5)
        self.icon_list = tk.Listbox(p, height=11, font=("Arial", 11),
                                    selectmode=tk.SINGLE, exportselection=False,
                                    relief="solid", bd=1)
        self.icon_list.pack(fill="both", expand=True, padx=35, pady=12)
        buttons = tk.Frame(p, bg="white")
        buttons.pack(pady=12)
        tk.Button(buttons, text="Choisir une image", command=self.change_icon,
                  bg="#e52535", fg="white", relief="flat",
                  font=("Arial", 11, "bold"), padx=15, pady=10).pack(side="left", padx=6)
        tk.Button(buttons, text="Actualiser la liste", command=self.refresh_icons,
                  font=("Arial", 10), padx=12, pady=10).pack(side="left", padx=6)
        self.refresh_icons()

    def refresh_icons(self):
        if not hasattr(self, "icon_list"):
            return
        self.icon_list.delete(0, tk.END)
        self.icon_entries = []
        seen = set()
        folders = [DESKTOP, Path.home() / ".local/share/applications"]
        for folder in folders:
            if not folder.exists():
                continue
            for shortcut in sorted(folder.glob("*.desktop")):
                if shortcut in seen:
                    continue
                try:
                    content = shortcut.read_text(encoding="utf-8")
                except Exception:
                    continue
                match = re.search(r"^Name=(.*)$", content, re.M)
                name = match.group(1) if match else shortcut.stem
                if ("Motamii" in name or "Motamii-" in shortcut.name
                        or "Raspberry Store" in name or "Raspberry-Store" in shortcut.name):
                    seen.add(shortcut)
                    self.icon_entries.append((name, shortcut))
                    self.icon_list.insert(tk.END, name)

    def change_icon(self):
        selection = self.icon_list.curselection()
        if not selection:
            messagebox.showwarning("Raspberry Store", "Sélectionne une application.")
            return
        name, shortcut = self.icon_entries[selection[0]]
        filename = filedialog.askopenfilename(
            title="Choisir une icône pour " + name,
            filetypes=[("Images", "*.png *.svg *.xpm"), ("Tous les fichiers", "*.*")])
        if not filename:
            return
        try:
            source = Path(filename)
            if source.suffix.lower() not in (".png", ".svg", ".xpm"):
                raise ValueError("Choisis une image PNG, SVG ou XPM.")
            destination = ICONS / (uuid.uuid4().hex + source.suffix.lower())
            shutil.copy2(source, destination)
            content = shortcut.read_text(encoding="utf-8")
            icon_line = "Icon=" + str(destination)
            if re.search(r"^Icon=.*$", content, re.M):
                content = re.sub(r"^Icon=.*$", lambda _: icon_line, content,
                                 count=1, flags=re.M)
            else:
                content = content.replace("[Desktop Entry]",
                                          "[Desktop Entry]\\n" + icon_line, 1)
            shortcut.write_text(content, encoding="utf-8")
            shortcut.chmod(0o755)
            messagebox.showinfo("Raspberry Store", "Icône modifiée pour " + name + " !")
        except Exception as error:
            messagebox.showerror("Erreur", str(error))


if __name__ == "__main__":
    root = tk.Tk()
    app = RaspberryStore(root)
    root.mainloop()
