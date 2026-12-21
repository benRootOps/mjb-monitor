import pytest
import yaml


def test_example_config_is_the_reference():
    with open("config/config.yaml", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    intact = (data["projects"][0]["name"] == "backend-api"
              and data.get("host_metrics") is False
              and not data.get("telegram_alerts", False))
    if not intact:
        pytest.exit(
            "config/config.yaml n'est plus l'exemple lu par les tests (projet 'backend-api', "
            "host_metrics et telegram_alerts à false). Mets ta configuration dans "
            "config/config.local.yaml et restaure l'exemple : git checkout config/config.yaml",
            returncode=2)