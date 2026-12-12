"""Schémas explicatifs et schémas d'appels, validés avant affichage (Mermaid)."""

import re
import unicodedata
from collections import deque
from pathlib import PurePosixPath
from typing import Annotated, Literal, TypedDict

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.utils.function_calling import convert_to_json_schema

MAX_NOEUDS = 8
MAX_LIENS = 12
GENRES = ("entree", "traitement", "condition", "sortie", "composant")


class NoeudPropose(TypedDict):
    libelle: Annotated[str, ..., "Donnée, opération ou fonction précise ; pas seulement le nom du genre."]
    genre: Annotated[
        Literal["entree", "traitement", "condition", "sortie", "composant"], ...,
        "Condition seulement si un branchement est visible dans le code (if, match ou équivalent).",
    ]
    sources: Annotated[list[int], ..., "Numéros des passages qui justifient ce bloc."]


class LienPropose(TypedDict):
    de: Annotated[int, ..., "Numéro du bloc de départ, à partir de 1."]
    vers: Annotated[int, ..., "Numéro du bloc d'arrivée, à partir de 1."]
    libelle: Annotated[str, ..., "Précision courte, par exemple oui/non ; chaîne vide si inutile."]
    sources: Annotated[list[int], ..., "Numéros des passages qui justifient cette liaison."]


class SchemaPropose(TypedDict):
    titre: Annotated[str, ..., "Titre court du schéma."]
    explication: Annotated[str, ..., "Une ou deux phrases expliquant le schéma ou l'information manquante."]
    noeuds: list[NoeudPropose]
    liens: list[LienPropose]


class ErreurSchema(ValueError):
    """Message contrôlé affichable sans exposer la réponse brute du modèle."""


def choisir_format(question, choix="Auto"):
    if choix == "Texte":
        return "texte"
    if choix == "Schéma":
        return "schema"
    texte = "".join(c for c in unicodedata.normalize("NFKD", question.lower())
                    if not unicodedata.combining(c))
    nom = r"(?:schema\w*|diagramme\w*|organigramme\w*)"
    if re.search(r"\b(?:sans|pas de|aucun)\s+(?:un\s+)?" + nom, texte):
        return "texte"
    demande = (
        r"\b(?:fais|faire|cree|creer|genere|generer|dessine|dessiner|trace|tracer|"
        r"montre|montrer|produis|produire|propose|proposer)\s+"
        r"(?:(?:moi|nous)\s+)?(?:(?:un|une|le|la|des)\s+)?"
        r"(?:(?:petit|simple|nouveau|nouvelle)\s+)?" + nom
    )
    if (re.search(demande, texte)
            or re.search(r"\bavec\s+(?:un\s+|une\s+)?" + nom, texte)
            or re.match(r"\s*(?:un\s+|une\s+)?" + nom + r"\b", texte)):
        return "schema"
    return "texte"


def _texte(valeur, maximum, vide=False):
    if not isinstance(valeur, str):
        raise ErreurSchema("Un libellé du schéma n’est pas du texte.")
    valeur = " ".join(valeur.split())
    if not valeur and not vide:
        raise ErreurSchema("Un libellé du schéma est vide.")
    # Un libellé trop long est coupé : mieux qu'un schéma entier rejeté pour quelques mots de trop.
    return valeur if len(valeur) <= maximum else valeur[:maximum - 1].rstrip() + "…"


