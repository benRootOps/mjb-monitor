import socket
import subprocess

import pytest
import yaml

from cli import main as cli

from core.compose_generator import GRAFANA_DEFAULT_IMAGE, PROMETHEUS_DEFAULT_IMAGE

DEFAULT_IMAGES = (PROMETHEUS_DEFAULT_IMAGE, GRAFANA_DEFAULT_IMAGE)



class FakeRun:
    """Remplace subprocess.run : enregistre les appels, simule Docker."""

    def __init__(self, existing_networks=("mjb-monitor-net",), compose_code=0,
                 running=False, images=DEFAULT_IMAGES, daemon_ok=True, compose_ok=True):
        self.existing_networks = set(existing_networks)
        self.compose_code = compose_code
        self.running = running
        self.images = set(images)
        self.daemon_ok = daemon_ok
        self.compose_ok = compose_ok
        self.compose_calls = []

    def __call__(self, cmd, **kwargs):
        if cmd[:3] == ["docker", "network", "inspect"]:
            code = 0 if cmd[3] in self.existing_networks else 1
            return subprocess.CompletedProcess(cmd, code)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0 if cmd[3] in self.images else 1)
        if cmd[:2] == ["docker", "info"]:
            return subprocess.CompletedProcess(cmd, 0 if self.daemon_ok else 1)
        if cmd[:3] == ["docker", "compose", "version"]:
            return subprocess.CompletedProcess(cmd, 0 if self.compose_ok else 1)
        if "ps" in cmd:  # état de la stack (preflight)
            out = "abc123\n" if self.running else ""
            return subprocess.CompletedProcess(cmd, 0, stdout=out)
        self.compose_calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, self.compose_code)


@pytest.fixture
def docker(monkeypatch):
    fake = FakeRun()
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(cli.subprocess, "run", fake)
    monkeypatch.setattr(cli, "port_in_use", lambda port: False)
    monkeypatch.setenv("GRAFANA_ADMIN_PASSWORD", "un-mot-de-passe-solide")
    monkeypatch.delenv("GRAFANA_PORT", raising=False)
    monkeypatch.delenv("PROMETHEUS_PORT", raising=False)
    monkeypatch.delenv("PROMETHEUS_IMAGE", raising=False)
    monkeypatch.delenv("GRAFANA_IMAGE", raising=False)
    return fake


def run_cli(*args, tmp_path):
    return cli.main(["--output-dir", str(tmp_path / "gen"), *args])


def test_validate_ok(capsys, tmp_path):
    assert run_cli("config", "validate", tmp_path=tmp_path) == 0
    assert "Configuration valide : 1 projet(s), 1 target(s)" in capsys.readouterr().out


