"""Génération du dashboard Grafana « vue d'ensemble » et de son provisioning.

Le dashboard est statique : il s'adapte tout seul aux projets grâce à la variable
`project` (alimentée par le label `project` posé par le generator Prometheus).
La datasource est choisie via une variable `datasource` : aucun uid n'est codé en dur.
"""
import json
from pathlib import Path

import yaml
from core.fileutil import write_if_changed
from core.generator import DEFAULT_OUTPUT_DIR, HOST_JOB
HOST = f'job="{HOST_JOB}"'
REAL_FS = 'fstype!~"tmpfs|devtmpfs|overlay|squashfs|ramfs"'
def cpu_expr(window="1m"):
    return f'100 - avg(rate(node_cpu_seconds_total{{{HOST},mode="idle"}}[{window}])) * 100'


def rate_window(scrape_seconds: int) -> str:
    """Fenêtre d'un rate() : au moins 4 relevés, jamais moins d'une minute."""
    seconds = max(60, 4 * scrape_seconds)
    return f"{seconds // 60}m" if seconds % 60 == 0 else f"{seconds}s"


CPU_EXPR = cpu_expr()

RAM_EXPR = (f'100 * (1 - node_memory_MemAvailable_bytes{{{HOST}}}'
            f' / node_memory_MemTotal_bytes{{{HOST}}})')
DISK_EXPR = (f'100 * (1 - node_filesystem_avail_bytes{{{HOST},{REAL_FS}}}'
             f' / node_filesystem_size_bytes{{{HOST},{REAL_FS}}})')

DASHBOARD_UID = "mjb-overview"
DASHBOARD_TITLE = "MJB Monitor - Vue d'ensemble"
DASHBOARD_FILE = "mjb-overview.json"
PROVIDER_FILE = "provider.yml"
DASHBOARD_FOLDER = "MJB Monitor"
# Chemin vu depuis le conteneur Grafana (./grafana/provisioning est monté en lecture seule).
CONTAINER_DASHBOARDS_PATH = "/etc/grafana/provisioning/dashboards"

DATASOURCE = {"type": "prometheus", "uid": "${datasource}"}
FILTER = f'project=~"$project",job!="{HOST_JOB}"'

UP_DOWN_MAPPINGS = [{
    "type": "value",
    "options": {
        "0": {"text": "DOWN", "color": "red", "index": 0},
        "1": {"text": "UP", "color": "green", "index": 1},
    },
}]
NO_DATA_COLOR = "#7f7f7f"
UP_STEPS = [{"color": NO_DATA_COLOR, "value": None},
            {"color": "red", "value": 0}, {"color": "green", "value": 1}]
DOWN_STEPS = [{"color": NO_DATA_COLOR, "value": None},
              {"color": "green", "value": 0}, {"color": "red", "value": 1}]
COUNT_STEPS = [{"color": NO_DATA_COLOR, "value": None}, {"color": "green", "value": 1}]



def _target(expr, legend=None, instant=False, fmt=None):
    target = {"refId": "A", "datasource": DATASOURCE, "expr": expr}
    if legend:
        target["legendFormat"] = legend
    if instant:
        target["instant"] = True
        target["range"] = False
    if fmt:
        target["format"] = fmt
    return target

def _stat(panel_id, title, expr, x, steps):
    return {
        "id": panel_id,
        "type": "stat",
        "title": title,
        "datasource": DATASOURCE,
        "gridPos": {"x": x, "y": 0, "w": 8, "h": 4},
        "targets": [_target(expr, instant=True)],
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": steps},
                "unit": "none",
                "decimals": 0,
                "noValue": "Pas de données",
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "background",
            "graphMode": "none",
            "textMode": "value",
        },
    }
def _timeseries(panel_id, title, expr, unit, x, y, w=12, legend="{{project}} / {{target}}"):
    return {
        "id": panel_id,
        "type": "timeseries",
        "title": title,
        "datasource": DATASOURCE,
        "gridPos": {"x": x, "y": y, "w": w, "h": 8},
        "targets": [_target(expr, legend=legend)],
        "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
        "options": {"legend": {"displayMode": "list", "placement": "bottom"}},
    }


def _gauge(panel_id, title, expr, x):
    steps = [{"color": "green", "value": None},
             {"color": "orange", "value": 70},
             {"color": "red", "value": 90}]
    return {
        "id": panel_id,
        "type": "gauge",
        "title": title,
        "datasource": DATASOURCE,
        "gridPos": {"x": x, "y": 29, "w": 8, "h": 6},
        "targets": [_target(expr, instant=True)],
        "fieldConfig": {
            "defaults": {
                "unit": "percent", "min": 0, "max": 100, "decimals": 1,
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": steps},
            },
            "overrides": [],
        },
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}},
    }


