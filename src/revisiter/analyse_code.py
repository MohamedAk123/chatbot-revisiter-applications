"""Analyse statique du code : déclarations, appels entre fichiers, rôles et calculs simples.

Aucune importation ni exécution du code analysé.
"""

import ast
import json
import math
import re
from collections import defaultdict, deque
from pathlib import Path, PurePosixPath

from revisiter.import_fichiers import _extraire_sections

LANGAGES = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "tsx",
    ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp",
    ".hpp": "cpp", ".cs": "csharp", ".go": "go", ".rs": "rust", ".php": "php",
    ".rb": "ruby", ".kt": "kotlin", ".swift": "swift", ".json": "json",
}
FONCTIONS = {"function_definition", "function_declaration", "method_declaration",
             "method_definition", "function_item", "method", "constructor_declaration"}
CLASSES = {"class_definition", "class_declaration", "class_specifier", "struct_item",
           "struct_specifier", "interface_declaration", "trait_item", "enum_declaration"}


def _signature(noeud, donnees):
    feuilles, pile = [], [noeud]
    while pile:
        courant = pile.pop()
        if "comment" in courant.type:
            continue
        if courant.children:
            pile.extend(reversed(courant.children))
        else:
            feuilles.append(donnees[courant.start_byte:courant.end_byte].decode("utf-8"))
    return json.dumps(feuilles, ensure_ascii=False)


def analyser_structure(nom, contenu):
    langage = LANGAGES.get(Path(nom).suffix.lower())
    resultat = {"language": langage, "status": "unsupported", "symbols": [], "calls": []}
    if not langage:
        return resultat
    lignes = contenu.splitlines()
    try:
        if langage == "python":
            racine = ast.parse(contenu)
            pile = [(racine, "")]
            while pile:
                noeud, prefixe = pile.pop()
                if isinstance(noeud, ast.Call) and isinstance(noeud.func, (ast.Name, ast.Attribute)):
                    cible = noeud.func.id if isinstance(noeud.func, ast.Name) else noeud.func.attr
                    debut, fin = noeud.func.lineno, noeud.func.end_lineno
                    resultat["calls"].append({"name": cible, "line": debut,
                        "reference": f"{nom}:L{debut}-L{fin}", "header": "\n".join(lignes[debut - 1:fin])})
                if isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    nom_symbole = prefixe + noeud.name
                    ligne = noeud.lineno
                    resultat["symbols"].append({
                        "name": nom_symbole, "kind": "class" if isinstance(noeud, ast.ClassDef) else "function",
                        "line": ligne, "end_line": noeud.end_lineno,
                        "reference": f"{nom}:L{ligne}-L{ligne}", "header": lignes[ligne - 1],
                        "signature": ast.dump(noeud.args, include_attributes=False)
                        if isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)) else "class",
                    })
                    prefixe = nom_symbole + "."
                pile.extend((enfant, prefixe) for enfant in reversed(list(ast.iter_child_nodes(noeud))))
        else:
            try:
                from tree_sitter_language_pack import get_parser
            except ImportError:
                return {**resultat, "status": "unavailable"}
            parseur = get_parser(langage)
            donnees = contenu.encode("utf-8")
            arbre = parseur.parse(donnees)
            if arbre.root_node.has_error:
                return {**resultat, "status": "error"}
            pile = [arbre.root_node]
            visites = 0
            while pile:
                noeud = pile.pop()
                visites += 1
                if visites > 100_000:
                    return {**resultat, "status": "limit", "symbols": []}
                genre = "function" if noeud.type in FONCTIONS else "class" if noeud.type in CLASSES else None
                if noeud.type in {"call_expression", "method_invocation", "invocation_expression", "function_call_expression", "call"}:
                    fonction = noeud.child_by_field_name("function") or noeud.child_by_field_name("name") or noeud.child_by_field_name("method")
                    if fonction:
                        cible = donnees[fonction.start_byte:fonction.end_byte].decode("utf-8")
                        debut, fin = fonction.start_point.row + 1, fonction.end_point.row + 1
                        resultat["calls"].append({"name": cible, "line": debut,
                            "reference": f"{nom}:L{debut}-L{fin}", "header": "\n".join(lignes[debut - 1:fin])})
                if noeud.type == "variable_declarator":
                    valeur = noeud.child_by_field_name("value")
                    if valeur and valeur.type in {"arrow_function", "function_expression"}:
                        genre = "function"
                nom_noeud = noeud.child_by_field_name("name")
                if genre and nom_noeud is None:
                    declarateur = noeud.child_by_field_name("declarator")
                    if declarateur:
                        nom_noeud = declarateur.child_by_field_name("declarator")
                if genre and nom_noeud:
                    nom_symbole = donnees[nom_noeud.start_byte:nom_noeud.end_byte].decode("utf-8")
                    ligne = nom_noeud.start_point.row + 1
                    params = noeud.child_by_field_name("parameters")
                    if params is None and noeud.type == "variable_declarator":
                        valeur = noeud.child_by_field_name("value")
                        if valeur:
                            params = valeur.child_by_field_name("parameters")
                    if params is None:
                        declarateur = noeud.child_by_field_name("declarator")
                        if declarateur:
                            params = declarateur.child_by_field_name("parameters")
                    signature = _signature(params, donnees) if params else genre
                    resultat["symbols"].append({"name": nom_symbole, "kind": genre, "line": ligne,
                        "end_line": noeud.end_point.row + 1, "reference": f"{nom}:L{ligne}-L{ligne}",
                        "header": lignes[ligne - 1], "signature": signature})
                pile.extend(reversed(noeud.named_children))
    except (ImportError, OSError):
        return {**resultat, "status": "unavailable", "symbols": [], "calls": []}
    except (SyntaxError, RecursionError, ValueError, LookupError, RuntimeError):
        return {**resultat, "status": "error", "symbols": []}
    resultat["status"] = "ok"
    return resultat


