# Socle expérimental local

Ce socle prépare les services du jalon 1A : deux instances PostgreSQL indépendantes, RabbitMQ et des conteneurs outils Python et Node.js. Il ne contient pas encore le moteur Synapsia, les workers des spikes ou les preuves de leurs garanties. Utiliser uniquement des données synthétiques.

## Prérequis

- Docker Engine ou Docker Desktop avec le plugin Compose, capable d'exécuter des conteneurs Linux ; vérifier avec `docker version` et `docker compose version`.
- Python 3 disponible sur la machine pour créer les secrets locaux ; les outils expérimentaux utilisent Python 3.14 dans leur conteneur.
- Accès aux registres pour télécharger les images lors du premier démarrage. Les versions candidates sont celles de la stack : PostgreSQL 18.4, RabbitMQ 4.4.1, Python 3.14.2 et Node.js 24.23.0. Ces étiquettes ne sont pas encore qualifiées ni épinglées par digest ; enregistrer les digests et versions réels lors des expériences.

Toutes les commandes ci-dessous sont lancées à la racine du dépôt. Elles conviennent à PowerShell ou à un shell utilisant `python` et `docker` dans le `PATH`.

## Initialisation et démarrage

```text
python scripts/experimental/init_secrets.py
docker compose config --quiet
docker compose up -d postgres-internal postgres-target rabbitmq
docker compose ps
```

Le premier appel crée quatre secrets de démonstration aléatoires dans `.local/secrets/`, ignorés par Git ; un nouveau lancement préserve les fichiers existants. Ne pas utiliser de vrais identifiants. Le générateur utilise des permissions restrictives lorsque le système le permet : sur Windows, vérifier aussi les ACL du dossier. Les secrets Compose fondés sur des fichiers restent présents sur l'hôte ; ce mécanisme ne constitue pas un coffre de production. Pour ce socle expérimental, les scripts de démarrage transmettent les mots de passe RabbitMQ et du compte cible via l'environnement des processus ; il ne faut pas afficher cet environnement dans les logs ou les preuves. Ce compromis local est à revoir lors de la qualification de la gestion des secrets.

Les bases et le broker disposent chacun d'un volume nommé et d'un réseau Compose interne ; aucun port n'est publié sur l'hôte. PostgreSQL 18 utilise `/var/lib/postgresql` comme point de montage. La cible initialise une table synthétique et le rôle `synapsia_writer`, limité à `SELECT` et `INSERT` sur cette table ; son compte administrateur reste distinct. L'initialisation des comptes, du mot de passe RabbitMQ et des fixtures n'a lieu qu'à la création de leurs volumes : modifier ou supprimer les fichiers de secrets après ce premier démarrage ne modifie pas les identifiants déjà enregistrés. Conserver les secrets et les volumes ensemble.

Les indicateurs `healthy` sont des contrôles de disponibilité de base, pas une preuve d'authentification, de bonne configuration métier ou de résilience. Si les services sont encore en démarrage, consulter `docker compose ps` après quelques instants.

## Vérifications

Après passage des trois services à l'état `healthy` :

```text
docker compose --profile tools run --rm --no-deps python-tools
docker compose exec -T postgres-target sh /opt/synapsia/verify-target.sh
docker compose --profile tools run --rm --no-deps node-tools
```

Le premier contrôle vérifie depuis le réseau des conteneurs une réponse aux protocoles PostgreSQL et AMQP. Il ne vérifie pas l'authentification RabbitMQ ni les opérations SQL. Le deuxième teste la connexion réelle avec le compte cible et vérifie ses privilèges de base sur la table, sans modifier les données. Le troisième affiche la version du runtime Node.js. Les clients Psycopg, Pika et amqplib, les scénarios d'écriture et les protocoles des spikes seront ajoutés et qualifiés lors des expérimentations ; les images d'outils ne les incluent pas encore.

Pour examiner les journaux en cas d'échec, utiliser `docker compose logs postgres-internal postgres-target rabbitmq` en évitant de publier des informations sensibles. Ne pas transmettre les fichiers de `.local/secrets/`.

## Arrêt et limites

```text
docker compose down
```

Cette commande arrête et retire les conteneurs et le réseau du projet, en conservant les volumes nommés. La suppression des volumes détruit les données expérimentales et nécessite une action explicite ; elle n'est pas nécessaire pour un arrêt normal. Les scripts d'initialisation ne rejouent pas sur un volume déjà initialisé.

Le socle devra être réellement démarré et vérifié sur l'environnement cible avant de marquer le jalon 1A comme terminé. Il ne qualifie ni la sécurité de production ni les mécanismes de reprise, d'outbox ou de verrouillage décrits dans [SPIKES.md](SPIKES.md).
