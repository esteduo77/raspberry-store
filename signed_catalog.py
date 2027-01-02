"""Vérification cryptographique des catalogues communautaires signés.

Le fichier de clé publique doit être obtenu séparément depuis une source de confiance.
La signature Ed25519 est vérifiée par OpenSSL; aucun contenu du catalogue n'est exécuté.
"""
import base64
import binascii
import json
import subprocess
import tempfile
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path

from community_catalog import MAX_CATALOG_BYTES, validate_community_catalog

MAX_BUNDLE_BYTES = 1024 * 1024
BUNDLE_SCHEMA_VERSION = 1


def canonical_signed_payload(bundle):
    """Retourne les octets canoniques couverts par la signature."""
    fields = {
        "bundle_schema_version": bundle["bundle_schema_version"],
        "catalog_version": bundle["catalog_version"],
        "generated_at": bundle["generated_at"],
        "catalog": bundle["catalog"],
    }
    return json.dumps(fields, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def verify_signed_catalog_bundle(bundle, public_key_path, minimum_version=0,
                                 openssl="openssl"):
    """Vérifie format, version, catalogue et signature Ed25519."""
    if not isinstance(bundle, dict):
        raise ValueError("Le paquet signé doit être un objet JSON.")
    version = bundle.get("catalog_version")
    generated_at = bundle.get("generated_at")
    if bundle.get("bundle_schema_version") != BUNDLE_SCHEMA_VERSION:
        raise ValueError("Version de paquet signé non prise en charge.")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("Numéro de version du catalogue invalide.")
    if isinstance(minimum_version, bool) or not isinstance(minimum_version, int):
        raise ValueError("Version minimale locale invalide.")
    if version <= minimum_version:
        raise ValueError("Cette version n'est pas plus récente que la version déjà acceptée.")
    if isinstance(generated_at, bool) or not isinstance(generated_at, int) or generated_at <= 0:
        raise ValueError("Date de génération invalide.")
    catalog = bundle.get("catalog")
    report = validate_community_catalog(catalog)
    if report["errors"] or not catalog.get("apps"):
        raise ValueError("Catalogue signé invalide : " + "; ".join(report["errors"][:8]))
    encoded = bundle.get("signature")
    if not isinstance(encoded, str) or len(encoded) > 256:
        raise ValueError("Signature absente ou invalide.")
    try:
        signature = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("La signature n'est pas un Base64 valide.") from error
    if len(signature) != 64:
        raise ValueError("La signature Ed25519 doit faire 64 octets.")
    key = Path(public_key_path)
    if not key.is_file() or key.stat().st_size > 64 * 1024:
        raise ValueError("Clé publique absente ou trop volumineuse.")
    payload = canonical_signed_payload(bundle)
    with tempfile.TemporaryDirectory(prefix="raspberry-store-signature-") as folder:
        payload_file = Path(folder) / "payload.json"
        signature_file = Path(folder) / "signature.bin"
        payload_file.write_bytes(payload)
        signature_file.write_bytes(signature)
        try:
            result = subprocess.run(
                [openssl, "pkeyutl", "-verify", "-pubin", "-inkey", str(key),
                 "-sigfile", str(signature_file), "-rawin", "-in", str(payload_file)],
                capture_output=True, text=True, timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("OpenSSL est indisponible ou la vérification a expiré.") from error
    if result.returncode != 0:
        raise ValueError("Signature invalide : le catalogue n'est pas authentifié par cette clé.")
    return {
        "catalog": catalog,
        "catalog_version": version,
        "generated_at": generated_at,
        "valid_count": report["valid_count"],
        "warnings": report["warnings"],
    }


def merge_verified_catalog(path, verified):
    """Fusionne uniquement un catalogue déjà authentifié et mémorise sa version."""
    destination = Path(path)
    if not isinstance(verified, dict) or not isinstance(verified.get("catalog"), dict):
        raise ValueError("Résultat de vérification invalide.")
    version = verified.get("catalog_version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("Version signée invalide.")
    current = {"schema_version": 1, "apps": [], "signed_catalog_version": 0}
    if destination.exists():
        if destination.stat().st_size > MAX_CATALOG_BYTES:
            raise ValueError("Le catalogue local dépasse 1 Mo.")
        current = json.loads(destination.read_text(encoding="utf-8"))
        if not isinstance(current, dict) or current.get("schema_version") != 1:
            raise ValueError("Le catalogue local n'utilise pas le format v1.")
    previous = current.get("signed_catalog_version", 0)
    if isinstance(previous, bool) or not isinstance(previous, int) or version <= previous:
        raise ValueError("Cette version du catalogue a déjà été importée ou est plus ancienne.")
    existing = current.get("apps")
    incoming = verified["catalog"].get("apps")
    if not isinstance(existing, list) or not isinstance(incoming, list):
        raise ValueError("Liste d'applications locale ou distante invalide.")
    merged = list(existing)
    seen = {(str(item.get("name", "")).casefold(), str(item.get("kind", "")),
             str(item.get("target", "")).casefold())
            for item in merged if isinstance(item, dict)}
    added = 0
    for item in incoming:
        app = validate_community_catalog({"schema_version": 1, "apps": [item]})
        if app["errors"]:
            raise ValueError("Fiche distante invalide : " + "; ".join(app["errors"]))
        clean = item
        key = (clean["name"].casefold(), clean["kind"], clean["target"].casefold())
        if key not in seen:
            merged.append(clean)
            seen.add(key)
            added += 1
    if len(merged) > 200:
        raise ValueError("Le catalogue fusionné dépasserait 200 applications.")
    payload = {"schema_version": 1, "apps": merged,
               "signed_catalog_version": version}
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return added


def download_signed_catalog_bundle(url, timeout=20):
    """Télécharge un paquet signé depuis HTTPS, avec taille et redirection contrôlées."""
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("Adresse du catalogue invalide.")
    parsed = urllib.parse.urlparse(url.strip())
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.fragment):
        raise ValueError("Le catalogue distant doit utiliser une URL HTTPS valide.")
    request = urllib.request.Request(
        url.strip(),
        headers={"User-Agent": "Raspberry-Store", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = urllib.parse.urlparse(response.geturl())
            if final_url.scheme != "https" or not final_url.hostname:
                raise ValueError("La redirection du catalogue a quitté HTTPS.")
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_BUNDLE_BYTES:
                raise ValueError("Le paquet distant dépasse 1 Mo.")
            raw = response.read(MAX_BUNDLE_BYTES + 1)
    except (OSError, urllib.error.URLError, TimeoutError) as error:
        raise ValueError("Téléchargement du catalogue impossible : " + str(error)) from error
    if len(raw) > MAX_BUNDLE_BYTES:
        raise ValueError("Le paquet distant dépasse 1 Mo.")
    try:
        bundle = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Le serveur n'a pas renvoyé un paquet JSON valide.") from error
    if not isinstance(bundle, dict):
        raise ValueError("Le paquet distant doit être un objet JSON.")
    return bundle