def inventaire(documents, genre="function", maximum=80, budget=6000, analyses=None):
    symboles, nombre_analyses, exclus = [], 0, []
    for nom, contenu in sorted(documents.items()):
        analyse = analyses[nom] if analyses and nom in analyses else analyser_structure(nom, contenu)
        if analyse["status"] != "ok":
            exclus.append(nom)
            continue
        nombre_analyses += 1
        symboles.extend(s for s in analyse["symbols"] if s["kind"] == genre)
    affiches, taille = [], 0
    for symbole in symboles:
        cout = len(symbole["reference"]) + len(symbole["header"]) + 6
        if taille + cout <= budget and len(affiches) < maximum:
            affiches.append(symbole)
            taille += cout
    nom_genre = "classes" if genre == "class" else "fonctions"
    texte = f"{len(symboles)} {nom_genre} déclarées dans le projet :\n\n"
    texte += "\n".join(f"- `{s['name']}` [{s['reference']}]" for s in affiches)
    if not symboles:
        texte += "Aucune déclaration de ce type repérée dans les fichiers analysés."
    if len(affiches) < len(symboles):
        texte += f"\n\nAffichage de {len(affiches)}/{len(symboles)} déclarations."
    texte += _mention_non_lus(exclus)
    contexte = "\n\n".join(f"[{s['reference']}]\n{s['header']}" for s in affiches)
    return texte, [s["reference"] for s in affiches], contexte


DOCUMENTATION = {".md", ".mdx", ".txt", ".rst"}


def _mention_non_lus(noms):
    """Fichiers illisibles pour l'analyse rapide ; notebooks et PDF sont lus par le modèle, pas par elle."""
    autres = [n for n in noms if Path(n).suffix.lower() not in DOCUMENTATION | {".ipynb", ".pdf"}]
    texte = ""
    if autres:
        texte += "\n\nFichiers non lus (format ou syntaxe) : " + ", ".join(autres)
    if any(Path(n).suffix.lower() in {".ipynb", ".pdf"} for n in noms):
        texte += ("\n\nLes notebooks et PDF ne sont pas couverts par cette réponse rapide : "
                  "posez la question en texte libre.")
    return texte


