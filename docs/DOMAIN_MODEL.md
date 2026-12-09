# Synapsia — Modèle de domaine

> **Transition proposée :** [ADR 0011](adr/0011-orientation-control-plane-dotnet.md) envisage ASP.NET Core à la place de NestJS pour le Control Plane. Les références de langage ci-dessous sont historiques ; les invariants et le statut ouvert de DM-01 à DM-10 restent inchangés.



**Version :** 0.1  
**Statut :** modèle soumis à validation ; DM-01 à DM-10 explicitement à arbitrer individuellement. Les invariants fonctionnels déjà validés restent applicables.
**Langue :** français  
**Périmètre :** MVP local, mono-organisation, données synthétiques, CSV → une table PostgreSQL préexistante.

## 1. Objet, références et conventions

Ce document formalise le vocabulaire métier, les identités, les responsabilités, les associations, les agrégats, les objets-valeurs, les invariants et les cycles de vie nécessaires au premier parcours de Synapsia. Il décrit le modèle logique, non le schéma physique Prisma/PostgreSQL, les routes HTTP, les messages AMQP ni les classes définitives. Les noms anglais facilitent une future implémentation et traduction ; les explications restent en français.

Références relues : `VISION.md` v0.2, `FUNCTIONAL_SPECIFICATION.md` v1.0.1, `MVP_SCOPE.md` v0.2 (validation globale de MP-01–10) et `NON_FUNCTIONAL_REQUIREMENTS.md` v0.2 corrigée, dont les principes sont validés. Cette dernière précise notamment la politique proposée de sauvegardes et distingue la fréquence de rafraîchissement du délai effectif d'affichage. Aucun nouveau chiffre de rétention ou d'affichage n'est introduit ici. Les limites ENF-017 sont validées et inscrites dans le périmètre MVP.

Les règles QF-001–014 et MP-01–10 restent applicables. Les invariants `IDM-xx` traduisent ces règles ; les nouveaux choix de modélisation sont proposés dans le registre `DM-01–10` (§14). Les transitions sont normatives **si cette proposition est validée**. Aucune preuve d'implémentation n'est revendiquée.

- **Entité** : objet identifiable dont le cycle de vie ou l'historique importe.
- **Objet-valeur** : description sans identité métier autonome, comparée selon sa valeur et immuable après construction.
- **Agrégat** : frontière logique de cohérence, avec une racine responsable de ses invariants ; pas nécessairement une seule table ni un objet chargé intégralement en mémoire.
- **Politique** : règle métier transversale sans identité propre.
- **Projection** : représentation de consultation reconstruite à partir de faits persistés ; ne constitue pas une deuxième source de vérité.
- **Événement métier** : fait durable significatif ; distinct d'un message technique, d'un log ou d'une métrique.

## 2. Langage commun et frontières fonctionnelles

| Terme              | Sens dans Synapsia                                                                                                                                                                  |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Organisation       | Périmètre de propriété des ressources et des acteurs.                                                                                                                               |
| Projet             | Regroupement de plans, fichiers et configurations ; archivage sans effacement de l'historique.                                                                                      |
| Version de fichier | Contenu CSV immuable et identifié, indépendamment de son nom et de sa disponibilité future.                                                                                         |
| Plan               | Intention de migration réutilisable, avec brouillons et révisions.                                                                                                                  |
| Révision           | Configuration figée soumise à simulation et approbation ; non modifiable en place.                                                                                                  |
| Mapping            | Règles ordonnées d'alimentation d'une seule table cible ; versionnées avec la révision au MVP.                                                                                      |
| Simulation         | Analyse exhaustive sans écriture métier, associée à une révision précise.                                                                                                           |
| Approbation        | Décision humaine sur une révision et un rapport de simulation ; autorise au plus une exécution indépendante.                                                                        |
| Exécution          | Instance durable d'une migration autorisée, distincte de ses tentatives.                                                                                                            |
| Lot                | Intervalle stable de références logiques de la source ; unité transactionnelle cible lorsqu'il écrit.                                                                               |
| Tentative          | Prise en charge logique initiale ou reprise autorisée, planifiée ou engagée ; une tentative planifiée peut ne jamais démarrer et une redélivrance seule n'en crée pas une nouvelle. |
| Checkpoint         | Preuve de progression durable jusqu'à une frontière résolue ; pas simple indice de dernière ligne lue.                                                                              |
| Réconciliation     | Vérification datée de l'état de la cible, des valeurs mappées et des limites du contrôle.                                                                                           |
| Disposition        | Catégorie unique de comptabilité d'un enregistrement dans une exécution.                                                                                                            |
| Rejet              | Motif confirmé empêchant le traitement normal d'une ligne, distinct d'une erreur technique.                                                                                         |

### 2.1 Domaines logiques

| Domaine                  | Responsabilités                                            | Dépendances autorisées                     |
| ------------------------ | ---------------------------------------------------------- | ------------------------------------------ |
| Organisation et projets  | Propriété, acteur local, archivage                         | Identités et politiques d'accès            |
| Ressources et découverte | Fichiers, connexions, schémas observés                     | Organisation et projets                    |
| Préparation              | Profilage, brouillons, mapping, révisions, transformations | Ressources et métadonnées                  |
| Validation               | Simulations, décisions, approbations                       | Révision figée                             |
| Exécution                | Admission, réservation, états, lots, reprises, arrêt       | Approbation, révision, politiques métier   |
| Résultats et audit       | Dispositions, réconciliation, rapports, traçabilité        | Faits produits par les domaines précédents |

Ce découpage ne prescrit pas six microservices ni six bases. Le contrôle des droits est transversal ; le moteur de transformation reste pur et indépendant de l'interface, de l'IA et de l'infrastructure de messagerie. Les connecteurs accèdent aux systèmes externes, dont les données ne font pas partie des agrégats internes. La future répartition NestJS/Python et les contrats sont du ressort d'`ARCHITECTURE.md`.

## 3. Vue conceptuelle des relations

Les associations ci-dessous indiquent les cardinalités métier, non les clés étrangères physiques. Une relation historique conservée n'implique pas que le contenu référencé soit encore disponible. Les liens depuis l'organisation vers toutes les ressources sont simplifiés pour la lisibilité. Les dispositions des lignes non traitées peuvent être comptabilisées par intervalle, sans entité physique par ligne.

```mermaid
erDiagram
    Organization ||--o{ Actor : identifie
    Organization ||--o{ Project : possede
    Project ||--o{ FileAsset : regroupe
    FileAsset ||--|{ FileVersion : versionne
    Project ||--o{ TargetConnection : configure
    TargetConnection ||--|{ ConnectionRevision : versionne
    Project ||--o{ MigrationPlan : contient
    MigrationPlan ||--o| MigrationDraft : prepare
    MigrationPlan ||--o{ MigrationRevision : fige
    FileVersion ||--o{ MigrationRevision : source
    ConnectionRevision ||--o{ MigrationRevision : destination
    MigrationRevision ||--|| MappingDefinition : embarque
    MigrationRevision ||--o{ Simulation : evalue
    Simulation ||--o{ Approval : justifie
    Approval ||--o| MigrationExecution : autorise
    MigrationRevision ||--o{ MigrationExecution : configure
    MigrationExecution ||--|{ ExecutionAttempt : historique
    MigrationExecution ||--o{ ExecutionBatch : segmente
    ExecutionBatch ||--o{ LineDisposition : comptabilise
    LineDisposition ||--o{ RejectionReason : explique
    MigrationExecution ||--o{ Reconciliation : verifie
    MigrationExecution ||--o| ExecutionReport : cloture
    Simulation ||--o| SimulationReport : documente
    MigrationExecution o|--|| AdmissionRecord : identifie
```

Une demande acceptée mais jamais prise en charge peut avoir zéro tentative effective ; dans ce diagramme `ExecutionAttempt` inclut la tentative initiale planifiée à l'admission (non démarrée). Une exécution vide a zéro lot. Une simulation échouée peut ne posséder qu'un rapport d'échec partiel ; seuls les rapports admissibles autorisent une approbation. `AdmissionRecord` désigne ici les demandes acceptées, pas les refus d'admission. Une exécution possède exactement un enregistrement d'admission ; un refus ne crée ni exécution ni enregistrement d'admission accepté. Les dispositions peuvent être matérialisées de façon compacte, notamment pour les lots non démarrés.

## 4. Entités de référence et ressources

