# Synapsia — Spécification fonctionnelle

**Version :** 1.0.1  
**Statut :** principes fonctionnels validés (QF-001 à QF-014) ; paramètres détaillés à spécifier  
**Document de référence :** `VISION.md` v0.2 (validé)  
**Langue :** français

**Révision 1.0.1 :** précisions de cohérence sur la révocation, les versions de fichiers, le seuil de rejets et la qualification des résultats ; les arbitrages QF-001 à QF-014 restent inchangés.

## 1. Objet et conventions

Ce document définit les comportements attendus de Synapsia, les parcours utilisateurs, les règles métier et la gestion des situations exceptionnelles. Il traduit la vision en exigences fonctionnelles vérifiables, sans imposer leur implémentation technique.

Synapsia permet de préparer, simuler, approuver, exécuter et contrôler des migrations de données entre systèmes hétérogènes, puis progressivement des flux de synchronisation. Les opérations sont configurables, déterministes, traçables et soumises à une maîtrise humaine.

Les exigences sont identifiées par `EF-xxx`. Les règles communes s'appliquent aux fonctionnalités concernées, y compris lorsqu'elles seront introduites ultérieurement.

| Marqueur | Signification |
| --- | --- |
| **MVP** | Fonctionnalité prévue pour le prototype local mono-organisation sur données synthétiques. |
| **Avant ouverture** | Exigence à satisfaire et vérifier avant partage du service, usage de données réelles ou accès externe, selon le contexte. |
| **Évolution** | Fonctionnalité envisagée, non requise pour le premier livrable. |
| **À préciser** | Paramètre, modalité ou détail non encore arrêté ; voir section 17. |

Les principes QF-001 à QF-014 ont été validés par le porteur du projet après revue de la v0.2, avec les limites et précisions de la section 17. Cette validation ne vaut ni validation des paramètres détaillés ni preuve d’implémentation ou de conformité. `MVP_SCOPE.md` précisera le périmètre définitif et les critères d'acceptation ; `NON_FUNCTIONAL_REQUIREMENTS.md` définira les objectifs chiffrés ; les choix d'implémentation seront décrits dans `DOMAIN_MODEL.md`, `ARCHITECTURE.md` et les ADR.

## 2. Périmètre fonctionnel

### 2.1 Premier parcours

Le MVP démontre une migration complète depuis un fichier CSV immuable vers une table PostgreSQL préexistante. Le premier incrément est limité à un fichier CSV et une table cible par migration ; chaque enregistrement source produit au plus un enregistrement cible (QF-009). La migration relationnelle de plusieurs tables, les dépendances et la traduction d'identifiants seront introduites ensuite.

Le parcours nominal est :

**Configurer → Profiler → Mapper → Simuler → Consulter le rapport → Approuver → Exécuter → Réconcilier → Consulter le rapport final.**

Le prototype est local, mono-organisation, réservé à des données synthétiques. La présence d'un modèle d'organisation n'autorise pas à le présenter comme un service multi-tenant prêt pour la production.

### 2.2 Capacités et frontières

| Capacité | Périmètre |
| --- | --- |
| Organisation, projets, fichiers et connexions | MVP, administration simplifiée |
| Import CSV et introspection d'une cible PostgreSQL | MVP |
| Profilage, mapping versionné, transformations déclaratives | MVP |
| Simulation, approbation explicite, contrôle préalable | MVP |
| Exécution par lots, suivi, rejets, arrêt contrôlé, reprise après incident | MVP |
| Réconciliation et rapport exportable | MVP |
| Authentification, autorisation, audit et isolation effectifs | Avant ouverture ; identité locale explicite et audit de base au MVP |
| Sources SQL Server et PostgreSQL, relations entre tables | Évolution |
| Synchronisation incrémentale unidirectionnelle planifiée | Évolution |
| Assistance IA au mapping et à l'analyse | Évolution |

Sont exclus du périmètre initial : modification des sources, création ou refonte automatique du schéma cible, exécution de SQL ou de code de transformation libre, synchronisation bidirectionnelle, retour arrière global automatique, correction interactive des rejets, mise en production chez un client et traitement de données réelles non autorisé.

## 3. Acteurs, droits et isolation

### EF-001 — Organisation et appartenance (MVP / Avant ouverture)

Toute ressource métier appartient à une organisation, directement ou par un rattachement non ambigu. Les projets, connexions, fichiers, mappings, révisions, simulations, approbations, exécutions, lots, rapports et événements d'audit ne peuvent être associés à des ressources d'une autre organisation.

Le prototype comporte une organisation de démonstration et un acteur local identifié. Ce dernier peut cumuler les responsabilités nécessaires au parcours. Les opérations d'approbation et d'exécution conservent une attribution explicite, même dans ce contexte simplifié ; une identité locale de démonstration n'est pas une authentification de production.

Avant ouverture, l'identité authentifiée et son appartenance effective à l'organisation doivent être vérifiées à chaque frontière : API, accès aux ressources, exécutions, fichiers, rapports et secrets. Un identifiant transmis par le client ne suffit jamais à établir une autorisation. Les contrôles doivent couvrir également les tâches de fond, les exports et les accès directs à des ressources par identifiant.

### EF-002 — Rôles et permissions (proposition ; MVP simplifié, Avant ouverture complet)

| Action | Admin organisation | Responsable projet | Ingénieur données | Approbateur | Lecteur / auditeur |
| --- | --- | --- | --- | --- | --- |
| Gérer les membres et rôles | Oui | Non | Non | Non | Non |
| Créer et archiver un projet | Oui | Oui | Non | Non | Non |
| Gérer les connexions et fichiers | Oui | Oui | Oui | Non | Non |
| Créer une révision, mapper, simuler | Oui | Oui | Oui | Non | Non |
| Approuver ou refuser | Selon permission | Selon permission | Non par défaut | Oui | Non |
| Lancer, arrêter ou reprendre | Oui | Oui | Oui | Non par défaut | Non |
| Consulter les rapports autorisés | Oui | Oui | Oui | Oui | Oui |
| Consulter l'audit autorisé | Oui | Selon permission | Selon permission | Selon permission | Oui |

Les droits restent limités à l'organisation et aux projets autorisés ; aucun rôle ne donne un accès implicite aux secrets en clair. Les rôles peuvent être cumulés. La séparation stricte entre préparateur et approbateur est une évolution configurable, non une exigence de double validation au MVP. Au MVP local, l'acteur de démonstration identifié réalise les actions permises par les restrictions du prototype (organisation unique, ressources de démonstration, préconditions métier et approbation explicite) ; les actions hors de ce périmètre sont refusées et les actions significatives tracées. La matrice ci-dessus reste une proposition (QF-013) ; elle ne constitue pas une garantie d'authentification ni d'isolation multi-organisation au MVP. Avant ouverture, les permissions complètes doivent être appliquées et testées à chaque frontière : le service refuse les actions non autorisées et journalise les événements de sécurité pertinents sans divulguer l'existence de ressources étrangères.

## 4. Projets, fichiers et connexions

### EF-010 — Gestion des projets (MVP)

L'utilisateur peut créer, consulter et modifier les métadonnées d'un projet (nom, description, organisation). Un projet regroupe les ressources nécessaires à un ensemble de migrations.

L'archivage empêche de nouvelles exécutions et ne supprime pas implicitement l'historique. Une ressource référencée par une exécution active ne peut être supprimée. Les politiques de purge et la durée de conservation sont décrites en section 13.

### EF-011 — Import et identification d'un CSV (MVP)

L'utilisateur importe un fichier, choisit ou confirme son encodage, son séparateur, la présence d'en-têtes et les conventions de lecture prises en charge. La plateforme fournit un aperçu limité, indique les erreurs de structure et ne présume pas qu'une détection automatique est correcte.

