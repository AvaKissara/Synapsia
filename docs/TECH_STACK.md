# Synapsia — Stack technique

> **Orientation conditionnelle :** [ADR 0011](adr/0011-orientation-control-plane-dotnet.md) propose C#/ASP.NET Core .NET 10 LTS pour le Control Plane, EF Core/Npgsql pour la base interne et du SQL PostgreSQL explicite pour les opérations critiques. Les références NestJS/Prisma et outils backend associés ci-dessous sont historiques dans cette perspective. Python et ses choix restent soumis à leurs propres preuves. RabbitMQ.Client, JSON Schema Draft 2020-12, un validateur .NET à choisir, System.Text.Json, OpenAPI ASP.NET Core, xUnit et Testcontainers for .NET sont des candidats. Versions exactes, compatibilité, correctifs et images restent à qualifier. pnpm reste prévu pour le frontend, NuGet pour .NET et uv pour Python ; ILogger et OpenTelemetry sont envisagés, Serilog facultatif.

## Organisation .NET envisagée

```text
apps/web/                           # interface prévue
apps/api/Synapsia.Api/              # HTTP utilisateur/interne et composition
apps/api/Synapsia.Domain/           # règles et invariants
apps/api/Synapsia.Application/      # cas d'utilisation et ports nécessaires
apps/api/Synapsia.Infrastructure/   # PostgreSQL, messagerie et stockage
workers/migration-engine/           # moteur Python prévu
contracts/                          # schémas et exemples prévus
tests/dotnet/unit/                  # tests unitaires envisagés
tests/dotnet/integration/           # tests d'intégration envisagés
tests/dotnet/contracts/             # tests de contrats envisagés
scripts/experimental/               # expériences existantes conservées
```

Application dépend de Domain ; Infrastructure implémente les ports nécessaires de Application et dépend du domaine ; Api compose Application et Infrastructure. Domain ne dépend pas des adaptateurs. Chaque opération de fond crée un scope adapté ; un DbContext n'est pas partagé concurremment. Les ports correspondent aux opérations réelles sans repository générique imposé. L'arborescence est proposée, pas créée ni figée.



**Version :** 0.2  
**Statut :** proposition soumise à revue ; aucune compatibilité ou performance n'est encore démontrée.  
**Périmètre :** prototype local mono-organisation sur données synthétiques, CSV vers une table PostgreSQL préexistante.

## 1. Objet et références

Ce document présente les technologies envisagées, leur rôle, les raisons de leur choix, leurs limites et les preuves de compatibilité à obtenir. Il complète `VISION.md` v0.2, `FUNCTIONAL_SPECIFICATION.md` v1.0.1, `MVP_SCOPE.md` v0.2, `NON_FUNCTIONAL_REQUIREMENTS.md` v0.2 corrigée, `DOMAIN_MODEL.md` v0.1 corrigé et `ARCHITECTURE.md` v0.2.

Les choix de socle discutés avec la porteuse du projet constituent le point de départ. Les principes des ADR relatifs à AR-01 à AR-08 sont acceptés, sous réserve de qualification ; les propositions DM-01 à DM-10 restent à examiner selon le modèle de domaine. Les principes NF-01 à NF-10 sont validés ; les cibles chiffrées de performance conservent leurs réserves et les limites ENF-017 sont validées. Les bibliothèques supplémentaires et versions non spécifiées ci-dessous sont **proposées ou à choisir**, pas des décisions déjà validées.

Le choix d'une bibliothèque ne prouve ni la sécurité, ni la fiabilité, ni la conformité du produit. Les comportements et preuves restent ceux des spécifications, du MVP et des ENF.

## 2. Vue d'ensemble

