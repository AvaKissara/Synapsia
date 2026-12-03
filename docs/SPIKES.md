# Synapsia — Protocoles des spikes techniques

**Version :** 0.1  
**Statut :** protocoles proposés ; SPIKE-01, SPIKE-02 et SPIKE-03 en cours.

**Date :** 2026-12-02

Ces expérimentations ciblées précèdent les premières garanties d'implémentation. Elles utilisent uniquement des données synthétiques dans un environnement local isolé. Elles ne constituent ni une qualification générale ni la livraison du MVP. Les résultats peuvent conduire à amender les ADR, les contrats ou, après arbitrage explicite, le périmètre.

Références : [feuille de route](ROADMAP.md), [architecture](ARCHITECTURE.md), [périmètre MVP](MVP_SCOPE.md), [exigences non fonctionnelles](NON_FUNCTIONAL_REQUIREMENTS.md), ADR [0002](adr/0002-admission-outbox-et-rabbitmq.md), [0003](adr/0003-exclusion-des-ecritures-cibles.md), [0004](adr/0004-preuves-et-commits-incertains.md), [0005](adr/0005-contrats-interservices.md) et [0007](adr/0007-traitement-csv-et-memoire.md).

## Convention commune

- Consigner le commit ou l'empreinte du code expérimental, les versions exactes, images/digests, OS, ressources et configuration ; distinguer la matrice candidate de la matrice effectivement utilisée.
- Fournir un jeu synthétique déterministe, les commandes de démarrage et de remise à zéro, les points d'injection et les résultats attendus. Les barrières contrôlent les courses ; les temporisations aléatoires ne constituent pas une preuve.
- Pour chaque cas, conserver état initial, chronologie, résultats attendus et observés, effets indépendamment vérifiés, erreurs et limites. Ne conserver aucun secret réel dans les preuves.
- Une expérience est concluante seulement si tous ses critères ci-dessous sont satisfaits ; une impossibilité d'exécuter ou de vérifier un cas est `non concluant`, pas un succès. Un résultat défavorable conduit à documenter l'hypothèse infirmée et une alternative, sans contourner les règles métier.
- Le code peut être jetable ou intégré. La qualification d'un ADR indique toujours la version, le périmètre et les preuves ; une expérience concluante ne prouve pas l'absence universelle de panne.

## SPIKE-01 — Coordination et exclusion des écritures

**Suivi des observations :** [bilan provisoire de SPIKE-01](SPIKE_01_BILAN_PROVISOIRE.md). Les expérimentations partielles ne constituent pas encore une qualification du spike ou des ADR.

**Objectif :** tester le protocole de verrou cible et la récupération d'un lot incertain avec deux workers, une base interne et une cible PostgreSQL distinctes. Références : ADR 0003/0004, CA-05/06/08/14 et ENF-028.

**Préparation :** créer une table cible synthétique avec clé unique et un compte métier limité aux droits prévus ; conserver un compte d'administration distinct pour la fixture et les interventions. Instrumenter l'intention durable, la génération d'autorité, la connexion cible, l'acquisition du verrou, le commit et le checkpoint. Mettre des barrières avant/après autorisation et commit. Relever les données cible par une connexion de contrôle indépendante.

**Protocole :**

1. Worker A acquiert le verrou et l'autorisation d'un lot ; le suspendre. Demander une reprise B : vérifier que la suspicion seule ne permet pas à B d'écrire. Réveiller A alors qu'il détient encore sa session et observer uniquement les effets du lot déjà autorisé.
2. Dans un cas séparé, interrompre ou terminer de façon contrôlée l'ancienne session, établir sa fin, puis laisser B acquérir le verrou, vérifier son autorité et résoudre le lot. Réveiller A après reprise effective : il ne doit pas écrire avec une autorisation ou une session périmée.
3. Injecter une panne avant commit, puis après commit avant checkpoint, et une perte/reconnexion de session. Vérifier la résolution sous verrou, l'absence de rejeu aveugle et l'attribution prudente si la confirmation manque.
4. Synchroniser arrêt contre engagement du lot suivant et révocation contre premier engagement. Contrôler le gagnant, les données cible et l'absence d'écriture après révocation acceptée. Tester aussi le traitement d'une session bloquée sans accorder de droits administratifs au compte métier.

**Critères de réussite :** aucun effet de B tant que A détient le verrou ; aucune écriture tardive d'A après reprise effective ; pas de doublon ni d'écriture hors lot autorisé dans les scénarios testés ; intention d'arrêt conservée ; effets incertains signalés ou résolus avant progression ; tous les effets constatés indépendamment dans la cible. Une session dont la fin ne peut être établie laisse le travail bloqué, sans reprise forcée. Tester aussi que la connexion détenant le verrou ne peut être rendue au pool ni réutilisée avec une ancienne autorisation.

## SPIKE-02 — Outbox et récupération durable

