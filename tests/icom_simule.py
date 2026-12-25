"""Faux IC-7300 sur un port série virtuel : assez de CI-V pour essayer l'appli
et le spectre sans toucher à une vraie radio."""
import math
import os
import pty
import random
import select
import threading
import time
import tty


def bcd_le(valeur, taille=5):
    return bytes((valeur // 10 ** (2 * i + 1) % 10) << 4 | valeur // 10 ** (2 * i) % 10 for i in range(taille))


def lire_bcd(octets):
    return sum(((b >> 4) * 10 + (b & 15)) * 100 ** i for i, b in enumerate(octets))


def niveau(v):
    return bytes((v // 100, (v // 10 % 10) << 4 | v % 10))


class IcomSimule(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.maitre, self.esclave = pty.openpty()
        tty.setraw(self.maitre)
        tty.setraw(self.esclave)
        self.port = os.ttyname(self.esclave)
        self.freq = [14_074_000, 7_100_000]
        self.mode = [[1, 1, 1], [0, 0, 1]]      # mode, data, filtre
        self.vfo = 0
        self.split = 0
        self.ptt = 0
        self.niveaux = {1: 60, 2: 255, 3: 0, 0x0A: 128, 0x0B: 100, 0x0C: 90}
        self.fonctions = {}
        self.spectre = False
        self.cw = []
        self.ptt_vus = []
        self.muet = False
        self.allume = True
        self.actif = True

    def envoyer(self, *donnees):
        os.write(self.maitre, bytes([0xFE, 0xFE, 0xE0, 0x94, *donnees, 0xFD]))

    def run(self):
        tampon = b""
        prochain = time.monotonic()
        while self.actif:
            if select.select([self.maitre], [], [], 0.02)[0]:
                try:
                    tampon += os.read(self.maitre, 512)
                except OSError:
                    return
            while b"\xfd" in tampon:
                trame, tampon = tampon.split(b"\xfd", 1)
                reveil = len(trame) - len(trame.lstrip(b"\xfe"))
                trame = trame.lstrip(b"\xfe")
                if not self.allume and trame[2:] == b"\x18\x01" and reveil >= 100:
                    self.allume = True          # réveillée par une longue suite de FE
                    self.envoyer(0xFB)
                    continue
                if not self.allume:
                    self.envoyer(0xFA)
                    continue
                if len(trame) >= 3 and trame[0] == 0x94 and not self.muet:
                    self.repondre(trame[2], trame[3:])
            if self.allume and self.spectre and time.monotonic() > prochain and not self.muet:
                prochain = time.monotonic() + 0.1
                self.balayage()

    def balayage(self):
        points = [max(0, min(160, int(random.gauss(12, 4) + 110 * math.exp(-((i - 300) / 3) ** 2)
                                       + 70 * math.exp(-((i - 150) / 5) ** 2)))) for i in range(475)]
        self.envoyer(0x27, 0, 0, 1, 0x11, 0, *bcd_le(self.freq[self.vfo]), *bcd_le(25000), 0)
        for n in range(10):
            bloc = points[n * 50:(n + 1) * 50]
            numero = n + 2
            self.envoyer(0x27, 0, 0, (numero // 10) << 4 | numero % 10, 0x11, *bloc)

    def repondre(self, cmd, d):
        ok = lambda: self.envoyer(0xFB)
        v = self.vfo
        if cmd == 0x03:
            self.envoyer(3, *bcd_le(self.freq[v]))
        elif cmd in (0x05, 0x00) and len(d) == 5:
            self.freq[v] = lire_bcd(d)
            ok()
        elif cmd == 0x04:
            self.envoyer(4, self.mode[v][0], self.mode[v][2])
        elif cmd in (0x06, 0x01) and d:
            self.mode[v] = [d[0], 0, d[1] if len(d) > 1 else 1]
            ok()
        elif cmd == 0x07:
            if d and d[0] in (0, 1):
                self.vfo = d[0]
            elif d and d[0] == 0xB0:
                self.freq.reverse()
                self.mode.reverse()
            elif d and d[0] == 0xA0:
                self.freq[1 - v] = self.freq[v]
            ok()
        elif cmd == 0x0F:
            if d:
                self.split = d[0]
                ok()
            else:
                self.envoyer(0x0F, self.split)
        elif cmd == 0x14 and d:
            if len(d) == 3:
                self.niveaux[d[0]] = d[1] * 100 + (d[2] >> 4) * 10 + (d[2] & 15)
                ok()
            else:
                self.envoyer(0x14, d[0], *niveau(self.niveaux.get(d[0], 128)))
        elif cmd == 0x15 and d:
            valeurs = {2: 130 + random.randint(-20, 20), 0x11: 143, 0x12: 40, 0x13: 60, 0x14: 0, 0x15: 160, 0x16: 120}
            if d[0] == 1:
                self.envoyer(0x15, 1, 1)
            else:
                self.envoyer(0x15, d[0], *niveau(valeurs.get(d[0], 0) if d[0] == 2 or self.ptt else 0))
        elif cmd in (0x16, 0x21) and d:
            if len(d) > 1:
                self.fonctions[cmd, d[0]] = bytes(d[1:])
                ok()
            else:
                self.envoyer(cmd, d[0], *self.fonctions.get((cmd, d[0]), b"\0" * (3 if (cmd, d[0]) == (0x21, 0) else 1)))
        elif cmd == 0x11:
            if d:
                self.fonctions[0x11] = d[0]
                ok()
            else:
                self.envoyer(0x11, self.fonctions.get(0x11, 0))
        elif cmd == 0x17:
            self.cw.append(bytes(d))
            ok()
        elif cmd == 0x18 and not d:
            self.envoyer(0x18, 1)
        elif cmd == 0x18:
            ok()
            self.allume = bool(d[0])
            self.ptt = 0
        elif cmd == 0x19:
            self.envoyer(0x19, 0, 0x94)
        elif cmd == 0x1A and d[:1] == b"\x03":
            if len(d) > 1:
                self.fonctions["largeur"] = d[1]
                ok()
            else:
                self.envoyer(0x1A, 3, self.fonctions.get("largeur", 0x34))
        elif cmd == 0x1A and d[:1] == b"\x06":
            if len(d) > 1:
                self.mode[v][1] = d[1]
                ok()
            else:
                self.envoyer(0x1A, 6, self.mode[v][1], self.mode[v][2] if self.mode[v][1] else 0)
        elif cmd == 0x1C and d:
            if len(d) > 1:
                if d[0] == 0:
                    self.ptt = d[1]
                    self.ptt_vus.append(d[1])
                ok()
            else:
                self.envoyer(0x1C, d[0], self.ptt if d[0] == 0 else 0)
        elif cmd == 0x25 and d:
            n = v if d[0] == 0 else 1 - v
            if len(d) > 1:
                self.freq[n] = lire_bcd(d[1:])
                ok()
            else:
                self.envoyer(0x25, d[0], *bcd_le(self.freq[n]))
        elif cmd == 0x26 and d:
            n = v if d[0] == 0 else 1 - v
            if len(d) > 1:
                self.mode[n] = [d[1], d[2] if len(d) > 2 else 0, d[3] if len(d) > 3 else 1]
                ok()
            else:
                self.envoyer(0x26, d[0], *self.mode[n])
        elif cmd == 0x27 and d:
            if d[0] == 0x11 and len(d) > 1:
                self.spectre = bool(d[1])
                ok()
            elif d[0] == 0x15 and len(d) == 2:
                self.envoyer(0x27, 0x15, 0, *bcd_le(25000))
            elif len(d) > 2 or d[0] == 0x10 and len(d) > 1:
                ok()
            else:
                self.envoyer(0x27, d[0], *(d[1:2]), 0)
        else:
            self.envoyer(0xFA)

    def arreter(self):
        self.actif = False


if __name__ == "__main__":
    poste = IcomSimule()
    poste.start()
    print(poste.port, flush=True)
    poste.join()
