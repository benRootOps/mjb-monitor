import copy

import pytest
import yaml

from core.config_loader import ConfigError, load_config

VALID = {
    "projects": [
        {
            "name": "backend-api",
            "network": "mjb-monitor-net",
            "targets": [{"name": "api", "host": "api", "port": 8000}],
        }
    ],
    "plugins": {
        "prometheus": True,
        "telegram": {"enabled": True, "token_env": "TELEGRAM_TOKEN"},
    },
}


def write(tmp_path, data):
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(data), encoding="utf-8")
    return p


def mutated(**changes):
    data = copy.deepcopy(VALID)
    data.update(changes)
    return data


def test_valid_config(tmp_path):
    cfg = load_config(write(tmp_path, VALID))
    assert cfg.projects[0].name == "backend-api"
    assert cfg.projects[0].network == "mjb-monitor-net"
    assert cfg.projects[0].targets[0].metrics_path == "/metrics"
    assert cfg.plugins["prometheus"] is True


def test_example_config_is_valid():
    cfg = load_config("config/config.yaml")
    assert cfg.projects


def test_multiple_projects(tmp_path):
    data = mutated(projects=[
        {"name": "alpha", "targets": [{"name": "a", "host": "h", "port": 1}]},
        {"name": "beta", "targets": [{"name": "b", "host": "h", "port": 2}]},
    ])
    cfg = load_config(write(tmp_path, data))
    assert [p.name for p in cfg.projects] == ["alpha", "beta"]


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="introuvable"):
        load_config(tmp_path / "absent.yaml")


def test_invalid_yaml(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("projects: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML invalide"):
        load_config(p)


def test_root_not_a_mapping(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="racine"):
        load_config(p)


def test_no_projects(tmp_path):
    with pytest.raises(ConfigError, match="Au moins un projet"):
        load_config(write(tmp_path, {"projects": []}))


@pytest.mark.parametrize("bad", ["Backend", "1api", "a", "api_x", "", "x" * 40])
def test_invalid_project_name(tmp_path, bad):
    data = mutated(projects=[
        {"name": bad, "targets": [{"name": "a", "host": "h", "port": 80}]},
    ])
    with pytest.raises(ConfigError, match="Nom de projet invalide"):
        load_config(write(tmp_path, data))


def test_duplicate_project_names(tmp_path):
    t = [{"name": "a", "host": "h", "port": 80}]
    data = mutated(projects=[
        {"name": "alpha", "targets": t},
        {"name": "alpha", "targets": t},
    ])
    with pytest.raises(ConfigError, match="projets en double"):
        load_config(write(tmp_path, data))


def test_project_without_targets(tmp_path):
    data = mutated(projects=[{"name": "alpha", "targets": []}])
    with pytest.raises(ConfigError, match="aucune target"):
        load_config(write(tmp_path, data))


def test_duplicate_target_names(tmp_path):
    data = mutated(projects=[{
        "name": "alpha",
        "targets": [
            {"name": "a", "host": "h", "port": 80},
            {"name": "a", "host": "h", "port": 81},
        ],
    }])
    with pytest.raises(ConfigError, match="targets en double"):
        load_config(write(tmp_path, data))


@pytest.mark.parametrize("missing", ["name", "host", "port"])
def test_target_missing_field(tmp_path, missing):
    target = {"name": "a", "host": "h", "port": 80}
    del target[missing]
    data = mutated(projects=[{"name": "alpha", "targets": [target]}])
    with pytest.raises(ConfigError, match=f"'{missing}' manquant"):
        load_config(write(tmp_path, data))


@pytest.mark.parametrize("port", [0, -1, 65536, "8000", 80.5, True])
def test_invalid_port(tmp_path, port):
    data = mutated(projects=[{
        "name": "alpha",
        "targets": [{"name": "a", "host": "h", "port": port}],
    }])
    with pytest.raises(ConfigError, match="port invalide"):
        load_config(write(tmp_path, data))


@pytest.mark.parametrize("key", ["token", "password", "secret"])
def test_plaintext_secret_rejected(tmp_path, key):
    data = mutated(plugins={"telegram": {"enabled": True, key: "abc123"}})
    with pytest.raises(ConfigError, match="secret en clair"):
        load_config(write(tmp_path, data))


def test_env_reference_accepted(tmp_path):
    cfg = load_config(write(tmp_path, VALID))
    assert cfg.plugins["telegram"]["token_env"] == "TELEGRAM_TOKEN"
