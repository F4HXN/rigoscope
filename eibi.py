"""Identification des stations OC/PO d'après la base EiBi (horaires mondiaux des émissions).

Le fichier de la saison vient de http://www.eibispace.de ; il est mis en cache et rafraîchi tous
les 10 jours (fonctionne ensuite hors ligne).
"""
import os
import time
import urllib.request

from PyQt5 import QtCore

SOURCES = ("http://www.eibispace.de/dx/",)
MAX_AGE = 10 * 86400

# quelques codes de langue EiBi vers un libellé lisible (les autres restent tels quels)
LANGUES = {"E": "anglais", "F": "français", "G": "allemand", "S": "espagnol", "A": "arabe",
           "C": "chinois", "R": "russe", "I": "italien", "P": "portugais", "D": "néerlandais",
           "TU": "turc", "V": "vietnamien", "Q": "persan", "HI": "hindi", "J": "japonais",
           "K": "coréen", "U": "ourdou", "PO": "polonais", "SW": "swahili", "GR": "grec"}


def _saison(t=None):
    """Fichier EiBi de la saison en cours (le nom change deux fois par an)."""
    t = t or time.gmtime()
    m = t.tm_mon
    if 4 <= m <= 9:
        return f"sked-a{t.tm_year % 100:02d}.csv"
    an = t.tm_year if m >= 10 else t.tm_year - 1
    return f"sked-b{an % 100:02d}.csv"


def telecharger(cache):
    """Télécharge le fichier s'il manque ou date de plus de 10 jours. Renvoie le chemin ou None."""
    try:
        frais = os.path.getsize(cache) > 10000 and time.time() - os.path.getmtime(cache) < MAX_AGE
    except OSError:
        frais = False
    if frais:
        return cache
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    for base in SOURCES:
        url = base if base.endswith(".csv") else base + _saison()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rigoscope"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            if len(data) > 10000:
                with open(cache, "wb") as f:
                    f.write(data)
                return cache
        except Exception:
            continue
    return cache if os.path.exists(cache) else None


def _min(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[2:])


def charger(cache):
    """Lit le CSV EiBi -> {kHz entier: [(début_min, fin_min, nom, langue, cible), ...]}."""
    index = {}
    if not cache or not os.path.exists(cache):
        return index
    try:
        with open(cache, encoding="latin-1") as fichier:
            fichier.readline()                      # ligne d'en-tête (largeurs de colonnes)
            for ligne in fichier:
                c = ligne.rstrip("\n").split(";")
                if len(c) < 7 or not c[0] or not c[4].strip():
                    continue
                try:
                    k = int(round(float(c[0])))
                except ValueError:
                    continue
                plage = c[1].strip()
                try:
                    deb, fin = _min(plage[:4]), _min(plage[5:9])
                except (ValueError, IndexError):
                    deb, fin = 0, 1440
                index.setdefault(k, []).append((deb, fin, c[4].strip(), c[5].strip(), c[6].strip()))
    except OSError:
        return {}
    return index


def station(index, khz, minutes_utc):
    """Station(s) émettant sur kHz à l'heure UTC : (nom, langue, cible, nb_autres) ou None."""
    if not index:
        return None
    k = int(round(khz))
    for ecart in (0, 1, 2):                          # exact d'abord, puis +/-1, +/-2 kHz
        trouves, vus = [], set()
        for dk in ((0,) if ecart == 0 else (ecart, -ecart)):
            for deb, fin, nom, lng, cible in index.get(k + dk, ()):
                actif = (deb <= minutes_utc < fin) if deb <= fin else (minutes_utc >= deb or minutes_utc < fin)
                if actif and nom not in vus:
                    vus.add(nom)
                    trouves.append((nom, lng, cible))
        if trouves:
            nom, lng, cible = trouves[0]
            return nom, lng, cible, len(trouves) - 1
    return None


def minutes_utc():
    g = time.gmtime()
    return g.tm_hour * 60 + g.tm_min


def texte_station(r):
    """Met en forme le résultat de station() : « 📻 Nom · langue, cible (+N) »."""
    if not r:
        return ""
    nom, lng, cible, autres = r
    bouts = []
    if lng:
        bouts.append(LANGUES.get(lng, lng))
    if cible:
        bouts.append(cible)
    txt = "\U0001F4FB " + nom
    if bouts:
        txt += "  ·  " + ", ".join(bouts)
    if autres:
        txt += f"   (+{autres})"
    return txt


class Chargeur(QtCore.QThread):
    """Télécharge (si besoin) et lit la base EiBi dans un fil à part."""
    prete = QtCore.pyqtSignal(dict)

    def __init__(self, cache, parent=None):
        super().__init__(parent)
        self._cache = cache

    def run(self):
        self.prete.emit(charger(telecharger(self._cache)))
