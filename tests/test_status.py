import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core import status
from core.config_loader import Config, Project, Target


def cfg():
    return Config(projects=[
        Project("alpha", [Target("api", "api", 8000), Target("worker", "worker", 9100)]),
        Project("beta", [Target("web", "web", 3000)]),
    ])


def item(project, target, health="up", error="", duration=0.012, job=None):
    return {
        "labels": {"project": project, "target": target, "job": job or f"{project}-{target}"},
        "health": health,
        "lastError": error,
        "lastScrapeDuration": duration,
        "scrapeUrl": f"http://{target}/metrics",
    }


def all_up_items():
    return [item("alpha", "api"), item("alpha", "worker"), item("beta", "web")]


def states(report):
    return {(p.name, t.name): t.state for p in report.projects for t in p.targets}


def test_all_targets_up():
    report = status.build_report(cfg(), all_up_items())
    assert set(states(report).values()) == {status.UP}
    assert status.all_up(report) is True


def test_address_comes_from_config():
    report = status.build_report(cfg(), all_up_items())
    assert report.projects[0].targets[0].address == "api:8000"


def test_down_target_carries_last_error():
    items = [item("alpha", "api"), item("alpha", "worker", "down", "connection refused"),
             item("beta", "web")]
    report = status.build_report(cfg(), items)
    worker = report.projects[0].targets[1]
    assert worker.state == status.DOWN
    assert "connection refused" in worker.detail
    assert status.all_up(report) is False


def test_down_without_error_has_fallback_detail():
    items = [item("alpha", "api", "down", ""), item("alpha", "worker"), item("beta", "web")]
    report = status.build_report(cfg(), items)
    assert report.projects[0].targets[0].detail == "cause inconnue"


def test_unknown_health():
    items = [item("alpha", "api", "unknown"), item("alpha", "worker"), item("beta", "web")]
    report = status.build_report(cfg(), items)
    assert report.projects[0].targets[0].state == status.UNKNOWN
    assert status.all_up(report) is False


def test_target_missing_from_prometheus_is_flagged():
    report = status.build_report(cfg(), [item("alpha", "api"), item("beta", "web")])
    worker = report.projects[0].targets[1]
    assert worker.state == status.NOT_LOADED
    assert "relance 'up'" in worker.detail
    assert status.all_up(report) is False


def test_matching_uses_labels_not_order():
    items = list(reversed(all_up_items()))
    report = status.build_report(cfg(), items)
    assert [t.name for t in report.projects[0].targets] == ["api", "worker"]
    assert set(states(report).values()) == {status.UP}


def test_report_follows_config_order():
    report = status.build_report(cfg(), all_up_items())
    assert [p.name for p in report.projects] == ["alpha", "beta"]


def test_prometheus_only_target_is_listed_as_extra():
    extra = {"labels": {"job": "prometheus"}, "health": "up", "scrapeUrl": "http://x/metrics"}
    report = status.build_report(cfg(), all_up_items() + [extra])
    assert [e.name for e in report.extras] == ["prometheus"]
    assert report.extras[0].detail == "hors configuration"
    assert status.all_up(report) is True


def test_duration_is_formatted_in_ms():
    report = status.build_report(cfg(), all_up_items())
    assert report.projects[0].targets[0].detail == "scrape 12 ms"


def test_missing_duration_gives_empty_detail():
    items = [item("alpha", "api", duration=None), item("alpha", "worker"), item("beta", "web")]
    report = status.build_report(cfg(), items)
    assert report.projects[0].targets[0].detail == ""


def test_counts():
    items = [item("alpha", "api"), item("alpha", "worker", "down", "x")]
    counted = status.counts(status.build_report(cfg(), items))
    assert counted == {status.UP: 1, status.DOWN: 1, status.UNKNOWN: 0, status.NOT_LOADED: 1}


def test_all_up_is_false_without_targets():
    assert status.all_up(status.Report([], [])) is False


def test_format_report_content():
    items = [item("alpha", "api"), item("alpha", "worker", "down", "timeout"),
             item("beta", "web")]
    text = status.format_report(status.build_report(cfg(), items),
                                "http://127.0.0.1:9090", "http://127.0.0.1:3001")
    assert "Prometheus : http://127.0.0.1:9090" in text
    assert "Grafana : http://127.0.0.1:3001" in text
    assert "Projet alpha" in text and "Projet beta" in text
    assert "[UP]" in text and "[DOWN]" in text and "timeout" in text
    assert "Bilan : 2 UP, 1 DOWN, 0 inconnue(s), 0 absente(s)" in text


def test_prometheus_url_default_and_override():
    assert status.prometheus_url({}) == "http://127.0.0.1:9090"
    assert status.prometheus_url({"PROMETHEUS_PORT": "9191"}) == "http://127.0.0.1:9191"
    assert status.grafana_url({}) == "http://127.0.0.1:3000"
    assert status.grafana_url({"GRAFANA_PORT": "3001"}) == "http://127.0.0.1:3001"


@pytest.mark.parametrize("value", ["abc", "0", "70000", "-5"])
def test_invalid_port_raises(value):
    with pytest.raises(ValueError, match="PROMETHEUS_PORT invalide"):
        status.prometheus_url({"PROMETHEUS_PORT": value})


# --- fetch_targets contre un vrai petit serveur HTTP local ----------------

class FakePrometheus(BaseHTTPRequestHandler):
    body = b""
    code = 200

    def do_GET(self):
        self.send_response(type(self).code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, *args):
        pass


def serve(body, code=200):
    handler = type("H", (FakePrometheus,), {"body": body, "code": code})
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_fetch_targets_parses_real_http_response():
    payload = {"status": "success", "data": {"activeTargets": all_up_items()}}
    server, url = serve(json.dumps(payload).encode())
    try:
        result = status.fetch_targets(url, timeout=3)
    finally:
        server.shutdown()
    assert len(result) == 3


def test_fetch_targets_rejects_error_status():
    server, url = serve(json.dumps({"status": "error"}).encode())
    try:
        assert status.fetch_targets(url, timeout=3) is None
    finally:
        server.shutdown()


def test_fetch_targets_rejects_invalid_json():
    server, url = serve(b"pas du json")
    try:
        assert status.fetch_targets(url, timeout=3) is None
    finally:
        server.shutdown()


def test_fetch_targets_handles_http_error():
    server, url = serve(b"{}", code=500)
    try:
        assert status.fetch_targets(url, timeout=3) is None
    finally:
        server.shutdown()


def test_fetch_targets_unreachable_returns_none():
    server, url = serve(b"{}")
    server.shutdown()
    server.server_close()
    assert status.fetch_targets(url, timeout=1) is None
