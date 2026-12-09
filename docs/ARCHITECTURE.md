# Synapsia — Architecture du MVP

> **Transition proposée :** [ADR 0011](adr/0011-orientation-control-plane-dotnet.md) envisage ASP.NET Core/.NET 10 pour le Control Plane, avec EF Core/Npgsql et SQL explicite, sous réserve de qualification. Les références NestJS/Prisma ci-dessous sont historiques dans cette perspective. Les responsabilités et garanties restent inchangées. Le relais outbox et la récupération sont envisagés comme BackgroundService dans le processus API ; les appels externes restent hors des transactions internes longues.



**Version :** 0.2  
**Statut :** principes des ADR acceptés ; détails et qualification en cours. Aucune implémentation ni garantie de production revendiquée.  
**Périmètre :** prototype local, mono-organisation, données synthétiques ; un CSV vers une table PostgreSQL préexistante.

## 1. Objet et références

Ce document traduit les besoins en responsabilités techniques, interactions, frontières de cohérence et mécanismes de reprise. Il ne remplace ni les règles métier ni les critères d'acceptation.

Références : `VISION.md` v0.2 ; `FUNCTIONAL_SPECIFICATION.md` v1.0.1 ; `MVP_SCOPE.md` v0.2 ; `NON_FUNCTIONAL_REQUIREMENTS.md` v0.2 corrigée ; `DOMAIN_MODEL.md` v0.1 corrigé localement. Les principes NF-01 à NF-10 ont été globalement validés par la porteuse du projet ; les cibles chiffrées NF-03 et NF-05 restent provisoires jusqu'à leur revue après mesure. Les limites ENF-017 sont validées avec MP-03. Les corrections locales du modèle de domaine ne valent pas validation des propositions DM-01 à DM-10 : elles restent des hypothèses de travail pour cette architecture. Aucun résultat de test ou de mesure n'est revendiqué.

Les principes des ADR sont acceptés ; les mécanismes détaillés marqués **proposition** restent à préciser et à qualifier dans `docs/adr/`. Les exemples de contrats ne constituent pas encore une API publiée. Les délais précis, versions de bibliothèques et configurations de production restent à arrêter.

## 2. Décisions et contraintes de départ

- Application locale conteneurisée : React/TypeScript, API NestJS, workers Python, PostgreSQL interne, RabbitMQ et stockage local ; Docker Compose pour la démonstration.
- PostgreSQL cible séparé logiquement de la base interne ; table et données de test dédiées, sans écrivain externe durant l'exécution ou sa reprise.
- Une seule migration indépendante occupe le créneau global jusqu'à clôture sûre. Les simulations et prévisualisations ne lisent pas la cible réservée.
- Source immuable, transformations déclaratives, simulation exhaustive, approbation humaine, insertion non destructive, lots et rapport de réconciliation.
- L'architecture retenue n'utilise pas de transaction distribuée atomique entre la base cible, la base interne et RabbitMQ. Les effets incertains doivent rester explicites.
- Les exécutions, preuves et audit sont persistants ; les messages et métriques ne sont pas leur source de vérité.

## 3. Vue d'ensemble

```mermaid
flowchart LR
    U[Utilisateur local] --> UI[React / TypeScript]
    UI -->|REST| API[NestJS : pilotage et règles métier]
    API --> DB[(PostgreSQL interne)]
    API --> FS[(Stockage local : fichiers et rapports)]
    API --> SEC[Résolution locale des secrets]
    DB --> OUT[Relais outbox]
    OUT --> MQ[RabbitMQ]
    MQ --> W[Worker Python : profilage, simulation, migration]
    W -->|commandes internes contrôlées| API
    W --> FS
    W --> SEC
    W -->|SELECT / INSERT| T[(PostgreSQL cible de démonstration)]
```

Le diagramme montre des responsabilités logiques : le relais outbox et le service de récupération peuvent être des modules NestJS. Aucun accès du frontend au broker, à la base interne ou au worker n'est exposé. L'accès du worker à l'API utilise une identité technique dédiée en plus du réseau local. Le prototype suppose un hôte maîtrisé, sans authentification humaine de production.

### 3.2 Déploiement local proposé

