import pytest

from core.fileutil import write_if_changed


def test_write_refuses_to_follow_a_symlink(tmp_path):
    target = tmp_path / "victime.txt"
    target.write_text("important", encoding="utf-8")
    target.chmod(0o600)
    link = tmp_path / "prometheus.yml"
    link.symlink_to(target)
    with pytest.raises(OSError):
        write_if_changed(link, "contenu")
    assert target.read_text(encoding="utf-8") == "important"
    assert (target.stat().st_mode & 0o777) == 0o600


def test_write_still_works_on_a_regular_file(tmp_path):
    path = tmp_path / "f.yml"
    assert write_if_changed(path, "a") is True
    assert write_if_changed(path, "a") is False