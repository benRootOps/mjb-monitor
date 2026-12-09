import pytest

from cli import main as cli
from core import compose_generator as cg
from core.compose_generator import build_compose, generate_all, render_compose
from core.config_loader import Config, ConfigError, Project, Target, load_config


def cfg(alerts=True):
    project = Project("alpha", [Target("api", "api", 8000)], network="net-a")
    return Config(projects=[project], telegram_alerts=alerts)


def write_yaml(tmp_path, extra=""):
    path = tmp_path / "c.yaml"
    path.write_text(
        "projects:\n  - name: alpha\n    targets:\n"
        "      - {name: api, host: api, port: 8000}\n" + extra, encoding="utf-8")
    return path


# --- config ---

def test_telegram_alerts_defaults_to_false(tmp_path):
    assert load_config(write_yaml(tmp_path)).telegram_alerts is False


def test_telegram_alerts_true(tmp_path):
    assert load_config(write_yaml(tmp_path, "telegram_alerts: true\n")).telegram_alerts is True


@pytest.mark.parametrize("value", ['"oui"', "1", "[]"])
def test_telegram_alerts_must_be_a_boolean(tmp_path, value):
    with pytest.raises(ConfigError):
        load_config(write_yaml(tmp_path, f"telegram_alerts: {value}\n"))


# --- compose ---

def test_no_notifier_by_default():
    data = build_compose(cfg(False))
    assert "notifier" not in data["services"]
    assert "notifier-data" not in data["volumes"]


def test_notifier_service_is_hardened():
    svc = build_compose(cfg())["services"]["notifier"]
    assert "ports" not in svc
    assert svc["networks"] == ["monitoring"]
    assert "no-new-privileges:true" in svc["security_opt"]
    assert svc["read_only"] is True and svc["cap_drop"] == ["ALL"]
    assert "docker.sock" not in render_compose(cfg())


def test_secrets_are_references_only(monkeypatch):
    monkeypatch.setenv("TELEGRAM_TOKEN", "tok-secret-123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654")
    text = render_compose(cfg())
    assert "tok-secret-123" not in text and "987654" not in text
    env = build_compose(cfg())["services"]["notifier"]["environment"]
    assert "TELEGRAM_TOKEN=${TELEGRAM_TOKEN:-}" in env
    assert "TELEGRAM_CHAT_ID=${TELEGRAM_CHAT_ID:-}" in env


def test_notifier_image_is_overridable():
    image = build_compose(cfg())["services"]["notifier"]["image"]
    assert image == "${NOTIFIER_IMAGE:-python:3.10-slim}"


def test_notifier_has_a_data_volume():
    data = build_compose(cfg())
    assert data["volumes"]["notifier-data"] == {}
    assert "notifier-data:/data" in data["services"]["notifier"]["volumes"]


def test_script_change_recreates_the_container(monkeypatch):
    def version():
        env = build_compose(cfg())["services"]["notifier"]["environment"]
        return [e for e in env if e.startswith("MJB_NOTIFIER_VERSION=")][0]

    first = version()
    monkeypatch.setattr(cg, "notifier_script", lambda: "autre contenu")
    assert version() != first


def test_render_is_deterministic():
    assert render_compose(cfg()) == render_compose(cfg())


def test_prometheus_service_is_unchanged_by_the_notifier():
    # protège la logique « SIGHUP seulement si le service prometheus n'est pas recréé »
    assert (build_compose(cfg(True))["services"]["prometheus"]
            == build_compose(cfg(False))["services"]["prometheus"])


# --- fichiers générés ---

def test_generate_all_writes_the_script_only_when_enabled(tmp_path):
    paths = generate_all(cfg(True), tmp_path / "on")
    assert paths["notifier"] == tmp_path / "on" / "notifier" / "notifier.py"
    assert paths["notifier"].read_text(encoding="utf-8") == cg.notifier_script()
    off = generate_all(cfg(False), tmp_path / "off")
    assert "notifier" not in off
    assert not (tmp_path / "off" / "notifier").exists()


# --- préflight ---

def preflight_text(monkeypatch, alerts):
    monkeypatch.setattr(cli, "docker_available", lambda: False)
    return "\n".join(cli.preflight(cfg(alerts)))


def test_preflight_requires_the_telegram_variables(monkeypatch):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    text = preflight_text(monkeypatch, True)
    assert "TELEGRAM_TOKEN" in text and "TELEGRAM_CHAT_ID" in text


def test_preflight_accepts_the_telegram_variables(monkeypatch):
    monkeypatch.setenv("TELEGRAM_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    assert "TELEGRAM" not in preflight_text(monkeypatch, True)


def test_preflight_ignores_telegram_when_disabled(monkeypatch):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert "TELEGRAM" not in preflight_text(monkeypatch, False)


def test_preflight_tells_how_to_get_the_values(monkeypatch):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    text = preflight_text(monkeypatch, True)
    assert "BotFather" in text and "getUpdates" in text

def full_cfg():
    project = Project("alpha", [Target("api", "api", 8000)], network="net-a")
    return Config(projects=[project], host_metrics=True, telegram_alerts=True)


def test_notifier_runs_as_non_root_without_capabilities():
    svc = build_compose(full_cfg())["services"]["notifier"]
    assert svc["user"] == "65534:65534"
    assert svc["cap_drop"] == ["ALL"] and "cap_add" not in svc
    assert svc["read_only"] is True


def test_init_service_only_prepares_the_data_volume():
    services = build_compose(full_cfg())["services"]
    init = services["notifier-init"]
    assert init["network_mode"] == "none" and "networks" not in init
    assert init["cap_drop"] == ["ALL"] and init["cap_add"] == ["CHOWN"]
    assert init["restart"] == "no"
    assert init["command"][:2] == ["chown", "-R"]
    depends = services["notifier"]["depends_on"]
    assert depends["notifier-init"]["condition"] == "service_completed_successfully"


def test_no_service_keeps_all_capabilities():
    for name, svc in build_compose(full_cfg())["services"].items():
        assert "ALL" in svc["cap_drop"], name
        assert "no-new-privileges:true" in svc["security_opt"], name