| Entité / racine proposée | Identité et attributs métier essentiels                                                                                                 | Responsabilités et restrictions                                                                                                                     |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Organization`           | `organizationId`, nom, date de création                                                                                                 | Périmètre unique de démonstration ; préparation au multi-tenant sans prétendre à son isolation effective.                                           |
| `Actor`                  | `actorId`, `organizationId`, type, libellé, état                                                                                        | Acteur humain local identifié ; les opérations automatiques portent aussi une identité de composant. Aucun jeton ni secret dans l'identité d'audit. |
| `Project`                | `projectId`, `organizationId`, nom, description, statut actif/archivé                                                                   | Modifier les métadonnées ; empêcher de nouvelles exécutions si archivé ; conserver l'historique.                                                    |
| `FileAsset`              | `fileId`, projet, libellé, version courante                                                                                             | Regroupement logique ; remplacer crée une version distincte et ne modifie pas une référence historique.                                             |
| `FileVersion`            | `fileVersionId`, fichier, version, SHA-256, taille en octets, emplacement opaque, disponibilité, date d'import et dernier usage         | Contenu immuable ; contrôle d'intégrité avant usage ; suppression du contenu distincte de la suppression des métadonnées.                           |
| `TargetConnection`       | `connectionId`, projet, libellé, version de configuration courante                                                                      | Gérer une connexion logique à la destination autorisée.                                                                                             |
| `ConnectionRevision`     | `connectionRevisionId`, connexion, type PostgreSQL, identité déclarée de la destination, périmètre, référence de secret                 | Figer les paramètres non secrets affectant l'identité et les droits. Ne jamais exposer de valeur secrète.                                           |
| `SchemaObservation`      | `observationId`, révision de connexion, table déclarée, horodatage, description structurée, signature pertinente, résultat d'inspection | Représenter une observation datée ; ne garantit pas que le schéma restera identique. Une observation partielle peut bloquer la préparation.         |
| `ProfileRun`             | `profileId`, référence de fichier et paramètres de lecture, horodatage, couverture, statistiques et limites                             | Produire un résultat de profilage identifié et reproductible ; distinct de la simulation.                                                           |

**Rattachement.** Chaque objet métier a un propriétaire d'organisation explicite ou un chemin de rattachement non ambigu. Les références entre ressources doivent être vérifiées même quand les identifiants sont globalement uniques. Les ressources d'une migration appartiennent au même projet au MVP (choix proposé, DM-01), ce qui évite les dépendances interprojets de fichiers et connexions. Les événements d'audit conservent leur rattachement historique.

**Rotation de secret.** Une référence de secret désigne une résolution protégée et non sa valeur. Une rotation peut être compatible avec une révision déjà approuvée uniquement si l'identité et le périmètre autorisés restent équivalents et les préconditions sont revérifiées. Un changement de destination ou de privilèges affectant les conditions approuvées impose une nouvelle révision. La manière de prouver cette équivalence relève de l'architecture ; une adresse déclarée identique ne suffit pas toujours à établir l'identité physique.

**Archivage.** L'archivage du projet bloque les nouvelles admissions. Proposition : refuser l'archivage tant qu'une exécution de ce projet est active ou reprenable, pour éviter une contradiction avec une reprise autorisée ; le plan peut être consulté après archivage. Les effets sur une simulation déjà lancée sont à arbitrer (DM-01). Aucune cascade destructive implicite.

## 5. Préparation, révision et transformations

### 5.1 Plan, brouillon et révision

`MigrationPlan` est une racine avec `planId`, projet, libellé et historique des révisions. Un `MigrationDraft` mutable (au plus un par plan au MVP, DM-02) porte une configuration en préparation et un numéro de modification pour empêcher l'écrasement silencieux d'une édition concurrente. La création d'une révision fige un instant précis du brouillon ; une modification ultérieure du brouillon ne change pas la révision. Une révision figée n'est pas rééditée. Il est possible de dériver un nouveau brouillon d'une révision existante.

`MigrationRevision` est une entité à contenu immuable, identifiée par `revisionId` et numéro unique dans le plan. Elle contient les objets-valeurs suivants :

| Composant             | Contenu                                                                                                                                        |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `SourceSpec`          | `fileVersionId`, empreinte de contenu, `CsvReadSpec` figé.                                                                                     |
| `TargetSpec`          | Révision de connexion, base, schéma, table déclarée, description pertinente de la cible ou référence à l'observation immuable et sa signature. |
| `MappingDefinition`   | Règles de champs ordonnées, colonnes inutilisées, clé cible et version du catalogue.                                                           |
| `WritePolicy`         | `INSERT_IF_ABSENT` : insertion si absente, conformité sans réécriture, rejet de divergence ; pas d'UPDATE/DELETE.                              |
| `ExecutionPolicy`     | Taille de lot 100/500/1 000, défaut 1 000 ; seuil de rejets absolu inclusif, défaut zéro ; conditions affectant les données ou risques.        |
| `RevisionFingerprint` | Empreinte de la configuration canonique à vérifier ; représentation, version et calcul exacts à spécifier en architecture.                     |

La révision porte les versions des règles et sémantiques nécessaires à la reproductibilité, y compris les conventions de comparaison et le catalogue supporté. Le runtime de transformation doit rester compatible ; une mise à jour qui modifie les résultats ne doit pas être acceptée comme un simple changement transparent de moteur pour une reprise (DM-02). Les détails d'empreinte et de compatibilité sont à arbitrer ; pas de secret dans l'empreinte exportable.

Le mapping est **embarqué dans la révision** au MVP, sans référentiel de mappings réutilisables ni versionnage autonome supplémentaire. `MappingDefinition` est un objet-valeur ; sa référence dans les rapports peut être `(revisionId, mappingFingerprint)` et une règle possède une référence stable à l'intérieur de cette révision. Une réutilisation copie la définition dans le nouveau brouillon, sans liaison mutable entre révisions.

### 5.2 Objets-valeurs et règles de transformation

| Objet-valeur            | Contenu et invariant                                                                                                                                                                                                                               |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CsvReadSpec`           | UTF-8 strict, BOM initial accepté, en-tête obligatoire, séparateur virgule ou point-virgule, guillemets doubles, LF/CRLF, règles de lecture MP-01. Versionner le dialecte ; les limites de fichier et de champ sont celles du MVP.                 |
| `SourceRecordRef`       | `fileVersionId`, `revisionId` (ou référence équivalente non ambiguë au dialecte), `recordNumber` entier à partir de 1 hors en-tête ; numéro logique, non physique. Pour profilage préalable : version + paramètres de lecture identifiés + numéro. |
| `ColumnRef`             | Table ou fichier de référence, nom exact ; aucune normalisation implicite des noms.                                                                                                                                                                |
| `FieldRule`             | Identifiant local stable, colonne cible unique, origine (`SourceField` ou `TypedConstant`), chaîne ordonnée de `TransformStep`, règle de valeur requise.                                                                                           |
| `TransformStep`         | Code d'opération autorisée, paramètres typés, contrat entrée/sortie, ordre ; aucune expression libre.                                                                                                                                              |
| `TypedValue`            | Union discriminée texte, entier, décimal exact, booléen, date civile, null ; distinction explicite de null et de chaîne vide.                                                                                                                      |
| `TargetKeySpec`         | Liste ordonnée non vide de colonnes mappées texte/entier ; unicité admissible et non-nullité vérifiées dans la cible.                                                                                                                              |
| `BusinessKey`           | Tuple de valeurs transformées typées suivant `TargetKeySpec`, non nul, sans chaîne vide ; comparaison exacte et sans normalisation Unicode implicite.                                                                                              |
| `TargetSchemaSignature` | Identité déclarée, caractéristiques et contraintes pertinentes observées, version de signature ; détail canonique à définir.                                                                                                                       |
| `BatchRange`            | Premier et dernier numéro logique inclus, taille approuvée ; identique pour la même révision et le même périmètre.                                                                                                                                 |
| `RejectionThreshold`    | Entier ≥ 0, ≤ nombre d'enregistrements source identifié ; dépassement strict `rejets > seuil`.                                                                                                                                                     |

Les types SQL pris en charge restent ceux de MP-02 : text/varchar, integer/bigint, numeric(p,s) dans les bornes retenues, boolean et date. La chaîne de transformations est validée avant simulation. Entiers et décimaux ne doivent pas transiter sous une représentation approximative (p. ex. un flottant JavaScript pour un entier bigint). L'encodage exact des contrats sera défini en architecture ; un texte représentant un nombre n'est pas une valeur numérique tant qu'une conversion typée n'est pas réalisée. Les clés composites ne sont pas obtenues par concaténation ambiguë de chaînes. Le défaut d'une colonne non mappée reste limité aux constantes admissibles et n'est pas traité comme une valeur contrôlée par le mapping.

| Famille d'opérations             | Contrat métier à préserver (MP-03)                                                             |
| -------------------------------- | ---------------------------------------------------------------------------------------------- |
| `trim`, `lower`, `upper`         | Texte vers texte ; comportement Unicode explicite, indépendant de la locale pour la casse.     |
| `replace`                        | Recherche littérale non vide, remplacement littéral, sans regex.                               |
| `empty_to_null`                  | Seulement chaîne exactement vide ; pas de trim implicite.                                      |
| `default_if_null`                | Valeur du type courant ; ne répare pas une conversion invalide.                                |
| `parse_integer`, `parse_decimal` | Syntaxe et précision définies, conversion stricte, pas d'arrondi ou de troncature silencieuse. |
| `parse_boolean`, `parse_date`    | Listes ou formats explicites du MVP ; pas d'inférence.                                         |

Une opération propage null sauf traitement explicite ; les règles de type, nullabilité, longueur et format s'appliquent ensuite. Les limites ENF-017 validées dans le MVP doivent être appliquées de façon cohérente en simulation et exécution ; le modèle permet leur versionnement (DM-03).

### 5.3 Doublons et identité

