"""Schémas explicatifs et schémas d'appels validés avant affichage."""

from copy import deepcopy

import pytest
from doubles import DEMO, RecordingModel

from revisiter.analyse_code import construire_relations
from revisiter.diagrammes import (
    ErreurSchema,
    choisir_format,
    code_mermaid,
    schema_appels,
    texte_schema,
    valider_schema,
)
from revisiter.export_markdown import generer_compte_rendu
from revisiter.generation_reponse import MoteurQuestions, controler_citations
from revisiter.import_fichiers import Chunk, preparer_extraits


def proposition():
    return {
        "titre": "Calcul du total",
        "explication": "Lorsqu’elle est appelée, la fonction additionne les prix et retourne le total.",
        "noeuds": [
            {"libelle": "Liste des prix", "genre": "entree", "sources": [1]},
            {"libelle": "Calculer sum(prix)", "genre": "traitement", "sources": [1]},
            {"libelle": "Retourner le total", "genre": "sortie", "sources": [1]},
        ],
        "liens": [
            {"de": 1, "vers": 2, "libelle": "", "sources": [1]},
            {"de": 2, "vers": 3, "libelle": "résultat", "sources": [1]},
        ],
    }


@pytest.mark.parametrize(("question", "choix", "attendu"), [
    ("Fais un schéma de cette fonction.", "Auto", "schema"),
    ("Génère un diagramme explicatif.", "Auto", "schema"),
    ("Explique avec un schéma.", "Auto", "schema"),
    ("Explique l’étape 2 du schéma.", "Auto", "texte"),
    ("Explique sans schéma.", "Auto", "texte"),
    ("Fais un schéma.", "Texte", "texte"),
    ("Explique la fonction.", "Schéma", "schema"),
])
def test_format_explicite_et_suivi_sans_regeneration(question, choix, attendu):
    assert choisir_format(question, choix) == attendu


def test_references_notebook_et_arcs_conservent_les_passages_fournis():
    brut = proposition()
    brut["liens"][0]["sources"] = [2, 1, 2]
    schema = valider_schema(brut, ["demo.py:L4-L6", "test.ipynb#cellule2:L1-L3"])
    assert schema["liens"][0]["references"] == ["test.ipynb#cellule2:L1-L3", "demo.py:L4-L6"]
    assert schema["references"] == ["demo.py:L4-L6", "test.ipynb#cellule2:L1-L3"]


@pytest.mark.parametrize("erreur", ["source_absente", "source_booleenne", "arc_absent", "clic", "trop_blocs"])
def test_refuse_sources_inventees_topologie_invalide_et_instructions_graphiques(erreur):
    brut = proposition()
    if erreur == "source_absente":
        brut["noeuds"][0]["sources"] = [2]
    elif erreur == "source_booleenne":
        brut["liens"][0]["sources"] = [True]
    elif erreur == "arc_absent":
        brut["liens"][0]["vers"] = 4
    elif erreur == "clic":
        brut["noeuds"][0]["click"] = "https://exemple.invalid"
    else:
        brut["noeuds"] *= 3
    with pytest.raises(ErreurSchema):
        valider_schema(brut, ["demo.py:L4-L6"])


def test_libelles_restent_du_texte_dans_mermaid_et_export_markdown():
    brut = proposition()
    brut["noeuds"][1]["libelle"] = 'sum(prix) ["x"] <img src=x> ```; click N1'
    schema = valider_schema(brut, ["demo.py:L4-L6"])
    code = code_mermaid(schema)
    assert '<img' not in code and '```' not in code
    assert '#60;img' in code and '#96;#96;#96;' in code
    assert len([l for l in code.splitlines() if l.startswith("  N")]) == 5
    rapport = generer_compte_rendu("Démo", ["demo.py"], [{
        "role": "assistant", "content": texte_schema(schema), "schema": schema,
        "sources": schema["references"],
    }])
    assert f"```mermaid\n{code}\n```" in rapport
    assert "demo.py:L4-L6" in rapport


def test_un_seul_appel_structure_et_suivi_textuel_avec_blocs_dans_historique():
    modele = RecordingModel()
    modele.structured_result = proposition()
    graphe = MoteurQuestions([Chunk("demo.py", 4, 6, "return sum(prix)")], modele)
    resultat = {}
    texte = "".join(graphe.flux({"question": "Fais un schéma.", "response_format": "schema"}, resultat))
    assert len(modele.calls) == 1
    assert modele.structured_method == "json_schema"
    assert modele.structured_schema["properties"]["noeuds"]["maxItems"] == 8
    assert "1: demo.py:L4-L6" in modele.calls[0][-1].content
    assert "return sum(prix)" in modele.calls[0][-1].content
    assert "2. `Calculer sum(prix)` [demo.py:L4-L6]" in texte
    suivi = graphe.invoke({"question": "Explique l’étape 2 du schéma.", "response_format": "texte",
                          "history": [{"role": "assistant", "content": texte}]})
    assert suivi["schema"] is None
    assert any(m.type == "ai" and "2. `Calculer sum(prix)`" in m.content for m in modele.calls[-1])


