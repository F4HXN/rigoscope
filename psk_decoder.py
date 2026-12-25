"""Streaming amateur PSK demodulator for 8 kHz mono audio."""

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import butter, find_peaks, sosfilt

RATE = 8000
# Rates are exact. The third value is the differential phase order.
MODES = {
    "BPSK31": (31.25, 2),
    "BPSK63": (62.5, 2),
    "BPSK125": (125, 2),
    "BPSK250": (250, 2),
    "BPSK500": (500, 2),
    "QPSK31": (31.25, 4),
}

# Standard PSK31 Varicode, indexed by ASCII value.
# https://www.arrl.org/psk31-spec and https://det.bi.ehu.es/jtpjatae/psk31theory.html
VARICODE = """
1010101011 1011011011 1011101101 1101110111 1011101011 1101011111 1011101111 1011111101
1011111111 11101111 11101 1101101111 1011011101 11111 1101110101 1110101011
1011110111 1011110101 1110101101 1110101111 1101011011 1101101011 1101101101 1101010111
1101111011 1101111101 1110110111 1101010101 1101011101 1110111011 1011111011 1101111111
1 111111111 101011111 111110101 111011011 1011010101 1010111011 101111111
11111011 11110111 101101111 111011111 1110101 110101 1010111 110101111
10110111 10111101 11101101 11111111 101110111 101011011 101101011 110101101
110101011 110110111 11110101 110111101 111101101 1010101 111010111 1010101111
1010111101 1111101 11101011 10101101 10110101 1110111 11011011 11111101
101010101 1111111 111111101 101111101 11010111 10111011 11011101 10101011
11010101 111011101 10101111 1101111 1101101 101010111 110110101 101011101
101110101 101111011 1010101101 111110111 111101111 111111011 1010111111 101101101
1011011111 1011 1011111 101111 101101 11 111101 1011011
101011 1101 111101011 10111111 11011 111011 1111 111
111111 110111111 10101 10111 101 110111 1111011 1101011
11011111 1011101 111010101 1010110111 110111011 1010110101 1011010111 1110110101
""".split()
CHARACTERS = {code: chr(i) for i, code in enumerate(VARICODE) if i in (9, 10, 13) or 32 <= i < 127}

# Differential phase of each five-bit convolutional encoder state, in quarter turns.
QPSK_PHASES = (
    2, 1, 3, 0, 3, 0, 2, 1, 0, 3, 1, 2, 1, 2, 0, 3,
    1, 2, 0, 3, 0, 3, 1, 2, 3, 0, 2, 1, 2, 1, 3, 0,
)
QPSK_SYMBOLS = (1j ** np.asarray(QPSK_PHASES)).reshape(2, 16)
QPSK_PREDECESSORS = np.arange(32).reshape(2, 16) >> 1
QPSK_STATES = np.arange(16)
TRACEBACK = 25


class QpskViterbi:
    def __init__(self):
        # The receiver may join a transmission in progress.
        self.scores = np.zeros(16)
        self.paths = np.zeros(16, np.int32)
        self.symbols = 0

    def feed(self, phase):
        candidates = self.scores[QPSK_PREDECESSORS] + (phase * QPSK_SYMBOLS.conj()).real
        winners = candidates.argmax(axis=0)
        predecessors = QPSK_PREDECESSORS[winners, QPSK_STATES]
        self.scores = candidates[winners, QPSK_STATES]
        self.scores -= self.scores.max()
        self.paths = ((self.paths[predecessors] << 1) | (QPSK_STATES & 1)) & ((1 << TRACEBACK) - 1)
        self.symbols += 1
        if self.symbols >= TRACEBACK:
            return int(self.paths[self.scores.argmax()] >> (TRACEBACK - 1))
        return None


