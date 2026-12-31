# Mini IA locale pour Raspberry Pi 4

Assistant local basé sur llama.cpp et un petit modèle Qwen quantifié. Après le téléchargement du modèle et la compilation, les échanges peuvent fonctionner sans connexion Internet.

## Prérequis
- Raspberry Pi OS 64 bits.
- Raspberry Pi 4 avec 4 Go de RAM recommandé.
- Plusieurs Go d'espace libre et une ventilation correcte.
- Compilation longue sur Pi 4 ; le modèle peut répondre lentement.

## Installation
Depuis Raspberry Store, choisir « Mini IA locale » puis confirmer. Le Store télécharge les fichiers depuis ce dépôt et lance l'installation dans un terminal.

Installation manuelle :
```bash
chmod +x install.sh
./install.sh
```

## Utilisation
Par défaut, le serveur écoute uniquement sur le Raspberry Pi : http://127.0.0.1:8080
Terminal : python3 ~/mini-ia/chat.py
État : systemctl status mini-ia
Journal : journalctl -u mini-ia -f
Arrêt : sudo systemctl stop mini-ia

## Sécurité
L'interface n'est pas exposée sur le réseau local par défaut. Ne modifiez HOST en 0.0.0.0 que si vous comprenez les risques : cette version ne comporte pas de système de connexion par mot de passe. N'ouvrez pas ce port sur Internet.

## Désinstallation
```bash
sudo systemctl disable --now mini-ia
sudo rm -f /etc/systemd/system/mini-ia.service
rm -rf "$HOME/mini-ia"
```