def appels_nommes(documents, cible, budget=6000, analyses=None, graphe=None):
    """Appelants de `cible` : le graphe résout les alias d'import ; à défaut, recherche par nom."""
    graphe = graphe or construire_relations(documents, analyses)
    noeuds, occurrences, taille = graphe["nodes"], {}, 0

    def ajouter(reference, appelant, incertain):
        nonlocal taille
        fichier, ligne = reference.rsplit(":L", 1)[0], int(reference.rsplit(":L", 1)[1].split("-")[0])
        code = documents[fichier].splitlines()[ligne - 1].strip()
        if reference in occurrences or taille + len(code) + len(reference) + 6 > budget:
            return
        taille += len(code) + len(reference) + 6
        occurrences[reference] = (fichier, appelant, code, incertain)

    for lien in graphe["edges"]:
        if lien["kind"] == "call" and noeuds[lien["to"]]["name"].split(".")[-1] == cible:
            appelant = noeuds[lien["from"]]
            ajouter(lien["reference"], None if appelant["kind"] == "file" else appelant["name"],
                    lien["confidence"] == "possible")
    if not occurrences:  # Fonction externe (ex. `sum`) : absente du graphe, cherchée par nom d'appel.
        for nom, code in sorted(documents.items()):
            analyse = analyses[nom] if analyses and nom in analyses else analyser_structure(nom, code)
            for appel in analyse.get("calls", []) if analyse["status"] == "ok" else []:
                if re.search(r"(?<!\w)" + re.escape(cible) + r"(?!\w)", appel["name"]):
                    ajouter(appel["reference"], None, False)
    if occurrences:
        n = len(occurrences)
        texte = f"`{cible}` est appelée à {n} endroit{'s' if n > 1 else ''} :\n\n"
        texte += "\n".join(
            f"- {_code(fichier)}" + (f", dans {_code(appelant)}" if appelant else "")
            + f" : {_code(code)} [{reference}]" + (" (même nom, lien non certain)" if incertain else "")
            for reference, (fichier, appelant, code, incertain) in occurrences.items())
    else:
        texte = f"Aucun appel à `{cible}` trouvé dans les fichiers importés."
    texte += _mention_non_lus(graphe["excluded"])
    contexte = "\n\n".join(f"[{r}]\n{c}" for r, (_, _, c, _) in occurrences.items())
    return texte, list(occurrences), contexte


MAX_SYMBOLS = 3000
MAX_EDGES = 10000


def _module(nom):
    return str(PurePosixPath(nom).with_suffix('')).replace('/', '.').removesuffix('.__init__')


