# ADR 0002 — Admission durable, outbox et récupération

> [ADR 0011](0011-orientation-control-plane-dotnet.md) propose une transition conditionnelle vers .NET ; les références NestJS/Prisma ci-dessous sont historiques dans cette perspective. Les principes et le statut du présent ADR restent inchangés.

**Statut :** Accepté  
**Date de décision :** 2026-12-02 — principe retenu ; qualification technique distincte.
**Date :** 2026-12-02  
**Références :** AR-02, TS-08/09, EF-060, CA-06, ENF-020/028.

**Qualification :** Partiellement testé sur prototype — non qualifié dans son ensemble

**ADR liés :** [0001](0001-api-et-worker.md), [0003](0003-exclusion-des-ecritures-cibles.md), [0005](0005-contrats-interservices.md).

## Contexte

Une demande acceptée doit survivre à une interruption entre son enregistrement et sa publication. Une approbation ne peut autoriser qu'une seule exécution indépendante ; RabbitMQ peut redélivrer un message.

## Décision proposée

Dans une transaction PostgreSQL interne, enregistrer admission idempotente, consommation de l'approbation, créneau global, exécution, audit et événement outbox. Une répétition avec la même clé et les mêmes paramètres retrouve l'exécution ; une divergence est refusée. Une admission refusée ne consomme ni approbation ni créneau.

Le relais publie des messages persistants vers une topologie durable avec confirmations et `mandatory`, traite `basic.return` et conserve un identifiant stable lors d'une republication. Une confirmation positive seule ne prouve pas le routage vers la file attendue ; la topologie est configurée et testée. `amqplib` est proposé côté NestJS, Pika côté Python.

Le worker acquitte après enregistrement durable d'une prise en charge récupérable. Un module de récupération inspecte l'état interne, republie ou programme les travaux éligibles, sans confondre expiration de heartbeat et autorisation d'écrire. Les garanties de reprise restent celles de l'ADR 0003.

Une republication après confirmation perdue et une redélivrance conservent l'identifiant de message ; une nouvelle tentative métier autorisée crée un nouveau travail logique et un nouvel identifiant de message, tout en conservant l'identifiant d'exécution. Une nouvelle migration approuvée possède une nouvelle exécution. Les tentatives de publication ne consomment pas les tentatives de traitement métier.

Les états conceptuels de l'outbox distinguent événement en attente, publication en cours, publication confirmée et routage établi selon le protocole, et échec ou résultat incertain à reprendre ou bloquer. Une publication interrompue reste récupérable ; ces états ne remplacent pas la preuve de réception par la file attendue. Le service de récupération inspecte les états durables au démarrage, périodiquement et après rétablissement des dépendances ; ses propres courses et redémarrages sont traités de manière idempotente et coordonnée.

## Alternatives et conséquences

Publier directement après commit laisse une fenêtre de perte ; publier avant commit peut produire un travail sans admission. Acquitter après traitement simplifie certains aspects de récupération mais maintient une livraison ouverte pendant les tâches longues. La prise en charge durable exige surveillance et déduplication supplémentaires ; elle ne garantit pas une exécution exactement une fois.

## Qualification et questions ouvertes

Des expérimentations Python/PostgreSQL/RabbitMQ ont été rapportées comme réussies, notamment le parcours intégré au commit `4456203` et les réservations concurrentes de relais au commit `f3f0122`. Elles couvrent seulement les scénarios décrits dans le [bilan provisoire de SPIKE-02](../SPIKE_02_BILAN_PROVISOIRE.md), sans qualifier l'API NestJS ou un service de récupération autonome. L'identification fiable de la file attendue reste une question ouverte.

Tester confirmations perdues, message confirmé non routé, redélivrance, crash après acquittement, pannes de broker et d'API, demandes simultanées et reprises concurrentes. Définir les règles de corrélation `return`/confirmation, de reprise du relais, de limite des tentatives et de traitement des messages invalides.
