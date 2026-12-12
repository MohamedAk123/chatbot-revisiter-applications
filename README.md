# Revisiter · Votre code, expliqué ligne par ligne

Revisiter est un assistant en français pour comprendre le code d’une application.
Importez un projet, posez vos questions, et chaque réponse cite le fichier et les lignes
exactes sur lesquelles elle s’appuie. Projet académique réalisé en binôme.

**Essayer en ligne : [revisiter.vercel.app](https://revisiter.vercel.app)** — cliquez sur
**Démo rapide avec Revisiter**, puis envoyez la question proposée : « Que fait ce projet ? ».

## Fonctionnalités

- **Import du code** : fichiers, dossiers, archives ZIP, dépôts GitHub publics et notebooks
  Jupyter (jusqu’à 300 fichiers). Le code importé n’est jamais exécuté. Les PDF sont lus par
  leur texte (citations `[doc.pdf#page3:L1-L4]`) ; les fichiers écartés sont listés avec leur raison.
- **Réponses sourcées** : chaque affirmation renvoie à des lignes précises
  (`[app/panier.py:L1-L2]`), cliquables pour afficher le code cité.
- **Vérifications automatiques** : une réponse qui cite des lignes inexistantes ou contredit
  un calcul vérifiable est refusée.
- **Réponses sans IA quand c’est possible** : rôle de chaque fichier, liste des fonctions,
  appelants d’une fonction, calculs simples, schéma des appels (format Mermaid).
- **Réponse en direct** : le texte s’affiche au fur et à mesure ; le bouton « Arrêter » coupe
  la génération sans rien enregistrer.
- **Dictée vocale** : la question est transcrite, puis modifiable avant l’envoi.
- **Historique** : conversations enregistrées, renommables, supprimables et exportables en
  Markdown ; fichiers retirables d’une conversation.
- **Confidentialité** : pas de compte ; chaque navigateur ne voit que ses propres
  conversations. Les secrets détectés dans le code sont masqués avant l’enregistrement.

## Fonctionnement

Une question suit ce trajet :

1. **Réponse directe** si la question peut être résolue en lisant le code (rôle des fichiers,
   calcul, appels).
2. Sinon, **recherche des passages utiles** : recherche par mots (BM25), puis reclassement
   par le sens (embeddings Gemini) pour les questions vagues.
3. **Rédaction de la réponse** par Groq, avec Gemini en secours automatique.
4. **Vérification** des citations, puis affichage et sauvegarde.

| Rôle | Technologie |
|---|---|
| Serveur | Python, Flask, hébergé sur Vercel |
| Réponses | Groq `openai/gpt-oss-120b`, Gemini `gemini-3.5-flash-lite` en secours |
| Dictée vocale | Groq `whisper-large-v3-turbo` |
| Recherche | BM25 + embeddings Gemini `gemini-embedding-001` |
| Analyse du code | tree-sitter (Python, JavaScript, Java, C#, Go…) |
| Conversations | Postgres (Neon) en ligne, SQLite en local |

## Organisation du projet

```
app.py                    Point d’entrée Vercel
vercel.json               Configuration Vercel (projet Flask)
public/static/            Style, scripts et polices de la page
src/revisiter/
  serveur_flask.py        Adresses de l’application et réponses en flux
  fournisseurs_ia.py      Connexion à Groq et Gemini, relais automatique
  import_fichiers.py      Fichiers, ZIP, GitHub, notebooks, masquage des secrets
  analyse_code.py         Analyse statique : fonctions, appels, rôles, calculs
  recherche_passages.py   Choix des passages transmis au modèle
  generation_reponse.py   Préparation, réception et vérification des réponses
  diagrammes.py           Schémas explicatifs et schémas d’appels
  base_conversations.py   Enregistrement des conversations
  export_markdown.py      Export d’une conversation
  dictee_vocale.py        Transcription de la voix
  templates/chat.html     Page du chat
tests/                    Un fichier de tests par module
docs/                     Architecture et vérifications
examples/demo.py          Petit fichier pour un premier essai
```

## Lancer en local (Windows)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env   # puis renseigner GROQ_API_KEY et/ou GOOGLE_API_KEY
.\.venv\Scripts\python.exe -m flask --app revisiter.serveur_flask run --host 127.0.0.1 --port 8540
```

Ouvrir http://127.0.0.1:8540/. Les clés sont gratuites :
[console.groq.com](https://console.groq.com) et [aistudio.google.com](https://aistudio.google.com).
Les offres gratuites ont des limites par jour ; quand Groq atteint la sienne, Gemini prend le relais.

## Déployer sur Vercel

1. Importer le dépôt sur [vercel.com/new](https://vercel.com/new) : Flask est détecté via
   `app.py`, sans commande de build.
2. Dans **Settings → Environment Variables**, ajouter `GROQ_API_KEY`, `GOOGLE_API_KEY` et
   `REVISITER_WEB_SECRET` (une longue chaîne aléatoire, obligatoire).
3. Dans **Storage**, créer une base **Neon Postgres** et la connecter au projet : la
   variable `DATABASE_URL` est ajoutée automatiquement.
4. Redéployer.

## Tester

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

Les tests utilisent des modèles factices : ils ne demandent ni clé ni réseau, et vérifient
le fonctionnement de l’application, pas la qualité des réponses du modèle. Ils sont lancés
automatiquement par GitHub Actions à chaque envoi.

Pour un essai avec vos propres fichiers, importez `examples/demo.py` puis demandez par
exemple « Explique la fonction total_panier » ou « Quels contrôles des entrées seraient utiles ? ».

## Limites

- Les citations et certains calculs sont vérifiés automatiquement ; le reste des réponses
  demande une relecture, comme toute réponse d’IA.
- L’analyse syntaxique ne résout pas tous les appels dynamiques.
- Le code importé est envoyé à Groq ou Google pour produire les réponses : n’importez que du
  code que vous avez le droit de partager. Le masquage des secrets par motifs peut en manquer.
- Formats : code, notebooks (sorties retirées), Markdown, configuration, Dockerfile, Makefile,
  LICENSE, `.gitignore`, `.github/` et PDF avec texte (50 pages, 4 Mo). Sont écartés : PDF
  scannés ou chiffrés, images, Word, `.env`, fichiers de plus de 512 Ko (texte extrait ou
  notebook nettoyé inclus). Encodages lus : UTF-8, UTF-16 avec BOM, sinon cp1252/latin-1.
- Sur Vercel, un envoi de fichiers est limité à 4,5 Mo ; pour un projet plus gros, utilisez
  l’import d’un dépôt GitHub.
- L’application en ligne est publique : toute personne ayant le lien consomme le quota
  gratuit des clés.