def test_sans_fichier_le_modele_n_est_pas_appele():
    modele = RecordingModel()
    graphe = MoteurQuestions([], modele)
    with pytest.raises(ErreurSchema, match="Ajoutez au moins un fichier"):
        graphe.invoke({"question": "Fais un schéma", "response_format": "schema"})
    assert not modele.calls


def test_information_insuffisante_ne_fabrique_pas_de_blocs():
    modele = RecordingModel()
    modele.structured_result = {
        "titre": "Base de données non visible", "explication": "Aucune connexion n’est visible.",
        "noeuds": [], "liens": [],
    }
    resultat = MoteurQuestions([Chunk("demo.py", 1, 1, "a = 1")], modele).invoke({
        "question": "Schéma de la base de données", "response_format": "schema",
    })
    assert not resultat["schema"]["noeuds"]
    assert "Aucune connexion" in resultat["answer"]


QUESTION = ('Fais un schéma des appels entre afficher, preparer_commande et total_panier. '
            'Explique chaque étape et cite les lignes correspondantes.')


def graphe(documents, modele):
    chunks = [e for n, t in documents.items() for e in preparer_extraits(n, t)]
    return MoteurQuestions(chunks, modele, documents=documents)


def test_schema_demo_direct_sans_modele_et_avec_preuves_des_alias():
    class SansModele:
        def with_structured_output(self, *args, **kwargs):
            raise AssertionError('Le schéma d’appels doit être construit sans le modèle.')

    resultat = {}
    texte = ''.join(graphe(DEMO, SansModele()).flux({
        'question': QUESTION, 'response_format': 'schema'}, resultat))
    schema = resultat['schema']
    assert [n['libelle'] for n in schema['noeuds']] == ['afficher', 'preparer_commande', 'total_panier']
    assert [(l['de'], l['vers'], l['libelle']) for l in schema['liens']] == [(1, 2, 'appelle'), (2, 3, 'appelle')]
    assert schema['liens'][1]['references'] == ['app/service.py:L4-L4', 'app/service.py:L1-L1']
    assert controler_citations(texte, resultat['sources']) == 'checked'
    assert all('[' + r + ']' in resultat['context'] for r in resultat['sources'])
    assert resultat['metrics']['method'] == 'static' and resultat['metrics']['generation_ms'] == 0
    mermaid = code_mermaid(schema)
    assert '"appelle"' in mermaid and 'dans la' not in mermaid
    assert 'sum' not in mermaid  # La fonction externe n'est pas une déclaration locale.


def test_fonction_unique_et_import_js_suivent_les_liens_resolus():
    documents = {'a.ts': 'export function total(x: number) { return x; }',
                 'b.ts': 'import { total as calcul } from "./a";\nexport function afficher(x: number) { return calcul(x); }'}
    resultat = schema_appels('Schéma des appels de afficher', construire_relations(documents), documents)
    assert [n['libelle'] for n in resultat['direct_schema']['noeuds']] == ['afficher', 'total']
    assert resultat['direct_schema']['liens'][0]['references'] == ['b.ts:L2-L2', 'b.ts:L1-L1']


def test_homonymes_demandent_un_fichier_et_nom_inconnu_est_signale():
    documents = {'a.py': 'def f():\n    return 1', 'b.py': 'def f():\n    return 2'}
    relations = construire_relations(documents)
    with pytest.raises(ErreurSchema, match='Plusieurs fonctions'):
        schema_appels('Schéma des appels de f', relations, documents)
    resultat = schema_appels('Schéma des appels de f dans `a.py`', relations, documents)
    assert resultat['sources'] == ['a.py:L1-L1']
    for question in ['Schéma des appels entre afficher et inconnue',
                     'Schéma des appels de afficher et `inconnue`']:
        with pytest.raises(ErreurSchema, match='inconnue'):
            schema_appels(question, construire_relations(DEMO), DEMO)


