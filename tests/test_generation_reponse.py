"""Réponses vérifiées : citations, contrôles de preuves, suivi de conversation et interruption."""

import pytest
from langchain_core.messages import AIMessageChunk

from revisiter import generation_reponse
from revisiter.generation_reponse import (
    ErreurReponse,
    MoteurQuestions,
    controler_citations,
    examiner_reponse,
    resoudre_suivi,
)

DOCS = {'panier.py': 'def total_panier(prix):\n    return sum(prix)\n'}


def test_calcul_faux_contredit_et_calcul_juste_confirme_sans_execution():
    for nombre, attendu in [(7, False), (10, True)]:
        texte = f'`total_panier([10, -3])` donne **{nombre}** [panier.py:L1-L2].'
        examen = examiner_reponse(texte, ['panier.py:L1-L2'], DOCS)
        assert examen['contradiction'] is attendu
        assert any(c['kind'] == 'calcul contrôlé' for c in examen['checks'])


def test_appel_syntaxique_et_absence_pas_confondue_avec_faussete():
    docs = {'a.py': 'def total(x):\n    return x\ndef service(x):\n    return total(x)\n'}
    examen = examiner_reponse('`service` appelle `total`. `service` appelle `inconnue`.', [], docs)
    assert [c['status'] for c in examen['checks']] == ['confirmé syntaxiquement', 'non confirmé']
    assert not examen['contradiction']


def test_une_citation_valide_ne_valide_pas_une_affirmation_metier():
    examen = examiner_reponse('Cette fonction est sécurisée [panier.py:L1-L2]. Elle pourrait servir à facturer.',
                              ['panier.py:L1-L2'], DOCS)
    assert examen['scope'] == 'Réponse générée à relire'
    assert examen['checks'][0]['kind'] == 'plage de citation' and examen['hypotheses']
    assert not examen['contradiction']


def test_suivi_reprend_le_symbole_et_les_contraintes_de_l_utilisateur():
    histoire = [{'role': 'user', 'content': 'Explique total_panier dans panier.py sans modifier son API.'}]
    suivi = resoudre_suivi('Et les tests ?', histoire, DOCS)
    assert suivi['subject'] == 'panier.py · total_panier' and not suivi['clarification']
    assert 'sans modifier son API' in suivi['question']


def test_suivi_ambigu_demande_une_precision_et_n_invente_pas_un_fichier():
    docs = {**DOCS, 'autre.py': 'def total_panier(x):\n    return x\n'}
    histoire = [{'role': 'user', 'content': 'Explique total_panier.'}]
    assert resoudre_suivi('Corrige cette fonction.', histoire, docs)['clarification']
    assert resoudre_suivi('Corrige cette fonction.', histoire, {})['clarification']
    assert resoudre_suivi('Quel est le rôle des fichiers ?', histoire, docs)['question'] == 'Quel est le rôle des fichiers ?'


def test_graphe_refuse_un_calcul_genere_faux_meme_avec_une_citation_valide():
    from langchain_core.messages import AIMessage

    from revisiter.generation_reponse import ErreurReponse, MoteurQuestions
    from revisiter.import_fichiers import preparer_extraits

    class Modele:
        def stream(self, messages):
            yield AIMessage(content='`total_panier([10, -3])` donne **10** [panier.py:L1-L2].')

    graphe = MoteurQuestions(preparer_extraits('panier.py', DOCS['panier.py']), Modele(), documents=DOCS)
    with pytest.raises(ErreurReponse, match='contredit'):
        graphe.invoke({'question': 'Quel résultat ?'})


@pytest.mark.parametrize("citation", ["[x.py:L4]", "[x.py:L1-L4]", "[autre.py:L1]", "[x.py:L3-L2]"])
def test_citations_inventees_ou_hors_plage_rejetees(citation):
    with pytest.raises(ErreurReponse):
        controler_citations("Constat " + citation, ["x.py:L1-L3"])


def test_citation_precise_simple_et_plages_adjacentes():
    assert controler_citations("Voir [x.py:L2] et [x.py:L1-L3]", ["x.py:L1-L2", "x.py:L3-L3"]) == "checked"
    assert controler_citations("Sans citation", ["x.py:L1-L3"]) == "missing"


@pytest.mark.parametrize("raison", ["length", "deadline"])
def test_interruption_ferme_le_flux_et_ne_valide_pas_la_reponse(monkeypatch, raison):
    horloge = [0.0]
    monkeypatch.setattr(generation_reponse, "perf_counter", lambda: horloge[0])
    ferme = []
    class Modele:
        def stream(self, messages):
            try:
                yield AIMessageChunk(content="Début ")
                if raison == "deadline":
                    horloge[0] = 121
                yield AIMessageChunk(content="suite", response_metadata={"finish_reason": "length" if raison == "length" else "stop"})
            finally:
                ferme.append(True)
    graphe = MoteurQuestions([], Modele())
    resultat = {}
    flux = graphe.flux({"question": "Bonjour"}, resultat)
    assert next(flux) == "Début "
    with pytest.raises(ErreurReponse):
        list(flux)
    assert ferme and "answer" not in resultat


def test_prompt_demande_phrase_complete_donnees_en_langage_naturel_et_citation_jamais_seule():
    prompt = generation_reponse.QUESTION_SYSTEM_PROMPT
    assert "phrase complète" in prompt and "langage naturel" in prompt
    assert "jamais seule sur une ligne" in prompt and "crochets" in prompt


def _prompt(nom, question="Que fait panier ?", historique=()):
    state = {"project_name": nom, "question": question, "history": list(historique)}
    return generation_reponse._messages_pour_reponse(state)[-1].content


def test_nom_du_projet_envoye_seulement_s_il_est_choisi_par_l_utilisateur():
    assert "Nom du projet : Boutique" in _prompt("Boutique")
    assert "Nom du projet : non renseigné" in _prompt("Nouvelle conversation")
    premiere = "C’est quoi ce projet ?"
    historique = [{"role": "user", "content": premiere}, {"role": "assistant", "content": "Un panier."}]
    assert "Nom du projet : non renseigné" in _prompt(premiere, "Et les tests ?", historique)


def test_nom_fichier_reconnait_cellules_et_pages():
    nom = generation_reponse._nom_fichier
    assert nom("a.ipynb#cellule2") == "a.ipynb" and nom("doc.pdf#page3") == "doc.pdf"
    assert nom("a.py") == "a.py" and nom("a#pagex") == "a#pagex"
