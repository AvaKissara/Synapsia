# Socle initial .NET

Le seul endpoint `/health/live` indique que le processus répond ; il ne vérifie ni PostgreSQL, ni RabbitMQ, ni l'aptitude à traiter une admission. Un service et un modèle d'admission expérimentaux sont préparés dans Application et Infrastructure, mais ne sont pas reliés à l'API. Il n'existe pas encore de contrat HTTP d'admission, de mécanisme d'autorisation ni de service de récupération.

Avec le SDK .NET 10 installé, depuis la racine du dépôt :

```bash
dotnet build apps/api/Synapsia.Api/Synapsia.Api.csproj
dotnet run --project apps/api/Synapsia.Api/Synapsia.Api.csproj --urls http://127.0.0.1:5080
```

Depuis un autre terminal : `curl -i http://127.0.0.1:5080/health/live`. Interrompre ensuite le processus avec Ctrl+C. Les dépendances externes, versions et tests d'intégration restent à définir et qualifier ; cette étape ne valide pas le Walking Skeleton.

## Admission expérimentale

Le modèle utilise un schéma PostgreSQL dédié et des fixtures à définir ; aucune migration ou création de schéma n'est fournie. Le service prend un contexte EF Core par unité de travail et verrouille le créneau avant de vérifier l'idempotence. L'approbation synthétique ne représente pas encore le cycle de vie ou les contrôles d'autorisation du produit. L'événement d'outbox ne définit pas encore une enveloppe publiable, et l'audit n'identifie pas encore un acteur. Ces éléments ne doivent pas être utilisés avec des données réelles.

Le fournisseur Npgsql EF Core 10.0.0 est un candidat épinglé à des fins d'expérimentation, sans verrouillage des dépendances transitives. En cas d'erreur pendant le commit, le service propage l'erreur : le résultat reste inconnu et doit être relu avec la même clé, jamais considéré comme annulé par hypothèse. La compilation, les migrations, les fixtures et les tests PostgreSQL de concurrence, rollback et commit incertain restent à réaliser avant toute intégration à l'API.
