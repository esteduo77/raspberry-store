"""Validation et enregistrement des fiches du catalogue communautaire."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

MAX_CATALOG_BYTES = 1024 * 1024
MAX_APPS = 200
ALLOWED_KINDS = {"apt", "flatpak", "web", "webapp"}


def validate_community_app(item):
    if not isinstance(item, dict):
        raise ValueError("La fiche doit être un objet.")
    name = item.get("name")
    description = item.get("description", "")
    kind = item.get("kind")
    target = item.get("target")
    logo = item.get("logo", "applications-internet")
    if not all(isinstance(value, str) for value in (name, description, kind, target, logo)):
        raise ValueError("Tous les champs doivent être du texte.")
    name, description, kind, target, logo = (
        name.strip(), description.strip(), kind.strip(), target.strip(), logo.strip())
    if not name or len(name) > 80 or len(description) > 500 or not target or len(logo) > 80:
        raise ValueError("Nom, cible, description ou icône invalide/trop long.")
    if kind not in ALLOWED_KINDS:
        raise ValueError("Type autorisé : apt, flatpak, web ou webapp.")
    if kind == "apt" and not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,127}", target):
        raise ValueError("Identifiant de paquet APT invalide.")
    if kind == "flatpak" and not re.fullmatch(r"[A-Za-z0-9_.-]{3,180}", target):
        raise ValueError("Identifiant Flatpak invalide.")
    if kind in ("web", "webapp"):
        parsed = urlparse(target)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("L'adresse Web doit être une URL HTTPS valide.")
    return {"name": name, "description": description, "kind": kind,
            "target": target, "logo": logo}


def add_community_app(path, item):
    """Ajoute une fiche validée au catalogue, sans exécuter son contenu."""
    app = validate_community_app(item)
    destination = Path(path)
    entries = []
    if destination.exists():
        if destination.stat().st_size > MAX_CATALOG_BYTES:
            raise ValueError("Le catalogue dépasse 1 Mo.")
        data = json.loads(destination.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("Format de catalogue non pris en charge.")
        entries = data.get("apps")
        if not isinstance(entries, list):
            raise ValueError("Liste d'applications invalide.")
    if len(entries) >= MAX_APPS:
        raise ValueError("Le catalogue contient déjà 200 applications.")
    key = (app["name"].casefold(), app["kind"], app["target"].casefold())
    for existing in entries:
        if isinstance(existing, dict):
            existing_key = (str(existing.get("name", "")).casefold(),
                            str(existing.get("kind", "")),
                            str(existing.get("target", "")).casefold())
            if existing_key == key:
                raise ValueError("Cette application existe déjà dans le catalogue.")
    entries.append(app)
    payload = {"schema_version": 1, "apps": entries}
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return app
