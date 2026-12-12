"""Recherche des passages et contexte transmis au modèle."""

import json
import re
from threading import Event

import pytest
from doubles import RecordingModel
from langchain_core.messages import AIMessage, AIMessageChunk

from revisiter.base_conversations import Stockage
from revisiter.generation_reponse import MAX_CONTEXT_CHARS, MoteurQuestions
from revisiter.import_fichiers import Chunk
from revisiter.recherche_passages import EmbeddingsEnCache, IndexCode


def test_contexte_borne_et_index_reutilise():
    model = RecordingModel()
    chunks = [Chunk("cible.py", 1, 1, "cible_panier " + "x" * 1_100)]
    chunks.extend(Chunk(f"autre{i}.py", 1, 1, "y" * 1_100) for i in range(10))
    graph = MoteurQuestions(chunks, model, top_k=10)
    for question in ("Comment calculer le total ?", "Explique ce calcul."):
        result = graph.invoke({"question": question})
        assert len(result["context"]) <= MAX_CONTEXT_CHARS
        assert result["sources"][0] == "cible.py:L1-L1"
        assert 1 < len(result["sources"]) < len(chunks)
        assert result["context"] in model.calls[-1][-1].content


def test_references_et_separateurs_comptent_dans_le_budget():
    chunks = [
        Chunk("cible_panier.py", 1, 1, "cible_panier"),
        Chunk("b.py", 1, 1, "b"),
    ]
    budget = len(f"[{chunks[0].reference}]\n{chunks[0].text}")
    result = MoteurQuestions(chunks, RecordingModel(), top_k=2, max_context_chars=budget).invoke({"question": "total"})
    assert len(result["context"]) == budget
    assert result["sources"] == [chunks[0].reference]


def test_nom_historique_et_question_courante_transmis():
    model = RecordingModel()
    graph = MoteurQuestions([], model)
    graph.invoke({
        "question": "Quel est le nom du projet ?",
        "project_name": "Revisiter",
        "history": [
            {"role": "user", "content": "Nous travaillons sur un panier."},
            {"role": "assistant", "content": "D’accord."},
        ],
    })
    messages = model.calls[-1]
    assert messages[1].content == "Nous travaillons sur un panier."
    assert messages[2].content == "D’accord."
    assert "Nom du projet : Revisiter" in messages[-1].content
    assert "Quel est le nom du projet ?" in messages[-1].content
    assert "Aucun extrait fourni." in messages[-1].content


def test_historique_ne_grossit_pas_indefiniment_le_prompt():
    model = RecordingModel()
    graph = MoteurQuestions([], model)
    graph.invoke({"question": "Suite ?", "history": [
        {"role": "user", "content": "ancien" * 1_000},
        {"role": "assistant", "content": "récent"},
    ]})
    assert [m.content for m in model.calls[-1][1:-1]] == ["récent"]


def test_discussion_sans_fichier():
    result = MoteurQuestions([], RecordingModel()).invoke({"question": "Bonjour"})
    assert result["sources"] == []


class FakeModel:
    def invoke(self, messages):
        assert "panier.py:L1-L2" in messages[-1].content
        assert "autre.py" not in messages[-1].content
        return AIMessage(content="Le panier additionne les prix [panier.py:L1-L2].")

    def stream(self, messages):
        yield self.invoke(messages)


def test_graph_retrieves_context_before_answering_without_network():
    graph = MoteurQuestions([
        Chunk("autre.py", 1, 1, "autre module"),
        Chunk("panier.py", 1, 2, "total du panier"),
    ], FakeModel(), top_k=1)
    result = graph.invoke({"question": "Comment le total est-il calculé dans panier.py ?"})
    assert result["sources"] == ["panier.py:L1-L2"]
    assert "additionne" in result["answer"]


def test_petits_imports_transmis_entierement():
    chunks = [Chunk("a.py", 1, 1, "a = 1"), Chunk("b.py", 1, 1, "b = 2")]
    graphe = MoteurQuestions(chunks, RecordingModel(), top_k=2)
    resultat = graphe.invoke({"question": "Explique le code."})
    assert resultat["sources"] == [c.reference for c in chunks]
    assert all(c.text in resultat["context"] for c in chunks)
    assert len(resultat["context"]) <= 6_000


