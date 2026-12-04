"""Lecture et écriture d'un fichier .env (lignes KEY=VALUE), sans dépendance externe.

Règles volontairement simples : pas d'expansion de variables ($VAR), pas de valeurs sur
plusieurs lignes. Les valeurs ne sont jamais affichées par ce module.
"""
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ENV_FILE_MODE = 0o600


@dataclass(frozen=True)
class LoadResult:
    exists: bool = False
    loaded: tuple = ()          # variables prises dans le fichier
    kept: tuple = ()            # variables déjà définies dans l'environnement (elles gagnent)
    ignored_lines: tuple = ()   # numéros des lignes qui ne sont pas au format KEY=VALUE
    too_open: bool = False      # fichier lisible par le groupe ou les autres
    error: str = ""


def _clean_value(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    comment = value.find(" #")  # commentaire de fin de ligne, seulement pour une valeur non quotée
    return value[:comment].rstrip() if comment != -1 else value


def parse_env(text: str):
    """Renvoie (valeurs, numéros des lignes ignorées)."""
    values, ignored = {}, []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not KEY_RE.match(key):
            ignored.append(number)
            continue
        values[key] = _clean_value(value.strip())
    return values, ignored


def is_too_open(path) -> bool:
    """Vrai si le fichier est accessible au groupe ou aux autres (il devrait être en 600)."""
    try:
        return bool(stat.S_IMODE(Path(path).stat().st_mode) & 0o077)
    except OSError:
        return False


def load_env_file(path, environ=None) -> LoadResult:
    """Charge `path` dans `environ` (os.environ par défaut). L'environnement existant gagne."""
    environ = os.environ if environ is None else environ
    path = Path(path)
    if not path.is_file():
        return LoadResult()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return LoadResult(exists=True, error=str(error))
    values, ignored = parse_env(text)
    loaded, kept = [], []
    for key, value in values.items():
        if environ.get(key):
            kept.append(key)
        else:
            environ[key] = value
            loaded.append(key)
    return LoadResult(exists=True, loaded=tuple(loaded), kept=tuple(kept),
                      ignored_lines=tuple(ignored), too_open=is_too_open(path))


def _format_value(value) -> str:
    text = str(value)
    if text and not any(char in text for char in " #\"'"):
        return text
    if '"' not in text:
        return f'"{text}"'
    if "'" not in text:
        return f"'{text}'"
    raise ValueError("valeur impossible à écrire dans un fichier .env (guillemets des deux types)")


def set_env_value(path, key: str, value) -> None:
    """Crée ou met à jour `key` dans `path`, en gardant les autres lignes et commentaires.

    Un nouveau fichier est créé en 600 ; un fichier existant garde ses droits."""
    if not KEY_RE.match(key):
        raise ValueError(f"nom de variable invalide : {key!r}")
    path = Path(path)
    new_line = f"{key}={_format_value(value)}"
    if not path.is_file():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, ENV_FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(new_line + "\n")
        return
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, existing in enumerate(lines):
        candidate = existing.strip()
        if candidate.startswith("#"):
            continue
        if candidate.startswith("export "):
            candidate = candidate[len("export "):].lstrip()
        if candidate.partition("=")[0].strip() == key:
            lines[index] = new_line
            break
    else:
        lines.append(new_line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
