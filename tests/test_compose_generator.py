import yaml

from core.compose_generator import (
    GRAFANA_IMAGE,
    PROMETHEUS_IMAGE,
    build_compose,
    generate_all,
    needs_host_fallback,
    project_networks,
    render_compose,
    write_compose,
)
from core.config_loader import Config, Project, Target, load_config


def t():
    return [Target("api", "api", 8000)]


def cfg_with_networks():
    return Config(projects=[
        Project("alpha", t(), network="net-a"),
        Project("beta", t(), network="net-b"),
        Project("gamma", t(), network="net-a"),
    ])


def cfg_without_network():
    return Config(projects=[Project("alpha", t())])


def test_services_present():
    data = build_compose(cfg_with_networks())
    assert set(data["services"]) == {"prometheus", "grafana"}
    assert data["services"]["prometheus"]["image"] == PROMETHEUS_IMAGE
    assert data["services"]["grafana"]["image"] == GRAFANA_IMAGE


def test_images_are_pinned():
    for image in (PROMETHEUS_IMAGE, GRAFANA_IMAGE):
        assert ":" in image and not image.endswith(":latest")


def test_project_networks_deduplicated_in_order():
    assert project_networks(cfg_with_networks()) == ["net-a", "net-b"]


def test_prometheus_joins_project_networks():
    data = build_compose(cfg_with_networks())
    assert data["services"]["prometheus"]["networks"] == ["monitoring", "net-a", "net-b"]
    assert data["networks"]["net-a"] == {"external": True}
    assert data["networks"]["net-b"] == {"external": True}
    assert data["networks"]["monitoring"] == {}


def test_grafana_only_on_internal_network():
    data = build_compose(cfg_with_networks())
    assert data["services"]["grafana"]["networks"] == ["monitoring"]


def test_no_host_fallback_when_all_projects_have_network():
    cfg = cfg_with_networks()
    assert needs_host_fallback(cfg) is False
    assert "extra_hosts" not in build_compose(cfg)["services"]["prometheus"]


def test_host_fallback_when_a_project_has_no_network():
    cfg = cfg_without_network()
    assert needs_host_fallback(cfg) is True
    hosts = build_compose(cfg)["services"]["prometheus"]["extra_hosts"]
    assert hosts == ["host.docker.internal:host-gateway"]


def test_grafana_password_is_required_reference():
    env = build_compose(cfg_with_networks())["services"]["grafana"]["environment"]
    pwd = [e for e in env if e.startswith("GF_SECURITY_ADMIN_PASSWORD=")][0]
    assert "${GRAFANA_ADMIN_PASSWORD:?" in pwd


def test_signup_disabled():
    env = build_compose(cfg_with_networks())["services"]["grafana"]["environment"]
    assert "GF_USERS_ALLOW_SIGN_UP=false" in env


def test_ports_bound_to_localhost_only():
    services = build_compose(cfg_with_networks())["services"]
    for svc in services.values():
        for port in svc["ports"]:
            assert port.startswith("127.0.0.1:")


def test_no_docker_socket_mounted():
    assert "docker.sock" not in render_compose(cfg_with_networks())


def test_hardening_options():
    services = build_compose(cfg_with_networks())["services"]
    for svc in services.values():
        assert "no-new-privileges:true" in svc["security_opt"]


def test_rendered_is_valid_yaml_and_deterministic():
    text = render_compose(cfg_with_networks())
    assert text.startswith("# Fichier généré")
    assert yaml.safe_load(text)["name"] == "mjb-monitor"
    assert text == render_compose(cfg_with_networks())


def test_write_creates_compose_and_datasource(tmp_path):
    path = write_compose(cfg_with_networks(), tmp_path)
    assert path.name == "docker-compose.yml"
    ds = tmp_path / "grafana" / "provisioning" / "datasources" / "prometheus.yml"
    parsed = yaml.safe_load(ds.read_text(encoding="utf-8"))
    assert parsed["datasources"][0]["url"] == "http://prometheus:9090"


def test_write_is_idempotent(tmp_path):
    path = write_compose(cfg_with_networks(), tmp_path)
    first = path.stat().st_mtime_ns
    write_compose(cfg_with_networks(), tmp_path)
    assert path.stat().st_mtime_ns == first


def test_generate_all_produces_every_file(tmp_path):
    cfg = load_config("config/config.yaml")
    paths = generate_all(cfg, tmp_path)
    assert paths["prometheus"].is_file()
    assert paths["compose"].is_file()


def test_no_plaintext_secret_in_outputs(tmp_path, monkeypatch):
    monkeypatch.setenv("GRAFANA_ADMIN_PASSWORD", "SuperSecret123")
    monkeypatch.setenv("TELEGRAM_TOKEN", "tok-123")
    cfg = load_config("config/config.yaml")
    paths = generate_all(cfg, tmp_path)
    for path in paths.values():
        content = path.read_text(encoding="utf-8")
        assert "SuperSecret123" not in content
        assert "tok-123" not in content


def test_ports_are_configurable_via_env():
    services = build_compose(cfg_with_networks())["services"]
    assert "${GRAFANA_PORT:-3000}" in services["grafana"]["ports"][0]
    assert "${PROMETHEUS_PORT:-9090}" in services["prometheus"]["ports"][0]
