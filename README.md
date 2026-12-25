# Rigoscope

Pilote n'importe quelle radio connue de [Hamlib](https://hamlib.github.io/) : plus de 300 modèles
(Icom, Yaesu, Kenwood, Elecraft, FlexRadio, Xiegu, récepteurs…), à choisir dans une liste.

![Fenêtre principale, avec une radio simulée](docs/capture.png)

## Installer

```bash
git clone https://github.com/F4HXN/rigoscope.git && cd rigoscope
sudo apt install libhamlib-utils python3-pyqt5 python3-pyqtgraph python3-numpy python3-scipy python3-serial pulseaudio-utils
./install.sh
```

`wsjtx` est à installer en plus pour décoder le FT8 et le FT4.

## Choisir sa radio

**Mes radios…** : taper le modèle dans la recherche, indiquer le port et la vitesse (la même que dans le
menu de la radio), puis **Essayer la liaison** : l'appli demande la fréquence, sans rien changer sur le poste.
On peut enregistrer plusieurs radios et passer de l'une à l'autre par la liste en haut à gauche.

### Radio branchée sur un autre PC

Installer [Rigoscope Serveur](https://github.com/F4HXN/rigoscope-serveur) sur le PC de la radio, puis ici, dans **La radio est**, choisir
« Sur un autre PC : Rigoscope Serveur » et cliquer sur **Chercher**. Commande, spectre et son passent par ce seul
serveur. Le premier PC connecté est le pilote, le seul qui peut émettre ; les autres règlent et écoutent.
La recherche ne traverse pas un VPN : taper alors l'adresse du PC.

### Les autres champs

| Champ | À quoi il sert |
|---|---|
| Port | Câble de la radio, ou `adresse:port` pour une radio en réseau |
| Adresse CI-V | Icom seulement, si elle a été changée dans la radio |
| Passage en émission | Par la commande CAT, par la ligne RTS ou DTR du câble, ou aucune (écoute seule) |
| Réglages Hamlib | Rarement utile ; la liste s'obtient avec `rigctl -m <numéro> -L` |
| Hamlib sur un autre PC | Radio tenue par un simple `rigctld` ailleurs, sans Rigoscope Serveur |
| Son de la radio | Carte son de la radio ; sans elle, pas de décodeurs ni de spectre du son |

Sans radio sous la main : choisir **Essai sans radio → Dummy**.

## Ce que fait l'appli

Les boutons dépendent de la radio : seuls ceux que Hamlib gère pour ce modèle sont montrés. Un IC-7300 les a
presque tous ; un FT-857 a la fréquence, le mode, le S-mètre et l'émission, mais pas les niveaux.

- Fréquence (molette, bouton, clic, saisie), bandes, modes, filtres, VFO A/B, split, RIT, XIT.
- S-mètre, puissance, ROS, ALC, tension et courant.
- Volume, gain RF, squelch, puissance, NB, NR, notch, préampli, atténuateur, AGC, compresseur, VOX…
- Spectre et cascade du son pour toutes les radios ; **spectre de la radio** pour les IC-7300, 705, 7610,
  7850, 9700 et R8600.
- Décodeurs CW, RTTY, PSK31, PSK63, FT8, FT4 ; enregistrement du son.
- Émission au micro de la radio, au micro du PC ou depuis un fichier ; télégraphie au clavier si Hamlib la gère.
- Relais FM : décalage et tonalité CTCSS.
- Mémoires sur le PC, communes à toutes les radios ; carnet au format ADIF.
- WSJT-X ou fldigi en même temps : y choisir **Hamlib NET rigctl**, avec l'adresse montrée en passant la souris
  sur « … connectée ».

## Sécurité à l'émission

- Coupure au bout de 180 secondes.
- Retour en réception à la fermeture et au changement de radio.
- Si l'appli est tuée en pleine émission, `gardien.py` coupe l'émission tout de suite ; avec Rigoscope Serveur,
  c'est le serveur qui la coupe, même si le réseau tombe (en une dizaine de secondes).

Une panne de câble en pleine émission ne peut pas être rattrapée par le PC : régler aussi la limite de temps
(TOT) de la radio.

## Limites

- Essayé sur un IC-7300 : réception, marche et arrêt. L'émission n'a été essayée qu'avec une radio simulée. Les autres modèles comptent sur Hamlib : commencer sans émettre.
- Pas d'émission FT8, RTTY ou PSK depuis l'appli : utiliser WSJT-X ou fldigi à côté.
- Linux seulement.
- Le spectre des radios d'autres marques n'est pas transmis par Hamlib.
- Le mode « async » de Hamlib 4.6.5 se bloque à l'ouverture d'un Icom : l'appli lit donc le spectre elle-même
  (`spectre_icom.py`).

## Fichiers

| Fichier | Rôle |
|---|---|
| `rigoscope.py` | Fenêtre principale |
| `choix_radio.py` | Fenêtre « Mes radios » |
| `hamlib_infos.py` | Liste des modèles et capacités, lues dans `rigctl` |
| `moteur.py` | Dialogue avec `rigctld` |
| `serveur_distant.py` | Radio tenue par Rigoscope Serveur : recherche, spectre, son |
| `spectre_icom.py` | Spectre des Icom |
| `gardien.py` | Coupe l'émission si l'appli est tuée |
| `audio.py`, `decodeurs.py` | Son et décodeurs |
| `profils.py` | Réglages, dans `~/.config/rigoscope/` |
| `tests/` | `python3 -m pytest tests` ; `icom_simule.py` est un faux IC-7300 |

Journal de Hamlib en cas de souci : `~/.config/rigoscope/hamlib.log`.

Licence MIT. Les horaires des stations de radiodiffusion viennent d'[EiBi](http://www.eibispace.de).
