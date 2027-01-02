#!/usr/bin/env python3
"""Diagnostic local, historique et opérations de maintenance de Raspberry Store."""
from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

STATE_DIR = Path.home() / ".local" / "share" / "raspberry-store"
HISTORY_FILE = STATE_DIR / "history.json"
ICON_AUDIT_FILE = STATE_DIR / "icon-audit.json"
OPERATION_LOG_DIR = STATE_DIR / "operation-logs"
MAX_OPERATION_LOG_BYTES = 128 * 1024


def _run(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as exc:
        return 127, "", str(exc)


def system_architecture():
    code, out, _ = _run(["dpkg", "--print-architecture"])
    return out if code == 0 and out else platform.machine()



def read_os_release(path="/etc/os-release"):
    """Lit les champs utiles de os-release sans exécuter le fichier."""
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return values
    for line in lines:
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key not in {"ID", "ID_LIKE", "VERSION_ID", "PRETTY_NAME"}:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value[:200]
    return values


def system_profile(os_release_path="/etc/os-release"):
    """Retourne le profil local OS/architecture, sans modifier le système."""
    return {
        "architecture": system_architecture(),
        "machine": platform.machine(),
        "os_id": read_os_release(os_release_path).get("ID", "").lower(),
        "os_like": read_os_release(os_release_path).get("ID_LIKE", "").lower().split(),
        "os_version": read_os_release(os_release_path).get("VERSION_ID", ""),
        "os_name": read_os_release(os_release_path).get("PRETTY_NAME", "Linux (non identifié)"),
    }


def _numeric_version(value):
    if not isinstance(value, str) or not value:
        return None
    match = re.match(r"^([0-9]+(?:\.[0-9]+)*)", value)
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def assess_declared_compatibility(metadata, profile):
    """Évalue uniquement les contraintes explicitement déclarées dans une fiche."""
    if not isinstance(metadata, dict) or not isinstance(profile, dict):
        return {"status": "unknown", "label": "Compatibilité non déclarée",
                "detail": "Métadonnées ou profil système indisponible."}
    reasons = []
    architectures = metadata.get("supported_architectures")
    if architectures is not None:
        if not isinstance(architectures, list) or not all(
                isinstance(item, str) for item in architectures):
            return {"status": "unknown", "label": "Compatibilité non vérifiée",
                    "detail": "Liste d'architectures déclarées invalide."}
        if architectures and profile.get("architecture") not in architectures:
            reasons.append("architecture requise : " + ", ".join(architectures))
    os_ids = metadata.get("supported_os")
    if os_ids is not None:
        if not isinstance(os_ids, list) or not all(isinstance(item, str) for item in os_ids):
            return {"status": "unknown", "label": "Compatibilité non vérifiée",
                    "detail": "Liste de systèmes déclarés invalide."}
        accepted = {item.lower() for item in os_ids}
        actual = {str(profile.get("os_id", "")).lower()}
        actual.update(str(item).lower() for item in profile.get("os_like", []))
        if accepted and not accepted.intersection(actual):
            reasons.append("système requis : " + ", ".join(os_ids))
    minimum = metadata.get("min_os_version")
    if minimum is not None:
        required = _numeric_version(minimum)
        actual = _numeric_version(profile.get("os_version", ""))
        if required is None or actual is None:
            return {"status": "unknown", "label": "Version OS non vérifiée",
                    "detail": "Impossible de comparer la version minimale déclarée."}
        width = max(len(required), len(actual))
        if required + (0,) * (width - len(required)) > actual + (0,) * (width - len(actual)):
            reasons.append("version OS minimale requise : " + str(minimum))
    if reasons:
        return {"status": "incompatible", "label": "Contraintes non satisfaites",
                "detail": "; ".join(reasons)}
    if any(key in metadata for key in ("supported_architectures", "supported_os", "min_os_version")):
        return {"status": "declared-compatible", "label": "Contraintes déclarées satisfaites",
                "detail": "Architecture et exigences OS déclarées compatibles; lancement non testé."}
    return {"status": "unknown", "label": "Compatibilité non déclarée",
            "detail": "La fiche ne déclare pas de contraintes d'architecture ou d'OS."}


def audit_app(name, kind, target):
    arch = system_architecture()
    if kind == "apt":
        if not shutil.which("apt-cache"):
            return {"status": "unknown", "label": "Non vérifiée", "detail": "apt-cache indisponible", "arch": arch}
        code, out, err = _run(["apt-cache", "policy", target])
        candidate = ""
        for line in out.splitlines():
            if "Candidate:" in line:
                candidate = line.split("Candidate:", 1)[1].strip()
                break
        if not candidate or candidate == "(none)":
            return {"status": "unknown", "label": "Non vérifiée", "detail": f"Paquet {target} absent des index APT locaux; cela ne prouve pas une incompatibilité", "arch": arch}
        code2, show, _ = _run(["apt-cache", "show", target])
        package_arches = {
            line.split(":", 1)[1].strip()
            for line in show.splitlines() if line.startswith("Architecture:")
        }
        if package_arches and arch not in package_arches and "all" not in package_arches:
            return {"status": "incompatible", "label": "Incompatible", "detail": f"Architectures proposées : {', '.join(sorted(package_arches))}; système {arch}", "arch": arch, "version": candidate}
        return {"status": "repo", "label": "Disponible pour cette architecture", "detail": f"APT propose {candidate}; fonctionnement non testé sur le Pi", "arch": arch, "version": candidate}
    if kind == "flatpak":
        code, out, err = _run(["flatpak", "remote-ls", "--app", "--columns=application", "flathub"], timeout=35)
        if code == 0 and target in out.splitlines():
            return {"status": "repo", "label": "Disponible sur Flathub", "detail": "Architecture du runtime à confirmer au téléchargement; lancement non testé", "arch": arch}
        return {"status": "unknown", "label": "Non vérifiée", "detail": "Disponibilité Flathub non confirmée localement", "arch": arch}
    if kind in ("webapp", "google_webapp", "web"):
        return {"status": "unknown", "label": "Web — non testée", "detail": "Dépend du navigateur, du site et de ses exigences DRM", "arch": arch}
    return {"status": "unknown", "label": "Non vérifiée", "detail": "Installateur spécifique; test réel requis", "arch": arch}


def read_history():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def record_install(name, kind, target, previous_version="", installed_version="", action="install"):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    entries = read_history()
    entries.append({
        "timestamp": int(time.time()), "name": name, "kind": kind, "target": target,
        "action": action, "previous_version": previous_version,
        "installed_version": installed_version
    })
    HISTORY_FILE.write_text(json.dumps(entries[-500:], ensure_ascii=False, indent=2), encoding="utf-8")


def installed_version(package):
    code, out, _ = _run(["dpkg-query", "-W", "-f=${Version}", package])
    return out if code == 0 else ""


def uninstall_apt(package):
    started = time.monotonic()
    if not shutil.which("pkexec"):
        raise RuntimeError("pkexec est indisponible.")
    try:
        result = subprocess.run(
            ["pkexec", "apt", "remove", "-y", package],
            check=False, timeout=900, capture_output=True, text=True)
    except (OSError, subprocess.TimeoutExpired) as error:
        record_operation(
            package, "uninstall", "failed", str(error),
            source="apt", duration_ms=int((time.monotonic() - started) * 1000),
            stderr=str(error))
        raise
    record_operation(
        package, "uninstall",
        "success" if result.returncode == 0 else "failed",
        "Désinstallation APT terminée." if result.returncode == 0
        else "Désinstallation APT annulée ou échouée.",
        source="apt", exit_code=result.returncode,
        duration_ms=int((time.monotonic() - started) * 1000),
        stdout=result.stdout, stderr=result.stderr)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "Désinstallation annulée ou échouée.")[-1800:])
    record_install(package, "apt", package, action="uninstall")
    return True