| Domaine | Choix | Rôle au MVP | Statut |
| --- | --- | --- | --- |
| Interface | React, TypeScript, Vite | Parcours web de préparation, approbation et suivi | Socle retenu |
| API et coordination | NestJS, TypeScript, OpenAPI | Règles métier, état des opérations, contrats et commandes internes | Socle retenu |
| Base interne | PostgreSQL, Prisma | Configurations, exécutions, audit, outbox et migrations du schéma interne | Socle retenu |
| Traitement | Python, Polars | Validation CSV, profilage, transformations et réconciliation | Socle retenu |
| Connexion cible | SQLAlchemy Core, Psycopg 3 | Découverte et accès à PostgreSQL cible | Socle retenu |
| Messagerie | RabbitMQ, amqplib, Pika | Publication par NestJS et consommation côté Python | RabbitMQ/Pika retenus ; amqplib et protocole AR-02 proposés |
| Contrats internes | JSON Schema, Ajv, Pydantic | Contrats versionnés et validation aux frontières | JSON Schema/Pydantic retenus ; Ajv et stratégie de validation proposés |
| Fichiers et secrets | Volume Docker local, mécanisme local dédié | Fichiers immuables, artefacts et résolution protégée des secrets | Interface retenue ; mécanisme de secrets à choisir |
| Conteneurs | Docker, Docker Compose | Développement, tests d'intégration et démonstration locale | Socle retenu |
| Qualité | GitHub Actions, Vitest, Playwright, Jest, Supertest, Pytest | Vérifications automatisées et scénarios reproductibles | Socle retenu |
| Observabilité | OpenTelemetry, logs structurés | Corrélation, mesures et diagnostic local | Socle retenu ; outils d'export à choisir |

PostgreSQL interne et PostgreSQL cible sont deux responsabilités distinctes. L'environnement de qualification utilise deux conteneurs PostgreSQL indépendants, avec bases, comptes et volumes propres, afin de tester séparément les pannes et restaurations. Une configuration de développement plus légère sur une même instance reste possible ; elle ne remplace pas la qualification à deux instances. Leur consommation est incluse dans l'enveloppe ER-01. SQL Server est une source ou cible future, pas une deuxième base interne du MVP.

## 3. Interface et API

### 3.1 React, TypeScript et Vite

React fournit l'interface et TypeScript explicite les données manipulées. Vite assure l'environnement de développement et la construction du frontend. Le MVP couvre le parcours décrit dans `MVP_SCOPE.md` ; un éditeur graphique de flux n'est pas requis.

L'interface affiche les préconditions, rapports, approbations, états et incertitudes. Les validations de confort dans le navigateur complètent les contrôles serveur ; elles ne constituent pas une autorisation. Les droits et la génération d'autorité restent côté API. React Router et TanStack Query sont proposés pour le routage et les données serveur ; `fetch` natif peut suffire pour HTTP. Leur adoption reste à confirmer selon les premiers écrans. Aucun gestionnaire d'état global ou éditeur de workflows n'est requis au départ ; un tableau éditable peut porter le mapping. La bibliothèque de composants visuels reste à choisir, avec accessibilité clavier et tests.

### 3.2 NestJS, OpenAPI et Prisma

NestJS porte les commandes métier, l'admission, l'audit, le suivi, l'outbox et le service de récupération proposés dans l'architecture. OpenAPI décrit l'interface REST. Les commandes internes du worker ont une identité technique distincte et des permissions limitées ; le réseau Compose ne suffit pas à lui seul à identifier un composant.

Prisma accède à la **base interne** et gère ses migrations versionnées. Il ne sert pas à générer les modèles des bases clientes ni à modifier leur schéma. Les migrations sont revues et appliquées selon la documentation de la version Prisma effectivement retenue ; les commandes et le format des migrations varient entre versions majeures. Aucune commande de migration de production n'est figée dans ce document. Voir la [documentation Prisma PostgreSQL](https://docs.prisma.io/docs/orm/core-concepts/supported-databases/postgresql) et la [documentation des migrations](https://www.prisma.io/docs/orm/migrations/applying-a-migration).

Prisma Client constitue la couche principale d'accès aux données, sans exclure du SQL PostgreSQL explicite encapsulé dans la persistance NestJS pour les mécanismes critiques. Les admissions, réservations et consommations d'approbation utilisent des transactions et contraintes vérifiées ; les mises à jour conditionnelles ou verrous adaptés restent à concevoir. Les contraintes avancées peuvent nécessiter des migrations SQL versionnées. Les conflits transactionnels sont repris de manière bornée et idempotente ; les appels RabbitMQ et HTTP restent hors des transactions internes longues. Aucun second ORM n'est nécessaire.

La proposition AR-01 conserve l'API comme propriétaire des états internes : le worker transmet des commandes idempotentes et bornées plutôt que de modifier directement les tables Prisma. Son coût et ses contrats sont à vérifier pendant la qualification.

## 4. Moteur Python et sources de données

### 4.1 CSV et transformations

Python est l'autorité d'interprétation du dialecte et de validation du contenu CSV. NestJS gère la réception, les limites de transport, l'empreinte et le cycle de vie du fichier. Le module standard Python `csv` est le premier candidat à qualifier : il doit respecter les règles MP-01, notamment numéros logiques, champs multilignes, encodage strict, limites et erreurs de structure, avec validations complémentaires si nécessaire. Ne pas supposer que Polars, le module standard ou deux parseurs distincts présentent exactement les mêmes comportements ; simulation et exécution doivent partager la même sémantique vérifiée.