def build_dashboard(host_metrics: bool = False, scrape_seconds: int = 15) -> dict:
    panels = [
        _stat(1, "Cibles UP",
              f"count(up{{{FILTER}}} == 1) or (count(up{{{FILTER}}}) * 0)", x=0,
              steps=UP_STEPS),
        _stat(2, "Cibles DOWN",
              f"count(up{{{FILTER}}} == 0) or (count(up{{{FILTER}}}) * 0)", x=8,
              steps=DOWN_STEPS),
        _stat(3, "Projets",
              f"count(count by (project) (up{{{FILTER}}}))", x=16, steps=COUNT_STEPS),
        {
            "id": 4,
            "type": "state-timeline",
            "title": "État des cibles (UP / DOWN)",
            "datasource": DATASOURCE,
            "gridPos": {"x": 0, "y": 4, "w": 24, "h": 9},
            "targets": [_target(f"up{{{FILTER}}}", legend="{{project}} / {{target}}")],
            "fieldConfig": {
                "defaults": {
                    "mappings": UP_DOWN_MAPPINGS,
                    "color": {"mode": "thresholds"},
                    "custom": {"fillOpacity": 80},
                },
                "overrides": [],
            },
            "options": {
                "mergeValues": True,
                "showValue": "never",
                "rowHeight": 0.8,
                "legend": {"showLegend": False},
            },
        },
        _timeseries(5, "Durée du scrape",
                    f"scrape_duration_seconds{{{FILTER}}}", "s", x=0, y=13),
        _timeseries(6, "Échantillons collectés",
                    f"scrape_samples_scraped{{{FILTER}}}", "short", x=12, y=13),
        {
            "id": 7,
            "type": "table",
            "title": "Détail des cibles",
            "datasource": DATASOURCE,
            "gridPos": {"x": 0, "y": 21, "w": 24, "h": 8},
            "targets": [_target(f"up{{{FILTER}}}", instant=True, fmt="table")],
            "transformations": [{
                "id": "organize",
                "options": {
                    "excludeByName": {"Time": True, "__name__": True, "job": True},
                    "renameByName": {"Value": "État", "instance": "Instance",
                                     "project": "Projet", "target": "Cible"},
                },
            }],
            "fieldConfig": {
                "defaults": {},
                "overrides": [{
                    "matcher": {"id": "byName", "options": "État"},
                    "properties": [
                        {"id": "mappings", "value": UP_DOWN_MAPPINGS},
                        {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                    ],
                }],
            },
            "options": {"showHeader": True},
        },
    ]
    if host_metrics:
        cpu = cpu_expr(rate_window(scrape_seconds))
        panels += [
            _gauge(8, "CPU serveur", cpu, x=0),
            _gauge(9, "RAM serveur", RAM_EXPR, x=8),
            _gauge(10, "Disque (le plus rempli)", f"max({DISK_EXPR})", x=16),
            _timeseries(11, "CPU (%)", cpu, "percent", x=0, y=35, w=8, legend="CPU"),
            _timeseries(12, "RAM (%)", RAM_EXPR, "percent", x=8, y=35, w=8, legend="RAM"),
            _timeseries(13, "Disque par point de montage (%)", DISK_EXPR, "percent",
                        x=16, y=35, w=8, legend="{{mountpoint}}"),
        ]
    return {
        "uid": DASHBOARD_UID,
        "title": DASHBOARD_TITLE,
        "tags": ["mjb-monitor"],
        "timezone": "browser",
        "schemaVersion": 39,
        "version": 1,
        "editable": True,
        "refresh": "10s",
        "timepicker": {"refresh_intervals": ["5s", "10s", "30s", "1m", "5m"]},
        "time": {"from": "now-1h", "to": "now"},
        "templating": {"list": [
            {
                "name": "datasource",
                "label": "Datasource",
                "type": "datasource",
                "query": "prometheus",
                "current": {},
            },
            {
                "name": "project",
                "label": "Projet",
                "type": "query",
                "datasource": DATASOURCE,
                "query": "label_values(up, project)",
                "definition": "label_values(up, project)",
                "refresh": 2,
                "sort": 1,
                "includeAll": True,
                "allValue": ".*",
                "multi": True,
                "current": {"selected": True, "text": "All", "value": "$__all"},
            },
        ]},
        "panels": panels,
    }


def build_provider() -> dict:
    return {
        "apiVersion": 1,
        "providers": [{
            "name": "mjb-monitor",
            "orgId": 1,
            "folder": DASHBOARD_FOLDER,
            "type": "file",
            "disableDeletion": False,
            "allowUiUpdates": False,
            "updateIntervalSeconds": 30,
            "options": {"path": CONTAINER_DASHBOARDS_PATH},
        }],
    }


def render_dashboard(host_metrics: bool = False, scrape_seconds: int = 15) -> str:
    return json.dumps(build_dashboard(host_metrics, scrape_seconds),
                      indent=2, ensure_ascii=False) + "\n"


def render_provider() -> str:
    header = "# Fichier généré par MJB Monitor Agent : ne pas modifier à la main.\n"
    return header + yaml.safe_dump(build_provider(), sort_keys=False,
                                   default_flow_style=False, width=1000)


def write_dashboards(output_dir=DEFAULT_OUTPUT_DIR, host_metrics: bool = False,
                     scrape_seconds: int = 15) -> Path:
    """Écrit le provider et le dashboard ; renvoie le chemin du JSON du dashboard."""
    directory = Path(output_dir) / "grafana" / "provisioning" / "dashboards"
    write_if_changed(directory / PROVIDER_FILE, render_provider())
    dashboard = directory / DASHBOARD_FILE
    write_if_changed(dashboard, render_dashboard(host_metrics, scrape_seconds))
    return dashboard