class PskDecoder:
    """Mix to baseband, recover symbol clock and carrier, and parse Varicode."""

    def __init__(self, mode="BPSK31", frequency=1000, reverse=False):
        self.baud, self.order = MODES[mode]
        self.frequency = frequency
        self.reverse = reverse
        # at least eight points per symbol for the clock
        self.decimation = min(8, int(RATE / self.baud / 8))
        self.period = round(RATE / self.decimation / self.baud)
        self.filter = butter(4, self.baud * 0.8, fs=RATE, output="sos")
        self.filter_state = np.zeros((len(self.filter), 2), complex)
        self.sample = 0
        self.baseband = np.zeros(2 * self.period, complex)
        self.center = None
        self.clock_weights = np.exp(2j * np.pi * np.arange(self.period) / self.period)
        self.clock = 0j
        self.clock_power = 0.0
        self.carrier = 0j
        self.previous = None
        self.bits = ""
        self.synchronized = False
        self.locked = False
        self.coherence = 0.0
        self.viterbi = QpskViterbi() if self.order == 4 else None

    @property
    def qualite_horloge(self):
        return abs(self.clock) / max(self.clock_power, 1e-12)

    @property
    def signal_suivi(self):
        return self.locked and self.qualite_horloge >= 0.065

    def _character(self, bit):
        if bit is None:
            return ""
        self.bits = (self.bits + str(bit))[-13:]
        if not self.bits.endswith("00"):
            return ""
        # un code Varicode commence toujours par 1 : un 0 resté d'un
        # silence (suite de 0 de longueur impaire) ne doit pas le gâcher
        code, self.bits = self.bits[:-2].lstrip("0"), ""
        character = CHARACTERS.get(code, "") if self.synchronized else ""
        self.synchronized = True
        return character

    def feed(self, samples):
        if len(samples) == 0:
            return ""
        indices = self.sample + np.arange(len(samples))
        mixed = samples * np.exp(-2j * np.pi * self.frequency / RATE * indices)
        filtered, self.filter_state = sosfilt(self.filter, mixed, zi=self.filter_state)
        decimated = filtered[(-self.sample) % self.decimation::self.decimation]
        self.sample += len(samples)
        self.baseband = np.concatenate((self.baseband, decimated))
        text = []
        cursor = 2 * self.period
        while cursor + 2 * self.period <= len(self.baseband):
            symbol = self.baseband[cursor:cursor + self.period]
            energy = abs(symbol) ** 2
            # Energy dips at phase transitions. Its symbol-rate harmonic points
            # to the symbol center even when the audio block starts mid-symbol.
            self.clock = 0.94 * self.clock + np.dot(energy, self.clock_weights)
            self.clock_power = 0.94 * self.clock_power + energy.sum()
            position = int(round(np.angle(self.clock) * self.period / (2 * np.pi)))
            if self.center is not None:
                # Choose the equivalent phase nearest the preceding center
                # so crossing a block boundary does not skip a symbol.
                position += self.period * round((self.center - position) / self.period)
            current = self.baseband[cursor + position]
            cursor += self.period
            if abs(position) >= self.period:
                shift = self.period if position > 0 else -self.period
                cursor += shift
                position -= shift
            self.center = position
            previous, self.previous = self.previous, current
            if previous is None:
                continue
            differential = current * previous.conjugate()
            if abs(differential) < 1e-10:
                self.carrier *= 0.8
                self.coherence *= 0.8
                self.locked = False
                self.bits, self.synchronized = "", False
                if self.viterbi is not None and self.viterbi.symbols:
                    self.viterbi = QpskViterbi()
                continue
            # Raising to the modulation order removes the data phase while
            # retaining residual carrier rotation from one symbol to the next.
            unit = differential / abs(differential)
            self.carrier = 0.9 * self.carrier + 0.1 * unit ** self.order
            self.coherence = abs(self.carrier)
            was_locked = self.locked
            self.locked = self.coherence > (0.43 if was_locked else 0.66)
            if not self.locked:
                if was_locked:
                    self.bits, self.synchronized = "", False
                    if self.viterbi is not None:
                        self.viterbi = QpskViterbi()
                continue
            phase = unit * np.exp(-1j * np.angle(self.carrier) / self.order)
            if self.viterbi is None:
                bit = int(phase.real >= 0)
            else:
                bit = self.viterbi.feed(phase.conjugate() if self.reverse else phase)
            text.append(self._character(bit))
        self.baseband = self.baseband[cursor - 2 * self.period:]
        return "".join(text)


