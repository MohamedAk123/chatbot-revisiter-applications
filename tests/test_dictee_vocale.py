"""Validation des enregistrements et transcription Groq, sans réseau ni microphone."""

import wave
from io import BytesIO
from types import SimpleNamespace

import pytest

from revisiter import dictee_vocale


def wav_test(secondes=0.15, frequence=16_000, canaux=1, largeur=2, valeur=500):
    sortie = BytesIO()
    with wave.open(sortie, 'wb') as audio:
        audio.setnchannels(canaux)
        audio.setsampwidth(largeur)
        audio.setframerate(frequence)
        audio.writeframes(int(valeur).to_bytes(largeur, 'little', signed=True) * int(secondes * frequence) * canaux)
    return sortie.getvalue()


class ClientGroq:
    """Imite groq.Groq().audio.transcriptions.create."""

    def __init__(self, texte='  Explique total_panier.  ', erreur=None):
        self.appels = []

        def create(**options):
            self.appels.append(options)
            if erreur:
                raise erreur
            return texte

        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=create))


@pytest.mark.parametrize('audio', [b'', b'code malveillant', b'RIFF\x01\x02',
    wav_test(valeur=0), wav_test(secondes=0), wav_test(largeur=1, valeur=10),
    wav_test(frequence=4_000), wav_test(canaux=3), wav_test()[:-10]])
def test_audio_invalide_refuse_avant_envoi_au_service(audio):
    client = ClientGroq()
    with pytest.raises(dictee_vocale.ErreurVocale):
        dictee_vocale.transcrire_audio(audio, client=client)
    assert client.appels == []


def test_limites_taille_et_duree():
    with pytest.raises(dictee_vocale.ErreurVocale, match='4 Mo'):
        dictee_vocale.verifier_audio(b'x' * (dictee_vocale.MAX_AUDIO_BYTES + 1))
    with pytest.raises(dictee_vocale.ErreurVocale, match='60 secondes'):
        dictee_vocale.verifier_audio(wav_test(secondes=61, frequence=8_000))


def test_transcription_envoie_le_wav_et_nettoie_le_texte():
    client = ClientGroq()
    audio = wav_test()
    assert dictee_vocale.transcrire_audio(audio, 'fr', client=client) == 'Explique total_panier.'
    appel = client.appels[0]
    assert appel['file'] == ('question.wav', audio)
    assert appel['model'] == dictee_vocale.MODELE_WHISPER and appel['language'] == 'fr'


def test_langue_non_autorisee_et_cle_absente():
    with pytest.raises(dictee_vocale.ErreurVocale, match='langue'):
        dictee_vocale.transcrire_audio(wav_test(), 'de', client=ClientGroq())
    assert not dictee_vocale.transcription_disponible()
    with pytest.raises(dictee_vocale.ErreurVocale, match='GROQ_API_KEY'):
        dictee_vocale.transcrire_audio(wav_test())


@pytest.mark.parametrize(('texte', 'message'), [('   ', 'Aucune parole'), ('x' * 1_501, '1 500')])
def test_aucune_parole_et_texte_trop_long(texte, message):
    with pytest.raises(dictee_vocale.ErreurVocale, match=message):
        dictee_vocale.transcrire_audio(wav_test(), client=ClientGroq(texte))


def test_erreur_du_service_presentee_sans_details():
    limite = Exception('détail interne gsk_secret')
    limite.status_code = 429
    with pytest.raises(dictee_vocale.ErreurVocale, match='limite gratuite') as erreur:
        dictee_vocale.transcrire_audio(wav_test(), client=ClientGroq(erreur=limite))
    assert 'gsk_' not in str(erreur.value)
    with pytest.raises(dictee_vocale.ErreurVocale, match='a échoué'):
        dictee_vocale.transcrire_audio(wav_test(), client=ClientGroq(erreur=ConnectionError('réseau')))
