"""Génération du docker-compose.yml (Prometheus + Grafana) et du provisioning Grafana.

Principes :
- aucun secret écrit en clair : seules des références ${VAR} sont générées ;
- le mot de passe Grafana est obligatoire (compose échoue s'il n'est pas défini) ;
- Prometheus rejoint les réseaux Docker externes déclarés par les projets ;
- si un projet n'a pas de réseau, fallback sur host.docker.internal ;
- ports publiés sur 127.0.0.1 uniquement ;
- sortie déterministe (idempotente).
"""
from pathlib import Path
import hashlib
import yaml
from core.config_loader import INTERNAL_NETWORK_NAME, Config, duration_seconds
from core.dashboard_generator import write_dashboards
from core.fileutil import write_if_changed
from core.generator import (DEFAULT_OUTPUT_DIR, NODE_EXPORTER_HOST,
                            write_prometheus_config)

PROMETHEUS_DEFAULT_IMAGE = "prom/prometheus:v3.14.0"
GRAFANA_DEFAULT_IMAGE = "grafana/grafana:13.2.0"

# Images écrites dans le compose : épinglées par défaut, surchargeables par variable
# d'environnement (PROMETHEUS_IMAGE / GRAFANA_IMAGE), utile hors connexion.
PROMETHEUS_IMAGE = "${PROMETHEUS_IMAGE:-" + PROMETHEUS_DEFAULT_IMAGE + "}"
GRAFANA_IMAGE = "${GRAFANA_IMAGE:-" + GRAFANA_DEFAULT_IMAGE + "}"
INTERNAL_NETWORK = INTERNAL_NETWORK_NAME
HOST_ALIAS = "host.docker.internal"
HEADER = "# Fichier généré par MJB Monitor Agent : ne pas modifier à la main.\n"


NODE_EXPORTER_DEFAULT_IMAGE = "prom/node-exporter:v1.8.2"
NODE_EXPORTER_IMAGE = "${NODE_EXPORTER_IMAGE:-" + NODE_EXPORTER_DEFAULT_IMAGE + "}"

NOTIFIER_DEFAULT_IMAGE = "python:3.10-slim"
NOTIFIER_IMAGE = "${NOTIFIER_IMAGE:-" + NOTIFIER_DEFAULT_IMAGE + "}"
NOTIFIER_SERVICE = "notifier"
NOTIFIER_DIR = "notifier"
NOTIFIER_FILE = "notifier.py"
NOTIFIER_INIT_SERVICE = "notifier-init"
NOTIFIER_USER = "65534:65534"   # nobody : le notifier n'a besoin d'aucun droit

def notifier_script() -> str:
    """Texte du notifier (core/notifier.py), copié tel quel dans le dossier généré."""
    return (Path(__file__).parent / "notifier.py").read_text(encoding="utf-8")

def project_networks(config: Config) -> list:
    """Réseaux externes déclarés par les projets (sans doublon, ordre stable)."""
    seen = []
    for project in config.projects:
        if project.network and project.network not in seen:
            seen.append(project.network)
    return seen


def needs_host_fallback(config: Config) -> bool:
    """Vrai si Prometheus doit connaître l'alias host.docker.internal : un projet sans réseau
    (fallback) ou une cible qui l'utilise explicitement."""
    return any(not p.network or any(t.host == HOST_ALIAS for t in p.targets)
               for p in config.projects)