```mermaid
flowchart TB
    HOST[Poste local : navigateur] -->|boucle locale| UI[Conteneur interface]
    HOST -->|API sur boucle locale| API[Conteneur NestJS : API, outbox, récupération]
    UI -->|API| API
    subgraph APP[Réseau applicatif interne proposé]
        API --> DB[(PostgreSQL interne : volume)]
        API --> MQ[RabbitMQ : volume]
        W[Worker Python] --> API
        W --> MQ
    end
    subgraph DATA[Réseau cible interne proposé]
        W --> T[(PostgreSQL cible de démonstration : volume)]
    end
    API --- FS[(Volume fichiers / artefacts)]
    W --- FS
    API -.-> SEC[Secrets locaux montés séparément]
    W -.-> SEC
```

Topologie indicative à traduire et tester dans Compose : seuls les ports nécessaires au navigateur sont publiés sur la boucle locale ; bases, broker et commandes internes ne sont pas exposés publiquement. Les comptes d'installation, internes, cible et identités de service sont distincts. Les réseaux ne remplacent pas l'authentification technique ; le worker rejoint uniquement les réseaux et volumes nécessaires. Les adresses effectives, montages, dépendances de disponibilité et sauvegardes seront documentés avec la configuration.

### 3.1 Responsabilités

| Composant               | Responsabilités                                                                                                                                                                                                                |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Interface               | Parcours utilisateur, affichage des révisions, risques, états, rapports et erreurs ; elle ne décide pas seule des autorisations ou transitions.                                                                                |
| API NestJS              | Projets, fichiers, connexions, révisions et approbations ; validation des commandes ; admission atomique, état durable, audit, réservation, publication de travaux via outbox et consultation.                                 |
| Service de récupération | Module NestJS proposé : surveiller l'outbox et les prises en charge abandonnées, programmer les reprises autorisées et signaler les interventions ; aucune autorisation d'écriture hors protocole de verrouillage.             |
| Worker Python           | Lecture CSV, profilage, transformations Polars, simulation, accès cible SQLAlchemy Core/Psycopg, traitement par lots et observations de réconciliation. Il demande les autorisations métier et rapporte ses résultats à l'API. |
| PostgreSQL interne      | Source de vérité des configurations, admissions, états, tentatives, lots, preuves, dispositions, rapports, audit et outbox. Prisma et ses migrations sont sous responsabilité de l'API.                                        |
| RabbitMQ                | Transport de demandes de travail ; livraison potentiellement répétée. Il ne détermine ni l'état métier ni la preuve d'un commit cible.                                                                                         |
| Stockage local          | Contenus CSV immuables, artefacts et exports ; références opaques, protection d'usage et purge coordonnée.                                                                                                                     |
| PostgreSQL cible        | Lecture des métadonnées et données pertinentes, insertion transactionnelle ; structure métier préexistante et compte restreint.                                                                                                |

**Proposition de propriété des données :** le worker ne modifie pas directement les tables internes Prisma. Il transmet à l'API des commandes internes idempotentes, validées et conditionnées par son autorité de traitement. Ce choix centralise les invariants et évite deux propriétaires du modèle interne ; les volumes et tailles de lots devront être mesurés. Les échanges de résultats volumineux peuvent utiliser un artefact référencé, validé et borné, jamais une requête ou un message sans limite.

## 4. Données et contrats

### 4.1 Persistance et identité

Les entités et invariants suivent `DOMAIN_MODEL.md` : organisation/projet, versions de fichier, connexion, révision, simulation, approbation, admission, exécution, tentative, lot, disposition, réconciliation et audit. Une disposition est unique par exécution et référence de ligne ; les plages non traitées peuvent être représentées de manière compacte. Les bilans sont vérifiables à partir des faits durables, et les lectures affichées peuvent être des projections reconstruites.

La révision associe l'empreinte du fichier, les paramètres CSV, le mapping, la clé, la cible, la signature pertinente, la politique d'écriture, le seuil, les frontières de lots et les versions de sémantique. Les références de ligne incluent la version du fichier, la révision ou ses paramètres de lecture et le numéro logique. Les identifiants ne constituent pas une autorisation.

Les signatures et empreintes exigent une représentation canonique, explicitement versionnée, avec ordre, encodage, types et traitement de null définis. La signature de schéma couvre les caractéristiques pertinentes décrites dans le MVP, sans secrets. Son calcul sera fixé et testé avant son utilisation ; une signature non calculable bloque le contrôle obligatoire. La vérification ne verrouille pas le schéma contre une modification externe.

### 4.2 Contrats externes et internes

