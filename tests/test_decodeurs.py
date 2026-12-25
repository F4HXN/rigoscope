import numpy as np

import decodeurs
from rtty_decoder import afsk

RATE = 48000


def passer(decodeur, son):
    texte = ""
    for i in range(0, len(son) - 1600, 1600):
        bloc = son[i:i + 1600].astype(np.float32)
        spectre = 20 * np.log10(np.abs(np.fft.rfft(np.resize(bloc, 4096) * np.hanning(4096))) + 1e-9)
        decodeur.track_pitch(spectre, RATE / 4096)
        texte += decodeur.feed(bloc) or ""
    return texte


def test_rtty():
    d = decodeurs.creer("rtty", RATE)
    mark, space = d.tones()
    son = np.asarray(afsk("RYRYRYRY CQ DE F0ABC F0ABC K ", RATE, mark, space)[0], float)
    son = np.concatenate((np.zeros(RATE // 4), son / abs(son).max() * .3, np.zeros(RATE)))
    d.auto_pitch = False
    assert "F0ABC" in passer(d, son + np.random.default_rng(1).normal(0, .005, len(son)))


def test_psk31_trouve_le_signal():
    # varicode de « ee tt oo » suffit : repos (inversions) puis lettres connues
    varicode = {" ": "1", "e": "11", "t": "101", "o": "111", "a": "1011", "n": "1111"}
    bits = "0" * 96 + "".join(varicode[c] + "00" for c in "a note on a note " * 4) + "0" * 32
    n = round(RATE / 31.25)
    signe, morceaux = 1.0, []
    for bit in bits:
        if bit == "0":
            morceaux.append(signe * np.cos(np.pi * np.arange(n) / n))
            signe = -signe
        else:
            morceaux.append(np.full(n, signe))
    enveloppe = np.concatenate(morceaux)
    son = .3 * enveloppe * np.cos(2 * np.pi * 1234 * np.arange(len(enveloppe)) / RATE)
    d = decodeurs.creer("psk", RATE)
    texte = passer(d, son + np.random.default_rng(1).normal(0, .01, len(son)))
    assert abs(d.pitch - 1234) < 3
    assert "note on a note" in texte
