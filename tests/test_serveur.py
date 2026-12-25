"""Rigoscope pilotant une radio tenue par Rigoscope Serveur (l'autre projet, à côté de celui-ci)."""
import json
import os
import random
import socket
import subprocess
import sys

import pytest

import choix_radio
import moteur
import serveur_distant
from conftest import RACINE
from profils import Radio
from test_fenetre import app, poste        # noqa: F401 (montages pytest)

SERVEUR = os.environ.get("RIGOSCOPE_SERVEUR", os.path.join(os.path.dirname(RACINE), "rigoscope-serveur", "serveur.py"))
pytestmark = pytest.mark.skipif(not os.path.exists(SERVEUR), reason="Rigoscope Serveur n'est pas à côté")


@pytest.fixture
def partage(poste, tmp_path):          # noqa: F811
    f, icom, attendre = poste
    port = random.randint(20000, 32000)
    dossier = tmp_path / "serveur"
    dossier.mkdir()
    (dossier / "s.json").write_text(json.dumps({"modele": 3073, "port": icom.port, "vitesse": 115200, "ecoute": port}))
    proc = subprocess.Popen([sys.executable, SERVEUR, "--reglages", str(dossier / "s.json")],
                            stdout=open(dossier / "journal", "w"), stderr=subprocess.STDOUT)

    def pret():
        try:
            return serveur_distant.infos("127.0.0.1", port)["radio"]
        except OSError:
            return False

    attendre(pret, 20)
    yield f, icom, attendre, port
    f._lacher_radio()
    proc.terminate()
    assert proc.wait(15) == 0
    assert "Traceback" not in (dossier / "journal").read_text()


def ajouter(f, port, **r):
    f.radios.append(Radio("Réseau", 1, serveur=f"127.0.0.1:{port}", **r))
    f.montrer_radios()
    f.piloter(f.radios[-1])


def test_pilote(partage):
    f, icom, attendre, port = partage
    ajouter(f, port)
    attendre(lambda: f.hz == 14_074_000 and f.mode == "PKTUSB")
    attendre(lambda: "par le réseau, pilote" in f.texte_etat.text())
    attendre(lambda: f.vue.currentData() == "rf" and f._bords == (14049.0, 14099.0))
    assert f"127.0.0.1:{port}" in f.texte_etat.toolTip()
    f.accorder(7_050_000)
    attendre(lambda: icom.freq[0] == 7_050_000)
    f.bouton_tx.click()
    attendre(lambda: icom.ptt == 1 and f.emet)
    f.bouton_tx.click()
    attendre(lambda: icom.ptt == 0 and not f.emet)
    f.bouton_tx.click()
    attendre(lambda: icom.ptt == 1)
    f._lacher_radio()
    assert icom.ptt == 0


def test_en_second_puis_pilote(partage):
    f, icom, attendre, port = partage
    autre = socket.create_connection(("127.0.0.1", port), 5, ("127.0.0.2", 0))
    autre.sendall(b"+f\n")
    assert autre.recv(200)
    ajouter(f, port)
    attendre(lambda: "en second, pilote : 127.0.0.2" in f.texte_etat.text() and f.hz)
    assert not f.bouton_tx.isEnabled() and "pilote" in f.bouton_tx.toolTip()
    f.accorder(7_050_000)
    attendre(lambda: icom.freq[0] == 7_050_000)
    autre.close()
    attendre(lambda: f.bouton_tx.isEnabled() and "réseau, pilote" in f.texte_etat.text())
    assert icom.ptt_vus.count(1) == 0


def test_toujours_en_second(partage):
    f, icom, attendre, port = partage
    ajouter(f, port, second=True)
    attendre(lambda: f.texte_etat.text().endswith("en second") and f.hz)
    assert not f.bouton_tx.isEnabled()
    f.moteur.emettre(True)              # même forcé, le serveur refuse
    attendre(lambda: "a refusé" in f.statusBar().currentMessage())
    assert icom.ptt == 0


def test_rallumer_par_le_serveur(partage):
    f, icom, attendre, port = partage
    ajouter(f, port)
    attendre(lambda: f.marche.text() == "Éteindre" and f.marche.isVisible())
    f.moteur.agir("\\set_powerstat 0")
    attendre(lambda: not icom.allume and f.marche.text() == "Allumer" and f.marche.isVisible(), 30)
    f.marche.click()
    attendre(lambda: icom.allume and f.marche.text() == "Éteindre" and "pilote" in f.texte_etat.text(), 45)


def test_choix_du_serveur(partage, monkeypatch):
    f, icom, attendre, port = partage
    monkeypatch.setattr(serveur_distant, "PORT", port)
    d = choix_radio.ChoixRadio([Radio("Ma radio 1", 1)], "")
    d.ou.setCurrentIndex(1)
    d.show()
    d._valider()
    assert "adresse du serveur" in d.resultat.text() and d.isVisible()
    d.chercher.click()
    attendre(lambda: "trouvé" in d.resultat.text() and d.chercher.isEnabled())
    adresses = [d.serveur.itemData(i) for i in range(d.serveur.count())]
    assert f"127.0.0.1:{port}" in adresses
    d.serveur.setCurrentIndex(adresses.index(f"127.0.0.1:{port}"))
    d.tester.click()
    attendre(lambda: "répond : 14,074000 MHz" in d.resultat.text())
    assert d.nom.text() == "Icom IC-7300 (réseau)"
    d._valider()
    assert d.choisie.serveur == f"127.0.0.1:{port}" and not d.isVisible()


def test_adresses_fausses(app):         # noqa: F811
    with pytest.raises(OSError):
        serveur_distant.infos("127.0.0.1", 1)
    assert moteur.hote_port("192.0.2.1", serveur_distant.PORT) == ("192.0.2.1", 4540)
