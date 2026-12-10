import os

import pytest


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch):
    """Chaque test repart de l'environnement d'origine et ne lit jamais le vrai .env."""
    saved = dict(os.environ)
    monkeypatch.setenv("MJB_ENV_FILE", "")
    yield
    os.environ.clear()
    os.environ.update(saved)
