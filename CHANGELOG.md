# Journal des modifications — Raspberry Store

## Améliorations inspirées de Pi-Apps

- Ajout d'une fiche **Détails** sur chaque application : description, catégorie, source, type d'installation, commandes de retrait et état local connu.
- Ajout d'une **file d'installation groupée** avec sélection multiple, progression et arrêt après l'opération en cours. Chaque application conserve ses confirmations de sécurité habituelles.
- Ajout de la **désinstallation groupée** pour les paquets APT, les applications Flatpak installées par utilisateur et les raccourcis des applications Web.
- Ajout d'un **journal local** des opérations groupées, avec horodatage et résultat de traitement.
- Ajout de l'état **Installée / Non installée** dans le diagnostic lorsque le type d'application permet de le vérifier.
- Ajout d'une notification discrète lorsqu'une mise à jour APT est disponible pour un paquet suivi par Raspberry Store.
- Conservation du diagnostic d'architecture, du suivi des versions APT, de l'historique, de la restauration et de la vérification des icônes déjà présents.
- Ajout d'une validation automatique de syntaxe Python via GitHub Actions.

## Choix de sécurité

Raspberry Store ne lance pas automatiquement des scripts shell arbitraires téléchargés depuis des dépôts tiers. Les opérations utilisent les installateurs intégrés et les gestionnaires de paquets connus, avec confirmation avant les actions sensibles. Les données de profil des applications Web ne sont pas supprimées lors du retrait des raccourcis.

## Limites de validation

La disponibilité d'un paquet pour l'architecture détectée ne prouve pas que l'application fonctionne correctement sur chaque modèle de Raspberry Pi. Un test réel de lancement et de fonctionnement reste nécessaire. Les notifications APT s'appuient sur les index de paquets déjà présents sur l'appareil et ne lancent pas de mise à jour système en arrière-plan.
