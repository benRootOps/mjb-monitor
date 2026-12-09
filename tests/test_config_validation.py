import copy

import pytest
import yaml

from core.config_loader import ConfigError, INTERNAL_NETWORK_NAME, job_name, load_config

BASE = {"projects": [{"name": "alpha",
                      "targets": [{"name": "api", "host": "api", "port": 8000}]}]}


def cfg(tmp_path, data):
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def with_project(**fields):
    data = copy.deepcopy(BASE)
    data["projects"][0].update(fields)
    return data


def with_target(**fields):
    data = copy.deepcopy(BASE)
    data["projects"][0]["targets"][0].update(fields)
    return data


def with_plugins(plugins):
    data = copy.deepcopy(BASE)
    data["plugins"] = plugins
    return data


# --- structure -------------------------------------------------------------

@pytest.mark.parametrize("plugins", [["a", "b"], "texte", 5])
def test_plugins_must_be_a_mapping(tmp_path, plugins):
    with pytest.raises(ConfigError, match="plugins"):
        load_config(cfg(tmp_path, with_plugins(plugins)))


def test_null_plugins_means_no_plugins(tmp_path):
    assert load_config(cfg(tmp_path, with_plugins(None))).plugins == {}


def test_projects_must_be_a_list(tmp_path):
    with pytest.raises(ConfigError, match="liste"):
        load_config(cfg(tmp_path, {"projects": {"name": "alpha"}}))


def test_targets_must_be_a_list(tmp_path):
    with pytest.raises(ConfigError, match="liste"):
        load_config(cfg(tmp_path, with_project(targets="api")))


def test_non_utf8_file_is_a_config_error(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_bytes(b"projects: \xff\xfe\n")
    with pytest.raises(ConfigError, match="Lecture impossible"):
        load_config(path)


# --- réseau ---------------------------------------------------------------

@pytest.mark.parametrize("value", [["x"], "", "-bad", "a b", 5, "monitoring"])
def test_invalid_network_is_rejected(tmp_path, value):
    with pytest.raises(ConfigError, match="réseau"):
        load_config(cfg(tmp_path, with_project(network=value)))


@pytest.mark.parametrize("value", ["mjb-monitor-net", "my_net.1", "Net2"])
def test_valid_network_is_accepted(tmp_path, value):
    assert load_config(cfg(tmp_path, with_project(network=value))).projects[0].network == value


def test_reserved_network_name_matches_the_internal_one():
    assert INTERNAL_NETWORK_NAME == "monitoring"


# --- hôte, nom de cible, chemin des métriques -----------------------------

@pytest.mark.parametrize("value", ["", "a b", "::1", "http://x", 5, None])
def test_invalid_host_is_rejected(tmp_path, value):
    with pytest.raises(ConfigError, match="hôte invalide"):
        load_config(cfg(tmp_path, with_target(host=value)))


@pytest.mark.parametrize("value", ["host.docker.internal", "10.0.0.5", "api_1", "localhost"])
def test_valid_host_is_accepted(tmp_path, value):
    assert load_config(cfg(tmp_path, with_target(host=value))).projects[0].targets[0].host == value


@pytest.mark.parametrize("value", [123, "", "Api", "a b", "x" * 40, None])
def test_invalid_target_name_is_rejected(tmp_path, value):
    with pytest.raises(ConfigError, match="nom de cible invalide"):
        load_config(cfg(tmp_path, with_target(name=value)))


@pytest.mark.parametrize("value", ["metrics", "/a b", 5, ""])
def test_invalid_metrics_path_is_rejected(tmp_path, value):
    with pytest.raises(ConfigError, match="metrics_path invalide"):
        load_config(cfg(tmp_path, with_target(metrics_path=value)))


def test_metrics_path_default_and_custom(tmp_path):
    assert load_config(cfg(tmp_path, BASE)).projects[0].targets[0].metrics_path == "/metrics"
    custom = load_config(cfg(tmp_path, with_target(metrics_path="/custom/metrics")))
    assert custom.projects[0].targets[0].metrics_path == "/custom/metrics"


# --- noms de job ----------------------------------------------------------

def test_job_name_format():
    assert job_name("alpha", "api") == "alpha-api"


def test_colliding_job_names_are_rejected(tmp_path):
    data = {"projects": [
        {"name": "ab-cd", "targets": [{"name": "x", "host": "h", "port": 1}]},
        {"name": "ab", "targets": [{"name": "cd-x", "host": "h", "port": 2}]},
    ]}
    with pytest.raises(ConfigError, match="même job Prometheus 'ab-cd-x'"):
        load_config(cfg(tmp_path, data))


# --- secrets en clair -----------------------------------------------------

@pytest.mark.parametrize("key", ["bot_token", "api_key", "apiKey", "client_secret",
                                 "password", "secret_key", "passwd", "private_key"])
def test_secret_like_keys_are_rejected(tmp_path, key):
    with pytest.raises(ConfigError, match="secret en clair"):
        load_config(cfg(tmp_path, with_plugins({"telegram": {key: "abc"}})))


def test_nested_secret_is_rejected_and_path_is_reported(tmp_path):
    plugins = {"telegram": {"auth": {"token": "abc"}}}
    with pytest.raises(ConfigError, match=r"auth\.token"):
        load_config(cfg(tmp_path, with_plugins(plugins)))


def test_secret_inside_a_list_is_rejected(tmp_path):
    plugins = {"notify": {"channels": [{"name": "a", "password": "x"}]}}
    with pytest.raises(ConfigError, match="secret en clair"):
        load_config(cfg(tmp_path, with_plugins(plugins)))


@pytest.mark.parametrize("key", ["token_env", "secret_env", "password_env", "api_key_env"])
def test_env_references_are_accepted(tmp_path, key):
    plugins = {"telegram": {"enabled": True, key: "TELEGRAM_TOKEN"}}
    assert load_config(cfg(tmp_path, with_plugins(plugins))).plugins == plugins
