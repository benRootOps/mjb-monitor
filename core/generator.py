"""Génération de prometheus.yml (un seul fichier, tous les projets).

Aucun secret n'est écrit ici : le generator ne lit que les projets et leurs targets.
La sortie est déterministe (même config -> même fichier), donc idempotente.
"""
from pathlib import Path

import yaml

from core.config_loader import Config, DEFAULT_SCRAPE_INTERVAL, job_name

from core.fileutil import write_if_changed

DEFAULT_OUTPUT_DIR = Path("docker/generated")
SCRAPE_INTERVAL = "15s"
SCRAPE_INTERVAL = DEFAULT_SCRAPE_INTERVAL
HOST_JOB = "node"  # sans '-' : ne peut jamais entrer en collision avec un job projet-cible
NODE_EXPORTER_HOST = "node-exporter"
NODE_EXPORTER_PORT = 9100

def build_prometheus_config(config: Config) -> dict:
    """Construit la structure Prometheus : un job par target, labels project/target."""
    scrape_configs = []
    for project in config.projects:
        for target in project.targets:
            scrape_configs.append({
                "job_name": job_name(project.name, target.name),
                "metrics_path": target.metrics_path,
                "static_configs": [{
                    "targets": [f"{target.host}:{target.port}"],
                    "labels": {"project": project.name, "target": target.name},
                }],
            })
    if config.host_metrics:
        scrape_configs.append({
            "job_name": HOST_JOB,
            "static_configs": [{
                "targets": [f"{NODE_EXPORTER_HOST}:{NODE_EXPORTER_PORT}"],
            }],
        })
    return {
        "global": {
            "scrape_interval": config.scrape_interval,
            "scrape_timeout": config.scrape_timeout,
            "evaluation_interval": config.scrape_interval,
        },
        "scrape_configs": scrape_configs,
    }


def render_prometheus_config(config: Config) -> str:
    header = "# Fichier généré par MJB Monitor Agent : ne pas modifier à la main.\n"
    body = yaml.safe_dump(build_prometheus_config(config),
                          sort_keys=False, default_flow_style=False, width=1000)
    return header + body


def write_prometheus_config(config: Config, output_dir=DEFAULT_OUTPUT_DIR) -> Path:
    """Écrit prometheus.yml dans output_dir et renvoie son chemin."""
    path = Path(output_dir) / "prometheus.yml"
    write_if_changed(path, render_prometheus_config(config))
    return path
