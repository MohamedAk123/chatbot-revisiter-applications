# Revisiter · Assistant d’analyse de code

Chatbot en français pour comprendre une application : importer son code, poser des
questions, retrouver les fonctions et leurs appels, avec des réponses qui citent les
lignes exactes du code. Projet académique en binôme.

## Fonctionnalités

- Discussion en flux, historique des conversations, export Markdown.
- Import de fichiers, dossiers, archives ZIP et dépôts GitHub publics.
- Réponses citant les lignes (`[fichier.py:L4-L6]`), citations et calculs vérifiés.
- Réponses directes sans IA quand c’est possible : rôle des fichiers, liste des fonctions,
  appelants, calculs simples, schéma des appels (Mermaid).
- Dictée vocale (transcription Groq Whisper, texte modifiable avant envoi).
- Masquage des secrets détectés dans le code importé.

## Architecture

| Rôle | Service |
|---|---|
| Serveur web | Flask (`src/revisiter/serveur_flask.py`), hébergé sur Vercel |
| Réponses | Groq `openai/gpt-oss-120b`, avec Gemini `gemini-3.5-flash-lite` en secours |
| Dictée | Groq `whisper-large-v3-turbo` |
| Recherche | Lexicale (BM25) reclassée par embeddings Gemini `gemini-embedding-001`, + analyse tree-sitter |
| Conversations | Postgres si `DATABASE_URL` est défini, sinon SQLite local |

```
app.py                    Point d’entrée Vercel
public/static/            CSS et JavaScript du chat
src/revisiter/
  serveur_flask.py        Routes Flask et flux des réponses
  fournisseurs_ia.py      Configuration Groq / Gemini
  import_fichiers.py      Lecture des fichiers, ZIP, GitHub, secrets
  analyse_code.py         Analyse statique : fonctions, appels, rôles, calculs
  recherche_passages.py   Recherche des passages pertinents
  generation_reponse.py   Construction et vérification des réponses
  diagrammes.py           Schémas explicatifs et d’appels
  base_conversations.py   Conversations (Postgres ou SQLite)
  export_markdown.py      Export Markdown
  dictee_vocale.py        Dictée vocale
  templates/chat.html     Page du chat
tests/                    Un fichier de tests par module
```

Pas de comptes : chaque navigateur a un identifiant aléatoire (cookie signé) et ne
voit que ses propres conversations.

## Lancer en local (Windows)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env   # puis renseigner GROQ_API_KEY et/ou GOOGLE_API_KEY
.\.venv\Scripts\python.exe -m flask --app revisiter.serveur_flask run --host 127.0.0.1 --port 8540
```

Ouvrir http://127.0.0.1:8540/. Le bouton **Essayer avec Atlas** charge un exemple.

Les clés sont gratuites : [console.groq.com](https://console.groq.com) et
[aistudio.google.com](https://aistudio.google.com). Les offres gratuites ont des
limites par jour ; quand Groq atteint la sienne, Gemini prend le relais.

## Déployer sur Vercel

1. Pousser le dépôt sur GitHub, puis l’importer sur [vercel.com/new](https://vercel.com/new)
   (Vercel détecte Flask via `app.py`, aucune commande de build).
2. Dans **Settings → Environment Variables**, ajouter :
   - `GROQ_API_KEY` et `GOOGLE_API_KEY`
   - `REVISITER_WEB_SECRET` : une longue chaîne aléatoire (obligatoire)
   - `DATABASE_URL` : une base Postgres gratuite (Neon, via **Storage** dans Vercel).
     Sans elle, les conversations sont perdues à chaque redémarrage du serveur.
3. Redéployer.

Limite Vercel : 4,5 Mo par envoi de fichiers. Pour un projet plus gros, utiliser
l’import d’un dépôt GitHub.

## Tester

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

Les tests utilisent des modèles factices : ils ne nécessitent ni clé ni réseau, et ne
mesurent pas la qualité des réponses du modèle.

Pour un premier essai, importer `examples/demo.py` puis demander :

- « Explique la fonction total_panier et cite les lignes utilisées. »
- « Quel est le résultat de total_panier([10, -3]) ? »
- « Quels contrôles des entrées seraient utiles ? Justifie avec le code. »

## Limites

- Les citations et certains calculs sont vérifiés automatiquement ; le reste des réponses
  du modèle demande une relecture humaine.
- L’analyse syntaxique ne résout pas tous les appels dynamiques.
- Le code importé est envoyé à Groq ou Google pour produire les réponses : n’importer que
  du code dont le partage est autorisé. Le masquage des secrets par motifs peut en manquer.
- L’application déployée est publique : toute personne ayant le lien peut l’utiliser et
  consommer le quota gratuit des clés.