def construire_relations(documents, analyses=None):
    analyses = analyses or {n: analyser_structure(n, c) for n, c in documents.items()}
    noeuds, liens, exclus = {}, [], []
    par_nom, par_fichier = defaultdict(list), defaultdict(list)
    modules = {_module(n): n for n in documents}

    def resoudre_module(module):
        if module in modules:
            return modules[module]
        candidats = [f for m, f in modules.items() if m.endswith('.' + module)]
        return candidats[0] if len(candidats) == 1 else None
    for nom, analyse in sorted(analyses.items()):
        noeuds['f:' + nom] = {'id': 'f:' + nom, 'file': nom, 'name': nom, 'kind': 'file', 'reference': f'{nom}:L1-L1'}
        if analyse['status'] != 'ok':
            exclus.append(nom)
            continue
        for s in analyse['symbols']:
            if len(noeuds) >= MAX_SYMBOLS:
                break
            identifiant = f"s:{nom}:{s['name']}:{s['line']}"
            noeud = {**s, 'file': nom, 'id': identifiant}
            noeuds[identifiant] = noeud
            par_nom[s['name'].split('.')[-1]].append(noeud)
            par_fichier[nom].append(noeud)
    for nom, symboles in par_fichier.items():
        for symbole in symboles:
            classes = [s for s in symboles if s['kind'] == 'class' and s['id'] != symbole['id']
                and s['line'] <= symbole['line'] and s.get('end_line', s['line']) >= symbole.get('end_line', symbole['line'])
                and (symbole['kind'] != 'class' or (s['line'], s.get('end_line')) != (symbole['line'], symbole.get('end_line')))]
            classes.sort(key=lambda s: s.get('end_line', s['line']) - s['line'])
            # Deux classes sur les mêmes lignes ne suffisent pas à attribuer une méthode.
            unique = classes and (len(classes) == 1 or classes[0].get('end_line', 0) - classes[0]['line'] < classes[1].get('end_line', 0) - classes[1]['line'])
            parent = classes[0]['id'] if unique else 'f:' + nom
            liens.append({'from': parent, 'to': symbole['id'], 'kind': 'contains', 'confidence': 'syntaxique', 'reference': symbole['reference']})
    for nom, code in documents.items():
        analyse = analyses.get(nom, {})
        if analyse.get('status') != 'ok':
            continue
        alias, imports = {}, set()
        if nom.endswith(('.py', '.pyi')):
            racine = ast.parse(code)
            package = _module(nom).split('.') if PurePosixPath(nom).stem == '__init__' else _module(nom).split('.')[:-1]
            for item in ast.walk(racine):
                if isinstance(item, ast.ImportFrom):
                    base = package[:len(package) - item.level + 1] if item.level else []
                    module = '.'.join(base + ([item.module] if item.module else []))
                    for a in item.names:
                        cible_fichier = resoudre_module(module)
                        cible_module = resoudre_module(module + '.' + a.name)
                        alias[a.asname or a.name] = (cible_module or cible_fichier, None if cible_module else a.name)
                        if cible_module or cible_fichier:
                            imports.add((cible_module or cible_fichier, item.lineno))
                elif isinstance(item, ast.Import):
                    for a in item.names:
                        cible = resoudre_module(a.name)
                        if cible:
                            alias[a.asname or a.name] = (cible, None)
                            imports.add((cible, item.lineno))
            appels = []
            for item in ast.walk(racine):
                if isinstance(item, ast.Call):
                    fonction = ast.unparse(item.func)
                    if re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', fonction):
                        appels.append((fonction, item.lineno))
        else:
            appels = [(a['name'], a['line']) for a in analyse.get('calls', [])]
            # Résolution bornée des imports relatifs JS/TS ; les autres liens restent des candidats.
            for item in re.finditer(r'\bimport\s+\{([^}]+)\}\s+from\s*[\'"]([^\'"]+)[\'"]', code):
                chemin = item[2]
                if not chemin.startswith('.'):
                    continue
                parties = list(PurePosixPath(nom).parent.parts)
                for p in chemin.split('/'):
                    if p == '..' and parties:
                        parties.pop()
                    elif p not in {'.', '..', ''}:
                        parties.append(p)
                base = '/'.join(parties)
                candidats = [base, base + '.ts', base + '.tsx', base + '.js', base + '/index.ts', base + '/index.js']
                cibles = [p for p in candidats if p in documents]
                if len(cibles) == 1:
                    for membre in item[1].split(','):
                        noms = re.split(r'\s+as\s+', membre.strip())
                        if all(re.fullmatch(r'[A-Za-z_]\w*', n) for n in noms):
                            alias[noms[-1]] = (cibles[0], noms[0])
                    imports.add((cibles[0], code.count('\n', 0, item.start()) + 1))
        for cible, ligne in sorted(imports):
            liens.append({'from': 'f:' + nom, 'to': 'f:' + cible, 'kind': 'import', 'confidence': 'syntaxique',
                          'reference': f'{nom}:L{ligne}-L{ligne}'})
        for appel, ligne in appels:
            dernier = re.split(r'\.|::|->', appel)[-1]
            locaux = [s for s in par_fichier[nom] if s['kind'] == 'function' and s['line'] <= ligne <= s['end_line']]
            parent = min(locaux, key=lambda s: s['end_line'] - s['line'])['id'] if locaux else 'f:' + nom
            premier = appel.split('.')[0]
            confiance = 'possible'
            if premier in alias and alias[premier][0]:
                fichier, membre = alias[premier]
                cible_nom = membre if '.' not in appel and membre else dernier
                cibles = [s for s in par_fichier[fichier] if s['name'].split('.')[-1] == cible_nom]
                confiance = 'syntaxique'
            else:
                cibles = [s for s in par_fichier[nom] if s['kind'] == 'function' and s['name'].split('.')[-1] == dernier]
                if len(cibles) == 1 and ('.' not in appel or appel.startswith(('self.', 'this.'))):
                    confiance = 'syntaxique'
                else:
                    cibles = par_nom.get(dernier, [])
            for cible in cibles[:5]:
                if len(liens) >= MAX_EDGES:
                    break
                liens.append({'from': parent, 'to': cible['id'], 'kind': 'call', 'confidence': confiance,
                              'reference': f'{nom}:L{ligne}-L{ligne}'})
    return {'nodes': noeuds, 'edges': liens[:MAX_EDGES], 'excluded': exclus,
            'limited': len(noeuds) >= MAX_SYMBOLS or len(liens) >= MAX_EDGES}


def analyser_impact(graphe, cible, *, profondeur=4):
    if cible not in graphe['nodes']:
        raise ValueError('Élément absent de la cartographie.')
    inverses = defaultdict(list)
    for lien in graphe['edges']:
        if lien['kind'] == 'call':
            inverses[lien['to']].append(lien)
    racines, attente = {cible}, [cible]
    if graphe['nodes'][cible]['kind'] in {'file', 'class'}:
        while attente and len(racines) < MAX_SYMBOLS:
            courant = attente.pop()
            for lien in graphe['edges']:
                if lien['kind'] == 'contains' and lien['from'] == courant and lien['to'] not in racines:
                    racines.add(lien['to'])
                    attente.append(lien['to'])
    file = deque((n, 0, False) for n in racines)
    visites, touches = {(n, False) for n in racines}, []
    while file and len(touches) < 300:
        courant, distance, possible = file.popleft()
        if distance >= profondeur:
            continue
        for lien in inverses[courant]:
            incertain = possible or lien['confidence'] == 'possible'
            identifiant = (lien['from'], incertain)
            if identifiant in visites:
                continue
            visites.add(identifiant)
            touches.append({**graphe['nodes'][lien['from']], 'distance': distance + 1,
                            'confidence': 'possible' if incertain else 'syntaxique', 'call_reference': lien['reference']})
            file.append((lien['from'], distance + 1, incertain))
    fichier = graphe['nodes'][cible]['file']
    importateurs = [l for l in graphe['edges'] if l['kind'] == 'import' and l['to'] == 'f:' + fichier]
    return {'target': graphe['nodes'][cible], 'callers': touches, 'importers': importateurs,
            'files': sorted({n['file'] for n in touches}),
            'limits': 'Résolution syntaxique, sans exécution. Les alias réaffectés, appels dynamiques, types et chemins d’exécution restent à vérifier. Parcours limité à quatre niveaux.'}


