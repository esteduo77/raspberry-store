# Raspberry Store

Raspberry Store est une petite application de bureau pour Raspberry Pi OS. Elle permet d'installer des applications web distribuées sous forme de fichiers ZIP et de personnaliser les icônes de leurs raccourcis.

## Fonctions

- Installation d'une application depuis un fichier ZIP.
- Vérification de la présence de \`index.html\` à la racine du ZIP.
- Création d'un raccourci sur le bureau.
- Ouverture de l'application dans une fenêtre Chromium dédiée.
- Gestion des icônes PNG, SVG et XPM.

## Prérequis

- Raspberry Pi OS avec environnement de bureau.
- Python 3 et Tkinter.
- Chromium ou Chromium Browser.

Sur Raspberry Pi OS, Tkinter peut être installé avec :

\`\`\`bash
sudo apt update
sudo apt install python3-tk chromium
\`\`\`

## Installation

Télécharge le dépôt, décompresse-le, puis ouvre un terminal dans le dossier du projet et exécute :

\`\`\`bash
chmod +x install.sh
./install.sh
\`\`\`

Tu peux aussi lancer directement le programme avec :

\`\`\`bash
python3 main.py
\`\`\`

## Préparer un ZIP compatible

Le fichier ZIP doit contenir \`index.html\` directement à sa racine, ainsi que les fichiers CSS, JavaScript et images utilisés par l'application.

Exemple :

\`\`\`text
mon-application.zip
├── index.html
├── style.css
├── script.js
└── images/
\`\`\`

## Données locales

Les applications installées par le programme sont conservées dans \`~/Motamii-Installer/applications\` pour rester compatibles avec les installations précédentes. Les icônes personnalisées sont stockées dans \`~/Motamii-Installer/icones\`.

## Licence

MIT — voir le fichier LICENSE.
