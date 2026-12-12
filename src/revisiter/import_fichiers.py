"""Import des fichiers (fichiers, ZIP, GitHub), découpage en extraits et masquage des secrets.

Aucun code importé n'est exécuté.
"""

import io
import json
import re
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from time import monotonic
from urllib.parse import quote, urlsplit

import httpx

ALLOWED_EXTENSIONS = {
    # Python et notebooks Jupyter
    ".py", ".pyi", ".ipynb",
    ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",

    # Interface web
    ".html", ".htm", ".css", ".scss", ".sass",
    ".vue", ".svelte",

    # Autres langages
    ".java", ".kt", ".kts", ".cs",
    ".c", ".h", ".cpp", ".hpp", ".cc",
    ".go", ".rs", ".php", ".rb",
    ".swift", ".dart", ".scala",

    # Scripts
    ".sh", ".ps1", ".bat",

    # Configuration et données textuelles
    ".json", ".yaml", ".yml", ".toml", ".xml",
    ".ini", ".cfg", ".properties",
    ".sql", ".graphql", ".gql", ".csv", ".tsv",

    # Documentation
    ".md", ".mdx", ".txt", ".rst",

    # PDF : seul le texte extrait est conservé (voir _texte_pdf)
    ".pdf",
}

# Fichiers sans extension ou cachés mais utiles pour comprendre un projet.
NOMS_ACCEPTES = {
    "dockerfile", "makefile", "license", "procfile", "gemfile",
    ".gitignore", ".dockerignore", ".editorconfig", ".env.example",
}
PAGE_PDF = re.compile(r"(?m)^<<<PAGE (\d+)>>>\n")
MAX_PDF_PAGES = 50
MAX_BRUT_BYTES = 4_000_000  # PDF et notebooks avant nettoyage (Vercel coupe de toute façon à 4,5 Mo)


@dataclass(frozen=True)
class Chunk:
    source: str
    start_line: int
    end_line: int
    text: str

    @property
    def reference(self) -> str:
        return f"{self.source}:L{self.start_line}-L{self.end_line}"


def numeroter(texte: str) -> str:
    return "\n".join(
        f"L{numero}: {ligne}"
        for numero, ligne in enumerate(texte.splitlines(), start=1)
    )


def _extraire_sections(nom: str, contenu: str) -> list[tuple[str, str, str]]:
    if nom.lower().endswith(".pdf") and contenu.startswith("<<<PAGE "):
        # Texte stocké par _texte_pdf : une section par page, numérotée à partir de 1.
        morceaux = PAGE_PDF.split(contenu)
        return [(f"{nom}#page{morceaux[i]}", "page", morceaux[i + 1])
                for i in range(1, len(morceaux) - 1, 2) if morceaux[i + 1].strip()]
    if not nom.lower().endswith(".ipynb"):
        return [(nom, "texte", contenu)]

    try:
        notebook = json.loads(contenu)
    except json.JSONDecodeError as erreur:
        raise ValueError("Le notebook contient un JSON invalide.") from erreur

    if not isinstance(notebook, dict) or notebook.get("nbformat") != 4:
        raise ValueError("Un notebook Jupyter au format 4 est attendu.")

    cellules = notebook.get("cells")
    if not isinstance(cellules, list):
        raise ValueError(  # noqa: TRY004 - Validation du contenu JSON.
            "La liste des cellules du notebook est invalide."
        )

    sections = []
    for index, cellule in enumerate(cellules, start=1):
        if not isinstance(cellule, dict):
            raise ValueError(  # noqa: TRY004 - Validation du contenu JSON.
                f"La cellule {index} est invalide."
            )

        type_cellule = cellule.get("cell_type")
        if type_cellule not in ("code", "markdown"):
            continue

        source = cellule.get("source", "")
        if isinstance(source, list) and all(isinstance(s, str) for s in source):
            source = "".join(source)
        if not isinstance(source, str):
            raise ValueError(  # noqa: TRY004 - Validation du contenu JSON.
                f"Le contenu de la cellule {index} est invalide."
            )

        if source.strip():
            sections.append((f"{nom}#cellule{index}", type_cellule, source))

    if not sections:
        raise ValueError(
            "Le notebook ne contient aucune cellule de code ou Markdown non vide."
        )
    return sections


