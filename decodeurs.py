"""Décodeurs proposés, tous avec la même interface : feed, status, pitch…"""
import numpy as np
from scipy.signal import firwin, lfilter

from cw_decoder import CwDecoder
from ft8_decoder import Ft4Decoder, Ft8Decoder
from psk_decoder import RATE as RATE_PSK, PskDecoder, find_signal
from rtty_decoder import RttyDecoder

BANDE_PSK = (300, 3000)


class DecodeurPsk:
    """PSK31/63 : suit le signal le plus fort, ou celui choisi au clic."""

    def __init__(self, rate, mode="BPSK31"):
        self.mode = mode
        self.pas = rate // RATE_PSK
        self.auto_pitch = True
        self.key_down = False
        self._filtre = firwin(8 * self.pas + 1, 0.9 / self.pas)
        self._memoire = np.zeros(len(self._filtre) - 1)
        self._phase = 0
        self._recent = np.zeros(0)
        self._attente = 0
        self._decodeur = None

    @property
    def pitch(self):
        return self._decodeur.frequency if self._decodeur else 0.0

    @property
    def has_signal(self):
        return bool(self._decodeur and self._decodeur.signal_suivi)

    def status(self):
        if self.has_signal:
            return f"{self.mode} sur {self.pitch:.0f} Hz"
        return f"{self.mode} : recherche d'un signal" if self.auto_pitch else f"{self.mode} : attente sur {self.pitch:.0f} Hz"

    def track_pitch(self, db, bin_hz):
        pass

    def set_pitch(self, hz):
        self._decodeur = PskDecoder(self.mode, hz)

    def feed(self, samples):
        # 48 kHz → 8 kHz, le filtre et le pas se poursuivent d'un bloc à l'autre
        filtre, self._memoire = lfilter(self._filtre, 1.0, samples, zi=self._memoire)
        bas = filtre[self._phase::self.pas]
        self._phase = (self._phase - len(filtre)) % self.pas
        self._recent = np.concatenate((self._recent, bas))[-2 * RATE_PSK:]
        self._attente += len(bas)
        if self.auto_pitch and not self.has_signal and self._attente >= RATE_PSK:
            self._attente = 0
            trouve = find_signal(self._recent, self.mode, BANDE_PSK)
            if trouve and (self._decodeur is None or abs(trouve - self.pitch) > 5):
                self.set_pitch(trouve)
                return self._decodeur.feed(self._recent)
        return self._decodeur.feed(bas) if self._decodeur else ""


DECODEURS = [("aucun", "Aucun", None),
             ("cw", "CW", CwDecoder),
             ("rtty", "RTTY 45", RttyDecoder),
             ("rtty50", "RTTY 50 (450 Hz)", lambda rate: RttyDecoder(rate, 50, 450)),
             ("psk", "PSK31", DecodeurPsk),
             ("psk63", "PSK63", lambda rate: DecodeurPsk(rate, "BPSK63")),
             ("ft8", "FT8", Ft8Decoder),
             ("ft4", "FT4", Ft4Decoder)]


def creer(cle, rate):
    fabrique = next(f for c, _, f in DECODEURS if c == cle)
    return fabrique(rate) if fabrique else None