def test_liaisons_possibles_non_transformees_en_appels_certains():
    documents = {'a.py': 'def afficher(obj):\n    obj.total()\ndef total():\n    return 1'}
    resultat = schema_appels('Schéma des appels de afficher', construire_relations(documents), documents)
    assert [n['libelle'] for n in resultat['direct_schema']['noeuds']] == ['afficher']
    assert not resultat['direct_schema']['liens']
    assert 'Aucun appel local résolu' in resultat['direct_schema']['explication']


def test_cycles_preserves_sans_inventer_un_ordre_et_doublons_evitent_fausses_fleches():
    documents = {'a.py': 'def f():\n    g()\ndef g():\n    f()'}
    resultat = schema_appels('Schéma des appels de f', construire_relations(documents), documents)
    schema = resultat['direct_schema']
    assert {n['libelle'] for n in schema['noeuds']} == {'f', 'g'}
    assert len(schema['liens']) == 2
    assert {(l['de'], l['vers']) for l in schema['liens']} == {(1, 2), (2, 1)}


def test_graphe_borne_et_preuves_trop_longues_refusees_avant_modele():
    documents = {'a.py': 'def racine():\n' + ''.join(f'    f{i}()\n' for i in range(12))
                 + ''.join(f'def f{i}():\n    return {i}\n' for i in range(12))}
    relations = construire_relations(documents)
    resultat = schema_appels('Schéma des appels de racine', relations, documents)
    assert len(resultat['direct_schema']['noeuds']) == 8
    assert 'limite atteinte' in resultat['direct_schema']['explication']
    assert len(resultat['context']) <= 6000
    with pytest.raises(ErreurSchema, match='budget'):
        schema_appels('Schéma des appels de racine', relations, documents, budget=12)
    question = 'Schéma des appels entre ' + ', '.join(f'f{i}' for i in range(9))
    with pytest.raises(ErreurSchema, match='huit fonctions'):
        schema_appels(question, relations, documents)


def test_references_hors_fichier_rejetees():
    relations = deepcopy(construire_relations(DEMO))
    lien = next(l for l in relations['edges'] if l['kind'] == 'call')
    lien['reference'] = 'app/interface.py:L999-L999'
    with pytest.raises(ErreurSchema, match='dépasse les lignes'):
        schema_appels(QUESTION, relations, DEMO)


def test_suivi_textuel_ne_reutilise_pas_le_schema_direct():
    modele = RecordingModel()
    g = graphe(DEMO, modele)
    schema = g.invoke({'question': QUESTION, 'response_format': 'schema'})
    assert not modele.calls
    suivi = g.invoke({'question': 'Explique l’étape 2 du schéma.', 'response_format': 'texte',
                     'history': [{'role': 'assistant', 'content': schema['answer']}]})
    assert suivi['schema'] is None and len(modele.calls) == 1


@pytest.mark.parametrize('question', [
    'Schéma des conditions et appels de total_panier',
    'Fais un schéma de fonctionnement de total_panier.',
    'Fais un diagramme de séquence des appels de total_panier.',
])
def test_interpretations_algorithmes_et_temporalite_conservent_le_modele(question):
    modele = RecordingModel()
    modele.structured_result = proposition()
    resultat = graphe(DEMO, modele).invoke({'question': question, 'response_format': 'schema'})
    assert len(modele.calls) == 1
    assert resultat['schema']['titre'] == 'Calcul du total'


def test_texte_schema_naturel_sans_echappements_et_libelles_longs_coupes():
    brut = proposition()
    brut["noeuds"][0]["libelle"] = "preparer_commande"
    brut["noeuds"][1]["libelle"] = "x" * 120
    brut["liens"][0]["libelle"] = "appelle"
    schema = valider_schema(brut, ["demo.py:L4-L6"])
    texte = texte_schema(schema)
    assert "\\" not in texte and "Repères" not in texte
    assert "1. `preparer_commande` [demo.py:L4-L6]" in texte
    assert "- `preparer_commande` appelle l’étape 2" in texte
    assert len(schema["noeuds"][1]["libelle"]) == 80 and schema["noeuds"][1]["libelle"].endswith("…")
    brut["noeuds"][0]["libelle"] = "  "
    with pytest.raises(ErreurSchema, match="vide"):
        valider_schema(brut, ["demo.py:L4-L6"])


def test_liaisons_renvoient_a_l_etape_quand_le_libelle_est_long():
    brut = proposition()
    brut["noeuds"][0]["libelle"] = "Lire " + "très long " * 8
    texte = texte_schema(valider_schema(brut, ["demo.py:L4-L6"]))
    assert "- l’étape 1 → `Calculer sum(prix)`" in texte