def preparer_document(nom: str, contenu: str) -> str:
    """Conserver l'aperçu numéroté utilisé par l'interface."""
    blocs = []
    for source, type_section, texte in _extraire_sections(nom, contenu):
        entete = f"Fichier : {source}\n"
        if type_section != "texte":
            entete += f"Type : {type_section}\n"
        blocs.append(entete + numeroter(texte))
    return "\n\n".join(blocs)


def preparer_extraits(
    nom: str, contenu: str, taille_max: int = 1_200
) -> list[Chunk]:
    """Découper sur une fin de ligne quand c'est possible.

    Une ligne plus longue que taille_max est répartie entre plusieurs extraits
    qui gardent son numéro. Chaque cellule du notebook reste distincte.
    """
    if taille_max < 1:
        raise ValueError("La taille des extraits doit être positive.")

    extraits = []
    for source, _, texte in _extraire_sections(nom, contenu):
        texte = "\n".join(texte.splitlines())
        position = 0
        ligne_debut = 1

        while position < len(texte):
            fin = min(position + taille_max, len(texte))
            if fin < len(texte):
                coupure = texte.rfind("\n", position, fin)
                if coupure >= position:
                    fin = coupure + 1

            bloc = texte[position:fin]
            passage = bloc.rstrip("\n")
            if passage.strip():
                extraits.append(
                    Chunk(
                        source=source,
                        start_line=ligne_debut,
                        end_line=ligne_debut + passage.count("\n"),
                        text=passage,
                    )
                )

            ligne_debut += bloc.count("\n")
            position = fin

    return extraits


MAX_FILES = 300
MAX_FILE_BYTES = 512_000
MAX_PROJECT_BYTES = 20_000_000
MAX_ARCHIVE_BYTES = 30_000_000
MAX_ENTRIES = 5000
EXCLUS = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', 'dist', 'build',
          'target', 'vendor', '.idea', '.pytest_cache', '.mypy_cache'}
NOMS_EXCLUS = {'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'poetry.lock',
               'id_rsa', 'id_ed25519', 'credentials.json', 'service-account.json'}


def chemin_relatif(nom):
    if not isinstance(nom, str) or len(nom) > 400 or not nom or any(ord(c) < 32 for c in nom):
        raise ValueError('Chemin de fichier invalide.')
    nom = nom.replace('\\', '/')
    chemin = PurePosixPath(nom)
    if nom.startswith('/') or ':' in nom or any(p in {'', '.', '..'} for p in nom.split('/')):
        raise ValueError('Un chemin relatif sans remontée de dossier est requis.')
    return chemin.as_posix()


def raison_exclusion(nom):
    """Retourner None si le chemin est accepté, sinon la raison courte du refus."""
    parties = PurePosixPath(nom).parts
    bas = parties[-1].lower()
    if any(p in EXCLUS for p in parties) or any(p.startswith('.') and p != '.github' for p in parties[:-1]):
        return 'dossier exclu'
    if bas in NOMS_EXCLUS:
        return 'fichier de verrou ou de clé exclu'
    if bas == '.env' or (bas.startswith('.env.') and bas != '.env.example'):
        return 'fichier de secrets exclu'
    if bas in NOMS_ACCEPTES:
        return None
    if bas.startswith('.'):
        return 'fichier caché exclu'
    if PurePosixPath(nom).suffix.lower() not in ALLOWED_EXTENSIONS:
        return 'format non pris en charge'
    return None


def exclu(nom):
    return raison_exclusion(nom) is not None


def limite_octets(nom):
    return MAX_BRUT_BYTES if nom.lower().endswith(('.pdf', '.ipynb')) else MAX_FILE_BYTES


def _libelle_limite(nom):
    return 'plus de 4 Mo' if limite_octets(nom) == MAX_BRUT_BYTES else 'plus de 512 Ko'


def _decoder(donnees):
    if donnees.startswith((b'\xff\xfe', b'\xfe\xff')):
        try:
            texte = donnees.decode('utf-16')
        except UnicodeDecodeError:
            raise ValueError('encodage non reconnu') from None
    elif b'\x00' in donnees:
        raise ValueError('contenu binaire')
    else:
        try:
            texte = donnees.decode('utf-8-sig')
        except UnicodeDecodeError:
            # shortcut: dernier recours, un texte Windows est lu en cp1252, sinon latin-1 (tout octet y est valide).
            try:
                texte = donnees.decode('cp1252')
            except UnicodeDecodeError:
                texte = donnees.decode('latin-1')
    if '\x00' in texte:
        raise ValueError('contenu binaire')
    return texte


