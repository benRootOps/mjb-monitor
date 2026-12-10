import yaml

from core.config_loader import Config, Project, Target, load_config
from core.generator import (
    build_prometheus_config,
    render_prometheus_config,
    write_prometheus_config,
)


def make_config():
    return Config(projects=[
        Project("alpha", [
            Target("api", "api", 8000),
            Target("worker", "worker", 9100, "/custom"),
        ]),
        Project("beta", [Target("web", "web", 3000)]),
    ])


def test_one_job_per_target():
    data = build_prometheus_config(make_config())
    names = [j["job_name"] for j in data["scrape_configs"]]
    assert names == ["alpha-api", "alpha-worker", "beta-web"]


def test_labels_project_and_target():
    jobs = build_prometheus_config(make_config())["scrape_configs"]
    labels = jobs[0]["static_configs"][0]["labels"]
    assert labels == {"project": "alpha", "target": "api"}


def test_target_address_and_metrics_path():
    jobs = build_prometheus_config(make_config())["scrape_configs"]
    assert jobs[0]["static_configs"][0]["targets"] == ["api:8000"]
    assert jobs[0]["metrics_path"] == "/metrics"
    assert jobs[1]["metrics_path"] == "/custom"


def test_rendered_output_is_valid_yaml():
    text = render_prometheus_config(make_config())
    assert text.startswith("# Fichier généré")
    parsed = yaml.safe_load(text)
    assert parsed["global"]["scrape_interval"] == "15s"
    assert len(parsed["scrape_configs"]) == 3


def test_output_is_deterministic():
    assert render_prometheus_config(make_config()) == render_prometheus_config(make_config())


def test_write_creates_file(tmp_path):
    path = write_prometheus_config(make_config(), tmp_path / "generated")
    assert path.name == "prometheus.yml"
    assert path.is_file()


def test_write_is_idempotent(tmp_path):
    path = write_prometheus_config(make_config(), tmp_path)
    first = path.stat().st_mtime_ns
    write_prometheus_config(make_config(), tmp_path)
    assert path.stat().st_mtime_ns == first


def test_write_updates_when_config_changes(tmp_path):
    path = write_prometheus_config(make_config(), tmp_path)
    changed = Config(projects=[Project("gamma", [Target("x", "x", 1)])])
    write_prometheus_config(changed, tmp_path)
    assert "gamma-x" in path.read_text(encoding="utf-8")
    assert "alpha-api" not in path.read_text(encoding="utf-8")


def test_example_config_generates(tmp_path):
    cfg = load_config("config/config.yaml")
    path = write_prometheus_config(cfg, tmp_path)
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert parsed["scrape_configs"][0]["job_name"] == "backend-api-api"


def test_no_secret_in_output(tmp_path):
    cfg = load_config("config/config.yaml")
    text = render_prometheus_config(cfg).lower()
    for word in ("token", "password", "secret"):
        assert word not in text
