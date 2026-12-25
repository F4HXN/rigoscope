"""La vraie fenêtre, pilotant un faux IC-7300 et le poste fictif de Hamlib."""
import time

import pytest

import audio
import profils
import rigoscope
from icom_simule import IcomSimule
from profils import Radio


@pytest.fixture(scope="session")
def app():
    return rigoscope.application()


@pytest.fixture
def poste(app, tmp_path, monkeypatch):
    monkeypatch.setattr(profils, "DOSSIER", str(tmp_path))
    monkeypatch.setattr(rigoscope, "CARNET", str(tmp_path / "carnet.adi"))
    monkeypatch.setattr(rigoscope.eibi.Chargeur, "start", lambda self: None)
    monkeypatch.setattr(audio, "sorties", lambda serveur="": [])
    monkeypatch.setattr(audio, "entrees", lambda serveur="": [])
    icom = IcomSimule()
    icom.start()
    fenetre = rigoscope.Fenetre([Radio("Icom", 3073, icom.port, 115200), Radio("Essai", 1)])
    fenetre.montrer_radios()
    fenetre.show()

    def attendre(condition, delai=10):
        limite = time.monotonic() + delai
        while time.monotonic() < limite:
            app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        raise AssertionError("délai dépassé : " + fenetre.texte_etat.text())

    yield fenetre, icom, attendre
    fenetre.close()
    icom.arreter()


