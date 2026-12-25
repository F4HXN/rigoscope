"""Spectre des Icom récents (IC-7300, 705, 7610, 9700…).

Hamlib sait en théorie transmettre ce spectre, mais en 4.6 son mode
« async » se bloque à l'ouverture de la radio. Ici l'appli se place entre la
radio et Hamlib : elle tient le port série, donne à Hamlib un port virtuel, et
garde au passage les trames du spectre (27 00), que Hamlib ne voit pas.
"""
import os
import pty
import select
import threading
import tty

import numpy as np
import serial

PAR_BALAYAGE_FORT = ("IC-7610", "IC-7850/7851", "IC-785x")      # niveaux de 0 à 200 au lieu de 160
SANS = ("IC-905",)                  # fréquences sur 6 octets, format non vérifié


def bcd_le(octets):
    return sum(((b >> 4) * 10 + (b & 15)) * 100 ** i for i, b in enumerate(octets))


def bcd(octet):
    return (octet >> 4) * 10 + (octet & 15)


class Balayages:
    """Rassemble les trames d'un balayage du récepteur principal."""

    def __init__(self, maxi=160):
        self.maxi = maxi
        self._bords = None
        self._blocs = None

    def trame(self, donnees):
        """`donnees` : ce qui suit 27 00. (niveaux 0 à 100, Hz bas, Hz haut) au dernier bloc, sinon None."""
        if len(donnees) < 3 or donnees[0] != 0:
            return None
        numero, total, contenu = bcd(donnees[1]), bcd(donnees[2]), donnees[3:]
        if numero == 1:
            self._blocs = None
            if len(contenu) < 12:
                return None
            a, b = bcd_le(contenu[1:6]), bcd_le(contenu[6:11])
            self._bords = (a - b, a + b) if contenu[0] == 0 else (a, b)     # 0 : centré, b = demi-largeur
            self._blocs = [contenu[12:]]
        elif self._blocs is not None and numero == len(self._blocs) + 1:
            self._blocs.append(contenu)
        else:
            self._blocs = None          # trame perdue : on attend le balayage suivant
            return None
        if numero != total:
            return None
        points = np.frombuffer(b"".join(self._blocs), np.uint8).astype(np.float32) * 100 / self.maxi
        self._blocs = None
        bas, haut = self._bords
        return (points, float(bas), float(haut)) if len(points) and haut > bas else None


def ouvrir(port, vitesse):
    """Port série, ou hôte:port d'un serveur série (CI-V brut)."""
    if ":" in port and not port.startswith("/"):
        return serial.serial_for_url(f"socket://{port}", timeout=0.1)
    ser = serial.Serial(None, vitesse, timeout=0.1, write_timeout=1, exclusive=True)
    ser.dtr = ser.rts = False           # levées à l'ouverture, ces lignes peuvent faire émettre
    ser.port = port
    ser.open()
    return ser


class Intermediaire(threading.Thread):
    def __init__(self, port, vitesse, recu, maxi=160):
        super().__init__(daemon=True)
        self.ser = ouvrir(port, vitesse)
        self.maitre, self._esclave = pty.openpty()
        tty.setraw(self.maitre)
        tty.setraw(self._esclave)
        self.port = os.ttyname(self._esclave)       # à donner à Hamlib
        self.recu = recu
        self.balayages = Balayages(maxi)
        self.erreur = ""
        self.actif = True
        self._tampon = b""

    def start(self):
        super().start()
        self._aller = threading.Thread(target=self._vers_la_radio, daemon=True)
        self._aller.start()

    def _vers_la_radio(self):
        while self.actif:
            try:
                if select.select([self.maitre], [], [], 0.2)[0]:
                    self.ser.write(os.read(self.maitre, 4096))
            except (OSError, ValueError, serial.SerialException) as e:
                self._panne(e)

    def run(self):
        while self.actif:
            try:
                recu = self.ser.read(1)
                recu += self.ser.read(min(self.ser.in_waiting, 4096)) if recu else b""
                self.filtrer(recu)
            except (OSError, ValueError, TypeError, serial.SerialException) as e:
                self._panne(e)

    def _panne(self, erreur):
        if self.actif:
            self.erreur = f"liaison avec la radio coupée ({erreur})"
            self.actif = False

    def filtrer(self, recu):
        self._tampon += recu
        while b"\xfd" in self._tampon:
            trame, self._tampon = self._tampon.split(b"\xfd", 1)
            corps = trame.lstrip(b"\xfe")
            if len(corps) > 4 and corps[2:4] == b"\x27\x00":
                balayage = self.balayages.trame(corps[4:])
                if balayage:
                    self.recu(*balayage)
            else:
                os.write(self.maitre, trame + b"\xfd")
        if len(self._tampon) > 8192:
            self._tampon = b""          # mauvaise vitesse : que du bruit

    def arreter(self):
        self.actif = False
        for fil in (self, self._aller):
            if fil is not threading.current_thread():
                fil.join(2)
        self.ser.close()
        os.close(self.maitre)
        os.close(self._esclave)