Pour chaque ligne logique, produire la référence source et tenter d'établir la clé transformée. Toute ligne dont la clé est transformable participe au contrôle global des doublons, même si une autre règle échoue. Une clé invalide n'entre pas dans un groupe de clés valides. Une clé dupliquée entraîne le rejet de toutes ses occurrences ; plusieurs raisons sur une même ligne ne produisent qu'un rejet dans le bilan. L'évaluation des doublons couvre tout le fichier avant toute insertion, y compris les doublons séparés par des frontières de lots. Le support de cette analyse globale ne présume pas un chargement intégral en mémoire.

## 6. Simulation et approbation

### 6.1 Simulation comme entité autonome

`Simulation` possède `simulationId`, `revisionId`, acteur/composant, empreinte de révision, observations source/cible, dates, état, périmètre et `SimulationReport`. Plusieurs simulations peuvent viser une même révision immuable, car la cible peut évoluer sans modification de la configuration. Les constats d'une simulation ne sont ni les résultats réels de migration ni une preuve de verrouillage de la cible.

| État                  | Transition / garde                                                                                                                     |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `PENDING`             | Demande enregistrée → `RUNNING` si les ressources et l'accès en lecture sont autorisés.                                                |
| `RUNNING`             | → `COMPLETED` après consolidation des contrôles et du rapport ; → `FAILED` si interruption définitive ou rapport impossible à établir. |
| `PENDING`             | → `FAILED` si préconditions impossibles ou incident définitif avant démarrage.                                                         |
| `COMPLETED`, `FAILED` | Terminaux ; relancer une simulation crée un nouvel identifiant, pas une réécriture du rapport.                                         |

Proposition de cycle simple (DM-04) : aucun mécanisme autonome complexe de reprise de simulation n'est requis ; une simulation interrompue est déclarée en échec seulement après exclusion d'un traitement concurrent encore actif. Sa nouvelle demande respecte la réservation cible et les limites de ressources. Les délais et la concurrence des opérations de lecture restent des sujets d'architecture.

`SimulationReport` porte couverture source, contrôles (effectué/résultat, impossible, non pris en charge), prévisions de rejets par référence, écarts, signature observée, avertissements, motif bloquant et conclusion `APPROVABLE` ou `BLOCKED`. Une simulation techniquement terminée n'est pas nécessairement approuvable. Contrôle bloquant non établi, couverture source incomplète ou dépassement du seuil prévisionnel → approbation impossible. Le rapport approuvable décrit aussi ce que la simulation ne peut pas garantir.

### 6.2 Décision et consommation

`Approval` est une entité distincte de la révision et de l'exécution, avec `approvalId`, `revisionId`, `simulationId`, référence/empreinte du rapport admissible, acteur, date, commentaire éventuel et état. Un refus est conservé comme décision historique de revue (p. ex. `ReviewDecision` avec résultat REFUSED), sans créer d'autorisation exécutable. Une nouvelle approbation exige une nouvelle simulation dans le parcours MVP ; une approbation existante ne se recycle pas. Proposition DM-04 : une simulation approuvable donne lieu au plus à une approbation ; aucune approbation parallèle active pour la même révision. Une nouvelle approbation après refus ou révocation passe par une simulation nouvelle. Cette restriction d'interface vise à limiter les ambiguïtés et reste à confirmer.

| État d'approbation | Signification                                                                                                      |
| ------------------ | ------------------------------------------------------------------------------------------------------------------ |
| `GRANTED`          | Autorisation non consommée ; éligibilité à vérifier au moment de la demande.                                       |
| `CONSUMED`         | Liée irréversiblement à une exécution unique ; permet ses reprises sous préconditions, pas une nouvelle exécution. |
| `REVOKED`          | Autorisation révoquée ; conserve l'éventuel lien de consommation et l'événement de révocation.                     |

| État de départ | Commande / garde                                                                                       | État suivant et effet                                                                 |
| -------------- | ------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| —              | Approuver explicitement un rapport admissible et une révision accessible, sans changement non approuvé | `GRANTED`, audit de la décision                                                       |
| `GRANTED`      | Demande indépendante acceptée, créneau disponible, préconditions d'admission                           | `CONSUMED`, liaison unique à l'exécution créée                                        |
| `GRANTED`      | Révoquer                                                                                               | `REVOKED`, aucune exécution créée                                                     |
| `CONSUMED`     | Révoquer alors que l'exécution est non terminale et frontière d'écriture non franchie                  | `REVOKED` et annulation de l'exécution, atomiquement avec l'interdiction de démarrage |
| `CONSUMED`     | Révocation après engagement de l'écriture ou clôture                                                   | Refus, pas de transition ; arrêt contrôlé si recevable                                |
| `REVOKED`      | Demande/reprise                                                                                        | Refus ; aucun retour à GRANTED                                                        |

Un lien `consumedByExecutionId` et `consumedAt` est conservé même après révocation. Un refus d'admission ne consomme rien. Une approbation GRANTED dont le fichier est purgé peut rester historiquement GRANTED mais n'est plus exécutable : l'éligibilité est une décision fondée sur les préconditions, pas un état mutable de la configuration. Une nouvelle version de fichier n'invalide pas une version ancienne intacte. La rotation de secret compatible est vérifiée sans modifier l'approbation. Une nouvelle révision ne reprend jamais l'exécution précédente.

```mermaid
stateDiagram-v2
    [*] --> GRANTED: approbation explicite
    GRANTED --> CONSUMED: admission atomique
    GRANTED --> REVOKED: revocation
    CONSUMED --> REVOKED: avant frontiere et cloture
    REVOKED --> [*]
```

La fin de l'exécution ne fait pas repasser CONSUMED à GRANTED. La révocation ne doit pas être confondue avec un arrêt volontaire après franchissement de la frontière d'écriture. La révision elle-même n'a pas un unique statut APPROVED mutable qui écraserait les décisions de revue : son historique de simulations/approbations fournit cette information.

## 7. Admission et réservation

`AdmissionRecord` : `(organizationId, idempotencyKey)` unique dans l'environnement de démonstration, paramètres fonctionnels `(revisionId, approvalId)`, `executionId`, date d'acceptation. Les données détaillées et artefacts peuvent être purgés sans oublier l'identité de la demande acceptée. Une clé identique avec les mêmes paramètres restitue la même exécution, y compris terminale ; une clé identique avec des paramètres différents est refusée. Une clé différente représente une demande indépendante ; elle ne permet pas de réutiliser une approbation consommée. Proposition DM-05 : un refus avant création n'enregistre pas une admission acceptée et n'immobilise pas la clé ; l'audit peut en garder le motif. Les refus qui ne permettent pas de vérifier si une admission a été commitée doivent être réessayés avec la même clé, sans créer une autre demande.

`ExecutionSlot` représente le créneau **global du prototype** et référence au plus une exécution propriétaire ; il ne représente pas un bail de worker. À l'acceptation d'une demande indépendante, l'admission, la création de l'exécution, la consommation de l'approbation et la prise du créneau forment une seule décision atomique. Une deuxième demande indépendante est refusée sans consommation ; une répétition idempotente est traitée avant ce refus pour retrouver l'exécution existante. Le créneau est maintenu pendant précontrôles, attente, reprise, arrêt et réconciliation, et libéré seulement après clôture sûre et rapport consolidé. La simulation/prévisualisation ne peut accéder à la table réservée ; le contrôle de cette exclusion doit couvrir également une lecture déjà en cours au moment d'une admission (DM-05, modalité proposée).

Le créneau métier survit à la perte d'un worker. Sa libération n'est jamais provoquée par l'expiration seule d'un heartbeat. Le mécanisme de réservation des prises en charge, les générations d'autorité, le fencing effectif des écritures cibles et le traitement des preuves de transaction sont des contraintes d'architecture, non des garanties apportées par le seul modèle. L'hypothèse d'une cible dédiée sans écrivain externe est maintenue.

## 8. Exécution, états et transitions

### 8.1 Racine et dimensions indépendantes

`MigrationExecution` : `executionId`, organisation, projet, `revisionId`, `approvalId`, référence d'admission, statut, phase de reprise, dates, état de la frontière d'écriture, demande d'arrêt éventuelle, checkpoint, tentatives cumulées, dernière cause, référence du rapport final. Les valeurs d'identité ne changent pas entre tentatives. Les compteurs métier sont dérivés de faits durables et peuvent être matérialisés comme projections cohérentes.

Quatre dimensions sont séparées :

1. **Statut technique** : cycle de vie de l'exécution (table §8.2).
2. **Frontière d'écriture** : indicateur monotone `NOT_ENGAGED` → `ENGAGED` lors de l'autorisation atomique du premier lot qui nécessite une écriture. Un rollback ne remet pas cet indicateur à zéro. Un lot purement en lecture ne le franchit pas.
3. **Intention d'arrêt** : demande durable monotone pour cette exécution ; elle subsiste lors des retries et incidents et interdit tout nouveau lot métier. Une résolution de lot ou de réconciliation déjà entamée reste possible sous conditions.
4. **Résultat métier** : bilan des dispositions, couverture, écarts, incertitudes et conclusion dérivée (section 10). Un état terminal ne suffit pas à démontrer la conformité.

