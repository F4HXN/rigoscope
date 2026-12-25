"""Fenêtre « Mes radios » : choisir un poste parmi tous ceux de Hamlib."""
import glob
import os
import subprocess

from PyQt5 import QtCore, QtWidgets

import audio
import hamlib_infos
from moteur import commande_rigctl, hote_port
from profils import Radio
import serveur_distant

VITESSES = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)
PTT = [("RIG", "Par la commande de la radio (CAT)"), ("RTS", "Ligne RTS du câble"),
       ("DTR", "Ligne DTR du câble"), ("None", "Aucune : écoute seule")]


def ports_serie():
    """Ports par leur nom stable, qui ne change pas quand on rebranche."""
    stables = sorted(glob.glob("/dev/serial/by-id/*"))
    vises = {os.path.realpath(p) for p in stables}
    autres = sorted(p for p in glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*") + glob.glob("/dev/rfcomm*")
                    if p not in vises)
    return stables + autres


class Essai(QtCore.QThread):
    """Demande sa fréquence à la radio, une fois, sans rien changer."""
    fini = QtCore.pyqtSignal(bool, str)

    def __init__(self, radio, parent):
        super().__init__(parent)
        self.radio = radio
        self.infos = {}                 # réponse d'un Rigoscope Serveur

    def _serveur(self):
        self.infos = i = serveur_distant.infos(*hote_port(self.radio.serveur, serveur_distant.PORT))
        if not i["radio"]:
            self.fini.emit(False, f"Le serveur répond, mais pas sa radio ({i['nom']}) : est-elle allumée ?")
            return
        partage = [t for cle, t in (("spectre", "spectre"), ("son", "son"), ("emission", "émission")) if i[cle]]
        texte = f"{i['nom']} répond : {i['frequence'] / 1e6:.6f} MHz".replace(".", ",")
        texte += f". Partagés : commande, {', '.join(partage)}." if partage else ". Partagée : commande."
        self.fini.emit(True, texte + (f" Pilote en ce moment : {i['pilote']}." if i["pilote"] else ""))

    def run(self):
        try:
            if self.radio.serveur:
                self._serveur()
                return
            cmd = commande_rigctl(self.radio)
            sortie = subprocess.run(cmd + ["f"], capture_output=True, text=True, timeout=15,
                                    stdin=subprocess.DEVNULL)
            derniere = (sortie.stdout.strip().splitlines() or [""])[-1]
            if sortie.returncode == 0 and derniere.isdigit() and int(derniere):
                self.fini.emit(True, f"La radio répond : {int(derniere) / 1e6:.6f} MHz".replace(".", ","))
            else:
                self.fini.emit(False, "Pas de réponse. Vérifier : radio allumée, bon port, même vitesse que "
                                      "dans le menu de la radio.")
        except subprocess.TimeoutExpired:
            self.fini.emit(False, "Pas de réponse en 15 secondes.")
        except (OSError, ValueError, hamlib_infos.HamlibAbsent) as e:
            self.fini.emit(False, str(e))


class Recherche(QtCore.QThread):
    fini = QtCore.pyqtSignal(list)

    def run(self):
        try:
            self.fini.emit(serveur_distant.chercher())
        except OSError:
            self.fini.emit([])


