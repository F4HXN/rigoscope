"""L'appli est tuée net pendant une émission : la radio doit revenir seule en réception."""
import os
import subprocess
import sys
import time

from conftest import RACINE
from icom_simule import IcomSimule

APPLI = """
import sys, time
sys.path.insert(0, sys.argv[1])
from PyQt5 import QtCore
from moteur import Moteur
from profils import Radio
app = QtCore.QCoreApplication([])
m = Moteur(Radio("essai", 3073, sys.argv[2], 115200))
m.valeur.connect(lambda *_: None)
m.start()
time.sleep(2)
m.emettre(True)
time.sleep(60)
"""


def test_appli_tuee_en_emission(tmp_path):
    icom = IcomSimule()
    icom.start()
    appli = subprocess.Popen([sys.executable, "-c", APPLI, RACINE, icom.port],
                             env={**os.environ, "XDG_CONFIG_HOME": str(tmp_path)})

    def attendre(condition, delai):
        limite = time.monotonic() + delai
        while time.monotonic() < limite and not condition():
            time.sleep(0.02)
        return condition()

    assert attendre(lambda: icom.ptt == 1, 15)
    appli.kill()
    appli.wait()
    assert attendre(lambda: icom.ptt == 0, 8)
    icom.arreter()