La phase de reprise (`PRECHECK`, `PROCESSING`, `RESOLVING_BATCH`, `RECONCILIATION`) et le mode de reprise (`NORMAL`, `RESOLUTION_ONLY`) sont des informations de contrôle proposées, non des statuts publics supplémentaires. La demande d'arrêt impose `RESOLUTION_ONLY`. Avant réexécution de toute écriture incertaine, vérifier ses effets ; une écriture non résolue ne doit pas être rejouée aveuglément.

### 8.2 Statuts publics et transitions autorisées

| Code                     | Libellé                        | Terminal |
| ------------------------ | ------------------------------ | -------- |
| `PENDING`                | En attente                     | Non      |
| `QUEUED`                 | En file                        | Non      |
| `RUNNING`                | En cours (inclut précontrôles) | Non      |
| `RETRY_WAIT`             | Attente de reprise             | Non      |
| `STOP_REQUESTED`         | Arrêt demandé                  | Non      |
| `RECONCILING`            | Réconciliation                 | Non      |
| `COMPLETED`              | Terminée                       | Oui      |
| `STOPPED`                | Arrêtée                        | Oui      |
| `CANCELLED_BEFORE_WRITE` | Annulée avant écriture         | Oui      |
| `FAILED`                 | Échouée                        | Oui      |

Les transitions ci-dessous sont exhaustives pour la **proposition de modèle métier**. Les mises à jour de progression, heartbeat et audit n'impliquent pas toujours un changement de statut. Une transition est conditionnelle à l'état courant, aux gardes et à l'autorité de l'acteur/composant ; un message tardif ne peut pas forcer une transition interdite.

| Origine                                               | Destination            | Événement et gardes                                                                                                                                             |
| ----------------------------------------------------- | ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| —                                                     | PENDING                | Admission atomique avec approbation et créneau.                                                                                                                 |
| PENDING                                               | QUEUED                 | Publication/prise en charge établie selon le protocole ; état durable.                                                                                          |
| PENDING, QUEUED                                       | RUNNING                | Prise en charge autorisée, précontrôles ; tolérer la course entre confirmation de publication et réception sans rétrograder RUNNING en QUEUED.                  |
| RUNNING                                               | RECONCILING            | Lots terminés ou zéro lot ; aucun nouveau lot à lancer pour le parcours nominal.                                                                                |
| PENDING, QUEUED, RUNNING, RECONCILING, STOP_REQUESTED | RETRY_WAIT             | Incident récupérable ; retenir cause, phase, tentative, délai et éventuelle intention d'arrêt.                                                                  |
| RETRY_WAIT                                            | QUEUED                 | Nouvelle tentative autorisée et remise en file ; si arrêt demandé, résolution uniquement.                                                                       |
| RETRY_WAIT, QUEUED                                    | RUNNING                | Reprise autorisée de précontrôles/traitement, avec préconditions valides ; si arrêt demandé, ne pas reprendre un nouveau lot métier.                            |
| PENDING, QUEUED, RUNNING, RETRY_WAIT, RECONCILING     | STOP_REQUESTED         | Demande d'arrêt acceptée avant clôture ou reprise d'une résolution déjà demandée ; conserver les faits et la phase, sans nouveau lot.                           |
| STOP_REQUESTED                                        | RECONCILING            | Lot courant résolu ou aucun lot engagé ; établir rapport partiel/complet selon les faits, intention d'arrêt maintenue.                                          |
| RECONCILING                                           | COMPLETED              | Clôture nominale, pas d'arrêt accepté, rapport consolidé et exclusion de toute écriture tardive.                                                                |
| RECONCILING, STOP_REQUESTED, RETRY_WAIT               | STOPPED                | Arrêt accepté, incertitudes rapportées et écritures tardives exclues, rapport consolidé ; aucune reprise métier ultérieure.                                     |
| Tout non-terminal                                     | CANCELLED_BEFORE_WRITE | Révocation acceptée avant frontière et clôture ; zéro écriture métier garanti, rapport de clôture et impossibilité d'écriture ultérieure.                       |
| Tout non-terminal                                     | FAILED                 | Erreur définitive, dépassement du seuil ou clôture définitive décidée ; sécuriser les opérations encore en vol, conserver les faits et rapporter l'incertitude. |
| Tout terminal                                         | —                      | Aucune transition vers un état actif, aucune nouvelle écriture ; consultation et vérification complémentaire en lecture seule.                                  |

**Précisions de fermeture.** Les lignes « tout non-terminal → terminal » ne permettent jamais un saut qui omet la sécurisation du lot courant ou le rapport. Tant que les préconditions de clôture sûre ne sont pas satisfaites, l'exécution reste non terminale avec une cause explicite et le créneau réservé. Une annulation acceptée pendant les précontrôles établit immédiatement une interdiction durable d'écrire ; le statut terminal et la libération sont publiés avec la consolidation du rapport (la modalité de clôture atomique immédiate ou différée reste à détailler en architecture, DM-06). Si la persistance du rapport est momentanément impossible, une intention de clôture durable empêche toute nouvelle prise en charge métier ; aucun faux succès ni réouverture. Une clôture manuelle ne contourne pas cette précondition : l'architecture et le runbook doivent prévoir le rétablissement de la persistance ou le traitement de l'impasse sans autoriser d'écriture tardive. Un dépassement de seuil est une cause terminale, non une invitation à reprendre l'écriture ; la résolution technique d'une incertitude peut cependant précéder cette clôture. L'arrêt ne doit pas transformer un échec définitif déjà constaté en réussite ; proposition : cause définitive prioritaire pour FAILED, événement d'arrêt néanmoins conservé (DM-06).

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> QUEUED
    QUEUED --> RUNNING
    PENDING --> RUNNING: prise en charge directe
    RUNNING --> RECONCILING
    RUNNING --> RETRY_WAIT: incident recuperable
    QUEUED --> RETRY_WAIT
    PENDING --> RETRY_WAIT
    RECONCILING --> RETRY_WAIT
    STOP_REQUESTED --> RETRY_WAIT
    RETRY_WAIT --> QUEUED: reprise autorisee
    RETRY_WAIT --> RUNNING
    RUNNING --> STOP_REQUESTED
    PENDING --> STOP_REQUESTED
    QUEUED --> STOP_REQUESTED
    RETRY_WAIT --> STOP_REQUESTED
    RECONCILING --> STOP_REQUESTED
    STOP_REQUESTED --> RECONCILING: resolution
    RECONCILING --> COMPLETED: sans arret
    RECONCILING --> STOPPED: arret accepte
    STOP_REQUESTED --> STOPPED
    RETRY_WAIT --> STOPPED
    RUNNING --> FAILED: cause definitive
    RETRY_WAIT --> FAILED
    RECONCILING --> FAILED
    PENDING --> CANCELLED_BEFORE_WRITE: revocation
    QUEUED --> CANCELLED_BEFORE_WRITE
    RUNNING --> CANCELLED_BEFORE_WRITE: avant frontiere
    RETRY_WAIT --> CANCELLED_BEFORE_WRITE: avant frontiere
    RECONCILING --> CANCELLED_BEFORE_WRITE: sans ecriture
    COMPLETED --> [*]
    STOPPED --> [*]
    FAILED --> [*]
    CANCELLED_BEFORE_WRITE --> [*]