Polars est proposé pour les transformations et le traitement tabulaire. Ses opérations, son usage mémoire et son éventuelle exécution par lots doivent être mesurés pour les cas retenus ; le choix de Polars ne garantit pas que toutes les requêtes s'exécutent en streaming. Les décimaux sont exacts, les transformations sont déclaratives, et les versions de sémantique sont liées à la révision. La détection des doublons couvre tout le fichier avant insertion. La stratégie en deux passes et les artefacts intermédiaires sont proposés dans AR-07.

Vérifier ensemble le contexte de `decimal.Decimal`, la précision et l'échelle Polars, les contraintes `NUMERIC` PostgreSQL, la transmission Psycopg et la représentation textuelle exacte côté TypeScript. Polars optimise les traitements sans définir les règles métier : si une opération ne préserve pas leur sémantique, une implémentation Python de référence est utilisée. Aucune restriction numérique supplémentaire ne doit être introduite silencieusement. La détection globale des doublons sera d'abord évaluée avec Polars et des artefacts bornés ; un index SQLite local sur disque reste une option conditionnelle à démontrer, non une dépendance retenue.

Les limites d'expansion ENF-017 validées figurent dans le périmètre MVP et doivent être appliquées dès l'implémentation du catalogue.

### 4.2 SQLAlchemy Core, Psycopg 3 et PostgreSQL cible

SQLAlchemy Core sert à l'inspection et à la construction sûre des opérations SQL sur la cible dont le schéma est découvert dynamiquement. Psycopg 3 est le pilote PostgreSQL Python ; le dialecte est explicitement sélectionné avec `postgresql+psycopg`. Les valeurs sont paramétrées et les identifiants sont issus des métadonnées autorisées et traités avec les mécanismes adaptés. La documentation distingue [Psycopg 3 et Psycopg 2](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#psycopg).

Le compte de migration cible dispose uniquement des droits prévus par MP-02 et ENF-042. Le protocole proposé de verrou consultatif PostgreSQL utilise une session physique dédiée ; son comportement après interruption, reconnexion et réveil d'un ancien worker doit être testé. `NullPool` est une option à évaluer, pas une garantie de fencing à elle seule. Aucune table auxiliaire cible ou permission supplémentaire n'est implicitement autorisée.

Les types, clés, collations, valeurs par défaut et contraintes admissibles sont ceux de `MVP_SCOPE.md` §4. La cible de démonstration est dédiée et ne reçoit aucune écriture externe pendant une exécution ou sa reprise. Les connecteurs PostgreSQL source et SQL Server sont reportés ; pour SQL Server, `pyodbc` et Microsoft ODBC Driver restent les choix envisagés, à qualifier lors de cette évolution.

## 5. Messagerie et contrats

### 5.1 RabbitMQ et Pika

RabbitMQ transporte les travaux ; PostgreSQL interne conserve l'état durable. L'architecture propose outbox transactionnelle, messages persistants, files et exchanges durables, confirmations éditeur, `mandatory` et traitement de `basic.return`. Un message confirmé peut être non routé ; les confirmations et retours doivent être corrélés. Une confirmation peut être perdue : la republication conserve l'identifiant et le consommateur doit tolérer la redélivrance. [Documentation RabbitMQ sur les confirmations](https://www.rabbitmq.com/docs/confirms).

Pika est le client Python proposé. L'acquittement après prise en charge durable et le module NestJS de récupération sont proposés par AR-02 ; il faut tester le crash immédiatement après acquittement. Heartbeats, connexions, threads, tentatives limitées et messages non traitables sont à configurer et qualifier. L'acquittement ne prouve ni l'achèvement de la migration ni le commit dans la cible.

Pour NestJS, `amqplib` est proposé derrière un adaptateur AMQP explicite. Il doit gérer canaux de confirmation, `basic.return`, reconnexion et pression sur le flux : le booléen retourné par `publish` indique l'état du tampon, pas une confirmation du broker. Le heartbeat AMQP renseigne sur la connexion au broker ; le heartbeat métier concerne la progression d'une tentative. Tous deux restent distincts des preuves d'écriture.

### 5.2 JSON Schema et Pydantic