- L'API utilisateur est documentée avec OpenAPI ; validation serveur et réponses d'erreur structurées. Les demandes d'exécution portent une clé d'idempotence et les références de révision et d'approbation.
- Les contrats de messages et commandes internes sont versionnés à partir de JSON Schema ; validation aux frontières TypeScript et Python, avec Pydantic côté Python et un validateur JSON Schema côté NestJS. Des exemples communs valides et invalides vérifient leur compatibilité.
- Une enveloppe de travail contient au minimum une version, un identifiant de message, un type, une référence d'exécution ou de simulation et une corrélation. Elle ne contient ni données CSV, ni valeurs secrètes, ni référence directe de secret.
- Les entiers hors plage sûre JavaScript et décimaux exacts ont une représentation textuelle typée dans les contrats ; dates civiles et nulls ont des formats explicites. Une valeur doit être validée avant toute conversion.
- Une commande de résultat porte l'identité de son opération, de l'exécution, de la tentative et du lot ainsi qu'une génération d'autorité ; ses répétitions identiques sont sans effet supplémentaire. Les résultats conflictuels sont refusés et signalés.

La compatibilité des versions, les tailles maximales et les règles de conservation des messages sont à définir dans les contrats. Les limites ENF-017 validées avec MP-03 s'appliquent aux transformations ; toute restriction supplémentaire doit être explicitement arbitrée.

## 5. Parcours de préparation et de validation

1. L'API reçoit le fichier dans un emplacement temporaire contrôlé, applique les limites de transport, calcule son empreinte et gère son cycle de vie. Le moteur Python est l'autorité unique pour interpréter le dialecte et valider la syntaxe, les limites de contenu et la sémantique CSV avant acceptation de la version immuable. Une interruption ne doit pas créer de version acceptée pointant vers un contenu partiel.
2. Le worker profile le fichier et inspecte la cible en lecture seule. La couverture, les paramètres et les limites sont enregistrés. Le mapping est validé et figé dans une révision.
3. Le worker simule toute la source avec le même catalogue et les mêmes règles que l'exécution : clés transformées, doublons globaux, rejets et conflits détectables. Aucun essai d'écriture métier, même annulé, n'est effectué.
4. Le rapport distingue contrôles vérifiés et impossibles, ainsi que prévisions et données effectives. La simulation et l'approbation font référence à la révision et au rapport exacts. Un contrôle bloquant non établi ou un dépassement prévisionnel du seuil empêche l'approbation.
5. Avant écriture ou reprise, le système revérifie fichier et empreinte, destination, schéma, autorisation et conditions applicables. Une nouvelle version de fichier ne remplace pas la version approuvée.

L'exclusion entre une simulation ou prévisualisation et la table réservée doit couvrir les lectures déjà en cours au moment de l'admission. **Proposition :** une réservation de lecture durable, coordonnée avec l'admission dans la base interne, refuse ou diffère l'admission tant que la lecture cible n'est pas terminée. La perte d'un lecteur et la preuve de sa fin doivent être traitées avant libération ; leur mécanisme est à préciser avec le verrou cible de la section 7.

## 6. Admission, outbox et transport

```mermaid
sequenceDiagram
    participant UI as Interface
    participant API as API
    participant DB as Base interne
    participant O as Relais outbox
    participant Q as RabbitMQ
    participant W as Worker
    UI->>API: Demande + clé d'idempotence
    API->>DB: Transaction : admission, approbation, créneau, exécution, audit, outbox
    DB-->>API: Commit
    API-->>UI: Identifiant d'exécution
    O->>DB: Lire événement à publier
    O->>Q: Publier avec confirmation
    Q-->>O: Confirmation ou résultat incertain
    Q->>W: Livraison, éventuellement répétée
    W->>API: Demander une prise en charge autorisée
    API->>DB: Vérifier état et attribuer tentative/génération
    API-->>W: Prise en charge durable enregistrée
    W->>Q: Acquitter après prise en charge durable
```

**Admission proposée :** dans une transaction interne, vérifier d'abord la clé d'idempotence. Une demande existante avec les mêmes paramètres renvoie la même exécution, même terminale ; des paramètres différents sont refusés. Pour une nouvelle demande, vérifier approbation et préconditions, réserver le créneau global, consommer l'approbation, créer l'exécution, l'audit et l'événement outbox. Une demande refusée avant admission ne consomme ni approbation ni créneau. Des contraintes d'unicité et verrous internes assurent la cohérence en cas de requêtes simultanées.