Un import accepté crée une version de fichier identifiée par une référence stable et une empreinte de contenu. Remplacer un fichier crée une nouvelle version ; une exécution ne lit jamais un fichier mutable sélectionné seulement par son nom. L'intégrité de la version référencée est contrôlée avant traitement et reprise. L'import d'une nouvelle version ne rend pas à lui seul la version approuvée invalide : celle-ci reste utilisable tant qu'elle est disponible, intacte et lisible. Si la version référencée est absente, altérée ou illisible, l'opération est bloquée ; aucune substitution automatique n'est autorisée. Utiliser une autre version exige une nouvelle révision, simulation et approbation.

Les limites de taille, les encodages supportés et les dialectes CSV autorisés seront fixés dans `MVP_SCOPE.md` et les exigences non fonctionnelles. Les erreurs rendant impossible l'identification fiable des lignes (par exemple une structure CSV non interprétable) bloquent la préparation ; les erreurs de valeur dans des lignes lisibles peuvent devenir des rejets.

### EF-012 — Connexion à une destination (MVP)

L'utilisateur configure une connexion PostgreSQL, lui donne un nom et peut en tester la connectivité et les droits nécessaires. Le test ne doit pas effectuer d'écriture métier. Le résultat distingue au minimum une erreur de connexion, d'authentification, de permissions ou une cible incompatible lorsque le diagnostic est possible.

Les identifiants de connexion sensibles sont protégés, référencés et jamais restitués dans les rapports ou journaux. Le compte cible ne dispose que des privilèges nécessaires à la lecture des métadonnées et aux opérations d'écriture autorisées. Synapsia ne requiert pas de droit de création de tables pour le parcours initial.

Les modifications de destination (serveur logique, base, schéma, table ou périmètre) créent une nouvelle configuration à approuver. Une rotation de secret sans modification de l'identité et du périmètre de la cible peut être autorisée sans nouvelle approbation, après un contrôle de connexion.

### EF-013 — Découverte du schéma (MVP / Évolution)

La plateforme inspecte les colonnes accessibles de la table cible, leurs types, nullabilité, valeurs par défaut, contraintes d'unicité et autres contraintes pertinentes exposées par le connecteur. Elle signale les limites de l'inspection (par exemple des règles métier, déclencheurs ou dépendances non analysés).

L'utilisateur sélectionne la table et la clé cible utilisable. Les colonnes générées ou non insérables ne sont pas proposées comme champs librement écrits. Une colonne obligatoire sans valeur fournie ou défaut applicable bloque un mapping incompatible. Les informations découvertes sont datées et rattachées à la configuration.

Les futurs connecteurs de bases sources devront utiliser des accès en lecture seule et découvrir les métadonnées prises en charge. Les connexions REST nécessiteront des règles de pagination, authentification, quotas et erreurs spécifiques ; elles ne sont pas couvertes par le MVP.

## 5. Profilage des données

### EF-020 — Analyse et aperçu (MVP)

Pour le fichier sélectionné, Synapsia calcule un profil comportant au minimum : nombre de lignes analysées, valeurs manquantes, types ou formats observés, valeurs invalides selon les règles choisies, nombre de valeurs distinctes et doublons sur les clés sélectionnées.

Chaque résultat indique la version du fichier, les paramètres de lecture, les règles appliquées et si l'analyse est exhaustive ou échantillonnée. Un échantillon ne constitue pas une preuve d'unicité ou de qualité de l'ensemble des données. Les contrôles nécessaires à l'approbation doivent être exécutés sur le périmètre complet de la migration.

L'utilisateur peut consulter les anomalies et les références de lignes correspondantes, dans la limite de ses droits. Le profilage ne modifie ni le fichier ni la cible. Une nouvelle version de fichier ou un changement des paramètres de lecture rend les résultats antérieurs non applicables à la nouvelle révision.

### EF-021 — Règles qualité configurables (MVP / Évolution)

Le moteur prend en charge les règles structurelles nécessaires au mapping (champ requis, format, type, clé non nulle, unicité). Les règles métier complexes et la détection d'anomalies assistée par IA constituent des évolutions. Une anomalie ne doit jamais être corrigée silencieusement : une correction est une transformation déclarée ou une décision explicite.

## 6. Plans, mappings et transformations

### EF-030 — Plan et révision (MVP)

Un plan de migration représente une opération métier configurable. Une révision identifie une configuration précise du plan : version de la source, destination, mapping, transformations, clé d'identification, stratégie d'écriture, politique de rejets et conditions d'exécution ayant une incidence sur les données ou les risques.

Un brouillon peut être modifié. Au moment de la simulation soumise à approbation, son contenu est figé dans une révision identifiable et immuable. Toute modification de ce contenu crée un nouveau brouillon ou une nouvelle révision. Les révisions déjà utilisées restent consultables ; leur configuration ne peut pas être écrasée. Les rapports et approbations référencent la révision exacte. L'immutabilité concerne son contenu, non les événements de cycle de vie qui lui sont associés.

Le mapping peut être versionné indépendamment ou avec la révision selon le futur modèle de domaine ; la révision doit dans tous les cas pointer vers des règles immuables.

### EF-031 — Mapping des champs (MVP)

L'utilisateur associe les champs source aux colonnes cibles autorisées et choisit les valeurs constantes, valeurs par défaut explicites et transformations prises en charge. Il peut déclarer des champs source non utilisés ; ces omissions doivent être visibles. Les colonnes obligatoires, les types, les clés et les conflits de correspondance sont contrôlés avant simulation.

Pour le premier incrément, les mappings restent de type ligne vers ligne : une ligne source produit au maximum un enregistrement cible. Les jointures, agrégations, éclatements de lignes, migrations multi-tables et correspondances d'identifiants inter-tables sont reportés (QF-009). La clé cible peut être simple ou composite ; les règles d’identification validées figurent en section 8.

### EF-032 — Catalogue de transformations (MVP)

Les règles sont déclaratives, ordonnées, typées et versionnées. Le catalogue initial proposé comprend : suppression des espaces superflus, changement de casse, remplacement contrôlé, conversion de types, analyse de dates à format explicite, traitement des valeurs vides et application de valeurs par défaut explicites.

Chaque opération expose ses paramètres autorisés, ses types d'entrée et de sortie et son comportement en cas d'erreur. Le moteur distingue une valeur nulle d'une chaîne vide selon la configuration approuvée. Les règles dépendant de formats locaux (dates, décimales) doivent être explicites. Une conversion invalide ne doit pas entraîner une perte silencieuse de précision ou de données.

Les transformations ne peuvent exécuter du code libre, accéder au réseau ou déclencher d'effets externes. À entrées, règles et conditions équivalentes, elles produisent des résultats équivalents. Le périmètre exact des opérations et leur gestion de la précision seront définis dans `MVP_SCOPE.md`.

### EF-033 — Prévisualisation (MVP)

L'utilisateur peut afficher, pour un échantillon identifié, les valeurs avant et après transformation ainsi que les erreurs ou avertissements. La prévisualisation est informative : elle ne remplace ni la simulation exhaustive ni les contrôles d'exécution. Aucun enregistrement métier n'est écrit dans la cible.

## 7. Simulation et approbation

### EF-040 — Simulation (MVP)

La simulation exécute la lecture et les transformations sur la révision figée, sans modifier les données métier de la cible. Elle contrôle la compatibilité structurelle, la validité des règles, les clés, les conflits détectables et les valeurs rejetées. Elle produit un rapport avec compteurs, erreurs, avertissements, limites des vérifications et références de la source et de la cible inspectées.

