# Raspberry Store

Raspberry Store est une application de bureau pour Raspberry Pi OS. Elle reconnaît plusieurs formats de logiciels et conserve les installations web existantes.

## Formats reconnus

| Format | Comportement |
|---|---|
| \`.zip\` | Installe une application web si \`index.html\` est à la racine |
| \`.deb\` | Propose l'installation avec APT et une demande d'autorisation |
| \`.AppImage\` | Copie le fichier, le rend exécutable et crée un raccourci |
| \`.flatpak\`, \`.flatpakref\` | Installe avec Flatpak si celui-ci est présent |
| \`.py\` | Copie le script et crée un raccourci Python |
| \`.sh\` | Copie le script et crée un raccourci dans un terminal ; il n'est pas exécuté automatiquement |
| \`.tar.gz\`, \`.tgz\`, \`.tar.xz\`, \`.txz\` | Extrait l'archive sans exécuter son contenu |
| \`.exe\`, \`.msi\` | Conserve le fichier, sans l'exécuter (formats Windows) |
| \`.rpm\` | Conserve le fichier, sans l'installer (format de paquet non natif de Raspberry Pi OS) |
| \`.dmg\` | Conserve le fichier, sans l'installer (format macOS) |

**Important :** reconnaître un fichier ne signifie pas que son application est compatible. Vérifie toujours l'architecture du processeur (ARM/ARM64 sur la plupart des Raspberry Pi) et la version du système. Un AppImage ou un paquet Linux conçu pour un PC x86 peut ne pas fonctionner sur Raspberry Pi.

Les fichiers \`.exe\` et \`.msi\` sont conçus pour Windows. Ils ne fonctionnent pas directement sur Raspberry Pi OS ; Raspberry Store ne tente pas de les exécuter.

## Prérequis

- Raspberry Pi OS avec environnement de bureau.
- Python 3 et Tkinter.
- Chromium pour les applications web.
- APT / pkexec pour les paquets DEB.
- Flatpak uniquement pour les paquets Flatpak.

Sur Raspberry Pi OS, les dépendances principales peuvent être installées avec :

\`\`\`bash
sudo apt update
sudo apt install python3-tk chromium
\`\`\`

## Installation rapide

Sur Raspberry Pi OS, ouvre un terminal et colle cette commande :

```bash
curl -fsSL https://raw.githubusercontent.com/esteduo77/raspberry-store/main/install.sh | bash
```

Le script télécharge la dernière version de `main.py` depuis ce dépôt et crée un raccourci Raspberry Store sur le bureau. Il ne lance pas automatiquement les applications importées.

Pour examiner le script avant de l'exécuter, ouvre :
https://github.com/esteduo77/raspberry-store/blob/main/install.sh

## Sécurité

N'installe que des logiciels provenant de sources fiables. Les paquets DEB et Flatpak peuvent installer des programmes sur ton système. Les scripts shell ne sont pas exécutés automatiquement. Les archives sont vérifiées avant extraction et leur contenu n'est pas lancé automatiquement.

## Données locales

Les applications sont conservées dans \`~/Motamii-Installer/applications\` et les icônes dans \`~/Motamii-Installer/icones\`. Les fichiers Windows/macOS ou les paquets non installables sont conservés dans \`~/Motamii-Installer/fichiers-non-compatibles\`.

## Licence

MIT — voir le fichier LICENSE.