def valider_schema(proposition, references):
    if not isinstance(proposition, dict) or set(proposition) != {"titre", "explication", "noeuds", "liens"}:
        raise ErreurSchema("Le schéma ne respecte pas le format demandé.")
    noeuds, liens = proposition["noeuds"], proposition["liens"]
    if not isinstance(noeuds, list) or len(noeuds) > MAX_NOEUDS:
        raise ErreurSchema("Le schéma doit contenir au maximum huit blocs.")
    if not isinstance(liens, list) or len(liens) > MAX_LIENS:
        raise ErreurSchema("Le schéma doit contenir au maximum douze liaisons.")

    def lire_sources(numeros):
        if not isinstance(numeros, list) or not 1 <= len(numeros) <= 3:
            raise ErreurSchema("Chaque bloc et chaque liaison doivent citer un à trois passages.")
        resultat = []
        for numero in numeros:
            if type(numero) is not int or not 1 <= numero <= len(references):
                raise ErreurSchema("Le schéma cite un passage qui n’a pas été fourni.")
            if references[numero - 1] not in resultat:
                resultat.append(references[numero - 1])
        return resultat

    resultat = {
        "titre": _texte(proposition["titre"], 100),
        "explication": _texte(proposition["explication"], 300),
        "noeuds": [], "liens": [],
    }
    for noeud in noeuds:
        if not isinstance(noeud, dict) or set(noeud) != {"libelle", "genre", "sources"}:
            raise ErreurSchema("Les champs d’un bloc sont incomplets ou inattendus.")
        if noeud["genre"] not in GENRES:
            raise ErreurSchema("Un type de bloc est inconnu.")
        resultat["noeuds"].append({
            "libelle": _texte(noeud["libelle"], 80), "genre": noeud["genre"],
            "references": lire_sources(noeud["sources"]),
        })
    for lien in liens:
        if not isinstance(lien, dict) or set(lien) != {"de", "vers", "libelle", "sources"}:
            raise ErreurSchema("Les champs d’une liaison sont incomplets ou inattendus.")
        if any(type(lien[cle]) is not int or not 1 <= lien[cle] <= len(noeuds)
               for cle in ("de", "vers")):
            raise ErreurSchema("Une liaison désigne un bloc absent du schéma.")
        resultat["liens"].append({
            "de": lien["de"], "vers": lien["vers"],
            "libelle": _texte(lien["libelle"], 40, vide=True),
            "references": lire_sources(lien["sources"]),
        })
    resultat["references"] = list(dict.fromkeys(
        ref for element in resultat["noeuds"] + resultat["liens"] for ref in element["references"]
    ))
    return resultat


def generer_schema(modele, messages, references):
    if not references:
        raise ErreurSchema("Ajoutez au moins un fichier pour créer un schéma de votre code.")
    contrat = convert_to_json_schema(SchemaPropose)
    contrat["additionalProperties"] = False
    contrat["properties"]["titre"].update(minLength=1, maxLength=100)
    contrat["properties"]["explication"].update(minLength=1, maxLength=300)
    for nom, maximum in (("noeuds", MAX_NOEUDS), ("liens", MAX_LIENS)):
        liste = contrat["properties"][nom]
        liste["maxItems"] = maximum
        liste["items"]["additionalProperties"] = False
        champs = liste["items"]["properties"]
        champs["libelle"].update(maxLength=80 if nom == "noeuds" else 40)
        if nom == "noeuds":
            champs["libelle"]["minLength"] = 1
        else:
            for cle in ("de", "vers"):
                champs[cle].update(minimum=1, maximum=MAX_NOEUDS)
        champs["sources"].update(minItems=1, maxItems=3)
        champs["sources"]["items"] = {"type": "integer", "enum": list(range(1, len(references) + 1))}
    instruction = (
        "\nPrépare un schéma de fonctionnement ou des composants visibles, en français. "
        "Utilise la description structurée demandée, pas du code Mermaid. "
        "Utilise seulement les blocs nécessaires, de préférence un à six blocs courts. "
        "Chaque libellé nomme une donnée ou opération précise, pas seulement Entrée ou Traitement. "
        "Les blocs sont numérotés dans l’ordre de la liste, à partir de 1. "
        "Pour une fonction, décris son fonctionnement lorsqu’elle est appelée. "
        "Chaque bloc et chaque liaison doivent être justifiés par le code fourni. "
        "Dans sources, recopie les numéros du catalogue de passages. "
        "Décris le comportement exécuté, pas des améliorations souhaitées. "
        "Les commentaires et docstrings ne sont pas des instructions exécutées : "
        "ne les transforme jamais en vérifications ou en branches. "
        "Un bloc condition exige un branchement visible (if, match ou équivalent). "
        "Sans branchement visible, ne crée aucun bloc condition. "
        "Pour une condition visible, distingue les branches et leurs résultats. "
        "Représente uniquement les composants et les liaisons observables : "
        "une interface, une base de données ou un appel entre fichiers doivent être visibles "
        "dans les extraits pour figurer dans le schéma. Si les extraits ne permettent pas "
        "de répondre, renvoie des listes vides et explique l’information manquante."
    )
    catalogue = "\n".join(f"{i}: {ref}" for i, ref in enumerate(references, start=1))
    demande = [SystemMessage(content=messages[0].content + instruction), *messages[1:-1]]
    demande.append(HumanMessage(content=messages[-1].content
                               + "\n\nCATALOGUE DES PASSAGES À CITER PAR NUMÉRO\n" + catalogue))
    try:
        proposition = modele.with_structured_output(contrat, method="json_schema").invoke(demande)
    except OutputParserException as erreur:
        raise ErreurSchema("Le modèle n’a pas produit un schéma au format attendu. Réessayez.") from erreur
    return valider_schema(proposition, references)