@pytest.mark.parametrize(("nombre", "top_k", "budget"), [(2, 2, 30), (3, 3, 30)])
def test_recherche_conservee_si_le_nombre_ou_le_budget_impose_une_selection(nombre, top_k, budget):
    chunks = [Chunk(f"f{i}.py", 1, 1, "a = 1") for i in range(nombre)]
    graphe = MoteurQuestions(chunks, RecordingModel(), top_k=top_k, max_context_chars=budget)
    resultat = graphe.invoke({"question": "Explique."})
    assert len(resultat["sources"]) < nombre
    assert len(resultat["context"]) <= budget


def test_premier_fragment_disponible_avant_la_fin_de_la_generation():
    continuer = Event()

    class Modele:
        def stream(self, messages):
            yield AIMessageChunk(content="Première partie. ")
            if not continuer.wait(5):
                raise RuntimeError("Le flux attendait la fin avant d’afficher le début.")
            yield AIMessageChunk(content="Suite [demo.py:L1-L1].")

    graphe = MoteurQuestions([Chunk("demo.py", 1, 1, "a = 1")], Modele())
    resultat = {}
    flux = graphe.flux({"question": "Explique."}, resultat)
    try:
        premier = next(flux)
        assert premier == "Première partie. "
        assert "answer" not in resultat
        assert resultat["sources"] == ["demo.py:L1-L1"]
    finally:
        continuer.set()
    suite = "".join(flux)
    assert resultat["answer"] == premier + suite
    assert "[demo.py:L1-L1]" in resultat["answer"]


def test_erreur_apres_un_fragment_ne_produit_pas_de_reponse_finale():
    class Modele:
        def stream(self, messages):
            yield AIMessageChunk(content="Début incomplet")
            raise ConnectionError("Le service s’est interrompu.")

    graphe = MoteurQuestions([], Modele())
    resultat = {}
    flux = graphe.flux({"question": "Bonjour"}, resultat)
    assert next(flux) == "Début incomplet"
    with pytest.raises(ConnectionError):
        list(flux)
    assert "answer" not in resultat


def fichiers_du_message(message):
    titre = "FICHIERS AJOUTÉS DANS L’INTERFACE ET REPRÉSENTÉS DANS LES EXTRAITS\n"
    return json.loads(message.split(titre, 1)[1].split("\n\n", 1)[0])


def test_noms_des_fichiers_transmis_correspondent_a_la_selection_pas_au_projet_entier():
    modele = RecordingModel()
    graphe = MoteurQuestions([
        Chunk("demo.py", 1, 2, "# cible_panier\nvaleur = 1"),
        Chunk("non_selectionne.py", 1, 1, "autre = 2"),
    ], modele, top_k=1)
    resultat = graphe.invoke({"question": "Que contient `cible_panier` ?"})
    message = modele.calls[0][-1].content
    assert fichiers_du_message(message) == ["demo.py"]
    assert resultat["context"] in message
    assert "non_selectionne.py" not in message


def test_cellules_notebook_regroupees_et_absence_de_fichiers_representee_honnetement():
    modele = RecordingModel()
    graphe = MoteurQuestions([
        Chunk("essai.ipynb#cellule1", 1, 1, "# cible_panier"),
        Chunk("essai.ipynb#cellule3", 1, 1, "total = 5"),
    ], modele)
    resultat = graphe.invoke({"question": "Explique le notebook."})
    assert fichiers_du_message(modele.calls[-1][-1].content) == ["essai.ipynb"]
    assert len(resultat["sources"]) == 2
    sans_fichier = MoteurQuestions([], modele)
    sans_fichier.invoke({"question": "Bonjour"})
    assert fichiers_du_message(modele.calls[-1][-1].content) == []
    assert "Aucun extrait fourni." in modele.calls[-1][-1].content


def test_liste_des_risques_reste_une_question_au_modele():
    modele = RecordingModel()
    graphe = MoteurQuestions([Chunk("x.py", 1, 2, "def f():\n    return 1")], modele, documents={"x.py": "def f():\n    return 1"})
    graphe.invoke({"question": "Liste les risques de ces fonctions."})
    assert len(modele.calls) == 1