def build_compose(config: Config) -> dict:
    external = project_networks(config)
    if INTERNAL_NETWORK in external:
        raise ValueError(f"Le réseau '{INTERNAL_NETWORK}' est réservé à la stack")

    prometheus = {
        "image": PROMETHEUS_IMAGE,
        "restart": "unless-stopped",
        "volumes": [
            "./prometheus.yml:/etc/prometheus/prometheus.yml:ro",
            "prometheus-data:/prometheus",
        ],
        "ports": ["127.0.0.1:${PROMETHEUS_PORT:-9090}:9090"],
        "networks": [INTERNAL_NETWORK] + external,
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
        "read_only": True,
        "tmpfs": ["/tmp"],
    }
    if needs_host_fallback(config):
        prometheus["extra_hosts"] = [f"{HOST_ALIAS}:host-gateway"]

    grafana = {
        "image": GRAFANA_IMAGE,
        "restart": "unless-stopped",
        "depends_on": ["prometheus"],
        "environment": [
            "GF_SECURITY_ADMIN_PASSWORD=${GRAFANA_ADMIN_PASSWORD:?GRAFANA_ADMIN_PASSWORD requis}",
            "GF_USERS_ALLOW_SIGN_UP=false",
        ],
        "volumes": [
            "grafana-data:/var/lib/grafana",
            "./grafana/provisioning:/etc/grafana/provisioning:ro",
        ],
        "ports": ["127.0.0.1:${GRAFANA_PORT:-3000}:3000"],
        "networks": [INTERNAL_NETWORK],
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
    }

    networks = {INTERNAL_NETWORK: {}}
    for name in external:
        networks[name] = {"external": True}

    services = {"prometheus": prometheus, "grafana": grafana}
    volumes = {"prometheus-data": {}, "grafana-data": {}}
    if config.host_metrics:
        services[NODE_EXPORTER_HOST] = {
            "image": NODE_EXPORTER_IMAGE,
            "restart": "unless-stopped",
            "command": ["--path.rootfs=/host"],
            "volumes": ["/:/host:ro,rslave"],
            "networks": [INTERNAL_NETWORK],
            "security_opt": ["no-new-privileges:true"],
            "cap_drop": ["ALL"],
            "read_only": True,
      
        }
    if config.telegram_alerts:
        version = hashlib.sha256(notifier_script().encode("utf-8")).hexdigest()[:12]
        services[NOTIFIER_INIT_SERVICE] = {
            "image": NOTIFIER_IMAGE,
            "restart": "no",
            "user": "0:0",
            "command": ["chown", "-R", NOTIFIER_USER, "/data"],
            "volumes": ["notifier-data:/data"],
            "network_mode": "none",
            "security_opt": ["no-new-privileges:true"],
            "read_only": True,
            "cap_drop": ["ALL"],
            "cap_add": ["CHOWN"],
        }
        services[NOTIFIER_SERVICE] = {
            "image": NOTIFIER_IMAGE,
            "restart": "unless-stopped",
            "user": NOTIFIER_USER,
            "command": ["python", "-u", "/app/notifier.py"],
            "depends_on": {
                "prometheus": {"condition": "service_started"},
                NOTIFIER_INIT_SERVICE: {"condition": "service_completed_successfully"},
            },
            "environment": [
                "TELEGRAM_TOKEN=${TELEGRAM_TOKEN:-}",
                "TELEGRAM_CHAT_ID=${TELEGRAM_CHAT_ID:-}",
                "TZ=${TZ:-Africa/Douala}",
                "PROMETHEUS_URL=http://prometheus:9090",
                "NOTIFIER_DATA_DIR=/data",
                f"MJB_NOTIFIER_VERSION={version}",
            ],
            "volumes": [
                f"./{NOTIFIER_DIR}/{NOTIFIER_FILE}:/app/{NOTIFIER_FILE}:ro",
                "notifier-data:/data",
            ],
            "networks": [INTERNAL_NETWORK],
            "security_opt": ["no-new-privileges:true"],
            "read_only": True,
            "tmpfs": ["/tmp"],
            "cap_drop": ["ALL"],
            "pids_limit": 64,
            "mem_limit": "128m",
        }
        volumes["notifier-data"] = {}
    return {
        "name": "mjb-monitor",
        "services": services,
        "volumes": volumes,
        "networks": networks,
    }

def build_grafana_datasource() -> dict:
    return {
        "apiVersion": 1,
        "datasources": [{
            "name": "Prometheus",
            "type": "prometheus",
            "access": "proxy",
            "url": "http://prometheus:9090",
            "isDefault": True,
        }],
    }


def _dump(data: dict) -> str:
    return HEADER + yaml.safe_dump(data, sort_keys=False, default_flow_style=False, width=1000)


def render_compose(config: Config) -> str:
    return _dump(build_compose(config))


def render_grafana_datasource() -> str:
    return _dump(build_grafana_datasource())


def write_compose(config: Config, output_dir=DEFAULT_OUTPUT_DIR) -> Path:
    """Écrit docker-compose.yml et le datasource Grafana ; renvoie le chemin du compose."""
    out = Path(output_dir)
    compose_path = out / "docker-compose.yml"
    write_if_changed(compose_path, render_compose(config))
    write_if_changed(
        out / "grafana" / "provisioning" / "datasources" / "prometheus.yml",
        render_grafana_datasource(),
    )
    return compose_path


def write_notifier(output_dir=DEFAULT_OUTPUT_DIR) -> Path:
    """Copie le notifier dans le dossier généré (monté en lecture seule dans le conteneur)."""
    path = Path(output_dir) / NOTIFIER_DIR / NOTIFIER_FILE
    write_if_changed(path, notifier_script())
    return path


def generate_all(config: Config, output_dir=DEFAULT_OUTPUT_DIR) -> dict:
    """Génère tous les fichiers de la stack et renvoie leurs chemins."""
    paths = {
        "prometheus": write_prometheus_config(config, output_dir),
        "compose": write_compose(config, output_dir),
        "dashboard": write_dashboards(output_dir, config.host_metrics,
                                      duration_seconds(config.scrape_interval)),
    }
    if config.telegram_alerts:
        paths["notifier"] = write_notifier(output_dir)
    return paths
