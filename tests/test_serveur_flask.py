import io
import json
import re

import pytest
from doubles import RecordingModel
from langchain_core.messages import AIMessageChunk

from revisiter import serveur_flask


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_factice")
    monkeypatch.setattr(serveur_flask, "create_chat_model", lambda _config: RecordingModel())
    return serveur_flask.create_app({"TESTING": True, "REVISITER_DATA_DIR": tmp_path})


def page(client):
    accueil = client.get("/")
    assert accueil.status_code == 200
    token = re.search(r'name="csrf-token" content="([^"]+)"', accueil.text)
    return {"X-CSRF-Token": token[1]}


def creer(client, csrf, *, demo=False):
    reponse = client.post("/api/conversations", json={"demo": demo}, headers=csrf)
    assert reponse.status_code == 201
    return "/api/conversations/" + reponse.json["id"]


def evenements(reponse):
    return [json.loads(ligne) for ligne in reponse.text.splitlines()]


def test_demo_reponse_et_source_persistantes(app):
    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf, demo=True)
    events = evenements(client.post(url + "/messages", json={
        "question": "Quel est le résultat de total_panier([10, -3]) ?",
    }, headers=csrf, buffered=True))
    assert events[0]["type"] == "start"
    assert events[-1]["type"] == "complete"
    historique = client.get(url).json["messages"]
    assert len(historique) == 2
    assert "<strong>7</strong>" in historique[1]["html"]
    reference = historique[1]["sources"][0]
    assert "return sum(prix)" in client.get(url + "/file", query_string={"name": reference}).json["code"]
    assert "total_panier" in client.get(url + "/export").text


def test_reponse_du_modele_en_flux(app, monkeypatch):
    class Modele(RecordingModel):
        def stream(self, messages):
            yield AIMessageChunk(content="Première partie, ")
            yield AIMessageChunk(content="seconde partie.")

    monkeypatch.setattr(serveur_flask, "create_chat_model", lambda _config: Modele())
    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf)
    events = evenements(client.post(url + "/messages", json={"question": "Bonjour"}, headers=csrf, buffered=True))
    assert [e["text"] for e in events if e["type"] == "chunk"] == ["Première partie, ", "seconde partie."]
    assert client.get(url).json["messages"][1]["content"] == "Première partie, seconde partie."


def test_import_masque_secret_et_protege_version(app):
    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf)
    fichier = (io.BytesIO(b'API_KEY = "cle-fictive-exemple"\nx = 1\n'), "config.py")
    assert client.post(url + "/files", data={"files": fichier}, headers=csrf).status_code == 200
    contenu = client.get(url + "/file?name=config.py").json["code"]
    assert "cle-fictive-exemple" not in contenu and "[SECRET_MASQUE]" in contenu
    nouveau = (io.BytesIO(b"x = 2\n"), "config.py")
    assert client.post(url + "/files", data={"files": nouveau}, headers=csrf).status_code == 409
    assert client.post("/api/conversations", json={}).status_code == 403


def test_coupure_du_client_ne_conserve_pas_la_reponse_partielle(app, monkeypatch):
    class Modele(RecordingModel):
        ferme = False

        def stream(self, messages):
            try:
                yield AIMessageChunk(content="Fragment temporaire.")
                yield AIMessageChunk(content="Jamais lu.")
            finally:
                Modele.ferme = True

    monkeypatch.setattr(serveur_flask, "create_chat_model", lambda _config: Modele())
    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf)
    reponse = client.post(url + "/messages", json={"question": "Explique le projet."}, headers=csrf)
    flux = iter(reponse.response)
    while json.loads(next(flux))["type"] != "chunk":
        pass
    reponse.close()  # Le navigateur a appuyé sur « Arrêter ».
    assert Modele.ferme
    assert client.get(url).json["messages"] == []


