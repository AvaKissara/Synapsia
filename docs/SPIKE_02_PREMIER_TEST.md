# SPIKE-02 — Première expérimentation d'admission

Cette première tranche de [SPIKE-02](SPIKES.md#spike-02--outbox-et-récupération-durable) teste uniquement une admission synthétique dans PostgreSQL interne. Elle ne modifie pas les statuts de qualification de SPIKE-01.

Depuis la racine du dépôt Ubuntu, avec `postgres-internal` en fonctionnement et des secrets de démonstration initialisés :

```bash
docker compose build spike02-admission
docker compose --profile tools run --rm --no-deps spike02-admission
```

Le script crée des tables temporaires au nom aléatoire pour l'approbation et les exécutions. Une première transaction acquiert une approbation et réserve le créneau associé, puis une seconde transaction est observée en attente via `pg_blocking_pids` avant le commit de la première. Trois cas sont vérifiés : deux demandes identiques retrouvent une seule exécution ; deux demandes indépendantes ne consomment pas la même approbation deux fois ; une clé répétée avec des paramètres différents est refusée. Une connexion indépendante contrôle le nombre d'exécutions et l'état durable. Les tables sont supprimées à la fin ; une interruption peut les laisser présentes.

Cette expérimentation emploie le compte administrateur interne de la fixture et un créneau simplifié par approbation. Elle ne teste pas le créneau global entre approbations distinctes, les organisations, les autorisations, une API NestJS, l'outbox ou RabbitMQ. Les paramètres sont représentés par des chaînes synthétiques. La transaction et la validation métier du produit restent à concevoir et qualifier ; une erreur est non concluante. Utiliser uniquement des données et secrets de démonstration.
