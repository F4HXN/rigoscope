"""Ce que Hamlib sait des radios : la liste des modèles et leurs capacités.

Tout vient de la commande `rigctl` : la liste suit donc la version de Hamlib
installée, sans rien à tenir à jour ici.
"""
from dataclasses import dataclass, field
import re
import shutil
import subprocess

MODES_AFFICHES = {"PKTUSB": "USB-D", "PKTLSB": "LSB-D", "PKTFM": "FM-D", "PKTAM": "AM-D",
                  "PKTFMN": "FMN-D", "CWR": "CW-R", "RTTYR": "RTTY-R", "PSKR": "PSK-R"}
MODES_HAMLIB = {v: k for k, v in MODES_AFFICHES.items() if v not in ("FM-D", "AM-D")}
# ces modèles ne sont pas des postes : essai, ou simples passerelles vers un autre programme
ESSAIS = {1, 6}


class HamlibAbsent(RuntimeError):
    pass


@dataclass
class Modele:
    numero: int
    marque: str
    nom: str
    etat: str

    @property
    def titre(self):
        return f"{self.marque} {self.nom}".strip() or f"Modèle {self.numero}"


@dataclass
class Capacites:
    """Capacités d'une radio, lues dans le texte de `dump_caps`."""
    marque: str = ""
    nom: str = ""
    liaison: str = ""
    vitesses: tuple = ()
    asynchrone: bool = False
    modes: list = field(default_factory=list)
    vfos: list = field(default_factory=list)
    operations: set = field(default_factory=set)
    fonctions_lues: set = field(default_factory=set)
    fonctions: set = field(default_factory=set)
    niveaux_lus: dict = field(default_factory=dict)     # nom → (min, max, pas)
    niveaux: dict = field(default_factory=dict)
    preamplis: list = field(default_factory=list)
    attenuateurs: list = field(default_factory=list)
    agc: list = field(default_factory=list)             # (valeur, nom)
    ctcss: list = field(default_factory=list)           # dixièmes de Hz
    dcs: list = field(default_factory=list)
    reception: list = field(default_factory=list)       # (bas, haut) en Hz
    emission: list = field(default_factory=list)
    largeurs: dict = field(default_factory=dict)        # mode → largeurs (Hz)
    spans: list = field(default_factory=list)
    rit_max: int = 0
    xit_max: int = 0
    possible: set = field(default_factory=set)          # « set PTT », « send Morse »…

    def peut(self, action):
        return action in self.possible

    def couvre(self, hz):
        return not self.reception or any(bas <= hz <= haut for bas, haut in self.reception)

    @property
    def spectre(self):
        return self.asynchrone and "SPECTRUM" in self.fonctions


def programme(nom):
    chemin = shutil.which(nom)
    if not chemin:
        raise HamlibAbsent(f"« {nom} » est introuvable. Installer Hamlib : sudo apt install libhamlib-utils")
    return chemin


def _sortie(*options, delai=10):
    return subprocess.run([programme("rigctl"), *options], capture_output=True, timeout=delai,
                          stdin=subprocess.DEVNULL).stdout.decode("utf-8", "replace")


def version():
    return " ".join(_sortie("--version").split()[1:3])


def lire_liste(texte):
    """Modèles du tableau de `rigctl -l`. Les colonnes sont repérées par l'en-tête :
    marque et nom peuvent contenir des espaces ou manquer."""
    lignes = texte.splitlines()
    entete = next((l for l in lignes if "Mfg" in l and "Model" in l), None)
    if entete is None:
        return []
    marque, nom, ver, etat, macro = (entete.index(m) for m in ("Mfg", "Model", "Version", "Status", "Macro"))
    modeles = []
    for ligne in lignes[lignes.index(entete) + 1:]:
        numero = ligne[:marque].strip()
        if numero.isdigit():
            modeles.append(Modele(int(numero), ligne[marque:nom].strip(), ligne[nom:ver].strip(),
                                  ligne[etat:macro].strip()))
    return modeles


def modeles():
    return sorted(lire_liste(_sortie("-l")), key=lambda m: (m.marque.lower(), m.nom.lower()))


def _nombre(texte):
    valeur = float(texte)
    return int(valeur) if valeur == int(valeur) else valeur


