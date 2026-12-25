"""Radio partagée par « Rigoscope Serveur » sur un autre PC.

Le serveur parle comme rigctld, avec en plus des lignes « \\serveur_… » : son
état, le spectre et le son de la radio.
"""
import collections
import fcntl
import ipaddress
import json
import socket
import subprocess
import threading
import time

import numpy as np

PORT = 4540
DEMANDE = b"RIGOSCOPE ?"
RATE = 48000
BLOC = RATE // 50 * 2               # 20 ms, 16 bits mono
AVANCE_MAX = 15                     # blocs en attente (300 ms) : au-delà, on saute pour rester à l'heure


def ouvrir(hote, port, premiere, delai=5.0):
    """Liaison dont la première ligne dit au serveur ce qu'on veut."""
    s = socket.create_connection((hote, port), timeout=3)
    s.settimeout(delai)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.sendall(premiere.encode() + b"\n")
    return s


def infos(hote, port):
    """État du serveur ; OSError si ce n'en est pas un ou s'il nous refuse."""
    with ouvrir(hote, port, "+\\serveur_infos") as s, s.makefile("rb") as f:
        ligne = f.readline(20000)
    if not ligne:
        raise OSError("le serveur refuse ce PC")
    try:
        lu = json.loads(ligne)
        if lu["serveur"] and "modele" in lu:
            return lu
    except (ValueError, KeyError, TypeError):
        pass
    raise OSError("ce n'est pas un Rigoscope Serveur (pour rigctld : « Hamlib sur un autre PC »)")


def allumer(hote, port):
    with ouvrir(hote, port, "+\\serveur_marche") as s, s.makefile("rb") as f:
        if f.readline(200).strip() != b"RPRT 0":
            raise OSError("le serveur refuse d'allumer la radio : un autre PC la pilote")


def _voisins():
    """Adresses du réseau local. Le pare-feu laisse entrer la réponse à une question posée en direct,
    pas toujours celle à une question en diffusion."""
    try:
        cartes = json.loads(subprocess.run(["ip", "-j", "-4", "addr", "show", "up"], capture_output=True, timeout=3).stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    voisins = []
    for carte in cartes:
        if carte["ifname"].startswith(("lo", "docker", "br-", "veth", "virbr", "lxc")):
            continue
        for a in carte["addr_info"]:
            reseau = ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", strict=False)
            if reseau.is_private and 22 <= reseau.prefixlen <= 30:
                voisins += [str(h) for h in reseau.hosts()]
    return voisins


def chercher(delai=2.0):
    """[(adresse:port, infos)] des serveurs du réseau local."""
    trouves = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.2)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)      # sinon l'envoi attend les adresses vides
        for adresse in ("255.255.255.255", "127.0.0.1", *_voisins()):
            try:
                s.sendto(DEMANDE, (adresse, PORT))
            except OSError:
                pass                    # pas de réseau
        limite = time.monotonic() + delai
        while time.monotonic() < limite:
            try:
                recu, (hote, _) = s.recvfrom(8192)
                lu = json.loads(recu)
                trouves[f"{hote}:{int(lu['port'])}"] = {"nom": str(lu["nom"]), **lu}
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return sorted(trouves.items())


class _Fil(threading.Thread):
    """Liaison tenue en arrière-plan, reprise toute seule si elle se coupe."""

    def __init__(self, hote, port):
        super().__init__(daemon=True)
        self.hote, self.port = hote, port
        self._fin = threading.Event()
        self._prise = None

    def run(self):
        while not self._fin.is_set():
            try:
                self.tenir()
            except (OSError, ValueError):
                pass
            finally:
                if self._prise:
                    self._prise.close()
            self._fin.wait(3)

    def _ouvrir(self, premiere):
        self._prise = ouvrir(self.hote, self.port, premiere)
        return self._prise

    def arreter(self):
        self._fin.set()
        if self._prise:
            try:
                self._prise.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.join(6)


class Spectre(_Fil):
    def __init__(self, hote, port, recu):
        super().__init__(hote, port)
        self.recu = recu

    def tenir(self):
        prise = self._ouvrir("\\serveur_spectre")
        prise.settimeout(None)
        with prise.makefile("rb") as f:
            while ligne := f.readline(20000):
                bas, haut, niveaux = ligne.split()
                points = np.frombuffer(bytes.fromhex(niveaux.decode()), np.uint8).astype(np.float32) / 2
                if len(points):
                    self.recu(points, float(bas), float(haut))


class Reception(_Fil):
    """Son de la radio, joué dans une sortie virtuelle de ce PC."""

    def __init__(self, hote, port, sortie):
        super().__init__(hote, port)
        self.sortie = sortie

    def tenir(self):
        prise = self._ouvrir("\\serveur_son")
        attente = collections.deque(maxlen=AVANCE_MAX)
        la = threading.Event()
        proc = subprocess.Popen(["pacat", "--playback", "--raw", f"--device={self.sortie}", "--format=s16le",
                                 f"--rate={RATE}", "--channels=1", "--latency-msec=60", "--client-name=Rigoscope"],
                                stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        fcntl.fcntl(proc.stdin, fcntl.F_SETPIPE_SZ, 4096)       # peu d'avance ici aussi
        fini = threading.Event()

        def jouer():
            try:
                while not fini.is_set():
                    if la.wait(0.5):
                        la.clear()
                    while attente:
                        proc.stdin.write(attente.popleft())
                        proc.stdin.flush()
            except OSError:
                pass

        fil = threading.Thread(target=jouer, daemon=True)
        fil.start()
        try:
            with prise.makefile("rb") as f:
                while len(bloc := f.read(BLOC)) == BLOC and proc.poll() is None:
                    attente.append(bloc)        # plein : le plus ancien bloc saute
                    la.set()
        finally:
            fini.set()
            la.set()
            proc.terminate()
            proc.wait()
            fil.join(2)
            try:
                proc.stdin.close()
            except OSError:
                pass


class Emission(_Fil):
    """Son à émettre : ce qui est joué dans une sortie virtuelle part vers la radio."""

    def __init__(self, hote, port, source):
        super().__init__(hote, port)
        self.source = source

    def tenir(self):
        prise = self._ouvrir("\\serveur_micro")
        prise.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 16384)
        if prise.recv(3) != b"OK\n":
            return                      # en second, ou son déjà envoyé par un autre logiciel : on réessaiera
        proc = subprocess.Popen(["parec", "--raw", f"--device={self.source}", "--format=s16le", f"--rate={RATE}",
                                 "--channels=1", "--latency-msec=20", "--client-name=Rigoscope"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            while not self._fin.is_set() and len(bloc := proc.stdout.read(BLOC)) == BLOC:
                prise.sendall(bloc)
        finally:
            proc.terminate()
            proc.wait()
            proc.stdout.close()
