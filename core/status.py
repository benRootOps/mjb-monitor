"""État des cibles : interroge l'API de Prometheus (lecture seule) et le croise avec la config."""
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from dataclasses import dataclass, field

from core.generator import HOST_JOB

UP, DOWN, UNKNOWN, NOT_LOADED = "UP", "DOWN", "UNKNOWN", "NOT_LOADED"
DEFAULT_PROMETHEUS_PORT = 9090
DEFAULT_GRAFANA_PORT = 3000
STATE_LABELS = {UP: "[UP]", DOWN: "[DOWN]", UNKNOWN: "[?]", NOT_LOADED: "[ABSENTE]"}


@dataclass(frozen=True)
class TargetStatus:
    name: str
    address: str
    state: str
    detail: str = ""


@dataclass(frozen=True)
class ProjectStatus:
    name: str
    targets: list


@dataclass(frozen=True)
class Report:
    projects: list
    extras: list
    host: list = field(default_factory=list)

def _port_from_env(var: str, default: int, env=None) -> int:
    env = os.environ if env is None else env
    raw = env.get(var, "") or str(default)
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise ValueError(f"{var} invalide : '{raw}' (nombre entre 1 et 65535 attendu)")
    return port


def prometheus_url(env=None) -> str:
    return f"http://127.0.0.1:{_port_from_env('PROMETHEUS_PORT', DEFAULT_PROMETHEUS_PORT, env)}"


def grafana_url(env=None) -> str:
    return f"http://127.0.0.1:{_port_from_env('GRAFANA_PORT', DEFAULT_GRAFANA_PORT, env)}"


def fetch_targets(base_url: str, timeout: float = 5.0):
    """Cibles actives vues par Prometheus, ou None si l'API est injoignable ou invalide."""
    try:
        with urllib.request.urlopen(f"{base_url}/api/v1/targets", timeout=timeout) as response:
            payload = json.load(response)
        if payload.get("status") != "success":
            return None
        return list(payload["data"]["activeTargets"])
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _state_of(health) -> str:
    health = str(health or "unknown").lower()
    if health == "up":
        return UP
    if health == "down":
        return DOWN
    return UNKNOWN


def _duration(raw):
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return f"scrape {round(raw * 1000)} ms"
    return ""


def build_report(config, active) -> Report:
    config_keys = {(p.name, t.name) for p in config.projects for t in p.targets}
    index, extras, host = {}, [], []
    for item in active:
        labels = item.get("labels") or {}
        if labels.get("job") == HOST_JOB and "project" not in labels:
            state = _state_of(item.get("health"))
            if state == UP:
                detail = _duration(item.get("lastScrapeDuration"))
            elif state == DOWN:
                detail = str(item.get("lastError") or "cause inconnue")
            else:
                detail = "pas encore collectée"
            host.append(TargetStatus("serveur", str(item.get("scrapeUrl", "?")), state, detail))
            continue
        key = (labels.get("project"), labels.get("target"))
        if key in config_keys:
            index[key] = item
        else:
            extras.append(TargetStatus(
                name=str(labels.get("job", "?")),
                address=str(item.get("scrapeUrl", "?")),
                state=_state_of(item.get("health")),
                detail="hors configuration"))

    projects = []
    for project in config.projects:
        statuses = []
        for target in project.targets:
            address = f"{target.host}:{target.port}"
            item = index.get((project.name, target.name))
            if item is None:
                statuses.append(TargetStatus(
                    target.name, address, NOT_LOADED,
                    "absente de Prometheus : relance 'up' après un changement de config"))
                continue
            state = _state_of(item.get("health"))
            if state == UP:
                detail = _duration(item.get("lastScrapeDuration"))
            elif state == DOWN:
                detail = str(item.get("lastError") or "cause inconnue")
            else:
                detail = "pas encore collectée"
            statuses.append(TargetStatus(target.name, address, state, detail))
        projects.append(ProjectStatus(project.name, statuses))
    return Report(projects, extras, host)


def _all_statuses(report):
    return [t for p in report.projects for t in p.targets]


def counts(report) -> dict:
    statuses = _all_statuses(report)
    return {state: sum(1 for t in statuses if t.state == state)
            for state in (UP, DOWN, UNKNOWN, NOT_LOADED)}


def all_up(report) -> bool:
    statuses = _all_statuses(report) + list(report.host)
    return bool(statuses) and all(t.state == UP for t in statuses)


def format_report(report, prometheus: str, grafana: str = "") -> str:
    lines = [f"MJB Monitor - état des cibles (Prometheus : {prometheus})"]
    if grafana:
        lines.append(f"Grafana : {grafana}")
    lines.append("")

    rows = _all_statuses(report) + list(report.host) + list(report.extras)
    name_w = max((len(t.name) for t in rows), default=0)
    addr_w = max((len(t.address) for t in rows), default=0)
    label_w = max(len(label) for label in STATE_LABELS.values())

    def line(target):
        text = (f"  {STATE_LABELS[target.state]:<{label_w}}  "
                f"{target.name:<{name_w}}  {target.address:<{addr_w}}")
        return f"{text}  {target.detail}".rstrip()

    for project in report.projects:
        lines.append(f"Projet {project.name}")
        lines.extend(line(t) for t in project.targets)
    if report.host:
        lines.append("Serveur")
        lines.extend(line(t) for t in report.host)
    if report.extras:
        lines.append("Hors configuration")
        lines.extend(line(t) for t in report.extras)
    
    c = counts(report)
    lines.append("")
    lines.append(f"Bilan : {c[UP]} UP, {c[DOWN]} DOWN, {c[UNKNOWN]} inconnue(s), "
                 f"{c[NOT_LOADED]} absente(s)")
    return "\n".join(lines)
