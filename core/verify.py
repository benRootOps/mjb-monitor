"""Vérification de l'intégrité des fichiers générés (lecture seule).

Les fichiers de docker/generated sont montés dans les conteneurs (prometheus.yml, notifier.py,
provisioning Grafana) ou lus par Compose : qui peut les modifier peut faire exécuter du code.
La génération étant déterministe, on recalcule en mémoire ce que la configuration doit produire
et on le compare au disque. Rien n'est écrit, aucun lien symbolique n'est suivi.
"""
import difflib
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from core.config_loader import duration_seconds
from core.compose_generator import (
    NOTIFIER_DIR,
    NOTIFIER_FILE,
    notifier_script,
    render_compose,
    render_grafana_datasource,
)
from core.dashboard_generator import (
    DASHBOARD_FILE,
    PROVIDER_FILE,
    render_dashboard,
    render_provider,
)
from core.fileutil import FILE_MODE
from core.generator import render_prometheus_config

OK, WARN, FAIL = "OK", "WARN", "FAIL"
DIFF_LINES = 10
MAX_SIZE = 5_000_000        # un fichier généré fait quelques Ko : au-delà, on ne le lit pas
IGNORED = {".gitkeep"}
GROUP_OTHER_WRITE = 0o022
OTHER_WRITE = 0o002


@dataclass(frozen=True)
class Finding:
    level: str
    path: str
    message: str
    detail: str = ""


def expected_files(config) -> dict:
    """Chemin relatif -> contenu exact que la configuration doit produire."""
    files = {
        "prometheus.yml": render_prometheus_config(config),
        "docker-compose.yml": render_compose(config),
        "grafana/provisioning/datasources/prometheus.yml": render_grafana_datasource(),
        f"grafana/provisioning/dashboards/{PROVIDER_FILE}": render_provider(),
        f"grafana/provisioning/dashboards/{DASHBOARD_FILE}": render_dashboard(
            config.host_metrics, duration_seconds(config.scrape_interval)),}
    if config.telegram_alerts:
        files[f"{NOTIFIER_DIR}/{NOTIFIER_FILE}"] = notifier_script()
    return files


def _expected_dirs(files) -> set:
    dirs = set()
    for rel in files:
        parent = Path(rel).parent
        while parent.as_posix() != ".":
            dirs.add(parent.as_posix())
            parent = parent.parent
    return dirs


def _safe(text: str) -> str:
    """Neutralise les caractères de contrôle (séquences d'échappement du terminal)."""
    return "".join(char if char.isprintable() else "?" for char in text)


def _diff(expected: str, actual: str) -> str:
    lines = list(difflib.unified_diff(
        expected.splitlines(), actual.splitlines(), "attendu", "sur disque",
        lineterm="", n=0))
    shown = [_safe(line)[:160] for line in lines[:DIFF_LINES]]
    if len(lines) > DIFF_LINES:
        shown.append(f"... ({len(lines) - DIFF_LINES} ligne(s) de plus)")
    return "\n".join(shown)


def _metadata(path, label, findings, bad_bits, expected_mode=None, want_dir=False):
    """Contrôles communs, sans suivre les liens symboliques.

    None : élément inutilisable (lien, mauvais type, illisible) ; sinon True s'il est sain."""
    try:
        info = path.lstat()
    except OSError as e:
        findings.append(Finding(FAIL, label, f"illisible ({e.__class__.__name__})"))
        return None
    if stat.S_ISLNK(info.st_mode):
        findings.append(Finding(FAIL, label, "lien symbolique (un vrai fichier ou dossier est attendu)"))
        return None
    if stat.S_ISDIR(info.st_mode) != want_dir:
        findings.append(Finding(FAIL, label, "type inattendu (fichier à la place d'un dossier, ou l'inverse)"))
        return None
    healthy = True
    if hasattr(os, "geteuid") and info.st_uid not in (os.geteuid(), 0):
        findings.append(Finding(FAIL, label, f"appartient à un autre utilisateur (uid {info.st_uid})"))
        healthy = False
    mode = stat.S_IMODE(info.st_mode)
    if mode & bad_bits:
        fix = f"chmod {'755' if want_dir else '644'} {path}"
        findings.append(Finding(
            FAIL, label, f"modifiable par d'autres utilisateurs (droits {mode:03o}). Corrige : {fix}"))
        healthy = False
    elif expected_mode is not None and mode != expected_mode:
        findings.append(Finding(
            WARN, label,
            f"droits inattendus ({mode:03o} au lieu de {expected_mode:03o}). "
            f"Corrige : chmod {expected_mode:03o} {path}"))
        healthy = False
    return healthy


