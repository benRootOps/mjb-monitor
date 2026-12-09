import importlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_entry_point_target_is_importable_and_callable():
    match = re.search(r'^mjb-monitor\s*=\s*"([\w.]+):(\w+)"', PYPROJECT, re.MULTILINE)
    assert match, "[project.scripts] doit déclarer la commande mjb-monitor"
    module = importlib.import_module(match.group(1))
    assert callable(getattr(module, match.group(2)))


def test_declared_packages_are_real_packages():
    match = re.search(r"^packages\s*=\s*\[(.*?)\]", PYPROJECT, re.MULTILINE)
    assert match
    names = re.findall(r'"([\w.]+)"', match.group(1))
    assert set(names) == {"cli", "core"}
    for name in names:
        assert (ROOT / name / "__init__.py").is_file()


def test_runtime_dependency_matches_requirements_file():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").split()
    match = re.search(r"^dependencies\s*=\s*\[(.*?)\]", PYPROJECT, re.MULTILINE)
    assert match
    declared = re.findall(r'"([^"]+)"', match.group(1))
    assert declared == requirements


def test_minimum_python_matches_the_syntax_in_use():
    # core/config_loader.py utilise 'str | None' à l'exécution : Python 3.10 minimum.
    assert 'requires-python = ">=3.10"' in PYPROJECT


def test_launcher_script_is_executable_and_points_to_the_cli():
    launcher = ROOT / "bin" / "mjb-monitor"
    assert launcher.is_file()
    assert launcher.stat().st_mode & 0o111
    assert "-m cli.main" in launcher.read_text(encoding="utf-8")
