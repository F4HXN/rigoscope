"""Dialogue avec la radio par Hamlib.

L'appli lance `rigctld`, le programme de Hamlib qui tient la radio, puis lui
parle en réseau local. D'autres logiciels (WSJT-X, fldigi…) peuvent donc s'y
connecter en même temps, en « Hamlib NET rigctl ». Un rigctld déjà lancé,
sur ce PC ou un autre, convient aussi, de même qu'un Rigoscope Serveur.
"""
import collections
import ctypes
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time

from PyQt5 import QtCore

import hamlib_infos
import profils
import serveur_distant
import spectre_icom
from cw_decoder import MORSE

PORT_HAMLIB = 4532
EMISSION_MAX = 180                  # s : l'émission est coupée au-delà
MESURES_TX = ("RFPOWER_METER", "RFPOWER_METER_WATTS", "SWR", "ALC", "COMP_METER", "ID_METER", "VD_METER")
FONCTIONS = ("NB", "NR", "ANF", "MN", "COMP", "VOX", "MON", "LOCK", "TUNER", "TONE", "TSQL",
             "APF", "AIP", "AFC", "SBKIN", "FBKIN", "NB2", "BC", "RIT", "XIT", "DUAL_WATCH", "SATMODE")
ERREURS = {-1: "réglage refusé", -2: "réglage incorrect", -4: "non prévu par Hamlib pour cette radio",
           -5: "la radio ne répond pas", -6: "liaison coupée", -8: "réponse incomprise",
           -9: "la radio a refusé", -11: "non disponible sur cette radio"}
MUETTES = (-5, -6)                  # la radio ne répond plus, par opposition à un refus
CODES = {lettre: code for code, lettre in MORSE.items() if len(lettre) == 1}


class Coupure(OSError):
    pass


def port_libre(prefere=PORT_HAMLIB):
    for port in (prefere, 0):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise OSError("aucun port réseau libre")


def ecoute_bien(pid, port):
    """Vrai si ce programme est seul à tenir le port. Deux rigctld lancés ensemble peuvent
    prendre le même, et Linux répartit alors les connexions entre eux : sans ce contrôle,
    on commanderait la radio de l'autre copie."""
    prises = set()
    with open("/proc/net/tcp") as f:
        for ligne in f.readlines()[1:]:
            champ = ligne.split()
            # 0A : en attente de connexions
            if champ[3] == "0A" and int(champ[1].split(":")[1], 16) == port:
                prises.add(f"socket:[{champ[9]}]")
    if len(prises) != 1:
        return False
    for fd in os.listdir(f"/proc/{pid}/fd"):
        try:
            if os.readlink(f"/proc/{pid}/fd/{fd}") in prises:
                return True
        except OSError:
            continue
    return False


def hote_port(texte, defaut=PORT_HAMLIB):
    hote, deux_points, port = texte.strip().rpartition(":")
    if not deux_points:
        return texte.strip(), defaut
    return hote, int(port)


def _options(radio, port_radio=None):
    """Options communes à rigctl et rigctld ; `port_radio` remplace le port de la radio."""
    options = ["-m", str(radio.modele)]
    if port_radio or radio.port:
        options += ["-r", port_radio or radio.port]
    if radio.vitesse:
        options += ["-s", str(radio.vitesse)]
    if radio.civ:
        options += ["-c", str(int(radio.civ, 16))]
    if radio.ptt and radio.ptt != "RIG":
        options += ["-P", radio.ptt]
        if radio.ptt_port and radio.ptt != "None":
            options += ["-p", radio.ptt_port]
    for reglage in filter(None, (o.strip() for o in radio.options.split(","))):
        options += ["-C", reglage]
    return options


def commande_rigctld(radio, port, port_radio=None):
    return [hamlib_infos.programme("rigctld"), "-T", "127.0.0.1", "-t", str(port), *_options(radio, port_radio)]


def commande_rigctl(radio):
    """Pour un ordre isolé, sans rigctld de l'appli."""
    if radio.serveur or radio.distant:
        hote, port = hote_port(radio.serveur, serveur_distant.PORT) if radio.serveur else hote_port(radio.distant)
        return [hamlib_infos.programme("rigctl"), "-m", "2", "-r", f"{hote}:{port}"]
    return [hamlib_infos.programme("rigctl"), *_options(radio)]


