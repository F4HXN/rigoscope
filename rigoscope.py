#!/usr/bin/env python3
"""Rigoscope : pilote n'importe quelle radio connue de Hamlib."""
import argparse
import datetime
import os
import re
import signal
import subprocess
import sys
import time

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg

import audio
import carnet
import decodeurs
import eibi
import hamlib_infos
from hamlib_infos import mode_affiche
import look_radio
from moteur import Moteur, hote_port
from platform_support import open_folder, user_folder
import profils
import serveur_distant
from widgets import BarGraph, FrequencyDisplay, TuningKnob

VERSION = "1.2"
ICONE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.svg")
DOSSIER_SON = os.path.join(user_folder("MUSIC"), "Rigoscope")
CARNET = os.path.join(profils.DOSSIER, "carnet.adi")
HISTORIQUE = 300                    # lignes de la cascade
PAS_ACCORD = [("10 Hz", 10), ("100 Hz", 100), ("1 kHz", 1000), ("5 kHz", 5000), ("9 kHz", 9000), ("10 kHz", 10_000),
              ("12,5 kHz", 12_500), ("25 kHz", 25_000), ("100 kHz", 100_000), ("1 MHz", 1_000_000)]
# nom, limites (Hz), fréquence et mode de départ ; seules celles que la radio reçoit sont montrées
BANDES = [("630m", 472_000, 479_000, 474_200, "CW"), ("160m", 1_810_000, 2_000_000, 1_850_000, "LSB"),
          ("80m", 3_500_000, 3_800_000, 3_700_000, "LSB"), ("60m", 5_351_500, 5_366_500, 5_354_000, "USB"),
          ("40m", 7_000_000, 7_200_000, 7_100_000, "LSB"), ("30m", 10_100_000, 10_150_000, 10_120_000, "CW"),
          ("20m", 14_000_000, 14_350_000, 14_200_000, "USB"), ("17m", 18_068_000, 18_168_000, 18_130_000, "USB"),
          ("15m", 21_000_000, 21_450_000, 21_250_000, "USB"), ("12m", 24_890_000, 24_990_000, 24_950_000, "USB"),
          ("10m", 28_000_000, 29_700_000, 28_500_000, "USB"), ("6m", 50_000_000, 52_000_000, 50_150_000, "USB"),
          ("4m", 70_000_000, 70_500_000, 70_200_000, "USB"), ("FM", 87_500_000, 108_000_000, 100_000_000, "WFM"),
          ("Air", 118_000_000, 137_000_000, 121_500_000, "AM"), ("2m", 144_000_000, 146_000_000, 145_500_000, "FM"),
          ("70cm", 430_000_000, 440_000_000, 433_500_000, "FM"),
          ("23cm", 1_240_000_000, 1_300_000_000, 1_297_500_000, "FM"),
          ("13cm", 2_300_000_000, 2_450_000_000, 2_320_200_000, "USB"),
          ("6cm", 5_650_000_000, 5_850_000_000, 5_760_200_000, "USB"),
          ("3cm", 10_000_000_000, 10_500_000_000, 10_368_200_000, "USB")]
FONCTIONS = [("NB", "NB", "Réducteur de parasites"), ("NB2", "NB2", "Deuxième réducteur de parasites"),
             ("NR", "NR", "Réducteur de bruit"), ("ANF", "Notch auto", "Supprime les sifflements"),
             ("MN", "Notch", "Coupe-bande manuel"), ("APF", "APF", "Filtre de pointe pour la télégraphie"),
             ("AIP", "AIP", "Meilleure tenue aux signaux forts"), ("AFC", "AFC", "Suivi automatique de fréquence"),
             ("COMP", "COMP", "Compresseur de parole"), ("VOX", "VOX", "Émission déclenchée par la voix"),
             ("MON", "Moniteur", "Entendre sa propre émission"), ("SBKIN", "BK semi", "Break-in semi (télégraphie)"),
             ("FBKIN", "BK full", "Break-in total (télégraphie)"), ("TUNER", "Boîte d'accord", "Boîte d'accord en service"),
             ("DUAL_WATCH", "Double veille", "Écoute de deux fréquences"), ("SATMODE", "Satellite", "Mode satellite"),
             ("LOCK", "Verrou", "Verrouille le bouton de la radio")]
# réglages montrés en grand sous le spectre, puis ceux de l'onglet Réglages
PRINCIPAUX = [("AF", "Volume radio"), ("RF", "Gain RF"), ("SQL", "Squelch"), ("RFPOWER", "Puissance")]
AUTRES = [("MICGAIN", "Gain micro"), ("COMP", "Compression"), ("NR", "Niveau NR"), ("NB", "Niveau NB"),
          ("MONITOR_GAIN", "Volume moniteur"), ("VOXGAIN", "Sensibilité VOX"), ("ANTIVOX", "Anti-VOX"),
          ("PBT_IN", "PBT intérieur"), ("PBT_OUT", "PBT extérieur"), ("IF", "Décalage FI (Hz)"),
          ("NOTCHF", "Notch (Hz)"), ("NOTCHF_RAW", "Position du notch"), ("APF", "Niveau APF"), ("CWPITCH", "Note CW (Hz)"),
          ("KEYSPD", "Vitesse CW"), ("BKINDL", "Retour après CW"), ("VOXDELAY", "Retour VOX"), ("BAL", "Balance"),
          ("USB_AF", "Volume USB")]
OPERATIONS = [("XCHG", "A/B", "Échange les deux VFO"), ("TOGGLE", "A/B", "Passe d'un VFO à l'autre"),
              ("CPY", "A=B", "Copie le VFO en cours dans l'autre"), ("TUNE", "ACCORD", "Lance la boîte d'accord : la radio émet"),
              ("BAND_DOWN", "Bande −", "Bande précédente"), ("BAND_UP", "Bande +", "Bande suivante")]
MESSAGES_CW = [("CQ", "CQ CQ CQ DE {call} {call} {call} PSE K"), ("QRZ?", "QRZ? DE {call} K"),
               ("Répondre", "{dest} DE {call} {call} K"), ("Rapport", "{dest} DE {call} TNX FER CALL UR RST 599 599 K"),
               ("73", "{dest} DE {call} TNX FB QSO 73 E E")]


def texte_frequence(hz):
    return f"{hz // 1_000_000}.{hz // 1000 % 1000:03d}.{hz % 1000:03d}"


def texte_largeur(hz):
    return f"{hz / 1000:g} kHz".replace(".", ",") if hz >= 1000 else f"{hz} Hz"


def lire_frequence(texte):
    """« 14.074 » → MHz, « 7074 » → kHz, « 7074000 » → Hz, « 145.500.000 » comme affiché."""
    texte = texte.strip().replace(",", ".").replace(" ", "")
    if texte.count(".") == 2:
        texte = texte.replace(".", "") if re.fullmatch(r"\d+\.\d{3}\.\d{3}", texte) else ""
        return int(texte) if texte else None
    try:
        valeur = float(texte)
    except ValueError:
        return None
    if valeur <= 0:
        return None
    if "." in texte or valeur < 100:
        return round(valeur * 1_000_000)
    return round(valeur * 1000) if valeur < 100_000 else round(valeur)


def texte_smetre(db):
    """dB par rapport à S9 → S0 à S9, puis S9+20."""
    return f"S9+{round(db)}" if db > 0.5 else f"S{max(0, min(9, round(9 + db / 6)))}"


def passante(mode, largeur):
    """Zone écoutée autour de la fréquence affichée (Hz)."""
    base = mode.removeprefix("PKT")
    if base == "USB":
        return 100, 100 + largeur
    if base == "LSB":
        return -100 - largeur, -100
    return -largeur / 2, largeur / 2


def bornes(nom, plage):
    """Étendue utile d'un réglage : Hamlib laisse parfois 0..0 quand il ne la connaît pas."""
    bas, haut, pas = plage
    if haut > bas:
        return bas, haut, pas or ((haut - bas) / 255 if haut - bas <= 1 else 1)
    connues = {"CWPITCH": (300, 1000, 10), "KEYSPD": (5, 60, 1), "IF": (-1200, 1200, 10), "NOTCHF": (100, 4000, 10),
               "BKINDL": (0, 30, 1), "VOXDELAY": (0, 30, 1)}
    return connues.get(nom, (0.0, 1.0, 1 / 255))


class Reglage(QtWidgets.QWidget):
    """Un curseur relié à un niveau Hamlib."""
    change = QtCore.pyqtSignal(str, float)

    def __init__(self, nom, titre, plage, largeur=130):
        super().__init__()
        self.nom = nom
        self.bas, self.haut, self.pas = bornes(nom, plage)
        self.pourcent = self.haut <= 1.0
        ligne = QtWidgets.QHBoxLayout(self)
        ligne.setContentsMargins(0, 0, 0, 0)
        etiquette = QtWidgets.QLabel(titre)
        self.curseur = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.curseur.setFixedWidth(largeur)
        self.curseur.setRange(0, max(1, round((self.haut - self.bas) / self.pas)))
        self.affichage = QtWidgets.QLabel("—")
        self.affichage.setMinimumWidth(46)
        self.curseur.setEnabled(False)      # tant que la radio n'a pas donné sa valeur
        for w in (etiquette, self.curseur, self.affichage):
            ligne.addWidget(w)
        self.curseur.valueChanged.connect(self._bouge)

    def _valeur(self):
        return min(self.haut, self.bas + self.curseur.value() * self.pas)

    def _montrer(self, valeur):
        self.affichage.setText(f"{round(valeur * 100)} %" if self.pourcent else f"{valeur:.3g}".replace(".", ",") if abs(valeur) < 100 else f"{valeur:.0f}")

    def _bouge(self, _):
        self._montrer(self._valeur())
        self.change.emit(self.nom, self._valeur())

    def poser(self, valeur):
        self.curseur.setEnabled(True)
        if self.curseur.isSliderDown():
            return
        self.curseur.blockSignals(True)
        self.curseur.setValue(round((valeur - self.bas) / self.pas))
        self.curseur.blockSignals(False)
        self._montrer(valeur)


