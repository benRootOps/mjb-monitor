import json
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


def item(health="up", error=""):
    return {"labels": {"project": "alpha", "target": "api", "job": "alpha-api"},
            "health": health, "lastError": error}


@pytest.fixture
def e(tmp_path):
    clock = Clock()
    box = {"active": [item()]}
    queue = nt.Queue(tmp_path / "queue.json")
    notifier = nt.Notifier(lambda: box["active"], queue, tmp_path / "state.json",
                           clock, timezone.utc)
    return SimpleNamespace(clock=clock, box=box, queue=queue, n=notifier, tmp=tmp_path)


def texts(e):
    return [i["text"] for i in e.queue.items]


def count(e, needle):
    return sum(needle in t for t in texts(e))


def started(e):
    e.n.poll()
    while e.queue.first():
        e.queue.pop()


def cycle(e):
    """Une panne de 30 s suivie d'un rétablissement."""
    e.box["active"] = [item("down", "connection refused")]
    e.n.poll()
    e.clock.advance(15)
    e.n.poll()
    e.clock.advance(15)
    e.box["active"] = [item()]
    e.n.poll()
    e.clock.advance(15)


def make_sender(e):
    sent = []

    def send(text):
        sent.append(text)
        return ("ok", None)

    return nt.Sender(e.queue, send, e.clock, timezone.utc, pause=lambda s: None), sent


# --- longueur ---

def test_long_text_is_truncated_to_the_telegram_limit(e):
    e.queue.add("x" * 10_000, e.clock())
    sender, sent = make_sender(e)
    sender.flush()
    assert len(sent[0]) <= nt.MAX_TEXT and sent[0].endswith("…")


# --- plafond de la file ---

def regular(queue):
    return [i for i in queue.items if i.get("kind") != "summary"]


def test_full_queue_drops_the_oldest_and_says_so(e):
    for n in range(nt.MAX_QUEUE + 5):
        e.queue.add(f"m{n}", float(n))
    assert len(regular(e.queue)) == nt.MAX_QUEUE
    assert regular(e.queue)[0]["text"] == "m5"
    summary = e.queue.items[0]
    assert summary["kind"] == "summary" and summary["count"] == 5
    assert "5 alerte" in summary["text"]


def test_only_one_summary_is_kept(e):
    for n in range(nt.MAX_QUEUE + 2):
        e.queue.add(f"m{n}", float(n))
    assert sum(i.get("kind") == "summary" for i in e.queue.items) == 1
    assert e.queue.items[0]["count"] == 2


def test_cap_survives_a_reload(e):
    for n in range(nt.MAX_QUEUE + 3):
        e.queue.add(f"m{n}", float(n))
    again = nt.Queue(e.tmp / "queue.json")
    assert len(regular(again)) == nt.MAX_QUEUE
    assert again.items[0]["count"] == 3


# --- fichier de file ---

def test_oversized_queue_file_is_set_aside(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text("[" + " " * (nt.MAX_FILE_BYTES + 1) + "]", encoding="utf-8")
    assert nt.Queue(path).items == []
    assert (tmp_path / "queue.json.bad").exists() and not path.exists()


def test_invalid_items_are_dropped_on_load(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text(json.dumps([
        {"text": "bon", "event_ts": 1.0},
        "pas un dict", {"event_ts": 1.0}, {"text": 5, "event_ts": 1.0},
        {"text": "x", "event_ts": True}, {"text": "x", "event_ts": "demain"},
    ]), encoding="utf-8")
    assert [i["text"] for i in nt.Queue(path).items] == ["bon"]


def test_long_text_is_cut_on_load(tmp_path):
    path = tmp_path / "queue.json"
    path.write_text(json.dumps([{"text": "x" * 10_000, "event_ts": 1.0}]), encoding="utf-8")
    assert len(nt.Queue(path).items[0]["text"]) == nt.MAX_TEXT


# --- cible instable ---

def test_flapping_target_is_muted_after_the_limit(e):
    started(e)
    for _ in range(5):
        cycle(e)
    assert count(e, "ne répond plus") == 3 and count(e, "de nouveau") == 3
    assert count(e, "très souvent") == 1


def test_target_is_announced_again_once_quiet(e):
    started(e)
    for _ in range(5):
        cycle(e)
    e.queue.items.clear()
    e.clock.advance(nt.RATE_WINDOW + 100)
    cycle(e)
    assert count(e, "ne répond plus") == 1 and count(e, "de nouveau") == 1


def test_outage_started_while_muted_is_announced_when_the_window_clears(e):
    started(e)
    for _ in range(3):
        cycle(e)
    e.box["active"] = [item("down", "connection refused")]
    e.n.poll()
    e.clock.advance(15)
    e.n.poll()                                   # suspendue : message d'instabilité
    assert count(e, "très souvent") == 1
    e.queue.items.clear()
    e.clock.advance(nt.RATE_WINDOW + 100)
    e.n.poll()
    assert count(e, "ne répond plus") == 1


def test_an_announced_outage_always_gets_its_recovery(e, monkeypatch):
    monkeypatch.setattr(nt, "ALERTS_PER_HOUR", 1)
    started(e)
    cycle(e)
    assert count(e, "ne répond plus") == 1 and count(e, "de nouveau") == 1
    cycle(e)
    assert count(e, "très souvent") == 1
    assert count(e, "ne répond plus") == 1 and count(e, "de nouveau") == 1


def test_old_state_without_announced_still_sends_the_recovery(e):
    state = nt._fresh_state()
    state["targets"]["alpha/api"] = {"polls": 2, "since": e.clock() - 600, "notified": True}
    (e.tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")
    again = nt.Notifier(lambda: e.box["active"], e.queue, e.tmp / "state.json",
                        e.clock, timezone.utc)
    again.poll()
    assert count(e, "de nouveau") == 1