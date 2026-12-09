import yaml

from core.compose_generator import (
    GRAFANA_DEFAULT_IMAGE,
    GRAFANA_IMAGE,
    PROMETHEUS_DEFAULT_IMAGE,
    PROMETHEUS_IMAGE,
    build_compose,
    render_compose,
)
from core.config_loader import Config, Project, Target


def cfg():
    return Config(projects=[Project("alpha", [Target("api", "api", 8000)], "net-a")])


def test_default_images_are_pinned():
    for image in (PROMETHEUS_DEFAULT_IMAGE, GRAFANA_DEFAULT_IMAGE):
        assert ":" in image
        assert not image.endswith(":latest")


def test_compose_images_are_overridable_by_env():
    services = build_compose(cfg())["services"]
    assert services["prometheus"]["image"].startswith("${PROMETHEUS_IMAGE:-")
    assert services["grafana"]["image"].startswith("${GRAFANA_IMAGE:-")


def test_default_is_embedded_in_expression():
    assert PROMETHEUS_DEFAULT_IMAGE in PROMETHEUS_IMAGE
    assert GRAFANA_DEFAULT_IMAGE in GRAFANA_IMAGE


def test_rendered_compose_keeps_image_expression():
    parsed = yaml.safe_load(render_compose(cfg()))
    assert parsed["services"]["prometheus"]["image"] == PROMETHEUS_IMAGE
    assert parsed["services"]["grafana"]["image"] == GRAFANA_IMAGE