Les schémas JSON versionnés dans `contracts/schemas/` sont proposés comme source de vérité pour les enveloppes et commandes internes, accompagnés d'exemples dans `contracts/examples/`. Ajv avec Draft 2020-12 est proposé côté TypeScript et Pydantic valide les modèles côté Python. Des jeux communs valides et invalides vérifient les deux implémentations : conversions implicites, propriétés inconnues, nulls, dates, formats numériques et versions doivent avoir des règles identiques. Les options strictes des outils ne prouvent pas à elles seules cette équivalence. Si nécessaire, ajouter une validation JSON Schema côté Python après évaluation. La stratégie de génération éventuelle reste à définir : Pydantic ne transforme pas automatiquement n'importe quel JSON Schema en modèle complet.

Les `bigint` dépassant la plage sûre JavaScript et les décimaux exacts utilisent une représentation textuelle typée dans les contrats ; les dates civiles et valeurs nulles sont explicites. Les messages transportent des références d'exécution ou de configuration et des métadonnées non sensibles, sans CSV, secret ni référence directe de secret.

## 6. Stockage, sécurité locale et exploitation

Le stockage des fichiers source, artefacts et exports utilise un volume local non public derrière une interface de stockage. Le rapport métier consolidé est conservé dans PostgreSQL interne ; les exports sont des représentations régénérables depuis le rapport figé ou ses faits historiques. La publication des fichiers, la purge, les interruptions et les sauvegardes doivent suivre les protocoles d'`ARCHITECTURE.md` et les règles de conservation validées.

Docker Compose Secrets alimentés par des fichiers locaux exclus du dépôt sont proposés pour le prototype, avec montage limité aux services autorisés et références préconfigurées pour les connexions. Les valeurs sont hors dépôt, messages et journaux ; le worker emploie une identité technique distincte et limitée selon AR-08. Les fichiers sources restent sur l'hôte et leurs permissions doivent être vérifiées sur l'environnement réel ; pour une source de secret de type fichier, les attributs Compose `uid`, `gid` et `mode` peuvent être ignorés. Ce dispositif n'est pas un coffre de production et l'acteur local n'est pas une identité humaine authentifiée.

Les interfaces/API sont liées à la boucle locale ; bases et broker ne sont pas exposés publiquement. Des contrôles d'origine et d'hôte, une politique CORS restrictive, des protections adaptées aux requêtes modifiant l'état et une liste de destinations autorisées doivent être conçus et testés ensemble. CORS ou la boucle locale ne constituent pas à eux seuls une authentification ni une protection complète contre les requêtes initiées depuis un navigateur.

OpenTelemetry JS et Python fournissent l'instrumentation et la propagation de contexte ; les logs sont structurés et corrélés par identifiant d'exécution. Un OpenTelemetry Collector activable via un profil Compose est proposé pour la collecte et l'export local ; la configuration et le moyen de consulter les signaux restent à qualifier. Une migration peut traverser plusieurs tentatives et traces tout en conservant son identifiant métier durable. Audit métier, compteurs persistants, logs et métriques ont des rôles distincts. Éviter les secrets et les identifiants individuels comme labels de métriques à cardinalité non bornée.

Pour limiter les dépendances initiales, `@nestjs/swagger`, `@nestjs/config` et HTTPX sont proposés pour la documentation REST, la configuration NestJS et les commandes HTTP internes Python ; Pydantic Settings est envisagé pour la configuration Python. Pino côté NestJS et le module standard `logging` côté Python sont des options à qualifier pour les logs structurés. Les services n'accèdent qu'aux secrets et commandes nécessaires à leur rôle.

## 7. Tests, intégration continue et reproductibilité

| Niveau | Outils et preuve recherchée |
| --- | --- |
| Interface | Vitest et Testing Library proposés pour les composants et règles pertinentes ; Playwright pour les parcours web et états visibles. |
| API | Jest et Supertest pour les règles métier, les contrats et les routes ; tests avec PostgreSQL et RabbitMQ réels pour les frontières concernées. |
| Python | Pytest pour le parseur, les transformations, connecteurs, contrats et cas limites métier. |
| Intégration et résilience | Services conteneurisés réels, fixtures synthétiques D01–D11, oracle indépendant, injections de panne et barrières de synchronisation ; vérifier les données cibles. |
| CI | GitHub Actions : lint, typage, tests, contrats, construction des images et contrôles de dépendances/secrets ; scénarios longs reproductibles exécutés avant livraison même s'ils sont séparés du chemin rapide. ESLint/Prettier, Ruff, Trivy et Gitleaks sont proposés ; choisir un seul vérificateur de types Python parmi Pyright et mypy. |

