#!/bin/sh
# Ajoute Rigoscope au menu des applications de l'utilisateur.
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
manque=""
command -v rigctld >/dev/null || manque="$manque libhamlib-utils"
command -v parec >/dev/null || manque="$manque pulseaudio-utils"
for m in "PyQt5 python3-pyqt5" "pyqtgraph python3-pyqtgraph" "numpy python3-numpy" "scipy python3-scipy" "serial python3-serial"; do
    python3 -c "import ${m% *}" 2>/dev/null || manque="$manque ${m#* }"
done
[ -z "$manque" ] || { echo "Installer d'abord : sudo apt install$manque"; exit 1; }
install -Dm644 "$DIR/icon.svg" "$DATA/icons/hicolor/scalable/apps/rigoscope.svg"
mkdir -p "$DATA/applications"
sed "s|@DIR@|$DIR|" "$DIR/rigoscope.desktop" > "$DATA/applications/rigoscope.desktop"
update-desktop-database "$DATA/applications" 2>/dev/null || true
gtk-update-icon-cache -q -f -t "$DATA/icons/hicolor" 2>/dev/null || true
id -nG | grep -qw dialout || echo "Pour accéder au câble de la radio : sudo usermod -aG dialout $USER, puis rouvrir la session."
echo "Rigoscope ajouté au menu des applications."