class ChoixRadio(QtWidgets.QDialog):
    liberer = QtCore.pyqtSignal()       # l'essai a besoin du port : la fenêtre principale le lâche

    def __init__(self, radios, courante, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mes radios")
        self.resize(1060, 720)
        self.radios = [Radio(**vars(r)) for r in radios] or [Radio(nom="Ma radio")]
        self._modeles = hamlib_infos.modeles()
        self._par_numero = {m.numero: m for m in self._modeles}
        self._remplit = False
        self._essai = None
        self._recherche_serveurs = None
        self.caps = hamlib_infos.Capacites()

        gauche = QtWidgets.QVBoxLayout()
        gauche.addWidget(QtWidgets.QLabel("Radios enregistrées"))
        self.liste = QtWidgets.QListWidget()
        self.liste.setMaximumHeight(130)
        gauche.addWidget(self.liste)
        boutons = QtWidgets.QHBoxLayout()
        self.ajouter = QtWidgets.QPushButton("Ajouter")
        self.retirer = QtWidgets.QPushButton("Retirer")
        boutons.addWidget(self.ajouter)
        boutons.addWidget(self.retirer)
        gauche.addLayout(boutons)
        gauche.addSpacing(8)
        gauche.addWidget(QtWidgets.QLabel(f"Modèle ({len(self._modeles)} connus de {hamlib_infos.version()})"))
        self.recherche = QtWidgets.QLineEdit()
        self.recherche.setPlaceholderText("Chercher : FT-991, IC-705, Kenwood…")
        self.recherche.setClearButtonEnabled(True)
        gauche.addWidget(self.recherche)
        self.arbre = QtWidgets.QTreeWidget()
        self.arbre.setHeaderHidden(True)
        self._feuilles = {}
        marques = {}
        for m in self._modeles:
            marque = m.marque or "Autres"
            if m.numero in hamlib_infos.ESSAIS:
                marque = "Essai sans radio"
            if marque not in marques:
                marques[marque] = QtWidgets.QTreeWidgetItem(self.arbre, [marque])
                marques[marque].setFlags(QtCore.Qt.ItemIsEnabled)
            texte = (m.nom or m.marque) + ("" if m.etat == "Stable" else f"   ({m.etat.lower()})")
            feuille = QtWidgets.QTreeWidgetItem(marques[marque], [texte])
            feuille.setData(0, QtCore.Qt.UserRole, m.numero)
            self._feuilles[m.numero] = feuille
        gauche.addWidget(self.arbre, 1)

        self.nom = QtWidgets.QLineEdit()
        self.modele = QtWidgets.QLabel()
        self.modele.setStyleSheet("color: #ffb300; font-weight: bold;")
        self.resume = QtWidgets.QLabel()
        self.resume.setWordWrap(True)
        self.port = QtWidgets.QComboBox()
        self.port.setEditable(True)
        self.port.lineEdit().setPlaceholderText("/dev/ttyUSB0, ou adresse:port")
        relire = QtWidgets.QPushButton("Relire")
        relire.setToolTip("Chercher de nouveau les câbles branchés")
        ligne_port = QtWidgets.QHBoxLayout()
        ligne_port.addWidget(self.port, 1)
        ligne_port.addWidget(relire)
        self.vitesse = QtWidgets.QComboBox()
        self.civ = QtWidgets.QLineEdit()
        self.civ.setPlaceholderText("vide : adresse d'usine (ex. 94)")
        self.ptt = QtWidgets.QComboBox()
        for cle, texte in PTT:
            self.ptt.addItem(texte, cle)
        self.ptt_port = QtWidgets.QComboBox()
        self.ptt_port.setEditable(True)
        self.ptt_port.lineEdit().setPlaceholderText("vide : même port")
        self.spectre = QtWidgets.QCheckBox("Afficher le spectre envoyé par la radio")
        self.options = QtWidgets.QLineEdit()
        self.options.setPlaceholderText("facultatif : stop_bits=2,timeout=500")
        self.distant = QtWidgets.QLineEdit()
        self.distant.setPlaceholderText("vide : la radio est branchée ici (ex. 192.168.1.20:4532)")
        self.distant.setToolTip("Si un autre PC fait déjà tourner rigctld avec la radio. Le port et la vitesse\n"
                                "ci-dessus ne servent alors pas.")

        self.ou = QtWidgets.QComboBox()
        self.ou.addItems(["Branchée sur ce PC", "Sur un autre PC : Rigoscope Serveur"])
        self.serveur = QtWidgets.QComboBox()
        self.serveur.setEditable(True)
        self.serveur.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.serveur.lineEdit().setPlaceholderText("Chercher, ou taper l'adresse du PC de la radio")
        self.chercher = QtWidgets.QPushButton("Chercher")
        self.chercher.setToolTip("Trouver les serveurs du réseau local")
        self.boite_serveur = QtWidgets.QWidget()
        ligne_serveur = QtWidgets.QHBoxLayout(self.boite_serveur)
        ligne_serveur.setContentsMargins(0, 0, 0, 0)
        ligne_serveur.addWidget(self.serveur, 1)
        ligne_serveur.addWidget(self.chercher)
        self.second = QtWidgets.QCheckBox("Ne jamais piloter : régler et écouter, sans émettre")
        self.second.setToolTip("Sinon, le premier PC connecté au serveur est le pilote : lui seul peut émettre")

        boite = QtWidgets.QGroupBox("Commande de la radio")
        self.formulaire = QtWidgets.QFormLayout(boite)
        for titre, champ in (("Nom", self.nom), ("La radio est", self.ou), ("Serveur", self.boite_serveur),
                             ("Rôle", self.second), ("Modèle", self.modele), ("", self.resume), ("Port", ligne_port),
                             ("Vitesse", self.vitesse), ("Adresse CI-V", self.civ), ("Passage en émission", self.ptt),
                             ("Port de l'émission", self.ptt_port), ("Spectre", self.spectre),
                             ("Réglages Hamlib", self.options), ("Hamlib sur un autre PC", self.distant)):
            self.formulaire.addRow(titre, champ)

        self.son_pc = QtWidgets.QLineEdit()
        self.son_pc.setPlaceholderText("vide : ce PC")
        self.son_pc.setToolTip("Adresse du PC où est branchée la radio, s'il partage son son (PipeWire en réseau)")
        self.entree = QtWidgets.QComboBox()
        self.sortie = QtWidgets.QComboBox()
        self.boite_son = boite_son = QtWidgets.QGroupBox("Son de la radio (facultatif)")
        son = QtWidgets.QFormLayout(boite_son)
        son.addRow("PC de la radio", self.son_pc)
        son.addRow("Son reçu", self.entree)
        son.addRow("Son émis", self.sortie)

        self.tester = QtWidgets.QPushButton("Essayer la liaison")
        self.tester.setToolTip("Demande la fréquence à la radio, sans rien changer dessus")
        self.resultat = QtWidgets.QLabel()
        self.resultat.setWordWrap(True)
        essai = QtWidgets.QHBoxLayout()
        essai.addWidget(self.tester)
        essai.addWidget(self.resultat, 1)
        self.valider = QtWidgets.QPushButton("Utiliser cette radio")
        self.valider.setDefault(True)
        annuler = QtWidgets.QPushButton("Annuler")
        bas = QtWidgets.QHBoxLayout()
        bas.addStretch(1)
        bas.addWidget(annuler)
        bas.addWidget(self.valider)

        droite = QtWidgets.QVBoxLayout()
        droite.addWidget(boite)
        droite.addWidget(boite_son)
        droite.addLayout(essai)
        droite.addStretch(1)
        droite.addLayout(bas)
        colonnes = QtWidgets.QHBoxLayout(self)
        colonnes.addLayout(gauche, 2)
        colonnes.addLayout(droite, 3)

        self.recherche.textChanged.connect(self._filtrer)
        self.arbre.currentItemChanged.connect(self._modele_choisi)
        self.liste.currentRowChanged.connect(self._montrer)
        self.ajouter.clicked.connect(self._ajouter)
        self.retirer.clicked.connect(self._retirer)
        relire.clicked.connect(self._relire_ports)
        self.ptt.currentIndexChanged.connect(self._accorder_champs)
        self.distant.textChanged.connect(self._accorder_champs)
        self.ou.currentIndexChanged.connect(self._accorder_champs)
        self.chercher.clicked.connect(self._chercher)
        self.son_pc.editingFinished.connect(lambda: self._remplir_son(self.entree.currentData(), self.sortie.currentData()))
        self.tester.clicked.connect(self._tester)
        self.valider.clicked.connect(self._valider)
        annuler.clicked.connect(self.reject)

        self._rang = -1
        for r in self.radios:
            self.liste.addItem(r.nom)
        noms = [r.nom for r in self.radios]
        self.liste.setCurrentRow(noms.index(courante) if courante in noms else 0)

    @property
    def choisie(self):
        return self.radios[self._rang]

    def _filtrer(self, texte):
        mots = texte.lower().replace("-", "").split()
        for i in range(self.arbre.topLevelItemCount()):
            marque = self.arbre.topLevelItem(i)
            visibles = 0
            for j in range(marque.childCount()):
                feuille = marque.child(j)
                contenu = f"{marque.text(0)} {feuille.text(0)}".lower().replace("-", "")
                garde = all(mot in contenu for mot in mots)
                feuille.setHidden(not garde)
                visibles += garde
            marque.setHidden(not visibles)
            marque.setExpanded(bool(mots) and visibles > 0)

    def _modele_choisi(self, feuille, _avant=None):
        numero = feuille.data(0, QtCore.Qt.UserRole) if feuille else None
        if numero is None or self._remplit:
            return
        ancien = self._par_numero.get(self.radios[self._rang].modele)
        self.radios[self._rang].modele = numero
        # le nom suit le modèle tant que l'utilisateur ne l'a pas choisi lui-même
        if not self.nom.text() or self.nom.text().startswith("Ma radio") or ancien and self.nom.text() == ancien.titre:
            self.nom.setText(self._par_numero[numero].titre)
        self._montrer_modele(numero, 0)

    def _montrer_modele(self, numero, vitesse):
        modele = self._par_numero.get(numero)
        self.modele.setText(modele.titre if modele else f"n° {numero}, inconnu de cette version de Hamlib")
        try:
            self.caps = hamlib_infos.capacites(numero)
        except (OSError, subprocess.SubprocessError):
            self.caps = hamlib_infos.Capacites()
        c = self.caps
        points = [f"{len(c.modes)} modes"] if c.modes else []
        for present, texte in ((c.peut("set PTT"), "émission"), ("STRENGTH" in c.niveaux_lus, "S-mètre"),
                               (c.peut("send Morse"), "télégraphie"), (c.spectre, "spectre")):
            points += [texte] if present else []
        self.resume.setText("Hamlib gère : " + ", ".join(points) if points else "")
        self.vitesse.clear()
        bas, haut = c.vitesses or (VITESSES[0], VITESSES[-1])
        self.vitesse.addItem(f"Automatique ({haut} bauds)" if c.vitesses else "Automatique", 0)
        for v in VITESSES:
            if bas <= v <= haut:
                self.vitesse.addItem(f"{v} bauds", v)
        self.vitesse.setCurrentIndex(max(self.vitesse.findData(vitesse), 0))
        self._accorder_champs()

    def _accorder_champs(self, *_):
        """Ne laisse actifs que les champs utiles à ce poste."""
        serveur = bool(self.ou.currentIndex())
        for champ, montre in ((self.boite_serveur, serveur), (self.second, serveur), (self.resume, not serveur),
                              (self.modele, not serveur), (self.distant, not serveur)):
            champ.setVisible(montre)
            titre = self.formulaire.labelForField(champ)
            if titre:
                titre.setVisible(montre)
        self.boite_son.setVisible(not serveur)      # le serveur envoie le son lui-même
        self.arbre.setEnabled(not serveur)          # et connaît le modèle
        self.recherche.setEnabled(not serveur)
        distant = serveur or bool(self.distant.text().strip())
        serie = self.caps.liaison == "RS-232"
        ligne = self.ptt.currentData() in ("RTS", "DTR")
        self.port.setEnabled(not distant and self.caps.liaison != "None")
        self.vitesse.setEnabled(not distant and serie)
        self.civ.setEnabled(not distant and serie and self.caps.marque == "Icom")
        self.ptt.setEnabled(not distant)
        self.ptt_port.setEnabled(not distant and ligne)
        self.spectre.setEnabled(serveur or not distant and self.caps.spectre and not ligne)
        self.options.setEnabled(not distant)

    def _chercher(self):
        self.chercher.setEnabled(False)
        self._dire("Recherche des serveurs…")
        self._recherche_serveurs = Recherche(self)
        self._recherche_serveurs.fini.connect(self._serveurs_trouves)
        self._recherche_serveurs.start()

    def _serveurs_trouves(self, trouves):
        self.chercher.setEnabled(True)
        ecrit = self._adresse_serveur()
        self.serveur.clear()
        for adresse, infos in trouves:
            self.serveur.addItem(f"{adresse}   {infos['nom']}", adresse)
        if ecrit or not trouves:
            self.serveur.setEditText(ecrit)
        if trouves:
            self._dire(f"{len(trouves)} serveur{'s' if len(trouves) > 1 else ''} trouvé{'s' if len(trouves) > 1 else ''}.", True)
        else:
            self._dire("Aucun serveur trouvé. Par un VPN la recherche ne passe pas : taper l'adresse.", False)

    def _adresse_serveur(self):
        return (self.serveur.currentText().split() or [""])[0]

    def _dire(self, texte, ok=None):
        self.resultat.setStyleSheet({True: "color: #5bd68a;", False: "color: #ff8a65;"}.get(ok, ""))
        self.resultat.setText(texte)

    def _relire_ports(self):
        for combo in (self.port, self.ptt_port):
            texte = combo.currentText()
            combo.clear()
            combo.addItems(ports_serie())
            combo.setEditText(texte)

    def _remplir_son(self, entree, sortie):
        for combo, lire, valeur in ((self.entree, audio.entrees, entree), (self.sortie, audio.sorties, sortie)):
            combo.clear()
            combo.addItem("Aucun", "")
            try:
                for nom, texte in lire(self.son_pc.text().strip()):
                    combo.addItem(texte, nom)
            except audio.SonIndisponible as e:
                self.resultat.setText(f"Son : {e}")
            if valeur and combo.findData(valeur) < 0:
                combo.addItem(f"{valeur} (absent)", valeur)
            combo.setCurrentIndex(max(combo.findData(valeur or ""), 0))

    def _montrer(self, rang):
        if rang < 0:
            return
        if self._rang >= 0:
            self._noter()
        self._rang = rang
        r = self.radios[rang]
        self._remplit = True
        self._dire("")
        self.nom.setText(r.nom)
        self.port.setEditText(r.port)
        self.ptt_port.setEditText(r.ptt_port)
        self._relire_ports()
        if not r.port and self.port.count():
            self.port.setEditText(self.port.itemText(0) if self.port.count() == 1 else "")
        self.civ.setText(r.civ)
        self.ptt.setCurrentIndex(max(self.ptt.findData(r.ptt), 0))
        self.spectre.setChecked(r.spectre)
        self.options.setText(r.options)
        self.distant.setText(r.distant)
        self.ou.setCurrentIndex(1 if r.serveur else 0)
        self.serveur.setEditText(r.serveur)
        self.second.setChecked(r.second)
        self.son_pc.setText(r.son_pc)
        self.recherche.clear()
        feuille = self._feuilles.get(r.modele)
        if feuille:
            feuille.parent().setExpanded(True)
            self.arbre.setCurrentItem(feuille)
            self.arbre.scrollToItem(feuille, QtWidgets.QAbstractItemView.PositionAtCenter)
        self._montrer_modele(r.modele, r.vitesse)
        self._remplir_son(r.entree, r.sortie)
        self._remplit = False

    def _noter(self):
        """Range le formulaire dans la radio en cours."""
        r = self.radios[self._rang]
        pris = {x.nom for i, x in enumerate(self.radios) if i != self._rang}
        nom = base = self.nom.text().strip() or "Radio"
        n = 2
        while nom in pris:              # le nom désigne la radio : jamais deux fois le même
            nom, n = f"{base} ({n})", n + 1
        r.nom = nom
        r.port = self.port.currentText().strip()
        r.vitesse = self.vitesse.currentData() or 0
        r.civ = self.civ.text().strip().lower().removeprefix("0x").removesuffix("h")
        r.ptt = self.ptt.currentData()
        r.ptt_port = self.ptt_port.currentText().strip()
        r.spectre = self.spectre.isChecked()
        r.options = self.options.text().strip()
        r.distant = self.distant.text().strip()
        r.serveur = self._adresse_serveur() if self.ou.currentIndex() else ""
        r.second = self.second.isChecked()
        r.son_pc = self.son_pc.text().strip()
        r.entree = self.entree.currentData() or ""
        r.sortie = self.sortie.currentData() or ""
        self.liste.item(self._rang).setText(nom)

    def _erreur(self):
        r = self.radios[self._rang]
        if self.ou.currentIndex():
            try:
                if not all(hote_port(r.serveur, serveur_distant.PORT)):
                    raise ValueError
            except ValueError:
                return "Indiquer l'adresse du serveur, ou cliquer sur « Chercher »."
            return ""
        try:
            if r.civ and not 0 < int(r.civ, 16) < 0xE0:
                raise ValueError
        except ValueError:
            return "L'adresse CI-V est un nombre hexadécimal, par exemple 94."
        try:
            if r.distant:
                hote_port(r.distant)
        except ValueError:
            return "L'autre PC s'écrit adresse:port, par exemple 192.168.1.20:4532."
        if not r.distant and not r.port and self.caps.liaison not in ("None", "", "Device driver", "USB"):
            return "Indiquer le port où la radio est branchée."
        return ""

    def _ajouter(self):
        self.radios.append(Radio(nom=f"Ma radio {len(self.radios) + 1}"))
        self.liste.addItem(self.radios[-1].nom)
        self.liste.setCurrentRow(len(self.radios) - 1)
        self.recherche.setFocus()

    def _retirer(self):
        if len(self.radios) < 2:
            self.resultat.setText("C'est la seule radio enregistrée : changer plutôt son modèle.")
            return
        rang = self._rang
        self._rang = -1
        del self.radios[rang]
        self.liste.takeItem(rang)
        self._rang = -1
        self._montrer(self.liste.currentRow())

    def _tester(self):
        self._noter()
        erreur = self._erreur()
        if erreur:
            self.resultat.setText(erreur)
            return
        self.tester.setEnabled(False)
        self.resultat.setText("Essai en cours…")
        self.liberer.emit()
        self._essai = Essai(Radio(**vars(self.choisie)), self)
        self._essai.fini.connect(self._essai_fini)
        self._essai.start()

    def _essai_fini(self, ok, texte):
        self.tester.setEnabled(True)
        self._dire(texte, ok)
        if self._essai.infos and self.nom.text().startswith("Ma radio"):
            self.nom.setText(f"{self._essai.infos['nom']} (réseau)")

    def _valider(self):
        self._noter()
        erreur = self._erreur()
        if erreur:
            self.resultat.setText(erreur)
            return
        self.accept()

    def done(self, code):
        if self._essai:
            self._essai.wait(16000)
        if self._recherche_serveurs:
            self._recherche_serveurs.wait(4000)
        super().done(code)
