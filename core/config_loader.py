"""Chargement et validation de la configuration YAML (multi-projets)."""
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
TARGET_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")
HOST_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
NETWORK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# Une clé qui se termine ainsi est un secret en clair. 'token_env' (qui nomme une variable
# d'environnement) n'est pas concernée : elle ne se termine pas par 'token'.
SECRET_KEY_RE = re.compile(
    r"(token|password|passwd|secret|secret_?key|api_?key|private_?key)$", re.IGNORECASE)
# Réseau créé par la stack elle-même (utilisé par core.compose_generator) : interdit aux projets.
INTERNAL_NETWORK_NAME = "monitoring"


@dataclass(frozen=True)
class Config:
    projects: list
    plugins: dict = field(default_factory=dict)
    host_metrics: bool = False
    telegram_alerts: bool = False

class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Target:
    name: str
    host: str
    port: int
    metrics_path: str = "/metrics"


@dataclass(frozen=True)
class Project:
    name: str
    targets: list
    network: str | None = None

def job_name(project_name: str, target_name: str) -> str:
    """Nom du job Prometheus d'une cible (source unique, aussi utilisée par le generator)."""
    return f"{project_name}-{target_name}"


def _target(raw, project):
    if not isinstance(raw, dict):
        raise ConfigError(f"[{project}] target invalide")
    for key in ("name", "host", "port"):
        if key not in raw:
            raise ConfigError(f"[{project}] target : champ '{key}' manquant")

    name, host, port = raw["name"], raw["host"], raw["port"]
    if not isinstance(name, str) or not TARGET_NAME_RE.match(name):
        raise ConfigError(
            f"[{project}] nom de cible invalide : {name!r} "
            "(minuscules, chiffres, '-' et '_', 31 caractères maximum)")
    if not isinstance(host, str) or not HOST_RE.match(host):
        raise ConfigError(
            f"[{project}] hôte invalide : {host!r} "
            "(nom d'hôte ou adresse IPv4 attendu ; IPv6 non géré)")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ConfigError(f"[{project}] port invalide : {port}")

    metrics_path = raw.get("metrics_path", "/metrics")
    if (not isinstance(metrics_path, str) or not metrics_path.startswith("/")
            or any(char.isspace() for char in metrics_path)):
        raise ConfigError(
            f"[{project}] metrics_path invalide : {metrics_path!r} "
            "(doit commencer par '/', sans espace)")
    return Target(name, host, port, metrics_path)


def _network(value, project):
    if value is None:
        return None
    if not isinstance(value, str) or not NETWORK_RE.match(value):
        raise ConfigError(
            f"[{project}] nom de réseau invalide : {value!r} "
            "(lettres, chiffres, '_', '.' et '-', sans espace)")
    if value == INTERNAL_NETWORK_NAME:
        raise ConfigError(
            f"[{project}] le réseau '{value}' est réservé à la stack : choisis un autre nom")
    return value


def _project(raw):
    if not isinstance(raw, dict):
        raise ConfigError("Projet invalide (objet attendu)")
    name = raw.get("name", "")
    if not NAME_RE.match(str(name)):
        raise ConfigError(f"Nom de projet invalide : '{name}'")

    raw_targets = raw.get("targets")
    if raw_targets is None:
        raw_targets = []
    if not isinstance(raw_targets, list):
        raise ConfigError(f"[{name}] 'targets' doit être une liste")
    targets = [_target(t, name) for t in raw_targets]
    if not targets:
        raise ConfigError(f"[{name}] aucune target définie")
    names = [t.name for t in targets]
    if len(names) != len(set(names)):
        raise ConfigError(f"[{name}] noms de targets en double")
    return Project(name, targets, _network(raw.get("network"), name))


def _find_secret_keys(value, prefix=""):
    """Chemins des clés qui ressemblent à un secret en clair, à n'importe quelle profondeur."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}{key}"
            if SECRET_KEY_RE.search(str(key)):
                found.append(path)
            found.extend(_find_secret_keys(item, f"{path}."))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_find_secret_keys(item, f"{prefix}{index}."))
    return found


def _check_plugins(plugins):
    for pname, conf in plugins.items():
        found = _find_secret_keys(conf)
        if found:
            raise ConfigError(
                f"Plugin '{pname}' : secret en clair ({', '.join(sorted(found))}). "
                "Utilise une clé *_env (ex. token_env).")


def load_config(path) -> Config:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"Fichier introuvable : {p}")
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"Lecture impossible : {p} ({e})") from e
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"YAML invalide : {e}") from e
    if not isinstance(raw, dict):
        raise ConfigError("La racine du YAML doit être un objet")

    raw_projects = raw.get("projects")
    if raw_projects is None:
        raw_projects = []
    if not isinstance(raw_projects, list):
        raise ConfigError("'projects' doit être une liste")
    projects = [_project(x) for x in raw_projects]
    if not projects:
        raise ConfigError("Au moins un projet est requis")
    pnames = [x.name for x in projects]
    if len(pnames) != len(set(pnames)):
        raise ConfigError("Noms de projets en double")

    jobs = {}
    for project in projects:
        for target in project.targets:
            job = job_name(project.name, target.name)
            if job in jobs:
                raise ConfigError(
                    f"Les cibles '{jobs[job]}' et '{project.name}/{target.name}' produisent "
                    f"le même job Prometheus '{job}' : renomme l'une d'elles.")
            jobs[job] = f"{project.name}/{target.name}"

    plugins = raw.get("plugins")
    if plugins is None:
        plugins = {}
    if not isinstance(plugins, dict):
        raise ConfigError("'plugins' doit être un objet (nom du plugin : options)")
    _check_plugins(plugins)
    host_metrics = raw.get("host_metrics", False)
    if not isinstance(host_metrics, bool):
        raise ConfigError("'host_metrics' doit être true ou false")
    telegram_alerts = raw.get("telegram_alerts", False)
    if not isinstance(telegram_alerts, bool):
        raise ConfigError("'telegram_alerts' doit être true ou false")
    return Config(projects, plugins, host_metrics, telegram_alerts)
    