Le relais publie vers des exchanges et files durables, avec messages persistants, identifiant stable, confirmations éditeur et option `mandatory`. Il traite explicitement `basic.return` : une confirmation positive ne suffit pas à déclarer routé un message retourné. Il corrèle retours et confirmations avant de marquer l'événement publié ; une confirmation perdue ou un résultat incertain entraîne une republication contrôlée avec le même identifiant. La configuration des bindings et la réception par la file attendue sont vérifiées : `mandatory` établit seulement qu'au moins une file est atteinte. Les événements non routés restent visibles et récupérables, sans boucle rapide infinie.

**Protocole proposé :** le worker acquitte la livraison après qu'une prise en charge identifiable et durable a été enregistrée par l'API, sans attendre la fin de la migration. Les redélivrances sont dédupliquées ; une prise en charge existante ou terminale ne doit pas créer une tentative supplémentaire. L'acquittement ne prouve jamais un commit cible. La prise en charge enregistre au minimum travail, état, tentative, génération, phase et information de récupération nécessaires après crash.

Un `ExecutionRecoveryService`, module NestJS proposé, inspecte durablement les publications en attente, prises en charge abandonnées, échéances de reprise et situations nécessitant une intervention. Il reprogramme les travaux éligibles de manière idempotente et conserve l'arrêt demandé ; il ne transfère aucun droit d'écriture sur la seule expiration d'un heartbeat. Après acquittement puis crash, il retrouve le travail à partir de PostgreSQL interne. Une reprise ne devient effective qu'après le protocole cible de la section 7. Les crashs autour de l'enregistrement de prise en charge, de l'acquittement et de la republication doivent être testés.

Les messages invalides ou de version inconnue sont isolés avec diagnostic et sans boucle infinie. Une file de traitement des échecs et des tentatives limitées sont configurées ; les états et prochaines tentatives restent dans PostgreSQL interne. Pika doit maintenir ses échanges réseau pendant les traitements longs ; les opérations de connexion et d'acquittement respectent ses règles de thread.

## 7. Concurrence et protection des écritures

### 7.1 Créneau, autorité et frontière métier

Le créneau global est acquis à l'admission et ne disparaît ni à la perte d'un heartbeat ni à la fin du dernier lot. Il est libéré à la clôture atomique du rapport et de l'état terminal, après exclusion des effets tardifs. Une génération de prise en charge, associée à une tentative, permet à l'API de refuser les commandes de workers obsolètes. Un heartbeat manquant signale une suspicion, sans prouver que le worker est arrêté.

L'API arbitre de façon atomique : révocation contre engagement de la première écriture ; arrêt contre engagement du lot suivant ; clôture sans écriture contre révocation. Si la révocation gagne, aucune écriture ne peut être engagée. Si l'engagement gagne, seule une demande d'arrêt contrôlé reste possible. L'intention d'arrêt est durable ; après son acceptation, aucun nouveau lot métier ne démarre. Les opérations de résolution et de rapport restent possibles.

### 7.2 Proposition de verrou PostgreSQL cible

Un jeton ou bail interne ne protège pas à lui seul la base externe : un worker suspendu pourrait reprendre après expiration de son bail. Pour la cible PostgreSQL dédiée du MVP, la proposition est un **verrou consultatif PostgreSQL exclusif de session**, acquis sur une connexion cible dédiée avant toute autorisation d'engagement d'écriture. Tous les workers Synapsia visant la cible déclarée doivent suivre ce protocole. La clé de verrou est stable pour la cible déclarée, déterministe et sans secret ; sa construction et la gestion d'éventuelles collisions sont à spécifier.

1. Le worker acquiert le verrou sur la session cible, sans détenir de transaction interne en attente sur ce verrou.
2. Il fait vérifier par l'API, **après acquisition**, son autorité courante, l'exécution, l'arrêt et l'approbation ; l'API arbitre durablement l'engagement du lot avec les commandes concurrentes.
3. Les écritures et commits sont effectués sur cette même session cible, tant qu'elle conserve le verrou. Un worker qui perd la session ou la connexion cesse toute écriture ; il ne réutilise jamais l'autorisation précédente après reconnexion.
4. Avant toute nouvelle session ou reprise, le worker doit réacquérir le verrou et obtenir une nouvelle vérification d'autorité. Un remplaçant ne peut engager d'écriture tant que l'ancien conserve le verrou. Si une session reste bloquée ou son état est incertain, l'exécution reste non terminale et le créneau réservé jusqu'à résolution sûre.
5. La révocation gagnante avant la frontière rend toute autorisation ultérieure impossible. Après un engagement, l'arrêt empêche les nouveaux lots mais permet la résolution du lot engagé. La clôture ne libère le créneau qu'après exclusion des sessions encore capables d'écrire.