def texte_impact(resultat):
    cible = resultat['target']
    appelants, imports = resultat['callers'], resultat['importers']
    if not appelants and not imports:
        return (f"Modifier `{cible['name']}` [{cible['reference']}] ne touche aucun autre code repéré "
                "dans les fichiers importés (les appels dynamiques ne sont pas détectés).")
    lignes = [f"Modifier `{cible['name']}` [{cible['reference']}] peut toucher :", ""]
    for appel in appelants:
        lien = "l’appelle directement" if appel['distance'] == 1 else f"l’appelle indirectement (niveau {appel['distance']})"
        incertain = " — même nom, lien non certain" if appel['confidence'] == 'possible' else ""
        lignes.append(f"- `{appel['name']}` ({appel['file']}), qui {lien} [{appel['call_reference']}]{incertain}")
    for lien in imports:
        lignes.append(f"- l’import de son fichier dans {lien['from'][2:]} [{lien['reference']}]")
    return '\n'.join(lignes) + "\n\nÀ revoir et retester après la modification."


def schema_relations(graphe, cible=None):
    """DOT produit uniquement depuis des nœuds bornés, avec chaînes échappées."""
    import json

    liens = graphe['edges']
    if cible:
        voisins = {cible}
        for lien in liens:
            if cible in {lien['from'], lien['to']}:
                voisins.update((lien['from'], lien['to']))
        liens = [l for l in liens if l['from'] in voisins and l['to'] in voisins]
    liens = liens[:100]
    ids = list(dict.fromkeys(n for l in liens for n in (l['from'], l['to'])))[:60]
    codes = {identifiant: 'n' + str(i) for i, identifiant in enumerate(ids)}
    sortie = ['digraph G {', 'rankdir=LR; node [shape=box, style=rounded];']
    for identifiant in ids:
        noeud = graphe['nodes'][identifiant]
        sortie.append(codes[identifiant] + ' [label=' + json.dumps(noeud['name'][:100], ensure_ascii=False) + '];')
    for lien in liens:
        if lien['from'] in codes and lien['to'] in codes:
            style = 'dashed' if lien['confidence'] == 'possible' else 'solid'
            sortie.append(f"{codes[lien['from']]} -> {codes[lien['to']]} [label=\"{lien['kind']}\", style={style}];")
    return '\n'.join(sortie + ['}'])


def est_demande_roles(question):
    """Réserver le raccourci aux descriptions de fichiers, sans demande composée."""
    if not re.search(r"\bfichiers?\b", question):
        return False
    if re.search(
        r"\b(pourquoi|comment|risqu\w*|problemes?|erreurs?|amelior\w*|corrig\w*|"
        r"modifi\w*|chang\w*|transform\w*|tests?|securit\w*|metier|architecture|"
        r"performances?|fonctions?|methodes?|classes?)\b",
        question,
    ):
        return False
    return bool(re.search(r"\b(roles?|utilite|responsabilites?|sert|servent)\b", question))


def _code(texte):
    """Un fragment littéral, y compris s'il contient des accents graves."""
    marque = "`" * (max((len(m) for m in re.findall(r"`+", texte)), default=0) + 1)
    # Les espaces ne servent que si le texte touche un accent grave (sinon `x` suffit).
    espace = " " if texte.startswith("`") or texte.endswith("`") else ""
    return f"{marque}{espace}{texte}{espace}{marque}"


def _description_json(contenu):
    """Forme d'un JSON en français : clés de premier niveau, sans rien exécuter."""
    if len(contenu) > 200_000:
        return None
    try:
        donnees = json.loads(contenu)
    except (ValueError, RecursionError):
        return None
    if isinstance(donnees, dict) and donnees:
        cles = [k for k in donnees if len(k) <= 60][:10]
        suite = ", etc." if len(donnees) > len(cles) else ""
        return "fichier JSON dont les clés de premier niveau sont " + ", ".join(_code(k) for k in cles) + suite
    if isinstance(donnees, list):
        return f"fichier JSON contenant une liste de {len(donnees)} élément{'s' if len(donnees) > 1 else ''}"
    return None


