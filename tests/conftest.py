"""Isoler les tests des données et des clés configurées sur le poste du développeur."""

import pytest


@pytest.fixture(autouse=True)
def donnees_de_test_isolees(monkeypatch, tmp_path):
    for variable in ('DATABASE_URL', 'POSTGRES_URL', 'VERCEL', 'GROQ_API_KEY', 'GOOGLE_API_KEY'):
        monkeypatch.delenv(variable, raising=False)
    # Empêche load_dotenv de relire les vraies clés du fichier .env pendant les tests.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('REVISITER_DATA_DIR', str(tmp_path / 'donnees_test'))
