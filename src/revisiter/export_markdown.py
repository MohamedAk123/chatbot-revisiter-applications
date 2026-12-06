"""Compte rendu Markdown de la session courante, sans nouvel appel au modèle."""

import re
from datetime import UTC, datetime

from revisiter.diagrammes import code_mermaid


def _bloc(texte):
    """Conserver le texte exact, même s'il contient déjà des blocs de code."""
    maximum = max((len(m.group()) for m in re.finditer(r"`+", texte)), default=0)
    cloture = "`" * max(3, maximum + 1)
    return f"{cloture}text\n{texte}\n{cloture}"


def _references(sources):
    if not sources:
        return "Références : aucune."
    return "Références :\n\n" + _bloc("\n".join(sources))


def generer_compte_rendu(nom_projet, fichiers, messages):
    """Exporter uniquement les champs lisibles de l'activité en mémoire.

    Les objets du modèle, les paramètres de connexion et les contextes bruts ne
    sont pas sérialisés. Le texte d'une réponse peut lui-même contenir du code.
    L'export n'est pas un fichier de sauvegarde permettant de reprendre la session.
    """
    blocs = [
        "# Compte rendu — Revisiter une application",
        "Projet :\n\n" + _bloc(nom_projet.strip() or "non renseigné"),
        "Exporté le " + datetime.now(UTC).strftime("%Y-%m-%d à %H:%M:%S UTC"),
        "Ce document décrit l’état actuel de la session. Les réponses sont à examiner.",
        "## Fichiers importés",
        _bloc("\n".join(sorted(set(fichiers)))) if fichiers else "Aucun fichier importé.",
    ]
    blocs.append("## Discussion")
    if not messages:
        blocs.append("Aucun message dans la discussion actuelle.")
    for numero, message in enumerate(messages, start=1):
        role = {"user": "Utilisateur", "assistant": "Assistant"}[message["role"]]
        blocs.extend([
            f"### Message {numero} — {role}", _bloc(message["content"]),
        ])
        if message["role"] == "assistant":
            blocs.append(_references(message.get("sources", [])))
            schema = message.get("schema")
            if schema and schema["noeuds"]:
                blocs.append("**Schéma explicatif :**\n\n```mermaid\n" + code_mermaid(schema) + "\n```")
                blocs.append(_references(schema["references"]))
    return "\n\n".join(blocs) + "\n"
