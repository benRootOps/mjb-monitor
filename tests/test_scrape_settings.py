import pytest

from core.compose_generator import generate_all
from core.config_loader import Config, ConfigError, Project, Target, load_config
from core.dashboard_generator import CPU_EXPR, build_dashboard, rate_window
from core.generator import build_prometheus_config
from core.verify import OK, verify


def write_yaml(tmp_path, extra=""):
    path = tmp_path / "c.yaml"
    path.write_text("projects:\n  - name: alpha\n    targets:\n"
                    "      - {name: api, host: api, port: 8000}\n" + extra, encoding="utf-8")
    return path


def settings(tmp_path, extra=""):
    cfg = load_config(write_yaml(tmp_path, extra))
    return cfg.scrape_interval, cfg.scrape_timeout


def make(interval="15s", timeout="10s"):
    project = Project("alpha", [Target("api", "api", 8000)], network="net-a")
    return Config(projects=[project], host_metrics=True,
                  scrape_interval=interval, scrape_timeout=timeout)


def test_defaults(tmp_path):
    assert settings(tmp_path) == ("15s", "10s")


@pytest.mark.parametrize("extra,expected", [
    ("scrape_interval: 30s\n", ("30s", "10s")),
    ("scrape_interval: 1m\n", ("60s", "10s")),
    ("scrape_interval: 5s\n", ("5s", "5s")),
    ("scrape_interval: 30s\nscrape_timeout: 25s\n", ("30s", "25s")),
])
def test_values_are_normalised(tmp_path, extra, expected):
    assert settings(tmp_path, extra) == expected


@pytest.mark.parametrize("extra", [
    "scrape_interval: 30\n",
    "scrape_interval: abc\n",
    "scrape_interval: 1.5s\n",
    "scrape_interval: 2s\n",
    "scrape_interval: 10m\n",
    "scrape_interval:\n",
    "scrape_interval: 30s\nscrape_timeout: 31s\n",
    "scrape_interval: 30s\nscrape_timeout: 0s\n",
    "scrape_timeout: 20s\n",
])
def test_invalid_settings_are_rejected(tmp_path, extra):
    with pytest.raises(ConfigError):
        load_config(write_yaml(tmp_path, extra))


def test_prometheus_global_defaults():
    assert build_prometheus_config(make())["global"] == {
        "scrape_interval": "15s", "scrape_timeout": "10s", "evaluation_interval": "15s"}


def test_prometheus_global_uses_the_settings():
    assert build_prometheus_config(make("30s", "20s"))["global"] == {
        "scrape_interval": "30s", "scrape_timeout": "20s", "evaluation_interval": "30s"}


def test_rate_window():
    assert rate_window(15) == "1m"
    assert rate_window(30) == "2m"
    assert rate_window(25) == "100s"
    assert rate_window(60) == "4m"


def cpu_queries(dashboard):
    return [t["expr"] for p in dashboard["panels"] if "CPU" in p["title"] for t in p["targets"]]


def test_cpu_window_follows_the_interval():
    default = cpu_queries(build_dashboard(True))
    slow = cpu_queries(build_dashboard(True, 60))
    assert default and all("[1m]" in q for q in default)
    assert slow and all("[4m]" in q for q in slow)


def test_default_dashboard_is_unchanged():
    assert build_dashboard(True) == build_dashboard(True, 15)
    assert CPU_EXPR in cpu_queries(build_dashboard(True))


def test_generated_dashboard_matches_the_interval(tmp_path):
    paths = generate_all(make("60s", "10s"), tmp_path / "gen")
    assert "[4m]" in paths["dashboard"].read_text(encoding="utf-8")


def test_verify_has_no_false_alarm_with_a_custom_interval(tmp_path):
    config = make("30s", "10s")
    generate_all(config, tmp_path / "gen")
    assert [f for f in verify(config, tmp_path / "gen") if f.level != OK] == []