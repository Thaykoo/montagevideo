# ReelCopy — refais n'importe quelle vidéo avec tes clips

## Installation
Linux avec Python 3.10 ou plus. Rien d'autre à installer : `lancer.sh` crée l'environnement Python
(`.venv`) et installe les dépendances au premier lancement. FFmpeg est fourni par `imageio-ffmpeg`.
Le modèle de détourage d'objets (≈ 170 Mo) se télécharge tout seul la première fois qu'il sert.

## Lancer
- Double-clique sur **ReelCopy** sur le Bureau. La première fois : clic droit sur l'icône → **Autoriser le lancement**.
- Ou dans un terminal : `./lancer.sh`
- La page s'ouvre toute seule dans ton navigateur : http://127.0.0.1:5077
- Laisse la fenêtre noire (le terminal) ouverte pendant que tu travailles, et ferme-la pour arrêter.

## Utilisation
1. **Accueil** : dépose la vidéo que tu veux refaire. L'analyse prend quelques secondes.
2. **Mes vidéos** : glisse tes clips d'un coup. Ils remplissent les cases vides dans l'ordre.
   Tu peux aussi glisser un clip directement sur un plan, ou le choisir dans le menu.
3. Pour chaque plan, règle le **début dans ta vidéo** (la barre) et clique sur « Voir ce passage » pour vérifier.
4. **🎬 Créer ma vidéo** : le rendu applique les durées, les transitions, les flashs, le zoom et le look de l'original.
   Le son d'origine est remis par-dessus. Clique ensuite sur **⬇ Télécharger**.

### Découpe sur la musique
- **🎵 Découper selon la musique** : refait les coupes sur les coups de la musique (passages forts),
  un plan par passage calme. Le menu à côté règle la densité : à chaque coup, 1 coup sur 2,
  2 vidéos ou 1 vidéo par passage fort.

### Vidéo dans un masque (lunettes, écran…)
- La forme du verre est suivie image par image d'après ses couleurs : la vidéo ne remplit que la
  partie visible, même quand la tête se relève ou tourne.
- **La vidéo démarre** : dès le début du plan, dès que le verre apparaît, ou après X secondes.
- **La personne sort du masque à la fin** : la personne de la vidéo incrustée (avec sa planche ou
  ses skis) est détourée et dépasse du verre pendant la fin du plan.
- Un plan « suite » sans vidéo, réglé sur la vidéo du masque, la reprend en plein écran là où elle
  s'est arrêtée.

### À savoir
- **Suite du plan** (en bleu) : après un flash, la même vidéo continue toute seule. Tu n'as rien à mettre.
- **◎ Zone** (sur un clip) : dessine une zone (les verres d'un masque, un écran…). Elle est suivie
  automatiquement, et tu choisis ensuite, plan par plan, la vidéo à mettre dedans.
  Filme ton plan **brut, sans zoom** : c'est le logiciel qui ajoute le zoom.
- **Réglages du plan** : filtre (look copié, N&B, négatif…), vitesse (ralenti / accéléré), recadrage,
  texte à l'écran, transition. La vidéo d'un masque garde sa vitesse normale même si le plan est accéléré.
- **✂ Ajouter une coupe ici** / **Fusionner avec le plan suivant** : pour corriger la détection.
- **Vidéo modèle** : l'original avec le numéro, la durée et les effets de chaque plan. Pratique pour savoir quoi filmer.
- **Réutiliser** (sur l'accueil) : garde le modèle et repart à zéro pour une nouvelle vidéo.

Les projets sont rangés dans le dossier `projets/`.
