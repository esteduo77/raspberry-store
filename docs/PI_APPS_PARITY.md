# Feuille de route — parité fonctionnelle avec Pi-Apps

Objectif : intégrer dans Raspberry Store les fonctionnalités utiles de Pi-Apps sans reprendre son code, sans supprimer les fonctions déjà présentes et en privilégiant la compatibilité Raspberry Pi OS ARM64.

## Audit initial

### Déjà présent dans Raspberry Store

- Recherche et filtrage du catalogue.
- Catégories recommandées et fiches de détails.
- Installation de paquets APT et Flatpak, applications web, ZIP, AppImage, Python et scripts.
- Détection de l'architecture et contrôles de compatibilité du catalogue.
- Import/export d'un catalogue communautaire JSON local.
- File d'installation groupée avec arrêt après l'opération en cours.
- Historique local des opérations et historique d'installation.
- Désinstallation des applications gérées, sauvegardes et restauration.
- Vérification des mises à jour APT, Flatpak et GitHub, avec rollback pour certains types.
- Gestion des icônes, recommandations matérielles et support Wine/Box64 conditionnel.
- Vérification SHA-256 pour les téléchargements qui déclarent un condensat.

## Fonctionnalités Pi-Apps à compléter ou améliorer

| Fonctionnalité | État Raspberry Store | Travail prévu |
|---|---|---|
| Vérifier automatiquement les mises à jour de Raspberry Store au démarrage | Partiel | Fiabiliser le contrôle, afficher une notification et proposer une mise à jour explicite |
| File d'opérations | Présent | Ajouter une vraie file persistante, résultats individuels et reprise après fermeture |
| Journaux détaillés d'installation | Partiel (APT, Flatpak, ZIP, AppImage, préparation Python, DEB local et ajout de scripts) | Étendre la capture aux derniers chemins et améliorer l'inspection des scripts |
| Afficher les scripts d'installation/désinstallation | Partiel | Inspection en lecture seule du script shell local ; étendre ensuite aux désinstallateurs et aux autres formats |
| Modifier une entrée du catalogue | Absent | Éditeur de métadonnées local avec validation et retour arrière |
| Assistant de création d'application | Partiel | Assistant guidé pour créer une entrée catalogue et un paquet d'installation déclaratif |
| Importer une application tierce | Partiel | Import de manifeste/paquet avec aperçu, contrôles et validation avant ajout |
| Changer la catégorie d'une application | Partiel | Catégories éditables localement, sans modifier le catalogue distant |
| Paramètres dédiés | Partiel | Page de préférences : notifications, sources, dossiers, comportement et confidentialité |
| Contrôle des applications avant publication | Partiel | Vérifier architecture, liens, empreintes, manifeste, dépendances et champs obligatoires |
| Catalogue communautaire partagé | Partiel | Préparer un format versionné et une source distante signée/contrôlée, sans faire confiance aux contributions par défaut |
| Support multi-distributions et multi-architectures | Partiel | Détecter précisément OS, version, architecture et marquer chaque application compatible/inconnue/incompatible |
| Détection des bibliothèques ELF manquantes | Présent (analyse statique) | Étendre aux bibliothèques embarquées et aux chemins de chargement personnalisés sans exécuter les binaires |

## Ordre de réalisation

### Phase 1 — Outils de gestion et de diagnostic
1. Journaux complets par application et par opération.
2. Fiche d'application enrichie : source, architecture, dépendances, fichiers installés, commandes et statut.
3. Paramètres centralisés et notifications de mise à jour.
4. File d'opérations persistante avec annulation sûre.

### Phase 2 — Outils de création et de contribution
1. Assistant de création d'application.
2. Import guidé de manifeste/paquet tiers.
3. Éditeur de métadonnées et de catégories.
4. Validateur de catalogue avant export ou publication.

### Phase 3 — Catalogue et compatibilité
1. Catalogue communautaire signé : import Ed25519, clé publique de confiance choisie séparément, versionnement anti-retour arrière et fusion contrôlée des fiches.
2. Badges de compatibilité Raspberry Pi / ARM / OS / version.
3. Détection statique des bibliothèques ELF manquantes sans exécuter les binaires inconnus.
4. Sources supplémentaires sûres et mises à jour contrôlées.

## Règles de sécurité et de non-régression

