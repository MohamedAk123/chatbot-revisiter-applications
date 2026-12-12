"""Serveur Flask de Revisiter : page du chat et API JSON (local ou Vercel)."""

import json
import os
import re
import secrets
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, g, jsonify, render_template, request, session
from httpx import HTTPError
from markdown_it import MarkdownIt
from werkzeug.exceptions import BadRequest, Conflict, Forbidden, NotFound

from revisiter.analyse_code import analyser_structure
from revisiter.base_conversations import (
    AccesRefuse,
    ConflitVersion,
    Stockage,
    instantane,
    valider_instantane,
)
from revisiter.diagrammes import choisir_format, code_mermaid
from revisiter.dictee_vocale import (
    MAX_AUDIO_BYTES,
    MAX_QUESTION_CHARS,
    transcription_disponible,
    transcrire_audio,
)
from revisiter.export_markdown import generer_compte_rendu
from revisiter.fournisseurs_ia import create_chat_model, create_embeddings, load_settings
from revisiter.generation_reponse import MoteurQuestions, message_erreur, resoudre_suivi
from revisiter.import_fichiers import (
    MAX_ARCHIVE_BYTES,
    FichierProjet,
    fichiers_importes,
    limite_octets,
    lire_github,
    lire_zip,
    preparer_document,
    preparer_extraits,
    proteger_documents,
)
from revisiter.recherche_passages import EmbeddingsEnCache

# Sur Vercel, public/ est servi par le CDN ; en local, Flask sert le même dossier.
STATIQUES = Path(__file__).resolve().parents[2] / "public" / "static"
MARKDOWN = MarkdownIt("commonmark", {"html": False}).disable(["image", "link", "autolink"])
DEMO = {
    "README.md": "# Revisiter\nExemple pédagogique de calcul de panier.\n",
    "app/panier.py": "def total_panier(prix):\n    return sum(prix)\n",
    "app/service.py": (
        "from .panier import total_panier as total\n\n"
        "def preparer_commande(prix):\n    return total(prix)\n"
    ),
    "app/interface.py": (
        "from .service import preparer_commande\n\n"
        "def afficher(prix):\n    return preparer_commande(prix)\n"
    ),
}

def _objet():
    donnees = request.get_json(silent=True)
    if not isinstance(donnees, dict):
        raise BadRequest("Un objet JSON est attendu.")
    return donnees


def _champ(donnees, nom, limite, *, defaut=""):
    valeur = donnees.get(nom, defaut)
    if not isinstance(valeur, str) or len(valeur) > limite:
        raise BadRequest(f"Champ {nom} invalide (maximum {limite} caractères).")
    return valeur.strip()


def _message(message):
    resultat = {k: message[k] for k in ("role", "content", "sources", "metrics", "assessment", "schema")
                if k in message}
    if message["role"] == "assistant":
        resultat["html"] = MARKDOWN.render(message["content"])
        if message.get("schema"):
            resultat["mermaid"] = code_mermaid(message["schema"])
    return resultat


def _evenement(type_evenement, **donnees):
    return json.dumps({"type": type_evenement, **donnees}, ensure_ascii=False) + "\n"


