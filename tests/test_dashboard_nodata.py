from core.dashboard_generator import build_dashboard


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