def test_ancre_de_code_ecarte_les_correspondances_partielles():
    chunks = [Chunk("a.py", 1, 1, "def total_panier(prix): return sum(prix)"),
              Chunk("b.py", 1, 1, "return total_panier(prix)"),
              Chunk("autre.ts", 1, 1, "function total() { return 123; }")]
    resultat = IndexCode(chunks).rechercher("Explique total_panier.", 4, 6000)
    assert set(resultat["sources"]) == {"a.py:L1-L1", "b.py:L1-L1"}
    assert resultat["metrics"]["method"] == "lexical"


class EmbeddingsFactices:
    """« paiement » et « checkout » ont le même sens ; tout le reste est éloigné."""

    def __init__(self, panne=None):
        self.documents, self.requetes, self.panne = [], [], panne

    def _vecteur(self, texte):
        return [1.0, 0.0] if re.search(r"paiement|checkout", texte) else [0.0, 1.0]

    def embed_documents(self, textes):
        if self.panne:
            raise self.panne
        self.documents.append(list(textes))
        return [self._vecteur(t) for t in textes]

    def embed_query(self, texte):
        self.requetes.append(texte)
        return self._vecteur(texte)


def projet_boutique():
    # Assez gros pour dépasser le budget : une sélection est nécessaire.
    chunks = [Chunk(f"module{i}.py", 1, 1, "def utilitaire():\n    return valeur " + "x" * 900) for i in range(8)]
    chunks.append(Chunk("caisse.py", 1, 2, "def checkout(panier):\n    return valider(panier) " + "y" * 900))
    return chunks


def test_recherche_semantique_trouve_un_synonyme_absent_du_code():
    embeddings = EmbeddingsFactices()
    question = "Où est géré le paiement de la commande ?"
    sans = IndexCode(projet_boutique()).rechercher(question, 1, 6000)
    avec = IndexCode(projet_boutique(), embeddings=embeddings).rechercher(question, 1, 6000)
    assert sans["sources"] != ["caisse.py:L1-L2"]
    assert avec["sources"] == ["caisse.py:L1-L2"] and avec["metrics"]["method"] == "hybrid"
    assert len(embeddings.documents[0]) == 9 and embeddings.requetes == [question]


def test_question_precise_ou_petit_projet_sans_appel_aux_embeddings():
    embeddings = EmbeddingsFactices()
    IndexCode(projet_boutique(), embeddings=embeddings).rechercher("Explique `checkout`.", 2, 6000)
    IndexCode([Chunk("a.py", 1, 1, "a = 1")], embeddings=embeddings).rechercher("Explique le code.", 2, 6000)
    assert embeddings.documents == embeddings.requetes == []


def test_panne_des_embeddings_bascule_en_lexical_sans_reessayer():
    embeddings = EmbeddingsFactices(panne=ConnectionError("quota"))
    index = IndexCode(projet_boutique(), embeddings=embeddings)
    for _ in range(2):
        resultat = index.rechercher("Où est géré le paiement ?", 2, 6000)
        assert resultat["metrics"]["method"] == "lexical" and resultat["sources"]
    assert "sémantique est indisponible" in resultat["metrics"]["warning"]
    assert embeddings.requetes == []  # Échec dès les documents : la requête n'est jamais envoyée.


def test_vecteurs_en_cache_ne_sont_pas_redemandes(tmp_path):
    embeddings = EmbeddingsFactices()
    cache = EmbeddingsEnCache(embeddings, Stockage(tmp_path))
    premiers = cache.embed_documents(["paiement", "menu", "paiement"])
    deuxiemes = EmbeddingsEnCache(embeddings, Stockage(tmp_path)).embed_documents(["menu", "paiement"])
    assert premiers == [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]] and deuxiemes == [[0.0, 1.0], [1.0, 0.0]]
    assert embeddings.documents == [["paiement", "menu"]]


def test_appelants_resolus_malgre_un_alias_d_import():
    from revisiter.import_fichiers import preparer_extraits
    from revisiter.recherche_passages import IndexCode

    docs = {"app/panier.py": "def total_panier(prix):\n    return sum(prix)\n",
            "app/service.py": "from .panier import total_panier as total\n\ndef preparer_commande(prix):\n    return total(prix)\n"}
    chunks = [c for n, t in docs.items() for c in preparer_extraits(n, t)]
    resultat = IndexCode(chunks, docs).rechercher("Quels fichiers appellent total_panier ?", 4, 6000)
    assert resultat["sources"] == ["app/service.py:L4-L4"]
    assert "preparer_commande" in resultat["direct_answer"]