Les tests doivent vérifier notamment confirmation RabbitMQ perdue ou message non routé, crash après acquittement, écriture cible au résultat incertain, worker obsolète, arrêt, révocation, régénération d'export et restauration isolée. Aucun test miroir d'implémentation ni seuil global de couverture ne remplace les critères CA et ENF. Les résultats, versions et environnement sont conservés dans le dossier de qualification.

Une organisation de dépôt est proposée : `apps/web/`, `apps/api/`, `workers/migration-engine/`, `contracts/schemas/` et `contracts/examples/`, `fixtures/`, `tests/`, `docs/adr/`, `docs/runbooks/`, `infrastructure/docker/` et `.github/workflows/`. Le fichier Compose et les fichiers de workspace sont à la racine ; les dépendances Python et leur verrouillage restent dans le worker. Cette structure pourra évoluer avec les besoins réels.

## 8. Politique de versions et compatibilité

**Décision de démarrage du 2 décembre 2026 :** retenir `pnpm` pour les espaces de travail TypeScript et `uv` pour le projet Python. La première matrice candidate comprend Node.js 24 LTS, Python 3.14, PostgreSQL 18 et RabbitMQ 4.4. Ce sont des versions de départ à qualifier ensemble, non une matrice déjà testée ; choisir et verrouiller les correctifs, versions de pnpm/uv, bibliothèques et digests lors de la mise en place. Si une incompatibilité apparaît, documenter et tester une alternative avant de la retenir.

**Aucune matrice complète de versions n'est encore qualifiée.** Avant le premier socle exécutable, choisir ensemble les versions effectivement disponibles et maintenues, puis enregistrer les versions exactes dans les fichiers de verrouillage, les images et le dossier de qualification. La matrice comprend OS Linux des images, architecture processeur, dépendances natives, runtimes et bibliothèques. Debian slim est proposé comme base initiale, sous réserve de compatibilité vérifiée. Ne pas utiliser `latest` comme référence reproductible ; identifier les images par version et, pour les exécutions qualifiées, par digest. Mettre à jour régulièrement les correctifs et vérifier les durées de support.

Pour un dépôt unique, pnpm avec espaces de travail TypeScript et uv pour le projet Python sont proposés ; leurs versions sont épinglées avec les dépendances. Les installations CI utilisent les fichiers de verrouillage sans modification silencieuse, par exemple `pnpm install --frozen-lockfile` et `uv sync --locked`, après validation avec les versions retenues. Un orchestrateur de monorepo supplémentaire n'est pas requis au départ.

| Composant | Politique de sélection proposée | Vérifications minimales |
| --- | --- | --- |
| Node.js | Version LTS maintenue compatible avec NestJS, Vite et Prisma | Installation, construction, tests et support de chaque outil. |
| Python | Version stable maintenue et prise en charge par Polars, Psycopg, Pika et Pydantic | Images Linux, dépendances natives, Unicode, décimaux et tests de résilience. |
| PostgreSQL | Majeure maintenue compatible Prisma et pilote, identifiée pour interne et cible | Migrations internes, collation `C`, contraintes, verrous de session et restauration. |
| RabbitMQ | Série avec support communautaire actif, compatible avec le client retenu | Durabilité, routage, confirmations, redélivrance et reprise après redémarrage. |
| Prisma | Version stable compatible avec Node et PostgreSQL | Génération du client, commandes et format de migration propres à cette version. |
| Dépendances JS/Python | Versions exactes résolues dans les fichiers de verrouillage ; gestionnaires à choisir et documenter | Installation déterministe, licences, vulnérabilités, tests et compatibilité des contrats. |
| Docker / Compose et images | Versions de moteur/Compose documentées ; images épinglées | Installation propre, volumes, réseaux, limites de ressources et restauration. |