def test_validate_invalid_config(capsys, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("projects: []\n", encoding="utf-8")
    code = cli.main(["--config", str(bad), "config", "validate"])
    assert code == 1
    assert "Erreur de configuration" in capsys.readouterr().err


def test_validate_missing_file(capsys, tmp_path):
    code = cli.main(["--config", str(tmp_path / "absent.yaml"), "config", "validate"])
    assert code == 1
    assert "introuvable" in capsys.readouterr().err


def test_up_requires_password(docker, monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD", raising=False)
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "GRAFANA_ADMIN_PASSWORD" in capsys.readouterr().err
    assert docker.compose_calls == []
    assert not (tmp_path / "gen").exists()


def test_up_rejects_short_password(docker, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GRAFANA_ADMIN_PASSWORD", "abc")
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "trop court" in capsys.readouterr().err
    assert docker.compose_calls == []


def test_up_requires_docker(docker, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "Docker est introuvable" in capsys.readouterr().err


def test_up_missing_network_gives_exact_command(docker, capsys, tmp_path):
    docker.existing_networks = set()
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "docker network create mjb-monitor-net" in capsys.readouterr().err
    assert docker.compose_calls == []


def test_up_success_generates_and_runs_compose(docker, tmp_path):
    assert run_cli("up", tmp_path=tmp_path) == 0
    gen = tmp_path / "gen"
    assert (gen / "prometheus.yml").is_file()
    assert (gen / "docker-compose.yml").is_file()
    cmd, _ = docker.compose_calls[0]
    assert cmd == ["docker", "compose", "-f", str(gen / "docker-compose.yml"),
               "up", "-d", "--remove-orphans"]


def test_up_propagates_compose_failure(docker, tmp_path):
    docker.compose_code = 3
    assert run_cli("up", tmp_path=tmp_path) == 3


def test_down_without_generated_files(docker, capsys, tmp_path):
    assert run_cli("down", tmp_path=tmp_path) == 1
    assert "Lance d'abord 'up'" in capsys.readouterr().err


def test_down_runs_compose_with_placeholder_password(docker, monkeypatch, tmp_path):
    run_cli("up", tmp_path=tmp_path)
    docker.compose_calls.clear()
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD", raising=False)
    assert run_cli("down", tmp_path=tmp_path) == 0
    cmd, kwargs = docker.compose_calls[0]
    assert cmd[-1] == "down"
    assert kwargs["env"]["GRAFANA_ADMIN_PASSWORD"] == "unused-for-down"


def test_down_keeps_real_password_when_set(docker, tmp_path):
    run_cli("up", tmp_path=tmp_path)
    docker.compose_calls.clear()
    run_cli("down", tmp_path=tmp_path)
    _, kwargs = docker.compose_calls[0]
    assert kwargs["env"]["GRAFANA_ADMIN_PASSWORD"] == "un-mot-de-passe-solide"


def test_no_command_is_an_error():
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2


# --- preflight des ports -------------------------------------------------

def test_up_fails_when_grafana_port_in_use(docker, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "port_in_use", lambda port: port == 3000)
    assert run_cli("up", tmp_path=tmp_path) == 1
    err = capsys.readouterr().err
    assert "Port 3000 déjà utilisé (Grafana)" in err
    assert "export GRAFANA_PORT=3001" in err
    assert docker.compose_calls == []
    assert not (tmp_path / "gen").exists()


def test_up_fails_when_prometheus_port_in_use(docker, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "port_in_use", lambda port: port == 9090)
    assert run_cli("up", tmp_path=tmp_path) == 1
    err = capsys.readouterr().err
    assert "Port 9090 déjà utilisé (Prometheus)" in err
    assert "export PROMETHEUS_PORT=9091" in err


def test_up_uses_custom_port_from_env(docker, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "port_in_use", lambda port: port == 3000)
    monkeypatch.setenv("GRAFANA_PORT", "3001")
    assert run_cli("up", tmp_path=tmp_path) == 0


def test_up_rejects_invalid_port_value(docker, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GRAFANA_PORT", "abc")
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "GRAFANA_PORT invalide" in capsys.readouterr().err


def test_up_rejects_identical_ports(docker, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GRAFANA_PORT", "4000")
    monkeypatch.setenv("PROMETHEUS_PORT", "4000")
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "doivent être différents" in capsys.readouterr().err


def test_port_check_skipped_when_stack_already_running(docker, monkeypatch, tmp_path):
    assert run_cli("up", tmp_path=tmp_path) == 0          # génère les fichiers
    docker.running = True
    monkeypatch.setattr(cli, "port_in_use", lambda port: True)
    assert run_cli("up", tmp_path=tmp_path) == 0          # ports "occupés" par la stack elle-même


def test_port_check_runs_when_files_exist_but_stack_stopped(docker, monkeypatch, tmp_path):
    assert run_cli("up", tmp_path=tmp_path) == 0
    docker.running = False
    monkeypatch.setattr(cli, "port_in_use", lambda port: port == 3000)
    assert run_cli("up", tmp_path=tmp_path) == 1


def test_suggest_port_skips_occupied_ports(monkeypatch):
    monkeypatch.setattr(cli, "port_in_use", lambda port: port in {3001, 3002})
    assert cli.suggest_port(3000) == 3003


def test_port_in_use_detects_real_listener():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        assert cli.port_in_use(port) is True
    assert cli.port_in_use(port) is False


# --- doctor ---------------------------------------------------------------

@pytest.fixture
def doc(docker, monkeypatch):
    """Environnement sain : tout est prêt, y compris la variable secrète du plugin."""
    monkeypatch.setenv("TELEGRAM_TOKEN", "valeur-de-test")
    return docker


def write_config(tmp_path, projects, plugins=None):
    data = {"projects": projects}
    if plugins is not None:
        data["plugins"] = plugins
    path = tmp_path / "doctor.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def one_project(host="api", network="mjb-monitor-net"):
    project = {"name": "alpha", "targets": [{"name": "api", "host": host, "port": 8000}]}
    if network:
        project["network"] = network
    return [project]


def doctor_cli(tmp_path, config=None):
    args = ["--output-dir", str(tmp_path / "gen")]
    if config is not None:
        args = ["--config", str(config), *args]
    return cli.main([*args, "doctor"])


def test_doctor_all_ok(doc, capsys, tmp_path):
    assert doctor_cli(tmp_path) == 0
    out = capsys.readouterr().out
    assert "[FAIL]" not in out and "[WARN]" not in out
    assert "0 avertissement(s), 0 erreur(s)" in out
    assert "un-mot-de-passe-solide" not in out


def test_doctor_changes_nothing(doc, tmp_path):
    assert doctor_cli(tmp_path) == 0
    assert doc.compose_calls == []
    assert not (tmp_path / "gen").exists()


def test_doctor_invalid_config_still_checks_the_rest(doc, capsys, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("projects: []\n", encoding="utf-8")
    assert doctor_cli(tmp_path, bad) == 1
    out = capsys.readouterr().out
    assert "[FAIL] Configuration" in out
    assert "Docker présent" in out


def test_doctor_docker_missing(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    assert doctor_cli(tmp_path) == 1
    out = capsys.readouterr().out
    assert "Docker introuvable" in out
    assert "Démon" not in out


def test_doctor_daemon_unreachable(doc, capsys, tmp_path):
    doc.daemon_ok = False
    assert doctor_cli(tmp_path) == 1
    out = capsys.readouterr().out
    assert "Démon Docker inaccessible" in out
    assert "groupe docker" in out


def test_doctor_compose_plugin_missing(doc, capsys, tmp_path):
    doc.compose_ok = False
    assert doctor_cli(tmp_path) == 1
    assert "Plugin 'docker compose' introuvable" in capsys.readouterr().out


def test_doctor_password_missing(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD", raising=False)
    assert doctor_cli(tmp_path) == 1
    assert "[FAIL] GRAFANA_ADMIN_PASSWORD absente" in capsys.readouterr().out


def test_doctor_password_too_short_and_never_printed(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GRAFANA_ADMIN_PASSWORD", "pw-12")
    assert doctor_cli(tmp_path) == 1
    out = capsys.readouterr().out
    assert "trop court" in out
    assert "pw-12" not in out


def test_doctor_missing_network_gives_exact_command(doc, capsys, tmp_path):
    doc.existing_networks = set()
    assert doctor_cli(tmp_path) == 1
    assert "docker network create mjb-monitor-net" in capsys.readouterr().out


def test_doctor_project_without_network_warns(doc, capsys, tmp_path):
    cfg = write_config(tmp_path, one_project(host="host.docker.internal", network=None))
    assert doctor_cli(tmp_path, cfg) == 0
    out = capsys.readouterr().out
    assert "[WARN] Projet 'alpha' sans réseau" in out
    assert "[FAIL]" not in out


def test_doctor_localhost_target_warns(doc, capsys, tmp_path):
    cfg = write_config(tmp_path, one_project(host="localhost"))
    assert doctor_cli(tmp_path, cfg) == 0
    assert "désigne le conteneur Prometheus" in capsys.readouterr().out


def test_doctor_unresolvable_host_without_network_warns(doc, capsys, tmp_path):
    cfg = write_config(tmp_path, one_project(host="api", network=None))
    assert doctor_cli(tmp_path, cfg) == 0
    assert "ne sera pas résolu" in capsys.readouterr().out


def test_doctor_ip_target_without_network_is_fine(doc, capsys, tmp_path):
    cfg = write_config(tmp_path, one_project(host="192.168.1.10", network=None))
    assert doctor_cli(tmp_path, cfg) == 0
    out = capsys.readouterr().out
    assert "ne sera pas résolu" not in out
    assert "sans réseau" in out


def test_doctor_port_in_use_fails_with_suggestion(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "port_in_use", lambda port: port == 3000)
    assert doctor_cli(tmp_path) == 1
    out = capsys.readouterr().out
    assert "[FAIL] Port 3000" in out
    assert "export GRAFANA_PORT=3001" in out


def test_doctor_skips_ports_when_stack_running(doc, monkeypatch, capsys, tmp_path):
    assert run_cli("up", tmp_path=tmp_path) == 0
    doc.running = True
    monkeypatch.setattr(cli, "port_in_use", lambda port: True)
    assert doctor_cli(tmp_path) == 0
    assert "en cours d'exécution" in capsys.readouterr().out


def test_doctor_missing_plugin_secret_warns(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    cfg = write_config(tmp_path, one_project(),
                       plugins={"telegram": {"enabled": True, "token_env": "TELEGRAM_TOKEN"}})
    assert doctor_cli(tmp_path, cfg) == 0
    assert "Plugin 'telegram' : variable TELEGRAM_TOKEN non définie" in capsys.readouterr().out

def test_doctor_ignores_secrets_of_disabled_plugin(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    cfg = write_config(tmp_path, one_project(),
                       plugins={"telegram": {"enabled": False, "token_env": "TELEGRAM_TOKEN"}})
    assert doctor_cli(tmp_path, cfg) == 0
    assert "TELEGRAM_TOKEN" not in capsys.readouterr().out


def test_doctor_summary_counts(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD", raising=False)
    doc.images = set()
    assert doctor_cli(tmp_path) == 1
    out = capsys.readouterr().out
    assert "2 avertissement(s), 1 erreur(s)" in out
    assert "Corrige les erreurs" in out


# --- robustesse : sondes, démon, écriture, rechargement -------------------

def one_target_project(extra=False):
    targets = [{"name": "api", "host": "api", "port": 8000}]
    if extra:
        targets.append({"name": "worker", "host": "worker", "port": 9100})
    return [{"name": "alpha", "network": "mjb-monitor-net", "targets": targets}]


def up_with(cfg, tmp_path):
    return cli.main(["--config", str(cfg), "--output-dir", str(tmp_path / "gen"), "up"])


def kill_calls(docker):
    return [cmd for cmd, _ in docker.compose_calls if "kill" in cmd]


def test_up_reports_a_stopped_daemon_without_a_misleading_network_error(docker, capsys, tmp_path):
    docker.daemon_ok = False
    docker.existing_networks = set()
    assert run_cli("up", tmp_path=tmp_path) == 1
    err = capsys.readouterr().err
    assert "démon Docker" in err
    assert "Réseau Docker" not in err
    assert docker.compose_calls == []
    assert not (tmp_path / "gen").exists()


def test_up_requires_the_compose_plugin(docker, capsys, tmp_path):
    docker.compose_ok = False
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "docker compose" in capsys.readouterr().err
    assert docker.compose_calls == []


def test_probes_survive_timeouts_and_missing_binary(monkeypatch):
    from pathlib import Path

    def timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 1)

    def missing(cmd, **kwargs):
        raise FileNotFoundError("docker")

    for failing in (timeout, missing):
        monkeypatch.setattr(cli.subprocess, "run", failing)
        assert cli.docker_daemon_ok() is False
        assert cli.compose_plugin_ok() is False
        assert cli.network_exists("net") is False
        assert cli.image_exists("img") is False
        assert cli.stack_running(Path("compose.yml")) is False


def test_probes_pass_a_timeout(monkeypatch):
    seen = []

    def run(cmd, **kwargs):
        seen.append(kwargs.get("timeout"))
        return subprocess.CompletedProcess(cmd, 0, stdout="")

    monkeypatch.setattr(cli.subprocess, "run", run)
    cli.docker_daemon_ok()
    cli.network_exists("net")
    assert seen == [cli.PROBE_TIMEOUT, cli.PROBE_TIMEOUT]


def test_image_repo_handles_tags_digests_and_registry_ports():
    assert cli._image_repo("grafana/grafana:11.4.0") == "grafana/grafana"
    assert cli._image_repo("grafana/grafana@sha256:abc123") == "grafana/grafana"
    assert cli._image_repo("localhost:5000/img:1.0") == "localhost:5000/img"
    assert cli._image_repo("alpine") == "alpine"


def test_up_reports_an_unwritable_output_dir(docker, monkeypatch, capsys, tmp_path):
    def boom(config, output_dir):
        raise PermissionError("accès refusé")

    monkeypatch.setattr(cli, "generate_all", boom)
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "Impossible d'écrire" in capsys.readouterr().err
    assert docker.compose_calls == []


def test_up_reports_docker_vanishing_at_launch(docker, monkeypatch, capsys, tmp_path):
    def run(cmd, **kwargs):
        if "up" in cmd and "-d" in cmd:
            raise FileNotFoundError("docker")
        return docker(cmd, **kwargs)

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert run_cli("up", tmp_path=tmp_path) == 1
    assert "Impossible de lancer Docker" in capsys.readouterr().err


def test_keyboard_interrupt_returns_130(docker, monkeypatch, capsys, tmp_path):
    def interrupted(args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "cmd_up", interrupted)
    assert run_cli("up", tmp_path=tmp_path) == 130
    assert "Interrompu" in capsys.readouterr().err


def test_up_reloads_prometheus_when_the_config_changed_on_a_running_stack(docker, tmp_path):
    cfg = write_config(tmp_path, one_target_project())
    assert up_with(cfg, tmp_path) == 0
    assert kill_calls(docker) == []          # première fois : la stack ne tournait pas
    docker.running = True
    write_config(tmp_path, one_target_project(extra=True))
    assert up_with(cfg, tmp_path) == 0
    calls = kill_calls(docker)
    assert len(calls) == 1
    assert calls[0][-4:] == ["kill", "-s", "SIGHUP", "prometheus"]


def test_up_does_not_reload_when_nothing_changed(docker, tmp_path):
    cfg = write_config(tmp_path, one_target_project())
    up_with(cfg, tmp_path)
    docker.running = True
    assert up_with(cfg, tmp_path) == 0
    assert kill_calls(docker) == []


def test_up_does_not_reload_when_the_stack_was_not_running(docker, tmp_path):
    cfg = write_config(tmp_path, one_target_project())
    up_with(cfg, tmp_path)
    write_config(tmp_path, one_target_project(extra=True))
    assert up_with(cfg, tmp_path) == 0       # docker.running reste False
    assert kill_calls(docker) == []

def test_up_does_not_reload_when_only_prometheus_was_stopped(docker, monkeypatch, tmp_path):
    cfg = write_config(tmp_path, one_target_project())
    up_with(cfg, tmp_path)
    docker.running = True
    write_config(tmp_path, one_target_project(extra=True))

    def run(cmd, **kwargs):
        if "ps" in cmd and "prometheus" in cmd:      # sonde du service prometheus seul
            return subprocess.CompletedProcess(cmd, 0, stdout="")
        return docker(cmd, **kwargs)

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert up_with(cfg, tmp_path) == 0
    assert kill_calls(docker) == []

def test_up_does_not_reload_when_compose_up_fails(docker, tmp_path):
    cfg = write_config(tmp_path, one_target_project())
    up_with(cfg, tmp_path)
    docker.running = True
    docker.compose_code = 3
    write_config(tmp_path, one_target_project(extra=True))
    assert up_with(cfg, tmp_path) == 3
    assert kill_calls(docker) == []


def test_up_reports_a_failed_reload(docker, monkeypatch, capsys, tmp_path):
    cfg = write_config(tmp_path, one_target_project())
    up_with(cfg, tmp_path)
    docker.running = True
    write_config(tmp_path, one_target_project(extra=True))

    def run(cmd, **kwargs):
        if "kill" in cmd:
            return subprocess.CompletedProcess(cmd, 5)
        return docker(cmd, **kwargs)

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert up_with(cfg, tmp_path) == 5
    err = capsys.readouterr().err
    assert "n'a pas rechargé" in err and "restart prometheus" in err


# --- fichier .env et ports mémorisés ----------------------------------------

def write_env_file(tmp_path, text, mode=0o600):
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def env_up(tmp_path, env_file=None):
    args = ["--env-file", str(env_file)] if env_file is not None else []
    return cli.main([*args, "--output-dir", str(tmp_path / "gen"), "up"])


def compose_env(docker, index=0):
    return docker.compose_calls[index][1]["env"]


@pytest.fixture
def busy(monkeypatch):
    """Port 3000 occupé, terminal interactif, réponse donnée par state['answer']."""
    state = {"busy": {3000}, "asked": [], "answer": True}
    monkeypatch.setattr(cli, "port_in_use", lambda port: port in state["busy"])
    monkeypatch.setattr(cli, "_interactive", lambda: True)

    def ask(question, default=True):
        state["asked"].append(question)
        return state["answer"]

    monkeypatch.setattr(cli, "_ask_yes_no", ask)
    return state


def test_env_file_supplies_missing_values(docker, monkeypatch, tmp_path):
    monkeypatch.delenv("GRAFANA_ADMIN_PASSWORD")
    env_file = write_env_file(
        tmp_path, "GRAFANA_ADMIN_PASSWORD=mot-de-passe-du-fichier\nGRAFANA_PORT=3005\n")
    assert env_up(tmp_path, env_file) == 0
    env = compose_env(docker)
    assert env["GRAFANA_ADMIN_PASSWORD"] == "mot-de-passe-du-fichier"
    assert env["GRAFANA_PORT"] == "3005"


def test_environment_wins_over_the_env_file(docker, monkeypatch, tmp_path):
    monkeypatch.setenv("GRAFANA_PORT", "3009")
    env_file = write_env_file(tmp_path, "GRAFANA_PORT=3005\n")
    assert env_up(tmp_path, env_file) == 0
    assert compose_env(docker)["GRAFANA_PORT"] == "3009"


def test_missing_env_file_is_ignored(docker, capsys, tmp_path):
    assert env_up(tmp_path, tmp_path / "absent.env") == 0
    assert "Avertissement" not in capsys.readouterr().err


def test_invalid_env_lines_are_reported_without_leaking_values(docker, capsys, tmp_path):
    env_file = write_env_file(
        tmp_path, "GRAFANA_PORT=3005\nCECI N'EST PAS UNE LIGNE\nMON_SECRET=ne-pas-afficher\n")
    env_up(tmp_path, env_file)
    captured = capsys.readouterr()
    assert "ligne 2" in captured.err
    assert "ne-pas-afficher" not in captured.out + captured.err


def test_open_permissions_trigger_a_warning(docker, capsys, tmp_path):
    env_up(tmp_path, write_env_file(tmp_path, "GRAFANA_PORT=3005\n", mode=0o644))
    assert "chmod 600" in capsys.readouterr().err


def test_restricted_permissions_trigger_no_warning(docker, capsys, tmp_path):
    env_up(tmp_path, write_env_file(tmp_path, "GRAFANA_PORT=3005\n", mode=0o600))
    assert "chmod" not in capsys.readouterr().err


def test_env_file_variable_selects_the_file(docker, monkeypatch, tmp_path):
    env_file = write_env_file(tmp_path, "GRAFANA_PORT=3005\n")
    monkeypatch.setenv("MJB_ENV_FILE", str(env_file))
    assert cli.main(["--output-dir", str(tmp_path / "gen"), "up"]) == 0
    assert compose_env(docker)["GRAFANA_PORT"] == "3005"


def test_empty_env_file_option_disables_loading(docker, monkeypatch, tmp_path):
    env_file = write_env_file(tmp_path, "GRAFANA_PORT=3005\n")
    monkeypatch.setenv("MJB_ENV_FILE", str(env_file))
    assert cli.main(["--env-file", "", "--output-dir", str(tmp_path / "gen"), "up"]) == 0
    assert "GRAFANA_PORT" not in compose_env(docker)


def test_busy_port_can_be_replaced_and_remembered(docker, busy, tmp_path):
    env_file = tmp_path / ".env"
    assert env_up(tmp_path, env_file) == 0
    assert "GRAFANA_PORT=3001" in env_file.read_text(encoding="utf-8")
    assert (env_file.stat().st_mode & 0o777) == 0o600
    assert compose_env(docker)["GRAFANA_PORT"] == "3001"
    assert len(busy["asked"]) == 1 and "3000" in busy["asked"][0]


def test_prometheus_port_can_also_be_replaced(docker, busy, tmp_path):
    busy["busy"] = {9090}
    env_file = tmp_path / ".env"
    assert env_up(tmp_path, env_file) == 0
    assert "PROMETHEUS_PORT=9091" in env_file.read_text(encoding="utf-8")


def test_declining_keeps_the_error_and_writes_nothing(docker, busy, capsys, tmp_path):
    busy["answer"] = False
    env_file = tmp_path / ".env"
    assert env_up(tmp_path, env_file) == 1
    assert not env_file.exists()
    err = capsys.readouterr().err
    assert "export GRAFANA_PORT=3001" in err and ".env" in err
    assert docker.compose_calls == []


def test_no_prompt_without_a_terminal(docker, busy, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_interactive", lambda: False)
    assert env_up(tmp_path, tmp_path / ".env") == 1
    assert busy["asked"] == []


def test_no_prompt_when_no_env_file_is_configured(docker, busy, tmp_path):
    assert cli.main(["--output-dir", str(tmp_path / "gen"), "up"]) == 1
    assert busy["asked"] == []


def test_no_prompt_when_the_stack_is_already_running(docker, busy, tmp_path):
    busy["busy"] = set()
    env_file = tmp_path / ".env"
    assert env_up(tmp_path, env_file) == 0
    docker.running = True
    busy["busy"] = {3000, 9090}        # la stack occupe ses propres ports
    assert env_up(tmp_path, env_file) == 0
    assert busy["asked"] == []


def test_remembered_port_is_reused_without_asking(docker, busy, monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    assert env_up(tmp_path, env_file) == 0          # enregistre GRAFANA_PORT=3001
    assert len(busy["asked"]) == 1
    monkeypatch.delenv("GRAFANA_PORT")              # nouveau terminal : variable absente
    busy["asked"].clear()
    assert env_up(tmp_path, env_file) == 0
    assert busy["asked"] == []
    assert compose_env(docker, index=-1)["GRAFANA_PORT"] == "3001"


def test_unwritable_env_file_is_reported(docker, busy, capsys, tmp_path):
    assert env_up(tmp_path, tmp_path / "absent-dir" / ".env") == 1
    assert "Impossible d'écrire" in capsys.readouterr().err


def test_ask_yes_no_answers(monkeypatch):
    import builtins

    def answer(text):
        monkeypatch.setattr(builtins, "input", lambda prompt="": text)

    answer("")
    assert cli._ask_yes_no("?") is True
    assert cli._ask_yes_no("?", default=False) is False
    answer("oui")
    assert cli._ask_yes_no("?") is True
    answer("n")
    assert cli._ask_yes_no("?") is False
    answer("non")
    assert cli._ask_yes_no("?") is False

    def end_of_input(prompt=""):
        raise EOFError

    monkeypatch.setattr(builtins, "input", end_of_input)
    assert cli._ask_yes_no("?") is False


def test_doctor_reports_a_restricted_env_file(docker, capsys, tmp_path):
    env_file = write_env_file(tmp_path, "AUTRE=1\n", mode=0o600)
    cli.main(["--env-file", str(env_file), "--output-dir", str(tmp_path / "gen"), "doctor"])
    assert f"Fichier {env_file} chargé" in capsys.readouterr().out


def test_doctor_warns_about_an_open_env_file(docker, capsys, tmp_path):
    env_file = write_env_file(tmp_path, "AUTRE=1\n", mode=0o644)
    cli.main(["--env-file", str(env_file), "--output-dir", str(tmp_path / "gen"), "doctor"])
    out = capsys.readouterr().out
    assert "[WARN] Fichier" in out and "chmod 600" in out


def test_doctor_says_nothing_without_an_env_file(docker, capsys, tmp_path):
    cli.main(["--output-dir", str(tmp_path / "gen"), "doctor"])
    assert "chargé (droits restreints)" not in capsys.readouterr().out

def test_doctor_missing_image_warns(doc, capsys, tmp_path):
    doc.images = set()
    assert doctor_cli(tmp_path) == 0
    out = capsys.readouterr().out
    assert f"[WARN] Image Prometheus absente : {PROMETHEUS_DEFAULT_IMAGE}" in out
    assert "téléchargée" in out


def test_doctor_suggests_local_latest_image(doc, capsys, tmp_path):
    doc.images = {"prom/prometheus:latest", GRAFANA_DEFAULT_IMAGE}
    assert doctor_cli(tmp_path) == 0
    assert "export PROMETHEUS_IMAGE=prom/prometheus:latest" in capsys.readouterr().out


def test_doctor_respects_image_override(doc, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("PROMETHEUS_IMAGE", "custom/prom:1")
    doc.images = {"custom/prom:1", GRAFANA_DEFAULT_IMAGE}
    assert doctor_cli(tmp_path) == 0
    out = capsys.readouterr().out
    assert "Image Prometheus disponible : custom/prom:1" in out
    assert "[WARN]" not in out
