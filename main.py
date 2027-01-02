#!/usr/bin/env python3
"""Raspberry Store — installateur local d'applications web pour Raspberry Pi OS."""

import json
import hashlib
import os
import re
import shutil
import subprocess
import struct
import tkinter as tk
import uuid
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from tkinter import filedialog, messagebox, simpledialog, ttk
import tempfile
import time
import threading
import tarfile
import urllib.request
import urllib.parse
import urllib.error
import webbrowser

from catalog_intelligence import system_profile, assess_declared_compatibility, inspect_elf_dependencies, audit_app, installed_version, record_install, read_history, uninstall_apt, rollback_apt, record_icon_audit, check_icon_file, read_icon_audit, record_operation, read_operations, OPERATION_LOG_DIR, is_apt_installed, is_flatpak_installed, tracked_apt_updates
from install_queue_storage import load_install_queue, save_install_queue
from uninstall_preview import build_uninstall_preview
from createur_apps import interface as open_application_workshop
from community_catalog import (add_community_app, update_community_app_metadata,
                               validate_community_app, validate_community_catalog)
from signed_catalog import (download_signed_catalog_bundle, merge_verified_catalog,
                            verify_signed_catalog_bundle)

# On conserve ce dossier pour ne pas casser les installations existantes.
BASE = Path.home() / "Motamii-Installer"
APPS = BASE / "applications"
ICONS = BASE / "icones"
BACKUPS = BASE / "sauvegardes"
COMMUNITY_CATALOG = BASE / "catalogue-communautaire.json"
SETTINGS_FILE = BASE / "settings.json"
INSTALL_QUEUE_FILE = BASE / "install-queue.json"
DEFAULT_SETTINGS = {
    "desktop_notifications": True,
    "check_github_updates_when_opening": True,
}
DESKTOP = Path.home() / "Desktop"
if not DESKTOP.exists():
    DESKTOP = Path.home() / "Bureau"

for folder in (BASE, APPS, ICONS, BACKUPS, DESKTOP):
    folder.mkdir(parents=True, exist_ok=True)


def load_store_settings(path=SETTINGS_FILE):
    """Charge des préférences locales validées; les valeurs inconnues sont ignorées."""
    settings = dict(DEFAULT_SETTINGS)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in DEFAULT_SETTINGS:
                if isinstance(data.get(key), bool):
                    settings[key] = data[key]
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return settings


def save_store_settings(settings, path=SETTINGS_FILE):
    """Enregistre uniquement les préférences reconnues via un remplacement atomique."""
    clean = {key: settings.get(key, default)
             for key, default in DEFAULT_SETTINGS.items()}
    if not all(isinstance(value, bool) for value in clean.values()):
        raise ValueError("Les préférences doivent être des valeurs booléennes.")
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        temporary.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return clean


def launcher_code():
    return '''#!/usr/bin/env python3
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from functools import partial
import json
import threading
import tkinter as tk
from tkinter import messagebox

app = Path(__file__).resolve().parent

def main():
    try:
        import webview
    except ImportError:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Composant manquant",
            "Le moteur de fenêtre d'application n'est pas installé.\\n"
            "Relance l'installation de Raspberry Store pour installer python3-webview."
        )
        return

    metadata_path = app / "application.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        title = metadata.get("name", app.name)
    except Exception:
        title = app.name

    handler = partial(SimpleHTTPRequestHandler, directory=str(app))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = "http://127.0.0.1:" + str(server.server_port)
        webview.create_window(title, url, width=1100, height=750, min_size=(640, 420))
        webview.start()
    finally:
        server.shutdown()
        server.server_close()

if __name__ == "__main__":
    main()
'''


def scratch_link_manager_code():
    return r'''#!/usr/bin/env python3
from pathlib import Path
import subprocess
import tkinter as tk
from tkinter import messagebox
import webbrowser

BASE = Path.home() / "Raspberry-Store"
VENV = BASE / "pyscrlink-venv"
COMMAND = VENV / "bin" / "scratch_link"
LOG = BASE / "scratch-link.log"

class ScratchLinkManager:
    def __init__(self, root):
        self.root = root
        self.process = None
        self.log_file = None
        root.title("Scratch Link - Raspberry Store")
        root.geometry("480x300")
        root.resizable(False, False)
        root.configure(bg="white")
        tk.Label(root, text="Scratch Link", bg="white", fg="#e52535",
                 font=("Arial", 23, "bold")).pack(pady=(22, 6))
        tk.Label(root, text="Relie Scratch à certains appareils Bluetooth LE.",
                 bg="white", fg="#555555", font=("Arial", 10)).pack(pady=4)
        self.status = tk.Label(root, text="Service arrêté", bg="white",
                               fg="#777777", font=("Arial", 11, "bold"))
        self.status.pack(pady=14)
        buttons = tk.Frame(root, bg="white")
        buttons.pack(pady=6)
        tk.Button(buttons, text="Démarrer", command=self.start,
                  bg="#e52535", fg="white", relief="flat",
                  font=("Arial", 11, "bold"), padx=18, pady=10).pack(side="left", padx=5)
        tk.Button(buttons, text="Arrêter", command=self.stop,
                  font=("Arial", 11), padx=18, pady=10).pack(side="left", padx=5)
        tk.Button(root, text="Ouvrir Scratch", command=lambda: webbrowser.open(
            "https://scratch.mit.edu/"), font=("Arial", 10)).pack(pady=7)
        tk.Button(root, text="Afficher le journal", command=self.show_log,
                  font=("Arial", 9)).pack(pady=3)
        tk.Label(root, text="Démarre ce service avant d'ouvrir l'extension matérielle dans Scratch.",
                 bg="white", fg="#777777", font=("Arial", 9),
                 wraplength=430, justify="center").pack(pady=10)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def start(self):
        if self.process and self.process.poll() is None:
            self.status.config(text="Service déjà démarré", fg="#16833b")
            return
        if not COMMAND.exists():
            messagebox.showerror("Installation incomplète",
                                 "Le programme Scratch Link est introuvable. Réinstalle-le depuis Raspberry Store.")
            return
        try:
            self.log_file = open(LOG, "w", encoding="utf-8")
            self.process = subprocess.Popen([str(COMMAND)], stdout=self.log_file,
                                             stderr=subprocess.STDOUT,
                                             start_new_session=True)
            self.root.after(2500, self.check_started)
        except Exception as error:
            messagebox.showerror("Démarrage impossible", str(error))

    def check_started(self):
        log_text = LOG.read_text(encoding="utf-8", errors="replace") if LOG.exists() else ""
        if self.process and self.process.poll() is None and "Started scratch-link" in log_text:
            self.status.config(text="Service démarré", fg="#16833b")
        else:
            self.status.config(text="Démarrage à vérifier", fg="#e58a00")
            messagebox.showwarning(
                "Scratch Link",
                "Le service n'a pas confirmé son démarrage. Consulte le journal. "
                "Pyscrlink peut notamment nécessiter une configuration locale du nom "
                "device-manager.scratch.mit.edu selon le réseau.")

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
        if self.log_file:
            self.log_file.close()
            self.log_file = None
        self.status.config(text="Service arrêté", fg="#777777")

    def show_log(self):
        if LOG.exists():
            subprocess.Popen(["xdg-open", str(LOG)])
        else:
            messagebox.showinfo("Journal", "Aucun journal disponible pour le moment.")

    def close(self):
        self.stop()
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    ScratchLinkManager(root)
    root.mainloop()
'''

def directory_sha256(folder, excluded=("application.json", "lancer.py")):
    """Empreinte déterministe des fichiers d'une application locale."""
    folder = Path(folder)
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        relative = path.relative_to(folder).as_posix()
        if relative in excluded:
            continue
        digest.update(relative.encode("utf-8"))
        digest.update(b"\\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\\0")
    return digest.hexdigest()


def desktop_shortcut(name, app_folder, app_id, icon="applications-internet"):
    shortcut = DESKTOP / f"Raspberry-Store-{app_id}.desktop"
    content = f'''[Desktop Entry]
Type=Application
Name={name}
Exec=python3 "{app_folder / "lancer.py"}"
Icon={icon}
Terminal=false
Categories=Network;
'''
    shortcut.write_text(content, encoding="utf-8")
    shortcut.chmod(0o755)
    return shortcut