Vérifier au moment du choix les pages officielles : [cycle de vie Node.js](https://nodejs.org/en/about/previous-releases), [versions Python](https://devguide.python.org/versions/), [politique PostgreSQL](https://www.postgresql.org/support/versioning/) et [versions RabbitMQ](https://www.rabbitmq.com/release-information). Les cycles ne sont pas identiques : une mise à jour de sécurité ou une fin de support peut imposer une nouvelle qualification.

Les changements susceptibles de modifier la lecture CSV, la comparaison Unicode, les transformations ou les signatures doivent être évalués pour les révisions existantes et les reprises. Une mise à jour incompatible ne doit pas changer silencieusement le résultat d'une exécution approuvée. Les plans de migration, sauvegarde et retour à une version exploitable sont documentés et testés selon les ENF.

Les versions de sémantique du lecteur CSV, des transformations, de la signature de schéma et des contrats sont identifiées indépendamment de la version commerciale de Synapsia et conservées avec la révision. Si le moteur disponible ne peut pas reproduire une révision approuvée, sa reprise est bloquée jusqu'à disponibilité d'un environnement compatible ou préparation d'une nouvelle migration selon le parcours de validation. Le MVP ne requiert pas le maintien simultané de plusieurs moteurs.

## 9. Industrialisation et évolutions

| Domaine | Technologies envisagées | Condition d'introduction |
| --- | --- | --- |
| Hébergement Azure | Azure Container Apps | Après qualification des besoins d'exploitation et du mode de déploiement. |
| Fichiers et secrets | Azure Blob Storage, Azure Key Vault | Adapter les interfaces et tester droits, cycle de vie et pannes ; ces services ne démontrent pas à eux seuls la sécurité. |
| Infrastructure | Terraform | Lors de la création d'environnements cloud reproductibles. |
| Identité | Keycloak | Lorsque l'authentification réelle et les intégrations d'identité sont conçues ; les autorisations métier restent à appliquer. |
| Supervision | Prometheus, Grafana, backend de logs et traces | Selon les besoins opérationnels et la politique de conservation. |
| IA | LLM, sorties structurées, évaluation | Suggestions validées par un humain, données minimisées, évaluation sur références et fonctionnement manuel préservé. |
| Orchestration de conteneurs | Kubernetes | Si les besoins de déploiement et l'exploitation le justifient. |
| API gateway | Kong | Si plusieurs API ou politiques de gestion des consommateurs le justifient. |
| Orchestration durable | Temporal | Si les workflows et reprises dépassent les capacités retenues et que son coût opérationnel est justifié. |
| Capture et flux | CDC, Kafka | Selon les garanties de synchronisation, les connecteurs et les volumes réellement nécessaires. |

Ces technologies ne sont pas des critères de livraison du prototype local. Une future connexion SQL Server ou API REST exigera ses propres droits, contrats, tests et limites ; aucune capacité de synchronisation bidirectionnelle ou de modification de la source n'est incluse au MVP.

## 10. Points à décider avant implémentation

| Réf. | Décision ou qualification | Lien |
| --- | --- | --- |
| TS-01 | Qualifier pnpm et uv, la matrice exacte des versions maintenues et images, y compris système et dépendances natives ; enregistrer les preuves. | ENF-047/071/072 |
| TS-02 | Qualifier d'abord le module `csv` Python selon MP-01 ; comparer ses résultats entre simulation et exécution et évaluer Polars. | AR-07, CA-17 |
| TS-03 | Qualifier Ajv, Draft 2020-12, propriété/génération des contrats et conformité Pydantic avec exemples communs et valeurs exactes. | AR-05 |
| TS-04 | Qualifier les verrous PostgreSQL, la connexion dédiée et le comportement de Psycopg/SQLAlchemy après perte de session. | AR-03, ENF-028 |
| TS-05 | Qualifier Compose Secrets et l'identité technique locale, sans attribuer au worker les permissions de l'acteur humain ; vérifier les permissions hôte et conteneur. | AR-08, ENF-043 |
| TS-06 | Évaluer le Collector OpenTelemetry en profil Compose et définir les budgets de traces, métriques, logs et stockage ; arbitrer ENF-017 avec MP-03. | AR-07/08 |
| TS-07 | Choisir les outils UI et de gestion de configuration strictement nécessaires et documenter leur accessibilité et maintenance. | ENF-080/081 |
| TS-08 | Qualifier amqplib, reconnexion, confirmations, retours non routés et contrôle du flux de publication. | AR-02 |
| TS-09 | Définir transactions Prisma, SQL encapsulé, contraintes avancées et reprises des conflits. | AR-01/02 |
| TS-10 | Qualifier deux instances PostgreSQL indépendantes dans ER-01 et les tests de panne/restauration. | ENF-020/028/030–032 |
| TS-11 | Définir les versions de sémantique du moteur et les contrôles de compatibilité des révisions approuvées. | ENF-003, AR-05/07 |

Les décisions structurantes feront l'objet d'ADR dans `docs/adr/` : contexte, alternatives, conséquences et tests attendus. La mise en œuvre et la qualification précisent les choix ; elles ne modifient pas implicitement les règles fonctionnelles ou la définition de terminé.
