"""Point d'entrée Vercel : Vercel cherche un objet WSGI `app` dans app.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from revisiter.serveur_flask import create_app  # Importé après l’ajout de src/ au chemin.

app = create_app()