def vider(disposition):
    while disposition.count():
        element = disposition.takeAt(0)
        if element.widget():
            element.widget().hide()
            element.widget().deleteLater()
        elif element.layout():
            vider(element.layout())


class Fenetre(QtWidgets.QMainWindow):
    def __init__(self, radios):
        super().__init__()
        self.setWindowTitle("Rigoscope")
        self.resize(1280, 940)
        self.radios = radios
        self.radio = None
        self.moteur = None
        self.lecteur = None
        self.liaisons = audio.Liaisons()
        self.joignable = False
        self._caps_modele = hamlib_infos.Capacites()
        self.serveur = {}               # ce que dit le Rigoscope Serveur, si la radio en vient
        self.caps = hamlib_infos.Capacites()
        self.hz = None
        self.mode = ""
        self.largeur = 0
        self.emet = False
        self.emission_voulue = False
        self.vfo = ""
        self._lecture_tx = None
        self._fin_fichier = 0.0
        self._reglages = {}
        self._fonctions = {}
        self._choix = {}
        self._cascade = None
        self._moyenne = None
        self._bords = None
        self._plancher = -100.0
        self._vue = "audio"
        self._mesures = {}
        self._bandes_vues = profils.lire("bandes.json", {})
        self._memoires = profils.lire("memoires.json", [])
        self._stations = {}
        self._construire()
        self._eibi = eibi.Chargeur(os.path.join(profils.DOSSIER, "eibi.csv"), self)
        self._eibi.prete.connect(self._stations_pretes)
        self._eibi.start()
        self._horloge = QtCore.QTimer(self)
        self._horloge.timeout.connect(self._chaque_demi_seconde)
        self._horloge.start(500)

    # --- construction ----------------------------------------------------------
    def _construire(self):
        centre = QtWidgets.QWidget()
        self.setCentralWidget(centre)
        tout = QtWidgets.QVBoxLayout(centre)
        options = profils.options()

        haut = QtWidgets.QHBoxLayout()
        self.choix_radio = QtWidgets.QComboBox()
        self.choix_radio.setMinimumWidth(190)
        self.choix_radio.setToolTip("Radio pilotée")
        self.choix_radio.activated.connect(self._radio_choisie)
        gerer = QtWidgets.QPushButton("Mes radios…")
        gerer.setToolTip("Ajouter une radio, changer de modèle, de port ou de son")
        gerer.clicked.connect(self.gerer_radios)
        self.voyant = QtWidgets.QLabel("●")
        self.voyant.setStyleSheet("color: #6b7682; font-size: 16pt;")
        self.texte_etat = QtWidgets.QLabel("")
        haut.addWidget(self.choix_radio)
        haut.addWidget(gerer)
        haut.addWidget(self.voyant)
        haut.addWidget(self.texte_etat, 1)
        self.station = QtWidgets.QLabel("")
        self.station.setStyleSheet("color: #5bd68a; font-size: 12pt;")
        self.station.setToolTip("Station de radiodiffusion prévue à cette heure (horaires EiBi)")
        haut.addWidget(self.station)
        self.marche = QtWidgets.QPushButton("Allumer")
        self.marche.clicked.connect(self._marche_arret)
        haut.addWidget(self.marche)
        tout.addLayout(haut)

        milieu = QtWidgets.QHBoxLayout()
        gauche = QtWidgets.QVBoxLayout()
        ligne = QtWidgets.QHBoxLayout()
        self.frequence = FrequencyDisplay()
        self.frequence.tuned.connect(self._crans)
        self.pas = QtWidgets.QComboBox()
        for texte, hz in PAS_ACCORD:
            self.pas.addItem(texte, hz)
        self.pas.setCurrentIndex(max(self.pas.findData(options.get("pas", 1000)), 0))
        self.pas.setToolTip("Pas de la molette et du bouton")
        self.modes = QtWidgets.QComboBox()
        self.modes.setMinimumWidth(100)
        self.modes.setToolTip("Mode")
        self.modes.activated.connect(lambda _: self.moteur and self.moteur.mode(self.modes.currentData()))
        self.largeurs = QtWidgets.QComboBox()
        self.largeurs.setMinimumWidth(95)
        self.largeurs.setToolTip("Largeur du filtre")
        self.largeurs.activated.connect(self._largeur_choisie)
        self.aller = QtWidgets.QLineEdit()
        self.aller.setPlaceholderText("Aller à 14.074")
        self.aller.setToolTip("En MHz (14.074) ou en kHz (14074), puis Entrée")
        self.aller.setFixedWidth(130)
        self.aller.returnPressed.connect(self._aller_a)
        for w in (self.frequence, QtWidgets.QLabel("MHz"), self.pas, self.modes, self.largeurs, self.aller):
            ligne.addWidget(w)
        ligne.addStretch(1)
        gauche.addLayout(ligne)

        s = [(-54 + 6 * i, str(i)) for i in range(1, 10, 2)]
        self.barres = {}
        self._lignes_barres = {}
        grille = QtWidgets.QGridLayout()
        for (rang, colonne, etendue), (cle, titre, mini, maxi, reperes, rouge) in zip(
                ((0, 0, 7), (1, 0, 7), (2, 0, 1), (2, 3, 1), (2, 6, 1)), (
                ("S", "S-mètre", -54, 60, s + [(20, "+20"), (40, "+40"), (60, "+60")], 0.5),
                ("audio", "Son reçu", -70, 0, [(v, str(v)) for v in range(-60, 1, 10)], -6),
                ("puissance", "Puissance", 0, 100, [(0, "0"), (50, "50"), (100, "100 %")], 101),
                ("SWR", "ROS", 1, 5, [(1, "1"), (2, "2"), (3, "3"), (5, "5")], 2),
                ("ALC", "ALC", 0, 150, [(0, "0"), (50, "50"), (100, "100 %")], 100))):
            etiquette, barre, valeur = QtWidgets.QLabel(titre), BarGraph(mini, maxi, reperes, rouge), QtWidgets.QLabel("—")
            valeur.setFixedWidth(56)
            self.barres[cle] = (barre, valeur)
            self._lignes_barres[cle] = (etiquette, barre, valeur)
            grille.addWidget(etiquette, rang, colonne)
            grille.addWidget(barre, rang, colonne + 1, 1, etendue)
            grille.addWidget(valeur, rang, colonne + 1 + etendue)
        for colonne in (1, 4, 7):
            grille.setColumnStretch(colonne, 1)
        self.mesures = QtWidgets.QLabel("")
        self.mesures.setStyleSheet("color: #90a4ae;")
        grille.addWidget(self.mesures, 3, 1, 1, 7)
        gauche.addLayout(grille)
        gauche.addStretch(1)
        milieu.addLayout(gauche, 1)

        vfo = QtWidgets.QVBoxLayout()
        self.titre_vfo = QtWidgets.QLabel("VFO")
        self.titre_vfo.setAlignment(QtCore.Qt.AlignCenter)
        self.titre_vfo.setStyleSheet("color: #4fc3f7; font-weight: bold;")
        molette = TuningKnob()
        molette.tuned.connect(self._crans)
        vfo.addWidget(self.titre_vfo)
        vfo.addWidget(molette, alignment=QtCore.Qt.AlignCenter)
        self.zone_vfo = QtWidgets.QGridLayout()
        vfo.addLayout(self.zone_vfo)
        vfo.addStretch(1)
        milieu.addLayout(vfo)
        droite = QtWidgets.QVBoxLayout()
        self.zone_bandes = QtWidgets.QGridLayout()
        droite.addLayout(self.zone_bandes)
        droite.addStretch(1)
        milieu.addLayout(droite)
        tout.addLayout(milieu)

        self._construire_spectre()
        tout.addWidget(self.graphique, 3)
        tout.addLayout(self._barre_spectre(options))

        self.zone_principaux = QtWidgets.QHBoxLayout()
        tout.addLayout(self.zone_principaux)
        self.onglets = QtWidgets.QTabWidget()
        self.onglets.addTab(self._onglet_decodeur(), "Décodeur")
        self.onglets.addTab(self._onglet_cw(options), "Télégraphie")
        self.onglet_reglages = QtWidgets.QScrollArea()
        self.onglet_reglages.setWidgetResizable(True)
        self.onglets.addTab(self.onglet_reglages, "Réglages de la radio")
        self.onglets.addTab(self._onglet_fm(), "Relais FM")
        self.onglets.addTab(self._onglet_memoires(), "Mémoires")
        self.onglets.addTab(self._onglet_carnet(options), "Noter un contact")
        self.onglets.setMinimumHeight(150)
        self.onglets.setMaximumHeight(260)
        tout.addWidget(self.onglets, 2)
        tout.addLayout(self._barre_emission(options))
        self.setStatusBar(QtWidgets.QStatusBar())
        self._selon_la_radio()

    def _construire_spectre(self):
        self.graphique = pg.GraphicsLayoutWidget()
        self.graphique.setMinimumHeight(190)
        self.courbe_zone = self.graphique.addPlot(row=0, col=0)
        self.courbe = self.courbe_zone.plot(pen=pg.mkPen("#4fc3f7", width=1), fillLevel=-140, brush=(79, 195, 247, 60))
        self.courbe_zone.showGrid(x=True, y=True, alpha=0.25)
        self.courbe_zone.getAxis("left").setWidth(48)
        self.cascade_zone = self.graphique.addPlot(row=1, col=0)
        self.cascade_zone.setXLink(self.courbe_zone)
        self.cascade_zone.getAxis("left").setWidth(48)
        self.cascade_zone.getAxis("left").setStyle(showValues=False)
        self.cascade_zone.invertY(True)
        self.image = pg.ImageItem()
        self.image.setLookupTable(pg.colormap.get("inferno").getLookupTable(nPts=256))
        self.cascade_zone.addItem(self.image)
        self.reperes, self.zones, self.notes = [], [], []
        for zone in (self.courbe_zone, self.cascade_zone):
            zone.setMouseEnabled(x=False, y=False)
            zone.setMenuEnabled(False)
            zone.getAxis("bottom").enableAutoSIPrefix(False)
            zone.hideButtons()
            bande = pg.LinearRegionItem(movable=False, brush=(255, 213, 74, 40), pen=pg.mkPen(None))
            ligne = pg.InfiniteLine(angle=90, pen=pg.mkPen("#ffd54a", width=1))
            note = pg.InfiniteLine(angle=90, pen=pg.mkPen("#3ddc84", width=1, style=QtCore.Qt.DashLine))
            for objet, liste in ((bande, self.zones), (ligne, self.reperes), (note, self.notes)):
                objet.setVisible(False)
                zone.addItem(objet, ignoreBounds=True)
                liste.append(objet)
        self.graphique.scene().sigMouseClicked.connect(self._clic_spectre)

    def _barre_spectre(self, options):
        ligne = QtWidgets.QHBoxLayout()
        self.vue = QtWidgets.QComboBox()
        self.vue.setMinimumWidth(190)
        self.vue.addItem("Spectre du son", "audio")
        self.vue.activated.connect(lambda _: self._changer_vue(self.vue.currentData()))
        self.etendue = QtWidgets.QComboBox()
        self.etendue.setToolTip("Largeur du spectre de la radio")
        self.etendue.activated.connect(
            lambda _: self.moteur and self.moteur.niveau("SPECTRUM_SPAN", self.etendue.currentData()))
        self.fmax = QtWidgets.QSpinBox()
        self.fmax.setRange(1000, 20000)
        self.fmax.setSingleStep(500)
        self.fmax.setSuffix(" Hz")
        self.fmax.setValue(options.get("fmax", 3500))
        self.fmax.setToolTip("Fréquence audio la plus haute affichée")
        self.fmax.valueChanged.connect(lambda _: self._changer_vue(self._vue))
        self.contraste = QtWidgets.QSpinBox()
        self.contraste.setRange(10, 120)
        self.contraste.setValue(options.get("contraste", 50))
        self.contraste.setToolTip("Étendue des couleurs de la cascade")
        self.volume = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.volume.setRange(0, 150)
        self.volume.setFixedWidth(130)
        self.volume.setValue(options.get("volume", 70))
        self.volume.valueChanged.connect(self._volume_pc)
        self.haut_parleur = QtWidgets.QComboBox()
        self.haut_parleur.setMaximumWidth(230)
        self.haut_parleur.setToolTip("Sortie du PC pour écouter la radio")
        self.haut_parleur.activated.connect(lambda _: self.ecoute.isChecked() and self._ecouter(True))
        self.ecoute = QtWidgets.QCheckBox("Écouter sur le PC")
        self.ecoute.toggled.connect(self._ecouter)
        for w in (self.vue, self.etendue, self.fmax, QtWidgets.QLabel("Contraste"), self.contraste):
            ligne.addWidget(w)
        ligne.addStretch(1)
        for w in (self.ecoute, self.haut_parleur, self.volume):
            ligne.addWidget(w)
        return ligne

    def _onglet_decodeur(self):
        page = QtWidgets.QWidget()
        colonne = QtWidgets.QVBoxLayout(page)
        ligne = QtWidgets.QHBoxLayout()
        self.decodeur = QtWidgets.QComboBox()
        for cle, titre, _ in decodeurs.DECODEURS:
            self.decodeur.addItem(titre, cle)
        self.decodeur.activated.connect(self._changer_decodeur)
        self.voyant_decodeur = QtWidgets.QLabel("●")
        self.info_decodeur = QtWidgets.QLabel("Clic sur le spectre : choisir le signal à décoder")
        effacer = QtWidgets.QPushButton("Effacer")
        self.enregistrer = QtWidgets.QPushButton("Enregistrer le son")
        self.enregistrer.setCheckable(True)
        self.enregistrer.toggled.connect(self._enregistrer)
        dossier = QtWidgets.QPushButton("Dossier")
        dossier.clicked.connect(self._ouvrir_dossier)
        ligne.addWidget(self.decodeur)
        ligne.addWidget(self.voyant_decodeur)
        ligne.addWidget(self.info_decodeur, 1)
        for w in (effacer, self.enregistrer, dossier):
            ligne.addWidget(w)
        self.texte = QtWidgets.QPlainTextEdit()
        self.texte.setReadOnly(True)
        self.texte.setMinimumHeight(60)
        self.texte.setMaximumBlockCount(2000)
        self.texte.setStyleSheet("font: 12pt monospace; color: #3ddc84;")
        effacer.clicked.connect(self.texte.clear)
        colonne.addLayout(ligne)
        colonne.addWidget(self.texte)
        return page

    def _onglet_cw(self, options):
        self.page_cw = QtWidgets.QWidget()
        grille = QtWidgets.QGridLayout(self.page_cw)
        self.indicatif = QtWidgets.QLineEdit(options.get("indicatif", ""))
        self.indicatif.setPlaceholderText("Mon indicatif")
        self.correspondant = QtWidgets.QLineEdit()
        self.correspondant.setPlaceholderText("Correspondant")
        self.vitesse_cw = QtWidgets.QSpinBox()
        self.vitesse_cw.setRange(5, 50)
        self.vitesse_cw.setValue(options.get("vitesse_cw", 20))
        self.vitesse_cw.setSuffix(" mots/min")
        self.vitesse_cw.valueChanged.connect(self._vitesse_cw)
        self.message_cw = QtWidgets.QLineEdit()
        self.message_cw.setPlaceholderText("Texte à émettre en télégraphie, puis Entrée")
        self.message_cw.returnPressed.connect(lambda: self._envoyer_cw(self.message_cw.text()))
        envoyer = QtWidgets.QPushButton("Envoyer")
        envoyer.clicked.connect(lambda: self._envoyer_cw(self.message_cw.text()))
        stop = QtWidgets.QPushButton("Arrêter")
        stop.clicked.connect(lambda: self.moteur and self.moteur.arreter_cw())
        for colonne, w in enumerate((self.indicatif, self.correspondant, self.vitesse_cw)):
            grille.addWidget(w, 0, colonne)
        grille.addWidget(self.message_cw, 1, 0, 1, 3)
        grille.addWidget(envoyer, 1, 3)
        grille.addWidget(stop, 1, 4)
        ligne = QtWidgets.QHBoxLayout()
        for titre, texte in MESSAGES_CW:
            bouton = QtWidgets.QPushButton(titre)
            bouton.setToolTip(texte)
            bouton.clicked.connect(lambda _, t=texte: self._message_cw(t))
            ligne.addWidget(bouton)
        ligne.addStretch(1)
        grille.addLayout(ligne, 2, 0, 1, 5)
        self.parti_cw = QtWidgets.QLabel("")
        self.parti_cw.setStyleSheet("color: #ef5350;")
        grille.addWidget(self.parti_cw, 3, 0, 1, 5)
        grille.setRowStretch(4, 1)
        return self.page_cw

    def _onglet_fm(self):
        self.page_fm = QtWidgets.QWidget()
        forme = QtWidgets.QFormLayout(self.page_fm)
        self.sens = QtWidgets.QComboBox()
        for texte, cle in (("Pas de décalage", "None"), ("Émission plus bas (−)", "-"), ("Émission plus haut (+)", "+")):
            self.sens.addItem(texte, cle)
        self.sens.activated.connect(lambda _: self.moteur and self.moteur.regler("relais", f"R {self.sens.currentData()}"))
        self.decalage = QtWidgets.QSpinBox()
        self.decalage.setRange(0, 100_000)
        self.decalage.setSuffix(" kHz")
        self.decalage.setSingleStep(100)
        self.decalage.setKeyboardTracking(False)
        self.decalage.valueChanged.connect(lambda v: self.moteur and self.moteur.regler("decalage", f"O {v * 1000}"))
        self.tonalite = QtWidgets.QComboBox()
        self.tonalite.activated.connect(lambda _: self.moteur and self.moteur.regler("ctcss", f"C {self.tonalite.currentData()}"))
        self.ton_emis = QtWidgets.QCheckBox("Émettre la tonalité")
        self.ton_recu = QtWidgets.QCheckBox("Squelch par tonalité")
        self.ton_emis.clicked.connect(lambda v: self.moteur and self.moteur.fonction("TONE", v))
        self.ton_recu.clicked.connect(lambda v: self.moteur and self.moteur.fonction("TSQL", v))
        forme.addRow("Sens", self.sens)
        forme.addRow("Décalage", self.decalage)
        forme.addRow("Tonalité CTCSS", self.tonalite)
        forme.addRow("", self.ton_emis)
        forme.addRow("", self.ton_recu)
        return self.page_fm

    def _onglet_memoires(self):
        page = QtWidgets.QWidget()
        colonne = QtWidgets.QVBoxLayout(page)
        ligne = QtWidgets.QHBoxLayout()
        self.nom_memoire = QtWidgets.QLineEdit()
        self.nom_memoire.setPlaceholderText("Nom de la mémoire")
        self.nom_memoire.returnPressed.connect(self._garder_memoire)
        garder = QtWidgets.QPushButton("Garder la fréquence en cours")
        garder.clicked.connect(self._garder_memoire)
        retirer = QtWidgets.QPushButton("Supprimer")
        retirer.clicked.connect(self._supprimer_memoire)
        ligne.addWidget(self.nom_memoire, 1)
        ligne.addWidget(garder)
        ligne.addWidget(retirer)
        self.memoires = QtWidgets.QTableWidget(0, 4)
        self.memoires.setHorizontalHeaderLabels(["Nom", "Fréquence", "Mode", "Largeur"])
        self.memoires.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.memoires.verticalHeader().hide()
        self.memoires.setMinimumHeight(60)
        self.memoires.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.memoires.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.memoires.setToolTip("Double-clic : aller sur cette fréquence. Gardées sur le PC, pour toutes tes radios")
        self.memoires.cellDoubleClicked.connect(self._rappeler_memoire)
        colonne.addLayout(ligne)
        colonne.addWidget(self.memoires)
        self._montrer_memoires()
        return page

    def _onglet_carnet(self, options):
        page = QtWidgets.QWidget()
        grille = QtWidgets.QGridLayout(page)
        self.contact = {}
        for rang, (cle, titre) in enumerate((("call", "Indicatif"), ("rst_sent", "Report donné"), ("rst_rcvd", "Report reçu"),
                                             ("name", "Prénom"), ("qth", "Ville"), ("gridsquare", "Locator"),
                                             ("comment", "Remarque"))):
            self.contact[cle] = QtWidgets.QLineEdit()
            grille.addWidget(QtWidgets.QLabel(titre), rang // 4 * 2, rang % 4)
            grille.addWidget(self.contact[cle], rang // 4 * 2 + 1, rang % 4)
        noter = QtWidgets.QPushButton("Noter dans le carnet")
        noter.clicked.connect(self._noter_contact)
        dossier = QtWidgets.QPushButton("Ouvrir le dossier du carnet")
        dossier.clicked.connect(lambda: open_folder(profils.DOSSIER))
        grille.addWidget(noter, 4, 0, 1, 2)
        grille.addWidget(dossier, 4, 2, 1, 2)
        grille.setRowStretch(5, 1)
        return page

    def _barre_emission(self, options):
        ligne = QtWidgets.QHBoxLayout()
        self.source_tx = QtWidgets.QComboBox()
        self.source_tx.setMinimumWidth(260)
        self.source_tx.setToolTip("Ce qui part à l'émission")
        self.source_tx.activated.connect(self._source_choisie)
        self.fichier_tx = ""
        self.bouton_tx = QtWidgets.QPushButton("ÉMETTRE")
        self.bouton_tx.setCheckable(True)
        self.bouton_tx.setMinimumSize(170, 40)
        self.bouton_tx.clicked.connect(self._bouton_tx)
        self.duree_tx = QtWidgets.QLabel("")
        ligne.addWidget(QtWidgets.QLabel("À l'émission"))
        ligne.addWidget(self.source_tx)
        ligne.addStretch(1)
        ligne.addWidget(self.duree_tx)
        ligne.addWidget(self.bouton_tx)
        return ligne

    # --- ce que la radio sait faire ---------------------------------------------
    def _selon_la_radio(self):
        """Refait les commandes d'après les capacités de la radio choisie."""
        c = self.caps
        self._reglages, self._fonctions, self._choix = {}, {}, {}
        peut_freq = c.peut("set Frequency")
        self.aller.setEnabled(peut_freq)

        self.modes.clear()
        for mode in c.modes:
            self.modes.addItem(mode_affiche(mode), mode)
        self.modes.setCurrentIndex(-1)
        self.modes.setEnabled(c.peut("set Mode") and bool(c.modes))

        vider(self.zone_vfo)
        boutons = []
        if c.peut("set VFO"):
            paire = next((p for p in (("VFOA", "VFOB"), ("Main", "Sub"), ("MainA", "MainB")) if set(p) <= set(c.vfos)), ())
            for nom in paire:
                boutons.append((nom.replace("VFO", "").replace("Main", "Principal").replace("Sub", "Second"), f"V {nom}",
                                f"Passe sur {nom}"))
        if c.peut("ctl Mem/VFO"):
            for cle, titre, aide in OPERATIONS:
                if cle in c.operations and not (cle == "TOGGLE" and "XCHG" in c.operations):
                    boutons.append((titre, f"G {cle}", aide))
        for i, (titre, commande, aide) in enumerate(boutons):
            bouton = QtWidgets.QPushButton(titre)
            bouton.setToolTip(aide)
            bouton.setFixedWidth(108)
            bouton.clicked.connect(lambda _, t=commande: self._operation(t))
            self.zone_vfo.addWidget(bouton, i // 3, i % 3)
        rang = (len(boutons) + 2) // 3
        self.split = None
        if c.peut("set Split VFO") and "VFOB" in c.vfos:
            self.split = QtWidgets.QCheckBox("Split")
            self.split.setToolTip("Émettre sur l'autre VFO")
            self.split.clicked.connect(lambda v: self.moteur and self.moteur.regler("split", f"S {int(v)} {'VFOB' if v else 'VFOA'}"))
            self.zone_vfo.addWidget(self.split, rang, 0)
        self.decalages = {}
        for cle, lettre, maxi in (("rit", "J", c.rit_max), ("xit", "Z", c.xit_max)):
            if c.peut(f"set {cle.upper()}") and maxi:
                case = QtWidgets.QSpinBox()
                case.setRange(-maxi, maxi)
                case.setSingleStep(10)
                case.setPrefix(f"{cle.upper()} ")
                case.setSuffix(" Hz")
                case.setKeyboardTracking(False)
                case.setFixedWidth(108)
                case.valueChanged.connect(lambda v, k=cle, l=lettre: self._decaler(k, l, v))
                self.zone_vfo.addWidget(case, rang, 1 + len(self.decalages))
                self.decalages[cle] = case

        vider(self.zone_bandes)
        self.boutons_bande = {}
        visibles = [b for b in BANDES if peut_freq and c.reception and c.couvre(b[3])]
        for i, bande in enumerate(visibles):
            bouton = QtWidgets.QPushButton(bande[0])
            bouton.setCheckable(True)
            bouton.setFixedWidth(52)
            bouton.setStyleSheet("QPushButton { padding: 2px 0; } QPushButton:checked { background: #ffd54a; color: #101418; }")
            bouton.setToolTip(f"{bande[1] / 1e6:g} – {bande[2] / 1e6:g} MHz")
            bouton.clicked.connect(lambda _, b=bande: self._bande(b))
            self.zone_bandes.addWidget(bouton, i // 3, i % 3)
            self.boutons_bande[bande[0]] = bouton

        vider(self.zone_principaux)
        for nom, titre in PRINCIPAUX:
            if nom in c.niveaux:
                self.zone_principaux.addWidget(self._reglage(nom, titre))
        self.zone_principaux.addStretch(1)

        page = QtWidgets.QWidget()
        colonne = QtWidgets.QVBoxLayout(page)
        cases = QtWidgets.QGridLayout()
        for i, (nom, titre, aide) in enumerate(f for f in FONCTIONS if f[0] in c.fonctions):
            case = QtWidgets.QCheckBox(titre)
            case.setToolTip(aide)
            case.clicked.connect(lambda v, n=nom: self.moteur and self.moteur.fonction(n, v))
            self._fonctions[nom] = case
            cases.addWidget(case, i // 6, i % 6)
        colonne.addLayout(cases)
        listes = QtWidgets.QHBoxLayout()
        agc = {"OFF": "Arrêt", "FAST": "Rapide", "MEDIUM": "Moyen", "SLOW": "Lent", "AUTO": "Auto", "SUPERFAST": "Très rapide",
               "USER": "Personnel", "LONG": "Très lent", "ON": "Marche"}
        for nom, titre, valeurs in (("PREAMP", "Préampli", [(0, "Arrêt")] + [(v, str(v)) for v in c.preamplis]),
                                    ("ATT", "Atténuateur", [(0, "Arrêt")] + [(v, f"{v} dB") for v in c.attenuateurs]),
                                    ("AGC", "AGC", [(v, agc.get(n, n.capitalize())) for v, n in c.agc])):
            if nom in c.niveaux and len(valeurs) > 1:
                combo = QtWidgets.QComboBox()
                for valeur, texte in valeurs:
                    combo.addItem(texte, valeur)
                combo.setCurrentIndex(-1)
                combo.activated.connect(lambda _, n=nom, w=combo: self.moteur and self.moteur.niveau(n, w.currentData()))
                self._choix[nom] = combo
                listes.addWidget(QtWidgets.QLabel(titre))
                listes.addWidget(combo)
        listes.addStretch(1)
        colonne.addLayout(listes)
        grille = QtWidgets.QGridLayout()
        for i, (nom, titre) in enumerate(n for n in AUTRES if n[0] in c.niveaux):
            grille.addWidget(self._reglage(nom, titre), i // 3, i % 3, QtCore.Qt.AlignRight)
        colonne.addLayout(grille)
        if not (self._fonctions or self._choix or grille.count()):
            colonne.addWidget(QtWidgets.QLabel("Hamlib ne propose pas d'autre réglage pour cette radio."))
        colonne.addStretch(1)
        self.onglet_reglages.setWidget(page)

        self.tonalite.clear()
        for ton in c.ctcss:
            self.tonalite.addItem(f"{ton / 10:.1f} Hz".replace(".", ","), ton)
        self.tonalite.setCurrentIndex(-1)
        self.sens.setEnabled(c.peut("set Repeater Duplex"))
        self.decalage.setEnabled(c.peut("set Repeater Offset"))
        self.tonalite.setEnabled(c.peut("set CTCSS") and bool(c.ctcss))
        self.ton_emis.setEnabled("TONE" in c.fonctions)
        self.ton_recu.setEnabled("TSQL" in c.fonctions)
        fm = c.peut("set Repeater Duplex") or c.peut("set Repeater Offset") or c.peut("set CTCSS")
        self.onglets.setTabEnabled(self.onglets.indexOf(self.page_fm), fm)
        cw = c.peut("send Morse")
        i = self.onglets.indexOf(self.page_cw)
        self.onglets.setTabEnabled(i, cw)
        self.onglets.setTabToolTip(i, "" if cw else "Hamlib ne sait pas faire émettre de texte en CW à cette radio")

        lus = c.niveaux_lus
        for cle, present in (("S", "STRENGTH" in lus), ("audio", True),
                             ("puissance", bool({"RFPOWER_METER", "RFPOWER_METER_WATTS"} & set(lus))),
                             ("SWR", "SWR" in lus), ("ALC", "ALC" in lus)):
            for w in self._lignes_barres[cle]:
                w.setVisible(present)
        self.mesures.setText("")
        self._selon_le_role()
        self.vue.clear()
        self.vue.addItem("Spectre du son", "audio")
        self._radio_a_un_spectre = bool(self.radio and self.radio.spectre and not self.radio.distant and c.spectre)
        if self.radio and self.radio.serveur:
            self._radio_a_un_spectre = bool(self.radio.spectre and self.serveur.get("spectre"))
        if self._radio_a_un_spectre:
            self.vue.addItem("Spectre de la radio", "rf")
            self.vue.setCurrentIndex(1)
        self.etendue.clear()
        for span in c.spans:
            self.etendue.addItem(f"± {texte_largeur(span // 2)}", span)
        self._changer_vue(self.vue.currentData())

    def _selon_le_role(self):
        """Émission et marche / arrêt : selon la radio et, sur un serveur, selon notre rôle."""
        possible = self._peut_emettre()
        self.bouton_tx.setEnabled(possible or self.emet)
        raison = ("Cette radio ne passe pas en émission par Hamlib : voir « Passage en émission » dans Mes radios")
        if self.radio and self.radio.serveur:
            raison = "Écoute seule : " + ("émission désactivée sur le serveur" if not self.serveur.get("emission")
                                          else "un autre PC est pilote de la radio" if not self.radio.second
                                          else "ce PC a choisi de ne jamais piloter (Mes radios)")
        self.bouton_tx.setToolTip("" if possible else raison)
        self._montrer_marche()

    def _montrer_marche(self):
        """« Allumer » reste proposé quand la radio ne répond pas."""
        self.marche.setText("Éteindre" if self.joignable else "Allumer")
        if not self.radio:
            visible = False
        elif self.radio.serveur:
            visible = not self.radio.second if not self.joignable else \
                self.caps.peut("set Power Stat") and self.serveur.get("role") == "pilote"
        else:
            visible = (self.caps if self.joignable or self.radio.distant else self._caps_modele).peut("set Power Stat")
        self.marche.setVisible(visible)

    def _etat_serveur(self, infos):
        """Le serveur dit qui pilote, et ce qu'il partage."""
        partage = ("spectre", "son", "micro", "emission")
        nouveau = [infos.get(k) for k in partage] != [self.serveur.get(k) for k in partage]
        self.serveur = infos
        role = "pilote" if infos["role"] == "pilote" else \
            f"en second, pilote : {infos['pilote']}" if infos["pilote"] else "en second"
        self.texte_etat.setText(f"{infos['nom']} par le réseau, {role}")
        if nouveau:
            self._selon_la_radio()
            self._fermer_son()
            self._ouvrir_son()
        else:
            self._selon_le_role()
        if infos["role"] != "pilote" and self.emission_voulue:
            self._finir_emission()

    def _peut_emettre(self):
        if self.radio and self.radio.serveur:
            return self.serveur.get("role") == "pilote" and self.serveur.get("emission", False)
        if not self.radio or self.radio.ptt == "None":
            return False
        return self.caps.peut("set PTT") or self.radio.ptt in ("RTS", "DTR")

    def _reglage(self, nom, titre):
        reglage = Reglage(nom, titre, self.caps.niveaux[nom])
        reglage.change.connect(lambda n, v: self.moteur and self.moteur.niveau(n, v))
        if nom not in self.caps.niveaux_lus:
            reglage.curseur.setEnabled(True)    # réglable, mais la radio ne dit pas sa valeur
        self._reglages[nom] = reglage
        return reglage

    # --- choix de la radio --------------------------------------------------------
    def montrer_radios(self):
        self.choix_radio.clear()
        for radio in self.radios:
            self.choix_radio.addItem(radio.nom)

    def _radio_choisie(self, rang):
        if self.radio is not self.radios[rang]:
            self.piloter(self.radios[rang])

    def gerer_radios(self):
        from choix_radio import ChoixRadio
        try:
            dialogue = ChoixRadio(self.radios, self.radio.nom if self.radio else "", self)
        except (hamlib_infos.HamlibAbsent, OSError, subprocess.SubprocessError) as e:
            QtWidgets.QMessageBox.warning(self, "Rigoscope", str(e))
            return False
        dialogue.liberer.connect(self._lacher_radio)
        accepte = dialogue.exec_() == QtWidgets.QDialog.Accepted
        if accepte:
            self.radios = dialogue.radios
            profils.garder_radios(self.radios)
            self.montrer_radios()
            self.piloter(dialogue.choisie)
        elif self.radio and not self.moteur:
            self.piloter(self.radio)        # lâchée pour un essai : on la reprend
        return accepte

    def _lacher_radio(self):
        self._finir_emission()
        if self.moteur:
            self.moteur.arreter()
            self.moteur = None
        self._etat("Radio libérée", False)

    def piloter(self, radio):
        """Passe à cette radio : commande et son."""
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self._lacher_radio()
            self._fermer_son()
            self.radio = radio
            self.choix_radio.setCurrentIndex([r.nom for r in self.radios].index(radio.nom))
            profils.garder_options(radio=radio.nom)
            self.hz, self.mode, self.largeur, self.emet = None, "", 0, False
            self.frequence.setText("--.---.---")
            self.station.setText("")
            self.caps = hamlib_infos.Capacites()
            try:
                self._caps_modele = hamlib_infos.capacites(radio.modele)
            except (OSError, subprocess.SubprocessError, hamlib_infos.HamlibAbsent):
                self._caps_modele = self.caps
            self.serveur, self.joignable = {}, False
            self._selon_la_radio()
            self._ouvrir_son()
            self.moteur = Moteur(radio)
            self.moteur.etat.connect(self._etat)
            self.moteur.message.connect(self._message)
            self.moteur.pret.connect(self._radio_prete)
            self.moteur.valeur.connect(self._valeur)
            self.moteur.spectre.connect(self._spectre_radio)
            self.moteur.start()
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _etat(self, texte, joignable):
        self.texte_etat.setText(texte)
        self.joignable = joignable
        self._montrer_marche()
        self.voyant.setStyleSheet(f"color: {'#3ddc84' if joignable else '#ef5350'}; font-size: 16pt;")
        if joignable and self.moteur and self.serveur:
            self._etat_serveur(self.serveur)        # garde le rôle affiché
        if joignable and self.moteur:
            self.texte_etat.setToolTip("Pour WSJT-X, fldigi… en même temps : choisir « Hamlib NET rigctl », "
                                       f"adresse {self.moteur.adresse}")

    def _message(self, texte):
        self.statusBar().showMessage(texte, 8000)

    def _radio_prete(self, caps):
        self.caps = caps
        self.hz, self.mode, self.largeur = None, "", 0      # à relire : les listes viennent d'être refaites
        self._selon_la_radio()

    # --- valeurs lues sur la radio ---------------------------------------------------
    def _valeur(self, cle, v):
        if not self.moteur or self.sender() is not self.moteur or self.moteur.gelee(cle):
            return                      # ancienne radio, ou valeur lue avant notre dernier réglage
        genre, _, nom = cle.partition(" ")
        if genre == "level":
            self._niveau(nom, v)
        elif genre == "func":
            case = {"TONE": self.ton_emis, "TSQL": self.ton_recu}.get(nom) or self._fonctions.get(nom)
            if case is not None:
                case.setChecked(v)
        elif cle == "serveur":
            self._etat_serveur(v)
        elif cle == "freq":
            self._montrer_frequence(v)
        elif cle == "mode":
            self._montrer_mode(*v)
        elif cle == "ptt":
            self._montrer_emission(v)
        elif cle == "vfo":
            self.vfo = v
            self.titre_vfo.setText(v.replace("VFO", "VFO "))
        elif cle == "split" and self.split is not None:
            self.split.setChecked(v)
        elif cle in ("rit", "xit") and cle in self.decalages:
            case = self.decalages[cle]
            if not case.hasFocus():
                case.blockSignals(True)
                case.setValue(v)
                case.blockSignals(False)
        elif cle == "relais":
            self.sens.setCurrentIndex(self.sens.findData(v))
        elif cle == "decalage" and not self.decalage.hasFocus():
            self.decalage.blockSignals(True)
            self.decalage.setValue(v // 1000)
            self.decalage.blockSignals(False)
        elif cle == "ctcss":
            self.tonalite.setCurrentIndex(self.tonalite.findData(v))
        elif cle == "cw":
            self.parti_cw.setText((self.parti_cw.text() + " " + v)[-160:])

    def _niveau(self, nom, v):
        if nom in self._reglages:
            self._reglages[nom].poser(v)
            if nom == "KEYSPD" and 5 <= v <= 50 and not self.vitesse_cw.hasFocus():
                self.vitesse_cw.blockSignals(True)
                self.vitesse_cw.setValue(round(v))
                self.vitesse_cw.blockSignals(False)
                self.moteur.mots_minute = max(5, round(v))
        elif nom in self._choix:
            if not self._choix[nom].view().isVisible():
                self._choix[nom].setCurrentIndex(self._choix[nom].findData(round(v)))
        elif nom == "STRENGTH":
            self._barre("S", v, texte_smetre(v))
        elif nom == "RFPOWER_METER":
            self._barre("puissance", v * 100, self._mesures.get("watts") or f"{v * 100:.0f} %")
        elif nom == "RFPOWER_METER_WATTS":
            self._mesures["watts"] = f"{v:.0f} W" if v < 10_000 else ""
            if "RFPOWER_METER" not in self.caps.niveaux_lus:
                self._barre("puissance", v, self._mesures["watts"])
        elif nom == "SWR":
            self._barre("SWR", max(v, 1), f"{v:.1f}".replace(".", ",") if v >= 1 else "—")
        elif nom == "ALC":
            self._barre("ALC", v * 100, f"{v * 100:.0f} %")
        elif nom in ("ID_METER", "VD_METER", "COMP_METER"):
            unite = {"ID_METER": "A", "VD_METER": "V", "COMP_METER": "dB de compression"}[nom]
            self._mesures[nom] = f"{v:.1f} {unite}".replace(".", ",", 1)
            self.mesures.setText("   ".join(self._mesures[n] for n in ("VD_METER", "ID_METER", "COMP_METER")
                                            if n in self._mesures))
        elif nom == "SPECTRUM_SPAN":
            self.etendue.setCurrentIndex(self.etendue.findData(round(v)))

    def _barre(self, cle, valeur, texte):
        barre, etiquette = self.barres[cle]
        barre.setValue(valeur)
        etiquette.setText(texte)

    def _montrer_frequence(self, hz):
        if hz == self.hz:
            return
        self.hz = hz
        self.frequence.setText(texte_frequence(hz))
        for nom, bas, haut, _, _ in BANDES:
            dedans = bas <= hz <= haut
            if nom in self.boutons_bande:
                self.boutons_bande[nom].setChecked(dedans)
        self._montrer_station()
        self._placer_reperes()

    def _montrer_mode(self, mode, largeur):
        if (mode, largeur) == (self.mode, self.largeur):
            return
        self.modes.setCurrentIndex(self.modes.findData(mode))
        connues = list(self.caps.largeurs.get(mode, []))
        if largeur > 0 and largeur not in connues:
            connues = sorted(connues + [largeur], reverse=True)
        self.largeurs.clear()
        for hz in connues:
            self.largeurs.addItem(texte_largeur(hz), hz)
        self.largeurs.setCurrentIndex(self.largeurs.findData(largeur))
        self.largeurs.setEnabled(len(connues) > 1)
        self.mode, self.largeur = mode, largeur
        self._placer_reperes()

    # --- commandes ---------------------------------------------------------------------
    def accorder(self, hz):
        if not self.moteur or not self.caps.peut("set Frequency"):
            return
        self._retenir_bande()
        hz = max(1, int(hz))
        if not self.caps.couvre(hz):
            self._message(f"{hz / 1e6:.3f} MHz est hors de ce que reçoit cette radio".replace(".", ",", 1))
            return
        self.moteur.frequence(hz)
        self._montrer_frequence(hz)

    def _crans(self, crans):
        if self.hz is None:
            return
        pas = self.pas.currentData()
        # on retombe sur un multiple du pas, comme un VFO à crans
        self.accorder((self.hz // pas + crans) * pas if crans > 0 or self.hz % pas == 0 else (self.hz // pas + crans + 1) * pas)

    def _aller_a(self):
        hz = lire_frequence(self.aller.text())
        if hz is None:
            self._message("Fréquence incomprise : 14.074 (MHz) ou 14074 (kHz)")
            return
        self.accorder(hz)
        self.aller.clear()

    def _largeur_choisie(self, _):
        if self.moteur and self.mode:
            self.moteur.mode(self.mode, self.largeurs.currentData())

    def _bande(self, bande):
        """Revient où on en était sur cette bande, avec cette radio."""
        self._retenir_bande()
        nom, _, _, depart, mode = bande
        garde = self._bandes_vues.get(self.radio.nom, {}).get(nom)
        if garde:
            depart, mode = garde
        else:
            mode = hamlib_infos.mode_hamlib(mode, self.caps.modes)
        self.accorder(depart)
        if self.moteur and mode in self.caps.modes and self.caps.peut("set Mode"):
            self.moteur.mode(mode)
        for autre, bouton in self.boutons_bande.items():
            bouton.setChecked(autre == nom)

    def _operation(self, commande):
        if not self.moteur:
            return
        if commande == "G TUNE" and not self._peut_emettre():
            self._message("L'accord fait émettre la radio, réglée ici en écoute seule")
            return
        self.moteur.agir(commande)

    def _decaler(self, cle, lettre, hz):
        if not self.moteur:
            return
        self.moteur.regler(cle, f"{lettre} {hz}")
        if cle.upper() in self.caps.fonctions:
            self.moteur.fonction(cle.upper(), hz != 0)

    def _marche_arret(self):
        if not self.moteur:
            return
        if not self.joignable:
            self.moteur.allumer()
            return
        reponse = QtWidgets.QMessageBox.question(self, "Rigoscope", f"Éteindre {self.radio.nom} ?")
        if reponse == QtWidgets.QMessageBox.Yes:
            self._finir_emission()
            self.moteur.agir("\\set_powerstat 0")

    # --- son ------------------------------------------------------------------------------
    def _ouvrir_son(self):
        self._remplir_sources_tx()
        self.haut_parleur.clear()
        self.ecoute.setChecked(False)
        try:
            for nom, texte in audio.sorties():
                if nom != self.radio.sortie or self.radio.son_pc:
                    self.haut_parleur.addItem(texte, nom)
            retenu = self.haut_parleur.findData(profils.options().get("haut_parleur"))
            self.haut_parleur.setCurrentIndex(max(retenu, 0))
            if self.radio.serveur:
                if self.serveur:            # sinon, plus tard : quand le serveur aura dit ce qu'il partage
                    self.liaisons.ouvrir_serveur(*hote_port(self.radio.serveur, serveur_distant.PORT), self.serveur)
                    self._remplir_sources_tx()
            else:
                self.liaisons.ouvrir(self.radio)
        except audio.SonIndisponible as e:
            self._message(f"Son : {e}")
        self.ecoute.setEnabled(bool(self.liaisons.entree and self.haut_parleur.count()))
        if not self.liaisons.entree:
            if self.radio.serveur:
                self.info_decodeur.setText("Le serveur ne partage pas de son" if self.serveur else "")
                return
            self.info_decodeur.setText("Pas de son : le choisir dans « Mes radios… » pour le spectre et les décodeurs")
            return
        self.lecteur = audio.Lecteur(self.liaisons.entree)
        self.lecteur.spectre.connect(self._spectre_son)
        self.lecteur.panne.connect(self._message)
        self.lecteur.decode.connect(self._decode)
        self.lecteur.etat_decodeur.connect(self._etat_decodeur)
        self.lecteur.start()
        self._changer_decodeur()

    def _fermer_son(self):
        self.enregistrer.setChecked(False)
        if self.lecteur:
            decodeur, self.lecteur.decodeur = self.lecteur.decodeur, None
            self.lecteur.arreter()
            if hasattr(decodeur, "close"):
                decodeur.close()
            self.lecteur = None
        self.liaisons.fermer()
        self._barre("audio", -70, "—")

    def _ecouter(self, oui):
        try:
            if oui and self.liaisons.entree and self.haut_parleur.currentData():
                self.liaisons.ecouter(self.haut_parleur.currentData(), self.volume.value())
                profils.garder_options(haut_parleur=self.haut_parleur.currentData())
                if self.emet:
                    audio.regler_flux(audio.ECOUTE, muet=True)
            else:
                self.liaisons.couper_ecoute()
        except audio.SonIndisponible as e:
            self._message(f"Écoute : {e}")
            self.ecoute.setChecked(False)

    def _volume_pc(self, volume):
        if self.liaisons.ecoute:
            try:
                audio.regler_flux(audio.ECOUTE, volume)
            except audio.SonIndisponible:
                pass

    def _enregistrer(self, oui):
        if not self.lecteur:
            self.enregistrer.setChecked(False)
            return
        if oui:
            os.makedirs(DOSSIER_SON, exist_ok=True)
            chemin = os.path.join(DOSSIER_SON, time.strftime("%Y-%m-%d_%H-%M-%S") + f"_{(self.hz or 0) // 1000}kHz.wav")
            try:
                self.lecteur.enregistrer(chemin)
            except OSError as e:
                self._message(f"Enregistrement impossible : {e}")
                self.enregistrer.setChecked(False)
        else:
            self.lecteur.arreter_enregistrement()
            self.enregistrer.setText("Enregistrer le son")

    def _ouvrir_dossier(self):
        os.makedirs(DOSSIER_SON, exist_ok=True)
        open_folder(DOSSIER_SON)

    # --- spectre ------------------------------------------------------------------------------
    def _changer_vue(self, vue):
        self._vue = vue or "audio"
        radio = self._vue == "rf"
        self.etendue.setVisible(radio and self.etendue.count() > 0)
        self.fmax.setVisible(not radio)
        self._cascade = self._moyenne = self._bords = None
        self._plancher = 10.0 if radio else -100.0
        self.courbe_zone.setYRange(0, 100, padding=0) if radio else self.courbe_zone.setYRange(-130, 0, padding=0)
        self.courbe_zone.setLabel("left", "Niveau" if radio else "dBFS")
        self.courbe.setFillLevel(0 if radio else -140)
        self.courbe.setData([], [])
        self.image.clear()
        self.cascade_zone.setLabel("bottom", "Fréquence (kHz)" if radio else "Fréquence audio (Hz)")
        if not radio:
            self.courbe_zone.setXRange(0, self.fmax.value(), padding=0)
        self._placer_reperes()

    def _spectre_son(self, db, niveau):
        self._barre("audio", niveau, f"{niveau:.0f} dB")
        if self._vue == "audio":
            n = min(len(db), int(self.fmax.value() / audio.HZ_PAR_CASE) + 1)
            self._tracer(db[:n], 0, n * audio.HZ_PAR_CASE, 0.4)

    def _spectre_radio(self, points, bas, haut):
        if self._vue == "rf":
            self._tracer(points, bas / 1000, haut / 1000, 0.5)

    def _tracer(self, ligne, x0, x1, poids):
        n = len(ligne)
        if self._cascade is None or self._cascade.shape[1] != n or self._bords != (x0, x1):
            avant, largeur = self._bords, x1 - x0
            if self._cascade is not None and self._cascade.shape[1] == n and avant and abs(avant[1] - avant[0] - largeur) < 1e-6:
                # la fréquence a bougé : l'historique glisse avec elle
                pas = max(-n, min(n, round((avant[0] - x0) / largeur * n)))
                self._cascade = np.roll(self._cascade, pas, axis=1)
                if pas > 0:
                    self._cascade[:, :pas] = -200
                elif pas < 0:
                    self._cascade[:, pas:] = -200
            else:
                self._cascade = np.full((HISTORIQUE, n), -200, np.float32)
            self._bords = (x0, x1)
            self._moyenne = None
            self.courbe_zone.setXRange(x0, x1, padding=0)
            self.cascade_zone.setYRange(0, HISTORIQUE, padding=0)
        self._moyenne = ligne if self._moyenne is None else (1 - poids) * self._moyenne + poids * ligne
        self._plancher += 0.05 * (float(np.percentile(self._moyenne, 20)) - 3 - self._plancher)
        self._cascade = np.roll(self._cascade, 1, axis=0)
        self._cascade[0] = ligne
        self.courbe.setData(x0 + (np.arange(n) + 0.5) * (x1 - x0) / n, self._moyenne)
        self.image.setImage(self._cascade, autoLevels=False, levels=(self._plancher, self._plancher + self.contraste.value()))
        self.image.setRect(QtCore.QRectF(x0, 0, x1 - x0, HISTORIQUE))

    def _placer_reperes(self):
        visible = self._vue == "rf" and self.hz is not None
        for ligne, zone in zip(self.reperes, self.zones):
            ligne.setVisible(visible)
            zone.setVisible(visible and self.largeur > 0)
            if visible:
                ligne.setValue(self.hz / 1000)
                bas, haut = passante(self.mode, self.largeur)
                zone.setRegion(((self.hz + bas) / 1000, (self.hz + haut) / 1000))

    def _clic_spectre(self, evenement):
        zone = self.courbe_zone.vb
        if evenement.button() != QtCore.Qt.LeftButton:
            return
        x = zone.mapSceneToView(evenement.scenePos()).x()
        if self._vue == "rf":
            self.accorder(round(x * 1000))
        elif self.lecteur and self.lecteur.decodeur and x > 50:
            self.lecteur.decodeur.auto_pitch = False
            self.lecteur.decodeur.set_pitch(float(x))

    # --- décodeur ------------------------------------------------------------------------------
    def _changer_decodeur(self, *_):
        cle = self.decodeur.currentData()
        if not self.lecteur:
            return
        ancien, self.lecteur.decodeur = self.lecteur.decodeur, None
        if hasattr(ancien, "close"):
            ancien.close()
        for note in self.notes:
            note.setVisible(False)
        self.lecteur.decodeur = decodeurs.creer(cle, audio.RATE)
        if cle == "aucun":
            self._etat_decodeur("", 0, False)

    def _decode(self, texte):
        curseur = self.texte.textCursor()
        curseur.movePosition(QtGui.QTextCursor.End)
        curseur.insertText(texte)
        barre = self.texte.verticalScrollBar()
        barre.setValue(barre.maximum())

    def _etat_decodeur(self, texte, note, signal_present):
        self.info_decodeur.setText(texte)
        self.voyant_decodeur.setStyleSheet(f"color: {'#3ddc84' if signal_present else '#455a64'}; font-size: 14pt;")
        for ligne in self.notes:
            ligne.setVisible(self._vue == "audio" and note > 0)
            ligne.setValue(note)

    # --- émission --------------------------------------------------------------------------------
    def _remplir_sources_tx(self):
        self.source_tx.clear()
        self.source_tx.addItem("Micro de la radio", "")
        self.fichier_tx = ""
        if not (self.liaisons.sortie if self.radio.serveur else self.radio.sortie):
            return
        try:
            for nom, texte in audio.entrees():
                if nom != self.radio.entree or self.radio.son_pc:
                    self.source_tx.addItem(f"PC : {texte}", nom)
        except audio.SonIndisponible:
            pass
        self.source_tx.addItem("Fichier son…", "fichier")

    def _source_choisie(self, _):
        if self.source_tx.currentData() != "fichier":
            return
        chemin, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Son à émettre", DOSSIER_SON if os.path.isdir(DOSSIER_SON)
                                                          else user_folder("MUSIC"), "Sons (*.wav *.flac *.ogg *.mp3)")
        if chemin:
            self.fichier_tx = chemin
            self.source_tx.setItemText(self.source_tx.currentIndex(), f"Fichier : {os.path.basename(chemin)}")
        elif not self.fichier_tx:
            self.source_tx.setCurrentIndex(0)

    def _bouton_tx(self, oui):
        if not oui:
            self._finir_emission()
            return
        if not self.moteur or not self._peut_emettre():
            self.bouton_tx.setChecked(False)
            return
        source = self.source_tx.currentData()
        if source and not self.liaisons.sortie:
            self._message("Pas de sortie son vers la radio : la choisir dans « Mes radios… »")
            self.bouton_tx.setChecked(False)
            return
        self.emission_voulue = True
        self._debut_tx = time.monotonic()
        self.moteur.emettre(True)

    def _finir_emission(self):
        self.emission_voulue = False
        self._couper_son_tx()
        if self.moteur:
            self.moteur.emettre(False)
        self.bouton_tx.setChecked(False)

    def _couper_son_tx(self):
        self.liaisons.couper_micro()
        if self._lecture_tx:
            if self._lecture_tx.poll() is None:
                self._lecture_tx.terminate()
            self._lecture_tx.wait(2)
            self._lecture_tx.stderr.close()
            self._lecture_tx = None

    def _montrer_emission(self, emet):
        if emet == self.emet:
            if not emet and self.emission_voulue and time.monotonic() - self._debut_tx > 3:
                self._finir_emission()      # la radio n'est jamais passée en émission
            return
        self.emet = emet
        self.bouton_tx.setChecked(emet)
        self.bouton_tx.setStyleSheet("background: #c62828; color: white;" if emet else "")
        self.bouton_tx.setText("EN ÉMISSION" if emet else "ÉMETTRE")
        if self.liaisons.ecoute:            # pas de larsen
            try:
                audio.regler_flux(audio.ECOUTE, muet=emet)
            except audio.SonIndisponible:
                pass
        if emet:
            self._debut_tx = time.monotonic()
            if self.emission_voulue:
                self._envoyer_son_tx()
        else:
            self.emission_voulue = False
            self._couper_son_tx()
            self._mesures.clear()
            self.mesures.setText("")
            for cle, repos in (("puissance", 0), ("SWR", 1), ("ALC", 0)):
                self._barre(cle, repos, "—")
            self.duree_tx.setText("")

    def _envoyer_son_tx(self):
        """La radio émet : on lui envoie le micro du PC ou le fichier."""
        source = self.source_tx.currentData()
        try:
            if source == "fichier":
                self._fin_fichier = 0.0
                self._lecture_tx = audio.jouer(self.fichier_tx, self.liaisons.sortie)
            elif source:
                self.liaisons.micro(source)
        except (audio.SonIndisponible, OSError) as e:
            self._message(f"Émission arrêtée, son impossible : {e}")
            self._finir_emission()

    def _envoyer_cw(self, texte):
        texte = " ".join(re.sub(r"[^A-Z0-9 ?/.,=+\-]", "", texte.upper()).split())
        if not texte or not self.moteur:
            return
        if not self._peut_emettre():
            self._message("Radio réglée en écoute seule")
            return
        if "CW" not in self.mode:
            self._message("Passer d'abord la radio en CW")
            return
        self.parti_cw.setText("")
        self.moteur.cw(texte)
        self.message_cw.clear()

    def _message_cw(self, modele):
        moi, lui = self.indicatif.text().strip().upper(), self.correspondant.text().strip().upper()
        if not moi or "{dest}" in modele and not lui:
            self._message("Remplir d'abord mon indicatif" + ("" if not moi else " et celui du correspondant"))
            return
        self._envoyer_cw(modele.format(call=moi, dest=lui))

    def _vitesse_cw(self, mots):
        if self.moteur:
            self.moteur.mots_minute = mots
            if "KEYSPD" in self.caps.niveaux:
                self.moteur.niveau("KEYSPD", mots)

    # --- mémoires et carnet ---------------------------------------------------------------------------
    def _montrer_memoires(self):
        self._memoires.sort(key=lambda m: m["hz"])
        self.memoires.setRowCount(len(self._memoires))
        for rang, m in enumerate(self._memoires):
            for colonne, texte in enumerate((m["nom"], texte_frequence(m["hz"]), mode_affiche(m["mode"]),
                                             texte_largeur(m["largeur"]) if m["largeur"] > 0 else "")):
                self.memoires.setItem(rang, colonne, QtWidgets.QTableWidgetItem(texte))

    def _garder_memoire(self):
        if self.hz is None:
            return
        nom = self.nom_memoire.text().strip() or self.station.text().strip() or texte_frequence(self.hz)
        self._memoires.append({"nom": nom, "hz": self.hz, "mode": self.mode, "largeur": self.largeur})
        profils.ecrire("memoires.json", self._memoires)
        self.nom_memoire.clear()
        self._montrer_memoires()

    def _supprimer_memoire(self):
        rang = self.memoires.currentRow()
        if 0 <= rang < len(self._memoires):
            del self._memoires[rang]
            profils.ecrire("memoires.json", self._memoires)
            self._montrer_memoires()

    def _rappeler_memoire(self, rang, _):
        m = self._memoires[rang]
        self.accorder(m["hz"])
        # une autre radio peut nommer ce mode autrement (USB-D : PKTUSB)
        mode = hamlib_infos.mode_hamlib(mode_affiche(m["mode"]), self.caps.modes)
        if self.moteur and mode in self.caps.modes and self.caps.peut("set Mode") and self.caps.couvre(m["hz"]):
            self.moteur.mode(mode, max(m["largeur"], 0) if m["largeur"] in self.caps.largeurs.get(mode, []) else 0)

    def _noter_contact(self):
        champs = {cle: champ.text().strip() for cle, champ in self.contact.items()}
        if not champs["call"] or self.hz is None:
            self._message("Il faut au moins l'indicatif, et une radio connectée")
            return
        maintenant = datetime.datetime.now(datetime.timezone.utc)
        mode, sous_mode = carnet.adif_mode(mode_affiche(self.mode), None if self.decodeur.currentData() == "aucun" else
                                           {"rtty50": "rtty", "psk": "psk:BPSK31", "psk63": "psk:BPSK63", "cw": None}.get(
                                               self.decodeur.currentData(), self.decodeur.currentData()))
        champs["call"] = champs["call"].upper()
        for cle in ("rst_sent", "rst_rcvd"):
            champs[cle] = champs[cle] or carnet.default_report(mode)
        qso = {**champs, "band": carnet.adif_band(self.hz), "freq": f"{self.hz / 1e6:.6f}", "mode": mode,
               "submode": sous_mode, "qso_date": maintenant.strftime("%Y%m%d"), "time_on": maintenant.strftime("%H%M%S"),
               "station_callsign": self.indicatif.text().strip().upper(), "my_rig": f"{self.caps.marque} {self.caps.nom}"}
        try:
            carnet.save_adif(CARNET, carnet.adif_record(qso))
        except OSError as e:
            self._message(f"Carnet : {e}")
            return
        self._message(f"{champs['call']} noté dans {CARNET}")
        for champ in self.contact.values():
            champ.clear()

    # --- divers ------------------------------------------------------------------------------------------
    def _stations_pretes(self, index):
        self._stations = index
        self._montrer_station()

    def _montrer_station(self):
        texte = ""
        if self.hz and 148_500 <= self.hz <= 30_000_000:
            texte = eibi.texte_station(eibi.station(self._stations, self.hz / 1000, eibi.minutes_utc()))
        self.station.setText(texte)

    def _chaque_demi_seconde(self):
        if self.emet:
            self.duree_tx.setText(f"{time.monotonic() - self._debut_tx:.0f} s")
            if self._lecture_tx and self._lecture_tx.poll() is not None:
                self._fin_fichier = self._fin_fichier or time.monotonic()
                # par le réseau, la fin du son arrive un peu après
                if time.monotonic() - self._fin_fichier >= (0.3 if self.radio.serveur else 0):
                    self._finir_emission()
        if self.enregistrer.isChecked() and self.lecteur:
            secondes = self.lecteur.trames // audio.RATE
            self.enregistrer.setText(f"Arrêter ({secondes // 60}:{secondes % 60:02d})")
        self._retenir_bande()

    def _retenir_bande(self):
        """Dernière fréquence et dernier mode de la bande en cours, propres à chaque radio."""
        if self.radio and self.hz and self.mode:
            bande = next((b[0] for b in BANDES if b[1] <= self.hz <= b[2]), None)
            if bande:
                self._bandes_vues.setdefault(self.radio.nom, {})[bande] = [self.hz, self.mode]

    def closeEvent(self, evenement):
        self._horloge.stop()
        self.hide()
        self._lacher_radio()
        self._fermer_son()
        profils.ecrire("bandes.json", self._bandes_vues)
        profils.garder_options(pas=self.pas.currentData(), fmax=self.fmax.value(), contraste=self.contraste.value(),
                               volume=self.volume.value(), indicatif=self.indicatif.text().strip().upper(),
                               vitesse_cw=self.vitesse_cw.value())
        self._eibi.wait(3000)
        evenement.accept()


def palette():
    p = QtGui.QPalette()
    for role, couleur in ((QtGui.QPalette.Window, "#101418"), (QtGui.QPalette.WindowText, "#e0e0e0"),
                          (QtGui.QPalette.Base, "#1a2027"), (QtGui.QPalette.Text, "#e0e0e0"),
                          (QtGui.QPalette.Button, "#1f262e"), (QtGui.QPalette.ButtonText, "#e0e0e0"),
                          (QtGui.QPalette.ToolTipBase, "#1a2027"), (QtGui.QPalette.ToolTipText, "#e0e0e0"),
                          (QtGui.QPalette.Highlight, "#1b5e20"), (QtGui.QPalette.PlaceholderText, "#6b7682")):
        p.setColor(role, QtGui.QColor(couleur))
    return p


def application():
    pg.setConfigOptions(imageAxisOrder="row-major", antialias=True, background="#101418")
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("Rigoscope")
    app.setDesktopFileName("rigoscope")
    app.setWindowIcon(QtGui.QIcon(ICONE))
    app.setStyle("Fusion")
    app.setPalette(palette())
    app.setStyleSheet(look_radio.style() + """
        QTabWidget::pane { border: 1px solid #2a3138; border-radius: 4px; }
        QTabBar::tab { padding: 5px 14px; background: #1a2026; color: #b0bec5; border: 1px solid #2a3138; }
        QTabBar::tab:selected { background: #2c343c; color: #ffb300; }
        QTabBar::tab:disabled { color: #455a64; }""")
    return app


def main():
    analyse = argparse.ArgumentParser(description=__doc__)
    analyse.add_argument("--radio", help="nom d'une radio enregistrée, à piloter au démarrage")
    analyse.add_argument("--version", action="version", version=f"Rigoscope {VERSION}")
    args = analyse.parse_args()
    app = application()
    try:
        audio.nettoyer()
    except audio.SonIndisponible:
        pass
    fenetre = Fenetre(profils.radios())
    fenetre.montrer_radios()
    fenetre.show()
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, lambda *_: fenetre.close())     # la radio repasse en réception avant de fermer

    def demarrer():
        voulue = args.radio or profils.options().get("radio")
        radio = next((r for r in fenetre.radios if r.nom == voulue), fenetre.radios[0] if fenetre.radios else None)
        if radio:
            fenetre.piloter(radio)
        elif not fenetre.gerer_radios():
            fenetre.texte_etat.setText("Choisir une radio avec « Mes radios… »")

    QtCore.QTimer.singleShot(0, demarrer)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
