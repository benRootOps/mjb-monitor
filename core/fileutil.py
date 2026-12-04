"""Écriture des fichiers générés : idempotente, avec des droits lisibles par les conteneurs.

Choix importants :
- l'écriture se fait EN PLACE (pas de fichier temporaire puis rename) : le compose monte
  prometheus.yml comme fichier unique, et un rename créerait un nouvel inode que le
  conteneur déjà lancé ne verrait pas ;
- les droits sont fixés explicitement (fichiers 644, dossiers 755) pour ne pas dépendre de
  l'umask : Grafana et Prometheus tournent avec un autre utilisateur que le tien. Les
  fichiers générés ne contiennent aucun secret (uniquement des références ${VAR}).
"""
import os
from pathlib import Path

FILE_MODE = 0o644
DIR_MODE = 0o755


def ensure_dir(path) -> None:
    """Crée `path` et ses parents manquants en 755 (les dossiers existants ne sont pas touchés)."""
    path = Path(path)
    missing = []
    current = path
    while not current.exists() and current.parent != current:
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        directory.mkdir(exist_ok=True)
        os.chmod(directory, DIR_MODE)


def write_if_changed(path, content: str) -> bool:
    """Écrit `content` dans `path` s'il diffère ; renvoie True si le fichier a été (ré)écrit."""
    path = Path(path)
    if path.is_symlink():
        raise OSError(f"{path} : lien symbolique refusé (écriture à travers un lien interdite)")
    if path.is_file():
        try:
            unchanged = path.read_text(encoding="utf-8") == content
        except (OSError, UnicodeDecodeError):
            unchanged = False
        if unchanged:
            try:
                if (path.stat().st_mode & 0o777) != FILE_MODE:
                    os.chmod(path, FILE_MODE)
            except OSError:
                pass
            return False
    ensure_dir(path.parent)
    path.write_text(content, encoding="utf-8")
    os.chmod(path, FILE_MODE)
    return True