La simulation préalable à l’approbation couvre l’intégralité du fichier (QF-005). Le rapport distingue, pour chaque contrôle pertinent, le périmètre effectivement analysé (intégralité du fichier ou sous-ensemble justifié), le résultat et les limites éventuelles de l'inspection de la cible. Les vérifications nécessitant réellement une écriture, ou les effets de contraintes et déclencheurs que le moteur ne sait pas anticiper, doivent être indiqués comme non vérifiés. Un contrôle bloquant impossible à établir ne doit pas être présenté comme satisfait. Une simulation n'est donc pas une garantie de succès.

Un échec technique ou une incompatibilité bloquante empêche l'approbation. Des rejets de données non bloquants peuvent être acceptés explicitement dans la limite de la politique à approuver (QF-010). Si le nombre de rejets distincts constatés lors de la simulation dépasse le seuil configuré, l’approbation est bloquée. Une modification du seuil nécessite une nouvelle révision et une nouvelle simulation. Les contrôles bloquants non établis restent bloquants. La simulation n'altère pas les enregistrements métiers, même temporairement ; les résultats et métadonnées internes peuvent être conservés.

### EF-041 — Approbation et refus (MVP)

L'acteur autorisé consulte le rapport de simulation, la source, la cible, la version du mapping, la clé, la stratégie d'écriture, les règles de rejet et les risques identifiés. Il approuve ou refuse explicitement la révision. L'approbation conserve l'identité de l'acteur, la date, la référence du rapport et celle de la configuration exacte ; un commentaire peut être renseigné.

Toute modification de la configuration approuvée ayant une incidence sur les données lues, transformées ou écrites, les conditions d'exécution ou les risques associés impose une nouvelle simulation et une nouvelle approbation. Sont notamment concernés le contenu du CSV, le dialecte de lecture, la destination, les règles de mapping, la clé, le mode d'écriture, les seuils de rejets et les paramètres de traitement susceptibles de modifier les garanties approuvées. Un changement purement descriptif du projet ne doit pas modifier la révision.

Une approbation autorise une seule exécution indépendante (QF-005). Une reprise après incident de cette même exécution ne consomme pas une nouvelle approbation tant que ses conditions restent valides. Une nouvelle exécution indépendante de la même révision requiert une nouvelle simulation et une nouvelle approbation, car la cible a pu évoluer. L'approbation peut être révoquée par un acteur autorisé avant l'engagement du premier lot en écriture, même si elle a déjà été consommée par une demande enregistrée, en file ou en cours de précontrôles. La consommation interdit une seconde exécution indépendante ; elle n'empêche pas la révocation avant cette frontière.

La frontière fonctionnelle est l'autorisation effective et atomiquement arbitrée d'engager le premier lot en écriture, avant toute écriture métier (et non la prise en charge du message, le début des précontrôles ou le commit). Si la révocation l'emporte, l'approbation est révoquée et l'exécution associée, le cas échéant, devient « Annulée avant écriture », état terminal sans écriture métier. Aucun message tardif ou redélivré ne peut la réactiver. Si l'engagement du premier lot l'emporte, la révocation n'est plus applicable à cette exécution ; l'acteur peut demander un arrêt selon EF-072. Le mécanisme de coordination et les transitions détaillées seront définis dans l'architecture et le modèle de domaine. Une approbation révoquée n'est pas réutilisable ; une nouvelle demande indépendante nécessite une nouvelle simulation et approbation.

### EF-042 — Contrôle préalable à l'exécution (MVP)

Avant toute écriture métier, y compris après un incident, Synapsia vérifie l'autorisation, la révision, l'approbation applicable, l'identité de la source et de la cible, l'intégrité du fichier et la compatibilité du schéma cible. La version de fichier approuvée est la seule utilisable ; une version plus récente disponible ne la remplace pas (EF-011). Avant l’engagement du premier lot, le moteur vérifie encore que la révocation n’a pas été acceptée et respecte la frontière définie par EF-041. Une modification des structures ou contraintes pertinentes par rapport au schéma approuvé bloque le démarrage ou la reprise. La reprise de la même exécution exige le rétablissement des préconditions de sa révision initiale, puis leur nouvelle vérification ; aucune substitution de révision n'est autorisée. Si une nouvelle révision est nécessaire, elle suit le parcours de simulation et d'approbation et donne lieu à une nouvelle exécution indépendante. Le résultat partiel de l'exécution précédente est conservé.

Même une modification de schéma apparemment compatible déclenche une nouvelle revue si elle affecte la signature pertinente (QF-008). La composition de cette signature reste à définir. Les contrôles de schéma n'empêchent pas une modification concurrente après vérification ; les erreurs détectées pendant l'écriture restent traitées et rapportées. Les écarts sur les données cibles sont évalués à l'exécution selon la stratégie approuvée.

## 8. Identification et politique d'écriture

Cette section formalise les décisions validées QF-001 à QF-003.

### EF-050 — Identité stable des lignes (MVP)

Chaque ligne CSV possède une référence technique stable composée de la version du fichier et de son numéro logique d'enregistrement (hors en-tête, selon les règles de lecture ; une ligne CSV peut occuper plusieurs lignes physiques). Cette référence sert au suivi des lots, aux rejets et à l'audit ; elle ne constitue pas à elle seule une clé métier dans la cible.

L'utilisateur choisit une clé métier issue des champs transformés, simple ou composite, correspondant à une contrainte d'unicité ou clé primaire réellement présente sur la table cible. La contrainte cible doit garantir l’unicité pour toutes les lignes concernées. Les index uniques partiels et les index d’expression sont exclus du MVP tant que leur compatibilité n’est pas démontrée. La clé doit être complète, non nulle, déterministe et unique parmi les enregistrements candidats du fichier. Les doublons sont contrôlés **après** transformation des clés et selon une sémantique compatible avec la cible. En cas de doublon source, rejeter l'ensemble des lignes portant cette clé, plutôt que choisir arbitrairement un gagnant. Une ligne dont la transformation de clé échoue est rejetée avec un motif de clé invalide et ne peut participer à la comparaison sur clé transformée lorsqu'aucune clé valide ne peut être établie. Une ligne dont la clé est valide mais dont une autre transformation échoue participe au contrôle de doublons ; les motifs multiples restent rattachés à une seule ligne rejetée. Cette règle de participation est retenue (QF-003). Une clé cible incompatible bloque la migration.

### EF-051 — Stratégie d'écriture initiale (MVP)

Pour réduire le risque du premier livrable, le MVP autorise uniquement l'insertion de lignes absentes et la reconnaissance de lignes déjà conformes. Aucune mise à jour destructive ni suppression de ligne cible au MVP. Les modes `UPDATE` et `UPSERT` configurables pourront être ajoutés ultérieurement après définition de la gestion des conflits et de la concurrence.

| Situation observée | Résultat attendu |
| --- | --- |
| Clé absente et valeurs valides | Insérer selon la transaction du lot. |
| Clé existante et valeurs mappées conformes | Classer « déjà présente / conforme », ne pas réécrire. |
| Clé existante et valeurs mappées différentes | Rejeter avec motif `TARGET_CONFLICT`, ne pas écraser. |
| Clé manquante, invalide ou dupliquée dans la source | Rejeter selon la règle correspondante. |
| Violation d'une contrainte cible ou erreur d'écriture | Isoler l'erreur ou annuler le lot selon la politique ; ne jamais annoncer une écriture non validée. |

La comparaison porte sur les colonnes effectivement mappées, selon une sémantique tenant compte des types, valeurs nulles et conversions prévues. Les colonnes non gérées par Synapsia ne sont pas comparées comme si elles étaient sous son contrôle. Les contraintes d'unicité effectives de la cible restent la dernière protection contre les insertions concurrentes ; une vérification d'existence seule ne suffit pas.

### EF-052 — Rejeu et résultat incertain (MVP)

