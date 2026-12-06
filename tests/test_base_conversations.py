import pytest

from revisiter.base_conversations import AccesRefuse, ConflitVersion, Stockage, valider_instantane


def test_conversations_privees_par_navigateur(tmp_path):
    s = Stockage(tmp_path)
    projet, _ = s.enregistrer_projet('Revisiter', {'documents': {'a.py': 'x=1'}}, owner='alice')
    assert [p['id'] for p in s.lister_projets('alice')] == [projet]
    assert s.lister_projets('bob') == []
    with pytest.raises(AccesRefuse):
        s.ouvrir_projet(projet, 'bob')
    with pytest.raises(AccesRefuse):
        s.enregistrer_projet('Piratage', {}, owner='bob', projet=projet, version=1)
    assert s.ouvrir_projet(projet, 'alice')['name'] == 'Revisiter'


def test_conflit_de_version_ne_remplace_pas_la_derniere_sauvegarde(tmp_path):
    s = Stockage(tmp_path)
    projet, version = s.enregistrer_projet('Revisiter', {'documents': {'a.py': 'x=1'}}, owner='alice')
    _, nouvelle = s.enregistrer_projet('Revisiter', {'documents': {'a.py': 'x=2'}}, owner='alice',
                                       projet=projet, version=version)
    with pytest.raises(ConflitVersion):
        s.enregistrer_projet('Revisiter', {'documents': {'a.py': 'ancien'}}, owner='alice',
                             projet=projet, version=version)
    ouvert = s.ouvrir_projet(projet, 'alice')
    assert ouvert['version'] == nouvelle == 2
    assert ouvert['snapshot']['documents']['a.py'] == 'x=2'


def test_donnees_persistees_apres_reouverture_et_limites(tmp_path):
    projet, _ = Stockage(tmp_path).enregistrer_projet('Été', {'documents': {}, 'accent': 'é'}, owner='a')
    assert Stockage(tmp_path).ouvrir_projet(projet, 'a')['snapshot']['accent'] == 'é'
    with pytest.raises(ValueError):
        Stockage(tmp_path).enregistrer_projet(' ', {}, owner='a')
    with pytest.raises(ValueError):
        Stockage(tmp_path).enregistrer_projet('x', {'nan': float('nan')}, owner='a')


def test_instantane_ne_restaure_que_les_champs_attendus():
    contenu = {'format': 1, 'documents': {}, 'state': {'auth_token': 'INJECTION', 'messages': []}}
    assert 'auth_token' not in valider_instantane(contenu)['state']
    contenu['documents'] = {'../autre.py': 'a=1'}
    with pytest.raises(ValueError):
        valider_instantane(contenu)


def test_suppression_reservee_au_proprietaire(tmp_path):
    s = Stockage(tmp_path)
    projet, _ = s.enregistrer_projet('Revisiter', {'documents': {}}, owner='alice')
    with pytest.raises(AccesRefuse):
        s.supprimer_projet(projet, 'bob')
    s.supprimer_projet(projet, 'alice')
    assert s.lister_projets('alice') == []
    with pytest.raises(AccesRefuse):
        s.supprimer_projet(projet, 'alice')