def duree_cw(texte, mots_minute):
    """Durée d'un texte en télégraphie (s) ; un point vaut 1,2 / vitesse."""
    points = 0
    for lettre in texte.upper():
        code = CODES.get(lettre)
        points += (sum(2 if s == "." else 4 for s in code) + 2) if code else 4
    return points * 1.2 / max(mots_minute, 1)


def morceaux_cw(texte, taille=20):
    """Coupe entre les mots : la mémoire du manipulateur des radios est petite."""
    morceaux, ligne = [], ""
    for mot in texte.split():
        while len(mot) > taille:
            if ligne:
                morceaux.append(ligne)
                ligne = ""
            morceaux.append(mot[:taille])
            mot = mot[taille:]
        if ligne and len(ligne) + 1 + len(mot) > taille:
            morceaux.append(ligne)
            ligne = mot
        else:
            ligne = f"{ligne} {mot}".strip()
    return morceaux + ([ligne] if ligne else [])


def _meurt_avec_l_appli():
    # si l'appli est tuée, rigctld s'arrête aussi au lieu de garder le port de la radio
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)


class Client:
    """Une connexion à rigctld, en réponses « étendues » (terminées par RPRT)."""

    def __init__(self, hote, port, delai=8.0):
        self.sock = socket.create_connection((hote, port), timeout=3)
        self.sock.settimeout(delai)
        self.tampon = b""

    def demander(self, commande):
        """(code, lignes) ; code 0 si tout va bien, négatif sinon."""
        try:
            self.sock.sendall(f"+{commande}\n".encode())
            lignes = []
            while True:
                while b"\n" in self.tampon:
                    ligne, self.tampon = self.tampon.split(b"\n", 1)
                    ligne = ligne.decode("utf-8", "replace")
                    if ligne.startswith("RPRT "):
                        return int(ligne[5:]), lignes
                    lignes.append(ligne)
                recu = self.sock.recv(65536)
                if not recu:
                    raise Coupure("rigctld s'est arrêté")
                self.tampon += recu
        except socket.timeout:
            raise Coupure("rigctld ne répond plus") from None
        except OSError as e:
            raise Coupure(str(e)) from e

    def fermer(self):
        self.sock.close()


def champs(lignes):
    """« Mode: USB » → {"Mode": "USB"}, et les valeurs seules dans la clé vide."""
    trouves = {}
    for ligne in lignes[1:]:
        cle, deux_points, valeur = ligne.partition(": ")
        if deux_points:
            trouves[cle] = valeur.strip()
        elif ligne.strip():
            trouves.setdefault("", ligne.strip())
    return trouves