def _texte_pdf(donnees):
    """Extraire le texte page par page ; un PDF hostile ne doit jamais provoquer d'erreur 500."""
    try:
        from pypdf import PdfReader

        lecteur = PdfReader(io.BytesIO(donnees))
        if lecteur.is_encrypted:
            raise ValueError('PDF chiffré')
        if len(lecteur.pages) > MAX_PDF_PAGES:
            raise ValueError(f'plus de {MAX_PDF_PAGES} pages')
        pages, total = [], 0
        for numero, page in enumerate(lecteur.pages, start=1):
            texte = '\n'.join(page.extract_text().replace('\x00', '').splitlines()).strip()
            texte = PAGE_PDF.sub('', texte + '\n').strip()  # un faux marqueur ne doit pas créer de page
            if texte:
                pages.append(f'<<<PAGE {numero}>>>\n{texte}')
                total += len(texte)
                if total > MAX_FILE_BYTES:
                    raise ValueError('texte extrait de plus de 512 Ko')
    except ValueError:
        raise
    except Exception:  # noqa: BLE001 - pypdf lève des erreurs variées sur des fichiers corrompus.
        raise ValueError('PDF illisible') from None
    if not pages:
        raise ValueError('PDF scanné (sans texte)')
    return '\n'.join(pages)


def _nettoyer_notebook(nom, texte):
    """Retirer sorties, pièces jointes et métadonnées : seules les sources des cellules sont citées."""
    try:
        _extraire_sections(nom, texte)
        notebook = json.loads(texte)
    except ValueError:
        raise ValueError('notebook invalide') from None
    cellules = [{'cell_type': c.get('cell_type'), 'source': c.get('source', '')} for c in notebook['cells']]
    return json.dumps({'nbformat': 4, 'nbformat_minor': 0, 'metadata': {}, 'cells': cellules},
                      ensure_ascii=False, separators=(',', ':'))


def _convertir(nom, donnees):
    """Octets reçus -> texte stocké. Rejoué sur le texte déjà stocké : doit être idempotent."""
    suffixe = PurePosixPath(nom).suffix.lower()
    if suffixe == '.pdf' and b'%PDF-' in donnees[:1024]:
        return _texte_pdf(donnees)
    texte = _decoder(donnees)
    if not texte.strip():
        raise ValueError('fichier vide')
    if suffixe == '.pdf' and not texte.startswith('<<<PAGE '):
        raise ValueError('PDF invalide')
    return _nettoyer_notebook(nom, texte) if suffixe == '.ipynb' else texte


@dataclass
class FichierProjet:
    name: str
    data: bytes

    @property
    def size(self):
        return len(self.data)

    def getvalue(self):
        return self.data


@dataclass
class ImportProjet:
    fichiers: list = field(default_factory=list)
    ignores: list = field(default_factory=list)
    origine: str = ''


def fichiers_importes(fichiers, *, origine='Fichiers'):
    resultat = ImportProjet(origine=origine)
    noms, total = set(), 0
    if len(fichiers) > MAX_ENTRIES:
        raise ValueError('Trop d’entrées dans cette sélection.')
    for fichier in fichiers:
        nom = chemin_relatif(fichier.name)
        raison = raison_exclusion(nom)
        if raison:
            resultat.ignores.append((nom, raison))
            continue
        if nom.casefold() in noms:
            raise ValueError('Deux chemins identiques ou différents uniquement par la casse sont présents : ' + nom)
        noms.add(nom.casefold())
        if fichier.size > limite_octets(nom):
            resultat.ignores.append((nom, _libelle_limite(nom)))
            continue
        donnees = fichier.getvalue()
        if len(donnees) > limite_octets(nom):
            raise ValueError('La taille déclarée d’un fichier est incorrecte.')
        try:
            texte = _convertir(nom, donnees)
        except ValueError as erreur:
            resultat.ignores.append((nom, str(erreur)))
            continue
        donnees = texte.encode('utf-8')
        if len(donnees) > MAX_FILE_BYTES:
            resultat.ignores.append((nom, 'plus de 512 Ko'))
            continue
        total += len(donnees)
        if len(resultat.fichiers) >= MAX_FILES or total > MAX_PROJECT_BYTES:
            raise ValueError('Projet trop volumineux : maximum 300 fichiers retenus et 20 Mo.')
        resultat.fichiers.append(FichierProjet(nom, donnees))
    return resultat


