"""Doubles de test partagés : modèle factice, sans réseau ni clé API."""

import re
from copy import deepcopy

from langchain_core.messages import AIMessage, AIMessageChunk

from revisiter.serveur_flask import DEMO as ATLAS  # noqa: F401 — Projet de démonstration partagé par les tests.


class RecordingModel:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.structured_result = None
        self.structured_schema = None
        self.structured_method = None

    def invoke(self, messages):
        self.calls.append(messages)
        if self.fail:
            raise ConnectionError("Service indisponible pour ce test")
        refs = re.findall(r"\[([^\]\n]+:L\d+-L\d+)\]", messages[-1].content)
        texte = f"Réponse sourcée [{refs[0]}]." if refs else "Réponse générale."
        return AIMessage(content=texte)

    def stream(self, messages):
        yield AIMessageChunk(content=self.invoke(messages).content)

    def with_structured_output(self, schema, *, method):
        self.structured_schema = schema
        self.structured_method = method
        parent = self

        class StructuredRecordingModel:
            def invoke(self, messages):
                parent.invoke(messages)
                if isinstance(parent.structured_result, Exception):
                    raise parent.structured_result
                if parent.structured_result is not None:
                    return deepcopy(parent.structured_result)
                refs = re.findall(r"\[([^\]\n]+:L\d+-L\d+)\]", messages[-1].content)
                resultat = donnees_recommandations(refs[0])
                if "limites" not in parent.structured_schema["properties"]:
                    resultat.pop("limites")
                return resultat

        return StructuredRecordingModel()


def donnees_recommandations(reference="demo.py:L1-L2"):
    return {
        "recommandations": [{
            "titre": "Tester le comportement présenté",
            "justification": "L’extrait présente le calcul du panier.",
            "proposition": "Ajouter des tests sur une liste vide et des prix négatifs.",
            "benefice": "Documenter et préserver les comportements attendus.",
            "priorite": "moyenne",
            "effort": "faible",
            "references": [reference],
        }],
        "limites": "Les autres fichiers et les éventuels tests restent à examiner.",
    }
