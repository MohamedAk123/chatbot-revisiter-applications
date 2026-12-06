"""Transcription de questions courtes par Groq Whisper, sans conserver l'enregistrement."""

import os
import sys
import wave
from array import array
from io import BytesIO

MAX_AUDIO_BYTES = 4 * 1024 * 1024
MAX_AUDIO_SECONDS = 60
MAX_QUESTION_CHARS = 1_500
LANGUES = {'fr', 'en', 'ar', None}
MODELE_WHISPER = 'whisper-large-v3-turbo'


class ErreurVocale(ValueError):
    """Erreur présentable sans détails techniques ni contenu de l'audio."""


def transcription_disponible():
    return bool(os.getenv('GROQ_API_KEY', '').strip())


def verifier_audio(donnees):
    """Vérifier le WAV PCM avant chargement du modèle et décodage audio."""
    if not isinstance(donnees, bytes) or not donnees:
        raise ErreurVocale('Enregistrez une question avec le microphone.')
    if len(donnees) > MAX_AUDIO_BYTES:
        raise ErreurVocale('Enregistrement trop volumineux : maximum 4 Mo et 60 secondes.')
    try:
        with wave.open(BytesIO(donnees), 'rb') as audio:
            frequence = audio.getframerate()
            canaux, largeur, trames = audio.getnchannels(), audio.getsampwidth(), audio.getnframes()
            if (audio.getcomptype() != 'NONE' or largeur != 2 or canaux not in (1, 2)
                    or not 8_000 <= frequence <= 48_000):
                raise ErreurVocale('Format audio non pris en charge. Réenregistrez avec le microphone du chat.')
            if trames <= 0:
                raise ErreurVocale('L’enregistrement est vide. Réessayez avec une courte question.')
            if trames > MAX_AUDIO_SECONDS * frequence:
                raise ErreurVocale('La question vocale dépasse 60 secondes. Enregistrez une question plus courte.')
            pcm = audio.readframes(trames)
            if len(pcm) != trames * canaux * largeur:
                raise ErreurVocale('L’enregistrement est incomplet. Réenregistrez votre question.')
    except (wave.Error, EOFError, OSError, OverflowError) as erreur:
        raise ErreurVocale('Audio illisible. Utilisez le microphone du chat pour enregistrer un nouveau message.') from erreur
    valeurs = array('h')
    valeurs.frombytes(pcm)
    if sys.byteorder != 'little':
        valeurs.byteswap()
    if not any(valeurs):
        raise ErreurVocale('Aucune parole audible. Vérifiez votre microphone et réessayez.')
    return trames / frequence


def transcrire_audio(donnees, langue='fr', client=None):
    verifier_audio(donnees)
    if langue not in LANGUES:
        raise ErreurVocale('Choisissez une langue proposée pour la transcription.')
    if client is None:
        if not transcription_disponible():
            raise ErreurVocale('La dictée vocale nécessite GROQ_API_KEY dans la configuration.')
        from groq import Groq
        client = Groq(api_key=os.environ['GROQ_API_KEY'].strip(), timeout=30, max_retries=1)
    try:
        texte = client.audio.transcriptions.create(
            file=('question.wav', donnees), model=MODELE_WHISPER, language=langue,
            response_format='text', temperature=0.0,
        )
    except Exception as erreur:  # noqa: BLE001 — Frontière du service ; jamais afficher ses détails.
        if getattr(erreur, 'status_code', None) == 429:
            raise ErreurVocale('La limite gratuite de transcription est atteinte. Réessayez plus tard ou écrivez la question.') from None
        raise ErreurVocale('La transcription a échoué. Réenregistrez une question courte ou utilisez le texte.') from None
    texte = str(getattr(texte, 'text', texte)).strip()
    if len(texte) > MAX_QUESTION_CHARS:
        raise ErreurVocale('La transcription dépasse 1 500 caractères. Enregistrez une question plus courte.')
    if not texte:
        raise ErreurVocale('Aucune parole reconnue. Parlez plus près du microphone ou choisissez la bonne langue.')
    return texte