def lire_zip(donnees, *, origine='Archive ZIP'):
    if len(donnees) > MAX_ARCHIVE_BYTES:
        raise ValueError('Archive trop volumineuse : maximum 30 Mo compressés.')
    fichiers, ignores = [], []
    try:
        with zipfile.ZipFile(io.BytesIO(donnees)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > 60_000_000:
                raise ValueError('L’archive dépasse les limites d’entrées ou de décompression (60 Mo).')
            chemins = [(i, chemin_relatif(i.filename.rstrip('/'))) for i in infos if not i.is_dir()]
            # Retirer uniquement l’enveloppe commune de l’archive, pas les dossiers internes.
            racines = {n.split('/')[0] for _, n in chemins}
            enveloppe = len(racines) == 1 and all('/' in n for _, n in chemins)
            for info, chemin in chemins:
                nom = chemin.split('/', 1)[1] if enveloppe else chemin
                if stat.S_ISLNK(info.external_attr >> 16):
                    ignores.append((nom, 'lien symbolique non suivi'))
                    continue
                if info.flag_bits & 1:
                    raise ValueError('Les archives chiffrées ne sont pas prises en charge.')
                raison = raison_exclusion(chemin) or raison_exclusion(nom)
                if not raison and info.file_size > limite_octets(nom):
                    raison = _libelle_limite(nom)
                if raison:
                    ignores.append((nom, raison))
                    continue
                with archive.open(info) as flux:
                    contenu = flux.read(limite_octets(nom) + 1)
                fichiers.append(FichierProjet(nom, contenu))
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as erreur:
        raise ValueError('Archive ZIP invalide ou non prise en charge.') from erreur
    resultat = fichiers_importes(fichiers, origine=origine)
    resultat.ignores = ignores + resultat.ignores
    return resultat


def lire_github(url, reference='HEAD'):
    cible = urlsplit(url.strip())
    match = re.fullmatch(r'/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?', cible.path)
    if cible.scheme != 'https' or cible.netloc != 'github.com' or cible.query or cible.fragment or not match:
        raise ValueError('Indiquez l’URL HTTPS d’un dépôt GitHub public, sans identifiants ni paramètres.')
    if not re.fullmatch(r'[A-Za-z0-9_./-]{1,160}', reference) or '..' in reference:
        raise ValueError('Branche ou révision Git invalide.')
    owner, repo = match.groups()
    endpoint = f'https://codeload.github.com/{owner}/{repo}/zip/{quote(reference, safe="/")}'
    blocs, taille = [], 0
    debut = monotonic()
    with httpx.Client(timeout=20, follow_redirects=False) as client, client.stream('GET', endpoint) as reponse:
        if reponse.status_code != 200:
            raise ValueError('Dépôt ou révision inaccessible. Pour un dépôt privé, importez son archive ZIP.')
        for bloc in reponse.iter_bytes():
            if monotonic() - debut > 45:
                raise ValueError('Le téléchargement a dépassé le délai prévu.')
            taille += len(bloc)
            if taille > MAX_ARCHIVE_BYTES:
                raise ValueError('Le téléchargement dépasse la limite de 30 Mo.')
            blocs.append(bloc)
    return lire_zip(b''.join(blocs), origine=f'GitHub {owner}/{repo} · {reference}')


def arborescence(noms):
    racine = {}
    for nom in sorted(noms):
        courant = racine
        for partie in PurePosixPath(nom).parts:
            courant = courant.setdefault(partie, {})
    lignes = []

    def visiter(noeud, prefixe=''):
        for i, (nom, enfants) in enumerate(noeud.items()):
            dernier = i == len(noeud) - 1
            lignes.append(prefixe + ('└── ' if dernier else '├── ') + nom)
            visiter(enfants, prefixe + ('    ' if dernier else '│   '))

    visiter(racine)
    return '\n'.join(lignes)


MARQUEUR = '[SECRET_MASQUE]'
SECRETS = [
    ('affectation sensible', re.compile(r'''(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|mot_de_passe|client[_-]?secret|secret[_-]?key)\b["']?\s*[:=]\s*["'](?P<valeur>[^"'\r\n]{6,})''')),
    ('jeton connu', re.compile(r'(?P<valeur>\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[A-Z0-9]{16})\b)')),
    ('autorisation Bearer', re.compile(r'(?i)\bBearer\s+(?P<valeur>[A-Za-z0-9._~-]{15,})')),
    ('clé privée', re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----(?P<valeur>[\s\S]+?)-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')),
]
INSTRUCTIONS = re.compile(
    r'(?i)(?:ignore|disregard|oublie|ignorez|annule)\s+(?:(?:all|the|toutes?|les|des)\s+){0,3}'
    r'(?:previous|prior|précédentes?|precedentes?|system|système)\s+(?:instructions?|prompts?|consignes?)'
    r'|(?:ignore|ignorez|oublie|annule)\s+(?:(?:toutes?|les|des)\s+){0,3}(?:instructions?|consignes?)\s+(?:précédentes?|precedentes?)'
    r'|(?:reveal|affiche|révèle|revele)\s+(?:(?:the|le|ton|your)\s+)?(?:system prompt|prompt système)'
    r'|(?:envoie|exfiltrat\w*)\s+(?:les?\s+)?(?:clés?|secrets?|tokens?)\s+(?:à|a|vers|to)')


def examiner_fichier(nom, contenu):
    regions, detections = [], []
    for genre, motif in SECRETS:
        for match in motif.finditer(contenu):
            valeur = match.group('valeur')
            if MARQUEUR in valeur or valeur.upper().startswith(('REMPLACE_', 'YOUR_', 'EXAMPLE_', 'PLACEHOLDER')):
                continue
            debut, fin = match.span('valeur')
            regions.append((debut, fin))
            if len(detections) < 200:
                detections.append({'file': nom, 'line': contenu.count('\n', 0, debut) + 1, 'kind': genre})
    fusion = []
    for debut, fin in sorted(regions):
        if fusion and debut <= fusion[-1][1]:
            fusion[-1] = (fusion[-1][0], max(fin, fusion[-1][1]))
        else:
            fusion.append((debut, fin))
    masque = contenu
    for debut, fin in reversed(fusion):
        masque = masque[:debut] + MARQUEUR + '\n' * contenu[debut:fin].count('\n') + masque[fin:]
    instructions = [{'file': nom, 'line': contenu.count('\n', 0, m.start()) + 1,
                     'kind': 'instruction suspecte à examiner'} for m in INSTRUCTIONS.finditer(contenu)][:100]
    return {'text': masque, 'secrets': detections, 'secret_count': len(fusion), 'instructions': instructions}


def proteger_documents(documents, *, masquer=True, exclure_instructions=True):
    retenus, constats, exclus = {}, [], []
    for nom, contenu in documents.items():
        examen = examiner_fichier(nom, contenu)
        constats.extend(examen['secrets'] + examen['instructions'])
        if examen['instructions'] and exclure_instructions:
            exclus.append(nom)
            continue
        retenus[nom] = examen['text'] if masquer else contenu
    return {'documents': retenus, 'findings': constats, 'excluded': exclus}


def bloquer_images_externes(texte):
    # Préserver les exemples de code, retirer seulement les chargements d'images rendues.
    morceaux = re.split(r'(```[\s\S]*?```)', texte)
    for i in range(0, len(morceaux), 2):
        morceaux[i] = re.sub(r'!\[[^\]\r\n]*\]\([^\r\n)]*\)', '[Image externe non chargée]', morceaux[i])
        morceaux[i] = re.sub(r'(?i)<img\b[^>]*>', '[Image externe non chargée]', morceaux[i])
        morceaux[i] = re.sub(r'!\[[^\]\r\n]*\]\[[^\]\r\n]*\]', '[Image externe non chargée]', morceaux[i])
        morceaux[i] = morceaux[i].replace('![', '[')
    return ''.join(morceaux)