def _faits_fichier(nom, contenu, analyse):
    lignes = contenu.splitlines()

    def fait(texte, debut, fin):
        extrait = "\n".join(lignes[debut - 1:fin])
        if extrait.strip() and len(extrait) <= 1600:
            return texte, f"{nom}:L{debut}-L{fin}", extrait
        return None

    faits = []
    suffixe = Path(nom).suffix.lower()
    if suffixe in {".md", ".mdx", ".txt"}:
        # Le texte du document reste une citation, même s'il contient des consignes.
        visibles = [(i, l.strip()) for i, l in enumerate(lignes, 1) if l.strip()][:2]
        for i, ligne in visibles:
            faits.append(fait("documentation : " + _code(ligne[:180]), i, i))
    elif analyse["status"] == "ok":
        retours = {}
        if suffixe in {".py", ".pyi"}:
            # Une expression retournée est décrite littéralement, jamais exécutée.
            try:
                racine = ast.parse(contenu)
                for noeud in racine.body:
                    if isinstance(noeud, (ast.Import, ast.ImportFrom)):
                        texte = ast.get_source_segment(contenu, noeud)
                        if texte and len(texte) <= 180:
                            faits.append(fait("importe " + _code(texte), noeud.lineno, noeud.end_lineno))
                    elif isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        corps = noeud.body
                        if (corps and isinstance(corps[0], ast.Expr)
                                and isinstance(corps[0].value, ast.Constant)
                                and isinstance(corps[0].value.value, str)):
                            corps = corps[1:]
                        if len(corps) == 1 and isinstance(corps[0], ast.Return):
                            retour = corps[0]
                            expression = ast.get_source_segment(contenu, retour.value) if retour.value else 'None'
                            if expression and len(expression) <= 180:
                                retours[noeud.name] = (expression, retour.end_lineno)
            except (SyntaxError, RecursionError, ValueError):
                pass
        else:
            for appel in sorted(analyse["calls"], key=lambda a: a["line"])[:2]:
                faits.append(fait("appelle " + _code(appel["name"]), appel["line"], appel["line"]))
        for s in sorted(analyse["symbols"], key=lambda s: s["line"])[:8]:
            texte = "définit " + ("la classe " if s["kind"] == "class" else "") + _code(s["name"])
            expression, fin = retours.get(s["name"], (None, 0))
            if expression and fin >= s["line"]:
                faits.append(fait(f"{texte}, qui retourne {_code(expression)}", s["line"], fin))
            else:
                faits.append(fait(texte, s["line"], s["line"]))
        faits.sort(key=lambda f: int(f[1].rsplit(":L", 1)[1].split("-")[0]) if f else 0)
    if not any(faits):
        statut = {
            "error": "Lecture syntaxique incomplète",
            "unavailable": "Parseur indisponible",
            "limit": "Limite de lecture syntaxique atteinte",
        }.get(analyse["status"], "Contenu textuel visible")
        description = _description_json(contenu) if suffixe == ".json" else None
        if description:
            for fin in (len(lignes), 30, 15, 8, 3, 1):
                resume = fait(description, 1, min(fin, len(lignes)))
                if resume:
                    faits.append(resume)
                    break
        if not any(faits):
            # Une ligne de ponctuation seule (« { », « --- ») ne dit rien : prendre la première ligne utile.
            for i, ligne in enumerate(lignes, 1):
                if re.search(r"\w", ligne) and len(ligne) <= 1600:
                    faits.append(fait(statut + " : " + _code(ligne.strip()[:180]), i, i))
                    break
    return [f for f in faits if f]


