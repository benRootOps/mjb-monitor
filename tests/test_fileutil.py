import os
import stat

from core import fileutil


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_writes_new_file_and_creates_parents(tmp_path):
    path = tmp_path / "a" / "b" / "f.yml"
    assert fileutil.write_if_changed(path, "x\n") is True
    assert path.read_text(encoding="utf-8") == "x\n"


def test_unchanged_content_is_not_rewritten(tmp_path):
    path = tmp_path / "f.yml"
    fileutil.write_if_changed(path, "x\n")
    first = path.stat().st_mtime_ns
    assert fileutil.write_if_changed(path, "x\n") is False
    assert path.stat().st_mtime_ns == first


def test_changed_content_is_rewritten(tmp_path):
    path = tmp_path / "f.yml"
    fileutil.write_if_changed(path, "x\n")
    assert fileutil.write_if_changed(path, "y\n") is True
    assert path.read_text(encoding="utf-8") == "y\n"


def test_modes_do_not_depend_on_umask(tmp_path):
    old = os.umask(0o077)
    try:
        path = tmp_path / "x" / "y" / "f.yml"
        fileutil.write_if_changed(path, "c")
    finally:
        os.umask(old)
    assert mode(path) == 0o644
    assert mode(tmp_path / "x") == 0o755
    assert mode(tmp_path / "x" / "y") == 0o755


def test_restrictive_file_is_fixed_even_when_content_is_unchanged(tmp_path):
    path = tmp_path / "f.yml"
    path.write_text("c", encoding="utf-8")
    os.chmod(path, 0o600)
    assert fileutil.write_if_changed(path, "c") is False
    assert mode(path) == 0o644


def test_existing_directories_are_left_alone(tmp_path):
    existing = tmp_path / "keep"
    existing.mkdir()
    os.chmod(existing, 0o700)
    fileutil.ensure_dir(existing / "new")
    assert mode(existing) == 0o700
    assert mode(existing / "new") == 0o755


def test_rewrite_keeps_the_same_inode(tmp_path):
    # Indispensable : prometheus.yml est monté comme fichier unique dans un conteneur.
    path = tmp_path / "f.yml"
    fileutil.write_if_changed(path, "a")
    inode = path.stat().st_ino
    fileutil.write_if_changed(path, "b")
    assert path.stat().st_ino == inode


def test_no_temporary_file_is_left_behind(tmp_path):
    fileutil.write_if_changed(tmp_path / "f.yml", "a")
    fileutil.write_if_changed(tmp_path / "f.yml", "b")
    assert [p.name for p in tmp_path.iterdir()] == ["f.yml"]