La demande de reprise et la suspicion de panne ne transfèrent pas, à elles seules, le droit d'écriture. Si l'ancien worker conserve sa session et une autorisation pour un lot déjà engagé, il peut encore produire les effets de ce lot ; le remplaçant attend le verrou, vérifie son autorité puis résout le lot précédent avant tout nouveau lot. La génération interne refuse les commandes obsolètes, le verrou empêche les écritures concurrentes entre participants et le contrôle atomique d'engagement applique l'arrêt. Après reprise effective, l'ancien worker ne doit plus pouvoir écrire.

La connexion physique qui détient le verrou reste dédiée et ne retourne pas à un pool pendant le protocole ; `NullPool` est une option à évaluer. La perte de session invalide les autorisations qui lui sont associées : aucune reconnexion transparente, réutilisation de connexion ou nouvelle transaction ne peut les restaurer implicitement. Si l'ancien verrou reste indéfiniment détenu, l'exécution est signalée comme bloquée et nécessite une intervention sûre ; un délai expiré ne permet pas de forcer une reprise concurrente.

Ce protocole est **coopératif** : il ne bloque pas un acteur externe qui n'utilise pas le verrou. Il dépend des garanties de session et de connexion du pilote, du traitement des pertes réseau et du respect de l'ordre acquisition → vérification → écriture. Une génération interne seule, un timeout ou une simple requête de vérification avant écriture ne constituent pas un fencing. Les opérations de lecture qui doivent être exclues par la réservation devront participer à une coordination compatible. Si le verrou ne peut être acquis ou si la fin d'une session n'est pas établie, privilégier l'attente ou l'intervention plutôt qu'une reprise concurrente.

**Preuve à obtenir avant validation :** suspendre un worker après autorisation d'écrire, tenter d'autoriser un remplaçant, puis réveiller l'ancien ; tester également perte/reconnexion de session, crash avant et après commit, arrêt et révocation. Vérifier les écritures réelles dans la cible. La solution doit fonctionner avec les droits et structures admis ; toute table auxiliaire cible ou tout privilège supplémentaire exige un arbitrage préalable. Les verrous consultatifs, leurs droits et leur comportement réel avec le pilote et le pool choisi doivent être vérifiés expérimentalement.

## 8. Traitement des lots, preuve et reprise

Les références de lignes et frontières de lots sont déterministes. **Stratégie proposée en deux passes :** une préparation globale lit le CSV immuable, transforme les clés, détecte les doublons sur l'ensemble du fichier et produit ou rend reconstructibles les faits nécessaires ; une exécution ordonnée relit ou exploite ces résultats pour transformer et valider les lignes, comparer la cible et écrire par lots. La simulation et l'exécution utilisent le même parseur, les mêmes versions de règles et la même sémantique. Les artefacts de travail sont bornés ou externalisés, protégés et récupérables ; l'analyse ne suppose pas que tout le fichier tient en mémoire. Polars, les décimaux exacts et les transformations expansives devront être évalués expérimentalement. Les limites ENF-017 validées s'appliquent.

Pour chaque lot : contrôles et détermination des rejets, acquisition du verrou cible et autorisation d'engagement si une écriture est nécessaire, transaction cible, insertion des seules clés absentes, puis établissement du résultat. Avant la transaction cible, l'API persiste l'intention d'écriture : exécution, lot, tentative, génération, révision et périmètre. Elle permet de retrouver une opération interrompue mais ne prouve aucun commit. Les résultats restent provisoires jusqu'à confirmation ; dispositions, preuves et checkpoint sont finalisés dans une transaction interne commune ou un protocole atomique équivalent si l'import des résultats est progressif.

Les lignes déjà présentes et conformes ne sont pas réécrites ; une divergence est un rejet. Les contraintes uniques de la cible protègent les clés, mais ne remplacent ni le protocole de coordination ni la comparaison des valeurs. Une erreur SQL n'est attribuée à une ligne que si son isolation et l'annulation de ses effets sont établies ; sinon le lot est annulé et l'incident signalé. Des `SAVEPOINT` peuvent être évalués pour isoler certaines erreurs attribuables ; leur usage par ligne n'est pas imposé et doit être mesuré, notamment avec les insertions groupées. Une perte de connexion ou une erreur technique ne doit pas être convertie en rejet unitaire supposé.

