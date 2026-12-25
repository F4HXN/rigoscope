"""Radios enregistrées par l'utilisateur, et petits réglages de l'appli."""
from dataclasses import asdict, dataclass, field, fields
import json
import os

from platform_support import config_root

DOSSIER = os.path.join(config_root(), "rigoscope")


@dataclass
class Radio:
    nom: str = ""
    modele: int = 1
    port: str = ""                  # port série, ou hôte:port
    vitesse: int = 0                # 0 : celle prévue par Hamlib
    civ: str = ""                   # adresse CI-V (Icom), en hexadécimal
    ptt: str = "RIG"                # RIG, DTR, RTS ou None
    ptt_port: str = ""
    options: str = ""               # réglages Hamlib en plus : nom=valeur,nom=valeur
    distant: str = ""               # rigctld déjà lancé ailleurs : hôte:port
    serveur: str = ""               # radio partagée par Rigoscope Serveur : hôte:port
    second: bool = False            # ne jamais devenir pilote sur ce serveur
    spectre: bool = True            # demander son spectre à la radio, si elle en a un
    son_pc: str = ""                # PC qui partage le son de la radio ; vide : ce PC
    entree: str = ""                # source PulseAudio / PipeWire
    sortie: str = ""
    extra: dict = field(default_factory=dict)


def _chemin(nom):
    return os.path.join(DOSSIER, nom)


def lire(nom, defaut):
    try:
        with open(_chemin(nom), encoding="utf-8") as f:
            valeur = json.load(f)
        return valeur if isinstance(valeur, type(defaut)) else defaut
    except (OSError, ValueError):
        return defaut


def ecrire(nom, valeur):
    """Écrit à côté puis remplace : un arrêt brutal ne laisse pas un fichier coupé."""
    os.makedirs(DOSSIER, exist_ok=True)
    provisoire = _chemin(nom) + ".tmp"
    with open(provisoire, "w", encoding="utf-8") as f:
        json.dump(valeur, f, ensure_ascii=False, indent=1)
    os.replace(provisoire, _chemin(nom))


def radios():
    connus = {f.name for f in fields(Radio)}
    return [Radio(**{k: v for k, v in r.items() if k in connus})
            for r in lire("radios.json", []) if isinstance(r, dict)]


def garder_radios(liste):
    ecrire("radios.json", [asdict(r) for r in liste])


def options():
    return lire("options.json", {})


def garder_options(**valeurs):
    actuel = options()
    actuel.update(valeurs)
    ecrire("options.json", actuel)