def create_app(config=None):
    load_dotenv(".env", override=False)
    sur_vercel = bool(os.getenv("VERCEL"))
    cle = os.getenv("REVISITER_WEB_SECRET")
    if sur_vercel and not cle:
        # Chaque instance Vercel aurait sa propre clé aléatoire et perdrait les sessions des autres.
        raise RuntimeError("Définissez REVISITER_WEB_SECRET dans les variables d’environnement Vercel.")
    app = Flask(__name__, static_folder=STATIQUES)
    app.config.update(
        SECRET_KEY=cle or secrets.token_bytes(32),
        SESSION_COOKIE_NAME="revisiter_web",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=sur_vercel,
        PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30,
        # En local, refuser les autres noms d'hôte (protection DNS rebinding) ; Vercel route lui-même.
        TRUSTED_HOSTS=None if sur_vercel else ["localhost", "127.0.0.1", "[::1]"],
        MAX_CONTENT_LENGTH=MAX_ARCHIVE_BYTES + 1_000_000,
        MAX_FORM_PARTS=5002,
        # Sans valeur, base_conversations choisit : .revisiter en local, /tmp sur Vercel.
        REVISITER_DATA_DIR=os.getenv("REVISITER_DATA_DIR"),
    )
    if config:
        app.config.update(config)
    stockage = Stockage(app.config["REVISITER_DATA_DIR"])

    @lru_cache(maxsize=3)
    def preparer_moteur(fichiers, configuration):
        documents = dict(fichiers)
        structures = {nom: analyser_structure(nom, contenu) for nom, contenu in fichiers}
        extraits = [p for nom, texte in fichiers for p in preparer_extraits(nom, texte)]
        embeddings = create_embeddings(configuration)
        moteur = MoteurQuestions(extraits, create_chat_model(configuration), top_k=4,
                                 documents=documents, structures=structures,
                                 embeddings=EmbeddingsEnCache(embeddings, stockage) if embeddings else None)
        return moteur, structures

    @app.before_request
    def identifier():
        if request.endpoint == "static":
            return
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            attendu = session.get("csrf")
            recu = request.headers.get("X-CSRF-Token", "")
            if not attendu or not recu.isascii() or not secrets.compare_digest(attendu, recu):
                raise Forbidden("Rechargez la page avant de réessayer.")
        g.owner = session.get("proprietaire")
        if g.owner is None and request.path.startswith("/api/"):
            return jsonify(error="Rechargez la page avant de réessayer."), 401
        return None

    @app.after_request
    def en_tetes(reponse):
        reponse.headers["X-Content-Type-Options"] = "nosniff"
        reponse.headers["Referrer-Policy"] = "no-referrer"
        reponse.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if request.endpoint != "static":
            reponse.headers["Cache-Control"] = "no-store"
        return reponse

    @app.errorhandler(ValueError)
    def erreur_donnees(erreur):
        code = 403 if isinstance(erreur, AccesRefuse) else 409 if isinstance(erreur, ConflitVersion) else 400
        return jsonify(error=str(erreur)), code

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(413)
    def erreur_http(erreur):
        if erreur.code == 413:
            return jsonify(error="Envoi trop volumineux : divisez-le en plusieurs imports, "
                                 "ou utilisez un ZIP plus petit ou l’import GitHub."), 413
        return jsonify(error=erreur.description), erreur.code

    @app.get("/")
    def accueil():
        session.permanent = True
        session.setdefault("csrf", secrets.token_urlsafe(32))
        session.setdefault("proprietaire", secrets.token_urlsafe(32))
        try:
            fournisseurs = " + ".join(load_settings().fournisseurs)
        except ValueError:
            fournisseurs = "IA non configurée"
        return render_template("chat.html", csrf=session["csrf"], fournisseurs=fournisseurs,
                               vocal=transcription_disponible())

    def espace(identifiant):
        projet = stockage.ouvrir_projet(identifiant, g.owner)
        donnees = valider_instantane(projet["snapshot"])
        documents = proteger_documents(donnees["documents"])["documents"]
        return projet, donnees, documents

    def presentation(projet, donnees, documents):
        return {
            "id": projet["id"], "name": projet["name"], "can_edit": projet["can_edit"],
            "files": sorted(documents), "messages": [
                _message(m) for m in donnees["state"].get("messages", [])
            ],
        }

    @app.get("/api/conversations")
    def lister():
        return jsonify([{"id": p["id"], "name": p["name"], "updated": p["updated"]}
                        for p in stockage.lister_projets(g.owner)])

    @app.post("/api/conversations")
    def creer():
        donnees = _objet()
        demo = donnees.get("demo") is True
        nom = _champ(donnees, "name", 120) or ("Revisiter · Démo" if demo else "Nouvelle conversation")
        documents = DEMO if demo else {}
        identifiant, _ = stockage.enregistrer_projet(nom, instantane(documents, {}), owner=g.owner)
        projet, donnees, documents = espace(identifiant)
        return jsonify(presentation(projet, donnees, documents)), 201

    @app.get("/api/conversations/<uuid:identifiant>")
    def ouvrir(identifiant):
        return jsonify(presentation(*espace(str(identifiant))))

    @app.patch("/api/conversations/<uuid:identifiant>")
    def renommer(identifiant):
        projet, _, _ = espace(str(identifiant))
        nom = _champ(_objet(), "name", 120)
        stockage.enregistrer_projet(nom, projet["snapshot"], projet=projet["id"],
                                     version=projet["version"], owner=g.owner)
        return jsonify(name=nom)

    @app.delete("/api/conversations/<uuid:identifiant>")
    def supprimer(identifiant):
        stockage.supprimer_projet(str(identifiant), g.owner)
        return "", 204

    @app.delete("/api/conversations/<uuid:identifiant>/files")
    def retirer_fichier(identifiant):
        projet, _, documents = espace(str(identifiant))
        nom = request.args.get("name", "")
        if nom not in documents:
            raise NotFound("Ce fichier ne fait pas partie de la conversation.")
        del documents[nom]
        # Les anciens messages gardent leurs citations ; celles du fichier retiré ne s'ouvrent plus.
        stockage.enregistrer_projet(projet["name"], {**projet["snapshot"], "documents": documents},
                                    projet=projet["id"], version=projet["version"], owner=g.owner)
        return jsonify(files=sorted(documents))

    @app.post("/api/conversations/<uuid:identifiant>/files")
    def importer(identifiant):
        projet, _, documents = espace(str(identifiant))
        if request.is_json:
            corps = _objet()
            try:
                importation = lire_github(_champ(corps, "url", 400), _champ(corps, "ref", 160) or "HEAD")
            except HTTPError:
                raise BadRequest("GitHub est inaccessible. Réessayez ou importez une archive ZIP.") from None
        else:
            uploads = request.files.getlist("files")
            if len(uploads) == 1 and (uploads[0].filename or "").lower().endswith(".zip"):
                importation = lire_zip(uploads[0].stream.read(MAX_ARCHIVE_BYTES + 1))
            else:
                importation = fichiers_importes([
                    FichierProjet(f.filename or "", f.stream.read(limite_octets(f.filename or "") + 1))
                    for f in uploads
                ])
        protection = proteger_documents({f.name: f.data.decode("utf-8-sig") for f in importation.fichiers})
        ajouts = protection["documents"]
        ecartes = [*importation.ignores, *((nom, "instructions suspectes") for nom in protection["excluded"])]
        if not ajouts:
            detail = " ; ".join(f"{nom} ({raison})" for nom, raison in ecartes[:3])
            if len(ecartes) > 3:
                detail += f" et {len(ecartes) - 3} autre(s)"
            raise BadRequest("Aucun fichier retenu" + (" : " + detail if detail else "")
                             + ". Formats : code, notebooks, PDF avec texte, Markdown, configuration.")
        connus = {nom.casefold(): nom for nom in documents}
        for nom, texte in ajouts.items():
            ancien = connus.get(nom.casefold())
            if ancien is not None and (ancien != nom or documents[ancien] != texte):
                raise Conflict("Un fichier a changé. Importez cette version dans une nouvelle conversation.")
        documents.update(ajouts)
        snapshot = {**projet["snapshot"], "documents": documents}
        valider_instantane(snapshot)
        stockage.enregistrer_projet(projet["name"], snapshot, projet=projet["id"],
                                     version=projet["version"], owner=g.owner)
        secrets_masques = sum(f["kind"] != "instruction suspecte à examiner" for f in protection["findings"])
        return jsonify(files=sorted(documents), ignored=len(ecartes),
                       skipped=[{"name": nom, "reason": raison} for nom, raison in ecartes[:50]],
                       secrets=secrets_masques)

    @app.get("/api/conversations/<uuid:identifiant>/file")
    def fichier(identifiant):
        _, _, documents = espace(str(identifiant))
        nom = request.args.get("name", "")
        if nom in documents:
            return jsonify(name=nom, code=preparer_document(nom, documents[nom]))
        reference = re.fullmatch(r"(.+):L([1-9]\d{0,6})(?:-L([1-9]\d{0,6}))?", nom)
        if reference:
            source, debut, fin = reference[1], int(reference[2]), int(reference[3] or reference[2])
            if debut <= fin and fin - debut <= 500 and source in documents and not source.lower().endswith((".ipynb", ".pdf")):
                lignes = documents[source].splitlines()
                if fin <= len(lignes):
                    premier, dernier = max(1, debut - 3), min(len(lignes), fin + 3)
                    code = "\n".join(f"{i:>4}  {lignes[i - 1]}" for i in range(premier, dernier + 1))
                    return jsonify(name=nom, code=code)
            parent = source.split("#", 1)[0]
            if debut <= fin and parent in documents and parent.lower().endswith((".ipynb", ".pdf")):
                passages = [c for c in preparer_extraits(parent, documents[parent]) if c.source == source
                            and c.start_line <= fin and c.end_line >= debut]
                if passages:
                    return jsonify(name=nom, code="\n\n".join(c.text for c in passages))
        raise NotFound("Ce fichier ou passage ne fait pas partie de la conversation.")

    @app.get("/api/conversations/<uuid:identifiant>/export")
    def exporter(identifiant):
        projet, donnees, documents = espace(str(identifiant))
        texte = generer_compte_rendu(projet["name"], sorted(documents), donnees["state"].get("messages", []))
        return Response(texte, mimetype="text/markdown",
                        headers={"Content-Disposition": "attachment; filename=revisiter-discussion.md"})

    @app.post("/api/conversations/<uuid:identifiant>/messages")
    def repondre(identifiant):
        projet, donnees, documents = espace(str(identifiant))
        corps = _objet()
        question = _champ(corps, "question", MAX_QUESTION_CHARS)
        if not question:
            raise BadRequest("Écrivez une question.")
        format_reponse = _champ(corps, "format", 10, defaut="Auto")
        if format_reponse not in {"Auto", "Texte", "Schéma"}:
            raise BadRequest("Le mode de réponse est invalide.")
        historique = donnees["state"].get("messages", [])
        owner = g.owner
        try:
            configuration = load_settings()
        except ValueError as erreur:
            raise BadRequest(str(erreur)) from None

        def flux():
            """Tout se passe dans la requête : si le client coupe, rien n'est enregistré."""
            resultat = {}
            try:
                yield _evenement("start")
                yield _evenement("state", phase="recherche des passages")
                moteur, structures = preparer_moteur(tuple(sorted(documents.items())), configuration)
                resolution = resoudre_suivi(question, historique, documents, structures)
                if resolution["clarification"]:
                    resultat = {"answer": resolution["clarification"], "sources": []}
                    yield _evenement("chunk", text=resultat["answer"])
                else:
                    entree = {
                        "question": resolution["question"], "history": historique[-12:],
                        "project_name": projet["name"],
                        "response_format": choisir_format(question, format_reponse),
                    }
                    for morceau in moteur.flux(entree, resultat):
                        yield _evenement("chunk", text=morceau)
                messages = [{"role": "user", "content": question}, {
                    "role": "assistant", "content": resultat["answer"],
                    "sources": resultat.get("sources", []), "context": resultat.get("context", ""),
                    "metrics": resultat.get("metrics", {}),
                    "assessment": resultat.get("assessment"), "schema": resultat.get("schema"),
                }]
                snapshot = {**projet["snapshot"], "documents": documents, "state": {
                    **donnees["state"], "messages": [*historique, *messages],
                }}
                nom = (question.splitlines()[0][:64] if projet["name"] == "Nouvelle conversation"
                       else projet["name"])
                stockage.enregistrer_projet(nom, snapshot, projet=projet["id"],
                                            version=projet["version"], owner=owner)
                yield _evenement("complete", messages=[_message(m) for m in messages], name=nom)
            except Exception as erreur:  # noqa: BLE001 — Frontière du flux : message sans détail technique.
                yield _evenement("error", error=message_erreur(erreur))

        return Response(flux(), mimetype="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/transcription")
    def transcrire():
        audio = request.files.get("audio")
        if audio is None:
            raise BadRequest("Enregistrez une question avec le microphone.")
        langue = request.form.get("langue", "fr") or None
        return jsonify(text=transcrire_audio(audio.stream.read(MAX_AUDIO_BYTES + 1), langue))

    return app