Le moteur doit pouvoir rejouer un lot sans réinsérer une ligne déjà présente et conforme. Si une panne survient après validation d'une transaction cible mais avant confirmation dans Synapsia, la présence et les valeurs des lignes sont vérifiées avant de poursuivre.

Une ligne conforme n'est pas nécessairement une ligne écrite par Synapsia : elle pouvait préexister ou avoir été ajoutée par un autre acteur. Sans preuve d'attribution fiable, le rapport la classe comme présente conforme avec attribution incertaine ; il ne fabrique pas un compteur d'insertions confirmées. La reprise n'autorise aucune mise à jour implicite.

Pour la démonstration initiale, utiliser une cible de test dédiée, sans autre écrivain métier pendant la migration, et des tables sans effets secondaires externes. Les garanties en présence d'écritures concurrentes, déclencheurs non idempotents ou opérations non prises en charge ne sont pas présumées. Une écriture au résultat non vérifiable bloque le traitement concerné et nécessite une réconciliation ou une intervention explicite.

## 9. Exécutions, lots et suivi opérationnel

### EF-060 — Demande d'exécution (MVP)

Une demande autorisée crée une exécution persistante identifiée, rattachée à la révision et à l'approbation correspondantes. L'utilisateur obtient cet identifiant et peut suivre son état indépendamment de la session web. La demande peut attendre la disponibilité du moteur ; l'interface ne la présente pas comme démarrée avant sa prise en charge effective.

Une demande porte un identifiant d'idempotence rattaché à son organisation. Deux soumissions autorisées portant le même identifiant et les mêmes paramètres fonctionnels renvoient la même exécution, y compris si l'approbation a depuis été consommée ; cette consultation reste soumise aux droits applicables. La réutilisation du même identifiant avec des paramètres différents est refusée explicitement. Une demande indépendante possède un nouvel identifiant et reste soumise aux règles d'approbation (EF-041). La création de l'exécution et la consommation de l'approbation doivent résister aux soumissions concurrentes. Une demande répétée après révocation renvoie, si elle existe, la même exécution et son état terminal ; elle ne crée ni ne relance une exécution. La révocation et l'engagement du premier lot doivent être arbitrés sans permettre une écriture après une révocation acceptée (EF-041). La durée de conservation et le périmètre exact des identifiants seront précisés dans QF-005 et QF-014.

Une même exécution ne doit pas être traitée simultanément par plusieurs workers. Pour le prototype (QF-011), utiliser une cible de test dédiée, une identité explicite de la table (base, schéma, table dans le contexte de la cible déclarée) et empêcher les exécutions concurrentes Synapsia sur cette même cible déclarée. Ne pas présumer que des configurations de connexion différentes peuvent toujours être reconnues comme désignant la même table physique ; l'équivalence générale des connexions et la coordination avec des écrivains externes restent à concevoir. Les modalités de réservation et de coordination sont techniques et seront définies dans l’architecture, notamment l’acquisition et la libération de la réservation, la conduite à tenir en cas de panne ou de perte du worker et la protection contre une reprise concurrente.

### EF-061 — États (MVP)

Deux cycles de vie distincts sont suivis : celui de la révision et celui de l'exécution. Les noms ci-dessous constituent un vocabulaire fonctionnel proposé ; le modèle de domaine pourra préciser les états persistés et les transitions.

| Révision / validation | Signification |
| --- | --- |
| Brouillon | Configuration modifiable. |
| Simulation en cours | Révision figée en cours de vérification. |
| En attente d'approbation | Rapport disponible, vérifications bloquantes satisfaites. |
| Refusée / simulation non concluante | Une correction ou nouvelle simulation est requise selon la cause. |
| Approuvée | Configuration exacte autorisée sous conditions. |
| Révoquée / archivée | Non disponible pour une nouvelle exécution ; historique conservé. La révocation avant engagement du premier lot empêche aussi le démarrage de l’exécution déjà demandée (EF-041). |

| Exécution | Signification |
| --- | --- |
| En attente | Demande enregistrée, en attente de mise à disposition. |
| En file | Demande disponible pour traitement. |
| En cours | Précontrôles ou traitement en cours. |
| Attente de reprise | Incident récupérable ou potentiellement résoluble ; nouvelle tentative automatique ou intervention manuelle attendue. État non terminal. |
| Arrêt demandé | Plus aucun nouveau lot à démarrer après prise en compte de la demande. |
| Réconciliation | Contrôles de résultat en cours. |
| Terminée | Traitement et rapport final terminés ; résultat métier distinct. |
| Arrêtée | Arrêt volontaire finalisé ; résultats connus et éventuellement partiels conservés. État terminal. |
| Annulée avant écriture | Révocation acceptée avant engagement du premier lot ; aucune écriture métier. État terminal, non réactivable. |
| Échouée | Échec définitif (incident non récupérable, décision de clôture ou politique excluant toute reprise) ; écritures éventuellement partielles. État terminal. |

Le résultat métier peut être : complet sans rejets ni écarts inexpliqués ; terminé avec rejets ou omissions ; partiel ; non vérifié ou présentant des écarts inexpliqués. Un état technique « Terminée » ne signifie pas automatiquement que toutes les lignes ont été correctement migrées. Un rapport indisponible ou une réconciliation échouée ne doit pas être assimilé à un succès. Les états finaux et les changements associés sont consultables dans l'historique. Une exécution « Annulée avant écriture » n’est pas reprenable ; son rapport indique le motif de révocation et l’absence d’écriture métier, sans présenter les résultats prévisionnels de simulation comme des résultats d’exécution. Une exécution « Échouée » ne peut pas revenir à un état actif ; la consultation ou une vérification complémentaire de ses résultats ne constitue pas une reprise des écritures. Lorsque la reprise reste possible, l'exécution demeure en « Attente de reprise » ; elle peut retourner en file ou en cours après vérification des préconditions, ou être clôturée définitivement si la reprise est abandonnée. Les transitions exactes, droits de clôture et conditions de reprise restent à consolider dans QF-014.

### EF-062 — Traitement par lots (MVP)

Les lignes sont parcourues suivant un ordre déterministe. Une exécution dispose d'une taille de lot définie et de frontières reproductibles ; les paramètres pertinents sont figés avec la révision. Chaque lot reçoit un identifiant stable et une plage de références de lignes.

La validation des écritures d'un lot est transactionnelle dans la cible. Un lot dont la transaction n'a pas été validée ne peut être annoncé comme écrit. Les rejets détectés avant écriture peuvent être exclus du lot selon la politique approuvée. Si une erreur SQL ne peut être isolée sûrement, le lot est annulé ; les autres lots déjà validés restent acquis. L'atomicité est locale à la cible, pas globale sur toute la migration ni sur la base interne.

Un checkpoint ne peut pas faire avancer le traitement au-delà de résultats établis comme durables. Le dernier lot confirmé, les lots en cours ou incertains et les lots non démarrés doivent être distinguables. Les rejets et compteurs doivent être résistants aux répétitions et ne pas augmenter artificiellement lors d'un retry.

### EF-063 — Progression et compteurs (MVP)

L'interface affiche au minimum l'état, la date de démarrage, le dernier événement utile, les lots traités et restant à traiter, le nombre de lignes lues, insérées confirmées, déjà présentes conformes, rejetées et ignorées, ainsi que les lignes ayant passé les contrôles effectués mais non écrites (sous-compteur « contrôlées non écrites »), les autres lignes non traitées et les résultats incertains. Lorsque le total est connu, une progression peut être calculée ; sinon elle est indéterminée.

Les compteurs de progression peuvent être provisoires et sont identifiés comme tels. Les tentatives de lecture et d'écriture ne sont pas assimilées à des enregistrements distincts traités. Les erreurs techniques et les rejets métier sont présentés séparément. Les événements portent un identifiant d'exécution commun, et si nécessaire un identifiant de lot.

