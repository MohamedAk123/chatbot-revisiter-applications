"""Vérifier le compte rendu Markdown d’une conversation."""


from revisiter.export_markdown import generer_compte_rendu


def test_export_vide_lisible():
    texte = generer_compte_rendu("", [], [])
    assert "non renseigné" in texte
    assert "Aucun fichier importé." in texte
    assert "Aucun message dans la discussion actuelle." in texte
    assert "UTC" in texte


def test_code_et_accents_conserves_sans_casser_les_blocs_du_compte_rendu():
    reponse = "Voici le code :\n```python\nx = 1 < 2\n```\n````\nÉté <script>texte</script>"
    texte = generer_compte_rendu(
        "Revisiter\n# Faux titre", ["nom`particulier.py"],
        [{"role": "assistant", "content": reponse, "sources": []}],
    )
    assert reponse in texte
    assert "`````text\n" + reponse + "\n`````" in texte
    assert "```text\nRevisiter\n# Faux titre\n```" in texte
    assert "````text\nnom`particulier.py\n````" not in texte  # La clôture minimale suffit ici.
    assert "```text\nnom`particulier.py\n```" in texte
