from cli import main as cli
from core.compose_generator import generate_all
from core.config_loader import load_config


def write_config(tmp_path):
    conf = tmp_path / "c.yaml"
    conf.write_text(
        "projects:\n  - name: alpha\n    network: net-a\n    targets:\n"
        "      - {name: api, host: api, port: 8000}\n", encoding="utf-8")
    conf.chmod(0o644)
    return conf


def run_doctor(conf, out, monkeypatch):
    monkeypatch.setattr(cli, "docker_available", lambda: False)
    return cli.main(["--config", str(conf), "--env-file", "",
                     "--output-dir", str(out), "doctor"])


def generated(tmp_path):
    conf = write_config(tmp_path)
    out = tmp_path / "gen"
    generate_all(load_config(conf), out)
    return conf, out


def test_not_generated_yet_is_not_an_error(tmp_path, monkeypatch, capsys):
    run_doctor(write_config(tmp_path), tmp_path / "gen", monkeypatch)
    out = capsys.readouterr().out
    assert "n'existe pas encore" in out and "Intégrité" not in out


def test_intact_files_give_one_ok_line(tmp_path, monkeypatch, capsys):
    conf, gen = generated(tmp_path)
    run_doctor(conf, gen, monkeypatch)
    out = capsys.readouterr().out
    assert "conforme(s) à la configuration" in out and "Intégrité" not in out


def test_tampered_file_is_a_failure_with_the_change(tmp_path, monkeypatch, capsys):
    conf, gen = generated(tmp_path)
    path = gen / "prometheus.yml"
    path.write_text(path.read_text(encoding="utf-8") + "# test\n", encoding="utf-8")
    assert run_doctor(conf, gen, monkeypatch) == 1
    out = capsys.readouterr().out
    assert "[FAIL] Intégrité prometheus.yml" in out and "+# test" in out


def test_doctor_never_rewrites_the_files(tmp_path, monkeypatch):
    conf, gen = generated(tmp_path)
    path = gen / "prometheus.yml"
    path.write_text("modifié\n", encoding="utf-8")
    run_doctor(conf, gen, monkeypatch)
    assert path.read_text(encoding="utf-8") == "modifié\n"


def test_invalid_config_skips_the_verification(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("projects: []\n", encoding="utf-8")
    run_doctor(bad, tmp_path / "gen", monkeypatch)
    out = capsys.readouterr().out
    assert "Intégrité" not in out and "Fichiers générés" not in out