**Suivi des observations :** [bilan provisoire de SPIKE-02](SPIKE_02_BILAN_PROVISOIRE.md). Les expérimentations partielles ne constituent pas une qualification du spike ou des ADR.

**Objectif :** tester admission, publication fiable et prise en charge récupérable avec PostgreSQL interne et RabbitMQ réels. Références : ADR 0001/0002, CA-06 et ENF-020/028.

**Préparation :** créer un état interne minimal avec approbation, clé d'idempotence, créneau, exécution et outbox ; déclarer une topologie de test durable et instrumenter confirmations, retours, acquittements et identifiants. Prévoir un récupérateur minimal fondé sur l'état persistant.

**Protocole :**

1. Soumettre deux fois la même demande, puis simultanément deux demandes indépendantes ; vérifier qu'une seule admission utilise l'approbation et le créneau, et qu'une clé répétée avec paramètres différents est refusée.
2. Interrompre le relais après publication avant enregistrement de confirmation ; republier avec le même identifiant et vérifier la déduplication. Publier un message `mandatory` sans route et vérifier que `basic.return` et confirmation ne le font pas déclarer livré à tort.
3. Interrompre le worker immédiatement après l'enregistrement durable de sa prise en charge et son acquittement ; redémarrer ou déclencher la récupération, puis vérifier que le travail est retrouvé sans dépendre d'une nouvelle livraison.
4. Répéter une livraison, déclencher deux demandes de reprise concurrentes et interrompre le broker ; distinguer les tentatives de publication des tentatives métier. Tester récupération au démarrage et périodique à partir des états durables.

**Critères de réussite :** une demande acceptée reste retrouvable ; aucune approbation n'est consommée deux fois ; les messages non routés et résultats incertains restent visibles et récupérables ; une redélivrance ne crée pas d'effet supplémentaire ; une seule prise en charge effective est autorisée ; les pannes de publication ne consomment pas les tentatives métier. Les confirmations ne sont jamais présentées comme preuve d'un commit cible.

## SPIKE-03 — Lecture CSV, transformations et ressources

**Suivi des observations :** [bilan provisoire de SPIKE-03](SPIKE_03_BILAN_PROVISOIRE.md). Les expériences partielles ne constituent pas une qualification du spike ou des ADR.

**Objectif :** qualifier une première stratégie Python de lecture et de traitement global des clés, puis mesurer son comportement ; références ADR 0005/0007, CA-02/17 et ENF-017.

**Préparation :** comparer le module standard `csv` et les opérations Polars envisagées à un oracle indépendant. Construire des fixtures couvrant en-têtes, séparateurs, BOM UTF-8, champs multilignes, encodages invalides, clés composites, doublons séparés par des lots, Unicode précomposé/décomposé, entiers et décimaux aux limites. Prévoir des cas à champs longs, nombreux rejets et transformations expansives ; documenter les ressources et les limites expérimentales.

**Protocole :**

1. Lire chaque fixture avec les paramètres figés ; vérifier les références logiques et les refus structurels, y compris les frontières d'entrée à 16 384/16 385 octets.
2. Exécuter la préparation globale des clés, puis un traitement ordonné sur des frontières de lots distinctes. Vérifier que toutes les occurrences dupliquées sont repérées avant insertion, y compris si une autre valeur de ligne est invalide.
3. Comparer les transformations, décimaux et valeurs Unicode à l'oracle dans la simulation et l'exécution ; tester les valeurs aux limites et la reprise ou reconstruction d'artefacts partiels et incompatibles.
4. Vérifier les limites validées : 10 opérations par chaîne, 16 384 octets UTF-8 par paramètre et 65 536 par valeur textuelle produite après chaque opération, bornes inclusives. Tester 10/11 opérations, paramètres et valeurs à la limite et au-delà, expansions successives et clé trop grande ; aucune troncature ou allocation expansive incontrôlée.
5. Mesurer séparément temps de lecture, transformation et analyse globale ainsi que mémoire et stockage temporaire. Répéter sur une charge nominale et des cas défavorables ; documenter la méthode, les pics observés et toute erreur de ressource.

**Critères de réussite :** résultats et références conformes à l'oracle dans les scénarios couverts ; simulation et exécution sémantiquement cohérentes ; doublons globaux correctement identifiés ; limites appliquées avec erreurs explicites et sans perte silencieuse ; pas d'artefact partiel ou incompatible réutilisé comme complet ; mesures et limites reproductibles disponibles. Aucune valeur de performance expérimentale ne constitue à elle seule une qualification ER-01 ; si une opération Polars diffère, une référence Python correcte ou une alternative doit être évaluée.

## Décision après expérience

Pour chaque spike, consigner `concluant`, `non concluant` ou `hypothèse infirmée`, avec preuves, versions, périmètre et choix suivants. Mettre à jour la qualification de l'ADR concerné uniquement pour le périmètre prouvé ; les scénarios CA et ENF restent à exécuter sur le produit intégré avant livraison.
