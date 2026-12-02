# SPIKE-01 — Premier test du verrou cible

Ce test prépare un premier scénario nominal de [SPIKE-01](SPIKES.md). Il utilise uniquement la cible PostgreSQL expérimentale et son compte d'écriture limité. Il ne teste pas l'autorité interne, les workers obsolètes, la perte de session, les arrêts ou les commits incertains. Il ne qualifie donc ni le spike ni les ADR.

Depuis la racine du dépôt, sur le portable Ubuntu, avec Docker accessible et la cible en état `healthy` :

```bash
docker compose ps
python3 scripts/experimental/spike01_lock.py
```

Trois sessions `psql` distinctes utilisent `docker compose exec` et le client présent dans le conteneur PostgreSQL. A prend un verrou consultatif de session, B constate qu'il ne peut pas l'acquérir, A insère et valide une ligne synthétique, puis une session indépendante vérifie cette écriture. Après libération, B prend le verrou, insère une seconde ligne et la session indépendante vérifie les deux. Les identifiants aléatoires et les valeurs synthétiques restent dans `experimental_clients` après le test ; aucune donnée existante n'est supprimée. Une collision de clé provoque un échec explicite.

Un résultat `OK` pour chaque étape et un code de sortie zéro ne démontrent que ce scénario coopératif : le verrou consultatif n'interdit pas à une session qui l'ignore d'écrire. Un échec ou délai dépassé est non concluant et doit être investigué. Les processus sont arrêtés en fin de test ; une déconnexion PostgreSQL libère le verrou de session.

Conserver la sortie, le commit utilisé et les versions réelles de Docker et PostgreSQL dans le compte rendu de l'expérimentation, sans secrets. Pour qualifier SPIKE-01, réaliser et documenter tous les scénarios et critères de [son protocole](SPIKES.md#spike-01--coordination-et-exclusion-des-écritures).