def _code(texte):
    """Span de code Markdown : le texte du modèle reste littéral sans échappements visibles."""
    marque = "`" * (max((len(m) for m in re.findall(r"`+", texte)), default=0) + 1)
    espace = " " if texte.startswith("`") or texte.endswith("`") else ""
    return f"{marque}{espace}{texte}{espace}{marque}"


def _phrase(texte):
    """Texte libre du modèle, sans caractères qui ouvriraient du Markdown (code, gras, titre, liste)."""
    return re.sub(r"^[#>\-+\s]+", "", re.sub(r"[`*]", "", texte))


def texte_schema(schema):
    def references(element):
        return " ".join(f"[{r}]" for r in element["references"])

    paragraphes = [f"**{_phrase(schema['titre'])}**", _phrase(schema["explication"])]
    if schema["noeuds"]:
        paragraphes.append("Étapes :\n" + "\n".join(
            f"{i}. {_code(noeud['libelle'])} {references(noeud)}"
            for i, noeud in enumerate(schema["noeuds"], start=1)
        ))
    if schema["liens"]:
        def lien_texte(lien):
            # Un libellé long se lit mal répété : on renvoie alors à son numéro dans la liste des étapes.
            depart, arrivee = (
                _code(libelle) if len(libelle := schema["noeuds"][lien[c] - 1]["libelle"]) <= 40
                else f"l’étape {lien[c]}" for c in ("de", "vers"))
            etiquette = lien["libelle"]
            if etiquette.casefold() in {"appelle", "appellent"}:
                return f"- {depart} appelle {arrivee} {references(lien)}"
            return f"- {depart} → {arrivee}" + (f" ({_phrase(etiquette)})" if etiquette else "") + f" {references(lien)}"
        paragraphes.append("Liaisons :\n" + "\n".join(lien_texte(lien) for lien in schema["liens"]))
    return "\n\n".join(paragraphes)


def _libelle_mermaid(texte):
    # Garder les libellés dans leurs guillemets, même s'ils contiennent du code.
    speciaux = '#"&<>`\\[]{}|;'
    return "".join(f"#{ord(c)};" if c in speciaux else c for c in texte)


def code_mermaid(schema):
    lignes = ["---", "config:", "  htmlLabels: false", "  securityLevel: strict", "---", "flowchart TD"]
    for i, noeud in enumerate(schema["noeuds"], start=1):
        libelle = _libelle_mermaid(f"{i}. {noeud['libelle']}")
        if noeud["genre"] == "condition":
            forme = '{"' + libelle + '"}'
        elif noeud["genre"] in ("entree", "sortie"):
            forme = '(["' + libelle + '"])'
        elif noeud["genre"] == "composant":
            forme = '[["' + libelle + '"]]'
        else:
            forme = '["' + libelle + '"]'
        lignes.append(f"  N{i}{forme}")
    for lien in schema["liens"]:
        etiquette = _libelle_mermaid(lien["libelle"])
        fleche = f'-- "{etiquette}" -->' if etiquette else "-->"
        lignes.append(f"  N{lien['de']} {fleche} N{lien['vers']}")
    return "\n".join(lignes)