def test_icom(poste):
    f, icom, attendre = poste
    f.piloter(f.radios[0])
    attendre(lambda: f.hz == 14_074_000 and f.mode == "PKTUSB")
    assert f.modes.currentText() == "USB-D"
    assert f.vue.currentData() == "rf"
    attendre(lambda: f._cascade is not None and f._bords == (14049.0, 14099.0))
    attendre(lambda: f._reglages["AF"].curseur.isEnabled())
    # fréquence, bande, mode, fonctions et niveaux
    f.aller.setText("7.123")
    f._aller_a()
    attendre(lambda: icom.freq[0] == 7_123_000)
    f.boutons_bande["20m"].click()
    attendre(lambda: icom.freq[0] == 14_074_000)
    f._crans(1)
    attendre(lambda: icom.freq[0] == 14_075_000)
    f.modes.setCurrentIndex(f.modes.findData("CW"))
    f.modes.activated.emit(0)
    attendre(lambda: icom.mode[0][0] == 3 and f.mode == "CW")
    f._fonctions["NB"].click()
    attendre(lambda: icom.fonctions.get((0x16, 0x22)) == b"\x01")
    f._reglages["RFPOWER"].curseur.setValue(f._reglages["RFPOWER"].curseur.maximum() // 5)
    attendre(lambda: icom.niveaux[0x0A] < 80)
    # télégraphie, en deux morceaux
    f.vitesse_cw.setValue(48)
    f.indicatif.setText("F0ABC")
    f._message_cw(rigoscope.MESSAGES_CW[0][1])
    attendre(lambda: len(icom.cw) == 2, 15)
    assert b" ".join(icom.cw) == b"CQ CQ CQ DE F0ABC F0ABC F0ABC PSE K"
    # émission, puis retour en réception à la fermeture même sans relâcher
    f.bouton_tx.click()
    attendre(lambda: icom.ptt == 1 and f.emet)
    attendre(lambda: f.barres["SWR"][1].text().startswith("1,"))
    f.bouton_tx.click()
    attendre(lambda: icom.ptt == 0 and not f.emet)
    f.bouton_tx.click()
    attendre(lambda: icom.ptt == 1)
    f.piloter(f.radios[1])
    assert icom.ptt == 0 and not icom.spectre
    # autre radio : la fenêtre suit
    attendre(lambda: f.hz == 145_000_000)
    assert f.vue.currentData() == "audio" and "2m" in f.boutons_bande


def test_carnet_et_memoires(poste):
    f, _, attendre = poste
    f.piloter(f.radios[1])
    attendre(lambda: f.hz == 145_000_000 and f.mode == "FM")
    f.nom_memoire.setText("Relais")
    f._garder_memoire()
    f.accorder(144_300_000)
    attendre(lambda: f.hz == 144_300_000)
    f._rappeler_memoire(0, 0)
    attendre(lambda: f.hz == 145_000_000)
    f.contact["call"].setText("f1abc")
    f._noter_contact()
    ligne = open(rigoscope.CARNET).read()
    assert "<CALL:5>F1ABC" in ligne and "<BAND:2>2m" in ligne and "<MODE:2>FM" in ligne


def test_radio_muette_puis_de_retour(poste):
    f, icom, attendre = poste
    f.piloter(f.radios[0])
    attendre(lambda: f.hz == 14_074_000)
    icom.muet = True
    attendre(lambda: "ne répond" in f.texte_etat.text() or "indisponible" in f.texte_etat.text(), 25)
    icom.muet = False
    attendre(lambda: "connectée" in f.texte_etat.text(), 25)


def test_port_absent(poste):
    f, _, attendre = poste
    f.radios.append(Radio("Absente", 1022, "/dev/ttyINEXISTANT", 4800))
    f.montrer_radios()
    f.piloter(f.radios[2])
    attendre(lambda: "indisponible" in f.texte_etat.text() or "ne répond" in f.texte_etat.text(), 20)


def test_lire_frequence():
    lire = rigoscope.lire_frequence
    assert [lire(t) for t in ("14.074", "14,074", "7074", "7074000", "145.500.000", "abc", "-3")] == [
        14_074_000, 14_074_000, 7_074_000, 7_074_000, 145_500_000, None, None]


def test_deux_copies_ensemble(app):
    """Deux moteurs visant le même port ne parlent jamais à la radio de l'autre."""
    import moteur
    libre = moteur.port_libre
    postes = [IcomSimule(), IcomSimule()]
    postes[1].freq[0] = 3_600_000
    port = libre(0)
    ports = iter([port, port])
    moteur.port_libre = lambda *a: next(ports, None) or libre(0)
    moteurs, vues = [], [set(), set()]
    try:
        for i, p in enumerate(postes):
            p.start()
            m = moteur.Moteur(Radio(f"copie {i}", 3073, p.port, 115200))
            m.valeur.connect(lambda cle, v, i=i: vues[i].add(v) if cle == "freq" else None)
            m.start()
            moteurs.append(m)
        limite = time.monotonic() + 15
        while time.monotonic() < limite and not all(vues):
            app.processEvents()
            time.sleep(0.01)
    finally:
        moteur.port_libre = libre
        for m in moteurs:
            m.arreter()
    assert vues == [{14_074_000}, {3_600_000}]


def test_tous_les_modeles(poste):
    """La fenêtre se construit pour chaque radio de Hamlib."""
    f, _, _ = poste
    modeles = rigoscope.hamlib_infos.modeles()
    assert len(modeles) > 250
    for modele in modeles[::4]:
        f.radio = Radio(modele.titre, modele.numero)
        f.caps = rigoscope.hamlib_infos.capacites(modele.numero)
        f._selon_la_radio()
        assert f.modes.count() == len(f.caps.modes)


def test_choix_et_essai_de_liaison(poste, monkeypatch):
    import choix_radio
    f, icom, attendre = poste
    d = choix_radio.ChoixRadio(f.radios, "Icom")
    assert d.choisie.modele == 3073 and "spectre" in d.resume.text()
    d.tester.click()
    attendre(lambda: "14,074" in d.resultat.text(), 20)
    d.recherche.setText("ft991")
    trouves = [x for x in d._feuilles.values() if not x.isHidden()]
    assert [x.text(0) for x in trouves] == ["FT-991"]
    d.ajouter.click()
    d.arbre.setCurrentItem(trouves[0])
    assert d.nom.text() == "Yaesu FT-991" and not d.civ.isEnabled()
    d.port.setEditText("")
    d.valider.click()
    assert "port" in d.resultat.text()
    d.port.setEditText("/dev/ttyUSB9")
    d.valider.click()
    assert d.result() == d.Accepted and d.choisie.port == "/dev/ttyUSB9" and len(f.radios) == 2


def test_hamlib_sur_un_autre_pc(poste):
    import subprocess
    import moteur
    f, icom, attendre = poste
    port = moteur.port_libre(0)
    proc = subprocess.Popen(["rigctld", "-m", "3073", "-r", icom.port, "-s", "115200", "-T", "127.0.0.1", "-t", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.5)
        f.radios.append(Radio("Loin", 2, distant=f"127.0.0.1:{port}"))
        f.montrer_radios()
        f.piloter(f.radios[-1])
        attendre(lambda: f.hz == 14_074_000 and "IC-7300" in f.texte_etat.text())
        assert "CW" in f.caps.modes and "20m" in f.boutons_bande
        f.accorder(7_050_000)
        attendre(lambda: icom.freq[0] == 7_050_000)
        f._lacher_radio()
        assert proc.poll() is None          # ce rigctld n'est pas à nous : il continue
    finally:
        proc.terminate()
        proc.wait(5)


def test_eteindre_puis_rallumer(poste, monkeypatch):
    f, icom, attendre = poste
    f.piloter(f.radios[0])
    attendre(lambda: f.hz and f.marche.text() == "Éteindre" and f.marche.isVisible())
    monkeypatch.setattr(rigoscope.QtWidgets.QMessageBox, "question", lambda *a: rigoscope.QtWidgets.QMessageBox.Yes)
    f.marche.click()
    attendre(lambda: not icom.allume)
    attendre(lambda: f.marche.text() == "Allumer" and f.marche.isVisible(), 25)
    f.marche.click()
    attendre(lambda: icom.allume, 30)
    attendre(lambda: f.marche.text() == "Éteindre", 25)