- Ne jamais exécuter automatiquement un script importé ou un binaire inconnu.
- Afficher les commandes et les changements système prévus avant confirmation.
- Ne pas ajouter de dépôt APT tiers automatiquement.
- Ne jamais poursuivre une opération APT si la simulation prévoit des suppressions non acceptées.
- Vérifier les téléchargements par HTTPS et empreinte quand une empreinte fiable est fournie.
- Isoler les environnements Python.
- Garder les applications existantes, les sauvegardes, les raccourcis et les mécanismes de désinstallation fonctionnels.
- Ajouter des tests automatisés pour chaque nouvelle fonction et exécuter la CI avant de déclarer une étape terminée.

## Référence

Audit basé sur les fonctions décrites dans le README et l'interface du projet Pi-Apps (Botspot/pi-apps), comparées au code actuel de Raspberry Store. Il s'agit d'une feuille de route fonctionnelle, pas d'une promesse de compatibilité universelle.


## Catalogue communautaire signé

Le format de paquet signé utilisé par Raspberry Store est un objet JSON avec :
- `bundle_schema_version` : version du format de paquet (1).
- `catalog_version` : entier strictement croissant.
- `generated_at` : date de génération Unix.
- `catalog` : catalogue JSON Raspberry Store v1.
- `signature` : signature Ed25519 encodée en Base64.

La signature couvre le JSON canonique UTF-8 des quatre champs précédents, triés par clé et sans espaces superflus. La vérification utilise OpenSSL (`pkeyutl`) et une clé publique PEM sélectionnée séparément. Il ne faut jamais faire confiance à une clé publique fournie dans le même paquet que le catalogue : elle doit être obtenue par un canal indépendant.

Raspberry Store refuse une signature incorrecte, un catalogue invalide ou une version qui n'est pas supérieure à la dernière version signée importée. Les fiches sont ajoutées au catalogue local sans exécuter de contenu distant. Cette fonction apporte l'import signé ; l'hébergement et la distribution automatique d'un catalogue distant officiel nécessitent encore une URL et une clé publique officielles maintenues par le projet.


### Synchronisation distante configurée par l'utilisateur

Le bouton « Synchroniser catalogue distant » télécharge un paquet JSON depuis une adresse HTTPS fournie par l'utilisateur. Le téléchargement est limité à 1 Mo, refuse les URL non HTTPS et les redirections qui quittent HTTPS. L'utilisateur choisit séparément une clé publique PEM de confiance ; la clé ne doit pas être récupérée depuis le même serveur que le catalogue.

Après vérification Ed25519, Raspberry Store affiche la version et le nombre de fiches avant de demander confirmation. Les nouvelles fiches sont fusionnées au catalogue local, sans écraser les fiches existantes. La version signée acceptée est conservée lors des imports locaux pour éviter de réinitialiser le contrôle anti-retour arrière.

Il n'existe pas encore d'URL officielle ni de clé de signature officielle intégrée au projet : la synchronisation est donc configurée manuellement et ne se lance pas automatiquement à l'ouverture.


### Diagnostic OS et architecture

L'onglet « Diagnostic Pi 4 » affiche maintenant le système détecté depuis `/etc/os-release`, sa version et l'architecture Debian retournée par `dpkg --print-architecture` (avec repli sur l'architecture Python si dpkg n'est pas disponible). Le fichier os-release est lu comme des données ; il n'est jamais exécuté.

Les fiches communautaires peuvent déclarer :
- `supported_architectures` : par exemple `["arm64", "armhf"]` ;
- `supported_os` : identifiants de distributions acceptés, par exemple `["raspbian", "debian"]` ;
- `min_os_version` : version numérique minimale, par exemple `"12"`.

Le diagnostic signale les contraintes incompatibles. Lorsque les contraintes déclarées sont satisfaites, il précise que le lancement réel reste à tester. Une fiche sans contraintes reste « non vérifiée » : Raspberry Store ne prétend pas certifier une compatibilité universelle.


### Analyse statique des dépendances ELF

Dans l'onglet de diagnostic, le bouton « Analyser un binaire ELF » permet de choisir un fichier et d'examiner son en-tête et ses entrées `DT_NEEDED`. Raspberry Store utilise `readelf` puis compare les bibliothèques demandées au cache de `ldconfig -p`. Le binaire n'est jamais exécuté et `ldd` n'est pas utilisé.