Avant commit, un dépassement du seuil de rejets distincts annule le lot déclencheur et arrête les lots suivants ; les commits précédents restent acquis. Les rejets constatés et les lignes contrôlées non écrites restent distingués. Les prévisions de simulation ne sont pas ajoutées au bilan réel. Le cas d'un dépassement établi après commit ne donne lieu à aucun retour arrière global.

### 8.1 Fenêtre entre commit cible et état interne

| Situation                                                               | Traitement                                                                                                                            |
| ----------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| Transaction cible annulée avec preuve                                   | Aucune insertion confirmée pour le lot ; reprise seulement si autorisée.                                                              |
| Commit confirmé et fait interne persisté                                | Dispositions et checkpoint cohérents ; le lot suivant peut être considéré.                                                            |
| Réponse de commit perdue ou worker interrompu avant persistance interne | Lot incertain ; empêcher toute progression et tout rejeu aveugle. Réacquérir le verrou et vérifier les clés et valeurs dans la cible. |
| Ligne présente et conforme sans preuve d'attribution                    | La classer présente et conforme avec origine incertaine ; ne pas l'annoncer comme insertion confirmée.                                |
| Effet impossible à vérifier                                             | Le conserver non établi ; bloquer l'écriture concernée et signaler la nécessité d'une résolution ou d'une clôture sûre.               |

La présence seule ne prouve pas l'auteur d'une insertion. La proposition ne crée pas de table de preuves dans la cible et ne garantit pas une attribution après perte de confirmation. Le checkpoint avance uniquement après persistance cohérente des faits établis et ne franchit pas un lot incertain. Les compteurs, rejets et motifs ne doivent pas augmenter lors d'une redélivrance.

Une reprise après incident utilise la même exécution, révision et source ; elle revérifie les préconditions, résout l'incertitude et reprend à la frontière sûre. Les délais et tentatives suivent les décisions MVP. Un arrêt accepté conserve son intention pendant les incidents : la reprise technique résout uniquement le lot engagé et le rapport, sans nouveau lot métier. Une nouvelle migration après arrêt exige une nouvelle simulation et approbation.

## 9. Réconciliation, rapport et clôture

Le worker compare par clé les valeurs mappées attendues aux valeurs observées, selon les types et la collation pris en charge. La réconciliation est datée, en lecture seule et limitée à son périmètre ; elle ne démontre pas la conformité des colonnes non mappées. Les constats de divergence sont distincts des dispositions d'écriture.

Le bilan comporte les six catégories du modèle et totalise les lignes identifiées lorsque le périmètre est connu ; les lignes contrôlées non écrites sont un sous-compteur des lignes non traitées. Les sous-compteurs, anomalies prévisionnelles et tentatives ne s'y additionnent pas. Si la cible est indisponible, le rapport signale les vérifications impossibles. Une vérification ultérieure crée une observation distincte et ne réécrit pas le rapport initial.

Pour une exécution ayant engagé des écritures, la clôture conserve ou acquiert le verrou cible, résout les lots incertains dans la mesure du possible, interdit durablement de nouvelles autorisations, puis consolide le rapport. Une transaction interne coordonne ensuite rapport métier durable, état terminal, audit et libération du créneau. Le verrou cible n'est relâché qu'après cette transaction ; aucune écriture ne peut intervenir après sa libération sur l'ancienne autorisation. Après une panne à cette frontière, vérifier l'état interne et acquérir le verrou avant d'autoriser une nouvelle écriture. Si les préconditions de clôture sûre ne sont pas établies, le créneau reste réservé.

Une exécution n'ayant jamais engagé d'écriture peut être clôturée sans attendre une cible indisponible si l'absence d'engagement est durablement établie, si aucune opération en vol ne peut encore écrire et si le rapport indique les vérifications impossibles. L'arbitrage avec une révocation ou une clôture concurrente reste atomique. Si le rapport ou une preuve nécessaire ne peut être persisté, aucune clôture nominale ni libération dangereuse n'est autorisée ; une clôture manuelle ne contourne pas cette condition. Le runbook décrit la récupération et la résolution d'une impasse.

