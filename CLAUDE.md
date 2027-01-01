# ReelCopy

Logiciel local pour refaire le montage d'un Reel Instagram/TikTok (« vidéo modèle ») avec ses propres
vidéos : il découpe le modèle en plans (calés sur la musique) et l'utilisateur place ses clips.
Le rendu n'ajoute RIEN tout seul (ni filtre/look, ni zoom, tremblement, flash, fondu, transition) :
seulement ce que l'utilisateur choisit (`renderer.chosen_only`). Plus de vidéo dans le masque dans l'interface.
Il tourne sur un PC Linux (serveur Flask + FFmpeg + OpenCV) ; l'interface web s'ouvre sur le PC ou sur
le téléphone (même Wi-Fi, QR code du bouton « 📱 Téléphone »).

L'utilisateur n'est pas développeur et parle français : interface, messages et docs en français simple.

## Structure
- `app.py` : serveur web et API (port 5077), code d'accès pour le téléphone, mise à jour depuis GitHub.
- `reelcopy/analyzer.py` : coupes, effets (flash, zoom, négatif…) et look de la vidéo modèle.
- `reelcopy/project.py` : projets (`projets/<id>/project.json`), clips, plans, tâches en arrière-plan.
- `reelcopy/renderer.py` : rendu final avec FFmpeg (formats 9:16, 4:5, 1:1, 16:9).
- `reelcopy/overlay.py` : vidéo incrustée dans une zone (masque) — retirée de l'interface, code gardé.
- `reelcopy/segment.py` : détourage (MediaPipe pour la personne, IS-Net pour planche/skis, téléchargé au besoin).
- `reelcopy/music.py` : coupes sur les coups de la musique. `reelcopy/color.py` : transfert de look.
- `static/` : interface (HTML/CSS/JS sans framework), utilisable au doigt sur téléphone.

## Règles
- Chaque défaut signalé sur une vidéo se corrige dans le code, pour toutes les vidéos futures.
- Ne jamais committer de vidéos, photos, projets (`projets/`, `videorush/`), `.code_acces` ni de gros modèles.
- Commits petits et logiques, messages en français, sans ligne de signature ni mention d'assistant.
- Garder l'interface utilisable sur téléphone (écran étroit, pas de survol ni de glisser-déposer obligatoire).
- Les modifications doivent arriver sur la branche `main` : le PC les récupère avec le bouton
  « 🔄 Mettre à jour » (ou au lancement). Si tu travailles sur une autre branche, ouvre une pull request.

## Vérifier
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m py_compile app.py reelcopy/*.py
node --check static/app.js
PORT=5099 .venv/bin/python app.py --no-browser   # puis http://127.0.0.1:5099
```
