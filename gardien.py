"""Veille sur l'appli : si elle est tuée pendant une émission, remet la radio en réception.

Lancé par moteur.py, à part. Il attend la fin de l'appli (son entrée se ferme
alors d'elle-même) ; après un arrêt normal, il n'a rien à faire.
"""
import json
import subprocess
import sys
import time

import profils


def main():
    commande = json.loads(sys.stdin.readline())
    sys.stdin.read()                    # rend la main quand l'appli n'est plus là
    if not profils.lire("emission.json", {}):
        return
    for _ in range(10):
        time.sleep(0.4)                 # rigctld finit de rendre le port
        try:
            if subprocess.run(commande + ["T", "0"], timeout=10, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                profils.ecrire("emission.json", {})
                return
        except (OSError, subprocess.TimeoutExpired):
            pass


if __name__ == "__main__":
    main()