Le rapport métier consolidé et ses faits historiques constituent la source de vérité dans PostgreSQL interne. Les exports JSON et CSV sont des artefacts générés selon les règles de protection du MVP. Un échec de génération d'export est un incident distinct et n'empêche pas la clôture si le rapport métier complet et les preuves nécessaires sont durablement enregistrés. La régénération utilise le rapport figé ou les faits historiques associés, jamais l'état courant de la cible ; elle ne réécrit pas le rapport initial et ne relance pas la migration.

## 10. Stockage, secrets et conservation

Le stockage local utilise un volume Compose non public, des noms générés et des références opaques. L'API et le worker vérifient les rattachements ; aucun chemin fourni librement par l'utilisateur ne détermine un accès disque. Le contenu d'une version n'est pas modifié en place. La publication d'un fichier et la mise à jour des métadonnées ne sont pas atomiques entre disque et base : fichiers temporaires, état d'import et nettoyage des orphelins doivent rendre une interruption détectable et récupérable.

La purge et l'acquisition d'une protection d'usage sont coordonnées dans l'état interne ; une suppression en échec reste traçable et ne doit pas produire de référence faussement disponible. La conservation suit MP-08 et les exigences approuvées. Les sauvegardes locales suivent ENF-065 : au maximum les deux dernières sauvegardes cohérentes de moins de 30 jours, avec protection temporaire d'une sauvegarde nécessaire à un exercice en cours et signalement si aucune sauvegarde récupérable ne reste après purge. La capture cohérente a lieu hors exécution ; la cible de fixture est sauvegardée séparément et la restauration isolée ne déclenche pas automatiquement de migration (ENF-030 à 032).

Les secrets sont hors dépôt et logs, conservés dans un mécanisme local restreint derrière une interface de résolution. L'API ne restitue pas les valeurs ; le worker obtient uniquement le secret nécessaire depuis le mécanisme autorisé. Les messages ne contiennent pas de référence directe de secret. Le mécanisme local exact, ses permissions sur l'hôte et la rotation sont à choisir et tester ; il ne constitue pas un coffre de production. Azure Blob Storage et Key Vault restent des adaptations ultérieures, avec leurs propres tests de cohérence et d'accès.

## 11. Exploitation et sécurité du prototype

Les ports de l'interface et de l'API sont liés à la boucle locale ; bases et broker ne sont pas publiés sur une interface externe. Les connexions cibles sont limitées aux instances de démonstration autorisées. Les comptes d'installation, internes et cible sont séparés ; le compte cible dispose des seuls droits nécessaires au scénario. Les identifiants SQL issus des métadonnées admissibles sont construits avec les mécanismes sûrs du pilote ; les valeurs sont paramétrées. Les entrées, fichiers et contrats sont validés côté serveur.

Le réseau Compose ne suffit pas à identifier un composant. Pour le prototype, une identité technique de service dédiée, protégée par un secret distinct, est proposée pour les commandes internes du worker. L'API vérifie cette identité, les permissions et la génération d'autorité propres à chaque commande. Le worker peut demander une prise en charge et transmettre progression et résultats autorisés ; il ne peut ni approuver une migration, ni modifier une révision figée, ni choisir ou renouveler lui-même sa génération. Le relais outbox publie uniquement les travaux persistés et le module de récupération ne contourne pas les gardes d'écriture. La gestion locale de ce secret et sa rotation restent à préciser et tester ; cette identité n'authentifie pas l'acteur humain local.

Logs structurés, audit persistant, métriques et traces sont distincts. Chaque exécution possède un identifiant de corrélation durable, transmis entre API et worker sans secret. OpenTelemetry instrumente au minimum admission, publication, lots, reprise et réconciliation ; un moyen local d'inspection est fourni sans imposer Prometheus ou Grafana. Les identifiants individuels ne sont pas des labels de métriques à cardinalité non bornée. Aucun contenu brut de ligne ni secret n'est journalisé par défaut.

La disponibilité de l'API, de la base interne, du broker et du worker est observable ; un heartbeat manquant indique une suspicion, pas une preuve de panne. Les états persistés restent consultables lorsque la cible est indisponible, si la base interne fonctionne. Les timeouts, délais de retry, rotation, capacité et mesures suivent les ENF une fois arbitrées. Le manque d'espace ou l'impossibilité de persister une preuve interdit une clôture nominale injustifiée.

