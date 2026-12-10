import pytest
import yaml

from core.compose_generator import build_compose, render_compose
from core.config_loader import Config, ConfigError, Project, Target, load_config
from core.dashboard_generator import build_dashboard
from core.generator import HOST_JOB, build_prometheus_config
from core.status import all_up, build_report, format_report


def cfg(host_metrics):
    project = Project("alpha", [Target("api", "api", 8000)], network="net-a")
    return Config(projects=[project], host_metrics=host_metrics)


def write_yaml(tmp_path, extra=""):
    path = tmp_path / "c.yaml"
    path.write_text(
        "projects:\n  - name: alpha\n    targets:\n"
        "      - {name: api, host: api, port: 8000}\n" + extra, encoding="utf-8")
    return path


# --- config ---

def test_host_metrics_defaults_to_false(tmp_path):
    assert load_config(write_yaml(tmp_path)).host_metrics is False


def test_host_metrics_true(tmp_path):
    assert load_config(write_yaml(tmp_path, "host_metrics: true\n")).host_metrics is True


@pytest.mark.parametrize("value", ['"oui"', "1", "null2"])
def test_host_metrics_must_be_a_boolean(tmp_path, value):
    with pytest.raises(ConfigError):
        load_config(write_yaml(tmp_path, f"host_metrics: {value}\n"))


# --- compose ---

def test_no_node_exporter_by_default():
    assert set(build_compose(cfg(False))["services"]) == {"prometheus", "grafana"}


def test_node_exporter_service_is_hardened():
    svc = build_compose(cfg(True))["services"]["node-exporter"]
    assert "ports" not in svc
    assert svc["networks"] == ["monitoring"]
    assert "no-new-privileges:true" in svc["security_opt"]
    assert svc["volumes"] == ["/:/host:ro,rslave"]
    assert "docker.sock" not in render_compose(cfg(True))


def test_node_exporter_image_is_overridable():
    image = build_compose(cfg(True))["services"]["node-exporter"]["image"]
    assert image.startswith("${NODE_EXPORTER_IMAGE:-prom/node-exporter:v")


# --- prometheus.yml ---

def test_node_job_only_when_enabled():
    jobs = lambda c: [s["job_name"] for s in build_prometheus_config(c)["scrape_configs"]]
    assert HOST_JOB not in jobs(cfg(False))
    assert jobs(cfg(True))[-1] == HOST_JOB


def test_node_job_targets_the_exporter_without_project_labels():
    job = build_prometheus_config(cfg(True))["scrape_configs"][-1]
    assert job["static_configs"][0]["targets"] == ["node-exporter:9100"]
    assert "labels" not in job["static_configs"][0]


# --- dashboard ---

def overlaps(a, b):
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]
                or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])


def test_no_host_panels_by_default():
    assert len(build_dashboard()["panels"]) == 7
    assert len(build_dashboard(False)["panels"]) == 7


def test_host_panels_added_without_overlap():
    panels = build_dashboard(True)["panels"]
    assert len(panels) == 13
    ids = [p["id"] for p in panels]
    assert len(ids) == len(set(ids))
    grids = [p["gridPos"] for p in panels]
    assert all(g["x"] + g["w"] <= 24 for g in grids)
    for i, a in enumerate(grids):
        for b in grids[i + 1:]:
            assert not overlaps(a, b)


def test_project_filter_excludes_the_node_job():
    for panel in build_dashboard(True)["panels"][:7]:
        for target in panel["targets"]:
            assert f'job!="{HOST_JOB}"' in target["expr"]


def test_host_panels_query_the_node_job_only():
    for panel in build_dashboard(True)["panels"][7:]:
        for target in panel["targets"]:
            assert f'job="{HOST_JOB}"' in target["expr"]


# --- status ---

def item(labels, health="up"):
    return {"labels": labels, "health": health, "lastError": "",
            "lastScrapeDuration": 0.01, "scrapeUrl": "http://x/metrics"}


API = item({"project": "alpha", "target": "api", "job": "alpha-api"})
NODE = item({"job": HOST_JOB})


def test_node_job_is_reported_as_server_not_as_extra():
    report = build_report(cfg(True), [API, NODE])
    assert report.extras == []
    assert [t.name for t in report.host] == ["serveur"]
    assert "Serveur" in format_report(report, "http://p")
    assert "Hors configuration" not in format_report(report, "http://p")


def test_server_down_fails_status():
    report = build_report(cfg(True), [API, item({"job": HOST_JOB}, "down")])
    assert all_up(report) is False


def test_status_unchanged_without_node():
    report = build_report(cfg(False), [API])
    assert report.host == [] and all_up(report) is True