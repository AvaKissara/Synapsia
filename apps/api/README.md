# Socle initial .NET

Cette première étape est un squelette de compilation : les projets Domain, Application et Infrastructure sont encore vides. Le seul endpoint `/health/live` indique que le processus répond ; il ne vérifie ni PostgreSQL, ni RabbitMQ, ni l'aptitude à traiter une admission. Aucun accès aux données, contrat HTTP d'admission, mécanisme d'autorisation ou service de récupération n'est implémenté.

Avec le SDK .NET 10 installé, depuis la racine du dépôt :

```bash
dotnet build apps/api/Synapsia.Api/Synapsia.Api.csproj
dotnet run --project apps/api/Synapsia.Api/Synapsia.Api.csproj --urls http://127.0.0.1:5080
```

Depuis un autre terminal : `curl -i http://127.0.0.1:5080/health/live`. Interrompre ensuite le processus avec Ctrl+C. Les dépendances externes, versions et tests d'intégration restent à définir et qualifier ; cette étape ne valide pas le Walking Skeleton.