def rollback_apt(package, version):
    if not version:
        raise RuntimeError("Aucune version précédente n'est enregistrée pour ce paquet.")
    if not shutil.which("pkexec"):
        raise RuntimeError("pkexec est indisponible.")
    result = subprocess.run(["pkexec", "apt", "install", "-y", f"{package}={version}"], check=False, timeout=900)
    if result.returncode != 0:
        raise RuntimeError("La restauration a échoué. La version précédente n'est peut-être plus disponible dans les dépôts.")
    return True


def check_icon_file(path):
    p = Path(path)
    return p.is_file() and p.stat().st_size > 100 and p.suffix.lower() in (".png", ".svg", ".xpm", ".ico")


def record_icon_audit(app_key, source, verified):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(ICON_AUDIT_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    data[app_key] = {"source": source, "verified": bool(verified), "checked_at": int(time.time())}
    ICON_AUDIT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def read_icon_audit():
    try:
        data = json.loads(ICON_AUDIT_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

OPERATIONS_FILE = STATE_DIR / "operations.jsonl"


def record_operation(name, action, status, detail="", *, app_id="", source="",
                     exit_code=None, duration_ms=None, stdout="", stderr=""):
    """Ajoute une opération et, si fourni, un journal stdout/stderr borné."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": int(time.time()), "name": str(name)[:160],
        "action": str(action)[:40], "status": str(status)[:40],
        "detail": str(detail)[:500]
    }
    if app_id:
        entry["app_id"] = str(app_id)[:160]
    if source:
        entry["source"] = str(source)[:80]
    if exit_code is not None:
        entry["exit_code"] = int(exit_code)
    if duration_ms is not None:
        entry["duration_ms"] = max(0, int(duration_ms))
    if stdout or stderr:
        OPERATION_LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_name = uuid.uuid4().hex + ".log"
        log_path = OPERATION_LOG_DIR / log_name
        content = ("=== SORTIE STANDARD ===\n" + str(stdout) +
                   "\n\n=== ERREURS ===\n" + str(stderr))
        encoded = content.encode("utf-8", "replace")[:MAX_OPERATION_LOG_BYTES]
        log_path.write_bytes(encoded)
        entry["log_file"] = log_name
        entry["log_truncated"] = len(content.encode("utf-8", "replace")) > MAX_OPERATION_LOG_BYTES
    with OPERATIONS_FILE.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_operations(limit=100):
    """Lit les dernières opérations valides sans perdre le journal si une ligne est corrompue."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return []
    limit = min(limit, 1000)
    try:
        lines = OPERATIONS_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    entries = []
    for line in lines[-limit:]:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(item, dict):
            entries.append(item)
    return entries


def is_apt_installed(package):
    code, out, _ = _run(["dpkg-query", "-W", "-f=${Status}", package])
    return code == 0 and out == "install ok installed"


def is_flatpak_installed(app_id):
    if not shutil.which("flatpak"):
        return False
    code, out, _ = _run(["flatpak", "list", "--app", "--columns=application"], timeout=30)
    return code == 0 and app_id in out.splitlines()


def tracked_apt_updates():
    """Retourne les mises à jour APT des seuls paquets suivis par Raspberry Store."""
    tracked = {
        str(item.get("target")) for item in read_history()
        if item.get("kind") == "apt" and item.get("action") in ("install", "update")
        and item.get("target")
    }
    if not tracked or not shutil.which("apt"):
        return []
    code, out, _ = _run(["apt", "list", "--upgradable"], timeout=90)
    if code != 0:
        return []
    found = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("Listing...") or "/" not in line:
            continue
        fields = line.split()
        package = fields[0].split("/", 1)[0]
        if package in tracked:
            found.append({"package": package, "version": fields[1] if len(fields) > 1 else ""})
    return found


def inspect_elf_dependencies(path, *, readelf="readelf", ldconfig="ldconfig"):
    """Inspecte statiquement les bibliothèques ELF sans lancer le fichier analysé.

    Utilise uniquement readelf -d et ldconfig -p. Ne jamais remplacer par ldd :
    selon l'environnement, ldd peut exécuter le binaire examiné.
    """
    target = Path(path)
    result = {
        "status": "unknown", "label": "Analyse impossible",
        "path": str(target), "needed": [], "missing": [], "architecture": "",
        "detail": ""
    }
    try:
        if not target.is_file():
            result.update(label="Fichier introuvable", detail="Le fichier sélectionné n'existe pas.")
            return result
        if target.stat().st_size > 256 * 1024 * 1024:
            result.update(label="Fichier trop volumineux", detail="Limite d'analyse : 256 Mio.")
            return result
        with target.open("rb") as stream:
            if stream.read(4) != bytes([127]) + b"ELF":
                result.update(status="not-elf", label="Pas un binaire ELF",
                              detail="Le fichier n'a pas la signature ELF.")
                return result
    except OSError as exc:
        result["detail"] = str(exc)[:300]
        return result

    if not shutil.which(readelf):
        result.update(label="readelf indisponible",
                      detail="readelf (fourni par binutils) est nécessaire pour analyser les dépendances ELF.")
        return result
    code, header, error = _run([readelf, "-h", str(target)], timeout=12)
    if code != 0:
        result.update(label="En-tête ELF illisible", detail=(error or header)[:300])
        return result
    for line in header.splitlines():
        if line.strip().startswith("Machine:"):
            result["architecture"] = line.split(":", 1)[1].strip()
            break

    code, dynamic, error = _run([readelf, "-d", str(target)], timeout=12)
    if code != 0:
        result.update(label="Section dynamique illisible", detail=(error or dynamic)[:300])
        return result
    needed = []
    for line in dynamic.splitlines():
        if "(NEEDED)" not in line:
            continue
        match = re.search(r"Shared library: \[([^\]]+)\]", line)
        if match and match.group(1) not in needed:
            needed.append(match.group(1))
    result["needed"] = needed

    available = set()
    if needed and shutil.which(ldconfig):
        code, cache, _ = _run([ldconfig, "-p"], timeout=12)
        if code == 0:
            for line in cache.splitlines():
                match = re.match(r"\s*(\S+)\s+\(", line)
                if match:
                    available.add(match.group(1))
    missing = [library for library in needed if library not in available]
    result["missing"] = missing
    if not needed:
        result.update(status="ok", label="Aucune dépendance dynamique détectée",
                      detail="ELF sans entrée NEEDED ; cela ne vérifie pas les chargements dynamiques effectués à l'exécution.")
    elif not shutil.which(ldconfig):
        result.update(status="unknown", label="Cache des bibliothèques indisponible",
                      detail=f"{len(needed)} bibliothèque(s) requise(s) ; ldconfig est indisponible.")
    elif missing:
        result.update(status="missing", label="Bibliothèques potentiellement manquantes",
                      detail="Absentes du cache ldconfig : " + ", ".join(missing))
    else:
        result.update(status="ok", label="Dépendances déclarées trouvées",
                      detail=f"{len(needed)} bibliothèque(s) trouvée(s) dans le cache ldconfig ; lancement non garanti.")
    return result
