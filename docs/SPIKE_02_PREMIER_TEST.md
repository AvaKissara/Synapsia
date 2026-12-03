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