def roles_fichiers(documents, question, budget=6000, analyses=None):
    """Retourner texte, références et preuves bornées ; signaler toute omission."""
    cibles = {n: c for n, c in documents.items() if n.casefold() in question.casefold()}
    if not cibles:
        cibles = {n: c for n, c in documents.items() if re.search(
            r"(?<![\w./])" + re.escape(Path(n).name) + r"(?![\w./])", question, re.IGNORECASE)}
    selection = cibles or documents
    paragraphes, sources, preuves, representes = [], [], {}, []
    for nom, contenu in sorted(selection.items()):
        if nom.lower().endswith((".ipynb", ".pdf")):
            faits = []
            for source, genre, texte in _extraire_sections(nom, contenu)[:4]:
                lignes = texte.splitlines()
                if lignes and len(lignes[0]) <= 1600:
                    debut = (f"PDF, {source.rsplit('#', 1)[-1].replace('page', 'page ')}" if genre == "page"
                             else f"Notebook Jupyter, cellule {genre}")
                    faits.append((f"{debut} : {_code(lignes[0][:180])}",
                                  f"{source}:L1-L1", lignes[0]))
        else:
            analyse = analyses[nom] if analyses and nom in analyses else analyser_structure(nom, contenu)
            # Une question ciblant une fonction dans un fichier reste interprétative.
            question_symboles = question
            for cible in cibles:
                question_symboles = re.sub(re.escape(cible), "", question_symboles, flags=re.IGNORECASE)
                question_symboles = re.sub(re.escape(Path(cible).name), "", question_symboles, flags=re.IGNORECASE)
            if any(re.search(r"(?<!\w)" + re.escape(s["name"]) + r"(?!\w)", question_symboles)
                   for s in analyse["symbols"]):
                return None
            faits = _faits_fichier(nom, contenu, analyse)
        entete = f"- {_code(nom)} : "
        phrases = []
        for texte, ref, extrait in faits:
            preuve = f"[{ref}]\n{extrait}"
            nouvelle_taille = len("\n\n".join([*preuves.values(), *([] if ref in preuves else [preuve])]))
            phrase = f"{texte} [{ref}]"
            cout = len("\n".join([*paragraphes, entete + ' ; '.join([*phrases, phrase])]))
            if nouvelle_taille > budget or cout > budget - 300:
                continue
            phrases.append(phrase)
            preuves[ref] = preuve
            if ref not in sources:
                sources.append(ref)
        if phrases:
            representes.append(nom)
            paragraphes.append(entete + " ; ".join(phrases) + ".")
        if len(representes) >= 40:
            break
    if not paragraphes:
        return None
    texte = "Ce que contient " + ("ce fichier" if len(selection) == 1 else "chaque fichier") + " :\n\n"
    texte += "\n".join(paragraphes)
    if len(representes) < len(selection):
        texte += (f"\n\nAffichage limité : {len(representes)}/{len(selection)} fichiers décrits ; "
                  "précisez un fichier pour voir les autres.")
    return texte, sources, "\n\n".join(preuves.values())


OPERATIONS = {
    'sum': (sum, 'additionne les valeurs'),
    'len': (len, 'compte les éléments'),
    'min': (min, 'sélectionne la plus petite valeur'),
    'max': (max, 'sélectionne la plus grande valeur'),
}


def _valeur(noeud):
    if isinstance(noeud, (ast.List, ast.Tuple)) and len(noeud.elts) <= 50:
        elements = [_valeur(n) for n in noeud.elts]
        if all(type(n) in {int, float} for n in elements):
            return elements if isinstance(noeud, ast.List) else tuple(elements)
    elif isinstance(noeud, ast.Constant) and type(noeud.value) in {int, float}:
        if math.isfinite(noeud.value) and abs(noeud.value) <= 10**12:
            return noeud.value
    elif isinstance(noeud, ast.UnaryOp) and isinstance(noeud.op, (ast.UAdd, ast.USub)):
        valeur = _valeur(noeud.operand)
        if type(valeur) in {int, float}:
            return -valeur if isinstance(noeud.op, ast.USub) else valeur
    raise ValueError('Valeur hors du sous-ensemble numérique autorisé.')


def _exemples(question, nom):
    resultats = []
    for m in re.finditer(r'(?<![\w.])' + re.escape(nom) + r'\s*\(', question):
        debut, profondeur = m.start(), 0
        for fin in range(m.end() - 1, min(len(question), debut + 500)):
            if question[fin] == '(':
                profondeur += 1
            elif question[fin] == ')':
                profondeur -= 1
                if profondeur == 0:
                    expression = question[debut:fin + 1]
                    try:
                        appel = ast.parse(expression, mode='eval').body
                        if (not isinstance(appel, ast.Call) or len(appel.args) != 1 or appel.keywords
                                or not isinstance(appel.func, ast.Name) or appel.func.id != nom):
                            return None
                        valeur = _valeur(appel.args[0])
                        if not isinstance(valeur, (list, tuple)):
                            return None
                        resultats.append((expression, valeur))
                    except (SyntaxError, ValueError, RecursionError):
                        return None
                    break
        else:
            return None
    return resultats if 1 <= len(resultats) <= 3 else None