def test_erreur_du_fournisseur_presentee_sans_details_et_non_enregistree(app, monkeypatch):
    class Limite(Exception):
        status_code = 429

    class Modele(RecordingModel):
        def stream(self, messages):
            raise Limite("détail interne gsk_secret")

    monkeypatch.setattr(serveur_flask, "create_chat_model", lambda _config: Modele())
    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf)
    fin = evenements(client.post(url + "/messages", json={"question": "Bonjour"}, headers=csrf, buffered=True))[-1]
    assert fin["type"] == "error" and "limite gratuite" in fin["error"] and "gsk_" not in fin["error"]
    assert client.get(url).json["messages"] == []


def test_chaque_navigateur_ne_voit_que_ses_conversations(app):
    alice, bob = app.test_client(), app.test_client()
    url = creer(alice, page(alice), demo=True)
    page(bob)
    assert len(alice.get("/api/conversations").json) == 1
    assert bob.get("/api/conversations").json == []
    assert bob.get(url).status_code == 403
    assert app.test_client().get("/api/conversations").status_code == 401


def test_vercel_exige_une_cle_de_session_fixe(tmp_path, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("REVISITER_WEB_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="REVISITER_WEB_SECRET"):
        serveur_flask.create_app({"REVISITER_DATA_DIR": tmp_path})
    monkeypatch.setenv("REVISITER_WEB_SECRET", "secret-de-test")
    serveur = serveur_flask.create_app({"REVISITER_DATA_DIR": tmp_path})
    assert serveur.config["SESSION_COOKIE_SECURE"] and serveur.config["TRUSTED_HOSTS"] is None


def test_retirer_un_fichier_de_la_conversation(app):
    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf, demo=True)
    reponse = client.delete(url + "/files", query_string={"name": "README.md"}, headers=csrf)
    assert reponse.status_code == 200 and "README.md" not in reponse.json["files"]
    assert client.get(url).json["files"] == reponse.json["files"]
    assert client.get(url + "/file", query_string={"name": "README.md"}).status_code == 404
    assert client.delete(url + "/files", query_string={"name": "absent.py"}, headers=csrf).status_code == 404
    assert client.delete(url + "/files", query_string={"name": "app/panier.py"}).status_code == 403


def test_supprimer_une_conversation(app):
    alice, bob = app.test_client(), app.test_client()
    csrf_alice, csrf_bob = page(alice), page(bob)
    url = creer(alice, csrf_alice, demo=True)
    assert bob.delete(url, headers=csrf_bob).status_code == 403
    assert alice.delete(url, headers=csrf_alice).status_code == 204
    assert alice.get("/api/conversations").json == []
    assert alice.get(url).status_code == 403


def test_import_pdf_ecartes_listes_et_references_de_page(app):
    from test_import_fichiers import pdf

    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf)
    envoi = {"files": [(io.BytesIO(pdf("Bonjour")), "doc.pdf"), (io.BytesIO(b"\x89PNG"), "i.png"),
                       (io.BytesIO(b"{"), "bad.ipynb")]}
    reponse = client.post(url + "/files", data=envoi, headers=csrf)
    assert reponse.status_code == 200 and reponse.json["files"] == ["doc.pdf"] and reponse.json["ignored"] == 2
    assert reponse.json["skipped"] == [{"name": "i.png", "reason": "format non pris en charge"},
                                       {"name": "bad.ipynb", "reason": "notebook invalide"}]
    assert "Bonjour" in client.get(url + "/file?name=doc.pdf").json["code"]
    assert "Bonjour" in client.get(url + "/file?name=doc.pdf%23page1:L1-L1").json["code"]
    assert client.get(url).status_code == 200  # la conversation se rouvre : le texte stocké est rejoué sans erreur


def test_import_rien_de_retenu_cite_les_fichiers_et_413_en_francais(app):
    client = app.test_client()
    csrf = page(client)
    url = creer(client, csrf)
    reponse = client.post(url + "/files", data={"files": (io.BytesIO(b"%PDF-1.4 x"), "a.pdf")}, headers=csrf)
    assert reponse.status_code == 400 and "a.pdf (PDF illisible)" in reponse.json["error"]
    app.config["MAX_CONTENT_LENGTH"] = 10
    reponse = client.post(url + "/files", data={"files": (io.BytesIO(b"x" * 100), "a.py")}, headers=csrf)
    assert reponse.status_code == 413 and "volumineux" in reponse.json["error"]
