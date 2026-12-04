import os
import stat

import pytest

from core import envfile


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


# --- lecture ---------------------------------------------------------------

def test_parse_values_comments_and_export():
    values, ignored = envfile.parse_env("# commentaire\n\nA=1\nexport B=deux\nC = trois \n")
    assert values == {"A": "1", "B": "deux", "C": "trois"}
    assert ignored == []


def test_parse_quotes_and_inline_comments():
    text = 'A="x y"\nB=\'z\'\nC=valeur # commentaire\nD="a # b"\n'
    values, _ = envfile.parse_env(text)
    assert values == {"A": "x y", "B": "z", "C": "valeur", "D": "a # b"}


def test_parse_empty_value():
    assert envfile.parse_env("A=\n")[0] == {"A": ""}


def test_parse_reports_invalid_lines():
    values, ignored = envfile.parse_env("PAS UNE LIGNE\n1MAUVAIS=x\nBON=1\n")
    assert values == {"BON": "1"}
    assert ignored == [1, 2]


def test_parse_does_not_expand_variables():
    assert envfile.parse_env("A=$HOME\n")[0] == {"A": "$HOME"}


def test_parse_last_duplicate_wins():
    assert envfile.parse_env("A=1\nA=2\n")[0] == {"A": "2"}


def test_load_sets_only_missing_variables(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=fichier\nB=fichier\n", encoding="utf-8")
    environ = {"A": "shell"}
    result = envfile.load_env_file(path, environ)
    assert environ == {"A": "shell", "B": "fichier"}
    assert result.loaded == ("B",)
    assert result.kept == ("A",)


def test_load_treats_an_empty_environment_value_as_unset(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=fichier\n", encoding="utf-8")
    environ = {"A": ""}
    envfile.load_env_file(path, environ)
    assert environ["A"] == "fichier"


def test_load_missing_file(tmp_path):
    result = envfile.load_env_file(tmp_path / "absent", {})
    assert result.exists is False and result.loaded == ()


def test_load_non_utf8_file_reports_an_error(tmp_path):
    path = tmp_path / ".env"
    path.write_bytes(b"A=\xff\xfe\n")
    result = envfile.load_env_file(path, {})
    assert result.exists is True and result.error


def test_load_reports_ignored_lines_and_permissions(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\nn'importe quoi\n", encoding="utf-8")
    os.chmod(path, 0o644)
    result = envfile.load_env_file(path, {})
    assert result.ignored_lines == (2,)
    assert result.too_open is True
    os.chmod(path, 0o600)
    assert envfile.load_env_file(path, {}).too_open is False


def test_is_too_open(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\n", encoding="utf-8")
    for open_mode, expected in ((0o600, False), (0o400, False), (0o640, True), (0o604, True)):
        os.chmod(path, open_mode)
        assert envfile.is_too_open(path) is expected
    assert envfile.is_too_open(tmp_path / "absent") is False


# --- écriture --------------------------------------------------------------

def test_set_creates_the_file_in_600_even_with_a_permissive_umask(tmp_path):
    old = os.umask(0o000)
    try:
        path = tmp_path / ".env"
        envfile.set_env_value(path, "GRAFANA_PORT", 3001)
    finally:
        os.umask(old)
    assert path.read_text(encoding="utf-8") == "GRAFANA_PORT=3001\n"
    assert mode(path) == 0o600


def test_set_replaces_the_key_and_keeps_other_lines(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# mes réglages\n# GRAFANA_PORT=1\nGRAFANA_PORT=3000\nAUTRE=x\n",
                    encoding="utf-8")
    envfile.set_env_value(path, "GRAFANA_PORT", 3001)
    assert path.read_text(encoding="utf-8") == (
        "# mes réglages\n# GRAFANA_PORT=1\nGRAFANA_PORT=3001\nAUTRE=x\n")


def test_set_replaces_the_export_form(tmp_path):
    path = tmp_path / ".env"
    path.write_text("export GRAFANA_PORT=3000\n", encoding="utf-8")
    envfile.set_env_value(path, "GRAFANA_PORT", 3001)
    assert path.read_text(encoding="utf-8") == "GRAFANA_PORT=3001\n"


def test_set_appends_a_new_key(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1", encoding="utf-8")
    envfile.set_env_value(path, "B", "2")
    assert path.read_text(encoding="utf-8") == "A=1\nB=2\n"


def test_set_keeps_the_mode_of_an_existing_file(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\n", encoding="utf-8")
    os.chmod(path, 0o640)
    envfile.set_env_value(path, "B", "2")
    assert mode(path) == 0o640


def test_set_quotes_values_that_need_it_and_round_trips(tmp_path):
    path = tmp_path / ".env"
    envfile.set_env_value(path, "MOT_DE_PASSE", "a b #c")
    assert path.read_text(encoding="utf-8") == 'MOT_DE_PASSE="a b #c"\n'
    assert envfile.parse_env(path.read_text(encoding="utf-8"))[0] == {"MOT_DE_PASSE": "a b #c"}


def test_set_rejects_invalid_key_and_unwritable_value(tmp_path):
    path = tmp_path / ".env"
    with pytest.raises(ValueError):
        envfile.set_env_value(path, "1MAUVAIS", "x")
    with pytest.raises(ValueError):
        envfile.set_env_value(path, "K", "a\"b'c")
    assert not path.exists()
