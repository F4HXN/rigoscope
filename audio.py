"""Son de la radio par PulseAudio / PipeWire : spectre, écoute, émission."""
import json
import subprocess
import threading
import time
import wave

import numpy as np
from PyQt5 import QtCore

import serveur_distant

RATE = 48000
FFT = 4096
PAS = 1600                          # 30 spectres par seconde
HZ_PAR_CASE = RATE / FFT
PORT_SON = 4713
TUNNEL_RX, TUNNEL_TX = "rigoscope_rx", "rigoscope_tx"
ECOUTE, VERS_RADIO = "rigoscope_ecoute", "rigoscope_vers_radio"


class SonIndisponible(RuntimeError):
    pass


def _pactl(*args, serveur="", delai=6):
    cmd = ["pactl"] + (["-s", f"tcp:{serveur}:{PORT_SON}"] if serveur else []) + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=delai)
    except FileNotFoundError:
        raise SonIndisponible("pactl est introuvable (paquet pulseaudio-utils)") from None
    except subprocess.TimeoutExpired:
        raise SonIndisponible("le serveur de son ne répond pas") from None
    if r.returncode:
        raise SonIndisponible(r.stderr.strip() or "commande de son refusée")
    return r.stdout


def _liste(genre, serveur):
    trouves = []
    for objet in json.loads(_pactl("-f", "json", "list", genre, serveur=serveur) or "[]"):
        nom = objet["name"]
        if nom.endswith(".monitor") or nom.startswith("rigoscope_"):
            continue
        texte = objet.get("properties", {}).get("device.description")
        trouves.append((nom, texte if texte and texte != "(null)" else nom))
    return trouves


def entrees(serveur=""):
    return _liste("sources", serveur)


def sorties(serveur=""):
    return _liste("sinks", serveur)


def decharger(modules):
    for module in reversed(modules):
        try:
            _pactl("unload-module", module)
        except SonIndisponible:
            pass


def nettoyer():
    """Retire les liaisons de son laissées par un arrêt brutal de l'appli."""
    restes = [l.split()[0] for l in _pactl("list", "modules", "short").splitlines() if "rigoscope_" in l]
    decharger(restes)


def tunnels(serveur, entree, sortie):
    """Amène ici le son d'une radio branchée sur un autre PC : (entrée, sortie, modules)."""
    modules = []
    try:
        for genre, nom, objet, local in (("source", "source_name", entree, TUNNEL_RX),
                                         ("sink", "sink_name", sortie, TUNNEL_TX)):
            if objet:
                modules.append(_pactl("load-module", f"module-tunnel-{genre}", f"server=tcp:{serveur}:{PORT_SON}",
                                      f"{genre}={objet}", f"{nom}={local}", delai=10).strip())
    except SonIndisponible:
        decharger(modules)
        raise
    return (TUNNEL_RX if entree else ""), (TUNNEL_TX if sortie else ""), modules


def sortie_virtuelle(nom, titre):
    """Sortie sans haut-parleur ; ce qui y est joué se relit sur « nom.monitor »."""
    return _pactl("load-module", "module-null-sink", f"sink_name={nom}", f"rate={RATE}", "channels=1",
                  f"sink_properties=device.description={titre}").strip()


def relier(source, sortie, nom, retard=60):
    """Renvoie une entrée vers une sortie ; renvoie le module à décharger ensuite."""
    return _pactl("load-module", "module-loopback", f"source={source}", f"sink={sortie}",
                  f"latency_msec={retard}", "source_dont_move=true", "sink_dont_move=true",
                  f"sink_input_properties=node.name={nom}").strip()


def _flux(nom):
    for flux in json.loads(_pactl("-f", "json", "list", "sink-inputs") or "[]"):
        if flux.get("properties", {}).get("node.name") == nom:
            return str(flux["index"])
    return None


def regler_flux(nom, volume=None, muet=None):
    index = _flux(nom)
    if index is None:
        return
    if volume is not None:
        _pactl("set-sink-input-volume", index, f"{int(volume)}%")
    if muet is not None:
        _pactl("set-sink-input-mute", index, "1" if muet else "0")