def _check_file(root, rel, expected, findings):
    path = root / rel
    if not os.path.lexists(path):
        findings.append(Finding(FAIL, rel, "absent : lance 'up' pour le générer"))
        return
    healthy = _metadata(path, rel, findings, GROUP_OTHER_WRITE, FILE_MODE)
    if healthy is None:
        return
    if path.lstat().st_size > MAX_SIZE:
        findings.append(Finding(FAIL, rel, "taille anormale : contenu non lu"))
        return
    try:
        actual = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        findings.append(Finding(FAIL, rel, "contenu illisible (UTF-8 attendu)"))
        return
    if actual != expected:
        findings.append(Finding(
            FAIL, rel, "modifié : différent de ce que la configuration produit",
            _diff(expected, actual)))
    elif healthy:
        findings.append(Finding(OK, rel, ""))


def _flag_unexpected(rel, kind, findings):
    if rel.split("/")[0] == "grafana":
        findings.append(Finding(FAIL, rel, f"{kind} inattendu : Grafana le chargerait"))
    else:
        findings.append(Finding(
            WARN, rel, f"{kind} inattendu (reste d'une ancienne configuration ?)"))


def _check_unexpected(root, files, dirs, findings):
    for current, dirnames, filenames in os.walk(root):
        base = Path(current)
        for name in sorted(dirnames):
            rel = (base / name).relative_to(root).as_posix()
            if rel not in dirs:
                _flag_unexpected(rel + "/", "dossier", findings)
                dirnames.remove(name)       # inutile de descendre dans un dossier déjà signalé
        for name in sorted(filenames):
            rel = (base / name).relative_to(root).as_posix()
            if rel not in files and rel not in IGNORED:
                _flag_unexpected(rel, "fichier", findings)


def _check_config_file(path) -> list:
    label = f"configuration {path}"
    try:
        info = Path(path).stat()
    except OSError:
        return []
    findings = []
    if hasattr(os, "geteuid") and info.st_uid not in (os.geteuid(), 0):
        findings.append(Finding(FAIL, label, f"appartient à un autre utilisateur (uid {info.st_uid})"))
    # Écriture par le groupe tolérée : sous Ubuntu, le groupe est privé à l'utilisateur.
    if stat.S_IMODE(info.st_mode) & OTHER_WRITE:
        findings.append(Finding(FAIL, label, "modifiable par tous les utilisateurs"))
    if not findings:
        findings.append(Finding(OK, label, ""))
    return findings


def verify(config, output_dir, config_path=None) -> list:
    """Compare le dossier généré à ce que `config` doit produire. Ne modifie rien."""
    root = Path(output_dir)
    findings = []
    if config_path is not None:
        findings.extend(_check_config_file(config_path))
    if not os.path.lexists(root):
        findings.append(Finding(
            FAIL, str(root), "dossier introuvable : lance 'up' pour générer les fichiers"))
        return findings
    if _metadata(root, str(root), findings, OTHER_WRITE, want_dir=True) is None:
        return findings
    files = expected_files(config)
    dirs = _expected_dirs(files)
    for rel in sorted(dirs):
        path = root / rel
        if os.path.lexists(path):       # une absence est signalée par les fichiers
            _metadata(path, rel + "/", findings, GROUP_OTHER_WRITE, want_dir=True)
    for rel, expected in files.items():
        _check_file(root, rel, expected, findings)
    _check_unexpected(root, files, dirs, findings)
    return findings


def has_failures(findings) -> bool:
    return any(f.level == FAIL for f in findings)


def format_findings(findings, output_dir) -> str:
    lines = [f"Vérification des fichiers générés ({output_dir})"]
    for f in findings:
        lines.append(f"[{f.level}] {f.path}" + (f" : {f.message}" if f.message else ""))
        lines.extend(f"    {line}" for line in f.detail.splitlines())
    counts = {level: sum(1 for f in findings if f.level == level) for level in (OK, WARN, FAIL)}
    lines.append(f"Résultat : {counts[OK]} conforme(s), {counts[WARN]} avertissement(s), "
                 f"{counts[FAIL]} anomalie(s)")
    if counts[FAIL]:
        lines.append("Des fichiers ne correspondent pas à la configuration. Cherche pourquoi "
                     "avant de redémarrer la stack ; 'mjb-monitor up' régénère les fichiers.")
    return "\n".join(lines)