```

Le diagramme illustre les transitions principales ; la table et ses gardes font foi, notamment pour l'échec définitif depuis toute phase et la révocation pendant une résolution d'arrêt avant écriture. Aucun état de santé du broker ou du worker n'est directement assimilé au statut métier.

### 8.3 Courses métier à arbitrer atomiquement

| Course                                             | Résultat requis                                                                                                                    |
| -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| Révocation / engagement du premier lot en écriture | Si révocation gagne, aucun lot ne peut écrire ; si engagement gagne, révocation refusée même sans commit, arrêt contrôlé possible. |
| Révocation / clôture sans écriture                 | Révocation gagnante : annulation et rapport zéro écriture ; clôture gagnante : état terminal non révocable.                        |
| Arrêt / engagement du prochain lot                 | Si arrêt accepté d'abord, aucun nouveau lot ; si lot engagé d'abord, résoudre ce seul lot puis clôturer.                           |
| Deux demandes indépendantes                        | Une seule admission globale acceptée ; l'autre ne consomme pas son approbation.                                                    |
| Deux soumissions avec même clé                     | Une seule exécution, un seul lien de consommation ; divergence de paramètres refusée.                                              |
| Clôture / demande tardive d'arrêt                  | Si clôture gagne, arrêt refusé ; sinon intention durable, rapport reflétant la demande et les faits.                               |

Une demande d'arrêt acceptée avant toute écriture n'efface pas en soi le droit de révocation encore applicable avant clôture ; proposition : si une révocation gagne avant clôture et frontière, l'annulation prévaut sur la qualification d'arrêt, sans effacer l'événement d'arrêt (DM-06). La frontière ne doit pas être établie à la réception du message ou à la lecture seule. L'engagement de lot doit être distingué de la confirmation de commit.

### 8.4 Tentatives, reprises et contrôles

`ExecutionAttempt` : identité locale `(executionId, attemptNumber)`, cycle de reprise, type INITIAL/AUTO/MANUAL, état planifiée/en cours/interrompue/terminée, dates, cause, phase et résultat. Une prise en charge logique planifiée peut ne jamais démarrer (révocation, arrêt) ; la clôture l'indique comme non démarrée/abandonnée. Les compteurs et rapports distinguent les tentatives planifiées des prises en charge effectivement commencées. Une redélivrance est un événement technique ; elle ne consomme pas automatiquement une tentative métier. Les deux nouvelles tentatives automatiques après tentative initiale respectent les délais 5 s puis 30 s. Après épuisement, état RETRY_WAIT et intervention manuelle ; la reprise manuelle autorisée réarme au plus deux nouvelles tentatives, sans réinitialiser l'historique global. Ne pas traiter une erreur de schéma durable comme une simple boucle de retries ; restaurer les préconditions originales ou clôturer définitivement et préparer une autre révision.

Proposition DM-07 : distinguer dans l'attente `AUTO_SCHEDULED`, `MANUAL_REQUIRED` et `RESOLUTION_REQUIRED` (motif/mode, pas statut public). Le compteur automatique appartient au cycle de reprise, non au message AMQP. Les conditions de classement des erreurs, la génération d'autorité et la durée des baux seront précisées dans les contrats d'architecture. L'arrêt demandé pendant une attente neutralise toute reprise métier planifiée mais permet la résolution en lecture ou d'une transaction déjà engagée ; la reprise d'un lot annulé uniquement pour continuer la migration est interdite après arrêt.

## 9. Lots, preuve d'écriture et checkpoint

`ExecutionBatch` : identité `(executionId, batchNumber)`, `BatchRange`, état de traitement, référence de la tentative active, résultats et preuves durables. Pour N lignes et une taille B, les lots sont numérotés à partir de 1, intervalle `[(k−1)×B+1, min(k×B,N)]`. N=0 implique zéro lot. Les frontières ne changent pas lors d'une reprise ; elles sont indépendantes de la quantité de lignes rejetées.

| État logique proposé du lot | Sens                                                                                                                                                                           |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `NOT_STARTED`               | Lot prévu, aucun engagement de traitement.                                                                                                                                     |
| `CHECKING`                  | Contrôles et comparaisons, sans autorisation implicite d'écrire.                                                                                                               |
| `WRITE_ENGAGED`             | Écriture autorisée ; la transaction peut ne pas avoir encore été ouverte ou commitée.                                                                                          |
| `UNCERTAIN`                 | Effets possibles non établis ; résolution obligatoire avant poursuite.                                                                                                         |
| `RESOLVED`                  | Résultat du lot suffisamment établi pour la progression (commit attribué, conformité constatée ou lot sans écriture) ; ne signifie pas que toutes les lignes ont été insérées. |
| `ROLLED_BACK`               | Annulation de transaction établie ; dispositions confirmées préservées, aucune insertion attribuée au lot annulé.                                                              |
| `ABANDONED`                 | Aucun traitement métier supplémentaire autorisé après arrêt/clôture ; rapport des faits et incertitudes.                                                                       |

Transitions proposées (DM-07) : NOT_STARTED → CHECKING ; CHECKING → WRITE_ENGAGED / RESOLVED sans écriture / ABANDONED si aucun effet possible ; WRITE_ENGAGED → RESOLVED / ROLLED_BACK / UNCERTAIN ; UNCERTAIN → RESOLVED / ROLLED_BACK si preuve, ou ABANDONED avec incertitude conservée seulement après exclusion des effets tardifs et décision de clôture ; CHECKING → NOT_STARTED en cas d'interruption sans écriture prouvée, ROLLED_BACK → CHECKING uniquement si reprise autorisée, seuil non dépassé et absence d'arrêt. Une résolution définitive n'est jamais réouverte pour réécrire. Un échec pendant CHECKING sans preuve d'absence d'effet ne doit pas être traité comme un simple reset. Les changements d'état de lot ne se déduisent pas d'un ack RabbitMQ.

`WriteEvidence` représente un fait durable concernant les effets et l'attribution : périmètre (lot, tentative, références de lignes ou résumé vérifiable), nature, instant, origine, statut de vérification. La preuve peut établir un commit attribuable, une annulation, une présence conforme sans attribution, ou laisser un résultat incertain. Une présence après perte de confirmation ne suffit pas à déclarer une insertion effectuée par Synapsia. Le modèle ne prescrit pas de table de journal dans la cible : le compte métier reste SELECT/INSERT uniquement sur les tables déclarées ; aucun DDL ni ajout de privilèges. Le mécanisme de preuve réalisable doit être arrêté en architecture.

`Checkpoint` : objet-valeur de progression durable lié à l'exécution, frontière des lots résolus, référence de preuve et instant. Ne peut franchir un lot incertain ni annoncer des effets non persistés. Proposition DM-07 : progression contiguë en ordre source ; un lot annulé provoquant un échec terminal est rapporté, mais n'autorise pas une avancée qui donnerait l'impression d'un commit. La reprise repart du premier lot non résolu et commence par vérifier l'effet éventuel de ses tentatives antérieures.

**Seuil de rejets.** Le cumul porte sur les lignes distinctes confirmées rejetées à l'exécution. Il est séparé du rapport de simulation. Si le cumul dépasse N avant commit, annuler le lot entier, préserver les lots antérieurs et les rejets confirmés du lot annulé ; les lignes ayant passé les contrôles réellement effectués mais non écrites sont identifiées comme telles. Les anomalies de lots non démarrés restent prévisionnelles. Une erreur SQL non isolable annule le lot sans fabriquer de rejets par ligne. Un dépassement établi après commit n'autorise aucun rollback global. Le résultat d'un lot non résolu ne justifie pas le démarrage du suivant.

## 10. Dispositions, réconciliation et rapports

### 10.1 Une disposition par ligne et par exécution

`LineDisposition` : identité logique `(executionId, SourceRecordRef)` ; association au lot, catégorie courante établie, preuves/références, motifs, indicateurs, dernier événement. La catégorie peut être affinée au cours de l'exécution selon de nouvelles preuves, sans créer de seconde ligne de bilan. L'historique des faits pertinents est conservé. Une même ligne peut avoir plusieurs `RejectionReason` (code, champ, référence de règle et description sûre), mais une seule disposition. La clé métier et les valeurs brutes ne sont pas recopiées systématiquement dans les rejets ni l'audit.

| Catégorie            | Code                 | Garde de classement                                                                                                                                                  |
| -------------------- | -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Insérée confirmée    | `INSERTED_CONFIRMED` | Écriture durable et attribuable à l'exécution, preuve suffisante.                                                                                                    |
| Présente et conforme | `PRESENT_CONFORMING` | Valeurs mappées vérifiées ; pas d'insertion attribuable confirmée. Attribut d'incertitude d'origine si nécessaire.                                                   |
| Rejetée              | `REJECTED`           | Motif par ligne confirmé pendant l'exécution ; compter une seule fois même avec plusieurs motifs ou retries.                                                         |
| Ignorée              | `IGNORED`            | Réservée, toujours zéro au MVP.                                                                                                                                      |
| Non traitée          | `NOT_PROCESSED`      | Pas de disposition d'écriture établie et pas d'effet possible non résolu ; sous-indicateur `CHECKED_NOT_WRITTEN` si contrôles effectués établis mais pas d'écriture. |
| Résultat non établi  | `UNDETERMINED`       | Écriture possiblement effectuée, présence ou conformité non vérifiable ; ne pas présenter comme succès.                                                              |

Une ligne non commencée peut être comptabilisée implicitement dans l'intervalle de lot NON DÉMARRÉ plutôt qu'en créant un enregistrement physique par ligne. Le modèle exige une comptabilité logique exhaustive quand N est connu, pas un chargement de toutes les dispositions dans l'agrégat. Les résultats provisoires de lignes en transaction ne sont pas annoncés comme insertions confirmées. La résolution d'une incertitude peut affiner UNDETERMINED vers une catégorie prouvée, mais une insertion déjà confirmée n'est pas effacée par une divergence ultérieure : celle-ci constitue un écart de réconciliation séparé. Si la classification d'un rejet doit être corrigée sur la base de preuves nouvelles, conserver le motif et la correction, sans double comptage ; ne pas rouvrir silencieusement une décision de dépassement terminal (DM-08).

`ExecutionBalance` (objet-valeur) contient les six compteurs disjoints et `sourceCountKnown`, `sourceCount`, `distinctReadCount`, `checkedNotWrittenCount`, nombre de lots et de tentatives. Si N connu :

`N = inserted + presentConforming + rejected + ignored + notProcessed + undetermined`

`0 ≤ checkedNotWrittenCount ≤ notProcessed` ; `ignored = 0` au MVP. Les anomalies prévues, tentatives de lecture et écarts de réconciliation ne s'additionnent pas au bilan. Si N inconnu, le rapport est explicitement incomplet. Le taux de progression ne vaut pas taux de conformité ; pour N=0, afficher un état sans division par zéro.

### 10.2 Réconciliation comme observation distincte

`Reconciliation` : `reconciliationId`, `executionId`, type initiale/complémentaire, instant, couverture, référence aux règles et preuves utilisées, contrôles, résultat et écarts. La comparaison porte sur les valeurs mappées par clé avec les règles typées de la révision. Elle ne modifie aucune donnée cible ni ne prétend vérifier les colonnes hors mapping. Chaque `ReconciliationFinding` identifie une référence de ligne ou un périmètre, code de contrôle, résultat vérifié/conforme, divergent, non vérifiable ou hors périmètre, et description sûre. L'attribution d'une insertion et la conformité à un instant donné sont deux faits distincts.

`ExecutionReport` est la synthèse finale immuable de l'exécution, incluant la référence de la révision, de la simulation et de l'approbation, état terminal, raison de clôture, bilan, couverture, écarts, rejets, preuves ou limites, dates et versions. Un rapport partiel reste un rapport ; il ne doit pas être présenté comme complet. Une vérification complémentaire ultérieure produit un rapport ou observation supplémentaire lié au rapport initial sans le réécrire. Elle est en lecture seule, doit respecter la réservation, et ne peut réactiver une exécution terminale. Si les artefacts requis sont purgés ou la cible incompatible, la vérification est indisponible ou limitée explicitement. Les projections historiques distinguent le résultat initial de l'observation ultérieure.

### 10.3 Conclusion métier proposée (DM-08)

Plutôt qu'un second automate combinatoire, dériver une synthèse à partir du bilan, de la réconciliation et de la raison de clôture. Le rapport conserve les dimensions indépendantes (complet/partiel, écriture attribuée ou non, rejets, écarts, incertitudes) ; les libellés de synthèse suivants sont proposés avec ordre de priorité décroissant :

| Condition                                                                                                                  | Libellé principal                                                                                                              |
| -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Écriture/résultat ou couverture non vérifiable sur un périmètre requis                                                     | Résultat non établi / vérification incomplète                                                                                  |
| Divergence de réconciliation constatée, sans incertitude prioritaire                                                       | Écarts constatés                                                                                                               |
| Annulée avant écriture                                                                                                     | Annulée — aucune écriture métier                                                                                               |
| Arrêtée ou échouée                                                                                                         | Résultat partiel ou sans insertion, selon faits ; raison technique affichée séparément                                         |
| Terminée, bilan exhaustif, au moins un rejet, aucune incertitude ou divergence                                             | Terminée avec rejets                                                                                                           |
| Terminée, toutes lignes éligibles conformes, aucune insertion attribuée, aucun rejet, contrôles requis concluants          | Complet sans insertion confirmée (préciser « sans écriture » uniquement si absence d'écriture établie ; CSV vide = bilan zéro) |
| Terminée, bilan exhaustif, insertions attribuées et autres lignes conformes, aucun rejet ni écart/contrôle requis manquant | Complet et conforme                                                                                                            |

Une attribution incertaine reste visible même si les valeurs sont conformes. Les libellés « sans écriture » et « sans insertion confirmée » ne sont pas interchangeables. Des lignes non traitées hors périmètre d'une exécution arrêtée ne constituent pas automatiquement une incertitude d'écriture. Une absence de données pour N=0 n'empêche pas une clôture nominale. Les états techniques restent visibles même lorsque le libellé prioritaire est « résultat non établi ». Ces libellés n'introduisent pas de nouvelles dispositions dans les six catégories du MVP.

## 11. Audit, disponibilité des ressources et projections

### 11.1 Audit et conservation

`AuditEvent` : identifiant, organisation, projet si pertinent, identité de l'acteur ou composant, horodatage UTC, action, ressource et référence, résultat, raison éventuelle, corrélation. Les faits significatifs comprennent : création/archivage, import et modification de configuration, simulation, décision/refus/révocation, admission/refus, engagement d'écriture, transitions, résultats de lots, tentatives, arrêt, réconciliation, clôture, purge. Les changements de statut et leurs événements significatifs doivent rester cohérents même après redémarrage. L'audit ne contient ni secret, ni copie systématique de lignes, ni corps complet d'une requête. L'interface ordinaire ne modifie ni ne supprime les événements ; aucune inviolabilité absolue n'est revendiquée.

`ArtifactRef` représente la référence opaque d'un contenu de stockage (source, rapport, export ou intermédiaire), son type, son propriétaire, sa taille, son empreinte si requise, sa disponibilité et les dates pertinentes. L'identité de la ressource et la disponibilité de son contenu sont deux choses distinctes.

| État de disponibilité proposé | Signification                                                                           |
| ----------------------------- | --------------------------------------------------------------------------------------- |
| `AVAILABLE`                   | Contenu accessible, dont l'intégrité est vérifiée à l'usage lorsque nécessaire.         |
| `UNAVAILABLE`                 | Contenu manquant, inaccessible ou intégrité non établie ; opération dépendante bloquée. |
| `PURGED`                      | Suppression autorisée et tracée ; référence historique conservée.                       |

Une erreur temporaire de lecture ne prouve pas une suppression ; un contenu altéré n'est jamais utilisé. Le retour de la disponibilité n'est admissible que pour le contenu exact et contrôlé (p. ex. après restauration autorisée) ; un fichier de substitution exige une nouvelle version. Une purge explicitement décidée n'est pas annulée silencieusement par la restauration d'une ancienne sauvegarde dans l'environnement courant.

`RetentionPolicy` est une politique de domaine, pas une suppression en cascade : appliquer MP-08 (30 jours d'inactivité pour sources/intermédiaires, 30 jours après clôture pour rapports/exports stockés), protéger les références nécessaires à une exécution active/reprenable ou à une vérification en cours, conserver les métadonnées historiques, l'audit et l'identité des demandes pour la vie de l'environnement. Pour un rapport de simulation non associé à une exécution, proposition : la clôture de la simulation constitue le point de départ de sa durée de conservation ; ne pas supprimer un rapport encore nécessaire à une approbation exécutable sans rendre cette dernière non éligible. Une référence non consommée seule n'empêche pas la purge à durée indéfinie. Le choix de protection exacte du rapport approuvable reste DM-09 ; une perte de rapport nécessaire n'est jamais compensée par l'invention d'une preuve. Les protections sont revérifiées lors de la purge ; une course entre acquisition d'une référence d'usage et suppression doit être maîtrisée.

Les règles de conservation des sauvegardes sont distinctes et suivent la proposition ENF-065 de `NON_FUNCTIONAL_REQUIREMENTS.md` v0.2 corrigée, sous réserve de validation. Le modèle métier n'introduit pas de nouvelle fréquence, quota ou durée de sauvegarde. Restaurer un environnement de démonstration isolé implique de vérifier l'ensemble des références, l'état des exécutions, les demandes historiques et la cohérence avec la cible restaurée ; un historique divergent n'autorise pas de reprise automatique. Aucune restauration ne doit déclencher par elle-même une nouvelle migration.

### 11.2 Projections de suivi

- `ExecutionSummary` : identifiants, état, phase, cause, bilan durable, dernière progression, état de la demande d'arrêt et horodatage de la dernière donnée persistée. Afficher l'indisponibilité ou l'ancienneté des données plutôt que de présenter un cache obsolète comme actuel.
- `ProjectOverview` : historique de plans/révisions, dernières simulations, décisions et exécutions, disponibilité des artefacts ; peut indiquer une approbation non éligible sans changer son état historique.
- `ComponentHealth` : signal technique distinct du résultat de migration. La suspicion de perte de progression n'est pas un échec automatique ; les heartbeats et délais d'affichage sont des paramètres d'exploitation, non des états métier. La fréquence de rafraîchissement ne prouve pas le délai effectif entre un événement et sa visibilité. Les mesures de ce délai suivront les ENF corrigées.

Les projections sont reconstructibles ou vérifiables contre les faits durables. Un compteur métrique ou une trace OpenTelemetry ne remplace ni une disposition ni une preuve de commit. Les exports sont des représentations : JSON structuré, CSV de consultation protégé selon MP-08, sans valeurs brutes dans les rejets. Une représentation échappée pour tableur n'est jamais utilisée pour recalculer une clé, un mapping ou une empreinte de source.

## 12. Agrégats, responsabilités et frontières de cohérence

Les frontières proposées ci-dessous évitent un agrégat unique « projet » qui contiendrait toutes les lignes. Les enfants n'ont pas tous besoin d'être chargés ensemble ; les lots et dispositions sont persistés et consultés par périmètre borné. Les invariants impliquant plusieurs agrégats peuvent exiger une transaction interne commune ou une coordination explicitement conçue. L'usage du vocabulaire DDD n'impose pas de framework spécifique, d'Event Sourcing ni de CQRS complet.

| Racine ou ensemble de cohérence  | Objets maîtrisés                                               | Responsabilité principale                                                                 |
| -------------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| Organization                     | Identités et appartenance                                      | Interdire les références hors périmètre ; acteur local unique au MVP.                     |
| Project                          | Métadonnées, archivage                                         | Contrôler les nouvelles opérations sans effacement de l'historique.                       |
| FileAsset                        | FileVersion, disponibilité de contenu                          | Versionnement, identité immuable, protection de l'usage.                                  |
| TargetConnection                 | ConnectionRevision                                             | Identité logique versionnée et référence secrète autorisée.                               |
| MigrationPlan                    | Draft, identités des révisions                                 | Gérer l'édition et figer une configuration.                                               |
| MigrationRevision                | MappingDefinition, objets-valeurs                              | Préserver le contenu approuvable et ses références exactes.                               |
| Simulation                       | Contrôles et SimulationReport                                  | Établir la couverture et l'admissibilité de la simulation.                                |
| Approval                         | Décision, consommation, révocation                             | Autoriser au plus une exécution ; protéger la frontière d'écriture avec l'exécution.      |
| MigrationExecution               | État, intentions, tentatives, checkpoint, référence du rapport | Maîtriser l'avancement, les commandes et la clôture.                                      |
| ExecutionBatch                   | Dispositions et preuves du lot                                 | Établir les faits par lot ; pas de chargement global des lignes.                          |
| AdmissionRecord / ExecutionSlot  | Identité de demande et réservation                             | Admission atomique, exclusion globale ; coordination avec Approval et MigrationExecution. |
| Reconciliation / ExecutionReport | Vérifications, conclusions et instantané final                 | Distinguer preuves, incertitudes et rapport historique.                                   |

`SchemaObservation`, `ProfileRun` et `AuditEvent` sont des entités historiques autonomes ; elles ne sont pas modifiées à travers un agrégat de projet. Le classement physique des objets, la responsabilité d'accès à la persistance et les frontières transactionnelles précises sont à définir dans l'architecture. Les associations par identifiant ne dispensent jamais d'appliquer les gardes transverses.

### 12.1 Opérations atomiques attendues (niveau logique)

| Opération                                 | Faits qui doivent rester cohérents                                                                                                       |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Figer une révision                        | Contenu complet, références immuables et version attribuée ; aucune demi-révision approuvable.                                           |
| Admettre une exécution                    | Idempotence, approbation consommée, exécution et créneau ; demande durable à traiter, sans dépendre d'une publication immédiate réussie. |
| Révoquer / engager le premier lot         | Un seul résultat gagnant et interdiction d'écrire après révocation acceptée.                                                             |
| Demander l'arrêt / engager un lot suivant | Intention d'arrêt et autorisation d'engagement mutuellement cohérentes.                                                                  |
| Confirmer les faits d'un lot              | Dispositions, preuves et checkpoint cohérents dans l'état interne ; tenir compte des commit distants incertains.                         |
| Clôturer                                  | État terminal, rapport consolidé, audit pertinent et libération du créneau après exclusion des effets tardifs.                           |
| Purger / réserver l'usage d'un contenu    | Ne pas supprimer un contenu dont la protection d'usage a été acquise.                                                                    |

Ces opérations décrivent des obligations de cohérence, non une promesse de transaction SQL unique incluant une cible externe, le broker et le stockage objet. Le commit dans la cible ne rend pas atomiquement durable le checkpoint interne. La méthode de preuve, de réconciliation, de publication fiable et de protection contre les workers obsolètes devra être spécifiée et testée. Aucun ack, timestamp ou état de bail n'établit seul un commit métier.

### 12.2 Commandes métier principales

| Commande                                                  | Racine(s) concernée(s)                                       | Résultat ou refus attendu                                                                                       |
| --------------------------------------------------------- | ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------- |
| `CreateProject`, `ArchiveProject`                         | Project                                                      | Projet créé/archivé ou refus selon activités et propriétaire.                                                   |
| `ImportFileVersion`, `RegisterConnectionRevision`         | FileAsset, TargetConnection                                  | Nouvelle version, jamais remplacement mutable d'une référence approuvée.                                        |
| `UpdateDraft`, `FreezeRevision`                           | MigrationPlan, MigrationRevision                             | Nouvelle configuration immuable ou erreur de validation/concurrence.                                            |
| `RunSimulation`                                           | Simulation                                                   | Simulation identifiée ; rapport distinct et conclusion d'admissibilité.                                         |
| `ApproveSimulation`, `RefuseSimulation`, `RevokeApproval` | Approval, Simulation, éventuellement Execution               | Décision tracée ; refus si garde invalide ; révocation consommée coordonnée.                                    |
| `RequestExecution`                                        | AdmissionRecord, Approval, ExecutionSlot, MigrationExecution | Nouvelle exécution ou retour idempotent ; refus sans consommation si impossible.                                |
| `ClaimAttempt`, `EngageBatch`, `ResolveBatch`             | Execution, ExecutionBatch                                    | Autorisation de phase/lot, faits établis ou état incertain ; jamais d'écriture par une tentative non autorisée. |
| `RequestStop`, `RequestResume`, `CloseAsFailed`           | Execution                                                    | Intention durable, reprise contrôlée ou clôture sûre ; états terminaux non réactivés.                           |
| `FinalizeExecution`, `VerifyAgain`                        | Execution, Reconciliation, ExecutionReport                   | Clôture et rapport, ou observation complémentaire en lecture seule.                                             |
| `PurgeArtifact`                                           | Ressource, politique de conservation                         | Suppression tracée ou refus de protection active.                                                               |

Ces noms ne constituent pas une liste de routes ou de messages. Les commandes de gestion sont attribuées à l'acteur local ; les opérations de traitement à un composant autorisé. L'identifiant de ressource seul ne suffit pas à autoriser une commande. Les événements durables significatifs peuvent alimenter l'audit et la coordination, sans obligation de créer un bus d'événements métier généraliste.

Exemples d'événements : `RevisionFrozen`, `SimulationCompleted`, `ApprovalGranted`, `ApprovalConsumed`, `ApprovalRevoked`, `ExecutionAdmitted`, `FirstWriteEngaged`, `BatchResolved`, `BatchOutcomeUncertain`, `RejectionThresholdExceeded`, `StopRequested`, `RetryScheduled`, `ExecutionClosed`, `ArtifactPurged`. Chaque fait porte une référence stable et son contexte ; un message redélivré ne crée pas une deuxième occurrence métier. La stratégie d'identité des événements/outbox et les enveloppes d'échange sont réservées à l'architecture.

## 13. Invariants et traçabilité

Les invariants constituent des conditions à préserver par toute opération et à tester via les scénarios existants. Les contrôles négatifs sont aussi importants que les transitions nominales.

| ID     | Invariant logique                                                                                                                                                                           | Références de vérification                |
| ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------- |
| IDM-01 | Aucune association métier entre organisations distinctes ; acteur et ressources dans le périmètre autorisé.                                                                                 | EF-001/002, ENF-041/049, CA-11            |
| IDM-02 | Une révision figée ne change jamais de fichier, dialecte, destination, mapping, clé, seuil ni condition approuvée.                                                                          | EF-011/030/041/042, CA-03/17              |
| IDM-03 | La référence de suivi source est stable par version et dialecte ; la clé métier typée reste distincte.                                                                                      | EF-050, CA-02/17                          |
| IDM-04 | Toute ligne à clé valide participe à l'analyse globale des doublons ; chaque occurrence dupliquée est rejetée une seule fois dans le bilan.                                                 | QF-003, CA-02, SF-29                      |
| IDM-05 | Une approbation nécessite simulation exhaustive admissible ; dépassement prévisionnel ou contrôle bloquant non établi interdit l'approbation.                                               | EF-040/041, CA-09/13                      |
| IDM-06 | Une approbation consommée ne peut autoriser une seconde exécution indépendante ; même demande acceptée renvoie la même exécution.                                                           | EF-060, CA-06                             |
| IDM-07 | Le créneau global n'a qu'un propriétaire ; il subsiste jusqu'à clôture sûre, y compris pendant attente et réconciliation.                                                                   | MP-07, CA-06, ENF-028                     |
| IDM-08 | Révocation acceptée avant frontière ou clôture sans écriture implique zéro écriture métier ultérieure ; état terminal non réactivable.                                                      | EF-041, CA-14/16, SF-30/31, SM-03         |
| IDM-09 | L'arrêt interdit les lots suivants ; une résolution d'incertitude n'autorise pas une reprise métier.                                                                                        | EF-072, CA-08, SM-04                      |
| IDM-10 | Aucun UPDATE, DELETE ou DDL métier cible ; insertion si absente, conformité sans réécriture, divergence rejetée.                                                                            | EF-051, MP-02/03, CA-04, ENF-042          |
| IDM-11 | Les frontières de lots ne varient pas lors des reprises ; aucune progression au-delà d'un lot incertain.                                                                                    | EF-052/062/071, CA-05/07                  |
| IDM-12 | Une insertion confirmée exige une preuve d'effet durable et attribuable ; ni redélivrance ni présence seule ne suffit.                                                                      | EF-052/081, CA-05/10, SF-35               |
| IDM-13 | Le seuil compte des rejets confirmés distincts ; les prévisions restent séparées ; annulation du lot déclencheur avant commit.                                                              | EF-070, CA-09/15, D05                     |
| IDM-14 | Six catégories disjointes et exhaustives si N connu ; sous-compteurs et écarts hors somme ; ignorées = 0.                                                                                   | EF-081, CA-02/10/15/16, D03/D08           |
| IDM-15 | Toute transition terminale conserve un rapport consolidé et exclut une écriture tardive ; une observation ultérieure ne réécrit pas le rapport initial.                                     | EF-061/080/082, CA-05/08/10, ENF-028      |
| IDM-16 | Les ressources protégées ne peuvent être purgées ; historique et idempotence survivent à la purge ; aucun secret ou contenu brut indu dans les preuves exportées.                           | EF-090/100/101, CA-11/12, ENF-043/064/065 |
| IDM-17 | Les transformations sont déterministes dans les conditions fixées, typées, sans code libre, sans normalisation ni perte silencieuse ; simulation et exécution emploient la même sémantique. | EF-032/033, MP-02/03, CA-02/04, ENF-017   |

### 13.1 Exemples de cohérence à vérifier

| Situation                                            | Faits attendus                                                                                                                                                               |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Révocation pendant précontrôles (SF-30/31)           | Admission existante, approbation consommée puis révoquée, interdiction durable d'écrire, rapport zéro écriture et créneau libéré après clôture ; redélivrance sans effet.    |
| Perte de confirmation après commit (D06)             | Lot incertain, checkpoint non avancé ; contrôle de la cible, attribution seulement si prouvée, aucune duplication ; état non terminal tant qu'une résolution est nécessaire. |
| Dépassement du seuil (D05)                           | 99 insertions confirmées, 3 rejets, 98 contrôlées non écrites, 100 autres non traitées ; catégorie non traitées = 198 ; total 300 ; lot 2 annulé et aucun lot 3.             |
| CSV à en-tête seul (D08)                             | 0 lot, 0 insertion et bilan 0 ; approbation consommée ; révocation possible jusqu'à clôture atomique.                                                                        |
| Toutes les lignes conformes (D08)                    | Lots résolus en lecture seule, aucune frontière d'écriture franchie ; présence conforme, pas d'insertion.                                                                    |
| Arrêt suivi d'un crash (SM-04)                       | Intention d'arrêt durable ; attente de résolution possible ; pas de nouveau lot ; clôture terminale et rapport d'effets réels.                                               |
| Nouvelle version CSV (SF-32)                         | Nouvelle FileVersion ; ancienne version approuvée intacte utilisable ; aucune substitution automatique.                                                                      |
| Purge d'un fichier approuvé non consommé (CA-12)     | Référence conservée, fichier indisponible, admission refusée sans consommation ; pas de substitution.                                                                        |
| Rejeu d'une demande terminale après purge (CA-06/12) | Même executionId et résumé disponible ; pas de nouvelle consommation ; contenu détaillé signalé comme purgé.                                                                 |

Ces exemples ne remplacent ni les 19 critères d'acceptation du MVP ni les tests ENF. Ils spécifient ce que le modèle doit permettre d'exprimer et les assertions à vérifier indépendamment de la cible quand elles concernent ses effets.

## 14. Registre des propositions et questions d'architecture

Les principes déjà validés ne sont pas remis au vote. Les propositions suivantes précisent le modèle et doivent être arbitrées avant de le considérer stabilisé.

| ID    | Proposition à valider                                                                                                                                                                                                                      | Références                         |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------- |
| DM-01 | Propriété organisation/projet explicite ; pas de partage interprojets de fichiers/connexions au MVP ; refuser archivage en présence d'une exécution active/reprenable, préciser sort des simulations en cours.                             | EF-001/010, MP-09                  |
| DM-02 | Un brouillon mutable par plan, révisions immuables et mapping embarqué ; références versionnées des sémantiques de transformation.                                                                                                         | EF-030–033                         |
| DM-03 | Objets-valeurs typés, clés composites exactes, dialecte et référence logique figés ; prendre en compte les limites ENF-017 validées et leur versionnement.                                                                   | EF-050, MP-01–03, ENF-017          |
| DM-04 | Simulation indépendante, décision de refus conservée ; approbation distincte consommée une fois ; au plus une approbation par simulation et pas d'approbations GRANTED parallèles pour la même révision.                                   | EF-040–042, QF-005, MP-06          |
| DM-05 | AdmissionRecord et créneau global distincts des baux ; refus avant admission ne réserve pas la clé ; gérer exclusion avec lecture cible déjà en cours.                                                                                     | EF-060, MP-07                      |
| DM-06 | Machine à états §8 et dimensions indépendantes ; clôture sûre, révocation avant frontière/fin sans écriture ; priorité d'une cause définitive sur arrêt, révocation encore admissible avant clôture d'un arrêt sans engagement d'écriture. | EF-041/061/070–072, MP-04/06       |
| DM-07 | Lots et tentatives distincts, reprise par phase, checkpoint contigu et preuves d'effet ; pas de compteur de tentative dépendant d'une redélivrance ; résolution uniquement après arrêt.                                                    | EF-052/062/071/072, MP-05, ENF-028 |
| DM-08 | Disposition unique par ligne, motifs multiples ; rapport final immuable, observations ultérieures distinctes, synthèse métier dérivée et corrections tracées avant clôture.                                                                | EF-080–082, MP-08                  |
| DM-09 | Références d'artefacts persistantes, disponibilité distincte ; conservation/purge avec protection d'usage, début de rétention des rapports de simulation et effet sur l'éligibilité à confirmer.                                           | EF-090/101, ENF-064/065            |
| DM-10 | Agrégats logiques bornés, opérations de cohérence transverses, projections reconstruisibles ; aucun Event Sourcing/CQRS complet ni microservice supplémentaire imposé.                                                                     | ENF-017/061/070                    |

### 14.1 Questions à résoudre dans les prochains documents

| Sujet                                   | Attendu                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Architecture — admission et publication | Transaction interne d'admission, outbox, redélivrance, traitement de confirmation perdue et refus idempotent.                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Architecture — concurrence et fencing   | Réservation des workers, exclusion effective des écritures tardives jusque dans la cible, course arrêt/révocation, maintien du créneau et lectures concurrentes. Un bail interne expiré seul n'empêche pas un ancien worker d'écrire dans une base externe. Tester la suspension d'un worker après autorisation d'écrire, l'autorisation d'une reprise puis le réveil de l'ancien worker, en vérifiant les effets réels dans la cible. La solution doit respecter les droits et structures cible admis au MVP ; tout élargissement exige une décision de périmètre distincte. |
| Architecture — frontière de commit      | Preuve de commit attribuable, rapprochement cible/interne, checkpoint et traitement d'erreur SQL isolable ; respecter les droits SELECT/INSERT et l'absence de DDL cible. Ne pas inventer une garantie exactly-once.                                                                                                                                                                                                                                                                                                                                                          |
| Architecture — contrats                 | Enveloppes versionnées, valeurs exactes, catalogue et runtime, représentation canonique des signatures, validation aux deux frontières ; uniquement références d'exécution/configuration et métadonnées non sensibles dans les messages, jamais secret ni référence directe de secret.                                                                                                                                                                                                                                                                                        |
| Architecture — stockage et ressources   | Persistance bornée des lots/dispositions, analyse globale des doublons, quotas et expansion contrôlée, purge atomique avec protection d'usage, rapport et clôture en cas de panne de stockage.                                                                                                                                                                                                                                                                                                                                                                                |
| Architecture — reprise / MCO            | Timeouts, heartbeat, planification des tentatives, résolution des phases, restauration cohérente, état des composants et mesure du délai réel d'affichage selon ENF corrigées.                                                                                                                                                                                                                                                                                                                                                                                                |
| Tech stack / ADR                        | Versions des runtimes et bibliothèques, compatibilité SQL et Unicode, outils de migration de schéma interne ; justification des mécanismes retenus.                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Avant implémentation du catalogue       | Confirmer l'arbitrage ENF-017 / MP-03 et inscrire toute nouvelle restriction fonctionnelle dans le périmètre MVP et ses tests.                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Avant ouverture                         | Matrice complète des droits, identité authentifiée et appartenance, tests d'isolation effective, stratégie de sécurité, conservation et exploitation.                                                                                                                                                                                                                                                                                                                                                                                                                         |

## 15. Évolutions hors périmètre et suite de la conception

Le modèle conserve une place pour des sources relationnelles et des mappings multi-tables, mais n'introduit pas maintenant d'entités d'ordonnancement de dépendances, de résolution d'identifiants, de CDC, de planification de synchronisation ou de suggestions IA. Ces évolutions nécessiteront des modèles et règles supplémentaires, notamment sur les suppressions, les conflits, les politiques d'approbation et la cohérence des données. Le même vaut pour les rôles avancés et les organisations multiples : les rattachements ne constituent pas une qualification de sécurité.

La prochaine étape est `ARCHITECTURE.md`. Elle devra traduire les invariants en responsabilités techniques, interactions, transactions, contrats, politiques de reprise, persistance et preuve des écritures. Les points les plus sensibles sont les courses métier et les transactions entre systèmes indépendants ; la sécurité d'une solution ne se déduit pas de la seule cohérence d'un diagramme de domaine.

Le modèle sera considéré stabilisé lorsque les propositions DM-01–10 auront été examinées et les gardes/états jugés cohérents avec les scénarios validés. La validation du modèle ne vaut pas validation du logiciel, de ses performances ni de son exploitation en production.
