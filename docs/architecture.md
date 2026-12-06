# Architecture actuelle

L’application est un serveur Flask (`src/revisiter/serveur_flask.py`) déployé sur Vercel via
`app.py`. La page du chat (`templates/chat.html`, `public/static/`) appelle une API JSON.

1. `import_fichiers.py` lit les fichiers autorisés (fichiers, dossiers, ZIP, dépôts GitHub
   publics) en conservant les numéros de ligne, et masque les secrets détectés avant
   l’enregistrement. Aucun code importé n’est exécuté.
2. `analyse_code.py` extrait par tree-sitter les déclarations et les appels entre fichiers.
   Ces données permettent des réponses directes, sans modèle : rôle des fichiers,
   inventaire, appelants, calculs simples, schéma des appels.
3. `recherche_passages.py` sélectionne les passages pertinents (BM25 lexical) dans un budget
   de 6 000 caractères. Il n’y a pas de modèle d’embedding.
4. `generation_reponse.py` envoie la question, l’historique récent et les passages au modèle,
   transmet la réponse en flux, puis vérifie les citations (`[fichier:Lx-Ly]`) et
   certaines affirmations calculables. Une réponse contredite n’est pas enregistrée.
5. `fournisseurs_ia.py` configure Groq (`openai/gpt-oss-120b`) avec Gemini (`gemini-3.5-flash-lite`)
   en secours automatique, via LangChain.
6. `base_conversations.py` enregistre les conversations dans Postgres (`DATABASE_URL`) ou, en local,
   dans SQLite. Chaque navigateur a un identifiant aléatoire dans un cookie signé ;
   il n’y a pas de comptes.
7. `dictee_vocale.py` vérifie l’enregistrement WAV puis le transcrit avec Groq Whisper ;
   le texte reste modifiable avant l’envoi.

Tout se passe dans la requête HTTP : si l’utilisateur arrête la génération, la
connexion est coupée et rien n’est enregistré. Une réponse est limitée à 60 secondes.
