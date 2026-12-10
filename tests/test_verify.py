import os
import shutil
import subprocess

import pytest

from cli import main as cli
from core import verify as vf
from core.compose_generator import generate_all
from core.config_loader import Config, Project, Target, load_config
from core.verify import FAIL, OK, WARN


def cfg(host=True, alerts=True):
    project = Project("alpha", [Target("api", "api", 8000)], network="net-a")
    return Config(projects=[project], host_metrics=host, telegram_alerts=alerts)


@pytest.fixture
def gen(tmp_path):
    root = tmp_path / "gen"
    generate_all(cfg(), root)
    return root


def find(findings, path, level=None):
    return [f for f in findings if f.path == path and (level is None or f.level == level)]


def test_untouched_files_are_all_ok(gen):
    findings = vf.verify(cfg(), gen)
    assert [f for f in findings if f.level != OK] == []
    assert {f.path for f in findings} == set(vf.expected_files(cfg()))
    assert vf.has_failures(findings) is False


def test_notifier_script_expected_only_when_enabled():
    assert "notifier/notifier.py" in vf.expected_files(cfg(alerts=True))
    assert "notifier/notifier.py" not in vf.expected_files(cfg(alerts=False))


def test_modified_file_is_reported_with_the_change(gen):
    path = gen / "prometheus.yml"
    path.write_text(path.read_text(encoding="utf-8") + "# ligne ajoutée\n", encoding="utf-8")
    found = find(vf.verify(cfg(), gen), "prometheus.yml", FAIL)
    assert found and "modifié" in found[0].message
    assert "ligne ajoutée" in found[0].detail


def test_modified_notifier_script_is_reported(gen):
    path = gen / "notifier" / "notifier.py"
    path.write_text(path.read_text(encoding="utf-8") + "import os\n", encoding="utf-8")
    assert find(vf.verify(cfg(), gen), "notifier/notifier.py", FAIL)


def test_missing_file_is_reported(gen):
    (gen / "docker-compose.yml").unlink()
    found = find(vf.verify(cfg(), gen), "docker-compose.yml", FAIL)
    assert found and "absent" in found[0].message


def test_missing_output_directory(tmp_path):
    findings = vf.verify(cfg(), tmp_path / "nope")
    assert vf.has_failures(findings) and "introuvable" in findings[0].message


def test_symlink_in_place_of_a_file_is_rejected(gen, tmp_path):
    target = tmp_path / "ailleurs.yml"
    target.write_text("x", encoding="utf-8")
    path = gen / "prometheus.yml"
    path.unlink()
    path.symlink_to(target)
    found = find(vf.verify(cfg(), gen), "prometheus.yml", FAIL)
    assert found and "lien symbolique" in found[0].message


def test_symlinked_directory_is_rejected(gen, tmp_path):
    other = tmp_path / "autre"
    shutil.move(str(gen / "notifier"), str(other))
    (gen / "notifier").symlink_to(other)
    found = find(vf.verify(cfg(), gen), "notifier/", FAIL)
    assert found and "lien symbolique" in found[0].message


def test_group_writable_file_fails(gen):
    (gen / "prometheus.yml").chmod(0o666)
    found = find(vf.verify(cfg(), gen), "prometheus.yml", FAIL)
    assert found and "modifiable" in found[0].message


def test_restrictive_mode_only_warns(gen):
    (gen / "prometheus.yml").chmod(0o600)
    findings = vf.verify(cfg(), gen)
    assert find(findings, "prometheus.yml", WARN)
    assert not find(findings, "prometheus.yml", FAIL)


def test_group_writable_subdirectory_fails(gen):
    (gen / "grafana").chmod(0o775)
    assert find(vf.verify(cfg(), gen), "grafana/", FAIL)


def test_extra_file_in_grafana_provisioning_fails(gen):
    (gen / "grafana" / "provisioning" / "dashboards" / "evil.json").write_text("{}")
    found = find(vf.verify(cfg(), gen),
                 "grafana/provisioning/dashboards/evil.json", FAIL)
    assert found and "Grafana" in found[0].message


def test_extra_file_elsewhere_only_warns(gen):
    (gen / "notes.txt").write_text("x")
    findings = vf.verify(cfg(), gen)
    assert find(findings, "notes.txt", WARN) and not find(findings, "notes.txt", FAIL)


def test_leftover_notifier_directory_warns(gen):
    findings = vf.verify(cfg(alerts=False), gen)
    assert find(findings, "notifier/", WARN)


def test_terminal_escape_sequences_are_neutralised(gen):
    (gen / "prometheus.yml").write_text("\x1b[31mrouge\n", encoding="utf-8")
    found = find(vf.verify(cfg(), gen), "prometheus.yml", FAIL)
    assert found and "\x1b" not in found[0].detail


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="nécessite un utilisateur non root sous Linux")
def test_file_owned_by_someone_else_fails(gen, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(gen).st_uid + 1)
    assert any(f.level == FAIL and "autre utilisateur" in f.message
               for f in vf.verify(cfg(), gen))


def test_config_file_permissions(gen, tmp_path):
    conf = tmp_path / "c.yaml"
    conf.write_text("x", encoding="utf-8")
    conf.chmod(0o666)
    assert any(f.level == FAIL and f.path.startswith("configuration")
               for f in vf.verify(cfg(), gen, conf))
    conf.chmod(0o664)
    assert not any(f.level != OK and f.path.startswith("configuration")
                   for f in vf.verify(cfg(), gen, conf))


def test_verify_never_writes(gen):
    path = gen / "prometheus.yml"
    path.write_text("modifié\n", encoding="utf-8")
    before = {p: p.stat().st_mtime_ns for p in gen.rglob("*") if p.is_file()}
    vf.verify(cfg(), gen)
    after = {p: p.stat().st_mtime_ns for p in gen.rglob("*") if p.is_file()}
    assert before == after and path.read_text(encoding="utf-8") == "modifié\n"


# --- CLI ---

def write_config(tmp_path):
    conf = tmp_path / "c.yaml"
    conf.write_text(
        "projects:\n  - name: alpha\n    network: net-a\n    targets:\n"
        "      - {name: api, host: api, port: 8000}\n", encoding="utf-8")
    conf.chmod(0o644)
    return conf


def run_verify(conf, out):
    return cli.main(["--config", str(conf), "--env-file", "", "--output-dir", str(out), "verify"])


def test_cli_verify_passes_then_detects_tampering(tmp_path, capsys):
    conf = write_config(tmp_path)
    out = tmp_path / "gen"
    generate_all(load_config(conf), out)
    assert run_verify(conf, out) == 0
    capsys.readouterr()
    (out / "prometheus.yml").write_text("autre\n", encoding="utf-8")
    assert run_verify(conf, out) == 1
    assert "modifié" in capsys.readouterr().out


def test_cli_verify_runs_no_command(tmp_path, monkeypatch):
    conf = write_config(tmp_path)
    out = tmp_path / "gen"
    generate_all(load_config(conf), out)

    def forbidden(*args, **kwargs):
        raise AssertionError("verify ne doit appeler aucune commande")

    monkeypatch.setattr(subprocess, "run", forbidden)
    assert run_verify(conf, out) == 0
def test_gitkeep_is_tolerated(gen):
    (gen / ".gitkeep").write_text("")
    assert not find(vf.verify(cfg(), gen), ".gitkeep")