## 10. Erreurs, reprises et arrêt contrôlé

### EF-070 — Classification des erreurs (MVP)

| Catégorie | Exemple | Comportement attendu |
| --- | --- | --- |
| Précondition non satisfaite | Fichier altéré, schéma incompatible, approbation invalide | Bloquer avant écriture. |
| Erreur métier sur une ligne | Format de date invalide, clé dupliquée, conflit de valeur | Rejet identifiable ; poursuite ou arrêt selon politique. |
| Incident temporaire | Connexion cible indisponible, interruption d'un worker | Nouvelle tentative limitée, avec reprise contrôlée. |
| Incident non récupérable | Permissions insuffisantes, configuration invalide | Échec explicite ; pas de répétition automatique inutile. |
| Résultat incertain | Perte de communication après commit possible | Vérifier la cible avant toute nouvelle écriture ; signaler l'incertitude. |

Le MVP accepte les rejets non bloquants après approbation explicite d’une politique « aucun rejet accepté » ou « au maximum N rejets distincts » (QF-010). Les mêmes lignes ne comptent qu’une fois. La simulation exhaustive bloque l’approbation si elle établit déjà un dépassement du seuil (EF-040). Les rejets de simulation constituent un résultat prévisionnel distinct du bilan d’exécution ; ils ne sont pas ajoutés automatiquement au compteur des rejets d’exécution au démarrage.

À l’exécution, le seuil cumulé porte sur les lignes distinctes dont le rejet est confirmé au fil du traitement, y compris dans le lot en cours et lors de l’écriture. Une ligne déjà identifiée en simulation puis confirmée à l’exécution, ou rencontrée de nouveau lors d’une tentative, ne compte qu’une fois dans le bilan d’exécution. Le seuil est évalué avant le commit du lot lorsque les rejets sont connus. Si le seuil est dépassé avant le commit, la transaction entière du lot déclencheur est annulée ; aucun nouveau lot ne démarre. Les écritures des lots précédemment validés sont conservées. Le rapport distingue les lignes rejetées, les lignes ayant passé les contrôles effectués mais non écrites, les autres lignes non traitées et les résultats incertains. Si l’isolation sûre d’une erreur SQL n’est pas possible, le lot est annulé et l’incident rapporté (EF-062), sans inventer de rejets unitaires. Si un dépassement n’est établi qu’après un commit, les écritures déjà validées ne sont pas annulées automatiquement. En cas de commit incertain, EF-052 s’applique avant toute conclusion. Les lots non démarrés ne sont pas assimilés automatiquement à des rejets d’exécution ; les anomalies déjà connues à leur sujet restent visibles dans les résultats prévisionnels. Le traitement et la présentation exacts des rejets déjà connus dans ces lots, sans double comptage ni assimilation indue à des résultats d’exécution, seront fixés dans `MVP_SCOPE.md`. Les valeurs de seuil et les modalités d’isolation des erreurs SQL seront précisées dans le périmètre du MVP et l’architecture.

### EF-071 — Reprise après incident (MVP)

Une nouvelle tentative récupère la même exécution, la même révision et les mêmes lots. Elle vérifie les préconditions, identifie le dernier checkpoint fiable et traite les lots incertains avant de poursuivre. Elle ne modifie pas silencieusement le mapping, le fichier, la cible ou la stratégie d'écriture. Les compteurs et rejets consolidés restent cohérents.

Les incidents temporaires peuvent faire l'objet de tentatives automatiques limitées. Après épuisement des tentatives, si une intervention peut encore résoudre l'incident et que la politique autorise une reprise, l'exécution reste en « Attente de reprise » ; le moteur rend la cause visible et conserve les informations de diagnostic et le résultat partiel. Une reprise manuelle de cette exécution après résolution de l’incident est autorisée sous réserve des préconditions et des droits. Un échec non récupérable ou une clôture définitive place l'exécution en « Échouée », sans reprise ultérieure des écritures de cette exécution. Les conditions exactes de passage à un état terminal restent à arbitrer dans QF-014.