Le prototype local ne qualifie pas le multi-tenant, le traitement de données réelles ou un déploiement client. Authentification, isolation, protection réseau et des données, sauvegardes et exploitation doivent être qualifiées avant ouverture conformément aux exigences de niveau A.

## 12. Vérification de l'architecture

| Preuve à produire                                                                                                                                                                     | Scénarios de référence               |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------ |
| Parcours complet, simulation sans écriture et valeurs vérifiées indépendamment                                                                                                        | CA-01, CA-13, D01                    |
| Doublons globaux, types, seuil et annulation du lot                                                                                                                                   | CA-02, CA-04, CA-09, D02, D04, D05   |
| Admission atomique, confirmation perdue, message confirmé mais non routé, redélivrance et clé idempotente                                                                             | CA-06, ENF-020/028                   |
| Crash avant commit, après commit et avant checkpoint ; attribution honnête                                                                                                            | CA-05, CA-10, D06                    |
| Crash après acquittement, deux demandes de reprise concurrentes, récupération durable et prise en charge unique                                                                       | CA-06/07, ENF-020/028, §6            |
| Worker suspendu puis réveillé après reprise effective ; perte/reconnexion cible et connexion verrouillée rendue au pool : aucune ancienne autorisation réutilisée ni écriture tardive | CA-06, ENF-028, protocole §7         |
| Révocation, arrêt, absence d'écriture et courses contrôlées par barrières                                                                                                             | CA-08, CA-14, CA-16, D07, D08, SM-04 |
| Import, stockage, purge, disque plein et secret sentinelle                                                                                                                            | CA-11, CA-12, CA-17, ENF-017/018/043 |
| Simulation déjà en cours lors de l'admission ; exclusion des accès incompatibles                                                                                                      | CA-06, ENF-006, §5                   |
| Panne pendant la clôture : rapport, état et créneau cohérents ; échec d'export puis régénération depuis le rapport figé                                                               | CA-10/12, ENF-018/028, §9            |
| Installation propre, restauration isolée et mesures de référence                                                                                                                      | CA-18/19, ENF-010–015, ENF-030–032   |

Les tests vérifient les données cibles indépendamment des états affichés. Les scénarios de course et de panne sont reproductibles ; les mesures et les cibles provisoires sont revues selon le processus ENF. Aucun test ne prouve l'absence universelle de panne ou de concurrence.

## 13. Décisions à arbitrer et ADR à produire

| ID    | Proposition / question                                                                                             | Conséquence et preuve                                                                                                                  |
| ----- | ------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| AR-01 | API propriétaire des états internes ; commandes internes idempotentes du worker                                    | Contrats, autorité technique et coût des échanges par lot à valider.                                                                   |
| AR-02 | Admission transactionnelle, outbox, acquittement après prise en charge durable et service de récupération          | Prouver atomicité interne, message non routé, confirmation perdue, crash après acquittement et récupération.                           |
| AR-03 | Créneau durable et verrou consultatif de session cible avec vérification d'autorité                                | Tester protocoles, droits, coupures, reconnexion, lecteurs concurrents et worker obsolète ; aucune garantie contre écrivains externes. |
| AR-04 | Intention d'écriture durable, finalisation interne atomique et résolution du commit incertain par inspection cible | Définir les preuves admissibles, évaluer les savepoints et les cas nécessitant intervention.                                           |
| AR-05 | Contrats JSON Schema versionnés, validation aux deux frontières, valeurs numériques exactes                        | Choisir les outils, formats, limites et règles de compatibilité.                                                                       |
| AR-06 | Stockage local immuable, rapport métier durable distinct des exports et gestion des états partiels et de la purge  | Tester interruptions, régénération d'export, protection d'usage, orphelins et restauration.                                            |
| AR-07 | Traitement borné en deux passes et interprétation CSV par Python                                                   | Appliquer ENF-017/MP-03 ; mesurer sur ER-01 sans restreindre silencieusement le périmètre.                                              |
| AR-08 | Identité technique dédiée au worker, permissions limitées, secrets locaux et observabilité                         | Définir configuration, privilèges, masquage et preuves locales.                                                                        |

Les ADR retiendront contexte, décision, alternatives, conséquences et tests associés. Une modification touchant aux garanties fonctionnelles ou aux droits de la cible nécessite une révision explicite des documents concernés. `TECH_STACK.md`, `NON_FUNCTIONAL_REQUIREMENTS.md`, les plans de tests et la feuille de route compléteront les versions, paramètres et jalons après arbitrage.