def _niveaux(texte):
    trouves = {}
    for nom, bas, haut, pas in re.findall(r"(\w+)\((-?[\d.]+?)\.\.(-?[\d.]+)/(-?[\d.]+)\)", texte):
        trouves[nom] = (float(bas), float(haut), float(pas))
    return trouves


def _hz(texte):
    nombre, unite = texte.split()
    return round(float(nombre) * {"Hz": 1, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}[unite])


def lire_capacites(texte):
    c = Capacites()
    section = None
    for ligne in texte.splitlines():
        cle, _, reste = ligne.partition(":")
        reste = reste.strip()
        if not ligne.startswith("\t"):
            section = cle
        if cle == "Model name":
            c.nom = reste
        elif cle == "Mfg name":
            c.marque = reste
        elif cle == "Port type":
            c.liaison = reste
        elif cle == "Serial speed":
            m = re.match(r"(\d+)\.\.(\d+)", reste)
            if m:
                c.vitesses = (int(m[1]), int(m[2]))
        elif cle == "Has async data support":
            c.asynchrone = reste == "Y"
        elif cle == "Mode list" and "None" not in reste:
            c.modes = reste.split()
        elif cle == "VFO list" and not ligne.startswith("\t"):
            c.vfos = reste.split()
        elif cle == "VFO Ops":
            c.operations = set(reste.split())
        elif cle == "Get functions":
            c.fonctions_lues = set(reste.split())
        elif cle == "Set functions":
            c.fonctions = set(reste.split())
        elif cle == "Get level":
            c.niveaux_lus = _niveaux(reste)
        elif cle == "Set level":
            c.niveaux = _niveaux(reste)
        elif cle == "Preamp":
            c.preamplis = [int(v) for v in re.findall(r"(\d+)dB", reste)]
        elif cle == "Attenuator":
            c.attenuateurs = [int(v) for v in re.findall(r"(\d+)dB", reste)]
        elif cle == "AGC levels":
            c.agc = [(int(v), n) for v, n in re.findall(r"(\d+)=(\w+)", reste) if n != "NONE"]
        elif cle == "CTCSS":
            c.ctcss = [round(float(v) * 10) for v in re.findall(r"\d+\.\d", reste)]
        elif cle == "DCS":
            c.dcs = [int(v) for v in re.findall(r"\d+", reste.split(",")[0])]
        elif cle in ("Max RIT", "Max XIT"):
            m = re.search(r"/\+([\d.]+) ?(k?Hz)", reste)
            if m:
                maxi = round(float(m[1]) * (1000 if m[2] == "kHz" else 1))
                if cle == "Max RIT":
                    c.rit_max = maxi
                else:
                    c.xit_max = maxi
        elif cle == "Spectrum spans":
            c.spans = [int(v) for v in reste.split() if v.isdigit()]
        elif cle.startswith("Can ") and reste in ("Y", "E"):
            c.possible.add(cle[4:])
        elif ligne.startswith("\t") and section:
            plage = re.match(r"\t(\d+) Hz - (\d+) Hz", ligne)
            if plage:
                liste = (c.reception if section.startswith("RX ranges") else
                         c.emission if section.startswith("TX ranges") else None)
                bornes = (int(plage[1]), int(plage[2]))
                if liste is not None and bornes not in liste and bornes[1] > bornes[0]:
                    liste.append(bornes)
            elif section == "Filters" and not cle.strip().startswith("ANY"):
                try:
                    largeur = _hz(cle.strip())
                except (ValueError, KeyError):
                    continue
                for mode in reste.split():
                    if largeur not in c.largeurs.setdefault(mode, []):
                        c.largeurs[mode].append(largeur)
    for largeurs in c.largeurs.values():
        largeurs.sort(reverse=True)
    return c


def capacites(numero):
    """Capacités d'un modèle, sans radio branchée."""
    return lire_capacites(_sortie("-m", str(numero), "-u"))


def mode_affiche(mode):
    return MODES_AFFICHES.get(mode, mode)


def mode_hamlib(mode, modes):
    """Nom Hamlib d'un mode affiché, parmi ceux de la radio."""
    if mode in modes:
        return mode
    return next((m for m in modes if mode_affiche(m) == mode), MODES_HAMLIB.get(mode, mode))
