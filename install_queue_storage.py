"""Persistance sûre de la file d'installation Raspberry Store.

Les entrées ne contiennent que des identifiants de catalogue (nom, type, cible).
Aucune commande ou aucun chemin exécutable n'est stocké ni relancé.
"""
import json
import os
import time
from pathlib import Path

QUEUE_SCHEMA_VERSION = 1
QUEUE_STATUSES = {"pending", "running", "completed", "failed", "cancelled"}
MAX_QUEUE_ITEMS = 200
MAX_FILE_BYTES = 256 * 1024


def _clean_item(item):
    if not isinstance(item, dict):
        raise ValueError("Entrée de file invalide.")
    name, kind, target = item.get("name"), item.get("kind"), item.get("target")
    if not all(isinstance(value, str) for value in (name, kind, target)):
        raise ValueError("Identifiant d'application invalide.")
    if not name.strip() or len(name) > 160 or len(kind) > 40 or len(target) > 2048:
        raise ValueError("Identifiant d'application trop long ou vide.")
    return {"name": name.strip(), "kind": kind, "target": target}


def load_install_queue(path):
    """Charge la file et transforme les opérations interrompues en attente."""
    path = Path(path)
    if not path.is_file():
        return []
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Le fichier de file d'installation dépasse la taille autorisée.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != QUEUE_SCHEMA_VERSION:
        raise ValueError("Format de file d'installation non pris en charge.")
    entries = data.get("items")
    if not isinstance(entries, list) or len(entries) > MAX_QUEUE_ITEMS:
        raise ValueError("Contenu de file d'installation invalide.")
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item = _clean_item(entry)
        status = entry.get("status", "pending")
        if status not in QUEUE_STATUSES:
            status = "pending"
        if status == "running":
            status = "pending"
        result.append({**item, "status": status,
                       "updated_at": int(entry.get("updated_at", 0))
                       if isinstance(entry.get("updated_at", 0), int) else 0})
    return result


def save_install_queue(items, path):
    """Écrit atomiquement une file bornée, sans commande arbitraire."""
    if not isinstance(items, list) or len(items) > MAX_QUEUE_ITEMS:
        raise ValueError("La file doit contenir au maximum 200 opérations.")
    clean = []
    for entry in items:
        item = _clean_item(entry)
        status = entry.get("status", "pending")
        if status not in QUEUE_STATUSES:
            raise ValueError("État d'opération invalide.")
        stamp = entry.get("updated_at", int(time.time()))
        if not isinstance(stamp, int) or stamp < 0:
            stamp = int(time.time())
        clean.append({**item, "status": status, "updated_at": stamp})
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        temporary.write_text(json.dumps({
            "schema_version": QUEUE_SCHEMA_VERSION,
            "items": clean,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return clean
