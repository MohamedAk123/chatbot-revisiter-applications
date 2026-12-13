"""Configuration et connexion aux modèles hébergés (Groq, puis Gemini en secours)."""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

GROQ_MODELE = "openai/gpt-oss-120b"
GEMINI_MODELE = "gemini-3.5-flash-lite"
EMBEDDING_MODELE = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768
DELAI_SECONDES = 60


@dataclass(frozen=True)
class Settings:
    groq_api_key: str = field(default="", repr=False)
    google_api_key: str = field(default="", repr=False)
    groq_model: str = GROQ_MODELE
    gemini_model: str = GEMINI_MODELE

    def __post_init__(self):
        if not self.groq_api_key and not self.google_api_key:
            raise ValueError("Renseignez GROQ_API_KEY ou GOOGLE_API_KEY dans le fichier .env.")

    @property
    def fournisseurs(self) -> list[str]:
        return [nom for nom, cle in (("Groq", self.groq_api_key), ("Gemini", self.google_api_key)) if cle]


def load_settings() -> Settings:
    load_dotenv(".env", override=False)
    return Settings(
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        google_api_key=os.getenv("GOOGLE_API_KEY", "").strip(),
        groq_model=os.getenv("GROQ_MODEL", GROQ_MODELE).strip() or GROQ_MODELE,
        gemini_model=os.getenv("GEMINI_MODEL", GEMINI_MODELE).strip() or GEMINI_MODELE,
    )


def create_chat_model(settings: Settings):
    """Groq d'abord (rapide), Gemini si Groq échoue ou atteint sa limite gratuite."""
    modeles = []
    if settings.groq_api_key:
        from langchain_groq import ChatGroq

        modeles.append(ChatGroq(model=settings.groq_model, api_key=settings.groq_api_key, temperature=0.6,
                                max_retries=1, timeout=DELAI_SECONDES))
    if settings.google_api_key:
        from langchain_google_genai import ChatGoogleGenerativeAI

        modeles.append(ChatGoogleGenerativeAI(model=settings.gemini_model, api_key=settings.google_api_key,
                                              max_retries=1, timeout=DELAI_SECONDES))
    return modeles[0].with_fallbacks(modeles[1:]) if len(modeles) > 1 else modeles[0]


def create_embeddings(settings: Settings):
    """Vecteurs Gemini pour la recherche sémantique ; None sans clé Google (recherche lexicale seule)."""
    if not settings.google_api_key:
        return None
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    # shortcut: la bibliothèque n'applique pas de délai aux embeddings ; le plafond global de la requête s'applique.
    return GoogleGenerativeAIEmbeddings(model=EMBEDDING_MODELE, google_api_key=settings.google_api_key,
                                        output_dimensionality=EMBEDDING_DIMENSIONS)


def texte_fragment(fragment) -> str:
    """Gemini renvoie des blocs ; Groq une chaîne. `.text` unifie les deux."""
    texte = getattr(fragment, "text", fragment.content)
    if not isinstance(texte, str):
        raise TypeError("Le fournisseur a renvoyé un contenu textuel non pris en charge.")
    return texte
