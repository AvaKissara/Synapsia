# SPIKE-02 — Première expérimentation d'admission

Cette première tranche de [SPIKE-02](SPIKES.md#spike-02--outbox-et-récupération-durable) teste uniquement une admission synthétique dans PostgreSQL interne. Elle ne modifie pas les statuts de qualification de SPIKE-01.

Depuis la racine du dépôt Ubuntu, avec `postgres-internal` en fonctionnement et des secrets de démonstration initialisés :

```bash
docker compose build spike02-admission
docker compose --profile tools run --rm --no-deps spike02-admission
```

Le script crée des tables temporaires au nom aléatoire pour l'approbation et les exécutions. Une première transaction acquiert une approbation et réserve le créneau associé, puis une seconde transaction est observée en attente via `pg_blocking_pids` avant le commit de la première. Trois cas sont vérifiés : deux demandes identiques retrouvent une seule exécution ; deux demandes indépendantes ne consomment pas la même approbation deux fois ; une clé répétée avec des paramètres différents est refusée. Une connexion indépendante contrôle le nombre d'exécutions et l'état durable. Les tables sont supprimées à la fin ; une interruption peut les laisser présentes.

Cette expérimentation emploie le compte administrateur interne de la fixture et un créneau simplifié par approbation. Elle ne teste pas le créneau global entre approbations distinctes, les organisations, les autorisations, une API NestJS, l'outbox ou RabbitMQ. Les paramètres sont représentés par des chaînes synthétiques. La transaction et la validation métier du produit restent à concevoir et qualifier ; une erreur est non concluante. Utiliser uniquement des données et secrets de démonstration.

## Créneau global et rollback d'admission

Avec l'image `spike02-admission` déjà construite :

```bash
docker compose --profile tools run --rm --no-deps spike02-admission /workspace/spike02_global_admission.py
```

Cette deuxième expérience utilise deux approbations et une seule ligne de créneau global. Dans le premier cas, deux admissions indépendantes sont mises en concurrence : la seconde attend le verrou, puis est refusée lorsque la première est validée. Dans le deuxième, la première transaction est annulée : sa consommation et son exécution disparaissent, et la seconde admission réussit. Le troisième cas répète la demande gagnante et vérifie qu'elle retrouve la même exécution et le même créneau. Des connexions indépendantes contrôlent les états persistés.

Les tables temporaires appartiennent à cette expérience ; elles sont supprimées à la fin, sauf interruption. La réservation et l'idempotence sont un modèle simplifié, sans organisation, permissions, contraintes complètes du produit, ni expiration. L'outbox et RabbitMQ ne sont pas encore présents ; aucune publication n'est testée. Toute erreur est non concluante.

## Admission et outbox transactionnelle

```bash
docker compose --profile tools run --rm --no-deps spike02-admission /workspace/spike02_transactional_outbox.py
```

Le script ajoute une table d'outbox à l'admission et au créneau global expérimentaux. Il vérifie qu'une fermeture avant commit annule approbation, créneau, exécution et événement ; qu'une panne injectée avant création de l'événement entraîne un rollback ; et qu'une répétition concurrente retrouve le même identifiant d'exécution et le même événement en attente. La seconde transaction est observée en attente du verrou global avant validation de la première. Les tables expérimentales sont supprimées en fin de test.

La panne est injectée par le script et la transaction est explicitement annulée ; aucune perte de connexion pendant le commit n'est simulée. L'événement contient seulement des métadonnées synthétiques ; aucune publication RabbitMQ, confirmation, redélivrance ou récupération n'est testée ici. Le compte interne reste administrateur et ne représente pas les permissions du produit. Une interruption peut laisser les tables ; toute erreur est non concluante.

## Répétition d'une admission après coupure du commit

```bash
docker compose --profile tools run --rm --no-deps spike02-admission /workspace/spike02_admission_commit_loss.py
```

Un proxy PostgreSQL local coupe le canal soit avant l'envoi du commit d'admission, soit après interception de sa réponse. Une nouvelle transaction répète exactement la demande en se synchronisant sur le créneau. Dans le premier cas, elle doit créer une admission après annulation de la transaction initiale ; dans le second, elle doit retrouver les identifiants de l'exécution et de l'événement déjà persistés. Le test vérifie qu'une seule admission et un seul événement en attente subsistent dans les deux cas.

Le client, la clé et les paramètres sont synthétiques ; il ne s'agit pas encore d'une requête HTTP NestJS ni d'une preuve sur une API réelle. La coupure utilise `sslmode=disable` dans le réseau expérimental isolé. Le résultat ne couvre pas une panne de PostgreSQL, une collision entre organisations ou une publication RabbitMQ. Les tables dédiées sont supprimées en fin normale ; une interruption peut les laisser présentes. Toute erreur est non concluante.

## Publication confirmée et message non routé

Avec les services `postgres-internal` et `rabbitmq` disponibles :

```bash
docker compose build spike02-messaging
docker compose --profile tools run --rm --no-deps spike02-messaging
```

Le service expérimental utilise Pika `1.5.1`, avec PostgreSQL et RabbitMQ dans le réseau Compose isolé. Le script crée une table d'outbox et une topologie RabbitMQ dédiées, avec noms aléatoires : exchange direct et file durables. Le premier événement est publié avec `mandatory`, identifiant stable, message persistant et confirmations ; le script ne le marque publié qu'après confirmation et vérifie indépendamment son contenu dans la file attendue avant acquittement. Le second événement utilise une clé sans route : le retour `Basic.Return` est contrôlé et l'événement reste explicitement non routé, jamais déclaré publié. Pika signale le retour en mode confirmations par `UnroutableError`.

Le test détruit seulement sa propre file, son exchange et sa table en fin d'exécution normale. Une interruption ou un échec peut laisser des ressources expérimentales, identifiées par le préfixe `synapsia.spike02` ou `spike02_outbox_`. Ne pas supprimer d'autres ressources. Les secrets sont locaux et synthétiques ; aucun vrai message ne doit être publié. Les versions sont candidates et les dépendances transitives ne sont pas verrouillées complètement.

Ce script prépare directement des événements synthétiques ; il ne teste pas l'admission transactionnelle intégrée, une confirmation perdue, une republication, une redélivrance ni une panne de broker. Il vérifie la réception dans la file de test mais pas la prise en charge durable par un worker. Une erreur est non concluante.

## Confirmation perdue, republication et déduplication

Avec l'image `spike02-messaging` déjà construite :

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_confirm_loss.py
```

Un relais séparé publie un événement persistant avec `mandatory` et confirmations. Un proxy AMQP local intercepte le `Basic.Ack` de confirmation du broker avant qu'il n'atteigne le relais, puis coupe le canal ; le relais est interrompu avant tout enregistrement de publication. L'événement reste en attente dans PostgreSQL. Le coordinateur republie ensuite le même événement avec le même identifiant et enregistre la confirmation. Il lit les deux livraisons de la file et, pour chacune, effectue la déduplication et la création du travail dans une transaction interne avant acquittement RabbitMQ. Le test vérifie qu'une seule prise en charge et un seul identifiant d'inbox sont persistés.

Cette preuve concerne un seul message et une topologie de test dédiée. Le consommateur et la récupération sont orchestrés par le script, sans worker durable ni planificateur ; l'expérience ne teste ni crash après acquittement, ni panne du broker, ni admission complète ou écritures cible. Le proxy utilise une connexion AMQP non chiffrée uniquement dans le réseau expérimental isolé. La file, l'exchange et les tables créés sont supprimés en fin normale ; une interruption peut laisser des ressources préfixées `synapsia.spike02` ou `spike02_`. Toute erreur est non concluante.

## Crash après acquittement et récupérations concurrentes

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_ack_recovery.py
```

Un worker distinct reçoit un message, persiste son identifiant et sa prise en charge dans une transaction interne, puis l'acquitte. Un appel synchrone sur le même canal attend ensuite la réponse du broker, après la commande d'acquittement ; le coordinateur interrompt le worker à cette barrière et confirme la fin de son processus. Il vérifie que le travail subsiste en base et qu'aucune nouvelle livraison n'est nécessaire. Deux transactions de récupération concurrentes tentent alors de reprendre le travail ; une barrière observe leur attente sur le verrou de ligne. Une seule obtient la nouvelle génération, puis une finalisation simulée empêche une nouvelle reprise lors d'une inspection périodique.

Le coordinateur connaît explicitement la fin du processus synthétique : l'expérience ne transfère pas l'autorité sur simple absence de heartbeat. Elle ne teste ni ancien worker encore vivant, ni verrou cible, ni reprise de migration réelle, ni redémarrage du broker. L'inspection de démarrage et l'inspection périodique sont des appels du script, sans service durable ou planificateur. Les ressources et tables dédiées sont supprimées en fin normale ; une interruption peut laisser des ressources préfixées `synapsia.spike02` ou `spike02_`. Toute erreur est non concluante.

## Indisponibilité réelle de RabbitMQ et compteurs

Depuis Ubuntu à la racine du dépôt, après construction de `spike02-messaging` :

```bash
python3 scripts/experimental/spike02_broker_outage.py
```

Le script arrête temporairement **uniquement le service Compose expérimental `rabbitmq` de ce projet**. Ne pas l'exécuter pendant une autre expérience ou un travail utilisant ce broker. Son volume est conservé. Deux tentatives de publication échouent dès la connexion, avant tout envoi AMQP ; l'événement reste en attente et le compteur de tentatives métier reste à zéro. Le script redémarre le broker, attend sa disponibilité puis publie l'événement et vérifie son identifiant et son contenu dans une file dédiée. Il contrôle séparément les compteurs de publication et métier.

Le script tente de redémarrer le service en cas d'erreur ; une interruption brutale peut empêcher le nettoyage. Dans ce cas, exécuter `docker compose start rabbitmq`, puis vérifier `docker compose ps`. Les tables et ressources RabbitMQ créées sont supprimées en fin normale ; une interruption peut les laisser présentes. Ce scénario simule des tentatives de publication avec une table simplifiée : il ne teste pas le relais ou le planificateur du produit, ni les messages déjà en file au moment de la panne, ni l'augmentation des tentatives métier après prise en charge. Toute erreur est non concluante.

Une première exécution au commit `35596b7` a arrêté puis redémarré le broker, mais la phase d'indisponibilité a échoué avec `gaierror` avant la vérification des compteurs : son résultat est non concluant. Le scénario prend désormais aussi en compte cette erreur DNS, uniquement autour de la connexion à RabbitMQ ; toute erreur de connexion à PostgreSQL reste un échec du test. La phase d'indisponibilité corrigée a ensuite réussi au commit `5be6175`.

Au commit `5be6175`, les deux échecs de connexion pendant l'arrêt ont été enregistrés sans consommer de tentative métier ; après redémarrage, l'état en attente a été retrouvé, mais la connexion AMQP a échoué (`AMQPConnectionError`). Le résultat global reste non concluant. Le contrôle `rabbitmq-diagnostics ping` peut réussir avant que la connexion AMQP soit utilisable ; une attente bornée d'une connexion authentifiée a été ajoutée pour tester cette hypothèse. Si elle expire, le test reste non concluant et le diagnostic doit se poursuivre.

L'exécution rapportée au commit `0c59d28` a ensuite réussi les deux phases : les deux échecs de connexion ont laissé le compteur métier à zéro, puis une connexion AMQP authentifiée a permis la publication après redémarrage. Cette observation ne démontre pas à elle seule la cause précise de l'échec précédent.

## Messages confirmés avant redémarrage du broker

Depuis Ubuntu à la racine du dépôt, après construction de `spike02-messaging` :

```bash
python3 scripts/experimental/spike02_broker_persistence.py
```

Le script publie deux messages persistants et confirmés dans une file durable dédiée, puis vérifie qu'ils y attendent. Il arrête et redémarre temporairement **le service Compose expérimental `rabbitmq`** et vérifie que les deux identifiants et contenus sont retrouvés, sans doublon, avant de les acquitter. Son volume est conservé. Ne pas lancer pendant une autre expérience ou un travail utilisant ce broker.

Il s'agit d'un arrêt gracieux du service, pas d'un crash brutal, d'une panne disque ou d'un test de réplication. Aucun worker n'est interrompu avec une livraison non acquittée. La file, l'exchange et la table sont dédiés au test ; la topologie est supprimée après vérification réussie. En cas d'échec ou d'interruption, des ressources `synapsia.spike02.persistence` peuvent subsister ; ne pas supprimer d'autres ressources. Le script tente de redémarrer le service en cas d'erreur, mais une interruption brutale peut l'empêcher : si nécessaire, lancer `docker compose start rabbitmq` et vérifier `docker compose ps`. Toute erreur est non concluante.

## Redélivrance avant ou après commit de la prise en charge

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_unacked_redelivery.py
```

Dans deux cas indépendants, un worker reçoit un message sans l'acquitter et prépare une prise en charge interne. Il est interrompu avant le commit dans le premier cas, puis après le commit mais toujours avant l'acquittement dans le second. Le coordinateur attend que RabbitMQ redélivre le message avec l'indicateur `redelivered`, puis crée ou retrouve la prise en charge dans une transaction avant d'acquitter. Il vérifie qu'un seul identifiant et une seule prise en charge persistent dans chaque cas.

La fin du worker est confirmée par le coordinateur. Dans le second cas, retrouver la prise en charge ne démontre pas à lui seul sa récupération effective après crash ; celle-ci est étudiée séparément dans le scénario de récupération après acquittement. Le test ne redémarre pas RabbitMQ, ne réalise aucune écriture cible et ne remplace ni le récupérateur réel ni ses règles d'autorité. Une interruption peut laisser des ressources expérimentales préfixées `synapsia.spike02` ou `spike02_`. Toute erreur est non concluante.

## Redélivrance dédupliquée puis récupération du travail

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_redelivery_recovery.py
```

Un premier worker persiste une prise en charge puis est interrompu avant acquittement. Un second consommateur reçoit la redélivrance, retrouve cette prise en charge sans la dupliquer et acquitte le message ; le coordinateur l'interrompt ensuite et vérifie que la file ne fournit pas de nouvelle livraison. Il reprend alors le travail initial depuis PostgreSQL avec une nouvelle génération ; une inspection répétée ne le reprend pas une seconde fois. Une seule entrée d'inbox et une seule prise en charge doivent subsister.

Le coordinateur confirme explicitement la fin des deux processus avant de lancer la récupération. Le transfert testé concerne seulement l'état interne : il ne prouve pas l'exclusion des écritures cible, n'utilise pas le verrou SPIKE-01 et ne réalise aucune migration. Le récupérateur reste un appel du script, sans service durable ni planification réelle. La topologie et les tables sont supprimées en fin normale ; une interruption peut laisser des ressources expérimentales. Toute erreur est non concluante.

## Confirmation avec routage vers une mauvaise file

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_wrong_route.py
```

Deux files expérimentales sont créées, mais seule la mauvaise est liée à la clé de routage. Une publication `mandatory` est confirmée sans retour : le test constate que la file attendue est vide et que l'autre file a reçu l'événement, puis enregistre un état bloqué. Il corrige la topologie de test, republie avec le même identifiant et vérifie le contenu dans la file attendue. Les messages et les ressources sont exclusivement synthétiques ; les deux files, l'exchange et la table sont supprimés en fin normale.

L'observation directe des deux files est possible car ce test les contrôle et qu'aucun autre consommateur n'y accède. Ce n'est pas un mécanisme général de détection de mauvaise route en production : `mandatory` et une confirmation n'identifient pas la file destinataire, et une lecture dans la file attendue peut entrer en concurrence avec de vrais consommateurs. La stratégie réelle de validation de topologie reste à concevoir. La première livraison est acquittée dans la mauvaise file par le test ; la republication n'est pas une preuve d'absence d'effet côté consommateur réel. Une interruption peut laisser des ressources expérimentales ; toute erreur est non concluante.

## Parcours intégré d'admission et récupération

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_integrated_recovery.py
```

Ce parcours réutilise les prototypes précédents pour une même exécution et un même identifiant d'événement : admission avec approbation, créneau et outbox ; interception d'une confirmation RabbitMQ et interruption du relais ; republication avec le même identifiant ; prise en charge durable par un worker, acquittement puis interruption de ce worker ; déduplication de la seconde livraison ; enfin récupération du travail dans PostgreSQL sans nouvelle livraison. Le test vérifie qu'une seule entrée d'inbox et une seule prise en charge subsistent.

Le coordinateur connaît explicitement la fin du worker et appelle lui-même la récupération ; il ne s'agit pas encore d'un service de reprise autonome. Aucune écriture cible ni protection contre un ancien worker encore vivant n'est exercée. L'admission et le relais sont des prototypes Python, sans API NestJS ni validation de topologie de production. Les tables et la topologie dédiées sont supprimées en fin normale ; une interruption peut laisser des ressources expérimentales. Toute erreur est non concluante.

## Récupération et verrou cible : worker vivant ou terminé

```bash
docker compose build spike02-coordination
docker compose --profile tools run --rm --no-deps spike02-coordination
```

Un worker distinct prend un message en charge, détient une connexion cible verrouillée, persiste son travail puis acquitte le message. Il est suspendu par le système et une absence de heartbeat est simulée dans l'état interne. Deux tentatives de reprise constatent que le verrou est détenu et que la génération ne change pas. Dans le premier cas, le worker est réveillé et termine son écriture autorisée. Dans le second, son processus est terminé de façon contrôlée ; la reprise acquiert alors le verrou, vérifie l'absence de l'effet précédent, obtient une nouvelle génération et écrit une seule ligne vérifiée indépendamment.

Ce scénario réunit des mécanismes expérimentaux de SPIKE-01 et SPIKE-02, mais ne les qualifie pas dans leur ensemble. La mort du worker est confirmée explicitement dans le second cas ; elle n'est pas déduite d'un heartbeat. Le coordinateur effectue la reprise, et les transitions, autorisations, commits cible et checkpoint ne constituent pas encore le protocole métier complet. Les ressources et tables dédiées sont supprimées en fin normale ; les lignes cibles synthétiques demeurent. Une interruption peut laisser des ressources expérimentales. Toute erreur est non concluante.

## Révocation après admission et messages tardifs

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_revoked_redelivery.py
```

Une demande synthétique est admise avec approbation, créneau et événement. La révocation est ensuite acceptée avant tout engagement en écriture : la même clé et les mêmes paramètres retrouvent l'exécution annulée, des paramètres incompatibles ou une nouvelle demande sont refusés et le créneau expérimental reste réservé. Deux copies de l'événement existant sont publiées ; le consommateur vérifie l'état annulé dans une transaction, conserve un seul constat dans l'inbox et ne crée aucun travail avant acquittement.

Le scénario est séquentiel : il ne teste pas la course révocation contre engagement, étudiée séparément dans SPIKE-01, ni une transition de clôture et libération du créneau. Il ne lance aucune écriture cible et ne remplace ni l'API métier, ni les vérifications d'autorisation du produit. Le coordinateur publie volontairement les messages tardifs dans une topologie de test dédiée. Les tables et ressources sont supprimées en fin normale ; une interruption peut laisser des ressources expérimentales. Toute erreur est non concluante.

## Réservations concurrentes de l'outbox et reprise du relais

```bash
docker compose --profile tools run --rm --no-deps spike02-messaging /workspace/spike02_relay_claim.py
```

Deux transactions de relais tentent de réserver un événement avec `FOR UPDATE SKIP LOCKED` ; la seconde ne prend ni la ligne encore verrouillée ni la réservation validée. La réservation est committée avant la publication réseau. Dans un second cas, la confirmation RabbitMQ est interceptée et le processus de relais est interrompu ; après confirmation de sa fin, l'événement encore en cours devient récupérable. Un autre relais obtient une nouvelle génération, republie avec le même identifiant et enregistre la confirmation ; la génération précédente ne peut pas finaliser l'état de publication. Les deux livraisons sont dédupliquées en une seule prise en charge.

La fin du relais synthétique est explicitement confirmée ; ce test ne définit pas la détection d'un relais abandonné dans le produit et ne reprend pas sur simple timeout. Le coordinateur orchestre lui-même les réservations et ne teste pas un service de relais ou récupérateur autonome. Il n'y a qu'un événement en attente à la fois et la concurrence est contrôlée par la barrière de transaction ; les pannes de base interne et la validation de topologie restent hors de ce scénario. Toute erreur est non concluante.
