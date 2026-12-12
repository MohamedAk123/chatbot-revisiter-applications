# Vérification

La suite de tests (212 tests, environ 5 à 10 secondes) couvre l’import (dont PDF et notebooks), le masquage des
secrets, l’analyse statique, la recherche, les citations, les contrôles de preuves,
les schémas, le stockage (y compris l’isolement entre navigateurs et les conflits de
version), l’export, la dictée et les routes Flask (flux, arrêt, erreurs du fournisseur).

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

Les tests utilisent des modèles factices : ils ne mesurent ni la qualité des réponses
de Groq ou Gemini, ni la précision de la transcription.

Vérifications manuelles effectuées le 6 décembre 2026 :

- Questions réelles sur le projet de démo avec Groq : réponse en flux, citations vérifiées.
- Bascule automatique vers Gemini quand le modèle Groq est indisponible.
- Module de stockage testé sur un vrai serveur Postgres local.
- Recherche sémantique : question « paiement par carte » sur un projet où le code dit
  `checkout` → bon fichier en tête (méthode hybride) ; 2e question servie par le cache.

- Transcription par Groq Whisper d’une question française synthétisée par Windows (voix Hortense) : texte correct.

Non vérifié : un vrai microphone dans le navigateur.
