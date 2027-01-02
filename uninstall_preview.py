"""Helpers for safe, read-only uninstall previews."""

from pathlib import Path


def build_uninstall_preview(folder, max_entries=500):
    """Return a bounded inventory without following symlinks or changing files."""
    root = Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Le dossier de l'application est introuvable.")

    entries = []
    total_bytes = 0
    omitted = 0
    inaccessible = 0

    for item in root.rglob("*"):
        try:
            relative = item.relative_to(root).as_posix()
            if item.is_symlink():
                label = relative + " [lien symbolique]"
            elif item.is_dir():
                label = relative + "/"
            elif item.is_file():
                label = relative
                total_bytes += item.stat().st_size
            else:
                label = relative + " [type spécial]"
        except OSError:
            label = "(élément inaccessible)"
            inaccessible += 1

        if len(entries) < max_entries:
            entries.append(label)
        else:
            omitted += 1

    return {
        "entries": entries,
        "total_bytes": total_bytes,
        "omitted": omitted,
        "inaccessible": inaccessible,
    }
