from cli import main as cli

CONFIG = "config/config.yaml"


def compose(prom_image="p:1", extra=False):
    text = f"services:\n  prometheus:\n    image: {prom_image}\n  grafana:\n    image: g:1\n"
    return text + ("  node-exporter:\n    image: n:1\n" if extra else "")


def run_up(monkeypatch, tmp_path, old_compose, new_compose, old_prom, new_prom,prom_running=True):
    compose_file = tmp_path / "docker-compose.yml"
    prom = tmp_path / "prometheus.yml"
    compose_file.write_text(old_compose, encoding="utf-8")
    prom.write_text(old_prom, encoding="utf-8")

    def fake_generate(config, output_dir):
        compose_file.write_text(new_compose, encoding="utf-8")
        prom.write_text(new_prom, encoding="utf-8")
        return {"compose": compose_file, "prometheus": prom, "dashboard": tmp_path / "d.json"}

    calls = []
    monkeypatch.setattr(cli, "stack_running",
                        lambda c, service=None: prom_running if service == "prometheus" else True)
    monkeypatch.setattr(cli, "preflight", lambda config, out: [])
    monkeypatch.setattr(cli, "generate_all", fake_generate)
    monkeypatch.setattr(cli, "_run_compose", lambda cmd, env: calls.append(cmd) or 0)
    code = cli.main(["--config", CONFIG, "--env-file", "",
                     "--output-dir", str(tmp_path), "up"])
    return code, calls


def has_kill(calls):
    return any("kill" in cmd for cmd in calls)


def test_no_sighup_when_prometheus_container_is_recreated(monkeypatch, tmp_path):
    code, calls = run_up(monkeypatch, tmp_path,
                         compose("p:1"), compose("p:2"), "a", "b")
    assert code == 0 and not has_kill(calls)


def test_sighup_when_a_service_is_added(monkeypatch, tmp_path):
    code, calls = run_up(monkeypatch, tmp_path,
                         compose(), compose(extra=True), "a", "b")
    assert code == 0 and has_kill(calls)


def test_sighup_when_a_service_is_removed(monkeypatch, tmp_path):
    code, calls = run_up(monkeypatch, tmp_path,
                         compose(extra=True), compose(), "a", "b")
    assert code == 0 and has_kill(calls)


def test_sighup_when_only_prometheus_config_changes(monkeypatch, tmp_path):
    code, calls = run_up(monkeypatch, tmp_path, compose(), compose(), "a", "b")
    assert code == 0 and has_kill(calls)


def test_no_sighup_when_nothing_changes(monkeypatch, tmp_path):
    code, calls = run_up(monkeypatch, tmp_path, compose(), compose(), "a", "a")
    assert code == 0 and not has_kill(calls)


def test_up_removes_orphans(monkeypatch, tmp_path):
    _, calls = run_up(monkeypatch, tmp_path, compose(), compose(), "a", "a")
    up = [cmd for cmd in calls if "up" in cmd][0]
    assert "--remove-orphans" in up

def test_no_sighup_when_prometheus_was_stopped_but_the_rest_runs(monkeypatch, tmp_path):
    code, calls = run_up(monkeypatch, tmp_path, compose(), compose(), "a", "b",
                         prom_running=False)
    assert code == 0 and not has_kill(calls)