Si les conditions approuvées ne sont plus valides, la reprise est bloquée. Seul le rétablissement et la vérification des préconditions de la révision initiale permettent de reprendre la même exécution (si elle n'est pas terminale). Si une nouvelle révision est nécessaire, une nouvelle simulation, une nouvelle approbation et une nouvelle exécution indépendante sont requises. Les écritures de l'exécution précédente doivent rester identifiables dans son rapport, sans supposer qu'elles seront annulées.

### EF-072 — Arrêt volontaire (MVP)

Un acteur autorisé peut demander l'arrêt d'une exécution non terminale. Avant l’engagement du premier lot, la révocation de l’approbation demeure possible selon EF-041 ; après cette frontière, la demande d’arrêt est le mécanisme applicable. Un arrêt demandé avant tout lot peut également aboutir à « Arrêtée » sans écriture ; la révocation acceptée aboutit spécifiquement à « Annulée avant écriture ». Si un lot est déjà engagé, il se termine normalement dans la mesure du possible (validation ou annulation de sa transaction) ; aucun nouveau lot n'est démarré après la prise en compte de la demande. Si aucun lot n'est engagé, l'exécution peut s'arrêter immédiatement. Un incident pendant l'arrêt ne doit pas faire croire que le lot a été validé ; le résultat incertain est signalé et contrôlé.

L'interface indique « arrêt demandé » tant que le traitement courant n'est pas résolu. Le rapport partiel précise les lots validés, annulés, incertains ou non démarrés, et les écritures connues. Les écritures déjà validées sont conservées. La demande répétée d'arrêt n'a pas d'effet supplémentaire.

La reprise de la même exécution après un arrêt volontaire est exclue du premier livrable (QF-004). Une nouvelle migration nécessite une nouvelle simulation et approbation ; elle doit respecter la politique de conflit et tenir compte des écritures déjà présentes. Ce choix ne limite pas la reprise après incident, qui reste une exigence du MVP. Aucun retour arrière global automatique n'est promis.

## 11. Réconciliation et rapports

### EF-080 — Réconciliation (MVP)

Après traitement complet, Synapsia contrôle les résultats selon la révision approuvée. Pour chaque ligne éligible, la clé et les valeurs mappées attendues sont comparées aux valeurs constatées dans la cible. Les contrôles distinguent une donnée absente, une valeur différente, une ligne conforme et une vérification impossible. La réconciliation ne modifie pas la cible et ne suppose pas une égalité brute entre les volumes globaux de deux systèmes.

Une réconciliation partielle est produite lorsque l'exécution échoue ou est arrêtée, dans la mesure où la cible reste accessible. Les lignes non traitées, dont celles ayant passé les contrôles effectués mais non écrites à la suite de l'annulation d'un lot, sont distinguées des lignes rejetées et des résultats incertains. Pour une annulation avant écriture par révocation, le rapport indique l’absence d’écriture et le périmètre non traité, sans transformer la simulation en résultat d’exécution. Si la cible est indisponible, le rapport indique les vérifications non effectuées et la possibilité de les relancer ; il ne transforme pas une absence de preuve en succès.

Les résultats doivent préciser le moment et le périmètre des vérifications ; un changement ultérieur dans la cible peut modifier leur validité. Pour des transformations relationnelles futures, les contrôles seront adaptés aux cardinalités et aux relations entre données.

### EF-081 — Comptabilité des lignes (MVP)

Pour le modèle initial une ligne vers au plus une ligne cible, les catégories de disposition finale sont mutuellement exclusives :

- insérée avec confirmation durable attribuable à l'exécution ;
- présente et conforme, sans insertion confirmée pour cette exécution : la présence et la conformité des valeurs mappées ont été constatées, mais l’origine de l’écriture peut rester incertaine après incident ;
- rejetée avec motif ;
- ignorée par une règle explicite approuvée (si ce mode est activé ; sinon compteur nul) ;
- non traitée, y compris les lignes ayant passé les contrôles effectués mais dont l’écriture n’a pas été effectuée ou dont la transaction a été annulée (sous-compteur « contrôlée non écrite » si établi ; ce libellé ne garantit pas la satisfaction de toutes les contraintes de la cible) ;
- résultat non établi : la présence ou la conformité elle-même n’a pas pu être vérifiée pour un résultat incertain ; cette catégorie n’est pas utilisée pour la seule incertitude sur l’attribution d’une écriture dont la présence et la conformité sont établies.

À l'issue de la consolidation, la somme de ces catégories doit correspondre au nombre de lignes source identifiées dans le périmètre de l'exécution. Si le fichier n'a pas pu être parcouru suffisamment pour établir ce nombre, le rapport indique que le bilan exhaustif n'est pas disponible. Le nombre de lignes lues, les tentatives et les opérations SQL ne sont pas des catégories additives de ce bilan. Les écarts détectés par réconciliation sont des constats distincts ; ils peuvent concerner une ligne insérée ou déjà présente.

Exemple fictif : pour 1 000 lignes source, 900 insertions confirmées, 70 lignes présentes conformes, 20 rejets et 10 omissions approuvées constituent un bilan de 1 000 lignes. Les 70 lignes conformes ne sont pas annoncées comme nouvellement insérées. Le rapport peut par ailleurs détecter un écart de valeur sur une ligne qui avait été confirmée à l'écriture.

### EF-082 — Rapports et rejets (MVP)

Le rapport de simulation et le rapport d'exécution sont distincts et liés à leur révision. Le rapport final contient au minimum : identifiants de plan, révision, exécution et source ; destination logique ; dates ; statut et résultat métier ; règles et stratégie utilisées ; compteurs consolidés ; résultats de lots ; anomalies ; résultats et limites de réconciliation ; références de l'approbation ; et indication des écritures partielles ou non confirmées.

Les rejets sont consultables et exportables dans un format structuré proposé CSV ou JSON (à préciser dans `MVP_SCOPE.md`). Chaque rejet possède une référence de ligne, un code de motif, le champ concerné lorsque pertinent et la version du mapping. Une valeur brute n'est conservée que si nécessaire et autorisée ; aucun secret ou donnée sensible inutile ne doit figurer dans l'export. Le rapport ne constitue pas une sauvegarde des données cibles. La correction interactive et le rejeu ciblé des rejets restent des évolutions.

## 12. Audit et supervision

### EF-090 — Historique et audit (MVP / Avant ouverture)

Synapsia conserve un historique des événements significatifs : création et archivage d'un projet, modifications de configuration, simulation, approbation/refus/révocation, demande d'exécution, transitions d'état, tentatives, arrêt, reprise et résultats de lots. Les événements associent l'identité de l'acteur ou du composant, l'organisation, la ressource, la date, l'action et son résultat.

L'audit permet de comprendre les décisions et les résultats des opérations ; il ne conserve pas systématiquement chaque valeur lue ou écrite. Les utilisateurs ordinaires ne peuvent modifier les événements enregistrés. Les modalités de protection, d'intégrité, de consultation, de conservation et de masquage de l'audit seront précisées dans les exigences non fonctionnelles et leur mise en œuvre vérifiée avant ouverture. Le prototype ne prétend pas disposer d'un journal certifié ou infalsifiable.

### EF-091 — Supervision technique et métier (MVP / Évolution)

L'utilisateur distingue la disponibilité des composants et le résultat des migrations. Une exécution techniquement terminée peut comporter des rejets ou une réconciliation non concluante. Le tableau de suivi affiche les exécutions actives, les échecs, les arrêts, les tentatives et les derniers événements ; un traitement sans progression récente peut être signalé comme nécessitant une vérification, sans être déclaré en échec sur cette seule base.

Les journaux et mesures permettent de corréler les opérations de l'API et du moteur à une même exécution. Les alertes externes, tableaux de bord avancés et engagements de service sont des évolutions ou exigences d'industrialisation.

## 13. Sécurité, fichiers et conservation

### EF-100 — Accès, secrets et données sensibles (MVP / Avant ouverture)

Le MVP reste local et réservé aux données synthétiques. Les secrets ne figurent ni dans les configurations exportées, ni dans les messages d'exécution, ni dans les journaux. Le service ne présente pas les mots de passe après leur saisie. Les comptes source sont limités à la lecture ; les comptes cible aux opérations approuvées. Les transformations ne disposent pas de capacités d'exécution arbitraire.

Avant ouverture : authentification réelle, autorisations métier, isolation vérifiée entre organisations, contrôle des connexions accessibles (y compris les destinations réseau), protection des secrets et des transferts, limitation des ressources importées, sécurité des fichiers et exports, audit et procédures de sauvegarde et restauration doivent être effectifs. Les conditions de traitement des données réelles et les obligations applicables doivent être examinées séparément ; aucune conformité réglementaire n'est présumée.

### EF-101 — Cycle de vie des fichiers (MVP / Avant ouverture)

Les fichiers importés, rapports et éventuels artefacts intermédiaires sont associés à leur organisation, projet et références d'exécution pertinentes. Leur accès est contrôlé et leur emplacement interne ne constitue pas un lien public. Les exports destinés à un tableur doivent être traités pour limiter l'interprétation de contenus non fiables comme formules. Le format retenu, la règle de protection et ses limites doivent être documentés et testés avant mise à disposition de l'export. Si cette protection modifie la représentation d'une valeur, l'utilisateur en est informé ; un export protégé pour consultation n'est pas présenté comme un fichier source fidèle prêt à être réimporté. Le choix de format et la règle exacte restent à arbitrer dans QF-012 et `MVP_SCOPE.md`.

Les durées de conservation doivent être configurées ou définies par une politique documentée. Une purge ne peut supprimer un fichier nécessaire à une exécution active ou à une reprise encore autorisée. Une fois la source purgée, toute opération nécessitant ce contenu doit être explicitement déclarée indisponible. Les métadonnées minimales et l'audit peuvent suivre des durées distinctes. Les valeurs de conservation et le traitement des sauvegardes restent à arbitrer (QF-007, QF-012).

## 14. Synchronisation et connecteurs futurs (Évolution)

Les exigences de cette section décrivent des orientations de conception, non des engagements du MVP. Elles seront revues lors de la spécification de ces évolutions, notamment les garanties des connecteurs, la politique d’approbation des flux planifiés et leurs règles de reprise.

### EF-110 — Migration relationnelle

Les connecteurs SQL Server et PostgreSQL sources devront découvrir les structures et lire les données sans modifier la source. Une migration multi-tables devra définir l'ordre de chargement, la traduction des identifiants, les relations, la gestion des références orphelines et la réconciliation relationnelle. Les cas de dépendances circulaires et de clés générées nécessitent une conception dédiée. La portée transactionnelle entre tables et systèmes devra être explicite.

### EF-111 — Synchronisation incrémentale unidirectionnelle

L'utilisateur définit une source faisant autorité pour le flux, une cible, un mapping, une planification et une stratégie de détection des modifications. Le moteur devra conserver un curseur ou autre référence de progression durable, gérer les chevauchements d'exécutions, les changements tardifs, les répétitions et les suppressions selon une politique approuvée. Les suppressions ne seront jamais propagées implicitement. Une exécution ne fait avancer le curseur qu'après traitement établi comme fiable selon les règles du flux.

Le choix entre date de modification, curseur et capture de changements dépendra des garanties du connecteur. Une simple date de modification n'est pas présumée suffisante pour détecter tous les changements ou suppressions. Les modifications du mapping et du schéma feront l'objet d'une nouvelle validation ; la politique de réapprobation des exécutions planifiées sera définie dans cette évolution.

## 15. Assistance par intelligence artificielle (Évolution)

### EF-120 — Suggestions contrôlées

L'IA peut proposer des correspondances entre schémas, des transformations issues du catalogue autorisé et des explications d'anomalies. Une suggestion est distincte du mapping exécutable. Elle doit être présentée avec ses hypothèses, ses limites et sa provenance lorsque disponible ; un score de confiance n'est pas une probabilité validée sans évaluation.

L'utilisateur peut accepter, modifier ou refuser la proposition. Une acceptation produit une configuration soumise aux mêmes validations, simulation et approbation que toute règle manuelle. L'IA n'exécute pas de SQL, de Python arbitraire ni de migration ; elle ne possède pas de droit direct d'écriture sur la cible. Le moteur reste utilisable sans service IA.

Les informations transmises au service IA doivent être minimisées et autorisées ; les secrets et données sensibles non nécessaires en sont exclus. Les résultats externes sont considérés comme non fiables jusqu'à validation structurelle et humaine. La qualité des suggestions sera évaluée sur des exemples de référence avant généralisation.

## 16. Scénarios fonctionnels de référence

Ces scénarios donnent une base de validation. Les jeux de données, volumes, seuils et procédures détaillés seront définis dans `MVP_SCOPE.md` et les plans de tests.

| ID | Situation | Résultat attendu |
| --- | --- | --- |
| SF-01 | CSV valide, cible existante vide, mapping approuvé | Insertion, réconciliation conforme, rapport complet. |
| SF-02 | CSV contenant des dates invalides et doublons de clés après normalisation | Anomalies visibles, rejets explicites, aucune sélection arbitraire d'un doublon. |
| SF-03 | Modification du mapping après simulation | Nouvelle révision ; approbation précédente non applicable. |
| SF-04 | Version approuvée du fichier absente, altérée ou illisible, ou schéma cible pertinent modifié avant lancement | Écriture bloquée ; rétablissement des préconditions ou nouvelle révision, simulation et approbation selon la cause. |
| SF-05 | Clé déjà présente avec valeurs conformes ou différentes | Respectivement omission d'écriture avec constat conforme, ou rejet ; aucun écrasement. |
| SF-06 | Worker interrompu avant validation d'un lot | Reprise du lot sans écriture partielle annoncée comme validée. |
| SF-07 | Panne après commit cible, avant checkpoint interne | Vérification puis rejeu sûr ; pas de doublon ; attribution incertaine signalée si nécessaire. |
| SF-08 | Demande d'exécution répétée ou tâche distribuée deux fois | Même identifiant d'idempotence et mêmes paramètres : même exécution ; paramètres différents : refus. Tâche redélivrée : pas d'effets supplémentaires sur la cible dans le périmètre testé. |
| SF-09 | Indisponibilité temporaire de la cible | Tentatives limitées ; attente de reprise si intervention possible, ou échec terminal si reprise exclue ; résultats connus et incertains distingués. |
| SF-10 | Arrêt pendant un lot | Lot engagé résolu, aucun nouveau lot, rapport partiel exact. |
| SF-11 | Dépassement du seuil de rejets | Annulation du lot déclencheur si dépassement avant commit ; aucun nouveau lot ; écritures des lots précédents conservées ; rejets et lignes ayant passé les contrôles effectués mais non écrites distingués. |
| SF-12 | Réconciliation non concluante ou cible indisponible | Résultat non vérifié ou avec écarts ; absence de faux succès. |
| SF-13 | Accès à une ressource d'une autre organisation | Refus sans divulgation ; test obligatoire avant ouverture multi-organisation. |
| SF-14 | Tentative de transformation libre ou export contenant un secret | Règle refusée ; secret non exposé. |
| SF-15 | Purge demandée d'un CSV référencé par une exécution active | Suppression bloquée selon politique de conservation. |
| SF-16 | Demande de relancer une migration arrêtée volontairement | Pas de reprise implicite ; nouveau parcours de simulation et approbation selon la règle MVP validée. |
| SF-17 | Suggestion IA invalide ou service indisponible (évolution) | Suggestion refusée ou indisponible ; moteur manuel toujours fonctionnel. |
| SF-18 | Tentatives épuisées, incident réparable puis résolu | Attente de reprise non terminale ; reprise de la même exécution après vérification des préconditions. |
| SF-19 | Schéma pertinent modifié entre incident et reprise | Reprise bloquée ; reprise uniquement après rétablissement des préconditions initiales, sinon nouvelle révision et exécution indépendante. |
| SF-20 | Demande de reprise d'une exécution définitivement échouée | Refus de la reprise des écritures ; historique et rapport consultables. |
| SF-21 | Action hors du périmètre du prototype local | Refus selon les restrictions locales ; attribution des actions significatives à l'acteur de démonstration. |
| SF-22 | Clé non transformable ou doublon après transformation | Rejet motivé de la clé invalide ; contrôle des doublons sur clés valides selon QF-003, sans double comptage. |
| SF-23 | Simulation exhaustive du CSV avec contrôle cible non réalisable | Périmètres et limites explicites ; aucun contrôle bloquant non établi n'est annoncé comme satisfait. |
| SF-24 | Export de rejet comportant une valeur interprétable comme formule | Protection conforme au format retenu ; modification éventuelle de représentation signalée ; aucune promesse de fidélité pour réimport. |
| SF-25 | Deux exécutions simultanées visant la même table déclarée du prototype | Une seule exécution active autorisée à écrire sur cette table selon QF-011 ; pas de garantie générale d'équivalence des connexions. |
| SF-26 | Simulation exhaustive établissant un nombre de rejets supérieur au seuil configuré | Approbation bloquée ; aucun lancement ; modification du seuil soumise à nouvelle révision et simulation. |
| SF-27 | Erreur SQL dont l’isolation dans le lot n’est pas sûre | Lot annulé ; incident rapporté ; aucune écriture non validée annoncée comme confirmée ; lots précédents conservés. |
| SF-28 | Clé cible fondée sur un index unique partiel ou d’expression dont la compatibilité n’est pas démontrée | Clé non admissible au MVP ; migration bloquée. |
| SF-29 | Doublon sur deux clés transformées valides dont une ligne a une autre valeur invalide | Les deux lignes sont rejetées ; tous les motifs pertinents restent associés à chaque ligne, sans double comptage. |
| SF-30 | Révocation après enregistrement de la demande, en file ou pendant les précontrôles, avant engagement du premier lot | Exécution « Annulée avant écriture », terminale ; aucune écriture métier, y compris après redélivrance ; demande idempotente renvoyant le même état. |
| SF-31 | Révocation concurrente de l'engagement du premier lot | Si la révocation est acceptée en premier, aucune écriture ; si le premier lot est engagé en premier, révocation non applicable et arrêt contrôlé disponible ; aucune ambiguïté sur le résultat de la demande. |
| SF-32 | Nouvelle version du CSV importée, version approuvée encore intacte et disponible | L'exécution conserve la version approuvée ; utiliser la nouvelle version exige nouvelle révision, simulation et approbation. |
| SF-33 | Rejet prévu en simulation, confirmé en exécution puis rencontré lors d'une reprise ; autres anomalies prévues dans des lots non démarrés | Le rejet confirmé n'est compté qu'une fois ; prévision et bilan réel restent distincts ; les lots non démarrés ne sont pas automatiquement comptés comme rejetés. |
| SF-34 | Lot annulé après contrôle local de certaines lignes, sans contrôle complet des contraintes cible | Ces lignes sont « contrôlées non écrites » si établi, sans affirmation de validité globale ; aucun compteur d'insertion indûment augmenté. |
| SF-35 | Après incident, ligne présente et conforme sans preuve d'attribution ; autre ligne dont la cible ne permet pas de vérifier le résultat | La première est présente et conforme, attribution incertaine ; la seconde reste en résultat non établi. |

## 17. Registre des décisions validées et précisions restantes

### 17.1 Décisions actées et conservées

| Décision | Conséquence |
| --- | --- |
| Premier parcours CSV → PostgreSQL sur données synthétiques | Prototype local mono-organisation. |
| Schéma cible préexistant ; sources non modifiées | Pas de création de tables ni de modification source par le moteur. |
| Règles déclaratives, révisions versionnées | Aucune exécution de code libre ; configuration approuvée figée. |
| Simulation puis approbation humaine explicite | Nouvelle approbation si changement affectant données, conditions ou risques. |
| Traitements par lots ; reprise après incident | Checkpoints, idempotence dans le périmètre vérifié et rapport de réconciliation. |
| Arrêt contrôlé | Terminer le lot courant si possible ; pas de retour arrière automatique global. |
| Préparation au multi-tenant | Rattachement des ressources dès le départ ; isolation effective avant ouverture. |
| IA assistive ; synchronisation unidirectionnelle en évolution | Aucun moteur IA autonome ni synchronisation bidirectionnelle initiale. |

### 17.2 Arbitrages validés après revue de la version 0.2

Les quatorze décisions suivantes sont validées pour le MVP, avec les limites expressément indiquées. Les identifiants sont conservés pour la traçabilité.

| Réf. | Sujet | Décision validée et limite |
| --- | --- | --- |
| QF-001 | Identité source | Référence technique version du fichier + numéro logique pour le suivi ; clé métier transformée pour la reconnaissance cible (§8). |
| QF-002 | Reconnaissance cible | Clé simple/composite non nulle adossée à une unicité effective couvrant les lignes concernées ; index partiels et d’expression exclus du MVP tant que leur compatibilité n’est pas démontrée (§8). |
| QF-003 | Conflits | Insertion si absente, constat si conforme, rejet si divergente ; toutes les lignes à clé transformable participent au contrôle de doublons même si une autre valeur est invalide ; toutes les lignes dupliquées sont rejetées, sans double comptage (§8). |
| QF-004 | Arrêt volontaire | Pas de reprise de la même exécution ; nouvelle simulation et approbation ; les lignes existantes sont évaluées selon la politique de conflit (§10). |
| QF-005 | Approbation | Une exécution indépendante par approbation, simulation de tout le CSV, limites cible signalées, demande idempotente ; reprise de la même exécution sous préconditions ; révocation possible jusqu’à l’engagement du premier lot, sans écriture si acceptée (§7, 9). |
| QF-006 | Réconciliation | Comparaison typée par clé, bilan disjoint exhaustif si le périmètre est connu, incertitudes et vérifications impossibles explicites (§11). |
| QF-007 | Audit | Métadonnées, résultats de lots et références plutôt que copie systématique ; conservation, masquage et protection à préciser (§11–13). |
| QF-008 | Évolution de schéma | Revue en cas de changement de signature pertinente ; reprise seulement si les préconditions de la révision initiale sont rétablies ; nouvelle révision = nouvelle exécution (§7, 10). |
| QF-009 | Cardinalité | Un CSV, une table PostgreSQL préexistante, au plus une ligne cible par ligne source ; relations reportées (§2, 6). |
| QF-010 | Seuil de rejets | Seuil explicite ; simulation bloquante en cas de dépassement constaté ; annulation intégrale du lot déclencheur si dépassement avant commit ; conservation des lots précédents et distinction des lignes ayant passé les contrôles effectués mais non écrites ; prévision de simulation séparée du cumul d’exécution ; erreur SQL non isolable = lot annulé et incident rapporté (§7, 10–11). |
| QF-011 | Concurrence (prototype uniquement) | Cible de test dédiée sans écrivain externe, exclusion des exécutions concurrentes sur la même table déclarée ; équivalence générale des connexions non garantie (§8–9). |
| QF-012 | Fichiers et conservation (principe) | Conservation et purge documentées ; protection des exports, signalement des changements de représentation ; paramètres détaillés à définir (§4, 11, 13). |
| QF-013 | Rôles (principe) | Acteur local identifié, restrictions et audit de base au MVP ; cinq rôles comme base de conception, matrice et contrôles effectifs à valider avant ouverture (§3). |
| QF-014 | États et transformations (principe) | Transformations déclaratives typées ; attente de reprise non terminale, échec définitif terminal ; catalogue et transitions détaillés à consolider (§6, 9–10). |

### 17.3 Paramètres et modalités encore à définir

La validation des principes n'arrête pas les paramètres ci-dessous. Les références QF sont conservées pour rattacher les précisions futures à leurs décisions d'origine.

| Référence | Point à préciser | Document ou étape de traitement |
| --- | --- | --- |
| QF-001 à QF-003, QF-006 | Types de clés et comparaisons pris en charge, jeux de données, cas limites et critères de réconciliation | MVP_SCOPE, DOMAIN_MODEL, tests |
| QF-005 | Périmètre et durée de conservation des identifiants d’idempotence, paramètres comparés, mécanisme atomique de consommation de l’approbation et arbitrage révocation / engagement du premier lot | MVP_SCOPE, DOMAIN_MODEL, ARCHITECTURE |
| QF-007, QF-012 | Durées de conservation, masquage, intégrité de l’audit, limites et dialectes CSV, formats et protection des exports, purge et sauvegardes | MVP_SCOPE, NON_FUNCTIONAL_REQUIREMENTS, avant ouverture |
| QF-008 | Composition et calcul de la signature pertinente du schéma cible, compatibilités prises en charge | MVP_SCOPE, ARCHITECTURE |
| QF-010 | Valeurs de seuil, taille des lots, traitement des rejets prévisionnels dans les lots non démarrés, classification et isolation sûre des erreurs SQL | MVP_SCOPE, NON_FUNCTIONAL_REQUIREMENTS, ARCHITECTURE |
| QF-011 | Acquisition, maintien et libération de la réservation de table ; panne du worker ; coordination et reprise sans concurrence | ARCHITECTURE, ADR, tests de résilience |
| QF-013 | Matrice détaillée des rôles et permissions, contrôle à chaque frontière, séparation des responsabilités | DOMAIN_MODEL, sécurité et validation avant ouverture |
| QF-014 | Catalogue exact, types et paramètres des transformations, états et transitions exhaustifs (dont annulation avant écriture), clôture, conditions de reprise, nombre et délais de tentatives | MVP_SCOPE, DOMAIN_MODEL, NON_FUNCTIONAL_REQUIREMENTS, ARCHITECTURE |

Les modalités futures (migrations relationnelles, synchronisation incrémentale, approbations planifiées, multi-tenant opérationnel et IA) restent hors périmètre du premier prototype. Les scénarios de référence ne constituent pas encore des résultats de tests. Les critères mesurables seront définis dans `MVP_SCOPE.md` et les plans de tests.

## 18. Suite de la conception

Sur la base de cette version fonctionnelle validée, `MVP_SCOPE.md` fixera les exigences retenues, les exclusions, les jeux de démonstration et les critères d'acceptation mesurables. `NON_FUNCTIONAL_REQUIREMENTS.md` précisera notamment volumétrie, performance, confidentialité, disponibilité, reprise et conservation. Le modèle de domaine et l'architecture détailleront ensuite les identités, contraintes, états, frontières transactionnelles, contrats d'échange et mécanismes de coordination.

Le succès de Synapsia repose sur la preuve d'une migration maîtrisée et reproductible, non sur la multiplication des connecteurs ou des technologies. Toute évolution doit préserver la lisibilité des résultats, la maîtrise humaine et les limites explicites des garanties offertes.
