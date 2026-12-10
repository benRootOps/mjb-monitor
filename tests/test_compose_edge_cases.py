import pytest

from core.compose_generator import INTERNAL_NETWORK, build_compose, needs_host_fallback
from core.config_loader import INTERNAL_NETWORK_NAME, Config, Project, Target


def single(host="api", network="net-a"):
    return Config(projects=[Project("alpha", [Target("api", host, 8000)], network)])


def test_internal_network_name_is_shared_with_the_loader():
    assert INTERNAL_NETWORK == INTERNAL_NETWORK_NAME


def test_build_compose_refuses_the_reserved_network_name():
    with pytest.raises(ValueError, match="réservé"):
        build_compose(single(network=INTERNAL_NETWORK))


def test_alias_added_when_a_target_uses_it_even_if_every_project_has_a_network():
    config = single(host="host.docker.internal", network="net-a")
    assert needs_host_fallback(config) is True
    extra = build_compose(config)["services"]["prometheus"]["extra_hosts"]
    assert extra == ["host.docker.internal:host-gateway"]


def test_alias_not_added_when_nothing_needs_it():
    config = single(host="api", network="net-a")
    assert needs_host_fallback(config) is False
    assert "extra_hosts" not in build_compose(config)["services"]["prometheus"]


def test_alias_still_added_for_a_project_without_network():
    assert needs_host_fallback(single(network=None)) is True


def test_prometheus_networks_have_no_duplicates():
    networks = build_compose(single())["services"]["prometheus"]["networks"]
    assert networks == ["monitoring", "net-a"]
