from core.dashboard_generator import build_dashboard

GRAFANA_DEFAULT_INTERVALS = {"5s", "10s", "30s", "1m", "5m", "15m", "30m", "1h", "2h", "1d"}

def stats():
    return [p for p in build_dashboard()["panels"] if p["type"] == "stat"]


def expr(panel):
    return panel["targets"][0]["expr"]


def test_no_counter_hides_missing_data_behind_a_zero():
    assert len(stats()) == 3
    for panel in stats():
        assert "vector(0)" not in expr(panel)


def test_up_and_down_are_zero_only_when_targets_exist():
    up, down, projects = stats()
    assert "* 0" in expr(up) and "* 0" in expr(down)
    assert "* 0" not in expr(projects)


def test_counters_show_a_message_when_there_is_no_data():
    for panel in stats():
        assert panel["fieldConfig"]["defaults"]["noValue"] == "Pas de données"

from core.dashboard_generator import NO_DATA_COLOR


def steps_of(panel):
    return panel["fieldConfig"]["defaults"]["thresholds"]["steps"]


def test_no_data_is_neither_green_nor_red():
    for panel in stats():
        base = steps_of(panel)[0]
        assert base["value"] is None and base["color"] == NO_DATA_COLOR


def test_real_values_keep_their_meaning():
    up, down, projects = stats()
    color = lambda panel, value: {s["value"]: s["color"] for s in steps_of(panel)}[value]
    assert color(up, 0) == "red" and color(up, 1) == "green"
    assert color(down, 0) == "green" and color(down, 1) == "red"
    assert color(projects, 1) == "green"


def test_refresh_is_one_of_the_offered_intervals():
    dash = build_dashboard()
    assert dash["refresh"] in dash["timepicker"]["refresh_intervals"]


def test_refresh_is_an_interval_grafana_knows_by_default():
    # 15s n'y figure pas : Grafana laisse alors le rafraîchissement sur « Off »
    assert build_dashboard()["refresh"] in GRAFANA_DEFAULT_INTERVALS