def jouer(fichier, sortie):
    return subprocess.Popen(["paplay", f"--device={sortie}", "--client-name=Rigoscope", fichier],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


class Lecteur(QtCore.QThread):
    """Lit le son de la radio : spectre, niveau, décodeur, enregistrement."""
    spectre = QtCore.pyqtSignal(object, float)
    panne = QtCore.pyqtSignal(str)
    decode = QtCore.pyqtSignal(str)
    etat_decodeur = QtCore.pyqtSignal(str, float, bool)

    def __init__(self, source):
        super().__init__()
        self.source = source
        self.decodeur = None
        self._proc = None
        self._marche = True
        self._verrou = threading.Lock()
        self._fichier = None
        self.trames = 0

    def run(self):
        try:
            self._proc = subprocess.Popen(
                ["parec", "--raw", f"--device={self.source}", "--format=s16le", f"--rate={RATE}",
                 "--channels=1", "--latency-msec=20", "--client-name=Rigoscope"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            self.panne.emit(f"Son indisponible : {e}")
            return
        fenetre = np.hanning(FFT).astype(np.float32)
        norme = fenetre.sum() / 2
        tampon = np.zeros(FFT, np.float32)
        while self._marche:
            octets = self._proc.stdout.read(PAS * 2)
            if len(octets) < PAS * 2:
                if self._marche:
                    erreur = self._proc.stderr.read().decode(errors="replace").strip()
                    self.panne.emit(f"Son de la radio coupé {erreur}".strip())
                break
            with self._verrou:
                if self._fichier:
                    self._fichier.writeframes(octets)
                    self.trames += PAS
            x = np.frombuffer(octets, "<i2").astype(np.float32) / 32768
            tampon = np.concatenate((tampon[PAS:], x))
            db = 20 * np.log10(np.abs(np.fft.rfft(tampon * fenetre)) / norme + 1e-10)
            niveau = 20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-10)
            self.spectre.emit(db.astype(np.float32), float(niveau))
            decodeur = self.decodeur
            if decodeur:
                try:
                    decodeur.track_pitch(db, HZ_PAR_CASE)
                    texte = decodeur.feed(x)
                    if texte:
                        self.decode.emit(str(texte))
                    self.etat_decodeur.emit(decodeur.status(), float(decodeur.pitch or 0), bool(decodeur.has_signal))
                except (ValueError, IndexError, ZeroDivisionError, FloatingPointError) as e:
                    self.decodeur = None
                    self.etat_decodeur.emit(f"décodeur arrêté : {e}", 0.0, False)
        self._proc.terminate()

    def enregistrer(self, chemin):
        fichier = wave.open(chemin, "wb")
        fichier.setnchannels(1)
        fichier.setsampwidth(2)
        fichier.setframerate(RATE)
        with self._verrou:
            self._fichier, self.trames = fichier, 0

    def arreter_enregistrement(self):
        with self._verrou:
            fichier, self._fichier = self._fichier, None
        if fichier:
            fichier.close()

    def arreter(self):
        self._marche = False
        self.arreter_enregistrement()
        if self._proc:
            self._proc.terminate()
        self.wait(2000)


class Liaisons:
    """Son de la radio choisie : tunnels, écoute sur le PC, micro vers la radio."""

    def __init__(self):
        self.entree = self.sortie = ""
        self._tunnels = []
        self._ecoute = None
        self._micro = None
        self._fils = []

    def ouvrir_serveur(self, hote, port, infos):
        """Son d'une radio tenue par Rigoscope Serveur."""
        if infos["son"]:
            self._tunnels.append(sortie_virtuelle(TUNNEL_RX, "Rigoscope_reception"))
            self._fils.append(serveur_distant.Reception(hote, port, TUNNEL_RX))
            self.entree = f"{TUNNEL_RX}.monitor"
        if infos["micro"] and infos["emission"]:
            self._tunnels.append(sortie_virtuelle(TUNNEL_TX, "Rigoscope_emission"))
            self._fils.append(serveur_distant.Emission(hote, port, f"{TUNNEL_TX}.monitor"))
            self.sortie = TUNNEL_TX
        for fil in self._fils:
            fil.start()

    def ouvrir(self, radio):
        self.entree, self.sortie = radio.entree, radio.sortie
        if radio.son_pc and (radio.entree or radio.sortie):
            self.entree = self.sortie = ""
            self.entree, self.sortie, self._tunnels = tunnels(radio.son_pc, radio.entree, radio.sortie)

    def ecouter(self, haut_parleur, volume):
        self.couper_ecoute()
        self._ecoute = relier(self.entree, haut_parleur, ECOUTE)
        time.sleep(0.2)                 # le flux apparaît un peu après le module
        regler_flux(ECOUTE, volume, False)

    def couper_ecoute(self):
        if self._ecoute:
            decharger([self._ecoute])
            self._ecoute = None

    @property
    def ecoute(self):
        return self._ecoute is not None

    def micro(self, source):
        self.couper_micro()
        self._micro = relier(source, self.sortie, VERS_RADIO, 40)

    def couper_micro(self):
        if self._micro:
            decharger([self._micro])
            self._micro = None

    def fermer(self):
        self.couper_micro()
        self.couper_ecoute()
        for fil in self._fils:
            fil.arreter()
        self._fils = []
        decharger(self._tunnels)
        self._tunnels = []
        self.entree = self.sortie = ""
