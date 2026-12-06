"""Configuration des fournisseurs d'IA et messages d'erreur, sans réseau."""

import pytest
from langchain_core.messages import AIMessageChunk
from langchain_core.runnables.fallbacks import RunnableWithFallbacks

from revisiter.fournisseurs_ia import (
    Settings,
    create_chat_model,
    create_embeddings,
    load_settings,
    texte_fragment,
)
from revisiter.generation_reponse import ErreurReponse, message_erreur


def test_une_cle_est_obligatoire_et_jamais_affichee(monkeypatch):
    with pytest.raises(ValueError, match="GROQ_API_KEY ou GOOGLE_API_KEY"):
        load_settings()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_secret_de_test")
    settings = load_settings()
    assert settings.fournisseurs == ["Groq"]
    assert "gsk_secret" not in repr(settings)


def test_groq_puis_gemini_en_secours():
    seul = create_chat_model(Settings(groq_api_key="gsk_test"))
    assert type(seul).__name__ == "ChatGroq"
    deux = create_chat_model(Settings(groq_api_key="gsk_test", google_api_key="AIza_test"))
    assert isinstance(deux, RunnableWithFallbacks)
    assert [type(m).__name__ for m in (deux.runnable, *deux.fallbacks)] == ["ChatGroq", "ChatGoogleGenerativeAI"]


def test_texte_des_deux_fournisseurs_unifie():
    assert texte_fragment(AIMessageChunk(content="chaîne Groq")) == "chaîne Groq"
    assert texte_fragment(AIMessageChunk(content=[{"type": "text", "text": "bloc Gemini"}])) == "bloc Gemini"


def erreur_http(statut, texte="détail interne gsk_secret"):
    erreur = Exception(texte)
    erreur.status_code = statut
    return erreur


@pytest.mark.parametrize(("erreur", "attendu"), [
    (erreur_http(429), "limite gratuite"),
    (Exception("429 RESOURCE_EXHAUSTED"), "limite gratuite"),
    (erreur_http(401), "clé API"),
    (erreur_http(404), "introuvable"),
    (TimeoutError(), "pas répondu à temps"),
    (ConnectionError(), "inaccessible"),
    (ErreurReponse("Message rédigé pour l’utilisateur."), "Message rédigé"),
    (RuntimeError("trace interne gsk_secret"), "n’a pas pu être préparée"),
])
def test_messages_d_erreur_sans_details_techniques(erreur, attendu):
    message = message_erreur(erreur)
    assert attendu in message and "gsk_" not in message


def test_embeddings_gemini_seulement_avec_une_cle_google():
    assert create_embeddings(Settings(groq_api_key="gsk_test")) is None
    embeddings = create_embeddings(Settings(google_api_key="AIza_test"))
    assert embeddings.model.endswith("gemini-embedding-001") and embeddings.output_dimensionality == 768