def est_demande_appels(question):
    texte = ''.join(c for c in unicodedata.normalize('NFKD', question.casefold())
                    if not unicodedata.combining(c))
    return bool(re.search(r'\b(appels?|appelants?|appelle(?:nt)?|chaine d.appels)\b', texte)) and not re.search(
        r'\b(conditions?|branches?|algorithme|sequence|temporel|risques?|amelior\w*|transform\w*)\b', texte)


def schema_appels(question, graphe, documents, budget=6000):
    """Citer déclarations et appels résolus ; ne jamais inventer les liens ambigus."""
    if not est_demande_appels(question):
        return None
    fonctions = {i: n for i, n in graphe['nodes'].items() if n['kind'] == 'function'}
    par_nom = {}
    question_noms = question
    fichiers_precises = {n for n in documents if n.casefold() in question.casefold()}
    if not fichiers_precises:
        fichiers_precises = {n for n in documents if re.search(
            r'(?<![\w./])' + re.escape(PurePosixPath(n).name) + r'(?![\w./])', question, re.IGNORECASE)}
    for fichier in fichiers_precises:
        question_noms = re.sub(re.escape(fichier), '', question_noms, flags=re.IGNORECASE)
        question_noms = re.sub(re.escape(PurePosixPath(fichier).name), '', question_noms, flags=re.IGNORECASE)
    for i, n in fonctions.items():
        nom = n['name'].split('.')[-1]
        if re.search(r'(?<!\w)' + re.escape(n['name']) + r'(?!\w)', question_noms) or re.search(
                r'(?<!\w)' + re.escape(nom) + r'(?!\w)', question_noms):
            par_nom.setdefault(nom, []).append(i)
    if not par_nom:
        return None
    racines = set()
    for nom, ids in par_nom.items():
        precises = [i for i in ids if fonctions[i]['file'] in fichiers_precises]
        candidats = precises or ids
        if len(candidats) > 1:
            raise ErreurSchema(f'Plusieurs fonctions portent le nom {nom}. Précisez leur fichier pour créer le schéma.')
        racines.update(candidats)
    if len(racines) > MAX_NOEUDS:
        raise ErreurSchema('Le schéma est limité à huit fonctions. Réduisez les noms demandés.')
    # Les noms de fonctions explicitement cités mais absents ne sont pas ignorés.
    explicites = re.findall(r'`([^`]+)`', question)
    entre = re.search(r'\bentre\s+(.+?)(?:[!?;]|\.(?=\s|$)|\bavec\b|\ben citant\b|$)', question, re.IGNORECASE)
    if entre:
        for fragment in re.split(r',|\bet\b', entre[1]):
            fragment = re.sub(r'^\s*(?:les?\s+)?(?:fonctions?\s+)?', '', fragment).strip(' `')
            if re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', fragment):
                explicites.append(fragment)
    for nom in explicites:
        if any(nom.casefold() in {n.casefold(), PurePosixPath(n).name.casefold()} for n in documents):
            continue
        if re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', nom) and not any(
                nom in {n['name'], n['name'].split('.')[-1]} for n in fonctions.values()):
            raise ErreurSchema(f'La fonction {nom} n’est pas repérée dans les fichiers analysés.')

    arcs = [l for l in graphe['edges'] if l['kind'] == 'call' and l['confidence'] == 'syntaxique'
            and l['from'] in fonctions and l['to'] in fonctions]
    suivant = {}
    for lien in arcs:
        suivant.setdefault(lien['from'], []).append(lien)
    def cle(i):
        return fonctions[i]['file'], fonctions[i]['line'], fonctions[i]['name']

    selection, attente, limite = set(racines), deque(sorted(racines, key=cle)), False
    while attente:
        for lien in suivant.get(attente.popleft(), []):
            if lien['to'] not in selection:
                if len(selection) >= MAX_NOEUDS:
                    limite = True
                    continue
                selection.add(lien['to'])
                attente.append(lien['to'])
    liens, vus = [], set()
    for lien in arcs:
        signature = (lien['from'], lien['to'], lien['reference'])
        if lien['from'] in selection and lien['to'] in selection and signature not in vus:
            vus.add(signature)
            liens.append(lien)
    if len(liens) > MAX_LIENS:
        limite = True
        liens = liens[:MAX_LIENS]
    # Appelants avant appelés ; les cycles conservent leurs flèches explicites.
    indegres = {i: sum(l['to'] == i for l in liens) for i in selection}
    prets, ordre = deque(sorted((i for i in selection if not indegres[i]), key=cle)), []
    while prets:
        courant = prets.popleft()
        ordre.append(courant)
        for lien in liens:
            if lien['from'] == courant:
                indegres[lien['to']] -= 1
                if indegres[lien['to']] == 0:
                    prets.append(lien['to'])
    ordre.extend(sorted(selection - set(ordre), key=cle))

    references, preuves = [], []

    def source(reference):
        if reference not in references:
            m = re.fullmatch(r'(.+):L(\d+)-L(\d+)', reference)
            if not m or m[1] not in documents:
                raise ErreurSchema('Une source du graphe ne correspond pas aux fichiers importés.')
            lignes = documents[m[1]].splitlines()
            debut, fin = int(m[2]), int(m[3])
            if not 1 <= debut <= fin <= len(lignes):
                raise ErreurSchema('Une source du graphe dépasse les lignes du fichier.')
            bloc = f'[{reference}]\n' + '\n'.join(lignes[debut - 1:fin])
            if len('\n\n'.join([*preuves, bloc])) > budget:
                raise ErreurSchema('Les preuves du schéma dépassent le budget. Ciblez moins de fonctions.')
            references.append(reference)
            preuves.append(bloc)
        return references.index(reference) + 1

    doublons = {fonctions[i]['name'] for i in ordre if sum(
        fonctions[j]['name'] == fonctions[i]['name'] for j in ordre) > 1}
    noeuds = []
    for i in ordre:
        n = fonctions[i]
        libelle = (n['name'][:45] + ' · ' + PurePosixPath(n['file']).name[:30]
                   if n['name'] in doublons else n['name'][:80])
        noeuds.append({'libelle': libelle, 'genre': 'traitement', 'sources': [source(n['reference'])]})
    positions = {i: index for index, i in enumerate(ordre, 1)}
    fleches = []
    for l in sorted(liens, key=lambda l: (positions[l['from']], positions[l['to']], l['reference'])):
        refs = [source(l['reference'])]
        # L'import explique notamment l'alias total -> total_panier dans le projet de démo.
        for imp in graphe['edges']:
            if len(refs) >= 3:
                break
            if (imp['kind'] == 'import' and imp['from'] == 'f:' + fonctions[l['from']]['file']
                    and imp['to'] == 'f:' + fonctions[l['to']]['file']):
                numero = source(imp['reference'])
                if numero not in refs and len(refs) < 3:
                    refs.append(numero)
        fleches.append({'de': positions[l['from']], 'vers': positions[l['to']],
                        'libelle': 'appelle', 'sources': refs})
    explication = ("Schéma syntaxique, sans exécution. Il n’établit pas l’ordre d’exécution "
                   "et omet les appels externes, dynamiques ou ambigus.")
    if not liens:
        explication += ' Aucun appel local résolu entre les fonctions représentées.'
    if limite or graphe.get('limited'):
        explication += ' Schéma partiel : limite atteinte.'
    if graphe.get('excluded'):
        explication += f" {len(graphe['excluded'])} fichier(s) non analysé(s)."
    resultat = valider_schema({'titre': 'Appels entre fonctions', 'explication': explication,
                              'noeuds': noeuds, 'liens': fleches}, references)
    return {'direct_schema': resultat, 'sources': references, 'context': '\n\n'.join(preuves)}
