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
    app = {"name": name, "description": description, "kind": kind,
           "target": target, "logo": logo}
    if "category" in item:
        category = item["category"]
        if not isinstance(category, str) or not category.strip() or len(category.strip()) > 60:
            raise ValueError("Catégorie invalide (1 à 60 caractères).")
        app["category"] = category.strip()
    if "tags" in item:
        tags = item["tags"]
        if (not isinstance(tags, list) or len(tags) > 12
                or any(not isinstance(tag, str) or not tag.strip() or len(tag.strip()) > 30
                       for tag in tags)):
            raise ValueError("Tags invalides (12 maximum, 30 caractères chacun).")
        app["tags"] = [tag.strip() for tag in tags]
    for field in ("homepage", "source_url"):
        if field in item:
            value = item[field]
            parsed = urlparse(value) if isinstance(value, str) else None
            if not parsed or parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
                raise ValueError(field + " doit être une URL HTTPS valide.")
            app[field] = value.strip()
    if "supported_architectures" in item:
        values = item["supported_architectures"]
        allowed = {"arm64", "armhf", "amd64", "i386", "all"}
        if (not isinstance(values, list) or len(values) > 8
                or any(not isinstance(value, str) or value not in allowed for value in values)):
            raise ValueError("Liste supported_architectures invalide.")
        app["supported_architectures"] = list(dict.fromkeys(values))
    if "supported_os" in item:
        values = item["supported_os"]
        if (not isinstance(values, list) or len(values) > 12
                or any(not isinstance(value, str) or not re.fullmatch(r"[a-z0-9._-]{1,40}", value.lower()) for value in values)):
            raise ValueError("Liste supported_os invalide.")
        app["supported_os"] = list(dict.fromkeys(value.lower() for value in values))
    if "min_os_version" in item:
        value = item["min_os_version"]
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\\.[0-9]+){0,3}", value):
            raise ValueError("min_os_version doit être une version numérique, par exemple 12.")
        app["min_os_version"] = value
    return app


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
    if destination.exists():
        previous = json.loads(destination.read_text(encoding="utf-8"))
        if isinstance(previous, dict) and isinstance(previous.get("signed_catalog_version"), int):
            payload["signed_catalog_version"] = previous["signed_catalog_version"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return app


def update_community_app_metadata(path, name, category, description=None):
    """Met à jour les métadonnées éditoriales d'une fiche locale existante."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Nom d'application invalide.")
    if not isinstance(category, str) or not category.strip() or len(category.strip()) > 60:
        raise ValueError("La catégorie doit contenir entre 1 et 60 caractères.")
    destination = Path(path)
    if not destination.is_file() or destination.stat().st_size > MAX_CATALOG_BYTES:
        raise ValueError("Catalogue absent ou trop volumineux.")
    data = json.loads(destination.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Format de catalogue non pris en charge.")
    entries = data.get("apps")
    if not isinstance(entries, list) or len(entries) > MAX_APPS:
        raise ValueError("Liste d'applications invalide.")
    for item in entries:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].casefold() == name.strip().casefold():
            item["category"] = category.strip()
            if description is not None:
                if not isinstance(description, str) or len(description.strip()) > 500:
                    raise ValueError("Description invalide ou trop longue.")
                item["description"] = description.strip()
            temporary = destination.with_name(destination.name + ".tmp")
            try:
                temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
            return item
    raise ValueError("Application communautaire introuvable.")


def validate_community_catalog(data):
    """Analyse un catalogue complet et retourne les erreurs et avertissements sans l'écrire."""
    errors = []
    warnings = []
    if not isinstance(data, dict):
        return {"valid": False, "errors": ["La racine JSON doit être un objet."],
                "warnings": [], "valid_count": 0}
    if data.get("schema_version") != 1:
        errors.append("Version de schéma absente ou non prise en charge (attendu : 1).")
    entries = data.get("apps")
    if not isinstance(entries, list):
        errors.append("Le champ « apps » doit être une liste.")
        return {"valid": False, "errors": errors, "warnings": warnings, "valid_count": 0}
    if not entries:
        warnings.append("Le catalogue ne contient aucune application.")
    if len(entries) > MAX_APPS:
        errors.append(f"Le catalogue dépasse la limite de {MAX_APPS} applications.")
    seen = set()
    valid_count = 0
    known_fields = {"name", "description", "kind", "target", "logo",
                    "category", "tags", "homepage", "source_url"}
    for index, item in enumerate(entries, start=1):
        label = f"Fiche {index}"
        try:
            app = validate_community_app(item)
        except (ValueError, TypeError) as error:
            errors.append(f"{label} : {error}")
            continue
        valid_count += 1
        key = (app["name"].casefold(), app["kind"], app["target"].casefold())
        if key in seen:
            errors.append(f"{label} ({app['name']}) : doublon dans le catalogue.")
        seen.add(key)
        if app["name"] != item["name"].strip():
            warnings.append(f"{label} : espaces inutiles autour du nom.")
        category = item.get("category")
        if category is not None and (not isinstance(category, str)
                                     or not category.strip() or len(category.strip()) > 60):
            errors.append(f"{label} ({app['name']}) : catégorie invalide (1 à 60 caractères).")
        tags = item.get("tags")
        if tags is not None:
            if (not isinstance(tags, list) or len(tags) > 12
                    or any(not isinstance(tag, str) or not tag.strip() or len(tag.strip()) > 30
                           for tag in tags)):
                errors.append(f"{label} ({app['name']}) : tags invalides (12 maximum, 30 caractères chacun).")
        for field in ("homepage", "source_url"):
            value = item.get(field)
            if value is not None:
                parsed = urlparse(value) if isinstance(value, str) else None
                if not parsed or parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
                    errors.append(f"{label} ({app['name']}) : {field} doit être une URL HTTPS valide.")
        unknown = sorted(set(item) - known_fields) if isinstance(item, dict) else []
        if unknown:
            warnings.append(f"{label} ({app['name']}) : champs inconnus ignorés : {', '.join(unknown[:5])}.")
    return {"valid": not errors, "errors": errors, "warnings": warnings,
            "valid_count": valid_count, "total": len(entries)}