def calcul_python(question, documents, budget=6000):
    """Uniquement un module isolé et une fonction return builtin(paramètre), avec exemples littéraux."""
    # Les demandes de changement, d'histoire, de schéma ou de tests restent sur leur parcours.
    if (not re.search(r'\b(retourn\w*|resultat|calcul\w*|verifi\w*|empech\w*|bloqu\w*|accepte\w*)\b', question['normalisee'])
            or re.search(r'\b(modifi\w*|transform\w*|corrig\w*|refactor\w*|amelior\w*|tests?|'
                         r'schema|diagramme|etape|preced\w*|comme|avant|encore|cette|cet|ces|cela|suite|'
                         r'optimis\w*|performances?|complexite|pourquoi|metier|securi\w*|vulnerab\w*|'
                         r'ecri\w*|gener\w*|propos\w*|ajout\w*|implement\w*|remplac\w*|chang\w*|versions?)\b', question['normalisee'])):
        return None
    texte = question['texte']
    appels = set(re.findall(r'(?<![\w.])([A-Za-z_]\w*)\s*\(', texte))
    if not appels:
        return None
    candidats = []
    for nom, contenu in documents.items():
        if not nom.lower().endswith(('.py', '.pyi')):
            continue
        if not any(re.search(r'\bdef\s+' + re.escape(n) + r'\s*\(', contenu) for n in appels):
            continue
        try:
            racine = ast.parse(contenu)
        except (SyntaxError, ValueError, RecursionError):
            continue
        corps = [n for n in racine.body if not (isinstance(n, ast.Expr)
                 and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str))]
        # Un module avec imports, réaffectations, décorateurs ou autres fonctions n'est pas interprété.
        if len(corps) != 1 or not isinstance(corps[0], ast.FunctionDef):
            continue
        f = corps[0]
        if (f.name not in appels
                or f.decorator_list or f.returns or f.args.defaults or f.args.kw_defaults
                or f.args.vararg or f.args.kwarg or f.args.kwonlyargs or f.args.posonlyargs
                or len(f.args.args) != 1 or f.args.args[0].annotation or f.name in OPERATIONS
                or f.args.args[0].arg in OPERATIONS):
            continue
        instructions = [n for n in f.body if not (isinstance(n, ast.Expr)
                        and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str))]
        if len(instructions) != 1 or not isinstance(instructions[0], ast.Return):
            continue
        retour = instructions[0].value
        if (not isinstance(retour, ast.Call) or not isinstance(retour.func, ast.Name)
                or retour.func.id not in OPERATIONS or len(retour.args) != 1 or retour.keywords
                or not isinstance(retour.args[0], ast.Name) or retour.args[0].id != f.args.args[0].arg):
            continue
        exemples = _exemples(texte, f.name)
        if exemples is not None:
            candidats.append((nom, contenu, f, retour.func.id, exemples))
    precises = [c for c in candidats if c[0].casefold() in texte.casefold()]
    if not precises:
        precises = [c for c in candidats if re.search(
            r'(?<![\w./])' + re.escape(PurePosixPath(c[0]).name) + r'(?![\w./])', texte, re.IGNORECASE)]
    candidats = precises or candidats
    if len(candidats) != 1:
        return None
    nom, contenu, fonction, operation, exemples = candidats[0]
    # Une condition demandée n'est pas conclue seulement depuis un nom de fonction.
    negative = re.search(r'\bnegati\w*\b', question['normalisee'])
    if negative and any(re.search(r'\b' + mot + r'\b', question['normalisee'])
                        for mot in ('verifie', 'empeche', 'bloque', 'accepte')) and not any(
            any(n < 0 for n in valeurs) for _, valeurs in exemples):
        return None
    reference = f'{nom}:L{fonction.lineno}-L{fonction.end_lineno}'
    lignes = contenu.splitlines()[fonction.lineno - 1:fonction.end_lineno]
    contexte = f'[{reference}]\n' + '\n'.join(lignes)
    if len(contexte) > budget:
        return None
    resultats = []
    try:
        for expression, valeurs in exemples:
            valeur = OPERATIONS[operation][0](valeurs)
            if type(valeur) not in {int, float} or not math.isfinite(valeur) or abs(valeur) > 10**12:
                return None
            resultats.append(f'`{expression}` donne **{valeur!r}** [{reference}].')
    except (ValueError, TypeError, OverflowError):
        return None
    description = (f'`{fonction.name}` {OPERATIONS[operation][1]} avec `{operation}({fonction.args.args[0].arg})` '
                   f'[{reference}].')
    if negative and any(any(n < 0 for n in valeurs) for _, valeurs in exemples):
        description += f' Cette définition ne contient pas de contrôle rejetant les valeurs négatives [{reference}].'
    reponse = description + '\n\n' + ' '.join(resultats)
    reponse += '\n\nCalcul contrôlé avec les fonctions intégrées Python standard, sans importer ni lancer le projet.'
    return {'direct_answer': reponse, 'sources': [reference], 'context': contexte,
            'calculation_verified': True}
