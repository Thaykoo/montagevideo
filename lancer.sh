#!/usr/bin/env bash
# Lance ReelCopy sans terminal : le serveur tourne en arrière-plan et la page s'ouvre dans le navigateur.
cd "$(dirname "$(readlink -f "$0")")"
LOG="$PWD/reelcopy.log"
URL="http://127.0.0.1:5077"
notify() { command -v notify-send >/dev/null && notify-send -i "$PWD/static/icon.png" "ReelCopy" "$1"; }

# déjà lancé ? on ouvre juste la page
if curl -s -m 1 "$URL/api/projects" >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1; exit 0; fi

# nouvelle version sur GitHub ? (modifications faites depuis le téléphone)
if [ -d .git ] && timeout 15 git pull -q --ff-only origin main >>"$LOG" 2>&1; then
  if [ -x .venv/bin/python ] && ! cmp -s requirements.txt .venv/.requirements; then
    .venv/bin/pip install -q -r requirements.txt >>"$LOG" 2>&1 && cp requirements.txt .venv/.requirements
  fi
fi

if [ ! -x .venv/bin/python ]; then
  notify "Première installation (1 à 2 minutes)…"
  { python3 -m venv .venv && .venv/bin/pip install -q --upgrade pip && .venv/bin/pip install -q -r requirements.txt && cp requirements.txt .venv/.requirements; } >>"$LOG" 2>&1 \
    || { notify "Échec de l'installation : voir reelcopy.log"; exit 1; }
fi

notify "Démarrage… la page va s'ouvrir dans ton navigateur."
nohup .venv/bin/python app.py --no-browser >"$LOG" 2>&1 &
for i in $(seq 1 40); do
  if curl -s -m 1 "$URL/api/projects" >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1; exit 0; fi
  sleep 0.5
done
notify "ReelCopy n'a pas pu démarrer : voir reelcopy.log dans le dossier videoinsta"
exit 1
