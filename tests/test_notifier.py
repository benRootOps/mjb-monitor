import io
import json
import urllib.error
from datetime import timezone
from types import SimpleNamespace

import pytest

from core import notifier as nt


class Clock:
    def __init__(self, t=1_700_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def item(project, target, health="up", error=""):
    return {"labels": {"project": project, "target": target, "job": f"{project}-{target}"},
            "health": health, "lastError": error}


def node(health="up", error=""):
    return {"labels": {"job": "node"}, "health": health, "lastError": error}


@pytest.fixture
def e(tmp_path):
    clock = Clock()
    box = {"active": [item("alpha", "api")]}
    queue = nt.Queue(tmp_path / "queue.json")
    notifier = nt.Notifier(lambda: box["active"], queue, tmp_path / "state.json",
                           clock, timezone.utc)
    return SimpleNamespace(clock=clock, box=box, queue=queue, n=notifier, tmp=tmp_path)


def texts(e):
    return [i["text"] for i in e.queue.items]


def drain(e):
    while e.queue.first():
        e.queue.pop()


def started(e):
    e.n.poll()
    drain(e)


# --- textes ---

@pytest.mark.parametrize("error,expected", [
    ('Get "http://x/metrics": dial tcp 1.2.3.4:80: connect: connection refused', "arrêté"),
    ("dial tcp: lookup x on 127.0.0.11:53: no such host", "introuvable"),
    ("context deadline exceeded", "trop de temps"),
    ("server returned HTTP status 404 Not Found", "404"),
    ("server returned HTTP status 500 Internal Server Error", "erreur"),
    ("", "cause inconnue"),
    ("truc bizarre", "non reconnue"),
])
def test_explain_error(error, expected):
    assert expected in nt.explain_error(error)


def test_duration_text():
    assert nt.duration_text(30) == "moins d'une minute"
    assert nt.duration_text(720) == "12 min"
    assert nt.duration_text(3 * 3600 + 5 * 60) == "3 h 05 min"


# --- démarrage ---

def test_ready_message_lists_targets_and_server(e):
    e.box["active"] = [item("alpha", "api"), node()]
    e.n.poll()
    assert len(texts(e)) == 1
    text = texts(e)[0]
    assert "MJB Monitor est en place" in text
    assert "alpha / api : fonctionne" in text and "Serveur : surveillé" in text


def test_ready_message_sent_once(e):
    e.n.poll()
    e.n.poll()
    assert sum("est en place" in t for t in texts(e)) == 1


def test_ready_waits_for_unknown_targets(e):
    e.box["active"] = [item("alpha", "api", "unknown")]
    e.n.poll()
    assert texts(e) == []
    e.box["active"] = [item("alpha", "api")]
    e.n.poll()
    assert "est en place" in texts(e)[0]


# --- pannes ---

def test_down_needs_two_consecutive_polls(e):
    started(e)
    e.box["active"] = [item("alpha", "api", "down", "connection refused")]
    e.n.poll()
    assert texts(e) == []
    e.clock.advance(15)
    e.n.poll()
    assert len(texts(e)) == 1
    assert "alpha" in texts(e)[0] and "Projet : alpha" in texts(e)[0]
    assert "arrêté" in texts(e)[0]


def test_single_blip_sends_nothing(e):
    started(e)
    e.box["active"] = [item("alpha", "api", "down", "timeout")]
    e.n.poll()
    e.box["active"] = [item("alpha", "api")]
    e.n.poll()
    assert texts(e) == []


def test_only_one_down_message_per_outage(e):
    started(e)
    e.box["active"] = [item("alpha", "api", "down", "x")]
    for _ in range(5):
        e.n.poll()
        e.clock.advance(15)
    assert len(texts(e)) == 1


def test_recovery_message_has_duration(e):
    started(e)
    e.box["active"] = [item("alpha", "api", "down", "x")]
    e.n.poll()
    e.clock.advance(15)
    e.n.poll()
    drain(e)
    e.clock.advance(705)
    e.box["active"] = [item("alpha", "api")]
    e.n.poll()
    assert "fonctionne de nouveau" in texts(e)[0] and "12 min" in texts(e)[0]


def test_server_down_message(e):
    e.box["active"] = [item("alpha", "api"), node()]
    started(e)
    e.box["active"] = [item("alpha", "api"), node("down", "connection refused")]
    e.n.poll()
    e.n.poll()
    assert "serveur" in texts(e)[0] and "Projet" not in texts(e)[0]


def test_outage_survives_a_restart(e):
    started(e)
    e.box["active"] = [item("alpha", "api", "down", "x")]
    e.n.poll()
    e.clock.advance(15)
    e.n.poll()
    drain(e)
    again = nt.Notifier(lambda: e.box["active"], e.queue, e.tmp / "state.json",
                        e.clock, timezone.utc)
    e.clock.advance(300)
    e.box["active"] = [item("alpha", "api")]
    again.poll()
    assert any("fonctionne de nouveau" in t for t in texts(e))


# --- Prometheus injoignable ---

def test_prometheus_down_and_back(e):
    started(e)
    e.box["active"] = None
    e.n.poll()
    assert texts(e) == []
    e.clock.advance(15)
    e.n.poll()
    assert "Prometheus ne répond plus" in texts(e)[0]
    drain(e)
    e.clock.advance(60)
    e.box["active"] = [item("alpha", "api")]
    e.n.poll()
    assert "répond de nouveau" in texts(e)[0]


def test_prometheus_never_reached_waits_longer(e):
    e.box["active"] = None
    for _ in range(nt.BOOT_POLLS - 1):
        e.n.poll()
    assert texts(e) == []
    e.n.poll()
    assert "Prometheus ne répond plus" in texts(e)[0]


# --- file durable ---

def test_queue_is_persisted(e):
    e.queue.add("bonjour", 1.0)
    assert nt.Queue(e.tmp / "queue.json").items[0]["text"] == "bonjour"


def test_queue_ignores_a_corrupted_file(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text("pas du json", encoding="utf-8")
    assert nt.Queue(path).items == []


def make_sender(e, results):
    sent = []

    def send(text):
        kind = results.pop(0) if results else ("ok", None)
        if kind[0] == "ok":
            sent.append(text)
        return kind

    return nt.Sender(e.queue, send, e.clock, timezone.utc, pause=lambda s: None), sent


def test_message_survives_a_network_outage(e):
    e.queue.add("a", e.clock())
    sender, sent = make_sender(e, [("network", None)])
    sender.flush()
    assert sent == [] and len(e.queue.items) == 1
    sender.flush()                      # trop tôt : délai d'attente
    assert sent == []
    e.clock.advance(6)
    sender.flush()
    assert sent == ["a"] and e.queue.items == []


def test_order_is_kept_after_an_outage(e):
    for text in "abc":
        e.queue.add(text, e.clock())
    sender, sent = make_sender(e, [("network", None)])
    sender.flush()
    e.clock.advance(6)
    sender.flush()
    assert sent == ["a", "b", "c"]


def test_late_message_is_flagged(e):
    e.queue.add("a", e.clock())
    e.clock.advance(3600)
    sender, sent = make_sender(e, [])
    sender.flush()
    assert sent[0].startswith("⏳ Message en retard") and sent[0].endswith("a")


def test_recent_message_is_not_flagged(e):
    e.queue.add("a", e.clock())
    sender, sent = make_sender(e, [])
    sender.flush()
    assert sent == ["a"]


def test_rate_limit_is_respected(e):
    e.queue.add("a", e.clock())
    sender, sent = make_sender(e, [("rate", 30)])
    sender.flush()
    e.clock.advance(10)
    sender.flush()
    assert sent == []
    e.clock.advance(21)
    sender.flush()
    assert sent == ["a"]


def test_invalid_message_is_dropped_after_five_refusals(e):
    e.queue.add("a", e.clock())
    e.queue.add("b", e.clock())
    sender, sent = make_sender(e, [("rejected", 400)] * 5)
    for _ in range(5):
        sender.flush()
        e.clock.advance(400)
    assert len(sent) == 1 and sent[0].endswith("b")


def test_auth_error_never_drops_the_message(e):
    e.queue.add("a", e.clock())
    sender, sent = make_sender(e, [("auth", 401)] * 10)
    for _ in range(10):
        sender.flush()
        e.clock.advance(301)
    assert sent == [] and len(e.queue.items) == 1


# --- send_telegram ---

class Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def http_error(code, body=b"{}"):
    return urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(body))


def patch(monkeypatch, result):
    def fake(request, timeout=0):
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(nt.urllib.request, "urlopen", fake)


def test_send_ok(monkeypatch):
    patch(monkeypatch, Response())
    assert nt.send_telegram("t", "1", "x") == ("ok", None)


def test_send_network_error(monkeypatch):
    patch(monkeypatch, urllib.error.URLError("pas de réseau"))
    assert nt.send_telegram("t", "1", "x") == ("network", None)


def test_send_rate_limited(monkeypatch):
    body = json.dumps({"parameters": {"retry_after": 7}}).encode()
    patch(monkeypatch, http_error(429, body))
    assert nt.send_telegram("t", "1", "x") == ("rate", 7)


@pytest.mark.parametrize("code,kind", [(401, "auth"), (403, "auth"), (404, "auth"),
                                       (400, "rejected"), (500, "network")])
def test_send_http_errors(monkeypatch, code, kind):
    patch(monkeypatch, http_error(code))
    assert nt.send_telegram("t", "1", "x")[0] == kind


def test_main_requires_credentials(capsys):
    assert nt.main({}) == 2
    assert "TELEGRAM_TOKEN" in capsys.readouterr().out