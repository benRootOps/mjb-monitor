import subprocess

import pytest

from cli import main as cli
from core import status


def make_item(project, target, health="up", error=""):
    return {
        "labels": {"project": project, "target": target, "job": f"{project}-{target}"},
        "health": health,
        "lastError": error,
        "lastScrapeDuration": 0.01,
        "scrapeUrl": f"http://{target}/metrics",
    }


@pytest.fixture
def prom(monkeypatch):
    """Simule Prometheus : renvoie `state['items']` et enregistre l'URL demandée."""
    state = {"items": [make_item("backend-api", "api")], "urls": []}

    def fake_fetch(url, timeout=5.0):
        state["urls"].append(url)
        return state["items"]

    monkeypatch.setattr(status, "fetch_targets", fake_fetch)
    monkeypatch.delenv("PROMETHEUS_PORT", raising=False)
    monkeypatch.delenv("GRAFANA_PORT", raising=False)
    return state


def run_status(*extra):
    return cli.main([*extra, "status"])


def test_status_all_up(prom, capsys):
    assert run_status() == 0
    out = capsys.readouterr().out
    assert "Projet backend-api" in out
    assert "[UP]" in out
    assert "Bilan : 1 UP, 0 DOWN" in out


def test_status_returns_1_when_a_target_is_down(prom, capsys):
    prom["items"] = [make_item("backend-api", "api", "down", "connection refused")]
    assert run_status() == 1
    out = capsys.readouterr().out
    assert "[DOWN]" in out and "connection refused" in out


def test_status_returns_1_when_target_not_loaded(prom, capsys):
    prom["items"] = []
    assert run_status() == 1
    assert "[ABSENTE]" in capsys.readouterr().out


def test_status_prometheus_unreachable(prom, capsys):
    prom["items"] = None
    assert run_status() == 1
    err = capsys.readouterr().err
    assert "Prometheus injoignable" in err
    assert "mjb-monitor up" in err


def test_status_invalid_config(prom, capsys, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("projects: []\n", encoding="utf-8")
    assert run_status("--config", str(bad)) == 1
    assert "Erreur de configuration" in capsys.readouterr().err


def test_status_invalid_prometheus_port(prom, monkeypatch, capsys):
    monkeypatch.setenv("PROMETHEUS_PORT", "abc")
    assert run_status() == 1
    assert "PROMETHEUS_PORT invalide" in capsys.readouterr().err
    assert prom["urls"] == []


def test_status_uses_ports_from_env(prom, monkeypatch, capsys):
    monkeypatch.setenv("PROMETHEUS_PORT", "9191")
    monkeypatch.setenv("GRAFANA_PORT", "3001")
    assert run_status() == 0
    assert prom["urls"] == ["http://127.0.0.1:9191"]
    assert "Grafana : http://127.0.0.1:3001" in capsys.readouterr().out


def test_status_ignores_invalid_grafana_port(prom, monkeypatch, capsys):
    monkeypatch.setenv("GRAFANA_PORT", "abc")
    assert run_status() == 0
    assert "Grafana :" not in capsys.readouterr().out


def test_status_is_read_only(prom, monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("status ne doit appeler aucune commande")

    monkeypatch.setattr(subprocess, "run", forbidden)
    assert cli.main(["--output-dir", str(tmp_path / "gen"), "status"]) == 0
    assert not (tmp_path / "gen").exists()
