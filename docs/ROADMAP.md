# Synapsia — Feuille de route

## Walking Skeleton .NET conditionnel

Selon [ADR 0011](adr/0011-orientation-control-plane-dotnet.md), préparer après revue documentaire une première tranche intégrée réutilisable : API ASP.NET Core, admission PostgreSQL via EF Core/Npgsql et SQL critique, outbox, relais RabbitMQ, worker Python de test, récupération et contrats partagés. Elle ne constitue ni le produit complet ni une qualification globale. Le relais et la récupération sont envisagés dans le processus API via BackgroundService ; leurs scopes sont indépendants et aucun DbContext n'est partagé concurremment.

La première étape précise le [contrat logique et le protocole de test d'admission](WALKING_SKELETON_ADMISSION.md).

### Critères et preuves à obtenir sur le socle réel

- Deux admissions concurrentes : une seule exécution, consommation atomique de l'approbation, réservation globale et événement outbox dans la même transaction ; rollback sans effet partiel.
- Même clé et mêmes paramètres : même exécution ; paramètres incompatibles refusés. Après perte de réponse du commit interne, relire l'état durable avec la même identité avant répétition.
- Après commit interne puis panne : reprise de l'événement durable ; retour mandatory non routé détecté ; confirmation perdue et republication conservent l'identifiant stable sans présumer la livraison. Contrôler aussi la topologie attendue.
- Prise en charge durable avant acquittement ; après interruption et redélivrance, déduplication sans nouvel effet métier et récupération du travail durable même après acquittement.
- Vérifier les générations d'autorité, le refus du worker obsolète et le protocole de fencing et de verrou cible existant ; aucune suspicion seule ne transfère l'autorité. Ne pas prétendre que le squelette couvre le moteur complet.
- Vérifier scopes, absence de partage concurrent des DbContext et SQL natif encapsulé lorsque nécessaire ; aucun appel externe dans une transaction interne longue.
- Exécuter les mêmes contrats valides et invalides en C#, Python et TypeScript : versions, champs inconnus ou absents, null, dates, entiers et décimaux exacts et Unicode ; vérifier la reproductibilité Compose et les versions et digests utilisés.

### Réutilisation des expériences

| Expériences | Réutilisation | Nouvelle preuve requise |
| --- | --- | --- |
| SPIKE-01 : sessions, fencing et commits incertains | Scénarios de perte de session, ancien worker et relecture | Intégration de l'API .NET avec le worker et le protocole réel |
| SPIKE-02 : admission, outbox, redélivrance, relais et récupération | Barrières, fixtures et oracles des scénarios Python | Transactions et client RabbitMQ de la nouvelle implémentation |
| SPIKE-03 : données, CSV et limites | Fixtures et cas numériques/Unicode pertinents | Conformité interlangages ; pas de qualification automatique du moteur |

Les sorties de campagnes communiquées depuis le portable sont des résultats rapportés, limités aux scripts et environnements indiqués ; les dossiers `.local/qualification/` et leurs journaux ne sont pas présents dans le dépôt. Leur revue indépendante exige leur accès. Conserver les preuves originales et documenter commit, versions, digests, limites et résultats sans inventer de succès. Les spikes et la campagne ER-01 restent nécessaires. Les propositions AR/DM/TS ouvertes ne deviennent pas acceptées par cette tranche.



**Version :** 0.2  
**Statut :** proposition de planification ; aucun jalon de développement ou de qualification n'est déclaré achevé.  
**Date :** 2026-12-02

## 1. Objet et méthode

Cette feuille de route organise le passage de la conception à un prototype démontrable, puis les évolutions envisageables. Elle ne modifie pas les règles métier ni les critères de livraison. Les priorités, l'ordre fin et les moyens seront ajustés à partir des résultats obtenus ; aucune date de livraison ni durée n'est engagée.

Références : [vision](VISION.md), [spécification fonctionnelle](FUNCTIONAL_SPECIFICATION.md), [périmètre du MVP](MVP_SCOPE.md), [exigences non fonctionnelles](NON_FUNCTIONAL_REQUIREMENTS.md), [modèle de domaine](DOMAIN_MODEL.md), [architecture](ARCHITECTURE.md), [stack technique](TECH_STACK.md) et [ADR](adr/0001-api-et-worker.md). Les exigences et critères de ces documents font foi ; les résumés ci-dessous ne les remplacent pas.

Le travail avance par incréments démontrables et tests associés. Les expérimentations à risque précèdent la dépendance à leurs garanties. La conception se poursuit au besoin pendant l'implémentation et donne lieu à des décisions documentées, sans rouvrir systématiquement les arbitrages déjà pris.

## 2. Situation au départ

La vision, le périmètre et les spécifications sont rédigés. L'architecture, la stack et les ADR décrivent les mécanismes proposés et les points à qualifier. Les limites fonctionnelles et principes non fonctionnels figurent dans leurs documents ; les cibles de performance NF-03/NF-05 restent provisoires jusqu'à mesure et revue. Les limites de transformation ENF-017 sont validées avec MP-03.

**La production initiale des documents de conception est couverte par la rédaction de cette feuille de route.** Cela ne signifie pas que tous les détails des ADR et questions ouvertes sont tranchés, ni qu'une garantie technique a été démontrée. Les principes des ADR locaux sont acceptés et leur qualification est `Non testé`. Le statut global du modèle de domaine et les mentions de propositions DM à arbitrer devront être harmonisés lors de leur revue, sans présumer d'une décision supplémentaire.

Le MVP conserve le parcours **CSV → table PostgreSQL préexistante**, local et sur données synthétiques : configurer, profiler, mapper, simuler, approuver, exécuter, réconcilier et consulter le rapport. Il n'est pas destiné à l'exploitation client ou aux données réelles.

Les gestionnaires pnpm et uv et la première matrice candidate sont retenus dans [la stack](TECH_STACK.md) ; leur compatibilité reste à qualifier. Les protocoles et critères des trois expérimentations figurent dans [SPIKES.md](SPIKES.md).

## 3. Jalons et dépendances

Les jalons sont ordonnés par risque et valeur ; plusieurs tâches indépendantes peuvent avancer ensemble. Un jalon intermédiaire démontre uniquement le périmètre indiqué : la livraison du MVP intervient au jalon 7.

| Jalon | Résultat attendu | Dépendances et preuve de passage |
| --- | --- | --- |
| **0 — Préparer le démarrage** | Décisions nécessaires au premier socle identifiées, outils et critères de qualification organisés. | Revue des détails AR/DM/TS utiles au travail engagé ; limites ENF-017 validées avant le catalogue ; registre des points ouverts à jour. |
| **1A — Socle expérimental** | Services et scripts minimaux pour les expérimentations. | Runtimes, deux PostgreSQL de qualification, broker et moyens de test reproductibles selon les besoins de chaque spike. |
| **1B — Socle applicatif** | Dépôt, interface, API, worker, contrats et CI initiaux. | Installation propre et premier échange interne contrôlé ; ce travail peut avancer en parallèle des spikes. |
| **2 — Spikes techniques** | Expérimentations ciblées de coordination, outbox et moteur ETL. | Protocoles, résultats et limites documentés pour SPIKE-01 à 03 ; aucune garantie générale déduite d'un seul test. |
| **3 — Première tranche verticale** | Parcours réduit de dix clients synthétiques à travers toutes les couches, puis enrichissement de la préparation. | Socle nécessaire et résultats des spikes critiques disponibles ; première écriture utilisant les mécanismes fondamentaux retenus ; rapport et limites visibles. |
| **4 — Migration nominale** | Parcours CSV → PostgreSQL enrichi, avec lots et réconciliation. | Admission persistante, outbox, traitements et rapport ; D01 conforme à un oracle indépendant. |
| **5 — Résilience et cas limites** | Reprise après incident, arrêt, révocation, rejets et résultats incertains. | D02–D09 et scénarios associés couverts selon leur applicabilité ; les preuves de concurrence et d'effets réels ne reposent pas seulement sur les états affichés. |
| **6 — Exploitation et qualification** | Installation, supervision, sauvegarde/restauration, sécurité locale et mesures documentées. | D10/D11, CA et ENF applicables, exercices de restauration, campagne complète ER-01 et revue NF-03/NF-05. |
| **7 — Livraison du prototype** | Démonstration complète reproductible et dossier de qualification. | Tous les CA-01 à CA-19 et les ENF P applicables satisfaits selon leurs règles, anomalies bloquantes résolues, seuils provisoires revus, limites connues documentées. |

Les ADR sont acceptés ou révisés au moment où la décision correspondante est prise ; leur qualification est suivie séparément et reliée à une version et à des preuves. Si une expérimentation invalide un mécanisme, le jalon concerné ne revendique pas la garantie : une alternative ou une modification de périmètre est proposée et documentée.

## 4. Détail des travaux du prototype

### Jalon 0 — Décisions et préparation

- Revoir les ADR, les propositions AR-01 à AR-08 et les points TS-01 à TS-11 nécessaires aux premiers travaux ; consigner les décisions sans confondre acceptation et qualification.
- Appliquer les limites de transformation ENF-017 / MP-03 validées **dès l'implémentation du catalogue** et en vérifier les critères.
- Définir les contrats initiaux, le principe de propriété des schémas, le statut des versions sémantiques et les fixtures de test. Sélectionner une première matrice de versions compatibles à qualifier, sans prétendre qu'elle l'est déjà.
- Résoudre la cohérence des statuts du modèle de domaine et des documents liés ; conserver les questions qui relèvent d'expérimentations ultérieures.

### Jalon 1A — Socle expérimental

- Fournir Docker Compose, les runtimes et scripts minimaux, deux instances PostgreSQL indépendantes et RabbitMQ selon les dépendances propres à chaque expérimentation. L'accès reste local et les données synthétiques.
- Permettre le démarrage des spikes dès que leurs dépendances sont disponibles, sans attendre l'interface, Prisma ou la totalité du socle applicatif.

### Jalon 1B — Socle applicatif

- Structurer le dépôt, configurer `pnpm` et `uv` s'ils sont retenus, verrouiller les dépendances et construire les images. Démarrer l'interface React, l'API NestJS et un worker Python minimal.
- Mettre en place volumes, comptes et secrets locaux proposés, migrations Prisma internes, OpenAPI, contrats versionnés, tests de base, journalisation structurée et CI. Démontrer un échange interne authentifié sans donner au worker les permissions de l'acteur local. Ces travaux peuvent progresser en parallèle des spikes.

### Jalon 2 — Trois spikes techniques

| Spike | Portée ciblée | Résultat et risque |
| --- | --- | --- |
| **SPIKE-01 — Coordination et exclusion** | ADR 0003/0004 : deux workers, verrou de session, interruptions, commit incertain et reprise. Tester l'arrêt, la révocation et le réveil d'un ancien worker. | Vérifier indépendamment les écritures réelles et documenter les cas bloqués ; risque d'intégrité des données. |
| **SPIKE-02 — Outbox et récupération** | ADR 0001/0002 : admission idempotente, confirmation perdue, message non routé, redélivrance et crash après acquittement durable. | Démontrer la récupération des travaux abandonnés dans les scénarios testés ; risque de perte ou de duplication de travail. |
| **SPIKE-03 — Moteur ETL et ressources** | ADR 0005/0007 : parseur CSV, Polars, décimaux, Unicode, doublons globaux et expansions contrôlées. | Comparer les résultats à un oracle et mesurer temps et mémoire, y compris cas défavorables ; risque d'erreur ou de saturation. |

Chaque spike produit un protocole reproductible, du code expérimental, les résultats observés, leurs limites et une conclusion ; il peut entraîner la révision d'un ADR. Leur portée reste réduite : ils ne nécessitent pas trois applications complètes. Ils peuvent employer des prototypes jetables ou du code intégré et ne remplacent ni les tests finaux ni une qualification générale. SPIKE-03 compare des stratégies bornées respectant les limites ENF-017 validées.

### Jalon 3 — Première tranche verticale et préparation

Après disponibilité des dépendances du socle et des résultats des spikes critiques, réaliser une première tranche réduite : importer un CSV de dix clients synthétiques ; mapper identifiant, nom et adresse électronique ; simuler sans écriture ; approuver ; admettre et distribuer l'exécution ; insérer dans la cible ; réconcilier et afficher le rapport persistant. Le contrôle final des valeurs est indépendant du moteur.

Cette tranche est une démonstration intermédiaire, avec périmètre et limites indiqués. Ses premières écritures utilisent les mécanismes fondamentaux de coordination et de preuve retenus, dans les conditions démontrées par les expérimentations ; elles n'attendent pas le jalon 5 pour introduire ces protections. Elle ne remplace ni la sécurité locale ni les critères complets du MVP.

- Étendre progressivement l'import immuable et l'empreinte, la validation CSV par Python, le profilage, la découverte de la cible, le mapping et les transformations autorisées.
- Gérer les révisions figées, les clés transformées et les doublons globaux. Valider le parseur et les calculs exacts, y compris les limites, l'Unicode et les décimaux.
- Produire une simulation exhaustive sans écriture métier, son rapport, puis l'approbation et la révocation selon la configuration exacte. Conserver les restrictions et risques visibles.

### Jalon 4 — Parcours nominal de bout en bout

- Admettre une demande approuvée, la distribuer de manière durable et exécuter les lots en insertion non destructive.
- Suivre états, preuves et compteurs ; réconcilier les valeurs mappées et afficher le rapport. Tester le parcours complet via l'interface sur D01 avec une comparaison indépendante de la cible.
- Ce premier passage peut être une démonstration intermédiaire : il ne suffit pas à déclarer le MVP terminé tant que les scénarios de reprise, sécurité et qualification ne sont pas satisfaits.

### Jalon 5 — Résilience et résultats partiels

- Couvrir conflits, seuils de rejets, annulation du lot déclencheur, références de ligne, motifs multiples et bilan disjoint ; garder séparées prévisions et dispositions réelles.
- Approfondir et vérifier les mécanismes fondamentaux introduits dès les premières écritures : reprise après incident, preuve de commit ou attribution incertaine, arrêt et révocation, y compris le cas sans écriture. Tester les courses avec barrières reproductibles et vérifier les données cible.
- Rendre les rapports immuables, exports régénérables pendant la conservation nécessaire, erreurs explicables et résultats non établis visibles. Aucune reprise d'une exécution volontairement arrêtée ni annulation automatique globale n'est promise.

### Jalon 6 — Exploitation et qualification

- Compléter audit, métriques, traces, contrôle local des accès et secrets, protection des exports, purge et gestion du manque d'espace. Documenter et exercer les procédures d'installation, d'incident, de sauvegarde et de restauration isolée.
- Exécuter les critères CA-01 à CA-19 et les ENF P applicables, avec résultats et versions conservés. Réaliser les scénarios longs de résilience même s'ils sont séparés de la CI rapide.
- Figer la fixture D10-R, effectuer la campagne complète ER-01 et documenter les mesures et écarts. Réviser explicitement les cibles provisoires NF-03/NF-05 avant livraison ; les invariants de fiabilité et de sécurité ne sont pas assouplis pour atteindre un temps cible.
- Mettre à jour la matrice de qualification des ADR avec preuves et périmètre ; conserver les hypothèses infirmées et les limites encore ouvertes.

### Jalon 7 — Démonstration et livraison

La livraison exige la définition de terminé de `MVP_SCOPE.md` et `NON_FUNCTIONAL_REQUIREMENTS.md` : critères fonctionnels et non fonctionnels obligatoires applicables satisfaits, preuves consultables, scénarios reproductibles, anomalies bloquantes résolues, installation et démonstration documentées sans données réelles. Les objectifs O et les exigences A ne deviennent pas implicitement bloquants pour le prototype.

Le dossier de livraison comprend au minimum : versions et environnement, fixtures et empreintes, commandes, résultats attendus et obtenus, contrôles indépendants de la cible, mesures et décisions sur les cibles provisoires, limites connues, runbook, exercice de restauration et état des ADR. Aucun résultat n'est présumé satisfait par la rédaction de cette feuille de route.

### Travaux transverses et mesures progressives

Les tests et la CI accompagnent le socle, puis chaque incrément. La sécurité locale, les secrets et la validation des contrats sont introduits dès les premiers échanges ; l'intégrité, la coordination et les preuves dès les premières écritures. L'observabilité et le diagnostic progressent avec les traitements ; le MCO et les sauvegardes sont documentés et exercés avant livraison. Le jalon 5 approfondit la résilience et le jalon 6 complète leur qualification ; cette répartition ne représente pas un avancement déjà acquis.

| Étape | Mesures exploratoires |
| --- | --- |
| SPIKE-03 | Temps de lecture et de transformation, mémoire et cas défavorables. |
| Première tranche verticale | Coût et volume des échanges NestJS/Python et des traitements du scénario réduit. |
| Jalon 4 | Débit de migration, durée des transactions et de la réconciliation. |
| Jalon 5 | Durées de reprise, d'arrêt et de résolution des incidents. |
| Jalon 6 | Campagne complète ER-01 avec fixture D10-R, preuves et revue des cibles provisoires. |

Les mesures intermédiaires indiquent leur environnement, leur périmètre et leurs limites ; elles orientent les choix sans être présentées comme une qualification ER-01 ou un SLA. Une mesure favorable ne dispense pas de vérifier les résultats métier.

## 5. Évolutions après le MVP

Ces étapes sont des orientations à revalider à partir des usages et des capacités réellement démontrées ; elles ne sont pas promises à une date donnée.

| Étape envisageable | Portée | Préconditions et points à concevoir |
| --- | --- | --- |
| **Migration SQL** | Sources PostgreSQL puis SQL Server ; extension des types et migration relationnelle. | Accès source en lecture seule, découverte de schémas, ordre des objets, identifiants et réconciliation relationnelle. Chaque connecteur est qualifié avec ses limites. |
| **Synchronisation unidirectionnelle** | Traitements incrémentaux planifiés. | Curseurs ou mécanismes adaptés aux garanties de la source, suppressions explicites, chevauchements, changements tardifs, reprises et nouvelle politique d'approbation. |
| **Assistance IA** | Suggestions de mapping et de transformations autorisées. | Données transmises minimisées, sortie structurée validée, évaluation sur références et validation humaine ; moteur manuel disponible. |
| **Industrialisation** | Déploiement Azure, stockage objet, gestionnaire de secrets, identité et supervision selon les besoins. | Qualification des accès, sauvegardes, sécurité, exploitation et coûts ; Terraform ou services managés selon les décisions prises. |
| **Ouverture à des utilisateurs ou données réelles** | Service partagé ou installation client, après qualification. | Exigences A : authentification, autorisations, isolation, protection des données, sécurité réseau, audit, sauvegarde/restauration et responsabilités d'exploitation vérifiés. |

La synchronisation bidirectionnelle, les transformations par code libre, la modification de la source et le retour arrière global ne sont pas prévus dans le périmètre initial. Kubernetes, Kong, Temporal, Kafka et CDC restent conditionnels à des besoins identifiés ; leur présence n'est pas un objectif en soi.

## 6. Suivi et arbitrages

Le suivi de chaque jalon indique : statut, responsable si désigné, éléments livrés, preuves, limites, dépendances et prochaine décision. Les statuts suggérés sont `À faire`, `En cours`, `Bloqué` et `Terminé` ; un statut ne remplace pas les preuves de qualification. Une difficulté ou un changement de périmètre est documenté avec son impact sur les exigences, ADR et tests concernés.

Les décisions techniques restent à documenter avec alternatives et conséquences dans les ADR. Les dates, estimations et répartition de travail pourront être ajoutées lorsqu'une capacité de réalisation sera connue ; aucun calendrier artificiel n'est fixé ici.
