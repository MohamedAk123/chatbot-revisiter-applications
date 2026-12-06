# Architecture actuelle

L’application est un serveur Flask (`src/revisiter/serveur_flask.py`) déployé sur Vercel via
`app.py`. La page du chat (`templates/chat.html`, `public/static/`) appelle une API JSON.

1. `import_fichiers.py` lit les fichiers autorisés (fichiers, dossiers, ZIP, dépôts GitHub
   publics) en conservant les numéros de ligne, et masque les secrets détectés avant
   l’enregistrement. Aucun code importé n’est exécuté.
2. `analyse_code.py` extrait par tree-sitter les déclarations et les appels entre fichiers.
   Ces données permettent des réponses directes, sans modèle : rôle des fichiers,
   inventaire, appelants, calculs simples, schéma des appels.
3. `recherche_passages.py` sélectionne les passages pertinents dans un budget de
   6 000 caractères. Une question précise (nom de fonction ou de fichier) passe par BM25
   seul. Sinon, les 32 meilleurs passages BM25 sont reclassés avec les embeddings Gemini
   (`gemini-embedding-001`, 768 dimensions) : utile quand la question emploie un synonyme
   absent du code. Les vecteurs sont mis en cache dans la base (table `vecteurs`) ; si
   Gemini est indisponible, la recherche reste lexicale. Pas de base vectorielle dédiée.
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