def find_signals(samples, mode, limits, reverse=False, count=12):
    """Rank distinct PSK carriers by clock quality, phase coherence and power."""
    baud, order = MODES[mode]
    if len(samples) < RATE / baud * 12:
        return []
    spacing = RATE / len(samples)
    power = abs(np.fft.rfft(samples * np.hanning(len(samples)))) ** 2
    weighted = gaussian_filter1d(power, baud / (3 * spacing))
    peaks, _ = find_peaks(weighted, distance=max(1, round(baud / (2 * spacing))))
    peaks = peaks[(peaks * spacing >= limits[0]) & (peaks * spacing <= limits[1])]
    floor = np.median(power[int(limits[0]/spacing):int(limits[1]/spacing)+1]) / np.log(2)
    peaks = peaks[weighted[peaks] > max(1e-10, 2 * floor)]
    candidates = []
    for peak in peaks[np.argsort(weighted[peaks])[::-1][:max(6, count * 2)]]:
        # An idle PSK preamble has two equal peaks half a baud either side.
        offsets = [0, -baud / (2 * order), baud / (2 * order)]
        for sign in (-1, 1):
            other = peak + sign * round(baud / spacing)
            if 0 <= other < len(weighted) and weighted[other] > 0.45 * weighted[peak]:
                offsets.append(sign * baud / 2)
        for offset in offsets:
            hz = peak * spacing + offset
            probe = PskDecoder(mode, hz, reverse)
            probe.feed(samples)
            if not probe.signal_suivi:
                continue
            correction = np.angle(probe.carrier) * baud / (2 * np.pi * order)
            frequency = hz + correction
            if not limits[0] <= frequency <= limits[1]:
                continue
            score = probe.qualite_horloge * probe.coherence * weighted[peak] ** 0.25
            candidates.append((score, float(frequency)))
    result = []
    for _, hz in sorted(candidates, reverse=True):
        if all(abs(hz - other) >= baud * 1.12 for other in result):
            result.append(hz)
            if len(result) == count:
                break
    return result


def find_signal(samples, mode, limits, reverse=False):
    signals = find_signals(samples, mode, limits, reverse, count=1)
    return signals[0] if signals else None


class Channel:
    decodeur = PskDecoder

    def __init__(self, mode, hz, reverse):
        self.decoder = self.decodeur(mode, hz, reverse)
        self.text = ""
        self.idle = 0

    @property
    def hz(self):
        return self.decoder.frequency

    def feed(self, samples):
        text = self.decoder.feed(samples)
        if text:
            self.text = (self.text + text.replace("\r", " ").replace("\n", " ").replace("\t", " "))[-256:]
        self.idle = 0 if self.decoder.signal_suivi else self.idle + len(samples)


class PskBrowser:
    """One continuous decoder per audio carrier, independent of the main cursor."""
    def __init__(self, mode, reverse=False, limit=12):
        self.mode = mode
        self.reverse = reverse
        self.limit = limit
        self.channels = []

    def feed(self, samples):
        for ch in self.channels:
            ch.feed(samples)
        self.channels = [ch for ch in self.channels if ch.idle < 12 * RATE]

    canal = Channel

    @property
    def separation(self):
        return MODES[self.mode][0] * 1.05

    def acquerir(self, audio, signals):
        for hz in signals:
            ch = next((c for c in self.channels if abs(c.hz - hz) < self.separation), None)
            if ch is not None:
                if ch.idle < RATE:
                    continue
                self.channels.remove(ch)
            elif len(self.channels) >= self.limit:
                oldest = max(self.channels, key=lambda c: c.idle)
                if oldest.idle < RATE:
                    continue
                self.channels.remove(oldest)
            new = self.canal(self.mode, hz, self.reverse)
            new.feed(audio)
            if new.decoder.signal_suivi or new.text.strip():
                if ch is not None:
                    new.text = (ch.text + "  " + new.text)[-256:]
                self.channels.append(new)
        self.channels.sort(key=lambda c: c.hz)
