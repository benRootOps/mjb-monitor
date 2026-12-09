import json

import yaml

from core.compose_generator import generate_all
from core.config_loader import load_config
from core.dashboard_generator import (
    CONTAINER_DASHBOARDS_PATH,
    DASHBOARD_UID,
    build_dashboard,
    build_provider,
    render_dashboard,
    render_provider,
    write_dashboards,
)


def overlaps(a, b):
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]
                or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])


def test_render_is_valid_json_and_matches_build():
    assert json.loads(render_dashboard()) == build_dashboard()


def test_render_is_deterministic():
    assert render_dashboard() == render_dashboard()
    assert render_provider() == render_provider()


def test_dashboard_identity():
    dash = build_dashboard()
    assert dash["uid"] == DASHBOARD_UID
    assert "id" not in dash or dash["id"] is None
    assert dash["title"]


def test_expected_panels_present():
    panels = build_dashboard()["panels"]
    types = {p["type"] for p in panels}
    assert {"stat", "state-timeline", "timeseries", "table"} <= types
    assert len(panels) == 7


def test_panel_ids_are_unique():
    ids = [p["id"] for p in build_dashboard()["panels"]]
    assert len(ids) == len(set(ids))


def test_grid_fits_and_does_not_overlap():
    grids = [p["gridPos"] for p in build_dashboard()["panels"]]
    for grid in grids:
        assert 0 <= grid["x"] and grid["x"] + grid["w"] <= 24
    for i, a in enumerate(grids):
        for b in grids[i + 1:]:
            assert not overlaps(a, b)


def test_every_query_is_filtered_by_project():
    for panel in build_dashboard()["panels"]:
        for target in panel["targets"]:
            assert 'project=~"$project"' in target["expr"]


def test_datasource_is_a_variable_not_a_hardcoded_uid():
    dash = build_dashboard()
    for panel in dash["panels"]:
        assert panel["datasource"]["uid"] == "${datasource}"
        for target in panel["targets"]:
            assert target["datasource"]["uid"] == "${datasource}"
    names = {v["name"]: v for v in dash["templating"]["list"]}
    assert names["datasource"]["type"] == "datasource"
    assert names["datasource"]["query"] == "prometheus"


def test_project_variable_supports_multi_and_all():
    names = {v["name"]: v for v in build_dashboard()["templating"]["list"]}
    project = names["project"]
    assert project["query"] == "label_values(up, project)"
    assert project["includeAll"] is True
    assert project["multi"] is True
    assert project["allValue"] == ".*"


def test_up_down_mappings_use_expected_colors():
    state = [p for p in build_dashboard()["panels"] if p["type"] == "state-timeline"][0]
    options = state["fieldConfig"]["defaults"]["mappings"][0]["options"]
    assert options["0"]["color"] == "red" and options["0"]["text"] == "DOWN"
    assert options["1"]["color"] == "green" and options["1"]["text"] == "UP"


def test_provider_points_to_mounted_provisioning_path():
    provider = build_provider()["providers"][0]
    assert provider["type"] == "file"
    assert provider["options"]["path"] == CONTAINER_DASHBOARDS_PATH
    assert provider["allowUiUpdates"] is False
    parsed = yaml.safe_load(render_provider())
    assert parsed["providers"][0]["folder"] == "MJB Monitor"


def test_write_creates_dashboard_and_provider(tmp_path):
    path = write_dashboards(tmp_path)
    directory = tmp_path / "grafana" / "provisioning" / "dashboards"
    assert path == directory / "mjb-overview.json"
    assert path.is_file()
    assert (directory / "provider.yml").is_file()
    assert json.loads(path.read_text(encoding="utf-8"))["uid"] == DASHBOARD_UID


def test_write_is_idempotent(tmp_path):
    path = write_dashboards(tmp_path)
    first = path.stat().st_mtime_ns
    write_dashboards(tmp_path)
    assert path.stat().st_mtime_ns == first


def test_generate_all_includes_dashboard(tmp_path):
    cfg = load_config("config/config.yaml")
    paths = generate_all(cfg, tmp_path)
    assert paths["dashboard"].is_file()
    assert paths["dashboard"].name == "mjb-overview.json"