Le résultat distingue les bibliothèques trouvées, celles absentes du cache et les analyses impossibles. Une absence du cache est un indice, pas une preuve absolue : une bibliothèque peut être fournie dans le dossier de l'application ou chargée dynamiquement à l'exécution. L'analyse ne remplace donc pas un test de lancement en environnement contrôlé.


### Journaux détaillés des opérations

Le journal local peut maintenant conserver les sorties standard et d'erreur d'une opération dans un fichier séparé limité à 128 Kio. Les métadonnées (application, action, statut, code de sortie et durée) restent dans l'historique JSONL. L'interface du journal permet de sélectionner une opération et d'ouvrir ses détails.

Les installations APT et Flatpak depuis les fiches recommandées enregistrent leurs sorties. Les désinstallations Flatpak (individuelles et groupées) capturent également stdout/stderr, code de sortie et durée. Les désinstallations d'applications gérées localement consignent le résultat et la durée, sans sortie de commande puisqu'elles manipulent directement les fichiers. Les installations ZIP et AppImage consignent le résultat et la durée ; la préparation des environnements Python conserve aussi les sorties de création du venv et d'installation des dépendances. Les désinstallations APT capturent également les sorties, le code de sortie et la durée. Les installations de paquets DEB locaux capturent maintenant stdout/stderr, code de sortie et durée. L'ajout d'un script shell consigne sa copie et la création du raccourci ; le script n'est jamais exécuté pendant l'installation. Les anciennes opérations ne disposent pas rétroactivement de leurs sorties.


### Inspection en lecture seule des scripts shell

Dans « Mes applications installées », le bouton « Inspecter le script » affiche le contenu d'un script shell ajouté localement par Raspberry Store. L'inspection vérifie le type déclaré dans les métadonnées, le nom de fichier, l'emplacement réel dans le dossier géré et limite la taille à 256 Kio. Le contenu est affiché en lecture seule ; l'ouverture de l'inspecteur ne lance aucune commande et ne modifie pas le script. Les scripts d'installation de paquets et les désinstallateurs déclaratifs ne sont pas encore tous exposés dans cet inspecteur.


### Aperçu avant désinstallation

Avant de supprimer une application gérée, Raspberry Store affiche un aperçu de son dossier : nombre d'éléments, taille totale des fichiers ordinaires, liste limitée des chemins et raccourcis du bureau concernés. La suppression ne commence qu'après confirmation explicite. Les dépendances applicatives déclarées continuent de bloquer la suppression lorsqu'elles sont encore utilisées. Cet aperçu concerne les fichiers gérés par Raspberry Store ; il ne prétend pas inventorier les données externes ni les effets secondaires d'un programme de désinstallation tiers.


Compléments de finition : l'aperçu est affiché dans une fenêtre défilante, avec les chemins recensés (jusqu'à 500 éléments affichés), le nombre d'éléments omis, la taille des fichiers ordinaires, les éléments inaccessibles et les raccourcis réellement présents. Les liens symboliques sont signalés sans suivre leur cible ni inclure la taille de celle-ci. Le périmètre précise que les paquets système APT/Flatpak ne sont pas désinstallés par cette action. Le chemin du dossier est revalidé après confirmation. Des tests unitaires couvrent l'inventaire, la limite d'affichage et les liens symboliques.


## Atelier d’applications intégré

- L’atelier est accessible depuis la navigation de Raspberry Store et s’ouvre dans une fenêtre rattachée à l’application.
- Il analyse des fichiers ou dossiers sans exécuter les sources importées, puis prépare un ZIP à installer avec le flux habituel du Store.
- Détection actuelle : applications Python, pages web, exécutables ELF pris en charge, exécutables Windows, scripts interprétés et projets C/C++ (compilation au premier lancement).
- Les archives ZIP/TAR sont extraites avec contrôles de chemins, de liens et de taille ; les sources sont conservées sous `fichiers/` afin de ne pas écraser le lanceur généré.
- Les dépendances Python détectées sont consignées dans `requirements.txt` à la racine du paquet pour le préparateur d’environnement Python du Store.
- La compatibilité réelle reste à vérifier sur le Raspberry Pi ; Wine, Box64, QEMU et les bibliothèques natives peuvent nécessiter une configuration complémentaire.
