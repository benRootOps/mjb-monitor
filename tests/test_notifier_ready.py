import json
from datetime import timezone

from core import notifier as nt


def item(health="up"):
    return {"labels": {"project": "alpha", "target": "api", "job": "alpha-api"},
            "health": health, "lastError": ""}


def make(tmp_path, active, key="abc"):
    queue = nt.Queue(tmp_path / "queue.json")
    notifier = nt.Notifier(lambda: active["v"], queue, tmp_path / "state.json",
                           tz=timezone.utc, ready_key=key)
    return notifier, queue


def ready_count(queue):
    return sum("est en place" in i["text"] for i in queue.items)


def drain(queue):
    while queue.first():
        queue.pop()


def test_ready_message_is_sent_once_across_restarts(tmp_path):
    active = {"v": [item()]}
    n, q = make(tmp_path, active)
    n.poll()
    assert ready_count(q) == 1
    drain(q)
    for _ in range(3):                      # redémarrages successifs
        n, q = make(tmp_path, active)
        n.poll()
        assert ready_count(q) == 0


def test_ready_message_not_duplicated_while_still_queued(tmp_path):
    active = {"v": [item()]}
    n, q = make(tmp_path, active)
    n.poll()                                # pas encore livré (coupure)
    n2, q2 = make(tmp_path, active)         # redémarrage : la file est rechargée
    n2.poll()
    assert ready_count(q2) == 1


def test_new_chat_id_gives_a_new_ready_message(tmp_path):
    active = {"v": [item()]}
    n, q = make(tmp_path, active, key="aaa")
    n.poll()
    drain(q)
    n, q = make(tmp_path, active, key="bbb")
    n.poll()
    assert ready_count(q) == 1


def test_state_from_a_previous_version_counts_as_announced(tmp_path):
    state = {"prom": {"fail": 0, "since": None, "notified": False, "seen": True},
             "targets": {}}
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    n, q = make(tmp_path, {"v": [item()]})
    n.poll()
    assert ready_count(q) == 0


def test_ready_waits_for_prometheus_then_is_sent_once(tmp_path):
    active = {"v": None}
    n, q = make(tmp_path, active)
    n.poll()
    assert ready_count(q) == 0
    active["v"] = [item()]
    n.poll()
    assert ready_count(q) == 1
    drain(q)
    n, q = make(tmp_path, active)
    n.poll()
    assert ready_count(q) == 0