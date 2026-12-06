"""Conversations enregistrées : Postgres si DATABASE_URL est défini (Vercel), sinon SQLite local.

Pas de comptes : chaque navigateur a un identifiant aléatoire (cookie signé) qui
lui donne accès à ses seules conversations.
"""

import json
import os
import sqlite3
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from revisiter.import_fichiers import FichierProjet, fichiers_importes

MAX_PAYLOAD_BYTES = 10_000_000
SCHEMA = '''CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,
    payload TEXT NOT NULL, version INTEGER NOT NULL, updated TEXT NOT NULL)'''


class AccesRefuse(ValueError):
    pass


class ConflitVersion(ValueError):
    pass


class Stockage:
    def __init__(self, dossier=None, *, url=None):
        self.url = url if url is not None else (os.getenv('DATABASE_URL') or os.getenv('POSTGRES_URL') or '')
        if not self.url:
            # shortcut: sur Vercel sans base, /tmp est le seul dossier inscriptible et il est effacé au redémarrage.
            defaut = '/tmp/revisiter' if os.getenv('VERCEL') else '.revisiter'
            dossier = Path(dossier or os.getenv('REVISITER_DATA_DIR', defaut)).resolve()
            dossier.mkdir(parents=True, exist_ok=True)
            self.chemin = dossier / 'conversations.sqlite3'
        with self.connexion() as db:
            db.execute(SCHEMA)
            db.execute('CREATE INDEX IF NOT EXISTS conversations_owner ON conversations(owner, updated)')
            db.execute('CREATE TABLE IF NOT EXISTS vecteurs (cle TEXT PRIMARY KEY, vecteur TEXT NOT NULL)')

    @contextmanager
    def connexion(self):
        """Curseur transactionnel ; les requêtes s'écrivent avec %s pour les deux bases."""
        if self.url:
            import psycopg

            with psycopg.connect(self.url, connect_timeout=10) as db, db.cursor() as curseur:
                yield curseur
            return
        db = sqlite3.connect(self.chemin, timeout=10)
        try:
            with db:
                yield _CurseurSqlite(db.cursor())
        finally:
            db.close()

    def lister_projets(self, owner):
        with self.connexion() as db:
            db.execute('SELECT id, name, updated FROM conversations WHERE owner=%s ORDER BY updated DESC', (owner,))
            return [{'id': i, 'name': n, 'updated': u} for i, n, u in db.fetchall()]

    def ouvrir_projet(self, projet, owner):
        with self.connexion() as db:
            db.execute('SELECT id, name, version, payload FROM conversations WHERE id=%s AND owner=%s', (projet, owner))
            ligne = db.fetchone()
        if not ligne:
            raise AccesRefuse('Conversation inaccessible.')
        return {'id': ligne[0], 'name': ligne[1], 'version': ligne[2], 'can_edit': True,
                'snapshot': json.loads(ligne[3])}

    def supprimer_projet(self, projet, owner):
        with self.connexion() as db:
            db.execute('DELETE FROM conversations WHERE id=%s AND owner=%s', (projet, owner))
            if db.rowcount != 1:
                raise AccesRefuse('Conversation inaccessible.')

    def enregistrer_projet(self, nom, snapshot, *, owner, projet=None, version=None):
        if not isinstance(nom, str) or not 1 <= len(nom.strip()) <= 120:
            raise ValueError('Donnez un nom de conversation (120 caractères maximum).')
        payload = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
        if len(payload.encode('utf-8')) > MAX_PAYLOAD_BYTES:
            raise ValueError('La sauvegarde dépasse la limite de 10 Mo.')
        maintenant = datetime.now(UTC).isoformat()
        with self.connexion() as db:
            if projet is None:
                projet, version = str(uuid4()), 1
                db.execute('INSERT INTO conversations VALUES (%s, %s, %s, %s, %s, %s)',
                           (projet, owner, nom.strip(), payload, version, maintenant))
                return projet, version
            # La condition sur la version empêche d'écraser une sauvegarde plus récente.
            db.execute('UPDATE conversations SET name=%s, payload=%s, version=version+1, updated=%s '
                       'WHERE id=%s AND owner=%s AND version=%s',
                       (nom.strip(), payload, maintenant, projet, owner, version))
            if db.rowcount == 1:
                return projet, version + 1
            db.execute('SELECT 1 FROM conversations WHERE id=%s AND owner=%s', (projet, owner))
            if db.fetchone():
                raise ConflitVersion('Cette conversation a été modifiée ailleurs. Rechargez-la.')
            raise AccesRefuse('Conversation inaccessible.')


    def lire_vecteurs(self, cles):
        """Cache des embeddings : clé = empreinte du modèle et du texte, pas de données d'utilisateur."""
        resultat = {}
        with self.connexion() as db:
            for debut in range(0, len(cles), 500):
                partie = cles[debut:debut + 500]
                db.execute('SELECT cle, vecteur FROM vecteurs WHERE cle IN (' + ', '.join(['%s'] * len(partie)) + ')', partie)
                resultat.update((cle, json.loads(vecteur)) for cle, vecteur in db.fetchall())
        return resultat

    def ecrire_vecteurs(self, vecteurs):
        with self.connexion() as db:
            for cle, vecteur in vecteurs.items():
                db.execute('INSERT INTO vecteurs VALUES (%s, %s) ON CONFLICT (cle) DO NOTHING',
                           (cle, json.dumps(vecteur)))


class _CurseurSqlite:
    def __init__(self, curseur):
        self.curseur = curseur

    def execute(self, sql, params=()):
        self.curseur.execute(sql.replace('%s', '?'), params)

    def fetchone(self):
        return self.curseur.fetchone()

    def fetchall(self):
        return self.curseur.fetchall()

    @property
    def rowcount(self):
        return self.curseur.rowcount


CHAMPS = ('messages',)


def instantane(documents, session):
    return {'format': 1, 'documents': documents, 'state': {k: deepcopy(session[k]) for k in CHAMPS if k in session}}


def valider_instantane(donnees):
    if not isinstance(donnees, dict) or donnees.get('format') != 1 or not isinstance(donnees.get('documents'), dict):
        raise ValueError('Le format de cet espace enregistré n’est pas pris en charge.')
    documents = donnees['documents']
    if any(not isinstance(n, str) or not isinstance(c, str) for n, c in documents.items()):
        raise ValueError('Les fichiers enregistrés sont invalides.')
    importation = fichiers_importes([FichierProjet(n, c.encode('utf-8')) for n, c in documents.items()])
    if len(importation.fichiers) != len(documents):
        raise ValueError('Des fichiers enregistrés ne respectent plus les règles d’import.')
    state = donnees.get('state', {})
    if not isinstance(state, dict):
        raise ValueError('L’historique enregistré est invalide.')  # noqa: TRY004
    messages = state.get('messages', [])
    if not isinstance(messages, list) or any(not isinstance(m, dict) or m.get('role') not in {'user', 'assistant'} or not isinstance(m.get('content'), str) for m in messages):
        raise ValueError('La discussion enregistrée est invalide.')
    return {'documents': documents, 'state': {k: deepcopy(state[k]) for k in CHAMPS if k in state}}