class Moteur(QtCore.QThread):
    etat = QtCore.pyqtSignal(str, bool)             # texte, radio joignable
    message = QtCore.pyqtSignal(str)
    pret = QtCore.pyqtSignal(object)                # Capacites
    valeur = QtCore.pyqtSignal(str, object)         # « freq », « level RF », « func NB »…
    spectre = QtCore.pyqtSignal(object, float, float)

    def __init__(self, radio):
        super().__init__()
        self.radio = radio
        self.caps = hamlib_infos.Capacites()
        self.adresse = ""                   # adresse de rigctld, pour les autres logiciels
        self._marche = True
        self._verrou = threading.Lock()
        self._reglages = collections.OrderedDict()   # clé → commande : la dernière gagne
        self._actions = collections.deque()          # commandes à envoyer toutes, dans l'ordre
        self._reveil = threading.Event()
        self._gel = {}                      # clé réglée à l'instant : on ne relit pas l'ancienne valeur
        self._ptt_voulu = None
        self._emet = False
        self._emet_depuis = 0.0
        self._cw = collections.deque()
        self._cw_libre = 0.0
        self.mots_minute = 20
        self._proc = None
        self._client = None
        self._journal = None
        self._ecoute = None
        self._spectre_mis = False
        self._refus = collections.Counter()
        self._port_dispute = False
        self._silences = 0
        self._refus_suivis = 0
        self._smetre_lu = False
        self._tour = 0
        self._joignable = None
        self._allumer = False
        self.infos = {}                     # état du Rigoscope Serveur, s'il y en a un
        self._infos_a = 0.0

    # --- appelés par la fenêtre ------------------------------------------------
    def regler(self, cle, commande):
        """Réglage : seule la dernière valeur demandée pour cette clé est envoyée."""
        with self._verrou:
            self._reglages[cle] = commande
            self._gel[cle] = time.monotonic() + 1.0
        self._reveil.set()

    def gelee(self, cle):
        """Vrai juste après un réglage : une lecture partie avant porte encore l'ancienne valeur."""
        return self._gel.get(cle, 0) > time.monotonic()

    def agir(self, commande):
        with self._verrou:
            self._actions.append(commande)
        self._reveil.set()

    def frequence(self, hz):
        self.regler("freq", f"F {int(hz)}")

    def mode(self, mode, largeur=0):
        self.regler("mode", f"M {mode} {int(largeur)}")

    def niveau(self, nom, valeur):
        self.regler(f"level {nom}", f"L {nom} {valeur:g}")

    def fonction(self, nom, active):
        self.regler(f"func {nom}", f"U {nom} {int(active)}")

    def allumer(self):
        """Éteinte, la radio n'a plus de liaison : elle est rouverte avec l'ordre de s'allumer."""
        self._allumer = True
        self._reveil.set()

    def emettre(self, oui):
        self._ptt_voulu = oui
        self._reveil.set()

    def cw(self, texte):
        with self._verrou:
            self._cw.extend(morceaux_cw(texte))
        self._reveil.set()

    def arreter_cw(self):
        with self._verrou:
            self._cw.clear()
        self._cw_libre = 0.0
        if self.caps.peut("stop Morse"):
            self.agir("\\stop_morse")

    def arreter(self):
        self._marche = False
        self._reveil.set()
        if not self.wait(12000):
            self._tuer()                    # liaison bloquée : la fermeture n'attend pas plus
            self.wait(2000)

    # --- fil de la radio -------------------------------------------------------
    def run(self):
        gardien = None
        try:
            if not self.radio.serveur:      # un Rigoscope Serveur coupe lui-même l'émission d'un PC disparu
                gardien = self._garder()
            self._boucle()
        except (OSError, ValueError, hamlib_infos.HamlibAbsent) as e:
            self.etat.emit(str(e), False)
        finally:
            if gardien:
                gardien.stdin.close()
                gardien.wait()

    def _boucle(self):
        while self._marche:
            try:
                self._connecter()
                self._dialoguer()
            except hamlib_infos.HamlibAbsent as e:
                self.etat.emit(str(e), False)
                return
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                if self._marche:
                    self._joignable = None
                    self.etat.emit(f"Radio indisponible : {e}", False)
            finally:
                self._raccrocher()
            for _ in range(30):
                if not self._marche:
                    return
                if self._allumer:
                    break
                time.sleep(0.1)

    def _connecter(self):
        self.etat.emit("Allumage de la radio…" if self._allumer else "Connexion à la radio…", False)
        if self.radio.serveur:
            hote, port = hote_port(self.radio.serveur, serveur_distant.PORT)
            self._rejoindre(hote, port)
        elif self.radio.distant:
            hote, port = hote_port(self.radio.distant)
            self._client = Client(hote, port)
        else:
            hote, port = "127.0.0.1", port_libre(0) if self._port_dispute else port_libre()
            self._lancer(port)
            limite = time.monotonic() + 30      # allumer la radio prend une dizaine de secondes
            while self._client is None:
                if self._proc.poll() is not None:
                    raise OSError(self._raison())
                if not self._marche:
                    raise OSError("arrêt")
                try:
                    client = Client(hote, port)
                    if sys.platform == "linux" and not ecoute_bien(self._proc.pid, port):
                        client.fermer()
                        self._port_dispute = True       # au prochain essai, un port au hasard
                        raise PermissionError("port pris par une autre copie")
                    self._client = client
                except PermissionError:
                    raise
                except OSError:
                    if time.monotonic() > limite:
                        raise OSError("rigctld ne démarre pas") from None
                    time.sleep(0.1)
        self.adresse = f"{hote}:{port}"
        code, lignes = self._client.demander("\\dump_caps")
        if code:
            raise OSError("rigctld ne donne pas les capacités de la radio")
        self.caps = hamlib_infos.lire_capacites("\n".join(lignes))
        self._refus.clear()
        self._silences = self._refus_suivis = 0
        self._smetre_lu = False
        # l'appli a pu s'arrêter net pendant une émission : on repasse en réception
        if self.radio.serveur:
            self._emet = False              # le serveur a déjà coupé, et un autre PC émet peut-être
            profils.ecrire("emission.json", {})
        elif self._emet or profils.lire("emission.json", {}).get("radio") == self.radio.nom:
            self._ptt(False)
            self.message.emit("Émission coupée après un arrêt imprévu")
        self.pret.emit(self.caps)
        if self.infos:
            self.valeur.emit("serveur", self.infos)

    def _rejoindre(self, hote, port):
        demande, self._allumer = self._allumer, False
        if demande:
            serveur_distant.allumer(hote, port)
        limite = time.monotonic() + (40 if demande else 0)
        while not (infos := serveur_distant.infos(hote, port))["radio"]:
            if time.monotonic() > limite or not self._marche:
                raise OSError("le serveur répond, mais pas sa radio (éteinte ?)")
            time.sleep(0.5)
        self._client = Client(hote, port)
        annonce = "second" if self.radio.second else "nom"
        nom = "".join(c for c in socket.gethostname() if c.isascii() and c.isprintable())
        if self._client.demander(f"\\serveur_{annonce} {nom}")[0]:
            raise OSError("le serveur a refusé la liaison")
        self._lire_infos()
        if self.radio.spectre and self.infos.get("spectre"):
            self._ecoute = serveur_distant.Spectre(hote, port, self.spectre.emit)
            self._ecoute.start()

    def _lire_infos(self):
        """Notre rôle change quand un autre PC part ou arrive."""
        self._infos_a = time.monotonic()
        code, lignes = self._client.demander("\\serveur_infos")
        if code == 0 and lignes:
            infos = json.loads(lignes[0])
            if infos != self.infos:
                self.infos = infos
                self.valeur.emit("serveur", infos)

    def _garder(self):
        gardien = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "gardien.py")],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   text=True, start_new_session=True)
        gardien.stdin.write(json.dumps(commande_rigctl(self.radio)) + "\n")
        gardien.stdin.flush()
        return gardien

    def _lancer(self, port):
        port_radio = None
        if self.radio.spectre and self.radio.port and self.radio.ptt in ("RIG", "None"):
            caps = hamlib_infos.capacites(self.radio.modele)
            if caps.spectre and caps.nom not in spectre_icom.SANS:
                maxi = 200 if caps.nom in spectre_icom.PAR_BALAYAGE_FORT else 160
                self._ecoute = spectre_icom.Intermediaire(
                    self.radio.port, self.radio.vitesse or max(caps.vitesses, default=115200),
                    self.spectre.emit, maxi)
                self._ecoute.start()
                port_radio = self._ecoute.port
        os.makedirs(profils.DOSSIER, exist_ok=True)
        self._journal = open(os.path.join(profils.DOSSIER, "hamlib.log"), "wb")
        commande = commande_rigctld(self.radio, port, port_radio)
        if self._allumer:
            self._allumer = False
            commande += ["-C", "auto_power_on=1"]
        self._proc = subprocess.Popen(
            commande, stdin=subprocess.DEVNULL,
            stdout=self._journal, stderr=subprocess.STDOUT,
            preexec_fn=_meurt_avec_l_appli if sys.platform == "linux" else None)

    def _raison(self):
        """Pourquoi rigctld s'est arrêté, en clair si on le reconnaît."""
        try:
            with open(os.path.join(profils.DOSSIER, "hamlib.log"), encoding="utf-8", errors="replace") as f:
                texte = f.read()
        except OSError:
            texte = ""
        port = self.radio.port or "le port"
        if "ermission denied" in texte:
            return f"accès refusé à {port} (ajouter l'utilisateur au groupe dialout)"
        if "No such file" in texte or "No such device" in texte:
            return f"{port} n'existe pas : câble débranché ?"
        if "busy" in texte or "lock" in texte.lower() and "failed" in texte:
            return f"{port} est déjà pris par un autre logiciel"
        if "timed out" in texte.lower() or "Communication timed out" in texte:
            return "la radio ne répond pas (allumée ? bonne vitesse ? bon modèle ?)"
        lignes = [l for l in texte.splitlines() if l.strip()]
        return lignes[-1][:160] if lignes else "Hamlib s'est arrêté"

    def _tuer(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(2)

    def _raccrocher(self):
        if self._client:
            try:
                if self._emet:
                    self._ptt(False)
                if self._spectre_mis:
                    self._client.demander("U SPECTRUM 0")
            except OSError:
                pass
            self._client.fermer()
        self._client = None
        self._spectre_mis = False
        self._tuer()
        self._proc = None
        if self._ecoute:
            self._ecoute.arreter()
            self._ecoute = None
        if self._journal:
            self._journal.close()
            self._journal = None

    def _demander(self, commande):
        """Envoie et suit l'état de la liaison ; None si la radio a refusé."""
        code, lignes = self._client.demander(commande)
        if code in MUETTES:
            self._silences += 1
        else:
            self._silences = 0
        # Éteinte, une radio peut tout refuser au lieu de se taire. Hamlib rend alors la fréquence de mémoire
        # presque à chaque fois ; le S-mètre, lui, est toujours demandé à la radio.
        if commande == "l STRENGTH":
            self._smetre_lu = self._smetre_lu or code == 0
            self._refus_suivis = self._refus_suivis + 1 if code else 0
        joignable = self._silences < 3 and not (self._smetre_lu and self._refus_suivis >= 3)
        if joignable != self._joignable:
            self._joignable = joignable
            titre = f"{self.caps.marque} {self.caps.nom}".strip()
            self.etat.emit(f"{titre} connectée" if joignable else "La radio ne répond pas", joignable)
        return code, champs(lignes) if code == 0 else None

    def _envoyer(self, commande):
        code, reponse = self._demander(commande)
        if code:
            self.message.emit(f"{commande.split()[0].lstrip(chr(92))} : {ERREURS.get(code, f'erreur {code}')}")
        return code == 0

    def _ptt(self, oui):
        if oui:
            # noté avant d'émettre : si l'appli tombe, le prochain lancement coupe
            profils.ecrire("emission.json", {"radio": self.radio.nom})
            self._emet = self._envoyer("T 1")
            self._emet_depuis = time.monotonic()
        else:
            for _ in range(3):
                if self._demander("T 0")[0] == 0:
                    self._emet = False
                    break
            else:
                self.message.emit("La radio n'a pas confirmé la fin d'émission : vérifier le poste")
        if not self._emet:
            profils.ecrire("emission.json", {})
        self.valeur.emit("ptt", self._emet)

    def _rapides(self):
        """Lues à chaque tour."""
        lus = self.caps.niveaux_lus
        if self._emet:
            return [f"l {n}" for n in MESURES_TX if n in lus] + (["t"] if self.caps.peut("get PTT") else [])
        demandes = ["f"] if self.caps.peut("get Frequency") else []
        demandes += ["l STRENGTH"] if "STRENGTH" in lus else []
        demandes += ["t"] if self.caps.peut("get PTT") else []
        # le mode, un tour sur trois : assez pour suivre le bouton de la radio
        self._tour = (self._tour + 1) % 3
        demandes += ["m"] if self._tour == 0 and self.caps.peut("get Mode") else []
        return demandes

    def _lentes(self):
        """Lues une par une, à tour de rôle."""
        c = self.caps
        demandes = [d for d, action in (("v", "get VFO"), ("s", "get Split VFO"), ("j", "get RIT"),
                                         ("z", "get XIT"), ("r", "get Repeater Duplex"),
                                         ("o", "get Repeater Offset"), ("c", "get CTCSS")) if c.peut(action)]
        demandes += [f"l {n}" for n in c.niveaux_lus if n in c.niveaux and not n.startswith("SPECTRUM")
                     and n != "BAND_SELECT"]
        demandes += [f"u {n}" for n in FONCTIONS if n in c.fonctions_lues]
        if c.spectre and self.radio.spectre:
            demandes.append("l SPECTRUM_SPAN")
        return demandes

    def _dialoguer(self):
        if self._ecoute and not self.radio.serveur:
            self._demander("U SCOPE 1")
            self._spectre_mis = self._envoyer("U SPECTRUM 1")
        lentes = collections.deque(self._lentes())
        while self._marche:
            if self.radio.serveur and time.monotonic() - self._infos_a > 1.5:
                self._lire_infos()
            if self._ecoute and not self.radio.serveur and self._ecoute.erreur:
                raise OSError(self._ecoute.erreur)
            debut = time.monotonic()
            if self._allumer:
                if not self._joignable and not self.radio.distant:
                    raise OSError("allumage")
                self._allumer = False
                self._envoyer("\\set_powerstat 1")
            self._vider()
            for demande in self._rapides():
                self._lire(demande)
                self._vider()
            for _ in range(min(3, len(lentes))):
                if self._emet:
                    break
                demande = lentes.popleft()
                if self._lire(demande):
                    lentes.append(demande)
                self._vider()
            self._reveil.wait(max(0.02, 0.1 - (time.monotonic() - debut)))
            self._reveil.clear()

    def _vider(self):
        """Envoie ce que la fenêtre a demandé ; le passage en émission d'abord."""
        voulu, self._ptt_voulu = self._ptt_voulu, None
        if not self._marche:
            return
        if voulu is not None and (voulu != self._emet or not voulu):
            self._ptt(voulu)
        if self._emet and time.monotonic() - self._emet_depuis > EMISSION_MAX:
            self._ptt(False)
            self.message.emit(f"Émission coupée au bout de {EMISSION_MAX} s")
        while self._marche and self._ptt_voulu is None:
            with self._verrou:
                if self._actions:
                    cle, commande = None, self._actions.popleft()
                elif self._reglages:
                    cle, commande = self._reglages.popitem(last=False)
                else:
                    break
            if cle:
                self._gel[cle] = time.monotonic() + 1.0
            self._envoyer(commande)
        self._manipuler()

    def _manipuler(self):
        """Télégraphie : le morceau suivant part un peu avant la fin du précédent."""
        maintenant = time.monotonic()
        if maintenant < self._cw_libre - 0.8:
            return
        with self._verrou:
            if not self._cw:
                return
            texte = self._cw.popleft()
        if self._envoyer(f"b {texte}"):
            self._cw_libre = max(maintenant, self._cw_libre) + duree_cw(texte + " ", self.mots_minute)
            self.valeur.emit("cw", texte)
        else:
            with self._verrou:
                self._cw.clear()

    def _lire(self, demande):
        """Lit une valeur et la signale. Faux si la radio la refuse toujours."""
        code, r = self._demander(demande)
        if r is None:
            if code in MUETTES:
                return True
            self._refus[demande] += 1
            return self._refus[demande] < 3
        self._refus[demande] = 0
        for cle, valeur in interpreter(demande, r):
            if self.gelee(cle):
                continue
            if cle == "ptt" and self._emet:
                continue                # notre propre émission : c'est nous qui la terminons
            self.valeur.emit(cle, valeur)
        return True


def interpreter(demande, r):
    """[(clé, valeur)] d'une réponse déjà découpée par champs()."""
    try:
        genre, _, nom = demande.partition(" ")
        if genre == "f":
            return [("freq", int(float(r["Frequency"])))]
        if genre == "m":
            return [("mode", (r["Mode"], int(r["Passband"])))]
        if genre == "l":
            return [(f"level {nom}", float(r[""]))]
        if genre == "u":
            return [(f"func {nom}", r[""] != "0")]
        if genre == "t":
            return [("ptt", r["PTT"] != "0")]
        if genre == "v":
            return [("vfo", r["VFO"])]
        if genre == "s":
            return [("split", r["Split"] != "0")]
        if genre == "j":
            return [("rit", int(r["RIT"]))]
        if genre == "z":
            return [("xit", int(r["XIT"]))]
        if genre == "r":
            return [("relais", {"+": "+", "-": "-"}.get(r["Rptr Shift"], "None"))]
        if genre == "o":
            return [("decalage", int(r["Rptr Offset"]))]
        if genre == "c":
            return [("ctcss", int(r["CTCSS Tone"]))]
    except (KeyError, ValueError):
        pass
    return []