def github_repository_info(value):
    value = value.strip().rstrip("/")
    match = re.match(r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", value)
    if not match:
        raise ValueError("Entre un lien GitHub valide, par exemple https://github.com/proprietaire/projet")
    owner, repository = match.groups()
    api_url = f"https://api.github.com/repos/{owner}/{repository}"
    request = urllib.request.Request(api_url, headers={"User-Agent": "Raspberry-Store"})
    with urllib.request.urlopen(request, timeout=15) as response:
        data = json.loads(response.read().decode("utf-8"))
    branch = data.get("default_branch", "main")
    commit_url = f"{api_url}/commits/{branch}"
    request = urllib.request.Request(commit_url, headers={"User-Agent": "Raspberry-Store"})
    with urllib.request.urlopen(request, timeout=15) as response:
        commit = json.loads(response.read().decode("utf-8"))
    return {"github_repo": f"{owner}/{repository}", "branch": branch,
            "commit": commit.get("sha", "")}


def latest_github_commit(repository, branch):
    url = f"https://api.github.com/repos/{repository}/commits/{branch}"
    request = urllib.request.Request(url, headers={"User-Agent": "Raspberry-Store"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8")).get("sha", "")


def version_key(value):
    """Compare simplement les versions numériques séparées par des points."""
    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){0,5}", value.strip()):
        raise ValueError("Version invalide : utilise par exemple 1.2.3.")
    parts = tuple(int(part) for part in value.strip().split("."))
    return parts + (0,) * (6 - len(parts))


def download_verified_file(url, expected_sha256, destination, max_bytes=500 * 1024 * 1024):
    """Télécharge uniquement en HTTPS et vérifie l'empreinte avant de publier le fichier."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Le téléchargement doit utiliser une URL HTTPS.")
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected_sha256):
        raise ValueError("Empreinte SHA-256 attendue invalide.")
    request = urllib.request.Request(url, headers={"User-Agent": "Raspberry-Store"})
    digest = hashlib.sha256()
    total = 0
    destination = Path(destination)
    temporary = destination.with_name(destination.name + ".part")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            if urllib.parse.urlparse(response.geturl()).scheme.lower() != "https":
                raise ValueError("La redirection du téléchargement n'est pas sécurisée (HTTPS).")
            with temporary.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("Le fichier dépasse la taille maximale autorisée.")
                    digest.update(chunk)
                    output.write(chunk)
        if digest.hexdigest().lower() != expected_sha256.lower():
            raise ValueError("Échec de vérification SHA-256 : le fichier reçu ne correspond pas à l'empreinte annoncée.")
        temporary.replace(destination)
        return digest.hexdigest()
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def read_update_manifest(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Le manifeste de mise à jour doit utiliser une URL HTTPS.")
    request = urllib.request.Request(url, headers={"User-Agent": "Raspberry-Store"})
    with urllib.request.urlopen(request, timeout=12) as response:
        if response.geturl().split(":", 1)[0].lower() != "https":
            raise ValueError("La redirection du manifeste n'est pas sécurisée (HTTPS).")
        data = response.read(128 * 1024 + 1)
    if len(data) > 128 * 1024:
        raise ValueError("Le manifeste de mise à jour dépasse 128 Ko.")
    manifest = json.loads(data.decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Le manifeste distant doit être un objet JSON.")
    version_key(manifest.get("version", ""))
    download_url = manifest.get("download_url", "")
    digest = manifest.get("sha256", "")
    parsed_download = urllib.parse.urlparse(download_url)
    if parsed_download.scheme != "https" or not parsed_download.netloc:
        raise ValueError("Le téléchargement de mise à jour doit utiliser HTTPS.")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
        raise ValueError("Le manifeste distant doit fournir une empreinte SHA-256 valide.")
    return manifest


class RaspberryStore:
    def __init__(self, root):
        self.root = root
        self.settings = load_store_settings()
        root.title("Raspberry Store")
        root.geometry("1120x760")
        root.minsize(820, 560)
        root.configure(bg="#f5f6f8")

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TButton", padding=9, font=("Arial", 10))
        style.configure("TEntry", padding=7)
        style.configure("TCombobox", padding=6)

        # Interface inspirée du croquis : barre latérale fixe et espace de cartes.
        shell = tk.Frame(root, bg="#f5f6f8")
        shell.pack(fill="both", expand=True)
        header = tk.Frame(shell, bg="white", height=76,
                          highlightbackground="#e7e8eb", highlightthickness=1)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="🍓", bg="white", fg="#e52535",
                 font=("Arial", 25, "bold")).pack(side="left", padx=(22, 10))
        tk.Label(header, text="Raspberry Store", bg="white", fg="#202124",
                 font=("Arial", 23, "bold")).pack(side="left")
        tk.Label(header, text="Découvre et installe tes applications",
                 bg="white", fg="#777777", font=("Arial", 10)).pack(side="left", padx=18)
        self.page_title = tk.Label(header, text="Recommandées", bg="white",
                                   fg="#e52535", font=("Arial", 11, "bold"))
        self.page_title.pack(side="right", padx=24)

        body = tk.Frame(shell, bg="#f5f6f8")
        body.pack(fill="both", expand=True)
        sidebar = tk.Frame(body, bg="white", width=94,
                           highlightbackground="#e7e8eb", highlightthickness=1)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        self.nav_buttons = {}
        self.nav_items = [
            ("＋", "Ajouter\nun fichier", "install"),
            ("✦", "Recommandées", "recommended"),
            ("▦", "Mes\napplications", "apps"),
            ("◇", "Icônes\nd'apps", "icons"),
            ("↓", "Mises à\njour", "updates"),
            ("✓", "Diagnostic\nPi 4", "compatibility"),
            ("⚙", "Paramètres", "settings"),
            ("🧰", "Atelier\nd’applications", "workshop"),
        ]
        for symbol, label, key in self.nav_items:
            button = tk.Button(sidebar, text=symbol + "\n" + label,
                               command=lambda k=key: self.show_page(k),
                               bg="#fff1f2" if key == "recommended" else "white",
                               fg="#e52535" if key == "recommended" else "#555b66",
                               activebackground="#fff1f2", activeforeground="#e52535",
                               relief="flat", bd=0, cursor="hand2",
                               font=("Arial", 11, "bold"), width=10, height=4,
                               wraplength=78, justify="center")
            button.pack(fill="x", padx=7, pady=7)
            self.nav_buttons[key] = button

        self.page_area = tk.Frame(body, bg="#f5f6f8")
        self.page_area.pack(side="left", fill="both", expand=True, padx=18, pady=16)
        self.install_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        self.icons_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        self.updates_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        self.recommended_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        self.apps_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        self.compatibility_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        self.settings_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        self.workshop_tab = tk.Frame(self.page_area, bg="#f5f6f8")
        # Les pages secondaires sont construites uniquement à leur première ouverture.
        # Cela évite de scanner les applications et les icônes avant l'affichage de la fenêtre.
        self._pages_built = set()
        self._recommended_icon_requests = set()
        # Afficher d'abord la fenêtre vide et légère. La construction du catalogue
        # commence après le premier rendu Tkinter, pas pendant __init__.
        self.show_page("recommended")
        self.root.after(120, self.finish_startup)
        # Aucun travail secondaire n'est lancé automatiquement au démarrage.
        # Les lanceurs existants sont rafraîchis uniquement si nécessaire depuis leur onglet.
        # Aucun contrôle réseau, téléchargement de paquet ou recherche de mise à jour
        # n'est lancé au démarrage. Les paquets sont récupérés uniquement après un clic
        # explicite sur Installer. Les mises à jour restent accessibles dans leur onglet.


    def finish_startup(self):
        """Construit la page principale après que la fenêtre a eu le temps de s'afficher."""
        if "recommended" in self._pages_built:
            return
        self.build_recommended_tab()
        self._pages_built.add("recommended")
        self.show_page("recommended")

    def show_page(self, key):
        pages = {
            "install": (self.install_tab, "Ajouter un fichier"),
            "recommended": (self.recommended_tab, "Recommandées"),
            "apps": (self.apps_tab, "Mes applications"),
            "icons": (self.icons_tab, "Icônes d'apps"),
            "updates": (self.updates_tab, "Mises à jour"),
            "compatibility": (self.compatibility_tab, "Diagnostic Pi 4"),
            "settings": (self.settings_tab, "Paramètres"),
            "workshop": (self.workshop_tab, "Atelier d’applications"),
        }
        if key not in pages:
            return
        # Construction à la demande : les onglets lourds ne ralentissent plus le démarrage.
        if key not in self._pages_built:
            builders = {
                "install": self.build_install_tab,
                "apps": self.build_apps_tab,
                "icons": self.build_icons_tab,
                "updates": self.build_updates_tab,
                "compatibility": self.build_compatibility_tab,
                "settings": self.build_settings_tab,
                "workshop": self.build_workshop_tab,
            }
            builder = builders.get(key)
            if builder:
                builder()
                self._pages_built.add(key)
                if key == "updates" and self.settings.get("check_github_updates_when_opening", True):
                    self.root.after(200, self.check_github_updates_on_start)
        for frame in pages.values():
            frame[0].place_forget()
        frame, title = pages[key]
        frame.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.page_title.config(text=title)
        for nav_key, button in self.nav_buttons.items():
            active = nav_key == key
            button.config(bg="#fff1f2" if active else "white",
                          fg="#e52535" if active else "#555b66")

    def build_workshop_tab(self):
        page = self.workshop_tab
        self.title(page, "Atelier d’applications")
        panel = tk.Frame(page, bg="white", highlightbackground="#e7e8eb",
                         highlightthickness=1)
        panel.pack(fill="x", padx=24, pady=18)
        tk.Label(panel, text="Adapte et prépare des applications pour Raspberry Pi",
                 bg="white", fg="#202124", font=("Arial", 15, "bold")).pack(
                     anchor="w", padx=18, pady=(18, 8))
        tk.Label(
            panel,
            text="Analyse des fichiers, dossiers et archives ; détection des applications "
                 "Python, web, Linux et Windows ; préparation d’un paquet ZIP à installer "
                 "ensuite avec le système habituel de Raspberry Store.",
            bg="white", fg="#555555", font=("Arial", 10), wraplength=680,
            justify="left").pack(anchor="w", padx=18, pady=(0, 14))
        tk.Label(
            panel,
            text="L’atelier ne remplace aucun installateur du Store. Il ne lance pas "
                 "automatiquement les fichiers importés. Les adaptations ne garantissent "
                 "pas que chaque application sera compatible.",
            bg="white", fg="#777777", font=("Arial", 9), wraplength=680,
            justify="left").pack(anchor="w", padx=18, pady=(0, 16))
        tk.Button(
            panel, text="Ouvrir l’atelier d’applications",
            command=lambda: open_application_workshop(self.root),
            bg="#e52535", fg="white", relief="flat",
            font=("Arial", 11, "bold"), padx=18, pady=11).pack(
                anchor="w", padx=18, pady=(0, 18))

    def build_settings_tab(self):
        page = self.settings_tab
        self.title(page, "Préférences de Raspberry Store")
        tk.Label(page, text="Notifications et comportement",
                 bg="#f5f6f8", fg="#202124",
                 font=("Arial", 15, "bold")).pack(anchor="w", padx=24, pady=(18, 8))
        panel = tk.Frame(page, bg="white", highlightbackground="#e7e8eb",
                         highlightthickness=1)
        panel.pack(fill="x", padx=24, pady=8)
        self.desktop_notifications_var = tk.BooleanVar(
            value=self.settings.get("desktop_notifications", True))
        self.github_updates_var = tk.BooleanVar(
            value=self.settings.get("check_github_updates_when_opening", True))
        tk.Checkbutton(
            panel, text="Afficher les notifications du bureau",
            variable=self.desktop_notifications_var, bg="white",
            activebackground="white", font=("Arial", 10),
            justify="left").pack(anchor="w", padx=16, pady=(16, 8))
        tk.Label(
            panel, text="Utilise notify-send si disponible pour signaler les mises à jour suivies.",
            bg="white", fg="#666666", font=("Arial", 9),
            wraplength=650, justify="left").pack(anchor="w", padx=40, pady=(0, 12))
        tk.Checkbutton(
            panel, text="Vérifier GitHub quand j'ouvre l'onglet Mises à jour",
            variable=self.github_updates_var, bg="white",
            activebackground="white", font=("Arial", 10),
            justify="left").pack(anchor="w", padx=16, pady=(4, 8))
        tk.Label(
            panel, text="Désactive cette option pour lancer les vérifications uniquement avec le bouton prévu.",
            bg="white", fg="#666666", font=("Arial", 9),
            wraplength=650, justify="left").pack(anchor="w", padx=40, pady=(0, 16))
        controls = tk.Frame(page, bg="#f5f6f8")
        controls.pack(anchor="w", padx=24, pady=10)
        self.settings_status = tk.Label(
            controls, text="Les préférences sont enregistrées sur cet appareil.",
            bg="#f5f6f8", fg="#666666", font=("Arial", 9))
        self.settings_status.pack(side="left", padx=(0, 14))
        tk.Button(
            controls, text="Enregistrer les préférences",
            command=self.save_settings_from_ui, bg="#e52535", fg="white",
            relief="flat", font=("Arial", 10, "bold"),
            padx=14, pady=9).pack(side="left")

    def save_settings_from_ui(self):
        updated = {
            "desktop_notifications": bool(self.desktop_notifications_var.get()),
            "check_github_updates_when_opening": bool(self.github_updates_var.get()),
        }
        try:
            self.settings = save_store_settings(updated)
            self.settings_status.config(text="Préférences enregistrées.", fg="#16833b")
        except (OSError, ValueError) as error:
            messagebox.showerror("Enregistrement impossible", str(error))

    def check_store_self_update(self):
        """Compare le fichier local au fichier main.py publié sur GitHub."""
        local_file = Path(__file__).resolve()
        api_url = "https://api.github.com/repos/esteduo77/raspberry-store/contents/main.py?ref=main"

        def worker():
            try:
                request = urllib.request.Request(
                    api_url, headers={"User-Agent": "Raspberry-Store",
                                      "Accept": "application/vnd.github+json"})
                with urllib.request.urlopen(request, timeout=15) as response:
                    remote_info = json.loads(response.read().decode("utf-8"))
                remote_sha = remote_info.get("sha", "")
                local_data = local_file.read_bytes()
                local_sha = hashlib.sha1(
                    b"blob " + str(len(local_data)).encode("ascii") + b"\0" + local_data
                ).hexdigest()
                if not remote_sha or remote_sha == local_sha:
                    return

                def ask_update():
                    if not messagebox.askyesno(
                            "Mise à jour de Raspberry Store",
                            "Une nouvelle version de Raspberry Store est disponible sur GitHub.\\n\\n"
                            "Veux-tu télécharger et installer cette version maintenant ?"):
                        return
                    try:
                        raw_url = "https://raw.githubusercontent.com/esteduo77/raspberry-store/main/main.py"
                        download_request = urllib.request.Request(
                            raw_url, headers={"User-Agent": "Raspberry-Store"})
                        with urllib.request.urlopen(download_request, timeout=45) as response:
                            new_data = response.read()
                        if not new_data.startswith(b"#!/usr/bin/env python3"):
                            raise RuntimeError("Le fichier reçu ne ressemble pas au programme attendu.")
                        # Télécharger aussi le module requis avant de remplacer le programme,
                        # afin qu'une mise à jour automatique ne laisse jamais un import manquant.
                        module_url = "https://raw.githubusercontent.com/esteduo77/raspberry-store/main/catalog_intelligence.py"
                        module_request = urllib.request.Request(
                            module_url, headers={"User-Agent": "Raspberry-Store"})
                        with urllib.request.urlopen(module_request, timeout=45) as response:
                            module_data = response.read()
                        if b"def audit_app" not in module_data or b"def rollback_apt" not in module_data:
                            raise RuntimeError("Le module de diagnostic reçu est invalide.")
                        # Le module de l’atelier est requis par main.py ; le récupérer
                        # avant de remplacer le programme évite un import manquant.
                        adapter_url = "https://raw.githubusercontent.com/esteduo77/raspberry-store/main/createur_apps.py"
                        adapter_request = urllib.request.Request(
                            adapter_url, headers={"User-Agent": "Raspberry-Store"})
                        with urllib.request.urlopen(adapter_request, timeout=45) as response:
                            adapter_data = response.read()
                        if b"def analyser(" not in adapter_data or b"def creer(" not in adapter_data:
                            raise RuntimeError("Le module de l’atelier reçu est invalide.")
                        adapter_file = local_file.with_name("createur_apps.py")
                        adapter_temp = adapter_file.with_name(adapter_file.name + ".update.tmp")
                        adapter_temp.write_bytes(adapter_data)
                        adapter_temp.replace(adapter_file)
                        module_file = local_file.with_name("catalog_intelligence.py")
                        module_temp = module_file.with_name(module_file.name + ".update.tmp")
                        module_temp.write_bytes(module_data)
                        module_temp.replace(module_file)
                        temp_file = local_file.with_name(local_file.name + ".update.tmp")
                        temp_file.write_bytes(new_data)
                        temp_file.chmod(0o755)
                        temp_file.replace(local_file)
                        messagebox.showinfo(
                            "Mise à jour téléchargée",
                            "Raspberry Store a été mis à jour sur le disque.\\n\\n"
                            "Ferme puis rouvre Raspberry Store pour utiliser la nouvelle version.")
                    except Exception as error:
                        messagebox.showerror("Mise à jour impossible", str(error))

                try:
                    self.root.after(0, ask_update)
                except tk.TclError:
                    pass
            except Exception:
                # Une panne réseau ou une limite GitHub ne doit pas empêcher le Store de s'ouvrir.
                return

        threading.Thread(target=worker, daemon=True).start()

    def check_tracked_updates_notification(self):
        """Signale discrètement les mises à jour des paquets installés via le Store."""
        if not self.settings.get("desktop_notifications", True):
            return
        def worker():
            updates = tracked_apt_updates()
            if not updates:
                return
            def notify():
                summary = ", ".join(item["package"] for item in updates[:5])
                if len(updates) > 5:
                    summary += f" et {len(updates) - 5} autre(s)"
                if hasattr(self, "update_status"):
                    self.update_status.config(
                        text=f"{len(updates)} mise(s) à jour disponible(s) pour les applications suivies : {summary}",
                        fg="#e58a00")
                if shutil.which("notify-send"):
                    try:
                        subprocess.Popen([
                            "notify-send", "Raspberry Store",
                            f"{len(updates)} mise(s) à jour disponible(s) pour tes applications installées."
                        ])
                    except Exception:
                        pass
            try:
                self.root.after(0, notify)
            except tk.TclError:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def check_github_updates_on_start(self):
        """Recherche uniquement les mises à jour GitHub des applications suivies."""
        if not hasattr(self, "update_list"):
            return
        self.update_status.config(text="Recherche des mises à jour GitHub…", fg="#555555")

        def worker():
            found = []
            errors = []
            for folder in APPS.iterdir():
                metadata_file = folder / "application.json"
                if not folder.is_dir() or not metadata_file.is_file():
                    continue
                try:
                    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
                    repository = metadata.get("github_repo")
                    branch = metadata.get("branch")
                    if not repository or not branch:
                        continue
                    latest = latest_github_commit(repository, branch)
                    installed = metadata.get("commit", "")
                    if latest and latest != installed:
                        found.append({
                            "kind": "github", "folder": folder,
                            "metadata": metadata, "latest": latest,
                            "name": metadata.get("name", folder.name)
                        })
                except Exception:
                    errors.append(folder.name)

            def finish():
                self.update_list.delete(0, tk.END)
                self.update_entries = found
                for entry in found:
                    metadata = entry["metadata"]
                    self.update_list.insert(
                        tk.END,
                        f"GITHUB  •  {entry['name']}  ({metadata.get('github_repo', '')})"
                    )
                if not found:
                    self.update_list.insert(tk.END, "Aucune mise à jour GitHub détectée.")
                summary = (
                    f"Vérification GitHub au démarrage terminée : "
                    f"{len(found)} mise(s) à jour disponible(s)."
                )
                if errors:
                    summary += " Vérification impossible pour : " + ", ".join(errors[:3])
                self.update_status.config(text=summary, fg="#555555")

            try:
                self.root.after(0, finish)
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def refresh_existing_web_launchers(self):
        # Met à jour les lanceurs des applications web déjà installées.
        for folder in APPS.iterdir():
            if not folder.is_dir():
                continue
            if (folder / "application.json").exists() and (folder / "lancer.py").exists():
                try:
                    (folder / "lancer.py").write_text(launcher_code(), encoding="utf-8")
                    (folder / "lancer.py").chmod(0o755)
                except OSError:
                    pass

    def title(self, parent, text):
        tk.Label(parent, text=text, bg="white", fg="#222222",
                 font=("Arial", 17, "bold")).pack(pady=(20, 12))

    def build_install_tab(self):
        p = self.install_tab
        self.title(p, "Installer une application")
        tk.Label(p, text="Installe différents formats d'applications.",
                 bg="white", fg="#555555", font=("Arial", 11)).pack(pady=5)
        tk.Label(p, text="ZIP, DEB, AppImage, Flatpak, Python, scripts et archives.",
                 bg="white", fg="#777777", font=("Arial", 9)).pack(pady=5)
        tk.Button(p, text="＋  Choisir un fichier", command=self.install_file,
                  bg="#e52535", fg="white", activebackground="#c91d2b",
                  font=("Arial", 13, "bold"), relief="flat",
                  padx=20, pady=13).pack(pady=25)
        tk.Button(p, text="Installer Wine + Box64",
                  command=self.install_wine_support,
                  bg="#f0f0f0", fg="#222222", activebackground="#e2e2e2",
                  font=("Arial", 11, "bold"), relief="flat",
                  padx=16, pady=10).pack(pady=(0, 12))
        self.install_status = tk.Label(p, text="Prêt à installer", bg="white",
                                       fg="#555555", font=("Arial", 10))
        self.install_status.pack(pady=10)
        self.install_progress = ttk.Progressbar(
            p, mode="indeterminate", length=360)
        self.install_progress.pack(pady=(4, 10))
        self.install_progress.pack_forget()
        tk.Label(p, text="Les applications installées apparaîtront sur ton bureau.",
                 bg="white", fg="#777777", font=("Arial", 9)).pack(side="bottom", pady=20)

    def install_wine_support(self):
        """Propose l'installation contrôlée de Box64 et Wine x86-64."""
        try:
            from windows_apps import install_wine
        except ImportError as error:
            messagebox.showerror(
                "Module Wine manquant",
                "Le module windows_apps.py n’est pas installé. Mets à jour Raspberry Store.")
            return False
        return install_wine(self.root)

    def install_windows_application(self, source, name):
        """Délègue l’installation Windows au module isolé."""
        try:
            from windows_apps import install_windows_app
        except ImportError as error:
            messagebox.showerror(
                "Module Windows manquant",
                "Le module windows_apps.py n’est pas installé. Mets à jour Raspberry Store.")
            raise RuntimeError("Module windows_apps.py introuvable.") from error
        return install_windows_app(self.root, source, name, APPS, DESKTOP)

    def get_file_installer(self, source):
        """Sélectionne un installateur spécialisé sans exécuter de code du fichier."""
        source = Path(source)
        suffix = source.suffix.lower()
        compound = source.name.lower()
        handlers = {
            ".deb": self.install_deb,
            ".appimage": self.install_appimage,
            ".flatpak": self.install_flatpak,
            ".flatpakref": self.install_flatpak,
            ".py": self.install_python,
            ".sh": self.install_shell_script,
            ".tar.gz": self.extract_tar_archive,
            ".tgz": self.extract_tar_archive,
            ".tar.xz": self.extract_tar_archive,
            ".txz": self.extract_tar_archive,
            ".exe": self.install_windows_application,
            ".msi": self.install_windows_application,
            ".dmg": self.store_incompatible_file,
            ".rpm": self.store_incompatible_file,
        }
        if compound.endswith((".tar.gz", ".tgz", ".tar.xz", ".txz")):
            return self.extract_tar_archive
        if suffix == ".zip":
            return "zip"
        return handlers.get(suffix)

    def install_file(self):
        filename = filedialog.askopenfilename(
            title="Choisir un fichier d'application",
            filetypes=[
                ("Applications et archives",
                 "*.zip *.deb *.AppImage *.appimage *.flatpak *.flatpakref "
                 "*.py *.sh *.tar.gz *.tgz *.tar.xz *.txz *.exe *.msi *.rpm *.dmg"),
                ("Tous les fichiers", "*.*")
            ])
        if not filename:
            return

        source = Path(filename)
        suffix = source.suffix.lower()
        compound = source.name.lower()
        if suffix == ".zip":
            # Le manifest.json pourra fournir le nom définitif pendant l'import.
            name = source.stem
        else:
            name = simpledialog.askstring(
                "Nom de l'application",
                "Comment veux-tu appeler cette application ?",
                initialvalue=source.name.split(".")[0])
            if not name or not name.strip():
                return
            name = name.strip()

        github_info = None
        if suffix == ".zip":
            repository_url = simpledialog.askstring(
                "Mises à jour GitHub",
                "Lien du dépôt GitHub de cette application (facultatif) :\\n"
                "Exemple : https://github.com/proprietaire/projet")
            if repository_url and repository_url.strip():
                try:
                    github_info = github_repository_info(repository_url)
                except Exception as error:
                    messagebox.showwarning(
                        "Suivi des mises à jour impossible",
                        "Le dépôt GitHub n'a pas pu être reconnu :\\n" + str(error) +
                        "\\n\\nL'application sera installée sans suivi des mises à jour.")
        try:
            self.install_status.config(text="Préparation de l'installation…", fg="#555555")
            self.install_progress.pack(pady=(4, 10))
            self.install_progress.start(12)
            self.root.update()
            installer = self.get_file_installer(source)
            if installer is None:
                messagebox.showwarning(
                    "Format non pris en charge",
                    "Aucun installateur spécialisé n'est disponible pour ce format.")
            elif installer == "zip":
                self.install_zip_archive(source, name, github_info=github_info)
            else:
                installer(source, name)
        except Exception as error:
            messagebox.showerror("Erreur", str(error))
            self.install_status.config(text="Opération échouée", fg="#e52535")
        finally:
            self.install_progress.stop()
            self.install_progress.pack_forget()
            self.refresh_installed_apps()

    def build_apps_tab(self):
        p = self.apps_tab
        self.title(p, "Mes applications installées")
        tk.Label(p, text="Retrouve les applications ajoutées avec Raspberry Store.",
                 bg="white", fg="#555555", font=("Arial", 10)).pack(pady=(0, 10))
        container = tk.Frame(p, bg="white")
        container.pack(fill="both", expand=True, padx=24, pady=8)
        scrollbar = tk.Scrollbar(container)
        scrollbar.pack(side="right", fill="y")
        self.apps_list = tk.Listbox(
            container, height=12, font=("Arial", 10), selectmode=tk.SINGLE,
            exportselection=False, relief="solid", bd=1,
            yscrollcommand=scrollbar.set)
        self.apps_list.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=self.apps_list.yview)
        buttons = tk.Frame(p, bg="white")
        buttons.pack(pady=10)
        tk.Button(buttons, text="Actualiser", command=self.refresh_installed_apps,
                  font=("Arial", 10), padx=12, pady=9).pack(side="left", padx=5)
        tk.Button(buttons, text="Détails", command=self.show_selected_app_details,
                  font=("Arial", 10, "bold"), padx=12, pady=9).pack(side="left", padx=5)
        tk.Button(buttons, text="Inspecter le script", command=self.inspect_selected_script,
                  font=("Arial", 10), padx=12, pady=9).pack(side="left", padx=5)
        tk.Button(buttons, text="Ouvrir le dossier", command=self.open_selected_app_folder,
                  font=("Arial", 10), padx=12, pady=9).pack(side="left", padx=5)
        tk.Button(buttons, text="Restaurer une sauvegarde", command=self.restore_selected_app,
                  font=("Arial", 10), padx=12, pady=9).pack(side="left", padx=5)
        tk.Button(buttons, text="Supprimer", command=self.remove_selected_app,
                  bg="#e52535", fg="white", relief="flat",
                  font=("Arial", 10, "bold"), padx=14, pady=9).pack(side="left", padx=5)
        self.apps_status = tk.Label(
            p, text="Seuls les fichiers gérés par Raspberry Store sont affichés ici.",
            bg="white", fg="#777777", font=("Arial", 9), wraplength=560)
        self.apps_status.pack(pady=(0, 10))
        self.refresh_installed_apps()

    def refresh_installed_apps(self):
        if not hasattr(self, "apps_list"):
            return
        self.apps_list.delete(0, tk.END)
        self.installed_app_entries = []
        for folder in sorted(APPS.iterdir(), key=lambda item: item.name.lower()):
            if not folder.is_dir():
                continue
            metadata = {}
            metadata_file = folder / "application.json"
            if metadata_file.is_file():
                try:
                    loaded = json.loads(metadata_file.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        metadata = loaded
                except (OSError, json.JSONDecodeError):
                    pass
            app_id = str(metadata.get("id") or folder.name)
            name = str(metadata.get("name") or "")
            description = str(metadata.get("description") or "")
            shortcut = DESKTOP / f"Raspberry-Store-{app_id}.desktop"
            if not name and shortcut.is_file():
                try:
                    content = shortcut.read_text(encoding="utf-8")
                    match = re.search(r"^Name=(.*)$", content, re.M)
                    name = match.group(1).strip() if match else ""
                except OSError:
                    pass
            name = name or folder.name
            self.installed_app_entries.append((folder, app_id, name))
            suffix = " — " + description if description else ""
            self.apps_list.insert(tk.END, name + suffix)
        count = len(self.installed_app_entries)
        self.apps_status.config(
            text=f"{count} application(s) gérée(s) par Raspberry Store. "
                 "La suppression retire les fichiers de l'application et son raccourci, "
                 "pas les paquets système.")

    def show_selected_app_details(self):
        """Affiche les métadonnées et l'inventaire local sans exécuter l'application."""
        selection = self.apps_list.curselection()
        if not selection:
            messagebox.showinfo("Détails", "Sélectionne une application.")
            return
        folder, app_id, display_name = self.installed_app_entries[selection[0]]
        metadata = {}
        metadata_file = folder / "application.json"
        if metadata_file.is_file():
            try:
                loaded = json.loads(metadata_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    metadata = loaded
            except (OSError, json.JSONDecodeError):
                messagebox.showwarning(
                    "Métadonnées illisibles",
                    "Le fichier application.json est absent ou invalide. "
                    "L'inventaire du dossier reste disponible.")
        try:
            safe_folder = folder.resolve(strict=True)
            if safe_folder.parent != APPS.resolve() or safe_folder == APPS.resolve():
                raise ValueError("Le dossier ne se trouve pas dans le répertoire géré.")
            files = [item for item in safe_folder.rglob("*") if item.is_file()]
            total_bytes = sum(item.stat().st_size for item in files)
        except (OSError, ValueError) as error:
            messagebox.showerror("Détails indisponibles", str(error))
            return

        def human_size(value):
            amount = float(value)
            for unit in ("o", "Ko", "Mo", "Go", "To"):
                if amount < 1024 or unit == "To":
                    return f"{amount:.1f} {unit}" if unit != "o" else f"{int(amount)} o"
                amount /= 1024
            return str(value)

        kind = str(metadata.get("kind") or "non renseigné")
        version = str(metadata.get("version") or "non renseignée")
        architecture = str(metadata.get("architecture") or "non renseignée")
        installed_at = metadata.get("installed_at")
        try:
            installed_label = time.strftime(
                "%d/%m/%Y à %H:%M", time.localtime(int(installed_at)))
        except (TypeError, ValueError, OverflowError, OSError):
            installed_label = "non renseignée"
        dependencies = metadata.get("dependencies", [])
        if not isinstance(dependencies, list):
            dependencies = []
        dependencies_text = ", ".join(str(item) for item in dependencies[:50]) or "Aucune déclarée"
        source = str(metadata.get("source") or metadata.get("github_repo") or
                     metadata.get("update_url") or metadata.get("update_manifest_url") or
                     "Non renseignée")
        entrypoint = str(metadata.get("entrypoint") or metadata.get("filename") or
                         metadata.get("command") or "Non renseigné")
        shortcut = DESKTOP / f"Raspberry-Store-{app_id}.desktop"
        shortcut_status = "Présent" if shortcut.is_file() else "Absent"
        lines = [
            f"Application : {display_name}",
            f"Identifiant : {app_id}",
            f"Type d'installation : {kind}",
            f"Version : {version}",
            f"Architecture enregistrée : {architecture}",
            f"Date d'installation : {installed_label}",
            f"Source : {source}",
            f"Point d'entrée : {entrypoint}",
            f"Dossier : {safe_folder}",
            f"Raccourci du bureau : {shortcut_status}",
            f"Fichiers : {len(files)}",
            f"Taille totale : {human_size(total_bytes)}",
            f"Dépendances déclarées : {dependencies_text}",
            f"SHA-256 de l'archive : {metadata.get('sha256') or 'Non enregistré'}",
            f"SHA-256 de l'installation : {metadata.get('installed_tree_sha256') or 'Non enregistré'}",
        ]
        window = tk.Toplevel(self.root)
        window.title("Détails — " + display_name)
        window.geometry("760x560")
        window.minsize(560, 400)
        window.transient(self.root)
        frame = tk.Frame(window, bg="white")
        frame.pack(fill="both", expand=True, padx=14, pady=14)
        tk.Label(frame, text=display_name, bg="white", fg="#202124",
                 font=("Arial", 16, "bold")).pack(anchor="w", pady=(0, 8))
        text_area = tk.Text(frame, wrap="word", font=("Arial", 10), padx=10, pady=10)
        scrollbar = tk.Scrollbar(frame, command=text_area.yview)
        text_area.configure(yscrollcommand=scrollbar.set)
        text_area.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        text_area.insert("1.0", "\n".join(lines))
        text_area.configure(state="disabled")
        tk.Button(window, text="Fermer", command=window.destroy,
                  font=("Arial", 10), padx=18, pady=8).pack(pady=(0, 12))

    def inspect_selected_script(self):
        """Affiche le contenu d'un script shell géré, sans jamais l'exécuter."""
        selection = self.apps_list.curselection()
        if not selection:
            messagebox.showinfo("Inspection", "Sélectionne une application.")
            return
        folder, app_id, display_name = self.installed_app_entries[selection[0]]
        try:
            safe_folder = folder.resolve(strict=True)
            if safe_folder.parent != APPS.resolve() or safe_folder == APPS.resolve():
                raise ValueError("Le dossier n'est pas une application gérée autorisée.")
            metadata_file = safe_folder / "application.json"
            metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict) or metadata.get("kind") != "shell":
                messagebox.showinfo(
                    "Inspection des scripts",
                    "L'application sélectionnée n'est pas un script shell géré.")
                return
            filename = metadata.get("filename")
            if not isinstance(filename, str) or not filename or Path(filename).name != filename:
                raise ValueError("Le nom du fichier du script est invalide.")
            script = (safe_folder / filename).resolve(strict=True)
            if script.parent != safe_folder or not script.is_file():
                raise ValueError("Le script n'est pas un fichier direct du dossier géré.")
            if script.stat().st_size > 256 * 1024:
                raise ValueError("Le script dépasse la limite d'inspection de 256 Kio.")
            content = script.read_text(encoding="utf-8")
        except (OSError, ValueError, UnicodeError, json.JSONDecodeError) as error:
            messagebox.showerror("Inspection impossible", str(error))
            return

        window = tk.Toplevel(self.root)
        window.title("Inspection du script — " + display_name)
        window.geometry("820x600")
        window.minsize(580, 380)
        window.transient(self.root)
        header = tk.Frame(window, bg="#fff4e5")
        header.pack(fill="x")
        tk.Label(
            header,
            text="Lecture seule — ce script ne sera pas exécuté.",
            bg="#fff4e5", fg="#7a4300",
            font=("Arial", 10, "bold"), padx=12, pady=9).pack(anchor="w")
        tk.Label(
            window, text=str(script), fg="#555555",
            font=("Arial", 9), anchor="w").pack(fill="x", padx=12, pady=6)
        body = tk.Frame(window)
        body.pack(fill="both", expand=True, padx=12, pady=6)
        area = tk.Text(body, wrap="none", font=("Monospace", 10), padx=8, pady=8)
        ybar = tk.Scrollbar(body, orient="vertical", command=area.yview)
        xbar = tk.Scrollbar(window, orient="horizontal", command=area.xview)
        area.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        area.pack(side="left", fill="both", expand=True)
        ybar.pack(side="right", fill="y")
        xbar.pack(fill="x", padx=12)
        area.insert("1.0", content)
        area.configure(state="disabled")
        tk.Button(window, text="Fermer", command=window.destroy,
                  padx=18, pady=7).pack(pady=10)

    def open_selected_app_folder(self):
        selection = self.apps_list.curselection()
        if not selection:
            messagebox.showinfo("Mes applications", "Sélectionne une application.")
            return
        folder = self.installed_app_entries[selection[0]][0]
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(folder)])

    def restore_selected_app(self):
        selection = self.apps_list.curselection()
        if not selection:
            messagebox.showinfo("Restauration", "Sélectionne l'application à restaurer.")
            return
        current_folder, current_id, name = self.installed_app_entries[selection[0]]
        backup_base = BACKUPS.resolve()
        backups = []
        backup_root = backup_base / current_id
        if backup_root.is_dir():
            backups = sorted(
                (p for p in backup_root.iterdir()
                 if p.is_dir() and (p / "application.json").is_file()),
                key=lambda p: p.stat().st_mtime, reverse=True)
        # Après une mise à jour, l'ancien identifiant peut différer du nouveau.
        if not backups:
            for candidate_root in backup_base.iterdir():
                if not candidate_root.is_dir():
                    continue
                for candidate in candidate_root.iterdir():
                    info_file = candidate / "BACKUP_INFO.json"
                    if info_file.is_file():
                        try:
                            info = json.loads(info_file.read_text(encoding="utf-8"))
                            if info.get("name") == name:
                                backups.append(candidate)
                        except (OSError, json.JSONDecodeError):
                            continue
            backups.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        if not backups:
            messagebox.showinfo("Restauration", "Aucune sauvegarde disponible pour cette application.")
            return
        backup = backups[0].resolve()
        if not backup.is_relative_to(backup_base) or backup == backup_base:
            messagebox.showerror("Restauration impossible", "Chemin de sauvegarde non autorisé.")
            return
        if not messagebox.askyesno(
                "Confirmer la restauration",
                f"Restaurer {name} depuis la sauvegarde du {time.strftime('%d/%m/%Y %H:%M', time.localtime(backup.stat().st_mtime))} ?\\n"
                "La version actuellement installée sera remplacée."):
            return

        staging = APPS / (".restore-" + uuid.uuid4().hex)
        old_folder = APPS / (".before-restore-" + uuid.uuid4().hex)
        restored_folder = None
        try:
            root_apps = APPS.resolve()
            safe_current = current_folder.resolve()
            if safe_current.parent != root_apps or safe_current == root_apps:
                raise ValueError("Le dossier actuellement installé n'est pas autorisé.")
            restored_metadata = json.loads(
                (backup / "application.json").read_text(encoding="utf-8"))
            if not isinstance(restored_metadata, dict):
                raise ValueError("Métadonnées de sauvegarde invalides.")
            restored_id = str(restored_metadata.get("id") or current_id)
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", restored_id):
                raise ValueError("Identifiant de sauvegarde invalide.")
            restored_folder = APPS / restored_id
            if restored_folder.exists() and restored_folder.resolve() != safe_current:
                raise ValueError("Le dossier de destination existe déjà; restauration annulée.")

            shutil.copytree(backup, staging, ignore=shutil.ignore_patterns("BACKUP_INFO.json"))
            restored_metadata["id"] = restored_id
            (staging / "application.json").write_text(
                json.dumps(restored_metadata, ensure_ascii=False, indent=2),
                encoding="utf-8")

            safe_current.rename(old_folder)
            try:
                staging.rename(restored_folder)
                desktop_shortcut(
                    str(restored_metadata.get("name") or name),
                    restored_folder, restored_id,
                    icon=str(restored_metadata.get("icon") or "applications-internet"))
                self.refresh_installed_apps()
                self.refresh_icons()
            except Exception:
                if restored_folder.exists():
                    shutil.rmtree(restored_folder, ignore_errors=True)
                if old_folder.exists() and not safe_current.exists():
                    old_folder.rename(safe_current)
                self._remove_managed_shortcuts(restored_id)
                raise

            # Ne retirer l'ancien raccourci et dossier qu'après validation de la nouvelle installation.
            if current_id != restored_id:
                self._remove_managed_shortcuts(current_id)
            shutil.rmtree(old_folder, ignore_errors=True)
            messagebox.showinfo("Restauration terminée", name + " a été restaurée.")
        except Exception as error:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            if old_folder.exists() and not Path(current_folder).exists():
                try:
                    old_folder.rename(Path(current_folder))
                except OSError:
                    pass
            messagebox.showerror("Restauration impossible", str(error))

    def get_app_uninstaller(self, metadata):
        """Retourne un désinstallateur dédié au type d'installation."""
        kind = str(metadata.get("kind") or "managed").lower()
        uninstallers = {
            "appimage": self.uninstall_appimage,
            "webapp": self.uninstall_managed_files,
            "google_webapp": self.uninstall_managed_files,
            "zip": self.uninstall_managed_files,
            "python": self.uninstall_managed_files,
            "shell": self.uninstall_managed_files,
            "windows": self.uninstall_managed_files,
            "managed": self.uninstall_managed_files,
        }
        # Les anciens paquets ZIP utilisent parfois le type webapp ou un type absent.
        return uninstallers.get(kind, self.uninstall_managed_files if not kind else None)

    def _remove_managed_shortcuts(self, app_id):
        shortcut_names = {
            f"Raspberry-Store-{app_id}.desktop",
            f"raspberry-store-{app_id}.desktop"
        }
        for shortcut_dir in (DESKTOP, Path.home() / ".local" / "share" / "applications"):
            for shortcut_name in shortcut_names:
                candidate = shortcut_dir / shortcut_name
                if candidate.is_file() and candidate.is_relative_to(shortcut_dir):
                    candidate.unlink()

    def uninstall_managed_files(self, folder, app_id, name):
        """Retire les fichiers privés d'une application gérée, sans toucher aux données externes."""
        folder = Path(folder).resolve()
        if folder.parent != APPS.resolve() or folder == APPS.resolve():
            raise ValueError("Dossier d'application non autorisé.")
        self._remove_managed_shortcuts(app_id)
        shutil.rmtree(folder)

    def uninstall_appimage(self, folder, app_id, name):
        """Désinstallateur AppImage : retire le binaire copié et les métadonnées gérées."""
        folder = Path(folder).resolve()
        if folder.parent != APPS.resolve() or folder == APPS.resolve():
            raise ValueError("Dossier AppImage non autorisé.")
        metadata_file = folder / "application.json"
        metadata = json.loads(metadata_file.read_text(encoding="utf-8")) if metadata_file.is_file() else {}
        filename = metadata.get("filename")
        if filename:
            candidate = (folder / str(filename)).resolve()
            if candidate.parent != folder or not candidate.is_file():
                raise ValueError("Le fichier AppImage enregistré est invalide.")
        self._remove_managed_shortcuts(app_id)
        shutil.rmtree(folder)

    def confirm_uninstall_preview(self, name, lines):
        """Affiche un aperçu défilant et attend une confirmation explicite."""
        window = tk.Toplevel(self.root)
        window.title("Aperçu de la désinstallation — " + name)
        window.geometry("760x560")
        window.minsize(520, 360)
        window.transient(self.root)
        window.grab_set()
        confirmed = {"value": False}

        header = tk.Frame(window, bg="#fff4e5")
        header.pack(fill="x")
        tk.Label(
            header,
            text="Vérifie le contenu avant de confirmer la suppression.",
            bg="#fff4e5", fg="#7a4300",
            font=("Arial", 10, "bold"), padx=12, pady=10).pack(anchor="w")

        body = tk.Frame(window)
        body.pack(fill="both", expand=True, padx=12, pady=10)
        area = tk.Text(body, wrap="word", font=("Monospace", 9), padx=10, pady=10)
        scrollbar = tk.Scrollbar(body, orient="vertical", command=area.yview)
        area.configure(yscrollcommand=scrollbar.set)
        area.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        area.insert("1.0", "\\n".join(lines))
        area.configure(state="disabled")

        actions = tk.Frame(window)
        actions.pack(fill="x", padx=12, pady=(0, 12))

        def close(accept=False):
            confirmed["value"] = bool(accept)
            window.grab_release()
            window.destroy()

        tk.Button(
            actions, text="Annuler", command=lambda: close(False),
            padx=18, pady=8).pack(side="right", padx=(8, 0))
        tk.Button(
            actions, text="Désinstaller", command=lambda: close(True),
            bg="#b3261e", fg="white", padx=18, pady=8).pack(side="right")
        window.protocol("WM_DELETE_WINDOW", lambda: close(False))
        window.wait_window()
        return confirmed["value"]

    def remove_selected_app(self):
        selection = self.apps_list.curselection()
        if not selection:
            messagebox.showinfo("Mes applications", "Sélectionne une application à supprimer.")
            return
        folder, app_id, name = self.installed_app_entries[selection[0]]
        try:
            root_apps = APPS.resolve()
            safe_folder = folder.resolve()
            if safe_folder.parent != root_apps or safe_folder == root_apps:
                raise ValueError("Le dossier sélectionné n'est pas un dossier d'application autorisé.")
            metadata_file = safe_folder / "application.json"
            metadata = {}
            if metadata_file.is_file():
                try:
                    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    metadata = {}
            if metadata.get("id") not in (None, app_id):
                raise ValueError("L'identifiant de l'application ne correspond pas au dossier.")
            dependents = []
            for other_folder in APPS.iterdir():
                if not other_folder.is_dir() or other_folder.resolve() == safe_folder:
                    continue
                other_metadata_file = other_folder / "application.json"
                if not other_metadata_file.is_file():
                    continue
                try:
                    other_metadata = json.loads(other_metadata_file.read_text(encoding="utf-8"))
                    required = other_metadata.get("app_dependencies", [])
                    if app_id in required or name in required:
                        dependents.append(other_metadata.get("name", other_folder.name))
                except (OSError, json.JSONDecodeError):
                    continue
            if dependents:
                raise RuntimeError(
                    "Désinstallation bloquée : ces applications dépendent de "
                    + name + " : " + ", ".join(dependents)
                    + ". Désinstalle d'abord les applications dépendantes.")
            uninstaller = self.get_app_uninstaller(metadata)
            if uninstaller is None:
                raise RuntimeError(
                    "Aucun désinstallateur sûr n'est disponible pour ce type d'application.")
            inventory = build_uninstall_preview(safe_folder)
            shortcut_paths = []
            for shortcut_dir in (DESKTOP, Path.home() / ".local" / "share" / "applications"):
                for shortcut_name in (
                        f"Raspberry-Store-{app_id}.desktop",
                        f"raspberry-store-{app_id}.desktop"):
                    candidate = shortcut_dir / shortcut_name
                    if candidate.is_file() and not candidate.is_symlink():
                        shortcut_paths.append(str(candidate))
            preview_lines = [
                f"Application : {name}",
                f"Type : {metadata.get('kind') or 'non renseigné'}",
                f"Dossier : {safe_folder}",
                f"Éléments recensés : {len(inventory['entries']) + inventory['omitted']}",
                f"Taille des fichiers ordinaires : {inventory['total_bytes']} octets",
                f"Éléments inaccessibles : {inventory['inaccessible']}",
                f"Raccourcis supprimés : {len(shortcut_paths)}",
                "",
                "PÉRIMÈTRE DE LA SUPPRESSION",
                "• Le dossier de cette application dans Motamii-Installer/applications.",
                "• Les raccourcis Raspberry Store listés ci-dessous.",
                "• Aucun paquet APT/Flatpak système ne sera désinstallé.",
                "• Les fichiers et données hors de ce dossier ne seront pas supprimés.",
                "",
                "CONTENU DU DOSSIER",
            ]
            preview_lines.extend("• " + item for item in inventory["entries"])
            if inventory["omitted"]:
                preview_lines.append(
                    f"… {inventory['omitted']} élément(s) supplémentaire(s) non affiché(s).")
            if shortcut_paths:
                preview_lines.extend(["", "RACCOURCIS"] +
                                     ["• " + path for path in shortcut_paths])
            if inventory["inaccessible"]:
                preview_lines.append(
                    "Attention : certains éléments n'ont pas pu être lus; l'aperçu peut être incomplet.")

            if not self.confirm_uninstall_preview(name, preview_lines):
                return

            # Revalide le chemin après la confirmation pour éviter une suppression hors périmètre.
            safe_folder = folder.resolve(strict=True)
            if safe_folder.parent != APPS.resolve() or safe_folder == APPS.resolve():
                raise ValueError("Le dossier a changé depuis l'aperçu; désinstallation annulée.")
            operation_started = time.monotonic()
            try:
                uninstaller(safe_folder, app_id, name)
            except Exception as error:
                record_operation(
                    name, "uninstall", "failed", str(error),
                    app_id=app_id, source=str(metadata.get("kind") or "managed"),
                    duration_ms=int((time.monotonic() - operation_started) * 1000),
                    stderr=str(error))
                raise
            record_operation(
                name, "uninstall", "success", "Fichiers gérés et raccourcis retirés.",
                app_id=app_id, source=str(metadata.get("kind") or "managed"),
                exit_code=0,
                duration_ms=int((time.monotonic() - operation_started) * 1000))
            self.refresh_installed_apps()
            self.refresh_icons()
            self.install_status.config(text="Désinstallation complète : " + name, fg="#16833b")
        except Exception as error:
            messagebox.showerror("Désinstallation impossible", str(error))

    def create_file_shortcut(self, name, app_folder, app_id, command,
                             icon="applications-internet", terminal=False):
        shortcut = DESKTOP / f"Raspberry-Store-{app_id}.desktop"
        content = f'''[Desktop Entry]
Type=Application
Name={name}
Exec={command}
Icon={icon}
Terminal={"true" if terminal else "false"}
Categories=Utility;
'''
        shortcut.write_text(content, encoding="utf-8")
        shortcut.chmod(0o755)
        return shortcut

    def system_architecture(self):
        try:
            result = subprocess.run(
                ["dpkg", "--print-architecture"],
                capture_output=True, text=True, check=True, timeout=5)
            return result.stdout.strip().lower()
        except (OSError, subprocess.SubprocessError):
            return "inconnue"

    def check_file_architecture(self, source, file_type):
        host = self.system_architecture()
        package_arch = "inconnue"
        details = ""

        if file_type == "deb":
            if not shutil.which("dpkg-deb"):
                messagebox.showwarning(
                    "Architecture non vérifiée",
                    "L'outil dpkg-deb est introuvable. Raspberry Store ne peut pas vérifier "
                    "l'architecture de ce paquet.")
                return False
            result = subprocess.run(
                ["dpkg-deb", "-f", str(source), "Architecture"],
                capture_output=True, text=True, check=False, timeout=10)
            if result.returncode == 0:
                package_arch = result.stdout.strip().lower()
            else:
                messagebox.showerror(
                    "Paquet DEB invalide",
                    "Impossible de lire l'architecture de ce paquet DEB.")
                return False
        else:
            try:
                with source.open("rb") as file:
                    header = file.read(64)
                if len(header) < 20 or header[:4] != b"\\x7fELF":
                    package_arch = "inconnue"
                else:
                    endian = "<" if header[5] == 1 else ">" if header[5] == 2 else None
                    elf_class = {1: 32, 2: 64}.get(header[4])
                    machine = struct.unpack(endian + "H", header[18:20])[0] if endian else -1
                    package_arch = {
                        3: "i386", 40: "arm", 62: "amd64",
                        183: "arm64"
                    }.get(machine, "inconnue")
                    expected_class = {
                        "i386": 32, "arm": 32, "amd64": 64, "arm64": 64
                    }.get(package_arch)
                    if expected_class and elf_class != expected_class:
                        package_arch = "inconnue"
                        details = "L'en-tête ELF présente une classe incohérente avec son type de processeur."
            except OSError:
                package_arch = "inconnue"

        aliases = {
            "x86_64": "amd64", "x86-64": "amd64",
            "aarch64": "arm64", "armv7l": "armhf",
            "armv6l": "armhf", "i686": "i386"
        }
        host = aliases.get(host, host)
        package_arch = aliases.get(package_arch, package_arch)

        if package_arch == "all":
            return True

        if host == "inconnue" or package_arch == "inconnue":
            return messagebox.askyesno(
                "Architecture non vérifiée",
                f"Architecture du système : {host}\n"
                f"Architecture du fichier : {package_arch}\n\n"
                "Raspberry Store ne peut pas confirmer leur compatibilité. "
                "N'installe ce fichier que si tu connais sa provenance et sa compatibilité. "
                "Veux-tu continuer ?")

        compatible = package_arch == host
        # Simuler la résolution des dépendances DEB sans modifier le système.
        if file_type == "deb" and package_arch in (host, "all") and shutil.which("apt-get"):
            simulation = subprocess.run(
                ["apt-get", "--simulate", "install", str(source)],
                capture_output=True, text=True, check=False, timeout=90,
                env={**__import__("os").environ, "LC_ALL": "C"})
            if simulation.returncode != 0:
                messagebox.showerror(
                    "Dépendances incompatibles",
                    "APT ne peut pas résoudre les dépendances de ce paquet sur ce Raspberry Pi.\\n\\n"
                    + (simulation.stderr.strip()[-1800:] or simulation.stdout.strip()[-1800:]))
                return False
            if any(line.startswith("Remv ") for line in simulation.stdout.splitlines()):
                if not messagebox.askyesno(
                        "Conflit de dépendances",
                        "La simulation APT prévoit de retirer des paquets existants. "
                        "L'installation peut affecter d'autres applications. Continuer ?"):
                    return False
        if file_type == "appimage" and host == "arm64" and package_arch == "arm":
            details = (
                "Un AppImage ARM 32 bits peut nécessiter des bibliothèques 32 bits "
                "supplémentaires sur un système 64 bits.")
            compatible = None
        elif file_type == "deb" and host == "arm64" and package_arch == "armhf":
            details = (
                "Un paquet ARMHF sur un système ARM64 peut nécessiter la prise en charge "
                "multiarchitecture et des bibliothèques 32 bits.")
            compatible = None

        if compatible is False:
            messagebox.showerror(
                "Architecture incompatible",
                f"Ce fichier est prévu pour {package_arch}, mais ton système utilise {host}.\n\n"
                "Choisis une version destinée à l'architecture de ton Raspberry Pi.")
            return False

        if compatible is None:
            return messagebox.askyesno(
                "Compatibilité à confirmer",
                f"Architecture du système : {host}\n"
                f"Architecture du fichier : {package_arch}\n\n"
                f"{details}\n\n"
                "Veux-tu tout de même continuer ?")

        return True

    def install_deb(self, source, name):
        if not self.check_file_architecture(source, "deb"):
            return
        if not shutil.which("pkexec") or not shutil.which("apt"):
            messagebox.showinfo(
                "Paquet DEB",
                "Pour installer ce paquet, ouvre un terminal et exécute :\n"
                f"sudo apt install ./{source.name}\n\n"
                "Place d'abord le fichier dans le dossier courant.")
            return
        if not messagebox.askyesno(
                "Confirmer l'installation",
                "Un paquet DEB peut modifier le système. "
                "N'installe que des fichiers provenant d'une source fiable.\n\n"
                "Continuer ?"):
            return
        operation_started = time.monotonic()
        try:
            result = subprocess.run(
                ["pkexec", "apt", "install", "-y", str(source)],
                capture_output=True, text=True, check=False, timeout=900)
        except (OSError, subprocess.TimeoutExpired) as error:
            record_operation(
                name, "install_deb", "failed", str(error),
                source="local-deb",
                duration_ms=int((time.monotonic() - operation_started) * 1000),
                stderr=str(error))
            raise RuntimeError("L'installation du paquet DEB a échoué : " + str(error))
        record_operation(
            name, "install_deb",
            "success" if result.returncode == 0 else "failed",
            "Installation du paquet DEB terminée." if result.returncode == 0
            else "Installation du paquet DEB annulée ou échouée.",
            source="local-deb", exit_code=result.returncode,
            duration_ms=int((time.monotonic() - operation_started) * 1000),
            stdout=result.stdout or "", stderr=result.stderr or "")
        if result.returncode == 0:
            self.install_status.config(text="Paquet installé : " + name, fg="#16833b")
            messagebox.showinfo("Raspberry Store", name + " a été installé.")
        else:
            detail = (result.stderr or result.stdout or
                      "L'installation du paquet DEB a été annulée ou a échoué.")[-1800:]
            raise RuntimeError(detail)

    def find_application_logo(self, folder):
        if not folder or not folder.exists():
            return None
        candidates = []
        for path in folder.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in (".png", ".svg", ".xpm"):
                continue
            try:
                if path.stat().st_size > 5 * 1024 * 1024:
                    continue
            except OSError:
                continue
            stem = path.stem.lower()
            priority = 0 if any(word in stem for word in ("logo", "icon", "favicon", "app")) else 1
            depth = len(path.relative_to(folder).parts)
            candidates.append((priority, depth, path))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1], item[2].name.lower()))
        return candidates[0][2]

    def choose_application_icon(self, name, folder, destination=None):
        logo = self.find_application_logo(folder)
        if logo and messagebox.askyesno(
                "Logo détecté",
                f"Un logo a été trouvé pour {name} :\n{logo.name}\n\n"
                "Veux-tu l'utiliser comme icône du raccourci sur le bureau ?"):
            if destination and logo.parent.resolve() != destination.resolve():
                saved_logo = destination / ("logo-application" + logo.suffix.lower())
                shutil.copy2(logo, saved_logo)
                logo = saved_logo
            return str(logo)
        return "applications-internet"

    def install_appimage(self, source, name):
        if not self.check_file_architecture(source, "appimage"):
            return
        app_id = uuid.uuid4().hex[:12]
        destination = APPS / app_id
        operation_started = time.monotonic()
        try:
            destination.mkdir(parents=True)
            target = destination / source.name
            shutil.copy2(source, target)
            target.chmod(target.stat().st_mode | 0o111)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            metadata = {
                "id": app_id, "name": name, "kind": "appimage",
                "filename": source.name, "sha256": digest,
                "installed_at": int(time.time()),
                "architecture": self.system_architecture(),
                "update_url": ""
            }
            (destination / "application.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            command = f'"{target}"'
            selected_icon = self.choose_application_icon(name, source.parent, destination)
            self.create_file_shortcut(name, destination, app_id, command, icon=selected_icon)
            record_operation(name, "install", "success", "AppImage installé.", app_id=app_id, source="appimage", exit_code=0, duration_ms=int((time.monotonic() - operation_started) * 1000))
            self.install_status.config(text="AppImage ajouté : " + name, fg="#16833b")
            messagebox.showinfo(
                "Raspberry Store",
                "L'AppImage est installé et son empreinte SHA-256 est enregistrée.\n"
                "L'architecture ELF a été contrôlée, mais le fonctionnement réel "
                "dépend aussi des bibliothèques et du système.")
        except Exception as error:
            record_operation(name, "install", "failed", str(error), app_id=app_id, source="appimage", duration_ms=int((time.monotonic() - operation_started) * 1000), stderr=str(error))
            shutil.rmtree(destination, ignore_errors=True)
            (DESKTOP / f"Raspberry-Store-{app_id}.desktop").unlink(missing_ok=True)
            raise

    def install_flatpak(self, source, name):
        if not shutil.which("flatpak"):
            raise RuntimeError(
                "Flatpak n'est pas installé. Il faut d'abord installer et configurer Flatpak.")
        if not messagebox.askyesno(
                "Confirmer l'installation",
                "Flatpak peut télécharger et installer un logiciel. "
                "Vérifie que la source est fiable.\n\nContinuer ?"):
            return
        result = subprocess.run(
            ["flatpak", "install", "--user", "-y", str(source)],
            check=False)
        if result.returncode != 0:
            raise RuntimeError("L'installation Flatpak a échoué.")
        self.install_status.config(text="Application Flatpak installée : " + name,
                                   fg="#16833b")
        messagebox.showinfo("Raspberry Store", name + " a été installé.")

    def install_python(self, source, name):
        app_id = uuid.uuid4().hex[:12]
        destination = APPS / app_id
        destination.mkdir(parents=True)
        target = destination / source.name
        shutil.copy2(source, target)
        metadata = {
            "id": app_id, "name": name, "kind": "python",
            "filename": source.name, "installed_at": int(time.time())
        }
        (destination / "application.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        selected_icon = self.choose_application_icon(name, source.parent)
        if selected_icon == "applications-internet":
            selected_icon = "applications-python"
        self.create_file_shortcut(
            name, destination, app_id, f'python3 "{target}"',
            icon=selected_icon, terminal=True)
        self.install_status.config(text="Application Python ajoutée : " + name,
                                   fg="#16833b")
        messagebox.showinfo(
            "Raspberry Store",
            "Le raccourci a été créé. Le programme Python s'ouvrira dans un terminal.")

    def install_shell_script(self, source, name):
        app_id = uuid.uuid4().hex[:12]
        destination = APPS / app_id
        destination.mkdir(parents=True)
        target = destination / source.name
        shutil.copy2(source, target)
        metadata = {
            "id": app_id, "name": name, "kind": "shell",
            "filename": source.name, "installed_at": int(time.time())
        }
        (destination / "application.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        selected_icon = self.choose_application_icon(name, source.parent, destination)
        if selected_icon == "applications-internet":
            selected_icon = "utilities-terminal"
        self.create_file_shortcut(
            name, destination, app_id, f'x-terminal-emulator -e bash "{target}"',
            icon=selected_icon, terminal=False)
        record_operation(
            name, "register_script", "success",
            "Script copié dans les applications gérées et raccourci créé. "
            "Le script n'a pas été exécuté pendant l'installation.",
            app_id=app_id, source="local-shell-script")
        self.install_status.config(text="Script ajouté : " + name, fg="#16833b")
        messagebox.showwarning(
            "Script ajouté",
            "Le script n'a pas été exécuté pendant l'installation.\n"
            "Son raccourci ouvrira un terminal pour le lancer. "
            "N'exécute que des scripts dont tu comprends la provenance.")

    def prepare_python_environment(self, app_folder, quiet=False):
        """Crée un environnement isolé et journalise la préparation Python."""
        app_folder = Path(app_folder)
        requirements = app_folder / "requirements.txt"
        venv = app_folder / ".venv"
        python = venv / "bin" / "python"
        operation_started = time.monotonic()
        stdout_parts = []
        stderr_parts = []
        if requirements.is_file():
            if requirements.stat().st_size > 1024 * 1024:
                raise ValueError("requirements.txt dépasse 1 Mo.")
            for line in requirements.read_text(encoding="utf-8").splitlines():
                value = line.strip()
                if value and not value.startswith("#") and value.startswith(("-", "git+", "http:", "https:", "file:")):
                    raise ValueError("requirements.txt contient une option ou une source directe non autorisée.")
            if not messagebox.askyesno(
                    "Dépendances Python",
                    "Créer un environnement isolé .venv et installer requirements.txt depuis PyPI ?",
                    parent=self.root):
                raise RuntimeError("Installation annulée : dépendances non acceptées.")
        try:
            result = subprocess.run(
                ["python3", "-m", "venv", str(venv)], check=True,
                timeout=180, capture_output=True, text=True)
            stdout_parts.append(result.stdout or "")
            stderr_parts.append(result.stderr or "")
            if requirements.is_file():
                result = subprocess.run(
                    [str(python), "-m", "pip", "install", "--disable-pip-version-check",
                     "--no-input", "-r", str(requirements)],
                    check=True, timeout=900, capture_output=True, text=True)
                stdout_parts.append(result.stdout or "")
                stderr_parts.append(result.stderr or "")
        except subprocess.CalledProcessError as error:
            stdout_parts.append(error.stdout or "")
            stderr_parts.append(error.stderr or "")
            detail = (error.stderr or error.stdout or str(error))[-1800:]
            record_operation(
                app_folder.name, "prepare-python", "failed", detail,
                source="python", exit_code=error.returncode,
                duration_ms=int((time.monotonic() - operation_started) * 1000),
                stdout="\\n".join(stdout_parts), stderr="\\n".join(stderr_parts))
            raise RuntimeError("Préparation de l'environnement Python impossible : " + detail)
        except (OSError, subprocess.TimeoutExpired) as error:
            stderr_parts.append(str(error))
            record_operation(
                app_folder.name, "prepare-python", "failed", str(error),
                source="python",
                duration_ms=int((time.monotonic() - operation_started) * 1000),
                stdout="\\n".join(stdout_parts), stderr="\\n".join(stderr_parts))
            raise RuntimeError("Impossible de préparer l'environnement Python : " + str(error))
        record_operation(
            app_folder.name, "prepare-python", "success",
            "Environnement virtuel Python préparé.", source="python",
            exit_code=0,
            duration_ms=int((time.monotonic() - operation_started) * 1000),
            stdout="\\n".join(stdout_parts), stderr="\\n".join(stderr_parts))
        return python
    def install_declared_apt_dependencies(self, dependencies, quiet=False):
        """Installe des dépendances APT nommées après simulation non destructive."""
        if not dependencies:
            return
        if (not isinstance(dependencies, list) or len(dependencies) > 30
                or any(not isinstance(package, str) or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,127}", package)
                       for package in dependencies)):
            raise ValueError("Liste de dépendances APT invalide dans manifest.json.")
        packages = list(dict.fromkeys(dependencies))
        if not shutil.which("apt-cache") or not shutil.which("apt-get") or not shutil.which("pkexec"):
            raise RuntimeError("APT ou pkexec est indisponible : dépendances système non installées.")
        unavailable = []
        for package in packages:
            check = subprocess.run(["apt-cache", "show", package], capture_output=True,
                                   text=True, check=False, timeout=30)
            if check.returncode != 0 or not check.stdout.strip():
                unavailable.append(package)
        if unavailable:
            raise RuntimeError("Paquet(s) absent(s) des dépôts APT configurés : " + ", ".join(unavailable))
        simulation = subprocess.run(
            ["apt-get", "--simulate", "install", "--no-install-recommends", *packages],
            capture_output=True, text=True, check=False, timeout=120,
            env={**os.environ, "LC_ALL": "C"})
        if simulation.returncode != 0:
            detail = (simulation.stderr or simulation.stdout)[-1600:]
            raise RuntimeError("APT ne peut pas résoudre les dépendances : " + detail)
        removals = [line for line in simulation.stdout.splitlines() if line.startswith("Remv ")]
        if removals:
            raise RuntimeError("Installation refusée : APT prévoit de retirer des paquets existants : "
                               + ", ".join(line.split()[1] for line in removals))
        if not messagebox.askyesno(
                "Dépendances système",
                "Paquets APT demandés :\n\n" + ", ".join(packages)
                + "\n\nSimulation sans suppression de paquets réussie. Installer depuis les dépôts déjà configurés ?",
                parent=self.root):
            raise RuntimeError("Installation annulée : dépendances système non acceptées.")
        result = subprocess.run(
            ["pkexec", "apt-get", "install", "-y", "--no-install-recommends", *packages],
            check=False, timeout=900)
        if result.returncode != 0:
            raise RuntimeError("L'installation des dépendances APT a échoué ou a été annulée.")
    def install_zip_nonweb_archive(self, source, name, github_info=None, quiet=False):
        """Installe un ZIP contenant une application Python ou un binaire Linux ARM64."""
        app_id = uuid.uuid4().hex[:12]
        destination = APPS / app_id
        operation_started = time.monotonic()
        try:
            with zipfile.ZipFile(source, "r") as archive:
                files = archive.infolist()
                if len(files) > 10000 or sum(item.file_size for item in files) > 500 * 1024 * 1024:
                    raise ValueError("Le ZIP dépasse les limites autorisées.")
                safe_files = []
                for item in files:
                    path = PurePosixPath(item.filename)
                    if path.is_absolute() or ".." in path.parts or item.filename.startswith(("/", "\\\\")):
                        raise ValueError("Le ZIP contient un chemin interdit.")
                    mode = (item.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise ValueError("Les liens symboliques ne sont pas autorisés dans les ZIP.")
                    safe_files.append((item, path))
                python_candidates = [
                    path for item, path in safe_files
                    if not item.is_dir() and path.suffix.lower() == ".py"
                    and path.name.lower() not in ("setup.py", "conftest.py")
                    and not any(part.lower() in ("test", "tests", "docs", "examples", "__pycache__", ".venv")
                                for part in path.parts)
                ]
                preferred_names = {"main.py", "app.py", "run.py", "launcher.py"}
                preferred_python = [path for path in python_candidates if path.name.lower() in preferred_names]
                if preferred_python:
                    python_candidates = preferred_python
                native_candidates = []
                for item, path in safe_files:
                    if item.is_dir() or path.suffix.lower() in (".py", ".sh"):
                        continue
                    try:
                        with archive.open(item) as stream:
                            header = stream.read(20)
                    except Exception:
                        continue
                    if len(header) >= 20 and header[:4] == bytes([127]) + b"ELF":
                        machine = int.from_bytes(header[18:20], "little")
                        native_candidates.append((path, machine))
                candidates = [("Python", path, None) for path in python_candidates]
                candidates += [("Linux ARM64" if machine == 183 else "Binaire Linux non ARM64", path, machine)
                               for path, machine in native_candidates]
                arm_candidates = [item for item in candidates if item[0] in ("Python", "Linux ARM64")]
                if not arm_candidates:
                    raise ValueError(
                        "Ce ZIP ne contient ni page web index.html, ni script Python détectable, "
                        "ni exécutable Linux ARM64. Les archives de code source sans point d'entrée "
                        "ne peuvent pas être installées automatiquement.")
                if len(arm_candidates) == 1:
                    selected = arm_candidates[0]
                else:
                    choices = "\n".join(
                        f"{index + 1}. {kind} — {path}" for index, (kind, path, _) in enumerate(arm_candidates))
                    answer = simpledialog.askinteger(
                        "Choisir le programme à lancer",
                        "Plusieurs points d'entrée ont été trouvés :\n\n" + choices
                        + "\n\nEntre le numéro du programme principal :",
                        parent=self.root, minvalue=1, maxvalue=len(arm_candidates))
                    if answer is None:
                        raise RuntimeError("Installation annulée.")
                    selected = arm_candidates[answer - 1]
                kind, entrypoint, machine = selected
                manifest_path = PurePosixPath("manifest.json")
                manifest_item = next((item for item, path in safe_files
                                      if not item.is_dir() and path == manifest_path), None)
                native_manifest = {}
                if manifest_item is not None:
                    with archive.open(manifest_item) as stream:
                        native_manifest = json.loads(stream.read(1024 * 1024).decode("utf-8"))
                    if not isinstance(native_manifest, dict):
                        raise ValueError("manifest.json doit contenir un objet JSON.")
                self.install_declared_apt_dependencies(native_manifest.get("dependencies", []), quiet=quiet)
                if kind == "Linux ARM64" and machine != 183:
                    raise ValueError("Le binaire sélectionné n'est pas compatible ARM64.")
                destination.mkdir(parents=True)
                for item, path in safe_files:
                    if item.is_dir():
                        continue
                    target = destination.joinpath(*path.parts)
                    if not target.resolve().is_relative_to(destination.resolve()):
                        raise ValueError("Chemin de fichier invalide.")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as input_file, target.open("wb") as output_file:
                        shutil.copyfileobj(input_file, output_file)
                target_entry = destination.joinpath(*entrypoint.parts)
                if kind == "Linux ARM64":
                    target_entry.chmod(target_entry.stat().st_mode | 0o755)
                    launch_code = (
                        "#!/usr/bin/env python3\nfrom pathlib import Path\nimport subprocess\n"
                        "app = Path(__file__).resolve().parent\n"
                        f"subprocess.Popen([str(app / {str(entrypoint)!r})], cwd=str(app), start_new_session=True)\n")
                else:
                    python = self.prepare_python_environment(destination, quiet=quiet)
                    launch_code = (
                        "#!/usr/bin/env python3\nfrom pathlib import Path\nimport subprocess\n"
                        "app = Path(__file__).resolve().parent\n"
                        f"subprocess.Popen([{str(python)!r}, str(app / {str(entrypoint)!r})], cwd=str(app), start_new_session=True)\n")
                launcher = destination / "lancer.py"
                launcher.write_text(launch_code, encoding="utf-8")
                launcher.chmod(0o755)
            metadata = dict(github_info or {})
            metadata.update({
                "id": app_id, "name": name, "kind": "python" if kind == "Python" else "native",
                "entrypoint": str(entrypoint), "installed_at": int(time.time()),
                "archive_sha256": hashlib.sha256(Path(source).read_bytes()).hexdigest(),
                "installed_tree_sha256": directory_sha256(destination),
            })
            if native_manifest.get("dependencies"):
                metadata["dependencies"] = native_manifest["dependencies"]
            (destination / "application.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            desktop_shortcut(name, destination, app_id, icon="application-x-executable")
            self.install_status.config(text=f"Application {kind} installée : " + name, fg="#16833b")
            if not quiet:
                messagebox.showinfo(
                    "Raspberry Store",
                    f"{name} a été ajoutée comme application {kind}.\n"
                    f"Point d'entrée : {entrypoint}\n\n"
                    "Le programme ne sera lancé qu'après un clic sur son raccourci. "
                    "Vérifie que la source du ZIP est fiable avant de l'ouvrir.")
            self.refresh_icons()
            record_operation(name, "install", "success", "Archive installée et raccourci créé.", app_id=app_id, source="zip", exit_code=0, duration_ms=int((time.monotonic() - operation_started) * 1000))
            return app_id
        except Exception as error:
            record_operation(name, "install", "failed", str(error), app_id=app_id, source="zip", duration_ms=int((time.monotonic() - operation_started) * 1000), stderr=str(error))
            shutil.rmtree(destination, ignore_errors=True)
            raise

    def install_zip_archive(self, source, name, github_info=None, quiet=False):
        app_id = uuid.uuid4().hex[:12]
        destination = APPS / app_id
        operation_started = time.monotonic()
        try:
            manifest_data = {}
            manifest_icon = None
            with zipfile.ZipFile(source, "r") as archive:
                files = archive.infolist()
                if len(files) > 10000:
                    raise ValueError("Le ZIP contient trop de fichiers.")
                if sum(item.file_size for item in files) > 500 * 1024 * 1024:
                    raise ValueError("Le ZIP dépasse la limite de 500 Mo.")

                # Vérifier tous les chemins avant de lire ou d'extraire le ZIP.
                safe_files = []
                index_candidates = []
                for item in files:
                    path = PurePosixPath(item.filename)
                    if (path.is_absolute() or ".." in path.parts
                            or item.filename.startswith(("/", "\\\\"))):
                        raise ValueError("Le ZIP contient un chemin interdit.")
                    safe_files.append((item, path))
                    if not item.is_dir() and path.name.lower() == "index.html":
                        index_candidates.append(path)

                if not index_candidates:
                    return self.install_zip_nonweb_archive(
                        source, name, github_info=github_info, quiet=quiet)

                # Déterminer le dossier racine avant de chercher les exécutables.
                min_depth = min(len(path.parts) for path in index_candidates)
                best_candidates = [
                    path for path in index_candidates if len(path.parts) == min_depth
                ]
                if len(best_candidates) != 1:
                    raise ValueError(
                        "Plusieurs fichiers index.html sont possibles. "
                        "Prépare un ZIP ne contenant qu'une seule application.")
                app_root = best_candidates[0].parent

                # Un ZIP peut contenir un site et une véritable application.
                # On cherche d'abord les points d'entrée natifs/Python dans le dossier retenu.
                native_candidates = []
                python_candidates = []
                for item, path in safe_files:
                    if item.is_dir() or (app_root.parts and path.parts[:len(app_root.parts)] != app_root.parts):
                        continue
                    relative = PurePosixPath(*path.parts[len(app_root.parts):]) if app_root.parts else path
                    if (relative.suffix.lower() == ".py"
                            and relative.name.lower() not in ("setup.py", "conftest.py")
                            and not any(part.lower() in ("test", "tests", "docs", "examples", "__pycache__", ".venv")
                                        for part in relative.parts)):
                        python_candidates.append(relative)
                    elif relative.name.lower() not in ("index.html",):
                        try:
                            with archive.open(item) as stream:
                                header = stream.read(20)
                            if len(header) >= 20 and header[:4] == bytes([127]) + b"ELF":
                                machine = int.from_bytes(header[18:20], "little")
                                if machine == 183:
                                    native_candidates.append(relative)
                        except (OSError, RuntimeError, zipfile.BadZipFile):
                            pass
                preferred_names = {"main.py", "app.py", "run.py", "launcher.py"}
                preferred_python = [path for path in python_candidates if path.name.lower() in preferred_names]
                if preferred_python:
                    python_candidates = preferred_python
                if native_candidates or python_candidates:
                    choices = [("Linux ARM64", path) for path in native_candidates]
                    choices += [("Python", path) for path in python_candidates]
                    if len(choices) == 1:
                        chosen_kind, chosen_entry = choices[0]
                    else:
                        labels = "\n".join(
                            f"{n + 1}. {kind} — {path}" for n, (kind, path) in enumerate(choices))
                        selected = simpledialog.askinteger(
                            "Choisir l'application principale",
                            "Plusieurs programmes ont été détectés :\n\n" + labels
                            + "\n\nNuméro du programme à lancer :",
                            parent=self.root, minvalue=1, maxvalue=len(choices))
                        if selected is None:
                            raise RuntimeError("Installation annulée.")
                        chosen_kind, chosen_entry = choices[selected - 1]
                    # Le choix natif/Python est prioritaire sur la page web.
                    native_manifest_path = (app_root / "manifest.json") if app_root.parts else PurePosixPath("manifest.json")
                    native_manifest_item = next((item for item, path in safe_files
                                                 if not item.is_dir() and path == native_manifest_path), None)
                    native_manifest = {}
                    if native_manifest_item is not None:
                        with archive.open(native_manifest_item) as stream:
                            native_manifest = json.loads(stream.read(1024 * 1024).decode("utf-8"))
                        if not isinstance(native_manifest, dict):
                            raise ValueError("manifest.json doit contenir un objet JSON.")
                    self.install_declared_apt_dependencies(native_manifest.get("dependencies", []), quiet=quiet)
                    app_root_for_native = app_root
                    native_root = destination
                    for item, path in safe_files:
                        if item.is_dir():
                            continue
                        if app_root.parts and path.parts[:len(app_root.parts)] != app_root.parts:
                            continue
                        relative = PurePosixPath(*path.parts[len(app_root.parts):]) if app_root.parts else path
                        if str(relative) in ("", "."):
                            continue
                        target = native_root.joinpath(*relative.parts)
                        if not target.resolve().is_relative_to(native_root.resolve()):
                            raise ValueError("Chemin de fichier invalide.")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(item) as input_file, target.open("wb") as output_file:
                            shutil.copyfileobj(input_file, output_file)
                    entry_target = native_root.joinpath(*chosen_entry.parts)
                    if chosen_kind == "Linux ARM64":
                        entry_target.chmod(entry_target.stat().st_mode | 0o755)
                        launch_code = (
                            "#!/usr/bin/env python3\nfrom pathlib import Path\nimport subprocess\n"
                            "app = Path(__file__).resolve().parent\n"
                            f"subprocess.Popen([str(app / {str(chosen_entry)!r})], cwd=str(app), start_new_session=True)\n")
                        metadata_kind = "native"
                    else:
                        python = self.prepare_python_environment(native_root, quiet=quiet)
                        launch_code = (
                            "#!/usr/bin/env python3\nfrom pathlib import Path\nimport subprocess\n"
                            "app = Path(__file__).resolve().parent\n"
                            f"subprocess.Popen([{str(python)!r}, str(app / {str(chosen_entry)!r})], cwd=str(app), start_new_session=True)\n")
                    launcher = native_root / "lancer.py"
                    launcher.write_text(launch_code, encoding="utf-8")
                    launcher.chmod(0o755)
                    native_metadata = dict(github_info or {})
                    native_metadata.update({
                        "id": app_id, "name": name, "kind": metadata_kind,
                        "entrypoint": str(chosen_entry), "installed_at": int(time.time()),
                        "archive_sha256": hashlib.sha256(Path(source).read_bytes()).hexdigest(),
                        "installed_tree_sha256": directory_sha256(native_root),
                    })
                    if native_manifest.get("dependencies"):
                        native_metadata["dependencies"] = native_manifest["dependencies"]
                    (native_root / "application.json").write_text(
                        json.dumps(native_metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                    desktop_shortcut(name, native_root, app_id, icon="application-x-executable")
                    self.install_status.config(
                        text=f"Application {chosen_kind} installée : " + name, fg="#16833b")
                    if not quiet:
                        messagebox.showinfo(
                            "Raspberry Store",
                            f"{name} a été installée comme application {chosen_kind}.\n"
                            f"Point d'entrée : {chosen_entry}\n\n"
                            "La version native est privilégiée. Vérifie la provenance du ZIP avant de lancer le programme.")
                    self.refresh_icons()
                    record_operation(
                        name, "install", "success", "Archive native/Python installée.",
                        app_id=app_id, source="zip", exit_code=0,
                        duration_ms=int((time.monotonic() - operation_started) * 1000))
                    return app_id

                # Si plusieurs index.html existent, prendre celui situé le moins profondément.
                min_depth = min(len(path.parts) for path in index_candidates)
                best_candidates = [
                    path for path in index_candidates if len(path.parts) == min_depth
                ]
                if len(best_candidates) != 1:
                    raise ValueError(
                        "Plusieurs fichiers index.html sont possibles. "
                        "Prépare un ZIP ne contenant qu'une seule application web.")

                app_root = best_candidates[0].parent

                # Le manifeste facultatif doit se trouver à côté de index.html.
                manifest_path = (app_root / "manifest.json") if app_root.parts else PurePosixPath("manifest.json")
                manifest_entry = next(
                    (item for item, path in safe_files
                     if not item.is_dir() and path == manifest_path), None)
                if manifest_entry is not None:
                    try:
                        with archive.open(manifest_entry) as manifest_file:
                            raw_manifest = json.loads(manifest_file.read(1024 * 1024).decode("utf-8"))
                        if not isinstance(raw_manifest, dict):
                            raise ValueError("Le manifeste doit être un objet JSON.")
                        for field in ("name", "description", "category", "icon", "version", "update_manifest_url"):
                            value = raw_manifest.get(field)
                            if value is not None and not isinstance(value, str):
                                raise ValueError(
                                    f"Le champ « {field} » du manifeste doit être du texte.")
                            if isinstance(value, str) and len(value) > 300:
                                raise ValueError(
                                    f"Le champ « {field} » du manifeste est trop long.")
                        app_dependencies = raw_manifest.get("app_dependencies", [])
                        if (not isinstance(app_dependencies, list) or len(app_dependencies) > 30
                                or any(not isinstance(item, str) for item in app_dependencies)):
                            raise ValueError("app_dependencies doit être une liste de 30 identifiants ou noms maximum.")
                        normalized_app_dependencies = []
                        for dependency in app_dependencies:
                            dependency = dependency.strip()
                            if not dependency or len(dependency) > 100 or any(ord(ch) < 32 for ch in dependency):
                                raise ValueError("Identifiant ou nom d'application dépendante invalide.")
                            if dependency not in normalized_app_dependencies:
                                normalized_app_dependencies.append(dependency)
                        raw_manifest["app_dependencies"] = normalized_app_dependencies
                        dependencies = raw_manifest.get("dependencies", [])
                        if (not isinstance(dependencies, list) or len(dependencies) > 30
                                or any(not isinstance(package, str) for package in dependencies)):
                            raise ValueError(
                                "Le champ « dependencies » doit être une liste de 30 noms de paquets APT maximum.")
                        normalized_dependencies = []
                        for package in dependencies:
                            package = package.strip()
                            if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,127}", package):
                                raise ValueError(
                                    "Nom de dépendance APT invalide dans manifest.json : " + str(package))
                            if package not in normalized_dependencies:
                                normalized_dependencies.append(package)
                        raw_manifest["dependencies"] = normalized_dependencies
                        if raw_manifest.get("version"):
                            version_key(raw_manifest["version"])
                        if raw_manifest.get("update_manifest_url"):
                            update_url = raw_manifest["update_manifest_url"].strip()
                            parsed_update_url = urllib.parse.urlparse(update_url)
                            if parsed_update_url.scheme != "https" or not parsed_update_url.netloc:
                                raise ValueError("update_manifest_url doit être une URL HTTPS.")
                            raw_manifest["update_manifest_url"] = update_url
                        manifest_data = raw_manifest
                    except (UnicodeDecodeError, json.JSONDecodeError) as error:
                        raise ValueError("Le fichier manifest.json n'est pas un JSON UTF-8 valide.") from error

                destination.mkdir(parents=True)
                for item, path in safe_files:
                    if app_root.parts:
                        if path == app_root:
                            relative_path = PurePosixPath(".")
                        elif path.parts[:len(app_root.parts)] == app_root.parts:
                            relative_path = PurePosixPath(*path.parts[len(app_root.parts):])
                        else:
                            # Ignorer les fichiers placés à côté du dossier de l'application.
                            continue
                    else:
                        relative_path = path

                    if str(relative_path) in ("", "."):
                        continue
                    target = destination.joinpath(*relative_path.parts)
                    if not target.resolve().is_relative_to(destination.resolve()):
                        raise ValueError("Chemin de fichier invalide.")
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(item) as input_file, target.open("wb") as output_file:
                            shutil.copyfileobj(input_file, output_file)

            # Vérifier les dépendances entre applications déjà gérées par le Store.
            app_dependencies = manifest_data.get("app_dependencies", [])
            if app_dependencies:
                installed = {}
                for installed_folder in APPS.iterdir():
                    metadata_file = installed_folder / "application.json"
                    if not installed_folder.is_dir() or not metadata_file.is_file():
                        continue
                    try:
                        installed_metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
                        installed_id = str(installed_metadata.get("id") or installed_folder.name)
                        installed_name = str(installed_metadata.get("name") or installed_folder.name)
                        installed[installed_id] = installed_name
                        installed[installed_name.casefold()] = installed_id
                    except (OSError, json.JSONDecodeError):
                        continue
                missing = [dependency for dependency in app_dependencies
                           if dependency not in installed and dependency.casefold() not in installed]
                if missing:
                    raise RuntimeError(
                        "Applications requises manquantes : " + ", ".join(missing)
                        + ". Installe-les d'abord depuis Raspberry Store, puis relance l'installation.")

            # Validation, simulation anti-suppression et confirmation identiques
            # pour les ZIP web, Python et natifs.
            dependencies = manifest_data.get("dependencies", [])
            self.install_declared_apt_dependencies(dependencies, quiet=quiet)

            # Les valeurs du manifeste remplacent les valeurs saisies si elles sont valides.
            manifest_name = manifest_data.get("name", "").strip()
            if manifest_name:
                name = re.sub(r"[\r\n\t]", " ", manifest_name).strip()[:80]
            description = manifest_data.get("description", "").strip()
            category = manifest_data.get("category", "").strip()

            icon_value = manifest_data.get("icon", "").strip()
            if icon_value:
                icon_path = PurePosixPath(icon_value)
                if (icon_path.is_absolute() or ".." in icon_path.parts
                        or "\\" in icon_value):
                    raise ValueError("Le chemin de l'icône dans manifest.json est interdit.")
                icon_file = destination.joinpath(*icon_path.parts)
                if (icon_file.is_file()
                        and icon_file.resolve().is_relative_to(destination.resolve())
                        and icon_file.suffix.lower() in (".png", ".svg", ".xpm")):
                    manifest_icon = str(icon_file)
                else:
                    raise ValueError(
                        "L'icône indiquée dans manifest.json est introuvable "
                        "ou son format n'est pas pris en charge.")

            (destination / "lancer.py").write_text(launcher_code(), encoding="utf-8")
            metadata = dict(github_info or {})
            metadata["installed_tree_sha256"] = directory_sha256(destination)
            metadata["name"] = name
            metadata["id"] = app_id
            metadata["kind"] = "webapp"
            metadata["installed_at"] = int(time.time())
            metadata["archive_sha256"] = hashlib.sha256(Path(source).read_bytes()).hexdigest()
            if dependencies:
                metadata["dependencies"] = dependencies
            if app_dependencies:
                metadata["app_dependencies"] = app_dependencies
            metadata["entrypoint"] = str(best_candidates[0].relative_to(app_root)) if app_root.parts else str(best_candidates[0])
            if description:
                metadata["description"] = description
            if category:
                metadata["category"] = category
            if manifest_data.get("version"):
                metadata["version"] = manifest_data["version"]
            if manifest_data.get("update_manifest_url"):
                metadata["update_manifest_url"] = manifest_data["update_manifest_url"]
            if icon_value:
                metadata["icon"] = icon_value
            (destination / "application.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            if manifest_icon:
                selected_icon = manifest_icon
            elif quiet:
                selected_icon = "applications-internet"
            else:
                selected_icon = self.choose_application_icon(name, destination)
            desktop_shortcut(name, destination, app_id, icon=selected_icon)
            self.install_status.config(text="Application web installée : " + name,
                                       fg="#16833b")
            if not quiet:
                details = []
                if description:
                    details.append("Description : " + description)
                if category:
                    details.append("Catégorie : " + category)
                detail_text = ("\n" + "\n".join(details)) if details else ""
                messagebox.showinfo(
                    "Raspberry Store",
                    name + " a été installée !\n"
                    "Le fichier index.html a été trouvé automatiquement.\n"
                    "Les informations du manifest.json ont été appliquées."
                    + detail_text + "\n\nSon raccourci est sur le bureau.")
            self.refresh_icons()
            record_operation(
                name, "install", "success", "Archive web installée.",
                app_id=app_id, source="zip", exit_code=0,
                duration_ms=int((time.monotonic() - operation_started) * 1000))
            return app_id
        except Exception as error:
            record_operation(name, "install", "failed", str(error), app_id=app_id, source="zip", duration_ms=int((time.monotonic() - operation_started) * 1000), stderr=str(error))
            shutil.rmtree(destination, ignore_errors=True)
            raise

    def extract_tar_archive(self, source, name):
        app_id = uuid.uuid4().hex[:12]
        destination = APPS / app_id
        destination.mkdir(parents=True)
        try:
            with tarfile.open(source, "r:*") as archive:
                members = archive.getmembers()
                if len(members) > 10000:
                    raise ValueError("L'archive contient trop de fichiers.")
                if sum(member.size for member in members if member.isfile()) > 500 * 1024 * 1024:
                    raise ValueError("L'archive dépasse la limite de 500 Mo.")
                for member in members:
                    path = PurePosixPath(member.name)
                    if path.is_absolute() or ".." in path.parts:
                        raise ValueError("L'archive contient un chemin interdit.")
                    if not (member.isfile() or member.isdir()):
                        raise ValueError("L'archive contient un lien ou un type de fichier interdit.")
                    target = destination.joinpath(*path.parts)
                    if not target.resolve().is_relative_to(destination.resolve()):
                        raise ValueError("Chemin de fichier invalide.")
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        extracted = archive.extractfile(member)
                        if extracted is not None:
                            with extracted, target.open("wb") as output_file:
                                shutil.copyfileobj(extracted, output_file)
            self.install_status.config(text="Archive extraite : " + name, fg="#16833b")
            messagebox.showinfo(
                "Archive extraite",
                "Les fichiers ont été extraits dans :\n" + str(destination) +
                "\n\nL'archive n'a pas été exécutée automatiquement.")
            if shutil.which("xdg-open"):
                subprocess.Popen(["xdg-open", str(destination)])
        except Exception:
            shutil.rmtree(destination, ignore_errors=True)
            raise

    def store_incompatible_file(self, source, name):
        windows_or_other = source.suffix.lower() in (".exe", ".msi")
        app_id = uuid.uuid4().hex[:12]
        destination = BASE / "fichiers-non-compatibles"
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / source.name
        if target.exists():
            target = destination / (app_id + "-" + source.name)
        shutil.copy2(source, target)
        if windows_or_other:
            detail = (
                "Ce fichier Windows a été conservé dans :\n" + str(target) +
                "\n\nLes fichiers EXE et MSI ne s'exécutent pas directement sur Raspberry Pi OS. "
                "Raspberry Store ne les lancera pas.")
        elif source.suffix.lower() == ".rpm":
            detail = (
                "Ce paquet RPM a été conservé dans :\n" + str(target) +
                "\n\nRaspberry Pi OS utilise principalement les paquets DEB, pas RPM.")
        else:
            detail = (
                "Ce fichier DMG a été conservé dans :\n" + str(target) +
                "\n\nLe format DMG est destiné à macOS et n'est pas installable sur Raspberry Pi OS.")
        self.install_status.config(text="Fichier conservé : " + name, fg="#777777")
        messagebox.showinfo("Format non installable ici", detail)

    def recommended_category_for(self, app_name, kind):
        override = getattr(self, "community_category_overrides", {}).get(app_name.casefold())
        if override:
            return override
        name = app_name.casefold()
        if "mini ia locale" in name:
            return "IA & assistants"
        if "open roberta" in name or "pybricks" in name or "mindstorms ev3" in name or "ev3 blocs" in name:
            return "Robotique"
        if any(word in name for word in ("supertux", "0 a.d.", "wesnoth", "openttd", "hedgewars", "neverball", "2048", "minecraft", "luanti", "minetest")):
            return "Jeux"
        if any(word in name for word in ("google", "youtube", "gmail")):
            return "Google"
        if "notability" in name:
            return "Productivité"
        if any(word in name for word in ("molotov", "france.tv", "tf1+", "m6+", "arte.tv", "pluto tv")):
            return "TV & streaming"
        if any(word in name for word in ("telegram", "discord", "signal", "jitsi", "mastodon", "reddit")):
            return "Communication"
        if any(word in name for word in ("khan academy", "phet", "geogebra", "openclassrooms", "mdn", "code.org", "gcompris", "ktouch", "modding book")):
            return "Éducation"
        if any(word in name for word in ("blender", "pinta", "darktable", "krita", "obs studio", "kdenlive", "freecad", "sweet home")):
            return "Création & code"
        if any(word in name for word in ("rhythmbox", "calibre", "foliate", "brasero")):
            return "Multimédia"
        if any(word in name for word in ("marble", "speedtest", "cloudflare", "w3schools", "tinkercad", "arduino", "chromium", "thunderbird")):
            return "Internet & services"
        if "whatsapp" in name:
            return "Communication"
        if any(word in name for word in ("scratch", "godot", "turbowarp", "thonny", "geany", "ollama")):
            return "Création & code"
        if any(word in name for word in ("vlc", "kodi", "audacity", "shotwell", "photos")):
            return "Multimédia"
        if any(word in name for word in ("libreoffice", "nextcloud", "keepass", "filezilla", "remmina", "home assistant")):
            return "Productivité"
        if any(word in name for word in ("gimp", "inkscape", "kicad", "meld", "mousepad")):
            return "Création & code"
        if any(word in name for word in ("stellarium", "cheese", "shotwell", "vlc", "kodi", "audacity", "photos")):
            return "Multimédia"
        if any(word in name for word in ("transmission", "syncthing", "openstreetmap", "wikipedia")):
            return "Internet & services"
        if any(word in name for word in ("gparted", "synaptic", "htop", "calculatrice", "archives", "visionneur")):
            return "Outils système"
        if any(word in name for word in ("minecraft", "raspberry store", "pi-hole")):
            return "Internet & services"
        if any(word in name for word in ("calculator", "calendar", "clocks", "characters", "bitwarden", "trello", "notion", "todoist", "keepassxc", "xournal", "okular", "pdf arranger")):
            return "Productivité"
        if any(word in name for word in ("logs", "system monitor", "wireshark", "tigervnc", "vinagre", "tweaks", "disk utility", "bleachbit", "redshift", "conky", "gufw")):
            return "Outils système"
        if any(word in name for word in ("weather", "windy", "simple scan", "evince", "kde connect", "localsend")):
            return "Internet & services"
        if any(word in name for word in ("idle", "mu editor", "kturtle", "tuxmath", "tuxtype", "kalgebra", "kalzium", "kstars", "celestia", "step", "octave", "gnuplot", "jupyter", "phet", "desmos", "geogebra", "wolframalpha", "internet archive", "gutenberg", "hacker news", "linux journey", "raspberry pi projects", "nasa eyes", "w3schools", "mdn web", "khan academy", "coursera", "edx", "goldendict", "ktouch", "gcompris")):
            return "Éducation"
        if any(word in name for word in ("ri-li", "frozen bubble", "pingus", "lbreakout", "neverputt", "sudoku", "aisleriot", "mahjongg", "gnome mines", "minetest", "openttd", "supertux", "hedgewars", "neverball")):
            return "Jeux"
        if any(word in name for word in ("audacious", "quod libet", "mixxx", "lmms", "ardour", "qtractor", "musescore", "handbrake", "shotcut", "openshot", "pitivi", "flowblade", "screen recorder", "vokoscreen", "bandcamp", "soundcloud", "radio france", "ristretto", "gwenview")):
            return "Multimédia"
        if any(word in name for word in ("scribus", "dia", "librecad", "openscad", "meshlab", "sqlite", "bluefish", "kate", "kwrite", "gitg", "git cola", "kompare", "codepen", "stackblitz", "gitlab", "codeberg", "canva", "figma", "photopea", "pixlr", "kcolorchooser", "kolourpaint")):
            return "Création & code"
        if any(word in name for word in ("wokwi", "makecode", "micro:bit", "tinkercad circuits", "arduino project hub")):
            return "Robotique"
        if any(word in name for word in ("proton mail", "jitsi meet", "element web")):
            return "Communication"
        return "Productivité" if kind in ("apt", "flatpak") else "Internet & services"

    def build_recommended_tab(self):
        p = self.recommended_tab
        p.configure(bg="#f5f6f8")

        # En-tête inspiré des boutiques d'applications modernes.
        hero = tk.Frame(p, bg="#e52535", height=112)
        hero.pack(fill="x")
        hero.pack_propagate(False)
        tk.Label(hero, text="Découvre tes prochaines applications",
                 bg="#e52535", fg="white",
                 font=("Arial", 19, "bold")).pack(anchor="w", padx=22, pady=(17, 2))
        tk.Label(hero, text="Des outils sélectionnés pour ton Raspberry Pi",
                 bg="#e52535", fg="#ffe9eb",
                 font=("Arial", 10)).pack(anchor="w", padx=23)

        self.recommended_apps = [
            ("Raspberry Store", "Découvrir et installer des applications.", "web", "https://raspberry-store.vercel.app", "raspberry-pi"),
            ("Molotov", "Regarder des chaînes de télévision en direct, des programmes en replay et des contenus à la demande. Offre gratuite et options payantes selon les chaînes.", "webapp", "https://www.molotov.tv/", "molotov"),
            ("france.tv", "Regarder gratuitement les chaînes et programmes de France Télévisions en direct et en replay.", "webapp", "https://www.france.tv/", "france-tv"),
            ("TF1+", "Plateforme officielle du groupe TF1 : séries, films, divertissements et programmes en streaming. Catalogue et accès selon les conditions du service.", "webapp", "https://www.tf1.fr/", "tf1-plus"),
            ("M6+", "Regarder les programmes du groupe M6 en direct, en replay et à la demande. Certaines chaînes ou fonctions peuvent dépendre de l’offre.", "webapp", "https://www.m6plus.fr/", "m6-plus"),
            ("ARTE.tv", "Regarder gratuitement des documentaires, films, séries et émissions, en direct ou en replay.", "webapp", "https://www.arte.tv/fr/", "arte"),
            ("Pluto TV", "Service gratuit financé par la publicité : chaînes en direct et programmes à la demande. Le catalogue dépend du pays.", "webapp", "https://pluto.tv/fr/", "pluto-tv"),
            ("SuperTuxKart", "Jeu de course en 3D avec des circuits et des personnages amusants. Peut être exigeant sur Raspberry Pi 4 : baisse les détails graphiques si nécessaire.", "apt", "supertuxkart", "supertuxkart"),
            ("SuperTux", "Jeu de plateforme 2D avec Tux, adapté aux petites configurations.", "apt", "supertux", "supertux"),
            ("0 A.D.", "Jeu de stratégie en temps réel dans l’Antiquité, jouable en multijoueur en réseau. Jeu assez lourd : les performances dépendent des réglages et de la scène.", "apt", "0ad", "0ad"),
            ("The Battle for Wesnoth", "Jeu de stratégie au tour par tour dans un univers fantastique, avec des parties multijoueurs en ligne.", "apt", "wesnoth", "wesnoth"),
            ("OpenTTD", "Jeu de gestion et de transport : construis un réseau de trains, routes et avions. Multijoueur en ligne coopératif ou compétitif.", "apt", "openttd", "openttd"),
            ("Hedgewars", "Jeu de stratégie au tour par tour avec des hérissons dessinés en style cartoon.", "apt", "hedgewars", "hedgewars"),
            ("Neverball", "Jeu d’adresse en 3D où il faut guider une balle dans des parcours.", "apt", "neverball", "neverball"),
            ("2048", "Petit jeu de réflexion où l’on combine des tuiles pour atteindre le nombre 2048.", "apt", "2048-qt", "2048"),
            ("Luanti (anciennement Minetest)", "Jeu bac à sable en blocs dans un monde ouvert : construis avec tes amis, rejoins des serveurs multijoueurs ou crée ton propre monde. Le paquet minetest est utilisé pour rester compatible avec plusieurs versions de Raspberry Pi OS.", "apt", "minetest", "luanti"),
            ("Pi-hole", "Bloqueur de publicités et de traqueurs au niveau du réseau. Ouvre la documentation officielle : l'installation et les paramètres DNS doivent être préparés avec l'administrateur du réseau.", "web", "https://docs.pi-hole.net/", "pihole"),
            ("Inkscape", "Créer des illustrations et des dessins vectoriels.", "apt", "inkscape", "inkscape"),
            ("Kodi", "Centre multimédia pour organiser et lire tes médias.", "apt", "kodi", "kodi"),
            ("KiCad", "Concevoir des circuits électroniques et des circuits imprimés.", "apt", "kicad", "kicad"),
            ("Scratch Link pour Linux", "Installer un service Bluetooth LE pour connecter Scratch à certains appareils compatibles, notamment micro:bit.", "pyscrlink", "", "scratch"),
            ("Nextcloud Desktop", "Synchroniser tes fichiers avec un serveur Nextcloud.", "apt", "nextcloud-desktop", "nextcloud"),
            ("Home Assistant", "Accéder à l'interface de ton serveur domotique.", "local", "", "home-assistant"),
            ("TurboWarp Desktop", "Véritable éditeur de bureau pour créer des jeux et animations Scratch, installé depuis Flathub (ARM64 compatible).", "flatpak", "org.turbowarp.TurboWarp", "turbowarp"),
            ("Godot Engine", "Moteur de création de jeux 2D et 3D. Version ARM64 disponible via Flathub ; privilégie le rendu Compatibility sur Raspberry Pi 4.", "flatpak", "org.godotengine.Godot", "godot"),
            ("Ollama — IA locale légère", "Lance de petits modèles d’intelligence artificielle localement. Sur Raspberry Pi 4 avec 4 Go, les réponses peuvent être lentes et seuls de très petits modèles sont adaptés. Ouvre le guide officiel d’installation ARM64.", "web", "https://ollama.com/download/linux", "ollama"),
            ("YouTube", "Application Web Google dans une fenêtre dédiée, avec profil et connexion conservés.", "google_webapp", "https://www.youtube.com/", "youtube"),
            ("Gmail", "Application Web Google dans une fenêtre dédiée, avec profil et connexion conservés.", "google_webapp", "https://mail.google.com/", "gmail"),
            ("Google Drive", "Application Web Google dans une fenêtre dédiée, avec profil et connexion conservés.", "google_webapp", "https://drive.google.com/", "google-drive"),
            ("Google Docs", "Créer et modifier des documents Google dans une fenêtre dédiée.", "google_webapp", "https://docs.google.com/document/", "google-docs"),
            ("Google Sheets", "Créer et modifier des feuilles de calcul Google dans une fenêtre dédiée.", "google_webapp", "https://sheets.google.com/", "google-sheets"),
            ("Google Slides", "Créer des présentations Google dans une fenêtre dédiée.", "google_webapp", "https://slides.google.com/", "google-slides"),
            ("Google Calendar", "Gérer ton agenda Google dans une fenêtre dédiée.", "google_webapp", "https://calendar.google.com/", "google-calendar"),
            ("Google Meet", "Participer à des visioconférences dans une fenêtre dédiée.", "google_webapp", "https://meet.google.com/", "google-meet"),
            ("Google Keep", "Créer et retrouver tes notes Google Keep.", "google_webapp", "https://keep.google.com/", "google-keep"),
            ("Google Photos", "Consulter ta photothèque Google Photos.", "google_webapp", "https://photos.google.com/", "google-photos"),
            ("WhatsApp", "Application Web officielle WhatsApp dans une fenêtre dédiée. Connexion via QR code ; ce n’est pas un client Linux natif.", "webapp", "https://web.whatsapp.com/", "whatsapp"),
            ("Notability", "Application Web officielle pour créer et organiser des notes dans le navigateur. Certaines fonctions peuvent différer des applications iPad et mobiles.", "webapp", "https://notability.com/app", "notability"),
            ("Serveur Minecraft (Java)", "Télécharger le serveur officiel pour héberger une partie privée. Prévu pour Minecraft: Java Edition ; nécessite Java compatible et une configuration réseau adaptée.", "web", "https://www.minecraft.net/fr-fr/download/server", "minecraft"),
            ("VLC", "Lire des vidéos et de la musique.", "apt", "vlc", "vlc"),
            ("LibreOffice", "Créer des documents, tableaux et présentations.", "apt", "libreoffice", "libreoffice"),
            ("Thonny", "Programmer en Python.", "apt", "thonny", "thonny"),
            ("Audacity", "Enregistrer et modifier du son.", "apt", "audacity", "audacity"),
            ("FileZilla", "Transférer des fichiers.", "apt", "filezilla", "filezilla"),
            ("GIMP", "Retoucher et créer des images.", "apt", "gimp", "gimp"),
            ("GParted", "Gérer les partitions des disques.", "apt", "gparted", "gparted"),
            ("KeePassXC", "Gérer localement tes mots de passe.", "apt", "keepassxc", "keepassxc"),
            ("Remmina", "Se connecter à des ordinateurs à distance.", "apt", "remmina", "remmina"),
            ("htop", "Surveiller les ressources du Raspberry Pi.", "apt", "htop", "htop"),
            ("Geany", "Éditer du code avec un logiciel léger.", "apt", "geany", "geany"),
            ("Synaptic", "Gérer les paquets installés sur le système.", "apt", "synaptic", "synaptic"),
            ("Visionneur de documents", "Lire des PDF et documents avec Evince.", "apt", "evince", "evince"),
            ("Gestionnaire d'archives", "Créer et extraire des archives ZIP et TAR.", "apt", "file-roller", "file-roller"),
            ("Meld", "Comparer et fusionner des fichiers et dossiers.", "apt", "meld", "meld"),
            ("Mousepad", "Éditer rapidement des fichiers texte et du code.", "apt", "mousepad", "mousepad"),
            ("Calculatrice avancée", "Effectuer des calculs scientifiques avec Galculator.", "apt", "galculator", "galculator"),
            ("Shotwell", "Classer et parcourir une collection de photos.", "apt", "shotwell", "shotwell"),
            ("Transmission", "Télécharger et gérer des fichiers torrent depuis une interface simple. Utilise-le uniquement pour des contenus que tu as le droit de télécharger.", "apt", "transmission-gtk", "transmission"),
            ("Syncthing", "Synchroniser directement des dossiers entre tes propres appareils, sans service cloud central.", "apt", "syncthing", "syncthing"),
            ("Stellarium", "Explorer le ciel et observer une carte réaliste des étoiles et des planètes.", "apt", "stellarium", "stellarium"),
            ("Cheese", "Prendre des photos et enregistrer des vidéos avec une webcam compatible.", "apt", "cheese", "cheese"),
            ("Analyseur d’utilisation des disques", "Visualiser l’espace occupé par les dossiers et fichiers.", "apt", "baobab", "baobab"),
            ("Gestionnaire de disques", "Consulter les disques et périphériques de stockage connectés.", "apt", "gnome-disk-utility", "gnome-disks"),
            ("Cartes", "Consulter des cartes et rechercher des lieux avec OpenStreetMap.", "web", "https://www.openstreetmap.org/", "openstreetmap"),
            ("Wikipédia", "Consulter l’encyclopédie libre dans une fenêtre dédiée.", "google_webapp", "https://fr.wikipedia.org/", "wikipedia"),
            ("Chromium", "Navigateur web open source pour consulter les sites et applications en ligne.", "apt", "chromium", "chromium"),
            ("Thunderbird", "Gérer plusieurs comptes e-mail et calendriers dans une application de bureau.", "apt", "thunderbird", "thunderbird"),
            ("Telegram Web", "Envoyer des messages et partager des fichiers depuis le service officiel Telegram Web.", "webapp", "https://web.telegram.org/", "telegram"),
            ("Discord", "Rejoindre des communautés et discuter par texte ou voix depuis le site officiel.", "webapp", "https://discord.com/app", "discord"),
            ("Signal", "Consulter le service officiel Signal et ses informations de compatibilité.", "web", "https://signal.org/", "signal"),
            ("Jitsi Meet", "Organiser des visioconférences directement dans le navigateur, sans installer de client.", "webapp", "https://meet.jit.si/", "jitsi"),
            ("Mastodon", "Découvrir le réseau social décentralisé et choisir un serveur public.", "web", "https://joinmastodon.org/", "mastodon"),
            ("Reddit", "Explorer des communautés et discussions sur de nombreux sujets.", "webapp", "https://www.reddit.com/", "reddit"),
            ("Khan Academy", "Apprendre les mathématiques, les sciences et d'autres matières avec des cours gratuits.", "webapp", "https://fr.khanacademy.org/", "khan-academy"),
            ("PhET", "Manipuler des simulations interactives pour apprendre les sciences et les mathématiques.", "web", "https://phet.colorado.edu/fr/", "phet"),
            ("GeoGebra", "Explorer la géométrie, l'algèbre, les graphiques et les mathématiques interactives.", "webapp", "https://www.geogebra.org/", "geogebra"),
            ("OpenClassrooms", "Suivre des cours et parcours d'apprentissage en ligne.", "web", "https://openclassrooms.com/fr/", "openclassrooms"),
            ("MDN Web Docs", "Consulter la documentation de référence pour HTML, CSS et JavaScript.", "web", "https://developer.mozilla.org/fr/", "mdn"),
            ("Code.org", "Apprendre les bases de la programmation avec des activités guidées.", "web", "https://code.org/", "code-org"),
            ("Blender", "Créer des scènes 3D, animations et rendus. Logiciel exigeant : performances limitées possibles sur Pi 4.", "apt", "blender", "blender"),
            ("Pinta", "Dessiner et retoucher simplement des images avec des outils accessibles.", "apt", "pinta", "pinta"),
            ("Darktable", "Organiser et développer des photographies, notamment au format RAW.", "apt", "darktable", "darktable"),
            ("Krita", "Dessiner et peindre numériquement avec des outils de création.", "apt", "krita", "krita"),
            ("OBS Studio", "Enregistrer l'écran et produire des scènes vidéo. Encodage et performances limités sur Pi 4.", "apt", "obs-studio", "obs"),
            ("Rhythmbox", "Organiser et écouter une bibliothèque musicale locale.", "apt", "rhythmbox", "rhythmbox"),
            ("Calibre", "Classer et lire une bibliothèque de livres numériques.", "apt", "calibre", "calibre"),
            ("Foliate", "Lire des livres numériques EPUB dans une interface simple.", "apt", "foliate", "foliate"),
            ("Brasero", "Créer des projets de gravure lorsque le Raspberry Pi dispose d'un graveur compatible.", "apt", "brasero", "brasero"),
            ("Kdenlive", "Monter des vidéos avec une timeline multipiste. Le montage peut être lent sur Raspberry Pi 4.", "apt", "kdenlive", "kdenlive"),
            ("FreeCAD", "Concevoir des pièces et objets en 3D avec des outils de CAO.", "apt", "freecad", "freecad"),
            ("Sweet Home 3D", "Aménager des pièces et créer des plans d'intérieur en 2D et 3D.", "apt", "sweethome3d", "sweethome3d"),
            ("Marble", "Explorer un globe virtuel, des cartes et des informations géographiques.", "apt", "marble", "marble"),
            ("KTouch", "S'entraîner à la dactylographie et améliorer sa vitesse de frappe.", "apt", "ktouch", "ktouch"),
            ("GCompris", "Découvrir des activités éducatives variées pour apprendre en s'amusant.", "apt", "gcompris", "gcompris"),
            ("Minetest Modding Book", "Apprendre à créer des mods et contenus pour les mondes Luanti.", "web", "https://rubenwardy.com/minetest_modding_book/", "luanti-book"),
            ("Speedtest", "Mesurer la qualité de sa connexion Internet depuis le navigateur.", "webapp", "https://www.speedtest.net/", "speedtest"),
            ("Cloudflare Radar", "Consulter des informations publiques sur le trafic et les tendances d'Internet.", "web", "https://radar.cloudflare.com/", "cloudflare"),
            ("W3Schools", "Apprendre et tester des exemples de développement web.", "web", "https://www.w3schools.com/", "w3schools"),
            ("Tinkercad", "Créer des modèles 3D et découvrir la conception électronique dans le navigateur.", "webapp", "https://www.tinkercad.com/", "tinkercad"),
            ("Arduino", "Consulter l'environnement et les ressources officielles pour programmer des cartes Arduino.", "web", "https://www.arduino.cc/", "arduino"),
            ("Open Roberta Lab (LEGO EV3)", "Programmer ton robot LEGO MINDSTORMS EV3 avec des blocs visuels, tester des programmes dans le simulateur et afficher le code. La connexion au robot dépend du firmware et du mode USB/Wi-Fi utilisés.", "webapp", "https://lab.open-roberta.org/", "open-roberta"),
            ("Pybricks Code (LEGO EV3)", "Programmer le LEGO MINDSTORMS EV3 avec des blocs ou Python et communiquer en Bluetooth avec le firmware Pybricks 4.1 ou ultérieur. Sur Raspberry Pi OS, Chromium doit activer les fonctions Web expérimentales pour le Bluetooth.", "webapp", "https://code.pybricks.com/", "pybricks-ev3"),
            ("EV3 Blocs (LEGO Mindstorms)", "Programmer la brique LEGO EV3 avec des blocs visuels : moteurs, capteurs, écran et sons. Connexion USB ou Bluetooth, avec mode simulation. Le paquet est téléchargé automatiquement depuis GitHub.", "ev3_blocs", "", "ev3-blocs"),
            ("Mini IA locale", "Assistant IA fonctionnant directement sur le Raspberry Pi, sans envoyer les conversations à un service cloud. Installation longue et modèle léger : réponses parfois lentes.", "mini_ia", "", "mini-ia"),
            ("GNOME Calculator", "Application productivité : GNOME Calculator. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-calculator", "gnome-calculator"),
            ("GNOME Calendar", "Application productivité : GNOME Calendar. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-calendar", "gnome-calendar"),
            ("GNOME Clocks", "Application productivité : GNOME Clocks. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-clocks", "gnome-clocks"),
            ("GNOME Weather", "Application internet & services : GNOME Weather. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-weather", "gnome-weather"),
            ("GNOME Characters", "Application productivité : GNOME Characters. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-characters", "gnome-characters"),
            ("GNOME Logs", "Application outils système : GNOME Logs. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-logs", "gnome-logs"),
            ("GNOME System Monitor", "Application outils système : GNOME System Monitor. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-system-monitor", "gnome-system-monitor"),
            ("Simple Scan", "Application productivité : Simple Scan. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "simple-scan", "simple-scan"),
            ("Evince PDF Reader", "Application productivité : Evince PDF Reader. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "evince", "evince"),
            ("File Roller", "Application outils système : File Roller. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "file-roller", "file-roller"),
            ("GHex", "Application création & code : GHex. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "ghex", "ghex"),
            ("Geany Plugins", "Application création & code : Geany Plugins. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "geany-plugins", "geany-plugins"),
            ("Gitg", "Application création & code : Gitg. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gitg", "gitg"),
            ("Git Cola", "Application création & code : Git Cola. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "git-cola", "git-cola"),
            ("Kompare", "Application création & code : Kompare. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kompare", "kompare"),
            ("KWrite", "Application création & code : KWrite. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kwrite", "kwrite"),
            ("Bluefish", "Application création & code : Bluefish. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "bluefish", "bluefish"),
            ("IDLE Python", "Application éducation : IDLE Python. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "idle3", "idle3"),
            ("Mu Editor", "Application éducation : Mu Editor. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "mu-editor", "mu-editor"),
            ("KTurtle", "Application éducation : KTurtle. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kturtle", "kturtle"),
            ("TuxMath", "Application éducation : TuxMath. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "tuxmath", "tuxmath"),
            ("Tux Typing", "Application éducation : Tux Typing. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "tuxtype", "tuxtype"),
            ("KAlgebra", "Application éducation : KAlgebra. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kalgebra", "kalgebra"),
            ("Kalzium", "Application éducation : Kalzium. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kalzium", "kalzium"),
            ("KStars", "Application éducation : KStars. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kstars", "kstars"),
            ("Celestia", "Application éducation : Celestia. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "celestia", "celestia"),
            ("Step Physics", "Application éducation : Step Physics. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "step", "step"),
            ("Ri-li", "Application jeux : Ri-li. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "ri-li", "ri-li"),
            ("Frozen Bubble", "Application jeux : Frozen Bubble. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "frozen-bubble", "frozen-bubble"),
            ("Pingus", "Application jeux : Pingus. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "pingus", "pingus"),
            ("LBreakout2", "Application jeux : LBreakout2. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "lbreakout2", "lbreakout2"),
            ("Neverputt", "Application jeux : Neverputt. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "neverputt", "neverputt"),
            ("GNOME Sudoku", "Application jeux : GNOME Sudoku. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-sudoku", "gnome-sudoku"),
            ("Aisleriot Solitaire", "Application jeux : Aisleriot Solitaire. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "aisleriot", "aisleriot"),
            ("GNOME Mahjongg", "Application jeux : GNOME Mahjongg. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-mahjongg", "gnome-mahjongg"),
            ("GNOME Mines", "Application jeux : GNOME Mines. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-mines", "gnome-mines"),
            ("Audacious Player", "Application multimédia : Audacious Player. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "audacious", "audacious"),
            ("Quod Libet", "Application multimédia : Quod Libet. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "quodlibet", "quodlibet"),
            ("Mixxx DJ", "Application multimédia : Mixxx DJ. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "mixxx", "mixxx"),
            ("LMMS Studio", "Application multimédia : LMMS Studio. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "lmms", "lmms"),
            ("Ardour Audio", "Application multimédia : Ardour Audio. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "ardour", "ardour"),
            ("Qtractor", "Application multimédia : Qtractor. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "qtractor", "qtractor"),
            ("MuseScore", "Application multimédia : MuseScore. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "musescore3", "musescore3"),
            ("HandBrake", "Application multimédia : HandBrake. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "handbrake", "handbrake"),
            ("Shotcut", "Application multimédia : Shotcut. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "shotcut", "shotcut"),
            ("OpenShot", "Application multimédia : OpenShot. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "openshot-qt", "openshot-qt"),
            ("Pitivi", "Application multimédia : Pitivi. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "pitivi", "pitivi"),
            ("Flowblade", "Application multimédia : Flowblade. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "flowblade", "flowblade"),
            ("SimpleScreenRecorder", "Application multimédia : SimpleScreenRecorder. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "simplescreenrecorder", "simplescreenrecorder"),
            ("VokoscreenNG", "Application multimédia : VokoscreenNG. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "vokoscreen-ng", "vokoscreen-ng"),
            ("Scribus", "Application création & code : Scribus. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "scribus", "scribus"),
            ("Dia Diagram Editor", "Application création & code : Dia Diagram Editor. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "dia", "dia"),
            ("LibreCAD", "Application création & code : LibreCAD. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "librecad", "librecad"),
            ("OpenSCAD", "Application création & code : OpenSCAD. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "openscad", "openscad"),
            ("MeshLab", "Application création & code : MeshLab. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "meshlab", "meshlab"),
            ("GNU Octave", "Application éducation : GNU Octave. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "octave", "octave"),
            ("Gnuplot", "Application éducation : Gnuplot. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnuplot", "gnuplot"),
            ("R Project", "Application éducation : R Project. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "r-base", "r-base"),
            ("Jupyter Notebook", "Application éducation : Jupyter Notebook. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "jupyter-notebook", "jupyter-notebook"),
            ("SQLite Browser", "Application création & code : SQLite Browser. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "sqlitebrowser", "sqlitebrowser"),
            ("Wireshark", "Application outils système : Wireshark. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "wireshark", "wireshark"),
            ("qBittorrent", "Application internet & services : qBittorrent. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "qbittorrent", "qbittorrent"),
            ("Deluge", "Application internet & services : Deluge. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "deluge", "deluge"),
            ("TigerVNC Viewer", "Application outils système : TigerVNC Viewer. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "tigervnc-viewer", "tigervnc-viewer"),
            ("Vinagre Remote Desktop", "Application outils système : Vinagre Remote Desktop. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "vinagre", "vinagre"),
            ("GNOME Tweaks", "Application outils système : GNOME Tweaks. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-tweaks", "gnome-tweaks"),
            ("GNOME Disk Utility", "Application outils système : GNOME Disk Utility. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gnome-disk-utility", "gnome-disk-utility"),
            ("BleachBit", "Application outils système : BleachBit. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "bleachbit", "bleachbit"),
            ("Xournal++", "Application productivité : Xournal++. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "xournalpp", "xournalpp"),
            ("Okular", "Application productivité : Okular. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "okular", "okular"),
            ("KColorChooser", "Application création & code : KColorChooser. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kcolorchooser", "kcolorchooser"),
            ("K3b Disc Burner", "Application multimédia : K3b Disc Burner. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "k3b", "k3b"),
            ("KPhotoAlbum", "Application multimédia : KPhotoAlbum. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kphotoalbum", "kphotoalbum"),
            ("gImageReader", "Application productivité : gImageReader. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gimagereader", "gimagereader"),
            ("PDF Arranger", "Application productivité : PDF Arranger. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "pdfarranger", "pdfarranger"),
            ("GoldenDict", "Application éducation : GoldenDict. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "goldendict", "goldendict"),
            ("Redshift", "Application outils système : Redshift. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "redshift-gtk", "redshift-gtk"),
            ("Variety Wallpaper", "Application outils système : Variety Wallpaper. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "variety", "variety"),
            ("Conky", "Application outils système : Conky. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "conky-all", "conky-all"),
            ("Gufw Firewall", "Application outils système : Gufw Firewall. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gufw", "gufw"),
            ("KDE Connect", "Application internet & services : KDE Connect. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kdeconnect", "kdeconnect"),
            ("LocalSend", "Application internet & services : LocalSend. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "localsend", "localsend"),
            ("Ristretto Image Viewer", "Application multimédia : Ristretto Image Viewer. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "ristretto", "ristretto"),
            ("Gwenview Image Viewer", "Application multimédia : Gwenview Image Viewer. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gwenview", "gwenview"),
            ("KolourPaint", "Application création & code : KolourPaint. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "kolourpaint", "kolourpaint"),
            ("KTouch Typing Tutor", "Application éducation : KTouch Typing Tutor. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "ktouch", "ktouch"),
            ("GCompris Activities", "Application éducation : GCompris Activities. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "gcompris", "gcompris"),
            ("Minetest Game", "Application jeux : Minetest Game. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "minetest", "minetest"),
            ("OpenTTD Transport", "Application jeux : OpenTTD Transport. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "openttd", "openttd"),
            ("SuperTux Platformer", "Application jeux : SuperTux Platformer. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "supertux", "supertux"),
            ("Transmission Remote GUI", "Application internet & services : Transmission Remote GUI. Vérifier la disponibilité du paquet sur la version et l'architecture du Raspberry Pi avant installation.", "apt", "transmission-remote-gtk", "transmission-remote-gtk"),
            ("Bitwarden", "Accéder à Bitwarden depuis une fenêtre dédiée du navigateur Raspberry Store.", "webapp", "https://vault.bitwarden.com/", "bitwarden"),
            ("Proton Mail", "Accéder à Proton Mail depuis une fenêtre dédiée du navigateur Raspberry Store.", "webapp", "https://mail.proton.me/", "proton-mail"),
            ("Trello", "Accéder à Trello depuis une fenêtre dédiée du navigateur Raspberry Store.", "webapp", "https://trello.com/", "trello"),
            ("Notion", "Accéder à Notion depuis une fenêtre dédiée du navigateur Raspberry Store.", "webapp", "https://www.notion.so/", "notion"),
            ("Todoist", "Accéder à Todoist depuis une fenêtre dédiée du navigateur Raspberry Store.", "webapp", "https://todoist.com/", "todoist"),
            ("Canva", "Accéder à Canva depuis une fenêtre dédiée du navigateur Raspberry Store.", "webapp", "https://www.canva.com/", "canva"),
            ("AbiWord", "Application bureautique : AbiWord. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "abiword", "abiword"),
            ("Gnumeric", "Application bureautique : Gnumeric. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnumeric", "gnumeric"),
            ("Calligra Suite", "Application bureautique : Calligra Suite. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "calligra", "calligra"),
            ("ONLYOFFICE Desktop Editors", "Application bureautique : ONLYOFFICE Desktop Editors. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "onlyoffice-desktopeditors", "onlyoffice-desktopeditors"),
            ("Zathura PDF", "Application bureautique : Zathura PDF. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "zathura", "zathura"),
            ("qpdfview", "Application bureautique : qpdfview. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qpdfview", "qpdfview"),
            ("Xreader", "Application bureautique : Xreader. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "xreader", "xreader"),
            ("Atril Document Viewer", "Application bureautique : Atril Document Viewer. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "atril", "atril"),
            ("MuPDF", "Application bureautique : MuPDF. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mupdf", "mupdf"),
            ("Xpdf", "Application bureautique : Xpdf. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "xpdf", "xpdf"),
            ("Calcurse", "Application bureautique : Calcurse. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "calcurse", "calcurse"),
            ("Osmo Organizer", "Application bureautique : Osmo Organizer. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "osmo", "osmo"),
            ("Font Manager", "Application bureautique : Font Manager. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "font-manager", "font-manager"),
            ("RedNotebook", "Application bureautique : RedNotebook. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "rednotebook", "rednotebook"),
            ("Zim Desktop Wiki", "Application bureautique : Zim Desktop Wiki. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "zim", "zim"),
            ("jrnl Journal", "Application bureautique : jrnl Journal. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "jrnl", "jrnl"),
            ("Taskwarrior", "Application bureautique : Taskwarrior. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "taskwarrior", "taskwarrior"),
            ("Vit Task Manager", "Application bureautique : Vit Task Manager. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "vit", "vit"),
            ("GNOME To Do", "Application bureautique : GNOME To Do. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-todo", "gnome-todo"),
            ("Getting Things GNOME", "Application bureautique : Getting Things GNOME. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gtg", "gtg"),
            ("gLabels", "Application bureautique : gLabels. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "glabels", "glabels"),
            ("HomeBank", "Application bureautique : HomeBank. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "homebank", "homebank"),
            ("Grisbi", "Application bureautique : Grisbi. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "grisbi", "grisbi"),
            ("Skrooge", "Application bureautique : Skrooge. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "skrooge", "skrooge"),
            ("Ledger CLI", "Application bureautique : Ledger CLI. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ledger", "ledger"),
            ("hledger", "Application bureautique : hledger. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "hledger", "hledger"),
            ("Tomboy Notes", "Application bureautique : Tomboy Notes. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "tomboy-ng", "tomboy-ng"),
            ("CherryTree", "Application bureautique : CherryTree. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "cherrytree", "cherrytree"),
            ("Basket Notes", "Application bureautique : Basket Notes. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "basket", "basket"),
            ("Firefox ESR", "Application internet : Firefox ESR. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "firefox-esr", "firefox-esr"),
            ("GNOME Web", "Application internet : GNOME Web. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "epiphany-browser", "epiphany-browser"),
            ("Falkon", "Application internet : Falkon. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "falkon", "falkon"),
            ("Midori", "Application internet : Midori. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "midori", "midori"),
            ("qutebrowser", "Application internet : qutebrowser. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qutebrowser", "qutebrowser"),
            ("Lynx", "Application internet : Lynx. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lynx", "lynx"),
            ("w3m", "Application internet : w3m. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "w3m", "w3m"),
            ("Links2", "Application internet : Links2. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "links2", "links2"),
            ("HexChat", "Application internet : HexChat. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "hexchat", "hexchat"),
            ("Irssi", "Application internet : Irssi. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "irssi", "irssi"),
            ("WeeChat", "Application internet : WeeChat. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "weechat", "weechat"),
            ("Pidgin", "Application internet : Pidgin. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pidgin", "pidgin"),
            ("gFTP", "Application internet : gFTP. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gftp", "gftp"),
            ("aria2", "Application internet : aria2. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "aria2", "aria2"),
            ("Transmission Qt", "Application internet : Transmission Qt. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "transmission-qt", "transmission-qt"),
            ("Nicotine+", "Application internet : Nicotine+. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nicotine", "nicotine"),
            ("Linphone", "Application internet : Linphone. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "linphone", "linphone"),
            ("Mumble", "Application internet : Mumble. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mumble", "mumble"),
            ("Jami", "Application internet : Jami. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "jami", "jami"),
            ("baresip", "Application internet : baresip. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "baresip", "baresip"),
            ("Ekiga", "Application internet : Ekiga. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ekiga", "ekiga"),
            ("PuTTY", "Application internet : PuTTY. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "putty", "putty"),
            ("OpenSSH Client", "Application internet : OpenSSH Client. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "openssh-client", "openssh-client"),
            ("Mosh", "Application internet : Mosh. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mosh", "mosh"),
            ("HTTPie", "Application internet : HTTPie. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "httpie", "httpie"),
            ("YAD Dialogs", "Application internet : YAD Dialogs. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "yad", "yad"),
            ("Zenity", "Application internet : Zenity. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "zenity", "zenity"),
            ("GNOME Help", "Application internet : GNOME Help. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "yelp", "yelp"),
            ("Gajim XMPP", "Application internet : Gajim XMPP. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gajim", "gajim"),
            ("Psi Messenger", "Application internet : Psi Messenger. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "psi", "psi"),
            ("KGet Download Manager", "Application internet : KGet Download Manager. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kget", "kget"),
            ("uGet Download Manager", "Application internet : uGet Download Manager. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "uget", "uget"),
            ("GWget", "Application internet : GWget. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gwget", "gwget"),
            ("GSmartControl", "Application systeme : GSmartControl. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gsmartcontrol", "gsmartcontrol"),
            ("SMART Monitoring Tools", "Application systeme : SMART Monitoring Tools. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "smartmontools", "smartmontools"),
            ("NVMe CLI", "Application systeme : NVMe CLI. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nvme-cli", "nvme-cli"),
            ("Hardware Lister", "Application systeme : Hardware Lister. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lshw", "lshw"),
            ("inxi", "Application systeme : inxi. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "inxi", "inxi"),
            ("Neofetch", "Application systeme : Neofetch. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "neofetch", "neofetch"),
            ("Fastfetch", "Application systeme : Fastfetch. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "fastfetch", "fastfetch"),
            ("Glances", "Application systeme : Glances. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "glances", "glances"),
            ("Nmon", "Application systeme : Nmon. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nmon", "nmon"),
            ("IOTop", "Application systeme : IOTop. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "iotop", "iotop"),
            ("iftop", "Application systeme : iftop. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "iftop", "iftop"),
            ("NetHogs", "Application systeme : NetHogs. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nethogs", "nethogs"),
            ("btop", "Application systeme : btop. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "btop", "btop"),
            ("ncdu", "Application systeme : ncdu. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ncdu", "ncdu"),
            ("Timeshift", "Application systeme : Timeshift. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "timeshift", "timeshift"),
            ("Déjà Dup", "Application systeme : Déjà Dup. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "deja-dup", "deja-dup"),
            ("Rsync", "Application systeme : Rsync. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "rsync", "rsync"),
            ("Grsync", "Application systeme : Grsync. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "grsync", "grsync"),
            ("Restic", "Application systeme : Restic. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "restic", "restic"),
            ("BorgBackup", "Application systeme : BorgBackup. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "borgbackup", "borgbackup"),
            ("Rclone", "Application systeme : Rclone. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "rclone", "rclone"),
            ("CUPS Printer Tools", "Application systeme : CUPS Printer Tools. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "cups", "cups"),
            ("Printer Settings", "Application systeme : Printer Settings. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "system-config-printer", "system-config-printer"),
            ("Blueman", "Application systeme : Blueman. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "blueman", "blueman"),
            ("Network Manager Applet", "Application systeme : Network Manager Applet. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "network-manager-gnome", "network-manager-gnome"),
            ("OpenVPN", "Application systeme : OpenVPN. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "openvpn", "openvpn"),
            ("WireGuard Tools", "Application systeme : WireGuard Tools. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "wireguard-tools", "wireguard-tools"),
            ("Uncomplicated Firewall", "Application systeme : Uncomplicated Firewall. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ufw", "ufw"),
            ("Fail2ban", "Application systeme : Fail2ban. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "fail2ban", "fail2ban"),
            ("PowerTOP", "Application systeme : PowerTOP. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "powertop", "powertop"),
            ("TLP Power Manager", "Application systeme : TLP Power Manager. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "tlp", "tlp"),
            ("CPU Frequency Tools", "Application systeme : CPU Frequency Tools. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "cpufrequtils", "cpufrequtils"),
            ("LM Sensors", "Application systeme : LM Sensors. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lm-sensors", "lm-sensors"),
            ("Psensor", "Application systeme : Psensor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "psensor", "psensor"),
            ("QDirStat", "Application systeme : QDirStat. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qdirstat", "qdirstat"),
            ("Filelight", "Application systeme : Filelight. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "filelight", "filelight"),
            ("Fdupes", "Application systeme : Fdupes. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "fdupes", "fdupes"),
            ("rmlint", "Application systeme : rmlint. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "rmlint", "rmlint"),
            ("Firejail", "Application systeme : Firejail. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "firejail", "firejail"),
            ("AppArmor Tools", "Application systeme : AppArmor Tools. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "apparmor-utils", "apparmor-utils"),
            ("ClamAV Antivirus", "Application systeme : ClamAV Antivirus. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "clamav", "clamav"),
            ("Chkrootkit", "Application systeme : Chkrootkit. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "chkrootkit", "chkrootkit"),
            ("Lynis Security Audit", "Application systeme : Lynis Security Audit. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lynis", "lynis"),
            ("Build Essentials", "Application developpement : Build Essentials. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "build-essential", "build-essential"),
            ("CMake", "Application developpement : CMake. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "cmake", "cmake"),
            ("Ninja", "Application developpement : Ninja. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ninja-build", "ninja-build"),
            ("Meson", "Application developpement : Meson. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "meson", "meson"),
            ("Autoconf", "Application developpement : Autoconf. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "autoconf", "autoconf"),
            ("Automake", "Application developpement : Automake. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "automake", "automake"),
            ("pkg-config", "Application developpement : pkg-config. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pkg-config", "pkg-config"),
            ("GNU Debugger", "Application developpement : GNU Debugger. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gdb", "gdb"),
            ("Valgrind", "Application developpement : Valgrind. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "valgrind", "valgrind"),
            ("strace", "Application developpement : strace. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "strace", "strace"),
            ("ltrace", "Application developpement : ltrace. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ltrace", "ltrace"),
            ("Gitk", "Application developpement : Gitk. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gitk", "gitk"),
            ("Git SVN", "Application developpement : Git SVN. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "git-svn", "git-svn"),
            ("Tig Git Client", "Application developpement : Tig Git Client. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "tig", "tig"),
            ("Lazygit", "Application developpement : Lazygit. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lazygit", "lazygit"),
            ("KDiff3", "Application developpement : KDiff3. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kdiff3", "kdiff3"),
            ("Diffuse", "Application developpement : Diffuse. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "diffuse", "diffuse"),
            ("Vim", "Application developpement : Vim. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "vim", "vim"),
            ("Neovim", "Application developpement : Neovim. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "neovim", "neovim"),
            ("GNU Emacs", "Application developpement : GNU Emacs. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "emacs", "emacs"),
            ("Micro Editor", "Application developpement : Micro Editor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "micro", "micro"),
            ("GNU Nano", "Application developpement : GNU Nano. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nano", "nano"),
            ("SciTE", "Application developpement : SciTE. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "scite", "scite"),
            ("Pluma Editor", "Application developpement : Pluma Editor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pluma", "pluma"),
            ("Mousepad Editor", "Application developpement : Mousepad Editor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mousepad", "mousepad"),
            ("Leafpad", "Application developpement : Leafpad. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "leafpad", "leafpad"),
            ("Qt Creator", "Application developpement : Qt Creator. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qtcreator", "qtcreator"),
            ("Code::Blocks", "Application developpement : Code::Blocks. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "codeblocks", "codeblocks"),
            ("Gambas IDE", "Application developpement : Gambas IDE. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gambas3-ide", "gambas3-ide"),
            ("Lazarus IDE", "Application developpement : Lazarus IDE. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lazarus", "lazarus"),
            ("Free Pascal", "Application developpement : Free Pascal. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "freepascal", "freepascal"),
            ("Go Compiler", "Application developpement : Go Compiler. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "golang-go", "golang-go"),
            ("Rust Compiler", "Application developpement : Rust Compiler. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "rustc", "rustc"),
            ("Cargo", "Application developpement : Cargo. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "cargo", "cargo"),
            ("Node.js", "Application developpement : Node.js. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nodejs", "nodejs"),
            ("npm", "Application developpement : npm. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "npm", "npm"),
            ("Ruby", "Application developpement : Ruby. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ruby", "ruby"),
            ("PHP CLI", "Application developpement : PHP CLI. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "php-cli", "php-cli"),
            ("OpenJDK Development Kit", "Application developpement : OpenJDK Development Kit. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "default-jdk", "default-jdk"),
            ("Apache Maven", "Application developpement : Apache Maven. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "maven", "maven"),
            ("Gradle", "Application developpement : Gradle. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gradle", "gradle"),
            ("SQLite CLI", "Application developpement : SQLite CLI. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "sqlite3", "sqlite3"),
            ("MySQL Workbench", "Application developpement : MySQL Workbench. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mysql-workbench", "mysql-workbench"),
            ("pgAdmin 4", "Application developpement : pgAdmin 4. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pgadmin4", "pgadmin4"),
            ("DBeaver Community", "Application developpement : DBeaver Community. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "dbeaver", "dbeaver"),
            ("Redis Tools", "Application developpement : Redis Tools. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "redis-tools", "redis-tools"),
            ("MQTT Clients", "Application developpement : MQTT Clients. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mosquitto-clients", "mosquitto-clients"),
            ("Nmap Network Scanner", "Application developpement : Nmap Network Scanner. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nmap", "nmap"),
            ("Wireshark Qt", "Application developpement : Wireshark Qt. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "wireshark-qt", "wireshark-qt"),
            ("jq JSON Processor", "Application developpement : jq JSON Processor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "jq", "jq"),
            ("yq YAML Processor", "Application developpement : yq YAML Processor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "yq", "yq"),
            ("ShellCheck", "Application developpement : ShellCheck. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "shellcheck", "shellcheck"),
            ("shfmt", "Application developpement : shfmt. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "shfmt", "shfmt"),
            ("Python Virtual Environments", "Application developpement : Python Virtual Environments. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "python3-venv", "python3-venv"),
            ("Python pip", "Application developpement : Python pip. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "python3-pip", "python3-pip"),
            ("IPython", "Application developpement : IPython. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ipython3", "ipython3"),
            ("PyPy", "Application developpement : PyPy. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pypy3", "pypy3"),
            ("Lua", "Application developpement : Lua. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lua5.4", "lua5.4"),
            ("Perl", "Application developpement : Perl. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "perl", "perl"),
            ("Tcl", "Application developpement : Tcl. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "tcl", "tcl"),
            ("Racket", "Application developpement : Racket. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "racket", "racket"),
            ("Haskell GHC", "Application developpement : Haskell GHC. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ghc", "ghc"),
            ("OCaml", "Application developpement : OCaml. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ocaml", "ocaml"),
            ("Erlang", "Application developpement : Erlang. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "erlang", "erlang"),
            ("Elixir", "Application developpement : Elixir. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "elixir", "elixir"),
            ("Mono Development", "Application developpement : Mono Development. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mono-complete", "mono-complete"),
            ("MyPaint", "Application creation : MyPaint. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mypaint", "mypaint"),
            ("gThumb", "Application creation : gThumb. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gthumb", "gthumb"),
            ("nomacs Image Lounge", "Application creation : nomacs Image Lounge. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "nomacs", "nomacs"),
            ("ImageMagick", "Application creation : ImageMagick. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "imagemagick", "imagemagick"),
            ("GraphicsMagick", "Application creation : GraphicsMagick. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "graphicsmagick", "graphicsmagick"),
            ("FontForge", "Application creation : FontForge. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "fontforge", "fontforge"),
            ("Hugin Panorama", "Application creation : Hugin Panorama. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "hugin", "hugin"),
            ("Enblend Panorama", "Application creation : Enblend Panorama. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "enblend", "enblend"),
            ("Potrace", "Application creation : Potrace. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "potrace", "potrace"),
            ("QR Code Tools", "Application creation : QR Code Tools. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qrencode", "qrencode"),
            ("Scribus Publishing", "Application creation : Scribus Publishing. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "scribus", "scribus"),
            ("diagrams.net Desktop", "Application creation : diagrams.net Desktop. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "drawio", "drawio"),
            ("RawTherapee", "Application creation : RawTherapee. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "rawtherapee", "rawtherapee"),
            ("UFRaw", "Application creation : UFRaw. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ufraw", "ufraw"),
            ("QCAD Community", "Application creation : QCAD Community. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qcad", "qcad"),
            ("KiCad EDA", "Application creation : KiCad EDA. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kicad", "kicad"),
            ("Fritzing", "Application creation : Fritzing. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "fritzing", "fritzing"),
            ("Pencil2D Animation", "Application creation : Pencil2D Animation. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pencil2d", "pencil2d"),
            ("Synfig Studio", "Application creation : Synfig Studio. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "synfigstudio", "synfigstudio"),
            ("OpenToonz", "Application creation : OpenToonz. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "opentoonz", "opentoonz"),
            ("TupiTube", "Application creation : TupiTube. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "tupi", "tupi"),
            ("Stopmotion Animation", "Application creation : Stopmotion Animation. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "stopmotion", "stopmotion"),
            ("MakeHuman", "Application creation : MakeHuman. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "makehuman", "makehuman"),
            ("Wings 3D", "Application creation : Wings 3D. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "wings3d", "wings3d"),
            ("Goxel Voxel Editor", "Application creation : Goxel Voxel Editor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "goxel", "goxel"),
            ("Inkscape Vector Graphics", "Application creation : Inkscape Vector Graphics. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "inkscape", "inkscape"),
            ("GIMP Image Editor", "Application creation : GIMP Image Editor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gimp", "gimp"),
            ("Krita Digital Painting", "Application creation : Krita Digital Painting. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "krita", "krita"),
            ("mpv Media Player", "Application multimedia : mpv Media Player. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mpv", "mpv"),
            ("MPlayer", "Application multimedia : MPlayer. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "mplayer", "mplayer"),
            ("SMPlayer", "Application multimedia : SMPlayer. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "smplayer", "smplayer"),
            ("Parole Media Player", "Application multimedia : Parole Media Player. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "parole", "parole"),
            ("Celluloid", "Application multimedia : Celluloid. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "celluloid", "celluloid"),
            ("Videos Player", "Application multimedia : Videos Player. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "totem", "totem"),
            ("DeaDBeeF", "Application multimedia : DeaDBeeF. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "deadbeef", "deadbeef"),
            ("QMMP", "Application multimedia : QMMP. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qmmp", "qmmp"),
            ("Clementine Music Player", "Application multimedia : Clementine Music Player. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "clementine", "clementine"),
            ("Strawberry Music Player", "Application multimedia : Strawberry Music Player. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "strawberry", "strawberry"),
            ("Exaile", "Application multimedia : Exaile. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "exaile", "exaile"),
            ("Sonic Visualiser", "Application multimedia : Sonic Visualiser. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "sonic-visualiser", "sonic-visualiser"),
            ("FFmpeg", "Application multimedia : FFmpeg. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ffmpeg", "ffmpeg"),
            ("Avidemux", "Application multimedia : Avidemux. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "avidemux", "avidemux"),
            ("Kazam Screen Recorder", "Application multimedia : Kazam Screen Recorder. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kazam", "kazam"),
            ("GUVCView", "Application multimedia : GUVCView. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "guvcview", "guvcview"),
            ("Webcamoid", "Application multimedia : Webcamoid. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "webcamoid", "webcamoid"),
            ("SoundConverter", "Application multimedia : SoundConverter. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "soundconverter", "soundconverter"),
            ("EasyTag", "Application multimedia : EasyTag. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "easytag", "easytag"),
            ("Kid3 Audio Tagger", "Application multimedia : Kid3 Audio Tagger. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kid3", "kid3"),
            ("MusicBrainz Picard", "Application multimedia : MusicBrainz Picard. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "picard", "picard"),
            ("abcde CD Ripper", "Application multimedia : abcde CD Ripper. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "abcde", "abcde"),
            ("Hydrogen Drum Machine", "Application multimedia : Hydrogen Drum Machine. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "hydrogen", "hydrogen"),
            ("Rakarrack", "Application multimedia : Rakarrack. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "rakarrack", "rakarrack"),
            ("ZynAddSubFX", "Application multimedia : ZynAddSubFX. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "zynaddsubfx", "zynaddsubfx"),
            ("FluidSynth", "Application multimedia : FluidSynth. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "fluidsynth", "fluidsynth"),
            ("Qsynth", "Application multimedia : Qsynth. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qsynth", "qsynth"),
            ("Patchage", "Application multimedia : Patchage. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "patchage", "patchage"),
            ("Carla Plugin Host", "Application multimedia : Carla Plugin Host. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "carla", "carla"),
            ("JACK Audio Server", "Application multimedia : JACK Audio Server. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "jackd2", "jackd2"),
            ("QjackCtl", "Application multimedia : QjackCtl. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qjackctl", "qjackctl"),
            ("Frescobaldi LilyPond", "Application multimedia : Frescobaldi LilyPond. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "frescobaldi", "frescobaldi"),
            ("LilyPond", "Application multimedia : LilyPond. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lilypond", "lilypond"),
            ("Whipper CD Ripper", "Application multimedia : Whipper CD Ripper. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "whipper", "whipper"),
            ("Sound Juicer", "Application multimedia : Sound Juicer. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "sound-juicer", "sound-juicer"),
            ("Kalzium Chemistry", "Application education : Kalzium Chemistry. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kalzium", "kalzium"),
            ("Step Physics Simulator", "Application education : Step Physics Simulator. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "step", "step"),
            ("GNOME Chess", "Application education : GNOME Chess. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-chess", "gnome-chess"),
            ("GNU Chess", "Application education : GNU Chess. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnuchess", "gnuchess"),
            ("XBoard Chess", "Application education : XBoard Chess. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "xboard", "xboard"),
            ("PyChess", "Application education : PyChess. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pychess", "pychess"),
            ("Scid Chess Database", "Application education : Scid Chess Database. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "scid", "scid"),
            ("KBruch Math", "Application education : KBruch Math. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kbruch", "kbruch"),
            ("KGeography", "Application education : KGeography. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kgeography", "kgeography"),
            ("KLettres", "Application education : KLettres. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "klettres", "klettres"),
            ("Kanagram", "Application education : Kanagram. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kanagram", "kanagram"),
            ("KHangMan", "Application education : KHangMan. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "khangman", "khangman"),
            ("KWordQuiz", "Application education : KWordQuiz. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kwordquiz", "kwordquiz"),
            ("Parley Vocabulary", "Application education : Parley Vocabulary. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "parley", "parley"),
            ("Artikulate Language Trainer", "Application education : Artikulate Language Trainer. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "artikulate", "artikulate"),
            ("Anki Flashcards", "Application education : Anki Flashcards. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "anki", "anki"),
            ("GPeriodic", "Application education : GPeriodic. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gperiodic", "gperiodic"),
            ("Chemtool", "Application education : Chemtool. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "chemtool", "chemtool"),
            ("Avogadro Chemistry", "Application education : Avogadro Chemistry. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "avogadro", "avogadro"),
            ("Gabedit Molecular Editor", "Application education : Gabedit Molecular Editor. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gabedit", "gabedit"),
            ("LabPlot", "Application education : LabPlot. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "labplot", "labplot"),
            ("Veusz Scientific Plotting", "Application education : Veusz Scientific Plotting. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "veusz", "veusz"),
            ("Grace Plotting", "Application education : Grace Plotting. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "grace", "grace"),
            ("Xoscope", "Application education : Xoscope. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "xoscope", "xoscope"),
            ("Maxima Computer Algebra", "Application education : Maxima Computer Algebra. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "maxima", "maxima"),
            ("wxMaxima", "Application education : wxMaxima. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "wxmaxima", "wxmaxima"),
            ("PARI/GP", "Application education : PARI/GP. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "pari-gp", "pari-gp"),
            ("Qalculate!", "Application education : Qalculate!. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "qalculate-gtk", "qalculate-gtk"),
            ("SpeedCrunch", "Application education : SpeedCrunch. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "speedcrunch", "speedcrunch"),
            ("Galculator", "Application education : Galculator. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "galculator", "galculator"),
            ("GNOME Klotski", "Application jeux : GNOME Klotski. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-klotski", "gnome-klotski"),
            ("GNOME Nibbles", "Application jeux : GNOME Nibbles. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-nibbles", "gnome-nibbles"),
            ("GNOME Robots", "Application jeux : GNOME Robots. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-robots", "gnome-robots"),
            ("GNOME Taquin", "Application jeux : GNOME Taquin. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-taquin", "gnome-taquin"),
            ("GNOME Tetravex", "Application jeux : GNOME Tetravex. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-tetravex", "gnome-tetravex"),
            ("Four-in-a-row", "Application jeux : Four-in-a-row. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "gnome-four-in-a-row", "gnome-four-in-a-row"),
            ("KPatience", "Application jeux : KPatience. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kpat", "kpat"),
            ("KSudoku", "Application jeux : KSudoku. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ksudoku", "ksudoku"),
            ("KMines", "Application jeux : KMines. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kmines", "kmines"),
            ("KMahjongg", "Application jeux : KMahjongg. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kmahjongg", "kmahjongg"),
            ("KBreakout", "Application jeux : KBreakout. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kbreakout", "kbreakout"),
            ("KBlocks", "Application jeux : KBlocks. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kblocks", "kblocks"),
            ("KBounce", "Application jeux : KBounce. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kbounce", "kbounce"),
            ("Kolf", "Application jeux : Kolf. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kolf", "kolf"),
            ("Snake Duel", "Application jeux : Snake Duel. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ksnakeduel", "ksnakeduel"),
            ("Lieutenant Skat", "Application jeux : Lieutenant Skat. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "lskat", "lskat"),
            ("Bomber", "Application jeux : Bomber. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "bomber", "bomber"),
            ("Bovo", "Application jeux : Bovo. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "bovo", "bovo"),
            ("Granatier", "Application jeux : Granatier. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "granatier", "granatier"),
            ("Kapman", "Application jeux : Kapman. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kapman", "kapman"),
            ("KAtomic", "Application jeux : KAtomic. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "katomic", "katomic"),
            ("KBlackbox", "Application jeux : KBlackbox. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kblackbox", "kblackbox"),
            ("KNetWalk", "Application jeux : KNetWalk. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "knetwalk", "knetwalk"),
            ("Kollision", "Application jeux : Kollision. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kollision", "kollision"),
            ("KSquares", "Application jeux : KSquares. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "ksquares", "ksquares"),
            ("Kubrick", "Application jeux : Kubrick. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kubrick", "kubrick"),
            ("Kigo Go", "Application jeux : Kigo Go. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kigo", "kigo"),
            ("Kajongg Mahjong", "Application jeux : Kajongg Mahjong. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kajongg", "kajongg"),
            ("KShisen", "Application jeux : KShisen. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kshisen", "kshisen"),
            ("KFourInLine", "Application jeux : KFourInLine. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kfourinline", "kfourinline"),
            ("KDiamond", "Application jeux : KDiamond. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kdiamond", "kdiamond"),
            ("KSpaceDuel", "Application jeux : KSpaceDuel. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kspaceduel", "kspaceduel"),
            ("KAsteroids", "Application jeux : KAsteroids. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "kasteroids", "kasteroids"),
            ("Extreme Tux Racer", "Application jeux : Extreme Tux Racer. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "extremetuxracer", "extremetuxracer"),
            ("Chromium B.S.U.", "Application jeux : Chromium B.S.U.. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "chromium-bsu", "chromium-bsu"),
            ("FooBillard Plus", "Application jeux : FooBillard Plus. Installation par APT ; disponibilité à vérifier selon Raspberry Pi OS et l’architecture ARM.", "apt", "foobillardplus", "foobillardplus"),
        ]
        self.load_community_catalog()

        toolbar = tk.Frame(p, bg="#f5f6f8")
        toolbar.pack(fill="x", padx=16, pady=(12, 8))
        tk.Label(toolbar, text="Rechercher une application",
                 bg="#f5f6f8", fg="#333333",
                 font=("Arial", 10, "bold")).pack(anchor="w")
        self.recommended_search = tk.StringVar()
        search_entry = ttk.Entry(toolbar, textvariable=self.recommended_search)
        search_entry.pack(fill="x", pady=(5, 9), ipady=5)
        self.recommended_search.trace_add("write", self.filter_recommended_apps)

        filter_row = tk.Frame(toolbar, bg="#f5f6f8")
        filter_row.pack(fill="x")
        tk.Label(filter_row, text="Catégorie", bg="#f5f6f8",
                 fg="#555555", font=("Arial", 9)).pack(side="left", padx=(0, 8))
        self.recommended_category = tk.StringVar(value="Toutes")
        category_picker = ttk.Combobox(
            filter_row, textvariable=self.recommended_category, state="readonly",
            values=("Toutes", "TV & streaming", "Jeux", "Communication", "Éducation", "IA & assistants", "Robotique", "Google", "Création & code", "Multimédia",
                    "Productivité", "Outils système", "Internet & services"),
            width=22)
        category_picker.pack(side="left")
        category_picker.bind("<<ComboboxSelected>>", self.filter_recommended_apps)
        self.recommended_count = tk.Label(
            filter_row, text="", bg="#f5f6f8", fg="#777777",
            font=("Arial", 9))
        self.recommended_count.pack(side="right")

        batch_row = tk.Frame(toolbar, bg="#f5f6f8")
        batch_row.pack(fill="x", pady=(8, 0))
        tk.Button(batch_row, text="Installer plusieurs applications",
                  command=self.open_install_queue, bg="#e52535", fg="white",
                  activebackground="#c91d2b", relief="flat",
                  font=("Arial", 9, "bold"), padx=12, pady=7).pack(side="left", padx=(0, 6))
        tk.Button(batch_row, text="Journal des opérations",
                  command=self.show_operation_log, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left")
        tk.Button(batch_row, text="Importer catalogue",
                  command=self.import_community_catalog, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        tk.Button(batch_row, text="Créer une fiche",
                  command=self.create_community_app, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        tk.Button(batch_row, text="Modifier catégories",
                  command=self.edit_community_metadata, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        tk.Button(batch_row, text="Vérifier catalogue",
                  command=self.validate_local_community_catalog, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        tk.Button(batch_row, text="Importer catalogue signé",
                  command=self.import_signed_community_catalog, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        tk.Button(batch_row, text="Synchroniser catalogue distant",
                  command=self.sync_remote_community_catalog, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        tk.Button(batch_row, text="Exporter modèle",
                  command=self.export_community_template, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        tk.Button(batch_row, text="Conseils pour mon Pi",
                  command=self.show_device_recommendations, font=("Arial", 9),
                  padx=10, pady=7).pack(side="left", padx=(6, 0))
        self.load_more_button = tk.Button(
            batch_row, text="Charger la suite",
            command=self.load_more_recommended_cards,
            font=("Arial", 9), padx=10, pady=7)
        self.load_more_button.pack(side="right")
        self.load_logos_button = tk.Button(
            batch_row, text="Charger les logos",
            command=self.load_visible_recommended_logos,
            font=("Arial", 9), padx=10, pady=7)
        self.load_logos_button.pack(side="right", padx=(0, 6))

        container = tk.Frame(p, bg="#f5f6f8")
        container.pack(fill="both", expand=True, padx=10, pady=(0, 5))
        canvas = tk.Canvas(container, bg="#f5f6f8", highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        self.recommended_cards = tk.Frame(canvas, bg="#f5f6f8")
        self.recommended_cards.bind(
            "<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas_window = canvas.create_window((0, 0), window=self.recommended_cards, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_window, width=event.width))
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.recommended_images = []
        self.recommended_card_entries = []
        self.recommended_card_widgets = []
        self._recommended_build_index = 0
        self._recommended_logo_queue = queue.Queue()
        self._recommended_logo_worker_running = False
        self.recommended_count.config(text=f"Préparation de {len(self.recommended_apps)} applications…")
        # Construire les cartes par petits lots laisse Tkinter afficher la fenêtre immédiatement.
        self.root.after(40, self.build_recommended_cards_batch)

        tk.Label(
            p, text="Les logiciels installés sont ajoutés au bureau de cet utilisateur. "
                    "Home Assistant doit déjà fonctionner sur ton réseau.",
            bg="#f5f6f8", fg="#777777", font=("Arial", 8),
            wraplength=560, justify="center").pack(pady=(2, 7))
        self.filter_recommended_apps()

    def load_community_catalog(self):
        """Ajoute les entrées communautaires locales après validation stricte."""
        self.community_catalog_ids = set()
        self.community_category_overrides = {}
        self.community_compatibility_metadata = {}
        if not COMMUNITY_CATALOG.is_file():
            return
        try:
            if COMMUNITY_CATALOG.stat().st_size > 1024 * 1024:
                raise ValueError("Le catalogue dépasse 1 Mo.")
            data = json.loads(COMMUNITY_CATALOG.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("schema_version") != 1:
                raise ValueError("Version de format communautaire non prise en charge.")
            entries = data.get("apps")
            if not isinstance(entries, list) or len(entries) > 200:
                raise ValueError("Le catalogue doit contenir au maximum 200 applications.")
            existing = {(item[0].casefold(), item[2], str(item[3]).casefold())
                        for item in self.recommended_apps}
            accepted = []
            for item in entries:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                description = item.get("description", "")
                kind = item.get("kind")
                target = item.get("target")
                logo = item.get("logo", "applications-internet")
                if not all(isinstance(value, str) for value in (name, description, kind, target, logo)):
                    continue
                if not name.strip() or len(name) > 80 or len(description) > 500 or len(logo) > 80:
                    continue
                if kind not in ("apt", "flatpak", "web", "webapp"):
                    continue
                if kind == "apt" and not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,127}", target):
                    continue
                if kind == "flatpak" and not re.fullmatch(r"[A-Za-z0-9_.-]{3,180}", target):
                    continue
                if kind in ("web", "webapp"):
                    parsed = urllib.parse.urlparse(target)
                    if parsed.scheme != "https" or not parsed.netloc:
                        continue
                key = (name.casefold(), kind, target.casefold())
                if key in existing:
                    continue
                existing.add(key)
                accepted.append((name.strip(), description.strip(), kind, target, logo))
                compatibility_fields = {
                    key: item[key] for key in
                    ("supported_architectures", "supported_os", "min_os_version")
                    if key in item
                }
                if compatibility_fields:
                    self.community_compatibility_metadata[name.strip().casefold()] = compatibility_fields
                category = item.get("category")
                if isinstance(category, str) and category.strip() and len(category.strip()) <= 60:
                    self.community_category_overrides[name.strip().casefold()] = category.strip()
            self.recommended_apps.extend(accepted)
            self.community_catalog_ids = {item[0].casefold() for item in accepted}
        except Exception as error:
            messagebox.showwarning(
                "Catalogue communautaire ignoré",
                "Le catalogue enregistré n'a pas pu être chargé : " + str(error))

    def import_community_catalog(self):
        filename = filedialog.askopenfilename(
            title="Importer un catalogue communautaire",
            filetypes=[("Catalogue Raspberry Store", "*.json"), ("Tous les fichiers", "*.*")])
        if not filename:
            return
        try:
            source = Path(filename)
            if source.stat().st_size > 1024 * 1024:
                raise ValueError("Le fichier dépasse 1 Mo.")
            data = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("schema_version") != 1:
                raise ValueError("Le fichier n'utilise pas le format Raspberry Store v1.")
            incoming = data.get("apps")
            report = validate_community_catalog(data)
            if report["errors"]:
                raise ValueError("Catalogue invalide :\\n- " + "\\n- ".join(report["errors"][:12]))
            if not incoming:
                raise ValueError("Le catalogue doit contenir au moins une application.")
            current = []
            if COMMUNITY_CATALOG.exists():
                old = json.loads(COMMUNITY_CATALOG.read_text(encoding="utf-8"))
                if isinstance(old, dict) and isinstance(old.get("apps"), list):
                    current = old["apps"]
            seen = {(str(item.get("name", "")).casefold(),
                     str(item.get("kind", "")),
                     str(item.get("target", "")).casefold())
                    for item in current if isinstance(item, dict)}
            added = []
            for item in incoming:
                if not isinstance(item, dict):
                    raise ValueError("Chaque application doit être un objet JSON.")
                name, description = item.get("name"), item.get("description", "")
                kind, target = item.get("kind"), item.get("target")
                logo = item.get("logo", "applications-internet")
                if not all(isinstance(value, str) for value in (name, description, kind, target, logo)):
                    raise ValueError("Un champ obligatoire possède un type invalide.")
                if not name.strip() or len(name) > 80 or len(description) > 500 or len(logo) > 80:
                    raise ValueError("Nom, description ou icône trop long/invalide.")
                if kind not in ("apt", "flatpak", "web", "webapp"):
                    raise ValueError("Type non autorisé : " + str(kind))
                if kind == "apt" and not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,127}", target):
                    raise ValueError("Nom de paquet APT invalide : " + target)
                if kind == "flatpak" and not re.fullmatch(r"[A-Za-z0-9_.-]{3,180}", target):
                    raise ValueError("Identifiant Flatpak invalide : " + target)
                if kind in ("web", "webapp"):
                    parsed = urllib.parse.urlparse(target)
                    if parsed.scheme != "https" or not parsed.netloc:
                        raise ValueError("Les liens Web doivent utiliser HTTPS.")
                key = (name.casefold(), kind, target.casefold())
                if key not in seen:
                    seen.add(key)
                    added.append(validate_community_app(item))
            if len(current) + len(added) > 200:
                raise ValueError("Le catalogue local ne peut pas dépasser 200 entrées communautaires.")
            local_payload = {"schema_version": 1, "apps": current + added}
            if COMMUNITY_CATALOG.exists():
                old_data = json.loads(COMMUNITY_CATALOG.read_text(encoding="utf-8"))
                if isinstance(old_data, dict):
                    signed_version = old_data.get("signed_catalog_version", 0)
                    if isinstance(signed_version, int) and not isinstance(signed_version, bool):
                        local_payload["signed_catalog_version"] = signed_version
            temporary_catalog = COMMUNITY_CATALOG.with_name(COMMUNITY_CATALOG.name + ".tmp")
            try:
                temporary_catalog.write_text(
                    json.dumps(local_payload, ensure_ascii=False, indent=2) + "\\n",
                    encoding="utf-8")
                temporary_catalog.replace(COMMUNITY_CATALOG)
            finally:
                temporary_catalog.unlink(missing_ok=True)
            self.recommended_apps = [item for item in self.recommended_apps
                                     if item[0].casefold() not in getattr(self, "community_catalog_ids", set())]
            self.load_community_catalog()
            self.recommended_card_entries.clear()
            self.recommended_card_widgets.clear()
            self._recommended_build_index = 0
            for child in self.recommended_cards.winfo_children():
                child.destroy()
            self.filter_recommended_apps()
            self.build_recommended_cards_batch()
            summary = (f"{len(added)} nouvelle(s) application(s) importée(s).\\n"
                       "Les entrées sont enregistrées localement. Les installations restent "
                       "soumises aux confirmations et contrôles habituels.")
            if report["warnings"]:
                summary += "\\nAvertissements : " + " ; ".join(report["warnings"][:3])
            messagebox.showinfo("Catalogue communautaire", summary)
        except Exception as error:
            messagebox.showerror("Import impossible", str(error))

    def import_signed_community_catalog(self):
        """Importe un catalogue distant uniquement après vérification Ed25519."""
        bundle_name = filedialog.askopenfilename(
            title="Choisir le paquet de catalogue signé",
            filetypes=[("Paquet JSON signé", "*.json"), ("Tous les fichiers", "*.*")],
            parent=self.root)
        if not bundle_name:
            return
        if not messagebox.askokcancel(
                "Clé publique de confiance",
                "La clé publique doit provenir d'une source indépendante et fiable, "
                "pas du même téléchargement que le catalogue. Continuer ?",
                parent=self.root):
            return
        key_name = filedialog.askopenfilename(
            title="Choisir la clé publique Ed25519 de confiance",
            filetypes=[("Clés PEM", "*.pem *.pub"), ("Tous les fichiers", "*.*")],
            parent=self.root)
        if not key_name:
            return
        try:
            bundle_path = Path(bundle_name)
            if bundle_path.stat().st_size > 1024 * 1024:
                raise ValueError("Le paquet signé dépasse 1 Mo.")
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            current_version = 0
            if COMMUNITY_CATALOG.is_file():
                local = json.loads(COMMUNITY_CATALOG.read_text(encoding="utf-8"))
                if isinstance(local, dict):
                    current_version = local.get("signed_catalog_version", 0)
            verified = verify_signed_catalog_bundle(
                bundle, key_name, minimum_version=current_version)
            if not messagebox.askyesno(
                    "Catalogue authentifié",
                    f"Signature Ed25519 valide.\nVersion : {verified['catalog_version']}\n"
                    f"Fiches : {verified['valid_count']}\n\n"
                    "Ajouter les fiches au catalogue local ?",
                    parent=self.root):
                return
            added = merge_verified_catalog(COMMUNITY_CATALOG, verified)
            self.recommended_apps = [
                item for item in self.recommended_apps
                if item[0].casefold() not in getattr(self, "community_catalog_ids", set())]
            self.load_community_catalog()
            self.recommended_card_entries.clear()
            self.recommended_card_widgets.clear()
            self._recommended_build_index = 0
            for child in self.recommended_cards.winfo_children():
                child.destroy()
            self.filter_recommended_apps()
            self.build_recommended_cards_batch()
            messagebox.showinfo(
                "Catalogue signé importé",
                f"{added} nouvelle(s) fiche(s) ajoutée(s).\n"
                f"Version authentifiée enregistrée : {verified['catalog_version']}",
                parent=self.root)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            messagebox.showerror("Import signé impossible", str(error), parent=self.root)

    def sync_remote_community_catalog(self):
        """Télécharge puis authentifie un catalogue distant configuré par l'utilisateur."""
        url = simpledialog.askstring(
            "Catalogue communautaire distant",
            "Adresse HTTPS du fichier JSON signé :",
            parent=self.root)
        if url is None:
            return
        key_name = filedialog.askopenfilename(
            title="Choisir la clé publique Ed25519 de confiance (canal indépendant)",
            filetypes=[("Clés publiques PEM", "*.pem *.pub"), ("Tous les fichiers", "*.*")],
            parent=self.root)
        if not key_name:
            return
        try:
            bundle = download_signed_catalog_bundle(url.strip())
            current_version = 0
            if COMMUNITY_CATALOG.is_file():
                local = json.loads(COMMUNITY_CATALOG.read_text(encoding="utf-8"))
                if isinstance(local, dict):
                    value = local.get("signed_catalog_version", 0)
                    if isinstance(value, int) and not isinstance(value, bool):
                        current_version = value
            verified = verify_signed_catalog_bundle(
                bundle, key_name, minimum_version=current_version)
            if not messagebox.askyesno(
                    "Catalogue distant authentifié",
                    f"Signature Ed25519 valide.\\nVersion : {verified['catalog_version']}\\n"
                    f"Fiches vérifiées : {verified['valid_count']}\\n"
                    f"Avertissements : {len(verified['warnings'])}\\n\\n"
                    "Ajouter les nouvelles fiches au catalogue local ?",
                    parent=self.root):
                return
            added = merge_verified_catalog(COMMUNITY_CATALOG, verified)
            self.recommended_apps = [
                item for item in self.recommended_apps
                if item[0].casefold() not in getattr(self, "community_catalog_ids", set())]
            self.load_community_catalog()
            self.recommended_card_entries.clear()
            self.recommended_card_widgets.clear()
            self._recommended_build_index = 0
            for child in self.recommended_cards.winfo_children():
                child.destroy()
            self.filter_recommended_apps()
            self.build_recommended_cards_batch()
            messagebox.showinfo(
                "Synchronisation terminée",
                f"{added} nouvelle(s) application(s) ajoutée(s).\\n"
                f"Version distante acceptée : {verified['catalog_version']}",
                parent=self.root)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            messagebox.showerror("Synchronisation impossible", str(error),
                                 parent=self.root)

    def create_community_app(self):
        """Assistant guidé pour ajouter une fiche sûre au catalogue local."""
        name = simpledialog.askstring(
            "Nouvelle application", "Nom de l'application :", parent=self.root)
        if name is None:
            return
        description = simpledialog.askstring(
            "Description", "Description courte (500 caractères maximum) :",
            parent=self.root)
        if description is None:
            return
        kind = simpledialog.askstring(
            "Type d'application",
            "Type autorisé : apt, flatpak, web ou webapp\n"
            "apt = paquet natif ; flatpak = Flatpak ; web = lien ; webapp = application Web.",
            parent=self.root)
        if kind is None:
            return
        kind = kind.strip().lower()
        target_prompt = {
            "apt": "Nom exact du paquet APT (ex. firefox) :",
            "flatpak": "Identifiant Flatpak (ex. org.mozilla.firefox) :",
            "web": "Adresse HTTPS du site :",
            "webapp": "Adresse HTTPS de l'application Web :",
        }.get(kind)
        if not target_prompt:
            messagebox.showerror(
                "Type invalide", "Choisis apt, flatpak, web ou webapp.", parent=self.root)
            return
        target = simpledialog.askstring("Source de l'application", target_prompt,
                                        parent=self.root)
        if target is None:
            return
        logo = simpledialog.askstring(
            "Icône", "Nom d'icône facultatif (laisser vide pour l'icône générique) :",
            initialvalue="applications-internet", parent=self.root)
        if logo is None:
            return
        if not messagebox.askyesno(
                "Confirmer la fiche",
                f"Ajouter cette application au catalogue local ?\\n\\n"
                f"Nom : {name.strip()}\\nType : {kind}\\nCible : {target.strip()}\\n"
                f"Description : {description.strip()}",
                parent=self.root):
            return
        try:
            app = add_community_app(COMMUNITY_CATALOG, {
                "name": name, "description": description, "kind": kind,
                "target": target, "logo": logo or "applications-internet"})
            self.recommended_apps.append((
                app["name"], app["description"], app["kind"],
                app["target"], app["logo"]))
            self.community_catalog_ids = getattr(self, "community_catalog_ids", set())
            self.community_catalog_ids.add(app["name"].casefold())
            if self._recommended_build_index >= len(self.recommended_apps) - 1:
                self.build_recommended_cards_batch()
            messagebox.showinfo(
                "Application ajoutée",
                app["name"] + " a été ajoutée au catalogue local. "
                "Son installation gardera les confirmations et contrôles habituels.",
                parent=self.root)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            messagebox.showerror("Fiche non ajoutée", str(error), parent=self.root)

    def validate_local_community_catalog(self):
        """Affiche un diagnostic sans modifier le catalogue."""
        if not COMMUNITY_CATALOG.is_file():
            messagebox.showinfo("Vérification du catalogue",
                                "Aucun catalogue communautaire local à vérifier.", parent=self.root)
            return
        try:
            if COMMUNITY_CATALOG.stat().st_size > 1024 * 1024:
                raise ValueError("Le catalogue dépasse la limite de 1 Mo.")
            data = json.loads(COMMUNITY_CATALOG.read_text(encoding="utf-8"))
            report = validate_community_catalog(data)
            lines = [f"Fiches valides : {report['valid_count']} / {report.get('total', 0)}"]
            if report["errors"]:
                lines.append("\\nERREURS :")
                lines.extend("• " + item for item in report["errors"][:15])
                if len(report["errors"]) > 15:
                    lines.append(f"… et {len(report['errors']) - 15} autre(s) erreur(s).")
            if report["warnings"]:
                lines.append("\\nAVERTISSEMENTS :")
                lines.extend("• " + item for item in report["warnings"][:10])
                if len(report["warnings"]) > 10:
                    lines.append(f"… et {len(report['warnings']) - 10} autre(s) avertissement(s).")
            if not report["errors"] and not report["warnings"]:
                lines.append("\\nAucun problème détecté.")
            messagebox.showinfo("Résultat de la vérification", "\\n".join(lines), parent=self.root)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            messagebox.showerror("Vérification impossible", str(error), parent=self.root)

    def edit_community_metadata(self):
        """Éditeur des catégories et descriptions des applications communautaires."""
        if not COMMUNITY_CATALOG.is_file():
            messagebox.showinfo("Catalogue vide", "Aucune fiche communautaire à modifier.", parent=self.root)
            return
        try:
            data = json.loads(COMMUNITY_CATALOG.read_text(encoding="utf-8"))
            entries = data.get("apps", []) if isinstance(data, dict) else []
            entries = [item for item in entries if isinstance(item, dict)
                       and isinstance(item.get("name"), str)]
            if not entries:
                messagebox.showinfo("Catalogue vide", "Aucune fiche communautaire à modifier.", parent=self.root)
                return
            dialog = tk.Toplevel(self.root)
            dialog.title("Catégories et métadonnées")
            dialog.geometry("620x460")
            dialog.transient(self.root)
            dialog.configure(bg="white")
            tk.Label(dialog, text="Application communautaire", bg="white",
                     font=("Arial", 10, "bold")).pack(anchor="w", padx=16, pady=(14, 4))
            names = tk.Listbox(dialog, height=9, exportselection=False)
            names.pack(fill="x", padx=16)
            for item in entries:
                names.insert(tk.END, item["name"])
            category_var = tk.StringVar()
            description_var = tk.StringVar()
            tk.Label(dialog, text="Catégorie", bg="white").pack(anchor="w", padx=16, pady=(12, 2))
            category_entry = tk.Entry(dialog, textvariable=category_var)
            category_entry.pack(fill="x", padx=16)
            tk.Label(dialog, text="Description (500 caractères maximum)", bg="white").pack(
                anchor="w", padx=16, pady=(10, 2))
            description_entry = tk.Entry(dialog, textvariable=description_var)
            description_entry.pack(fill="x", padx=16)
            def load_selected(_event=None):
                selection = names.curselection()
                if not selection:
                    return
                item = entries[selection[0]]
                category_var.set(item.get("category") or self.recommended_category_for(
                    item["name"], item.get("kind", "webapp")))
                description_var.set(item.get("description", ""))
            def save_selected():
                selection = names.curselection()
                if not selection:
                    messagebox.showwarning("Sélection requise", "Choisis une application.", parent=dialog)
                    return
                item = entries[selection[0]]
                try:
                    updated = update_community_app_metadata(
                        COMMUNITY_CATALOG, item["name"], category_var.get(), description_var.get())
                    self.community_category_overrides[item["name"].casefold()] = updated["category"]
                    for index, app in enumerate(self.recommended_apps):
                        if app[0].casefold() == item["name"].casefold():
                            self.recommended_apps[index] = (
                                app[0], updated["description"], app[2], app[3], app[4])
                    self._recommended_build_index = 0
                    for card, _, _ in self.recommended_card_entries:
                        card.destroy()
                    self.recommended_card_entries.clear()
                    self.build_recommended_cards_batch()
                    messagebox.showinfo("Métadonnées enregistrées",
                                        "La catégorie et la description ont été enregistrées.",
                                        parent=dialog)
                except (OSError, ValueError, json.JSONDecodeError) as error:
                    messagebox.showerror("Modification impossible", str(error), parent=dialog)
            names.bind("<<ListboxSelect>>", load_selected)
            tk.Button(dialog, text="Enregistrer les modifications", command=save_selected,
                      bg="#e52535", fg="white", relief="flat", padx=12, pady=8).pack(
                          anchor="e", padx=16, pady=16)
            names.selection_set(0)
            load_selected()
        except (OSError, ValueError, json.JSONDecodeError) as error:
            messagebox.showerror("Catalogue illisible", str(error), parent=self.root)

    def export_community_template(self):
        filename = filedialog.asksaveasfilename(
            title="Exporter un modèle de catalogue communautaire",
            defaultextension=".json", initialfile="catalogue-communautaire-modele.json",
            filetypes=[("Catalogue JSON", "*.json")])
        if not filename:
            return
        template = {
            "schema_version": 1,
            "apps": [{
                "name": "Exemple d'application",
                "description": "Description courte de l'application.",
                "kind": "webapp",
                "target": "https://example.org/",
                "logo": "applications-internet"
            }]
        }
        Path(filename).write_text(
            json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
        messagebox.showinfo(
            "Modèle exporté",
            "Complète le fichier JSON puis utilise « Importer catalogue ».\\n"
            "Types autorisés : apt, flatpak, web et webapp. Les liens doivent être en HTTPS.")

    def show_recommended_details(self, index):
        if index < 0 or index >= len(self.recommended_apps):
            return
        name, description, kind, target, logo = self.recommended_apps[index]
        category = self.recommended_category_for(name, kind)
        dialog = tk.Toplevel(self.root)
        dialog.title("Détails — " + name)
        dialog.geometry("520x440")
        dialog.minsize(420, 340)
        dialog.transient(self.root)
        dialog.configure(bg="white")
        tk.Label(dialog, text=name, bg="white", fg="#202124",
                 font=("Arial", 17, "bold"), wraplength=470).pack(anchor="w", padx=20, pady=(18, 4))
        tk.Label(dialog, text=category + "  •  " + kind.upper(),
                 bg="white", fg="#e52535", font=("Arial", 9, "bold")).pack(anchor="w", padx=20)
        known = next((entry[4] for entry in getattr(self, "compatibility_entries", [])
                       if entry[1] == kind and entry[2] == target), None)
        if known is not None and "installed" in known:
            state_text = "État : installée sur cet appareil" if known["installed"] else "État : non installée"
        else:
            state_text = "État : lance le diagnostic Pi 4 pour vérifier cet appareil"
        tk.Label(dialog, text=state_text, bg="white", fg="#555555",
                 font=("Arial", 9)).pack(anchor="w", padx=20, pady=(3, 0))
        tk.Label(dialog, text=description, bg="white", fg="#555555",
                 font=("Arial", 10), wraplength=470, justify="left").pack(anchor="w", padx=20, pady=12)
        if kind == "apt":
            install_info = "Source : dépôts APT configurés sur ce Raspberry Pi\nCommande : pkexec apt install -y " + str(target)
            uninstall_info = "Retrait : pkexec apt remove -y " + str(target)
        elif kind == "flatpak":
            install_info = "Source : Flathub\nIdentifiant : " + str(target) + "\nInstallation dans le profil utilisateur Flatpak."
            uninstall_info = "Retrait : flatpak uninstall --user " + str(target)
        elif kind in ("webapp", "google_webapp"):
            install_info = "Source Web officielle : " + str(target) + "\nRaspberry Store crée un raccourci et un profil Chromium dédié."
            uninstall_info = "Retrait : supprime les raccourcis Raspberry Store; les données de connexion sont conservées."
        elif kind in ("web", "local"):
            install_info = "Type : lien Web, aucun paquet Linux n'est installé.\nAdresse : " + str(target or "à configurer")
            uninstall_info = "Aucun paquet à désinstaller."
        else:
            install_info = "Installateur spécifique Raspberry Store : " + str(kind) + "\nCible : " + str(target)
            uninstall_info = "Consulte la fiche et le diagnostic avant toute opération; le retrait peut nécessiter une procédure dédiée."
        tk.Label(dialog, text="Installation et désinstallation",
                 bg="white", fg="#202124", font=("Arial", 10, "bold")).pack(anchor="w", padx=20, pady=(5, 3))
        details = tk.Text(dialog, height=7, wrap="word", font=("Arial", 9),
                          bg="#f5f6f8", relief="flat", padx=10, pady=8)
        details.pack(fill="both", expand=True, padx=20, pady=(0, 12))
        details.insert("1.0", install_info + "\n\n" + uninstall_info)
        details.config(state="disabled")
        icon_audit = read_icon_audit().get(logo, {})
        icon_source = icon_audit.get("source", "Pas encore contrôlée")
        tk.Label(dialog, text="Icône : " + icon_source,
                 bg="white", fg="#777777", font=("Arial", 8),
                 wraplength=470).pack(anchor="w", padx=20, pady=(0, 8))
        buttons = tk.Frame(dialog, bg="white")
        buttons.pack(fill="x", padx=20, pady=(0, 16))
        if target and str(target).startswith(("https://", "http://")):
            tk.Button(buttons, text="Site officiel",
                      command=lambda: webbrowser.open(target),
                      font=("Arial", 9), padx=10, pady=6).pack(side="left")
        tk.Button(buttons, text="Fermer", command=dialog.destroy,
                  bg="#e52535", fg="white", relief="flat",
                  font=("Arial", 9, "bold"), padx=14, pady=6).pack(side="right")

    def open_install_queue(self):
        installable = []
        for index, app in enumerate(self.recommended_apps):
            name, description, kind, target, logo = app
            if kind in ("apt", "flatpak", "webapp", "google_webapp", "pyscrlink", "mini_ia"):
                installable.append((index, name, kind))
        dialog = tk.Toplevel(self.root)
        dialog.title("Installation groupée")
        dialog.geometry("520x570")
        dialog.minsize(420, 400)
        dialog.transient(self.root)
        dialog.configure(bg="white")
        tk.Label(dialog, text="Préparer une installation groupée",
                 bg="white", fg="#202124", font=("Arial", 16, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(dialog, text="Sélectionne plusieurs applications. Chaque installation conserve ses confirmations habituelles.",
                 bg="white", fg="#666666", font=("Arial", 9), wraplength=470,
                 justify="left").pack(anchor="w", padx=18, pady=(0, 10))
        frame = tk.Frame(dialog, bg="white")
        frame.pack(fill="both", expand=True, padx=18, pady=4)
        scrollbar = tk.Scrollbar(frame)
        scrollbar.pack(side="right", fill="y")
        listing = tk.Listbox(frame, selectmode=tk.EXTENDED, exportselection=False,
                             font=("Arial", 9), yscrollcommand=scrollbar.set)
        listing.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=listing.yview)
        for index, name, kind in installable:
            listing.insert(tk.END, f"{name}  •  {kind}")
        # Les opérations en attente sont présélectionnées après un redémarrage,
        # mais aucune installation ne démarre sans clic explicite.
        try:
            saved_queue = load_install_queue(INSTALL_QUEUE_FILE)
            pending_keys = {(item["name"].casefold(), item["kind"], item["target"])
                            for item in saved_queue if item["status"] == "pending"}
            for position, app_index in enumerate(installable):
                app = self.recommended_apps[app_index[0]]
                if (app[0].casefold(), app[2], str(app[3])) in pending_keys:
                    listing.select_set(position)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            messagebox.showwarning("File sauvegardée indisponible",
                                   "La file précédente n'a pas pu être chargée : " + str(error),
                                   parent=dialog)
        progress = tk.Label(dialog, text="Aucune application sélectionnée.",
                            bg="white", fg="#666666", font=("Arial", 9))
        progress.pack(anchor="w", padx=18, pady=8)
        bar = ttk.Progressbar(dialog, mode="determinate", maximum=100)
        bar.pack(fill="x", padx=18, pady=(0, 10))
        controls = tk.Frame(dialog, bg="white")
        controls.pack(fill="x", padx=18, pady=(0, 16))
        tk.Button(controls, text="Tout sélectionner",
                  command=lambda: listing.select_set(0, tk.END),
                  font=("Arial", 9), padx=9, pady=7).pack(side="left")
        def begin():
            selected = list(listing.curselection())
            if not selected:
                messagebox.showinfo("Installation groupée", "Sélectionne au moins une application.", parent=dialog)
                return
            queue_items = [installable[pos][0] for pos in selected]
            if not messagebox.askyesno("Confirmer la file",
                                       f"Lancer les opérations pour {len(queue_items)} application(s) ? "
                                       "Chaque installateur pourra demander une confirmation supplémentaire.",
                                       parent=dialog):
                return
            self._active_persistent_install_queue = []
            for app_index in queue_items:
                app = self.recommended_apps[app_index]
                self._active_persistent_install_queue.append({
                    "name": app[0], "kind": app[2], "target": str(app[3]),
                    "status": "pending", "updated_at": int(time.time())})
            save_install_queue(self._active_persistent_install_queue, INSTALL_QUEUE_FILE)
            listing.config(state="disabled")
            self._install_queue_cancelled = False
            bar.config(maximum=len(queue_items), value=0)
            self._run_install_queue(queue_items, 0, dialog, progress, bar)
        tk.Button(controls, text="Démarrer la file", command=begin,
                  bg="#e52535", fg="white", relief="flat",
                  font=("Arial", 9, "bold"), padx=12, pady=7).pack(side="right")
        tk.Button(controls, text="Arrêter après l'opération",
                  command=lambda: setattr(self, "_install_queue_cancelled", True),
                  font=("Arial", 9), padx=8, pady=7).pack(side="right", padx=6)
        tk.Button(controls, text="Fermer", command=dialog.destroy,
                  font=("Arial", 9), padx=10, pady=7).pack(side="right", padx=6)

    def _run_install_queue(self, queue_items, position, dialog, progress, bar):
        if not dialog.winfo_exists():
            return
        if getattr(self, "_install_queue_cancelled", False):
            progress.config(text="File arrêtée : {} / {} opération(s) traitée(s).".format(position, len(queue_items)))
            return
        if position >= len(queue_items):
            progress.config(text=f"File terminée : {len(queue_items)} application(s) traitée(s).")
            messagebox.showinfo("Installation groupée",
                                "La file est terminée. Consulte les messages de chaque application pour vérifier son résultat.",
                                parent=dialog)
            return
        index = queue_items[position]
        name = self.recommended_apps[index][0]
        progress.config(text=f"Opération {position + 1}/{len(queue_items)} : {name}")
        record_operation(name, "install_queue", "started", f"position {position + 1}/{len(queue_items)}")
        if position < len(getattr(self, "_active_persistent_install_queue", [])):
            self._active_persistent_install_queue[position]["status"] = "running"
            self._active_persistent_install_queue[position]["updated_at"] = int(time.time())
            save_install_queue(self._active_persistent_install_queue, INSTALL_QUEUE_FILE)
        try:
            self.install_recommended(index)
            record_operation(name, "install_queue", "processed",
                             "L'installateur s'est terminé; vérifier son message de résultat.")
            if position < len(self._active_persistent_install_queue):
                self._active_persistent_install_queue[position]["status"] = "completed"
        except Exception as error:
            record_operation(name, "install_queue", "error", str(error))
            if position < len(getattr(self, "_active_persistent_install_queue", [])):
                self._active_persistent_install_queue[position]["status"] = "failed"
            messagebox.showerror("Erreur d'installation", name + " : " + str(error), parent=dialog)
        if position < len(getattr(self, "_active_persistent_install_queue", [])):
            self._active_persistent_install_queue[position]["updated_at"] = int(time.time())
            save_install_queue(self._active_persistent_install_queue, INSTALL_QUEUE_FILE)
        bar.config(value=position + 1)
        self.root.after(150, lambda: self._run_install_queue(
            queue_items, position + 1, dialog, progress, bar))

    def show_operation_log(self):
        entries = list(reversed(read_operations(100)))
        dialog = tk.Toplevel(self.root)
        dialog.title("Journal des opérations")
        dialog.geometry("760x480")
        dialog.minsize(580, 340)
        dialog.transient(self.root)
        dialog.configure(bg="white")
        tk.Label(dialog, text="Historique local des opérations",
                 bg="white", fg="#202124", font=("Arial", 14, "bold")).pack(anchor="w", padx=16, pady=12)
        columns = ("date", "name", "action", "status")
        table = ttk.Treeview(dialog, columns=columns, show="headings", selectmode="browse")
        for key, label, width in (
                ("date", "Date", 135), ("name", "Application", 230),
                ("action", "Opération", 130), ("status", "Résultat", 110)):
            table.heading(key, text=label)
            table.column(key, width=width, anchor="w")
        table.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        for index, item in enumerate(entries):
            stamp = time.strftime("%d/%m/%Y %H:%M:%S",
                                  time.localtime(item.get("timestamp", 0)))
            table.insert("", "end", iid=str(index), values=(
                stamp, item.get("name", "Application"),
                item.get("action", ""), item.get("status", "")))
        def show_detail():
            selected = table.selection()
            if not selected:
                messagebox.showinfo("Journal", "Sélectionne une opération.", parent=dialog)
                return
            item = entries[int(selected[0])]
            detail = [
                "Application : " + str(item.get("name", "")),
                "Action : " + str(item.get("action", "")),
                "Statut : " + str(item.get("status", "")),
                "Détail : " + str(item.get("detail", "")),
            ]
            if item.get("app_id"):
                detail.append("Identifiant : " + str(item["app_id"]))
            if item.get("source"):
                detail.append("Source : " + str(item["source"]))
            if item.get("exit_code") is not None:
                detail.append("Code de sortie : " + str(item["exit_code"]))
            if item.get("duration_ms") is not None:
                detail.append("Durée : " + str(item["duration_ms"]) + " ms")
            log_name = item.get("log_file", "")
            if isinstance(log_name, str) and re.fullmatch(r"[a-f0-9]{32}\.log", log_name):
                log_path = OPERATION_LOG_DIR / log_name
                try:
                    if log_path.is_file() and log_path.stat().st_size <= 128 * 1024:
                        detail.extend(["", log_path.read_text(encoding="utf-8", errors="replace")])
                except OSError as error:
                    detail.append("Lecture du journal impossible : " + str(error))
            else:
                detail.append("Aucune sortie détaillée n'a été enregistrée pour cette opération.")
            window = tk.Toplevel(dialog)
            window.title("Détail de l'opération")
            window.geometry("680x420")
            area = tk.Text(window, wrap="word", font=("Arial", 9),
                           bg="#f5f6f8", relief="flat", padx=10, pady=8)
            area.pack(fill="both", expand=True, padx=12, pady=12)
            area.insert("1.0", "\n".join(detail))
            area.config(state="disabled")
        table.bind("<Double-1>", lambda _event: show_detail())
        actions = tk.Frame(dialog, bg="white")
        actions.pack(fill="x", padx=16, pady=(0, 14))
        tk.Button(actions, text="Afficher les détails", command=show_detail,
                  font=("Arial", 9), padx=12, pady=7).pack(side="right")
        if entries:
            table.selection_set("0")
        else:
            table.insert("", "end", values=("", "Aucune opération enregistrée", "", ""))

    def load_more_recommended_cards(self):
        """Ajoute un petit lot de cartes uniquement à la demande."""
        if self._recommended_build_index < len(self.recommended_apps):
            self.build_recommended_cards_batch()

    def detect_raspberry_profile(self):
        model = "Modèle Raspberry Pi non identifié"
        model_path = Path("/proc/device-tree/model")
        try:
            model = model_path.read_bytes().replace(b"\x00", b"").decode("utf-8", "replace").strip()
        except OSError:
            try:
                for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.lower().startswith("model"):
                        model = line.split(":", 1)[-1].strip()
                        break
            except OSError:
                pass
        memory_mb = 0
        try:
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                if line.startswith("MemTotal:"):
                    memory_mb = int(line.split()[1]) // 1024
                    break
        except (OSError, ValueError, IndexError):
            pass
        architecture = struct.calcsize("P") * 8
        machine = subprocess.run(
            ["uname", "-m"], capture_output=True, text=True, timeout=2
        ).stdout.strip() or "inconnue"
        return {"model": model, "memory_mb": memory_mb,
                "architecture": f"{architecture} bits ({machine})",
                "cpu_count": os.cpu_count() or 1}

    def app_resource_level(self, app):
        name = app[0].casefold()
        heavy_terms = ("blender", "godot", "kicad", "freecad", "darktable",
                       "stellarium", "obs studio", "kdenlive", "0 a.d.",
                       "supertuxkart", "ollama", "minecraft", "sweet home")
        moderate_terms = ("gimp", "inkscape", "krita", "libreoffice", "thunderbird",
                          "audacity", "shotwell", "chromium", "vlc", "kodi",
                          "geogebra", "turbowarp", "neverball")
        if any(term in name for term in heavy_terms):
            return "Élevée"
        if any(term in name for term in moderate_terms):
            return "Modérée"
        return "Faible"

    def app_recommendation_for_device(self, app, profile=None):
        profile = profile or self.detect_raspberry_profile()
        level = self.app_resource_level(app)
        memory = profile["memory_mb"]
        model = profile["model"].casefold()
        older_or_small = any(term in model for term in ("zero", "model b rev 1", "raspberry pi 1", "raspberry pi 2"))
        if level == "Élevée" and (memory and memory <= 2048 or older_or_small):
            return "Peu conseillée : application exigeante"
        if level == "Élevée":
            return "Exigeante : performances variables"
        if level == "Modérée" and (memory and memory <= 2048 or older_or_small):
            return "À utiliser avec des réglages modestes"
        return "Bonne option matérielle"

    def show_device_recommendations(self):
        profile = self.detect_raspberry_profile()
        dialog = tk.Toplevel(self.root)
        dialog.title("Suggestions pour mon Raspberry Pi")
        dialog.geometry("600x500")
        dialog.minsize(480, 360)
        dialog.transient(self.root)
        dialog.configure(bg="white")
        tk.Label(dialog, text="Ton matériel détecté", bg="white", fg="#202124",
                 font=("Arial", 16, "bold")).pack(anchor="w", padx=18, pady=(16, 5))
        memory = f"{profile['memory_mb']} Mo" if profile["memory_mb"] else "Non détectée"
        hardware = (f"{profile['model']}\nMémoire : {memory}  •  Architecture : {profile['architecture']}\n"
                    f"Processeurs logiques : {profile['cpu_count']}")
        tk.Label(dialog, text=hardware, bg="#f5f6f8", fg="#555555",
                 font=("Arial", 9), justify="left", anchor="w",
                 wraplength=550, padx=10, pady=10).pack(fill="x", padx=18, pady=6)
        tk.Label(dialog, text="Applications à privilégier", bg="white", fg="#202124",
                 font=("Arial", 11, "bold")).pack(anchor="w", padx=18, pady=(10, 4))
        profile_apps = sorted(
            self.recommended_apps,
            key=lambda app: (self.app_resource_level(app) != "Faible",
                             self.app_resource_level(app) != "Modérée", app[0].casefold()))
        listing = tk.Text(dialog, wrap="word", height=14, bg="#f5f6f8",
                          relief="flat", font=("Arial", 9), padx=10, pady=8)
        listing.pack(fill="both", expand=True, padx=18, pady=5)
        shown = 0
        for app in profile_apps:
            advice = self.app_recommendation_for_device(app, profile)
            if advice == "Bonne option matérielle":
                listing.insert(tk.END, f"• {app[0]} — charge estimée faible\n")
                shown += 1
                if shown >= 12:
                    break
        if not shown:
            listing.insert("1.0", "Aucune suggestion automatique disponible.")
        listing.config(state="disabled")
        tk.Label(dialog, text="Estimations indicatives : elles ne remplacent pas le diagnostic de compatibilité ni un test réel.",
                 bg="white", fg="#777777", font=("Arial", 8),
                 wraplength=550).pack(anchor="w", padx=18, pady=(4, 12))

    def _review_key(self, app):
        name, description, kind, target, logo = app
        raw = (name.casefold().strip() + "|" + kind + "|" + str(target).casefold()).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:24]

    def read_app_reviews(self):
        if hasattr(self, "_app_reviews_cache"):
            return self._app_reviews_cache
        path = BASE / "avis-applications.json"
        if not path.exists():
            self._app_reviews_cache = {}
            return self._app_reviews_cache
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                self._app_reviews_cache = {}
                return self._app_reviews_cache
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("schema_version") != 1:
                self._app_reviews_cache = {}
                return self._app_reviews_cache
            reviews = data.get("reviews", {})
            self._app_reviews_cache = reviews if isinstance(reviews, dict) else {}
        except (OSError, ValueError, json.JSONDecodeError):
            self._app_reviews_cache = {}
        return self._app_reviews_cache

    def app_review_summary(self, app):
        entries = self.read_app_reviews().get(self._review_key(app), [])
        valid = [item for item in entries if isinstance(item, dict)
                 and isinstance(item.get("rating"), int) and 1 <= item["rating"] <= 5]
        if not valid:
            return "Aucun avis"
        average = sum(item["rating"] for item in valid) / len(valid)
        return f"★ {average:.1f}/5  •  {len(valid)} avis locaux"

    def show_app_reviews(self, index):
        if index < 0 or index >= len(self.recommended_apps):
            return
        app = self.recommended_apps[index]
        name = app[0]
        all_reviews = self.read_app_reviews()
        entries = all_reviews.get(self._review_key(app), [])
        dialog = tk.Toplevel(self.root)
        dialog.title("Notes et avis — " + name)
        dialog.geometry("520x440")
        dialog.minsize(420, 320)
        dialog.transient(self.root)
        dialog.configure(bg="white")
        tk.Label(dialog, text=name, bg="white", fg="#202124",
                 font=("Arial", 16, "bold"), wraplength=470).pack(anchor="w", padx=18, pady=(16, 5))
        valid = [item for item in entries if isinstance(item, dict)
                 and isinstance(item.get("rating"), int) and 1 <= item["rating"] <= 5]
        average = sum(item["rating"] for item in valid) / len(valid) if valid else 0
        summary = f"★ {average:.1f}/5 — {len(valid)} avis enregistrés sur cet appareil" if valid else "Pas encore d'avis sur cet appareil."
        tk.Label(dialog, text=summary, bg="white", fg="#e52535",
                 font=("Arial", 10, "bold")).pack(anchor="w", padx=18, pady=(0, 10))
        listing = tk.Text(dialog, wrap="word", height=12, bg="#f5f6f8",
                          relief="flat", font=("Arial", 9), padx=10, pady=8)
        listing.pack(fill="both", expand=True, padx=18, pady=5)
        if valid:
            for item in reversed(valid[-50:]):
                listing.insert(tk.END, f"★ {item['rating']}/5\n{item.get('text', '') or 'Aucun commentaire.'}\n\n")
        else:
            listing.insert("1.0", "Aucun avis pour le moment.")
        listing.config(state="disabled")
        def add_review():
            rating = simpledialog.askinteger(
                "Noter " + name, "Quelle note donnes-tu à cette application ? (1 à 5 étoiles)",
                parent=dialog, minvalue=1, maxvalue=5)
            if rating is None:
                return
            comment = simpledialog.askstring(
                "Ton avis", "Commentaire facultatif (500 caractères maximum) :",
                parent=dialog)
            if comment is None:
                comment = ""
            comment = comment.strip()
            if len(comment) > 500:
                messagebox.showerror("Avis trop long", "Le commentaire est limité à 500 caractères.", parent=dialog)
                return
            fresh = self.read_app_reviews()
            key = self._review_key(app)
            records = fresh.setdefault(key, [])
            # Une seule note locale par application : un nouvel avis remplace le précédent.
            records[:] = [item for item in records if not (isinstance(item, dict) and item.get("device_local") == "local")]
            records.append({"rating": rating, "text": comment, "device_local": "local",
                            "date": time.strftime("%Y-%m-%d")})
            try:
                (BASE / "avis-applications.json").write_text(
                    json.dumps({"schema_version": 1, "reviews": fresh},
                               ensure_ascii=False, indent=2), encoding="utf-8")
                self._app_reviews_cache = fresh
            except OSError as error:
                messagebox.showerror("Enregistrement impossible", str(error), parent=dialog)
                return
            dialog.destroy()
            self.show_app_reviews(index)
            self.refresh_recommended_review_labels()
        tk.Button(dialog, text="Donner / modifier mon avis",
                  command=add_review, bg="#e52535", fg="white",
                  activebackground="#c91d2b", relief="flat",
                  font=("Arial", 10, "bold"), padx=12, pady=8).pack(pady=(8, 14))

    def refresh_recommended_review_labels(self):
        for card, searchable_text, card_category in getattr(self, "recommended_card_entries", []):
            index = getattr(card, "_recommended_app_index", None)
            label = getattr(card, "_review_summary_label", None)
            if index is not None and label is not None:
                label.config(text=self.app_review_summary(self.recommended_apps[index]))

    def build_recommended_cards_batch(self):
        """Construit seulement 8 cartes par demande, au lieu de créer tout le catalogue."""
        start = self._recommended_build_index
        stop = min(start + 8, len(self.recommended_apps))
        for index in range(start, stop):
            app_name, description, kind, target, logo = self.recommended_apps[index]
            category = self.recommended_category_for(app_name, kind)
            card = tk.Frame(
                self.recommended_cards, bg="white",
                highlightbackground="#e2e4e8", highlightthickness=1)
            card.grid_columnconfigure(1, weight=1)
            logo_box = tk.Frame(card, bg="#f1f2f5", width=54, height=54)
            logo_box.grid(row=0, column=0, rowspan=2, padx=(10, 7), pady=11, sticky="nw")
            logo_box.pack_propagate(False)
            logo_label = tk.Label(
                logo_box, text=app_name[:1].upper(), bg="#f1f2f5",
                fg="#e52535", font=("Arial", 20, "bold"))
            logo_label.pack(expand=True, fill="both")
            # L'icône n'est téléchargée que lorsque la carte est réellement visible.
            card._recommended_logo_request = (
                logo, logo_label, app_name[:1].upper(), app_name, target, kind)

            tk.Label(
                card, text=app_name, bg="white", fg="#202124",
                font=("Arial", 10, "bold"), anchor="w"
            ).grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=(10, 1))
            tk.Label(
                card, text=category, bg="white", fg="#e52535",
                font=("Arial", 8, "bold"), anchor="w"
            ).grid(row=1, column=1, sticky="ew", padx=(0, 8))
            tk.Label(
                card, text=description, bg="white", fg="#666666",
                font=("Arial", 8), anchor="w", justify="left",
                wraplength=230
            ).grid(row=2, column=0, columnspan=3,
                   sticky="ew", padx=11, pady=(0, 5))
            review_summary = tk.Label(
                card, text=self.app_review_summary(self.recommended_apps[index]),
                bg="white", fg="#b7791f", font=("Arial", 8, "bold"), anchor="w")
            review_summary.grid(row=3, column=0, columnspan=3, sticky="w", padx=11, pady=(0, 5))
            device_advice = self.app_recommendation_for_device(
                self.recommended_apps[index])
            tk.Label(
                card, text=device_advice, bg="white",
                fg="#16833b" if device_advice == "Bonne option matérielle" else "#a15c00",
                font=("Arial", 8), anchor="w"
            ).grid(row=4, column=0, columnspan=3, sticky="w", padx=11, pady=(0, 5))
            card._recommended_app_index = index
            card._review_summary_label = review_summary
            action = "Ouvrir" if kind in ("web", "local") else "Installer"
            actions = tk.Frame(card, bg="white")
            actions.grid(row=5, column=0, columnspan=3,
                         sticky="ew", padx=10, pady=(0, 9))
            actions.grid_columnconfigure(0, weight=1)
            actions.grid_columnconfigure(1, weight=1)
            actions.grid_columnconfigure(2, weight=1)
            tk.Button(
                actions, text=action, command=partial(self.install_recommended, index),
                bg="#e52535", fg="white", activebackground="#c91d2b",
                activeforeground="white", font=("Arial", 9, "bold"),
                relief="flat", padx=8, pady=5
            ).grid(row=0, column=0, sticky="ew", padx=(0, 3))
            tk.Button(
                actions, text="Détails", command=partial(self.show_recommended_details, index),
                font=("Arial", 9), relief="solid", bd=1, padx=8, pady=5
            ).grid(row=0, column=1, sticky="ew", padx=3)
            tk.Button(
                actions, text="Notes & avis",
                command=partial(self.show_app_reviews, index),
                font=("Arial", 9), relief="solid", bd=1, padx=6, pady=5
            ).grid(row=0, column=2, sticky="ew", padx=(3, 0))
            searchable = (app_name + " " + description + " " + kind + " " +
                          target + " " + category).casefold()
            self.recommended_card_entries.append((card, searchable, category))
            self.recommended_card_widgets.append(card)

        self._recommended_build_index = stop
        self.recommended_count.config(
            text=f"{stop}/{len(self.recommended_apps)} applications chargées")
        self.filter_recommended_apps()
        if stop >= len(self.recommended_apps):
            self.load_more_button.config(text="Catalogue complet", state="disabled")
        else:
            remaining = len(self.recommended_apps) - stop
            self.load_more_button.config(
                text=f"Chargement automatique… ({remaining} restantes)", state="disabled")
            # Laisse Tkinter actualiser l'écran entre les lots pour garder
            # la fenêtre réactive pendant le chargement progressif du catalogue.
            self.root.after(70, self.build_recommended_cards_batch)

    def load_visible_recommended_logos(self):
        """Télécharge les logos visibles uniquement sur demande explicite."""
        queued = 0
        for card, searchable_text, card_category in self.recommended_card_entries:
            if not card.winfo_ismapped():
                continue
            request = getattr(card, "_recommended_logo_request", None)
            if request and id(card) not in self._recommended_icon_requests:
                self._recommended_icon_requests.add(id(card))
                self.load_recommended_logo(*request)
                queued += 1
        self.load_logos_button.config(text=f"Logos demandés : {queued}")
        self.root.after(2500, lambda: self.load_logos_button.config(
            text="Charger les logos") if self.load_logos_button.winfo_exists() else None)

    def filter_recommended_apps(self, *_):
        query = self.recommended_search.get().strip().casefold()
        category = self.recommended_category.get()
        visible = 0
        for card, searchable_text, card_category in self.recommended_card_entries:
            card.grid_forget()
            matches_query = not query or query in searchable_text
            matches_category = category == "Toutes" or category == card_category
            if matches_query and matches_category:
                row, column = divmod(visible, 2)
                card.grid(row=row, column=column, sticky="nsew",
                          padx=5, pady=5)
                self.recommended_cards.grid_columnconfigure(column, weight=1, uniform="appcards")
                # Les icônes distantes ne sont jamais téléchargées pendant la navigation.
                # Elles sont chargées seulement après un clic explicite sur le bouton dédié.
                visible += 1
        self.recommended_count.config(text=f"{visible} application(s)")
        if visible == 0:
            if not hasattr(self, "recommended_empty_label"):
                self.recommended_empty_label = tk.Label(
                    self.recommended_cards,
                    text="Aucune application ne correspond à ces filtres.",
                    bg="#f5f6f8", fg="#777777", font=("Arial", 10))
            self.recommended_empty_label.grid(row=0, column=0, columnspan=2, pady=25)
        elif hasattr(self, "recommended_empty_label"):
            self.recommended_empty_label.grid_forget()

    def recommended_logo_urls(self, slug, target=None):
        # Priorité aux icônes de marque du catalogue, puis favicon du site officiel.
        aliases = {
            "raspberry-pi": ["raspberry-pi"],
            "mini-ia": ["ollama"],
            "open-roberta": ["open-roberta"],
            "ev3-blocs": ["lego-mindstorms", "lego"],
            "pybricks-ev3": ["pybricks"],
            "pihole": ["pi-hole", "pihole"],
            "tf1-plus": ["tf1"], "m6-plus": ["m6"],
            "france-tv": ["france-tv"], "pluto-tv": ["pluto-tv"],
            "google-drive": ["google-drive"], "google-docs": ["google-docs"],
            "google-sheets": ["google-sheets"], "google-slides": ["google-slides"],
            "google-calendar": ["google-calendar"], "google-meet": ["google-meet"],
            "google-keep": ["google-keep"], "google-photos": ["google-photos"],
        }
        names = aliases.get(slug, [slug])
        urls = [
            "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/" + name + ".png"
            for name in names
        ]
        if target and str(target).startswith(("https://", "http://")):
            host = urllib.parse.urlparse(str(target)).hostname
            if host:
                urls.extend([
                    "https://www.google.com/s2/favicons?domain=" + host + "&sz=128",
                    "https://icon.horse/icon/" + host,
                ])
        return urls

    def find_local_recommended_icon(self, slug, app_name, target=None):
        # Indexe les icônes système une seule fois, en arrière-plan, au lieu de
        # reparcourir tout /usr/share/icons pour chacune des 500 applications.
        if not hasattr(self, "_local_recommended_icon_index"):
            roots = (
                Path("/usr/share/icons"), Path("/usr/local/share/icons"),
                Path("/usr/share/pixmaps"), Path.home() / ".local/share/icons",
            )
            index = {}
            for root in roots:
                if not root.exists():
                    continue
                try:
                    for path in root.rglob("*.png"):
                        try:
                            if path.is_file() and path.stat().st_size > 100:
                                index.setdefault(path.stem.casefold(), path)
                        except OSError:
                            continue
                except OSError:
                    continue
            self._local_recommended_icon_index = index
        keys = [str(slug).casefold(),
                re.sub(r"[^a-z0-9]+", "-", app_name.casefold()).strip("-")]
        if target and not str(target).startswith(("http://", "https://")):
            keys.append(Path(str(target)).name.casefold())
        for key in keys:
            match = self._local_recommended_icon_index.get(key)
            if match:
                return match
        return None

    def ensure_recommended_logo(self, slug, app_name=None, target=None, kind=None):
        if not slug:
            return None
        cache = ICONS / ("recommended-" + slug + ".png")
        # Ne pas parcourir tout le système de fichiers pour chaque logo :
        # le cache est vérifié immédiatement, puis la source distante sur demande.
        if cache.is_file() and cache.stat().st_size > 100 and not (
                target and str(target).startswith(("https://", "http://"))):
            record_icon_audit(slug, "cache existant — origine non certifiée", check_icon_file(cache))
            return cache
        urls = self.recommended_logo_urls(slug, target)
        # Pour les services Web, essayer d'abord le favicon du domaine officiel.
        if target and str(target).startswith(("https://", "http://")):
            host = urllib.parse.urlparse(str(target)).hostname
            if host:
                official = ["https://www.google.com/s2/favicons?domain=" + host + "&sz=128",
                            "https://icon.horse/icon/" + host]
                urls = official + [url for url in urls if url not in official]
        for url in urls:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "Raspberry-Store/1.0"})
                with urllib.request.urlopen(request, timeout=3) as response:
                    data = response.read(2 * 1024 * 1024 + 1)
                if 100 < len(data) <= 2 * 1024 * 1024:
                    cache.write_bytes(data)
                    source = urllib.parse.urlparse(url).hostname or "source inconnue"
                    record_icon_audit(slug, source, check_icon_file(cache))
                    return cache
            except Exception:
                continue
        record_icon_audit(slug, "aucune icône trouvée", False)
        return None

    def load_recommended_logo(self, slug, label, fallback, app_name=None, target=None, kind=None):
        if not slug:
            return
        cache = ICONS / ("recommended-" + slug + ".png")
        if cache.is_file() and cache.stat().st_size > 100:
            self.show_recommended_logo(cache, label, fallback)
            return
        # Un seul worker traite les icônes : évite de lancer des centaines de threads.
        self._recommended_logo_queue.put((slug, label, fallback, app_name, target, kind))
        if not self._recommended_logo_worker_running:
            self._recommended_logo_worker_running = True
            threading.Thread(target=self._recommended_logo_worker, daemon=True).start()

    def _recommended_logo_worker(self):
        while True:
            try:
                job = self._recommended_logo_queue.get(timeout=1)
            except queue.Empty:
                self._recommended_logo_worker_running = False
                # Si une carte a été ajoutée entre-temps, relancer le worker.
                if not self._recommended_logo_queue.empty():
                    self._recommended_logo_worker_running = True
                    continue
                return
            slug, label, fallback, app_name, target, kind = job
            try:
                cache_path = self.ensure_recommended_logo(slug, app_name, target, kind)
                if cache_path:
                    try:
                        self.root.after(
                            0, lambda path=cache_path, widget=label, text=fallback:
                            self.show_recommended_logo(path, widget, text))
                    except tk.TclError:
                        return
            finally:
                self._recommended_logo_queue.task_done()

    def show_recommended_logo(self, path, label, fallback):
        try:
            photo = tk.PhotoImage(file=str(path))
            factor = max(1, (photo.width() + 47) // 48, (photo.height() + 47) // 48)
            if factor > 1:
                photo = photo.subsample(factor, factor)
            label.configure(image=photo, text="")
            self.recommended_images.append(photo)
        except Exception:
            label.configure(text=fallback)

    def create_google_webapp_shortcut(self, app_name, url, icon, chromium):
        slug = re.sub(r"[^a-z0-9-]+", "-", icon.lower()).strip("-") or "google-app"
        profile = Path.home() / ".config" / "raspberry-store-webapps" / slug
        profile.parent.mkdir(parents=True, exist_ok=True)
        applications = Path.home() / ".local" / "share" / "applications"
        # Télécharge le logo de l'application avant de créer le raccourci.
        cached_icon = self.ensure_recommended_logo(slug)
        icon_value = str(cached_icon) if cached_icon else icon
        applications.mkdir(parents=True, exist_ok=True)
        wm_class = "RaspberryStore-" + slug

        def desktop_escape(value):
            return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")

        bluetooth_flag = " --enable-experimental-web-platform-features" if slug == "pybricks-ev3" else ""
        command = (f'"{desktop_escape(chromium)}"{bluetooth_flag} --app="{desktop_escape(url)}" '
                   f'--user-data-dir="{desktop_escape(profile)}" '
                   f'--class="{wm_class}" --name="{wm_class}"')
        content = (
            "[Desktop Entry]\n"
            "Version=1.0\n"
            "Type=Application\n"
            f"Name={app_name}\n"
            f"Exec={command}\n"
            f"Icon={icon_value}\n"
            f"StartupWMClass={wm_class}\n"
            "Terminal=false\n"
            "Categories=Network;WebBrowser;\n"
            "StartupNotify=true\n"
        )
        filename = "raspberry-store-" + slug + ".desktop"
        desktop_shortcut_path = DESKTOP / filename
        menu_shortcut_path = applications / filename
        for destination in (desktop_shortcut_path, menu_shortcut_path):
            destination.write_text(content, encoding="utf-8")
            destination.chmod(0o755)
        return desktop_shortcut_path

    def create_recommended_desktop_shortcut(self, app_name, package):
        # Essaie d'abord de réutiliser le lanceur fourni par le paquet.
        system_apps = Path("/usr/share/applications")
        candidates = []
        if system_apps.exists():
            for launcher in system_apps.glob("*.desktop"):
                stem = launcher.stem.lower()
                package_key = package.lower().replace("-", "")
                if package_key and package_key in stem.replace("-", ""):
                    candidates.append(launcher)
        if candidates:
            candidates.sort(key=lambda item: (len(item.name), item.name.lower()))
            source = candidates[0]
            destination = DESKTOP / ("Raspberry-Store-" + package + ".desktop")
            shutil.copy2(source, destination)
            destination.chmod(0o755)
            return destination

        # Certains paquets (par exemple htop) n'ont pas de lanceur graphique.
        commands = {
            "nextcloud-desktop": ("nextcloud", "applications-internet", False),
            "inkscape": ("inkscape", "org.inkscape.Inkscape", False),
            "kodi": ("kodi", "kodi", False),
            "kicad": ("kicad", "kicad", False),
            "evince": ("evince", "org.gnome.Evince", False),
            "file-roller": ("file-roller", "org.gnome.FileRoller", False),
            "meld": ("meld", "meld", False),
            "mousepad": ("mousepad", "accessories-text-editor", False),
            "galculator": ("galculator", "accessories-calculator", False),
            "shotwell": ("shotwell", "shotwell", False),
            "vlc": ("vlc", "vlc", False),
            "libreoffice": ("libreoffice", "libreoffice-startcenter", False),
            "thonny": ("thonny", "thonny", False),
            "audacity": ("audacity", "audacity", False),
            "filezilla": ("filezilla", "filezilla", False),
            "gimp": ("gimp", "gimp", False),
            "gparted": ("pkexec gparted", "gparted", False),
            "keepassxc": ("keepassxc", "keepassxc", False),
            "remmina": ("remmina", "remmina", False),
            "htop": ("x-terminal-emulator -e htop", "utilities-system-monitor", False),
            "geany": ("geany", "geany", False),
            "synaptic": ("pkexec synaptic", "synaptic", False),
        }
        command, icon, terminal = commands.get(
            package, (package, "applications-internet", False))
        shortcut = DESKTOP / ("Raspberry-Store-" + package + ".desktop")
        content = f'''[Desktop Entry]
Type=Application
Name={app_name}
Exec={command}
Icon={icon}
Terminal={"true" if terminal else "false"}
Categories=Utility;
'''
        shortcut.write_text(content, encoding="utf-8")
        shortcut.chmod(0o755)
        return shortcut


    def install_pyscrlink(self):
        if not shutil.which("apt") or not shutil.which("pkexec"):
            messagebox.showerror(
                "Installation indisponible",
                "Scratch Link pour Linux nécessite apt et pkexec sur Raspberry Pi OS.")
            return
        if not messagebox.askyesno(
                "Installer Scratch Link pour Linux",
                "Raspberry Store va installer les outils Bluetooth et de compilation, "
                "puis Pyscrlink dans un environnement Python isolé.\n\n"
                "Une permission Bluetooth spécifique sera attribuée à son composant "
                "bluepy-helper pour permettre la détection BLE.\n\n"
                "Cette version communautaire n'est pas officielle et son fonctionnement "
                "dépend du Raspberry Pi, du navigateur et de l'appareil connecté. Continuer ?"):
            return
        try:
            self.install_status.config(text="Préparation des composants Bluetooth…", fg="#777777")
            self.root.update_idletasks()
            update = subprocess.run(["pkexec", "apt", "update"], check=False)
            if update.returncode != 0:
                raise RuntimeError("La mise à jour des dépôts APT a échoué ou a été annulée.")
            packages = [
                "bluez", "libbluetooth-dev", "libglib2.0-dev",
                "libcap2-bin", "libnss3-tools", "build-essential",
                "python3-dev", "python3-venv"
            ]
            install = subprocess.run(
                ["pkexec", "apt", "install", "-y"] + packages, check=False)
            if install.returncode != 0:
                raise RuntimeError("L'installation des dépendances système a échoué ou a été annulée.")

            base = Path.home() / "Raspberry-Store"
            base.mkdir(parents=True, exist_ok=True)
            venv = base / "pyscrlink-venv"
            if not (venv / "bin" / "python").exists():
                created = subprocess.run(
                    [shutil.which("python3") or "python3", "-m", "venv", str(venv)],
                    check=False)
                if created.returncode != 0:
                    raise RuntimeError("Impossible de créer l'environnement Python isolé.")
            pip = venv / "bin" / "pip"
            self.install_status.config(text="Téléchargement et installation de Pyscrlink…", fg="#777777")
            self.root.update_idletasks()
            installed = subprocess.run(
                [str(pip), "install", "--upgrade", "pyscrlink==0.2.8", "websockets<12", "pyOpenSSL==25.3.0"],
                check=False)
            if installed.returncode != 0:
                raise RuntimeError(
                    "Pyscrlink n'a pas pu être installé. Vérifie la connexion et les dépendances Python.")

            helpers = list(venv.rglob("bluepy-helper"))
            if not helpers:
                raise RuntimeError("Le composant Bluetooth bluepy-helper est introuvable après installation.")
            setcap = shutil.which("setcap") or "/usr/sbin/setcap"
            permission = subprocess.run(
                ["pkexec", setcap, "cap_net_raw,cap_net_admin+eip", str(helpers[0])],
                check=False)
            if permission.returncode != 0:
                raise RuntimeError("La configuration des permissions Bluetooth a échoué ou a été annulée.")

            manager = base / "scratch-link-manager.py"
            manager.write_text(scratch_link_manager_code(), encoding="utf-8")
            manager.chmod(0o755)
            shortcut = DESKTOP / "Scratch-Link.desktop"
            shortcut.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Scratch Link\n"
                f'Exec=python3 "{manager}"\n'
                "Icon=applications-bluetooth\n"
                "Terminal=false\n"
                "Categories=Education;\n",
                encoding="utf-8")
            shortcut.chmod(0o755)
            self.install_status.config(text="Scratch Link installé", fg="#16833b")
            messagebox.showinfo(
                "Scratch Link installé",
                "Pyscrlink est installé et son raccourci a été ajouté au bureau.\n\n"
                "Ouvre « Scratch Link », clique sur Démarrer, puis ouvre Scratch dans Firefox ou Chromium. "
                "La connexion dépend d'un appareil Bluetooth LE compatible.\n\n"
                "Si le service s'arrête au démarrage, consulte son journal depuis la fenêtre Scratch Link.")
        except Exception as error:
            self.install_status.config(text="Installation de Scratch Link échouée", fg="#e52535")
            messagebox.showerror("Installation de Scratch Link", str(error))

    def install_ev3_blocs(self):
        """Télécharge puis installe EV3 Blocs depuis le dépôt officiel Motamii."""
        url = "https://github.com/esteduo77/legoEV3-pi/raw/refs/heads/main/ev3-blocs.zip"
        if not messagebox.askyesno(
                "Installer EV3 Blocs",
                "Le paquet EV3 Blocs va être téléchargé depuis GitHub puis installé dans ton espace utilisateur. "
                "L'installateur demandera une autorisation administrateur uniquement pour ajouter la règle "
                "d'accès USB à la brique EV3. La connexion Bluetooth nécessite un appairage préalable. Continuer ?"):
            return
        terminal = shutil.which("lxterminal") or shutil.which("x-terminal-emulator")
        if not terminal:
            messagebox.showerror("Terminal introuvable", "Aucun terminal graphique n'a été trouvé.")
            return
        staging = BASE / "ev3-blocs-source"
        archive = BASE / "ev3-blocs-download.zip"
        try:
            import urllib.request
            staging.mkdir(parents=True, exist_ok=True)
            request = urllib.request.Request(url, headers={"User-Agent": "Raspberry-Store"})
            with urllib.request.urlopen(request, timeout=30) as response, archive.open("wb") as target:
                shutil.copyfileobj(response, target)
            if archive.stat().st_size > 8 * 1024 * 1024 or not zipfile.is_zipfile(archive):
                raise ValueError("Le paquet téléchargé est invalide ou dépasse 8 Mo.")
            total = 0
            with zipfile.ZipFile(archive) as z:
                members = [m for m in z.infolist() if not m.is_dir()]
                if len(members) > 80:
                    raise ValueError("Le paquet contient trop de fichiers.")
                for member in members:
                    rel = PurePosixPath(member.filename)
                    if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] != "ev3-blocs":
                        raise ValueError("Chemin inattendu dans le paquet : " + member.filename)
                    total += member.file_size
                    if total > 8 * 1024 * 1024:
                        raise ValueError("Le paquet décompressé dépasse 8 Mo.")
                for member in members:
                    rel = PurePosixPath(member.filename)
                    destination = staging.joinpath(*rel.parts)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(member) as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target)
            source_dir = staging / "ev3-blocs"
            required = [source_dir / "install.sh", source_dir / "server.py",
                        source_dir / "ev3.py", source_dir / "web" / "index.html"]
            if not all(p.is_file() for p in required):
                raise ValueError("Le paquet ne contient pas tous les fichiers indispensables.")

            # Convertit le lanceur du paquet en véritable fenêtre de bureau intégrée.
            server_file = source_dir / "server.py"
            server_source = server_file.read_text(encoding="utf-8")
            main_start = server_source.find("def main():")
            main_end = server_source.find('\nif __name__ == "__main__":', main_start)
            if main_start < 0 or main_end < 0:
                raise ValueError("Le point d'entrée de EV3 Blocs est introuvable.")
            desktop_main = '''def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--sans-navigateur", action="store_true")
    o = p.parse_args()

    try:
        import webview
    except ImportError as error:
        raise RuntimeError(
            "Le composant de fenêtre intégrée pywebview manque. "
            "Réinstalle EV3 Blocs depuis Raspberry Store."
        ) from error

    url = f"http://127.0.0.1:{o.port}/"
    try:
        serveur = ThreadingHTTPServer(("127.0.0.1", o.port), Gestionnaire)
    except OSError as error:
        raise RuntimeError(
            "EV3 Blocs est déjà ouvert ou le port local est occupé."
        ) from error

    threading.Thread(target=surveiller, daemon=True).start()
    server_thread = threading.Thread(target=serveur.serve_forever, daemon=True)
    server_thread.start()
    try:
        webview.create_window(
            "EV3 Blocs — LEGO Mindstorms",
            url,
            width=1200,
            height=800,
            min_size=(900, 600),
            text_select=True,
        )
        webview.start(debug=False)
    finally:
        serveur.shutdown()
        serveur.server_close()
        deconnecter()
'''
            server_file.write_text(
                server_source[:main_start] + desktop_main + server_source[main_end:],
                encoding="utf-8",
            )

            # Prépare pywebview et retire l'ouverture dans un terminal au lancement.
            installer_file = source_dir / "install.sh"
            installer_source = installer_file.read_text(encoding="utf-8")
            dependency_block = (
                '\n# Fenêtre de bureau intégrée (sans navigateur externe).\n'
                'if ! python3 -c "import webview" >/dev/null 2>&1; then\n'
                '  echo "Installation du composant de fenêtre EV3 Blocs…"\n'
                '  sudo apt-get update\n'
                '  sudo apt-get install -y python3-webview\n'
                'fi\n'
            )
            if "python3-webview" not in installer_source:
                marker = 'SRC=$(cd "$(dirname "$0")" && pwd)\n'
                if marker not in installer_source:
                    raise ValueError("L'installateur EV3 Blocs a un format inattendu.")
                installer_source = installer_source.replace(
                    marker, marker + dependency_block, 1
                )
            installer_source = installer_source.replace("Terminal=true", "Terminal=false")
            if "StartupNotify=true" not in installer_source:
                installer_source = installer_source.replace(
                    "Terminal=false\n",
                    "Terminal=false\nStartupNotify=true\n",
                    1,
                )
            installer_file.write_text(installer_source, encoding="utf-8")

            import shlex
            command = (
                "cd " + shlex.quote(str(source_dir)) + " && sh install.sh; "
                "status=$?; echo; "
                "if [ $status -eq 0 ]; then echo 'EV3 Blocs est installé. Ouvre-le depuis le menu.'; "
                "else echo 'Installation interrompue ou en erreur.'; fi; read -r _"
            )
            subprocess.Popen([terminal, "-e", "bash", "-lc", command])
            messagebox.showinfo(
                "Installation lancée",
                "Le paquet EV3 Blocs a été téléchargé. L'installation est ouverte dans un terminal. "
                "Garde la fenêtre ouverte et valide la demande d'autorisation USB si tu souhaites utiliser le câble.")
        except Exception as error:
            try:
                archive.unlink(missing_ok=True)
            except Exception:
                pass
            messagebox.showerror("Installation impossible", str(error))

    def install_mini_ia(self):
        """Télécharge les sources Mini IA du dépôt puis ouvre l'installateur dans un terminal."""
        if not messagebox.askyesno(
                "Installer Mini IA locale",
                "Cette application télécharge un modèle d'environ 0,5 Go et compile llama.cpp. "
                "L'installation peut durer plus de 30 minutes sur Raspberry Pi 4 et utilise "
                "plusieurs Go d'espace disque.\n\n"
                "Le serveur sera limité à 127.0.0.1 : il ne sera pas accessible aux autres appareils "
                "du réseau. Continuer ?"):
            return
        terminal = shutil.which("lxterminal") or shutil.which("x-terminal-emulator")
        if not terminal:
            messagebox.showerror(
                "Terminal introuvable",
                "Aucun terminal graphique n'a été trouvé. Vérifie que Raspberry Pi OS Desktop est installé.")
            return
        staging = BASE / "mini-ia-installer"
        try:
            (staging / "web").mkdir(parents=True, exist_ok=True)
            base_url = "https://raw.githubusercontent.com/esteduo77/raspberry-store/main/mini-ia/"
            downloads = {
                "install.sh": base_url + "install.sh",
                "chat.py": base_url + "chat.py",
                "web/index.html": base_url + "web/index.html",
            }
            for relative, url in downloads.items():
                request = urllib.request.Request(url, headers={"User-Agent": "Raspberry-Store"})
                with urllib.request.urlopen(request, timeout=30) as response:
                    data = response.read(2 * 1024 * 1024 + 1)
                if not data or len(data) > 2 * 1024 * 1024:
                    raise RuntimeError("Fichier d'installation invalide : " + relative)
                destination = staging / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
            installer = staging / "install.sh"
            installer.chmod(0o755)
            import shlex
            command = (
                "cd " + shlex.quote(str(staging)) + " && ./install.sh; "
                "status=$?; echo; "
                "if [ $status -eq 0 ]; then "
                "echo 'Mini IA est installée. Appuie sur Entrée pour fermer.'; "
                "else echo 'Installation interrompue ou en erreur. Consulte les messages ci-dessus.'; fi; "
                "read -r _"
            )
            subprocess.Popen([terminal, "-e", "bash", "-lc", command])
            messagebox.showinfo(
                "Installation lancée",
                "L'installation de Mini IA a été ouverte dans un terminal. "
                "Garde cette fenêtre ouverte jusqu'à la fin.\n\n"
                "Après installation, ouvre http://127.0.0.1:8080 sur le Raspberry Pi.")
        except Exception as error:
            messagebox.showerror("Installation impossible", str(error))

    def install_recommended(self, index=None):
        if index is None:
            messagebox.showinfo("Raspberry Store", "Choisis une application dans les cartes.")
            return
        app_name, description, kind, target, logo = self.recommended_apps[index]
        if kind == "pyscrlink":
            self.install_pyscrlink()
            return
        if kind == "ev3_blocs":
            self.install_ev3_blocs()
            return
        if kind == "mini_ia":
            self.install_mini_ia()
            return
        if kind == "community":
            messagebox.showinfo(
                "Scratch Link pour Linux",
                "Scratch ne fournit pas Scratch Link officiel pour Linux.\\n\\n"
                "Cette fiche ouvre Pyscrlink, une alternative communautaire non officielle. "
                "Elle peut fonctionner avec certains appareils Bluetooth LE, mais son installation "
                "demande une configuration manuelle et n’est pas garantie sur toutes les versions "
                "de Raspberry Pi OS.")
            try:
                webbrowser.open(target)
            except Exception as error:
                messagebox.showerror("Ouverture impossible", str(error))
            return
        if kind in ("google_webapp", "webapp"):
            chromium = shutil.which("chromium") or shutil.which("chromium-browser")
            if not chromium:
                messagebox.showerror(
                    "Chromium introuvable",
                    "Ces applications Google nécessitent Chromium. Installe-le depuis les dépôts "
                    "de Raspberry Pi OS, puis réessaie.")
                return
            try:
                self.create_google_webapp_shortcut(app_name, target, logo, chromium)
                profile = Path.home() / ".config" / "raspberry-store-webapps" / logo
                subprocess.Popen([chromium, "--app=" + target, "--user-data-dir=" + str(profile)])
                provider = "Google" if kind == "google_webapp" else app_name
                messagebox.showinfo(
                    "Application ajoutée",
                    app_name + " a été ajouté comme application Web indépendante.\\n\\n"
                    "Un raccourci a été créé sur le bureau et dans le menu des applications. "
                    "La connexion sera conservée dans son profil dédié.\\n\\n"
                    "Il s'agit du service Web officiel de " + provider + ", pas d'un paquet Linux natif.")
            except Exception as error:
                messagebox.showerror("Installation impossible", str(error))
            return
        if kind == "web":
            try:
                webbrowser.open(target)
            except Exception as error:
                messagebox.showerror("Ouverture impossible", str(error))
            return
        if kind == "local":
            address = simpledialog.askstring(
                "Home Assistant", "Adresse de ton serveur Home Assistant :",
                initialvalue="http://homeassistant.local:8123")
            if not address:
                return
            address = address.strip()
            if not address.startswith(("http://", "https://")):
                messagebox.showwarning("Adresse invalide",
                                       "L'adresse doit commencer par http:// ou https://.")
                return
            try:
                webbrowser.open(address)
            except Exception as error:
                messagebox.showerror("Ouverture impossible", str(error))
            return
        if kind == "flatpak":
            self.install_flatpak_recommended(app_name, target, logo)
            return
        if kind != "apt":
            messagebox.showerror("Raspberry Store", "Type d'application inconnu.")
            return
        if not shutil.which("apt") or not shutil.which("pkexec"):
            messagebox.showerror("Installation indisponible",
                                 "Cette installation nécessite apt et pkexec sur Raspberry Pi OS.")
            return
        if not messagebox.askyesno(
                "Confirmer l'installation",
                f"Installer {app_name} depuis les dépôts du système ?\n\n"
                "Le gestionnaire de paquets demandera l'autorisation administrateur."):
            return
        try:
            previous_version = installed_version(target)
            operation_started = time.monotonic()
            result = subprocess.run(
                ["pkexec", "apt", "install", "-y", target],
                capture_output=True, text=True, check=False)
            operation_duration = int((time.monotonic() - operation_started) * 1000)
            operation_status = "success" if result.returncode == 0 else "failed"
            record_operation(
                app_name, "install_apt", operation_status,
                "Installation APT terminée." if result.returncode == 0 else
                "Échec de l'installation APT.",
                app_id=target, source="apt", exit_code=result.returncode,
                duration_ms=operation_duration,
                stdout=result.stdout or "", stderr=result.stderr or "")
            if result.returncode == 0:
                new_version = installed_version(target)
                record_install(app_name, "apt", target, previous_version, new_version)
                shortcut = self.create_recommended_desktop_shortcut(app_name, target)
                messagebox.showinfo(
                    "Raspberry Store",
                    f"{app_name} a été installé.\\n\\n"
                    f"Un raccourci a été ajouté sur ton bureau :\\n{shortcut}")
            else:
                messagebox.showerror(
                    "Installation impossible",
                    f"L'installation de {app_name} a échoué ou a été annulée. "
                    "Vérifie la connexion et la disponibilité du paquet sur ta version de Raspberry Pi OS.")
        except Exception as error:
            messagebox.showerror("Erreur", str(error))

    def install_flatpak_recommended(self, app_name, app_id, logo):
        if not messagebox.askyesno(
                "Installer " + app_name,
                "Raspberry Store va installer Flatpak si nécessaire, ajouter le dépôt officiel Flathub "
                "pour cet utilisateur, puis installer " + app_name + ".\n\n"
                "L'application sera installée comme un vrai logiciel de bureau, avec son propre lanceur. "
                "Continuer ?"):
            return
        try:
            flatpak = shutil.which("flatpak")
            if not flatpak:
                apt = shutil.which("apt")
                pkexec = shutil.which("pkexec")
                if not apt or not pkexec:
                    raise RuntimeError(
                        "Flatpak n'est pas installé et apt/pkexec est indisponible pour l'ajouter.")
                installed = subprocess.run(
                    [pkexec, apt, "install", "-y", "flatpak"], check=False, timeout=600)
                if installed.returncode != 0:
                    raise RuntimeError("L'installation de Flatpak a échoué ou a été annulée.")
                flatpak = shutil.which("flatpak")
                if not flatpak:
                    raise RuntimeError("Flatpak a été installé mais sa commande reste introuvable.")

            remote = subprocess.run(
                [flatpak, "--user", "remote-add", "--if-not-exists", "flathub",
                 "https://flathub.org/repo/flathub.flatpakrepo"],
                capture_output=True, text=True, check=False, timeout=120)
            if remote.returncode != 0:
                raise RuntimeError(remote.stderr.strip() or "Impossible d'ajouter Flathub.")

            self.install_status.config(text="Installation de " + app_name + "…", fg="#777777")
            operation_started = time.monotonic()
            result = subprocess.run(
                [flatpak, "--user", "install", "--noninteractive", "-y", "flathub", app_id],
                capture_output=True, text=True, check=False, timeout=900)
            record_operation(
                app_name, "install_flatpak",
                "success" if result.returncode == 0 else "failed",
                "Installation Flatpak terminée." if result.returncode == 0 else
                "Échec de l'installation Flatpak.",
                app_id=app_id, source="flathub", exit_code=result.returncode,
                duration_ms=int((time.monotonic() - operation_started) * 1000),
                stdout=result.stdout or "", stderr=result.stderr or "")
            if result.returncode != 0:
                raise RuntimeError(
                    result.stderr.strip() or result.stdout.strip() or
                    "Flatpak n'a pas pu installer l'application.")

            cached_icon = self.ensure_recommended_logo(logo)
            icon_value = str(cached_icon) if cached_icon else logo
            wm_class = app_id
            content = (
                "[Desktop Entry]\n"
                "Version=1.0\n"
                "Type=Application\n"
                f"Name={app_name}\n"
                f"Exec=flatpak run {app_id}\n"
                f"Icon={icon_value}\n"
                f"StartupWMClass={wm_class}\n"
                "Terminal=false\n"
                "Categories=Utility;\n"
            )
            filename = "raspberry-store-" + logo + ".desktop"
            applications = Path.home() / ".local" / "share" / "applications"
            applications.mkdir(parents=True, exist_ok=True)
            shortcuts = [DESKTOP / filename, applications / filename]
            for shortcut in shortcuts:
                shortcut.write_text(content, encoding="utf-8")
                shortcut.chmod(0o755)
            self.install_status.config(text=app_name + " installé", fg="#16833b")
            messagebox.showinfo(
                "Installation terminée",
                app_name + " a été installé depuis Flathub.\n\n"
                "Un raccourci avec son icône a été créé sur le bureau et dans le menu des applications.")
        except Exception as error:
            self.install_status.config(text="Installation de " + app_name + " échouée", fg="#e52535")
            messagebox.showerror("Installation impossible", str(error))


    def build_compatibility_tab(self):
        p = self.compatibility_tab
        self.title(p, "Diagnostic du catalogue sur ce Raspberry Pi")
        tk.Label(
            p, text="Vérifie les dépôts APT de cette machine, l'architecture et l'historique local.",
            bg="white", fg="#555555", font=("Arial", 10), wraplength=700
        ).pack(pady=(4, 8))
        actions = tk.Frame(p, bg="white")
        actions.pack(fill="x", padx=14, pady=6)
        tk.Button(actions, text="Analyser les applications", command=self.refresh_compatibility,
                  bg="#e52535", fg="white", relief="flat",
                  font=("Arial", 10, "bold"), padx=12, pady=8).pack(side="left", padx=4)
        tk.Button(actions, text="Installer Wine", command=self.install_wine_component,
                  font=("Arial", 9, "bold"), padx=10, pady=8).pack(side="left", padx=4)
        tk.Button(actions, text="Désinstaller la sélection", command=self.remove_selected_catalog_apps,
                  font=("Arial", 9), padx=8, pady=8).pack(side="left", padx=4)
        tk.Button(actions, text="Restaurer la version précédente", command=self.rollback_selected_catalog_app,
                  font=("Arial", 9), padx=8, pady=8).pack(side="left", padx=4)
        tk.Button(actions, text="Vérifier les icônes", command=self.audit_catalog_icons,
                  font=("Arial", 9), padx=8, pady=8).pack(side="left", padx=4)
        tk.Button(actions, text="Historique", command=self.show_app_history,
                  font=("Arial", 9), padx=8, pady=8).pack(side="left", padx=4)
        tk.Button(actions, text="Analyser un binaire ELF", command=self.inspect_selected_elf,
                  font=("Arial", 9), padx=8, pady=8).pack(side="left", padx=4)
        self.compatibility_list = tk.Listbox(p, height=18, font=("Arial", 9),
                                             selectmode=tk.EXTENDED, exportselection=False)
        self.compatibility_list.pack(fill="both", expand=True, padx=14, pady=8)
        self.compatibility_entries = []
        self.compatibility_status = tk.Label(
            p, text="L'analyse se fait sur ce Raspberry Pi, pas sur un modèle théorique.",
            bg="white", fg="#666666", font=("Arial", 9), wraplength=700)
        self.compatibility_status.pack(pady=(0, 8))
        self.refresh_compatibility()

    def install_wine_component(self):
        """Lance l'installation de Wine depuis les dépôts APT configurés."""
        try:
            from windows_apps import install_wine
        except ImportError:
            messagebox.showerror(
                "Module Wine manquant",
                "Le module windows_apps.py est absent. Mets d'abord Raspberry Store à jour.")
            return
        install_wine(self.root)

    def refresh_compatibility(self):
        if not hasattr(self, "compatibility_list"):
            return
        self.compatibility_list.delete(0, tk.END)
        self.compatibility_entries = []
        self.compatibility_status.config(text="Analyse des dépôts et de l'architecture…")
        apps = list(self.recommended_apps)
        def worker():
            results = []
            profile = system_profile()
            for name, description, kind, target, logo in apps:
                result = audit_app(name, kind, target)
                result["system_profile"] = profile
                declared = assess_declared_compatibility(
                    getattr(self, "community_compatibility_metadata", {}).get(name.casefold(), {}),
                    profile)
                if declared["status"] == "incompatible":
                    result.update(declared)
                elif declared["status"] == "declared-compatible" and result["status"] == "unknown":
                    result.update(declared)
                elif declared["status"] == "declared-compatible":
                    result["declared_compatibility"] = declared
                if kind == "apt":
                    result["installed"] = is_apt_installed(target)
                elif kind == "flatpak":
                    result["installed"] = is_flatpak_installed(target)
                elif kind in ("webapp", "google_webapp"):
                    shortcut = DESKTOP / ("raspberry-store-" + logo + ".desktop")
                    result["installed"] = shortcut.is_file()
                results.append((name, kind, target, logo, result))
            def finish():
                self.compatibility_list.delete(0, tk.END)
                self.compatibility_entries = results
                counts = {"repo": 0, "unknown": 0, "incompatible": 0,
                          "declared-compatible": 0}
                for name, kind, target, logo, result in results:
                    counts[result["status"]] = counts.get(result["status"], 0) + 1
                    if "installed" in result:
                        installed_state = "Installée" if result["installed"] else "Non installée"
                    else:
                        installed_state = "État local non suivi"
                    self.compatibility_list.insert(
                        tk.END, "{}  •  {}  •  {} — {}".format(installed_state, result["label"], name, result["detail"]))
                self.compatibility_status.config(
                    text=f"Analyse terminée : {counts['repo']} disponibles selon les dépôts, "
                         f"{counts['unknown']} non vérifiées, "
                         f"{counts['declared-compatible']} conformes aux contraintes déclarées, "
                         f"{counts['incompatible']} incompatibles. "
                         f" Système : {profile.get('os_name', 'Linux')} · "
                         f"architecture : {profile.get('architecture', 'inconnue')}. "
                         "La présence dans APT ne prouve pas que l'application se lance correctement.")
            try:
                self.root.after(0, finish)
            except tk.TclError:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def inspect_selected_elf(self):
        """Analyse un fichier choisi sans jamais l'exécuter."""
        filename = filedialog.askopenfilename(
            title="Choisir un binaire ELF à analyser",
            filetypes=[("Tous les fichiers", "*")])
        if not filename:
            return
        result = inspect_elf_dependencies(filename)
        lines = [
            result["label"],
            "Fichier : " + result["path"],
            "Architecture ELF : " + (result.get("architecture") or "non déterminée"),
        ]
        if result.get("needed"):
            lines.append("Bibliothèques demandées : " + ", ".join(result["needed"]))
        if result.get("missing"):
            lines.append("Bibliothèques absentes du cache : " + ", ".join(result["missing"]))
        if result.get("detail"):
            lines.append(result["detail"])
        lines.append(
            "Analyse statique uniquement : aucun code du fichier n'a été exécuté. "
            "Les chargements dynamiques effectués par l'application et les bibliothèques "
            "fournies dans ses propres dossiers ne sont pas tous détectables.")
        messagebox.showinfo("Diagnostic des dépendances ELF", "\\n\\n".join(lines))

    def show_app_history(self):
        entries = read_history()
        if not entries:
            messagebox.showinfo("Historique", "Aucune installation ou mise à jour APT suivie pour le moment.")
            return
        lines = []
        for item in entries[-30:][::-1]:
            stamp = time.strftime("%d/%m/%Y %H:%M", time.localtime(item.get("timestamp", 0)))
            previous = item.get("previous_version") or "—"
            current = item.get("installed_version") or "—"
            lines.append(f"{stamp} • {item.get('action', 'action')} • {item.get('name', item.get('target', 'App'))} • {previous} → {current}")
        messagebox.showinfo("Historique des versions", "\n".join(lines))

    def audit_catalog_icons(self):
        self.compatibility_status.config(text="Vérification des icônes : sources locales et domaines officiels…")
        apps = list(self.recommended_apps)
        def worker():
            available = 0
            missing = []
            for name, description, kind, target, logo in apps:
                path = self.ensure_recommended_logo(logo, name, target, kind)
                if path and check_icon_file(path):
                    available += 1
                else:
                    missing.append(name)
            audit = read_icon_audit()
            official = sum(1 for item in audit.values()
                           if "google.com" in item.get("source", "")
                           or "icon.horse" in item.get("source", "")
                           or item.get("source") == "icône locale du système")
            def finish():
                self.compatibility_status.config(
                    text=f"Contrôle terminé : {available}/{len(apps)} icônes présentes. "
                         f"{official} sources locales ou domaines de favicon reconnus; "
                         f"{len(missing)} icônes absentes. Les autres images peuvent provenir du catalogue communautaire; "
                         "une image est présente, mais son identité officielle reste à confirmer.")
                if missing:
                    messagebox.showwarning("Icônes manquantes",
                                           "Icône introuvable pour : " + ", ".join(missing[:12]))
            try:
                self.root.after(0, finish)
            except tk.TclError:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def remove_selected_catalog_app(self):
        selection = self.compatibility_list.curselection()
        if not selection:
            messagebox.showinfo("Raspberry Store", "Sélectionne une application.")
            return
        name, kind, target, logo, result = self.compatibility_entries[selection[0]]
        if kind == "webapp" or kind == "google_webapp":
            if not messagebox.askyesno("Retirer " + name,
                                       "Supprimer les raccourcis Raspberry Store de cette application Web ? Le profil Chromium et les données de connexion seront conservés."):
                return
            slug = re.sub(r"[^a-z0-9-]+", "-", logo.lower()).strip("-")
            filename = "raspberry-store-" + slug + ".desktop"
            for folder in (DESKTOP, Path.home() / ".local" / "share" / "applications"):
                (folder / filename).unlink(missing_ok=True)
            messagebox.showinfo("Raspberry Store", "Les raccourcis ont été retirés. Les données Chromium sont conservées.")
            return
        if kind == "flatpak":
            if not messagebox.askyesno("Désinstaller " + name,
                                       "Désinstaller cette application Flatpak pour cet utilisateur ?"):
                return
            try:
                started = time.monotonic()
                result = subprocess.run(
                    ["flatpak", "uninstall", "--user", "-y", target],
                    capture_output=True, text=True, check=False, timeout=900)
                record_operation(
                    name, "uninstall",
                    "success" if result.returncode == 0 else "failed",
                    "Désinstallation Flatpak terminée." if result.returncode == 0
                    else "La désinstallation Flatpak a échoué ou a été annulée.",
                    source="flatpak", exit_code=result.returncode,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    stdout=result.stdout, stderr=result.stderr)
                if result.returncode != 0:
                    raise RuntimeError(
                        (result.stderr or result.stdout or
                         "La désinstallation Flatpak a échoué ou a été annulée.")[-1800:])
                filename = "raspberry-store-" + logo + ".desktop"
                for folder in (DESKTOP, Path.home() / ".local" / "share" / "applications"):
                    (folder / filename).unlink(missing_ok=True)
                messagebox.showinfo("Raspberry Store", name + " a été désinstallé.")
                self.refresh_compatibility()
            except Exception as error:
                messagebox.showerror("Désinstallation impossible", str(error))
            return
        if kind != "apt":
            messagebox.showinfo("Désinstallation",
                                "Cet installateur spécial ne possède pas encore de procédure de retrait automatisée.")
            return
        if not messagebox.askyesno("Désinstaller " + name,
                                   "Retirer le paquet " + target + " ? Les dépendances devenues inutiles ne seront pas supprimées automatiquement."):
            return
        try:
            uninstall_apt(target)
            messagebox.showinfo("Raspberry Store", name + " a été désinstallé.")
            self.refresh_compatibility()
        except Exception as error:
            messagebox.showerror("Désinstallation impossible", str(error))

    def remove_selected_catalog_apps(self):
        selections = list(self.compatibility_list.curselection())
        if not selections:
            messagebox.showinfo("Raspberry Store", "Sélectionne une ou plusieurs applications.")
            return
        selected = [self.compatibility_entries[index] for index in selections]
        names = [entry[0] for entry in selected]
        preview = "\n".join(names[:12]) + ("\n…" if len(names) > 12 else "")
        if not messagebox.askyesno(
                "Confirmer la désinstallation",
                "Retirer les éléments sélectionnés ?\n\n" + preview +
                "\n\nLes données personnelles des applications Web seront conservées."):
            return
        completed = []
        skipped = []
        errors = []
        for name, kind, target, logo, result_info in selected:
            started = time.monotonic()
            stdout = ""
            stderr = ""
            exit_code = None
            try:
                if kind == "apt":
                    uninstall_apt(target)
                elif kind == "flatpak":
                    result = subprocess.run(
                        ["flatpak", "uninstall", "--user", "-y", target],
                        capture_output=True, text=True, check=False, timeout=900)
                    stdout, stderr, exit_code = result.stdout, result.stderr, result.returncode
                    if result.returncode != 0:
                        raise RuntimeError(
                            (result.stderr or "La désinstallation Flatpak a échoué.")[-1800:])
                elif kind in ("webapp", "google_webapp"):
                    slug = re.sub(r"[^a-z0-9-]+", "-", logo.lower()).strip("-")
                    filename = "raspberry-store-" + slug + ".desktop"
                    for folder in (DESKTOP, Path.home() / ".local" / "share" / "applications"):
                        (folder / filename).unlink(missing_ok=True)
                else:
                    skipped.append(name + " (retrait automatique non disponible)")
                    continue
                record_operation(
                    name, "uninstall", "success", "Retrait terminé.",
                    source=kind, exit_code=exit_code,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    stdout=stdout, stderr=stderr)
                completed.append(name)
            except Exception as error:
                record_operation(
                    name, "uninstall", "failed", str(error), source=kind,
                    exit_code=exit_code,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    stdout=stdout, stderr=stderr or str(error))
                errors.append(name + " : " + str(error))
        self.refresh_compatibility()
        summary = f"{len(completed)} élément(s) retiré(s)."
        if skipped:
            summary += "\nNon pris en charge : " + ", ".join(skipped[:5])
        if errors:
            summary += "\nErreurs : " + " ; ".join(errors[:3])
        messagebox.showinfo("Désinstallation groupée", summary)
    def rollback_selected_catalog_app(self):
        selection = self.compatibility_list.curselection()
        if not selection:
            messagebox.showinfo("Raspberry Store", "Sélectionne une application.")
            return
        name, kind, target, logo, result = self.compatibility_entries[selection[0]]
        entries = [item for item in read_history()
                   if item.get("kind") == "apt" and item.get("target") == target
                   and item.get("action") in ("install", "update") and item.get("previous_version")]
        if not entries:
            messagebox.showinfo("Restauration indisponible",
                                "Aucune version précédente n'a été enregistrée par Raspberry Store pour cette application.")
            return
        previous = entries[-1]["previous_version"]
        if not messagebox.askyesno("Restaurer " + name,
                                   "Tenter de réinstaller la version précédente " + previous + " ? "
                                   "Elle doit encore être disponible dans les dépôts configurés."):
            return
        try:
            rollback_apt(target, previous)
            messagebox.showinfo("Raspberry Store", "La restauration de " + name + " est terminée.")
            self.refresh_compatibility()
        except Exception as error:
            messagebox.showerror("Restauration impossible", str(error))

    def build_updates_tab(self):
        p = self.updates_tab
        self.title(p, "Mises à jour disponibles")
        tk.Label(
            p, text="Vérifie les mises à jour APT, Flatpak et GitHub.",
            bg="white", fg="#555555", font=("Arial", 10)).pack(pady=5)
        self.update_list = tk.Listbox(
            p, height=12, font=("Arial", 10), selectmode=tk.SINGLE,
            exportselection=False, relief="solid", bd=1)
        self.update_list.pack(fill="both", expand=True, padx=25, pady=12)
        buttons = tk.Frame(p, bg="white")
        buttons.pack(pady=10)
        tk.Button(
            buttons, text="Vérifier les mises à jour", command=self.check_updates,
            bg="#e52535", fg="white", relief="flat",
            font=("Arial", 10, "bold"), padx=14, pady=10).pack(side="left", padx=5)
        tk.Button(
            buttons, text="Mettre à jour la sélection", command=self.update_selected,
            font=("Arial", 10), padx=12, pady=10).pack(side="left", padx=5)
        self.update_status = tk.Label(
            p, text="Sources vérifiées : dépôts APT, Flatpak et dépôts GitHub associés.",
            bg="white", fg="#777777", font=("Arial", 9), wraplength=560)
        self.update_status.pack(pady=(0, 12))
        self.update_entries = []

    def check_updates(self):
        self.update_list.delete(0, tk.END)
        self.update_entries = []
        errors = []

        # APT : recherche les mises à jour de tous les paquets du système.
        if shutil.which("apt"):
            try:
                result = subprocess.run(
                    ["apt", "list", "--upgradable"],
                    capture_output=True, text=True, check=False,
                    env={**__import__("os").environ, "LC_ALL": "C"},
                    timeout=90)
                if result.returncode == 0:
                    for line in result.stdout.splitlines():
                        line = line.strip()
                        if not line or line.startswith("Listing...") or "/" not in line:
                            continue
                        fields = line.split()
                        package = fields[0].split("/", 1)[0]
                        version = fields[1] if len(fields) > 1 else ""
                        if package and package not in ("WARNING:",):
                            self.update_entries.append({
                                "kind": "apt", "package": package,
                                "version": version, "name": package})
                            self.update_list.insert(
                                tk.END, f"APT  •  {package}  →  {version}")
                else:
                    errors.append("La vérification APT a échoué.")
            except Exception as error:
                errors.append("APT : " + str(error))

        # Flatpak : liste les applications pour lesquelles un dépôt propose une version plus récente.
        if shutil.which("flatpak"):
            try:
                seen_flatpaks = set()
                for scope in ("user", "system"):
                    result = subprocess.run(
                        ["flatpak", "remote-ls", "--updates", "--columns=application",
                         "--" + scope],
                        capture_output=True, text=True, check=False, timeout=90)
                    if result.returncode != 0:
                        errors.append("La vérification Flatpak (" + scope + ") a échoué.")
                        continue
                    for line in result.stdout.splitlines():
                        app_id = line.strip()
                        if not app_id or app_id.lower() in ("application", "name"):
                            continue
                        key = (scope, app_id)
                        if key in seen_flatpaks:
                            continue
                        seen_flatpaks.add(key)
                        self.update_entries.append({
                            "kind": "flatpak", "app_id": app_id,
                            "scope": scope, "name": app_id})
                        self.update_list.insert(
                            tk.END, f"FLATPAK ({scope})  •  {app_id}")
            except Exception as error:
                errors.append("Flatpak : " + str(error))

        # ZIP suivis : comparaison du commit installé avec le dernier commit GitHub.
        tracked = []
        for folder in APPS.iterdir():
            metadata_file = folder / "application.json"
            if not folder.is_dir() or not metadata_file.exists():
                continue
            try:
                metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
                if metadata.get("github_repo") and metadata.get("branch"):
                    tracked.append((folder, metadata))
            except Exception:
                continue

        for folder, metadata in tracked:
            name = metadata.get("name", folder.name)
            try:
                latest = latest_github_commit(metadata["github_repo"], metadata["branch"])
                installed = metadata.get("commit", "")
                if latest and latest != installed:
                    self.update_entries.append({
                        "kind": "github", "folder": folder,
                        "metadata": metadata, "latest": latest, "name": name})
                    self.update_list.insert(
                        tk.END, f"GITHUB  •  {name}  ({metadata['github_repo']})")
            except Exception:
                errors.append("GitHub : " + str(metadata.get("github_repo", folder.name)))

        # Applications ZIP non liées à GitHub : manifeste HTTPS facultatif.
        for folder in APPS.iterdir():
            metadata_file = folder / "application.json"
            if not folder.is_dir() or not metadata_file.is_file():
                continue
            metadata = {}
            try:
                metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
                manifest_url = metadata.get("update_manifest_url")
                if metadata.get("kind") != "webapp" or not manifest_url or metadata.get("github_repo"):
                    continue
                remote = read_update_manifest(manifest_url)
                installed_version = metadata.get("version", "")
                if installed_version and version_key(remote["version"]) > version_key(installed_version):
                    self.update_entries.append({
                        "kind": "manifest", "folder": folder, "metadata": metadata,
                        "remote": remote, "name": metadata.get("name", folder.name)})
                    self.update_list.insert(
                        tk.END, f"ZIP  •  {metadata.get('name', folder.name)}  "
                        f"({installed_version} → {remote['version']})")
            except Exception as error:
                errors.append("Manifeste " + metadata.get("name", folder.name) + " : " + str(error))

        if not self.update_entries:
            self.update_list.insert(tk.END, "Aucune mise à jour détectée.")
        summary = f"{len(self.update_entries)} mise(s) à jour disponible(s)."
        if errors:
            summary += " Vérifications incomplètes : " + " ; ".join(errors[:3])
        # Les applications locales sans flux de mise à jour restent suivies par empreinte.
        for folder in APPS.iterdir():
            metadata_file = folder / "application.json"
            if not folder.is_dir() or not metadata_file.is_file():
                continue
            try:
                metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
                kind = metadata.get("kind")
                if kind == "appimage":
                    filename = metadata.get("filename")
                    target = folder / filename if filename else None
                    if target and target.is_file() and metadata.get("sha256"):
                        current_hash = hashlib.sha256(target.read_bytes()).hexdigest()
                        if current_hash != metadata["sha256"]:
                            errors.append("Intégrité locale à vérifier : " + metadata.get("name", folder.name))
                elif kind == "webapp" and metadata.get("installed_tree_sha256"):
                    current_hash = directory_sha256(folder)
                    if current_hash != metadata["installed_tree_sha256"]:
                        errors.append("Fichiers modifiés depuis l'installation : " + metadata.get("name", folder.name))
            except Exception:
                errors.append("Métadonnées illisibles : " + folder.name)
        summary += " Les applications locales ZIP et AppImage sont contrôlées par empreinte ; cela détecte les modifications locales, sans authentifier la provenance du téléchargement ni prouver qu'une nouvelle version existe."
        self.update_status.config(text=summary)

    def update_selected(self):
        selection = self.update_list.curselection()
        if not selection or selection[0] >= len(self.update_entries):
            messagebox.showinfo("Raspberry Store", "Sélectionne une mise à jour disponible.")
            return
        entry = self.update_entries[selection[0]]
        kind = entry["kind"]

        if kind == "apt":
            package = entry["package"]
            if not messagebox.askyesno(
                    "Confirmer la mise à jour",
                    f"Mettre à jour {package} depuis les dépôts APT ?\n\n"
                    "APT peut également mettre à jour les dépendances nécessaires."):
                return
            try:
                previous_version = installed_version(package)
                result = subprocess.run(
                    ["pkexec", "apt", "install", "--only-upgrade", "-y", package],
                    check=False, timeout=900)
                if result.returncode != 0:
                    raise RuntimeError("La mise à jour a échoué ou a été annulée.")
                new_version = installed_version(package)
                record_install(package, "apt", package, previous_version, new_version, action="update")
                messagebox.showinfo("Raspberry Store", package + " a été mis à jour.")
                self.check_updates()
            except Exception as error:
                messagebox.showerror("Mise à jour impossible", str(error))
            return

        if kind == "flatpak":
            app_id = entry["app_id"]
            if not messagebox.askyesno(
                    "Confirmer la mise à jour",
                    f"Mettre à jour {app_id} avec Flatpak ?"):
                return
            try:
                result = subprocess.run(
                    ["flatpak", "update", "--" + entry.get("scope", "user"), "-y", app_id],
                    check=False, timeout=900)
                if result.returncode != 0:
                    raise RuntimeError("La mise à jour Flatpak a échoué ou a été annulée.")
                messagebox.showinfo("Raspberry Store", app_id + " a été mis à jour.")
                self.check_updates()
            except Exception as error:
                messagebox.showerror("Mise à jour impossible", str(error))
            return

        if kind == "manifest":
            remote = entry["remote"]
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(entry["name"])).strip(".-") or "application"
            downloads = Path.home() / "Downloads"
            if not downloads.is_dir():
                downloads = Path.home() / "Téléchargements"
            if not downloads.is_dir():
                downloads = BASE / "telechargements-verifies"
            downloads.mkdir(parents=True, exist_ok=True)
            target = downloads / f"{safe_name}-{remote['version']}.zip"
            if target.exists():
                target = downloads / f"{safe_name}-{remote['version']}-{int(time.time())}.zip"
            try:
                digest = download_verified_file(
                    remote["download_url"], remote["sha256"], target)
                messagebox.showinfo(
                    "Téléchargement vérifié",
                    f"La version {remote['version']} de {entry['name']} a été téléchargée.\\n\\n"
                    f"SHA-256 : {digest}\\n\\n"
                    f"Fichier : {target}\\n\\n"
                    "L'ancienne version n'a pas été modifiée. Tu peux maintenant installer "
                    "ce ZIP depuis l'onglet d'installation.")
            except Exception as error:
                messagebox.showerror("Vérification cryptographique échouée", str(error))
            return

        if kind != "github":
            messagebox.showerror("Raspberry Store", "Source de mise à jour inconnue.")
            return

        old_folder = entry["folder"]
        metadata = entry["metadata"]
        latest = entry["latest"]
        name = metadata.get("name", old_folder.name)
        if not messagebox.askyesno(
                "Confirmer la mise à jour",
                f"Mettre à jour {name} depuis GitHub ?\n"
                "Les fichiers de cette application seront remplacés par la version du dépôt."):
            return

        old_id = metadata.get("id", old_folder.name)
        old_shortcut = DESKTOP / f"Raspberry-Store-{old_id}.desktop"
        old_shortcut_content = ""
        if old_shortcut.exists():
            old_shortcut_content = old_shortcut.read_text(encoding="utf-8")
        archive_url = (
            f"https://codeload.github.com/{metadata['github_repo']}/zip/refs/heads/"
            f"{metadata['branch']}")
        temp_path = None
        try:
            request = urllib.request.Request(
                archive_url, headers={"User-Agent": "Raspberry-Store"})
            with urllib.request.urlopen(request, timeout=60) as response:
                data = response.read()
            with tempfile.NamedTemporaryFile(
                    prefix="raspberry-store-update-", suffix=".zip", delete=False) as temp:
                temp.write(data)
                temp_path = Path(temp.name)

            new_metadata = dict(metadata)
            new_metadata["commit"] = latest
            new_id = self.install_zip_archive(
                temp_path, name, github_info=new_metadata, quiet=True)
            new_shortcut = DESKTOP / f"Raspberry-Store-{new_id}.desktop"
            if old_shortcut_content and new_shortcut.exists():
                old_icon = re.search(r"^Icon=(.*)$", old_shortcut_content, re.M)
                if old_icon:
                    new_content = new_shortcut.read_text(encoding="utf-8")
                    new_content = re.sub(
                        r"^Icon=.*$", lambda _: old_icon.group(0),
                        new_content, count=1, flags=re.M)
                    new_shortcut.write_text(new_content, encoding="utf-8")
                    new_shortcut.chmod(0o755)
            # Conserver une copie complète de l'ancienne version avant de la retirer.
            # En cas d'échec de sauvegarde, l'ancienne installation reste intacte.
            backup_root = BACKUPS / old_id
            backup_root.mkdir(parents=True, exist_ok=True)
            backup_folder = backup_root / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
            shutil.copytree(old_folder, backup_folder)
            (backup_folder / "BACKUP_INFO.json").write_text(
                json.dumps({
                    "name": name,
                    "application_id": old_id,
                    "saved_at": int(time.time()),
                    "reason": "before_github_update",
                    "source_folder": str(old_folder)
                }, ensure_ascii=False, indent=2),
                encoding="utf-8")
            # Garder les trois sauvegardes les plus récentes pour cette application.
            backups = sorted(
                (p for p in backup_root.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime, reverse=True)
            for obsolete in backups[3:]:
                shutil.rmtree(obsolete, ignore_errors=True)

            shutil.rmtree(old_folder)
            if old_shortcut.exists():
                old_shortcut.unlink()
            messagebox.showinfo(
                "Mise à jour réussie",
                name + " a été mise à jour. Une sauvegarde de la version précédente "
                "est conservée dans :\\n" + str(backup_folder))
            self.check_updates()
            self.refresh_icons()
        except Exception as error:
            messagebox.showerror("Mise à jour impossible", str(error))
        finally:
            if temp_path:
                temp_path.unlink(missing_ok=True)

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
